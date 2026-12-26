#!/usr/bin/env python3
"""舰队日节奏同步脚本：批量采集已发布内容评论与指标（add-video-sync-cadence）。

用法（VAAS_PLATFORM_FETCH=1 且平台 cookies 就绪时执行）：
  mcp-server/.venv/bin/python mcp-server/scripts/content_sync_daily.py --if-due-hours 6
  mcp-server/.venv/bin/python mcp-server/scripts/content_sync_daily.py --db data/vaas.db --platform xiaohongshu
输出 JSON（result）到 stdout；ok=true 退出码 0（含 not_due 跳过），否则 1。
"""

import sys
from pathlib import Path

MCP_DIR = Path(__file__).resolve().parents[1]
if str(MCP_DIR) not in sys.path:
    sys.path.insert(0, str(MCP_DIR))

from mcp_server.content_loop.daily_sync import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
