---
lane: deep
stories: [us-cvl-content-console]
---

# Proposal: add-video-content-console

## Why

蓝图 `caas-video-loop` 在 M11 之后 11 条故事全部 ready 并各自挂 change，但「内容在哪里看」这一环是空的：

1. **M1–M11 全是 MCP 读面，没有一个给人看的窗口**。`inbox_list` / `content_item_timeline` /
   `fleet_cadence_board` / `metrics_weekly_review` / `content_item_list` 都只能在对话或脚本里逐条调；
   运营者想「一眼看全台账、哪条卡在闸口、成片长什么样、这周数据怎样」只能翻 sqlite。
2. **产物查看只有目录扫描，没有台账**。仓里唯一的看板是 `.agents/skills/fd-vaas-dashboard`
   （`/dashboard`，`scripts/dashboard.py`，端口 8765）：纯扫 `downloads/` 目录按 `category/project`
   列文件——不读 `content_items`（没有状态机 / 审片结论 / 分发链接 / 评论 / 指标 / 复盘），不显示闸口待办，
   也不显示任何指标。成片只能点链接新开，不是页面内播放器。
3. **facet 的通用「成果」页不能替代**：它是通用的资源库（搜索 / 分组 / 预览抽屉），预览类型只覆盖
   image/pdf/text/markdown/csv/html/docx，**不含视频**；也没有内容台账状态、审片闸、互动指标与周复盘。

用户 2026-12-26：「生成产物的查看和管理的窗口有吗」→ 追问「做吧」。

本 change 是 decision_program 的第 12 个里程碑（M12，视频内容窗口）：在 fd-caas 落一个**台账驱动的只读
内容控制台**（单页 HTML 窗口 + 只读 JSON 读面 + 只读 HTTP 服务），把 M1–M11 的读面串成一屏，让
`us-cvl-content-console` 的 5 条验收有可跑、可探针复现的判据。

不做的事：不新建表 / 不改 schema（零迁移）；不写任何表；不联网；不新增 MCP 工具（`content_item_list` /
`inbox_list` / `content_item_timeline` / `metrics_weekly_review` 已覆盖读面，stdio 维持 55）；不嵌 facet
（facet pack dashboard 是 sandbox opaque-origin 静态页、需自带外部读端点，跨仓会引入跨仓 gate，本 change
先 fd-caas 自包含）；不做写动作（审片批准 / 回复审批 / 状态推进仍走 M6/M7 的强闸 MCP 工具，窗口只读并给出
每条的待办提示）；不改动既有 `fd-vaas-dashboard`（保留 `/dashboard` 文件扫描看板）；不做登录 / 权限。

## What Changes

1. **新模块 `mcp-server/mcp_server/content_loop/console.py`**（只读读面编排）：
   - 常量：`CONSOLE_VERSION = 1`、`DEFAULT_LIMIT = 50`、`MAX_LIMIT = 200`、`STATUS_LABELS`（10 个状态的中文
     标签）、`PENDING_BY_STATUS = {"produced": "review", "reviewed": "confirm"}`。
   - `normalize_limit(limit) -> int`：`None` → 50；`1..200` 原样；`>200` → 200；其他（bool / 非整数 / <1）
     → `ValueError("invalid_limit")`。
   - `content_board(status=None, q=None, limit=DEFAULT_LIMIT) -> dict`：
     `{version, generated_at, items, total, counts_by_status, available}`；`items` 按 `updated_at DESC, id ASC`，
     每行 `{id, slug, title, status, status_label, campaign, platforms, pending, updated_at}`；`counts_by_status`
     为全台账按 `CONTENT_STATUSES` 计数（不受过滤影响）；`status` 精确过滤、`q` 对 `title`/`slug` 不区分大小写
     子串；`total` 是过滤后总数（limit 只截 items）；空库或表缺失 → `items == []` / `total == 0` /
     `counts_by_status` 全 0 / `available == False`，不抛错。
   - `content_item_view(item_id_or_slug) -> dict`：`{item, review, distributions, clips, comments, metrics,
     lessons, timeline}`——`item` 来自 M1 `store.get_item`（含 `distributions`）；`clips` 读 `assets`
     同 slug 的成片行并算出 `media_url`（`/media/<downloads_root 下相对路径>`）/ `playable`；`comments` 只读
     `comment_threads` / `comment_messages` 计数与 `by_status`；`metrics` 每平台取 `fetched_at` 最新一条快照，
     `status == "ok"` 时附 `derive_effect_metrics()` 的五率与 `engagement_rate`；`lessons` 为 kind=`lesson`
     的 `content_notes`；`timeline` 直接复用 M9 `replay.build_timeline`；未知 id → `ValueError("not_found")`；
     空链不抛错（各段为空）。
2. **新模块 `mcp-server/mcp_server/content_loop/console_server.py`**（Python 标准库 `http.server` 只读服务）：
   - `create_console_server(db_path=None, downloads_root=None, host="127.0.0.1", port=8766)` →
     `ThreadingHTTPServer` 子类（`daemon_threads = True`，`.server_address` 可取实际端口；`port=0` 由 OS 分配）；
     传 `db_path` 时同步 `os.environ["VAAS_DB_PATH"]` 与 `mcp_server.db.database.DB_PATH`；`downloads_root`
     缺省 `VAAS_ROOT / "downloads"`（`VAAS_DOWNLOADS_DIR` 可覆盖）。
   - 路由（全 GET）：`/`（内联单页 HTML）、`/api/content/board`、`/api/content/item/<id_or_slug>`、
     `/api/content/weekly?anchor=`、`/api/content/inbox?limit=`、`/media/<relpath>`；未知路径 / 未知 id 404
     `{"error":"not_found"}`；非法 anchor 400 `{"error":"invalid_day"}`；`/media` 越界（`..` 段或 realpath 不在
     `downloads_root` 内）403 `{"error":"forbidden"}`；非 GET → 405 `{"error":"method_not_allowed"}`；所有响应
     `Cache-Control: no-store`。
   - `python -m mcp_server.content_loop.console_server [--host H] [--port 8766] [--db PATH] [--downloads DIR]`
     可直接起窗口（`main()` 打印 URL 并 `serve_forever()`）。
3. **单页窗口 `mcp-server/mcp_server/templates/console/index.html`**（内联 CSS/JS，零外部资源）：
   - 标题「视频内容控制台」；顶部状态计数条 + 闸口待办四组（待审片 / 待确认发布 / 待审回复 / 已升级线索）
     + 本周复盘卡（周区间、九槽：有数显示数值、无数显示「无数据」、平台效果中位数）；
   - 台账列表（搜索框 + 状态筛选 + 刷新）：每行标题 / 状态徽章 / slug / 平台 / 待办徽章 / 更新时间；
   - 点开详情：成片 `<video controls preload="metadata">`（多条成片逐个可播）、审片结论、分发记录（链接）、
     指标（views / likes / comments / collects / shares + 互动率）、评论与回复计数、lessons、时间线；
   - 空库态「还没有内容台账数据」；只读说明（拍板动作走 MCP 工具 `review_submit` 等）。
   - `mcp-server/pyproject.toml` 的 `[tool.setuptools.package-data]` 增 `"templates/console/*.html"`。
4. **测试**：
   - `tests/test_content_loop_console.py`：`content_board`（空库 / 缺表 / 排序 / status / q / limit / pending /
     platforms / counts / 非法 limit）、`content_item_view`（详情各段 / id 与 slug 等价 / 空链 / not_found /
     clips 的 media_url 与越界不可播放 / 最新快照与 engagement_rate / 非 ok 快照）、只读（前后行数不变）、
     模板存在与「无外链」守卫、package-data 声明。
   - `tests/test_content_loop_console_server.py`：起真服务（`port=0`，后台线程）→ `/` 200 与页面内容、
     board / item / weekly / inbox 200 且口径一致、404 / 400 / 405、`/media` 200（字节与 Content-Type /
     Content-Length）、`..` 与 `%2e%2e` 越界 403、缺失文件 404、只读（前后行数不变）、`server_address` 端口非 0。
5. **故事探针 `mcp-server/scripts/story_probe_console.py`**（卡 1.3，终端 implement 卡）：承接
   `acc-cvl-console-1`..`acc-cvl-console-5` 五条场景证据（临时 `VAAS_DB_PATH` + 真实 HTTP 服务）。

## 里程碑

decision_program 第 12 个里程碑（M12，视频内容窗口），叠在 M11（`drive/add-video-metrics-system` @
`8ddf2d6b`）之上。至此 `caas-video-loop` 蓝图 v11 共 12 条故事全部 `ready` 并各自挂 change（M1–M12）。