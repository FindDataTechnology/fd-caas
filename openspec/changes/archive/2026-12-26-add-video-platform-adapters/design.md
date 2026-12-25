# Design: add-video-platform-adapters

## 分层与数据流

```
scripts/policy/platform-adapters.json   ← 唯一平台差异源（人工维护；改完跑探针验证）
        │  VAAS_PLATFORM_ADAPTERS 可覆盖
        ▼
content_loop/platform_adapters.py       ← load_config / platforms / account_files / get_profile / circuit_threshold
        ├──▶ fetchers.py                 ← 账号文件、comment_api / metrics_api 匹配串
        └──▶ reply_send.py               ← PLATFORM_PROFILES（选择器、reply_api）

db: platform_health 表（一平台一行）
        ▲ record_success / record_failure / reset / set_probe_result
        │
content_loop/platform_health.py
        ├─ cookie_status()                 ← 读 account.json cookies.expires
        ├─ is_paused(platform)             ← fetchers._fetch / reply_send.send_reply 前置门
        ├─ run_probe(platform, url=None)   ← 干跑探针（可注入 driver；只定位不发送）
        ├─ build_board() / build_entry()   ← platform_health 工具 & /api/content/platforms
        └─ reset(platform, by)
```

## 关键决策

1. **profile JSON 形状**：沿用 `reply-policy.json` 惯例放 `scripts/policy/`，字段名与
   `reply_send.PLATFORM_PROFILES` 兼容（`comment_api` 等从字符串升级为列表以容纳多个接口匹配串）。
   `version` / `updated_at` / 每平台 `last_verified_at` 作为人工维护元数据；loader 合并内置默认（缺
   `circuit` 也能跑），坏 JSON / 缺平台 / 缺必填键 → `ok=false` + `error`，仍回退默认继续提供服务。
2. **熔断状态机**：`healthy → degraded`（有失败未达阈值）`→ paused`（达阈值）；`paused → healthy` 只能由
   成功调用 / 探针成功 / `platform_health_reset` 触发。熔断检查必须在读 cookie / 调 transport / 启浏览器之前，
   避免持续撞登录失效或风控。`platform_paused` 错误沿用现有结构化错误约定，附 `reason` 与 `hint`。
3. **记账容错**：健康记账是旁路遥测，任何 DB 异常都吞掉（`_safe` 包装），不得让抓取/回复主路径因健康表写入
   失败而失败；`init_schema` 幂等建表，旧库自动补表。
4. **失败分类**：`login_required`（cookie 缺失/过期）、`api_changed`（打开作品页后未截到评论接口响应）、
   `dom_changed`（截到接口但首条评论节点 / 回复按钮 / 回复输入框定位或点击失败）、`probe_failed`（其他异常）。
   `missing_post_url` / `unknown_platform` 属于调用方参数问题，不计入连续失败。
5. **干跑探针不发送**：探针复用 `reply_send` 的内部 helper（`attach_capture`、`extract_comment_entries`、
   `_locate_comment_node`、`_click_reply_trigger`、`_find_reply_input`、`_pick_page_input`），流程停在
   「输入框已定位」，绝不键入文本、不点发送。探针 driver 可注入（`set_probe_driver`），便于单测与 CI。
6. **cookie 过期口径**：account.json cookies 里 `expires` 为 -1/0 视为会话 cookie；有正 expiry 时
   `expires_at = max(正 expiry)`（最晚到期时间），全部正 expiry 都已过期才判 `expired=true`（避免无关追踪
   cookie 造成误报）；24h 内到期给 `expiring_within_24h=true` 预警。缺文件/空 cookies → `ok=false` +
   hint 指向 fd-vaas-login 登录门户。
7. **工具面**：`platform_health(platform=None, probe=False, url=None)` 与
   `platform_health_reset(platform, by=None)` 均为本地 stdio 内部工具（hosted 不注册，保持 23；
   stdio 55 → 57）。模块在 `tools/content_loop.py` 中以别名导入避免与工具函数同名遮蔽。
8. **控制台**：`/api/content/platforms` 直接调用 `platform_health.build_board()`；模板新增「平台健康」
   区块（状态 chip、cookie 状态、连续失败、适配器版本、提示），随 `loadAll()` 刷新。

## 测试策略

- 单测：`test_content_loop_platform_adapters.py`（默认/覆盖/坏配置）、`test_content_loop_platform_health.py`
  （cookie 过期口径、熔断状态机、probe 成功/分类失败/无 cookie/无 url、fetch 与 reply 熔断门）、
  `test_content_loop_console_server.py` 新路由、`test_hosted_surface.py`/`test_mcp_server.py` 工具面 57。
- 蓝图探针 `story_probe_platform_adapters.py`：3 场景（profile 外置与读面、熔断与 reset、干跑探针分类）。
- 真实平台探针仍依赖 cookies 与网络，在 CI 用假 driver 验证链路；真实发送/抓取由本地带 cookie 环境跑
  `platform_health(probe=True)` 复核。