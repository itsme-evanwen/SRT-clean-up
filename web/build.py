#!/usr/bin/env python3
"""
打包網頁版需要的 Python 程式與套件 → web/pylib.zip

瀏覽器中的 Pyodide 會解壓這個檔案後執行 srt_resegment.py，所以網頁版和命令列、
GUI 用的是同一份程式。需要先在本機安裝 requirements.txt 的套件：

    pip install -r requirements.txt
    python web/build.py
"""
import importlib.util
import os
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = os.path.join(HERE, "pylib.zip")

# jieba 只需要主程式、詞典與 HMM 模型；posseg、analyse、paddle 模型用不到（省下約 30MB）
JIEBA_KEEP = ("__init__.py", "_compat.py", "dict.txt", "finalseg/")


def package_dir(name: str) -> str:
    spec = importlib.util.find_spec(name)
    if spec is None or not spec.submodule_search_locations:
        sys.exit(f"找不到套件 {name}，請先 pip install -r requirements.txt")
    return list(spec.submodule_search_locations)[0]


def add_package(z: zipfile.ZipFile, name: str, keep=None):
    base = package_dir(name)
    n = 0
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        for fn in filenames:
            if fn.endswith((".pyc", ".pyi")):
                continue
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, base).replace(os.sep, "/")
            if keep and not any(rel == k or rel.startswith(k) for k in keep):
                continue
            z.write(full, f"{name}/{rel}")
            n += 1
    return n


def main():
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for fn in ("srt_resegment.py", "tw_dict.txt"):
            z.write(os.path.join(ROOT, fn), fn)
        z.write(os.path.join(ROOT, "examples", "dict_reproductive.txt"), "examples/dict_reproductive.txt")
        z.write(os.path.join(HERE, "web_bridge.py"), "web_bridge.py")
        counts = {
            "jieba": add_package(z, "jieba", JIEBA_KEEP),
            "opencc": add_package(z, "opencc"),
            "pypinyin": add_package(z, "pypinyin"),
        }
    size = os.path.getsize(OUT) / 1024 / 1024
    print(f"已產生 {OUT}（{size:.1f} MB）", counts)


if __name__ == "__main__":
    main()
