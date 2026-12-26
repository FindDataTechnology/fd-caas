# Tasks: add-video-content-sync

- [x] 1.1 `content_loop/sync.py`：枚举 published-family 内容的分发目标并批量抓评论/指标落库；单条失败不中断；`login_required` / `platform_paused` 平台短路；参数校验与前置错误
- [x] 1.2 `tools/content_loop.py` 新增 `content_sync`；`main.py` 注册（CANONICAL_TOOLS / HOSTED_EXCLUDED）；`tool-surface.json` 登记（stdio 57 → 58，hosted 23）
- [x] 2.1 `console_server.py` 新增 `POST /api/content/sync` 写路由（令牌门 + item/platform/limit/comments/metrics 校验 + 404 映射）
- [x] 2.2 `templates/console/index.html` 头部「采集全部」按钮与汇总提示；footer 说明更新
- [x] 3.1 新增 `test_content_loop_sync.py`；更新控制台服务端/模板守卫/工具面数量测试
- [x] 3.2 新增故事探针 `story_probe_content_sync.py`（3 场景）
- [x] 4.1 蓝图 `product-blueprints/caas-video-loop.yaml` 升 v15，新增 `us-cvl-content-sync`
- [x] 5.1 浏览器实跑「采集全部」并截图；全量 pytest、探针、蓝图机检、openspec validate --strict / --specs --strict