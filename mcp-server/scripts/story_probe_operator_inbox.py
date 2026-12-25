#!/usr/bin/env python3
"""故事探针：add-video-operator-inbox 的 2 条场景（M8 闸口待办）。

  acc-cvl-inbox-1   四组一屏：produced→review / reviewed→confirm / escalated / pending_review(带草稿)；已发布与已回复不出现
  acc-cvl-inbox-2   空库全 0；inbox_list 只读（前后全表行数快照逐表相等）

用法：
  mcp-server/.venv/bin/python mcp-server/scripts/story_probe_operator_inbox.py <scenario-id | all>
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

_BOOT = Path(tempfile.mkdtemp(prefix="probe-operator-inbox-boot-"))
os.environ["VAAS_DB_PATH"] = str(_BOOT / "vaas.db")

from mcp_server.content_loop import reply  # noqa: E402
from mcp_server.db import database  # noqa: E402
from mcp_server.tools import content_loop as tools  # noqa: E402

SCENARIOS = ("acc-cvl-inbox-1", "acc-cvl-inbox-2")

ALL_TRUE = {"copyright": True, "captions": True, "claims": True, "platform_policy": True}
XHS_URL = "https://www.xiaohongshu.com/explore/probe-inbox"
BUCKETS = ("review", "confirm", "reply", "escalated")


class ProbeFail(AssertionError):
    pass


def check(cond, msg):
    if not cond:
        raise ProbeFail(msg)


def _short(obj, n=400):
    return json.dumps(obj, ensure_ascii=False, default=str)[:n]


def _fresh(tmp):
    tmp = Path(tmp)
    db = tmp / "vaas.db"
    os.environ["VAAS_DB_PATH"] = str(db)
    database.DB_PATH = db
    database.VAAS_ROOT = tmp
    database.init_schema(db)
    reply.set_transport(None)
    return db


def _rows(db, sql, args=()):
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def _table_counts(db):
    conn = sqlite3.connect(str(db))
    try:
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}
    finally:
        conn.close()


def _make_item(slug, target="produced"):
    item = tools.content_item_create(title=f"探针{slug[-1].upper()}", slug=slug)
    item_id = item["id"]
    tools.content_item_update(item_id, status="scripted")
    tools.content_item_update(item_id, status="produced")
    if target in ("reviewed", "published"):
        rv = tools.review_submit(item_id, passed=True, checks=dict(ALL_TRUE), reviewer="probe")
        check(rv.get("ok") is True, f"{slug} review_submit 应 ok，实际 {_short(rv)}")
    if target == "published":
        for step in ("confirmed", "publishing", "published"):
            out = tools.content_item_update(item_id, status=step)
            check(out.get("status") == step, f"{slug} 推 {step} 失败：{_short(out)}")
    return item_id


def _seed_common(tmp):
    db = _fresh(tmp)
    a_id = _make_item("probe-inbox-a", "produced")
    b_id = _make_item("probe-inbox-b", "reviewed")
    c_id = _make_item("probe-inbox-c", "published")

    raw = {"comments": [
        {"platform_comment_id": "c1", "author": "小红", "text": "请问这个怎么买",
         "created_at": "2026-12-25T10:00:00+00:00"},
        {"platform_comment_id": "c2", "author": "小蓝", "text": "想批量下单",
         "created_at": "2026-12-25T10:01:00+00:00"},
        {"platform_comment_id": "c3", "author": "小绿", "text": "谢谢分享",
         "created_at": "2026-12-25T10:02:00+00:00"},
    ]}
    col = tools.engagement_collect(a_id, "xiaohongshu", raw)
    check(col.get("ok") is True, f"engagement_collect 应 ok，实际 {_short(col)}")
    threads = {t["platform_comment_id"]: t["id"] for t in
               tools.engagement_list(content_item_id=a_id, limit=50)["threads"]}
    t1, t2, t3 = threads["c1"], threads["c2"], threads["c3"]

    check(tools.engagement_classify(t1, "consult").get("ok") is True, "t1 classify 失败")
    d1 = tools.engagement_draft(t1, "感谢咨询，详情看主页～")
    check(d1.get("ok") is True and d1.get("status") == "pending_review",
          f"t1 draft 应 pending_review，实际 {_short(d1)}")

    check(tools.engagement_classify(t2, "intent").get("ok") is True, "t2 classify 失败")
    r2 = tools.engagement_record(t2, "escalated", note="高意向")
    check(r2.get("ok") is True and r2.get("status") == "escalated",
          f"t2 record 应 escalated，实际 {_short(r2)}")

    check(tools.engagement_classify(t3, "other").get("ok") is True, "t3 classify 失败")
    d3 = tools.engagement_draft(t3, "谢谢支持")
    check(d3.get("ok") is True, f"t3 draft 失败：{_short(d3)}")

    def fake(platform, post_url, platform_comment_id, text, *, timeout=30):
        return {"platform_reply_id": "probe-reply-1"}

    reply.set_transport(fake)
    try:
        r3 = tools.engagement_reply(t3, approved_by="probe", url=XHS_URL)
    finally:
        reply.set_transport(None)
    check(r3.get("ok") is True and r3.get("thread_status") == "replied",
          f"t3 reply 应 replied，实际 {_short(r3)}")
    return db, {"a": a_id, "b": b_id, "c": c_id, "t1": t1, "t2": t2, "t3": t3}


def probe_inbox_1(tmp):
    """acc-cvl-inbox-1：四组一屏内容与计数。"""
    db, ids = _seed_common(tmp)
    inbox = tools.inbox_list()
    check(inbox.get("ok") is True, f"inbox_list 应 ok，实际 {_short(inbox)}")
    check([x["id"] for x in inbox["review"]] == [ids["a"]],
          f"review 应只有 A，实际 {_short([x.get('id') for x in inbox['review']])}")
    check([x["id"] for x in inbox["confirm"]] == [ids["b"]],
          f"confirm 应只有 B，实际 {_short([x.get('id') for x in inbox['confirm']])}")
    check([x["thread_id"] for x in inbox["escalated"]] == [ids["t2"]],
          f"escalated 应只有 t2，实际 {_short([x.get('thread_id') for x in inbox['escalated']])}")
    check(len(inbox["reply"]) == 1, f"reply 应恰 1 条，实际 {_short(inbox['reply'])}")
    row = inbox["reply"][0]
    check(row.get("thread_id") == ids["t1"], f"reply 应是 t1，实际 {_short(row)}")
    check(row.get("platform") == "xiaohongshu", f"platform 应 xiaohongshu，实际 {row.get('platform')!r}")
    check(row.get("author") == "小红" and row.get("text") == "请问这个怎么买",
          f"author/text 应来自 c1，实际 {_short({k: row.get(k) for k in ('author', 'text')})}")
    check(row.get("category") == "consult", f"category 应 consult，实际 {row.get('category')!r}")
    check(row.get("draft_text") == "感谢咨询，详情看主页～",
          f"draft_text 应是最新草稿，实际 {row.get('draft_text')!r}")
    check(isinstance(row.get("message_id"), int), f"message_id 应 int，实际 {row.get('message_id')!r}")
    check(row.get("lead") is True, f"lead 应 True，实际 {row.get('lead')!r}")
    check(ids["c"] not in [x["id"] for x in inbox["review"] + inbox["confirm"]], "已发布 C 不应出现")
    check(ids["t3"] not in [x["thread_id"] for x in inbox["reply"] + inbox["escalated"]],
          "已回复 t3 不应出现")
    check(inbox["counts"] == {"review": 1, "confirm": 1, "reply": 1, "escalated": 1},
          f"counts 应为四 1，实际 {_short(inbox['counts'])}")
    _ = db


def probe_inbox_2(tmp):
    """acc-cvl-inbox-2：空库全 0；inbox_list 只读不写任何表。"""
    db = _fresh(tmp)
    empty = tools.inbox_list()
    check(empty.get("ok") is True, f"空库 inbox_list 应 ok，实际 {_short(empty)}")
    check(empty["counts"] == {k: 0 for k in BUCKETS},
          f"空库 counts 应全 0，实际 {_short(empty['counts'])}")
    for key in BUCKETS:
        check(empty[key] == [], f"空库 {key} 应为 []，实际 {_short(empty[key])}")

    item_id = _make_item("probe-inbox-ro", "produced")
    raw = {"comments": [{"platform_comment_id": "r1", "author": "甲", "text": "怎么买"}]}
    check(tools.engagement_collect(item_id, "xiaohongshu", raw).get("ok") is True, "collect 失败")
    tid = tools.engagement_list(content_item_id=item_id)["threads"][0]["id"]
    check(tools.engagement_classify(tid, "consult").get("ok") is True, "classify 失败")
    check(tools.engagement_draft(tid, "你好").get("ok") is True, "draft 失败")

    before = _table_counts(db)
    out = tools.inbox_list()
    after = _table_counts(db)
    check(out.get("ok") is True, f"inbox_list 应 ok，实际 {_short(out)}")
    check(after == before, f"inbox_list 不得写任何表：前 {_short(before)} 后 {_short(after)}")
    check(out["counts"]["review"] == 1 and out["counts"]["reply"] == 1,
          f"counts 应 review=1/reply=1，实际 {_short(out['counts'])}")


_PROBES = {
    "acc-cvl-inbox-1": probe_inbox_1,
    "acc-cvl-inbox-2": probe_inbox_2,
}


def main(argv):
    if len(argv) != 2:
        print("用法: story_probe_operator_inbox.py <acc-cvl-* | all>", file=sys.stderr)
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