"""add-video-reply-send：真实平台回复发送适配器（reply_send）测试。

- 纯单测：入口门序 / 登录态门 / driver 注入参数 / 异常映射 / 平台 JSON 解析。
- 真实浏览器 DOM 流程：本地 fixture 页（page.route 拦截，不发外网）+ playwright + 本机 Chrome；
  无浏览器环境自动 skip。
"""

import json

import pytest

from mcp_server.content_loop import fetchers, reply, reply_send
from mcp_server.content_loop.reply import ReplyError
from mcp_server.content_loop.reply_send import ReplySendError

XHS_URL = "https://www.xiaohongshu.com/explore/reply-send-test"
DY_URL = "https://www.douyin.com/video/7000000000000000000"


@pytest.fixture(autouse=True)
def _reset_driver():
    reply_send.set_driver(None)
    yield
    reply_send.set_driver(None)


def _write_account(cookie_dir, platform="xiaohongshu"):
    d = cookie_dir / f"{platform}_uploader"
    d.mkdir(parents=True, exist_ok=True)
    (d / "account.json").write_text(
        json.dumps({"cookies": [{"name": "web_session", "value": "v1",
                                 "domain": ".xiaohongshu.com", "path": "/"}]}),
        encoding="utf-8",
    )
    return cookie_dir


# ─── send_reply：门序 ─────────────────────────────────────────────────────────


def test_send_reply_unsupported_platform(tmp_path):
    with pytest.raises(ReplySendError) as exc:
        reply_send.send_reply("kuaishou", XHS_URL, "c1", "你好",
                              cookie_dir=tmp_path / "nope")
    assert exc.value.code == "unsupported_platform"
    assert exc.value.details["available"] == list(reply_send.SUPPORTED_PLATFORMS)


def test_send_reply_empty_text_and_missing_post_url(tmp_path):
    _write_account(tmp_path)
    with pytest.raises(ReplySendError) as exc:
        reply_send.send_reply("xiaohongshu", XHS_URL, "c1", "   ", cookie_dir=tmp_path)
    assert exc.value.code == "empty_text"
    with pytest.raises(ReplySendError) as exc2:
        reply_send.send_reply("xiaohongshu", "", "c1", "你好", cookie_dir=tmp_path)
    assert exc2.value.code == "missing_post_url"


def test_send_reply_login_required_without_account(tmp_path):
    with pytest.raises(fetchers.FetchError) as exc:
        reply_send.send_reply("xiaohongshu", XHS_URL, "c1", "你好", cookie_dir=tmp_path / "empty")
    assert exc.value.code == "login_required"
    assert exc.value.details.get("account_file")


def test_send_reply_login_required_with_empty_cookies(tmp_path):
    d = tmp_path / "xiaohongshu_uploader"
    d.mkdir()
    (d / "account.json").write_text(json.dumps({"cookies": []}), encoding="utf-8")
    with pytest.raises(fetchers.FetchError) as exc:
        reply_send.send_reply("xiaohongshu", XHS_URL, "c1", "你好", cookie_dir=tmp_path)
    assert exc.value.code == "login_required"


def test_send_reply_driver_receives_args_and_strips_text(tmp_path):
    _write_account(tmp_path)
    calls = []

    def fake(platform, post_url, platform_comment_id, text, *, cookies, timeout=30):
        calls.append({"platform": platform, "post_url": post_url,
                      "platform_comment_id": platform_comment_id, "text": text,
                      "cookies": cookies, "timeout": timeout})
        return {"platform_reply_id": "r-1"}

    out = reply_send.send_reply("xiaohongshu", XHS_URL, "c1", "  你好呀  ",
                                timeout=12, driver=fake, cookie_dir=tmp_path)
    assert out["sent"] is True and out["platform_reply_id"] == "r-1"
    assert calls == [{"platform": "xiaohongshu", "post_url": XHS_URL,
                      "platform_comment_id": "c1", "text": "你好呀",
                      "cookies": [{"name": "web_session", "value": "v1",
                                   "domain": ".xiaohongshu.com", "path": "/"}],
                      "timeout": 12}]


def test_send_reply_uses_injected_global_driver_and_defaults(tmp_path):
    _write_account(tmp_path)
    seen = []

    def fake(platform, post_url, platform_comment_id, text, *, cookies, timeout=30):
        seen.append(platform_comment_id)
        return {"via": "fake"}

    reply_send.set_driver(fake)
    out = reply_send.send_reply("xiaohongshu", XHS_URL, 42, "你好", cookie_dir=tmp_path)
    assert seen == ["42"]
    assert out["sent"] is True and out["platform_reply_id"] is None and out["via"] == "fake"


def test_send_reply_wraps_driver_exceptions_and_non_dict(tmp_path):
    _write_account(tmp_path)

    def boom(platform, post_url, platform_comment_id, text, *, cookies, timeout=30):
        raise RuntimeError("kaboom")

    with pytest.raises(ReplySendError) as exc:
        reply_send.send_reply("xiaohongshu", XHS_URL, "c1", "你好",
                              driver=boom, cookie_dir=tmp_path)
    assert exc.value.code == "reply_failed" and "kaboom" in exc.value.message

    def not_dict(platform, post_url, platform_comment_id, text, *, cookies, timeout=30):
        return ["nope"]

    with pytest.raises(ReplySendError) as exc2:
        reply_send.send_reply("xiaohongshu", XHS_URL, "c1", "你好",
                              driver=not_dict, cookie_dir=tmp_path)
    assert exc2.value.code == "reply_failed"


def test_send_reply_passthrough_reply_send_error(tmp_path):
    _write_account(tmp_path)

    def not_found(platform, post_url, platform_comment_id, text, *, cookies, timeout=30):
        raise ReplySendError("comment_not_found", "找不到评论")

    with pytest.raises(ReplySendError) as exc:
        reply_send.send_reply("xiaohongshu", XHS_URL, "c1", "你好",
                              driver=not_found, cookie_dir=tmp_path)
    assert exc.value.code == "comment_not_found" and exc.value.message == "找不到评论"


def test_default_transport_maps_error_and_uses_reply_send(tmp_path, monkeypatch):
    _write_account(tmp_path)
    monkeypatch.setenv(fetchers.COOKIE_DIR_ENV, str(tmp_path))
    monkeypatch.delenv("VAAS_PLATFORM_FETCH", raising=False)

    calls = []

    def fake(platform, post_url, platform_comment_id, text, *, cookies, timeout=30):
        calls.append((platform, post_url, platform_comment_id, text))
        return {"platform_reply_id": "pr-default"}

    reply_send.set_driver(fake)
    out = reply._default_transport("xiaohongshu", XHS_URL, "c1", "你好")
    assert out["platform_reply_id"] == "pr-default"
    assert calls == [("xiaohongshu", XHS_URL, "c1", "你好")]

    def not_found(platform, post_url, platform_comment_id, text, *, cookies, timeout=30):
        raise ReplySendError("comment_not_found", "找不到评论")

    reply_send.set_driver(not_found)
    with pytest.raises(ReplyError) as exc:
        reply._default_transport("xiaohongshu", XHS_URL, "c1", "你好")
    assert exc.value.code == "comment_not_found"


def test_default_transport_login_required_still_fetch_error(tmp_path, monkeypatch):
    monkeypatch.setenv(fetchers.COOKIE_DIR_ENV, str(tmp_path / "empty"))
    with pytest.raises(fetchers.FetchError) as exc:
        reply._default_transport("xiaohongshu", XHS_URL, "c1", "你好")
    assert exc.value.code == "login_required"


# ─── JSON 解析 ────────────────────────────────────────────────────────────────


XHS_PAYLOAD = {
    "data": {
        "comments": [
            {"id": "c1", "content": "这个脚本怎么报名？", "sub_comments": [
                {"id": "c1-1", "content": "同问", "sub_comments": []},
            ]},
            {"id": "c2", "content": "看起来不错"},
        ],
        "cursor": "",
    }
}

DY_PAYLOAD = {
    "comments": [
        {"cid": "d1", "text": "怎么卖", "reply_comment": [
            {"cid": "d1-1", "text": "私信你了"},
        ]},
    ],
    "cursor": 0,
}


def test_extract_comment_entries_xiaohongshu_nested():
    entries = reply_send.extract_comment_entries(XHS_PAYLOAD)
    assert ("c1", "这个脚本怎么报名？") in entries
    assert ("c1-1", "同问") in entries
    assert reply_send.find_comment_text([XHS_PAYLOAD], "c1-1") == "同问"
    assert reply_send.find_comment_text([XHS_PAYLOAD], "c2") == "看起来不错"
    assert reply_send.find_comment_text([XHS_PAYLOAD], "missing") is None


def test_extract_comment_entries_douyin():
    entries = reply_send.extract_comment_entries(DY_PAYLOAD)
    assert ("d1", "怎么卖") in entries
    assert ("d1-1", "私信你了") in entries
    assert reply_send.find_comment_text([DY_PAYLOAD], "d1") == "怎么卖"


def test_extract_reply_id_shapes():
    assert reply_send.extract_reply_id(
        {"success": True, "data": {"comment": {"id": "r-900"}}}) == "r-900"
    assert reply_send.extract_reply_id({"comment": {"cid": "dy-7"}}) == "dy-7"
    assert reply_send.extract_reply_id({"reply_id": "rp-1"}) == "rp-1"
    assert reply_send.extract_reply_id({"success": True}) is None
    assert reply_send.extract_reply_id(None) is None


# ─── 真实浏览器 DOM 流程（本地 fixture 页） ──────────────────────────────────


FIXTURE_HTML = """<!doctype html>
<html><body>
<div id="app">
  <div class="comments-container">
    <div class="comment-item">
      <span class="author">阿明</span>
      <div class="content">这个脚本怎么报名？</div>
      <button class="reply" type="button">回复</button>
      <div class="reply-area" style="display:none">
        <textarea class="reply-input" placeholder="回复 @阿明"></textarea>
        <button class="send-btn" type="button">发送</button>
      </div>
    </div>
    <div class="comment-item">
      <span class="author">小红</span>
      <div class="content">看起来不错</div>
      <button class="reply" type="button">回复</button>
      <div class="reply-area" style="display:none">
        <textarea class="reply-input" placeholder="回复 @小红"></textarea>
        <button class="send-btn" type="button">发送</button>
      </div>
    </div>
  </div>
</div>
<script>
fetch('/api/sns/web/v1/comment/page');
document.querySelectorAll('.comment-item').forEach(function(item){
  item.querySelector('.reply').addEventListener('click', function(){
    item.querySelector('.reply-area').style.display = 'block';
    item.querySelector('.reply-input').focus();
  });
  item.querySelector('.send-btn').addEventListener('click', function(){
    var ta = item.querySelector('.reply-input');
    var text = ta.value;
    fetch('/api/sns/web/v1/comment/post', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({content: text})})
      .then(function(r){ return r.json(); })
      .then(function(j){
        var d = document.createElement('div');
        d.className = 'reply-item';
        d.textContent = text;
        item.appendChild(d);
        item.querySelector('.reply-area').style.display = 'none';
        ta.value = '';
      });
  });
});
</script>
</body></html>"""


def _browser_available():
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        return False
    try:
        pw = sync_playwright().start()
        try:
            browser = pw.chromium.launch(headless=True, channel="chrome")
        except Exception:
            browser = pw.chromium.launch(headless=True)
        browser.close()
        pw.stop()
        return True
    except Exception:
        return False


needs_browser = pytest.mark.skipif(not _browser_available(),
                                   reason="需要可用的 playwright + Chromium/Chrome")


def _open_fixture_page(comment_payload, reply_payload):
    from playwright.sync_api import sync_playwright

    pw = sync_playwright().start()
    try:
        browser = pw.chromium.launch(headless=True, channel="chrome")
    except Exception:
        browser = pw.chromium.launch(headless=True)
    context = browser.new_context()
    page = context.new_page()

    def handle(route):
        url = route.request.url
        if "comment/page" in url:
            route.fulfill(status=200, content_type="application/json",
                          body=json.dumps(comment_payload))
        elif "comment/post" in url:
            route.fulfill(status=200, content_type="application/json",
                          body=json.dumps(reply_payload))
        else:
            route.fulfill(status=200, content_type="text/html; charset=utf-8", body=FIXTURE_HTML)

    page.route("**/*", handle)
    return pw, browser, page


@needs_browser
def test_send_reply_on_fixture_page_end_to_end():
    comment_payload = {"data": {"comments": [
        {"id": "c100", "content": "这个脚本怎么报名？", "sub_comments": []}]}}
    reply_payload = {"success": True, "data": {"comment": {"id": "r-900"}}}
    pw, browser, page = _open_fixture_page(comment_payload, reply_payload)
    try:
        profile = reply_send.PLATFORM_PROFILES["xiaohongshu"]
        capture = reply_send.attach_capture(page, profile)
        page.goto(XHS_URL, wait_until="domcontentloaded")
        result = reply_send.send_reply_on_page(
            page, "xiaohongshu", "c100", "已私信你啦", timeout=10,
            capture=capture, post_url=XHS_URL, goto=False,
        )
        assert result["sent"] is True
        assert result["platform_reply_id"] == "r-900"
        assert result["via"] == "browser-dom"
        assert page.locator(".reply-item").inner_text() == "已私信你啦"
        assert page.locator(".comment-item").first.locator(".reply-input").input_value() == ""
    finally:
        browser.close()
        pw.stop()


@needs_browser
def test_send_reply_waits_for_response_after_input_cleared():
    """UI 先清空/隐藏输入框、平台响应稍后才回来时，仍应等到 platform_reply_id（CI 竞态回归）。"""
    comment_payload = {"data": {"comments": [
        {"id": "c100", "content": "这个脚本怎么报名？", "sub_comments": []}]}}
    reply_payload = {"success": True, "data": {"comment": {"id": "r-900"}}}
    html = """<!doctype html><html><body><div id="app"><div class="comments-container">
<div class="comment-item"><span class="author">阿明</span><div class="content">这个脚本怎么报名？</div>
<button class="reply" type="button">回复</button>
<div class="reply-area" style="display:none"><textarea class="reply-input"></textarea>
<button class="send-btn" type="button">发送</button></div></div></div></div>
<script>
fetch('/api/sns/web/v1/comment/page');
var item = document.querySelector('.comment-item');
item.querySelector('.reply').addEventListener('click', function(){
  item.querySelector('.reply-area').style.display = 'block';
  item.querySelector('.reply-input').focus();
});
item.querySelector('.send-btn').addEventListener('click', function(){
  var ta = item.querySelector('.reply-input');
  var text = ta.value;
  item.querySelector('.reply-area').style.display = 'none';
  ta.value = '';
  setTimeout(function(){
    fetch('/api/sns/web/v1/comment/post', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({content: text})});
  }, 700);
});
</script></body></html>"""
    from playwright.sync_api import sync_playwright
    pw = sync_playwright().start()
    try:
        browser = pw.chromium.launch(headless=True, channel="chrome")
    except Exception:
        browser = pw.chromium.launch(headless=True)
    page = browser.new_context().new_page()

    def handle(route):
        url = route.request.url
        if "comment/page" in url:
            route.fulfill(status=200, content_type="application/json",
                          body=json.dumps(comment_payload))
        elif "comment/post" in url:
            route.fulfill(status=200, content_type="application/json",
                          body=json.dumps(reply_payload))
        else:
            route.fulfill(status=200, content_type="text/html; charset=utf-8", body=html)

    page.route("**/*", handle)
    try:
        profile = reply_send.PLATFORM_PROFILES["xiaohongshu"]
        capture = reply_send.attach_capture(page, profile)
        page.goto(XHS_URL, wait_until="domcontentloaded")
        result = reply_send.send_reply_on_page(
            page, "xiaohongshu", "c100", "已私信你啦", timeout=10,
            capture=capture, post_url=XHS_URL, goto=False,
        )
        assert result["sent"] is True
        assert result["platform_reply_id"] == "r-900"
    finally:
        browser.close()
        pw.stop()


@needs_browser
def test_send_reply_on_fixture_page_platform_failure():
    comment_payload = {"data": {"comments": [
        {"id": "c100", "content": "这个脚本怎么报名？", "sub_comments": []}]}}
    reply_payload = {"success": False, "msg": "操作频繁"}
    pw, browser, page = _open_fixture_page(comment_payload, reply_payload)
    try:
        profile = reply_send.PLATFORM_PROFILES["xiaohongshu"]
        capture = reply_send.attach_capture(page, profile)
        page.goto(XHS_URL, wait_until="domcontentloaded")
        with pytest.raises(ReplySendError) as exc:
            reply_send.send_reply_on_page(
                page, "xiaohongshu", "c100", "已私信你啦", timeout=10,
                capture=capture, post_url=XHS_URL, goto=False,
            )
        assert exc.value.code == "send_failed"
    finally:
        browser.close()
        pw.stop()


@needs_browser
def test_send_reply_on_fixture_page_comment_not_found():
    comment_payload = {"data": {"comments": [{"id": "c100", "content": "这个脚本怎么报名？"}]}}
    reply_payload = {"success": True, "data": {"comment": {"id": "r-900"}}}
    pw, browser, page = _open_fixture_page(comment_payload, reply_payload)
    try:
        profile = reply_send.PLATFORM_PROFILES["xiaohongshu"]
        capture = reply_send.attach_capture(page, profile)
        page.goto(XHS_URL, wait_until="domcontentloaded")
        with pytest.raises(ReplySendError) as exc:
            reply_send.send_reply_on_page(
                page, "xiaohongshu", "missing-id", "你好", timeout=2,
                capture=capture, post_url=XHS_URL, goto=False,
            )
        assert exc.value.code == "comment_not_found"
    finally:
        browser.close()
        pw.stop()