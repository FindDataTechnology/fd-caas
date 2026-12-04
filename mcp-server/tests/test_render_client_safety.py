"""Negative-first tests for the CAAS render client safety fixes.

Covers four openspec changes in one file (all touch render.py / render_client.py):

  fix-render-client-validate-blob     — bad blobs must not be written/billed/replayed
  fix-render-usage-created-idempotent — only the asset creator records usage

The two HTTP-header / timeout changes are exercised in test_composition.py
where the fake render-plane server lives.
"""

import hashlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import mcp_server.db.database as database
from mcp_server.db import init_schema, get_asset_by_slug, insert_asset, usage_summary
from mcp_server.tools import render as render_mod
from mcp_server.tools import render_client

VALID_MP4 = b"\x00\x00\x00\x20ftypisom" + b"\x00" * 64
SB = {"size": [720, 1280],
      "scenes": [{"kind": "html_outro", "duration_s": 3, "title": "尾"}]}


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    monkeypatch.setattr(database, "DB_PATH", db)
    init_schema(db)
    return db


@pytest.fixture
def hermetic_fs(tmp_path, monkeypatch):
    downloads = tmp_path / "downloads"
    monkeypatch.setattr(render_mod, "VAAS_ROOT", tmp_path)
    monkeypatch.setattr(render_mod, "ensure_directory",
                        lambda type, slug: _mkdir(downloads / type / slug))
    return {"downloads": downloads}


def _mkdir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def _stub_submit(monkeypatch, blob, calls=None):
    def _fake(html, assets=None, fps=30, quality="looks", format="mp4",
              job_id="", base_url=None, timeout=None, **kw):
        if calls is not None:
            calls.append(job_id)
        return blob, {"X-Engine": "test", "X-Job-Id": job_id, "X-Format": format}
    monkeypatch.setattr(render_client, "submit_render", _fake)


def _usage_count(owner="service"):
    return sum(row["calls"] for row in usage_summary(owner=owner))


# ── fix-render-client-validate-blob ────────────────────────────────────────

def test_empty_blob_rejected(monkeypatch, hermetic_fs):
    _stub_submit(monkeypatch, b"")
    monkeypatch.setattr(render_mod, "_ffprobe_seconds", lambda p: None)
    with pytest.raises(RuntimeError):
        render_mod.compose_storyboard(SB, slug="bad-empty", format="mp4")
    assert get_asset_by_slug("bad-empty", owner="service") is None
    assert _usage_count() == 0


def test_html_blob_rejected(monkeypatch, hermetic_fs):
    _stub_submit(monkeypatch, b"<html><body>Bad Gateway</body></html>")
    monkeypatch.setattr(render_mod, "_ffprobe_seconds", lambda p: 3.5)
    with pytest.raises(RuntimeError):
        render_mod.compose_storyboard(SB, slug="bad-html", format="mp4")
    assert get_asset_by_slug("bad-html", owner="service") is None
    assert _usage_count() == 0


def test_truncated_video_rejected(monkeypatch, hermetic_fs):
    # Valid magic but ffprobe can't decode it -> not a real artifact.
    _stub_submit(monkeypatch, VALID_MP4)
    monkeypatch.setattr(render_mod, "_ffprobe_seconds", lambda p: None)
    with pytest.raises(RuntimeError):
        render_mod.compose_storyboard(SB, slug="bad-trunc", format="mp4")
    assert get_asset_by_slug("bad-trunc", owner="service") is None
    assert _usage_count() == 0


def test_valid_blob_still_renders(monkeypatch, hermetic_fs):
    _stub_submit(monkeypatch, VALID_MP4)
    monkeypatch.setattr(render_mod, "_ffprobe_seconds", lambda p: 3.5)
    result = render_mod.compose_storyboard(SB, slug="good-video", format="mp4")
    assert result["slug"] == "good-video"
    assert get_asset_by_slug("good-video", owner="service") is not None


def test_bad_existing_file_not_replayed(monkeypatch, hermetic_fs):
    # Empty file already on disk must not satisfy the replay check.
    insert_asset(type="video", slug="bad-replay", file_path="video/bad-replay.mp4",
                 metadata={"format": "mp4", "duration_ms": 1000},
                 stage="rendered", owner="service")
    bad = hermetic_fs["downloads"] / "video" / "bad-replay.mp4"
    bad.parent.mkdir(parents=True, exist_ok=True)
    bad.write_bytes(b"")

    calls = []
    _stub_submit(monkeypatch, VALID_MP4, calls)
    monkeypatch.setattr(render_mod, "_ffprobe_seconds", lambda p: 3.5)
    result = render_mod.compose_storyboard(SB, slug="bad-replay", format="mp4")
    assert calls, "bad existing file must cause a re-render"
    assert not result.get("idempotent_replay")


# ── fix-render-usage-created-idempotent ────────────────────────────────────

def test_loser_does_not_record_usage(monkeypatch, hermetic_fs):
    _stub_submit(monkeypatch, VALID_MP4)
    monkeypatch.setattr(render_mod, "_ffprobe_seconds", lambda p: 3.5)
    monkeypatch.setattr(render_mod, "insert_asset_idempotent",
                        lambda **kw: ("existing-id", False))
    calls = []
    monkeypatch.setattr(render_mod, "record_usage",
                        lambda **kw: calls.append(kw))
    render_mod.compose_storyboard(SB, slug="race-loser", format="mp4")
    assert calls == [], "adopting an existing asset must not bill again"


def test_creator_records_usage_once(monkeypatch, hermetic_fs):
    _stub_submit(monkeypatch, VALID_MP4)
    monkeypatch.setattr(render_mod, "_ffprobe_seconds", lambda p: 3.5)
    render_mod.compose_storyboard(SB, slug="race-winner", format="mp4")
    rows = usage_summary(owner="service")
    assert sum(r["calls"] for r in rows) == 1


def test_replay_does_not_record_usage(monkeypatch, hermetic_fs):
    _stub_submit(monkeypatch, VALID_MP4)
    monkeypatch.setattr(render_mod, "_ffprobe_seconds", lambda p: 3.5)
    render_mod.compose_storyboard(SB, slug="replay-no-bill", format="mp4")
    before = _usage_count()
    result = render_mod.compose_storyboard(SB, slug="replay-no-bill", format="mp4")
    assert result.get("idempotent_replay")
    assert _usage_count() == before


def test_different_slugs_both_billed(monkeypatch, hermetic_fs):
    _stub_submit(monkeypatch, VALID_MP4)
    monkeypatch.setattr(render_mod, "_ffprobe_seconds", lambda p: 3.5)
    render_mod.compose_storyboard(SB, slug="slug-a", format="mp4")
    render_mod.compose_storyboard(SB, slug="slug-b", format="mp4")
    assert _usage_count() == 2


# ── #1 review follow-ups ───────────────────────────────────────────────────

def test_sha_mismatch_not_replayed(monkeypatch, hermetic_fs):
    """A recorded digest that no longer matches the file must force a re-render."""
    path = hermetic_fs["downloads"] / "video" / "sha-mismatch.mp4"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(VALID_MP4)
    monkeypatch.setattr(render_mod, "_ffprobe_seconds", lambda p: 3.5)
    assert not render_mod._artifact_ok(path, "mp4", want_sha="0" * 64)
    assert render_mod._artifact_ok(
        path, "mp4", want_sha=hashlib.sha256(VALID_MP4).hexdigest())


def test_dir_format_requires_real_tar(monkeypatch, hermetic_fs):
    junk = hermetic_fs["downloads"] / "video" / "junk.tar"
    junk.parent.mkdir(parents=True, exist_ok=True)
    junk.write_bytes(b"<html>not a tar</html>")
    assert not render_mod._artifact_ok(junk, "png-sequence")
    import tarfile
    good = hermetic_fs["downloads"] / "video" / "good.tar"
    with tarfile.open(good, "w") as tf:
        tf.add(junk, arcname="frame.png")
    assert render_mod._artifact_ok(good, "png-sequence")


@pytest.mark.real_render
def test_truncated_faststart_mp4_fails_real_decode(tmp_path):
    """Real ffmpeg: a truncated faststart mp4 passes format=duration but must
    be rejected by the full-decode check."""
    import shutil
    import subprocess
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        pytest.skip("ffmpeg/ffprobe unavailable")
    full = tmp_path / "full.mp4"
    enc = subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
         "testsrc=size=160x120:rate=10", "-t", "2", "-c:v", "libx264",
         "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(full)],
        capture_output=True, text=True)
    if enc.returncode != 0 or not full.is_file():
        pytest.skip(f"cannot encode a test mp4: {enc.stderr[:200]}")
    assert render_mod._artifact_ok(full, "mp4")
    trunc = tmp_path / "trunc.mp4"
    data = full.read_bytes()
    trunc.write_bytes(data[: max(1024, int(len(data) * 0.5))])
    # sanity: the cheap probe may still exit 0 on a faststart truncation
    assert not render_mod._artifact_ok(trunc, "mp4")
