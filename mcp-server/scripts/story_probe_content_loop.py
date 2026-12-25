#!/usr/bin/env python3
"""故事探针：caas-video-loop 的 9 条场景（M1 add-video-content-loop）。

  acc-cvl-ledger-1/2/3           us-cvl-content-item-ledger
  acc-cvl-engagement-1/2/3       us-cvl-engagement-collect
  acc-cvl-metrics-1/2/3          us-cvl-metrics-snapshot

用法：
  mcp-server/.venv/bin/python mcp-server/scripts/story_probe_content_loop.py <scenario-id | all>

每个场景一个 tempfile.TemporaryDirectory() 下的新 sqlite（设 VAAS_DB_PATH → init_schema），
全部经 mcp_server.tools.content_loop 的工具函数走真实路径；不联网，只用 stdlib + 仓内模块。
单场景通过打印 `PROBE OK <scenario-id>` 退出 0；失败打印失败断言与真实值退出 1；未知参数退出 2。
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

# import mcp_server 之前先把 VAAS_DB_PATH 指到探针临时目录（每场景再覆盖到各自 tmp）
os.environ["VAAS_DB_PATH"] = os.path.join(
    tempfile.mkdtemp(prefix="probe-content-loop-"), "vaas.db"
)

from mcp_server.content_loop import state  # noqa: E402
from mcp_server.db import database  # noqa: E402
from mcp_server.tools import content_loop as tools  # noqa: E402

FIXTURES = MCP_DIR / "tests" / "fixtures"

ALL_TRUE = {"copyright": True, "captions": True, "claims": True, "platform_policy": True}


SCENARIOS = (
    "acc-cvl-ledger-1",
    "acc-cvl-ledger-2",
    "acc-cvl-ledger-3",
    "acc-cvl-engagement-1",
    "acc-cvl-engagement-2",
    "acc-cvl-engagement-3",
    "acc-cvl-metrics-1",
    "acc-cvl-metrics-2",
    "acc-cvl-metrics-3",
)

NEW_TABLES = ("content_items", "comment_threads", "comment_messages",
              "metrics_snapshots", "content_notes")

# 旧版 vaas.db（只有 assets / distribution，没有 5 张新表）
OLD_DDL = """
CREATE TABLE assets (
    id TEXT PRIMARY KEY,
    slug TEXT UNIQUE NOT NULL,
    type TEXT NOT NULL,
    stage TEXT NOT NULL DEFAULT 'draft',
    title TEXT,
    parent_id TEXT,
    lineage_root TEXT,
    provider TEXT,
    file_path TEXT,
    metadata JSON,
    video_id INTEGER,
    owner TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE distribution (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    asset_id TEXT NOT NULL,
    video_id INTEGER,
    platform TEXT NOT NULL,
    url TEXT,
    status TEXT DEFAULT 'pending',
    error_message TEXT,
    published_at TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
"""


class ProbeFail(AssertionError):
    pass


def check(cond, msg):
    if not cond:
        raise ProbeFail(msg)


def _fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _fresh(tmp):
    """每个场景一个隔离 sqlite：设 VAAS_DB_PATH / database.DB_PATH → init_schema。"""
    tmp = Path(tmp)
    dl = tmp / "downloads"
    dl.mkdir(exist_ok=True)
    db = tmp / "vaas.db"
    os.environ["VAAS_DB_PATH"] = str(db)
    os.environ["VAAS_DOWNLOADS_DIR"] = str(dl)
    database.DB_PATH = db
    database.VAAS_ROOT = tmp
    database.init_schema(db)
    return db


def _count(db, table):
    conn = sqlite3.connect(str(db))
    try:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    finally:
        conn.close()


def _rows(db, sql, args=()):
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def _expect_value_error(fn, *needles):
    try:
        fn()
    except ValueError as exc:
        msg = str(exc)
        for needle in needles:
            check(needle in msg, f"错误文本应含 {needle!r}，实际: {msg}")
        return msg
    raise ProbeFail("应抛 ValueError 但没有")


# ─── us-cvl-content-item-ledger ──────────────────────────────────────────────


def probe_ledger_1(tmp):
    """acc-cvl-ledger-1：建内容 → 沿 CONTENT_STATUSES 全链推进；非法跃迁被拒。"""
    _fresh(tmp)
    row = tools.content_item_create(title="probe")
    item_id = row["id"]
    check(row["status"] == "idea", f"新建行 status 应为 idea，实际 {row['status']!r}")
    check(bool(item_id), "新建行应有 id")
    check(bool(row.get("created_at")) and bool(row.get("updated_at")),
          f"created_at / updated_at 应非空: {row}")

    for target in state.CONTENT_STATUSES[1:]:
        if target == "reviewed":
            # M7 审片闸：进入 reviewed 必须先过 review_submit(passed=True)
            rv = tools.review_submit(item_id, True, checks=dict(ALL_TRUE), reviewer="probe")
            check(rv.get("ok") is True, f"review_submit 失败: {rv}")
        else:
            tools.content_item_update(item_id, status=target)
        got = tools.content_item_get(item_id)
        check(got["status"] == target,
              f"推进到 {target} 后 content_item_get().status 应为 {target}，实际 {got['status']!r}")

    other = tools.content_item_create(title="probe-illegal")
    _expect_value_error(
        lambda: tools.content_item_update(other["id"], status="published"),
        "idea", "scripted",
    )
    check(tools.content_item_get(other["id"])["status"] == "idea",
          "非法跃迁被拒后该行 status 应仍为 idea")
    # 从 scripted 跳 published 同样被拒，文案含当前状态与允许下一状态
    tools.content_item_update(other["id"], status="scripted")
    _expect_value_error(
        lambda: tools.content_item_update(other["id"], status="published"),
        "scripted", "produced",
    )


def probe_ledger_2(tmp):
    """acc-cvl-ledger-2：content_item_get 按 id 或 slug 带回 distributions（小红书 + 抖音）。"""
    tmp = Path(tmp)
    db = _fresh(tmp)
    created = tools.content_item_create(title="probe-dist", slug="probe-loop-a")
    conn = sqlite3.connect(str(db))
    try:
        conn.execute(
            "INSERT INTO assets (id, slug, type, stage, title) VALUES (?,?,?,?,?)",
            ("probe-asset-a", "probe-loop-a", "video", "published", "probe 成片"),
        )
        conn.execute(
            "INSERT INTO distribution (asset_id, platform, url, status) VALUES (?,?,?,?)",
            ("probe-asset-a", "xiaohongshu", "https://example.invalid/probe/xhs", "uploaded"),
        )
        conn.execute(
            "INSERT INTO distribution (asset_id, platform, url, status) VALUES (?,?,?,?)",
            ("probe-asset-a", "douyin", "https://example.invalid/probe/dy", "uploaded"),
        )
        conn.commit()
    finally:
        conn.close()

    for key in (created["id"], "probe-loop-a"):
        got = tools.content_item_get(key)
        dists = got.get("distributions")
        check(isinstance(dists, list) and len(dists) == 2,
              f"content_item_get({key!r}) 的 distributions 应有 2 条，实际 {dists}")
        check({d.get("platform") for d in dists} == {"xiaohongshu", "douyin"},
              f"distributions 平台应含 xiaohongshu/douyin: {dists}")
        for d in dists:
            check({"platform", "url", "status"} <= set(d),
                  f"distribution 条目应含 platform/url/status: {d}")


def probe_ledger_3(tmp):
    """acc-cvl-ledger-3：旧库（只有 assets/distribution 且有行）调 init_schema 两次 → 5 新表 + 旧行一行不少。"""
    tmp = Path(tmp)
    db = tmp / "vaas.db"
    os.environ["VAAS_DB_PATH"] = str(db)
    os.environ["VAAS_DOWNLOADS_DIR"] = str(tmp / "downloads")
    database.DB_PATH = db
    database.VAAS_ROOT = tmp

    conn = sqlite3.connect(str(db))
    try:
        conn.executescript(OLD_DDL)
        conn.execute(
            "INSERT INTO assets (id, slug, type, stage, title)"
            " VALUES ('old-asset', 'old-slug', 'video', 'published', '旧资产')"
        )
        conn.execute(
            "INSERT INTO distribution (asset_id, platform, url, status)"
            " VALUES ('old-asset', 'xiaohongshu', 'https://example.invalid/old', 'uploaded')"
        )
        conn.commit()
        tables_before = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
    finally:
        conn.close()
    check("content_items" not in tables_before, "旧库前置条件：升级前不应有 content_items")

    database.init_schema(db)
    database.init_schema(db)

    conn = sqlite3.connect(str(db))
    try:
        tables_after = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
    finally:
        conn.close()
    for t in NEW_TABLES:
        check(t in tables_after, f"旧库升级后缺表 {t}（有 {sorted(tables_after)}）")
    check(_count(db, "assets") == 1, f"assets 行数应保持 1，实际 {_count(db, 'assets')}")
    check(_count(db, "distribution") == 1,
          f"distribution 行数应保持 1，实际 {_count(db, 'distribution')}")
    assets = _rows(db, "SELECT * FROM assets")
    check(assets[0]["id"] == "old-asset" and assets[0]["slug"] == "old-slug",
          f"旧 assets 行内容被改写: {assets[0]}")
    dists = _rows(db, "SELECT * FROM distribution")
    check(dists[0]["asset_id"] == "old-asset" and dists[0]["platform"] == "xiaohongshu",
          f"旧 distribution 行内容被改写: {dists[0]}")


# ─── us-cvl-engagement-collect ───────────────────────────────────────────────


def probe_engagement_1(tmp):
    """acc-cvl-engagement-1：小红书形状归一化含二级回复；同 payload 再采幂等。"""
    db = _fresh(tmp)
    item = tools.content_item_create(title="probe-engagement")
    raw = _fixture("comments_xiaohongshu.json")
    comments = raw["data"]["comments"]
    expected_rows = sum(1 + len(c.get("sub_comments") or []) for c in comments)
    check(expected_rows >= 4, f"fixture 应至少 4 行（一级 + 二级），实际 {expected_rows}")

    out = tools.engagement_collect(item["id"], "xiaohongshu", raw)
    check(out.get("ok") is True, f"engagement_collect 应 ok=true，实际 {out}")
    check(out.get("seen") == expected_rows and out.get("inserted") == expected_rows
          and out.get("updated") == 0,
          f"首采 seen/inserted/updated 应 {expected_rows}/{expected_rows}/0，实际 {out}")

    rows = _rows(db, "SELECT * FROM comment_threads")
    check(len(rows) == expected_rows,
          f"comment_threads 应有 {expected_rows} 行，实际 {len(rows)}")
    for r in rows:
        check(r["first_seen_at"] and r["last_seen_at"],
              f"每行 first_seen_at / last_seen_at 应非空: {r}")
        check(r["content_item_id"] == item["id"],
              f"行 content_item_id 应为 {item['id']}，实际 {r['content_item_id']}")
        check(r["platform"] == "xiaohongshu", f"行 platform 应为 xiaohongshu: {r['platform']}")

    by_cid = {r["platform_comment_id"]: r for r in rows}
    subs = [r for r in rows if r["parent_id"] is not None]
    check(subs, "应有二级回复行（parent_id 非空）")
    for s in subs:
        check(s["parent_id"] in by_cid,
              f"二级回复 parent_id={s['parent_id']!r} 应指向一级评论的 platform_comment_id")
        check(by_cid[s["parent_id"]]["parent_id"] is None,
              f"二级回复的父行 {s['parent_id']!r} 应是一级评论")

    for top in comments:
        parent_row = by_cid.get(str(top["id"]))
        check(parent_row is not None, f"一级评论 {top['id']} 未落库")
        check(parent_row["author"] == top["user_info"]["nickname"],
              f"author 应取 user_info.nickname: {parent_row['author']!r} != {top['user_info']['nickname']!r}")
        check(parent_row["text"] == top["content"],
              f"text 应取 content: {parent_row['text']!r} != {top['content']!r}")

    again = tools.engagement_collect(item["id"], "xiaohongshu", raw)
    check(again.get("ok") is True and again.get("inserted") == 0,
          f"同 payload 再采 inserted 应为 0，实际 {again}")
    check(_count(db, "comment_threads") == expected_rows,
          f"重复采集后总行数应仍为 {expected_rows}，实际 {_count(db, 'comment_threads')}")


def probe_engagement_2(tmp):
    """acc-cvl-engagement-2：垃圾 payload → 结构化失败（带缺失字段名），一行都不写。"""
    db = _fresh(tmp)
    item = tools.content_item_create(title="probe-bad-engagement")

    out = tools.engagement_collect(item["id"], "xiaohongshu", {})
    check(out.get("ok") is False, f"空对象应 ok=false，实际 {out}")
    check(bool(out.get("error")), f"失败应带 error，实际 {out}")
    text = str(out.get("error")) + " " + " ".join(str(m) for m in (out.get("missing") or []))
    check("comments" in text or "data" in text,
          f"error / missing 应含缺失字段名（comments 或 data），实际 {out}")
    check(_count(db, "comment_threads") == 0,
          f"空对象不应写 comment_threads，实际 {_count(db, 'comment_threads')} 行")

    bad_entry = {"data": {"comments": [{"content": "没有 id", "user_info": {"nickname": "x"}}]}}
    out2 = tools.engagement_collect(item["id"], "xiaohongshu", bad_entry)
    check(out2.get("ok") is False and bool(out2.get("error")),
          f"元素无 id 应 ok=false 带 error，实际 {out2}")
    text2 = str(out2.get("error")) + " " + " ".join(str(m) for m in (out2.get("missing") or []))
    check("id" in text2, f"错误应指明缺 id，实际 {out2}")
    check(_count(db, "comment_threads") == 0,
          f"元素无 id 不应写 comment_threads，实际 {_count(db, 'comment_threads')} 行")


def probe_engagement_3(tmp):
    """acc-cvl-engagement-3：未注册平台 → ok=false / error=unknown_platform + available 含两平台，不写库。"""
    db = _fresh(tmp)
    item = tools.content_item_create(title="probe-unknown-platform")
    out = tools.engagement_collect(
        item["id"], "kuaishou", {"comments": [{"id": "c1", "content": "x"}]})
    check(out.get("ok") is False, f"未知平台应 ok=false，实际 {out}")
    check(out.get("error") == "unknown_platform",
          f"error 应为 unknown_platform，实际 {out.get('error')!r}")
    avail = out.get("available") or []
    check("xiaohongshu" in avail and "douyin" in avail,
          f"available 应含 xiaohongshu 与 douyin，实际 {avail}")
    check(_count(db, "comment_threads") == 0,
          f"未知平台不应写 comment_threads，实际 {_count(db, 'comment_threads')} 行")


# ─── us-cvl-metrics-snapshot ─────────────────────────────────────────────────


def probe_metrics_1(tmp):
    """acc-cvl-metrics-1：已发布 content_item + 小红书 payload → 快照落库，payload.metrics 五键 int，可查回。"""
    db = _fresh(tmp)
    item = tools.content_item_create(title="probe-metrics")
    for target in ("scripted", "produced"):
        tools.content_item_update(item["id"], status=target)
    rv = tools.review_submit(item["id"], True, checks=dict(ALL_TRUE), reviewer="probe")
    check(rv.get("ok") is True, f"review_submit 失败: {rv}")
    for target in ("confirmed", "publishing", "published"):
        tools.content_item_update(item["id"], status=target)
    check(tools.content_item_get(item["id"])["status"] == "published",
          "前置：item 应已推进到 published")

    raw = _fixture("metrics_xiaohongshu.json")
    out = tools.metrics_collect(item["id"], "xiaohongshu", raw, source="probe")
    check(out.get("ok") is True and out.get("status") == "ok",
          f"metrics_collect 应 ok=true/status=ok，实际 {out}")

    rows = _rows(db, "SELECT * FROM metrics_snapshots WHERE content_item_id = ?", (item["id"],))
    check(len(rows) == 1, f"metrics_snapshots 应有 1 行，实际 {len(rows)}")
    row = rows[0]
    check(row["platform"] == "xiaohongshu", f"platform 应为 xiaohongshu: {row['platform']}")
    check(bool(row["fetched_at"]) and bool(row["payload"]), f"行缺 fetched_at/payload: {row}")

    payload = json.loads(row["payload"])
    check(payload.get("status") == "ok", f"payload.status 应为 ok: {payload}")
    m = payload.get("metrics") or {}
    for k in ("views", "likes", "comments", "collects", "shares"):
        check(isinstance(m.get(k), int) and not isinstance(m.get(k), bool),
              f"payload.metrics.{k} 应为 int，实际 {m.get(k)!r}")
    data = raw["data"]
    check(m["views"] == data["view_count"] and m["likes"] == data["liked_count"]
          and m["comments"] == data["comment_count"]
          and m["collects"] == data["collected_count"]
          and m["shares"] == data["share_count"],
          f"metrics 五键应等于 payload 数字: {m} vs {data}")

    q = tools.metrics_query(content_item_id=item["id"])
    snap_ids = [s.get("id") for s in q.get("snapshots", [])]
    check(row["id"] in snap_ids,
          f"metrics_query(content_item_id) 应含该快照 id={row['id']}，实际 {snap_ids}")


def probe_metrics_2(tmp):
    """acc-cvl-metrics-2：失败 payload（status=error / 数字缺失）→ error 行 + metrics=null，不写假 0。"""
    db = _fresh(tmp)
    item = tools.content_item_create(title="probe-metrics-error")

    out = tools.metrics_collect(item["id"], "douyin",
                                {"status": "error", "error": "login expired"})
    check(out.get("ok") is False and out.get("status") == "error",
          f"失败 payload 应 ok=false/status=error，实际 {out}")
    rows = _rows(db, "SELECT * FROM metrics_snapshots WHERE content_item_id = ?", (item["id"],))
    check(len(rows) == 1, f"应写 1 行 error 快照，实际 {len(rows)} 行")
    payload = json.loads(rows[0]["payload"])
    check(payload.get("status") == "error", f"payload.status 应为 error: {payload}")
    check(payload.get("metrics") is None, f"payload.metrics 应为 null，实际 {payload.get('metrics')!r}")
    check("login expired" in str(payload.get("error")),
          f"payload.error 应含原因 login expired，实际 {payload.get('error')!r}")

    q = tools.metrics_query(content_item_id=item["id"], platform="douyin")
    snaps = q.get("snapshots", [])
    check(len(snaps) == 1, f"metrics_query 应返回 1 条，实际 {len(snaps)}")
    snap = snaps[0]
    check(snap.get("status") == "error", f"query 返回 status 应为 error: {snap}")
    check(snap.get("metrics") is None, f"query 返回 metrics 应为 None: {snap}")
    check("login expired" in str(snap.get("error")),
          f"query 返回 error 应含 login expired，实际 {snap.get('error')!r}")

    # 数字字段缺失同样算失败：写 error 行并指明缺的字段名，不写 0
    partial = {"views": 100, "likes": 5}   # 缺 comments / collects / shares
    out2 = tools.metrics_collect(item["id"], "xiaohongshu", partial)
    check(out2.get("ok") is False and out2.get("status") == "error",
          f"数字缺失应 ok=false/status=error，实际 {out2}")
    rows2 = _rows(db, "SELECT * FROM metrics_snapshots WHERE content_item_id = ?"
                      " AND platform = 'xiaohongshu'", (item["id"],))
    check(len(rows2) == 1, f"数字缺失应写 1 行 error 快照，实际 {len(rows2)} 行")
    p2 = json.loads(rows2[0]["payload"])
    check(p2.get("status") == "error" and p2.get("metrics") is None,
          f"数字缺失快照应 status=error / metrics=null: {p2}")
    check("comments" in str(p2.get("error")),
          f"error 应指明缺失字段 comments，实际 {p2.get('error')!r}")


def probe_metrics_3(tmp):
    """acc-cvl-metrics-3：同一 item/平台/UTC 日两次采集 → 只留一行，views 是第二次的值。"""
    db = _fresh(tmp)
    item = tools.content_item_create(title="probe-metrics-upsert")
    raw1 = {"views": 100, "likes": 10, "comments": 1, "collects": 2, "shares": 3}
    raw2 = {"views": 200, "likes": 20, "comments": 2, "collects": 4, "shares": 6}

    a = tools.metrics_collect(item["id"], "xiaohongshu", raw1,
                              fetched_at="2026-12-25T01:00:00+00:00")
    b = tools.metrics_collect(item["id"], "xiaohongshu", raw2,
                              fetched_at="2026-12-25T09:00:00+00:00")
    check(a.get("ok") is True and b.get("ok") is True,
          f"两次 metrics_collect 都应 ok: {a} / {b}")

    rows = _rows(db, "SELECT * FROM metrics_snapshots WHERE content_item_id = ?"
                     " AND platform = 'xiaohongshu' AND substr(fetched_at, 1, 10) = '2026-12-25'",
                 (item["id"],))
    check(len(rows) == 1, f"同一 UTC 日期应只 1 行，实际 {len(rows)} 行")

    q = tools.metrics_query(content_item_id=item["id"], platform="xiaohongshu")
    snaps = q.get("snapshots", [])
    check(len(snaps) == 1, f"metrics_query 应只 1 条，实际 {len(snaps)}")
    check(snaps[0].get("metrics", {}).get("views") == 200,
          f"views 应为第二次的值 200，实际 {snaps[0].get('metrics')}")
    check(snaps[0].get("fetched_at") == "2026-12-25T09:00:00+00:00",
          f"fetched_at 应为第二次的 09:00，实际 {snaps[0].get('fetched_at')!r}")


_PROBES = {
    "acc-cvl-ledger-1": probe_ledger_1,
    "acc-cvl-ledger-2": probe_ledger_2,
    "acc-cvl-ledger-3": probe_ledger_3,
    "acc-cvl-engagement-1": probe_engagement_1,
    "acc-cvl-engagement-2": probe_engagement_2,
    "acc-cvl-engagement-3": probe_engagement_3,
    "acc-cvl-metrics-1": probe_metrics_1,
    "acc-cvl-metrics-2": probe_metrics_2,
    "acc-cvl-metrics-3": probe_metrics_3,
}


def main(argv):
    if len(argv) != 2:
        print("用法: story_probe_content_loop.py <acc-cvl-* | all>", file=sys.stderr)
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