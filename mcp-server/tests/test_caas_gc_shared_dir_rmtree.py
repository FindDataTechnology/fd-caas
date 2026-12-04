"""GC must never rmtree a shared directory or the downloads root.

(fix-caas-gc-shared-dir-rmtree) The startup asset GC used to rmtree the
*parent directory* of any asset file_path that sat inside downloads/. A row
pointing at a shared seed (`bgm/theme.mp3`) therefore wiped the global BGM
library; a bare filename wiped downloads/ itself.
"""

import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import mcp_server.db.database as database


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    monkeypatch.setattr(database, "DB_PATH", db)
    database.init_schema(db)
    return db


@pytest.fixture
def downloads(tmp_path, monkeypatch):
    dl = tmp_path / "downloads"
    dl.mkdir()
    monkeypatch.setattr(sys.modules["mcp_server.utils"], "DOWNLOADS_DIR", dl)
    import mcp_server.utils.file_manager as fm
    monkeypatch.setattr(fm, "DOWNLOADS_DIR", dl)
    return dl


def _aged_asset(file_path, owner="service"):
    from mcp_server.db import insert_asset, get_connection
    aid = insert_asset(type="video", slug=f"gc-{abs(hash(file_path))}", stage="rendered")
    conn = get_connection()
    conn.execute(
        "UPDATE assets SET created_at = '2000-01-01T00:00:00+00:00', file_path = ?, owner = ? "
        "WHERE id = ?", (file_path, owner, aid))
    conn.commit()
    conn.close()
    return aid


def test_shared_bgm_dir_survives(downloads):
    """An expired row `bgm/theme.mp3` must not wipe the whole seed library."""
    import importlib
    main_mod = importlib.import_module("mcp_server.main")
    bgm = downloads / "bgm"
    bgm.mkdir()
    (bgm / "theme.mp3").write_bytes(b"seed")
    (bgm / "other.mp3").write_bytes(b"seed")  # unreferenced sibling must survive
    _aged_asset("bgm/theme.mp3")

    main_mod.gc_expired_artifacts(now=time.time())

    assert bgm.is_dir(), "shared bgm directory was removed"
    assert (bgm / "other.mp3").exists(), "unrelated shared seed was removed"


def test_bare_filename_keeps_downloads_root(downloads):
    import importlib
    main_mod = importlib.import_module("mcp_server.main")
    (downloads / "keep").mkdir()
    (downloads / "keep" / "x.mp4").write_bytes(b"x")
    _aged_asset("stray.mp4")

    main_mod.gc_expired_artifacts(now=time.time())

    assert (downloads / "keep" / "x.mp4").exists(), "downloads root content was wiped"


def test_owner_scoped_dir_is_reclaimed(downloads):
    """A directory that belongs to the asset (owner-scoped slug) still goes."""
    import importlib
    main_mod = importlib.import_module("mcp_server.main")
    d = downloads / "images" / "alice--hero"
    d.mkdir(parents=True)
    (d / "alice--hero_00.jpeg").write_bytes(b"img")
    _aged_asset("images/alice--hero/alice--hero_00.jpeg", owner="alice")

    main_mod.gc_expired_artifacts(now=time.time())

    assert not d.exists(), "asset-owned directory should be reclaimed"
