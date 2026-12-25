"""审片闸：审片结论落 content_items.review + 状态前置闸 + 分发登记闸（M7 add-video-review-gate）。

- review_submit：四查（素材版权 / 字幕 / 事实断言 / 平台合规）结论落 review JSON；
  passed=true → 状态推 reviewed；passed=false → 必须带 issues，状态不变（仍 produced）。
- distribution_gate_error：content_item.status 不在 REVIEWED_OR_LATER 时给出拦截文案
  （publish_record 调用；无同 slug content_item 的旧资产不受闸）。
"""

from datetime import datetime, timezone

from ..db import database
from . import store

REVIEW_CHECKS = ("copyright", "captions", "claims", "platform_policy")   # 素材版权 / 字幕 / 事实断言 / 平台合规
REVIEWED_OR_LATER = ("reviewed", "confirmed", "publishing", "published", "engaging", "analyzed", "learned")
REVIEW_VERSION = 1
REVIEWABLE_STATUSES = ("produced",)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _normalize_issues(issues):
    """None → []；str → [str]；list[str|dict] → 原样；其他 → None（非法）。"""
    if issues is None:
        return []
    if isinstance(issues, str):
        return [issues]
    if isinstance(issues, list):
        for entry in issues:
            if not isinstance(entry, (str, dict)):
                return None
        return issues
    return None


def _normalize_checks(checks):
    """None → {}；dict 且键 ∈ REVIEW_CHECKS、值全为 bool → 原样；否则 None（非法）。"""
    if checks is None:
        return {}
    if not isinstance(checks, dict):
        return None
    for key, value in checks.items():
        if key not in REVIEW_CHECKS:
            return None
        if not isinstance(value, bool):
            return None
    return checks


def review_submit(content_item_id, passed, issues=None, checks=None,
                  reviewer="agent", note=None) -> dict:
    """提交审片结论。校验不过 → {ok:false, error, ...} 且不写库；不抛异常。"""
    item = store.get_item(content_item_id)
    if item is None:
        return {"ok": False, "error": "not_found", "content_item_id": content_item_id}

    if not isinstance(passed, bool):
        return {"ok": False, "error": "invalid_passed", "message": "passed 必须是 bool"}

    norm_issues = _normalize_issues(issues)
    if norm_issues is None:
        return {"ok": False, "error": "invalid_issues",
                "message": "issues 必须是 str、由 str/dict 组成的 list，或 null"}
    if passed is False and not norm_issues:
        return {"ok": False, "error": "issues_required",
                "message": "passed=false 时必须给出 issues（不通过要说清问题）"}

    norm_checks = _normalize_checks(checks)
    if norm_checks is None:
        return {"ok": False, "error": "invalid_checks", "allowed": list(REVIEW_CHECKS),
                "message": "checks 必须是 dict，键只允许四查白名单，值为 bool"}
    if passed is True and any(value is False for value in norm_checks.values()):
        return {"ok": False, "error": "checks_contradict_passed",
                "message": "passed=true 但 checks 有未通过项"}

    if item.get("status") not in REVIEWABLE_STATUSES:
        return {"ok": False, "error": "invalid_status", "status": item.get("status"),
                "allowed": list(REVIEWABLE_STATUSES)}

    review = {
        "version": REVIEW_VERSION,
        "passed": passed,
        "issues": norm_issues,
        "checks": norm_checks,
        "reviewer": reviewer,
        "note": note,
        "reviewed_at": _utc_now_iso(),
    }
    if passed is True:
        store.update_item(content_item_id, status="reviewed", review=review)
        return {"ok": True, "passed": True, "status": "reviewed", "review": review}
    store.update_item(content_item_id, review=review)
    return {"ok": True, "passed": False, "status": "produced", "review": review}


def distribution_gate_error(slug):
    """审片闸分发判定：无同 slug content_item → None（旧资产不受闸）；已过 reviewed → None；否则给拦截文案。"""
    conn = database.get_connection()
    try:
        row = conn.execute(
            "SELECT id, status FROM content_items WHERE slug = ? LIMIT 1", (slug,)
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        return None
    status = row["status"]
    if status in REVIEWED_OR_LATER:
        return None
    return f"content_item {slug} 当前状态 {status}，需先过审片闸（进入 reviewed 后才能登记分发）"