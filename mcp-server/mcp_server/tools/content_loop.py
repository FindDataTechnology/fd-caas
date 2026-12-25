"""content_loop namespace: 视频内容闭环本地台账工具（add-video-content-loop / M1 起）。

本地 stdio 工具面专用（hosted 形态不注册，见 main.py HOSTED_EXCLUDED）。
薄封装：入参校验后调 mcp_server.content_loop.*（store / collect / reply / review / inbox / ...）。
"""

from typing import Optional

from ..content_loop import collect, fetchers, store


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
