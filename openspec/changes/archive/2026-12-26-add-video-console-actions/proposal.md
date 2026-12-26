---
lane: deep
stories: [us-cvl-console-actions]
---

# Proposal: add-video-console-actions

## Why

M12 视频内容控制台目前是**只读**窗口：闸口待办（待审片 / 待审回复 / 已升级线索）与平台健康卡片只能看，
真要「拍板」还得切到 MCP 工具或命令行（`review_submit` / `engagement_reply` / `engagement_record` /
`platform_health_reset` / `platform_health(probe=True)`）。运营者每天面对的是同一个本地页面，断在
「看见待办 → 切工具 → 手动拼参数」这一段，管理动作没有落在窗口里。

本 change 给控制台加**本地管理动作面**：页面按钮直接复用既有闸口与核心函数，动作立刻反映到台账与读面：

- **审片动作**：`POST /api/content/review` → `review_submit`（通过推进 `reviewed`；打回必须带 issues，
  状态保持 `produced`）。
- **回复审批**：`POST /api/content/reply/approve` → `engagement_reply`（审批人 `operator`；仍过回复闸的
  静音时段 / 限流 / 真实 transport / 熔断门，并写 `reply_log` 审计）。
- **回复记录**：`POST /api/content/reply/record` → `engagement_record`（`ignored` / `escalated` / `replied`）。
- **平台管理**：`POST /api/content/platforms/reset` → `platform_health_reset`；
  `POST /api/content/platforms/probe` → `platform_health(probe=True)`（干跑探针，不输入不发送）。
- **本地令牌门**：写路由必须带 `X-VAAS-Console-Token`。服务创建时生成（或测试传入）会话令牌挂
  `server.console_token`，`/` 把模板占位符 `__VAAS_CONSOLE_TOKEN__` 替换进 `<meta name="vaas-console-token">`；
  缺/错令牌 403 `{"error":"forbidden"}`。不提供 CORS，默认只绑定 `127.0.0.1`。
- **模板按钮**：闸口待办（待审片「通过审片 / 打回」、待审回复「批准发送 / 忽略 / 升级」）、详情审片结论
  （produced 时「通过审片 / 打回」）、平台健康卡片（「干跑探针」、有失败/熔断时「解除熔断」），动作后统一
  刷新读面并提示结果。
- **不新增 MCP 工具、不改 schema**。

## What Changes

- `console_server.py`：会话令牌（`create_console_server(..., token=None)` → `server.console_token`，`/` 注入模板
  占位符）+ 5 个 POST 写路由（review / reply/approve / reply/record / platforms/reset / platforms/probe），
  令牌门 403、请求体 400、读路由 POST 405、未知路径 404、`not_found` / `unknown_platform` 404 映射；
- `templates/console/index.html`：令牌 meta、提示条与审片/回复/平台健康动作按钮（零外链）；
- 单测、模板守卫用例、故事探针 `story_probe_console_actions.py`（3 场景）、蓝图 v14；
- 控制台单页浏览器实测（令牌注入 + 审片/回复/平台动作）并截图。

## Non-Goals

- 不做远端可访问的管理面板 / 多用户鉴权 / 角色权限（仍是本机单人运营窗口；令牌只防跨站/误触）。
- 不把发布确认闸搬进控制台：`confirmed` 之后的发布仍需走既有 `publish_*` 确认闸。
- 不新增平台或修改适配器 profile（沿用 `add-video-platform-adapters` 的 `platform-adapters.json`）。
- 不让 GET 读路由产生任何写副作用（只读约束对读面保持不变）。