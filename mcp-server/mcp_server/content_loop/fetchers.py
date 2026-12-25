"""平台评论 / 指标真实抓取（M4 add-video-engagement-fetch）。

- 默认关闭：VAAS_PLATFORM_FETCH 不为真值时 fetch_comments / fetch_metrics 立刻回 fetch_disabled。
- 登录态复用 fd-vaas-login 的 Playwright storage_state（cookies dir 可用 VAAS_COOKIE_DIR 覆盖）。
- transport 可注入（set_transport），单测/探针不发网络；默认 transport 懒加载 patchright。
- 只负责「拿到平台原始 JSON」，归一化与落库仍走 M1 的 engagement_collect / metrics_collect。
"""

import json
import os
from pathlib import Path

FETCH_PLATFORMS = ("xiaohongshu", "douyin")
ENABLE_ENV = "VAAS_PLATFORM_FETCH"
COOKIE_DIR_ENV = "VAAS_COOKIE_DIR"
ACCOUNT_FILES = {
    "xiaohongshu": "xiaohongshu_uploader/account.json",
    "douyin": "douyin_uploader/account.json",
}
TRUTHY = ("1", "true", "on")

DISABLED_MESSAGE = (
    "平台抓取默认关闭：设 VAAS_PLATFORM_FETCH=1 并准备 fd-vaas-login 的 cookies 后再试"
)


class FetchError(Exception):
    """抓取层错误：带 code / message / details。"""

    def __init__(self, code, message, details=None):
        super().__init__(message or code)
        self.code = code
        self.message = message or code
        self.details = details or {}


def fetch_enabled(env=None) -> bool:
    """每次调用时读环境（测试可 monkeypatch.setenv 切换）。"""
    env = os.environ if env is None else env
    return str(env.get(ENABLE_ENV, "")).strip().lower() in TRUTHY


def default_cookie_dir() -> Path:
    override = os.environ.get(COOKIE_DIR_ENV)
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[3] / ".agents" / "skills" / "fd-vaas-publish-videos" / "scripts" / "upstream" / "cookies"


def account_file(platform, cookie_dir=None) -> Path:
    base = Path(cookie_dir) if cookie_dir is not None else default_cookie_dir()
    return base / ACCOUNT_FILES[platform]


def load_account(platform, cookie_dir=None) -> dict:
    """读 fd-vaas-login 的 account.json；缺文件 / 坏 JSON / cookies 空 → FetchError("login_required")。"""
    p = account_file(platform, cookie_dir)
    details = {"platform": platform, "account_file": str(p)}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise FetchError("login_required", f"缺少 {platform} 登录态：{p}", details)
    cookies = data.get("cookies") if isinstance(data, dict) else None
    if not isinstance(cookies, list) or not cookies:
        raise FetchError("login_required", f"{platform} 登录态无 cookies：{p}", details)
    out = dict(data)
    out["account_file"] = str(p)
    return out


def _default_transport(url, *, platform, kind, cookies, limit=20, cursor=None, timeout=20.0) -> dict:
    """默认 transport：用已登录 cookie 打开页面，截页面自己发出的 JSON 响应。懒加载 patchright。"""
    try:
        from patchright.sync_api import sync_playwright
    except Exception as exc:  # noqa: BLE001
        raise FetchError("fetch_failed", f"patchright 不可用：{exc}")

    if platform == "xiaohongshu":
        match = "comment/page" if kind == "comments" else "/feed"
    else:
        match = "comment/list" if kind == "comments" else "aweme/detail"

    captured = {}
    pw = None
    browser = None
    try:
        pw = sync_playwright().start()
        browser = pw.chromium.launch(headless=True)
        context = browser.new_context()
        context.add_cookies(cookies)

        def on_response(resp):
            try:
                if match in resp.url and resp.status == 200:
                    captured["url"] = resp.url
                    captured["json"] = resp.json()
            except Exception:  # noqa: BLE001
                pass

        page = context.new_page()
        page.on("response", on_response)
        page.goto(url, timeout=int(timeout * 1000), wait_until="domcontentloaded")
        page.wait_for_timeout(2500)
    except Exception as exc:  # noqa: BLE001
        raise FetchError("fetch_failed", f"默认 transport 执行失败：{exc}")
    finally:
        try:
            if browser is not None:
                browser.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            if pw is not None:
                pw.stop()
        except Exception:  # noqa: BLE001
            pass

    if "json" not in captured:
        raise FetchError("fetch_failed", f"未捕获到 {platform} {kind} 响应（匹配 {match}）")
    return captured["json"]


_transport = _default_transport


def get_transport():
    return _transport


def set_transport(fn):
    """注入假 transport；fn=None 复位默认。"""
    global _transport
    _transport = fn if fn is not None else _default_transport


def _check_platform(platform) -> dict | None:
    if platform not in FETCH_PLATFORMS:
        return {
            "ok": False,
            "error": "unknown_platform",
            "available": list(FETCH_PLATFORMS),
            "message": f"不支持的平台 {platform}；可抓取：{', '.join(FETCH_PLATFORMS)}",
        }
    return None


def _fetch(platform, url, kind, *, limit=20, cursor=None, transport=None, cookie_dir=None,
           enabled=None) -> dict:
    bad = _check_platform(platform)
    if bad is not None:
        return bad
    on = fetch_enabled() if enabled is None else bool(enabled)
    if not on:
        return {"ok": False, "error": "fetch_disabled", "message": DISABLED_MESSAGE}
    try:
        account = load_account(platform, cookie_dir=cookie_dir)
    except FetchError as exc:
        return {
            "ok": False,
            "error": "login_required",
            "platform": platform,
            "account_file": exc.details.get("account_file"),
            "message": exc.message,
        }
    fn = transport or get_transport()
    try:
        raw = fn(
            url, platform=platform, kind=kind, cookies=account["cookies"],
            limit=limit, cursor=cursor, timeout=20.0,
        )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": "fetch_failed", "message": str(exc)[:500]}
    if not isinstance(raw, dict):
        return {
            "ok": False,
            "error": "fetch_failed",
            "message": f"transport 应返回 dict，实际 {type(raw).__name__}",
        }
    items = None
    if kind == "comments":
        data = raw.get("data")
        if isinstance(data, dict) and isinstance(data.get("comments"), list):
            items = len(data["comments"])
        elif isinstance(raw.get("comments"), list):
            items = len(raw["comments"])
    return {"ok": True, "platform": platform, "url": url, "kind": kind, "raw": raw, "items": items}


def fetch_comments(platform, url, *, limit=20, cursor=None, transport=None, cookie_dir=None,
                   enabled=None) -> dict:
    """抓平台评论原始 JSON（不落库、不抛异常）。"""
    return _fetch(
        platform, url, "comments", limit=limit, cursor=cursor, transport=transport,
        cookie_dir=cookie_dir, enabled=enabled,
    )


def fetch_metrics(platform, url, *, transport=None, cookie_dir=None, enabled=None) -> dict:
    """抓平台指标原始 JSON（不落库、不抛异常）。"""
    return _fetch(
        platform, url, "metrics", limit=20, cursor=None, transport=transport,
        cookie_dir=cookie_dir, enabled=enabled,
    )