# Design: add-video-engagement-fetch

## 约束

- **默认关闭**：`VAAS_PLATFORM_FETCH` 未设 / 不为真值时，`engagement_fetch` / `metrics_fetch` MUST
  立刻回 `{ok:false, error:"fetch_disabled", message}`：不读 cookie、不调 transport、不发任何网络请求。
  CI 与本地无登录态环境因此全绿。
- **登录态复用 fd-vaas-login**：cookie 文件就是 publish 面在用的 Playwright storage_state：
  `<repo>/.agents/skills/fd-vaas-publish-videos/scripts/upstream/cookies/xiaohongshu_uploader/account.json`
  与 `.../douyin_uploader/account.json`（`login-manager.py` 的 `"account_file"` 同源）；
  根目录可用 `VAAS_COOKIE_DIR` 覆盖（探针用临时目录放 fixture cookie）。
- **只有一条写库路径**：抓取拿到的 `raw` 必须喂给 M1 的 `engagement_collect` / `metrics_collect`
  （同一个归一化 + upsert 实现），不允许在 fetchers.py 里写第二套 INSERT。
- **传输层可注入**：单测与故事探针用假 transport（Python 可调用），不发网络请求；
  默认 transport 才碰 patchright，且是懒加载（模块 import 期零副作用、无新依赖）。
- **基线是 M2 分支**：本 change 叠在 `drive/add-video-content-attribution`（`607579a`，它叠在 M1
  `drive/add-video-content-loop` `127178e` 上）。M1 的 `content_items` / `comment_threads` /
  `metrics_snapshots` 表、`content_loop/{adapters,collect,store}.py` 与 8 个 content-loop 工具是落点；
  stdio 工具面当前是 40（M2 之后）。
- **工具面边界**：2 个新工具仅本地 stdio 面（进 `HOSTED_EXCLUDED`，hosted 仍 23；stdio 40 → 42）。
- **不在本 change 范围**：回复/发送（M6）、剪辑环（M5）、审片闸、profile、其它平台、
  分页全量回溯、fleet 岗位 promptTemplate 改写、表结构变更。

## 方案

### 1. 模块 `mcp-server/mcp_server/content_loop/fetchers.py`

常量：

```python
FETCH_PLATFORMS = ("xiaohongshu", "douyin")
ENABLE_ENV = "VAAS_PLATFORM_FETCH"
COOKIE_DIR_ENV = "VAAS_COOKIE_DIR"
ACCOUNT_FILES = {
    "xiaohongshu": "xiaohongshu_uploader/account.json",
    "douyin": "douyin_uploader/account.json",
}
TRUTHY = ("1", "true", "on")
```

错误码（`class FetchError(Exception)`，带 `.code` / `.message` / `.details: dict`）：

| code | 触发 | 附加字段 |
|---|---|---|
| `unknown_platform` | platform ∉ `FETCH_PLATFORMS` | `available: list[FETCH_PLATFORMS]` |
| `fetch_disabled` | `VAAS_PLATFORM_FETCH` 不为真值 | `message`（含怎么开） |
| `login_required` | cookie 文件缺 / 不可读 / `cookies` 空 | `platform`、`account_file` |
| `fetch_failed` | transport 抛异常或返回非 dict | `message` |

辅助函数：

- `fetch_enabled(env: Mapping | None = None) -> bool`：每次调用时读 `os.environ`（测试可
  `monkeypatch.setenv` 切换）；`str(env.get(ENABLE_ENV, "")).strip().lower() in TRUTHY`。
- `default_cookie_dir() -> Path`：`os.environ.get(COOKIE_DIR_ENV)` 优先；否则
  `Path(__file__).resolve().parents[3] / ".agents/skills/fd-vaas-publish-videos/scripts/upstream/cookies"`
  （`parents[3]` = 仓根）。
- `account_file(platform, cookie_dir=None) -> Path`：`(cookie_dir or default_cookie_dir()) / ACCOUNT_FILES[platform]`。
- `load_account(platform, cookie_dir=None) -> dict`：读 JSON；不是 dict 或 `cookies` 不是非空 list →
  `raise FetchError("login_required", ..., {"platform": platform, "account_file": str(p)})`。
  返回 `{"cookies": [...], "account_file": str(p)}`（`origins` 等字段原样保留，不校验）。
- `get_transport()` / `set_transport(fn)`：模块级 `_transport`（默认 `_default_transport`）。
  `set_transport(None)` 复位成默认。测试一律在 fixture 里 `set_transport(fake)` 并在 teardown 复位。

transport 契约：

```python
transport(url, *, platform, kind, cookies, limit=20, cursor=None, timeout=20.0) -> dict
#   kind: "comments" | "metrics"
#   cookies: Playwright cookie dict 列表（原样来自 account.json）
#   returns: 平台原始 JSON（dict）——小红书/抖音的接口形状，直接可作 M1 adapter 的 raw
```

- `_default_transport(...)`：懒 `import patchright.sync_api`；`sync_playwright().start()` →
  `chromium.launch(headless=True)` → `context.add_cookies(cookies)` → `page.goto(url)` →
  监听 `page.on("response")` 捕获匹配平台的 JSON 响应（小红书：评论 `.../comment/page`、
  指标 `.../feed`；抖音：`.../comment/list/`、`.../aweme/v1/web/aweme/detail/`）→ 返回该 JSON；
  任一环失败或 import 不到 patchright → `raise FetchError("fetch_failed", "...")`。
  （默认 transport 只在真跑时执行；单测/探针不走它。）
- `fetch_comments(platform, url, *, limit=20, cursor=None, transport=None, cookie_dir=None, enabled=None) -> dict`
  与 `fetch_metrics(platform, url, *, transport=None, cookie_dir=None, enabled=None) -> dict`：
  1. `platform not in FETCH_PLATFORMS` → `{ok:false, error:"unknown_platform", available:[...], message}`；
  2. `enabled if enabled is not None else fetch_enabled()` 为假 → `{ok:false, error:"fetch_disabled", message}`；
  3. `load_account(...)` 抛 `FetchError("login_required")` → 转 `{ok:false, error:"login_required", platform, account_file, message}`；
  4. `(transport or get_transport())(url, platform=..., kind="comments"|"metrics", cookies=..., limit=..., cursor=..., timeout=20.0)`；
     抛异常 / 返回非 dict → `{ok:false, error:"fetch_failed", message}`；
  5. `{ok:true, platform, url, kind, raw: <dict>, items: <顶层数组长度（comments 时）/ None>}`。
  两个函数**不抛异常**（上游工具层不再包 try）。

### 2. 工具层（`mcp-server/mcp_server/tools/content_loop.py`，+2 个）

- `engagement_fetch(content_item_id, platform, url=None, limit=20) -> dict`
  1. `store.get_item(conn, content_item_id)`（或既有取 item 的函数）；找不到 → `{ok:false, error:"not_found", content_item_id}`。
  2. 解析 url：显式 `url` → 用它；否则取 `item["distributions"]` 中 `platform == platform` 且 `url` 非空
     的第一条（`get_item` 已经附 `distributions`）；都没有 → `{ok:false, error:"missing_post_url", platform, message}`。
  3. `fetchers.fetch_comments(platform, url, limit=limit)`：不是 `ok` 原样返回（含 `error` / `message`）。
  4. `engagement_collect(content_item_id, platform, raw, platform_post_id=None)` 的同一实现
     （归一化 + upsert）→ 合并返回 `{ok: true, platform, url, seen, inserted, updated}`。
- `metrics_fetch(content_item_id, platform, url=None) -> dict`
  1. 同上 1–2 步（同一 url 解析辅助函数 `_resolve_post_url(item, platform, url)`）。
  2. `fetchers.fetch_metrics(platform, url)`；非 ok 原样返回。
  3. `metrics_collect(content_item_id, platform, raw, source=f"fetch:{platform}")` → 返回
     `{ok: true, snapshot_id, metrics, status}`（`metrics_collect` 既有返回键原样透传）。
- 两个工具都把 `content_item_id` 缺省/未知平台等入参问题做成结构化失败——不抛异常。

### 3. 登记面

- `main.py`：`from .tools.content_loop import (...)`；`engagement_fetch`、`metrics_fetch` 进
  `CANONICAL_TOOLS` 与 `HOSTED_EXCLUDED`。
- `mcp-server/tool-surface.json`：`content-loop`（level=internal）组的 `tools` 追加这 2 个名字
  （40 → 42 的实际承载在 `tests/test_hosted_surface.py` 的 STDIO 清单）。
- `mcp-server/tests/test_hosted_surface.py`：`STDIO_TOOLS` 加 2 个 → 计数 40 → 42；`HOSTED_TOOLS` 不变（23）。
- `mcp-server/scripts/selfcheck_surface.py` 不改。

### 4. 测试（不发网络）

`mcp-server/tests/test_content_loop_fetchers.py`（纯函数层，tmp cookie 目录 + 假 transport）：

- 开关：未设 / `0` / `off` → `fetch_comments` 回 `fetch_disabled` 且 transport 未被调用；`1`/`TRUE`/`on` → 开。
- 登录态：`VAAS_COOKIE_DIR` 指向空 tmp 目录 → `login_required`（带 `account_file`）；
  写了 `xiaohongshu_uploader/account.json`（`{"cookies":[{"name":"a","value":"v","domain":".xiaohongshu.com"}]}`）→ 过门。
- 平台：`kuaishou` → `unknown_platform`，`available` 含 xiaohongshu、douyin。
- transport：假 transport 记录收到的 `url/platform/kind/cookies/limit`；抛 `RuntimeError` → `fetch_failed`；返回 list 而非 dict → `fetch_failed`。
- 返回：`ok=true` 且 `raw` 等于假 transport 返回值；`fetch_metrics` 的 `kind="metrics"`。

`mcp-server/tests/test_content_loop_fetch_tools.py`（工具层，`VAAS_DB_PATH` 指向 tmp sqlite）：

- `engagement_fetch` 未开开关 → `fetch_disabled`，`comment_threads` 0 行。
- content_item 不存在 → `not_found`；无分发 url → `missing_post_url`。
- 开开关 + 假 transport（小红书评论形状 2 条一级 + 1 条二级）→ `inserted=3`；再调一次 → `inserted=0`、总数不变；
  二级回复 `parent_id` == 一级评论 `platform_comment_id`；与直接 `engagement_collect` 同 raw 落库的行一致。
- `metrics_fetch` → `metrics_query` 返回 1 条，`payload.status="ok"`、`metrics.views` 等于 payload 数字、
  `source="fetch:xiaohongshu"`；开关关掉再调 → `fetch_disabled` 且快照数不变。
- 注册：两个名字在 `tools/content_loop.py` / `main.py` / `tool-surface.json`；`test_hosted_surface.py` 计数 42。

### 5. 故事探针（卡 1.3：`mcp-server/scripts/story_probe_engagement_fetch.py`，终端 implement 卡）

- CLI：`<scenario-id | all>`；**import mcp_server 之前**设 `VAAS_DB_PATH=<tmp>/vaas.db` 与
  `VAAS_COOKIE_DIR=<tmp>/cookies`，`init_schema()`；全部经 `mcp_server.tools.content_loop` 的工具走真实路径；
  假 transport 用 `fetchers.set_transport(fake)` 注入，结束时复位；每场景结束打印 `PROBE OK <scenario-id>`，失败 `PROBE FAIL <scenario-id>: <原因>` 并 exit 1。
- 公共准备：建 1 条 content_item（`content_item_create(title="探针内容")`，再用
  `content_item_update` 沿状态链走到 `published`）；用 SQL 插一条 `assets` 行 + 一条 `distribution` 行
  （`platform="xiaohongshu"`, `url="https://www.xiaohongshu.com/explore/probe-001"`，asset.slug 与 content_item 同）。
- `acc-cvl-engagement-4`：
  a) `VAAS_PLATFORM_FETCH` 未设 → `engagement_fetch(item_id, "xiaohongshu")` → `ok is False` 且
     `error == "fetch_disabled"`，`comment_threads` 计数 0；
  b) 设 `VAAS_PLATFORM_FETCH=1`、cookie 目录空 → → `ok is False` 且 `error == "login_required"`，
     `comment_threads` 仍 0。
- `acc-cvl-engagement-5`：写 fixture cookie 文件（`xiaohongshu_uploader/account.json` 含一条 cookie）；
  `set_transport(fake)`（返回 `{"data": {"comments": [{"id":"c1","content":"好看","create_time":1735000000,
  "user_info":{"nickname":"甲"},"sub_comments":[{"id":"c1r1","content":"同感","create_time":1735000100,
  "user_info":{"nickname":"乙"}}]}, {"id":"c2","content":"怎么买","create_time":1735000200,
  "user_info":{"nickname":"丙"}}]}}`，并记录收到的 `url`）。
  `engagement_fetch(item_id, "xiaohongshu")` → `ok is True`、`inserted == 3`、`fake.calls[0].url == distribution url`；
  `comment_threads` 有 3 行，`c1r1.parent_id == "c1"`；再调一次 → `inserted == 0`、`updated == 3`、总行数仍 3。
- `acc-cvl-metrics-4`：cookie 同上；`set_transport(fake2)` 返回 `{"data": {"view_count": 1000, "liked_count": 100,
  "comment_count": 20, "collected_count": 30, "share_count": 10}}`；设 `VAAS_PLATFORM_FETCH=1` →
  `metrics_fetch(item_id, "xiaohongshu")` → `ok is True`；`metrics_query(content_item_id=item_id)` 共 1 条，
  `payload.status == "ok"`、`payload.metrics == {views:1000, likes:100, comments:20, collects:30, shares:10}`、
  `source == "fetch:xiaohongshu"`；随后删掉 `VAAS_PLATFORM_FETCH` → `metrics_fetch` → `ok is False`、
  `error == "fetch_disabled"`，快照仍 1 条。

### 6. 验收环境

- 判据在 worktree 根（runCwd）执行；`mcp-server/.venv/bin/python`（uv 建，`.gitignore` 已忽略）。
- 新测试 + 既有全量 `mcp-server/tests` 必须绿（基线：M1 后 713 passed / 25 skipped；M2 新增的归因测试一并算在内）。
- `openspec validate add-video-engagement-fetch --strict` 0 警告（Requirement 文本 ≤500 字符）。
- `mcp-server/.venv/bin/python mcp-server/scripts/story_probe_engagement_fetch.py all` → 3 个 `PROBE OK`。

## 取舍

- **为什么用 env 开关而不是配置表 / CLI flag**：M1 的约束是「CI 无网无登录态可复现」；一个
  `os.environ` 布尔开关最容易被 `monkeypatch` 和探测脚本控制，也方便后面接 fleet 岗位（岗位 env）。
- **为什么 transport 返回「平台原始 JSON」而不是 canonical**：归一化是 M1 adapters 的职责，
  fetchers 只负责「拿到平台的 raw」；这样测试可以直接复用 M1 的 fixture 形状，错误语义也不分叉。
- **为什么不直接把默认 transport 写成 httpx 调 API**：小红书/抖音 Web 接口都要签名参数
  （x-s / a_bogus），手写签名是长期维护债；用已登录的 Playwright context 打开页面并截其自己发出的
  JSON 响应，签名由页面 JS 自己算，且与 fd-vaas-login 的 cookie 形态天然一致。这也是「不搬开源代码、
  只借机制」的落法（与蓝图调研锚里 XiaohongshuSkills / Douyin_TikTok_Download_API 的用途一致）。
- **为什么默认 transport 不在本 change 的测试里跑**：CI 无网无登录态；真机验证属于派发后的
  verify/trial 面（或后续真机 run），不在单测 gate 里。
- **为什么先 2 个工具而不是给 `engagement_collect` 加 `fetch=True` 参数**：分开后 M1 的契约零改动；
  抓取失败与归一化失败的错误码也不会混（`fetch_*` vs `unknown_platform` / 缺字段）。

## 验证

1. `mcp-server/.venv/bin/python -m pytest -q mcp-server/tests/test_content_loop_fetchers.py mcp-server/tests/test_content_loop_fetch_tools.py mcp-server/tests/test_hosted_surface.py`
2. `mcp-server/.venv/bin/python -m pytest -q mcp-server/tests` → 全量绿
3. `mcp-server/.venv/bin/python mcp-server/scripts/selfcheck_surface.py` → `SELFCHECK OK（hosted）`
4. `openspec validate add-video-engagement-fetch --strict` → valid
5. `node scripts/check-product-blueprint.mjs --root . --strict product-blueprints/caas-video-loop.yaml` → OK（8 stories, version 3）
6. `mcp-server/.venv/bin/python mcp-server/scripts/story_probe_engagement_fetch.py all` → 3 个 `PROBE OK`