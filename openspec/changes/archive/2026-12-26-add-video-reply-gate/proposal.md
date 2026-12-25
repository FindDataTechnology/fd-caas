---
lane: deep
stories: [us-cvl-reply-policy]
---

# Proposal: add-video-reply-gate

## Why

用户 2026-12-25 拍板的**决策 D1「评论先审后发（reply-policy 白名单才自动）」**还没有对应实现：
M1 落了 `comment_threads` / `comment_messages` 两张表与采集面，M4 把平台侧评论抓了回来，
但「评论怎么回」这条链是空的——没有归类、没有草稿、没有审核队列、没有发送闸、没有审计。
方案 §5.2 的评论互动面与蓝图故事 `us-cvl-reply-policy`（「不闯祸（不冒犯用户、不被判定为
机器刷评），又不漏掉真实咨询」）就是本 change 要落的契约：

- **默认不自动回**：`always_review=true` 且 `auto_ok_categories=[]` 双闸默认关闭，任何回复草稿
  先进审核队列（`comment_threads.status="pending_review"`），待人确认（`approved_by`）才发；
- **spam / negative 永不自动回**：归类到 `never_reply_categories` 的线程在草稿这一步就被标
  `never_reply`，不生成外发消息，发送路径也拦；
- **限流与审计**：`rate_limit.per_hour`（默认 10）+ 滑动一小时窗口；被限流拒绝时**不发请求**且
  必留一条 `reply_log` 审计行（`action="rate_limited"`）；其余每个决策点（drafted / never_reply /
  blocked_review / quiet_hours / sent / failed / record）也都写审计；
- **可测不发网**：发送走可注入 transport（`set_transport`）；真实平台发送适配器
  （fd-vaas-engage）不在本 change——v0 默认 transport 明说 `reply_transport_unavailable`，
  CI 与故事探针只用注入 transport。

本 change 是 decision_program 的最后一个里程碑（M6）。借鉴 creatorhub 的「先审后发 + 本地 MCP」、
Easel 的「评论洞察 → 内容复盘」机制，不搬代码。

**非目标**：真实平台发送适配器（小红书/抖音 DOM 回复，属 fd-vaas-engage / P1-P2）、
回复文案的 LLM 生成（草稿文本由智能体生成后经 `engagement_draft` 入队）、私信、弹幕、
profile 画像、审片闸（`us-cvl-review-gate`）与 fleet cadence（`us-cvl-fleet-cadence`）。

## What Changes

1. **新模块 `mcp-server/mcp_server/content_loop/reply.py`**：
   - 常量：`CATEGORIES = ("consult", "intent", "correction", "negative", "spam", "other")`、
     `OUTCOMES = ("replied", "ignored", "escalated")`、`POLICY_ENV = "VAAS_REPLY_POLICY"`、
     `DEFAULT_POLICY`（always_review=true / auto_ok_categories=[] /
     never_reply_categories=["spam","negative"] / lead_categories=["intent","consult"] /
     rate_limit={"per_hour": 10} / quiet_hours=None）。
   - 策略：`default_policy_path()`（`<repo>/scripts/policy/reply-policy.json`）、
     `load_policy(path=None)`（显式 → env → 默认文件 → `DEFAULT_POLICY`，缺键补默认，非法 →
     `ReplyError("invalid_policy")`）、`category_action(policy, category) -> "never_reply"|"auto_ok"|"review"`。
   - 时间与静音：`parse_now(now=None) -> datetime`（None / ISO 串 / datetime）、`utc_iso(dt)`、
     `in_quiet_hours(policy, dt) -> bool`。
   - 传输：`get_transport()` / `set_transport(fn)`；契约
     `transport(platform, post_url, platform_comment_id, text, *, timeout=30) -> dict`；
     `_default_transport` 先走 `fetchers.load_account`（缺登录态 → `login_required`），v0 未接真实发送 →
     `ReplyError("reply_transport_unavailable")`。
   - 数据：`ReplyError(code, message)`；`get_thread`、`insert_out_message`、
     `mark_thread_status`、`write_audit`、`count_sent_last_hour`、`merge_engagement_outcome`（全部经
     `database.get_connection`）。
2. **新表 `reply_log`（`mcp-server/mcp_server/db/database.py` 的 `init_schema` 追加 `CREATE TABLE IF NOT EXISTS`）**：
   `id INTEGER PK AUTOINCREMENT, thread_id, content_item_id, platform, action TEXT NOT NULL,
   detail JSON, created_at TEXT NOT NULL` + 两个索引（created_at / thread_id）。
3. **默认策略文件 `scripts/policy/reply-policy.json`**：安全默认值（见上 `DEFAULT_POLICY`），
   供人改阈值/白名单（`VAAS_REPLY_POLICY` 可指向别的文件）。
4. **本地 MCP 工具 +4（`mcp-server/mcp_server/tools/content_loop.py`）**：
   - `engagement_classify(thread_id, category, sentiment=None)` → 写 `comment_threads.category/sentiment`；
   - `engagement_draft(thread_id, text, drafted_by="agent")` → never_reply 线程标 `never_reply`；
     其余写 out 消息并把线程置 `pending_review`（审核队列 =`engagement_list(status="pending_review")`）；
   - `engagement_reply(thread_id, message_id=None, approved_by=None, url=None, now=None)` →
     审批闸 → 静音时段 → 限流 → 解析分发 url → transport → 回写 `comment_messages.sent_at/approved_by/result`、
     线程 `replied`、审计 `sent`；
   - `engagement_record(thread_id, outcome, note=None)` → 已回/忽略/升级，写 `content_items.engagement`。
   - 4 个工具仅本地 stdio 面（进 `HOSTED_EXCLUDED`；hosted 仍 23；stdio 44 → 48）。
5. **工具面登记**：`main.py` 的 `CANONICAL_TOOLS` / `HOSTED_EXCLUDED`、`mcp-server/tool-surface.json`
   的 `content-loop` 组加 4 个工具、`tests/test_hosted_surface.py` 的 STDIO 清单与计数同步（44 → 48）。
6. **测试**：
   - `tests/test_content_loop_reply.py`（纯策略层 + 审计/限流计数，tmp sqlite）：
     策略合并/默认值/非法 JSON、`category_action` 三态、`parse_now`、`in_quiet_hours`（含跨午夜）、
     `count_sent_last_hour` 窗口、`reply_log` 建表幂等。
   - `tests/test_content_loop_reply_tools.py`（工具层 + 注册面，tmp sqlite + 注入 transport）：
     归类 / 草稿 / 审批闸 / never_reply / 限流 / 成功回写 / transport 失败 / record / 登记面计数 48。
7. **故事探针**：`mcp-server/scripts/story_probe_reply_gate.py`（卡 1.3，终端 implement 卡）承接
   `acc-cvl-reply-1` / `acc-cvl-reply-2` 两条场景证据。