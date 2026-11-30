"""类型化场景 spec → composition（change deepen-code-generated-video · task 2）。

把「场景清单」编译成一整片确定性 composition HTML：每个 scene 指定组件 + 时长 +
props，按累计起点装配为 visual clips，再交 `build_composition_html`（零外链校验、
seek(t) 运行时）。这是「代码生成视频」的高层入口：builder/数据绑定/AI 写代码都产出
这种 spec，而不必各自手写整页 HTML。

spec 形状::

    {
      "size": [1080, 1920], "fps": 30,
      "scenes": [
        {"id": "s0", "component": "title",  "duration_s": 4,
         "props": {"kicker": "行业周报", "title": "本周三件事"}},
        {"id": "s1", "component": "bar",    "duration_s": 6,
         "props": {"kicker": "数据", "title": "本月分布",
                   "series": [{"label": "A", "value": 10}, ...]}},
      ],
      "subtitles": [{"start": 0.0, "duration": 1.2, "text": "第一句"}]  # 可选，透传
    }

业务映射（数据→哪个组件）归调用方；本模块只做确定性编译与校验。
"""

from __future__ import annotations

from typing import Any

from .composition import build_composition_html
from .typed_scenes import components as _C

# 组件注册表：spec.scenes[].component 名字 → 组件工厂
COMPONENTS: dict[str, Any] = {
    "title": _C.title_card,
    "bullet": _C.bullet_card,
    "number": _C.big_number,
    "bar": _C.bar_chart,
    "label": _C.section_label,
    "ranking": _C.ranking_list,
}


def compose_from_spec(spec: dict, theme: dict | None = None) -> str:
    """类型化场景 spec → 确定性 composition HTML（整页、零外链）。"""
    scenes = spec.get("scenes") or []
    if not scenes:
        raise ValueError("spec.scenes 不能为空")
    start = 0.0
    visual: list[dict] = []
    for i, sc in enumerate(scenes):
        if not isinstance(sc, dict):
            raise ValueError(f"scene[{i}] 必须是对象")
        name = sc.get("component")
        if name not in COMPONENTS:
            raise ValueError(f"scene[{i}] 未知组件 {name!r}；可用 {sorted(COMPONENTS)}")
        dur = float(sc.get("duration_s") or 0)
        if dur <= 0:
            raise ValueError(f"scene[{i}] duration_s 必须 > 0")
        uid = str(sc.get("id") or f"sc{i}")
        props = dict(sc.get("props") or {})
        try:
            clip = COMPONENTS[name](**props, duration_s=dur, uid=uid)
        except TypeError as e:
            raise ValueError(f"scene[{i}] 组件 {name!r} props 不匹配：{e}") from e
        visual.append({"start": round(start, 4), "duration": round(dur, 4), **clip})
        start = round(start + dur, 4)

    tracks: list[dict] = [{"index": 0, "kind": "visual", "clips": visual}]
    subs = spec.get("subtitles") or []
    if subs:
        tracks.append({"index": 1, "kind": "subtitle", "clips": subs})

    comp_spec = {
        "size": spec.get("size") or [1080, 1920],
        "duration_s": round(start, 4),
        "fps": int(spec.get("fps") or 30),
        "tracks": tracks,
    }
    return build_composition_html(comp_spec, theme or {})


def compose_checked(spec: dict, theme: dict | None = None) -> str:
    """AI 写代码入口的输出门：compose 两次 → 断言字节一致（确定性）+ 构建期已零外链。

    LLM 从意图/剧本产出 spec，必须经此门：不通过即拒绝（随机源/外链/非确定性），
    不把不可复现的产物交给渲染。出图/文生视频车道不在此路径（纯 HTML 确定性渲染）。
    """
    a = compose_from_spec(spec, theme)
    b = compose_from_spec(spec, theme)
    if a != b:
        raise ValueError("compose_checked: 产物非确定性（双跑不一致），拒绝")
    return a


def _total_duration(spec: dict) -> float:
    return round(sum(float(s.get("duration_s") or 0)
                     for s in (spec.get("scenes") or []) if isinstance(s, dict)), 4)


def spec_to_storyboard(spec: dict, theme: dict | None = None) -> dict:
    """spec → render_video(storyboard=…) 的入参：单 html_full 场景，直接出片。

    compose 产物已是全页 seek 契约 HTML，正好是 `html_full`（caller-supplied full-page
    HTML）所需的形状；因此「代码生成视频」的端到端出片 = 本函数 + render_video，
    无需为 spec 新增 MCP 工具。同一 spec 同一 html → 同字节流（确定性）。
    """
    html = compose_from_spec(spec, theme)
    return {
        "size": spec.get("size") or [1080, 1920],
        "scenes": [{"kind": "html_full", "duration_s": _total_duration(spec),
                    "html": html}],
    }


def preview_html(spec: dict, theme: dict | None = None, t: float = 0.0) -> str:
    """单帧预览的确定性产物：把 composition 停在 t 秒（seek(t) 烘焙进页面）。

    静态出口（chromium 截图）载入即见第 t 帧，不产整片、不计整片成本。t 夹到
    [0, 总时长]。预览与整片同 composition/同引擎（由调用方用同 spec 渲染），故所见即所得。
    """
    dur = _total_duration(spec)
    tt = max(0.0, min(float(t), dur))
    html = compose_from_spec(spec, theme)
    injected = (
        "<script>try{if(window.__hf&&window.__hf.seek){window.__hf.seek(%s);}}"
        "catch(e){}</script>" % _fmt_js(tt)
    )
    marker = "</body>"
    if marker not in html:
        return html + injected
    return html.replace(marker, injected + marker, 1)


def _fmt_js(v: float) -> str:
    return f"{float(v):.4f}"
