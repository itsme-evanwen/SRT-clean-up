/* 在背景執行緒中執行 Python（Pyodide），避免處理時畫面卡住。 */
"use strict";

const PYODIDE_VERSION = "0.26.4";
const CDN = `https://cdn.jsdelivr.net/pyodide/v${PYODIDE_VERSION}/full/`;
const LIB_DIR = "/home/pyodide/srtlib";
const WORK = "/work";

let pyodide = null;
let bridge = null;

function post(msg, transfer) { self.postMessage(msg, transfer || []); }

async function localPyodideBase() {
  // 開發時可以把 Pyodide 放在 web/pyodide/（不進版控）；正式網站從 CDN 載入
  try {
    const r = await fetch("pyodide/pyodide.js", { method: "HEAD" });
    if (r.ok) return new URL("pyodide/", self.location.href).href;
  } catch (e) { /* 沒有就用 CDN */ }
  return CDN;
}

async function init() {
  const base = await localPyodideBase();
  post({ type: "progress", text: "下載 Python 執行環境…" });
  importScripts(base + "pyodide.js");
  pyodide = await loadPyodide({ indexURL: base });

  post({ type: "progress", text: "下載字幕處理程式與詞典…" });
  const resp = await fetch("pylib.zip", { cache: "no-cache" });
  if (!resp.ok) throw new Error(`無法下載 pylib.zip（HTTP ${resp.status}）`);
  const buf = await resp.arrayBuffer();
  pyodide.FS.mkdirTree(LIB_DIR);
  pyodide.unpackArchive(buf, "zip", { extractDir: LIB_DIR });
  pyodide.FS.mkdirTree(WORK);
  pyodide.runPython(`
import sys, warnings
warnings.filterwarnings("ignore")
sys.path.insert(0, "${LIB_DIR}")
import web_bridge
`);
  bridge = pyodide.globals.get("web_bridge");

  post({ type: "progress", text: "載入分詞詞典（第一次約需十幾秒）…" });
  bridge.warm_up();
  post({ type: "ready" });
}

function writeFiles(files) {
  for (const [name, data] of Object.entries(files || {})) {
    const path = `${WORK}/${name}`;
    try { pyodide.FS.unlink(path); } catch (e) { /* 不存在 */ }
    if (data !== null && data !== undefined) pyodide.FS.writeFile(path, data);
  }
}

function readFile(path, asText) {
  try {
    return asText ? pyodide.FS.readFile(path, { encoding: "utf8" }) : pyodide.FS.readFile(path);
  } catch (e) {
    return null;
  }
}

self.onmessage = async (ev) => {
  const msg = ev.data;
  try {
    if (msg.type === "init") {
      await init();
      return;
    }
    if (msg.type === "run") {
      writeFiles(msg.files);
      for (const p of msg.outputs || []) { try { pyodide.FS.unlink(p); } catch (e) { /* */ } }
      const t0 = performance.now();
      const res = JSON.parse(bridge.run(JSON.stringify(msg.argv), JSON.stringify(msg.rejected || [])));
      const outputs = {};
      const transfer = [];
      for (const p of msg.outputs || []) {
        const bin = readFile(p, false);
        if (bin) { outputs[p] = bin; transfer.push(bin.buffer); }
      }
      post({ type: "result", id: msg.id, res, outputs, ms: performance.now() - t0 }, transfer);
      return;
    }
    if (msg.type === "decisions") {
      writeFiles({ "decisions.csv": msg.data });
      const ids = JSON.parse(bridge.decisions(`${WORK}/decisions.csv`));
      post({ type: "decisions", id: msg.id, ids });
    }
  } catch (err) {
    post({ type: "error", id: msg && msg.id, text: String(err && err.message || err) });
  }
};
