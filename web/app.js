/* SRT 字幕整理 — 網頁版介面。實際處理由 worker.js 中的 Python（srt_resegment.py）完成。 */
"use strict";

const $ = (id) => document.getElementById(id);
const STORE = "srt-clean-up-v1";
const KINDS_FILTER = ["取代", "重新斷句", "合併", "跨字幕取代", "切分", "時間軸"];

const state = {
  ready: false,
  busy: false,
  srt: null,          // {name, bytes: Uint8Array}
  items: [],          // 最近一次預覽提出的修改
  rejected: new Set(),
  dirty: false,       // 勾選變更後尚未重新預覽
  sel: -1,
  pane: "dict",
};

/* ---------------- Worker ---------------- */
const worker = new Worker("worker.js");
let reqId = 0;
const pending = new Map();

worker.onmessage = (ev) => {
  const m = ev.data;
  if (m.type === "progress") setPill("loading", m.text);
  else if (m.type === "ready") { state.ready = true; setPill("ready", "可以開始了"); updateButtons(); }
  else if (m.type === "error" && m.id === undefined) setPill("err", "載入失敗：" + m.text);
  else if (pending.has(m.id)) {
    const { resolve, reject } = pending.get(m.id);
    pending.delete(m.id);
    m.type === "error" ? reject(new Error(m.text)) : resolve(m);
  }
};
worker.onerror = (e) => setPill("err", "載入失敗：" + (e.message || "請重新整理頁面"));
worker.postMessage({ type: "init" });

function call(msg, transfer) {
  const id = ++reqId;
  return new Promise((resolve, reject) => {
    pending.set(id, { resolve, reject });
    worker.postMessage({ ...msg, id }, transfer || []);
  });
}

function setPill(kind, text) {
  $("pill").className = "pill " + kind;
  $("pillText").textContent = text;
}

/* ---------------- 儲存設定（只存在這台電腦的瀏覽器） ---------------- */
const OPT_IDS = ["optFuzzy", "optBuiltin", "optRepro", "optReseg", "optMerge", "optSplit",
  "optSplitN", "optTiming", "optMax", "optWrap", "optGain", "optEnc"];

function saveSettings() {
  const s = { dict: $("dict").value, repl: $("repl").value, opts: {} };
  for (const id of OPT_IDS) {
    const el = $(id);
    s.opts[id] = el.type === "checkbox" ? el.checked : el.value;
  }
  try { localStorage.setItem(STORE, JSON.stringify(s)); } catch (e) { /* 私密瀏覽等情況 */ }
}

function loadSettings() {
  let s = null;
  try { s = JSON.parse(localStorage.getItem(STORE) || "null"); } catch (e) { s = null; }
  if (!s) return;
  if (typeof s.dict === "string") $("dict").value = s.dict;
  if (typeof s.repl === "string") $("repl").value = s.repl;
  for (const [id, v] of Object.entries(s.opts || {})) {
    const el = $(id);
    if (!el) continue;
    if (el.type === "checkbox") el.checked = !!v; else el.value = v;
  }
}

/* ---------------- 字幕檔 ---------------- */
function pickFile(file) {
  if (!file) return;
  file.arrayBuffer().then((buf) => {
    state.srt = { name: file.name, bytes: new Uint8Array(buf) };
    state.items = []; state.rejected = new Set(); state.dirty = false; state.sel = -1;
    $("fileName").textContent = file.name;
    // 時間軸行的「-->」是 ASCII，不論 UTF-8 或 Big5 都能數；UTF-16 則每個字元間夾 0
    let n = 0;
    const u8 = state.srt.bytes, step = (u8[1] === 0 || u8[0] === 0) ? 2 : 1;
    for (let i = 0; i + 2 * step < u8.length; i++) {
      if (u8[i] === 45 && u8[i + step] === 45 && u8[i + 2 * step] === 62) { n++; i += 2 * step; }
    }
    $("fileInfo").textContent = `${(file.size / 1024).toFixed(0)} KB` + (n ? `・約 ${n} 條字幕` : "") + "・點這裡可換檔";
    renderTable(); $("report").textContent = "（尚未處理）";
    updateButtons();
  });
}

$("drop").addEventListener("click", () => $("file").click());
$("drop").addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); $("file").click(); } });
$("file").addEventListener("change", (e) => { pickFile(e.target.files[0]); e.target.value = ""; });
["dragenter", "dragover"].forEach((t) => $("drop").addEventListener(t, (e) => { e.preventDefault(); $("drop").classList.add("over"); }));
["dragleave", "drop"].forEach((t) => $("drop").addEventListener(t, (e) => { e.preventDefault(); $("drop").classList.remove("over"); }));
$("drop").addEventListener("drop", (e) => pickFile(e.dataTransfer.files[0]));
// 整個視窗都可以拖放
window.addEventListener("dragover", (e) => e.preventDefault());
window.addEventListener("drop", (e) => { e.preventDefault(); if (e.dataTransfer.files[0]) pickFile(e.dataTransfer.files[0]); });

/* ---------------- 詞典 / 取代表 ---------------- */
function showPane(which) {
  state.pane = which;
  $("tabDict").setAttribute("aria-selected", which === "dict");
  $("tabRepl").setAttribute("aria-selected", which === "repl");
  $("paneDict").hidden = which !== "dict";
  $("paneRepl").hidden = which !== "repl";
}
$("tabDict").onclick = () => showPane("dict");
$("tabRepl").onclick = () => showPane("repl");

function countLines(text) {
  return text.split("\n").filter((l) => l.trim() && !l.trim().startsWith("#")).length;
}
function updateCounts() {
  const d = countLines($("dict").value), r = countLines($("repl").value);
  $("cntDict").textContent = d ? `(${d})` : "";
  $("cntRepl").textContent = r ? `(${r})` : "";
}
["dict", "repl"].forEach((id) => $(id).addEventListener("input", () => { updateCounts(); saveSettings(); }));

$("loadTxt").onclick = () => $("txtFile").click();
$("txtFile").addEventListener("change", async (e) => {
  const f = e.target.files[0];
  e.target.value = "";
  if (!f) return;
  const text = new TextDecoder().decode(await f.arrayBuffer()).replace(/^﻿/, "");
  const ta = $(state.pane);
  ta.value = ta.value.trim() ? ta.value.replace(/\s*$/, "\n") + text : text;
  updateCounts(); saveSettings();
});
$("saveTxt").onclick = () => {
  const name = state.pane === "dict" ? "自訂詞典.txt" : "取代表.txt";
  download(name, $(state.pane).value, "text/plain");
};

/* ---------------- 參數 ---------------- */
function num(id, name) {
  const v = Number($(id).value);
  if (!Number.isFinite(v)) throw new Error(`「${name}」必須是數字`);
  return String(v);
}

function buildRun(dry, extra) {
  if (!state.srt) throw new Error("請先選擇字幕檔");
  const files = { "input.srt": state.srt.bytes };
  const argv = ["/work/input.srt"];
  const dict = $("dict").value, repl = $("repl").value;
  files["dict.txt"] = dict.trim() ? dict : null;
  files["replace.txt"] = repl.trim() ? repl : null;
  if (dict.trim()) argv.push("--dict", "/work/dict.txt");
  if ($("optRepro").checked) argv.push("--dict", "/home/pyodide/srtlib/examples/dict_reproductive.txt");
  if (repl.trim()) argv.push("--replace", "/work/replace.txt");
  if (!$("optBuiltin").checked) argv.push("--no-builtin-dict");
  if (!$("optReseg").checked) argv.push("--no-resegment");
  if (!$("optMerge").checked) argv.push("--no-merge");
  if ($("optSplit").checked) argv.push("--split-chars", num("optSplitN", "切分長度"));
  if ($("optTiming").checked) argv.push("--fix-timing");
  argv.push("--max-chars", num("optMax", "每條理想長度"), "--max-line", num("optWrap", "折行"),
    "--min-gain", num("optGain", "修改門檻"), "--out-encoding", $("optEnc").value);
  const outputs = [];
  if (dry) argv.push("--dry-run");
  else { argv.push("-o", "/work/out.srt"); outputs.push("/work/out.srt"); }
  if (extra) { argv.push(...extra.argv); outputs.push(...(extra.outputs || [])); }
  return { files, argv, outputs };
}

/* ---------------- 執行 ---------------- */
async function runJob(label, dry, extra) {
  if (state.busy || !state.ready) return null;
  let job;
  try { job = buildRun(dry, extra); } catch (e) { flash(e.message); return null; }
  saveSettings();
  state.busy = true; updateButtons();
  $("busy").hidden = false; $("busy").textContent = `${label}中…`;
  try {
    // 輸入檔每次都複製一份傳給 worker（原本的留著下次用）
    const files = { ...job.files, "input.srt": state.srt.bytes.slice() };
    const m = await call({ type: "run", files, argv: job.argv, rejected: [...state.rejected], outputs: job.outputs });
    showReport(m.res.report || m.res.log, m.res.ok);
    if (!m.res.ok) { showResultsTab("report"); flash(`${label}失敗，請看「完整報告」中的錯誤訊息。`); return null; }
    return m;
  } catch (e) {
    flash(`${label}失敗：${e.message}`);
    return null;
  } finally {
    state.busy = false; updateButtons(); $("busy").hidden = true;
  }
}

function outName(suffix) {
  const base = state.srt.name.replace(/\.srt$/i, "");
  return base + suffix;
}

async function preview() {
  const m = await runJob("預覽", true);
  if (!m) return;
  setItems(m.res.items);
  showResultsTab("review");
}

async function runAndDownload() {
  const m = await runJob("處理", false);
  if (!m) return;
  setItems(m.res.items);
  const bin = m.outputs["/work/out.srt"];
  if (!bin) { flash("沒有產生輸出檔，請看「完整報告」。"); return; }
  download(outName(".fixed.srt"), bin, "application/x-subrip");
  const skip = state.items.filter((i) => !i.accepted).length;
  flash(`已下載 ${outName(".fixed.srt")}` + (skip ? `（略過 ${skip} 項修改）` : ""));
}

async function findTerms() {
  const m = await runJob("找建議詞", true, { argv: ["--no-resegment", "--suggest-terms", "/work/terms.txt"], outputs: ["/work/terms.txt"] });
  if (!m) return;
  const text = decode(m.outputs["/work/terms.txt"]);
  openDialog("建議加入詞典的詞",
    "確認是正確的詞就保留，不是的整行刪掉，再按「加入自訂詞典」。# 後面是出現次數與目前被切成的樣子。",
    text, "加入自訂詞典", (t) => appendTo("dict", t.split("\n").filter((l) => l.trim() && !l.startsWith("#")).join("\n")));
}

async function findHomophones() {
  const extra = ["--no-resegment", "--homophones", "/work/homo.txt"];
  if ($("optFuzzy").checked) extra.push("--homophones-fuzzy");
  const m = await runJob("找同音詞", true, { argv: extra, outputs: ["/work/homo.txt"] });
  if (!m) return;
  const text = decode(m.outputs["/work/homo.txt"]);
  openDialog("讀音相同的不同寫法",
    "每一行預設都有「# 」不會生效。要統一的行刪掉「# 」，箭頭右邊改成正確寫法（本來就正確的詞保留 #），再按「加入取代表」。",
    text, "加入取代表", (t) => { appendTo("repl", t); showPane("repl"); });
}

function appendTo(id, text) {
  const ta = $(id);
  text = text.trim();
  if (!text) return;
  ta.value = ta.value.trim() ? ta.value.replace(/\s*$/, "\n") + text + "\n" : text + "\n";
  updateCounts(); saveSettings();
  flash(id === "dict" ? "已加入自訂詞典" : "已加入取代表");
}

$("btnPreview").onclick = preview;
$("rePreview").onclick = preview;
$("btnRun").onclick = runAndDownload;
$("btnTerms").onclick = findTerms;
$("btnHomo").onclick = findHomophones;
OPT_IDS.forEach((id) => $(id).addEventListener("change", saveSettings));

function updateButtons() {
  const can = state.ready && !!state.srt && !state.busy;
  ["btnPreview", "btnRun", "btnTerms", "btnHomo", "rePreview"].forEach((id) => { $(id).disabled = !can; });
  $("exportCsv").disabled = !state.items.length || state.busy;
  $("importCsv").disabled = !state.ready || !state.items.length || state.busy;
  $("btnPreview").textContent = state.ready ? "預覽修改" : "載入中…";
}

/* ---------------- 逐條確認 ---------------- */
function setItems(items) {
  state.items = items;
  state.dirty = false;
  state.sel = -1;
  renderTable();
}

function shown(text) {
  const frag = document.createDocumentFragment();
  String(text).replace(/\n/g, "⏎").split("|").forEach((part, i) => {
    if (i) { const s = document.createElement("span"); s.className = "sep"; s.textContent = "|"; s.title = "字幕分界"; frag.append(s); }
    frag.append(part);
  });
  return frag;
}

function renderTable() {
  const tb = $("tbody");
  tb.textContent = "";
  const flt = $("filter").value;
  const has = state.items.length > 0;
  $("table").hidden = !has;
  $("empty").hidden = has;
  if (has) $("empty").textContent = "";
  for (let i = 0; i < state.items.length; i++) {
    const it = state.items[i];
    if (flt === "只看已略過" && it.accepted) continue;
    if (KINDS_FILTER.includes(flt) && it.kind !== flt) continue;
    const tr = document.createElement("tr");
    tr.dataset.i = i;
    tr.tabIndex = -1;
    if (!it.accepted) tr.classList.add("rej");
    if (i === state.sel) tr.classList.add("sel");
    const cb = document.createElement("input");
    cb.type = "checkbox"; cb.checked = it.accepted; cb.setAttribute("aria-label", "採用這項修改");
    cb.addEventListener("click", (e) => { e.stopPropagation(); setAccepted(i, cb.checked); select(i); });
    const td0 = document.createElement("td"); td0.className = "c"; td0.append(cb);
    const k = document.createElement("span"); k.className = "kind"; k.textContent = it.kind;
    const td1 = document.createElement("td"); td1.append(k);
    const td2 = document.createElement("td"); td2.className = "c t"; td2.textContent = it.idx;
    const td3 = document.createElement("td"); td3.className = "t"; td3.textContent = it.time;
    const td4 = document.createElement("td"); td4.className = "txt"; td4.append(shown(it.before));
    const td5 = document.createElement("td"); td5.className = "txt"; td5.append(shown(it.after));
    tr.append(td0, td1, td2, td3, td4, td5);
    tr.addEventListener("click", () => select(i));
    tb.append(tr);
  }
  if (!has) {
    $("empty").innerHTML = "";
    const p1 = document.createElement("p"), p2 = document.createElement("p"), st = document.createElement("strong");
    st.textContent = state.srt ? "按「預覽修改」，所有修改會列在這裡。" : "選擇字幕檔後，按「預覽修改」。";
    p1.append(st);
    p2.textContent = "取消勾選不要的修改，再下載字幕，取消的修改就不會套用。";
    $("empty").append(p1, p2);
  }
  $("cntItems").textContent = has ? `(${state.items.length})` : "";
  updateStatus();
  updateButtons();
}

function setAccepted(i, ok) {
  const it = state.items[i];
  if (it.accepted === ok) return;
  it.accepted = ok;
  ok ? state.rejected.delete(it.id) : state.rejected.add(it.id);
  state.dirty = true;
  const tr = $("tbody").querySelector(`tr[data-i="${i}"]`);
  if (tr) { tr.classList.toggle("rej", !ok); tr.querySelector("input").checked = ok; }
  updateStatus();
}

function select(i) {
  state.sel = i;
  $("tbody").querySelectorAll("tr.sel").forEach((t) => t.classList.remove("sel"));
  const tr = $("tbody").querySelector(`tr[data-i="${i}"]`);
  if (tr) { tr.classList.add("sel"); tr.focus({ preventScroll: true }); }
  const it = state.items[i];
  const d = $("detail");
  d.textContent = "";
  const meta = document.createElement("div"); meta.className = "meta";
  meta.textContent = `${it.kind}・#${it.idx}・${it.time}・ID ${it.id}・${it.accepted ? "採用" : "略過"}`;
  const o = document.createElement("div"); o.className = "o"; o.append("原：", shown(it.before));
  const w = document.createElement("div"); w.className = "w"; w.append("新：", shown(it.after));
  d.append(meta, o, w);
}

$("tbody").addEventListener("keydown", (e) => {
  if (state.sel < 0) return;
  if (e.key === " " || e.key === "Enter") {
    e.preventDefault();
    setAccepted(state.sel, !state.items[state.sel].accepted); select(state.sel);
  } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    const rows = [...$("tbody").children];
    const pos = rows.findIndex((r) => +r.dataset.i === state.sel);
    const next = rows[pos + (e.key === "ArrowDown" ? 1 : -1)];
    if (next) { select(+next.dataset.i); next.scrollIntoView({ block: "nearest" }); }
  }
});

function updateStatus() {
  if (!state.items.length) { $("reviewStatus").textContent = ""; return; }
  const no = state.items.filter((i) => !i.accepted).length;
  let msg = `共 ${state.items.length} 項修改，採用 ${state.items.length - no} 項、略過 ${no} 項。`;
  if (state.dirty) msg += "　勾選已變更：按「重新預覽」可看到受影響的後續修改，或直接下載字幕。";
  $("reviewStatus").textContent = msg;
}

$("filter").addEventListener("change", renderTable);
$("allOn").onclick = () => bulk(true);
$("allOff").onclick = () => bulk(false);
function bulk(ok) {   // 只作用於目前顯示的項目
  $("tbody").querySelectorAll("tr").forEach((tr) => setAccepted(+tr.dataset.i, ok));
}

$("exportCsv").onclick = () => {
  const esc = (v) => /[",\n\r]/.test(v) ? `"${String(v).replace(/"/g, '""')}"` : String(v);
  const rows = [["採用", "ID", "類型", "序號", "時間", "修改前", "修改後"]];
  for (const it of state.items) rows.push([it.accepted ? "Y" : "N", it.id, it.kind, it.idx, it.time, it.before, it.after]);
  download(outName(".review.csv"), "﻿" + rows.map((r) => r.map(esc).join(",")).join("\r\n"), "text/csv");
};
$("importCsv").onclick = () => $("csvFile").click();
$("csvFile").addEventListener("change", async (e) => {
  const f = e.target.files[0];
  e.target.value = "";
  if (!f) return;
  try {
    const m = await call({ type: "decisions", data: new Uint8Array(await f.arrayBuffer()) });
    const rej = new Set(m.ids);
    state.items.forEach((it, i) => setAccepted(i, !rej.has(it.id)));
    m.ids.forEach((id) => state.rejected.add(id));
    renderTable();
    flash(`已匯入：略過 ${rej.size} 項`);
  } catch (err) { flash("匯入失敗：" + err.message); }
});

/* ---------------- 報告、分頁、雜項 ---------------- */
function showReport(text, ok) {
  const pre = $("report");
  pre.textContent = "";
  for (const line of String(text).split("\n")) {
    const s = line.trimStart();
    const span = document.createElement("span");
    if (s.startsWith("===") || s.startsWith("[")) span.className = "h";
    else if (s.startsWith("原：")) span.className = "o";
    else if (s.startsWith("新：") || s.startsWith("→")) span.className = "w";
    else if (!ok && /錯誤|Error/.test(s)) span.className = "o";
    span.textContent = line + "\n";
    pre.append(span);
  }
}

function showResultsTab(which) {
  $("tabReview").setAttribute("aria-selected", which === "review");
  $("tabReport").setAttribute("aria-selected", which === "report");
  $("paneReview").hidden = which !== "review";
  $("paneReport").hidden = which !== "report";
}
$("tabReview").onclick = () => showResultsTab("review");
$("tabReport").onclick = () => showResultsTab("report");

function decode(bin) { return bin ? new TextDecoder().decode(bin) : ""; }

function download(name, data, type) {
  const url = URL.createObjectURL(new Blob([data], { type }));
  const a = document.createElement("a");
  a.href = url; a.download = name;
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
}

let flashTimer = null;
function flash(text) {
  const b = $("busy");
  b.hidden = false; b.textContent = text;
  clearTimeout(flashTimer);
  flashTimer = setTimeout(() => { if (!state.busy) b.hidden = true; }, 4000);
}

let dlgOk = null;
function openDialog(title, hint, text, okText, onOk) {
  $("dlgTitle").textContent = title;
  $("dlgHint").textContent = hint;
  $("dlgText").value = text;
  $("dlgOk").textContent = okText;
  dlgOk = onOk;
  $("dlg").showModal();
}
$("dlgCancel").onclick = () => $("dlg").close();
$("dlgOk").onclick = () => { const t = $("dlgText").value; $("dlg").close(); if (dlgOk) dlgOk(t); };

loadSettings();
updateCounts();
renderTable();
