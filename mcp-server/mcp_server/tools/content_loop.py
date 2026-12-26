"""content_loop namespace: 视频内容闭环本地台账工具（add-video-content-loop / M1 起）。

本地 stdio 工具面专用（hosted 形态不注册，见 main.py HOSTED_EXCLUDED）。
薄封装：入参校验后调 mcp_server.content_loop.*（store / collect / reply / review / inbox / ...）。
"""

import json
from datetime import datetime, timezone
from typing import Optional

from ..db import database

from ..content_loop import attribution, cadence, collect, fetchers, inbox, replay, reply, review, store, sync
from ..content_loop import metrics as metrics_core
from ..content_loop import weekly_report as weekly_report_core
from ..content_loop import platform_health as platform_health_core
from ..content_loop.fetchers import FetchError
from ..content_loop.reply import ReplyError


def content_item_create(
    title: str,
    slug: Optional[str] = None,
    campaign: Optional[str] = None,
    source_evidence: Optional[dict | str] = None,
    script: Optional[dict | str] = None,
    storyboard: Optional[dict | str] = None,
) -> dict:
    """新建一条 content_item（status 固定 idea），返回整行（id / slug / timestamps / distributions）。

    source_evidence / script / storyboard 接受对象或 JSON 字符串；slug 重复抛 ValueError。
    """
    return store.create_item(
        title=title, slug=slug, campaign=campaign,
        source_evidence=source_evidence, script=script, storyboard=storyboard,
    )


def content_item_get(item_id_or_slug: str) -> dict:
    """按 id 或 slug 读一条 content_item（JSON 列已解码，附 distributions）；找不到抛 ValueError("not_found")。"""
    item = store.get_item(item_id_or_slug)
    if item is None:
        raise ValueError("not_found")
    return item


def content_item_list(
    status: Optional[str] = None,
    campaign: Optional[str] = None,
    limit: int = 20,
) -> dict:
    """列 content_item（updated_at DESC, id ASC；可按 status / campaign 过滤），返回 {items, count}。"""
    items = store.list_items(status=status, campaign=campaign, limit=limit)
    return {"items": items, "count": len(items)}


def content_item_update(
    item_id: str,
    status: Optional[str] = None,
    title: Optional[str] = None,
    campaign: Optional[str] = None,
    source_evidence: Optional[dict | str] = None,
    script: Optional[dict | str] = None,
    storyboard: Optional[dict | str] = None,
    review: Optional[dict | str] = None,
    variants: Optional[dict | str] = None,
    engagement: Optional[dict | str] = None,
) -> dict:
    """更新 content_item 并返回整行。

    status 走状态机校验：只允许沿链前进一步、同状态幂等、以及合法打回；非法跃迁抛 ValueError
    （文案含当前状态与允许的下一状态）且不写库。其它字段接受对象或 JSON 字符串，更新会刷新 updated_at。
    """
    if status == "reviewed":
        item = store.get_item(item_id)
        if item is None:
            raise ValueError("not_found")
        merged = review if review is not None else item.get("review")
        if isinstance(merged, str):
            try:
                merged = json.loads(merged)
            except ValueError:
                merged = None
        if not isinstance(merged, dict) or merged.get("passed") is not True:
            return {
                "ok": False,
                "error": "review_required",
                "message": "推进到 reviewed 前必须已通过审片闸（review.passed=true）；请先调 review_submit",
            }
    return store.update_item(
        item_id, status=status, title=title, campaign=campaign,
        source_evidence=source_evidence, script=script, storyboard=storyboard,
        review=review, variants=variants, engagement=engagement,
    )


def engagement_collect(
    content_item_id: str,
    platform: str,
    raw: dict | str,
    platform_post_id: Optional[str] = None,
) -> dict:
    """把平台评论返回形状归一化，按 (platform, platform_comment_id) 幂等落库 comment_threads。

    raw 接受 dict 或 JSON 字符串。成功返回 {ok: true, platform, seen, inserted, updated}；
    未注册平台返回 {ok: false, error: "unknown_platform", available: [...]}；
    坏 payload 返回 {ok: false, error, missing}，整批不落库（不抛异常）。
    """
    return collect.collect_comments(
        content_item_id, platform, raw, platform_post_id=platform_post_id,
    )


def engagement_list(
    content_item_id: Optional[str] = None,
    platform: Optional[str] = None,
    category: Optional[str] = None,
    status: Optional[str] = None,
    limit: int = 50,
) -> dict:
    """列采集到的评论线程（first_seen_at DESC），可按 content_item / platform / category / status 过滤；返回 {threads, count}。"""
    threads = collect.list_comments(
        content_item_id=content_item_id, platform=platform,
        category=category, status=status, limit=limit,
    )
    return {"threads": threads, "count": len(threads)}


def metrics_collect(
    content_item_id: str,
    platform: str,
    raw: dict | str,
    source: Optional[str] = None,
    fetched_at: Optional[str] = None,
) -> dict:
    """采集一条指标快照（同一 content_item + platform + UTC 日只留一行，后写覆盖先写）。

    raw 接受平台原生形状（xiaohongshu / douyin）或 canonical {views, likes, comments, collects, shares}；
    标明失败（raw.status == "error"）或数字字段缺失/非数字时写 status=error、metrics=null 的快照（不写假 0）。
    返回 {ok, snapshot_id, metrics, status}（失败时 ok 为 false 并带 error）。
    """
    return collect.collect_metrics(
        content_item_id, platform, raw, source=source, fetched_at=fetched_at,
    )


def metrics_query(
    content_item_id: Optional[str] = None,
    platform: Optional[str] = None,
    since: Optional[str] = None,
    until: Optional[str] = None,
    limit: int = 100,
) -> dict:
    """按 fetched_at 升序列指标快照（since / until 为 ISO 日期或时间戳前缀匹配，含边界）；返回 {snapshots, count}。"""
    snapshots = collect.query_metrics(
        content_item_id=content_item_id, platform=platform,
        since=since, until=until, limit=limit,
    )
    return {"snapshots": snapshots, "count": len(snapshots)}

# ─── M4 add-video-engagement-fetch：真实抓取入口（默认关，env 开关） ──────────


def _resolve_post_url(item: dict, platform: str, url: Optional[str]) -> Optional[str]:
    """显式 url 优先；否则取 item.distributions 中同平台且 url 非空的第一条。"""
    if url:
        return url
    for d in item.get("distributions") or []:
        if d.get("platform") == platform and d.get("url"):
            return d["url"]
    return None


def engagement_fetch(
    content_item_id: str,
    platform: str,
    url: Optional[str] = None,
    limit: int = 20,
) -> dict:
    """抓平台评论并落库 comment_threads（fetch_comments → engagement_collect 同一落库路径）。

    默认关闭：VAAS_PLATFORM_FETCH 不真值 → {ok:false, error:"fetch_disabled"}；
    缺登录态 → login_required；未注册平台 → unknown_platform；无分发 url → missing_post_url。
    """
    item = store.get_item(content_item_id)
    if item is None:
        return {"ok": False, "error": "not_found", "content_item_id": content_item_id}
    post_url = _resolve_post_url(item, platform, url)
    if not post_url:
        return {
            "ok": False, "error": "missing_post_url", "platform": platform,
            "message": "未给 url，且该 content_item 没有同平台且带 url 的分发记录",
        }
    fetched = fetchers.fetch_comments(platform, post_url, limit=limit)
    if not fetched.get("ok"):
        return fetched
    collected = collect.collect_comments(item["id"], platform, fetched["raw"])
    if not collected.get("ok"):
        return collected
    return {
        "ok": True,
        "platform": platform,
        "url": post_url,
        "seen": collected["seen"],
        "inserted": collected["inserted"],
        "updated": collected["updated"],
    }


def metrics_fetch(
    content_item_id: str,
    platform: str,
    url: Optional[str] = None,
) -> dict:
    """抓平台指标并落库 metrics_snapshots（fetch_metrics → metrics_collect，source=fetch:<platform>）。"""
    item = store.get_item(content_item_id)
    if item is None:
        return {"ok": False, "error": "not_found", "content_item_id": content_item_id}
    post_url = _resolve_post_url(item, platform, url)
    if not post_url:
        return {
            "ok": False, "error": "missing_post_url", "platform": platform,
            "message": "未给 url，且该 content_item 没有同平台且带 url 的分发记录",
        }
    fetched = fetchers.fetch_metrics(platform, post_url)
    if not fetched.get("ok"):
        return fetched
    collected = collect.collect_metrics(
        item["id"], platform, fetched["raw"], source=f"fetch:{platform}",
    )
    if not collected.get("ok"):
        return collected
    return collected


# ─── add-video-content-sync / add-video-sync-cadence：批量采集与同步记录（2 工具） ─


def content_sync(
    content_item_id: Optional[str] = None,
    platform: Optional[str] = None,
    limit: int = 20,
    comments: bool = True,
    metrics: bool = True,
    if_due_hours: Optional[int] = None,
) -> dict:
    """批量同步已发布内容（published/engaging/analyzed/learned）评论与指标，并记一条同步运行。

    枚举每条 content_item 的带 url 分发记录：抓评论落 comment_threads、抓指标落 metrics_snapshots。
    - 默认沿用抓取开关 VAAS_PLATFORM_FETCH（关闭 → ok=false error="fetch_disabled"，也记一条失败运行）。
    - 可按 content_item_id（id 或 slug）/ platform 过滤；limit 仅作评论抓取条数（1..100，默认 20）。
    - comments / metrics 至少开一个；单条失败不中断，平台 login_required / platform_paused 后同平台剩余
      目标标记 skipped；返回 targets / succeeded / failed / skipped / totals / results / run_id
      （ok=true 表示批次已执行完成）。
    - if_due_hours（1..168，可选）：最近 N 小时内已有全部成功的同步（targets>0、failed=0、skipped=0）时
      直接返回 {ok:true, not_due:true, reason:"already_synced", last_run_at, last_run_id}，不触网不记新行；
      供舰队日节奏多次触发去重。
    """
    try:
        return sync.sync_published(
            content_item_id=content_item_id, platform=platform, limit=limit,
            comments=comments, metrics=metrics, if_due_hours=if_due_hours, trigger="tool",
        )
    except sync.SyncError as exc:
        return {"ok": False, "error": str(exc)}


def content_sync_history(limit: int = 20) -> dict:
    """读同步运行记录（新→旧，limit 1..100）：每次 content_sync 的触发方、计数、跳过平台与失败摘要。"""
    try:
        return sync.list_sync_runs(limit=limit)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}


# ─── M6 add-video-reply-gate：分类 / 草稿 / 审批发送 / 结果记录（4 工具） ─────


def _reply_error(err: ReplyError) -> dict:
    return {"ok": False, "error": err.code, "message": err.message}


def engagement_classify(thread_id: str, category: str, sentiment: Optional[str] = None) -> dict:
    """给评论线程打类别（consult/intent/correction/negative/spam/other）与可选情绪；幂等写回 comment_threads。"""
    if category not in reply.CATEGORIES:
        return {"ok": False, "error": "invalid_category", "allowed": list(reply.CATEGORIES)}
    conn = database.get_connection()
    try:
        thread = reply.get_thread(conn, thread_id)
        if thread is None:
            return {"ok": False, "error": "not_found", "thread_id": thread_id}
        conn.execute(
            "UPDATE comment_threads SET category = ?, sentiment = COALESCE(?, sentiment) WHERE id = ?",
            (category, sentiment, thread_id),
        )
        row = conn.execute(
            "SELECT category, sentiment FROM comment_threads WHERE id = ?", (thread_id,)
        ).fetchone()
        return {"ok": True, "thread_id": thread_id, "category": row["category"],
                "sentiment": row["sentiment"]}
    finally:
        conn.close()


def engagement_draft(thread_id: str, text: str, drafted_by: str = "agent") -> dict:
    """给评论线程写一条草稿（out 消息，未发送），按策略置 pending_review 或 never_reply；不发送。"""
    try:
        policy = reply.load_policy()
    except ReplyError as exc:
        return _reply_error(exc)
    conn = database.get_connection()
    try:
        thread = reply.get_thread(conn, thread_id)
        if thread is None:
            return {"ok": False, "error": "not_found", "thread_id": thread_id}
        if not str(text or "").strip():
            return {"ok": False, "error": "empty_text"}
        action = reply.category_action(policy, thread.get("category"))
        if action == "never_reply":
            reply.mark_thread_status(conn, thread_id, reply.STATUS_NEVER_REPLY)
            reply.write_audit(conn, thread=thread, action="never_reply",
                              detail={"category": thread.get("category"), "source": "draft"})
            return {"ok": True, "action": "never_reply", "thread_id": thread_id,
                    "status": reply.STATUS_NEVER_REPLY, "message_id": None}
        msg_id = reply.insert_out_message(conn, thread_id, text, drafted_by)
        reply.mark_thread_status(conn, thread_id, reply.STATUS_PENDING_REVIEW)
        lead = thread.get("category") in (policy.get("lead_categories") or [])
        reply.write_audit(conn, thread=thread, action="drafted", detail={
            "message_id": msg_id, "category": thread.get("category"), "lead": bool(lead),
        })
        return {"ok": True, "action": "queued_for_review", "thread_id": thread_id,
                "message_id": msg_id, "status": reply.STATUS_PENDING_REVIEW,
                "lead": bool(lead), "category": thread.get("category")}
    finally:
        conn.close()


def engagement_reply(
    thread_id: str,
    message_id: Optional[int] = None,
    approved_by: Optional[str] = None,
    url: Optional[str] = None,
    now: Optional[str] = None,
) -> dict:
    """审批并发送一条草稿回复：never_reply 最高优先 → 审批闸 → 静音时段 → 限流 → transport → 审计。

    每步失败都写 reply_log 并返回 {ok:false, error,...}（不抛异常）。默认 transport 走
    reply_send 真实平台 DOM 发送（小红书 / 抖音，需 fd-vaas-login cookies；缺登录态 → login_required）。
    """
    try:
        policy = reply.load_policy()
        ts = reply.parse_now(now)
    except ReplyError as exc:
        return _reply_error(exc)

    conn = database.get_connection()
    try:
        thread = reply.get_thread(conn, thread_id)
        if thread is None:
            return {"ok": False, "error": "not_found", "thread_id": thread_id}
        category = thread.get("category")
        action = reply.category_action(policy, category)

        # 1) never_reply 最高优先
        if action == "never_reply":
            reply.write_audit(conn, thread=thread, action="never_reply",
                              detail={"category": category, "source": "reply"}, ts=ts)
            return {"ok": False, "error": "never_reply", "thread_id": thread_id,
                    "category": category}

        # 2) 找草稿
        if message_id is not None:
            draft = conn.execute(
                "SELECT * FROM comment_messages WHERE id = ? AND thread_id = ?"
                " AND direction = 'out' AND sent_at IS NULL",
                (message_id, thread_id),
            ).fetchone()
        else:
            draft = conn.execute(
                "SELECT * FROM comment_messages WHERE thread_id = ? AND direction = 'out'"
                " AND sent_at IS NULL ORDER BY id DESC LIMIT 1",
                (thread_id,),
            ).fetchone()
        if draft is None:
            return {"ok": False, "error": "no_draft", "thread_id": thread_id}
        draft = dict(draft)

        # 3) 审批闸
        auto = action == "auto_ok"
        approver = approved_by.strip() if isinstance(approved_by, str) else approved_by
        if not auto and not approver:
            reply.write_audit(conn, thread=thread, action="blocked_review", ts=ts, detail={
                "reason": "needs_approval", "message_id": draft["id"], "category": category,
            })
            return {"ok": False, "error": "needs_approval", "thread_id": thread_id,
                    "message_id": draft["id"], "status": thread.get("status"),
                    "category": category}
        if auto and not approver:
            approver = "policy:auto"

        # 4) 静音时段
        try:
            quiet = reply.in_quiet_hours(policy, ts)
        except ReplyError as exc:
            return _reply_error(exc)
        if quiet:
            reply.write_audit(conn, thread=thread, action="quiet_hours",
                              detail={"message_id": draft["id"]}, ts=ts)
            return {"ok": False, "error": "quiet_hours", "thread_id": thread_id}

        # 5) 限流（只读计数；被拒 MUST NOT 调 transport、不改消息/线程）
        per_hour = (policy.get("rate_limit") or {}).get("per_hour")
        if isinstance(per_hour, int) and not isinstance(per_hour, bool) and per_hour > 0:
            sent = reply.count_sent_last_hour(conn, ts)
            if sent >= per_hour:
                reply.write_audit(conn, thread=thread, action="rate_limited", ts=ts, detail={
                    "reason": "rate_limit", "limit": per_hour, "sent_last_hour": sent,
                })
                return {"ok": False, "error": "rate_limit", "reason": "rate_limit",
                        "limit": per_hour, "sent_last_hour": sent, "thread_id": thread_id}

        # 6) 分发 url
        post_url = reply._resolve_post_url(conn, thread, url)
        if not post_url:
            reply.write_audit(conn, thread=thread, action="missing_post_url",
                              detail={"message_id": draft["id"]}, ts=ts)
            return {"ok": False, "error": "missing_post_url", "thread_id": thread_id}

        # 7) 发送
        transport = reply.get_transport()
        try:
            result = transport(thread["platform"], post_url, thread["platform_comment_id"],
                               draft["text"], timeout=30)
        except FetchError as exc:
            if exc.code == "login_required":
                account_file = exc.details.get("account_file")
                reply.write_audit(conn, thread=thread, action="login_required",
                                  detail={"platform": thread["platform"],
                                          "account_file": account_file}, ts=ts)
                return {"ok": False, "error": "login_required",
                        "platform": thread["platform"], "account_file": account_file}
            reply.write_audit(conn, thread=thread, action="failed",
                              detail={"error": exc.code, "message": exc.message}, ts=ts)
            return {"ok": False, "error": exc.code, "message": exc.message}
        except ReplyError as exc:
            reply.write_audit(conn, thread=thread, action="failed",
                              detail={"error": exc.code, "message": exc.message}, ts=ts)
            return {"ok": False, "error": exc.code, "message": exc.message}
        except Exception as exc:  # noqa: BLE001
            reply.write_audit(conn, thread=thread, action="failed",
                              detail={"error": type(exc).__name__, "message": str(exc)[:500]}, ts=ts)
            return {"ok": False, "error": "reply_failed", "message": str(exc)[:500]}
        if not isinstance(result, dict):
            reply.write_audit(conn, thread=thread, action="failed",
                              detail={"error": "reply_failed",
                                      "message": f"transport 返回非 dict: {type(result).__name__}"}, ts=ts)
            return {"ok": False, "error": "reply_failed",
                    "message": f"transport 返回非 dict: {type(result).__name__}"}

        platform_reply_id = result.get("platform_reply_id")
        result_json = json.dumps(
            {"status": "sent", "platform_reply_id": platform_reply_id, "raw": result},
            ensure_ascii=False,
        )
        conn.execute(
            "UPDATE comment_messages SET sent_at = ?, approved_by = ?, result = ? WHERE id = ?",
            (reply.utc_iso(ts), approver, result_json, draft["id"]),
        )
        reply.mark_thread_status(conn, thread_id, "replied")
        reply.write_audit(conn, thread=thread, action="sent", ts=ts,
                          detail={"message_id": draft["id"], "platform_reply_id": platform_reply_id})
        return {"ok": True, "sent": True, "thread_id": thread_id, "message_id": draft["id"],
                "thread_status": "replied", "platform_reply_id": platform_reply_id,
                "result": result}
    finally:
        conn.close()


def engagement_record(thread_id: str, outcome: str, note: Optional[str] = None) -> dict:
    """记录线程处置结果（replied / ignored / escalated）：更新线程状态、写审计、并入 content_item.engagement。"""
    if outcome not in reply.OUTCOMES:
        return {"ok": False, "error": "invalid_outcome", "allowed": list(reply.OUTCOMES)}
    conn = database.get_connection()
    try:
        thread = reply.get_thread(conn, thread_id)
        if thread is None:
            return {"ok": False, "error": "not_found", "thread_id": thread_id}
        ts = datetime.now(timezone.utc)
        reply.mark_thread_status(conn, thread_id, outcome)
        reply.write_audit(conn, thread=thread, action="record",
                          detail={"outcome": outcome, "note": note}, ts=ts)
        reply.merge_engagement_outcome(conn, thread.get("content_item_id"), outcome, note, ts)
        return {"ok": True, "thread_id": thread_id, "status": outcome}
    finally:
        conn.close()


# ─── M7 add-video-review-gate：审片结论提交（1 工具） ────────────────────────


def review_submit(content_item_id: str, passed: bool, issues=None, checks=None,
                       reviewer: str = "agent", note: Optional[str] = None) -> dict:
    """提交审片结论（四查白名单）；passed=true 推进 reviewed，passed=false 必须带 issues 且状态不变。"""
    return review.review_submit(content_item_id, passed, issues=issues, checks=checks,
                                reviewer=reviewer, note=note)


# ─── M8 add-video-operator-inbox：闸口待办读面（1 工具） ─────────────────────


def inbox_list(limit: int = 20) -> dict:
    """「今天等我拍板什么」只读读面：review/confirm/reply/escalated 四组 + 全量 counts（不写任何表）。"""
    try:
        data = inbox.build_inbox(limit)
    except ValueError as exc:
        if str(exc) == "invalid_limit":
            return {"ok": False, "error": "invalid_limit", "allowed": "1..100"}
        raise
    return {
        "ok": True,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "limit": limit,
        **data,
    }


# ─── M9 add-video-loop-replay：闭环回放时间线（1 工具） ──────────────────────


def content_item_timeline(item_id_or_slug: str, limit: int = 100) -> dict:
    """只读回放：七类事件（created/review/distribution/comment/reply/metrics/note）按真实时刻升序；
    counts 为全量，limit（1..500）只截断 events 并带 truncated；不写任何表。"""
    try:
        data = replay.build_timeline(item_id_or_slug, limit)
    except LookupError:
        return {"ok": False, "error": "not_found", "item_id_or_slug": item_id_or_slug}
    except ValueError as exc:
        if str(exc) == "invalid_limit":
            return {"ok": False, "error": "invalid_limit", "allowed": "1..500"}
        raise
    return {"ok": True, **data}


# ─── M11 add-video-metrics-system：指标体系（2 工具） ────────────────────────


def metric_dictionary() -> dict:
    """四层指标字典（产出 / 质量 / 效果 / 闭环，24 个指标的定义、公式、口径、归属与阈值策略）。只读。"""
    return {"ok": True, **metrics_core.metric_dictionary()}


def metrics_weekly_review(anchor: Optional[str] = None) -> dict:
    """按自然周（Asia/Shanghai 周一至周日）的指标复盘面：九槽周合计 + 平台互动率中位数与基线判定 +
    质量三率与闭环两指标。只读。"""
    try:
        return {"ok": True, **metrics_core.weekly_review(anchor=anchor)}
    except ValueError as exc:
        code = str(exc)
        if code not in ("invalid_day", "invalid_now"):
            raise
        return {"ok": False, "error": code}


def metrics_scorecard(anchor: Optional[str] = None) -> dict:
    """四层 24 指标体检（scorecard）：每项当前值/判定状态 + 效果层按平台 28 天基线带 + 需关注告警。
    只读；口径复用指标字典与周复盘。"""
    try:
        return {"ok": True, **metrics_core.build_scorecard(anchor=anchor)}
    except ValueError as exc:
        code = str(exc)
        if code not in ("invalid_day", "invalid_now"):
            raise
        return {"ok": False, "error": code}


def metrics_trend(weeks: int = 4, anchor: Optional[str] = None) -> dict:
    """多周指标趋势（自然周，时间升序，1..12 周）：每周四层指标摘要、效果层平台互动率/播放中位数与
    基线状态、告警明细与告警数变化（含图表/平台对比用 series）。只读；口径复用周复盘与指标体检。"""
    try:
        return {"ok": True, **metrics_core.build_trend(weeks=weeks, anchor=anchor)}
    except ValueError as exc:
        code = str(exc)
        if code not in ("invalid_day", "invalid_now", "invalid_weeks"):
            raise
        return {"ok": False, "error": code}


def metrics_weekly_report(anchor: Optional[str] = None, weeks: int = 4) -> dict:
    """周报（只读计算，不落库）：四层体检 + 多周趋势 + 平台对比 + 亮点/风险/建议动作 + Markdown。
    anchor 缺省为上一完整自然周；口径复用指标体检与多周趋势。"""
    try:
        return {"ok": True, **weekly_report_core.build_weekly_report(anchor=anchor, weeks=weeks)}
    except ValueError as exc:
        code = str(exc)
        if code not in ("invalid_day", "invalid_now", "invalid_weeks"):
            raise
        return {"ok": False, "error": code}


# ─── M2 add-video-content-attribution：确定性归因 v0（2 工具） ────────────────


def lessons_derive(min_items: int = 3, min_days: int = 2, ttl_days: int = 30) -> dict:
    """确定性归因 v0：已发布内容 ≥min_days 天 ok 快照 → 平台对比 / 头部内容 / 评论量三条规则
    → upsert content_notes(kind='lesson')。样本不足返回 insufficient_sample 且不写库。"""
    conn = database.get_connection()
    try:
        return attribution.derive_lessons(
            conn, min_items=min_items, min_days=min_days, ttl_days=ttl_days,
        )
    finally:
        conn.close()


def lessons_list(content_item_id: Optional[str] = None, valid_only: bool = True,
                 limit: int = 50) -> dict:
    """读回归因写出的 content_notes(kind='lesson')；valid_only 过滤过期行。只读。"""
    conn = database.get_connection()
    try:
        return attribution.list_lessons(
            conn, content_item_id=content_item_id, valid_only=valid_only, limit=limit,
        )
    finally:
        conn.close()


# ─── M10 add-video-fleet-cadence：舰队日节奏面（2 工具，只读） ────────────────


def fleet_cadence_contract() -> dict:
    """复核视频工作室舰队契约（7 岗 / 6 handoff / 唯一闸位 video-reviewer / 9 KPI slot /
    cron 错峰 ≥30min / 上架冻结 packId）。只读。"""
    return {"ok": True, **cadence.validate_cadence_contract()}


def fleet_cadence_board(day: Optional[str] = None) -> dict:
    """按自然日（Asia/Shanghai）读 9 个 KPI slot 的真实计数；源表整个为空时显示「无数据」而不是 0。只读。"""
    try:
        return {"ok": True, **cadence.build_cadence_board(day=day)}
    except ValueError as exc:
        code = str(exc)
        if code not in ("invalid_day", "invalid_now"):
            raise
        return {"ok": False, "error": code}


# ─── add-video-platform-adapters：平台健康 / 熔断 / 干跑探针（2 工具） ────────


def platform_health(
    platform: Optional[str] = None,
    probe: bool = False,
    url: Optional[str] = None,
) -> dict:
    """平台适配器健康读面 / 干跑探针（不发送任何内容）。

    - platform 省略且 probe=False：返回全平台健康板（adapter 版本与来源 / 每平台 cookie 过期 /
      熔断状态 / 连续失败 / 最近失败与探针结果 / hint）。
    - platform 指定且 probe=False：只返回该平台条目。
    - probe=True（需 platform）：过登录态门 → 打开作品页（url 或该平台最新分发 url）→ 截评论接口 →
      定位评论节点 / 回复按钮 / 输入框后停下（不输入不发送）；错误分类 login_required / api_changed /
      dom_changed / probe_failed；结果写 platform_health 表，成功可解除熔断。
    """
    if probe:
        if not platform:
            return {"ok": False, "error": "platform_required", "message": "probe=True 需指定 platform"}
        available = platform_health_core.available_platforms()
        if platform not in available:
            return {
                "ok": False,
                "error": "unknown_platform",
                "platform": platform,
                "available": list(available),
                "message": f"不支持的平台 {platform}",
            }
        res = platform_health_core.run_probe(platform, url=url)
        out = dict(res)
        entry = platform_health_core.build_entry(platform)
        if entry is not None:
            out["platform_entry"] = entry
        return out
    if platform is not None:
        available = platform_health_core.available_platforms()
        if platform not in available:
            return {
                "ok": False,
                "error": "unknown_platform",
                "platform": platform,
                "available": list(available),
                "message": f"不支持的平台 {platform}",
            }
        entry = platform_health_core.build_entry(platform)
        return {"ok": True, "adapter": platform_health_core.adapter_info(), "platform": entry}
    board = platform_health_core.build_board()
    return {"ok": True, **board}


def platform_health_reset(platform: str, by: Optional[str] = None) -> dict:
    """解除某平台的连续失败熔断：status 回 healthy、consecutive_failures 清零、记 last_reset_by/at。

    只清熔断状态，保留 last_error / last_probe 现场供排查；修好登录态或更新 profile 后
    用 platform_health(platform, probe=True) 验证。
    """
    available = platform_health_core.available_platforms()
    if platform not in available:
        return {
            "ok": False,
            "error": "unknown_platform",
            "platform": platform,
            "available": list(available),
            "message": f"不支持的平台 {platform}",
        }
    state = platform_health_core.reset(platform, by=by)
    return {
        "ok": True,
        "platform": platform,
        "status": state.get("status", "healthy"),
        "consecutive_failures": int(state.get("consecutive_failures") or 0),
        "last_reset_by": state.get("last_reset_by"),
        "last_reset_at": state.get("last_reset_at"),
    }
