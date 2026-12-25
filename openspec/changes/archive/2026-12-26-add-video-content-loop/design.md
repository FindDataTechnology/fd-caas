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

### 4. 故事探针（卡 1.6：`mcp-server/scripts/story_probe_content_loop.py`）

蓝图 3 条 ready 故事的 9 个场景（`acc-cvl-ledger-1/2/3`、`acc-cvl-engagement-1/2/3`、
`acc-cvl-metrics-1/2/3`）由 `acceptance.yaml` 逐条声明；dispatcher 把故事场景证据只挂在
**终端 implement 卡**（没有别的 implement 卡依赖它的那张）上 —— 本 change 是 1.6。所以
1.6 只写这一个探针脚本，它就是 9 条场景判据的唯一执行器。

- **CLI**：`mcp-server/.venv/bin/python mcp-server/scripts/story_probe_content_loop.py <scenario-id | all>`。
  单场景通过打印 `PROBE OK <scenario-id>` 退出 0；失败打印失败断言与真实值退出 1；`all` 跑全部 9 条，
  任一失败退出 1。未知参数退出 2。
- **隔离**：每个场景一个 `tempfile.TemporaryDirectory()` 下的新 sqlite 文件：在 import `mcp_server`
  **之前**设 `os.environ["VAAS_DB_PATH"] = <tmp>/vaas.db`，再调 `init_schema()`。全部经
  `mcp_server.tools.content_loop` 的工具函数（`content_item_create/get/update`、
  `engagement_collect`、`metrics_collect`、`metrics_query`）走真实路径。不联网，只用 stdlib + 仓内模块。
- **9 条场景断言**（照蓝图 `acceptance` 原文）：
  - `acc-cvl-ledger-1`：`content_item_create(title="probe")` → 按 `CONTENT_STATUSES` 全链
    `idea→scripted→produced→reviewed→confirmed→publishing→published→engaging→analyzed→learned`
    逐级 `content_item_update`，每步 `content_item_get(id)` 的 `status` 等于传入值；对新建的另一条
    调 `content_item_update(status="published")`（idea→published）必须抛错/返回错误，错误文本含
    `idea` 与允许目标 `scripted`。
  - `acc-cvl-ledger-2`：`content_item_create(title="probe-dist", slug="probe-loop-a")`；在 `assets`
    插一条同 slug 行、`distribution` 插该 asset 的 xiaohongshu / douyin 两行（列名以 `database.py`
    既有 schema 为准）→ `content_item_get(<id>)` 与 `content_item_get("probe-loop-a")` 的
    `distributions` 都有 2 条，每条含 `platform` / `url` / `status`。
  - `acc-cvl-ledger-3`：手工用旧 schema（只建 `assets` / `distribution`，就是当前 `database.py`
    去掉 5 张新表后的 DDL —— 可直接把旧 DDL 写进探针）建库并各插 1 行 → 对同一文件调
    `init_schema()` 两次 → `sqlite_master` 里有 5 张新表（`content_items`、`comment_threads`、
    `comment_messages`、`metrics_snapshots`、`content_notes`），`assets` / `distribution` 行数仍为 1。
  - `acc-cvl-engagement-1`：建一条 content_item → 读 `mcp-server/tests/fixtures/comments_xiaohongshu.json`
    作 raw 调 `engagement_collect(item_id, "xiaohongshu", raw=<fixture dict>)` →
    `ok is True`；`comment_threads` 行数 = 一级评论数 + `sub_comments` 总数（≥4）；存在二级行
    `parent_id` 等于其一级的 `platform_comment_id`；每行 `first_seen_at` / `last_seen_at` 非空；
    同一 payload 再调一次 → `inserted == 0` 且总行数不变。
  - `acc-cvl-engagement-2`：`engagement_collect(item_id, "xiaohongshu", raw={})` → `ok is False`，
    `error` 非空且含缺失字段名（如 `comments` / `data` 之一，只断言 `error` 文案里出现某个被要求的字段名
    字符串，不锁死具体词）；`SELECT COUNT(*) FROM comment_threads` 仍为 0。
  - `acc-cvl-engagement-3`：`engagement_collect(item_id, "kuaishou", raw={...随便})` → `ok is False`，
    `error == "unknown_platform"`，`available` 含 `xiaohongshu` 且含 `douyin`；`comment_threads` 0 行。
  - `acc-cvl-metrics-1`：建一条 content_item 并推进到 `published`（或直接建后沿链推）→ 读
    `mcp-server/tests/fixtures/metrics_xiaohongshu.json` 调
    `metrics_collect(item_id, "xiaohongshu", raw=<fixture dict>)` → 该 item 在 `metrics_snapshots`
    有 1 行；`payload.status == "ok"`，`payload.metrics` 有 `views` / `likes` / `comments` /
    `collects` / `shares` 五个键（int）；`metrics_query(content_item_id=item_id)` 的 `snapshots` 含该行。
  - `acc-cvl-metrics-2`：`metrics_collect(item_id, "douyin", raw={"status": "error", "error": "login expired"})`
    → 新增行的 `payload.status == "error"` 且 `payload.metrics is None`（无任何 0 值指标）；
    `metrics_query(content_item_id=item_id, platform="douyin")` 返回行 `status == "error"` 且
    `error` 含 `login expired`。
  - `acc-cvl-metrics-3`：同一 item、`platform="xiaohongshu"`、同一 UTC 日期两次 `metrics_collect`
    （`fetched_at="2026-12-25T01:00:00+00:00"` 与 `"2026-12-25T09:00:00+00:00"`，raw 为 canonical
    metrics dict：views 100 → 200，其余四键任意 int）→ 该 (item, platform, 日) 在 `metrics_snapshots`
    只 1 行；`metrics_query(content_item_id=item_id, platform="xiaohongshu")` 只 1 条且 `metrics.views == 200`。
- 探针不依赖 fixture 的内部形状，只断言 `engagement_collect` / `metrics_collect` 的返回与落库结果；
  fixture 由 1.3 产出（小红书/抖音原生形状），探针把 fixture 原样当 `raw` 传入。

### 5. 验收环境

- 判据在 worktree 根目录（runCwd）执行：`mcp-server/.venv/bin/python -m pytest -q mcp-server/tests/<file>`
  （worktree 内已用 uv 建好 `mcp-server/.venv`，`.venv/` 已在 `.gitignore`）。
- 从仓库根跑（不是 `cd mcp-server`）：根下 `python -m pytest mcp-server/tests` 是 CI 同款口径
  （`cd mcp-server` 会让 `scripts` 命名空间包解析不到 `_ciyuan_image`，基线会红）。
- 全量基线（2026-12-25 实测）：`713 passed, 25 skipped`，约 33s。
- selfcheck 也走仓库根路径：`mcp-server/.venv/bin/python mcp-server/scripts/selfcheck_surface.py`
  （脚本内 `REPO = Path(__file__).resolve().parents[1]`，不依赖 cwd）。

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
4. `mcp-server/.venv/bin/python mcp-server/scripts/selfcheck_surface.py` → `SELFCHECK OK（hosted）`。
5. 负例自证：非法跃迁 `idea→published` 必须抛错；坏 payload 必须 `ok=false` 且 0 行落库；
   同日重复 metrics_collect 必须只有 1 行，error payload 必须 metrics=null 且没有 0。
6. 故事场景探针（卡 1.6）：`mcp-server/.venv/bin/python mcp-server/scripts/story_probe_content_loop.py all`
   → 9 个 `PROBE OK <id>` 且退出 0；`acceptance.yaml` 的 9 条命令逐条同一入口。