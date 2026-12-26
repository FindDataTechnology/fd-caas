"""M10 add-video-fleet-cadence（工具层）：fleet_cadence_contract / fleet_cadence_board + 登记面 + 只读。"""

import json
import sqlite3
from pathlib import Path

import pytest

from mcp_server.db import database
from mcp_server.tools import content_loop as tools

MCP_DIR = Path(__file__).parent.parent
DAY = "2026-12-26"
IN = "2026-12-26T02:00:00+00:00"     # CST 10:00


@pytest.fixture()
def db(tmp_path, monkeypatch):
    path = tmp_path / "vaas.db"
    monkeypatch.setattr(database, "DB_PATH", path)
    monkeypatch.setattr(database, "VAAS_ROOT", tmp_path)
    database.init_schema(path)
    return path


def _exec(path, sql, args=()):
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(sql, args)
        conn.commit()
    finally:
        conn.close()


def _seed(path):
    path = str(path)
    _exec(path, "INSERT INTO content_items (id, slug, title, status, script, review, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
          ("i1", "s1", "t1", "analyzed", json.dumps({"hook": "x"}),
           json.dumps({"passed": False, "issues": [], "reviewed_at": IN}), IN, IN))
    _exec(path, "INSERT INTO content_items (id, slug, title, status, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?)", ("i2", "s2", "t2", "idea", IN, IN))
    _exec(path, "INSERT INTO assets (id, slug, type, created_at) VALUES (?,?,?,?)",
          ("a1", "clip1", "video", IN))
    _exec(path, "INSERT INTO distribution (asset_id, platform, status, published_at, created_at) "
                "VALUES (?,?,?,?,?)", ("a1", "xiaohongshu", "published", IN, IN))
    _exec(path, "INSERT INTO comment_threads (id, content_item_id, platform, platform_comment_id, "
                "first_seen_at, last_seen_at, status) VALUES (?,?,?,?,?,?,?)",
          ("th1", "i1", "xiaohongshu", "c1", IN, IN, "replied"))
    _exec(path, "INSERT INTO comment_messages (thread_id, direction, text, sent_at) VALUES (?,?,?,?)",
          ("th1", "out", "谢谢", IN))
    _exec(path, "INSERT INTO reply_log (thread_id, content_item_id, platform, action, detail, created_at) "
                "VALUES (?,?,?,?,?,?)",
          ("th1", "i1", "xiaohongshu", "record", json.dumps({"outcome": "escalated"}), IN))
    _exec(path, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload) "
                "VALUES (?,?,?,?,?)", ("i1", "xiaohongshu", IN, "manual:test", json.dumps({"status": "ok"})))
    _exec(path, "INSERT INTO content_notes (id, kind, content_item_id, note, created_at) VALUES (?,?,?,?,?)",
          ("n1", "lesson", "i1", json.dumps({"k": 1}), IN))
    _exec(path, "INSERT INTO content_notes (id, kind, content_item_id, note, created_at) VALUES (?,?,?,?,?)",
          ("n2", "lesson", None, json.dumps({"k": 2}), IN))


def test_contract_tool_ok():
    res = tools.fleet_cadence_contract()
    assert res["ok"] is True and res["errors"] == []
    assert len(res["members"]) == 7
    assert len(res["kpi_slots"]) == 9
    assert res["gate_roles"] == ["video-reviewer"]
    assert res["min_cron_gap_minutes"] == 45


def test_board_tool_empty_db(db):
    res = tools.fleet_cadence_board()
    assert res["ok"] is True
    assert len(res["slots"]) == 9
    assert all(s["status"] == "no_data" and s["display"] == "无数据" for s in res["slots"])
    assert res["counts"] == {"slots_total": 9, "ok": 0, "no_data": 9}


def test_board_tool_seeded_day(db):
    _seed(db)
    res = tools.fleet_cadence_board(day=DAY)
    assert res["ok"] is True and res["day"] == DAY
    values = {s["key"]: s["value"] for s in res["slots"]}
    assert values == {
        "topics_picked": 2, "scripts_done": 1, "clips_rendered": 1, "issues_caught": 1,
        "distributions_done": 1, "replies_sent": 1, "leads_found": 1, "metrics_collected": 1,
        "lessons_distilled": 2,
    }
    assert res["counts"] == {"slots_total": 9, "ok": 9, "no_data": 0}
    assert all(s["display"] == str(s["value"]) for s in res["slots"])


def test_board_tool_invalid_day():
    assert tools.fleet_cadence_board(day="bad") == {"ok": False, "error": "invalid_day"}
    assert tools.fleet_cadence_board(day="2026-02-30") == {"ok": False, "error": "invalid_day"}


def test_board_tool_read_only(db):
    _seed(db)

    def snap():
        conn = sqlite3.connect(str(db))
        try:
            tables = [r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()]
            counts = {t: conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in tables}
            return tables, counts
        finally:
            conn.close()

    before = snap()
    tools.fleet_cadence_board(day=DAY)
    tools.fleet_cadence_board()
    tools.fleet_cadence_contract()
    assert snap() == before


def test_cadence_tools_registered():
    tools_src = (MCP_DIR / "mcp_server" / "tools" / "content_loop.py").read_text(encoding="utf-8")
    main_src = (MCP_DIR / "mcp_server" / "main.py").read_text(encoding="utf-8")
    surface = json.loads((MCP_DIR / "tool-surface.json").read_text(encoding="utf-8"))
    grp = next(g for g in surface["tool_groups"] if g["group"] == "content-loop")
    can_block = main_src.split("CANONICAL_TOOLS = [", 1)[1].split("]", 1)[0]
    exc_block = main_src.split("HOSTED_EXCLUDED = {", 1)[1].split("}", 1)[0]
    for name in ("fleet_cadence_contract", "fleet_cadence_board"):
        assert f"def {name}(" in tools_src
        assert name in can_block and name in exc_block
        assert name in grp["tools"]
        assert name in surface["rules"]["internal_tools"]
    assert "invalid_day" in tools_src
    hosted = (MCP_DIR / "tests" / "test_hosted_surface.py").read_text(encoding="utf-8")
    assert "test_stdio_surface_is_62_exact" in hosted
    assert '"fleet_cadence_contract"' in hosted and '"fleet_cadence_board"' in hosted
    assert len(grp["tools"]) == 32