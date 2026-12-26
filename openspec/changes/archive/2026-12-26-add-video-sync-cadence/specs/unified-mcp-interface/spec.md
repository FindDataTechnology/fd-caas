## MODIFIED Requirements

### Requirement: 内容批量同步工具面（本地）

系统 SHALL 在本地 stdio 工具面提供 `content_sync`（批量采集已发布内容的评论与指标，支持 `if_due_hours`
去重）与 `content_sync_history`（查询同步运行记录与失败摘要）两个工具。两者 MUST 仅本地可用：hosted
形态（`VAAS_HOSTED=1`）MUST NOT 注册，hosted 工具面 MUST 保持 23 个。`mcp-server/tool-surface.json`
的 `content-loop`（level=internal）组 MUST 登记这两个工具。本地 stdio 工具面总数 MUST 从 57 增至 59。

#### Scenario: 本地 stdio 工具面多出批量同步工具

- **WHEN** 本地 stdio 形态列出工具
- **THEN** 含 `content_sync` 与 `content_sync_history`，stdio 工具总数为 59
  （23 hosted + 6 publish + 1 维护 + 29 content-loop + 2 lessons + 2 fetch + 2 edit + 4 reply + 1 review + 1 inbox + 1 replay）

#### Scenario: 托管形态不暴露批量同步工具

- **WHEN** 在 `VAAS_HOSTED=1` 下启动并列出工具
- **THEN** 仍为 23 个，且不含 `content_sync` / `content_sync_history`

#### Scenario: 工具面清单自检通过

- **WHEN** 在 hosted 形态下运行 `mcp-server/scripts/selfcheck_surface.py`
- **THEN** 退出码 0（commercial 集等于 hosted 运行时工具面，internal 组不出现）
