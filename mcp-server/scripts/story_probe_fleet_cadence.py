#!/usr/bin/env python3
"""故事探针：add-video-fleet-cadence 的 2 条场景（M10 舰队日节奏面）。

  acc-cvl-fleet-1   契约/编制复核：7 岗 / 6 handoff 单链 / 唯一闸位 / 9 KPI slot / 错峰 45min / 冻结 packId
  acc-cvl-fleet-2   日周期 board 读面：空库 9 槽「无数据」→ 造数后 9 槽真实计数 → 按 CST 日窗切分旧行不串入

用法：
  mcp-server/.venv/bin/python mcp-server/scripts/story_probe_fleet_cadence.py <scenario-id | all>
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

_BOOT = Path(tempfile.mkdtemp(prefix="probe-fleet-cadence-boot-"))
os.environ["VAAS_DB_PATH"] = str(_BOOT / "vaas.db")

from mcp_server.db import database  # noqa: E402
from mcp_server.tools import content_loop as tools  # noqa: E402

SCENARIOS = ("acc-cvl-fleet-1", "acc-cvl-fleet-2")
DAY = "2026-12-26"
OLD_DAY = "2026-12-25"
IN = "2026-12-26T02:00:00+00:00"        # CST 12-26 10:00 命中 DAY
IN_CST = "2026-12-26T10:00:00+08:00"    # 同一时刻，+08:00 写法
IN_NAIVE = "2026-12-26 02:00:00"        # 同一时刻，SQLite naive（视为 UTC）
OLD = "2026-12-25T02:00:00+00:00"       # CST 12-25 10:00 命中 OLD_DAY
CHAIN = [
    ("analyst", "scout"), ("scout", "writer"), ("writer", "producer"),
    ("producer", "reviewer"), ("reviewer", "publisher"), ("publisher", "engager"),
]
SLOT_ORDER = [
    "topics_picked", "scripts_done", "clips_rendered", "issues_caught",
    "distributions_done", "replies_sent", "leads_found", "metrics_collected",
    "lessons_distilled",
]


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


def _exec(db, sql, args=()):
    conn = sqlite3.connect(str(db))
    try:
        conn.execute(sql, args)
        conn.commit()
    finally:
        conn.close()


def _norm_edges(edges):
    out = []
    for e in edges:
        if isinstance(e, dict):
            out.append((e.get("from"), e.get("to")))
        elif isinstance(e, (list, tuple)) and len(e) == 2:
            out.append((e[0], e[1]))
        else:
            out.append(("?", "?"))
    return out


def probe_fleet_1(tmp):
    c = tools.fleet_cadence_contract()
    check(c.get("ok") is True and c.get("errors") == [], f"契约应 ok 且无错: {_short(c)}")

    refs = [m.get("ref") for m in c.get("members", [])]
    check(refs == ["analyst", "scout", "writer", "producer", "reviewer", "publisher", "engager"],
          f"成员顺序不符: {refs}")
    for m in c["members"]:
        check(isinstance(m.get("preset"), str) and m["preset"].startswith("video-"),
              f"{m.get('ref')} preset 非 video-*: {_short(m)}")
        check(isinstance(m.get("times"), list) and m["times"], f"{m.get('ref')} 缺 times: {_short(m)}")
    by_ref = {m["ref"]: m for m in c["members"]}
    check(by_ref["engager"]["times"] == [780, 1140], f"engager times 不符: {by_ref['engager']['times']}")

    edges = _norm_edges(c.get("handoff_edges", []))
    check(edges == CHAIN, f"handoff 单链不符: {edges}")
    check(c.get("gate_roles") == ["video-reviewer"], f"gate_roles 不符: {c.get('gate_roles')}")
    gap = c.get("min_cron_gap_minutes")
    check(gap == 45 and gap >= 30, f"min_cron_gap_minutes 应 45: {gap}")
    keys = [s.get("key") for s in c.get("kpi_slots", [])]
    check(keys == SLOT_ORDER, f"kpi_slots 顺序不符: {keys}")
    check(c.get("pack_ids") == {"fleet": "C6OQ8iJdICGH9dC9uBv0EQ", "roles": "RrFgtQunCVzOemf4np5AWQ"},
          f"pack_ids 不符: {c.get('pack_ids')}")


def _seed(db):
    # content_items：i1 命中 topics/scripts/issues；i2 只命中 topics；i0 是 OLD_DAY 旧行
    _exec(db, "INSERT INTO content_items (id, slug, title, status, script, review, created_at, updated_at) "
              "VALUES (?,?,?,?,?,?,?,?)",
          ("i1", "s1", "t1", "analyzed", json.dumps({"hook": "x"}),
           json.dumps({"passed": False, "issues": [], "reviewed_at": IN}), IN_NAIVE, IN))
    _exec(db, "INSERT INTO content_items (id, slug, title, status, script, review, created_at, updated_at) "
              "VALUES (?,?,?,?,?,?,?,?)", ("i2", "s2", "t2", "idea", None, None, IN_CST, IN))
    _exec(db, "INSERT INTO content_items (id, slug, title, status, script, review, created_at, updated_at) "
              "VALUES (?,?,?,?,?,?,?,?)", ("i0", "s0", "t0", "produced", None, None, OLD, OLD))
    _exec(db, "INSERT INTO assets (id, slug, type, created_at) VALUES (?,?,?,?)",
          ("a1", "clip1", "video", IN))
    _exec(db, "INSERT INTO distribution (asset_id, platform, status, published_at, created_at) "
              "VALUES (?,?,?,?,?)", ("a1", "xiaohongshu", "published", IN_CST, IN))
    _exec(db, "INSERT INTO comment_threads (id, content_item_id, platform, platform_comment_id, "
              "first_seen_at, last_seen_at, status) VALUES (?,?,?,?,?,?,?)",
          ("th1", "i1", "xiaohongshu", "c1", IN, IN, "replied"))
    _exec(db, "INSERT INTO comment_messages (thread_id, direction, text, sent_at) VALUES (?,?,?,?)",
          ("th1", "out", "谢谢", IN_NAIVE))
    _exec(db, "INSERT INTO reply_log (thread_id, content_item_id, platform, action, detail, created_at) "
              "VALUES (?,?,?,?,?,?)",
          ("th1", "i1", "xiaohongshu", "record", json.dumps({"outcome": "escalated"}), IN_CST))
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload) "
              "VALUES (?,?,?,?,?)", ("i1", "xiaohongshu", IN_NAIVE, "manual:test", json.dumps({"status": "ok"})))
    _exec(db, "INSERT INTO content_notes (id, kind, content_item_id, note, created_at) VALUES (?,?,?,?,?)",
          ("n1", "lesson", "i1", json.dumps({"k": 1}), IN))
    _exec(db, "INSERT INTO content_notes (id, kind, content_item_id, note, created_at) VALUES (?,?,?,?,?)",
          ("n2", "lesson", "i2", json.dumps({"k": 2}), IN_CST))


def probe_fleet_2(tmp):
    db = _fresh(tmp)

    b0 = tools.fleet_cadence_board(DAY)
    check(b0.get("ok") is True, f"空库 board 应 ok: {_short(b0)}")
    check(len(b0.get("slots", [])) == 9, f"应有 9 槽: {len(b0.get('slots', []))}")
    for s in b0["slots"]:
        check(s["status"] == "no_data" and s["value"] is None and s["display"] == "无数据",
              f"空库槽应 no_data/无数据: {_short(s)}")
    check(b0["counts"].get("no_data") == 9 and b0["counts"].get("ok") == 0,
          f"空库 counts 不符: {b0.get('counts')}")

    _seed(db)

    b = tools.fleet_cadence_board(DAY)
    check(b.get("ok") is True, f"造数后 board 应 ok: {_short(b)}")
    check(b.get("day") == DAY, f"day 不符: {b.get('day')}")
    check(b["counts"] == {"slots_total": 9, "ok": 9, "no_data": 0}, f"counts 不符: {b['counts']}")
    expected = {
        "topics_picked": 2, "scripts_done": 1, "clips_rendered": 1, "issues_caught": 1,
        "distributions_done": 1, "replies_sent": 1, "leads_found": 1, "metrics_collected": 1,
        "lessons_distilled": 2,
    }
    slots = {s["key"]: s for s in b["slots"]}
    check(list(slots) == SLOT_ORDER, f"槽位顺序不符: {list(slots)}")
    for key, val in expected.items():
        s = slots[key]
        check(s["status"] == "ok" and s["value"] == val and s["display"] == str(val),
              f"{key} 应 {val}: {_short(s)}")
    check(b.get("gate_roles") == ["video-reviewer"], f"board gate_roles 不符: {b.get('gate_roles')}")

    old = tools.fleet_cadence_board(OLD_DAY)
    check(old.get("ok") is True and old.get("day") == OLD_DAY, f"旧日 board 应 ok: {_short(old)}")
    old_slots = {s["key"]: s for s in old["slots"]}
    check(old_slots["topics_picked"]["value"] == 1, f"旧日仅有 i0 命中 topics: {_short(old_slots['topics_picked'])}")
    for key in SLOT_ORDER[1:]:
        check(old_slots[key]["value"] == 0 and old_slots[key]["display"] == "0",
              f"旧日 {key} 应为 0: {_short(old_slots[key])}")


_PROBES = {
    "acc-cvl-fleet-1": probe_fleet_1,
    "acc-cvl-fleet-2": probe_fleet_2,
}


def main(argv):
    if len(argv) != 2:
        print("用法: story_probe_fleet_cadence.py <acc-cvl-* | all>", file=sys.stderr)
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