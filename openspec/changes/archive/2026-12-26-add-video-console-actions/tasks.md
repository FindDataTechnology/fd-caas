# Tasks: add-video-console-actions

- [x] 1.1 `console_server.py`：会话令牌（`create_console_server(..., token=None)` → `server.console_token`；`/` 注入模板占位符）、5 个 POST 写路由（review / reply/approve / reply/record / platforms/reset / platforms/probe）、令牌门 403、请求体 400、方法/未知路由错误码、核心结果 404 映射
- [x] 1.2 `templates/console/index.html`：`vaas-console-token` meta、notice 提示条、审片/回复/平台健康动作按钮与 `postJSON`/`runAction`；保持零外链
- [x] 2.1 `test_content_loop_console_server.py`：令牌注入、令牌门、审片动作、回复批准/记录（假 transport + 审计）、平台 reset/probe（假 driver）
- [x] 2.2 `test_content_loop_console.py`：模板守卫补动作文案 / 写路由 / 令牌占位符
- [x] 3.1 新增故事探针 `story_probe_console_actions.py`（3 场景）
- [x] 4.1 蓝图 `product-blueprints/caas-video-loop.yaml` 升 v14，新增故事 `us-cvl-console-actions`（3 验收场景）
- [x] 5.1 浏览器实跑页面动作并截整页图；全量 pytest、全部探针、蓝图机检、openspec validate --strict / --specs --strict