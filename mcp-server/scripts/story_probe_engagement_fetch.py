#!/usr/bin/env python3
"""故事探针：add-video-engagement-fetch 的 3 条场景（M4）。

  acc-cvl-engagement-4   fetch 默认关闭 → fetch_disabled；开开关但无登录态 → login_required
  acc-cvl-engagement-5   开开关 + fixture cookie + 假 transport → engagement_fetch 落库 3 行且幂等
  acc-cvl-metrics-4      metrics_fetch 落 1 条 ok 快照；开关关掉后 fetch_disabled 且快照不变

用法：
  mcp-server/.venv/bin/python mcp-server/scripts/story_probe_engagement_fetch.py <scenario-id | all>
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

_BOOT = Path(tempfile.mkdtemp(prefix="probe-engagement-fetch-boot-"))
os.environ["VAAS_DB_PATH"] = str(_BOOT / "vaas.db")
os.environ["VAAS_COOKIE_DIR"] = str(_BOOT / "cookies")

from mcp_server.content_loop import fetchers  # noqa: E402
from mcp_server.db import database  # noqa: E402
from mcp_server.tools import content_loop as tools  # noqa: E402

SCENARIOS = ("acc-cvl-engagement-4", "acc-cvl-engagement-5", "acc-cvl-metrics-4")

XHS_URL = "https://www.xiaohongshu.com/explore/probe-001"

ALL_TRUE = {"copyright": True, "captions": True, "claims": True, "platform_policy": True}


COMMENTS_RAW = {
    "data": {
        "comments": [
            {"id": "c1", "content": "好看", "create_time": 1735000000,
             "user_info": {"nickname": "甲"},
             "sub_comments": [{"id": "c1r1", "content": "同感", "create_time": 1735000100,
                               "user_info": {"nickname": "乙"}}]},
            {"id": "c2", "content": "怎么买", "create_time": 1735000200,
             "user_info": {"nickname": "丙"}},
        ]
    }
}
METRICS_RAW = {"data": {"view_count": 1000, "liked_count": 100, "comment_count": 20,
                        "collected_count": 30, "share_count": 10}}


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
    cookies = tmp / "cookies"
    (cookies / "xiaohongshu_uploader").mkdir(parents=True, exist_ok=True)
    os.environ["VAAS_DB_PATH"] = str(db)
    os.environ["VAAS_COOKIE_DIR"] = str(cookies)
    os.environ.pop("VAAS_PLATFORM_FETCH", None)
    database.DB_PATH = db
    database.VAAS_ROOT = tmp
    database.init_schema(db)
    fetchers.set_transport(None)
    return db, cookies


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


def _make_published_item(db, slug="probe-fetch"):
    created = tools.content_item_create(title="探针内容", slug=slug)
    item_id = created["id"]
    for target in ("scripted", "produced"):
        tools.content_item_update(item_id, status=target)
    # M7 审片闸：进入 reviewed 必须先过 review_submit(passed=True)
    rv = tools.review_submit(item_id, True, checks=dict(ALL_TRUE), reviewer="probe")
    check(rv.get("ok") is True, f"review_submit 失败: {rv}")
    for target in ("confirmed", "publishing", "published"):
        tools.content_item_update(item_id, status=target)
    conn = sqlite3.connect(str(db))
    try:
        conn.execute(
            "INSERT INTO assets (id, slug, type, stage) VALUES (?,?,?,?)",
            (f"asset-{slug}", slug, "video", "published"),
        )
        conn.execute(
            "INSERT INTO distribution (asset_id, platform, url, status) VALUES (?,?,?,?)",
            (f"asset-{slug}", "xiaohongshu", XHS_URL, "uploaded"),
        )
        conn.commit()
    finally:
        conn.close()
    return item_id


def _write_cookie(cookies_dir):
    p = Path(cookies_dir) / "xiaohongshu_uploader" / "account.json"
    p.write_text(json.dumps({"cookies": [{"name": "web_session", "value": "probe",
                                          "domain": ".xiaohongshu.com"}]}), encoding="utf-8")
    return p


def probe_engagement_4(tmp):
    """acc-cvl-engagement-4：默认关 → fetch_disabled；开开关无 cookie → login_required，均不落库。"""
    db, cookies = _fresh(tmp)
    item_id = _make_published_item(db)

    out = tools.engagement_fetch(item_id, "xiaohongshu")
    check(out.get("ok") is False and out.get("error") == "fetch_disabled",
          f"未设开关应 fetch_disabled，实际 {_short(out)}")
    check(_count(db, "comment_threads") == 0,
          f"fetch_disabled 不应写 comment_threads，实际 {_count(db, 'comment_threads')} 行")

    os.environ["VAAS_PLATFORM_FETCH"] = "1"
    out2 = tools.engagement_fetch(item_id, "xiaohongshu")
    check(out2.get("ok") is False and out2.get("error") == "login_required",
          f"空 cookie 目录应 login_required，实际 {_short(out2)}")
    check(bool(out2.get("account_file")), f"login_required 应带 account_file：{_short(out2)}")
    check(_count(db, "comment_threads") == 0,
          f"login_required 不应写 comment_threads，实际 {_count(db, 'comment_threads')} 行")


def probe_engagement_5(tmp):
    """acc-cvl-engagement-5：fixture cookie + 假 transport → engagement_fetch 落 3 行、二级挂父、幂等。"""
    db, cookies = _fresh(tmp)
    item_id = _make_published_item(db)
    _write_cookie(cookies)
    os.environ["VAAS_PLATFORM_FETCH"] = "1"
    calls = []

    def fake(url, **kw):
        calls.append({"url": url, **kw})
        return COMMENTS_RAW

    fetchers.set_transport(fake)
    try:
        out = tools.engagement_fetch(item_id, "xiaohongshu")
    finally:
        fetchers.set_transport(None)

    check(out.get("ok") is True, f"engagement_fetch 应 ok，实际 {_short(out)}")
    check(out.get("inserted") == 3, f"首采 inserted 应 3，实际 {_short(out)}")
    check(calls and calls[0]["url"] == XHS_URL,
          f"transport 应收到 distribution url={XHS_URL}，实际 {_short([c['url'] for c in calls])}")

    rows = _rows(db, "SELECT * FROM comment_threads ORDER BY rowid")
    check(len(rows) == 3, f"comment_threads 应有 3 行，实际 {len(rows)}")
    by_cid = {r["platform_comment_id"]: r for r in rows}
    check("c1r1" in by_cid and by_cid["c1r1"]["parent_id"] == "c1",
          f"二级回复 c1r1 的 parent_id 应为 c1，实际 {_short(by_cid.get('c1r1'))}")

    fetchers.set_transport(fake)
    try:
        again = tools.engagement_fetch(item_id, "xiaohongshu")
    finally:
        fetchers.set_transport(None)
    check(again.get("ok") is True and again.get("inserted") == 0 and again.get("updated") == 3,
          f"重复抓取 inserted 应 0 / updated 3，实际 {_short(again)}")
    check(_count(db, "comment_threads") == 3,
          f"重复抓取后总行数应仍为 3，实际 {_count(db, 'comment_threads')} 行")


def probe_metrics_4(tmp):
    """acc-cvl-metrics-4：metrics_fetch 落 1 条 ok 快照；关开关后 fetch_disabled 且快照不变。"""
    db, cookies = _fresh(tmp)
    item_id = _make_published_item(db, slug="probe-fetch-metrics")
    _write_cookie(cookies)
    os.environ["VAAS_PLATFORM_FETCH"] = "1"

    def fake2(url, **kw):
        return METRICS_RAW

    fetchers.set_transport(fake2)
    try:
        out = tools.metrics_fetch(item_id, "xiaohongshu")
    finally:
        fetchers.set_transport(None)
    check(out.get("ok") is True, f"metrics_fetch 应 ok，实际 {_short(out)}")

    q = tools.metrics_query(content_item_id=item_id)
    check(q.get("count") == 1, f"metrics_query 应共 1 条，实际 {q.get('count')}")
    snap = q["snapshots"][0]
    expected = {"views": 1000, "likes": 100, "comments": 20, "collects": 30, "shares": 10}
    check(snap.get("status") == "ok", f"快照 status 应 ok，实际 {_short(snap)}")
    check(snap.get("metrics") == expected,
          f"metrics 应等于 {expected}，实际 {_short(snap.get('metrics'))}")
    check(snap.get("source") == "fetch:xiaohongshu",
          f"source 应 fetch:xiaohongshu，实际 {snap.get('source')!r}")
    raw = _rows(db, "SELECT payload FROM metrics_snapshots WHERE id = ?", (snap["id"],))[0]
    payload = json.loads(raw["payload"])
    check(payload.get("status") == "ok", f"payload.status 应 ok，实际 {_short(payload)}")

    os.environ.pop("VAAS_PLATFORM_FETCH", None)
    out2 = tools.metrics_fetch(item_id, "xiaohongshu")
    check(out2.get("ok") is False and out2.get("error") == "fetch_disabled",
          f"关开关后应 fetch_disabled，实际 {_short(out2)}")
    check(tools.metrics_query(content_item_id=item_id).get("count") == 1,
          "关开关后快照数应仍为 1")


_PROBES = {
    "acc-cvl-engagement-4": probe_engagement_4,
    "acc-cvl-engagement-5": probe_engagement_5,
    "acc-cvl-metrics-4": probe_metrics_4,
}


def main(argv):
    if len(argv) != 2:
        print("用法: story_probe_engagement_fetch.py <acc-cvl-* | all>", file=sys.stderr)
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