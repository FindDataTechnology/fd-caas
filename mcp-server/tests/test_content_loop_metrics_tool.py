"""M11 add-video-metrics-system（工具层）：metric_dictionary / metrics_weekly_review / metrics_scorecard + 注册 + 只读。"""

import json
import re
import sqlite3
from pathlib import Path

import pytest

from mcp_server.db import database
from mcp_server.tools import content_loop as tools

MCP_DIR = Path(__file__).parent.parent


@pytest.fixture()
def env(tmp_path, monkeypatch):
    db = tmp_path / "vaas.db"
    monkeypatch.setattr(database, "DB_PATH", db)
    monkeypatch.setattr(database, "VAAS_ROOT", tmp_path)
    database.init_schema(db)
    return {"db": db}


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


def _seed_one_each(db):
    # topics 1 / scripts 1 / issues 1
    _exec(db, "INSERT INTO content_items (id, slug, title, status, created_at, updated_at)"
              " VALUES ('t1','t1','T1','idea','2026-12-28T09:00:00+08:00','2026-12-28T09:00:00+08:00')")
    _exec(db, "INSERT INTO content_items (id, slug, title, status, script, created_at, updated_at)"
              " VALUES ('s1','s1','S1','idea',?, '2026-12-01T09:00:00+08:00','2026-12-29T09:00:00+08:00')",
          (json.dumps({"hook": "x"}),))
    _exec(db, "INSERT INTO content_items (id, slug, title, status, review, created_at, updated_at)"
              " VALUES ('i1','i1','I1','produced',?, '2026-12-01T09:00:00+08:00','2026-12-01T09:00:00+08:00')",
          (json.dumps({"passed": False, "issues": ["字幕"],
                       "reviewed_at": "2026-12-30T09:00:00+08:00"}),))
    # clips 1
    _exec(db, "INSERT INTO assets (id, slug, type, stage, created_at) VALUES (?,?,?,?,?)",
          ("a1", "a1", "video", "rendered", "2026-12-30T11:00:00+08:00"))
    # distributions 1
    _exec(db, "INSERT INTO distribution (asset_id, platform, url, status, published_at)"
              " VALUES ('a1','xiaohongshu','https://x/1','uploaded','2026-12-30T12:00:00+08:00')")
    # replies 1
    _exec(db, "INSERT INTO comment_threads (id, content_item_id, platform, platform_comment_id,"
              " first_seen_at, last_seen_at, status) VALUES ('th1','t1','xiaohongshu','c1',"
              "'2026-12-30T12:30:00+08:00','2026-12-30T12:30:00+08:00','replied')")
    _exec(db, "INSERT INTO comment_messages (thread_id, direction, text, sent_at)"
              " VALUES ('th1','out','回复','2026-12-30T13:00:00+08:00')")
    # leads 1
    _exec(db, "INSERT INTO reply_log (thread_id, content_item_id, platform, action, detail, created_at)"
              " VALUES ('th1','t1','xiaohongshu','record',?,'2026-12-30T14:00:00+08:00')",
          (json.dumps({"outcome": "escalated"}),))
    # metrics 1（也是 xiaohongshu 的合法 ok 快照 → 0.16）
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
              " VALUES ('t1','xiaohongshu','2026-12-30T15:00:00+08:00','manual:test',?)",
          (json.dumps({"status": "ok", "metrics": {"views": 1000, "likes": 100, "comments": 20,
                                                    "collects": 30, "shares": 10}}),))
    # lessons 1
    _exec(db, "INSERT INTO content_notes (id, kind, content_item_id, note, confidence, created_at)"
              " VALUES ('n1','lesson','t1',?,0.3,'2026-12-30T16:00:00+08:00')",
          (json.dumps({"observation": "a"}),))


def test_metric_dictionary_tool():
    out = tools.metric_dictionary()
    assert out["ok"] is True
    assert len(out["metrics"]) == 24
    assert [l["key"] for l in out["layers"]] == ["output", "quality", "effect", "loop"]
    assert out["version"] == 1


def test_weekly_review_empty_db(env):
    out = tools.metrics_weekly_review("2026-12-30")
    assert out["ok"] is True
    assert len(out["output"]["slots"]) == 9
    for s in out["output"]["slots"]:
        assert s["status"] == "no_data" and s["display"] == "无数据"
    assert out["week_start"] == "2026-12-28"


def test_weekly_review_seeded(env):
    _seed_one_each(env["db"])
    out = tools.metrics_weekly_review("2026-12-30")
    assert out["ok"] is True
    assert out["week_start"] == "2026-12-28" and out["week_end"] == "2027-01-03"
    slots = {s["key"]: s for s in out["output"]["slots"]}
    assert [slots[k]["value"] for k in (
        "topics_picked", "scripts_done", "clips_rendered", "issues_caught",
        "distributions_done", "replies_sent", "leads_found", "metrics_collected",
        "lessons_distilled")] == [1, 1, 1, 1, 1, 1, 1, 1, 1]
    assert out["output"]["counts"] == {"slots_total": 9, "ok": 9, "no_data": 0}
    p = out["effect"]["platforms"]["xiaohongshu"]
    assert p["items"] == 1 and p["engagement_rate_median"] == 0.16
    ev = next(e for e in out["evaluations"] if e["scope"] == "platform:xiaohongshu")
    assert ev["state"] == "no_baseline" and ev["metric"] == "engagement_rate"
    assert out["quality"]["evidence_coverage"] == 0.0
    assert out["quality"]["review_pass_rate"] == 0.0
    assert out["quality"]["snapshot_ok_rate"] == 1.0


def test_weekly_review_invalid_day(env):
    assert tools.metrics_weekly_review("bad") == {"ok": False, "error": "invalid_day"}
    assert tools.metrics_weekly_review("2026-13-01") == {"ok": False, "error": "invalid_day"}


def test_weekly_review_is_read_only(env):
    _seed_one_each(env["db"])
    before = _table_counts(env["db"])
    out = tools.metrics_weekly_review("2026-12-30")
    assert out["ok"] is True
    assert _table_counts(env["db"]) == before


def test_scorecard_tool_empty_db(env):
    out = tools.metrics_scorecard("2026-12-30")
    assert out["ok"] is True
    assert out["counts"]["total"] == 24
    assert out["counts"]["by_state"] == {"no_value": 24}
    assert out["attention"] == []
    assert [l["key"] for l in out["layers"]] == ["output", "quality", "effect", "loop"]


def test_scorecard_tool_seeded(env):
    _seed_one_each(env["db"])
    out = tools.metrics_scorecard("2026-12-30")
    assert out["ok"] is True
    layers = {l["key"]: {m["key"]: m for m in l["metrics"]} for l in out["layers"]}
    assert [layers["output"][k]["value"] for k in (
        "topics_picked", "scripts_done", "clips_rendered", "issues_caught",
        "distributions_done", "replies_sent", "leads_found", "metrics_collected",
        "lessons_distilled")] == [1, 1, 1, 1, 1, 1, 1, 1, 1]
    assert layers["effect"]["engagement_rate"]["platforms"]["xiaohongshu"]["value"] == 0.16
    assert layers["effect"]["engagement_rate"]["platforms"]["xiaohongshu"]["state"] == "no_baseline"
    assert layers["quality"]["evidence_coverage"]["state"] == "alert"
    assert out["attention"][0]["metric"] == "evidence_coverage"


def test_scorecard_tool_invalid_day(env):
    assert tools.metrics_scorecard("bad") == {"ok": False, "error": "invalid_day"}
    assert tools.metrics_scorecard("2026-13-01") == {"ok": False, "error": "invalid_day"}


def test_scorecard_tool_is_read_only(env):
    _seed_one_each(env["db"])
    before = _table_counts(env["db"])
    out = tools.metrics_scorecard("2026-12-30")
    assert out["ok"] is True
    assert _table_counts(env["db"]) == before


def test_metrics_tools_registered_on_surface():
    tools_src = (MCP_DIR / "mcp_server" / "tools" / "content_loop.py").read_text(encoding="utf-8")
    main_src = (MCP_DIR / "mcp_server" / "main.py").read_text(encoding="utf-8")
    surface = json.loads((MCP_DIR / "tool-surface.json").read_text(encoding="utf-8"))
    grp = next(g for g in surface["tool_groups"] if g["group"] == "content-loop")
    for name in ("metric_dictionary", "metrics_weekly_review", "metrics_scorecard", "metrics_trend",
                 "metrics_weekly_report"):
        assert f"def {name}(" in tools_src
        assert name in main_src
        assert name in grp["tools"]
        assert name in surface["rules"]["internal_tools"]
    hosted = (MCP_DIR / "tests" / "test_hosted_surface.py").read_text(encoding="utf-8")
    assert re.search(r"def test_stdio_surface_is_\d+_exact", hosted)
    assert ('"metric_dictionary"' in hosted and '"metrics_weekly_review"' in hosted
            and '"metrics_scorecard"' in hosted and '"metrics_trend"' in hosted
            and '"metrics_weekly_report"' in hosted)

# ─── add-video-metrics-trend：metrics_trend 工具 ────────────────────────────


def test_trend_tool_empty_db(env):
    out = tools.metrics_trend(weeks=2, anchor="2026-12-30")
    assert out["ok"] is True
    assert out["counts"]["weeks"] == 2
    assert [w["week_start"] for w in out["weeks"]] == ["2026-12-21", "2026-12-28"]
    assert out["platforms"] == []
    assert out["weeks"][-1]["alerts_count"] == 0


def test_trend_tool_invalid_params(env):
    assert tools.metrics_trend(weeks=0) == {"ok": False, "error": "invalid_weeks"}
    assert tools.metrics_trend(weeks=13) == {"ok": False, "error": "invalid_weeks"}
    assert tools.metrics_trend(weeks=True) == {"ok": False, "error": "invalid_weeks"}
    assert tools.metrics_trend(weeks="4") == {"ok": False, "error": "invalid_weeks"}
    assert tools.metrics_trend(anchor="bad") == {"ok": False, "error": "invalid_day"}
    assert tools.metrics_trend(anchor="2026-13-01") == {"ok": False, "error": "invalid_day"}


def test_trend_tool_seeded_and_read_only(env):
    _seed_one_each(env["db"])
    before = _table_counts(env["db"])
    out = tools.metrics_trend(weeks=2, anchor="2026-12-30")
    assert out["ok"] is True
    assert len(out["weeks"]) == 2
    assert out["platforms"] == ["xiaohongshu"]
    latest = out["weeks"][-1]
    assert latest["is_anchor_week"] is True
    assert latest["platforms"]["xiaohongshu"]["engagement_rate_median"] == 0.16
    assert latest["alerts_count"] == 1
    assert latest["alerts"][0]["metric"] == "evidence_coverage"
    assert _table_counts(env["db"]) == before
