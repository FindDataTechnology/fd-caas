# unified-mcp-interface (delta)

## ADDED Requirements

### Requirement: 指标读面工具（本地）

系统 SHALL 在本地 stdio 工具面新增 2 个只读工具：`metric_dictionary` 与 `metrics_weekly_review`。
两个工具 MUST 仅本地可用：hosted 形态（`VAAS_HOSTED=1`）MUST NOT 注册它们，hosted 工具面 MUST 保持 23 个
不变。`mcp-server/tool-surface.json` 的 `content-loop`（level=internal）组 MUST 登记这两个工具。本地 stdio
工具面总数 MUST 从 53 增至 55（在 M10 的 53 之后）。`metric_dictionary()` MUST 返回
`{ok: true, **metric_dictionary}`；`metrics_weekly_review(anchor)` 合法时 MUST 返回
`{ok: true, **weekly_review}`，非法 anchor MUST 返回 `{ok: false, error: "invalid_day"}`。

#### Scenario: 本地 stdio 工具面多出两个指标工具

- **WHEN** 本地 stdio 形态列出工具
- **THEN** 含 `metric_dictionary` 与 `metrics_weekly_review`，stdio 工具总数为 55（在 M10 的 53 之后再 +2）

#### Scenario: 托管形态不暴露指标工具

- **WHEN** 在 `VAAS_HOSTED=1` 下启动并列出工具
- **THEN** 仍为 23 个，且不含 `metric_dictionary` / `metrics_weekly_review`

#### Scenario: 工具面清单自检通过

- **WHEN** 在 hosted 形态下运行 `mcp-server/scripts/selfcheck_surface.py`
- **THEN** 退出码 0（commercial 集等于 hosted 运行时工具面，internal 组不出现）