"""可复用 composition 组件库（change deepen-code-generated-video · task 1）。

这些是"代码生成视频"的**公共积木**：每个组件返回一个视觉 clip 的两件事
`{"html": str, "seek_js": "function(lt){…}"}`，契约与既有 builder 完全一致
（composition.py：seek_js 为纯函数、按 clip 窗口以本地时间 lt 调用；禁
`</script`、随机源、Date）。产出的 HTML 只含内联 CSS/JS 与品牌主题令牌
（`var(--vaas-*)`，由 composition 的 brand_root_style 注入），**零外链**。

设计要点（对应 spec code-video-composition）：
- 确定性：同入参数 → 字节级相同的 html 与 seek_js；seek_js 纯函数、无过渡动画、
  无当前时间/随机；时长(duration)在编译期烘焙为常量。
- 主题令牌：配色取 `var(--vaas-palette-N)`、字体取 `var(--vaas-font-*)`，
  不硬编码色值。
- 可组合：ids 以调用方给的 `uid` 命名空间隔离，同页多组件/多 clip 不撞 id。
- 零外链：无图片/字体/脚本外链（_scene_guard 会复核）。

用法（builder / spec 构造器 / 数据绑定 / AI 写代码 共用）::

    clip = title_card(kicker="行业周报", title="本周三件事", duration_s=4.0, uid="t0")
    visual.append({"start": 0.0, "duration": 4.0, **clip})
"""

from __future__ import annotations

import html as _html

__all__ = ["title_card", "bullet_card", "big_number", "bar_chart", "section_label",
           "ranking_list", "series_from_rows"]


def _esc(v) -> str:
    return _html.escape("" if v is None else str(v), quote=True)


def _uid(uid: str) -> str:
    clean = "".join(ch for ch in str(uid) if ch.isalnum() or ch in "-_")
    if not clean:
        raise ValueError("uid 必须含至少一个字母/数字")
    return clean


def _num(v) -> str:
    """数值 → JS/HTML 安全的定长字面量（避免浮点尾差破坏确定性）。"""
    return f"{float(v):.4f}"


def _seek(fn_body: str) -> str:
    if "</script" in fn_body.lower():
        raise ValueError("seek_js 不得包含 </script")
    # 统一注入 easeOutCubic（借 Remotion/GSAP 缓动模型，翻译为纯 seek(t) 数学）：
    # 入场不再线性，观感更"顺"；纯函数、无随机/时间，确定性不变。
    ease = "var E=function(x){return 1-Math.pow(1-x,3);};\n"
    return "function(lt){\n" + ease + fn_body + "\n}"


# 各组件共用的极简 CSS 基座（卡片定位为满舞台层，靠 flex 排布）
_BASE_CSS = (
    ".cmp{position:absolute;inset:0;display:flex;box-sizing:border-box;"
    "color:var(--vaas-fg,#111);font-family:var(--vaas-font-sans,system-ui,sans-serif)}"
)


def section_label(text: str, duration_s: float, *, uid: str) -> dict:
    """顶部小标题/题签，淡入后常显。轻量，供其它组件叠加前用。"""
    u = _uid(uid)
    html = (
        "<style>" + _BASE_CSS +
        f".cmp-{u}{{align-items:flex-start;justify-content:flex-start;padding:48px}}"
        f".cmp-{u} .lbl{{font-size:28px;letter-spacing:.08em;font-weight:600;"
        "color:var(--vaas-palette-0,#0a6);opacity:0;transform:translateY(-8px)}}"
        "</style>"
        f'<div class="cmp cmp-{u}"><div class="lbl" id="hf-{u}-lbl">{_esc(text)}</div></div>'
    )
    body = (
        f"  var d={_num(duration_s)};var p=Math.min(1,Math.max(0,lt/d));\n"
        f"  var e=document.getElementById('hf-{u}-lbl');if(!e)return;\n"
        "  var q=E(Math.min(1,Math.max(0,(p-0.05)/0.3)));\n"
        "  e.style.opacity=q.toFixed(3);\n"
        f"  e.style.transform='translateY('+((-8*(1-q)).toFixed(2))+'px)';\n"
    )
    return {"html": html, "seek_js": _seek(body)}


def title_card(kicker: str, title: str, duration_s: float, *, uid: str) -> dict:
    """开场/章节标题卡：题签 + 大标题，逐段淡入上移。"""
    u = _uid(uid)
    html = (
        "<style>" + _BASE_CSS +
        f".cmp-{u}{{flex-direction:column;justify-content:center;align-items:center;"
        "text-align:center;padding:64px;gap:20px}"
        f".cmp-{u} .kick{{font-size:34px;letter-spacing:.14em;font-weight:700;"
        "color:var(--vaas-palette-0,#0a6);opacity:0}}"
        f".cmp-{u} .ttl{{font-size:96px;line-height:1.12;font-weight:800;"
        "max-width:88%;opacity:0}}"
        "</style>"
        f'<div class="cmp cmp-{u}">'
        f'<div class="kick" id="hf-{u}-k">{_esc(kicker)}</div>'
        f'<div class="ttl" id="hf-{u}-t">{_esc(title)}</div>'
        "</div>"
    )
    body = (
        f"  var d={_num(duration_s)};var p=Math.min(1,Math.max(0,lt/d));\n"
        f"  var k=document.getElementById('hf-{u}-k');var t=document.getElementById('hf-{u}-t');\n"
        "  var pk=E(Math.min(1,Math.max(0,(p-0.05)/0.25)));\n"
        "  var pt=E(Math.min(1,Math.max(0,(p-0.25)/0.30)));\n"
        "  if(k){k.style.opacity=pk.toFixed(3);k.style.transform="
        "'translateY('+((-10*(1-pk)).toFixed(2))+'px)';}\n"
        "  if(t){t.style.opacity=pt.toFixed(3);t.style.transform="
        "'translateY('+((16*(1-pt)).toFixed(2))+'px)';}\n"
    )
    return {"html": html, "seek_js": _seek(body)}


def bullet_card(kicker: str, heading: str, bullets: list[str],
                duration_s: float, *, uid: str) -> dict:
    """要点卡：标题 + 逐条（阶跃）出现的要点列表。"""
    u = _uid(uid)
    n = max(1, len(bullets))
    items = "".join(
        f'<li class="bl" id="hf-{u}-b{i}" style="opacity:0">{_esc(b)}</li>'
        for i, b in enumerate(bullets)
    )
    html = (
        "<style>" + _BASE_CSS +
        f".cmp-{u}{{flex-direction:column;justify-content:center;padding:64px 72px;gap:18px}}"
        f".cmp-{u} .kick{{font-size:30px;letter-spacing:.1em;font-weight:700;"
        "color:var(--vaas-palette-0,#0a6);opacity:0}}"
        f".cmp-{u} .hd{{font-size:64px;font-weight:800;opacity:0;margin-bottom:8px}}"
        f".cmp-{u} ul{{list-style:none;margin:0;padding:0;display:flex;flex-direction:column;gap:18px}}"
        f".cmp-{u} .bl{{font-size:46px;line-height:1.3;padding-left:44px;position:relative}}"
        f".cmp-{u} .bl:before{{content:'';position:absolute;left:0;top:.35em;width:22px;"
        "height:22px;border-radius:50%;background:var(--vaas-palette-1,#08a)}}"
        "</style>"
        f'<div class="cmp cmp-{u}">'
        f'<div class="kick" id="hf-{u}-k">{_esc(kicker)}</div>'
        f'<div class="hd" id="hf-{u}-h">{_esc(heading)}</div>'
        f"<ul>{items}</ul></div>"
    )
    body = (
        f"  var d={_num(duration_s)};var p=Math.min(1,Math.max(0,lt/d));\n"
        f"  var k=document.getElementById('hf-{u}-k');var h=document.getElementById('hf-{u}-h');\n"
        "  if(k)k.style.opacity=Math.min(1,Math.max(0,(p-0.03)/0.15)).toFixed(3);\n"
        "  if(h)h.style.opacity=Math.min(1,Math.max(0,(p-0.10)/0.20)).toFixed(3);\n"
        f"  for(var i=0;i<{n};i++){{var e=document.getElementById('hf-{u}-b'+i);if(!e)continue;"
        "var q=E(Math.min(1,Math.max(0,(p-(0.20+0.12*i))/0.16)));"
        "e.style.opacity=q.toFixed(3);e.style.transform='translateX('+((-24*(1-q)).toFixed(2))+'px)';}\n"
    )
    return {"html": html, "seek_js": _seek(body)}


def big_number(label: str, value, duration_s: float, unit: str = "", *, uid: str) -> dict:
    """KPI 大数字卡：数值 + 单位，数字随进度从 0 计数到目标（确定性、无随机）。"""
    u = _uid(uid)
    target = float(value)
    html = (
        "<style>" + _BASE_CSS +
        f".cmp-{u}{{flex-direction:column;justify-content:center;align-items:center;gap:12px}}"
        f".cmp-{u} .lab{{font-size:34px;letter-spacing:.1em;font-weight:600;"
        "color:var(--vaas-fg,#111);opacity:.7}}"
        f".cmp-{u} .num{{font-size:180px;font-weight:900;color:var(--vaas-palette-0,#0a6);"
        "font-variant-numeric:tabular-nums}}"
        f".cmp-{u} .u{{font-size:56px;font-weight:700;margin-left:10px}}"
        "</style>"
        f'<div class="cmp cmp-{u}">'
        f'<div class="lab">{_esc(label)}</div>'
        f'<div class="num"><span id="hf-{u}-n">0</span><span class="u">{_esc(unit)}</span></div>'
        "</div>"
    )
    body = (
        f"  var d={_num(duration_s)};var p=Math.min(1,Math.max(0,lt/d));\n"
        f"  var q=E(Math.min(1,Math.max(0,(p-0.10)/0.55)));\n"
        f"  var e=document.getElementById('hf-{u}-n');if(!e)return;\n"
        f"  var v={_num(target)}*q;\n"
        "  e.textContent=(Math.round(v*100)/100).toString();\n"
    )
    return {"html": html, "seek_js": _seek(body)}


def bar_chart(kicker: str, title: str, series: list[dict],
              duration_s: float, *, uid: str) -> dict:
    """柱状图卡：series=[{label,value}]，柱高按 value/max 归一，随进度生长。

    配色取 `var(--vaas-palette-N)` 轮转；数值/高度在编译期烘焙为常量（确定性）。
    """
    u = _uid(uid)
    if not series:
        raise ValueError("bar_chart: series 不能为空")
    values = [float(s["value"]) for s in series]
    vmax = max(values) if max(values) > 0 else 1.0
    fracs = [round(v / vmax, 4) for v in values]
    bars = "".join(
        f'<div class="col"><div class="bv" id="hf-{u}-v{i}"></div>'
        f'<div class="bl2">{_esc(s.get("label", ""))}</div>'
        f'<div class="val" id="hf-{u}-val{i}">0</div></div>'
        for i, s in enumerate(series)
    )
    html = (
        "<style>" + _BASE_CSS +
        f".cmp-{u}{{flex-direction:column;justify-content:center;padding:64px 72px;gap:20px}}"
        f".cmp-{u} .kick{{font-size:28px;letter-spacing:.1em;font-weight:700;"
        "color:var(--vaas-palette-0,#0a6)}}"
        f".cmp-{u} .ttl{{font-size:56px;font-weight:800;margin-bottom:10px}}"
        f".cmp-{u} .plot{{display:flex;align-items:flex-end;gap:36px;height:520px;"
        "border-bottom:2px solid rgba(0,0,0,.18)}}"
        f".cmp-{u} .col{{flex:1;display:flex;flex-direction:column;justify-content:flex-end;"
        "align-items:center;gap:8px;height:100%}}"
        f".cmp-{u} .bv{{width:70%;border-radius:10px 10px 0 0;background:var(--vaas-palette-2,#08a);"
        "height:0}}"
        f".cmp-{u} .bl2{{font-size:26px;font-weight:600;opacity:.85}}"
        f".cmp-{u} .val{{font-size:30px;font-weight:800;font-variant-numeric:tabular-nums}}"
        "</style>"
        f'<div class="cmp cmp-{u}">'
        f'<div class="kick">{_esc(kicker)}</div>'
        f'<div class="ttl">{_esc(title)}</div>'
        f'<div class="plot">{bars}</div></div>'
    )
    frac_js = ",".join(_num(f) for f in fracs)
    body = (
        f"  var d={_num(duration_s)};var p=Math.min(1,Math.max(0,lt/d));\n"
        f"  var q=E(Math.min(1,Math.max(0,(p-0.10)/0.60)));\n"
        f"  var fr=[{frac_js}];var vals=[{','.join(_num(v) for v in values)}];\n"
        "  var H=520;\n"
        f"  for(var i=0;i<fr.length;i++){{var b=document.getElementById('hf-{u}-v'+i);"
        "var t=document.getElementById('hf-{u}-val'+i);\n"
        "   if(b)b.style.height=(fr[i]*H*q).toFixed(2)+'px';\n"
        "   if(t)t.textContent=(Math.round(vals[i]*q*100)/100).toString();}\n"
    )
    return {"html": html, "seek_js": _seek(body)}


def series_from_rows(rows: list[dict], *, label_key: str = "label",
                     value_key: str = "value") -> list[dict]:
    """把一份数据快照的行映射为图表 series（数据绑定的最小映射件）。

    确定性、只认给定快照（调用方负责取快照并标 as_of；渲染期不读实时源）。
    空行或缺键 MUST 明确报错，绝不静默出空图。
    """
    if not rows:
        raise ValueError("series_from_rows: rows 为空（数据缺失，不得静默出空图）")
    out = []
    for i, r in enumerate(rows):
        if not isinstance(r, dict) or label_key not in r or value_key not in r:
            raise ValueError(f"series_from_rows: 第 {i} 行缺 {label_key}/{value_key}")
        out.append({"label": str(r[label_key]), "value": float(r[value_key])})
    return out


def ranking_list(items: list[dict], duration_s: float, *, uid: str) -> dict:
    """榜单/排名卡：逐条按排名弹出（rank 从大到小或给定顺序）。items=[{rank,title,desc?}]。"""
    u = _uid(uid)
    if not items:
        raise ValueError("ranking_list: items 不能为空")
    n = len(items)
    cards = "".join(
        f'<div class="rk" id="hf-{u}-r{i}" style="opacity:0">'
        f'<span class="rank">{_esc(it.get("rank", i + 1))}</span>'
        f'<span class="rt">{_esc(it.get("title", ""))}</span>'
        + (f'<span class="rd">{_esc(it.get("desc"))}</span>' if it.get("desc") else "")
        + "</div>"
        for i, it in enumerate(items)
    )
    html = (
        "<style>" + _BASE_CSS +
        f".cmp-{u}{{flex-direction:column;justify-content:center;padding:64px 72px;gap:16px}}"
        f".cmp-{u} .rk{{display:flex;align-items:center;gap:22px;padding:18px 24px;"
        "border-radius:14px;background:rgba(0,0,0,.04)}"
        f".cmp-{u} .rank{{font-size:44px;font-weight:900;min-width:64px;text-align:center;"
        "color:var(--vaas-palette-0,#0a6)}}"
        f".cmp-{u} .rt{{font-size:40px;font-weight:700;flex:1}}"
        f".cmp-{u} .rd{{font-size:26px;opacity:.7}}"
        "</style>"
        f'<div class="cmp cmp-{u}">{cards}</div>'
    )
    body = (
        f"  var d={_num(duration_s)};var p=Math.min(1,Math.max(0,lt/d));\n"
        f"  for(var i=0;i<{n};i++){{var e=document.getElementById('hf-{u}-r'+i);if(!e)continue;"
        "var q=E(Math.min(1,Math.max(0,(p-(0.05+0.12*i))/0.18)));"
        "e.style.opacity=q.toFixed(3);"
        "e.style.transform='translateX('+((40*(1-q)).toFixed(2))+'px)';}\n"
    )
    return {"html": html, "seek_js": _seek(body)}
