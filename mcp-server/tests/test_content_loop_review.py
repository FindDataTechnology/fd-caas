"""M7 add-video-review-gate（卡 1.1）：review_submit 各路径 + distribution_gate_error 判定（tmp sqlite）。"""

import pytest

from mcp_server.content_loop import review, store
from mcp_server.db import database

ALL_TRUE = {"copyright": True, "captions": True, "claims": True, "platform_policy": True}


@pytest.fixture()
def env(tmp_path, monkeypatch):
    db = tmp_path / "vaas.db"
    monkeypatch.setattr(database, "DB_PATH", db)
    monkeypatch.setattr(database, "VAAS_ROOT", tmp_path)
    database.init_schema(db)
    return {"db": db}


CHAIN = ("scripted", "produced", "reviewed", "confirmed", "publishing", "published")


def _make(env, slug, status="produced"):
    item = store.create_item("审片测试", slug=slug)
    for nxt in CHAIN:
        store.update_item(item["id"], status=nxt)
        if nxt == status:
            break
    return item["id"]


# ─── review_submit ────────────────────────────────────────────────────────────


def test_review_submit_passed_advances_to_reviewed(env):
    item_id = _make(env, "rv-pass")
    out = review.review_submit(item_id, True, checks=dict(ALL_TRUE), reviewer="rv")
    assert out["ok"] is True and out["passed"] is True and out["status"] == "reviewed"
    item = store.get_item(item_id)
    assert item["status"] == "reviewed"
    assert item["review"]["passed"] is True
    assert item["review"]["reviewer"] == "rv"
    assert item["review"]["checks"]["copyright"] is True
    assert item["review"]["version"] == review.REVIEW_VERSION
    assert item["review"]["reviewed_at"]


def test_review_submit_failed_keeps_produced_and_records_issues(env):
    item_id = _make(env, "rv-fail")
    out = review.review_submit(item_id, False, issues=["字幕错字"], reviewer="rv")
    assert out == {"ok": True, "passed": False, "status": "produced", "review": out["review"]}
    item = store.get_item(item_id)
    assert item["status"] == "produced"
    assert item["review"]["passed"] is False
    assert item["review"]["issues"] == ["字幕错字"]
    assert item["review"]["reviewer"] == "rv"


def test_review_submit_issues_str_and_dict_list_accepted(env):
    item_id = _make(env, "rv-issues")
    out = review.review_submit(item_id, False, issues="单个问题")
    assert out["ok"] is True and out["review"]["issues"] == ["单个问题"]
    out2 = review.review_submit(item_id, False, issues=[{"kind": "claims", "detail": "第 3 秒"}])
    assert out2["ok"] is True and out2["review"]["issues"][0]["kind"] == "claims"


def test_review_submit_invalid_inputs_do_not_write(env):
    item_id = _make(env, "rv-invalid")
    before = store.get_item(item_id)

    out = review.review_submit(item_id, "yes")
    assert out["ok"] is False and out["error"] == "invalid_passed"

    out = review.review_submit(item_id, False)
    assert out["ok"] is False and out["error"] == "issues_required"

    out = review.review_submit(item_id, False, issues=[1, 2])
    assert out["ok"] is False and out["error"] == "invalid_issues"

    out = review.review_submit(item_id, False, issues=["x"], checks={"bogus": True})
    assert out["ok"] is False and out["error"] == "invalid_checks"
    assert out["allowed"] == list(review.REVIEW_CHECKS)

    out = review.review_submit(item_id, False, issues=["x"], checks={"captions": "yes"})
    assert out["ok"] is False and out["error"] == "invalid_checks"

    out = review.review_submit(item_id, True, checks={"captions": False})
    assert out["ok"] is False and out["error"] == "checks_contradict_passed"

    after = store.get_item(item_id)
    assert after["status"] == before["status"] == "produced"
    assert after["review"] is None


def test_review_submit_invalid_status_and_not_found(env):
    item_id = _make(env, "rv-scripted", status="scripted")
    out = review.review_submit(item_id, True)
    assert out["ok"] is False and out["error"] == "invalid_status"
    assert out["status"] == "scripted" and out["allowed"] == ["produced"]
    assert store.get_item(item_id)["status"] == "scripted"

    out = review.review_submit("nope", True)
    assert out == {"ok": False, "error": "not_found", "content_item_id": "nope"}


# ─── distribution_gate_error ──────────────────────────────────────────────────


def test_gate_error_for_unreviewed(env):
    _make(env, "gate-produced")
    msg = review.distribution_gate_error("gate-produced")
    assert msg is not None and "produced" in msg and "需先过审片闸" in msg

    _make(env, "gate-scripted", status="scripted")
    msg2 = review.distribution_gate_error("gate-scripted")
    assert msg2 is not None and "scripted" in msg2 and "需先过审片闸" in msg2


def test_gate_error_none_for_reviewed_and_later(env):
    rid = _make(env, "gate-reviewed")
    assert review.review_submit(rid, True, checks=dict(ALL_TRUE))["ok"] is True
    assert review.distribution_gate_error("gate-reviewed") is None

    cid = _make(env, "gate-confirmed", status="confirmed")
    assert review.distribution_gate_error("gate-confirmed") is None


def test_gate_error_none_for_missing_slug(env):
    assert review.distribution_gate_error("no-such-slug") is None