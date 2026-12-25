"""平台健康 / 连续失败熔断 / 干跑探针（add-video-platform-adapters）。

第三方平台的登录态（高频变化）与页面/接口（中低频变化）需要可观测、可预警、可止损：

- `platform_health` 表一平台一行（status=healthy|degraded|paused、consecutive_failures、last_error*、
  last_success_at、paused_at/reason、last_probe_*、last_reset_*）。
- 熔断状态机：连续失败达 `circuit.failure_threshold`（profile，默认 3）→ paused；fetchers / reply_send 在
  触网前调 `is_paused` 直接返回 platform_paused；成功 / `reset` / 探针成功解除。
- `cookie_status`：读 fd-vaas-login 的 account.json 的 cookies.expires（最晚正 expiry 为 expires_at；
  全部正 expiry 已过期才判 expired；24h 内到期预警）。
- `run_probe`：干跑探针（登录态门 → 打开作品页 → 截评论接口 → 定位首条评论 / 回复按钮 / 回复输入框后
  停下，不输入、不发送）；失败分类 login_required / api_changed / dom_changed / probe_failed；
  driver 可注入（`set_probe_driver`），默认走 reply_send 的浏览器 helper。
- `build_board` / `build_entry`：platform_health 工具与 `/api/content/platforms` 共用读面。
- 记账是旁路遥测：写失败吞掉，不影响抓取 / 回复主路径。
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from typing import Callable, Optional

from ..db import database
from . import fetchers, platform_adapters

HINTS = {
    "login_required": (
        "登录态缺失或已过期：打开 fd-vaas-login 登录门户（localhost:8766）重新扫码，"
        "再跑 platform_health(platform, probe=True) 验证"
    ),
    "api_changed": (
        "未截到评论接口响应（接口可能改版）：更新 scripts/policy/platform-adapters.json 该平台 "
        "comment_api 后，再跑 platform_health(platform, probe=True) 验证"
    ),
    "dom_changed": (
        "评论节点 / 回复按钮 / 输入框定位失败（DOM 可能改版）：更新 scripts/policy/platform-adapters.json "
        "该平台选择器后，再跑 platform_health(platform, probe=True) 验证"
    ),
    "comment_not_found": "页面里找不到目标评论：确认 url 是作品页、评论未被删或折叠",
    "reply_failed": "回复发送流程失败（可能 DOM 改版）：更新 profile 选择器后再试；连续失败会熔断",
    "send_failed": "点发送后未收到平台回执：检查登录态与页面是否改版；连续失败会熔断",
    "fetch_failed": "平台抓取失败（接口可能改版或网络异常）：检查 profile 接口匹配串与登录态后再试",
    "probe_failed": (
        "干跑探针执行异常：看 last_error_message；检查 scripts/policy/platform-adapters.json 与登录态后重试"
    ),
}
DEFAULT_HINT = "平台连续失败：排查 last_error_message 后调用 platform_health_reset 或 platform_health(probe=True) 解除"

_STATE_FIELDS = (
    "platform",
    "status",
    "consecutive_failures",
    "last_error",
    "last_error_message",
    "last_error_at",
    "last_success_at",
    "paused_at",
    "paused_reason",
    "last_probe_at",
    "last_probe_result",
    "last_reset_by",
    "last_reset_at",
    "updated_at",
)


class ProbeError(Exception):
    """干跑探针错误：带分类 code / message / steps。"""

    def __init__(self, code: str, message: str = "", steps: Optional[dict] = None):
        super().__init__(message or code)
        self.code = code
        self.message = message or code
        self.steps = dict(steps or {})


def hint_for(error: Optional[str]) -> str:
    return HINTS.get(error or "", DEFAULT_HINT)


# ─── 时间辅助 ────────────────────────────────────────────────────────────────


def _to_dt(ts=None) -> datetime:
    if ts is None:
        return datetime.now(timezone.utc)
    if isinstance(ts, datetime):
        return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    if isinstance(ts, (int, float)):
        return datetime.fromtimestamp(float(ts), tz=timezone.utc)
    if isinstance(ts, str):
        try:
            dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return datetime.now(timezone.utc)


def _iso(ts=None) -> str:
    return _to_dt(ts).isoformat(timespec="seconds")


def _iso_from_epoch(epoch: float) -> str:
    return datetime.fromtimestamp(float(epoch), tz=timezone.utc).isoformat(timespec="seconds")


# ─── DB 访问 ─────────────────────────────────────────────────────────────────


def _connect():
    """拿连接；缺 platform_health 表时触发一次幂等 init_schema 后重连。"""
    conn = database.get_connection()
    try:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='platform_health'"
        ).fetchone()
    except Exception:  # noqa: BLE001
        row = None
    if row is None:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass
        database.init_schema()
        conn = database.get_connection()
    return conn


def _safe(fn, default=None):
    try:
        return fn()
    except Exception:  # noqa: BLE001
        return default


def default_state(platform: str) -> dict:
    return {
        "platform": platform,
        "status": "healthy",
        "consecutive_failures": 0,
        "last_error": None,
        "last_error_message": None,
        "last_error_at": None,
        "last_success_at": None,
        "paused_at": None,
        "paused_reason": None,
        "last_probe_at": None,
        "last_probe_result": None,
        "last_reset_by": None,
        "last_reset_at": None,
        "updated_at": None,
    }


def get_state(platform: str) -> dict:
    """读某平台健康状态；无行 / 表缺失 / DB 异常 → 默认 healthy 状态。"""
    out = default_state(platform)

    def _read():
        conn = _connect()
        try:
            row = conn.execute(
                "SELECT * FROM platform_health WHERE platform = ?", (platform,)
            ).fetchone()
        finally:
            conn.close()
        return dict(row) if row is not None else None

    row = _safe(_read)
    if row:
        payload = row.get("last_probe_result")
        if isinstance(payload, str):
            try:
                row["last_probe_result"] = json.loads(payload)
            except ValueError:
                pass
        out.update({k: v for k, v in row.items() if k in _STATE_FIELDS})
        out["consecutive_failures"] = int(out.get("consecutive_failures") or 0)
        out["status"] = out.get("status") or "healthy"
    return out


def _write(platform: str, fields: dict) -> dict:
    """按行合并写状态（返回写入后的状态）；写失败抛异常（由调用方 _safe 吞）。"""
    current = get_state(platform)
    merged = dict(current)
    merged.update(fields)
    merged["platform"] = platform
    merged["updated_at"] = _iso(fields.get("updated_at"))
    probe = merged.get("last_probe_result")
    if isinstance(probe, (dict, list)):
        probe_db = json.dumps(probe, ensure_ascii=False)
    else:
        probe_db = probe
    conn = _connect()
    try:
        conn.execute(
            """
            INSERT INTO platform_health (
                platform, status, consecutive_failures, last_error, last_error_message,
                last_error_at, last_success_at, paused_at, paused_reason, last_probe_at,
                last_probe_result, last_reset_by, last_reset_at, updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(platform) DO UPDATE SET
                status=excluded.status,
                consecutive_failures=excluded.consecutive_failures,
                last_error=excluded.last_error,
                last_error_message=excluded.last_error_message,
                last_error_at=excluded.last_error_at,
                last_success_at=excluded.last_success_at,
                paused_at=excluded.paused_at,
                paused_reason=excluded.paused_reason,
                last_probe_at=excluded.last_probe_at,
                last_probe_result=excluded.last_probe_result,
                last_reset_by=excluded.last_reset_by,
                last_reset_at=excluded.last_reset_at,
                updated_at=excluded.updated_at
            """,
            (
                platform,
                merged.get("status") or "healthy",
                int(merged.get("consecutive_failures") or 0),
                merged.get("last_error"),
                merged.get("last_error_message"),
                merged.get("last_error_at"),
                merged.get("last_success_at"),
                merged.get("paused_at"),
                merged.get("paused_reason"),
                merged.get("last_probe_at"),
                probe_db,
                merged.get("last_reset_by"),
                merged.get("last_reset_at"),
                merged.get("updated_at"),
            ),
        )
    finally:
        conn.close()
    return merged


# ─── 状态机：成功 / 失败 / 解除 ──────────────────────────────────────────────


def record_success(platform: str, *, kind=None, ts=None) -> Optional[dict]:
    """成功：清零连续失败并解除熔断（healthy）。"""
    now = _iso(ts)

    def _do():
        return _write(
            platform,
            {
                "status": "healthy",
                "consecutive_failures": 0,
                "last_success_at": now,
                "paused_at": None,
                "paused_reason": None,
                "updated_at": now,
            },
        )

    return _safe(_do)


def record_failure(platform: str, error: str, message: Optional[str] = None, *,
                   kind=None, ts=None) -> Optional[dict]:
    """失败：连续失败 +1；达阈值（profile circuit.failure_threshold）→ paused。"""
    now = _iso(ts)

    def _do():
        current = get_state(platform)
        count = int(current.get("consecutive_failures") or 0) + 1
        threshold = platform_adapters.circuit_threshold()
        paused = count >= threshold
        fields = {
            "consecutive_failures": count,
            "last_error": error,
            "last_error_message": (str(message)[:500] if message else None),
            "last_error_at": now,
            "status": "paused" if paused else "degraded",
            "updated_at": now,
        }
        if paused:
            fields["paused_at"] = current.get("paused_at") or now
            fields["paused_reason"] = f"{error}: {hint_for(error)}"
        return _write(platform, fields)

    return _safe(_do)


def reset(platform: str, by: Optional[str] = None, *, ts=None) -> dict:
    """人工解除熔断：healthy、连续失败清零、清 paused 字段，记 last_reset_by/at。"""
    now = _iso(ts)
    merged = _safe(
        lambda: _write(
            platform,
            {
                "status": "healthy",
                "consecutive_failures": 0,
                "paused_at": None,
                "paused_reason": None,
                "last_reset_by": by,
                "last_reset_at": now,
                "updated_at": now,
            },
        )
    )
    return merged or get_state(platform)


def is_paused(platform: str) -> Optional[dict]:
    """熔断门：paused 时返回 {platform,status,reason,paused_at,consecutive_failures,hint}，否则 None。"""
    current = get_state(platform)
    if current.get("status") != "paused":
        return None
    return {
        "platform": platform,
        "status": "paused",
        "reason": current.get("paused_reason") or current.get("last_error"),
        "paused_at": current.get("paused_at"),
        "consecutive_failures": current.get("consecutive_failures"),
        "hint": hint_for(current.get("last_error")),
    }


def record_probe_result(platform: str, payload: dict, *, ts=None) -> Optional[dict]:
    now = _iso(ts)
    return _safe(
        lambda: _write(
            platform,
            {"last_probe_at": now, "last_probe_result": payload, "updated_at": now},
        )
    )


# ─── cookie 过期检查 ─────────────────────────────────────────────────────────


def cookie_status(platform: str, *, cookie_dir=None, now=None) -> dict:
    """读 account.json cookies：present/ok/cookies_count/expires_at/expired/expires_known/hint。"""
    now_dt = _to_dt(now)
    out = {
        "present": False,
        "ok": False,
        "cookies_count": 0,
        "expires_at": None,
        "expired": False,
        "expires_known": False,
        "expiring_within_24h": False,
        "account_file": None,
        "hint": None,
    }
    try:
        path = fetchers.account_file(platform, cookie_dir)
    except KeyError:
        out["hint"] = f"未知平台 {platform}"
        return out
    out["account_file"] = str(path)
    out["present"] = path.is_file()
    if not out["present"]:
        out["hint"] = HINTS["login_required"]
        return out
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        out["hint"] = "account.json 不可读或不是合法 JSON：" + HINTS["login_required"]
        return out
    cookies = data.get("cookies") if isinstance(data, dict) else None
    if not isinstance(cookies, list) or not cookies:
        out["hint"] = "cookies 为空：" + HINTS["login_required"]
        return out
    out["cookies_count"] = len(cookies)
    out["ok"] = True
    positives = []
    for cookie in cookies:
        if not isinstance(cookie, dict):
            continue
        raw = cookie.get("expires", cookie.get("expirationDate"))
        try:
            exp = float(raw)
        except (TypeError, ValueError):
            continue
        if exp > 0:
            positives.append(exp)
    if positives:
        latest = max(positives)
        out["expires_known"] = True
        out["expires_at"] = _iso_from_epoch(latest)
        out["expired"] = latest <= now_dt.timestamp()
        out["expiring_within_24h"] = (not out["expired"]) and (latest - now_dt.timestamp() <= 86400)
    if out["expired"]:
        out["ok"] = False
        out["hint"] = "cookies 已过期：" + HINTS["login_required"]
    elif out["expiring_within_24h"]:
        out["hint"] = "cookies 24 小时内到期，尽快打开 fd-vaas-login 登录门户（localhost:8766）重新扫码"
    return out


# ─── 读面（工具 & 控制台共用） ────────────────────────────────────────────────


def adapter_info() -> dict:
    return platform_adapters.summary()


def available_platforms() -> tuple:
    return platform_adapters.platforms()


def build_entry(platform: str, *, cookie_dir=None, now=None) -> Optional[dict]:
    """单平台健康条目；未知平台返回 None。"""
    loaded = platform_adapters.load_config()
    profile = loaded["config"]["platforms"].get(platform)
    if profile is None:
        return None
    threshold = int(loaded["config"]["circuit"]["failure_threshold"])
    state = get_state(platform)
    cookie = cookie_status(platform, cookie_dir=cookie_dir, now=now)
    status = state.get("status") or "healthy"
    paused = status == "paused"
    reasons = []
    if paused:
        reasons.append("circuit_paused")
    if not cookie.get("ok"):
        reasons.append("login_required")
    elif cookie.get("expiring_within_24h"):
        reasons.append("cookie_expiring_soon")
    hint = None
    if paused:
        hint = state.get("paused_reason") or hint_for(state.get("last_error"))
        if not cookie.get("ok") and (cookie.get("hint") or "") not in hint:
            hint = f"{hint}；{cookie.get('hint') or HINTS['login_required']}"
        if "platform_health_reset" not in hint:
            hint = f"{hint}；修好后调用 platform_health_reset 解除熔断"
    elif cookie.get("hint"):
        hint = cookie["hint"]
    elif status == "degraded":
        hint = hint_for(state.get("last_error"))
    needs_attention = bool(reasons) or status == "degraded"
    return {
        "platform": platform,
        "label": profile.get("label") or platform,
        "status": status,
        "needs_attention": needs_attention,
        "reasons": reasons,
        "hint": hint,
        "cookie": cookie,
        "adapter": {
            "version": loaded["version"],
            "profile_ok": loaded["ok"],
            "profile_error": loaded["error"],
            "updated_at": loaded["config"].get("updated_at"),
            "last_verified_at": profile.get("last_verified_at"),
            "account_file": profile.get("account_file"),
            "comment_api": list(profile.get("comment_api") or ()),
            "metrics_api": list(profile.get("metrics_api") or ()),
            "reply_api": list(profile.get("reply_api") or ()),
        },
        "circuit": {
            "status": status,
            "paused": paused,
            "consecutive_failures": state.get("consecutive_failures") or 0,
            "failure_threshold": threshold,
            "paused_at": state.get("paused_at"),
            "paused_reason": state.get("paused_reason"),
        },
        "last_error": state.get("last_error"),
        "last_error_message": state.get("last_error_message"),
        "last_error_at": state.get("last_error_at"),
        "last_success_at": state.get("last_success_at"),
        "last_probe_at": state.get("last_probe_at"),
        "last_probe_result": state.get("last_probe_result"),
        "last_reset_by": state.get("last_reset_by"),
        "last_reset_at": state.get("last_reset_at"),
        "updated_at": state.get("updated_at"),
    }


def build_board(*, cookie_dir=None, now=None) -> dict:
    """全平台健康读面：adapter 元信息 + 每平台条目 + counts。"""
    loaded = platform_adapters.load_config()
    entries = []
    for name in loaded["config"]["platforms"]:
        entry = build_entry(name, cookie_dir=cookie_dir, now=now)
        if entry is not None:
            entries.append(entry)
    counts = {
        "total": len(entries),
        "healthy": sum(1 for e in entries if e["status"] == "healthy" and not e["needs_attention"]),
        "degraded": sum(1 for e in entries if e["status"] == "degraded"),
        "paused": sum(1 for e in entries if e["status"] == "paused"),
        "attention": sum(1 for e in entries if e["needs_attention"]),
    }
    return {
        "adapter": {
            "version": loaded["version"],
            "source": loaded["source"],
            "ok": loaded["ok"],
            "error": loaded["error"],
            "updated_at": loaded["config"].get("updated_at"),
        },
        "platforms": entries,
        "counts": counts,
    }


# ─── 干跑探针 ────────────────────────────────────────────────────────────────

_probe_driver: Optional[Callable[..., dict]] = None


def get_probe_driver():
    return _probe_driver


def set_probe_driver(fn):
    """注入假 probe driver（测试/探针用）；fn=None 复位默认浏览器探针。"""
    global _probe_driver
    _probe_driver = fn if fn is not None else None


def default_probe_driver(platform, url, *, cookies, timeout=30, profile=None) -> dict:
    """默认干跑探针：打开作品页 → 截评论接口 → 定位首条评论 / 回复按钮 / 回复输入框后停下。

    绝不输入文本、绝不点发送。driver 可被 set_probe_driver 替换。
    """
    from . import reply_send

    profile = profile or platform_adapters.get_profile(platform)
    if not profile:
        raise ProbeError("probe_failed", f"未知平台 {platform}")
    sync_playwright = reply_send._load_sync_playwright()
    pw = None
    browser = None
    steps: dict = {"cookie": "ok"}
    try:
        pw = sync_playwright().start()
        browser = reply_send._launch_browser(pw)
        context = browser.new_context()
        context.add_cookies(cookies)
        page = context.new_page()
        capture = reply_send.attach_capture(page, profile)
        try:
            page.goto(url, timeout=int(timeout * 1000), wait_until="domcontentloaded")
        except Exception as exc:  # noqa: BLE001
            raise ProbeError("probe_failed", f"打开作品页失败：{str(exc)[:200]}", steps)

        # 等评论接口响应（拿到首批后再等 0.5s 收后续批次；截不到 → api_changed）
        wait_deadline = time.time() + max(2.0, min(float(timeout), 20.0))
        first_capture_at = None
        entries: list = []
        while True:
            entries = []
            for raw in capture["comments"]:
                entries.extend(reply_send.extract_comment_entries(raw))
            if entries:
                break
            now = time.time()
            if capture["comments"]:
                if first_capture_at is None:
                    first_capture_at = now
                elif now - first_capture_at >= 0.5:
                    break
            if now >= wait_deadline:
                break
            page.wait_for_timeout(reply_send._POLL_MS)
        if not capture["comments"]:
            steps["comment_api"] = "failed"
            raise ProbeError(
                "api_changed",
                f"未捕获到评论接口响应（匹配 {','.join(profile.get('comment_api') or ())}）",
                steps,
            )
        steps["comment_api"] = "ok"

        if entries:
            cid, text = entries[0]
            try:
                node = reply_send._locate_comment_node(
                    page, profile, cid, text,
                    timeout_s=max(1.0, min(float(timeout), 10.0)),
                )
            except reply_send.ReplySendError as exc:
                steps["comment_node"] = "failed"
                raise ProbeError("dom_changed", exc.message, steps)
            steps["comment_node"] = "ok"
            try:
                reply_send._click_reply_trigger(node, profile, cid)
            except reply_send.ReplySendError as exc:
                steps["reply_button"] = "failed"
                raise ProbeError("dom_changed", exc.message, steps)
            steps["reply_button"] = "ok"
            try:
                reply_send._find_reply_input(
                    page, node, profile, cid,
                    timeout_s=max(1.0, min(float(timeout), 8.0)),
                )
            except reply_send.ReplySendError as exc:
                steps["reply_input"] = "failed"
                raise ProbeError("dom_changed", exc.message, steps)
            steps["reply_input"] = "ok"
        else:
            steps["comment_node"] = "skipped"
            steps["reply_button"] = "skipped"
            steps["reply_input"] = "skipped"
        return {"comments_seen": len(entries), "steps": steps}
    except ProbeError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ProbeError("probe_failed", f"干跑探针执行失败：{str(exc)[:300]}", steps)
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


def resolve_probe_url(platform: str, url: Optional[str] = None) -> Optional[str]:
    """探针作品页：显式 url 优先，否则取该平台最新一条分发 url。"""
    if url:
        return url

    def _query():
        conn = database.get_connection()
        try:
            row = conn.execute(
                "SELECT d.url AS url FROM distribution d JOIN assets a ON a.id = d.asset_id"
                " WHERE d.platform = ? AND d.url IS NOT NULL AND d.url != ''"
                " ORDER BY COALESCE(d.published_at, d.created_at) DESC, d.rowid DESC LIMIT 1",
                (platform,),
            ).fetchone()
        finally:
            conn.close()
        return row["url"] if row is not None else None

    return _safe(_query)


def run_probe(platform: str, url: Optional[str] = None, *, timeout: int = 30,
              driver=None, cookie_dir=None, now=None) -> dict:
    """干跑探针（不输入、不发送）：登录态门 → driver（默认浏览器）→ 记 last_probe_* 与熔断状态。

    返回 {ok, platform, url, probe:{steps, comments_seen?, at}, hint, state, error?, message?}。
    """
    available = platform_adapters.platforms()
    if platform not in available:
        return {
            "ok": False,
            "error": "unknown_platform",
            "platform": platform,
            "available": list(available),
            "message": f"不支持的平台 {platform}；可用：{', '.join(available)}",
        }
    target = resolve_probe_url(platform, url)
    if not target:
        return {
            "ok": False,
            "error": "missing_post_url",
            "platform": platform,
            "message": "缺少作品链接：传 url，或先给该平台记录一条分发 url",
        }
    try:
        account = fetchers.load_account(platform, cookie_dir=cookie_dir)
    except fetchers.FetchError as exc:
        steps = {"cookie": "failed"}
        record_failure(platform, "login_required", exc.message, kind="probe", ts=now)
        record_probe_result(
            platform,
            {"ok": False, "error": "login_required", "url": target, "steps": steps},
            ts=now,
        )
        return {
            "ok": False,
            "error": "login_required",
            "platform": platform,
            "url": target,
            "account_file": exc.details.get("account_file"),
            "message": exc.message,
            "hint": hint_for("login_required"),
            "probe": {"steps": steps, "at": _iso(now)},
            "state": get_state(platform),
        }

    fn = driver or get_probe_driver() or default_probe_driver
    profile = platform_adapters.get_profile(platform)
    outcome = None
    code = None
    message = None
    steps: dict = {}
    try:
        outcome = fn(platform, target, cookies=account["cookies"], timeout=timeout, profile=profile)
    except ProbeError as exc:
        code = exc.code
        message = exc.message
        steps = dict(exc.steps or {})
    except Exception as exc:  # noqa: BLE001
        code = "probe_failed"
        message = str(exc)[:300]
    if code is None and not isinstance(outcome, dict):
        code = "probe_failed"
        message = f"probe driver 应返回 dict，实际 {type(outcome).__name__}"

    if code is None:
        steps = dict(outcome.get("steps") or {})
        comments_seen = int(outcome.get("comments_seen") or 0)
        at = _iso(now)
        record_probe_result(
            platform,
            {"ok": True, "url": target, "comments_seen": comments_seen, "steps": steps},
            ts=now,
        )
        record_success(platform, kind="probe", ts=now)
        return {
            "ok": True,
            "platform": platform,
            "url": target,
            "probe": {"steps": steps, "comments_seen": comments_seen, "at": at},
            "state": get_state(platform),
            "hint": None,
        }

    at = _iso(now)
    record_probe_result(
        platform,
        {"ok": False, "error": code, "url": target, "steps": steps},
        ts=now,
    )
    record_failure(platform, code, message, kind="probe", ts=now)
    return {
        "ok": False,
        "error": code,
        "platform": platform,
        "url": target,
        "message": message,
        "hint": hint_for(code),
        "probe": {"steps": steps, "at": at},
        "state": get_state(platform),
    }