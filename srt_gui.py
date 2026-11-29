#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SRT 字幕整理工具 — 圖形介面

執行：python srt_gui.py
（Windows 可雙擊 run_gui.bat，macOS 可雙擊 run_gui.command）
"""
from __future__ import annotations

import io
import json
import os
import queue
import subprocess
import sys
import threading
import traceback
from contextlib import redirect_stderr, redirect_stdout

import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

SETTINGS_FILE = os.path.join(os.path.expanduser("~"), ".srt_clean_up_gui.json")
SRT_TYPES = [("SRT 字幕", "*.srt"), ("所有檔案", "*.*")]
TXT_TYPES = [("文字檔", "*.txt"), ("所有檔案", "*.*")]


def same_file(a: str, b: str) -> bool:
    """是否為同一個檔案（Windows 不分大小寫、捷徑/符號連結也算）。"""
    try:
        if os.path.exists(a) and os.path.exists(b):
            return os.path.samefile(a, b)
    except OSError:
        pass
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def open_path(path: str):
    """用系統預設程式開啟檔案或資料夾。"""
    try:
        if sys.platform.startswith("win"):
            os.startfile(path)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
    except Exception as e:  # pragma: no cover
        messagebox.showerror("無法開啟", f"{path}\n{e}")


class FileList(ttk.Frame):
    """可新增/移除/開啟的檔案清單（詞典、取代表）。"""

    def __init__(self, master, title: str, hint: str):
        super().__init__(master)
        ttk.Label(self, text=title).grid(row=0, column=0, sticky="w")
        ttk.Label(self, text=hint, foreground="#777").grid(row=0, column=1, columnspan=3, sticky="w", padx=6)
        self.lb = tk.Listbox(self, height=2, activestyle="none", exportselection=False)
        self.lb.grid(row=1, column=0, columnspan=4, sticky="nsew", pady=(2, 2))
        self.lb.bind("<Double-Button-1>", lambda e: self.open_selected())
        ttk.Button(self, text="新增…", width=7, command=self.add).grid(row=2, column=0, sticky="w")
        ttk.Button(self, text="移除", width=7, command=self.remove).grid(row=2, column=1, sticky="w")
        ttk.Button(self, text="開啟編輯", width=9, command=self.open_selected).grid(row=2, column=2, sticky="w")
        self.columnconfigure(3, weight=1)
        self.columnconfigure(0, weight=0)
        self.rowconfigure(1, weight=1)

    def add(self, path: str | None = None):
        paths = [path] if path else filedialog.askopenfilenames(filetypes=TXT_TYPES)
        for p in paths:
            if p and p not in self.items():
                self.lb.insert("end", p)

    def remove(self):
        for i in reversed(self.lb.curselection()):
            self.lb.delete(i)

    def open_selected(self):
        sel = self.lb.curselection()
        if sel:
            open_path(self.lb.get(sel[0]))

    def items(self) -> list[str]:
        return list(self.lb.get(0, "end"))

    def set_items(self, items):
        self.lb.delete(0, "end")
        for p in items:
            if os.path.exists(p):
                self.lb.insert("end", p)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("SRT 字幕整理工具")
        self.geometry("980x900")
        self.minsize(820, 720)
        self.busy = False
        self.items: list = []            # 最近一次預覽/執行提出的修改
        self.rejected: set[str] = set()  # 使用者取消勾選的修改 ID
        self.results: queue.Queue = queue.Queue()   # 背景執行緒 → 主執行緒
        self._dirty = False
        self._build()
        self._load_settings()
        self.v_in.trace_add("write", self._input_changed)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ------------------------------------------------------------------ UI
    def _build(self):
        style = ttk.Style(self)
        if "clam" in style.theme_names() and sys.platform.startswith("linux"):
            style.theme_use("clam")
        style.configure("Accent.TButton", font=("TkDefaultFont", 11, "bold"))

        root = ttk.Frame(self, padding=10)
        root.pack(fill="both", expand=True)
        root.columnconfigure(0, weight=1)

        # --- 檔案 ---
        f = ttk.LabelFrame(root, text="1. 字幕檔", padding=8)
        f.grid(row=0, column=0, sticky="ew")
        self._cfg = [f]
        f.columnconfigure(1, weight=1)
        self.v_in = tk.StringVar()
        self.v_out = tk.StringVar()
        ttk.Label(f, text="輸入 SRT").grid(row=0, column=0, sticky="w")
        ttk.Entry(f, textvariable=self.v_in).grid(row=0, column=1, sticky="ew", padx=6)
        ttk.Button(f, text="選擇…", command=self.pick_input).grid(row=0, column=2)
        ttk.Label(f, text="輸出 SRT").grid(row=1, column=0, sticky="w", pady=(4, 0))
        ttk.Entry(f, textvariable=self.v_out).grid(row=1, column=1, sticky="ew", padx=6, pady=(4, 0))
        ttk.Button(f, text="另存為…", command=self.pick_output).grid(row=1, column=2, pady=(4, 0))
        self.v_enc = tk.StringVar(value="auto")
        e = ttk.Frame(f)
        e.grid(row=2, column=1, sticky="w", padx=6, pady=(4, 0))
        ttk.Label(e, text="輸出編碼").pack(side="left")
        ttk.Combobox(e, textvariable=self.v_enc, width=10, state="readonly",
                     values=["auto", "utf-8", "utf-8-sig", "big5"]).pack(side="left", padx=4)
        ttk.Label(e, text="舊版 Windows 軟體顯示亂碼時，改選 utf-8-sig 或 big5",
                  foreground="#777").pack(side="left")

        # --- 詞典與取代 ---
        f = ttk.LabelFrame(root, text="2. 詞典與取代表（可省略）", padding=8)
        f.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        self._cfg.append(f)
        f.columnconfigure(0, weight=1)
        f.columnconfigure(1, weight=1)
        self.dicts = FileList(f, "自訂詞典", "人名、術語，每行「詞 詞頻」")
        self.dicts.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        self.repls = FileList(f, "取代表", "錯字對照，每行「錯誤 => 正確」")
        self.repls.grid(row=0, column=1, sticky="nsew")
        row = ttk.Frame(f)
        row.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        self.v_builtin = tk.BooleanVar(value=True)
        ttk.Checkbutton(row, text="使用內建台灣用詞詞典", variable=self.v_builtin).pack(side="left")
        ttk.Separator(row, orient="vertical").pack(side="left", fill="y", padx=10)
        ttk.Button(row, text="找建議詞", command=self.find_terms).pack(side="left")
        ttk.Button(row, text="找同音詞", command=self.find_homophones).pack(side="left", padx=(6, 0))
        self.v_fuzzy = tk.BooleanVar(value=True)
        ttk.Checkbutton(row, text="含近音", variable=self.v_fuzzy).pack(side="left", padx=(6, 0))

        # --- 選項 ---
        f = ttk.LabelFrame(root, text="3. 處理選項", padding=8)
        f.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        self._cfg.append(f)
        self.v_reseg = tk.BooleanVar(value=True)
        self.v_merge = tk.BooleanVar(value=True)
        self.v_split = tk.BooleanVar(value=False)
        self.v_split_n = tk.StringVar(value="20")
        self.v_timing = tk.BooleanVar(value=False)
        self.v_maxchars = tk.StringVar(value="18")
        self.v_wrap = tk.StringVar(value="0")
        self.v_gain = tk.StringVar(value="3.0")

        ttk.Checkbutton(f, text="修正切斷的詞（斷句修正）", variable=self.v_reseg).grid(row=0, column=0, sticky="w")
        ttk.Checkbutton(f, text="允許合併過短的字幕", variable=self.v_merge).grid(row=0, column=1, sticky="w", padx=(16, 0))
        g = ttk.Frame(f)
        g.grid(row=1, column=0, sticky="w", pady=(4, 0))
        ttk.Checkbutton(g, text="切分長字幕，超過", variable=self.v_split).pack(side="left")
        ttk.Spinbox(g, from_=10, to=60, width=4, textvariable=self.v_split_n).pack(side="left", padx=4)
        ttk.Label(g, text="字").pack(side="left")
        ttk.Checkbutton(f, text="修正時間軸（重疊、過快、過短）", variable=self.v_timing).grid(row=1, column=1, sticky="w", padx=(16, 0), pady=(4, 0))

        adv = ttk.Frame(f)
        adv.grid(row=2, column=0, columnspan=2, sticky="w", pady=(8, 0))
        ttk.Label(adv, text="每條理想長度").pack(side="left")
        ttk.Spinbox(adv, from_=8, to=40, width=4, textvariable=self.v_maxchars).pack(side="left", padx=(4, 14))
        ttk.Label(adv, text="折行長度（0=不折）").pack(side="left")
        ttk.Spinbox(adv, from_=0, to=40, width=4, textvariable=self.v_wrap).pack(side="left", padx=(4, 14))
        ttk.Label(adv, text="修改門檻（越大越保守）").pack(side="left")
        ttk.Spinbox(adv, from_=1.0, to=10.0, increment=0.5, width=5, textvariable=self.v_gain).pack(side="left", padx=4)

        # --- 執行 ---
        f = ttk.Frame(root)
        f.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        self.btn_preview = ttk.Button(f, text="預覽修改（不存檔）", command=lambda: self.run(dry=True))
        self.btn_preview.pack(side="left")
        self.btn_run = ttk.Button(f, text="執行並輸出", style="Accent.TButton", command=lambda: self.run(dry=False))
        self.btn_run.pack(side="left", padx=8)
        ttk.Button(f, text="開啟輸出資料夾", command=self.open_out_dir).pack(side="left")
        ttk.Button(f, text="儲存報告…", command=self.save_report).pack(side="left", padx=8)
        self.progress = ttk.Progressbar(f, mode="indeterminate", length=140)
        self.progress.pack(side="right")
        self.btn_fold = ttk.Button(f, text="▲ 收合設定", command=self.toggle_settings)
        self.btn_fold.pack(side="right", padx=8)

        # --- 結果：逐條確認 / 完整報告 ---
        self.nb = ttk.Notebook(root)
        self.nb.grid(row=4, column=0, sticky="nsew", pady=(8, 0))
        root.rowconfigure(4, weight=1)
        self._build_review(self.nb)
        f = ttk.Frame(self.nb, padding=4)
        self.nb.add(f, text="完整報告")
        self.txt = ScrolledText(f, wrap="word", height=14, font=("TkFixedFont", 10))
        self.txt.pack(fill="both", expand=True)
        self.txt.tag_configure("head", foreground="#0b5cad", font=("TkFixedFont", 10, "bold"))
        self.txt.tag_configure("old", foreground="#a33")
        self.txt.tag_configure("new", foreground="#287a28")
        self.txt.tag_configure("err", foreground="#c00")
        self.v_status = tk.StringVar(value="選擇字幕檔後，按「預覽修改」查看會改哪些地方。")
        ttk.Label(root, textvariable=self.v_status, foreground="#555").grid(row=5, column=0, sticky="w", pady=(4, 0))

    def toggle_settings(self, show: bool | None = None):
        """收合／展開上方的設定區，讓逐條確認清單有更多空間。"""
        hidden = not self._cfg[0].winfo_ismapped()
        show = hidden if show is None else show
        for f in self._cfg:
            f.grid() if show else f.grid_remove()
        self.btn_fold.configure(text="▲ 收合設定" if show else "▼ 展開設定")

    def _build_review(self, nb):
        f = ttk.Frame(nb, padding=4)
        nb.add(f, text="逐條確認")
        f.columnconfigure(0, weight=1)
        f.rowconfigure(1, weight=1)

        bar = ttk.Frame(f)
        bar.grid(row=0, column=0, sticky="ew")
        ttk.Label(bar, text="顯示").pack(side="left")
        self.v_filter = tk.StringVar(value="全部")
        cb = ttk.Combobox(bar, textvariable=self.v_filter, width=10, state="readonly",
                          values=["全部", "取代", "重新斷句", "合併", "跨字幕取代", "切分", "時間軸", "只看已略過"])
        cb.pack(side="left", padx=(4, 10))
        cb.bind("<<ComboboxSelected>>", lambda e: self.fill_tree())
        ttk.Button(bar, text="全部採用", command=lambda: self.set_all(True)).pack(side="left")
        ttk.Button(bar, text="全部略過", command=lambda: self.set_all(False)).pack(side="left", padx=4)
        ttk.Button(bar, text="重新預覽", command=lambda: self.run(dry=True)).pack(side="left", padx=(10, 0))
        ttk.Button(bar, text="匯入決定…", command=self.import_decisions).pack(side="right")
        ttk.Button(bar, text="匯出清單…", command=self.export_review).pack(side="right", padx=4)

        cols = ("ok", "kind", "idx", "time", "before", "after")
        tv = ttk.Treeview(f, columns=cols, show="headings", selectmode="browse")
        for c, t, w, st in (("ok", "採用", 46, False), ("kind", "類型", 80, False), ("idx", "序號", 82, False),
                            ("time", "時間", 104, False), ("before", "修改前", 300, True), ("after", "修改後", 300, True)):
            tv.heading(c, text=t)
            tv.column(c, width=w, stretch=st, anchor="center" if c in ("ok", "kind", "idx") else "w")
        tv.tag_configure("rej", foreground="#999")
        vs = ttk.Scrollbar(f, orient="vertical", command=tv.yview)
        tv.configure(yscrollcommand=vs.set)
        tv.grid(row=1, column=0, sticky="nsew", pady=(4, 0))
        vs.grid(row=1, column=1, sticky="ns", pady=(4, 0))
        tv.bind("<Button-1>", self._tree_click)
        tv.bind("<Double-Button-1>", lambda e: self.toggle_selected())
        tv.bind("<space>", lambda e: (self.toggle_selected(), "break")[1])
        tv.bind("<<TreeviewSelect>>", lambda e: self.show_detail())
        self.tree = tv

        self.detail = tk.Text(f, height=4, wrap="word", font=("TkDefaultFont", 10), relief="flat",
                              background=self.cget("background"))
        self.detail.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        self.detail.tag_configure("old", foreground="#a33")
        self.detail.tag_configure("new", foreground="#287a28")
        self.v_review = tk.StringVar(value="預覽後，所有修改會列在這裡。點「採用」欄或按空白鍵可取消／恢復該項。")
        ttk.Label(f, textvariable=self.v_review, foreground="#555").grid(row=3, column=0, columnspan=2, sticky="w")

    # ------------------------------------------------------------ 逐條確認
    def _shown(self, it) -> str:
        return it.replace("\n", "⏎").replace("|", " ｜ ")

    def fill_tree(self):
        tv = self.tree
        tv.delete(*tv.get_children())
        flt = self.v_filter.get()
        for i, it in enumerate(self.items):
            if flt == "只看已略過" and it.accepted:
                continue
            if flt not in ("全部", "只看已略過") and it.kind != flt:
                continue
            tv.insert("", "end", iid=str(i), values=self._row(it), tags=() if it.accepted else ("rej",))
        self.update_review_status()

    def _row(self, it):
        return ("✔" if it.accepted else "✘", it.kind, it.idx, it.time,
                self._shown(it.before), self._shown(it.after))

    def update_review_status(self):
        if not self.items:
            return
        n_no = sum(not it.accepted for it in self.items)
        msg = f"共 {len(self.items)} 項修改，採用 {len(self.items) - n_no} 項、略過 {n_no} 項。"
        if self._dirty:
            msg += "　已變更勾選：按「重新預覽」可看後續受影響的修改，或直接「執行並輸出」。"
        self.v_review.set(msg)

    def _set_item(self, i: int, ok: bool):
        it = self.items[i]
        if it.accepted == ok:
            return
        it.accepted = ok
        (self.rejected.discard if ok else self.rejected.add)(it.id)
        self._dirty = True
        if self.tree.exists(str(i)):
            self.tree.item(str(i), values=self._row(it), tags=() if ok else ("rej",))

    def _tree_click(self, e):
        if self.tree.identify_region(e.x, e.y) == "cell" and self.tree.identify_column(e.x) == "#1":
            row = self.tree.identify_row(e.y)
            if row:
                self._set_item(int(row), not self.items[int(row)].accepted)
                self.update_review_status()
                self.show_detail(int(row))

    def toggle_selected(self):
        sel = self.tree.selection()
        if sel:
            i = int(sel[0])
            self._set_item(i, not self.items[i].accepted)
            self.update_review_status()
            self.show_detail(i)

    def set_all(self, ok: bool):
        for row in self.tree.get_children():      # 只套用到目前顯示的項目
            self._set_item(int(row), ok)
        self.update_review_status()

    def show_detail(self, i: int | None = None):
        if i is None:
            sel = self.tree.selection()
            if not sel:
                return
            i = int(sel[0])
        it = self.items[i]
        d = self.detail
        d.configure(state="normal")
        d.delete("1.0", "end")
        d.insert("end", f"{it.kind}　#{it.idx}　{it.time}　ID {it.id}　"
                        f"{'採用' if it.accepted else '略過'}\n")
        d.insert("end", "原：" + it.before.replace("|", " ｜ ") + "\n", "old")
        d.insert("end", "新：" + it.after.replace("|", " ｜ "), "new")
        d.configure(state="disabled")

    def export_review(self):
        if not self.items:
            messagebox.showinfo("匯出清單", "請先按「預覽修改」。")
            return
        import srt_resegment as S
        base = os.path.splitext(self.v_in.get().strip())[0]
        p = filedialog.asksaveasfilename(defaultextension=".csv", filetypes=[("CSV", "*.csv")],
                                         initialfile=os.path.basename(base) + ".review.csv",
                                         initialdir=os.path.dirname(base) or None)
        if p:
            S.write_review_csv(self.items, p)
            self.v_status.set(f"已匯出修改清單：{p}（可用 Excel 編輯「採用」欄，再匯入）")

    def import_decisions(self):
        p = filedialog.askopenfilename(filetypes=[("CSV / 文字檔", "*.csv *.txt"), ("所有檔案", "*.*")])
        if not p:
            return
        import srt_resegment as S
        rej = S.load_decisions(p)
        # 匯入的檔案以它為準：檔案裡標 Y 的恢復採用、N 的略過
        for i, it in enumerate(self.items):
            self._set_item(i, it.id not in rej)
        self.rejected |= rej
        self.fill_tree()
        self.v_status.set(f"已匯入 {len(rej)} 項略過的修改：{p}")

    def _input_changed(self, *_):
        # 換了字幕檔，先前的勾選不再適用
        self.items, self.rejected, self._dirty = [], set(), False
        if hasattr(self, "tree"):
            self.tree.delete(*self.tree.get_children())
            self.v_review.set("預覽後，所有修改會列在這裡。點「採用」欄或按空白鍵可取消／恢復該項。")

    # ------------------------------------------------------------ 檔案選擇
    def pick_input(self):
        p = filedialog.askopenfilename(filetypes=SRT_TYPES)
        if p:
            self.v_in.set(p)
            base, _ = os.path.splitext(p)
            self.v_out.set(base + ".fixed.srt")

    def pick_output(self):
        init = self.v_out.get() or self.v_in.get()
        p = filedialog.asksaveasfilename(defaultextension=".srt", filetypes=SRT_TYPES,
                                         initialdir=os.path.dirname(init) if init else None,
                                         initialfile=os.path.basename(init) if init else None)
        if p:
            self.v_out.set(p)

    def open_out_dir(self):
        p = self.v_out.get() or self.v_in.get()
        if p:
            open_path(os.path.dirname(os.path.abspath(p)))

    def save_report(self):
        text = self.txt.get("1.0", "end").strip()
        if not text:
            return
        base = os.path.splitext(self.v_in.get())[0] if self.v_in.get() else "report"
        p = filedialog.asksaveasfilename(defaultextension=".txt", filetypes=TXT_TYPES,
                                         initialfile=os.path.basename(base) + ".changes.txt",
                                         initialdir=os.path.dirname(base) or None)
        if p:
            with open(p, "w", encoding="utf-8") as f:
                f.write(text + "\n")
            self.v_status.set(f"報告已儲存：{p}")

    # ------------------------------------------------------------ 參數
    def _num(self, var, name, cast=float):
        try:
            return cast(var.get())
        except ValueError:
            raise ValueError(f"「{name}」必須是數字")

    def build_args(self, dry: bool) -> list[str]:
        src = self.v_in.get().strip()
        if not src or not os.path.exists(src):
            raise ValueError("請先選擇存在的輸入 SRT 檔")
        args = [src]
        for d in self.dicts.items():
            args += ["--dict", d]
        for r in self.repls.items():
            args += ["--replace", r]
        if not self.v_builtin.get():
            args.append("--no-builtin-dict")
        if not self.v_reseg.get():
            args.append("--no-resegment")
        if not self.v_merge.get():
            args.append("--no-merge")
        if self.v_split.get():
            args += ["--split-chars", str(self._num(self.v_split_n, "切分長度"))]
        if self.v_timing.get():
            args.append("--fix-timing")
        args += ["--max-chars", str(self._num(self.v_maxchars, "每條理想長度")),
                 "--max-line", str(self._num(self.v_wrap, "折行長度")),
                 "--min-gain", str(self._num(self.v_gain, "修改門檻"))]
        args += ["--out-encoding", self.v_enc.get() or "auto"]
        if dry:
            args.append("--dry-run")
        else:
            out = self.v_out.get().strip()
            if not out:                       # 手動輸入路徑時沒有自動帶出輸出檔名
                out = os.path.splitext(src)[0] + ".fixed.srt"
                self.v_out.set(out)
            if same_file(out, src):
                raise ValueError("輸出檔不能和輸入檔相同，以免覆蓋原始字幕")
            args += ["-o", out]
        return args

    # ------------------------------------------------------------ 執行
    def _start(self, args: list[str], label: str, on_done=None, review: bool = False):
        if self.busy:
            return
        self.busy = True
        for b in (self.btn_preview, self.btn_run):
            b.state(["disabled"])
        self.progress.start(12)
        self.v_status.set(f"{label}中…（第一次執行要載入詞典，約需數秒）")
        self.txt.delete("1.0", "end")
        rejected = set(self.rejected)

        def work():
            buf = io.StringIO()
            ok = True
            result = None
            try:
                import srt_resegment as S
                with redirect_stdout(buf), redirect_stderr(buf):
                    result = S.main(args, rejected=rejected)
            except SystemExit as e:
                ok = e.code in (None, 0)
                if isinstance(e.code, str):
                    buf.write("\n" + e.code + "\n")
            except Exception:
                ok = False
                buf.write("\n發生錯誤：\n" + traceback.format_exc())
            # tkinter 不是執行緒安全的：結果放進佇列，由主執行緒輪詢取出
            self.results.put((buf.getvalue(), ok, label, on_done, result if review else None))

        threading.Thread(target=work, daemon=True).start()
        self.after(150, self._poll)

    def _poll(self):
        try:
            text, ok, label, on_done, result = self.results.get_nowait()
        except queue.Empty:
            self.after(150, self._poll)
            return
        self._finish(text, ok, label, on_done, result)

    def _finish(self, text: str, ok: bool, label: str, on_done, result=None):
        self.busy = False
        self.progress.stop()
        for b in (self.btn_preview, self.btn_run):
            b.state(["!disabled"])
        self.show_report(text, ok)
        if ok and result is not None:
            self.items = list(result.items)
            self._dirty = False
            self.fill_tree()
            self.nb.select(0)
        elif not ok:
            self.nb.select(1)
        if ok:
            lines = text.splitlines()
            key = {"找建議詞": "=== 建議詞", "找同音詞": "=== 同音詞"}.get(label, "共 ")
            summary = next((l.strip("= ") for l in reversed(lines) if l.startswith(key)), "")
            self.v_status.set(f"{label}完成。{summary}")
            if on_done:
                on_done()
        else:
            self.v_status.set(f"{label}失敗，請看結果區的錯誤訊息。")

    def show_report(self, text: str, ok: bool = True):
        self.txt.delete("1.0", "end")
        for line in text.splitlines():
            tag = ()
            s = line.lstrip()
            if s.startswith("===") or s.startswith("["):
                tag = ("head",)
            elif s.startswith("原："):
                tag = ("old",)
            elif s.startswith("新：") or s.startswith("→"):
                tag = ("new",)
            elif not ok and ("錯誤" in s or "Error" in s):
                tag = ("err",)
            self.txt.insert("end", line + "\n", tag)
        self.txt.see("1.0")

    def run(self, dry: bool):
        try:
            args = self.build_args(dry)
        except ValueError as e:
            messagebox.showwarning("無法執行", str(e))
            return
        if not dry and os.path.exists(self.v_out.get().strip()):
            if not messagebox.askyesno("覆蓋檔案", f"輸出檔已存在，要覆蓋嗎？\n{self.v_out.get()}"):
                return
        if not dry and self.rejected:
            self.v_status.set(f"將略過 {len(self.rejected)} 項取消勾選的修改…")
        self._save_settings()

        def done():
            skip = f"（略過 {sum(not it.accepted for it in self.items)} 項）" if self.rejected else ""
            if not dry and messagebox.askyesno("完成", f"已輸出{skip}：\n{self.v_out.get()}\n\n要開啟輸出資料夾嗎？"):
                self.open_out_dir()

        self._start(args, "預覽" if dry else "處理", done, review=True)

    def _side_file(self, suffix: str) -> str:
        return os.path.splitext(self.v_in.get().strip())[0] + suffix

    def find_terms(self):
        try:
            args = self.build_args(dry=True)
        except ValueError as e:
            messagebox.showwarning("無法執行", str(e))
            return
        out = self._side_file(".terms.txt")
        args += ["--no-resegment", "--suggest-terms", out]

        def done():
            if messagebox.askyesno(
                    "建議詞",
                    f"已產生建議詞：\n{out}\n\n請打開檔案，刪掉不是詞的行後存檔。\n"
                    "要現在開啟，並加入「自訂詞典」清單嗎？"):
                self.dicts.add(out)
                open_path(out)

        self._start(args, "找建議詞", done)

    def find_homophones(self):
        try:
            args = self.build_args(dry=True)
        except ValueError as e:
            messagebox.showwarning("無法執行", str(e))
            return
        out = self._side_file(".homophones.txt")
        args += ["--no-resegment", "--homophones", out]
        if self.v_fuzzy.get():
            args.append("--homophones-fuzzy")

        def done():
            if messagebox.askyesno(
                    "同音詞",
                    f"已產生同音詞清單：\n{out}\n\n"
                    "每一行預設都有「# 」不會生效。確認要統一的寫法後，\n"
                    "刪掉該行的「# 」並把箭頭右邊改成正確寫法，存檔。\n\n"
                    "要現在開啟，並加入「取代表」清單嗎？"):
                self.repls.add(out)
                open_path(out)

        self._start(args, "找同音詞", done)

    # ------------------------------------------------------------ 設定
    def _settings(self) -> dict:
        return {
            "dicts": self.dicts.items(), "repls": self.repls.items(),
            "builtin": self.v_builtin.get(), "fuzzy": self.v_fuzzy.get(),
            "reseg": self.v_reseg.get(), "merge": self.v_merge.get(),
            "split": self.v_split.get(), "split_n": self.v_split_n.get(),
            "timing": self.v_timing.get(), "maxchars": self.v_maxchars.get(),
            "wrap": self.v_wrap.get(), "gain": self.v_gain.get(), "enc": self.v_enc.get(),
            "last_dir": os.path.dirname(self.v_in.get()),
        }

    def _save_settings(self):
        try:
            with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
                json.dump(self._settings(), f, ensure_ascii=False, indent=1)
        except OSError:
            pass

    def _load_settings(self):
        try:
            with open(SETTINGS_FILE, encoding="utf-8") as f:
                s = json.load(f)
        except (OSError, ValueError):
            return
        self.dicts.set_items(s.get("dicts", []))
        self.repls.set_items(s.get("repls", []))
        for var, key in ((self.v_builtin, "builtin"), (self.v_fuzzy, "fuzzy"), (self.v_reseg, "reseg"),
                         (self.v_merge, "merge"), (self.v_split, "split"), (self.v_timing, "timing")):
            if key in s:
                var.set(bool(s[key]))
        for var, key in ((self.v_split_n, "split_n"), (self.v_maxchars, "maxchars"),
                         (self.v_wrap, "wrap"), (self.v_gain, "gain"), (self.v_enc, "enc")):
            if key in s:
                var.set(str(s[key]))

    def _on_close(self):
        if self.busy and not messagebox.askyesno("處理中", "仍在處理中，確定要關閉嗎？"):
            return
        self._save_settings()
        self.destroy()


def check_deps() -> bool:
    missing = []
    for mod, pkg in (("jieba", "jieba"), ("opencc", "opencc-python-reimplemented"), ("pypinyin", "pypinyin")):
        try:
            __import__(mod)
        except ImportError:
            missing.append(pkg)
    if missing:
        r = tk.Tk()
        r.withdraw()
        messagebox.showerror("缺少套件", "請先安裝需要的套件，在命令列執行：\n\n"
                             f"pip install {' '.join(missing)}\n\n或：pip install -r requirements.txt")
        r.destroy()
        return False
    return True


def main():
    if not check_deps():
        return
    app = App()
    if len(sys.argv) > 1 and os.path.exists(sys.argv[1]):   # 可把 SRT 拖到 run_gui 圖示上開啟
        app.v_in.set(sys.argv[1])
        app.v_out.set(os.path.splitext(sys.argv[1])[0] + ".fixed.srt")
    app.mainloop()


if __name__ == "__main__":
    main()
