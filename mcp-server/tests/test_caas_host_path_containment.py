"""Hosted file inputs are confined to the caller's own downloads scope.

(fix-caas-host-path-containment) doc/render/tts/video accepted any absolute
path (or any existing path) as an input. A tenant could read /etc/passwd or
another tenant's downloads and render it into their own downloadable artifact.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import mcp_server.db.database as database
from mcp_server.db import init_schema


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    monkeypatch.setattr(database, "DB_PATH", db)
    init_schema(db)
    return db


@pytest.fixture
def downloads(tmp_path, monkeypatch):
    dl = tmp_path / "downloads"
    (dl / "audio" / "alice--me").mkdir(parents=True)
    (dl / "audio" / "bob--other").mkdir(parents=True)
    (dl / "audio" / "alice--me" / "voice.mp3").write_bytes(b"mine")
    (dl / "audio" / "bob--other" / "secret.mp3").write_bytes(b"theirs")
    import mcp_server.utils.file_manager as fm
    monkeypatch.setattr(fm, "DOWNLOADS_DIR", dl)
    monkeypatch.setattr(sys.modules["mcp_server.utils"], "DOWNLOADS_DIR", dl)
    import mcp_server.tools.doc_render as dmod
    import mcp_server.generators.tts as tmod
    monkeypatch.setattr(dmod, "DOWNLOADS_DIR", dl)
    monkeypatch.setattr(tmod, "DOWNLOADS_DIR", dl)
    return dl


def _render_owner(monkeypatch, owner):
    import mcp_server.tools.render as rmod
    monkeypatch.setattr(rmod, "current_owner", lambda: owner)


def test_render_refuses_absolute_host_path(monkeypatch, downloads):
    import mcp_server.tools.render as rmod
    _render_owner(monkeypatch, "alice")
    with pytest.raises(ValueError, match="outside the tenant"):
        rmod._resolve_input_file("/etc/passwd")


def test_render_refuses_other_tenant_path(monkeypatch, downloads):
    import mcp_server.tools.render as rmod
    _render_owner(monkeypatch, "alice")
    with pytest.raises(ValueError, match="not owned"):
        rmod._resolve_input_file("audio/bob--other/secret.mp3")


def test_render_accepts_own_download(monkeypatch, downloads):
    import mcp_server.tools.render as rmod
    _render_owner(monkeypatch, "alice")
    p = rmod._resolve_input_file("audio/alice--me/voice.mp3")
    assert p.is_file() and p.read_bytes() == b"mine"


def test_render_refuses_dotdot_and_symlink_escape(monkeypatch, downloads):
    import mcp_server.tools.render as rmod
    _render_owner(monkeypatch, "alice")
    with pytest.raises(ValueError):
        rmod._resolve_input_file("audio/alice--me/../../../etc/passwd")
    link = downloads / "audio" / "alice--me" / "link.mp3"
    link.symlink_to("/etc/passwd")
    with pytest.raises(ValueError):
        rmod._resolve_input_file("audio/alice--me/link.mp3")


def test_render_local_service_unchanged(monkeypatch, downloads):
    import mcp_server.tools.render as rmod
    _render_owner(monkeypatch, "service")
    assert rmod._resolve_input_file("/etc/passwd") == Path("/etc/passwd")


def test_doc_render_refuses_outside_and_reads_own(monkeypatch, downloads):
    import mcp_server.tools.doc_render as dmod
    monkeypatch.setattr(dmod, "current_owner", lambda: "alice")
    with pytest.raises(ValueError):
        dmod._read_source("/etc/passwd")
    body, kind = dmod._read_source("audio/alice--me/voice.mp3")
    assert "mine" in body


def test_tts_refuses_other_tenant_text_file(monkeypatch, downloads):
    import mcp_server.generators.tts as tmod
    monkeypatch.setattr(tmod, "current_owner", lambda: "alice")
    with pytest.raises(ValueError):
        tmod.synthesize(file_path="audio/bob--other/secret.mp3", format="mp3")


def test_video_first_frame_refuses_other_tenant(monkeypatch, downloads):
    import mcp_server.generators.video as vmod
    other = downloads / "audio" / "bob--other" / "secret.mp3"
    with pytest.raises(ValueError, match="not owned"):
        vmod.resolve_first_frame(str(other), owner="alice")


# ─── image.edit() source/references/mask (missed entry point) ─────────────

def _patch_edit(monkeypatch, owner):
    import mcp_server.generators.image as imod
    import mcp_server.registry as reg
    monkeypatch.setattr(imod, "prepare",
                        lambda *a, **k: {"owner": owner,
                                         "resolved": {"source": "env"}, "env": {}})
    monkeypatch.setattr(reg, "get_generator", lambda t, n: {"provider": "grok", "model": "m"})
    called = []
    monkeypatch.setattr(imod, "run_bridge",
                        lambda *a, **k: called.append(1) or json.dumps({"images": []}))
    return imod, called


def test_image_edit_refuses_absolute_source(monkeypatch, downloads):
    imod, called = _patch_edit(monkeypatch, "alice")
    with pytest.raises(ValueError):
        imod.edit(source="/etc/passwd", instruction="make it blue", slug="e1")
    assert called == [], "bridge must not see an out-of-scope source path"


def test_image_edit_refuses_other_tenant_reference(monkeypatch, downloads):
    imod, called = _patch_edit(monkeypatch, "alice")
    with pytest.raises(ValueError):
        imod.edit(source="data:image/png;base64,AAAA", instruction="x",
                  references=["audio/bob--other/secret.mp3"], slug="e2")
    assert called == []


def test_image_edit_refuses_other_tenant_mask(monkeypatch, downloads):
    imod, called = _patch_edit(monkeypatch, "alice")
    with pytest.raises(ValueError):
        imod.edit(source="data:image/png;base64,AAAA", instruction="x",
                  mask="audio/bob--other/secret.mp3", slug="e3")
    assert called == []


# ─── typed_scenes.alignment._resolve_file (absolute direct use) ───────────

def test_typed_scenes_resolve_file_refuses_host_path(monkeypatch, downloads):
    import mcp_server.tools.typed_scenes.alignment as al
    monkeypatch.setattr(al, "DOWNLOADS_DIR", downloads)
    monkeypatch.setattr(al, "current_owner", lambda: "alice")
    with pytest.raises(ValueError):
        al._resolve_file("/etc/passwd")


def test_typed_scenes_resolve_file_accepts_own(monkeypatch, downloads):
    import mcp_server.tools.typed_scenes.alignment as al
    monkeypatch.setattr(al, "DOWNLOADS_DIR", downloads)
    monkeypatch.setattr(al, "current_owner", lambda: "alice")
    p = al._resolve_file("audio/alice--me/voice.mp3")
    assert p.is_file() and p.read_bytes() == b"mine"
