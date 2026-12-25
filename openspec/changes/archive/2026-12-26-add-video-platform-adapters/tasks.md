# Tasks: add-video-platform-adapters

- [x] 1.1 新增 `scripts/policy/platform-adapters.json`（version/circuit/platforms 两平台段）
- [x] 1.2 新增 `content_loop/platform_adapters.py`：`load_config`（环境变量覆盖、坏配置回退默认）、`get_profile`、`platforms`、`account_files`、`circuit_threshold`
- [x] 2.1 `content_loop/fetchers.py` 改为从 profile 派生 `FETCH_PLATFORMS` / `ACCOUNT_FILES` / 接口匹配串
- [x] 2.2 `content_loop/reply_send.py` 改为从 profile 派生 `PLATFORM_PROFILES` / `SUPPORTED_PLATFORMS`
- [x] 3.1 `db/database.py` 新增幂等表 `platform_health`
- [x] 3.2 新增 `content_loop/platform_health.py`：cookie 过期检查、熔断状态机、记账、reset、干跑探针、board 读面
- [x] 3.3 `fetchers._fetch` 接入熔断前置门与成功/失败记账
- [x] 3.4 `reply_send.send_reply` 接入熔断前置门与成功/失败记账
- [x] 4.1 `tools/content_loop.py` 新增 `platform_health` / `platform_health_reset`
- [x] 4.2 `main.py`、`mcp-server/tool-surface.json` 登记（hosted 不注册；stdio 55 → 57）
- [x] 5.1 `console_server.py` 新增 `/api/content/platforms`；模板 `index.html` 新增「平台健康」面板
- [x] 6.1 新增单测 `test_content_loop_platform_adapters.py`、`test_content_loop_platform_health.py`，更新工具面与 console 测试
- [x] 6.2 新增蓝图探针 `story_probe_platform_adapters.py`（3 场景）
- [x] 7.1 蓝图 `product-blueprints/caas-video-loop.yaml` 升 v13，新增故事 `us-cvl-platform-health`（3 验收场景）
- [x] 7.2 全量 pytest、全部探针、selfcheck_surface、openspec validate、蓝图机检