"""类型化场景 spec → composition 自检（change deepen-code-generated-video · task 2）。"""

import pytest

from mcp_server.tools.compose import compose_from_spec, COMPONENTS

THEME = {"brand": {"fontSans": "system-ui", "fg": "#111"},
         "palette": ["#0a6", "#08a", "#f80"]}


def _spec(**over):
    s = {
        "size": [1080, 1920], "fps": 10,
        "scenes": [
            {"id": "a", "component": "title", "duration_s": 4,
             "props": {"kicker": "周报", "title": "本周三件事"}},
            {"id": "b", "component": "big" if False else "number", "duration_s": 3,
             "props": {"label": "覆盖", "value": 1234, "unit": "座"}},
            {"id": "c", "component": "bar", "duration_s": 5,
             "props": {"kicker": "数据", "title": "分布",
                       "series": [{"label": "A", "value": 10}, {"label": "B", "value": 30}]}},
        ],
        "subtitles": [{"start": 0.0, "duration": 1.2, "text": "第一句"}],
    }
    s.update(over)
    return s


def test_compose_ok_and_deterministic():
    a = compose_from_spec(_spec(), THEME)
    b = compose_from_spec(_spec(), THEME)
    assert a == b, "双跑不一致（非确定性）"
    assert 'data-composition-id="main"' in a
    assert "cmp-a" in a and "cmp-c" in a and "本周三件事" in a


def test_cumulative_start_times():
    html = compose_from_spec(_spec(), THEME)
    # scene a: 0..4, b: 4..7, c: 7..12
    assert 'data-start="4' in html and 'data-start="7' in html
    assert 'data-duration="12' in html  # 总时长


def test_subtitle_passthrough():
    html = compose_from_spec(_spec(), THEME)
    assert "第一句" in html


def test_unknown_component_raises():
    with pytest.raises(ValueError, match="未知组件"):
        compose_from_spec(_spec(scenes=[{"id": "x", "component": "nope",
                                         "duration_s": 1, "props": {}}]), THEME)


def test_empty_scenes_raises():
    with pytest.raises(ValueError, match="不能为空"):
        compose_from_spec(_spec(scenes=[]), THEME)


def test_bad_duration_raises():
    with pytest.raises(ValueError, match="duration_s"):
        compose_from_spec(_spec(scenes=[{"id": "x", "component": "title",
                                         "duration_s": 0, "props": {"kicker": "k", "title": "t"}}]), THEME)


def test_props_mismatch_raises():
    with pytest.raises(ValueError, match="props"):
        compose_from_spec(_spec(scenes=[{"id": "x", "component": "title",
                                         "duration_s": 2, "props": {"wrong": 1}}]), THEME)


def test_registry_components_present():
    for name in ("title", "bullet", "number", "bar", "label"):
        assert name in COMPONENTS


def test_ranking_component_and_checked():
    from mcp_server.tools.compose import compose_checked
    spec = _spec(scenes=[{"id": "r", "component": "ranking", "duration_s": 4,
                          "props": {"items": [{"rank": 1, "title": "A"}, {"rank": 2, "title": "B"}]}}])
    html = compose_from_spec(spec, THEME)
    assert "cmp-r" in html
    assert compose_checked(spec, THEME) == compose_checked(spec, THEME)


def test_bar_with_rows_binding():
    from mcp_server.tools.typed_scenes.components import series_from_rows
    series = series_from_rows([{"label": "A", "value": 10}, {"label": "B", "value": 30}])
    spec = _spec(scenes=[{"id": "c", "component": "bar", "duration_s": 5,
                          "props": {"kicker": "k", "title": "t", "series": series}}])
    html = compose_from_spec(spec, THEME)
    assert "cmp-c" in html and "1.0000" in html  # 比例烘焙进 seek，随 html 内联


def test_preview_html():
    from mcp_server.tools.compose import preview_html
    html = preview_html(_spec(), THEME, t=2.0)
    assert "window.__hf" in html and "seek(2.0000)" in html
    assert html.count("</body>") == 1
    assert preview_html(_spec(), THEME, 2.0) == preview_html(_spec(), THEME, 2.0)  # 确定性
    # 夹到总时长（4+3+5=12）
    assert "seek(12.0000)" in preview_html(_spec(), THEME, t=9999)
    assert "seek(0.0000)" in preview_html(_spec(), THEME, t=-5)


def test_spec_to_storyboard_html_full():
    from mcp_server.tools.compose import spec_to_storyboard
    sb = spec_to_storyboard(_spec(), THEME)
    assert sb["scenes"][0]["kind"] == "html_full"
    assert sb["scenes"][0]["duration_s"] == 12.0  # 4+3+5
    assert 'data-composition-id="main"' in sb["scenes"][0]["html"]
    # 确定性 + 零外链（compose 内已校验零外链，整编不抛即证明）
    assert spec_to_storyboard(_spec(), THEME) == sb
