import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import srt_resegment as S  # noqa: E402

SEG = S.Segmenter(main_dict=None)


def srt(*cues):
    out = []
    for i, (a, b, text) in enumerate(cues, 1):
        out.append(f"{i}\n00:00:{a:06.3f} --> 00:00:{b:06.3f}\n{text}\n".replace(".", ","))
    return "\n".join(out)


def run(content, **kw):
    cues = S.parse_srt(content)
    rs = S.Resegmenter(SEG, S.Params(**kw))
    cues, ch = rs.run(cues)
    cues, sp = rs.split_long(cues)
    return cues, ch, sp


def texts(cues):
    return [c.text for c in cues]


def test_broken_word_rejoined():
    cues, ch, _ = run(srt((1, 3, "我們明天要去台"), (3, 5, "北看展覽")))
    assert "台北" in "".join(texts(cues)).replace(" ", "")
    assert not any(t.endswith("台") for t in texts(cues))
    assert len(ch) == 1


def test_particle_moves_back():
    cues, _, _ = run(srt((1, 3, "他說他已經吃飽"), (3, 5, "了所以不用等他")))
    assert texts(cues) == ["他說他已經吃飽了", "所以不用等他"]


def test_natural_boundary_untouched():
    cues, ch, _ = run(srt((1, 3, "今天天氣很好"), (3, 5, "人很多")))
    assert ch == []


def test_repeated_char_not_joined():
    cues, ch, _ = run(srt((1, 3, "就他們會拿麥一起來自己講"), (3, 5, "講完之後我再接")))
    assert ch == []


def test_numbers_not_glued():
    cues, ch, _ = run(srt((1, 3, "的再現率是95"), (3, 5, "97所以chromosome")))
    assert ch == [] and texts(cues) == ["的再現率是95", "97所以chromosome"]


def test_dialogue_kept():
    cues, ch, _ = run(srt((1, 3, "- 你吃飽了嗎\n- 我吃飽"), (3, 5, "了不起的成就")))
    assert ch == []
    assert cues[0].lines == ["- 你吃飽了嗎", "- 我吃飽"]


def test_tags_preserved():
    cues, ch, _ = run(srt((1, 3, "<i>我們明天要去台</i>"), (3, 5, "<i>北看展覽</i>")))
    out = S.write_srt(cues, 0, SEG)
    assert "<i>台北看展覽</i>" in out or "<i>我們明天要去台北</i>" in out


def test_unmodified_multiline_verbatim():
    cues, _, _ = run(srt((1, 3, "第一行\n第二行"), (5, 7, "別的句子")))
    assert "第一行\n第二行" in S.write_srt(cues, 0, SEG)


def test_split_long():
    cues, _, sp = run(srt((1, 5, "以嘉惠病患 接下來我們將邀請今日特別蒞臨的貴賓")), split_chars=16)
    assert len(sp) >= 1 and all(S.vis_len(c.text) <= 16 for c in cues)
    assert texts(cues)[0] == "以嘉惠病患"
    assert cues[0].end == cues[1].start


def test_replacements(tmp_path):
    f = tmp_path / "r.txt"
    f.write_text("mosaism => mosaicism\nAI => 人工智慧\n", encoding="utf-8")
    rules = S.load_replacements(str(f))
    cues = S.parse_srt(srt((1, 3, "low grade mosaism"), (3, 5, "AIR 和 AI")))
    S.apply_replacements(cues, rules)
    assert texts(cues) == ["low grade mosaicism", "AIR 和 人工智慧"]


def test_timing_cluster_spread():
    cues = S.parse_srt(srt((1, 2, "前一句"), (50, 50.1, "歡迎今日所有的貴賓來參與"),
                           (50.1, 50.2, "由宜孕醫療"), (50.3, 53, "下一句話在這裡")))
    tp = S.TimingParams()
    assert len(S.check_timing(cues, tp)) >= 2
    S.fix_timing(cues, tp)
    assert S.check_timing(cues, tp) == []
    assert all(a.end <= b.start for a, b in zip(cues, cues[1:]))
    assert cues[0].end == 2000 and cues[3].start == 50300


def test_suggest_terms_finds_names():
    filler = ["這是一段很普通的開場白", "大家好歡迎來到今天的研討會", "我們先看一下這張圖表",
              "接下來討論臨床上的結果", "謝謝各位的耐心聆聽", "那今天的天氣非常好"] * 6
    lines = filler + ["今天請到亞斯提的專家", "所以亞斯提在實驗中", "我們用亞斯提做研究",
                      "那個亞斯提很有效", "如果吃亞斯提就會好", "醫師說亞斯提比較強"]
    cues = S.parse_srt(srt(*[(i, i + 1, t) for i, t in enumerate(lines)]))
    terms = [w for w, *_ in S.suggest_terms(cues, SEG, min_count=3)]
    assert "亞斯提" in terms


def test_replace_across_boundary(tmp_path):
    f = tmp_path / "r.txt"
    f.write_text("移運 => 宜蘊\n", encoding="utf-8")
    rules = S.load_replacements(str(f))
    cues = S.parse_srt(srt((1, 3, "我是臺北移"), (3, 6, "運生殖中心的醫師")))
    assert S.apply_replacements(cues, rules) == []          # 單條字幕內找不到
    log = S.apply_replacements_across(cues, rules)
    assert len(log) == 1
    assert texts(cues) == ["我是臺北宜蘊", "生殖中心的醫師"]
    assert cues[0].end == cues[1].start and 3000 <= cues[0].end < 6000


def test_builtin_dict_taida():
    seg = S.Segmenter([os.path.join(os.path.dirname(__file__), "..", "tw_dict.txt")])
    rs = S.Resegmenter(seg, S.Params())
    a = S.make_cue(0, 2000, ["我們結合我們臺"])
    b = S.make_cue(2000, 4000, ["大生物科技研究所胚胎學"])
    na, nb = rs.fix_pair(a, b)
    assert "臺大" in nb or "臺大" in na


def test_homophones():
    filler = ["這是一段很普通的開場白", "大家好歡迎來到今天的研討會", "我們先看一下這張圖表",
              "接下來討論臨床上的結果", "謝謝各位的耐心聆聽", "那今天的天氣非常好"] * 6
    lines = filler + ["今天請到許佩陽的專家", "所以許佩陽在實驗中", "我們跟許佩陽做研究",
                      "那個許佩陽很有經驗", "如果問許培陽就知道", "醫師說許培陽比較強"]
    cues = S.parse_srt(srt(*[(i, i + 1, t) for i, t in enumerate(lines)]))
    groups = S.find_homophones(cues, SEG, min_count=3)
    flat = [{w for w, _ in g} for g in groups]
    assert any({"許佩陽", "許培陽"} <= g for g in flat)


# ---- 回歸測試：程式碼檢查時找到的問題 ----
def test_parse_without_blank_lines():
    cues = S.parse_srt("1\n00:00:01,000 --> 00:00:02,000\n第一句\n2\n00:00:02,000 --> 00:00:03,000\n第二句\n")
    assert texts(cues) == ["第一句", "第二句"]


def test_parse_numeric_text_kept():
    cues = S.parse_srt("1\n00:00:01,000 --> 00:00:02,000\n2024\n\n2\n00:00:02,000 --> 00:00:03,000\n好\n")
    assert texts(cues) == ["2024", "好"]


def test_empty_cue_dropped(tmp_path):
    f = tmp_path / "r.txt"
    f.write_text("嗯 => \n", encoding="utf-8")
    cues = S.parse_srt(srt((1, 2, "嗯"), (2, 3, "好")))
    S.apply_replacements(cues, S.load_replacements(str(f)))
    out = S.write_srt(cues, 0, SEG)
    assert out.startswith("1\n00:00:02,000") and len(S.parse_srt(out)) == 1


def test_no_move_between_different_tags():
    cues, ch, _ = run(srt((1, 3, "<i>我們明天要去台</i>"), (3, 5, "北看展覽")))
    assert ch == []


def test_out_of_order_times_untouched():
    rs = S.Resegmenter(SEG, S.Params())
    a = S.make_cue(5000, 6000, ["好那我們今天要來介紹的"])
    b = S.make_cue(3000, 7000, ["了所以"])
    assert rs.fix_pair(a, b) is None


def test_replacement_keeps_line_breaks_and_tags(tmp_path):
    f = tmp_path / "r.txt"
    f.write_text("mosaism => mosaicism\ni => X\n", encoding="utf-8")
    rules = S.load_replacements(str(f))
    cues = S.parse_srt(srt((1, 3, "第一行 mosaism\n第二行"), (3, 5, "前面<i>mosaism</i>後面")))
    S.apply_replacements(cues, rules)
    out = S.write_srt(cues, 0, SEG)
    assert "第一行 mosaicism\n第二行" in out
    assert "前面<i>mosaicism</i>後面" in out          # <i> 標籤沒被「i => X」換掉
    assert cues[1].text == "前面<i>mosaicism</i>後面"


def test_replacement_across_line_break(tmp_path):
    f = tmp_path / "r.txt"
    f.write_text("移運 => 宜蘊\n", encoding="utf-8")
    cues = S.parse_srt(srt((1, 3, "臺北移\n運生殖中心")))
    S.apply_replacements(cues, S.load_replacements(str(f)))
    assert cues[0].text == "臺北宜蘊生殖中心"


def test_utf16_without_bom(tmp_path):
    f = tmp_path / "u.srt"
    f.write_bytes("1\n00:00:01,000 --> 00:00:03,000\n測試\n".encode("utf-16-le"))
    text, enc = S.read_text(str(f), None)
    assert enc == "utf-16-le" and texts(S.parse_srt(text)) == ["測試"]


def test_cli_refuses_overwriting_input(tmp_path):
    f = tmp_path / "a.srt"
    content = srt((1, 3, "我們明天要去台"), (3, 5, "北看展覽"))
    f.write_text(content, encoding="utf-8")
    import pytest
    with pytest.raises(SystemExit):
        S.main([str(f), "-o", str(f)])
    assert f.read_text(encoding="utf-8") == content


def test_bom_preserved(tmp_path):
    f = tmp_path / "a.srt"
    f.write_bytes(b"\xef\xbb\xbf" + srt((1, 3, "我們明天要去台"), (3, 5, "北看展覽")).encode())
    out = tmp_path / "b.srt"
    S.main([str(f), "-o", str(out)])
    assert out.read_bytes().startswith(b"\xef\xbb\xbf")


# ---- 回歸測試：第二次檢查 ----
def _rules(tmp_path, text):
    f = tmp_path / "r.txt"
    f.write_text(text, encoding="utf-8")
    return S.load_replacements(str(f))


def test_replacement_not_applied_twice(tmp_path):
    cues = S.parse_srt(srt((1, 3, "我在臺大工作"), (3, 5, "第一行臺大\n第二行")))
    S.apply_replacements(cues, _rules(tmp_path, "臺大 => 臺大醫院\n"))
    assert texts(cues) == ["我在臺大醫院工作", "第一行臺大醫院第二行"]
    assert "第一行臺大醫院\n第二行" in S.write_srt(cues, 0, SEG)


def test_replacements_do_not_chain(tmp_path):
    cues = S.parse_srt(srt((1, 3, "宜孕醫療和移運")))
    S.apply_replacements(cues, _rules(tmp_path, "宜孕 => 移運\n移運 => 宜蘊\n"))
    assert texts(cues) == ["移運醫療和宜蘊"]


def test_longest_match_wins(tmp_path):
    cues = S.parse_srt(srt((1, 3, "臺大醫院")))
    S.apply_replacements(cues, _rules(tmp_path, "臺大 => X\n臺大醫院 => Y\n"))
    assert texts(cues) == ["Y"]


def test_timing_ignores_tags():
    c = S.make_cue(0, 1000, ['前面<font color="#ffff00">重點</font>後面'])
    assert S.timing_len(c.text) == 6


def test_timing_report_uses_original_index():
    cues, _, _ = run(srt((1, 3, "他說他已經吃飽"), (3, 5, "了所以不用等他"), (5, 5.1, "好")))
    w = S.check_timing(cues, S.TimingParams())
    assert w[0][0] == "3"


def test_long_duration_warning():
    w = S.check_timing(S.parse_srt(srt((1, 20, "好"))), S.TimingParams())
    assert w and w[0][2] == "過長"


def test_bad_encoding_message(tmp_path):
    import pytest
    f = tmp_path / "a.srt"
    f.write_text(srt((1, 3, "測試")), encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        S.main([str(f), "--encoding", "big-5x", "--dry-run"])
    assert "編碼" in str(e.value.code)


def test_out_encoding_big5(tmp_path):
    f = tmp_path / "a.srt"
    f.write_text(srt((1, 3, "我們明天要去台"), (3, 5, "北看展覽")), encoding="utf-8")
    out = tmp_path / "b.srt"
    S.main([str(f), "-o", str(out), "--out-encoding", "big5"])
    assert "台北" in out.read_bytes().decode("big5")


# ---- 逐條確認 ----
def _demo_srt(tmp_path):
    f = tmp_path / "a.srt"
    f.write_text(srt((1, 3, "我們明天要去台"), (3, 5, "北看展覽"),
                     (5, 7, "他說他已經吃飽"), (7, 9, "了所以不用等他")), encoding="utf-8")
    return f


def test_review_items_have_stable_ids(tmp_path):
    f = _demo_srt(tmp_path)
    r1 = S.main([str(f), "--dry-run"])
    r2 = S.main([str(f), "--dry-run"])
    assert [i.id for i in r1.items] == [i.id for i in r2.items]
    assert len(r1.items) == 2 and all(i.accepted for i in r1.items)


def test_rejected_change_is_skipped(tmp_path):
    f = _demo_srt(tmp_path)
    r1 = S.main([str(f), "--dry-run"])
    skip = r1.items[0].id
    r2 = S.main([str(f), "--dry-run"], rejected={skip})
    assert [i.accepted for i in r2.items] == [False, True]
    assert texts(r2.cues) == ["我們明天要去台", "北看展覽", "他說他已經吃飽了", "所以不用等他"]


def test_review_csv_roundtrip(tmp_path):
    import csv
    f = _demo_srt(tmp_path)
    rc = tmp_path / "review.csv"
    S.main([str(f), "--dry-run", "--review-csv", str(rc)])
    rows = list(csv.reader(rc.open(encoding="utf-8-sig")))
    assert rows[0][:2] == ["採用", "ID"] and len(rows) == 3
    rows[2][0] = "N"                                      # 略過第二項
    csv.writer((tmp_path / "edit.csv").open("w", encoding="utf-8-sig", newline="")).writerows(rows)
    out = tmp_path / "out.srt"
    r = S.main([str(f), "-o", str(out), "--decisions", str(tmp_path / "edit.csv")])
    assert texts(r.cues)[2:] == ["他說他已經吃飽", "了所以不用等他"]
    assert "台北" in "".join(texts(r.cues))


def test_decisions_plain_id_list(tmp_path):
    p = tmp_path / "ids.txt"
    p.write_text("# 要略過的\nabcdef12\n0123abcd\n", encoding="utf-8")
    assert S.load_decisions(str(p)) == {"abcdef12", "0123abcd"}


def test_rejected_replacement_not_counted(tmp_path):
    rules = _rules(tmp_path, "mosaism => mosaicism\n")
    cues = S.parse_srt(srt((1, 3, "low mosaism"), (3, 5, "high mosaism")))
    rv = S.Review()
    S.apply_replacements([c.copy() for c in cues], rules, rv)
    skip = rv.items[0].id
    for r in rules:
        r.count = 0
    rv2 = S.Review({skip})
    S.apply_replacements(cues, rules, rv2)
    assert texts(cues) == ["low mosaism", "high mosaicism"] and rules[0].count == 1


# ---- 依文意斷句：連接詞、方位詞、小數 ----
def test_trailing_connective_moves_to_next():
    cues, ch, _ = run(srt((1, 3, "黃秘書長一起來主持這個session那我們"), (3, 5, "論壇第一個主題邀請到的是")))
    assert texts(cues) == ["黃秘書長一起來主持這個session", "那我們論壇第一個主題邀請到的是"]


def test_sentence_final_de_kept_before_connective():
    cues, _, _ = run(srt((1, 3, "他們在那時候是很準確的那"), (3, 5, "他們在所謂的情況")))
    assert texts(cues) == ["他們在那時候是很準確的", "那他們在所謂的情況"]


def test_connective_alone_not_moved_out():
    cues, ch, _ = run(srt((1, 3, "所以"), (3, 5, "我們今天要討論")))
    assert ch == [] or texts(cues)[0] != ""


def test_adverb_namo_not_treated_as_connective():
    cues, ch, _ = run(srt((1, 3, "我們知道它背後不是那麼"), (3, 5, "簡單的變化")))
    assert texts(cues)[0].endswith("那麼")


def test_localizer_moves_back():
    cues, _, _ = run(srt((1, 3, "finding在臨床"), (3, 5, "上我們帶來的困境")))
    assert texts(cues) == ["finding在臨床上", "我們帶來的困境"]


def test_broken_decimal_rejoined():
    cues, _, _ = run("1\n00:00:01,000 --> 00:00:03,000\n上面Q22.1到34.\n\n"
                     "2\n00:00:03,000 --> 00:00:05,000\n3有一個duplication\n")
    assert texts(cues) == ["上面Q22.1到34.3", "有一個duplication"]
