## MODIFIED Requirements

### Requirement: 指标读面工具（本地）

系统 SHALL 在本地 stdio 工具面提供 3 个只读指标工具：`metric_dictionary`、`metrics_weekly_review` 与
`metrics_scorecard`；三者 MUST 仅本地可用，hosted 形态（`VAAS_HOSTED=1`）MUST NOT 注册且保持 23 个。
`mcp-server/tool-surface.json` 的 `content-loop` 组 MUST 登记三者。本地 stdio 工具面总数 MUST 为 60
（content-loop 30）。`metric_dictionary()` MUST 返回指标字典；带 `anchor` 的两个工具合法时 MUST 返回
`{ok: true, **读面}`，非法 anchor MUST 返回 `{ok: false, error: "invalid_day"}`。

#### Scenario: 本地 stdio 工具面多出两个指标工具

- **WHEN** 本地 stdio 形态列出工具
- **THEN** 含 `metric_dictionary`、`metrics_weekly_review` 与 `metrics_scorecard`，stdio 工具总数为 60
  （23 hosted + 6 publish + 1 维护 + 30 content-loop）

#### Scenario: 托管形态不暴露指标工具

- **WHEN** 在 `VAAS_HOSTED=1` 下启动并列出工具
- **THEN** 仍为 23 个，且不含 `metric_dictionary` / `metrics_weekly_review` / `metrics_scorecard`

#### Scenario: 工具面清单自检通过

- **WHEN** 在 hosted 形态下运行 `mcp-server/scripts/selfcheck_surface.py`
- **THEN** 退出码 0（commercial 集等于 hosted 运行时工具面，internal 组不出现）
