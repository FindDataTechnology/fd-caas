"""add-video-content-sync：批量同步已发布内容评论与指标（content_sync）测试。"""

import json
import sqlite3
from pathlib import Path

import pytest

from mcp_server.content_loop import fetchers, platform_health
from mcp_server.db import database
from mcp_server.tools import content_loop as tools

MCP_DIR = Path(__file__).parent.parent

XHS_COMMENTS = {
    "data": {
        "comments": [
            {"id": "c1", "content": "好看", "create_time": 1735000000,
             "user_info": {"nickname": "甲"}},
            {"id": "c2", "content": "怎么买", "create_time": 1735000200,
             "user_info": {"nickname": "乙"}},
        ]
    }
}
XHS_METRICS = {"data": {"view_count": 1000, "liked_count": 100, "comment_count": 20,
                        "collected_count": 30, "share_count": 10}}


def _rows(db, sql, args=()):
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def _seed_item(db, item_id, slug, status, distributions, updated_at="2026-12-29T05:00:00+00:00"):
    """插入 content_item + assets + distribution（distributions: [(platform, url), ...]）。"""
    conn = sqlite3.connect(str(db))
    try:
        conn.execute(
            "INSERT INTO content_items (id, slug, title, status, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?)",
            (item_id, slug, f"title-{slug}", status, "2026-12-29T01:00:00+00:00", updated_at),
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


def _write_cookie(cookie_dir, platform, account_file):
    d = cookie_dir / account_file
    d.mkdir(parents=True, exist_ok=True)
    (d / "account.json").write_text(
        json.dumps({"cookies": [{"name": "web_session", "value": "x",
                                 "domain": ".xiaohongshu.com"}]}),
        encoding="utf-8",
    )


@pytest.fixture()
def env(tmp_path, monkeypatch):
    db = tmp_path / "vaas.db"
    monkeypatch.setattr(database, "DB_PATH", db)
    monkeypatch.setattr(database, "VAAS_ROOT", tmp_path)
    database.init_schema(db)
    cookie_dir = tmp_path / "cookies"
    monkeypatch.setenv("VAAS_COOKIE_DIR", str(cookie_dir))
    monkeypatch.setenv("VAAS_PLATFORM_FETCH", "1")
    yield {"db": db, "cookie_dir": cookie_dir}
    fetchers.set_transport(None)


def test_sync_disabled_validation_and_filters(env, monkeypatch):
    _seed_item(env["db"], "pub-1", "pub-one", "published",
               [("xiaohongshu", "https://www.xiaohongshu.com/explore/p1")])
    fetchers.set_transport(lambda url, **kw: XHS_COMMENTS if kw["kind"] == "comments" else XHS_METRICS)

    monkeypatch.delenv("VAAS_PLATFORM_FETCH", raising=False)
    out = tools.content_sync()
    assert out["ok"] is False and out["error"] == "fetch_disabled"
    assert _rows(env["db"], "SELECT COUNT(*) c FROM comment_threads")[0]["c"] == 0

    monkeypatch.setenv("VAAS_PLATFORM_FETCH", "1")
    for kwargs in ({"limit": 0}, {"limit": 101}, {"limit": "20"}, {"limit": True},
                   {"comments": False, "metrics": False}, {"comments": "yes"},
                   {"platform": 123}):
        out = tools.content_sync(**kwargs)
        assert out["ok"] is False and out["error"] in ("invalid_limit", "no_kinds",
                                                       "invalid_kinds", "invalid_platform"), kwargs

    out = tools.content_sync(platform="weibo")
    assert out["ok"] is False and out["error"] == "unknown_platform"
    assert out["available"] == ["xiaohongshu", "douyin"]
    out = tools.content_sync(content_item_id="nope")
    assert out["ok"] is False and out["error"] == "not_found"


def test_sync_published_only_idempotent_and_kind_switches(env):
    db = env["db"]
    # 非已发布家族（idea / reviewed）不采集
    _seed_item(db, "idea-1", "idea-one", "idea", [("xiaohongshu", "https://x/idea")])
    _seed_item(db, "rev-1", "rev-one", "reviewed", [("xiaohongshu", "https://x/rev")])
    _seed_item(db, "pub-1", "pub-one", "published",
               [("xiaohongshu", "https://x/1")], updated_at="2026-12-29T05:00:00+00:00")
    _seed_item(db, "eng-1", "eng-one", "engaging",
               [("xiaohongshu", "https://x/2")], updated_at="2026-12-29T04:00:00+00:00")
    _seed_item(db, "ana-1", "ana-one", "analyzed",
               [("xiaohongshu", "https://x/3")], updated_at="2026-12-29T03:00:00+00:00")
    _seed_item(db, "learn-1", "learn-one", "learned",
               [("xiaohongshu", "https://x/4")], updated_at="2026-12-29T02:00:00+00:00")
    _write_cookie(env["cookie_dir"], "xiaohongshu", "xiaohongshu_uploader")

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
    out = tools.content_sync(limit=7)
    assert out["ok"] is True
    assert out["targets"] == 4 and out["succeeded"] == 4 and out["failed"] == 0
    assert out["skipped"] == 0 and out["skipped_platforms"] == {}
    assert out["filter"] == {"content_item_id": None, "platform": None}
    assert out["totals"]["comments"] == {"ok": 4, "failed": 0, "seen": 4, "inserted": 4, "updated": 0}
    assert out["totals"]["metrics"] == {"ok": 4, "failed": 0}
    assert [r["url"] for r in out["results"]] == [
        "https://x/1", "https://x/2", "https://x/3", "https://x/4",
    ]
    assert all(r["ok"] is True for r in out["results"])
    assert [c["url"] for c in calls if c["kind"] == "comments"] == [
        "https://x/1", "https://x/2", "https://x/3", "https://x/4",
    ]
    assert all(c["limit"] == 7 for c in calls if c["kind"] == "comments")
    assert _rows(db, "SELECT COUNT(*) c FROM comment_threads")[0]["c"] == 4
    assert _rows(db, "SELECT COUNT(*) c FROM metrics_snapshots")[0]["c"] == 4

    again = tools.content_sync()
    assert again["ok"] is True and again["succeeded"] == 4
    assert again["totals"]["comments"]["inserted"] == 0
    assert again["totals"]["comments"]["updated"] == 4
    assert _rows(db, "SELECT COUNT(*) c FROM comment_threads")[0]["c"] == 4
    assert _rows(db, "SELECT COUNT(*) c FROM metrics_snapshots")[0]["c"] == 4

    by_id = tools.content_sync(content_item_id="pub-1", comments=False)
    assert by_id["targets"] == 1 and by_id["succeeded"] == 1
    assert by_id["filter"]["content_item_id"] == "pub-1"
    assert by_id["comments"] is False and by_id["metrics"] is True
    assert "comments" not in by_id["results"][0]
    assert by_id["results"][0]["metrics"]["status"] == "ok"

    by_slug = tools.content_sync(content_item_id="eng-one", metrics=False)
    assert by_slug["targets"] == 1
    assert "metrics" not in by_slug["results"][0]
    assert by_slug["results"][0]["comments"]["ok"] is True

    no_douyin = tools.content_sync(platform="douyin")
    assert no_douyin["ok"] is True and no_douyin["targets"] == 0
    assert no_douyin["succeeded"] == 0 and no_douyin["results"] == []


def test_sync_partial_failure_and_login_short_circuit(env):
    db = env["db"]
    _seed_item(db, "pub-x", "pub-x", "published",
               [("xiaohongshu", "https://x/1"), ("xiaohongshu", "https://x/2")],
               updated_at="2026-12-29T05:00:00+00:00")
    _seed_item(db, "pub-d1", "pub-d1", "published",
               [("douyin", "https://d/1")], updated_at="2026-12-29T04:00:00+00:00")
    _seed_item(db, "pub-d2", "pub-d2", "engaging",
               [("douyin", "https://d/2")], updated_at="2026-12-29T03:00:00+00:00")
    # 只写小红书 cookies，抖音缺登录态
    _write_cookie(env["cookie_dir"], "xiaohongshu", "xiaohongshu_uploader")

    calls = []

    def fake(url, **kw):
        calls.append((url, kw["kind"]))
        if kw["kind"] == "metrics" and url == "https://x/1":
            raise RuntimeError("boom-metrics")
        if kw["kind"] == "comments":
            return XHS_COMMENTS
        return XHS_METRICS

    fetchers.set_transport(fake)
    out = tools.content_sync()
    assert out["ok"] is True
    assert out["targets"] == 4
    assert out["succeeded"] == 1 and out["failed"] == 2 and out["skipped"] == 1
    assert out["skipped_platforms"] == {"douyin": "login_required"}

    by_url = {r["url"]: r for r in out["results"]}
    x1 = by_url["https://x/1"]
    assert x1["ok"] is False
    assert x1["comments"]["ok"] is True and x1["comments"]["inserted"] == 2
    assert x1["metrics"]["ok"] is False and x1["metrics"]["error"] == "fetch_failed"
    assert "boom-metrics" in x1["metrics"]["message"]
    x2 = by_url["https://x/2"]
    assert x2["ok"] is True and x2["metrics"]["ok"] is True
    d1 = by_url["https://d/1"]
    assert d1["ok"] is False and d1["comments"]["error"] == "login_required"
    assert d1["metrics"]["skipped"] is True and d1["metrics"]["error"] == "login_required"
    d2 = by_url["https://d/2"]
    assert d2["ok"] is False and d2["skipped"] is True and d2["error"] == "login_required"
    assert d2["comments"]["skipped"] is True and d2["metrics"]["skipped"] is True

    # 抖音在 login_required 后短路，不再触达 transport；小红书 url2 不被 url1 的 metrics 失败拖累
    assert calls == [("https://x/1", "comments"), ("https://x/1", "metrics"),
                     ("https://x/2", "comments"), ("https://x/2", "metrics")]
    assert out["totals"]["comments"] == {"ok": 2, "failed": 2, "seen": 4, "inserted": 2, "updated": 2}
    assert out["totals"]["metrics"] == {"ok": 1, "failed": 3}
    # url1 metrics 失败不落评论以外的坏数据；url2 指标落库
    assert _rows(db, "SELECT COUNT(*) c FROM metrics_snapshots")[0]["c"] == 1


def test_sync_platform_paused_short_circuits(env):
    db = env["db"]
    _seed_item(db, "pub-1", "pub-one", "published",
               [("xiaohongshu", "https://x/1"), ("xiaohongshu", "https://x/2")])
    _write_cookie(env["cookie_dir"], "xiaohongshu", "xiaohongshu_uploader")
    for _ in range(3):
        platform_health.record_failure("xiaohongshu", "api_changed", "boom")
    assert platform_health.get_state("xiaohongshu")["status"] == "paused"

    calls = []
    fetchers.set_transport(lambda url, **kw: calls.append((url, kw["kind"])) or XHS_COMMENTS)
    out = tools.content_sync()
    assert out["ok"] is True and out["targets"] == 2
    assert out["succeeded"] == 0 and out["failed"] == 1 and out["skipped"] == 1
    assert out["skipped_platforms"] == {"xiaohongshu": "platform_paused"}
    first, second = out["results"]
    assert first["comments"]["error"] == "platform_paused"
    assert first["metrics"]["skipped"] is True
    assert second["skipped"] is True and second["error"] == "platform_paused"
    assert calls == []
    assert out["totals"]["comments"]["ok"] == 0 and out["totals"]["comments"]["failed"] == 2
    assert out["totals"]["metrics"]["ok"] == 0 and out["totals"]["metrics"]["failed"] == 2


def _sync_runs(db):
    return _rows(db, "SELECT * FROM sync_runs ORDER BY id")


def test_sync_records_runs_history_and_disabled(env, monkeypatch):
    db = env["db"]
    _seed_item(db, "pub-1", "pub-one", "published",
               [("xiaohongshu", "https://x/1")])
    _write_cookie(env["cookie_dir"], "xiaohongshu", "xiaohongshu_uploader")
    fetchers.set_transport(lambda url, **kw: XHS_COMMENTS if kw["kind"] == "comments" else XHS_METRICS)

    out = tools.content_sync(limit=3)
    assert out["ok"] is True and out["run_id"]
    runs = _sync_runs(db)
    assert len(runs) == 1
    row = runs[0]
    assert row["id"] == out["run_id"]
    assert row["trigger"] == "tool" and row["ok"] == 1 and row["error"] is None
    assert row["targets"] == 1 and row["succeeded"] == 1
    assert row["failed"] == 0 and row["skipped"] == 0
    assert row["filter_item"] is None and row["filter_platform"] is None
    assert row["limit_n"] == 3 and row["comments"] == 1 and row["metrics"] == 1

    hist = tools.content_sync_history(limit=5)
    assert hist["ok"] is True and hist["total"] == 1 and hist["count"] == 1
    latest = hist["latest"]
    assert latest["id"] == out["run_id"] and latest["trigger"] == "tool"
    assert latest["filter"] == {"content_item_id": None, "platform": None}
    assert latest["limit"] == 3 and latest["targets"] == 1 and latest["succeeded"] == 1
    assert latest["totals"]["comments"]["inserted"] == 2
    assert latest["failures"] == []
    for bad in (0, 101, True, "5"):
        err = tools.content_sync_history(limit=bad)
        assert err["ok"] is False and err["error"] == "invalid_limit", bad

    monkeypatch.delenv("VAAS_PLATFORM_FETCH", raising=False)
    disabled = tools.content_sync()
    assert disabled["ok"] is False and disabled["error"] == "fetch_disabled"
    assert disabled["run_id"]
    runs = _sync_runs(db)
    assert len(runs) == 2
    assert runs[1]["ok"] == 0 and runs[1]["error"] == "fetch_disabled"
    assert runs[1]["targets"] == 0
    hist2 = tools.content_sync_history(limit=5)
    assert hist2["total"] == 2
    assert [r["id"] for r in hist2["runs"]] == [runs[1]["id"], runs[0]["id"]]
    assert hist2["latest"]["error"] == "fetch_disabled"
    assert hist2["latest"]["failures"] == []


def test_sync_history_failure_summary_for_partial_and_skipped(env):
    db = env["db"]
    _seed_item(db, "pub-1", "pub-one", "published",
               [("xiaohongshu", "https://x/1")])
    _write_cookie(env["cookie_dir"], "xiaohongshu", "xiaohongshu_uploader")

    def fake(url, **kw):
        if kw["kind"] == "comments":
            return XHS_COMMENTS
        raise RuntimeError("metrics boom")

    fetchers.set_transport(fake)
    out = tools.content_sync()
    assert out["ok"] is True and out["failed"] == 1 and out["succeeded"] == 0
    hist = tools.content_sync_history()
    latest = hist["latest"]
    assert latest["ok"] is True and latest["failed"] == 1
    assert len(latest["failures"]) == 1
    fail = latest["failures"][0]
    assert fail["slug"] == "pub-one" and fail["platform"] == "xiaohongshu"
    assert fail["skipped"] is False
    assert any("metrics:" in e for e in fail["errors"]), fail


def test_sync_if_due_hours_skips_only_after_clean_full_success(env):
    db = env["db"]
    _seed_item(db, "pub-1", "pub-one", "published",
               [("xiaohongshu", "https://x/1")])
    _write_cookie(env["cookie_dir"], "xiaohongshu", "xiaohongshu_uploader")
    calls = []
    fail_metrics = {"on": False}

    def fake(url, **kw):
        calls.append(kw["kind"])
        if kw["kind"] == "comments":
            return XHS_COMMENTS
        if fail_metrics["on"]:
            raise RuntimeError("boom")
        return XHS_METRICS

    fetchers.set_transport(fake)
    for bad in (0, 169, True, "6"):
        err = tools.content_sync(if_due_hours=bad)
        assert err["ok"] is False and err["error"] == "invalid_if_due_hours", bad
    assert calls == []

    first = tools.content_sync()
    assert first["ok"] is True and len(calls) == 2
    assert len(_sync_runs(db)) == 1

    skipped = tools.content_sync(if_due_hours=6)
    assert skipped == {
        "ok": True, "not_due": True, "reason": "already_synced",
        "last_run_id": first["run_id"], "last_run_at": _sync_runs(db)[0]["finished_at"],
        "if_due_hours": 6,
    }
    assert len(calls) == 2 and len(_sync_runs(db)) == 1

    # 过滤同步成功也不算「全量已同步」
    filtered = tools.content_sync(platform="xiaohongshu", comments=False)
    assert filtered["ok"] is True and filtered["succeeded"] == 1
    assert len(calls) == 3 and len(_sync_runs(db)) == 2
    still_skip = tools.content_sync(if_due_hours=6)
    assert still_skip.get("not_due") is True and still_skip["last_run_id"] == first["run_id"]
    assert len(calls) == 3 and len(_sync_runs(db)) == 2

    # 最近一次全量失败（failed>0）后，if_due 不会误判为已同步
    fail_metrics["on"] = True
    failed_run = tools.content_sync()
    assert failed_run["ok"] is True and failed_run["failed"] == 1
    assert len(calls) == 5 and len(_sync_runs(db)) == 3
    fail_metrics["on"] = False
    retried = tools.content_sync(if_due_hours=6)
    assert retried["ok"] is True and not retried.get("not_due")
    assert retried["succeeded"] == 1 and len(calls) == 7
    assert len(_sync_runs(db)) == 4


def test_sync_if_due_hours_window_expiry(env):
    db = env["db"]
    _seed_item(db, "pub-1", "pub-one", "published",
               [("xiaohongshu", "https://x/1")])
    _write_cookie(env["cookie_dir"], "xiaohongshu", "xiaohongshu_uploader")
    calls = []
    fetchers.set_transport(lambda url, **kw: calls.append(kw["kind"]) or (
        XHS_COMMENTS if kw["kind"] == "comments" else XHS_METRICS))
    first = tools.content_sync()
    assert first["ok"] is True
    conn = sqlite3.connect(str(db))
    try:
        conn.execute("UPDATE sync_runs SET finished_at = ? WHERE id = ?",
                     ("2026-12-20T00:00:00+00:00", first["run_id"]))
        conn.commit()
    finally:
        conn.close()
    calls.clear()
    again = tools.content_sync(if_due_hours=6)
    assert again["ok"] is True and not again.get("not_due")
    assert len(calls) == 2
    assert len(_sync_runs(db)) == 2


def test_daily_sync_cli_main_prints_json_and_exit_code(env, monkeypatch, capsys):
    from mcp_server.content_loop import daily_sync

    db = env["db"]
    _seed_item(db, "pub-1", "pub-one", "published",
               [("xiaohongshu", "https://x/1")])
    _write_cookie(env["cookie_dir"], "xiaohongshu", "xiaohongshu_uploader")
    fetchers.set_transport(lambda url, **kw: XHS_COMMENTS if kw["kind"] == "comments" else XHS_METRICS)

    rc = daily_sync.main(["--db", str(db), "--platform", "xiaohongshu",
                          "--limit", "4", "--if-due-hours", "6"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out.strip())
    assert out["ok"] is True and out["targets"] == 1 and out["succeeded"] == 1
    row = _sync_runs(db)[-1]
    assert row["trigger"] == "cli" and row["filter_platform"] == "xiaohongshu"
    assert row["limit_n"] == 4

    # 过滤运行不算全量已同步：随后全量 --if-due-hours 仍会真正执行
    rc = daily_sync.main(["--db", str(db), "--if-due-hours", "6"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out.strip())
    assert out.get("not_due") is None and out["ok"] is True and out["targets"] == 1
    full_run = _sync_runs(db)[-1]
    assert full_run["trigger"] == "cli" and full_run["filter_platform"] is None
    rc = daily_sync.main(["--db", str(db), "--if-due-hours", "6"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out.strip())
    assert out.get("not_due") is True and out["last_run_id"] == full_run["id"]
    assert len(_sync_runs(db)) == 2

    monkeypatch.delenv("VAAS_PLATFORM_FETCH", raising=False)
    rc = daily_sync.main(["--db", str(db)])
    assert rc == 1
    out = json.loads(capsys.readouterr().out.strip())
    assert out["ok"] is False and out["error"] == "fetch_disabled"


def test_content_sync_registration():
    src = (MCP_DIR / "mcp_server" / "tools" / "content_loop.py").read_text(encoding="utf-8")
    main_src = (MCP_DIR / "mcp_server" / "main.py").read_text(encoding="utf-8")
    surface = json.loads((MCP_DIR / "tool-surface.json").read_text(encoding="utf-8"))
    grp = next(g for g in surface["tool_groups"] if g["group"] == "content-loop")
    can_block = main_src.split("CANONICAL_TOOLS = [", 1)[1].split("]", 1)[0]
    exc_block = main_src.split("HOSTED_EXCLUDED = {", 1)[1].split("}", 1)[0]
    for name in ("content_sync", "content_sync_history"):
        assert f"def {name}(" in src
        assert name in can_block and name in exc_block
        assert name in grp["tools"]
        assert name in surface["rules"]["internal_tools"]
    assert len(grp["tools"]) == 32
    hosted = (MCP_DIR / "tests" / "test_hosted_surface.py").read_text(encoding="utf-8")
    assert "test_stdio_surface_is_62_exact" in hosted
    assert '"content_sync"' in hosted and '"content_sync_history"' in hosted
