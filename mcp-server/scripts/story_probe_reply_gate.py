#!/usr/bin/env python3
"""故事探针：add-video-reply-gate 的 2 条场景（M6 回复闸）。

  acc-cvl-reply-1   先审后发：consult 草稿 pending_review / spam never_reply；无审批被拦、spam 被拒；未发一条
  acc-cvl-reply-2   限流：同小时连发 10 条成功，第 11 条 rate_limit 且不调 transport、不落 sent

用法：
  mcp-server/.venv/bin/python mcp-server/scripts/story_probe_reply_gate.py <scenario-id | all>
"""

import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

MCP_DIR = Path(__file__).resolve().parents[1]
if str(MCP_DIR) not in sys.path:
    sys.path.insert(0, str(MCP_DIR))

_BOOT = Path(tempfile.mkdtemp(prefix="probe-reply-gate-boot-"))
os.environ["VAAS_DB_PATH"] = str(_BOOT / "vaas.db")

from mcp_server.content_loop import reply  # noqa: E402
from mcp_server.db import database  # noqa: E402
from mcp_server.tools import content_loop as tools  # noqa: E402

SCENARIOS = ("acc-cvl-reply-1", "acc-cvl-reply-2")

XHS_URL = "https://www.xiaohongshu.com/explore/probe-reply"


class ProbeFail(AssertionError):
    pass


def check(cond, msg):
    if not cond:
        raise ProbeFail(msg)


def _short(obj, n=400):
    return json.dumps(obj, ensure_ascii=False, default=str)[:n]


def _fresh(tmp, policy):
    tmp = Path(tmp)
    db = tmp / "vaas.db"
    os.environ["VAAS_DB_PATH"] = str(db)
    database.DB_PATH = db
    database.VAAS_ROOT = tmp
    database.init_schema(db)
    policy_file = tmp / "policy.json"
    policy_file.write_text(json.dumps(policy, ensure_ascii=False), encoding="utf-8")
    os.environ["VAAS_REPLY_POLICY"] = str(policy_file)
    reply.set_transport(None)
    return db


def _rows(db, sql, args=()):
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def _add_post(db, item_id, url=XHS_URL):
    item = tools.content_item_get(item_id)
    slug = item["slug"]
    conn = sqlite3.connect(str(db))
    try:
        conn.execute("INSERT INTO assets (id, slug, type, stage) VALUES (?,?,?,?)",
                     (f"asset-{slug}", slug, "video", "published"))
        conn.execute("INSERT INTO distribution (asset_id, platform, url, status) VALUES (?,?,?,?)",
                     (f"asset-{slug}", "xiaohongshu", url, "uploaded"))
        conn.commit()
    finally:
        conn.close()


def _collect_threads(item_id, comments):
    """comments: [{platform_comment_id, text}] → {platform_comment_id: thread_id}。"""
    out = tools.engagement_collect(item_id, "xiaohongshu", {"comments": comments})
    check(out.get("ok") is True, f"engagement_collect 应 ok，实际 {_short(out)}")
    threads = tools.engagement_list(content_item_id=item_id, limit=100)["threads"]
    return {t["platform_comment_id"]: t["id"] for t in threads}


def _fake_transport(calls):
    def fake(platform, post_url, platform_comment_id, text, *, timeout=30):
        calls.append({"platform": platform, "post_url": post_url,
                      "platform_comment_id": platform_comment_id, "text": text})
        return {"platform_reply_id": f"pr-{len(calls)}"}

    return fake


def probe_reply_1(tmp):
    """acc-cvl-reply-1：先审后发全链路（草稿/never/审批闸/审计），全程零发送。"""
    policy = {"always_review": True, "auto_ok_categories": [],
              "never_reply_categories": ["spam", "negative"],
              "lead_categories": ["consult", "intent"], "rate_limit": {"per_hour": 10}}
    db = _fresh(tmp, policy)
    calls = []
    reply.set_transport(_fake_transport(calls))
    try:
        item = tools.content_item_create(title="探针内容", slug="probe-reply")
        item_id = item["id"]
        _add_post(db, item_id)
        tids = _collect_threads(item_id, [
            {"platform_comment_id": "c1", "text": "请问这个怎么买"},
            {"platform_comment_id": "c2", "text": "加V信看主页"},
        ])
        t1, t2 = tids["c1"], tids["c2"]

        r = tools.engagement_classify(t1, "consult")
        check(r.get("ok") is True, f"classify t1 应 ok，实际 {_short(r)}")
        r = tools.engagement_classify(t2, "spam")
        check(r.get("ok") is True, f"classify t2 应 ok，实际 {_short(r)}")

        d1 = tools.engagement_draft(t1, "你好，感谢咨询～可以看主页链接")
        check(d1.get("ok") is True and d1.get("action") == "queued_for_review"
              and d1.get("status") == "pending_review" and d1.get("lead") is True
              and isinstance(d1.get("message_id"), int),
              f"t1 草稿应 queued_for_review/pending_review/lead/message_id(int)，实际 {_short(d1)}")
        msg_id = d1["message_id"]

        d2 = tools.engagement_draft(t2, "感谢关注")
        check(d2.get("ok") is True and d2.get("action") == "never_reply"
              and d2.get("message_id") is None,
              f"t2 应 never_reply 且无 message_id，实际 {_short(d2)}")

        pend = tools.engagement_list(content_item_id=item_id, status="pending_review")["threads"]
        check(len(pend) == 1 and pend[0]["id"] == t1,
              f"pending_review 应恰 1 条且是 t1，实际 {_short([x['id'] for x in pend])}")
        never = tools.engagement_list(content_item_id=item_id, status="never_reply")["threads"]
        check(len(never) == 1 and never[0]["id"] == t2,
              f"never_reply 应恰 1 条且是 t2，实际 {_short([x['id'] for x in never])}")

        r1 = tools.engagement_reply(t1, message_id=msg_id)
        check(r1.get("ok") is False and r1.get("error") == "needs_approval",
              f"无审批应 needs_approval，实际 {_short(r1)}")
        r2 = tools.engagement_reply(t2)
        check(r2.get("ok") is False and r2.get("error") == "never_reply",
              f"spam 应 never_reply，实际 {_short(r2)}")
        check(calls == [], f"审批前/spam 不应调 transport，实际 {_short(calls)}")

        n_sent = _rows(db, "SELECT COUNT(*) AS c FROM comment_messages WHERE sent_at IS NOT NULL")[0]["c"]
        check(n_sent == 0, f"不应有已发送消息，实际 {n_sent}")
        outs = _rows(db, "SELECT thread_id FROM comment_messages WHERE direction='out'")
        check(len(outs) == 1 and outs[0]["thread_id"] == t1,
              f"out 消息应只有 t1 一条草稿，实际 {_short(outs)}")
        actions = {r["action"] for r in _rows(db, "SELECT action FROM reply_log")}
        for need in ("drafted", "never_reply", "blocked_review"):
            check(need in actions, f"reply_log 应含 action={need}，实际 {_short(sorted(actions))}")
    finally:
        reply.set_transport(None)


def probe_reply_2(tmp):
    """acc-cvl-reply-2：限流闸——同小时第 11 条被拒且零副作用。"""
    policy = {"always_review": True, "auto_ok_categories": [],
              "never_reply_categories": ["spam", "negative"], "rate_limit": {"per_hour": 10}}
    db = _fresh(tmp, policy)
    now = "2026-12-25T12:00:00+00:00"
    calls = []
    reply.set_transport(_fake_transport(calls))
    try:
        item = tools.content_item_create(title="限流探针", slug="probe-reply-2")
        item_id = item["id"]
        _add_post(db, item_id)
        tids = _collect_threads(item_id, [
            {"platform_comment_id": f"p{i}", "text": f"第 {i} 条咨询"} for i in range(1, 12)
        ])

        for i in range(1, 11):
            tid = tids[f"p{i}"]
            c = tools.engagement_classify(tid, "consult")
            check(c.get("ok") is True, f"p{i} classify 失败：{_short(c)}")
            d = tools.engagement_draft(tid, f"回复 {i}")
            check(d.get("ok") is True, f"p{i} draft 失败：{_short(d)}")
            r = tools.engagement_reply(tid, message_id=d["message_id"], approved_by="probe", now=now)
            check(r.get("ok") is True and r.get("sent") is True,
                  f"p{i} 应发送成功，实际 {_short(r)}")
        check(len(calls) == 10, f"fake.calls 应 10，实际 {len(calls)}")
        n_sent_log = _rows(db, "SELECT COUNT(*) AS c FROM reply_log WHERE action='sent'")[0]["c"]
        check(n_sent_log == 10, f"reply_log sent 行应 10，实际 {n_sent_log}")

        t11 = tids["p11"]
        check(tools.engagement_classify(t11, "consult").get("ok") is True, "p11 classify 失败")
        d11 = tools.engagement_draft(t11, "回复 11")
        check(d11.get("ok") is True and isinstance(d11.get("message_id"), int),
              f"p11 draft 失败：{_short(d11)}")
        r11 = tools.engagement_reply(t11, message_id=d11["message_id"], approved_by="probe", now=now)
        check(r11.get("ok") is False and r11.get("error") == "rate_limit"
              and r11.get("reason") == "rate_limit"
              and r11.get("limit") == 10 and r11.get("sent_last_hour") == 10,
              f"第 11 条应 rate_limit(limit=10, sent_last_hour=10)，实际 {_short(r11)}")
        check(len(calls) == 10, f"限流被拒后 fake.calls 应仍 10，实际 {len(calls)}")
        rl = _rows(db, "SELECT detail FROM reply_log WHERE action='rate_limited'")
        check(len(rl) == 1 and json.loads(rl[0]["detail"]).get("reason") == "rate_limit",
              f"reply_log 应恰 1 条 rate_limited 且 detail.reason=rate_limit，实际 {_short(rl)}")
        msg = _rows(db, "SELECT sent_at FROM comment_messages WHERE id=?", (d11["message_id"],))[0]
        check(msg["sent_at"] is None, f"p11 消息 sent_at 应 NULL，实际 {_short(msg)}")
        thread = _rows(db, "SELECT status FROM comment_threads WHERE id=?", (t11,))[0]
        check(thread["status"] == "pending_review",
              f"p11 线程应仍 pending_review，实际 {_short(thread)}")
    finally:
        reply.set_transport(None)


_PROBES = {
    "acc-cvl-reply-1": probe_reply_1,
    "acc-cvl-reply-2": probe_reply_2,
}


def main(argv):
    if len(argv) != 2:
        print("用法: story_probe_reply_gate.py <acc-cvl-* | all>", file=sys.stderr)
        return 2
    arg = argv[1]
    if arg == "all":
        targets = list(SCENARIOS)
    elif arg in SCENARIOS:
        targets = [arg]
    else:
        print(f"未知场景: {arg}", file=sys.stderr)
        return 2

    ok = True
    for sid in targets:
        try:
            with tempfile.TemporaryDirectory(prefix=f"probe-{sid}-") as tmp:
                _PROBES[sid](tmp)
            print(f"PROBE OK {sid}")
        except ProbeFail as exc:
            ok = False
            print(f"PROBE FAIL {sid}: {exc}")
        except Exception as exc:  # noqa: BLE001
            ok = False
            print(f"PROBE FAIL {sid}: {type(exc).__name__}: {exc}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))