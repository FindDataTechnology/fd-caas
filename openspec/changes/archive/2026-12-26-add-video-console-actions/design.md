# Design: add-video-console-actions

## 分层与数据流

```
浏览器（templates/console/index.html）
  ├─ 读：GET /api/content/{board,item,weekly,cadence,inbox,platforms}（不变，只读）
  └─ 写：POST /api/content/{review, reply/approve, reply/record, platforms/reset, platforms/probe}
        请求头 X-VAAS-Console-Token（从 <meta name="vaas-console-token"> 读）
              │
console_server._route_post
  1. 路由判别：非写路由 → 已知读路由 405 / 未知 404
  2. 令牌门：hmac.compare_digest(header, server.console_token) → 缺/错 403 {"error":"forbidden"}
  3. 请求体：Content-Length 1..64KB，UTF-8 JSON 对象 → 否则 400 {"error":"invalid_body"}
  4. 必填校验 → 否则 400 {"error":"invalid_body"}
  5. 复用既有核心函数（不复制业务规则）：
       review            → content_loop.review.review_submit
       reply/approve     → tools.content_loop.engagement_reply（审批闸/静音/限流/transport/reply_log）
       reply/record      → tools.content_loop.engagement_record
       platforms/reset   → tools.content_loop.platform_health_reset
       platforms/probe   → tools.content_loop.platform_health(platform, probe=True, url)
  6. 结果映射：核心返回 ok=false 且 error ∈ {not_found, unknown_platform} → 404 + 原样 JSON；
       其余（含业务拒绝 ok=false）→ 200 + 原样 JSON
```

## 关键决策

1. **令牌注入而非配置口令**：`create_console_server(..., token=None)` 缺省用 `secrets.token_urlsafe(18)`
   生成会话令牌，挂在 `server.console_token`；`GET /` 读取模板并把 `__VAAS_CONSOLE_TOKEN__` 替换为
   HTML 转义后的令牌。模板文件本身只含占位符，静态读模板拿不到任何有效令牌；跨站页面同源策略读不到 `/`
   的 HTML，也带不上自定义头（不提供 CORS / OPTIONS 仍 405），因此本地写路由具备基本的 CSRF/误触防护。
2. **只看路由放开 POST**：原有「非 GET → 405」收窄为「已知读路由 POST → 405；写路由 GET → 405；未知路径
   → 404」。`POST /` 仍 405，既有测试与契约不被破坏。
3. **业务错误与传输错误分层**：HTTP 状态只表达传输/路由/鉴权/请求体问题；一旦进入核心函数，返回体与
   MCP 工具完全同构（`{ok, error, ...}`）。仅 `not_found` / `unknown_platform` 映射 404，让前端与脚本按
   状态码即可区分「对象不存在」与「业务拒绝（如 invalid_status / invalid_outcome / quiet_hours）」。
4. **默认操作人**：控制台写动作在 body 未给 `reviewer` / `approved_by` / `by` 时默认 `"operator"`，审计
   记录可区分人工在控制台拍板与 agent/工具调用；显式传入则原样透传。
5. **复用闸口不绕闸**：回复批准仍走 `engagement_reply` 的审批闸/静音时段/限流/`platform_health` 熔断门/
   `reply_send` transport；平台探针仍走登录态门与 `record_probe_result`/`record_failure` 状态机。控制台
   只做本地入口，不复制任何判定。
6. **模板交互**：新增 `notice` 提示条、`.actions` / `.pf-actions` 按钮样式；`postJSON` 统一带令牌头；
   `runAction` 在 `ok=false` 时把 error + message/hint 显示到错误条，成功后刷新全部读面并保留当前详情；
   「打回」用 `window.prompt` 收集必填 issues（空则不发请求）。模板仍零外链（不含 `http://` / `https://`）。
7. **不新增 MCP 工具 / 不改 schema**：工具面保持 stdio 57 / hosted 23；`reply_log`、`platform_health`、
   `content_items.review` 等既有表/字段直接承接动作结果。

## 测试策略

- `test_content_loop_console_server.py`：首页令牌注入、令牌门（缺/错/坏体/缺字段）、方法/未知路由错误码、
  审片打回→通过→重复→未知、回复批准（假 transport 入参与落库 + `reply_log` sent 审计）→记录 ignored/
  invalid_outcome/未知、平台 paused→reset→假探针成功→未知平台。
- `test_content_loop_console.py`：模板守卫补动作文案、5 条写路由与令牌占位符；离线零外链不变。
- 蓝图探针 `story_probe_console_actions.py`：3 场景，覆盖令牌门 + 审片、回复批准/记录、平台复位/探针。
- 浏览器实跑：起本地控制台（演示库 + 假 transport/探针 driver），Playwright 点按钮验证页面动作成功并
  截整页图 `video-content-console-actions.png`。