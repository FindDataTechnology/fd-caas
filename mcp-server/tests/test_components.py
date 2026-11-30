"""可复用 composition 组件库自检（change deepen-code-generated-video · task 1）。

覆盖：确定性（双跑字节一致）、零外链、主题令牌、seek_js 契约（function(lt){…}、
无 </script / 随机 / Date）、bar 数值烘焙、经真实 build_composition_html 整编。
"""

import pytest

from mcp_server.tools.composition import build_composition_html
from mcp_server.tools.typed_scenes import components as C

THEME = {"brand": {"fontSans": "system-ui", "fg": "#111"},
         "palette": ["#0a6", "#08a", "#f80", "#c33"]}


def _factories():
    return [
        ("title", lambda: C.title_card("行业周报", "本周三件事", 4.0, uid="t0")),
        ("bullet", lambda: C.bullet_card("要点", "关键结论", ["其一", "其二", "其三"], 5.0, uid="b0")),
        ("number", lambda: C.big_number("覆盖城市", 1234, 3.0, "座", uid="n0")),
        ("bar", lambda: C.bar_chart("数据", "本月分布",
                                    [{"label": "A", "value": 10}, {"label": "B", "value": 30},
                                     {"label": "C", "value": 20}], 5.0, uid="c0")),
        ("label", lambda: C.section_label("第一章", 2.0, uid="s0")),
    ]


def test_deterministic():
    for name, f in _factories():
        a, b = f(), f()
        assert a == b, f"{name} 双跑不一致（非确定性）"
        assert a["html"] and a["seek_js"]


def test_seek_contract():
    for name, f in _factories():
        js = f()["seek_js"]
        assert js.startswith("function(lt){") and js.rstrip().endswith("}"), name
        low = js.lower()
        assert "</script" not in low, name
        assert "math.random" not in low and "new date" not in low and "date.now" not in low, name


def test_zero_external_refs():
    from mcp_server.tools._scene_guard import find_external_refs
    for name, f in _factories():
        refs = find_external_refs(f()["html"])
        assert refs == [], f"{name} 有外链: {refs}"


def test_theme_tokens_used():
    for name, f in _factories():
        assert "var(--vaas-" in f()["html"], f"{name} 未用主题令牌"


def test_bar_values_baked_and_unique_ids():
    out = C.bar_chart("数据", "t", [{"label": "A", "value": 10}, {"label": "B", "value": 30}],
                      5.0, uid="cx")
    js = out["seek_js"]
    # 归一比例与数值在编译期烘焙（max=30 → frac B=1.0, A=0.3333）
    assert "1.0000" in js and "0.3333" in js and "10.0000" in js and "30.0000" in js
    assert "var(--vaas-palette" in out["html"]
    assert 'id="hf-cx-v0"' in out["html"] and 'id="hf-cx-v1"' in out["html"]


def test_uid_isolation():
    a = C.title_card("k", "A", 2.0, uid="x1")
    b = C.title_card("k", "B", 2.0, uid="x2")
    assert 'id="hf-x1-t"' in a["html"] and 'id="hf-x2-t"' in b["html"]
    assert 'id="hf-x1-t"' not in b["html"]


def test_integration_build_composition():
    clip = C.title_card("开场", "示例标题", 4.0, uid="intro")
    spec = {
        "size": [1080, 1920], "duration_s": 4.0, "fps": 10,
        "tracks": [
            {"index": 0, "kind": "visual", "clips": [
                {"start": 0.0, "duration": 4.0, **clip}]},
            {"index": 1, "kind": "subtitle", "clips": [
                {"start": 0.0, "duration": 1.2, "text": "第一句"}]},
        ],
    }
    html = build_composition_html(spec, THEME)  # 内部跑零外链校验，违规会抛
    assert 'data-composition-id="main"' in html
    assert "cmp-intro" in html and "示例标题" in html
    assert "window.__hf" in html


def test_series_from_rows():
    assert C.series_from_rows([{"label": "A", "value": 3}, {"label": "B", "value": 5}]) == \
        [{"label": "A", "value": 3.0}, {"label": "B", "value": 5.0}]
    with pytest.raises(ValueError):
        C.series_from_rows([])
    with pytest.raises(ValueError):
        C.series_from_rows([{"label": "A"}])


def test_ranking_deterministic_external_theme():
    from mcp_server.tools._scene_guard import find_external_refs
    items = [{"rank": 1, "title": "x"}, {"rank": 2, "title": "y", "desc": "d"}]
    a = C.ranking_list(items, 5.0, uid="rk")
    b = C.ranking_list(items, 5.0, uid="rk")
    assert a == b
    assert find_external_refs(a["html"]) == []
    assert "var(--vaas-" in a["html"]
    assert a["seek_js"].startswith("function(lt){")
    with pytest.raises(ValueError):
        C.ranking_list([], 3.0, uid="z")


def test_ease_out_cubic_present():
    for name, f in _factories():
        js = f()["seek_js"]
        assert "var E=function(x){return 1-Math.pow(1-x,3);};" in js, name
        assert "E(Math.min(1,Math.max(0," in js, name
