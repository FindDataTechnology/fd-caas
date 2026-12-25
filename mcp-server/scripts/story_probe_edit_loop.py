#!/usr/bin/env python3
"""故事探针：add-video-edit-loop 的 2 条场景（M5 剪辑环 EDL + 真 ffmpeg 渲染）。

  acc-cvl-edit-1   逐字稿 → edit_plan（EDL 覆盖 0..6、口癖+静音被剪）→ edit_render 真 ffmpeg 出片、
                   时长与 kept_duration 一致、cut-boundary/duration-match 自检全过、srt 落盘、EDL 回写 checks
  acc-cvl-edit-2   同一逐字稿重复 edit_plan+render 两次：时长差 ≤0.05、cut-boundary 切点逐项一致

用法：
  mcp-server/.venv/bin/python mcp-server/scripts/story_probe_edit_loop.py <scenario-id | all>
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

MCP_DIR = Path(__file__).resolve().parents[1]
if str(MCP_DIR) not in sys.path:
    sys.path.insert(0, str(MCP_DIR))

_BOOT = Path(tempfile.mkdtemp(prefix="probe-edit-loop-boot-"))
os.environ["VAAS_DB_PATH"] = str(_BOOT / "vaas.db")

from mcp_server.tools import edit as edit_tools  # noqa: E402

SCENARIOS = ("acc-cvl-edit-1", "acc-cvl-edit-2")

WORDS = [
    ("大家", 0.8, 1.0), ("好", 1.0, 1.2), ("嗯", 1.2, 1.5),
    ("今天", 1.5, 1.9), ("讲", 1.9, 2.1), ("一个", 2.1, 2.4), ("技巧", 2.4, 2.8),
    ("第一", 3.8, 4.1), ("先", 4.1, 4.3), ("看", 4.3, 4.5), ("这里", 4.5, 4.9),
]


class ProbeFail(AssertionError):
    pass


def check(cond, msg):
    if not cond:
        raise ProbeFail(msg)


def _short(obj, n=400):
    return json.dumps(obj, ensure_ascii=False, default=str)[:n]


def _require_ffmpeg():
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise ProbeFail("ffmpeg not found in PATH")


def ensure_source(tmp):
    """生成 6 秒带音轨的测试源（testsrc + sine）。"""
    _require_ffmpeg()
    src = Path(tmp) / "src.mp4"
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-f", "lavfi", "-i", "testsrc=duration=6:size=320x240:rate=30",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
        "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
        str(src),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    check(proc.returncode == 0, f"生成测试源失败: {proc.stderr.strip()[:200]}")
    check(src.exists() and src.stat().st_size > 0, "测试源未生成")
    return src


def _transcript():
    return {
        "duration": 6.0,
        "words": [{"text": t, "start": s, "end": e} for t, s, e in WORDS],
    }


def probe_edit_1(tmp):
    src = ensure_source(tmp)
    edl_path = Path(tmp) / "edl.json"
    out1 = Path(tmp) / "out1.mp4"

    plan = edit_tools.edit_plan(_transcript(), source_path=str(src), out_path=str(edl_path))
    check(plan.get("ok") is True, f"edit_plan 应 ok，实际 {_short(plan)}")
    check(edl_path.exists(), "EDL 文件未落盘")
    edl = json.loads(edl_path.read_text(encoding="utf-8"))

    cuts = edl["cuts"]
    check(cuts[0]["start"] == 0.0, f"首段应从 0 开始，实际 {cuts[0]['start']}")
    check(cuts[-1]["end"] == 6.0, f"末段应到 6.0，实际 {cuts[-1]['end']}")
    for prev, cur in zip(cuts, cuts[1:]):
        check(prev["end"] == cur["start"], f"cuts 不连续: {prev} -> {cur}")
    for c in cuts:
        check("reason" in c and "keep" in c, f"cut 缺 reason/keep: {_short(c)}")
    keeps = [c for c in cuts if c["keep"]]
    drops = [c for c in cuts if not c["keep"]]
    check(keeps and keeps[0]["reason"] == "hook", f"首条 keep 应 hook，实际 {_short(keeps[0] if keeps else None)}")
    drop_reasons = {c["reason"] for c in drops}
    check("filler:嗯" in drop_reasons, f"未剪口癖「嗯」: {sorted(drop_reasons)}")
    check("silence" in drop_reasons, f"未剪静音: {sorted(drop_reasons)}")

    res = edit_tools.edit_render(str(edl_path), out_path=str(out1))
    check(res.get("ok") is True, f"edit_render 应 ok，实际 {_short(res)}")
    check(abs(res["output_duration"] - res["kept_duration"]) <= 0.2,
          f"成片时长 {res['output_duration']} 与 kept {res['kept_duration']} 差超 0.2")
    check(res["kept_duration"] == 2.8, f"kept_duration 应 2.8，实际 {res['kept_duration']}")

    checks = res["checks"]
    boundaries = [c for c in checks if c["kind"] == "cut-boundary"]
    check(len(boundaries) == len(keeps), f"cut-boundary 条数 {len(boundaries)} != keep 段数 {len(keeps)}")
    check(all(c["ok"] is True for c in boundaries), f"cut-boundary 未全过: {_short(boundaries)}")
    dm = [c for c in checks if c["kind"] == "duration-match"]
    check(len(dm) == 1 and dm[0]["ok"] is True, f"duration-match 应 1 条且 ok: {_short(dm)}")
    check(bool(res.get("srt_path")) and Path(res["srt_path"]).exists(), f"srt 未落盘: {_short(res)}")

    saved = json.loads(edl_path.read_text(encoding="utf-8"))
    check(saved.get("checks"), "EDL 回写 checks 为空")
    check(saved["checks"] == checks, f"EDL 回写 checks 与返回值不一致: {_short(saved['checks'])} vs {_short(checks)}")


def probe_edit_2(tmp):
    src = ensure_source(tmp)
    edl_path = Path(tmp) / "edl.json"
    out_a = Path(tmp) / "out_a.mp4"
    out_b = Path(tmp) / "out_b.mp4"

    plan = edit_tools.edit_plan(_transcript(), source_path=str(src), out_path=str(edl_path))
    check(plan.get("ok") is True, f"edit_plan 应 ok，实际 {_short(plan)}")
    ra = edit_tools.edit_render(str(edl_path), out_path=str(out_a))
    rb = edit_tools.edit_render(str(edl_path), out_path=str(out_b))
    check(ra.get("ok") is True and rb.get("ok") is True,
          f"两次 render 应都 ok: {_short(ra)} / {_short(rb)}")
    d_a, d_b = ra["output_duration"], rb["output_duration"]
    check(abs(d_a - d_b) <= 0.05, f"两次成片时长不一致: {d_a} vs {d_b}")
    ats_a = [c["at"] for c in ra["checks"] if c["kind"] == "cut-boundary"]
    ats_b = [c["at"] for c in rb["checks"] if c["kind"] == "cut-boundary"]
    check(ats_a == ats_b, f"两次 cut-boundary 切点不一致: {ats_a} vs {ats_b}")
    check(all(c["ok"] for c in ra["checks"] + rb["checks"] if c["kind"] == "duration-match"),
          "duration-match 未全过")


_PROBES = {
    "acc-cvl-edit-1": probe_edit_1,
    "acc-cvl-edit-2": probe_edit_2,
}


def main(argv):
    if len(argv) != 2:
        print("用法: story_probe_edit_loop.py <acc-cvl-* | all>", file=sys.stderr)
        return 2
    arg = argv[1]
    if arg == "all":
        targets = list(SCENARIOS)
    elif arg in SCENARIOS:
        targets = [arg]
    else:
        print(f"未知场景: {arg}", file=sys.stderr)
        return 2

    ok = True
    for sid in targets:
        try:
            with tempfile.TemporaryDirectory(prefix=f"probe-{sid}-") as tmp:
                _PROBES[sid](tmp)
            print(f"PROBE OK {sid}")
        except ProbeFail as exc:
            ok = False
            print(f"PROBE FAIL {sid}: {exc}")
        except Exception as exc:  # noqa: BLE001
            ok = False
            print(f"PROBE FAIL {sid}: {type(exc).__name__}: {exc}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))