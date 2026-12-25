"""M4 add-video-engagement-fetch（卡 1.1）：fetchers 纯函数层（不发网络）。"""

import json

import pytest

from mcp_server.content_loop import fetchers


@pytest.fixture(autouse=True)
def _reset_transport():
    yield
    fetchers.set_transport(None)


@pytest.fixture()
def cookie_dir(tmp_path, monkeypatch):
    d = tmp_path / "cookies"
    (d / "xiaohongshu_uploader").mkdir(parents=True)
    (d / "douyin_uploader").mkdir(parents=True)
    monkeypatch.setenv("VAAS_COOKIE_DIR", str(d))
    return d


def _write_account(cookie_dir, platform, cookies):
    rel = "xiaohongshu_uploader" if platform == "xiaohongshu" else "douyin_uploader"
    (cookie_dir / rel / "account.json").write_text(
        json.dumps({"cookies": cookies, "origins": []}), encoding="utf-8"
    )


def test_disabled_by_default_and_never_calls_transport(cookie_dir, monkeypatch):
    monkeypatch.delenv("VAAS_PLATFORM_FETCH", raising=False)
    calls = []
    fetchers.set_transport(lambda *a, **k: calls.append((a, k)) or {"data": {"comments": []}})
    _write_account(cookie_dir, "xiaohongshu", [{"name": "a", "value": "v"}])
    for raw in (None, "0", "off", ""):
        if raw is None:
            monkeypatch.delenv("VAAS_PLATFORM_FETCH", raising=False)
        else:
            monkeypatch.setenv("VAAS_PLATFORM_FETCH", raw)
        out = fetchers.fetch_comments("xiaohongshu", "https://x/1")
        assert out["ok"] is False
        assert out["error"] == "fetch_disabled"
        assert "VAAS_PLATFORM_FETCH" in out["message"]
    assert calls == []


def test_truthy_switch_values(cookie_dir, monkeypatch):
    _write_account(cookie_dir, "xiaohongshu", [{"name": "a", "value": "v"}])
    fetchers.set_transport(lambda *a, **k: {"data": {"comments": []}})
    for val in ("1", "TRUE", "on"):
        monkeypatch.setenv("VAAS_PLATFORM_FETCH", val)
        out = fetchers.fetch_comments("xiaohongshu", "https://x/1")
        assert out["ok"] is True, (val, out)


def test_login_required_when_account_missing(cookie_dir, monkeypatch):
    monkeypatch.setenv("VAAS_PLATFORM_FETCH", "1")
    out = fetchers.fetch_comments("xiaohongshu", "https://x/1")
    assert out["ok"] is False
    assert out["error"] == "login_required"
    assert out["platform"] == "xiaohongshu"
    assert out["account_file"].endswith("xiaohongshu_uploader/account.json")


def test_login_required_when_cookies_empty(cookie_dir, monkeypatch):
    monkeypatch.setenv("VAAS_PLATFORM_FETCH", "1")
    _write_account(cookie_dir, "douyin", [])
    out = fetchers.fetch_metrics("douyin", "https://x/1")
    assert out["ok"] is False and out["error"] == "login_required"


def test_unknown_platform(cookie_dir, monkeypatch):
    monkeypatch.setenv("VAAS_PLATFORM_FETCH", "1")
    out = fetchers.fetch_comments("kuaishou", "https://x/1")
    assert out["ok"] is False
    assert out["error"] == "unknown_platform"
    assert "xiaohongshu" in out["available"] and "douyin" in out["available"]


def test_transport_contract_and_raw_passthrough(cookie_dir, monkeypatch):
    monkeypatch.setenv("VAAS_PLATFORM_FETCH", "1")
    _write_account(cookie_dir, "xiaohongshu", [{"name": "a", "value": "v", "domain": ".xiaohongshu.com"}])
    seen = {}
    raw = {"code": 0, "data": {"comments": [{"id": "c1", "content": "好"}]}}

    def fake(url, **kwargs):
        seen["url"] = url
        seen.update(kwargs)
        return raw

    fetchers.set_transport(fake)
    out = fetchers.fetch_comments("xiaohongshu", "https://www.xiaohongshu.com/explore/x", limit=7)
    assert out["ok"] is True
    assert out["raw"] == raw
    assert out["items"] == 1
    assert out["kind"] == "comments"
    assert seen["url"] == "https://www.xiaohongshu.com/explore/x"
    assert seen["platform"] == "xiaohongshu"
    assert seen["kind"] == "comments"
    assert seen["limit"] == 7
    assert seen["cookies"][0]["name"] == "a"
    assert seen["timeout"] == 20.0

    out2 = fetchers.fetch_metrics("xiaohongshu", "https://x/2")
    assert out2["ok"] is True and out2["kind"] == "metrics" and out2["items"] is None
    assert seen["kind"] == "metrics"


def test_transport_exception_and_non_dict(cookie_dir, monkeypatch):
    monkeypatch.setenv("VAAS_PLATFORM_FETCH", "1")
    _write_account(cookie_dir, "xiaohongshu", [{"name": "a", "value": "v"}])

    def boom(url, **kwargs):
        raise RuntimeError("network down")

    fetchers.set_transport(boom)
    out = fetchers.fetch_comments("xiaohongshu", "https://x/1")
    assert out["ok"] is False and out["error"] == "fetch_failed"
    assert "network down" in out["message"]

    fetchers.set_transport(lambda *a, **k: ["not", "a", "dict"])
    out = fetchers.fetch_comments("xiaohongshu", "https://x/1")
    assert out["ok"] is False and out["error"] == "fetch_failed"


def test_explicit_enabled_flag_overrides_env(cookie_dir, monkeypatch):
    monkeypatch.delenv("VAAS_PLATFORM_FETCH", raising=False)
    _write_account(cookie_dir, "xiaohongshu", [{"name": "a", "value": "v"}])
    fetchers.set_transport(lambda *a, **k: {"comments": [{"id": "1"}]})
    out = fetchers.fetch_comments("xiaohongshu", "https://x/1", enabled=True)
    assert out["ok"] is True and out["items"] == 1
    monkeypatch.setenv("VAAS_PLATFORM_FETCH", "1")
    out = fetchers.fetch_comments("xiaohongshu", "https://x/1", enabled=False)
    assert out["ok"] is False and out["error"] == "fetch_disabled"