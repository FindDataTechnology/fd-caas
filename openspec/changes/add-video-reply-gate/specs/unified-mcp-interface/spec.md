# unified-mcp-interface (delta)

## ADDED Requirements

### Requirement: 回复闸工具面（本地）

系统 SHALL 在本地 stdio 工具面新增 4 个回复闸工具：`engagement_classify`、`engagement_draft`、
`engagement_reply`、`engagement_record`。这 4 个工具 MUST 仅本地可用：hosted 形态
（`VAAS_HOSTED=1`）MUST NOT 注册它们，hosted 工具面 MUST 保持 23 个不变。
`mcp-server/tool-surface.json` 的 `content-loop`（level=internal）组 MUST 登记它们。
本地 stdio 工具面总数 MUST 从 44 增至 48。

#### Scenario: 本地 stdio 工具面多出 4 个回复闸工具

- **WHEN** 本地 stdio 形态列出工具
- **THEN** 含 `engagement_classify`、`engagement_draft`、`engagement_reply`、`engagement_record`，
  stdio 工具总数为 48（23 hosted + 6 publish + 1 维护 + 8 content-loop + 2 lessons + 2 fetch + 2 edit + 4 reply）

#### Scenario: 托管形态不暴露回复闸工具

- **WHEN** 在 `VAAS_HOSTED=1` 下启动并列出工具
- **THEN** 仍为 23 个，且不含这 4 个工具中的任何一个

#### Scenario: 工具面清单自检通过

- **WHEN** 在 hosted 形态下运行 `mcp-server/scripts/selfcheck_surface.py`
- **THEN** 退出码 0（commercial 集等于 hosted 运行时工具面，internal 组不出现）