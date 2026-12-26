#!/usr/bin/env python3
"""故事探针：add-video-content-sync 的 3 条场景（已发布内容批量采集 + 控制台「采集全部」）。

  acc-cvl-content-sync-1   批量同步：published/engaging/learned 三条分发被采集（idea 不采），评论 3 条 +
                           指标 3 快照落库；重复同步 inserted=0 updated=3；按 slug 过滤 + comments=False 仅指标；
                           platform=douyin 无目标；关闭 VAAS_PLATFORM_FETCH → fetch_disabled
  acc-cvl-content-sync-2   局部失败与平台短路：xhs 两个目标（url1 metrics 抛错 fetch_failed，url2 仍成功）；
                           douyin 两次分发缺登录态：首个 login_required、第二个 skipped 且不触达 transport；
                           平台熔断 paused 时首目标 platform_paused、同平台第二个 skipped 且零 transport 调用
  acc-cvl-content-sync-3   控制台动作：/api/content/sync 缺令牌 403、坏参数 400、未知 item/平台 404；
                           platform=xiaohongshu&limit=4 → 200 汇总与落库；首页注入令牌且含「采集全部」；
                           关闭抓取开关 → 200 {"ok":false,"error":"fetch_disabled"}

用法：
  mcp-server/.venv/bin/python mcp-server/scripts/story_probe_content_sync.py <scenario-id | all>
"""

import http.client
import json
import os
import sqlite3
import sys
import tempfile
import threading
from pathlib import Path

MCP_DIR = Path(__file__).resolve().parents[1]
if str(MCP_DIR) not in sys.path:
    sys.path.insert(0, str(MCP_DIR))

_BOOT = Path(tempfile.mkdtemp(prefix="probe-content-sync-boot-"))
os.environ["VAAS_DB_PATH"] = str(_BOOT / "vaas.db")
os.environ["VAAS_COOKIE_DIR"] = str(_BOOT / "cookies")

from mcp_server.content_loop import console_server, fetchers, platform_health  # noqa: E402
from mcp_server.db import database  # noqa: E402
from mcp_server.tools import content_loop as tools  # noqa: E402

SCENARIOS = (
    "acc-cvl-content-sync-1",
    "acc-cvl-content-sync-2",
    "acc-cvl-content-sync-3",
)
TOKEN = "probe-sync-token"
XHS_METRICS = {"data": {"view_count": 1000, "liked_count": 100, "comment_count": 20,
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
    tmp.mkdir(parents=True, exist_ok=True)
    db = tmp / "vaas.db"
    cookies = tmp / "cookies"
    os.environ["VAAS_DB_PATH"] = str(db)
    os.environ["VAAS_COOKIE_DIR"] = str(cookies)
    os.environ["VAAS_PLATFORM_FETCH"] = "1"
    database.DB_PATH = db
    database.VAAS_ROOT = tmp
    database.init_schema(db)
    fetchers.set_transport(None)
    platform_health.set_probe_driver(None)
    return {"tmp": tmp, "db": db, "cookies": cookies}


def _seed(db, item_id, slug, status, distributions, updated_at="2026-12-29T05:00:00+00:00"):
    conn = sqlite3.connect(str(db))
    try:
        conn.execute(
            "INSERT INTO content_items (id, slug, title, status, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?)",
            (item_id, slug, f"探针-{slug}", status, "2026-12-29T01:00:00+00:00", updated_at),
        )
        conn.execute(
            "INSERT INTO assets (id, slug, type, stage) VALUES (?,?,?,?)",
            (f"asset-{slug}", slug, "video", "rendered"),
        )
        for i, (platform, url) in enumerate(distributions):
            conn.execute(
                "INSERT INTO distribution (asset_id, platform, recipient, url, status)"
                " VALUES (?,?,?,?,?)",
                (f"asset-{slug}", platform, f"r{i}", url, "uploaded"),
            )
        conn.commit()
    finally:
        conn.close()


def _cookie(cookies, platform, account_file):
    d = cookies / account_file
    d.mkdir(parents=True, exist_ok=True)
    (d / "account.json").write_text(json.dumps({
        "cookies": [{"name": "web_session", "value": "probe-v1",
                     "domain": ".xiaohongshu.com", "path": "/",
                     "expires": 4102444800}],
    }), encoding="utf-8")


def _count(db, table):
    conn = sqlite3.connect(str(db))
    try:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    finally:
        conn.close()


def probe_1(tmp):
    """acc-cvl-content-sync-1：批量同步已发布内容、幂等与过滤。"""
    env = _fresh(tmp)
    _seed(env["db"], "idea-1", "idea-one", "idea",
          [("xiaohongshu", "https://x/idea")], "2026-12-29T06:00:00+00:00")
    _seed(env["db"], "pub-1", "pub-one", "published",
          [("xiaohongshu", "https://x/1")], "2026-12-29T05:00:00+00:00")
    _seed(env["db"], "eng-1", "eng-one", "engaging",
          [("xiaohongshu", "https://x/2")], "2026-12-29T04:00:00+00:00")
    _seed(env["db"], "learn-1", "learn-one", "learned",
          [("xiaohongshu", "https://x/3")], "2026-12-29T03:00:00+00:00")
    _cookie(env["cookies"], "xiaohongshu", "xiaohongshu_uploader")

    calls = []

    def fake(url, **kw):
        calls.append({"url": url, **kw})
        if kw["kind"] == "comments":
            return {"data": {"comments": [
                {"id": "c-" + url.rsplit("/", 1)[-1], "content": "好看",
                 "user_info": {"nickname": "甲"}}
            ]}}
        return XHS_METRICS

    fetchers.set_transport(fake)
    out = tools.content_sync(limit=9)
    check(out["ok"] is True and out["targets"] == 3 and out["succeeded"] == 3
          and out["failed"] == 0 and out["skipped"] == 0,
          f"批量同步应 3/3 成功：{_short(out)}")
    check(out["filter"] == {"content_item_id": None, "platform": None},
          f"filter 口径不对：{out['filter']}")
    check([r["url"] for r in out["results"]] == ["https://x/1", "https://x/2", "https://x/3"],
          f"目标顺序不对：{[r['url'] for r in out['results']]}")
    check(out["totals"]["comments"] == {"ok": 3, "failed": 0, "seen": 3,
                                       "inserted": 3, "updated": 0},
          f"评论汇总不对：{out['totals']['comments']}")
    check(out["totals"]["metrics"] == {"ok": 3, "failed": 0},
          f"指标汇总不对：{out['totals']['metrics']}")
    check(_count(env["db"], "comment_threads") == 3, "应落 3 条评论")
    check(_count(env["db"], "metrics_snapshots") == 3, "应落 3 条指标快照")
    comment_calls = [c for c in calls if c["kind"] == "comments"]
    check([c["url"] for c in comment_calls] == ["https://x/1", "https://x/2", "https://x/3"],
          f"评论抓取目标不对：{comment_calls}")
    check(all(c["limit"] == 9 for c in comment_calls), f"limit 未透传：{comment_calls}")

    again = tools.content_sync()
    check(again["ok"] is True and again["succeeded"] == 3, f"重复同步应成功：{_short(again)}")
    check(again["totals"]["comments"]["inserted"] == 0
          and again["totals"]["comments"]["updated"] == 3,
          f"重复同步应幂等：{again['totals']['comments']}")
    check(_count(env["db"], "comment_threads") == 3, "重复同步不应新增评论")
    check(_count(env["db"], "metrics_snapshots") == 3, "重复同步不应新增指标快照")

    by_slug = tools.content_sync(content_item_id="pub-one", comments=False)
    check(by_slug["ok"] is True and by_slug["targets"] == 1
          and by_slug["filter"]["content_item_id"] == "pub-1"
          and "comments" not in by_slug["results"][0]
          and by_slug["results"][0]["metrics"]["ok"] is True,
          f"按 slug 过滤 + 仅指标失败：{_short(by_slug)}")

    none = tools.content_sync(platform="douyin")
    check(none["ok"] is True and none["targets"] == 0 and none["results"] == [],
          f"platform=douyin 应无目标：{_short(none)}")

    os.environ.pop("VAAS_PLATFORM_FETCH", None)
    disabled = tools.content_sync()
    os.environ["VAAS_PLATFORM_FETCH"] = "1"
    check(disabled["ok"] is False and disabled["error"] == "fetch_disabled",
          f"关闭开关应 fetch_disabled：{_short(disabled)}")


def probe_2(tmp):
    """acc-cvl-content-sync-2：单条失败不中断、login_required 与 platform_paused 短路。"""
    env = _fresh(tmp)
    _seed(env["db"], "pub-x", "pub-x", "published",
          [("xiaohongshu", "https://x/1"), ("xiaohongshu", "https://x/2")],
          "2026-12-29T05:00:00+00:00")
    _seed(env["db"], "pub-d1", "pub-d1", "published",
          [("douyin", "https://d/1")], "2026-12-29T04:00:00+00:00")
    _seed(env["db"], "pub-d2", "pub-d2", "engaging",
          [("douyin", "https://d/2")], "2026-12-29T03:00:00+00:00")
    _cookie(env["cookies"], "xiaohongshu", "xiaohongshu_uploader")
    calls = []

    def fake(url, **kw):
        calls.append((url, kw["kind"]))
        if kw["kind"] == "metrics" and url == "https://x/1":
            raise RuntimeError("boom-metrics")
        if kw["kind"] == "comments":
            return {"data": {"comments": [
                {"id": "c1", "content": "好看", "user_info": {"nickname": "甲"}},
                {"id": "c2", "content": "怎么买", "user_info": {"nickname": "乙"}},
            ]}}
        return XHS_METRICS

    fetchers.set_transport(fake)
    out = tools.content_sync()
    check(out["ok"] is True, f"同步批次应完成：{_short(out)}")
    check(out["targets"] == 4 and out["succeeded"] == 1 and out["failed"] == 2
          and out["skipped"] == 1,
          f"汇总应 1 成功 2 失败 1 跳过：{_short(out)}")
    check(out["skipped_platforms"] == {"douyin": "login_required"},
          f"平台短路状态不对：{out['skipped_platforms']}")
    by_url = {r["url"]: r for r in out["results"]}
    check(by_url["https://x/1"]["comments"]["ok"] is True
          and by_url["https://x/1"]["comments"]["inserted"] == 2
          and by_url["https://x/1"]["metrics"]["ok"] is False
          and by_url["https://x/1"]["metrics"]["error"] == "fetch_failed"
          and "boom-metrics" in by_url["https://x/1"]["metrics"]["message"],
          f"x/1 评论成功指标失败：{_short(by_url['https://x/1'])}")
    check(by_url["https://x/2"]["ok"] is True, f"x/2 应成功：{_short(by_url['https://x/2'])}")
    check(by_url["https://d/1"]["comments"]["error"] == "login_required"
          and by_url["https://d/1"]["metrics"]["skipped"] is True,
          f"d/1 应 login_required 且指标跳过：{_short(by_url['https://d/1'])}")
    check(by_url["https://d/2"]["skipped"] is True
          and by_url["https://d/2"]["error"] == "login_required",
          f"d/2 应整条跳过：{_short(by_url['https://d/2'])}")
    check(calls == [("https://x/1", "comments"), ("https://x/1", "metrics"),
                    ("https://x/2", "comments"), ("https://x/2", "metrics")],
          f"抖音不应触达 transport：{calls}")
    check(out["totals"]["comments"] == {"ok": 2, "failed": 2, "seen": 4,
                                       "inserted": 2, "updated": 2},
          f"评论汇总不对：{out['totals']['comments']}")
    check(out["totals"]["metrics"] == {"ok": 1, "failed": 3},
          f"指标汇总不对：{out['totals']['metrics']}")
    check(_count(env["db"], "metrics_snapshots") == 1, "仅 x/2 应落指标快照")

    env2 = _fresh(Path(tmp) / "paused")
    _seed(env2["db"], "pub-p", "pub-p", "published",
          [("xiaohongshu", "https://p/1"), ("xiaohongshu", "https://p/2")])
    _cookie(env2["cookies"], "xiaohongshu", "xiaohongshu_uploader")
    for _ in range(3):
        platform_health.record_failure("xiaohongshu", "api_changed", "boom")
    check(platform_health.get_state("xiaohongshu")["status"] == "paused", "前置应已 paused")
    paused_calls = []
    fetchers.set_transport(lambda url, **kw: paused_calls.append((url, kw["kind"])) or XHS_METRICS)
    paused = tools.content_sync()
    check(paused["ok"] is True and paused["targets"] == 2
          and paused["succeeded"] == 0 and paused["failed"] == 1 and paused["skipped"] == 1
          and paused["skipped_platforms"] == {"xiaohongshu": "platform_paused"},
          f"paused 汇总不对：{_short(paused)}")
    check(paused_calls == [], f"paused 不应触达 transport：{paused_calls}")


class _Server:
    def __init__(self, env, token=TOKEN):
        self.srv = console_server.create_console_server(
            db_path=env["db"], downloads_root=env["tmp"] / "downloads", port=0, token=token
        )
        self.port = self.srv.server_address[1]
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.srv.shutdown()
        self.srv.server_close()
        self.thread.join(timeout=5)
        return False

    def request(self, method, path, payload=None, token=TOKEN):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        headers = {}
        body = json.dumps(payload) if payload is not None else None
        if payload is not None:
            headers["Content-Type"] = "application/json"
        if token is not None:
            headers["X-VAAS-Console-Token"] = token
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8")
        status = resp.status
        conn.close()
        try:
            data = json.loads(raw) if raw else None
        except Exception:  # noqa: BLE001
            data = raw
        return status, data


def probe_3(tmp):
    """acc-cvl-content-sync-3：控制台 /api/content/sync 令牌门、过滤与页面入口。"""
    env = _fresh(tmp)
    _seed(env["db"], "pub-1", "pub-1", "published",
          [("xiaohongshu", "https://x/1")], "2026-12-29T05:00:00+00:00")
    _seed(env["db"], "idea-1", "idea-1", "idea",
          [("xiaohongshu", "https://x/idea")], "2026-12-29T06:00:00+00:00")
    _cookie(env["cookies"], "xiaohongshu", "xiaohongshu_uploader")
    calls = []

    def fake(url, **kw):
        calls.append({"url": url, **kw})
        if kw["kind"] == "comments":
            return {"data": {"comments": [
                {"id": "c1", "content": "新评论", "user_info": {"nickname": "甲"}}
            ]}}
        return XHS_METRICS

    fetchers.set_transport(fake)
    with _Server(env) as cli:
        status, data = cli.request("POST", "/api/content/sync", {}, token=None)
        check(status == 403 and data == {"error": "forbidden"},
              f"缺令牌应 403：{status} {_short(data)}")
        for payload in ({"limit": 0}, {"limit": 101}, {"comments": False, "metrics": False},
                        {"comments": "yes"}, {"item": 123}, {"platform": 123}):
            status, data = cli.request("POST", "/api/content/sync", payload)
            check(status == 400 and data == {"error": "invalid_body"},
                  f"坏参数应 400：{payload} → {status} {_short(data)}")
        status, data = cli.request("POST", "/api/content/sync", {"item": "nope"})
        check(status == 404 and data.get("error") == "not_found",
              f"未知 item 应 404：{status} {_short(data)}")
        status, data = cli.request("POST", "/api/content/sync", {"platform": "weibo"})
        check(status == 404 and data.get("error") == "unknown_platform",
              f"未知平台应 404：{status} {_short(data)}")

        status, data = cli.request("POST", "/api/content/sync",
                                   {"platform": "xiaohongshu", "limit": 4})
        check(status == 200 and data.get("ok") is True
              and data.get("targets") == 1 and data.get("succeeded") == 1
              and data["totals"]["comments"]["inserted"] == 1
              and data["totals"]["metrics"]["ok"] == 1,
              f"控制台同步应成功：{status} {_short(data)}")
        check([c["kind"] for c in calls] == ["comments", "metrics"]
              and all(c["url"] == "https://x/1" for c in calls)
              and calls[0]["limit"] == 4,
              f"控制台同步 transport 入参不对：{calls}")
        check(_count(env["db"], "comment_threads") == 1
              and _count(env["db"], "metrics_snapshots") == 1,
              "控制台同步应落评论与指标")

        status, html = cli.request("GET", "/", token=None)
        check(status == 200 and f'content="{TOKEN}"' in html
              and "__VAAS_CONSOLE_TOKEN__" not in html,
              "首页应注入会话令牌")
        for needle in ("采集全部", "/api/content/sync"):
            check(needle in html, f"页面缺入口：{needle}")

        os.environ.pop("VAAS_PLATFORM_FETCH", None)
        status, data = cli.request("POST", "/api/content/sync", {})
        os.environ["VAAS_PLATFORM_FETCH"] = "1"
        check(status == 200 and data.get("ok") is False
              and data.get("error") == "fetch_disabled",
              f"关闭抓取开关应 fetch_disabled：{status} {_short(data)}")


_PROBES = {
    "acc-cvl-content-sync-1": probe_1,
    "acc-cvl-content-sync-2": probe_2,
    "acc-cvl-content-sync-3": probe_3,
}


def main(argv):
    if len(argv) != 2:
        print("用法: story_probe_content_sync.py <acc-cvl-content-sync-* | all>", file=sys.stderr)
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
    sys.exit(main(sys.argv))