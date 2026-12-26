#!/usr/bin/env python3
"""故事探针：add-video-sync-cadence 的 3 条场景（同步运行记录 + if_due 去重 + CLI/控制台历史）。

  acc-cvl-sync-cadence-1   content_sync 每次运行写 sync_runs（trigger/过滤/计数/汇总）；
                           content_sync_history 列最近运行与失败摘要，非法 limit 报 invalid_limit；
                           关闭 VAAS_PLATFORM_FETCH 也写一条 ok=0 error=fetch_disabled 的运行
  acc-cvl-sync-cadence-2   if_due_hours：最近一次全量干净成功后窗口内不触网、不记新行（not_due）；
                           过滤运行不冒充全量成功；最近全量失败后允许重试；窗口过期后重新执行；
                           非法 if_due_hours（0/169/True）报 invalid_if_due_hours
  acc-cvl-sync-cadence-3   CLI（daily_sync.main / scripts/content_sync_daily.py）写 trigger=cli 行；
                           控制台 GET /api/content/sync/history 读面（limit 校验、POST 405）；
                           首页含「同步记录」卡片与 /api/content/sync/history

用法：
  mcp-server/.venv/bin/python mcp-server/scripts/story_probe_sync_cadence.py <scenario-id | all>
"""

import contextlib
import http.client
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

MCP_DIR = Path(__file__).resolve().parents[1]
if str(MCP_DIR) not in sys.path:
    sys.path.insert(0, str(MCP_DIR))

_BOOT = Path(tempfile.mkdtemp(prefix="probe-sync-cadence-boot-"))
os.environ["VAAS_DB_PATH"] = str(_BOOT / "vaas.db")
os.environ["VAAS_COOKIE_DIR"] = str(_BOOT / "cookies")

from mcp_server.content_loop import console_server, daily_sync, fetchers, platform_health  # noqa: E402
from mcp_server.db import database  # noqa: E402
from mcp_server.tools import content_loop as tools  # noqa: E402

SCENARIOS = (
    "acc-cvl-sync-cadence-1",
    "acc-cvl-sync-cadence-2",
    "acc-cvl-sync-cadence-3",
)
TOKEN = "probe-cadence-token"
XHS_METRICS = {"data": {"view_count": 1000, "liked_count": 100, "comment_count": 20,
                        "collected_count": 30, "share_count": 10}}


class ProbeFail(AssertionError):
    pass


def check(cond, msg):
    if not cond:
        raise ProbeFail(msg)


def _short(obj, n=500):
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


def _seed(db, item_id, slug, status, distributions):
    conn = sqlite3.connect(str(db))
    try:
        conn.execute(
            "INSERT INTO content_items (id, slug, title, status, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?)",
            (item_id, slug, f"探针-{slug}", status,
             "2026-12-29T01:00:00+00:00", "2026-12-29T05:00:00+00:00"),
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


def _cookie(cookies):
    d = cookies / "xiaohongshu_uploader"
    d.mkdir(parents=True, exist_ok=True)
    (d / "account.json").write_text(json.dumps({
        "cookies": [{"name": "web_session", "value": "probe-v1",
                     "domain": ".xiaohongshu.com", "path": "/",
                     "expires": 4102444800}],
    }), encoding="utf-8")


def _runs(db):
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM sync_runs ORDER BY id")]
    finally:
        conn.close()


def _fake_comments(url, **kw):
    return {"data": {"comments": [
        {"id": "c-" + url.rsplit("/", 1)[-1], "content": "好看",
         "user_info": {"nickname": "甲"}}
    ]}}


def probe_1(tmp):
    """acc-cvl-sync-cadence-1：运行记录与历史读面。"""
    env = _fresh(tmp)
    _seed(env["db"], "pub-1", "pub-1", "published",
          [("xiaohongshu", "https://x/1")])
    _cookie(env["cookies"])
    calls = []

    def fake(url, **kw):
        calls.append(kw["kind"])
        return _fake_comments(url, **kw) if kw["kind"] == "comments" else XHS_METRICS

    fetchers.set_transport(fake)
    out = tools.content_sync(limit=3)
    check(out["ok"] is True and out["run_id"], f"同步应成功并带 run_id：{_short(out)}")
    rows = _runs(env["db"])
    check(len(rows) == 1, f"应写 1 条 sync_runs：{_short(rows)}")
    row = rows[0]
    check(row["id"] == out["run_id"] and row["trigger"] == "tool"
          and row["ok"] == 1 and row["error"] is None,
          f"运行行主字段不对：{_short(row)}")
    check(row["targets"] == 1 and row["succeeded"] == 1
          and row["failed"] == 0 and row["skipped"] == 0,
          f"运行行计数不对：{_short(row)}")
    check(row["filter_item"] is None and row["filter_platform"] is None
          and row["limit_n"] == 3 and row["comments"] == 1 and row["metrics"] == 1,
          f"运行行过滤/开关不对：{_short(row)}")
    check(json.loads(row["totals"])["comments"]["inserted"] == 1,
          f"运行行 totals 不对：{row['totals']}")

    hist = tools.content_sync_history(limit=5)
    check(hist["ok"] is True and hist["total"] == 1 and hist["count"] == 1,
          f"history 汇总不对：{_short(hist)}")
    latest = hist["latest"]
    check(latest["id"] == out["run_id"] and latest["trigger"] == "tool"
          and latest["filter"] == {"content_item_id": None, "platform": None}
          and latest["failures"] == [] and latest["targets"] == 1,
          f"history.latest 不对：{_short(latest)}")
    for bad in (0, 101, True, "5"):
        err = tools.content_sync_history(limit=bad)
        check(err["ok"] is False and err["error"] == "invalid_limit",
              f"非法 history limit={bad!r} 应报 invalid_limit：{_short(err)}")

    os.environ.pop("VAAS_PLATFORM_FETCH", None)
    disabled = tools.content_sync()
    os.environ["VAAS_PLATFORM_FETCH"] = "1"
    check(disabled["ok"] is False and disabled["error"] == "fetch_disabled"
          and disabled.get("run_id"),
          f"关闭抓取开关应 fetch_disabled 且带 run_id：{_short(disabled)}")
    rows = _runs(env["db"])
    check(len(rows) == 2 and rows[1]["ok"] == 0
          and rows[1]["error"] == "fetch_disabled" and rows[1]["targets"] == 0,
          f"disabled 也应写运行行：{_short(rows[-1])}")
    hist2 = tools.content_sync_history(limit=5)
    check(hist2["total"] == 2
          and [r["id"] for r in hist2["runs"]] == [rows[1]["id"], rows[0]["id"]]
          and hist2["latest"]["error"] == "fetch_disabled"
          and hist2["latest"]["failures"] == [],
          f"history 应按时间倒序且反映 disabled：{_short(hist2)}")
    check(calls == ["comments", "metrics"], f"disabled 不应触网：{calls}")

    # 失败摘要：metrics 抛错时 failures 给出 slug/平台/错误列表
    env2 = _fresh(Path(tmp) / "partial")
    _seed(env2["db"], "pub-1", "pub-1", "published",
          [("xiaohongshu", "https://x/1")])
    _cookie(env2["cookies"])

    def partial(url, **kw):
        if kw["kind"] == "comments":
            return _fake_comments(url, **kw)
        raise RuntimeError("metrics boom")

    fetchers.set_transport(partial)
    partial_out = tools.content_sync()
    check(partial_out["ok"] is True and partial_out["failed"] == 1,
          f"部分失败批次应完成：{_short(partial_out)}")
    p_latest = tools.content_sync_history()["latest"]
    check(p_latest["failed"] == 1 and len(p_latest["failures"]) == 1,
          f"失败摘要条数不对：{_short(p_latest)}")
    fail = p_latest["failures"][0]
    check(fail["slug"] == "pub-1" and fail["platform"] == "xiaohongshu"
          and fail["skipped"] is False
          and any(e.startswith("metrics:") for e in fail["errors"]),
          f"失败摘要内容不对：{_short(fail)}")


def probe_2(tmp):
    """acc-cvl-sync-cadence-2：if_due_hours 去重与全量成功判定。"""
    env = _fresh(tmp)
    _seed(env["db"], "pub-1", "pub-1", "published",
          [("xiaohongshu", "https://x/1")])
    _cookie(env["cookies"])
    calls = []
    fail_metrics = {"on": False}

    def fake(url, **kw):
        calls.append(kw["kind"])
        if kw["kind"] == "comments":
            return _fake_comments(url, **kw)
        if fail_metrics["on"]:
            raise RuntimeError("boom")
        return XHS_METRICS

    fetchers.set_transport(fake)
    for bad in (0, 169, True, "6"):
        err = tools.content_sync(if_due_hours=bad)
        check(err["ok"] is False and err["error"] == "invalid_if_due_hours",
              f"非法 if_due_hours={bad!r} 应报 invalid_if_due_hours：{_short(err)}")
    check(calls == [] and _runs(env["db"]) == [],
          f"非法参数不应触网/记行：{calls} {_runs(env['db'])}")

    first = tools.content_sync()
    check(first["ok"] is True and len(calls) == 2,
          f"首次全量应成功：{_short(first)}")
    check(len(_runs(env["db"])) == 1, "首次全量应写 1 行")
    skipped = tools.content_sync(if_due_hours=6)
    check(skipped.get("ok") is True and skipped.get("not_due") is True
          and skipped.get("reason") == "already_synced"
          and skipped.get("last_run_id") == first["run_id"]
          and skipped.get("if_due_hours") == 6,
          f"窗口内应 not_due：{_short(skipped)}")
    check(len(calls) == 2 and len(_runs(env["db"])) == 1,
          "not_due 不应触网也不应记新行")

    filtered = tools.content_sync(platform="xiaohongshu", comments=False)
    check(filtered["ok"] is True and filtered["succeeded"] == 1,
          f"过滤同步应成功：{_short(filtered)}")
    check(len(calls) == 3 and len(_runs(env["db"])) == 2,
          f"过滤同步应只抓指标并记 1 行：{calls}")
    still = tools.content_sync(if_due_hours=6)
    check(still.get("not_due") is True and still.get("last_run_id") == first["run_id"],
          f"过滤成功不应顶替全量成功：{_short(still)}")
    check(len(calls) == 3 and len(_runs(env["db"])) == 2, "过滤后 if_due 仍应跳过")

    fail_metrics["on"] = True
    failed = tools.content_sync()
    check(failed["ok"] is True and failed["failed"] == 1,
          f"失败批次应完成：{_short(failed)}")
    check(len(_runs(env["db"])) == 3, "失败全量也应记 1 行")
    fail_metrics["on"] = False
    retried = tools.content_sync(if_due_hours=6)
    check(retried.get("ok") is True and retried.get("not_due") is not True
          and retried.get("succeeded") == 1,
          f"最近全量失败后应允许重试：{_short(retried)}")
    check(len(calls) == 7 and len(_runs(env["db"])) == 4,
          f"重试应触网并记新行：{calls}")

    conn = sqlite3.connect(str(env["db"]))
    try:
        conn.execute("UPDATE sync_runs SET finished_at = ? WHERE id = ?",
                     ("2026-12-20T00:00:00+00:00", retried["run_id"]))
        conn.commit()
    finally:
        conn.close()
    calls.clear()
    expired = tools.content_sync(if_due_hours=6)
    check(expired.get("ok") is True and expired.get("not_due") is not True
          and len(calls) == 2 and len(_runs(env["db"])) == 5,
          f"窗口过期应重新执行：{_short(expired)} {calls}")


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
    """acc-cvl-sync-cadence-3：CLI 日节奏 + 控制台同步记录。"""
    env = _fresh(tmp)
    _seed(env["db"], "pub-1", "pub-1", "published",
          [("xiaohongshu", "https://x/1")])
    _cookie(env["cookies"])
    calls = []

    def fake(url, **kw):
        calls.append(kw["kind"])
        return _fake_comments(url, **kw) if kw["kind"] == "comments" else XHS_METRICS

    fetchers.set_transport(fake)

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = daily_sync.main(["--db", str(env["db"]), "--if-due-hours", "6"])
    out = json.loads(buf.getvalue().strip())
    check(rc == 0 and out["ok"] is True and out["targets"] == 1 and out["succeeded"] == 1,
          f"CLI 首次全量应成功 rc=0：rc={rc} {_short(out)}")
    cli_row = _runs(env["db"])[-1]
    check(cli_row["trigger"] == "cli" and cli_row["ok"] == 1 and cli_row["limit_n"] == 20,
          f"CLI 运行行 trigger 不对：{_short(cli_row)}")

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = daily_sync.main(["--db", str(env["db"]), "--if-due-hours", "6"])
    out = json.loads(buf.getvalue().strip())
    check(rc == 0 and out.get("not_due") is True
          and out.get("last_run_id") == cli_row["id"],
          f"CLI 二次触发应 not_due rc=0：rc={rc} {_short(out)}")
    check(len(calls) == 2 and len(_runs(env["db"])) == 1,
          "CLI not_due 不应触网/记行")

    with _Server(env) as cli:
        status, hist = cli.request("GET", "/api/content/sync/history")
        check(status == 200 and hist["total"] == 1
              and hist["latest"]["id"] == cli_row["id"]
              and hist["latest"]["trigger"] == "cli",
              f"history 应看到 CLI 运行：{status} {_short(hist)}")

        status, data = cli.request("POST", "/api/content/sync", {})
        check(status == 200 and data["ok"] is True and data["succeeded"] == 1,
              f"控制台同步应成功：{status} {_short(data)}")
        status, hist = cli.request("GET", "/api/content/sync/history?limit=5")
        check(status == 200 and hist["total"] == 2 and hist["count"] == 2
              and [r["trigger"] for r in hist["runs"]] == ["console", "cli"]
              and hist["runs"][0]["id"] == data["run_id"],
              f"history 应 console 在前：{status} {_short(hist)}")
        status, data = cli.request("GET", "/api/content/sync/history?limit=1")
        check(status == 200 and data["total"] == 2 and data["count"] == 1,
              f"history limit=1 应只返回 1 条：{status} {_short(data)}")
        for bad in ("0", "101", "abc", "5.5"):
            status, data = cli.request("GET", f"/api/content/sync/history?limit={bad}")
            check(status == 400 and data == {"error": "invalid_limit"},
                  f"非法 history limit={bad} 应 400 invalid_limit：{status} {_short(data)}")
        status, data = cli.request("POST", "/api/content/sync/history", {})
        check(status == 405 and data == {"error": "method_not_allowed"},
              f"POST history 应 405：{status} {_short(data)}")

        status, html = cli.request("GET", "/", token=None)
        check(status == 200, f"首页应 200：{status}")
        for needle in ("同步记录", "/api/content/sync/history",
                       "控制台按钮", "日节奏脚本", "舰队日节奏"):
            check(needle in html, f"页面缺同步记录元素：{needle}")

    # 真子进程跑脚本：关掉抓取开关时应写 cli 的 fetch_disabled 行并退出码 1
    script = MCP_DIR / "scripts" / "content_sync_daily.py"
    env_sub = dict(os.environ)
    env_sub["VAAS_PLATFORM_FETCH"] = "0"
    env_sub["VAAS_DB_PATH"] = str(env["db"])
    proc = subprocess.run(
        [sys.executable, str(script), "--db", str(env["db"])],
        capture_output=True, text=True, timeout=60, env=env_sub,
    )
    check(proc.returncode == 1, f"disabled CLI 子进程应退出码 1：rc={proc.returncode} {proc.stderr[:300]}")
    out = json.loads(proc.stdout.strip())
    check(out["ok"] is False and out["error"] == "fetch_disabled" and out.get("run_id"),
          f"disabled CLI 输出不对：{_short(out)}")
    disabled_row = _runs(env["db"])[-1]
    check(disabled_row["id"] == out["run_id"] and disabled_row["trigger"] == "cli"
          and disabled_row["ok"] == 0 and disabled_row["error"] == "fetch_disabled",
          f"disabled CLI 运行行不对：{_short(disabled_row)}")


_PROBES = {
    "acc-cvl-sync-cadence-1": probe_1,
    "acc-cvl-sync-cadence-2": probe_2,
    "acc-cvl-sync-cadence-3": probe_3,
}


def main(argv):
    if len(argv) != 2:
        print("用法: story_probe_sync_cadence.py <acc-cvl-sync-cadence-* | all>", file=sys.stderr)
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
