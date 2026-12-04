"""Generated files are namespaced by owner on disk, not just in the ledger.

(fix-caas-disk-path-owner-scope) The DB slug was `<owner>--<slug>` but the
disk directory was the raw `<slug>`. Two tenants using the same deterministic
slug wrote the same file; the later one overwrote the earlier, and the
earlier tenant's signed URL then served the later tenant's bytes.
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import mcp_server.db.database as database
from mcp_server.db import init_schema, insert_asset  # noqa: F401


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    monkeypatch.setattr(database, "DB_PATH", db)
    init_schema(db)
    return db


@pytest.fixture
def downloads(tmp_path, monkeypatch):
    dl = tmp_path / "downloads"
    dl.mkdir()
    import mcp_server.utils.file_manager as fm
    monkeypatch.setattr(fm, "DOWNLOADS_DIR", dl)
    monkeypatch.setattr(sys.modules["mcp_server.utils"], "DOWNLOADS_DIR", dl)
    return dl


def _as(monkeypatch, owner):
    from mcp_server.generators import runtime as rt
    monkeypatch.setattr(rt, "current_owner", lambda: owner)


def test_same_slug_images_do_not_collide(monkeypatch, downloads):
    from mcp_server.generators import image as imod
    monkeypatch.setattr(imod, "_probe_video_seconds", lambda p: None, raising=False)
    def fake(cmd, ctx, timeout_s=None):
        out = Path(cmd[cmd.index("--output") + 1])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"BYTES-" + ctx["owner"].encode())
        return json.dumps({"ok": True, "model": "m",
                           "images": [{"local_path": str(out), "format": "jpeg"}]})
    monkeypatch.setattr(imod, "run_bridge", fake)

    _as(monkeypatch, "alice")
    a = imod.generate(prompt="hero", slug="hero", output_format="jpeg", n=1)
    _as(monkeypatch, "bob")
    b = imod.generate(prompt="hero", slug="hero", output_format="jpeg", n=1)

    assert a["file_paths"][0] != b["file_paths"][0], "same slug shared one disk path"
    assert (downloads / a["file_paths"][0]).read_bytes() == b"BYTES-alice"
    assert (downloads / b["file_paths"][0]).read_bytes() == b"BYTES-bob"


def test_same_slug_videos_do_not_collide(monkeypatch, downloads):
    from mcp_server.generators import video as vmod
    monkeypatch.setattr(vmod, "_probe_video_seconds", lambda p: 5.0)
    def fake(cmd, ctx, timeout_s=None):
        out = Path(cmd[cmd.index("--output") + 1])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"VID-" + ctx["owner"].encode())
        return json.dumps({"ok": True, "model": "m"})
    monkeypatch.setattr(vmod, "run_bridge", fake)

    _as(monkeypatch, "alice")
    a = vmod.generate(prompt="p", slug="hero", wait=True)
    _as(monkeypatch, "bob")
    b = vmod.generate(prompt="p", slug="hero", wait=True)

    assert a["file_path"] != b["file_path"], "same slug shared one disk path"
    assert (downloads / a["file_path"]).read_bytes() == b"VID-alice"
    assert (downloads / b["file_path"]).read_bytes() == b"VID-bob"


def test_same_owner_replay_is_idempotent(monkeypatch, downloads):
    from mcp_server.generators import video as vmod
    monkeypatch.setattr(vmod, "_probe_video_seconds", lambda p: 5.0)

    def fake(cmd, ctx, timeout_s=None):
        out = Path(cmd[cmd.index("--output") + 1])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"VID-alice")
        return json.dumps({"ok": True, "model": "m"})
    monkeypatch.setattr(vmod, "run_bridge", fake)

    _as(monkeypatch, "alice")
    a = vmod.generate(prompt="p", slug="hero", wait=True)
    b = vmod.generate(prompt="p", slug="hero", wait=True)
    assert a["file_path"] == b["file_path"]
    assert (downloads / a["file_path"]).read_bytes() == b"VID-alice"


def test_same_slug_image_edits_do_not_collide(monkeypatch, downloads, tmp_path):
    """edit() must use the scoped slug for disk, like generate()."""
    import mcp_server.generators.image as imod
    import mcp_server.registry as reg
    owner = {"v": "alice"}
    monkeypatch.setattr(imod, "prepare",
                        lambda *a, **k: {"owner": owner["v"],
                                         "resolved": {"source": "env"}, "env": {}})
    monkeypatch.setattr(reg, "get_generator", lambda t, n: {"provider": "grok", "model": "m"})
    monkeypatch.setattr(imod, "finish", lambda *a, **k: {})

    def fake(cmd, ctx, timeout_s=None):
        out = Path(cmd[cmd.index("--output") + 1])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"EDIT-" + ctx["owner"].encode())
        return json.dumps({"images": [{"local_path": str(out), "format": "png"}],
                           "model": "m"})
    monkeypatch.setattr(imod, "run_bridge", fake)

    owner["v"] = "alice"
    a = imod.edit(source="data:image/png;base64,AAAA", instruction="x", slug="hero")
    owner["v"] = "bob"
    b = imod.edit(source="data:image/png;base64,AAAA", instruction="x", slug="hero")

    assert a["file_paths"][0] != b["file_paths"][0], "edit shared one disk path"
    assert (downloads / a["file_paths"][0]).read_bytes() == b"EDIT-alice"
    assert (downloads / b["file_paths"][0]).read_bytes() == b"EDIT-bob"
