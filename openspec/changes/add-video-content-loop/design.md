# Design: add-video-content-loop

## 约束

- **台账唯一**：仍是 `data/vaas.db`（`VAAS_DB_PATH` 可覆盖），沿用 `database.py` 的
  `init_schema` 幂等建表写法；不新建库、不改 `assets` / `distribution` 既有列与语义。
- **工具面边界**：采集面依赖平台登录态与本地库 → 属本地面。8 个新工具 MUST 进 `HOSTED_EXCLUDED`
  （hosted 仍 23 工具；`tests/test_hosted_surface.py` 与 `mcp-server/scripts/selfcheck_surface.py`
  是这条不变量的哨兵，必须同步更新 STDIO 清单/计数）。
- **无新依赖**：只用 stdlib + 既有 sqlite 封装（`mcp_server.db.database.get_connection`）。
- **可在 CI 与本地无登录态复现**：测试只吃 fixture JSON，不发网络请求。
- **不在本 change 范围**：平台真实抓取（浏览器/登录态）、归因 lessons、回复、审片闸、剪辑环、fleet。

## 方案

### 1. 表（database.py `init_schema` 内新增，全部 `CREATE TABLE IF NOT EXISTS`）

```sql
content_items(
  id TEXT PRIMARY KEY, slug TEXT UNIQUE, title TEXT, campaign TEXT,
  status TEXT NOT NULL DEFAULT 'idea',
  source_evidence JSON, script JSON, storyboard JSON, review JSON,
  variants JSON, engagement JSON,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP, updated_at TEXT DEFAULT CURRENT_TIMESTAMP)
-- 索引: idx_content_items_status(status), idx_content_items_slug(slug)

comment_threads(
  id TEXT PRIMARY KEY, content_item_id TEXT NOT NULL REFERENCES content_items(id) ON DELETE CASCADE,
  platform TEXT NOT NULL, platform_comment_id TEXT NOT NULL, parent_id TEXT,
  author TEXT, text TEXT, category TEXT, sentiment TEXT,
  first_seen_at TEXT NOT NULL, last_seen_at TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'new',
  UNIQUE(platform, platform_comment_id))
-- 索引: idx_comment_threads_item(content_item_id, platform)

comment_messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT, thread_id TEXT NOT NULL REFERENCES comment_threads(id) ON DELETE CASCADE,
  direction TEXT NOT NULL,  -- in|out
  text TEXT, drafted_by TEXT, approved_by TEXT, sent_at TEXT, result TEXT)

metrics_snapshots(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  content_item_id TEXT NOT NULL REFERENCES content_items(id) ON DELETE CASCADE,
  platform TEXT NOT NULL, fetched_at TEXT NOT NULL, source TEXT, payload JSON)
-- 索引: idx_metrics_item_time(content_item_id, platform, fetched_at)

content_notes(
  id TEXT PRIMARY KEY, kind TEXT NOT NULL,  -- profile|lesson
  content_item_id TEXT, note JSON, confidence REAL, expires_at TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP)
```

DDL 与已交付方案《视频解决方案深度优化方案》§5.5 对齐（唯一增量：`content_items.title` 与
`slug` 唯一索引——列表读面需要人可读标题）。

### 2. 模块布局

```
mcp-server/mcp_server/content_loop/
  __init__.py     # re-export
  state.py        # CONTENT_STATUSES, ALLOWED_TRANSITIONS, validate_transition()
  store.py        # create_item / get_item / list_items / update_item / distributions_for_slug
  adapters.py     # normalize_comments / normalize_metrics / ADAPTERS / AdapterError
  collect.py      # upsert_comments / list_comments / collect_metrics / query_metrics
mcp-server/mcp_server/tools/content_loop.py   # 8 个 MCP 工具（薄封装，校验入参后调上面四件）
```

- **状态机**（`state.py`）：

  | from | 允许的 to |
  |---|---|
  | idea | scripted |
  | scripted | produced |
  | produced | reviewed, scripted（打回） |
  | reviewed | confirmed, produced（打回）, scripted（打回） |
  | confirmed | publishing, reviewed（打回） |
  | publishing | published |
  | published | engaging |
  | engaging | analyzed |
  | analyzed | learned |
  | learned | —（终态） |

  同状态更新视为幂等（允许）。`validate_transition(current, target)`：不在表内则
  `raise ValueError(f"非法状态跃迁：{current} → {target}；当前状态 {current}，允许的下一状态：{allowed 或 '无（终态）'}")`。
  状态更新与字段更新同一次 `content_item_update` 调用时，先校验跃迁再写库。

- **get_item 读面**：`content_item_get(id_or_slug)` 返回行（JSON 列 `json.loads` 解码），
  附 `distributions`：`SELECT d.platform, d.url, d.status, d.recipient, d.published_at
  FROM distribution d JOIN assets a ON a.id = d.asset_id WHERE a.slug = ?`（slug 为空 → `[]`）。

- **适配器 canonical 形状**：
  - 评论：`{platform_comment_id, parent_id, author, text, created_at, like_count?}`
  - 指标：`{views, likes, comments, collects, shares}`（缺失=失败，不当 0）

- **适配器映射**（`adapters.py`；真实返回形状参考 XiaohongshuSkills(MIT) /
  Douyin_TikTok_Download_API(Apache-2.0) 的字段名，只写字段映射不搬代码）：

  | platform | 评论入口 | 指标入口 |
  |---|---|---|
  | xiaohongshu | `data.comments[]`（id / content / create_time / user_info.nickname / sub_comments[]） | `data.{view_count, liked_count, comment_count, collected_count, share_count}` 或 `data.note.{...}` |
  | douyin | `comments[]`（cid / text / create_time / user.nickname / reply_comment[]） | `statistics.{play_count, digg_count, comment_count, collect_count, share_count}` |

  归一化函数对「已是 canonical 形状」的输入（直接 list[canonical dict] 或 `{comments: [...]}`）
  也 MUST 接受（用于测试与手工补录）。`AdapterError(message, missing=[...])` → 工具层转
  `{"ok": False, "error": str(e), "missing": [...]}`。

- **upsert 规则**：
  - comment_threads：`INSERT ... ON CONFLICT(platform, platform_comment_id) DO UPDATE SET
    last_seen_at=excluded.last_seen_at, text=excluded.text, author=excluded.author, parent_id=excluded.parent_id`
    （`first_seen_at` 不变）；`inserted` / `updated` 计数按「是否已存在」统计。
  - metrics_snapshots：先 `SELECT id FROM metrics_snapshots WHERE content_item_id=? AND platform=?
    AND substr(fetched_at,1,10)=?`，有则 UPDATE（fetched_at、source、payload），无则 INSERT；
    `fetched_at` 默认 `datetime.now(timezone.utc).isoformat(timespec="seconds")`。

- **工具签名（8 个）**：
  - `content_item_create(title, slug=None, campaign=None, source_evidence=None, script=None, storyboard=None) -> dict`
  - `content_item_get(item_id_or_slug) -> dict`
  - `content_item_list(status=None, campaign=None, limit=20) -> dict`（`{items, count}`）
  - `content_item_update(item_id, status=None, title=None, campaign=None, source_evidence=None, script=None, storyboard=None, review=None, variants=None, engagement=None) -> dict`
  - `engagement_collect(content_item_id, platform, raw, platform_post_id=None) -> dict`
  - `engagement_list(content_item_id=None, platform=None, category=None, status=None, limit=50) -> dict`
  - `metrics_collect(content_item_id, platform, raw, source=None, fetched_at=None) -> dict`
  - `metrics_query(content_item_id=None, platform=None, since=None, until=None, limit=100) -> dict`

  `raw` 参数接受 `dict` 或 JSON `str`（str 先 `json.loads`，解析失败 → 结构化失败）。
  `content_item_update` 的 JSON 字段（source_evidence / script / storyboard / review /
  variants / engagement）接受 dict 或 JSON str，落库前 `json.dumps(ensure_ascii=False)`。

### 3. 登记面

- `main.py`：`from .tools.content_loop import (...)`，8 个加进 `CANONICAL_TOOLS`，8 个加进
  `HOSTED_EXCLUDED`。
- `mcp-server/tool-surface.json`：新增组 `{"group": "content-loop", "level": "internal", "tools": [...8 个...]}`。
- `mcp-server/tests/test_hosted_surface.py`：`STDIO_TOOLS` 加 8 个 → 计数 30→38；`HOSTED_TOOLS` 不变（23）。
- `mcp-server/scripts/selfcheck_surface.py` 不改（hosted 面没变；internal 组不在 hosted 运行时出现即通过）。

### 4. 验收环境

- 判据在 worktree 根目录（runCwd）执行：`mcp-server/.venv/bin/python -m pytest -q mcp-server/tests/<file>`
  （worktree 内已用 uv 建好 `mcp-server/.venv`，`.venv/` 已在 `.gitignore`）。
- 从仓库根跑（不是 `cd mcp-server`）：根下 `python -m pytest mcp-server/tests` 是 CI 同款口径
  （`cd mcp-server` 会让 `scripts` 命名空间包解析不到 `_ciyuan_image`，基线会红）。
- 全量基线（2026-12-25 实测）：`713 passed, 25 skipped`，约 33s。

## 取舍

- **为什么不直接实现真实抓取**：平台评论/指标读取依赖登录态（patchright 浏览器），CI 无网无登录态
  必红；把「归一化 + 落库 + 幂等 + 失败语义」做 deterministic 半边，真实 fetcher 单独立 change
  并在 env-gated 车道验收（复用 fd-vaas-login 的登录态）。
- **为什么 metrics 同一行用 payload JSON 而不是拆列**：方案 §5.5 定的 payload 形状；拆列要再
  迁移一次字段，v0 先保持 payload 可读可扩（`status`/`metrics`/`raw` 三层）。
- **为什么 `content_item_update` 带一堆可选参数而不是 `**fields`**：FastMCP 需要可生成 JSON
  schema 的显式签名。
- **为什么状态机放 `content_loop/state.py` 而不是塞进 tools 层**：可单测（纯函数），
  tools 只在入口调一次。
- **拒绝的做法**：为闭环另建 sqlite/JSON 文件（第二套账本）；把新工具塞进 hosted 面
  （采集面依赖本地登录态，且 hosted 面计数是既有契约 23）。

## 验证

1. `cd <worktree> && openspec validate add-video-content-loop --strict` → 0。
2. 各实现卡的 pytest 判据（新测试文件）逐条通过。
3. `mcp-server/.venv/bin/python -m pytest -q mcp-server/tests` 全量通过（含更新的
   `tests/test_hosted_surface.py`：stdio 38 / hosted 23）。
4. `cd mcp-server && .venv/bin/python scripts/selfcheck_surface.py` → `SELFCHECK OK（hosted）`。
5. 负例自证：非法跃迁 `idea→published` 必须抛错；坏 payload 必须 `ok=false` 且 0 行落库；
   同日重复 metrics_collect 必须只有 1 行，error payload 必须 metrics=null 且没有 0。