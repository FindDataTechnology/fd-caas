"""平台评论 / 指标真实抓取（M4 add-video-engagement-fetch）。

- 默认关闭：VAAS_PLATFORM_FETCH 不为真值时 fetch_comments / fetch_metrics 立刻回 fetch_disabled。
- 登录态复用 fd-vaas-login 的 Playwright storage_state（cookies dir 可用 VAAS_COOKIE_DIR 覆盖）。
- 平台差异（账号文件、评论/指标接口匹配串）来自 platform_adapters 的 profile（add-video-platform-adapters）。
- transport 可注入（set_transport），单测/探针不发网络；默认 transport 懒加载 patchright。
- 熔断门：平台连续失败达阈值后在读 cookie / 调 transport 前直接 platform_paused（platform_health）；
  login_required / fetch_failed 记失败，成功清零。
- 只负责「拿到平台原始 JSON」，归一化与落库仍走 M1 的 engagement_collect / metrics_collect。
"""

import json
import os
from pathlib import Path

from . import platform_adapters

FETCH_PLATFORMS = platform_adapters.platforms()
ENABLE_ENV = "VAAS_PLATFORM_FETCH"
COOKIE_DIR_ENV = "VAAS_COOKIE_DIR"
ACCOUNT_FILES = platform_adapters.account_files()
TRUTHY = ("1", "true", "on")
_FAILURE_ERRORS = ("login_required", "fetch_failed")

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
    if platform not in ACCOUNT_FILES:
        raise FetchError("unknown_platform", f"不支持的平台 {platform}", {"platform": platform})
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


def _api_matches(platform, kind) -> tuple:
    """按 profile 取该平台该 kind 的接口匹配串（comments→comment_api，metrics→metrics_api）。"""
    profile = platform_adapters.get_profile(platform)
    key = "comment_api" if kind == "comments" else "metrics_api"
    matches = profile.get(key) or ()
    if not matches:
        raise FetchError("fetch_failed", f"profile 未配置 {platform} {kind} 的接口匹配串（{key}）")
    return tuple(matches)


def _default_transport(url, *, platform, kind, cookies, limit=20, cursor=None, timeout=20.0) -> dict:
    """默认 transport：用已登录 cookie 打开页面，截页面自己发出的 JSON 响应。懒加载 patchright。"""
    try:
        from patchright.sync_api import sync_playwright
    except Exception as exc:  # noqa: BLE001
        raise FetchError("fetch_failed", f"patchright 不可用：{exc}")

    matches = _api_matches(platform, kind)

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
                if any(m in resp.url for m in matches) and resp.status == 200:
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
        raise FetchError("fetch_failed", f"未捕获到 {platform} {kind} 响应（匹配 {','.join(matches)}）")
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


def _paused_result(platform) -> dict | None:
    """熔断门：平台 paused → 结构化 platform_paused（不触网）；健康层异常时放行。"""
    try:
        from . import platform_health

        paused = platform_health.is_paused(platform)
    except Exception:  # noqa: BLE001
        return None
    if not paused:
        return None
    hint = paused.get("hint") or "平台连续失败已熔断，排查后调用 platform_health_reset 或 platform_health(probe=True) 解除"
    return {
        "ok": False,
        "error": "platform_paused",
        "platform": platform,
        "reason": paused.get("reason"),
        "hint": hint,
        "message": hint,
    }


def _record_outcome(platform, kind, result) -> None:
    """健康记账（旁路遥测，任何异常吞掉，不影响抓取结果）。"""
    try:
        from . import platform_health

        if result.get("ok"):
            platform_health.record_success(platform, kind=kind)
        elif result.get("error") in _FAILURE_ERRORS:
            platform_health.record_failure(
                platform, result["error"], result.get("message"), kind=kind
            )
    except Exception:  # noqa: BLE001
        pass


def _fetch(platform, url, kind, *, limit=20, cursor=None, transport=None, cookie_dir=None,
           enabled=None) -> dict:
    bad = _check_platform(platform)
    if bad is not None:
        return bad
    on = fetch_enabled() if enabled is None else bool(enabled)
    if not on:
        return {"ok": False, "error": "fetch_disabled", "message": DISABLED_MESSAGE}
    paused = _paused_result(platform)
    if paused is not None:
        return paused
    try:
        account = load_account(platform, cookie_dir=cookie_dir)
    except FetchError as exc:
        result = {
            "ok": False,
            "error": "login_required",
            "platform": platform,
            "account_file": exc.details.get("account_file"),
            "message": exc.message,
        }
        _record_outcome(platform, kind, result)
        return result
    fn = transport or get_transport()
    try:
        raw = fn(
            url, platform=platform, kind=kind, cookies=account["cookies"],
            limit=limit, cursor=cursor, timeout=20.0,
        )
    except Exception as exc:  # noqa: BLE001
        result = {"ok": False, "error": "fetch_failed", "message": str(exc)[:500]}
        _record_outcome(platform, kind, result)
        return result
    if not isinstance(raw, dict):
        result = {
            "ok": False,
            "error": "fetch_failed",
            "message": f"transport 应返回 dict，实际 {type(raw).__name__}",
        }
        _record_outcome(platform, kind, result)
        return result
    items = None
    if kind == "comments":
        data = raw.get("data")
        if isinstance(data, dict) and isinstance(data.get("comments"), list):
            items = len(data["comments"])
        elif isinstance(raw.get("comments"), list):
            items = len(raw["comments"])
    result = {"ok": True, "platform": platform, "url": url, "kind": kind, "raw": raw, "items": items}
    _record_outcome(platform, kind, result)
    return result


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