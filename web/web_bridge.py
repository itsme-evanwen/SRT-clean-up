"""網頁版與 srt_resegment 之間的橋接：在 Pyodide（瀏覽器中的 Python）裡執行。"""
import contextlib
import dataclasses
import io
import json
import traceback

import srt_resegment as S


def run(argv_json: str, rejected_json: str) -> str:
    """執行一次處理，回傳 JSON：ok、log（畫面輸出）、report、items（逐條確認清單）。"""
    argv = json.loads(argv_json)
    rejected = set(json.loads(rejected_json))
    buf = io.StringIO()
    ok, res = True, None
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            res = S.main(argv, rejected=rejected)
    except SystemExit as e:
        ok = e.code in (None, 0)
        if isinstance(e.code, str):
            buf.write("\n" + e.code + "\n")
    except Exception:
        ok = False
        buf.write("\n發生錯誤：\n" + traceback.format_exc())
    return json.dumps({
        "ok": ok,
        "log": buf.getvalue(),
        "report": res.report if res else "",
        "items": [dataclasses.asdict(i) for i in res.items] if res else [],
    }, ensure_ascii=False)


def decisions(path: str) -> str:
    """讀取匯入的 CSV / ID 清單，回傳要略過的 ID。"""
    return json.dumps(sorted(S.load_decisions(path)))


def warm_up() -> str:
    """預先載入分詞詞典（第一次需要數秒），讓第一次預覽快一點。"""
    import jieba
    t = jieba.Tokenizer()
    t.initialize()
    return "ok"
