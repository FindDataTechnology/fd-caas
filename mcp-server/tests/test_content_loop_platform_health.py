"""add-video-platform-adapters：平台健康 / 熔断 / 干跑探针 / cookie 过期检查测试。"""

import json
import time

import pytest

from mcp_server.content_loop import fetchers, platform_health, reply_send
from mcp_server.content_loop.reply_send import ReplySendError
from mcp_server.db import database
from mcp_server.tools import content_loop as tools_cl


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    db_path = tmp_path / "vaas.db"
    cookie_dir = tmp_path / "cookies"
    cookie_dir.mkdir()
    monkeypatch.setattr(database, "DB_PATH", db_path)
    monkeypatch.setattr(database, "VAAS_ROOT", tmp_path)
    monkeypatch.setenv("VAAS_COOKIE_DIR", str(cookie_dir))
    monkeypatch.setenv("VAAS_PLATFORM_FETCH", "1")
    monkeypatch.delenv("VAAS_PLATFORM_ADAPTERS", raising=False)
    database.init_schema(db_path)
    fetchers.set_transport(None)
    reply_send.set_driver(None)
    platform_health.set_probe_driver(None)
    yield {"tmp": tmp_path, "db": db_path, "cookies": cookie_dir}
    fetchers.set_transport(None)
    reply_send.set_driver(None)
    platform_health.set_probe_driver(None)


def _write_account(cookie_dir, platform="xiaohongshu", cookies=None):
    rel = f"{platform}_uploader"
    (cookie_dir / rel).mkdir(parents=True, exist_ok=True)
    cookies = cookies if cookies is not None else [
        {"name": "web_session", "value": "v1", "domain": ".xiaohongshu.com", "path": "/"}
    ]
    (cookie_dir / rel / "account.json").write_text(
        json.dumps({"cookies": cookies}), encoding="utf-8"
    )


def _seed_distribution(tmp_path, platform="xiaohongshu"):
    conn = database.get_connection()
    try:
        conn.execute(
            "INSERT INTO content_items (id, slug, title, status, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?)",
            ("i-1", "s-1", "t", "published", "2026-12-26T00:00:00+00:00",
             "2026-12-26T00:00:00+00:00"),
        )
        for asset_id, url, ts in (
            ("a-1", "https://x/old", "2026-12-26T01:00:00+00:00"),
            ("a-2", "https://x/new", "2026-12-26T02:00:00+00:00"),
        ):
            conn.execute(
                "INSERT INTO assets (id, slug, type, stage, title, file_path, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (asset_id, asset_id, "video", "rendered", "成片",
                 f"downloads/video/{asset_id}/{asset_id}.mp4",
                 "2026-12-26T00:00:00+00:00", "2026-12-26T00:00:00+00:00"),
            )
            conn.execute(
                "INSERT INTO distribution (asset_id, platform, url, status, published_at, created_at)"
                " VALUES (?,?,?,?,?,?)",
                (asset_id, platform, url, "uploaded", ts, ts),
            )
    finally:
        conn.close()


# ─── cookie 过期检查 ─────────────────────────────────────────────────────────


def test_cookie_status_missing_points_to_login_portal(env):
    ck = platform_health.cookie_status("xiaohongshu")
    assert ck["present"] is False and ck["ok"] is False
    assert ck["cookies_count"] == 0
    assert "fd-vaas-login" in ck["hint"]


def test_cookie_status_empty_cookies(env):
    _write_account(env["cookies"], cookies=[])
    ck = platform_health.cookie_status("xiaohongshu")
    assert ck["present"] is True and ck["ok"] is False
    assert "cookies 为空" in ck["hint"]


def test_cookie_status_valid_future_expiry(env):
    future = int(time.time()) + 7 * 86400
    _write_account(env["cookies"], cookies=[
        {"name": "a", "value": "v", "expires": future},
        {"name": "b", "value": "v", "expires": -1},
    ])
    ck = platform_health.cookie_status("xiaohongshu")
    assert ck["ok"] is True and ck["expired"] is False
    assert ck["expires_known"] is True and ck["expires_at"]
    assert ck["expiring_within_24h"] is False
    assert ck["cookies_count"] == 2


def test_cookie_status_expiring_within_24h(env):
    soon = int(time.time()) + 3600
    _write_account(env["cookies"], cookies=[{"name": "a", "value": "v", "expires": soon}])
    ck = platform_health.cookie_status("xiaohongshu")
    assert ck["ok"] is True and ck["expiring_within_24h"] is True
    assert "24 小时" in ck["hint"] and "fd-vaas-login" in ck["hint"]


def test_cookie_status_expired(env):
    past = int(time.time()) - 3600
    _write_account(env["cookies"], cookies=[{"name": "a", "value": "v", "expires": past}])
    ck = platform_health.cookie_status("xiaohongshu")
    assert ck["ok"] is False and ck["expired"] is True
    assert "已过期" in ck["hint"] and "fd-vaas-login" in ck["hint"]


def test_cookie_status_session_cookies_only(env):
    _write_account(env["cookies"], cookies=[{"name": "a", "value": "v", "expires": -1}])
    ck = platform_health.cookie_status("xiaohongshu")
    assert ck["ok"] is True and ck["expires_known"] is False and ck["expired"] is False


# ─── 熔断状态机 ──────────────────────────────────────────────────────────────


def test_circuit_failures_degrade_then_pause_then_success_clears(env):
    st = platform_health.record_failure("xiaohongshu", "login_required", "no cookie")
    assert st["status"] == "degraded" and st["consecutive_failures"] == 1
    st = platform_health.record_failure("xiaohongshu", "login_required", "no cookie")
    assert st["status"] == "degraded" and st["consecutive_failures"] == 2
    assert platform_health.is_paused("xiaohongshu") is None
    st = platform_health.record_failure("xiaohongshu", "login_required", "no cookie")
    assert st["status"] == "paused" and st["consecutive_failures"] == 3
    assert st["paused_at"] and "login_required" in st["paused_reason"]
    assert "fd-vaas-login" in st["paused_reason"]
    paused = platform_health.is_paused("xiaohongshu")
    assert paused and paused["consecutive_failures"] == 3
    assert "fd-vaas-login" in paused["hint"]

    st = platform_health.record_success("xiaohongshu", kind="probe")
    assert st["status"] == "healthy" and st["consecutive_failures"] == 0
    assert st["paused_at"] is None and st["paused_reason"] is None
    assert platform_health.is_paused("xiaohongshu") is None


def test_reset_clears_circuit_and_records_actor(env):
    for _ in range(3):
        platform_health.record_failure("douyin", "fetch_failed", "boom")
    assert platform_health.is_paused("douyin") is not None
    state = platform_health.reset("douyin", by="ops")
    assert state["status"] == "healthy" and state["consecutive_failures"] == 0
    assert state["last_reset_by"] == "ops" and state["last_reset_at"]
    assert state["last_error"] == "fetch_failed"  # 保留现场
    assert platform_health.is_paused("douyin") is None


def test_threshold_override_in_profile(tmp_path, monkeypatch, env):
    data = json.loads(platform_health.platform_adapters.DEFAULT_PATH.read_text(encoding="utf-8"))
    data["circuit"]["failure_threshold"] = 2
    p = tmp_path / "adapters.json"
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("VAAS_PLATFORM_ADAPTERS", str(p))
    assert platform_health.record_failure("xiaohongshu", "login_required")["status"] == "degraded"
    assert platform_health.record_failure("xiaohongshu", "login_required")["status"] == "paused"


# ─── 健康读面 ────────────────────────────────────────────────────────────────


def test_build_board_without_cookies_flags_attention(env):
    board = platform_health.build_board()
    assert board["adapter"]["ok"] is True
    assert board["adapter"]["version"] >= 1
    assert board["adapter"]["source"].endswith("scripts/policy/platform-adapters.json")
    names = [p["platform"] for p in board["platforms"]]
    assert names == ["xiaohongshu", "douyin"]
    assert board["counts"] == {"total": 2, "healthy": 0, "degraded": 0, "paused": 0, "attention": 2}
    for entry in board["platforms"]:
        assert entry["needs_attention"] is True
        assert entry["reasons"] == ["login_required"]
        assert entry["cookie"]["ok"] is False
        assert "fd-vaas-login" in entry["hint"]
        assert entry["circuit"]["failure_threshold"] == 3
        assert entry["circuit"]["consecutive_failures"] == 0


def test_build_board_with_valid_cookies_is_healthy(env):
    _write_account(env["cookies"], "xiaohongshu")
    _write_account(env["cookies"], "douyin", cookies=[
        {"name": "sessionid", "value": "v", "expires": int(time.time()) + 86400 * 5}
    ])
    board = platform_health.build_board()
    assert board["counts"] == {"total": 2, "healthy": 2, "degraded": 0, "paused": 0, "attention": 0}
    for entry in board["platforms"]:
        assert entry["needs_attention"] is False
        assert entry["hint"] is None
        assert entry["cookie"]["ok"] is True
    assert platform_health.build_entry("kuaishou") is None


def test_build_entry_paused_with_missing_cookie_combines_hint(env):
    for _ in range(3):
        platform_health.record_failure("xiaohongshu", "api_changed", "未捕获到评论接口响应")
    entry = platform_health.build_entry("xiaohongshu")
    assert entry["status"] == "paused" and entry["needs_attention"] is True
    assert "circuit_paused" in entry["reasons"] and "login_required" in entry["reasons"]
    assert "api_changed" in entry["hint"]
    assert "fd-vaas-login" in entry["hint"] and "platform_health_reset" in entry["hint"]
    assert entry["circuit"]["paused"] is True


# ─── fetchers 熔断门与记账 ───────────────────────────────────────────────────


def test_fetch_records_login_required_and_success_resets(env):
    out = fetchers.fetch_comments("xiaohongshu", "https://x/1")
    assert out["ok"] is False and out["error"] == "login_required"
    st = platform_health.get_state("xiaohongshu")
    assert st["status"] == "degraded" and st["consecutive_failures"] == 1
    assert st["last_error"] == "login_required"

    _write_account(env["cookies"], "xiaohongshu")
    fetchers.set_transport(lambda *a, **k: {"data": {"comments": [{"id": "c1", "content": "hi"}]}})
    out = fetchers.fetch_comments("xiaohongshu", "https://x/1")
    assert out["ok"] is True and out["items"] == 1
    st = platform_health.get_state("xiaohongshu")
    assert st["status"] == "healthy" and st["consecutive_failures"] == 0
    assert st["last_success_at"]


def test_fetch_paused_does_not_call_transport_until_reset(env):
    _write_account(env["cookies"], "xiaohongshu")
    calls = []

    def boom(*a, **k):
        calls.append(1)
        raise RuntimeError("接口改版")

    fetchers.set_transport(boom)
    for i in range(3):
        out = fetchers.fetch_comments("xiaohongshu", "https://x/1")
        assert out["ok"] is False and out["error"] == "fetch_failed"
    assert len(calls) == 3
    assert platform_health.get_state("xiaohongshu")["status"] == "paused"

    out = fetchers.fetch_comments("xiaohongshu", "https://x/1")
    assert out["ok"] is False and out["error"] == "platform_paused"
    assert out["platform"] == "xiaohongshu" and out["hint"]
    assert len(calls) == 3  # 熔断后不触网

    assert tools_cl.platform_health_reset("xiaohongshu", by="ops")["ok"] is True
    fetchers.set_transport(lambda *a, **k: {"data": {"comments": []}})
    assert fetchers.fetch_comments("xiaohongshu", "https://x/1")["ok"] is True
    assert platform_health.get_state("xiaohongshu")["status"] == "healthy"


def test_fetch_not_recorded_when_disabled_or_unknown_or_missing_url(env, monkeypatch):
    monkeypatch.setenv("VAAS_PLATFORM_FETCH", "0")
    assert fetchers.fetch_comments("xiaohongshu", "https://x/1")["error"] == "fetch_disabled"
    assert fetchers.fetch_comments("kuaishou", "https://x/1")["error"] == "unknown_platform"
    monkeypatch.setenv("VAAS_PLATFORM_FETCH", "1")
    assert fetchers.fetch_comments("xiaohongshu", "https://x/1")["error"] == "login_required"
    assert platform_health.get_state("xiaohongshu")["consecutive_failures"] == 1
    assert platform_health.get_state("kuaishou")["consecutive_failures"] == 0


# ─── reply_send 熔断门与记账 ─────────────────────────────────────────────────


def test_reply_send_paused_skips_cookie_and_driver(env):
    _write_account(env["cookies"], "xiaohongshu")
    for _ in range(3):
        platform_health.record_failure("xiaohongshu", "send_failed", "no ack")
    calls = []
    reply_send.set_driver(lambda *a, **k: calls.append(1) or {"sent": True})
    with pytest.raises(ReplySendError) as exc:
        reply_send.send_reply("xiaohongshu", "https://x/1", "c1", "你好")
    assert exc.value.code == "platform_paused"
    assert calls == []
    assert exc.value.details["platform"] == "xiaohongshu"


def test_reply_send_success_resets_and_failure_counts(env):
    _write_account(env["cookies"], "xiaohongshu")
    platform_health.record_failure("xiaohongshu", "reply_failed", "x")
    assert platform_health.get_state("xiaohongshu")["status"] == "degraded"
    reply_send.set_driver(lambda *a, **k: {"sent": True, "platform_reply_id": "r1"})
    out = reply_send.send_reply("xiaohongshu", "https://x/1", "c1", "你好")
    assert out["sent"] is True and out["platform_reply_id"] == "r1"
    st = platform_health.get_state("xiaohongshu")
    assert st["status"] == "healthy" and st["consecutive_failures"] == 0

    def fail(*a, **k):
        raise ReplySendError("send_failed", "没回执")

    reply_send.set_driver(fail)
    with pytest.raises(ReplySendError):
        reply_send.send_reply("xiaohongshu", "https://x/1", "c1", "你好")
    st = platform_health.get_state("xiaohongshu")
    assert st["status"] == "degraded" and st["consecutive_failures"] == 1
    assert st["last_error"] == "send_failed"


# ─── 干跑探针 ────────────────────────────────────────────────────────────────


class _FakePage:
    def __init__(self):
        self.goto_url = None
        self.events = []

    def on(self, event, fn):
        self.events.append(event)

    def goto(self, url, **kwargs):
        self.goto_url = url

    def wait_for_timeout(self, ms):
        pass


class _FakeContext:
    def __init__(self, page):
        self.page = page
        self.cookies = None

    def add_cookies(self, cookies):
        self.cookies = cookies

    def new_page(self):
        return self.page


class _FakeBrowser:
    def __init__(self, page):
        self.context = _FakeContext(page)
        self.closed = False

    def new_context(self):
        return self.context

    def close(self):
        self.closed = True


class _FakePW:
    def __init__(self, browser):
        self.chromium = None
        self.browser = browser
        self.stopped = False

    def stop(self):
        self.stopped = True


def test_default_probe_driver_reuses_reply_helpers_without_typing(env, monkeypatch):
    page = _FakePage()
    browser = _FakeBrowser(page)
    pw = _FakePW(browser)

    class _Starter:
        def start(self):
            return pw

    monkeypatch.setattr(reply_send, "_load_sync_playwright", lambda: (lambda: _Starter()))
    monkeypatch.setattr(reply_send, "_launch_browser", lambda p: p.browser)

    def fake_capture(p, profile):
        return {"comments": [{"id": "c-1", "content": "怎么买"}], "replies": []}

    monkeypatch.setattr(reply_send, "attach_capture", fake_capture)
    monkeypatch.setattr(
        reply_send, "_locate_comment_node",
        lambda pg, profile, cid, text, timeout_s: object(),
    )
    clicked = []
    monkeypatch.setattr(
        reply_send, "_click_reply_trigger",
        lambda node, profile, cid: clicked.append(cid),
    )
    monkeypatch.setattr(
        reply_send, "_find_reply_input",
        lambda pg, node, profile, cid, timeout_s: object(),
    )

    out = platform_health.default_probe_driver(
        "xiaohongshu", "https://x/1", cookies=[{"name": "a", "value": "v"}], timeout=5,
    )
    assert out["comments_seen"] == 1
    assert out["steps"] == {
        "cookie": "ok", "comment_api": "ok", "comment_node": "ok",
        "reply_button": "ok", "reply_input": "ok",
    }
    assert page.goto_url == "https://x/1"
    assert clicked == ["c-1"]
    assert browser.closed is True and pw.stopped is True
    # 探针绝不输入/发送：页面没有 fill / click 调用痕迹
    assert not hasattr(page, "fill") and not hasattr(page, "keyboard")
    assert browser.context.cookies == [{"name": "a", "value": "v"}]


def test_default_probe_driver_classifies_api_and_dom_changes(env, monkeypatch):
    page = _FakePage()
    browser = _FakeBrowser(page)
    pw = _FakePW(browser)

    class _Starter:
        def start(self):
            return pw

    monkeypatch.setattr(reply_send, "_load_sync_playwright", lambda: (lambda: _Starter()))
    monkeypatch.setattr(reply_send, "_launch_browser", lambda p: p.browser)

    # 1) 没截到评论接口 → api_changed
    monkeypatch.setattr(reply_send, "attach_capture", lambda p, profile: {"comments": [], "replies": []})
    with pytest.raises(platform_health.ProbeError) as exc:
        platform_health.default_probe_driver("xiaohongshu", "https://x/1", cookies=[], timeout=2)
    assert exc.value.code == "api_changed"
    assert exc.value.steps["comment_api"] == "failed"

    # 2) 截到接口但评论节点定位失败 → dom_changed
    def fake_capture(p, profile):
        return {"comments": [{"id": "c-1", "content": "怎么买"}], "replies": []}

    monkeypatch.setattr(reply_send, "attach_capture", fake_capture)

    def no_node(*a, **k):
        raise ReplySendError("comment_not_found", "找不到评论节点")

    monkeypatch.setattr(reply_send, "_locate_comment_node", no_node)
    with pytest.raises(platform_health.ProbeError) as exc2:
        platform_health.default_probe_driver("xiaohongshu", "https://x/1", cookies=[], timeout=2)
    assert exc2.value.code == "dom_changed"
    assert exc2.value.steps["comment_node"] == "failed"

    # 3) 回复按钮点击失败 → dom_changed + reply_button failed
    monkeypatch.setattr(
        reply_send, "_locate_comment_node", lambda pg, profile, cid, text, timeout_s: object()
    )

    def no_trigger(*a, **k):
        raise ReplySendError("reply_failed", "找不到回复按钮")

    monkeypatch.setattr(reply_send, "_click_reply_trigger", no_trigger)
    with pytest.raises(platform_health.ProbeError) as exc3:
        platform_health.default_probe_driver("xiaohongshu", "https://x/1", cookies=[], timeout=2)
    assert exc3.value.code == "dom_changed"
    assert exc3.value.steps["reply_button"] == "failed"


def _ok_driver(calls):
    def drv(platform, url, *, cookies, timeout, profile):
        calls.append((platform, url))
        return {
            "comments_seen": 2,
            "steps": {"cookie": "ok", "comment_api": "ok", "comment_node": "ok",
                      "reply_button": "ok", "reply_input": "ok"},
        }
    return drv


def test_probe_tool_success_records_probe_and_clears_circuit(env):
    _write_account(env["cookies"], "xiaohongshu")
    for _ in range(3):
        platform_health.record_failure("xiaohongshu", "login_required", "x")
    assert platform_health.get_state("xiaohongshu")["status"] == "paused"

    calls = []
    platform_health.set_probe_driver(_ok_driver(calls))
    out = tools_cl.platform_health("xiaohongshu", probe=True, url="https://x/post/1")
    assert out["ok"] is True
    assert out["probe"]["comments_seen"] == 2
    assert out["probe"]["steps"]["reply_input"] == "ok"
    assert calls == [("xiaohongshu", "https://x/post/1")]
    st = platform_health.get_state("xiaohongshu")
    assert st["status"] == "healthy" and st["consecutive_failures"] == 0
    assert st["last_probe_at"] and st["last_probe_result"]["ok"] is True
    assert out["platform_entry"]["last_probe_result"]["ok"] is True
    assert out["platform_entry"]["status"] == "healthy"


@pytest.mark.parametrize("code", ["api_changed", "dom_changed", "probe_failed"])
def test_probe_tool_failure_classification_and_counting(env, code):
    _write_account(env["cookies"], "xiaohongshu")

    def drv(platform, url, *, cookies, timeout, profile):
        raise platform_health.ProbeError(code, "分类失败", {"comment_api": "ok"})

    platform_health.set_probe_driver(drv)
    out = tools_cl.platform_health("xiaohongshu", probe=True, url="https://x/post/1")
    assert out["ok"] is False and out["error"] == code
    assert "platform-adapters.json" in out["hint"]
    st = platform_health.get_state("xiaohongshu")
    assert st["consecutive_failures"] == 1 and st["status"] == "degraded"
    assert st["last_error"] == code
    assert st["last_probe_result"]["error"] == code
    assert st["last_probe_result"]["ok"] is False


def test_probe_login_required_when_no_cookie(env):
    out = tools_cl.platform_health("xiaohongshu", probe=True, url="https://x/post/1")
    assert out["ok"] is False and out["error"] == "login_required"
    assert "fd-vaas-login" in out["hint"]
    st = platform_health.get_state("xiaohongshu")
    assert st["consecutive_failures"] == 1 and st["last_error"] == "login_required"
    assert st["last_probe_result"]["error"] == "login_required"


def test_probe_uses_latest_distribution_url(env):
    _write_account(env["cookies"], "xiaohongshu")
    _seed_distribution(env["tmp"])
    calls = []
    platform_health.set_probe_driver(_ok_driver(calls))
    out = tools_cl.platform_health("xiaohongshu", probe=True)
    assert out["ok"] is True
    assert out["url"] == "https://x/new"
    assert calls == [("xiaohongshu", "https://x/new")]


def test_probe_missing_url_and_params_not_counted(env):
    _write_account(env["cookies"], "xiaohongshu")
    out = tools_cl.platform_health("xiaohongshu", probe=True)
    assert out["ok"] is False and out["error"] == "missing_post_url"
    assert platform_health.get_state("xiaohongshu")["consecutive_failures"] == 0

    out = tools_cl.platform_health(probe=True)
    assert out["ok"] is False and out["error"] == "platform_required"

    out = tools_cl.platform_health("kuaishou", probe=True, url="https://x/1")
    assert out["ok"] is False and out["error"] == "unknown_platform"


def test_platform_health_tool_read_surfaces(env):
    _write_account(env["cookies"], "xiaohongshu")
    board = tools_cl.platform_health()
    assert board["ok"] is True
    assert board["adapter"]["ok"] is True and board["adapter"]["version"] >= 1
    assert [p["platform"] for p in board["platforms"]] == ["xiaohongshu", "douyin"]
    assert board["counts"]["total"] == 2 and board["counts"]["attention"] == 1

    one = tools_cl.platform_health("xiaohongshu")
    assert one["ok"] is True and one["platform"]["platform"] == "xiaohongshu"
    assert one["platform"]["cookie"]["ok"] is True
    assert one["platform"]["needs_attention"] is False

    bad = tools_cl.platform_health("kuaishou")
    assert bad["ok"] is False and bad["error"] == "unknown_platform"
    assert bad["available"] == ["xiaohongshu", "douyin"]

    reset_bad = tools_cl.platform_health_reset("kuaishou")
    assert reset_bad["ok"] is False and reset_bad["error"] == "unknown_platform"

    reset = tools_cl.platform_health_reset("xiaohongshu", by="ops")
    assert reset["ok"] is True and reset["status"] == "healthy"
    assert reset["consecutive_failures"] == 0 and reset["last_reset_by"] == "ops"
    assert reset["last_reset_at"]