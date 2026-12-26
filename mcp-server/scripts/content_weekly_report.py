#!/usr/bin/env python3
"""舰队日节奏周报脚本：生成并落库自然周周报（add-video-weekly-report）。

舰队日节奏可每日调用：每个完整自然周只落一期周报（同周幂等），下一周自动产出新一期。
  mcp-server/.venv/bin/python mcp-server/scripts/content_weekly_report.py
  mcp-server/.venv/bin/python mcp-server/scripts/content_weekly_report.py --db data/vaas.db --anchor 2026-12-27
  mcp-server/.venv/bin/python mcp-server/scripts/content_weekly_report.py --force --weeks 6
输出 JSON（含 report.markdown）到 stdout；ok=true 退出码 0（含 not_due 跳过），否则 1。
"""

import sys
from pathlib import Path

MCP_DIR = Path(__file__).resolve().parents[1]
if str(MCP_DIR) not in sys.path:
    sys.path.insert(0, str(MCP_DIR))

from mcp_server.content_loop.weekly_report import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())