#!/usr/bin/env python3
"""故事探针：add-video-loop-replay 的 2 条场景（M9 闭环回放）。

  acc-cvl-replay-1   全链回放：七类事件齐全、按真实时刻升序、未发草稿排最后；id/slug 两种定位一致
  acc-cvl-replay-2   空链只有 created；未知 id → not_found

用法：
  mcp-server/.venv/bin/python mcp-server/scripts/story_probe_loop_replay.py <scenario-id | all>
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

_BOOT = Path(tempfile.mkdtemp(prefix="probe-loop-replay-boot-"))
os.environ["VAAS_DB_PATH"] = str(_BOOT / "vaas.db")

from mcp_server.content_loop import reply  # noqa: E402
from mcp_server.content_loop.replay import EVENT_TYPES, _epoch  # noqa: E402
from mcp_server.db import database  # noqa: E402
from mcp_server.tools import content_loop as tools  # noqa: E402
from mcp_server.tools.publish import publish_record  # noqa: E402

SCENARIOS = ("acc-cvl-replay-1", "acc-cvl-replay-2")

ALL_TRUE = {"copyright": True, "captions": True, "claims": True, "platform_policy": True}
XHS_URL = "https://www.xiaohongshu.com/explore/probe-replay"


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


def _exec(db, sql, args=()):
    conn = sqlite3.connect(str(db))
    try:
        conn.execute(sql, args)
        conn.commit()
    finally:
        conn.close()


def probe_replay_1(tmp):
    """acc-cvl-replay-1：全链七类事件回放。"""
    db = _fresh(tmp)
    item = tools.content_item_create(title="探针回放", slug="probe-loop-replay")
    item_id = item["id"]
    for step in ("scripted", "produced"):
        out = tools.content_item_update(item_id, status=step)
        check(out.get("status") == step, f"推 {step} 失败：{_short(out)}")
    rv = tools.review_submit(item_id, passed=True, checks=dict(ALL_TRUE), reviewer="probe")
    check(rv.get("ok") is True, f"review_submit 失败：{_short(rv)}")
    for step in ("confirmed", "publishing", "published"):
        out = tools.content_item_update(item_id, status=step)
        check(out.get("status") == step, f"推 {step} 失败：{_short(out)}")

    _exec(db, "INSERT INTO assets (id, slug, type, stage) VALUES (?,?,?,?)",
          ("asset-probe-replay", "probe-loop-replay", "video", "rendered"))
    rec = publish_record("probe-loop-replay", "xiaohongshu", url=XHS_URL)
    check(rec.get("status") == "uploaded", f"publish_record 失败：{_short(rec)}")

    raw = {"comments": [
        {"platform_comment_id": "c1", "author": "甲", "text": "请问怎么买",
         "created_at": "2026-12-25T10:00:00+00:00"},
        {"platform_comment_id": "c2", "author": "乙", "text": "支持一下",
         "created_at": "2026-12-25T10:05:00+00:00"},
    ]}
    col = tools.engagement_collect(item_id, "xiaohongshu", raw)
    check(col.get("ok") is True, f"engagement_collect 失败：{_short(col)}")
    tids = {t["platform_comment_id"]: t["id"] for t in
            tools.engagement_list(content_item_id=item_id, limit=50)["threads"]}
    t1, t2 = tids["c1"], tids["c2"]

    check(tools.engagement_classify(t1, "consult").get("ok") is True, "t1 classify 失败")
    d1 = tools.engagement_draft(t1, "感谢咨询，详情看主页～")
    check(d1.get("ok") is True, f"t1 draft 失败：{_short(d1)}")

    check(tools.engagement_classify(t2, "other").get("ok") is True, "t2 classify 失败")
    d2 = tools.engagement_draft(t2, "谢谢支持")
    check(d2.get("ok") is True, f"t2 draft 失败：{_short(d2)}")

    def fake(platform, post_url, platform_comment_id, text, *, timeout=30):
        return {"platform_reply_id": "probe-replay-reply"}

    reply.set_transport(fake)
    try:
        sent = tools.engagement_reply(t2, approved_by="probe", url=XHS_URL)
    finally:
        reply.set_transport(None)
    check(sent.get("ok") is True and sent.get("thread_status") == "replied",
          f"t2 engagement_reply 应 replied，实际 {_short(sent)}")

    met = tools.metrics_collect(item_id, "xiaohongshu",
                                {"views": 100, "likes": 5, "comments": 2,
                                 "collects": 1, "shares": 0})
    check(met.get("ok") is True, f"metrics_collect 失败：{_short(met)}")

    _exec(db, "INSERT INTO content_notes (id, kind, content_item_id, note, confidence, expires_at,"
              " created_at) VALUES (?,?,?,?,?,?,?)",
          ("note-probe-replay", "lesson", item_id,
           json.dumps({"observation": "相关（小样本，非因果）"}, ensure_ascii=False),
           0.3, None, "2026-12-25T12:00:00+00:00"))

    tl = tools.content_item_timeline(item_id)
    check(tl.get("ok") is True and tl.get("item", {}).get("id") == item_id,
          f"timeline 应 ok 且 item.id 匹配，实际 {_short({k: tl.get(k) for k in ('ok', 'item')})}")
    events = tl["events"]
    check({e["type"] for e in events} == set(EVENT_TYPES),
          f"事件类型应覆盖全部七类，实际 {_short(sorted({e['type'] for e in events}))}")
    epochs = [_epoch(e.get("at")) for e in events if e.get("at") is not None]
    check(epochs == sorted(epochs), f"非 None 的 at 应按 epoch 非降序，实际 {_short(epochs)}")
    last = events[-1]
    check(last["type"] == "reply" and last.get("at") is None and last.get("sent") is False,
          f"最后一条应是未发草稿 reply(at=None, sent=False)，实际 {_short(last)}")
    by_type = {}
    for e in events:
        by_type.setdefault(e["type"], []).append(e)
    check(by_type["review"][0].get("passed") is True,
          f"review 事件 passed 应 True，实际 {_short(by_type['review'][0])}")
    dist = by_type["distribution"][0]
    check(dist.get("platform") == "xiaohongshu" and bool(dist.get("url")),
          f"distribution 事件应含 xiaohongshu 与非空 url，实际 {_short(dist)}")
    check(by_type["metrics"][0].get("status") == "ok",
          f"metrics 事件 status 应 ok，实际 {_short(by_type['metrics'][0])}")
    note = by_type["note"][0]
    check(note.get("kind") == "lesson" and isinstance(note.get("note"), dict),
          f"note 事件应 kind=lesson 且 note 为 dict，实际 {_short(note)}")
    want_counts = {"events": len(events), "comments": 2, "replies": 2,
                   "distributions": 1, "metrics": 1, "notes": 1}
    check(tl.get("counts") == want_counts,
          f"counts 应为 {want_counts}，实际 {_short(tl.get('counts'))}")

    by_slug = tools.content_item_timeline("probe-loop-replay")
    check(by_slug.get("ok") is True and by_slug.get("item", {}).get("id") == item_id,
          f"按 slug 回放 item.id 应匹配，实际 {_short({k: by_slug.get(k) for k in ('ok', 'item')})}")
    check(by_slug.get("events") == events, "按 slug 与按 id 的事件流应一致")


def probe_replay_2(tmp):
    """acc-cvl-replay-2：空链只有 created；未知 id → not_found。"""
    _fresh(tmp)
    item = tools.content_item_create(title="空链探针", slug="probe-loop-replay-empty")
    tl = tools.content_item_timeline(item["id"])
    check(tl.get("ok") is True, f"空链 timeline 应 ok，实际 {_short(tl)}")
    check(len(tl["events"]) == 1 and tl["events"][0]["type"] == "created",
          f"空链应只有 created 一条，实际 {_short(tl['events'])}")
    check(tl.get("counts") == {"events": 1, "comments": 0, "replies": 0, "distributions": 0,
                               "metrics": 0, "notes": 0},
          f"空链 counts 不符，实际 {_short(tl.get('counts'))}")
    check(tl.get("truncated") is False, f"空链 truncated 应 False，实际 {tl.get('truncated')!r}")

    missing = tools.content_item_timeline("no-such-item")
    check(missing.get("ok") is False and missing.get("error") == "not_found",
          f"未知 id 应 not_found，实际 {_short(missing)}")


_PROBES = {
    "acc-cvl-replay-1": probe_replay_1,
    "acc-cvl-replay-2": probe_replay_2,
}


def main(argv):
    if len(argv) != 2:
        print("用法: story_probe_loop_replay.py <acc-cvl-* | all>", file=sys.stderr)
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