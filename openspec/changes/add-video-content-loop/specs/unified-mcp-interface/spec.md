# unified-mcp-interface (delta)

## ADDED Requirements

### Requirement: 内容闭环本地工具面

系统 SHALL 在本地 stdio 工具面注册 8 个内容闭环工具：`content_item_create`、`content_item_get`、
`content_item_list`、`content_item_update`、`engagement_collect`、`engagement_list`、
`metrics_collect`、`metrics_query`。这 8 个工具 MUST 仅本地可用：hosted 形态（`VAAS_HOSTED=1`）
MUST NOT 注册它们，hosted 工具面 MUST 保持 23 个不变。`mcp-server/tool-surface.json` MUST 把
它们登记为 `internal` 级别的新组（`content-loop`）。

#### Scenario: 本地 stdio 工具面多出 8 个内容闭环工具

- **WHEN** 本地 stdio 形态列出工具
- **THEN** 含上述 8 个工具，stdio 工具总数为 38（23 hosted + 6 publish + 1 维护 + 8 content-loop）

#### Scenario: 托管形态不暴露内容闭环工具

- **WHEN** 在 `VAAS_HOSTED=1` 下启动并列出工具
- **THEN** 仍为 23 个，且不含上述 8 个工具中的任何一个

#### Scenario: 工具面清单自检通过

- **WHEN** 在 hosted 形态下运行 `mcp-server/scripts/selfcheck_surface.py`
- **THEN** 退出码 0（commercial 集等于 hosted 运行时工具面，internal 组不出现）