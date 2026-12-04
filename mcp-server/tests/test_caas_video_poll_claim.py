"""Concurrent video polls may only finalize (and bill) a job once.

(fix-caas-video-poll-double-billing) `poll` read the job status, called the
upstream status endpoint, then unconditionally wrote the terminal status and
recorded usage. Two concurrent polls both read `running`, both saw success,
and both billed — the same job charged twice.
"""

import json
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import mcp_server.db.database as database
from mcp_server.db import init_schema, insert_job, get_job, usage_summary


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    monkeypatch.setattr(database, "DB_PATH", db)
    init_schema(db)
    return db


def _usage_rows(tool="generate_video_submit"):
    return [r for r in usage_summary(owner=None) if r["tool"] == tool]


def test_concurrent_polls_bill_once(monkeypatch, tmp_path):
    from mcp_server.generators import video as vmod
    monkeypatch.setattr(vmod, "ensure_directory_rel", lambda *a, **k: tmp_path)
    monkeypatch.setattr(vmod, "_probe_video_seconds", lambda p: 5.0)
    job_id = insert_job(owner="alice", kind="video", provider_task_id="tid-c1", slug="c1")
    out = tmp_path / "c1.mp4"

    barrier = threading.Barrier(2)

    def fake(cmd, ctx, timeout_s=None):
        barrier.wait(timeout=10)  # both polls have read `running` by now
        out.write_bytes(b"\x00\x00\x00\x20ftypisom" + b"\x00" * 64)
        return json.dumps({"ok": True, "status": "succeeded",
                           "local_path": str(out),
                           "video_url": "https://cdn/v.mp4"})
    monkeypatch.setattr(vmod, "run_bridge", fake)

    errors = []

    def worker():
        try:
            vmod.poll(job_id, owner="alice")
        except Exception as exc:  # pragma: no cover - surfaced below
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)

    assert not errors, errors
    rows = _usage_rows()
    assert rows and rows[0]["calls"] == 1, "concurrent polls double-billed one job"
    assert get_job(job_id)["status"] == "succeeded"


def test_replayed_artifact_is_not_rebilled(monkeypatch, tmp_path):
    """A new job whose slug already has an asset must not bill the artifact again."""
    from mcp_server.generators import video as vmod
    from mcp_server.db import insert_asset
    monkeypatch.setattr(vmod, "ensure_directory_rel", lambda *a, **k: tmp_path)
    monkeypatch.setattr(vmod, "_probe_video_seconds", lambda p: 5.0)
    out = tmp_path / "c3.mp4"
    out.write_bytes(b"\x00\x00\x00\x20ftypisom" + b"\x00" * 64)
    # The artifact already exists (created/billed by an earlier job).
    insert_asset(type="video", slug="alice--c3", file_path="videos/alice--c3/c3.mp4",
                 metadata={"duration_sec": 5.0}, stage="rendered", owner="alice")
    job_id = insert_job(owner="alice", kind="video", provider_task_id="tid-c3", slug="c3")
    monkeypatch.setattr(vmod, "run_bridge", lambda *a, **k: json.dumps({
        "ok": True, "status": "succeeded", "local_path": str(out),
        "video_url": "https://cdn/v.mp4"}))
    vmod.poll(job_id, owner="alice")
    assert _usage_rows() == [], "replayed artifact was billed again"


def test_generate_replayed_slug_not_rebilled(monkeypatch, tmp_path):
    """generate() must bill only the call that creates the asset row."""
    from mcp_server.generators import video as vmod
    billed = []

    def fake_bridge(cmd, ctx):
        out = Path(cmd[cmd.index("--output") + 1])
        out.write_bytes(b"\x00\x00\x00\x20ftypisom" + b"\x00" * 64)
        return json.dumps({"model": "m"})

    monkeypatch.setattr(vmod, "prepare", lambda *a, **k: {
        "owner": "alice", "resolved": {"provider": "volcengine"}})
    monkeypatch.setattr(vmod, "resolve_first_frame", lambda f, owner=None: f)
    monkeypatch.setattr(vmod, "ensure_directory_rel", lambda *a, **k: tmp_path)
    monkeypatch.setattr(vmod, "run_bridge", fake_bridge)
    monkeypatch.setattr(vmod, "_probe_video_seconds", lambda p: 5.0)
    monkeypatch.setattr(vmod, "finish", lambda *a, **k: billed.append(1) or {})

    vmod.generate(prompt="x", slug="g1")
    assert len(billed) == 1
    vmod.generate(prompt="x", slug="g1")  # deterministic replay, same artifact
    assert len(billed) == 1, "replayed generate() billed again"


def test_terminal_transition_is_conditional():
    from mcp_server.db import update_job
    job_id = insert_job(owner="alice", kind="video", provider_task_id="tid-c2")
    assert update_job(job_id, status="succeeded", expected_status="running") is True
    # A late/racing failed transition must not overwrite the terminal success.
    assert update_job(job_id, status="failed", error="late",
                      expected_status="running") is False
    assert get_job(job_id)["status"] == "succeeded"
