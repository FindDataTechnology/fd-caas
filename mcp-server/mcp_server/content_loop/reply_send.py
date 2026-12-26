"""评论回复的真实平台发送适配器（add-video-reply-send）。

把 M6 reply-gate 的默认 transport 从「reply_transport_unavailable」换成真实平台 DOM 发送：

  1. 登录态门复用 fd-vaas-login 的 account.json（fetchers.load_account，缺登录态 → FetchError("login_required")）；
  2. headless Chromium（优先 patchright，回退 playwright；再回退 channel="chrome"）带 cookies 打开作品页，
     在 response 监听里截评论接口 JSON（xhs comment/page / dy comment/list）；
  3. 按 platform_comment_id 在评论接口响应里取目标评论正文，再在评论节点里按属性 id 或正文片段定位；
  4. 点「回复」→ 填正文 → 点「发送」→ 截回复提交响应（xhs comment/post / dy comment/publish）拿
     platform_reply_id。

- 支持平台：xiaohongshu / douyin（与 fetchers.FETCH_PLATFORMS 同口径）。
- 浏览器驱动可注入（get_driver / set_driver）；CI 单测与故事探针不发网络。
- 平台改版时只改 PLATFORM_PROFILES 的选择器 / 接口匹配串，不改流程。
"""

from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Callable, Optional

from . import fetchers, platform_adapters

_POLL_MS = 250
_CLEARED_RESPONSE_GRACE_S = 2.5
_SNIPPET_LEN = 24
_ID_ATTRS = ("data-id", "data-comment-id", "id", "data-cid")
_ID_KEYS = ("comment_id", "id", "cid")
_TEXT_KEYS = ("content", "text", "comment_content")


class ReplySendError(Exception):
    """回复发送层错误：带 code / message / details。"""

    def __init__(self, code: str, message: str = "", details: Optional[dict] = None):
        super().__init__(message or code)
        self.code = code
        self.message = message or code
        self.details = details or {}


def _load_profiles() -> dict[str, dict[str, Any]]:
    """平台选择器 / 接口匹配串来自 scripts/policy/platform-adapters.json（add-video-platform-adapters）。"""
    loaded = platform_adapters.load_config()
    return dict(loaded["config"]["platforms"])


PLATFORM_PROFILES: dict[str, dict[str, Any]] = _load_profiles()
SUPPORTED_PLATFORMS = tuple(PLATFORM_PROFILES.keys())


def profile_for(platform: str) -> dict[str, Any]:
    """当前生效的平台 profile；设了 VAAS_PLATFORM_ADAPTERS 覆盖时每次重读（运维改 JSON 即生效）。"""
    if os.environ.get(platform_adapters.PROFILE_ENV):
        return platform_adapters.get_profile(platform)
    return PLATFORM_PROFILES.get(platform) or {}


# ─── JSON 解析（平台接口响应 → id/正文） ─────────────────────────────────────


def extract_comment_entries(payload) -> list[tuple[str, str]]:
    """递归遍历平台 JSON：凡同时带 id 类键与文本类键的 dict → (id, text)。"""
    out: list[tuple[str, str]] = []

    def walk(node):
        if isinstance(node, dict):
            cid = None
            for k in _ID_KEYS:
                v = node.get(k)
                if isinstance(v, bool):
                    continue
                if isinstance(v, (str, int)) and str(v).strip():
                    cid = str(v)
                    break
            text = None
            for k in _TEXT_KEYS:
                v = node.get(k)
                if isinstance(v, str) and v.strip():
                    text = v
                    break
            if cid and text:
                out.append((cid, text))
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(payload)
    return out


def find_comment_text(payloads, platform_comment_id) -> Optional[str]:
    """在若干评论接口响应里按 platform_comment_id 找目标评论正文。"""
    cid = str(platform_comment_id or "")
    if not cid:
        return None
    for payload in payloads or ():
        for k, text in extract_comment_entries(payload):
            if k == cid:
                return text
    return None


def extract_reply_id(payload) -> Optional[str]:
    """从回复提交响应里拿平台回复 id（拿不到返回 None）。"""
    if not isinstance(payload, (dict, list)):
        return None

    def walk(node):
        if isinstance(node, dict):
            for container_key in ("comment", "reply", "data"):
                child = node.get(container_key)
                if isinstance(child, dict):
                    for k in ("id", "comment_id", "cid", "reply_id"):
                        v = child.get(k)
                        if not isinstance(v, bool) and isinstance(v, (str, int)) and str(v).strip():
                            return str(v)
            for k in ("comment_id", "cid", "reply_id"):
                v = node.get(k)
                if not isinstance(v, bool) and isinstance(v, (str, int)) and str(v).strip():
                    return str(v)
            for v in node.values():
                found = walk(v)
                if found:
                    return found
        elif isinstance(node, list):
            for v in node:
                found = walk(v)
                if found:
                    return found
        return None

    return walk(payload)


# ─── 文本 / 定位辅助 ──────────────────────────────────────────────────────────


def _norm(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def _snippet(text) -> str:
    return _norm(text)[:_SNIPPET_LEN]


def attach_capture(page, profile) -> dict:
    """在 page 上挂 response 监听：截评论接口 JSON 与回复提交接口 JSON。"""
    capture: dict[str, list] = {"comments": [], "replies": []}
    comment_api = tuple(profile.get("comment_api") or ())
    reply_api = tuple(profile.get("reply_api") or ())

    def on_response(resp):
        try:
            url = getattr(resp, "url", "") or ""
            status = getattr(resp, "status", 200)
            if isinstance(status, int) and status >= 400:
                return
            if any(k in url for k in comment_api):
                capture["comments"].append(resp.json())
            elif any(k in url for k in reply_api):
                capture["replies"].append(resp.json())
        except Exception:  # noqa: BLE001
            pass

    page.on("response", on_response)
    return capture


def _find_visible(root, selectors, limit=30):
    """在 root 下按选择器顺序找第一个可见元素（Locator）；找不到返回 None。"""
    for sel in selectors or ():
        try:
            loc = root.locator(sel)
            n = loc.count()
        except Exception:  # noqa: BLE001
            continue
        for i in range(min(int(n), limit)):
            cand = loc.nth(i)
            try:
                if cand.is_visible():
                    return cand
            except Exception:  # noqa: BLE001
                continue
    return None


def _find_text_button(root, texts, limit=10):
    """在 root 下找文本按钮（button / role=button）；多个匹配取最后一个可见的（最靠近输入区）。"""
    for t in texts or ():
        for sel in (f"button:has-text('{t}')", f"[role='button']:has-text('{t}')"):
            try:
                loc = root.locator(sel)
                n = loc.count()
            except Exception:  # noqa: BLE001
                continue
            visible = []
            for i in range(min(int(n), limit)):
                cand = loc.nth(i)
                try:
                    if cand.is_visible():
                        visible.append(cand)
                except Exception:  # noqa: BLE001
                    continue
            if visible:
                return visible[-1]
    return None


def _locate_comment_node(page, profile, platform_comment_id, target_text, timeout_s):
    """按属性 id 或正文片段在评论节点里定位目标评论（轮询到超时）。"""
    deadline = time.time() + max(1.0, float(timeout_s))
    snippet = _snippet(target_text or "")
    cid = str(platform_comment_id or "")
    last_count = 0
    while True:
        for sel in profile.get("comment_item_selectors") or ():
            try:
                loc = page.locator(sel)
                n = loc.count()
            except Exception:  # noqa: BLE001
                continue
            last_count = max(last_count, int(n))
            for i in range(min(int(n), 60)):
                node = loc.nth(i)
                if cid:
                    for attr in _ID_ATTRS:
                        try:
                            v = node.get_attribute(attr)
                        except Exception:  # noqa: BLE001
                            v = None
                        if v and str(v) == cid:
                            return node
                if snippet:
                    try:
                        txt = _norm(node.inner_text())
                    except Exception:  # noqa: BLE001
                        txt = ""
                    if snippet and snippet in txt:
                        return node
        if time.time() >= deadline:
            break
        page.wait_for_timeout(_POLL_MS)
    raise ReplySendError(
        "comment_not_found",
        f"页面里找不到目标评论 {platform_comment_id}（评论节点 {last_count} 个，"
        f"正文匹配={'有' if snippet else '无'}）",
        {"platform_comment_id": platform_comment_id, "comment_nodes": last_count},
    )


def _click_reply_trigger(node, profile, platform_comment_id):
    """在目标评论节点内点「回复」按钮。"""
    trigger = _find_visible(node, profile.get("reply_button_selectors"), limit=10)
    if trigger is None:
        for text in profile.get("reply_button_texts") or ():
            try:
                loc = node.get_by_text(text, exact=True)
                n = loc.count()
            except Exception:  # noqa: BLE001
                continue
            for i in range(min(int(n), 5)):
                cand = loc.nth(i)
                try:
                    if cand.is_visible():
                        trigger = cand
                        break
                except Exception:  # noqa: BLE001
                    continue
            if trigger is not None:
                break
    if trigger is None:
        raise ReplySendError(
            "reply_failed",
            f"找不到评论 {platform_comment_id} 的「回复」按钮",
            {"platform_comment_id": platform_comment_id},
        )
    try:
        trigger.click(timeout=5000)
    except Exception as exc:  # noqa: BLE001
        raise ReplySendError("reply_failed", f"点「回复」按钮失败：{str(exc)[:200]}")


def _pick_page_input(page, selectors):
    """页面级找可见输入框：优先 placeholder 含「回复」的，否则取最后一个可见的。"""
    candidates = []
    for sel in selectors or ():
        try:
            loc = page.locator(sel)
            n = loc.count()
        except Exception:  # noqa: BLE001
            continue
        for i in range(min(int(n), 20)):
            cand = loc.nth(i)
            try:
                if not cand.is_visible():
                    continue
                ph = cand.get_attribute("placeholder") or ""
                candidates.append((ph, cand))
            except Exception:  # noqa: BLE001
                continue
    if not candidates:
        return None
    for ph, cand in candidates:
        if "回复" in ph:
            return cand
    return candidates[-1][1]


def _find_reply_input(page, node, profile, platform_comment_id, timeout_s):
    """找可见回复输入框：先目标评论节点内，再页面级兜底（轮询到超时）。"""
    deadline = time.time() + max(1.0, float(timeout_s))
    while True:
        cand = _find_visible(node, profile.get("input_selectors"), limit=10)
        if cand is not None:
            return cand
        cand = _pick_page_input(page, profile.get("input_selectors"))
        if cand is not None:
            return cand
        if time.time() >= deadline:
            break
        page.wait_for_timeout(_POLL_MS)
    raise ReplySendError(
        "reply_failed",
        f"找不到评论 {platform_comment_id} 的回复输入框",
        {"platform_comment_id": platform_comment_id},
    )


def _find_send_button(page, inp, profile, platform_comment_id, timeout_s):
    """找发送按钮：先输入框祖先容器内，再页面级兜底（轮询到超时）。"""
    deadline = time.time() + max(1.0, float(timeout_s))
    while True:
        containers = []
        for xp in ("xpath=ancestor::form[1]", "xpath=ancestor::div[1]", "xpath=ancestor::div[2]",
                   "xpath=ancestor::div[3]", "xpath=ancestor::div[4]"):
            try:
                anc = inp.locator(xp)
                if anc.count() > 0:
                    containers.append(anc.first)
            except Exception:  # noqa: BLE001
                continue
        for root in containers:
            btn = _find_visible(root, profile.get("send_button_selectors"), limit=10)
            if btn is None:
                btn = _find_text_button(root, profile.get("send_button_texts"))
            if btn is not None:
                return btn
        btn = _find_text_button(page, profile.get("send_button_texts"))
        if btn is not None:
            return btn
        btn = _find_visible(page, profile.get("send_button_selectors"), limit=10)
        if btn is not None:
            return btn
        if time.time() >= deadline:
            break
        page.wait_for_timeout(_POLL_MS)
    raise ReplySendError(
        "reply_failed",
        f"找不到评论 {platform_comment_id} 的「发送」按钮",
        {"platform_comment_id": platform_comment_id},
    )


def _input_cleared_or_hidden(inp) -> bool:
    try:
        if not inp.is_visible():
            return True
    except Exception:  # noqa: BLE001
        return True
    try:
        return _norm(inp.input_value()) == ""
    except Exception:  # noqa: BLE001
        try:
            return _norm(inp.inner_text()) == ""
        except Exception:  # noqa: BLE001
            return False


def _wait_for_reply_result(page, capture, inp, timeout_s):
    """等回复提交响应（拿 platform_reply_id）；输入框已清空/隐藏时再给响应一个宽限窗。"""
    deadline = time.time() + max(2.0, float(timeout_s))
    cleared_at = None
    while True:
        if capture.get("replies"):
            raw = capture["replies"][-1]
            if isinstance(raw, dict) and raw.get("success") is False:
                raise ReplySendError(
                    "send_failed",
                    f"平台返回失败：{json.dumps(raw, ensure_ascii=False)[:200]}",
                )
            return {"platform_reply_id": extract_reply_id(raw), "reply_response": raw}
        now = time.time()
        if _input_cleared_or_hidden(inp):
            # 页面 UI 清理（清空/隐藏输入框）常先于 response 监听回调；先等响应再判「无回执」，
            # 避免平台已发送成功但 platform_reply_id 被丢成 None（CI 竞态）。
            if cleared_at is None:
                cleared_at = now
            if now - cleared_at >= _CLEARED_RESPONSE_GRACE_S:
                return {"platform_reply_id": None, "reply_response": None}
        if now >= deadline and cleared_at is None:
            raise ReplySendError("send_failed", "点发送后未收到平台回复响应，输入框也未清空")
        page.wait_for_timeout(_POLL_MS)


def send_reply_on_page(page, platform, platform_comment_id, text, *, timeout=30,
                       capture=None, post_url=None, goto=True) -> dict:
    """在已打开（或待打开）的 page 上完成一次评论回复：定位 → 点回复 → 填正文 → 点发送 → 取回执。"""
    profile = profile_for(platform) or PLATFORM_PROFILES[platform]
    if capture is None:
        capture = attach_capture(page, profile)
    if goto and post_url:
        try:
            page.goto(post_url, timeout=int(timeout * 1000), wait_until="domcontentloaded")
        except Exception as exc:  # noqa: BLE001
            raise ReplySendError("reply_failed", f"打开作品页失败：{str(exc)[:200]}")

    # 1) 等评论接口 JSON，按 platform_comment_id 取目标评论正文（拿到第一批后再等 0.5s 收后续批次）
    wait_deadline = time.time() + max(2.0, min(float(timeout), 20.0))
    first_capture_at = None
    target_text = None
    while True:
        target_text = find_comment_text(capture["comments"], platform_comment_id)
        if target_text:
            break
        now = time.time()
        if capture["comments"]:
            if first_capture_at is None:
                first_capture_at = now
            elif now - first_capture_at >= 0.5:
                break
        if now >= wait_deadline:
            break
        page.wait_for_timeout(_POLL_MS)

    # 2) 定位评论节点 → 点回复 → 填正文 → 点发送
    node = _locate_comment_node(
        page, profile, platform_comment_id, target_text,
        timeout_s=max(1.0, min(float(timeout), 15.0)),
    )
    _click_reply_trigger(node, profile, platform_comment_id)
    inp = _find_reply_input(
        page, node, profile, platform_comment_id,
        timeout_s=max(1.0, min(float(timeout), 10.0)),
    )
    try:
        inp.fill(text, timeout=5000)
    except Exception as exc:  # noqa: BLE001
        raise ReplySendError("reply_failed", f"填回复正文失败：{str(exc)[:200]}")
    btn = _find_send_button(
        page, inp, profile, platform_comment_id,
        timeout_s=max(1.0, min(float(timeout), 10.0)),
    )
    try:
        btn.click(timeout=5000)
    except Exception as exc:  # noqa: BLE001
        raise ReplySendError("send_failed", f"点「发送」按钮失败：{str(exc)[:200]}")
    outcome = _wait_for_reply_result(
        page, capture, inp, timeout_s=max(1.0, min(float(timeout), 15.0)),
    )
    return {
        "sent": True,
        "via": "browser-dom",
        "platform": platform,
        "platform_reply_id": outcome["platform_reply_id"],
        "post_url": post_url,
        "raw_reply_response": outcome["reply_response"],
    }


# ─── 默认浏览器驱动 ───────────────────────────────────────────────────────────


def _load_sync_playwright():
    try:
        from patchright.sync_api import sync_playwright
        return sync_playwright
    except Exception:  # noqa: BLE001
        pass
    try:
        from playwright.sync_api import sync_playwright  # type: ignore
        return sync_playwright
    except Exception as exc:  # noqa: BLE001
        raise ReplySendError("reply_failed", f"patchright/playwright 不可用：{exc}")


def _launch_browser(pw):
    errors = []
    for kwargs in ({"headless": True}, {"headless": True, "channel": "chrome"}):
        try:
            return pw.chromium.launch(**kwargs)
        except Exception as exc:  # noqa: BLE001
            errors.append(str(exc)[:200])
    raise ReplySendError("reply_failed", f"无法启动浏览器：{errors[-1] if errors else ''}")


def default_driver(platform, post_url, platform_comment_id, text, *, cookies, timeout=30) -> dict:
    """默认浏览器驱动：headless Chromium 带 cookies 打开作品页走 send_reply_on_page。"""
    profile = profile_for(platform) or PLATFORM_PROFILES[platform]
    sync_playwright = _load_sync_playwright()
    pw = None
    browser = None
    try:
        pw = sync_playwright().start()
        browser = _launch_browser(pw)
        context = browser.new_context()
        context.add_cookies(cookies)
        page = context.new_page()
        capture = attach_capture(page, profile)
        try:
            page.goto(post_url, timeout=int(timeout * 1000), wait_until="domcontentloaded")
        except Exception as exc:  # noqa: BLE001
            raise ReplySendError("reply_failed", f"打开作品页失败：{str(exc)[:200]}")
        return send_reply_on_page(
            page, platform, platform_comment_id, text, timeout=timeout,
            capture=capture, post_url=post_url, goto=False,
        )
    except ReplySendError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ReplySendError("reply_failed", f"默认回复驱动执行失败：{str(exc)[:300]}")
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


# ─── 可注入 driver 与发送入口 ─────────────────────────────────────────────────

_driver: Optional[Callable[..., dict]] = None


def get_driver():
    return _driver


def set_driver(fn):
    """注入假 driver（测试/探针用）；fn=None 复位默认浏览器驱动。"""
    global _driver
    _driver = fn if fn is not None else None


def send_reply(platform, post_url, platform_comment_id, text, *, timeout=30,
               driver=None, cookie_dir=None) -> dict:
    """真实回复发送入口（reply-gate 的默认 transport 走这里）。

    门序：平台门 → 正文门 → 作品 url 门 → 熔断门（platform_health paused → ReplySendError
    ("platform_paused")，不读 cookie、不启浏览器）→ 登录态门（fetchers.load_account，缺登录态抛
    FetchError("login_required")）→ 调 driver（默认浏览器 DOM 驱动）。成功清零连续失败/解除熔断，
    失败（login_required / 各类 ReplySendError）记为失败并入连续失败计数。
    失败抛 ReplySendError / FetchError；不抛裸异常。
    """
    if platform not in SUPPORTED_PLATFORMS:
        raise ReplySendError(
            "unsupported_platform",
            f"不支持的平台 {platform}；可回复：{', '.join(SUPPORTED_PLATFORMS)}",
            {"available": list(SUPPORTED_PLATFORMS)},
        )
    body = text.strip() if isinstance(text, str) else ""
    if not body:
        raise ReplySendError("empty_text", "回复正文为空")
    if not post_url:
        raise ReplySendError("missing_post_url", "缺少作品链接 post_url")

    from . import platform_health

    paused = platform_health.is_paused(platform)
    if paused:
        hint = paused.get("hint") or "平台连续失败已熔断，排查后调用 platform_health_reset 或 platform_health(probe=True) 解除"
        raise ReplySendError(
            "platform_paused", hint,
            {"platform": platform, "reason": paused.get("reason")},
        )
    try:
        account = fetchers.load_account(platform, cookie_dir=cookie_dir)  # FetchError login_required
    except fetchers.FetchError as exc:
        platform_health.record_failure(platform, exc.code, exc.message)
        raise
    fn = driver or get_driver() or default_driver
    try:
        result = fn(
            platform, post_url, str(platform_comment_id), body,
            cookies=account["cookies"], timeout=timeout,
        )
    except ReplySendError as exc:
        platform_health.record_failure(platform, exc.code, exc.message)
        raise
    except Exception as exc:  # noqa: BLE001
        err = ReplySendError("reply_failed", f"回复发送失败：{str(exc)[:300]}")
        platform_health.record_failure(platform, err.code, err.message)
        raise err
    if not isinstance(result, dict):
        err = ReplySendError("reply_failed", f"driver 应返回 dict，实际 {type(result).__name__}")
        platform_health.record_failure(platform, err.code, err.message)
        raise err
    platform_health.record_success(platform, kind="reply")
    out = dict(result)
    out.setdefault("sent", True)
    out.setdefault("platform_reply_id", None)
    return out