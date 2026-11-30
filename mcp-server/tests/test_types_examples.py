"""类型 example 端到端预检（change deepen-code-generated-video · task 5）。

每个实验类型 MUST 随附 README.md + example/，且 example 输入 MUST 通过类型契约的
**结构门**（`validate_inputs`，渲染前零花费）。这里对 5 个类型用各自 example（short）
脚本 + 输入跑结构门并核对 type.json（renderer/inputs）。真实出片(mp4)与升 stable
由集群侧 render_video 实发后置。
"""

import json
from pathlib import Path

import pytest

from mcp_server.tools.typed_scenes import BUILDER_REGISTRY, load_type_json
from mcp_server.tools.typed_scenes.alignment import skeleton_segments, split_script

# fd-caas/.agents/skills/fd-vaas-video-creator/types（tests 的 parents[2] 是 fd-caas）
TYPES_DIR = Path(__file__).resolve().parents[2] / ".agents/skills/fd-vaas-video-creator/types"

CASES = [
    ("carousel", "script-short.txt", "images-short.json", "images"),
    ("listicle", "script-short.txt", "items-short.json", "__raw__"),
    ("data-viz", "script-short.txt", "data-short.json", "data"),
    ("news-flash", "script-short.txt", "meta-short.json", "meta"),
    ("kinetic-quote", "script-short.txt", None, None),
]


def _load_inputs(tdir: Path, fname: str, key: str) -> dict:
    if not fname:
        return {}
    val = json.loads((tdir / "example" / fname).read_text(encoding="utf-8"))
    return val if key == "__raw__" else {key: val}


@pytest.mark.parametrize("tid,script_f,inputs_f,key", CASES)
def test_example_present_and_type_contract(tid, script_f, inputs_f, key):
    tdir = TYPES_DIR / tid
    assert (tdir / "type.json").is_file(), f"{tid} 缺 type.json"
    assert (tdir / "README.md").is_file(), f"{tid} 缺 README.md"
    assert (tdir / "example" / script_f).is_file(), f"{tid} 缺 example/{script_f}"
    tj = load_type_json(tid)
    assert tj.get("renderer") in ("html", "hyperframes"), tid
    if key == "__raw__":
        assert "items" in tj.get("inputs", {}), f"{tid} type.json 未声明输入 items"
        assert (tdir / "example" / inputs_f).is_file()
    elif key:
        assert key in (tj.get("inputs") or {}), f"{tid} type.json 未声明输入 {key}"
        assert (tdir / "example" / inputs_f).is_file(), f"{tid} 缺 example/{inputs_f}"


@pytest.mark.parametrize("tid,script_f,inputs_f,key", CASES)
def test_example_passes_structure_gate(tid, script_f, inputs_f, key):
    """example 输入通过 validate_inputs（结构门）——渲染前就会拦的不一致这里不该有。"""
    tdir = TYPES_DIR / tid
    script = (tdir / "example" / script_f).read_text(encoding="utf-8")
    inputs = _load_inputs(tdir, inputs_f, key) if key else {}
    builder = BUILDER_REGISTRY[tid]
    # 不抛 = 结构（段数/条目数/图表数等）一致
    builder.validate_inputs(inputs, skeleton_segments(split_script(script)))


def test_all_five_types_registered():
    for tid, *_ in CASES:
        assert tid in BUILDER_REGISTRY, tid


def test_structure_negative_raises():
    """结构数不符 MUST 在渲染前报错（negative proof）。"""
    tdir = TYPES_DIR / "listicle"
    script = (tdir / "example" / "script-short.txt").read_text(encoding="utf-8")
    # short 脚本只有 1 个条目段；给 2 条 → 结构不符 → validate_inputs 抛
    inputs = {"items": [{"rank": 2, "title": "A", "desc": "x"},
                        {"rank": 1, "title": "B", "desc": "y"}]}
    builder = BUILDER_REGISTRY["listicle"]
    with pytest.raises(ValueError):
        builder.validate_inputs(inputs, skeleton_segments(split_script(script)))
