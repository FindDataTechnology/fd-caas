# Design: add-video-content-console（M12 视频内容窗口）

## 约束

- **只读窗口**：不改 schema、不写任何表、不联网；测试与探针只造临时库 / 临时目录。
- **复用口径不重算**：`timeline` 调 M9 `replay.build_timeline`；`weekly` 路由调 M11 `metrics.weekly_review`；
  `inbox` 路由调 M8 `inbox.build_inbox`；`content_item_view` 的 `item` 调 M1 `store.get_item`。本 change 是
  编排层（窗口），不另写一套统计口径。
- **零新依赖**：只用 Python 标准库（`http.server` / `socketserver` / `json` / `urllib.parse` / `pathlib` /
  `mimetypes` / `sqlite3`）；不引框架、不引 CDN 字体。
- **单页零外链**：`templates/console/index.html` 内联全部 CSS / JS，模板文件内不得出现 `http://` 或
  `https://` 子串（离线可用、离线可测）。
- **端口与绑定**：默认 `127.0.0.1:8766`；8765 是既有 `fd-vaas-dashboard`（`/dashboard`）的端口，不复用、不改它。
- **路径安全**：`/media` 只托管 `downloads_root` 真实路径之下的普通文件；`..` 段或 realpath 落出根 → 403。
- **不新增 MCP 工具**：stdio 计数维持 55、hosted 23 不变；`main.py` / `tool-surface.json` /
  `test_hosted_surface.py` 不动。
- **不 import M10 `cadence.py`**（窗口不读日节奏面，避免跨 change 实现顺序耦合）；周复盘走 M11。

## 方案

### 1. 模块 `mcp-server/mcp_server/content_loop/console.py`（读面编排）

常量：

```python
CONSOLE_VERSION = 1
DEFAULT_LIMIT = 50
MAX_LIMIT = 200
STATUS_LABELS = {
    "idea": "选题", "scripted": "脚本", "produced": "成片待审", "reviewed": "已过审",
    "confirmed": "待发布", "publishing": "分发中", "published": "已发布",
    "engaging": "互动中", "analyzed": "已归因", "learned": "已复盘",
}
PENDING_BY_STATUS = {"produced": "review", "reviewed": "confirm"}
```

- 状态全集以 `state.CONTENT_STATUSES`（M1）为准；`STATUS_LABELS` 覆盖同一 10 个状态。
- `_downloads_root() -> Path`：`os.environ["VAAS_DOWNLOADS_DIR"]` 有值 → 该目录 resolve；否则
  `database.VAAS_ROOT / "downloads"`（`create_console_server(downloads_root=...)` 会写这个环境变量，
  保证 `clips.media_url` 与实际托管根一致）。
- 连接：`database.get_connection()`（`VAAS_DB_PATH` 生效）；一次调用开一条连接、`with` 块内用完即关。
- 缺表不抛错：读任何表前 `sqlite_master` 检查；表缺失按「空」处理（与 M11 同约定）。

```python
def normalize_limit(limit) -> int
def content_board(status=None, q=None, limit=DEFAULT_LIMIT) -> dict
def content_item_view(item_id_or_slug) -> dict
```

#### `normalize_limit(limit)`

`None` → `DEFAULT_LIMIT`；`bool` 或非 `int` 或 `< 1` → `ValueError("invalid_limit")`；`> MAX_LIMIT` → 截到 200。

#### `content_board(status=None, q=None, limit=DEFAULT_LIMIT) -> dict`

返回 `{version, generated_at, items, total, counts_by_status, available}`：

1. `limit = normalize_limit(limit)`；`generated_at` = UTC ISO 秒级（`datetime.now(timezone.utc).isoformat(timespec="seconds")`）。
2. `content_items` 表缺失或 0 行 → `{"version": CONSOLE_VERSION, "generated_at": ..., "items": [],
   "total": 0, "counts_by_status": {s: 0 for s in CONTENT_STATUSES}, "available": False}`（不抛错）。
3. 全量读行：`SELECT id, slug, title, campaign, status, updated_at FROM content_items
   ORDER BY updated_at DESC, id ASC`（`updated_at` 同值时 `id ASC` 定序）。
4. `counts_by_status`：全台账按状态计数（`CONTENT_STATUSES` 每个键都在，0 也列；不受 status / q 影响）。
5. 过滤：`status` 给了 → `row.status == status`（未知状态自然得到空列表，不报错）；`q` 给了且 strip 后非空
   → `q.lower()` 是 `(title or "")` 或 `(slug or "")` 的小写子串。
6. `total = len(过滤后)`；`items = 过滤后[:limit]`（`total` 不受 limit 截断）。
7. 每行拼：
   ```python
   {
     "id", "slug", "title", "status",
     "status_label": STATUS_LABELS.get(status, status),
     "campaign", "updated_at",
     "platforms": [...],           # 见下
     "pending": PENDING_BY_STATUS.get(status),   # "review" / "confirm" / None
   }
   ```
   `platforms`：`SELECT DISTINCT d.platform FROM distribution d JOIN assets a ON a.id = d.asset_id
   WHERE a.slug = ? ORDER BY d.platform`（slug 为空 → `[]`；`distribution` / `assets` 缺表 → `[]`）。

#### `content_item_view(item_id_or_slug) -> dict`

返回 `{version, item, review, distributions, clips, comments, metrics, lessons, timeline}`：

1. `item = store.get_item(item_id_or_slug)`；返回 `None` 或抛 `LookupError` / `ValueError` → 统一
   `raise ValueError("not_found")`。
2. `review = item.get("review")`；`distributions = item.get("distributions") or []`（M1 形状：
   `{platform, url, status, recipient, published_at}`）。
3. `clips`（成片）：读 `assets` 同 slug 的成片行——
   ```sql
   SELECT id, slug, type, stage, title, file_path, created_at FROM assets
    WHERE slug = ? AND file_path IS NOT NULL AND file_path != ''
      AND (lower(type) = 'video' OR lower(file_path) LIKE '%.mp4')
    ORDER BY created_at, id
   ```
   每行 → `{"asset_id", "name", "file_path"（原始值）, "media_url", "playable", "stage", "created_at"}`：
   - 解析路径：相对路径按 `database.VAAS_ROOT` 补全（`VAAS_ROOT / raw`），`resolve()`；
   - `media_url`：解析后在 `_downloads_root()` 之内 → `"/media/" + quote(相对路径 posix)`；不在根内 → `None`；
   - `playable = media_url is not None and resolved.is_file()`；
   - `name = resolved.name`。
   典型：`file_path = "downloads/video/<slug>/<slug>.mp4"`、`_downloads_root() = <repo>/downloads` →
   `media_url == "/media/video/<slug>/<slug>.mp4"`、`playable == True`。
4. `comments`：`{"threads": n, "messages": n, "pending_review": n, "escalated": n}`
   （`comment_threads WHERE content_item_id = ?` 计数 + `comment_messages JOIN comment_threads` 计数；缺表 → 全 0）。
5. `metrics`：每平台取 `metrics_snapshots` 中 `fetched_at` 最新的一条（`ORDER BY fetched_at DESC, id DESC`，
   每平台只留第一条），`payload` 坏 JSON 当 `{}`：
   ```python
   {"platform", "fetched_at", "status", "metrics", "rates", "engagement_rate"}
   ```
   `status == "ok"` 且 `metrics` 是 dict → `rates = metrics_core.derive_effect_metrics(metrics)`
   （`ValueError` → `rates = None`）、`engagement_rate = rates["engagement_rate"]`；否则 `metrics = None`、
   `rates = None`、`engagement_rate = None`、`status = payload.get("status") or "error"`。
   结果以 `platform` 为键的 dict（`{}` 表示无快照）。
6. `lessons`：`SELECT id, content_item_id, note, confidence, expires_at, created_at FROM content_notes
   WHERE kind = 'lesson' AND content_item_id = ? ORDER BY created_at, id`；`note` 解码（坏 JSON → 原串），
   每条 `{"id", "note", "observation", "confidence", "expires_at", "created_at"}`
   （`observation = note.get("observation") if isinstance(note, dict) else None`）。
7. `timeline`：`replay.build_timeline(item_id_or_slug)` → `{"events", "counts", "limit", "truncated"}`
   （M9 的 `item` 字段不重复带；`LookupError` 同样映射 `ValueError("not_found")`）。
8. 空链（停在 `idea`）不抛错：`clips == []`、`distributions == []`、`metrics == {}`、`lessons == []`、
   `comments` 全 0、`timeline.events` 只有 1 条 `created`。

### 2. 模块 `mcp-server/mcp_server/content_loop/console_server.py`（只读 HTTP 服务，stdlib）

常量：`DEFAULT_HOST = "127.0.0.1"`、`DEFAULT_PORT = 8766`、
`TEMPLATE_PATH = Path(__file__).resolve().parent.parent / "templates" / "console" / "index.html"`、
`MEDIA_TYPES = {".mp4": "video/mp4", ".webm": "video/webm", ".mov": "video/quicktime",
".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".json": "application/json",
".txt": "text/plain; charset=utf-8"}`（其余回落 `mimetypes.guess_type` → `application/octet-stream`）。

```python
def create_console_server(db_path=None, downloads_root=None, host=DEFAULT_HOST, port=DEFAULT_PORT)
def main(argv=None) -> int
```

`create_console_server`：

- `db_path` 给了 → `os.environ["VAAS_DB_PATH"] = str(db_path)` 且 `database.DB_PATH = Path(db_path)`
  （模块级常量覆盖，让所有 content_loop 读面指向同一库）；
- `downloads_root` 给了 → `os.environ["VAAS_DOWNLOADS_DIR"] = str(downloads_root)`；随后根目录取
  `Path(os.environ["VAAS_DOWNLOADS_DIR"]).resolve()`（或 `database.VAAS_ROOT / "downloads"`）；
- 返回 `ThreadingHTTPServer((host, port), _ConsoleHandler)` 实例（`daemon_threads = True`），附加属性
  `server.downloads_root`（Path）；`port=0` 时 `.server_address[1]` 是 OS 分配的实际端口；
  调用方负责 `serve_forever()`（线程里跑）与 `shutdown()` + `server_close()`。

`_ConsoleHandler(BaseHTTPRequestHandler)`：

- `server_version = "VaasContentConsole/1"`；`log_message` 覆写为空（不往 stderr 刷日志）。
- 公共响应头：`Cache-Control: no-store`；JSON 响应 `Content-Type: application/json; charset=utf-8`；
  HTML 响应 `Content-Type: text/html; charset=utf-8`。
- 只支持 GET：`do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD` → `405 {"error":"method_not_allowed"}`。
- 路由表（`do_GET`，`urlsplit(self.path)`，`parse_qs(qs)`；参数取第一个值，空串按未给）：

| 路径 | 处理 | 成功 | 失败 |
|---|---|---|---|
| `/` | 读 `TEMPLATE_PATH` 字节原样返回 | 200 text/html | 模板缺失 500 `{"error":"template_missing"}` |
| `/api/content/board?status=&q=&limit=` | `console.content_board(status or None, q or None, limit)` | 200 JSON | `invalid_limit` → 400 `{"error":"invalid_limit"}` |
| `/api/content/item/<id_or_slug>` | `console.content_item_view(unquote(<id_or_slug>))` | 200 JSON | `not_found` → 404 `{"error":"not_found"}`；段里含 `/` → 404 |
| `/api/content/weekly?anchor=` | `metrics.weekly_review(anchor=anchor or None)` | 200 JSON | `ValueError("invalid_day")` → 400 `{"error":"invalid_day"}` |
| `/api/content/inbox?limit=` | `inbox.build_inbox(limit)`（缺省 20） | 200 JSON | `invalid_limit` → 400 `{"error":"invalid_limit"}` |
| `/media/<relpath>` | 静态托管（见下） | 200 文件字节 | 越界 403 `{"error":"forbidden"}`；不存在 404 `{"error":"not_found"}` |
| 其它 | — | — | 404 `{"error":"not_found"}` |

- `limit` 查询参数：字符串先 `int()`（失败 → 400 `invalid_limit`），再交 `normalize_limit` / `build_inbox`。
- 其它未预期异常 → `500 {"error":"internal_error"}`（不泄堆栈）。
- `/media/<relpath>` 校验顺序：
  1. `rel = unquote(<relpath>)`；含 `\x00` → 403；
  2. 按 `/` 切段，任一段 `== ".."` → 403（**在任何文件系统访问之前**）；
  3. `target = (server.downloads_root / rel).resolve()`；`not target.is_relative_to(server.downloads_root)` → 403；
  4. `not target.is_file()` → 404；
  5. 读整文件字节（`target.read_bytes()`）→ 200：`Content-Type` 按 `MEDIA_TYPES` / `mimetypes`、
     `Content-Length = len(bytes)`、`Cache-Control: no-store`。不做 Range（整文件 200；浏览器可直接播 mp4）。

`main(argv=None)`：`argparse`（`--host` / `--port` / `--db` / `--downloads`，默认 127.0.0.1 / 8766）；
创建服务后 `print(f"视频内容控制台: http://{host}:{port}")`（port=0 打印实际端口），`serve_forever()`，
`KeyboardInterrupt` → `server_close()`。`if __name__ == "__main__": raise SystemExit(main())`。

### 3. 单页窗口 `mcp-server/mcp_server/templates/console/index.html`

单文件 HTML5：`<style>` + `<script>` 全内联，零 `http://` / `https://` 子串，只打同源接口
（`/api/content/board`、`/api/content/inbox`、`/api/content/weekly`、`/api/content/item/<id_or_slug>`、
`/media/...`）。所有用户数据一律 `textContent` / 转义后再进 DOM（不拼 `innerHTML` 原串）。

区块（从上到下）：

1. 头部：标题「视频内容控制台」+ 台账总数 + 状态计数徽章 + 「刷新」按钮。
2. 闸口待办条（`#inbox`）：「待审片 N / 待确认发布 N / 待审回复 N / 已升级线索 N」四格（读 `/api/content/inbox`
   的 `counts`）；点一格 → 下方列出该组条目（review / confirm 组行带 slug 可点开详情；reply / escalated 组
   显示平台 / 作者 / 文本 / 分类）。
3. 本周复盘卡（`#weekly`）：周区间 `week_start ~ week_end`、九槽 chips（`status == "ok"` 显示数值，
   `no_data` 显示「无数据」）、每平台 `engagement_rate_median`（无则「—」）。
4. 筛选行：状态 `<select>`（全部 + `STATUS_LABELS` 10 项）、搜索 `<input>`、刷新。
5. 台账卡片列表（`#board`）：每张卡显示标题、状态徽章（`status_label`）、slug、平台、待办徽章
   （`pending == "review"` → 「待审片」；`"confirm"` → 「待确认发布」）、`updated_at`；点卡片 → 右侧 / 下方详情区。
6. 详情区（`#detail`，调 `/api/content/item/<id>`）：
   - 成片：每个 `playable` 的 clip 一个 `<video controls preload="metadata" src="<media_url>">`；不可播的列文件名 +「文件不在 downloads」；
   - 审片结论（`review.passed` / `reviewer` / `issues`）、分发记录（平台 / 状态 / 可点 `url`）、
     指标（每平台 views / likes / comments / collects / shares + `engagement_rate`）、
     评论与回复计数（threads / messages / pending_review / escalated）、lessons（observation / confidence）、
     时间线（events 列表：时间 + type + 摘要）；
   - 状态机 / 闸口提示文字：拍板动作（审片 `review_submit`、回复审批 `engagement_reply`）走 MCP 工具，本页只读。
7. 空库态：`available == False` → 显示「还没有内容台账数据（content_items 为空）」；接口失败 → 显示错误条。

模板打包：`mcp-server/pyproject.toml` 的 `[tool.setuptools.package-data]` 的 `mcp_server` 列表追加
`"templates/console/*.html"`。

### 4. 测试

`mcp-server/tests/test_content_loop_console.py`（模块层；fixture：临时 `VAAS_DB_PATH` + `init_schema` +
`VAAS_DOWNLOADS_DIR` 指临时 downloads 根）：

- `normalize_limit`：None → 50；1 → 1；500 → 200；0 / -1 / True / "10" → `ValueError("invalid_limit")`。
- `content_board`：空库（available False / total 0 / counts 全 0 / items []）；缺表库（裸 sqlite 文件，不抛错，
  available False）；3 条（idea / produced / published）→ `updated_at DESC` 顺序、`pending` 映射、
  `status_label`、published 行 `platforms == ["xiaohongshu"]`；`status="produced"` → total 1；`q` 命中 title 与
  slug 且大小写不敏感；`limit=2` → `len(items)==2` 且 `total==3`；未知 status → items [] / total 0；
  非法 limit → `ValueError("invalid_limit")`；`counts_by_status` 覆盖 10 个状态。
- `content_item_view`：published 全套 fixture（review.passed=true、1 distribution、2 评论线程（其中 1 条
  pending_review、1 条 escalated）+ 2 条 message、1 条 metrics ok 快照 views=1000/likes=100/comments=20/
  collects=30/shares=10、1 条 lesson、assets 1 行 type=video `file_path="downloads/video/<slug>/<slug>.mp4"`
  （在 tmp downloads 根下造文件））→ `clips[0].media_url == "/media/video/<slug>/<slug>.mp4"`、`playable is True`、
  `comments == {"threads": 2, "messages": 2, "pending_review": 1, "escalated": 1}`、
  `metrics["xiaohongshu"]["engagement_rate"] == 0.16`、`lessons[0]["observation"]` 有值、
  `timeline["events"][0]["type"] == "created"`（M9 事件键 `type`）且 `counts` 含各段；
  id 与 slug 两次结果一致；idea 空链 → 各段空 / 全 0 / 不抛错；未知 id → `ValueError("not_found")`；
  最新快照取 `fetched_at` 较新那条；非 ok 快照 → `metrics is None`、`engagement_rate is None`；
  成片在 downloads 根外（`file_path` 指 `<tmp>/outside.mp4`）→ `media_url is None`、`playable is False`。
- 只读：调用 `content_board` + `content_item_view` 前后各表 `COUNT(*)` 不变。
- 模板守卫：`templates/console/index.html` 存在、含「视频内容控制台」「<video」「闸口待办」「本周复盘」、
  不含 `http://` / `https://`；`pyproject.toml` 文本含 `templates/console/*.html`。

`mcp-server/tests/test_content_loop_console_server.py`（真 HTTP，`port=0`，后台线程 + `http.client`）：

- `_get(port, path)` 返回 `(status, headers_dict, body_bytes)`；
- `/` → 200、`text/html`、body 含「视频内容控制台」与 `<video`、不含 `http://`/`https://`；
- `/api/content/board` → 200 JSON，`items / total / counts_by_status` 与 `content_board()` 一致；
- `/api/content/item/<id>` → 200 JSON 与 `content_item_view()` 关键字段一致；`/api/content/item/nope` → 404
  `{"error":"not_found"}`；
- `/api/content/weekly?anchor=2026-12-30` → 200，`week_start == "2026-12-28"`、`len(output.slots) == 9`；
  `anchor=bad-day` → 400 `{"error":"invalid_day"}`；
- `/api/content/inbox` → 200 JSON 与 `build_inbox()` 的 `counts` / 四组长度一致；
- `/nope` → 404 `{"error":"not_found"}`；`POST /` → 405 `{"error":"method_not_allowed"}`；
- `/media/video/<slug>/<slug>.mp4` → 200、`video/mp4`、`Content-Length == len(bytes)`、body 与文件字节相等；
  `/media/video/../secret.txt` 与 `/media/video/%2e%2e/secret.txt`（`http.client` 原样发送）→ 403 且响应不含
  secret 内容；`/media/video/nope/nope.mp4` → 404；
- `server.server_address[1] != 0`；全部请求前后各表行数不变；
- `python -m mcp_server.content_loop.console_server --help` 退出码 0（argparse 可用）。

### 5. 故事探针 `mcp-server/scripts/story_probe_console.py`（卡 1.3，终端 implement 卡）

- 用法：`python mcp-server/scripts/story_probe_console.py <acc-cvl-console-1..5 | all>`；
- 在 import `mcp_server` 之前设 `VAAS_DB_PATH = <tmp>/probe.db` 与 `VAAS_DOWNLOADS_DIR = <tmp>/downloads`，
  `sys.path` 插 `mcp-server/`；`init_schema()`；按场景造数（3 条 content_items、assets 成片行 + 真实
  `downloads/video/<slug>/<slug>.mp4` 字节、distribution、2 条线程 + 2 条 message、1 条 ok 快照、1 条 lesson、
  `<tmp>/secret.txt` 越界文件）；
- 逐场景断言（与蓝图 `acc-cvl-console-1..5` 的 `then` 逐项对应），每个场景成功打印
  `PROBE OK acc-cvl-console-N`，失败打印 `PROBE FAIL acc-cvl-console-N: <原因>`；全部指定场景通过 → exit 0，
  否则 exit 1。HTTP 场景用 `create_console_server(port=0)` + `threading.Thread(serve_forever)` +
  `http.client.HTTPConnection`（越界路径不归一化），最后 `shutdown()` / `server_close()`。

## 取舍

- **只读窗口，不做写按钮**：审片批准 / 回复审批 / 状态推进已有 M6/M7 的强闸工具，窗口放按钮就要另做
  CSRF / 会话 / 审计，超出本 change；v0 先把「看得全、知道哪条等我」做对，每条详情里写明对应工具名。
- **不新增 MCP 工具**：`content_item_list` / `inbox_list` / `content_item_timeline` /
  `metrics_weekly_review` 已覆盖智能体侧读面，窗口是 HTTP 人读面；省掉工具面登记（stdio 仍 55）。
- **不嵌 facet**：facet pack dashboard 是 `sandbox allow-scripts` 的 opaque-origin 静态页，数据须来自自带
  CORS/auth 的外部读端点，且需改 paas 仓 nav/surfaces → 跨仓 gate；本 change 在 fd-caas 自包含，后续可
  用 iframe / 链接把控制台挂进 facet。
- **不合并 `fd-vaas-dashboard`**：既有 `/dashboard` 扫 `downloads/` 的文件看板保留不动（零迁移风险）；
  本控制台是台账驱动，两者互补；后续可让 `/dashboard` 指向本控制台。
- **不做 Range / 流式分段**：成片多为几十 MB 以内，整文件 200 即可播；`<video>` 拖动精度要求高时再补
  `Range`（列后续）。
- **`port=0` 可测**：`create_console_server` 返回可读 `server_address` 的实例，探针与测试用 OS 分配端口
  避免占用 8766。

## 验证

- `openspec validate add-video-content-console --strict`
- `mcp-server/.venv/bin/python -m pytest -q mcp-server/tests/test_content_loop_console.py mcp-server/tests/test_content_loop_console_server.py`
- `mcp-server/.venv/bin/python -m pytest -q mcp-server/tests`
- `mcp-server/.venv/bin/python mcp-server/scripts/story_probe_console.py all` → 5 个 `PROBE OK`
- `mcp-server/.venv/bin/python mcp-server/scripts/selfcheck_surface.py` → `SELFCHECK OK`
- `node <paas>/scripts/check-product-blueprint.mjs --root <this worktree> --strict product-blueprints/caas-video-loop.yaml`
  → `OK — 12 story(ies), version 11`