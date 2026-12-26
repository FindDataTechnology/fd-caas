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

from mcp_server.content_loop import cadence, console, console_server, fetchers, inbox, platform_health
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
    monkeypatch.setenv("VAAS_COOKIE_DIR", str(tmp_path / "cookies"))
    database.init_schema(db_path)
    return {"tmp": tmp_path, "db": db_path, "downloads": downloads,
            "cookies": tmp_path / "cookies"}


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
            ("i-pub", "xiaohongshu", "2026-12-29T03:00:00+00:00", "manual:test",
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


TOKEN = "test-console-token"


@pytest.fixture()
def server(env):
    _seed(env)
    srv = console_server.create_console_server(
        db_path=env["db"], downloads_root=env["downloads"], port=0, token=TOKEN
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


def _post(port, path, payload=None, token=TOKEN, raw=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {}
    body = None
    if raw is not None:
        body = raw
        headers["Content-Type"] = "application/json"
    elif payload is not None:
        body = json.dumps(payload)
        headers["Content-Type"] = "application/json"
    if token is not None:
        headers["X-VAAS-Console-Token"] = token
    conn.request("POST", path, body=body, headers=headers)
    resp = conn.getresponse()
    data = resp.read()
    status = resp.status
    conn.close()
    return status, (json.loads(data) if data else None)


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
    assert "同步记录" in text
    assert "指标体系体检" in text
    assert "多周指标趋势" in text
    assert "周报" in text and "生成周报" in text
    assert "/api/content/platforms" in text
    assert "/api/content/sync/history" in text
    assert "/api/content/scorecard" in text
    assert "/api/content/trend" in text
    assert "/api/content/reports" in text
    assert "/api/content/reports/generate" in text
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


def test_scorecard_endpoint(server):
    port = server.server_address[1]
    status, headers, body = _get(port, "/api/content/scorecard?anchor=2026-12-30")
    assert status == 200
    assert "application/json" in headers.get("content-type", "")
    data = json.loads(body)
    assert data["week_start"] == "2026-12-28" and data["week_end"] == "2027-01-03"
    assert data["counts"]["total"] == 24
    assert [l["key"] for l in data["layers"]] == ["output", "quality", "effect", "loop"]
    assert [len(l["metrics"]) for l in data["layers"]] == [9, 3, 10, 2]
    assert data["anchor"] == "2026-12-30"
    layers = {l["key"]: {m["key"]: m for m in l["metrics"]} for l in data["layers"]}
    assert layers["effect"]["engagement_rate"]["platforms"]["xiaohongshu"]["value"] == 0.16
    assert isinstance(data["attention"], list)

    status, _, body = _get(port, "/api/content/scorecard?anchor=bad-day")
    assert status == 400
    assert json.loads(body) == {"error": "invalid_day"}

    status, body = _post(port, "/api/content/scorecard", {})
    assert status == 405
    assert body == {"error": "method_not_allowed"}


def test_trend_endpoint(server):
    port = server.server_address[1]
    status, headers, body = _get(port, "/api/content/trend?weeks=4&anchor=2026-12-30")
    assert status == 200
    assert "application/json" in headers.get("content-type", "")
    data = json.loads(body)
    assert data["weeks_requested"] == 4 and len(data["weeks"]) == 4
    assert [w["week_start"] for w in data["weeks"]] == [
        "2026-12-07", "2026-12-14", "2026-12-21", "2026-12-28",
    ]
    assert data["weeks"][-1]["is_anchor_week"] is True
    assert data["platforms"] == ["xiaohongshu"]
    assert data["weeks"][-1]["alerts_count"] == 1
    assert data["counts"]["latest_alerts"] == 1
    assert data["series"]["weeks"][-1]["week_start"] == "2026-12-28"
    assert data["series"]["platforms"][0]["platform"] == "xiaohongshu"
    assert data["series"]["platforms"][0]["latest"] == data["weeks"][-1]["platforms"]["xiaohongshu"]["engagement_rate_median"]
    assert len(data["series"]["platforms"][0]["points"]) == 4

    status, _, body = _get(port, "/api/content/trend?anchor=2026-12-30")
    assert status == 200 and json.loads(body)["weeks_requested"] == 4

    status, _, body = _get(port, "/api/content/trend?anchor=bad-day")
    assert status == 400
    assert json.loads(body) == {"error": "invalid_day"}

    for bad in ("0", "13", "abc"):
        status, _, body = _get(port, "/api/content/trend?weeks=" + bad)
        assert status == 400
        assert json.loads(body) == {"error": "invalid_weeks"}

    status, body = _post(port, "/api/content/trend", {})
    assert status == 405
    assert body == {"error": "method_not_allowed"}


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
                 "/api/content/weekly?anchor=2026-12-30",
                 "/api/content/scorecard?anchor=2026-12-30",
                 "/api/content/trend?weeks=2&anchor=2026-12-30", "/api/content/inbox",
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


# ─── add-video-console-actions：本地管理动作（令牌门 + 审片 / 回复 / 平台） ───


def test_root_injects_console_token(server):
    port = server.server_address[1]
    status, headers, body = _get(port, "/")
    assert status == 200
    text = body.decode("utf-8")
    assert f'name="vaas-console-token" content="{TOKEN}"' in text
    assert "__VAAS_CONSOLE_TOKEN__" not in text
    assert headers.get("cache-control") == "no-store"


def test_post_requires_token_and_valid_body(server):
    port = server.server_address[1]

    status, data = _post(port, "/api/content/review",
                         {"item": "i-pro", "passed": True}, token=None)
    assert status == 403 and data == {"error": "forbidden"}

    status, data = _post(port, "/api/content/review",
                         {"item": "i-pro", "passed": True}, token="wrong")
    assert status == 403 and data == {"error": "forbidden"}

    status, data = _post(port, "/api/content/review", raw="not-json")
    assert status == 400 and data == {"error": "invalid_body"}

    status, data = _post(port, "/api/content/review", {"item": "i-pro"})
    assert status == 400 and data == {"error": "invalid_body"}

    status, data = _post(port, "/api/content/review",
                         {"item": "i-pro", "passed": "yes"})
    assert status == 400 and data == {"error": "invalid_body"}

    status, data = _post(port, "/api/content/board", {})
    assert status == 405 and data == {"error": "method_not_allowed"}

    status, data = _post(port, "/api/content/nope", {})
    assert status == 404 and data == {"error": "not_found"}

    status, _, data = _get(port, "/api/content/review")
    assert status == 405 and json.loads(data) == {"error": "method_not_allowed"}


def test_review_action_transitions_item(server):
    port = server.server_address[1]

    status, data = _post(port, "/api/content/review", {
        "item": "i-pro", "passed": False, "issues": ["字幕错字"], "reviewer": "operator",
    })
    assert status == 200 and data["ok"] is True and data["passed"] is False
    assert data["status"] == "produced"
    assert console.content_item_view("i-pro")["item"]["status"] == "produced"

    status, data = _post(port, "/api/content/review", {
        "item": "pro-slug", "passed": True, "reviewer": "operator",
        "checks": {"copyright": True, "captions": True, "claims": True,
                   "platform_policy": True},
    })
    assert status == 200 and data["ok"] is True and data["status"] == "reviewed"
    detail = console.content_item_view("i-pro")
    assert detail["item"]["status"] == "reviewed"
    assert detail["review"]["passed"] is True
    assert detail["review"]["reviewer"] == "operator"

    status, data = _post(port, "/api/content/review", {
        "item": "nope", "passed": True,
    })
    assert status == 404 and data["ok"] is False and data["error"] == "not_found"

    status, data = _post(port, "/api/content/review", {
        "item": "i-pro", "passed": True,
    })
    assert status == 200 and data["ok"] is False and data["error"] == "invalid_status"


def test_reply_approve_and_record_actions(server, env):
    from mcp_server.content_loop import reply

    port = server.server_address[1]
    calls = []

    def fake_transport(platform, post_url, platform_comment_id, text, *, timeout=30):
        calls.append((platform, post_url, platform_comment_id, text))
        return {"platform_reply_id": "r-900", "via": "fake"}

    reply.set_transport(fake_transport)
    try:
        status, data = _post(port, "/api/content/reply/approve", {
            "thread_id": "t-1", "approved_by": "operator",
        })
        assert status == 200 and data["ok"] is True and data["sent"] is True
        assert data["thread_status"] == "replied"
        assert data["platform_reply_id"] == "r-900"
        assert calls == [("xiaohongshu", "https://example.invalid/p/1", "c1", "私信聊")]
    finally:
        reply.set_transport(None)

    conn = database.get_connection(env["db"])
    try:
        thread = conn.execute(
            "SELECT status FROM comment_threads WHERE id = ?", ("t-1",)
        ).fetchone()
        assert thread["status"] == "replied"
        msg = conn.execute(
            "SELECT sent_at, approved_by FROM comment_messages"
            " WHERE thread_id = ? AND direction = 'out'", ("t-1",)
        ).fetchone()
        assert msg["sent_at"] is not None and msg["approved_by"] == "operator"
        sent_logs = conn.execute(
            "SELECT COUNT(*) FROM reply_log WHERE thread_id = ? AND action = 'sent'",
            ("t-1",),
        ).fetchone()[0]
        assert sent_logs == 1
    finally:
        conn.close()

    status, data = _post(port, "/api/content/reply/record", {
        "thread_id": "t-2", "outcome": "ignored", "note": "广告不处理",
    })
    assert status == 200 and data["ok"] is True and data["status"] == "ignored"
    conn = database.get_connection(env["db"])
    try:
        assert conn.execute(
            "SELECT status FROM comment_threads WHERE id = ?", ("t-2",)
        ).fetchone()["status"] == "ignored"
    finally:
        conn.close()

    status, data = _post(port, "/api/content/reply/record", {
        "thread_id": "t-1", "outcome": "bogus",
    })
    assert status == 200 and data["ok"] is False and data["error"] == "invalid_outcome"

    status, data = _post(port, "/api/content/reply/approve", {"thread_id": "nope"})
    assert status == 404 and data["ok"] is False and data["error"] == "not_found"


def test_platform_reset_and_probe_actions(server, env):
    port = server.server_address[1]
    for _ in range(3):
        platform_health.record_failure("xiaohongshu", "api_changed", "boom")
    assert platform_health.get_state("xiaohongshu")["status"] == "paused"

    status, data = _post(port, "/api/content/platforms/reset", {
        "platform": "xiaohongshu", "by": "operator",
    })
    assert status == 200 and data["ok"] is True and data["status"] == "healthy"
    assert data["consecutive_failures"] == 0
    assert data["last_reset_by"] == "operator"

    status, data = _post(port, "/api/content/platforms/reset", {"platform": "weibo"})
    assert status == 404 and data["ok"] is False and data["error"] == "unknown_platform"

    account_dir = env["cookies"] / "xiaohongshu_uploader"
    account_dir.mkdir(parents=True, exist_ok=True)
    (account_dir / "account.json").write_text(json.dumps({
        "cookies": [{"name": "web_session", "value": "probe-v1",
                     "domain": ".xiaohongshu.com", "path": "/",
                     "expires": 4102444800}],
    }), encoding="utf-8")

    calls = []

    def fake_probe(platform, url, *, cookies, timeout, profile):
        calls.append((platform, url))
        return {"comments_seen": 2, "steps": {
            "cookie": "ok", "comment_api": "ok", "comment_node": "ok",
            "reply_button": "ok", "reply_input": "ok",
        }}

    platform_health.set_probe_driver(fake_probe)
    try:
        status, data = _post(port, "/api/content/platforms/probe", {
            "platform": "xiaohongshu", "url": "https://example.invalid/p/1",
        })
        assert status == 200 and data["ok"] is True
        assert data["platform"] == "xiaohongshu"
        assert data["probe"]["steps"]["reply_input"] == "ok"
        assert data["probe"]["comments_seen"] == 2
        assert calls == [("xiaohongshu", "https://example.invalid/p/1")]
        st = platform_health.get_state("xiaohongshu")
        assert st["last_probe_result"]["ok"] is True
        assert st["status"] == "healthy"
    finally:
        platform_health.set_probe_driver(None)

    status, data = _post(port, "/api/content/platforms/probe", {"platform": "weibo"})
    assert status == 404 and data["ok"] is False and data["error"] == "unknown_platform"

def test_sync_route_token_validation_and_filters(server, env, monkeypatch):
    port = server.server_address[1]
    monkeypatch.setenv("VAAS_PLATFORM_FETCH", "1")
    account_dir = env["cookies"] / "xiaohongshu_uploader"
    account_dir.mkdir(parents=True, exist_ok=True)
    (account_dir / "account.json").write_text(json.dumps({
        "cookies": [{"name": "web_session", "value": "sync-v1",
                     "domain": ".xiaohongshu.com", "path": "/",
                     "expires": 4102444800}],
    }), encoding="utf-8")

    calls = []

    def fake(url, **kw):
        calls.append({"url": url, **kw})
        if kw["kind"] == "comments":
            return {"data": {"comments": [
                {"id": "c9", "content": "新增评论", "user_info": {"nickname": "甲"}}
            ]}}
        return {"data": {"view_count": 500, "liked_count": 50, "comment_count": 20,
                         "collected_count": 5, "share_count": 2}}

    fetchers.set_transport(fake)
    try:
        status, data = _post(port, "/api/content/sync", {}, token=None)
        assert status == 403 and data == {"error": "forbidden"}
        for payload in ({"limit": 0}, {"limit": 101}, {"limit": True},
                        {"comments": False, "metrics": False}, {"comments": "yes"},
                        {"item": 123}, {"platform": 123}):
            status, data = _post(port, "/api/content/sync", payload)
            assert status == 400 and data == {"error": "invalid_body"}, payload
        status, data = _post(port, "/api/content/sync", {"item": "nope"})
        assert status == 404 and data["ok"] is False and data["error"] == "not_found"
        status, data = _post(port, "/api/content/sync", {"platform": "weibo"})
        assert status == 404 and data["ok"] is False and data["error"] == "unknown_platform"

        status, data = _post(port, "/api/content/sync",
                             {"platform": "xiaohongshu", "limit": 5})
        assert status == 200 and data["ok"] is True
        assert data["targets"] == 1 and data["succeeded"] == 1 and data["failed"] == 0
        assert data["totals"]["comments"]["ok"] == 1
        assert data["totals"]["comments"]["inserted"] == 1
        assert data["totals"]["comments"]["updated"] == 0
        assert data["totals"]["metrics"]["ok"] == 1
        assert [c["kind"] for c in calls] == ["comments", "metrics"]
        assert all(c["url"] == "https://example.invalid/p/1" for c in calls)
        assert calls[0]["limit"] == 5

        calls.clear()
        status, data = _post(port, "/api/content/sync",
                             {"item": "pub-slug", "comments": False})
        assert status == 200 and data["ok"] is True and data["targets"] == 1
        assert data["comments"] is False and data["metrics"] is True
        assert "comments" not in data["results"][0]
        assert [c["kind"] for c in calls] == ["metrics"]

        # 同步记录：两次成功的 console 触发都在，且 trigger 为 console
        status, headers, body = _get(port, "/api/content/sync/history?limit=5")
        assert status == 200 and "application/json" in headers["content-type"]
        hist = json.loads(body)
        assert hist["ok"] is True and hist["total"] == 2 and hist["count"] == 2
        assert [r["trigger"] for r in hist["runs"]] == ["console", "console"]
        assert all(r["ok"] is True for r in hist["runs"])
        assert hist["runs"][0]["id"] > hist["runs"][1]["id"]
        status, _, body = _get(port, "/api/content/sync/history?limit=1")
        limited = json.loads(body)
        assert status == 200 and limited["total"] == 2 and limited["count"] == 1
        assert limited["latest"]["id"] == hist["runs"][0]["id"]
        for bad in ("0", "101", "abc", "5.5"):
            status, _, body = _get(port, f"/api/content/sync/history?limit={bad}")
            assert status == 400 and json.loads(body) == {"error": "invalid_limit"}, bad
        status, data = _post(port, "/api/content/sync/history", {})
        assert status == 405 and data == {"error": "method_not_allowed"}

        monkeypatch.delenv("VAAS_PLATFORM_FETCH", raising=False)
        status, data = _post(port, "/api/content/sync", {})
        assert status == 200 and data["ok"] is False and data["error"] == "fetch_disabled"
        assert data["run_id"]

        status, _, body = _get(port, "/api/content/sync/history")
        after = json.loads(body)
        assert status == 200 and after["total"] == 3
        assert after["latest"]["id"] == data["run_id"]
        assert after["latest"]["ok"] is False and after["latest"]["error"] == "fetch_disabled"
        assert after["latest"]["trigger"] == "console"
        assert after["runs"][1]["ok"] is True

        status, headers, body = _get(port, "/")
        html = body.decode("utf-8")
        assert status == 200
        assert "采集全部" in html and "/api/content/sync" in html
        assert "同步记录" in html and "/api/content/sync/history" in html
    finally:
        fetchers.set_transport(None)

def test_reports_endpoints_and_generate_flow(server, env):
    port = server.server_address[1]

    status, headers, body = _get(port, "/api/content/reports")
    assert status == 200 and "application/json" in headers["content-type"]
    assert json.loads(body) == {
        "ok": True, "version": 1, "total": 0, "count": 0,
        "latest": None, "reports": [],
    }
    for bad in ("0", "101", "abc", "5.5"):
        status, _, body = _get(port, f"/api/content/reports?limit={bad}")
        assert status == 400 and json.loads(body) == {"error": "invalid_limit"}, bad

    status, data = _post(port, "/api/content/reports/generate", {"anchor": "2026-12-30"}, token=None)
    assert status == 403 and data == {"error": "forbidden"}

    status, data = _post(port, "/api/content/reports/generate", {"anchor": "bad"})
    assert status == 400 and data == {"error": "invalid_day"}
    status, data = _post(port, "/api/content/reports/generate", {"anchor": "2026-12-30", "weeks": 0})
    assert status == 400 and data == {"error": "invalid_weeks"}
    for bad_body in ({"anchor": "2026-12-30", "weeks": "4"},
                     {"anchor": "2026-12-30", "weeks": True},
                     {"anchor": "2026-12-30", "force": "yes"}):
        status, data = _post(port, "/api/content/reports/generate", bad_body)
        assert status == 400 and data == {"error": "invalid_body"}, bad_body
    status, data = _post(port, "/api/content/reports/generate", raw=b"not-json")
    assert status == 400 and data == {"error": "invalid_body"}
    status, data = _post(port, "/api/content/reports/generate", payload=None)
    assert status == 400 and data == {"error": "invalid_body"}

    before = _table_counts(env["db"])
    status, data = _post(port, "/api/content/reports/generate", {"anchor": "2026-12-30"})
    assert status == 200 and data["ok"] is True and data["not_due"] is False
    rep = data["report"]
    assert rep["trigger"] == "console"
    assert rep["week_start"] == "2026-12-28" and rep["week_end"] == "2027-01-03"
    assert "# 视频内容飞轮周报（2026-12-28 ~ 2027-01-03）" in rep["markdown"]
    assert rep["summary"]["anchor"] == "2026-12-30"

    status, ctx, body = _get(port, "/api/content/reports?limit=5")
    hist = json.loads(body)
    assert status == 200 and ctx["content-type"].startswith("application/json")
    assert hist["ok"] is True and hist["total"] == 1 and hist["count"] == 1
    assert hist["latest"]["id"] == rep["id"]
    assert hist["reports"][0]["markdown"] == rep["markdown"]
    assert hist["reports"][0]["summary"]["version"] == 1

    status, data = _post(port, "/api/content/reports/generate", {"anchor": "2026-12-31"})
    assert status == 200 and data["ok"] is True and data["not_due"] is True
    assert data["reason"] == "already_generated" and data["report"]["id"] == rep["id"]
    status, _, body = _get(port, "/api/content/reports")
    assert json.loads(body)["total"] == 1

    status, data = _post(port, "/api/content/reports/generate",
                         {"anchor": "2026-12-31", "force": True})
    assert status == 200 and data["ok"] is True and data["not_due"] is False
    assert data["report"]["id"] > rep["id"]
    status, _, body = _get(port, "/api/content/reports")
    after = json.loads(body)
    assert after["total"] == 2 and after["latest"]["id"] == data["report"]["id"]

    # 读接口只读：GET 前后各表行数不变
    c1 = _table_counts(env["db"])
    status, _, _ = _get(port, "/api/content/reports?limit=10")
    assert status == 200
    c2 = _table_counts(env["db"])
    assert c1 == c2
    assert c1["weekly_reports"] == 2 and before["weekly_reports"] == 0

    status, data = _post(port, "/api/content/reports", {})
    assert status == 405 and data == {"error": "method_not_allowed"}
    # GET 写路由 → 405；POST 只读路由 → 405
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("GET", "/api/content/reports/generate")
    resp = conn.getresponse()
    body = resp.read()
    conn.close()
    assert resp.status == 405 and json.loads(body) == {"error": "method_not_allowed"}
