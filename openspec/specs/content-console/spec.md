# content-console Specification

## Purpose
视频内容窗口：台账驱动的只读内容控制台——`content_board` 列表读面、`content_item_view` 详情读面（成片媒体 /
审片 / 分发 / 评论 / 指标互动率 / lessons / 时间线）、单页 HTML 窗口与只读 HTTP 服务（`/api/content/*` 与
`/media` 静态托管）。只读、零新表、零新依赖；复用 M8 `build_inbox` / M9 `build_timeline` / M11 `weekly_review`
口径，不新增 MCP 工具。

## Requirements

### Requirement: 台账列表读面

`console.content_board(status=None, q=None, limit=50)` MUST 返回 `{version, generated_at, items, total,
counts_by_status, available}`：`items` 按 `updated_at DESC, id ASC`，每行含 `id` / `slug` / `title` / `status` /
`status_label` / `campaign` / `platforms` / `pending` / `updated_at`；`status` 精确过滤，`q` 对 `title` / `slug`
不区分大小写子串匹配，`limit` 只截 `items` 不改 `total`；空库或表缺失 → `items == []`、`total == 0`、
`counts_by_status` 全 0、`available == False`；非法 `limit` MUST 抛 `ValueError("invalid_limit")`。

#### Scenario: 空库与缺表不抛错

- **WHEN** 在空库（`init_schema` 已跑过）与一个没有 `content_items` 表的裸库上调 `content_board()`
- **THEN** 两者均返回 `items == []`、`total == 0`、`available == False`、`counts_by_status` 覆盖 10 个状态且全 0

#### Scenario: 排序、过滤与截断

- **WHEN** 库里有 idea / produced / published 三条，调 `content_board()`、`content_board(status="produced")`、
  `content_board(q="<标题片段>")`、`content_board(limit=2)`
- **THEN** 无参时三条按 `updated_at` 降序且 produced 行 `pending == "review"`、`status_label == "成片待审"`；
  `status="produced"` → `total == 1`；`q` 命中 title 或 slug 且大小写不敏感；`limit=2` → `len(items) == 2` 且
  `total == 3`；`counts_by_status` 始终为全台账计数

#### Scenario: 非法 limit 与未知状态

- **WHEN** 调 `content_board(limit=0)` 与 `content_board(status="unknown_status")`
- **THEN** 前者抛 `ValueError("invalid_limit")`；后者返回 `items == []`、`total == 0`，不抛错

### Requirement: 内容详情读面

`content_item_view(item_id_or_slug)` MUST 返回 `{version, item, review, distributions, clips, comments, metrics,
lessons, timeline}`：`item` 来自 M1 `store.get_item`；`clips` 读 `assets` 同 slug 的成片并给出 `media_url`
（仅 `downloads` 根内）与 `playable`；`metrics` 每平台取 `fetched_at` 最新快照；`timeline` 复用 M9
`build_timeline`；未知 id MUST 抛 `ValueError("not_found")`。

#### Scenario: 已发布内容的完整详情

- **WHEN** 对一条 published 的 content_item（2 条评论线程、1 条 ok 快照 views=1000/likes=100/comments=20/
  collects=30/shares=10、1 条 lesson、1 行 type=video 成片 `downloads/video/<slug>/<slug>.mp4`）分别以 id 与 slug
  调 `content_item_view`
- **THEN** 两次结果相同；`clips[0].media_url == "/media/video/<slug>/<slug>.mp4"` 且 `playable == True`；
  `comments.threads == 2`；`metrics.xiaohongshu.engagement_rate == 0.16`；`lessons[0].observation` 有值；
  `timeline.events[0].type == "created"`

#### Scenario: 空链与不存在的 id

- **WHEN** 对一条停在 `idea` 的 content_item 与一个不存在的 id 调 `content_item_view`
- **THEN** 前者 `clips == []`、`distributions == []`、`metrics == {}`、`lessons == []`、`comments` 全 0、
  `timeline.events` 只有 1 条 `created`，不抛错；后者抛 `ValueError("not_found")`

#### Scenario: 非 ok 快照与根外成片

- **WHEN** 最新快照 `payload.status != "ok"`，或成片 `file_path` 指向 `downloads` 根之外
- **THEN** 该平台 `metrics[k].metrics is None` 且 `engagement_rate is None`；该 clip `media_url is None` 且
  `playable == False`

### Requirement: 只读 HTTP 服务与路由

`create_console_server(db_path=None, downloads_root=None, host="127.0.0.1", port=8766)` MUST 返回
`ThreadingHTTPServer`（`port=0` 时 `server_address[1] != 0`），只支持 GET：`/` 返回单页 HTML；`/api/content/board`、
`/api/content/item/<id_or_slug>`、`/api/content/weekly?anchor=`、`/api/content/inbox?limit=` 返回 JSON；未知路径
或未知 id → 404 `{"error":"not_found"}`；非法 anchor → 400 `{"error":"invalid_day"}`；非 GET → 405
`{"error":"method_not_allowed"}`；所有请求 MUST 只读。

#### Scenario: 页面与四个 JSON 读面

- **WHEN** 起服务（`port=0`）后 GET `/`、`/api/content/board`、`/api/content/item/<id>`、
  `/api/content/weekly?anchor=2026-12-30`、`/api/content/inbox`
- **THEN** `/` 返回 200 且 `Content-Type` 为 `text/html`；board 200 的 `items` / `total` / `counts_by_status`
  与 `content_board()` 一致；item 200 与 `content_item_view()` 关键字段一致；weekly 200 含 `week_start ==
  "2026-12-28"` 与 9 条 `output.slots`；inbox 200 含四键 `counts` 且与 `build_inbox()` 一致

#### Scenario: 错误码与只读

- **WHEN** GET `/api/content/item/nope`、`/nope`、`/api/content/weekly?anchor=bad-day`，再 `POST /`
- **THEN** 依次 404 `{"error":"not_found"}`、404 `{"error":"not_found"}`、400 `{"error":"invalid_day"}`、405
  `{"error":"method_not_allowed"}`；全部请求前后各表行数不变

### Requirement: 单页窗口离线可用

`templates/console/index.html` MUST 是内联 CSS/JS 的单页 HTML：含「视频内容控制台」标题、`<video` 播放器、
闸口待办与本周复盘区块；MUST NOT 含 `http://` 或 `https://` 外链；`pyproject.toml` 的 package-data MUST 声明
`templates/console/*.html`。

#### Scenario: 页面存在且零外链

- **WHEN** 读模板文件与 `mcp-server/pyproject.toml`
- **THEN** 模板含「视频内容控制台」「<video」「闸口待办」「本周复盘」，不含 `http://` 与 `https://`；pyproject
  文本含 `templates/console/*.html`

### Requirement: 成片媒体托管与路径边界

`/media/<relpath>` MUST 只托管 `downloads_root` 真实路径内的普通文件：合法文件 200 返回整文件字节，
`Content-Type` 为 `video/mp4`（mp4），`Content-Length` 等于字节数；解码后含 `..` 段或 realpath 越界 MUST 403
`{"error":"forbidden"}`；不存在 MUST 404 `{"error":"not_found"}`。

#### Scenario: 合法成片 200

- **WHEN** GET `clips[0].media_url`（`<downloads_root>/video/<slug>/<slug>.mp4`）
- **THEN** 200、`Content-Type == "video/mp4"`、`Content-Length == len(bytes)`、body 与文件字节逐字节相等

#### Scenario: 越界与缺失

- **WHEN** 以原始请求行 GET `/media/video/../secret.txt`、`/media/video/%2e%2e/secret.txt`、
  `/media/video/nope/nope.mp4`
- **THEN** 前两者 403 且响应不含 secret 内容；最后一条 404 `{"error":"not_found"}`

### Requirement: 控制台平台健康读面

控制台 HTTP 服务 MUST 新增只读路由 `GET /api/content/platforms`，返回
`{"ok": true, "adapter": {...}, "platforms": [...], "counts": {...}}`（与 `platform_health` 工具同源）。
单页模板 MUST 含「平台健康」区块，加载时 fetch 该路由并展示每平台状态/cookie/适配器版本/提示；全部请求前后各表
行数不变。

#### Scenario: 路由与页面区块

- **WHEN** GET `/api/content/platforms` 并读模板文本
- **THEN** 200，`ok=true`、`platforms` 含 xiaohongshu 与 douyin、各有 `cookie` 与 `circuit`；模板含
  「平台健康」与 `/api/content/platforms`

#### Scenario: 只读约束不变

- **WHEN** 请求 `/api/content/platforms` 前后统计各表行数
- **THEN** 行数不变
