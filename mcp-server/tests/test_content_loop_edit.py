"""M5 add-video-edit-loop（纯函数层，无 ffmpeg）：normalize / detect / cuts / captions / EDL / 守卫。"""

import copy

import pytest

from mcp_server.content_loop import edit

# 公共逐字稿（6.0s：0.8s 头静音 + 嗯 0.3s + 1.0s 中间静音 + 1.1s 尾静音）
WORDS = [
    ("大家", 0.8, 1.0), ("好", 1.0, 1.2), ("嗯", 1.2, 1.5), ("今天", 1.5, 1.9),
    ("讲", 1.9, 2.1), ("一个", 2.1, 2.4), ("技巧", 2.4, 2.8),
    ("第一", 3.8, 4.1), ("先", 4.1, 4.3), ("看", 4.3, 4.5), ("这里", 4.5, 4.9),
]


def _transcript():
    return {"duration": 6.0, "words": [{"text": t, "start": s, "end": e} for t, s, e in WORDS]}


def _w(text, start, end):
    return {"text": text, "start": start, "end": end}


# ── clean_text ────────────────────────────────────────────────────────────────


def test_clean_text():
    assert edit.clean_text("嗯。") == "嗯"
    assert edit.clean_text("  你好，世界  ") == "你好，世界"
    assert edit.clean_text("“嗯…”") == "嗯"
    assert edit.clean_text("") == ""
    assert edit.clean_text("。").strip() == ""


# ── normalize_transcript ──────────────────────────────────────────────────────


def test_normalize_sorts_words_and_defaults_duration():
    t = {"words": [_w("b", 2.0, 2.5), _w("a", 0.5, 1.0)]}
    n = edit.normalize_transcript(t)
    assert [w["text"] for w in n["words"]] == ["a", "b"]
    assert n["duration"] == 2.5
    assert n["silences"] == []


def test_normalize_accepts_json_string():
    import json
    n = edit.normalize_transcript(json.dumps(_transcript()))
    assert n["duration"] == 6.0 and len(n["words"]) == 11


@pytest.mark.parametrize("bad,code", [
    ([], "transcript_not_object"),
    ("[1, 2]", "transcript_not_object"),
    ("not json", "transcript_not_object"),
    (123, "transcript_not_object"),
    ({"words": []}, "words_empty"),
    ({}, "words_empty"),
    ({"words": [{"text": "a", "start": 0}]}, "word_invalid"),
    ({"words": [_w("a", 1.0, 0.5)]}, "word_invalid"),
    ({"words": [_w("a", "0", 1.0)]}, "word_invalid"),
    ({"duration": 1.0, "words": [_w("a", 0.0, 2.0)]}, "duration_lt_words"),
])
def test_normalize_errors(bad, code):
    with pytest.raises(ValueError) as exc:
        edit.normalize_transcript(bad)
    assert str(exc.value) == code


def test_normalize_explicit_silences_clipped_and_passthrough():
    t = _transcript()
    t["silences"] = [{"start": -2, "end": 0.5}, {"start": 5.5, "end": 9}]
    t["fps"] = 30
    t["size"] = [320, 240]
    n = edit.normalize_transcript(t)
    assert n["silences"] == [{"start": 0.0, "end": 0.5}, {"start": 5.5, "end": 6.0}]
    assert n["fps"] == 30 and n["size"] == [320, 240]


# ── detect_silences / detect_fillers ──────────────────────────────────────────


def test_detect_silences_gaps():
    words = [_w("a", 0.0, 1.0), _w("b", 1.8, 2.0)]
    s = edit.detect_silences(words, 3.0)
    assert s == [{"start": 1.0, "end": 1.8}, {"start": 2.0, "end": 3.0}]
    # 0.3s 间隙、0.2s 尾部 → 不检出
    assert edit.detect_silences([_w("a", 0.0, 1.0), _w("b", 1.3, 2.0)], 2.2) == []
    # 头部 ≥0.6 检出
    assert edit.detect_silences([_w("a", 0.8, 1.0)], 1.2) == [{"start": 0.0, "end": 0.8}]


def test_detect_silences_explicit_always_included():
    words = [_w("a", 0.0, 1.0)]
    s = edit.detect_silences(words, 1.0, explicit=[{"start": 0.2, "end": 0.4}])
    assert {"start": 0.2, "end": 0.4} in s
    assert s == sorted(s, key=lambda x: x["start"])


def test_detect_fillers():
    words = [_w("嗯", 1.2, 1.5), _w("嗯嗯", 1.5, 1.8), _w("啊。", 1.8, 2.0),
             _w("你好", 2.0, 2.4), _w("额", 2.4, 2.6), _w("，", 2.6, 2.7)]
    hits = edit.detect_fillers(words)
    assert [h["reason"] for h in hits] == ["filler:嗯", "filler:嗯嗯", "filler:啊", "filler:额"]
    assert hits[0]["start"] == 1.2 and hits[0]["end"] == 1.5


# ── build_cuts ────────────────────────────────────────────────────────────────


def test_build_cuts_full_coverage():
    n = edit.normalize_transcript(_transcript())
    deletes = (edit.detect_silences(n["words"], n["duration"])
               + edit.detect_fillers(n["words"]))
    cuts = edit.build_cuts(n["words"], deletes, n["duration"])
    assert cuts[0]["start"] == 0.0 and cuts[-1]["end"] == 6.0
    for prev, nxt in zip(cuts, cuts[1:]):
        assert prev["end"] == nxt["start"]
    assert len(cuts) == 7
    keeps = [c for c in cuts if c["keep"]]
    assert keeps[0]["reason"] == "hook"
    assert all(c["reason"] == "speech" for c in keeps[1:])
    assert [c["reason"] for c in cuts if not c["keep"]] == [
        "silence", "filler:嗯", "silence", "silence"]
    assert edit.kept_duration(cuts) == 2.8


def test_build_cuts_merges_adjacent_deletes():
    words = [_w("a", 0.0, 0.5), _w("b", 1.0, 1.5), _w("c", 2.5, 3.0)]
    deletes = [{"start": 0.5, "end": 1.0, "reason": "filler:嗯"},
               {"start": 1.0, "end": 1.0005, "reason": "silence"},
               {"start": 1.5, "end": 2.5, "reason": "silence"}]
    cuts = edit.build_cuts(words, deletes, 3.0)
    del_cuts = [c for c in cuts if not c["keep"]]
    assert del_cuts[0] == {"start": 0.5, "end": 1.0, "reason": "filler:嗯", "keep": False}
    assert any(c["start"] == 1.5 and c["end"] == 2.5 for c in del_cuts)


# ── apply_target_duration ────────────────────────────────────────────────────


def test_apply_target_duration_none_and_invalid():
    cuts = edit.edit_plan(_transcript())["cuts"]
    assert edit.apply_target_duration(cuts, None) is cuts
    with pytest.raises(ValueError) as exc:
        edit.apply_target_duration(cuts, 0)
    assert str(exc.value) == "target_duration_invalid"
    assert edit.apply_target_duration(cuts, 99) is cuts


def test_apply_target_duration_truncates():
    cuts = [
        {"start": 0.0, "end": 1.0, "reason": "hook", "keep": True},
        {"start": 1.0, "end": 2.0, "reason": "silence", "keep": False},
        {"start": 2.0, "end": 3.0, "reason": "speech", "keep": True},
        {"start": 3.0, "end": 4.0, "reason": "speech", "keep": True},
    ]
    out = edit.apply_target_duration(cuts, 1.5)
    assert edit.kept_duration(out) == 1.5
    assert out == [
        {"start": 0.0, "end": 1.0, "reason": "hook", "keep": True},
        {"start": 1.0, "end": 2.0, "reason": "silence", "keep": False},
        {"start": 2.0, "end": 2.5, "reason": "speech", "keep": True},
        {"start": 2.5, "end": 4.0, "reason": "over_target", "keep": False},
    ]


def test_apply_target_duration_on_plan():
    edl = edit.edit_plan(_transcript(), target_duration=2.0)
    assert abs(edit.kept_duration(edl["cuts"]) - 2.0) <= 0.001
    keeps = [c for c in edl["cuts"] if c["keep"]]
    assert keeps == [
        {"start": 0.8, "end": 1.2, "reason": "hook", "keep": True},
        {"start": 1.5, "end": 2.8, "reason": "speech", "keep": True},
        {"start": 3.8, "end": 4.1, "reason": "speech", "keep": True},
    ]
    after = [c for c in edl["cuts"] if not c["keep"] and c["reason"] == "over_target"]
    assert after == [{"start": 4.1, "end": 4.9, "reason": "over_target", "keep": False}]
    # 其后的尾静音仍是 silence（不与 over_target 合并）
    assert edl["cuts"][-1] == {"start": 4.9, "end": 6.0, "reason": "silence", "keep": False}


# ── build_captions ────────────────────────────────────────────────────────────


def test_build_captions_skips_deleted_and_respects_max_chars():
    n = edit.normalize_transcript(_transcript())
    deletes = (edit.detect_silences(n["words"], n["duration"])
               + edit.detect_fillers(n["words"]))
    cuts = edit.build_cuts(n["words"], deletes, n["duration"])
    caps = edit.build_captions(n["words"], cuts)
    assert [c["text"] for c in caps] == ["大家好", "今天讲一个技巧", "第一先看这里"]
    assert caps[0] == {"start": 0.8, "end": 1.2, "text": "大家好"}
    assert caps[1]["start"] == 1.5 and caps[1]["end"] == 2.8
    assert caps[2]["start"] == 3.8 and caps[2]["end"] == 4.9
    for c in caps:
        assert len(c["text"]) <= 16
    # 不跨删除边界
    assert caps[0]["end"] <= 1.2 and caps[1]["end"] <= 2.8

    # max_chars 截断：每词 4 字，上限 6 → 每词一条
    words = [_w("一二三四", 0.0, 1.0), _w("五六七八", 1.0, 2.0)]
    cuts2 = [{"start": 0.0, "end": 2.0, "reason": "hook", "keep": True}]
    caps2 = edit.build_captions(words, cuts2, max_chars=6)
    assert [c["text"] for c in caps2] == ["一二三四", "五六七八"]


def test_build_captions_skips_word_straddling_boundary():
    words = [_w("跨", 0.5, 1.5), _w("内", 1.1, 1.4)]
    cuts = [{"start": 0.0, "end": 1.0, "reason": "hook", "keep": True},
            {"start": 1.0, "end": 2.0, "reason": "speech", "keep": True}]
    caps = edit.build_captions(words, cuts)
    assert [c["text"] for c in caps] == ["内"]


# ── map_time_to_output / to_srt ───────────────────────────────────────────────


def test_map_time_to_output():
    cuts = [
        {"start": 0.0, "end": 2.0, "reason": "hook", "keep": True},
        {"start": 2.0, "end": 3.0, "reason": "silence", "keep": False},
        {"start": 3.0, "end": 5.0, "reason": "speech", "keep": True},
    ]
    assert edit.map_time_to_output(1.0, cuts) == 1.0
    assert edit.map_time_to_output(2.5, cuts) == 2.0
    assert edit.map_time_to_output(3.0, cuts) == 2.0
    assert edit.map_time_to_output(4.0, cuts) == 3.0
    assert edit.map_time_to_output(10.0, cuts) == 4.0


def test_to_srt():
    cuts = [
        {"start": 0.0, "end": 2.0, "reason": "hook", "keep": True},
        {"start": 2.0, "end": 3.0, "reason": "silence", "keep": False},
        {"start": 3.0, "end": 5.0, "reason": "speech", "keep": True},
    ]
    edl = {"cuts": cuts, "captions": [{"start": 3.0, "end": 4.0, "text": "你好"}]}
    srt = edit.to_srt(edl)
    assert srt == "1\n00:00:02,000 --> 00:00:03,000\n你好\n"
    edl2 = {"cuts": [{"start": 0.0, "end": 2.0, "reason": "hook", "keep": True}],
            "captions": [{"start": 0.0, "end": 1.2, "text": "大家好"},
                         {"start": 1.2, "end": 2.0, "text": "今天"}]}
    srt2 = edit.to_srt(edl2)
    assert "1\n00:00:00,000 --> 00:00:01,200\n大家好\n" in srt2
    assert "2\n00:00:01,200 --> 00:00:02,000\n今天\n" in srt2


# ── validate_edl ──────────────────────────────────────────────────────────────


def _valid_edl():
    return edit.edit_plan(_transcript(), source={"path": "/tmp/src.mp4"})


def test_validate_edl_ok():
    assert edit.validate_edl(_valid_edl()) == []


def test_validate_edl_errors():
    assert edit.validate_edl([]) == ["not_object"]
    e = _valid_edl()
    e["version"] = 2
    assert "unsupported_version" in edit.validate_edl(e)
    e = _valid_edl()
    e["cuts"] = []
    assert "cuts_empty" in edit.validate_edl(e)
    e = _valid_edl()
    for c in e["cuts"]:
        c["keep"] = False
    assert "no_keep_cut" in edit.validate_edl(e)
    e = _valid_edl()
    e["cuts"] = [{"start": 1.0, "end": 0.5, "reason": "hook", "keep": True}]
    assert "cut_invalid" in edit.validate_edl(e)
    e = _valid_edl()
    e["cuts"] = [{"start": 0.0, "end": 2.0, "reason": "hook", "keep": True},
                 {"start": 1.5, "end": 3.0, "reason": "speech", "keep": True}]
    assert "cuts_overlap" in edit.validate_edl(e)
    e = _valid_edl()
    e["source"]["duration"] = 5.0
    assert "cut_out_of_source" in edit.validate_edl(e)


# ── render 守卫（不跑 ffmpeg）─────────────────────────────────────────────────


def test_render_guards():
    e = _valid_edl()
    e["version"] = 9
    r = edit.render_edl(e, "/tmp/src.mp4", "/tmp/out.mp4")
    assert r["ok"] is False and r["error"] == "invalid_edl" and r["details"]

    e = _valid_edl()
    e["grade"]["lut"] = "warm"
    r = edit.render_edl(e, "/tmp/src.mp4", "/tmp/out.mp4")
    assert r == {"ok": False, "error": "unsupported_feature", "feature": "grade"}

    e = _valid_edl()
    e["audio"]["bgm"] = {"path": "bgm.mp3"}
    r = edit.render_edl(e, "/tmp/src.mp4", "/tmp/out.mp4")
    assert r == {"ok": False, "error": "unsupported_feature", "feature": "bgm"}

    e = _valid_edl()
    r = edit.render_edl(e, "/no/such/src.mp4", "/tmp/out.mp4")
    assert r == {"ok": False, "error": "source_missing", "source_path": "/no/such/src.mp4"}


def test_edit_plan_is_deterministic():
    a = edit.edit_plan(_transcript(), target_duration=2.0)
    b = edit.edit_plan(copy.deepcopy(_transcript()), target_duration=2.0)
    assert a == b
    assert a["grade"] == {"lut": None, "strength": 0}
    assert a["audio"] == {"fade_ms": 30, "bgm": None}
    assert a["checks"] == []
    assert a["source"]["duration"] == 6.0 and a["version"] == 1