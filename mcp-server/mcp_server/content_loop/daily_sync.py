"""舰队日节奏同步入口（add-video-sync-cadence）。

把 content_sync 接进每日值守：cron / 舰队岗位可以直接调用
`python -m mcp_server.content_loop.daily_sync --if-due-hours 6`
（或脚本 `mcp-server/scripts/content_sync_daily.py`）：

- 读 VAAS_PLATFORM_FETCH（与 content_sync 同开关，默认关闭 → fetch_disabled，退出码 1）
- 枚举 published/engaging/analyzed/learned 内容的分发，批量抓评论与指标落库，并写一条
  sync_runs（trigger="cli"）；结果 JSON 打到 stdout，ok=true 退出码 0，否则 1。
- `--if-due-hours N`：最近 N 小时内已有「全部成功」同步（targets>0 / failed=0 / skipped=0）时
  直接返回 {ok:true, not_due:true, reason:"already_synced"} 退出码 0，不触网、不记新行；
  让日节奏里多个时刻（如 13:00 与 19:00）重复触发不会重复抓。
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from ..db import database
from . import sync


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m mcp_server.content_loop.daily_sync",
        description="舰队日节奏同步入口：批量采集已发布内容评论与指标（可 if-due-hours 去重）",
    )
    parser.add_argument("--db", default=None, help="VAAS sqlite 路径（默认 VAAS_DB_PATH / data/vaas.db）")
    parser.add_argument("--item", default=None, help="只同步指定 content_item（id 或 slug）")
    parser.add_argument("--platform", default=None, help="只同步指定平台（如 xiaohongshu / douyin）")
    parser.add_argument("--limit", type=int, default=20, help="评论抓取条数 1..100（默认 20）")
    parser.add_argument("--comments", action=argparse.BooleanOptionalAction, default=True,
                        help="抓评论（--no-comments 可关闭）")
    parser.add_argument("--metrics", action=argparse.BooleanOptionalAction, default=True,
                        help="抓指标（--no-metrics 可关闭）")
    parser.add_argument("--if-due-hours", type=int, default=None,
                        help="最近 N 小时内有全部成功同步则跳过（1..168）")
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.db:
        db_path = Path(args.db)
        os.environ["VAAS_DB_PATH"] = str(db_path)
        database.DB_PATH = db_path
    database.init_schema()
    try:
        out = sync.sync_published(
            content_item_id=args.item,
            platform=args.platform,
            limit=args.limit,
            comments=args.comments,
            metrics=args.metrics,
            if_due_hours=args.if_due_hours,
            trigger="cli",
        )
    except sync.SyncError as exc:
        out = {"ok": False, "error": str(exc)}
    print(json.dumps(out, ensure_ascii=False))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
