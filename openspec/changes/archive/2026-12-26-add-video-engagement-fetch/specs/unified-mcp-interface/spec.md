# unified-mcp-interface (delta)

## ADDED Requirements

### Requirement: 抓取工具面（本地）

系统 SHALL 在本地 stdio 工具面新增 2 个抓取工具：`engagement_fetch`、`metrics_fetch`。
这 2 个工具 MUST 仅本地可用：hosted 形态（`VAAS_HOSTED=1`）MUST NOT 注册它们，hosted 工具面
MUST 保持 23 个不变。`mcp-server/tool-surface.json` 的 `content-loop`（level=internal）组 MUST
登记它们。本地 stdio 工具面总数 MUST 从 40 增至 42。

#### Scenario: 本地 stdio 工具面多出 2 个抓取工具

- **WHEN** 本地 stdio 形态列出工具
- **THEN** 含 `engagement_fetch` 与 `metrics_fetch`，stdio 工具总数为 42
  （23 hosted + 6 publish + 1 维护 + 8 content-loop + 2 lessons + 2 fetch）

#### Scenario: 托管形态不暴露抓取工具

- **WHEN** 在 `VAAS_HOSTED=1` 下启动并列出工具
- **THEN** 仍为 23 个，且不含 `engagement_fetch` / `metrics_fetch`

#### Scenario: 工具面清单自检通过

- **WHEN** 在 hosted 形态下运行 `mcp-server/scripts/selfcheck_surface.py`
- **THEN** 退出码 0（commercial 集等于 hosted 运行时工具面，internal 组不出现）