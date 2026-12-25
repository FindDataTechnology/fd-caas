"""M12 视频内容窗口（add-video-content-console）：console_server HTTP 层测试。

起真服务（port=0，后台线程 + http.client）：/ 页面、四个 JSON 读面口径一致、404 / 400 / 405、
/media 200 字节与 Content-Type/Content-Length、.. 与 %2e%2e 越界 403、缺失 404、只读（前后行数不变）、
server_address 端口非 0、`--help` CLI 可用。
"""

import http.client
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from mcp_server.content_loop import cadence, console, console_server, inbox, platform_health
from mcp_server.db import database

MP4_BYTES = b"\x00\x00\x00\x20ftypisom" + b"x" * 64
SECRET = b"TOP-SECRET-BYTES-do-not-leak"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    db_path = tmp_path / "vaas.db"
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    monkeypatch.setattr(database, "DB_PATH", db_path)
    monkeypatch.setattr(database, "VAAS_ROOT", tmp_path)
    monkeypatch.setenv("VAAS_DOWNLOADS_DIR", str(downloads))
    database.init_schema(db_path)
    return {"tmp": tmp_path, "db": db_path, "downloads": downloads}


def _seed(env):
    mp4 = env["downloads"] / "video" / "pub-slug" / "pub-slug.mp4"
    mp4.parent.mkdir(parents=True, exist_ok=True)
    mp4.write_bytes(MP4_BYTES)
    (env["tmp"] / "secret.txt").write_bytes(SECRET)

    conn = database.get_connection()
    try:
        conn.execute(
            "INSERT INTO content_items (id, slug, title, status, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?)",
            ("i-idea", "idea-slug", "Probe Idea", "idea",
             "2026-12-28T04:00:00+00:00", "2026-12-28T04:00:00+00:00"),
        )
        conn.execute(
            "INSERT INTO content_items (id, slug, title, status, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?)",
            ("i-pro", "pro-slug", "Probe Produced", "produced",
             "2026-12-28T02:00:00+00:00", "2026-12-29T06:00:00+00:00"),
        )
        conn.execute(
            "INSERT INTO content_items (id, slug, title, status, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?)",
            ("i-rev", "rev-slug", "Probe Reviewed", "reviewed",
             "2026-12-28T03:00:00+00:00", "2026-12-29T07:00:00+00:00"),
        )
        conn.execute(
            "INSERT INTO content_items (id, slug, title, status, review, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?)",
            ("i-pub", "pub-slug", "Probe Published", "published",
             json.dumps({"passed": True, "reviewer": "rv",
                         "reviewed_at": "2026-12-29T10:00:00+00:00", "issues": []}),
             "2026-12-28T01:00:00+00:00", "2026-12-29T05:00:00+00:00"),
        )
        conn.execute(
            "INSERT INTO assets (id, slug, type, stage, title, file_path, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            ("a-1", "pub-slug", "video", "rendered", "成片",
             "downloads/video/pub-slug/pub-slug.mp4",
             "2026-12-29T04:00:00+00:00", "2026-12-29T04:00:00+00:00"),
        )
        conn.execute(
            "INSERT INTO distribution (asset_id, platform, url, status, published_at, created_at)"
            " VALUES (?,?,?,?,?,?)",
            ("a-1", "xiaohongshu", "https://example.invalid/p/1", "uploaded",
             "2026-12-29T12:00:00+00:00", "2026-12-29T12:00:00+00:00"),
        )
        conn.execute(
            "INSERT INTO comment_threads (id, content_item_id, platform, platform_comment_id,"
            " author, text, category, sentiment, first_seen_at, last_seen_at, status)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            ("t-1", "i-pub", "xiaohongshu", "c1", "u1", "怎么买", "intent", "pos",
             "2026-12-29T13:00:00+00:00", "2026-12-29T13:00:00+00:00", "pending_review"),
        )
        conn.execute(
            "INSERT INTO comment_threads (id, content_item_id, platform, platform_comment_id,"
            " author, text, category, sentiment, first_seen_at, last_seen_at, status)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            ("t-2", "i-pub", "xiaohongshu", "c2", "u2", "投诉", "complaint", "neg",
             "2026-12-29T14:00:00+00:00", "2026-12-29T14:00:00+00:00", "escalated"),
        )
        conn.execute(
            "INSERT INTO comment_messages (thread_id, direction, text, drafted_by, approved_by, sent_at)"
            " VALUES (?,?,?,?,?,?)",
            ("t-1", "out", "私信聊", "engager", None, None),
        )
        conn.execute(
            "INSERT INTO comment_messages (thread_id, direction, text, drafted_by, approved_by, sent_at)"
            " VALUES (?,?,?,?,?,?)",
            ("t-1", "in", "原评论", None, None, "2026-12-29T13:00:00+00:00"),
        )
        conn.execute(
            "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
            " VALUES (?,?,?,?,?)",
            ("i-pub", "xiaohongshu", "2026-12-29T03:00:00+00:00", "probe",
             json.dumps({"status": "ok",
                         "metrics": {"views": 1000, "likes": 100, "comments": 20,
                                     "collects": 30, "shares": 10}})),
        )
        conn.execute(
            "INSERT INTO content_notes (id, kind, content_item_id, note, confidence, expires_at, created_at)"
            " VALUES (?,?,?,?,?,?,?)",
            ("n-1", "lesson", "i-pub",
             json.dumps({"observation": "hook 前 3 秒有提问更好"}, ensure_ascii=False),
             0.7, None, "2026-12-29T15:00:00+00:00"),
        )
    finally:
        conn.close()
    return mp4


@pytest.fixture()
def server(env):
    _seed(env)
    srv = console_server.create_console_server(
        db_path=env["db"], downloads_root=env["downloads"], port=0
    )
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield srv
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)


def _get(port, path):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("GET", path)
    resp = conn.getresponse()
    body = resp.read()
    headers = {k.lower(): v for k, v in resp.getheaders()}
    conn.close()
    return resp.status, headers, body


def _table_counts(db_path):
    conn = database.get_connection(db_path)
    try:
        names = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        ).fetchall()]
        return {n: conn.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0] for n in names}
    finally:
        conn.close()


def test_port_allocated_and_root_html(server):
    port = server.server_address[1]
    assert port != 0

    status, headers, body = _get(port, "/")
    assert status == 200
    assert "text/html" in headers.get("content-type", "")
    assert headers.get("cache-control") == "no-store"
    text = body.decode("utf-8")
    assert "视频内容控制台" in text
    assert "<video" in text
    assert "闸口待办" in text and "本周复盘" in text and "平台健康" in text
    assert "/api/content/platforms" in text
    assert "http://" not in text and "https://" not in text


def test_board_endpoint_matches_module(server):
    port = server.server_address[1]
    status, headers, body = _get(port, "/api/content/board")
    assert status == 200
    assert "application/json" in headers.get("content-type", "")
    data = json.loads(body)
    mod = console.content_board()
    assert data["items"] == mod["items"]
    assert data["total"] == mod["total"] == 4
    assert data["counts_by_status"] == mod["counts_by_status"]
    assert data["available"] is True

    status, _, body = _get(port, "/api/content/board?status=produced")
    assert status == 200
    assert json.loads(body)["total"] == 1

    status, _, body = _get(port, "/api/content/board?limit=abc")
    assert status == 400
    assert json.loads(body) == {"error": "invalid_limit"}


def test_item_endpoint_and_404(server):
    port = server.server_address[1]
    status, _, body = _get(port, "/api/content/item/i-pub")
    assert status == 200
    assert json.loads(body) == console.content_item_view("i-pub")

    status, _, body = _get(port, "/api/content/item/nope")
    assert status == 404
    assert json.loads(body) == {"error": "not_found"}

    status, _, body = _get(port, "/api/content/item/i-pub/extra")
    assert status == 404
    assert json.loads(body) == {"error": "not_found"}


def test_weekly_endpoint(server):
    port = server.server_address[1]
    status, _, body = _get(port, "/api/content/weekly?anchor=2026-12-30")
    assert status == 200
    data = json.loads(body)
    assert data["week_start"] == "2026-12-28"
    assert data["week_end"] == "2027-01-03"
    assert len(data["output"]["slots"]) == 9
    pf = data["effect"]["platforms"]["xiaohongshu"]
    assert pf["engagement_rate_median"] == 0.16
    assert pf["state"] == "no_baseline"
    evs = [e for e in data["evaluations"] if e["metric"] == "engagement_rate"]
    assert evs and evs[0]["state"] == "no_baseline"

    status, _, body = _get(port, "/api/content/weekly?anchor=bad-day")
    assert status == 400
    assert json.loads(body) == {"error": "invalid_day"}


def test_cadence_endpoint_matches_module(server):
    port = server.server_address[1]
    status, _, body = _get(port, "/api/content/cadence?day=2026-12-29")
    assert status == 200
    data = json.loads(body)
    assert data == cadence.build_cadence_board(day="2026-12-29")
    assert data["day"] == "2026-12-29"
    assert len(data["slots"]) == 9 and len(data["members"]) == 7
    assert data["gate_roles"] == ["video-reviewer"]
    assert data["counts"]["slots_total"] == 9

    status, _, body = _get(port, "/api/content/cadence")
    assert status == 200
    assert json.loads(body)["day"] == cadence.normalize_day()

    status, _, body = _get(port, "/api/content/cadence?day=bad-day")
    assert status == 400
    assert json.loads(body) == {"error": "invalid_day"}


def test_inbox_endpoint_matches_module(server):
    port = server.server_address[1]
    status, _, body = _get(port, "/api/content/inbox")
    assert status == 200
    data = json.loads(body)
    mod = inbox.build_inbox()
    assert data["counts"] == mod["counts"] == {"review": 1, "confirm": 1, "reply": 1,
                                               "escalated": 1}
    assert len(data["review"]) == 1 and len(data["confirm"]) == 1
    assert len(data["reply"]) == 1 and len(data["escalated"]) == 1

    status, _, body = _get(port, "/api/content/inbox?limit=0")
    assert status == 400
    assert json.loads(body) == {"error": "invalid_limit"}


def test_platforms_endpoint_matches_board(server):
    port = server.server_address[1]
    status, _, body = _get(port, "/api/content/platforms")
    assert status == 200
    data = json.loads(body)
    assert data["ok"] is True
    board = platform_health.build_board()
    assert data["counts"] == board["counts"]
    assert [p["platform"] for p in data["platforms"]] == ["xiaohongshu", "douyin"]
    for entry in data["platforms"]:
        assert "cookie" in entry and "circuit" in entry and "needs_attention" in entry
    assert data["adapter"]["ok"] is True


def test_unknown_route_and_method_not_allowed(server):
    port = server.server_address[1]
    status, _, body = _get(port, "/nope")
    assert status == 404
    assert json.loads(body) == {"error": "not_found"}

    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("POST", "/")
    resp = conn.getresponse()
    payload = resp.read()
    conn.close()
    assert resp.status == 405
    assert json.loads(payload) == {"error": "method_not_allowed"}


def test_media_served_and_traversal_blocked(server, env):
    port = server.server_address[1]

    status, headers, body = _get(port, "/media/video/pub-slug/pub-slug.mp4")
    assert status == 200
    assert headers.get("content-type") == "video/mp4"
    assert headers.get("content-length") == str(len(MP4_BYTES))
    assert body == MP4_BYTES

    for bad_path in ("/media/video/../secret.txt", "/media/video/%2e%2e/secret.txt"):
        status, _, body = _get(port, bad_path)
        assert status == 403, bad_path
        assert json.loads(body) == {"error": "forbidden"}
        assert SECRET.decode() not in body.decode("utf-8", errors="ignore")

    status, _, body = _get(port, "/media/video/nope/nope.mp4")
    assert status == 404
    assert json.loads(body) == {"error": "not_found"}


def test_read_only_across_requests(server, env):
    port = server.server_address[1]
    before = _table_counts(env["db"])
    for path in ("/", "/api/content/board", "/api/content/item/i-pub",
                 "/api/content/weekly?anchor=2026-12-30", "/api/content/inbox",
                 "/api/content/platforms", "/api/content/item/nope", "/nope"):
        _get(port, path)
    assert _table_counts(env["db"]) == before


def test_cli_help():
    env = dict(os.environ)
    env.setdefault("PYTHONPATH", str(Path(__file__).resolve().parents[1]))
    proc = subprocess.run(
        [sys.executable, "-m", "mcp_server.content_loop.console_server", "--help"],
        capture_output=True, text=True, timeout=60, env=env,
    )
    assert proc.returncode == 0, proc.stderr
    assert "--port" in proc.stdout
    assert "视频内容控制台" in proc.stdout