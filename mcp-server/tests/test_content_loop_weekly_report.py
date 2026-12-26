"""add-video-weekly-report：周报计算、落库、幂等、读面、CLI 与工具单测。"""

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from mcp_server.content_loop import weekly_report
from mcp_server.db import database
from mcp_server.tools import content_loop as tools

MCP_DIR = Path(__file__).resolve().parents[1]


@pytest.fixture()
def env(tmp_path, monkeypatch):
    db_path = tmp_path / "vaas.db"
    monkeypatch.setattr(database, "DB_PATH", db_path)
    monkeypatch.setattr(database, "VAAS_ROOT", tmp_path)
    monkeypatch.setenv("VAAS_DB_PATH", str(db_path))
    database.init_schema(db_path)
    return {"tmp": tmp_path, "db": db_path}


def _exec(db, sql, args=()):
    conn = sqlite3.connect(str(db))
    try:
        conn.execute(sql, args)
        conn.commit()
    finally:
        conn.close()


def _table_counts(db):
    conn = sqlite3.connect(str(db))
    try:
        names = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        return {n: conn.execute(f"SELECT COUNT(*) FROM {n}").fetchone()[0] for n in names}
    finally:
        conn.close()


def _ok_payload(views, likes, comments=0, collects=0, shares=0):
    return json.dumps({"status": "ok", "metrics": {
        "views": views, "likes": likes, "comments": comments,
        "collects": collects, "shares": shares}})


def _seed_alert_week(db):
    for iid in ("p1", "p2", "p3"):
        _exec(db, "INSERT INTO content_items (id, slug, title, status, source_evidence,"
                  " created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
              (iid, iid, iid, "published", json.dumps({"src": "probe"}),
               "2026-11-01T00:00:00+00:00", "2026-11-01T00:00:00+00:00"))
    for iid in ("p1", "p2", "p3"):
        _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
                  " VALUES (?,?,?,?,?)",
              (iid, "xiaohongshu", "2026-11-16T08:00:00+08:00", "manual:test",
               _ok_payload(1000, 100, 20, 30, 10)))
    for iid in ("p1", "p2"):
        _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
                  " VALUES (?,?,?,?,?)",
              (iid, "xiaohongshu", "2026-12-08T10:00:00+08:00", "manual:test",
               _ok_payload(1000, 100, 20, 30, 10)))
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
              " VALUES (?,?,?,?,?)",
          ("p3", "xiaohongshu", "2026-12-15T10:00:00+08:00", "manual:test",
           _ok_payload(1000, 50, 20, 30, 10)))


def test_default_report_anchor():
    assert weekly_report.default_report_anchor(now="2026-12-28T07:00:00+08:00") == "2026-12-27"
    assert weekly_report.default_report_anchor(now="2026-12-30T10:00:00+08:00") == "2026-12-27"
    assert weekly_report.default_report_anchor(now="2026-12-27T08:00:00+08:00") == "2026-12-20"
    assert weekly_report.default_report_anchor() == weekly_report.default_report_anchor()


def test_build_weekly_report_empty_and_defaults(env):
    before = _table_counts(env["db"])
    r = weekly_report.build_weekly_report(anchor="2026-12-30", now="2026-12-30T10:00:00+08:00")
    assert _table_counts(env["db"]) == before
    assert r["version"] == 1
    assert r["anchor"] == "2026-12-30"
    assert r["week_start"] == "2026-12-28" and r["week_end"] == "2027-01-03"
    assert r["weeks_requested"] == 4
    assert r["verdict"] == "clean"
    assert r["counts"]["trend"]["weeks"] == 4
    assert r["counts"]["scorecard"]["total"] == 24
    assert r["counts"]["scorecard"]["alerts"] == 0
    assert r["platforms"] == [] and r["attention"] == []
    assert r["output"]["slots_ok"] == 0 and r["output"]["slots_total"] == 9
    assert "本周无指标告警" in r["highlights"]
    assert any("产出槽无数据 9 个" in x for x in r["risks"])
    assert any("补齐本周无数据槽位" in x for x in r["actions"])
    md = r["markdown"]
    assert "# 视频内容飞轮周报（2026-12-28 ~ 2027-01-03）" in md
    assert "## 本周结论" in md and "## 建议动作" in md
    assert "| — | — | — | — | — | — | — |" in md

    d = weekly_report.build_weekly_report(now="2026-12-30T10:00:00+08:00")
    assert d["anchor"] == "2026-12-27"
    assert d["week_start"] == "2026-12-21" and d["week_end"] == "2026-12-27"

    for bad in (0, 13, True, "4"):
        with pytest.raises(ValueError) as exc:
            weekly_report.build_weekly_report(anchor="2026-12-30", weeks=bad)
        assert str(exc.value) == "invalid_weeks"
    with pytest.raises(ValueError) as exc:
        weekly_report.build_weekly_report(anchor="bad-day")
    assert str(exc.value) == "invalid_day"


def test_build_weekly_report_seeded(env):
    _seed_alert_week(env["db"])
    before = _table_counts(env["db"])
    r = weekly_report.build_weekly_report(anchor="2026-12-16", weeks=2)
    assert _table_counts(env["db"]) == before
    assert r["verdict"] == "expanding"
    assert r["counts"]["trend"]["latest_alerts"] == 3
    assert r["counts"]["trend"]["alerts_delta"] == 3
    p = r["platforms"][0]
    assert p["platform"] == "xiaohongshu"
    assert p["latest"] == 0.11 and p["previous"] == 0.16 and p["delta"] == -0.05
    assert p["baseline_median"] == 0.16 and p["baseline_days"] == 28
    assert p["state"] == "alert" and p["alert_weeks"] == 1 and p["alerts_total"] == 3
    assert len(r["attention"]) == 3
    assert [a["metric"] for a in r["attention"]] == ["likes", "engagement_rate", "like_rate"]
    assert any("xiaohongshu 跌破基线的 3 条告警" in x for x in r["actions"])
    md = r["markdown"]
    assert "# 视频内容飞轮周报（2026-12-14 ~ 2026-12-20）" in md
    assert "## 需关注告警（3 条）" in md
    assert "xiaohongshu 互动 11.0%（需关注，基线 16.0%（28 天））" in md
    assert "| xiaohongshu | 11.0% | 16.0% | -5.0 pp | 16.0%（28 天） | 需关注 | 1 周 / 3 条 |" in md


def test_generate_weekly_report_idempotent_and_history(env):
    _seed_alert_week(env["db"])
    before = _table_counts(env["db"])
    now = "2026-12-30T10:00:00+08:00"
    first = weekly_report.generate_weekly_report(trigger="cli", now=now)
    assert first["ok"] is True and first["not_due"] is False
    rep = first["report"]
    assert rep["id"] >= 1 and rep["trigger"] == "cli"
    assert rep["week_start"] == "2026-12-21" and rep["week_end"] == "2026-12-27"
    assert rep["created_at"] == "2026-12-30T02:00:00+00:00"
    assert rep["ok"] is True
    assert rep["summary"]["verdict"] == "clean" or rep["summary"]["verdict"] in (
        "clean", "converging", "expanding", "stable"
    )
    assert "# 视频内容飞轮周报（2026-12-21 ~ 2026-12-27）" in rep["markdown"]
    after = _table_counts(env["db"])
    assert after["weekly_reports"] == before["weekly_reports"] + 1
    for name in before:
        if name != "weekly_reports":
            assert after[name] == before[name], name

    second = weekly_report.generate_weekly_report(trigger="console", now="2026-12-31T09:00:00+08:00")
    assert second["ok"] is True and second["not_due"] is True
    assert second["reason"] == "already_generated"
    assert second["report"]["id"] == rep["id"]
    assert second["report"]["trigger"] == "cli"
    assert _table_counts(env["db"])["weekly_reports"] == after["weekly_reports"]

    third = weekly_report.generate_weekly_report(
        trigger="console", force=True, now="2026-12-31T09:00:00+08:00"
    )
    assert third["ok"] is True and third["not_due"] is False
    assert third["report"]["id"] > rep["id"] and third["report"]["trigger"] == "console"
    assert third["report"]["created_at"] == "2026-12-31T01:00:00+00:00"

    hist = weekly_report.list_weekly_reports(limit=5)
    assert hist["ok"] is True and hist["total"] == 2 and hist["count"] == 2
    assert hist["latest"]["id"] == third["report"]["id"]
    assert [x["id"] for x in hist["reports"]] == [third["report"]["id"], rep["id"]]
    assert hist["reports"][0]["summary"]["version"] == 1
    assert hist["reports"][0]["markdown"] == third["report"]["markdown"]

    for bad in (0, 101, True, "5"):
        with pytest.raises(ValueError) as exc:
            weekly_report.list_weekly_reports(limit=bad)
        assert str(exc.value) == "invalid_limit"
    with pytest.raises(ValueError) as exc:
        weekly_report.generate_weekly_report(anchor="bad-day", now=now)
    assert str(exc.value) == "invalid_day"
    with pytest.raises(ValueError) as exc:
        weekly_report.generate_weekly_report(anchor="2026-12-30", weeks=0, now=now)
    assert str(exc.value) == "invalid_weeks"


def test_generate_weekly_report_different_weeks_and_anchor_week(env):
    a = weekly_report.generate_weekly_report(anchor="2026-12-16", trigger="cli",
                                             now="2026-12-16T10:00:00+08:00")
    b = weekly_report.generate_weekly_report(anchor="2026-12-23", trigger="cli",
                                             now="2026-12-23T10:00:00+08:00")
    assert a["ok"] and b["ok"] and not a["not_due"] and not b["not_due"]
    assert a["report"]["week_start"] == "2026-12-14"
    assert b["report"]["week_start"] == "2026-12-21"
    # 同一自然周但 anchor 落在周内不同天：仍幂等
    c = weekly_report.generate_weekly_report(anchor="2026-12-27", trigger="console",
                                             now="2026-12-28T09:00:00+08:00")
    assert c["ok"] and c["not_due"] is True and c["report"]["id"] == b["report"]["id"]
    hist = weekly_report.list_weekly_reports()
    assert hist["total"] == 2 and [x["week_start"] for x in hist["reports"]] == [
        "2026-12-21", "2026-12-14",
    ]


def test_list_reports_and_generate_schema_missing(env):
    assert weekly_report.list_weekly_reports() == {
        "ok": True, "version": 1, "total": 0, "count": 0,
        "latest": None, "reports": [],
    }
    _exec(env["db"], "DROP TABLE weekly_reports")
    assert weekly_report.list_weekly_reports()["total"] == 0
    out = weekly_report.generate_weekly_report(anchor="2026-12-30")
    assert out == {"ok": False, "error": "schema_missing"}


def test_cli_main_and_script(env, capsys):
    rc = weekly_report.main(["--db", str(env["db"]), "--anchor", "2026-12-23"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True and out["not_due"] is False
    assert out["report"]["week_start"] == "2026-12-21"
    assert out["report"]["trigger"] == "cli"

    rc = weekly_report.main(["--db", str(env["db"]), "--anchor", "2026-12-25"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True and out["not_due"] is True
    assert out["reason"] == "already_generated"

    rc = weekly_report.main(["--db", str(env["db"]), "--anchor", "2026-12-25", "--force"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True and out["not_due"] is False

    rc = weekly_report.main(["--db", str(env["db"]), "--anchor", "bad"])
    assert rc == 1
    assert json.loads(capsys.readouterr().out) == {"ok": False, "error": "invalid_day"}
    rc = weekly_report.main(["--db", str(env["db"]), "--weeks", "0"])
    assert rc == 1
    assert json.loads(capsys.readouterr().out) == {"ok": False, "error": "invalid_weeks"}

    script = MCP_DIR / "scripts" / "content_weekly_report.py"
    db2 = env["tmp"] / "script.db"
    refs = [sys.executable, str(script), "--db", str(db2), "--anchor", "2026-12-23"]
    proc = subprocess.run(refs, capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["ok"] is True and data["report"]["trigger"] == "cli"
    proc2 = subprocess.run(refs, capture_output=True, text=True, timeout=30)
    assert proc2.returncode == 0, proc2.stderr
    assert json.loads(proc2.stdout)["not_due"] is True


def test_metrics_weekly_report_tool(env):
    before = _table_counts(env["db"])
    out = tools.metrics_weekly_report(anchor="2026-12-30", weeks=2)
    assert out["ok"] is True and out["version"] == 1
    assert out["week_start"] == "2026-12-28" and out["weeks_requested"] == 2
    assert "# 视频内容飞轮周报（2026-12-28 ~ 2027-01-03）" in out["markdown"]
    assert _table_counts(env["db"]) == before
    assert tools.metrics_weekly_report(anchor="bad") == {"ok": False, "error": "invalid_day"}
    assert tools.metrics_weekly_report(weeks=0) == {"ok": False, "error": "invalid_weeks"}
    assert tools.metrics_weekly_report(weeks=True) == {"ok": False, "error": "invalid_weeks"}

    tools_src = (MCP_DIR / "mcp_server" / "tools" / "content_loop.py").read_text(encoding="utf-8")
    main_src = (MCP_DIR / "mcp_server" / "main.py").read_text(encoding="utf-8")
    surface = json.loads((MCP_DIR / "tool-surface.json").read_text(encoding="utf-8"))
    grp = next(g for g in surface["tool_groups"] if g["group"] == "content-loop")
    assert "def metrics_weekly_report(" in tools_src
    assert "metrics_weekly_report" in main_src
    assert "metrics_weekly_report" in grp["tools"]
    assert "metrics_weekly_report" in surface["rules"]["internal_tools"]
    hosted = (MCP_DIR / "tests" / "test_hosted_surface.py").read_text(encoding="utf-8")
    assert '"metrics_weekly_report"' in hosted