# Design: add-video-content-sync

## 分层与数据流

```
content_sync(content_item_id?, platform?, limit=20, comments=True, metrics=True)   [tools/content_loop.py]
  └─ sync.sync_published(...)                                                      [content_loop/sync.py]
       ├─ 校验参数（limit 1..100、comments/metrics 至少一个、platform 类型）
       ├─ platform 不在抓取平台 → {ok:false, error:"unknown_platform", available}
       ├─ content_item_id 给但查不到 → {ok:false, error:"not_found"}
       ├─ fetchers.fetch_enabled() 假 → {ok:false, error:"fetch_disabled"}
       ├─ list_sync_targets：content_items(status in published/engaging/analyzed/learned)
       │    ⨝ assets(slug) ⨝ distribution(url 非空) → 去重 (item, platform, url)
       └─ 逐目标执行（顺序，不并发）：
            comments → fetchers.fetch_comments(limit) → collect.collect_comments
            metrics  → fetchers.fetch_metrics()       → collect.collect_metrics(source=fetch:<platform>)
          平台出现 login_required / platform_paused → skipped_platforms[platform]，
          同目标剩余 kind 与同平台后续目标只记 skipped，不再触网。

console POST /api/content/sync（X-VAAS-Console-Token）
  → 校验 body（item/platform 可选字符串、limit 1..100、comments/metrics 布尔且至少一个 true；否则 400）
  → tools.content_sync(...) → _send_result：not_found / unknown_platform 404，其余 200 原样返回
  → 模板头部「采集全部」按钮 → runAction 提示「采集完成 · 成功 X/Y…」→ loadAll() 刷新读面
```

## 关键决策

1. **复用抓取层与落库层，不在 sync 里复制规则**：每条目标就是现有
   `fetchers.fetch_*` → `collect.collect_*` 组合；因此 `VAAS_PLATFORM_FETCH` 开关、登录态读取、平台适配器
   profile、`platform_health` 记账/熔断、评论幂等 upsert、指标同日 upsert 全部原样继承。
2. **已发布家族 = attribution 的 `PUBLISHED_STATUSES`**：`published / engaging / analyzed / learned`；
   `idea / scripted / produced / reviewed / confirmed / publishing` 不采（还没发布或尚未确认发布）。
   直接复用 `attribution.PUBLISHED_STATUSES` 避免两套口径。
3. **目标来自 distribution 表而非手工 url**：`content_items.slug ⨝ assets.slug ⨝ distribution`，
   过滤 `url` 非空并按 `(content_item_id, platform, url)` 去重（同 slug 多资产行也不会重复抓）。
   `distribution` 的唯一键含 `recipient`，同平台多账号分发是不同目标，正好都需要抓。
4. **顶层 `ok=true` 表示批次完成，而非全部成功**：批量任务里一条失败不应让调用方以为整批没跑；
   逐目标 `ok`、汇总 `succeeded / failed / skipped` 与 `skipped_platforms` 反映真实结果；
   前置不满足（参数错 / unknown_platform / not_found / fetch_disabled）才 `ok=false`。
5. **短路只针对平台级阻塞**：`login_required` / `platform_paused` 对同平台所有 URL 都成立，标记跳过、避免
   反复触网与反复记 failure；`fetch_failed`（单 URL 页面/接口变化）只影响该目标，继续抓下一条分发。
   kind 级短路：同目标 `comments` 先返回 `login_required`，`metrics` 直接标 skipped，不再读一次 cookie。
6. **计数口径**：`targets == succeeded + failed + skipped`（skipped 为整条目标因平台短路被跳过；是
   failed 之外的单列，不算 succeeded）。`totals.comments` 只汇总成功目标的 `seen/inserted/updated`，失败
   （含 skipped）计入 `failed`；`totals.metrics` 只计 `ok/failed`。
7. **控制台参数**：`limit` 只透传给评论抓取（与 `engagement_fetch` 语义一致）；`comments` / `metrics`
   显式 false 可只同步一种；`item` 接受 id 或 slug；未知 item/平台沿用 `_send_result` 的 404 映射；
   `fetch_disabled` 是业务拒绝 → 200 + 原样 JSON，界面显示错误条。
8. **不新增表/schema/调度器**：同步结果不落审计表（观测沿用 `comment_threads.first_seen_at`、
   `metrics_snapshots.fetched_at/source` 与 `platform_health` 记账）；调度由 fleet 日节奏/控制台负责。

## 测试策略

- `test_content_loop_sync.py`：关闭开关/参数校验/过滤；published 家族枚举 + 幂等 + kind 开关；局部失败
  （metrics 抛错不影响下一 URL）+ `login_required` 短路；`platform_paused` 短路且零 transport 调用；工具注册。
- `test_content_loop_console_server.py`：`/api/content/sync` 令牌门、坏参数 400、未知 item/平台 404、
  platform/item/limit/comments 过滤、fetch_disabled、页面「采集全部」入口。
- `test_content_loop_console.py`：模板守卫加「采集全部」与 `/api/content/sync`（仍零外链）。
- `test_hosted_surface.py` / `test_mcp_server.py` / `test_content_loop_cadence_tool.py`：stdio 58 / hosted 23。
- 故事探针 `story_probe_content_sync.py`：3 场景（批量+幂等+过滤；失败隔离+登录/熔断短路；控制台路由）。
- 浏览器实跑：起本地控制台（演示库 + 假 transport + VAAS_PLATFORM_FETCH=1），点「采集全部」验证提示
  「采集完成 · 成功 X/Y」与周复盘/平台视图刷新并截图。