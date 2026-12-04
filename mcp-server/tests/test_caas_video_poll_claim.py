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


def test_terminal_transition_is_conditional():
    from mcp_server.db import update_job
    job_id = insert_job(owner="alice", kind="video", provider_task_id="tid-c2")
    assert update_job(job_id, status="succeeded", expected_status="running") is True
    # A late/racing failed transition must not overwrite the terminal success.
    assert update_job(job_id, status="failed", error="late",
                      expected_status="running") is False
    assert get_job(job_id)["status"] == "succeeded"
