#!/usr/bin/env python3
"""故事探针：add-video-review-gate 的 2 条场景（M7 审片闸）。

  acc-cvl-review-1   审片结论可落可读：passed=true → reviewed；passed=false 带 issues → 仍 produced
  acc-cvl-review-2   分发闸：produced 时 publish_record 被拒（零副作用）；过审后放行并落 1 行分发

用法：
  mcp-server/.venv/bin/python mcp-server/scripts/story_probe_review_gate.py <scenario-id | all>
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

_BOOT = Path(tempfile.mkdtemp(prefix="probe-review-gate-boot-"))
os.environ["VAAS_DB_PATH"] = str(_BOOT / "vaas.db")

from mcp_server.db import database, insert_asset  # noqa: E402
from mcp_server.tools import content_loop as tools  # noqa: E402
from mcp_server.tools.publish import publish_record  # noqa: E402

SCENARIOS = ("acc-cvl-review-1", "acc-cvl-review-2")

ALL_TRUE = {"copyright": True, "captions": True, "claims": True, "platform_policy": True}
XHS_URL = "https://www.xiaohongshu.com/explore/probe-review"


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


def _rows(db, sql, args=()):
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def make_produced(slug):
    item = tools.content_item_create(title="审片探针", slug=slug)
    s1 = tools.content_item_update(item["id"], status="scripted")
    check(s1.get("status") == "scripted", f"推 scripted 失败：{_short(s1)}")
    s2 = tools.content_item_update(item["id"], status="produced")
    check(s2.get("status") == "produced", f"推 produced 失败：{_short(s2)}")
    return item["id"], slug


def probe_review_1(tmp):
    """acc-cvl-review-1：passed=true 进 reviewed 可读；passed=false 必须带 issues 且留在 produced。"""
    _fresh(tmp)
    id_a, _ = make_produced("probe-review-a")
    out_a = tools.review_submit(id_a, passed=True, checks=dict(ALL_TRUE), reviewer="probe")
    check(out_a.get("ok") is True and out_a.get("passed") is True and out_a.get("status") == "reviewed",
          f"A 审片应 ok/passed/reviewed，实际 {_short(out_a)}")
    got_a = tools.content_item_get(id_a)
    check(got_a.get("status") == "reviewed"
          and (got_a.get("review") or {}).get("passed") is True,
          f"A get 应 reviewed 且 review.passed=true，实际 {_short({k: got_a.get(k) for k in ('status', 'review')})}")

    id_b, _ = make_produced("probe-review-b")
    out_b = tools.review_submit(
        id_b, passed=False,
        issues=["字幕有错别字", "第 3 秒素材版权存疑"], reviewer="probe",
    )
    check(out_b.get("ok") is True and out_b.get("passed") is False and out_b.get("status") == "produced",
          f"B 审片应 ok/passed=false/produced，实际 {_short(out_b)}")
    got_b = tools.content_item_get(id_b)
    review_b = got_b.get("review") or {}
    check(got_b.get("status") == "produced", f"B 状态应仍 produced，实际 {got_b.get('status')!r}")
    check(review_b.get("passed") is False, f"B review.passed 应 false，实际 {_short(review_b)}")
    check(len(review_b.get("issues") or []) == 2,
          f"B review.issues 应 2 条，实际 {_short(review_b.get('issues'))}")


def probe_review_2(tmp):
    """acc-cvl-review-2：未过审 publish_record 被拒且零副作用；过审后放行。"""
    db = _fresh(tmp)
    id_c, slug = make_produced("probe-review-gate")
    insert_asset(type="video", slug=slug, stage="rendered")

    raised = None
    try:
        publish_record(slug, "xiaohongshu", url=XHS_URL)
    except ValueError as exc:
        raised = str(exc)
    check(raised is not None, "未过审片闸 publish_record 应抛 ValueError，但没抛")
    check("produced" in raised and "需先过审片闸" in raised,
          f"拦截文案应含 produced 与「需先过审片闸」，实际 {raised!r}")
    n0 = _rows(db, "SELECT COUNT(*) AS c FROM distribution d JOIN assets a ON a.id=d.asset_id"
                    " WHERE a.slug=?", (slug,))[0]["c"]
    check(n0 == 0, f"被拒后 distribution 应 0 行，实际 {n0}")

    rv = tools.review_submit(id_c, passed=True, checks=dict(ALL_TRUE), reviewer="probe")
    check(rv.get("ok") is True, f"过审应 ok，实际 {_short(rv)}")

    rec = publish_record(slug, "xiaohongshu", url=XHS_URL)
    check(rec.get("status") == "uploaded",
          f"过审后 publish_record 应返回 status=uploaded，实际 {_short(rec)}")
    n1 = _rows(db, "SELECT COUNT(*) AS c FROM distribution d JOIN assets a ON a.id=d.asset_id"
                    " WHERE a.slug=?", (slug,))[0]["c"]
    check(n1 == 1, f"过审后 distribution 应 1 行，实际 {n1}")


_PROBES = {
    "acc-cvl-review-1": probe_review_1,
    "acc-cvl-review-2": probe_review_2,
}


def main(argv):
    if len(argv) != 2:
        print("用法: story_probe_review_gate.py <acc-cvl-* | all>", file=sys.stderr)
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