"""A video poll may only mark success when the artifact really landed.

(fix-caas-video-success-without-artifact) `poll` used to set succeeded +
stage=rendered whenever the upstream status said succeeded, even when no
file was downloaded or the file was 0 bytes — handing the caller an
asset_id and signed URL that 404s.
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import mcp_server.db.database as database
from mcp_server.db import init_schema, insert_job, get_job, get_asset, usage_summary


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    monkeypatch.setattr(database, "DB_PATH", db)
    init_schema(db)
    return db


def _patch(monkeypatch, tmp_path):
    from mcp_server.generators import video as vmod
    monkeypatch.setattr(vmod, "ensure_directory_rel", lambda *a, **k: tmp_path)
    return vmod


def _usage_rows(tool="generate_video_submit"):
    return [r for r in usage_summary(owner=None) if r["tool"] == tool]


def test_missing_local_path_is_failed(monkeypatch, tmp_path):
    vmod = _patch(monkeypatch, tmp_path)
    job_id = insert_job(owner="alice", kind="video", provider_task_id="tid-a1", slug="a1")

    def fake(cmd, ctx, timeout_s=None):
        return json.dumps({"ok": True, "status": "succeeded",
                           "video_url": "https://cdn/v.mp4"})
    monkeypatch.setattr(vmod, "run_bridge", fake)

    view = vmod.poll(job_id, owner="alice")
    assert view["status"] == "failed"
    assert view.get("asset_id") is None, "failed job must not hand out an asset"
    assert get_job(job_id)["status"] == "failed"
    assert _usage_rows() == [], "failed job must not be billed as succeeded"


def test_zero_byte_artifact_is_failed(monkeypatch, tmp_path):
    vmod = _patch(monkeypatch, tmp_path)
    job_id = insert_job(owner="alice", kind="video", provider_task_id="tid-a2", slug="a2")
    empty = tmp_path / "a2.mp4"

    def fake(cmd, ctx, timeout_s=None):
        empty.write_bytes(b"")
        return json.dumps({"ok": True, "status": "succeeded",
                           "local_path": str(empty),
                           "video_url": "https://cdn/v.mp4"})
    monkeypatch.setattr(vmod, "run_bridge", fake)
    monkeypatch.setattr(vmod, "_probe_video_seconds", lambda p: None)

    view = vmod.poll(job_id, owner="alice")
    assert view["status"] == "failed"
    assert view.get("asset_id") is None, "failed job must not hand out an asset"
    assert _usage_rows() == []


def test_real_artifact_still_succeeds(monkeypatch, tmp_path):
    vmod = _patch(monkeypatch, tmp_path)
    job_id = insert_job(owner="alice", kind="video", provider_task_id="tid-a3", slug="a3")
    real = tmp_path / "a3.mp4"

    def fake(cmd, ctx, timeout_s=None):
        real.write_bytes(b"\x00\x00\x00\x20ftypisom" + b"\x00" * 64)
        return json.dumps({"ok": True, "status": "succeeded",
                           "local_path": str(real),
                           "video_url": "https://cdn/v.mp4"})
    monkeypatch.setattr(vmod, "run_bridge", fake)
    monkeypatch.setattr(vmod, "_probe_video_seconds", lambda p: 6.0)

    view = vmod.poll(job_id, owner="alice")
    assert view["status"] == "succeeded" and view["asset_id"]
    assert get_asset(view["asset_id"], owner="alice")["stage"] == "rendered"
    assert _usage_rows() and _usage_rows()[0]["units"] == 6.0

    # Re-polling the finalized job must not build another asset or bill again.
    again = vmod.poll(job_id, owner="alice")
    assert again["status"] == "succeeded"
    assert len(_usage_rows()) == 1
