# Design: add-video-reply-send

## 目标

把 M6 `reply._default_transport` 的 `reply_transport_unavailable` 占位换成真实平台发送：
`engagement_reply` 过完审批 / 静音 / 限流闸后，默认 transport 用 fd-vaas-login 的 cookies
打开作品页，找到目标评论，点回复、填正文、点发送，拿回平台回复 id。

## 模块

### `mcp-server/mcp_server/content_loop/reply_send.py`（新）

```python
SUPPORTED_PLATFORMS = ("xiaohongshu", "douyin")

class ReplySendError(Exception):
    code: str; message: str; details: dict

PLATFORM_PROFILES: dict[str, dict]   # 每个平台的接口匹配串 + 选择器
#   comment_api / reply_api：响应 url 子串（xhs: comment/page, comment/post；dy: comment/list, comment/publish）
#   comment_item_selectors / reply_button_selectors / reply_button_texts
#   input_selectors / send_button_selectors / send_button_texts

def attach_capture(page, profile) -> dict           # {"comments": [...], "replies": [...]}
def extract_comment_entries(payload) -> list[(id, text)]   # 递归遍历平台 JSON
def find_comment_text(payloads, platform_comment_id) -> str | None
def extract_reply_id(payload) -> str | None
def send_reply_on_page(page, platform, platform_comment_id, text, *, timeout=30,
                       capture=None, post_url=None, goto=True) -> dict
def default_driver(platform, post_url, platform_comment_id, text, *, cookies, timeout=30) -> dict
def get_driver() / set_driver(fn)                   # fn=None 复位默认浏览器驱动
def send_reply(platform, post_url, platform_comment_id, text, *, timeout=30,
               driver=None, cookie_dir=None) -> dict
```

### 发送流程（`send_reply_on_page`）

1. 调方已挂 `attach_capture`（`page.on("response")`）并 `goto(post_url)`（默认驱动里做）；
   在超时窗口内等评论接口 JSON 到达，并按 `platform_comment_id` 取出目标评论正文（嵌套
   `sub_comments` 由递归遍历覆盖）；拿到第一批评论响应后再等 0.5s 收后续批次，避免无限等。
2. `_locate_comment_node`：遍历 `comment_item_selectors` 命中的评论节点，先比 `data-id` /
   `data-comment-id` / `id` / `data-cid` 属性 == `platform_comment_id`，再比节点 `inner_text`
   包含目标正文的规范化片段（前 24 字）；超时找不到 → `ReplySendError("comment_not_found")`。
3. `_click_reply_trigger`：节点内先按 `reply_button_selectors`、再按「回复」精确文本找可见按钮点击；
   找不到 → `ReplySendError("reply_failed", ...)`。
4. `_find_reply_input`：先节点内、再页面级找可见输入框（textarea / input / contenteditable，
   页面级优先 placeholder 含「回复」的，否则取最后一个可见项）；`fill(text)`。
5. `_find_send_button`：先输入框的 form/div 祖先容器内找（选择器或 `button:has-text('发送')`），
   再退到页面级；点击。
6. `_wait_for_reply_result`：等回复接口响应到达 → `extract_reply_id` 取 `platform_reply_id`；
   平台返回 `success: false` → `ReplySendError("send_failed")`；没截到响应但输入框已清空/隐藏
   也按成功记账（`platform_reply_id=None`）；两者都没有 → `ReplySendError("send_failed")`。
7. 返回 `{"sent": True, "via": "browser-dom", "platform", "platform_reply_id", "post_url",
   "raw_reply_response"}`。

### 默认驱动（`default_driver`）

- `sync_playwright` 懒加载：优先 `patchright.sync_api`（与 M4 fetchers 同口径），不可用时回退
  `playwright.sync_api`；两者都缺 → `ReplySendError("reply_failed", "patchright/playwright 不可用")`。
- `chromium.launch(headless=True)`，失败再试 `channel="chrome"`（本机只装了 Chrome 也能跑）。
- `browser.new_context()` → `context.add_cookies(cookies)`（cookies 来自 `fetchers.load_account`）
  → `page` → `attach_capture` → `goto(post_url)` → `send_reply_on_page(..., goto=False)`；
  `finally` 关 browser / 停 playwright。

### `send_reply` 入口门序

1. `platform not in SUPPORTED_PLATFORMS` → `ReplySendError("unsupported_platform", available=[...])`
2. 正文去空白为空 → `ReplySendError("empty_text")`
3. `post_url` 空 → `ReplySendError("missing_post_url")`
4. `fetchers.load_account(platform, cookie_dir)`：缺 `account.json` / 坏 JSON / cookies 空 →
   抛 `FetchError("login_required")`（沿用 M4 口径，工具层已有分支写 `reply_log(action="login_required")`）
5. `driver or get_driver() or default_driver` 执行；`ReplySendError` 透传，其他异常包
   `ReplySendError("reply_failed")`；驱动返回值须是 dict（否则 `reply_failed`），补默认键
   `sent=True`、`platform_reply_id=None`。

### `reply._default_transport` 接线

```python
def _default_transport(platform, post_url, platform_comment_id, text, *, timeout=30) -> dict:
    from . import reply_send
    try:
        return reply_send.send_reply(platform, post_url, platform_comment_id, text, timeout=timeout)
    except reply_send.ReplySendError as exc:
        raise ReplyError(exc.code, exc.message, exc.details) from exc
```

- `FetchError("login_required")` 原样上抛 → `engagement_reply` 现有 `except FetchError` 分支处理；
- `ReplySendError` → `ReplyError(code, ...)` → 现有 `except ReplyError` 分支：
  `reply_log(action="failed", detail={"error": code, "message": ...})`，返回 `{ok:false, error: code, message}`；
- 仍保留 `set_transport(fn)` 注入口（测试/探针/未来别家适配器），`set_transport(None)` 回默认。

## 测试策略

- 纯单测（无浏览器）：平台门 / 正文门 / missing_post_url / login_required / driver 注入参数
  （platform, post_url, cid, text, cookies, timeout）/ 异常映射 / JSON 解析（xhs 一级 + sub_comments、
  dy comments）/ `extract_reply_id`。
- 真实浏览器 DOM 流程（本地 fixture 页，playwright + 本机 Chrome）；无浏览器环境自动 skip：
  `page.route("**/*")` 拦截导航返回 fixture HTML、拦截 `comment/page` 返回评论 JSON、
  拦截 `comment/post` 返回回复 JSON → `attach_capture` → `send_reply_on_page` 断言：
  返回 `platform_reply_id="r-900"`、fixture DOM 出现新回复节点、输入框被清空；
  另断言缺评论时 `comment_not_found`。
- 工具层：`test_content_loop_reply_tools.py` 增「默认 transport 走 reply_send」用例
  （`reply.set_transport(None)` + `reply_send.set_driver(fake)` + fixture cookie → `engagement_reply`
  成功，审计 sent；driver 收到正确参数）。
- 故事探针 `mcp-server/scripts/story_probe_reply_send.py`：
  - `acc-cvl-reply-send-1`：collect → classify consult → draft → **不注入 transport**（真实默认
    transport 路径）+ 注入 fake driver + fixture cookie → `engagement_reply` ok/sent，driver 参数正确，
    线程 replied，`reply_log` sent，草稿 sent_at 非空；
  - `acc-cvl-reply-send-2`：driver 报 `comment_not_found` → `ok:false / error="comment_not_found"` +
    `reply_log` failed + 线程 pending_review + 草稿 sent_at NULL；空 cookie 目录 → `login_required`
    且 driver 零调用。

## 已知边界与风险

- 真实平台 DOM 与接口路径会改版：选择器与接口匹配串都收在 `PLATFORM_PROFILES`，改版只改配置；
  定位不到时返回结构化错误（不静默假装成功）。
- 需要 fd-vaas-login 登录 cookies 才能真发；本机当前没有 cookies 目录，**真实平台发送未真发过**
  （用本地 fixture 浏览器测试验证了 DOM 流程本身）。
- 默认驱动优先 patchright（本机 venv 没装，回退 playwright + channel="chrome" 可跑）；
  CI 只跑不依赖浏览器的单测。