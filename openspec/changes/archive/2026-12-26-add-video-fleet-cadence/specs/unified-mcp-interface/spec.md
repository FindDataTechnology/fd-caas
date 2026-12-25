# unified-mcp-interface (delta)

## ADDED Requirements

### Requirement: 舰队节奏工具面（本地）

系统 SHALL 在本地 stdio 工具面新增 2 个只读工具：`fleet_cadence_contract` 与 `fleet_cadence_board`。
两个工具 MUST 仅本地可用：hosted 形态（`VAAS_HOSTED=1`）MUST NOT 注册它们，hosted 工具面 MUST 保持 23 个
不变。`mcp-server/tool-surface.json` 的 `content-loop`（level=internal）组 MUST 登记这两个工具。本地 stdio
工具面总数 MUST 从 51 增至 53。

#### Scenario: 本地 stdio 工具面多出两个舰队节奏工具

- **WHEN** 本地 stdio 形态列出工具
- **THEN** 含 `fleet_cadence_contract` 与 `fleet_cadence_board`，stdio 工具总数为 53
  （23 hosted + 6 publish + 1 维护 + 10 content-loop + 2 lessons + 2 fetch + 2 edit + 4 reply + 1 review + 1 inbox + 1 replay）

#### Scenario: 托管形态不暴露舰队节奏工具

- **WHEN** 在 `VAAS_HOSTED=1` 下启动并列出工具
- **THEN** 仍为 23 个，且不含 `fleet_cadence_contract` / `fleet_cadence_board`

#### Scenario: 工具面清单自检通过

- **WHEN** 在 hosted 形态下运行 `mcp-server/scripts/selfcheck_surface.py`
- **THEN** 退出码 0（commercial 集等于 hosted 运行时工具面，internal 组不出现）