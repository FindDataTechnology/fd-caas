#!/usr/bin/env python3
"""故事探针：add-video-content-attribution 的 2 条场景（M2 归因 v0）。

  acc-cvl-lessons-1   3 条已发布 item × 2 天快照 + 评论 → lessons_derive 写出 lesson（形状/证据/幂等 id）
  acc-cvl-lessons-2   只有 1 条内容有快照 → insufficient_sample，content_notes 0 行、lessons_list count 0

用法：
  mcp-server/.venv/bin/python mcp-server/scripts/story_probe_content_attribution.py <scenario-id | all>
"""

import json
import os
import sqlite3
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

MCP_DIR = Path(__file__).resolve().parents[1]
if str(MCP_DIR) not in sys.path:
    sys.path.insert(0, str(MCP_DIR))

_BOOT = Path(tempfile.mkdtemp(prefix="probe-content-attr-boot-"))
os.environ["VAAS_DB_PATH"] = str(_BOOT / "vaas.db")

from mcp_server.db import database  # noqa: E402
from mcp_server.tools import content_loop as tools  # noqa: E402

SCENARIOS = ("acc-cvl-lessons-1", "acc-cvl-lessons-2")

ALL_TRUE = {"copyright": True, "captions": True, "claims": True, "platform_policy": True}
D1 = "2026-12-23T01:00:00+00:00"
D2 = "2026-12-24T01:00:00+00:00"
RELATED = "相关（小样本，非因果）"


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
    return db


def _publish(title):
    item = tools.content_item_create(title=title)
    check(item.get("ok") is not False and item.get("id"), f"content_item_create 失败：{_short(item)}")
    item_id = item["id"]
    tools.content_item_update(item_id, status="scripted")
    tools.content_item_update(item_id, status="produced")
    rv = tools.review_submit(item_id, True, checks=dict(ALL_TRUE), reviewer="probe")
    check(rv.get("ok") is True, f"review_submit 失败：{_short(rv)}")
    for step in ("confirmed", "publishing", "published"):
        tools.content_item_update(item_id, status=step)
    got = tools.content_item_get(item_id)
    check(got.get("status") == "published", f"应推到 published，实际 {_short(got)}")
    return item_id


def _two_day_metrics(item_id, metrics):
    for fetched_at in (D1, D2):
        r = tools.metrics_collect(item_id, "xiaohongshu", metrics, fetched_at=fetched_at)
        check(r.get("ok") is True, f"metrics_collect 失败：{_short(r)}")


def _insert_comments(db, item_id, n):
    conn = sqlite3.connect(str(db))
    try:
        for i in range(n):
            conn.execute(
                "INSERT INTO comment_threads (id, content_item_id, platform, platform_comment_id,"
                " first_seen_at, last_seen_at, status) VALUES (?,?,?,?,?,?,?)",
                (f"{item_id}-th{i}", item_id, "xiaohongshu", f"{item_id}-c{i}", D1, D1, "new"),
            )
        conn.commit()
    finally:
        conn.close()


def probe_1(tmp):
    db = _fresh(tmp)
    a = _publish("probe-a")
    b = _publish("probe-b")
    c = _publish("probe-c")
    _two_day_metrics(a, {"views": 1000, "likes": 100, "comments": 20, "collects": 30, "shares": 10})
    _two_day_metrics(b, {"views": 1000, "likes": 50, "comments": 10, "collects": 10, "shares": 5})
    _two_day_metrics(c, {"views": 1000, "likes": 30, "comments": 5, "collects": 5, "shares": 5})
    _insert_comments(db, a, 3)
    _insert_comments(db, b, 1)

    r = tools.lessons_derive()
    check(r.get("ok") is True, f"lessons_derive 应 ok，实际 {_short(r)}")
    check(r.get("written", 0) >= 1, f"written 应 >= 1，实际 {_short(r)}")
    check(r.get("sample_size") == {"items": 3, "days": 2},
          f"sample_size 应 {{items:3, days:2}}，实际 {_short(r.get('sample_size'))}")

    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute("SELECT * FROM content_notes WHERE kind='lesson'").fetchall()
    finally:
        conn.close()
    check(len(rows) >= 1, "content_notes 应至少 1 条 lesson")
    now = datetime.now(timezone.utc)
    for row in rows:
        note = json.loads(row["note"])
        check(RELATED in note.get("observation", ""),
              f"observation 缺「{RELATED}」：{_short(note)}")
        check(isinstance(note.get("evidence"), dict) and note["evidence"],
              f"evidence 应非空 dict：{_short(note)}")
        check(note.get("sample_size", {}).get("items") == 3,
              f"sample_size.items 应 3：{_short(note.get('sample_size'))}")
        check(0 < note.get("confidence", 0) <= 0.5, f"confidence 越界：{_short(note)}")
        expires = row["expires_at"]
        check(bool(expires), f"{row['id']} expires_at 空")
        exp_dt = datetime.fromisoformat(str(expires).replace("Z", "+00:00"))
        if exp_dt.tzinfo is None:
            exp_dt = exp_dt.replace(tzinfo=timezone.utc)
        check(exp_dt > now, f"{row['id']} expires_at {expires} 应晚于当前 UTC")
        check(abs(row["confidence"] - note["confidence"]) < 1e-9,
              f"{row['id']} 行 confidence 与 note.confidence 不一致")

    ids = {row["id"] for row in rows}
    top_id = f"lesson-top-item-{a}"
    check(top_id in ids, f"应有 {top_id}，实际 id 集合 {sorted(ids)}")
    top_note = json.loads(next(row["note"] for row in rows if row["id"] == top_id))
    check(top_note.get("kind") == "topic", f"top lesson note.kind 应 topic：{_short(top_note)}")
    check(top_note.get("evidence", {}).get("engagement_rate") == 0.16,
          f"top lesson engagement_rate 应 0.16：{_short(top_note)}")

    listed = tools.lessons_list()
    check(listed.get("count", 0) >= 1, f"lessons_list count 应 >= 1：{_short(listed)}")
    listed_ids = {it["id"] for it in listed.get("items", [])}
    check(listed_ids & ids, f"lessons_list 应含刚写出的 lesson：{_short(sorted(listed_ids))}")


def probe_2(tmp):
    db = _fresh(tmp)
    a = _publish("probe-only")
    _two_day_metrics(a, {"views": 1000, "likes": 100, "comments": 20, "collects": 30, "shares": 10})

    r = tools.lessons_derive()
    check(r.get("ok") is False, f"应 ok=false，实际 {_short(r)}")
    check(r.get("error") == "insufficient_sample", f"应 insufficient_sample：{_short(r)}")
    check(r.get("have") == 1 and r.get("need") == 3, f"have/need 应为 1/3：{_short(r)}")
    check(bool(r.get("message")), f"message 应非空：{_short(r)}")

    conn = sqlite3.connect(str(db))
    try:
        n = conn.execute("SELECT COUNT(*) FROM content_notes").fetchone()[0]
    finally:
        conn.close()
    check(n == 0, f"content_notes 应 0 行，实际 {n}")
    listed = tools.lessons_list()
    check(listed.get("count") == 0, f"lessons_list count 应 0：{_short(listed)}")


_PROBES = {
    "acc-cvl-lessons-1": probe_1,
    "acc-cvl-lessons-2": probe_2,
}


def main(argv):
    if len(argv) != 2:
        print("用法: story_probe_content_attribution.py <acc-cvl-* | all>", file=sys.stderr)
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