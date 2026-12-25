"""M5 add-video-edit-loop（工具层）：edit_plan / edit_render + 注册面 + 真 ffmpeg 回写 checks。"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from mcp_server.tools import edit as edit_tools

MCP_DIR = Path(__file__).parent.parent
HAVE_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None

TRANSCRIPT = {
    "duration": 3.0,
    "words": [
        {"text": "大家", "start": 0.5, "end": 0.9},
        {"text": "好", "start": 0.9, "end": 1.2},
        {"text": "嗯", "start": 1.2, "end": 1.4},
        {"text": "开始", "start": 1.6, "end": 2.2},
    ],
}


def _make_src(path):
    cmd = ["ffmpeg", "-y", "-loglevel", "error",
           "-f", "lavfi", "-i", "testsrc=duration=3:size=320x240:rate=30",
           "-f", "lavfi", "-i", "sine=frequency=440:duration=3", "-shortest",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    return path


def test_edit_plan_writes_edl(tmp_path):
    out = tmp_path / "edl.json"
    res = edit_tools.edit_plan(TRANSCRIPT, out_path=str(out))
    assert res["ok"] is True
    assert out.exists()
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved == res["edl"]
    assert res["edl_path"] == str(out)
    kept = sum(c["end"] - c["start"] for c in saved["cuts"] if c["keep"])
    assert abs(res["kept_duration"] - round(kept, 3)) < 1e-9
    assert res["cut_count"] == len(saved["cuts"])
    assert res["caption_count"] == len(saved["captions"])
    # 删了口癖「嗯」与尾部静音
    reasons = [c["reason"] for c in saved["cuts"] if not c["keep"]]
    assert "filler:嗯" in reasons and "silence" in reasons


def test_edit_plan_accepts_json_string_and_file(tmp_path):
    out = tmp_path / "edl2.json"
    as_json = edit_tools.edit_plan(json.dumps(TRANSCRIPT), out_path=str(out))
    assert as_json["ok"] is True
    path = tmp_path / "transcript.json"
    path.write_text(json.dumps(TRANSCRIPT), encoding="utf-8")
    from_file = edit_tools.edit_plan(str(path))
    assert from_file["ok"] is True
    assert from_file["edl"] == as_json["edl"]


def test_edit_plan_invalid_transcript():
    r = edit_tools.edit_plan({"words": []})
    assert r["ok"] is False and r["error"] == "invalid_transcript" and r["message"]
    r2 = edit_tools.edit_plan("not-a-json-or-path")
    assert r2["ok"] is False and r2["error"] == "invalid_transcript"
    r3 = edit_tools.edit_plan("[1,2]")
    assert r3["ok"] is False and r3["error"] == "invalid_transcript"


def test_edit_render_requires_out_path():
    assert edit_tools.edit_render("{}") == {"ok": False, "error": "missing_out_path"}
    assert edit_tools.edit_render("{}", out_path="")["error"] == "missing_out_path"


def test_edit_render_invalid_edl_json_string(tmp_path):
    r = edit_tools.edit_render('{"version": 9, "cuts": []}', out_path=str(tmp_path / "o.mp4"))
    assert r["ok"] is False and r["error"] == "invalid_edl" and r["details"]
    assert r["edl_path"] is None


def test_edit_tools_registered():
    tools_src = (MCP_DIR / "mcp_server" / "tools" / "edit.py").read_text(encoding="utf-8")
    main_src = (MCP_DIR / "mcp_server" / "main.py").read_text(encoding="utf-8")
    surface = json.loads((MCP_DIR / "tool-surface.json").read_text(encoding="utf-8"))
    grp = next(g for g in surface["tool_groups"] if g["group"] == "content-loop")
    for name in ("edit_plan", "edit_render"):
        assert f"def {name}(" in tools_src
        assert name in main_src
        assert name in grp["tools"]
        assert name in surface["rules"]["internal_tools"]
    hosted = (MCP_DIR / "tests" / "test_hosted_surface.py").read_text(encoding="utf-8")
    # 计数断言随工具面演进而变（M10 后为 55）；这里只要求该精确计数用例存在
    assert re.search(r"def test_stdio_surface_is_\d+_exact", hosted)
    assert '"edit_plan"' in hosted and '"edit_render"' in hosted


@pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not found in PATH")
def test_edit_plan_then_render_writes_checks_back(tmp_path):
    src = _make_src(tmp_path / "src.mp4")
    edl_path = tmp_path / "edl.json"
    out = tmp_path / "out" / "cut.mp4"
    plan = edit_tools.edit_plan(TRANSCRIPT, source_path=str(src), out_path=str(edl_path))
    assert plan["ok"] is True
    edl = json.loads(edl_path.read_text(encoding="utf-8"))
    assert edl["source"]["path"] == str(src)
    assert abs(edl["source"]["duration"] - 3.0) <= 0.1

    res = edit_tools.edit_render(str(edl_path), out_path=str(out))
    assert res["ok"] is True, res
    assert res["edl_path"] == str(edl_path)
    assert out.exists()
    assert abs(res["output_duration"] - res["kept_duration"]) <= 0.2
    assert res["checks"]
    saved = json.loads(edl_path.read_text(encoding="utf-8"))
    assert saved["checks"] == res["checks"]
    kinds = [c["kind"] for c in saved["checks"]]
    assert kinds.count("cut-boundary") == sum(1 for c in saved["cuts"] if c["keep"])
    assert kinds.count("duration-match") == 1