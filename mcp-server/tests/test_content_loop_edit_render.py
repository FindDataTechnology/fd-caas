"""M5 add-video-edit-loop（真 ffmpeg 渲染）：render_edl 出片/时长自检/checks/srt/无音轨/复现性。"""

import shutil
import subprocess

import pytest

from mcp_server.content_loop import edit

HAVE_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
pytestmark = pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not found in PATH")


def _make_src(path, duration=3, with_audio=True):
    cmd = ["ffmpeg", "-y", "-loglevel", "error",
           "-f", "lavfi", "-i", f"testsrc=duration={duration}:size=320x240:rate=30"]
    if with_audio:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}", "-shortest",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac"]
    else:
        cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-an"]
    cmd.append(str(path))
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    return path


def _edl(src, keeps, captions=None):
    return {
        "version": 1,
        "source": {"path": str(src), "duration": 3.0, "fps": None, "size": None},
        "cuts": [{"start": s, "end": e, "reason": "speech", "keep": True} for s, e in keeps],
        "captions": captions or [],
        "grade": {"lut": None, "strength": 0},
        "audio": {"fade_ms": 30, "bgm": None},
        "checks": [],
    }


@pytest.fixture(scope="module")
def src_av(tmp_path_factory):
    return _make_src(tmp_path_factory.mktemp("edit-src") / "src.mp4", with_audio=True)


@pytest.fixture(scope="module")
def src_noaudio(tmp_path_factory):
    return _make_src(tmp_path_factory.mktemp("edit-src-na") / "src.mp4", with_audio=False)


def test_render_two_keeps_with_caption(tmp_path, src_av):
    out = tmp_path / "out1.mp4"
    edl = _edl(src_av, [(0.0, 1.0), (1.5, 2.5)],
               captions=[{"start": 0.0, "end": 1.0, "text": "大家好"}])
    r = edit.render_edl(edl, str(src_av), str(out))
    assert r["ok"] is True, r
    assert abs(r["output_duration"] - 2.0) <= 0.2
    assert r["kept_duration"] == 2.0
    assert abs(r["output_duration"] - r["kept_duration"]) <= 0.2
    boundaries = [c for c in r["checks"] if c["kind"] == "cut-boundary"]
    assert len(boundaries) == 2 and all(c["ok"] is True for c in boundaries)
    assert [c["at"] for c in boundaries] == [1.0, 2.0]
    dm = [c for c in r["checks"] if c["kind"] == "duration-match"]
    assert len(dm) == 1 and dm[0]["ok"] is True and dm[0]["tolerance"] == 0.2
    assert r["srt_path"] and out.exists()
    srt = open(r["srt_path"], encoding="utf-8").read()
    assert "00:00:00,000 --> 00:00:01,000" in srt and "大家好" in srt


def test_render_twice_is_stable(tmp_path, src_av):
    out_a = tmp_path / "a.mp4"
    out_b = tmp_path / "b.mp4"
    edl = _edl(src_av, [(0.0, 1.0), (1.5, 2.5)])
    ra = edit.render_edl(edl, str(src_av), str(out_a))
    rb = edit.render_edl(edl, str(src_av), str(out_b))
    assert ra["ok"] is True and rb["ok"] is True
    assert abs(ra["output_duration"] - rb["output_duration"]) <= 0.05
    ats_a = [c["at"] for c in ra["checks"] if c["kind"] == "cut-boundary"]
    ats_b = [c["at"] for c in rb["checks"] if c["kind"] == "cut-boundary"]
    assert ats_a == ats_b


def test_render_no_audio_source(tmp_path, src_noaudio):
    out = tmp_path / "na.mp4"
    edl = _edl(src_noaudio, [(0.0, 1.0), (1.5, 2.5)])
    r = edit.render_edl(edl, str(src_noaudio), str(out))
    assert r["ok"] is True, r
    assert abs(r["output_duration"] - 2.0) <= 0.2
    assert [c["at"] for c in r["checks"] if c["kind"] == "cut-boundary"] == [1.0, 2.0]