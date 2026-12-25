"""平台评论/指标归一化适配器（M1 add-video-content-loop）。

canonical 形状：
- 评论：{platform_comment_id, parent_id, author, text, created_at, like_count?}
- 指标：{views, likes, comments, collects, shares}（5 个键都必须是非负 int；缺失 = 失败，不当 0）

已注册平台：xiaohongshu、douyin（字段映射只描述平台返回形状，不搬第三方代码）。
对已是 canonical 形状的输入（list[canonical dict] 或 {"comments": [...]}）同样接受；
未注册平台的 metrics 若 raw 本身是 canonical 指标字典也直通（通用形状）。
"""

import json

CANONICAL_METRIC_KEYS = ("views", "likes", "comments", "collects", "shares")
CANONICAL_COMMENT_KEYS = ("platform_comment_id", "parent_id", "author", "text",
                          "created_at", "like_count")


class AdapterError(Exception):
    """归一化失败：message 说明原因，missing 列出缺失/非法字段名。"""

    def __init__(self, message, missing=None):
        super().__init__(message)
        self.message = message
        self.missing = list(missing or [])


def _as_obj(raw, field="raw"):
    """JSON str → 解析；解析失败抛 AdapterError。"""
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except ValueError as exc:
            raise AdapterError(f"invalid_raw_json: {exc}", missing=[field]) from exc
    return raw


def _text_of(entry):
    for key in ("text", "content"):
        if key in entry:
            return entry.get(key)
    return None


def _canonical_comment(entry: dict, where: str) -> dict:
    """已是 canonical 形状（有 platform_comment_id）的评论条目校验 + 拷贝。"""
    cid = entry.get("platform_comment_id")
    if cid is None or not str(cid).strip():
        raise AdapterError(f"{where} 缺 platform_comment_id", missing=["platform_comment_id"])
    text = entry.get("text")
    if text is None or not str(text).strip():
        raise AdapterError(f"{where}（id={cid}）缺文本 text", missing=["text"])
    return {
        "platform_comment_id": str(cid),
        "parent_id": (str(entry["parent_id"]) if entry.get("parent_id") is not None else None),
        "author": entry.get("author"),
        "text": text,
        "created_at": entry.get("created_at"),
        "like_count": entry.get("like_count"),
    }


def _canonical_comment_list(entries) -> list:
    out = []
    for i, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise AdapterError(f"第 {i} 条评论不是对象", missing=["comments"])
        out.append(_canonical_comment(entry, f"第 {i} 条评论"))
    return out


def _is_canonical_comment(entry: dict) -> bool:
    return "platform_comment_id" in entry


# ─── 小红书 ────────────────────────────────────────────────────────────────


def _xhs_entry_primary(entry: dict, i: int) -> tuple[dict, list]:
    """小红书一级评论（id / content / create_time / user_info.nickname / sub_comments[]）。"""
    cid = entry.get("id")
    if cid is None or not str(cid).strip():
        raise AdapterError(f"第 {i} 条评论缺 id", missing=["id"])
    content = entry.get("content")
    if content is None or not str(content).strip():
        raise AdapterError(f"第 {i} 条评论（id={cid}）缺文本 content", missing=["content"])
    user_info = entry.get("user_info")
    author = user_info.get("nickname") if isinstance(user_info, dict) else None
    like_count = entry.get("like_count")
    if like_count is None:
        like_count = entry.get("liked_count")
    canonical = {
        "platform_comment_id": str(cid),
        "parent_id": None,
        "author": author,
        "text": content,
        "created_at": entry.get("create_time"),
        "like_count": like_count,
    }
    subs = entry.get("sub_comments")
    return canonical, (subs if isinstance(subs, list) else [])


def _xhs_sub_entry(sub, parent_id: str, where: str) -> dict:
    if not isinstance(sub, dict):
        raise AdapterError(f"{where} 不是对象", missing=["sub_comments"])
    if _is_canonical_comment(sub):
        canonical = _canonical_comment(sub, where)
        if canonical["parent_id"] is None:
            canonical["parent_id"] = parent_id
        return canonical
    cid = sub.get("id")
    if cid is None or not str(cid).strip():
        raise AdapterError(f"{where} 缺 id", missing=["id"])
    content = sub.get("content")
    if content is None or not str(content).strip():
        raise AdapterError(f"{where}（id={cid}）缺文本 content", missing=["content"])
    user_info = sub.get("user_info")
    author = user_info.get("nickname") if isinstance(user_info, dict) else None
    like_count = sub.get("like_count")
    if like_count is None:
        like_count = sub.get("liked_count")
    return {
        "platform_comment_id": str(cid),
        "parent_id": parent_id,
        "author": author,
        "text": content,
        "created_at": sub.get("create_time"),
        "like_count": like_count,
    }


def _xhs_comments(raw) -> list:
    raw = _as_obj(raw)
    if isinstance(raw, list):
        return _canonical_comment_list(raw)
    if not isinstance(raw, dict):
        raise AdapterError("raw 必须是对象或数组；缺少 comments 数组", missing=["comments"])
    data = raw.get("data")
    container = None
    if isinstance(data, dict) and isinstance(data.get("comments"), list):
        container = data["comments"]
    elif isinstance(raw.get("comments"), list):
        container = raw["comments"]
    if container is None:
        raise AdapterError("缺少评论数组 comments（期望 data.comments 或 comments）",
                           missing=["comments"])
    out = []
    for i, entry in enumerate(container):
        if not isinstance(entry, dict):
            raise AdapterError(f"第 {i} 条评论不是对象", missing=["comments"])
        if _is_canonical_comment(entry) and "id" not in entry:
            out.append(_canonical_comment(entry, f"第 {i} 条评论"))
            continue
        canonical, subs = _xhs_entry_primary(entry, i)
        out.append(canonical)
        for j, sub in enumerate(subs):
            out.append(_xhs_sub_entry(
                sub, canonical["platform_comment_id"],
                f"第 {i} 条评论（id={canonical['platform_comment_id']}）的子回复 {j}",
            ))
    return out


def _xhs_metrics(raw) -> dict:
    raw = _as_obj(raw)
    if not isinstance(raw, dict):
        raise AdapterError("metrics raw 必须是对象", missing=["data"])
    if isinstance(raw, dict) and any(k in raw for k in CANONICAL_METRIC_KEYS):
        return _canonical_metrics(raw)
    body = raw.get("data")
    if isinstance(body, dict) and isinstance(body.get("note"), dict):
        body = body["note"]
    if not isinstance(body, dict):
        raise AdapterError("缺少 data（或 data.note）对象", missing=["data", "views", "likes"])
    mapped = {
        "views": body.get("view_count", body.get("views")),
        "likes": body.get("liked_count", body.get("likes")),
        "comments": body.get("comment_count", body.get("comments")),
        "collects": body.get("collected_count", body.get("collects")),
        "shares": body.get("share_count", body.get("shares")),
    }
    return _canonical_metrics(mapped)


# ─── 抖音 ──────────────────────────────────────────────────────────────────


def _douyin_entry(entry: dict, i: int) -> tuple[dict, list]:
    """抖音一级评论（cid / text / create_time / user.nickname / reply_comment[]）。"""
    cid = entry.get("cid")
    if cid is None or not str(cid).strip():
        raise AdapterError(f"第 {i} 条评论缺 cid", missing=["cid", "id"])
    text = entry.get("text")
    if text is None or not str(text).strip():
        raise AdapterError(f"第 {i} 条评论（cid={cid}）缺文本 text", missing=["text"])
    user = entry.get("user")
    author = user.get("nickname") if isinstance(user, dict) else None
    canonical = {
        "platform_comment_id": str(cid),
        "parent_id": None,
        "author": author,
        "text": text,
        "created_at": entry.get("create_time"),
        "like_count": entry.get("digg_count", entry.get("like_count")),
    }
    replies = entry.get("reply_comment")
    return canonical, (replies if isinstance(replies, list) else [])


def _douyin_reply(reply, parent_id: str, where: str) -> dict:
    if not isinstance(reply, dict):
        raise AdapterError(f"{where} 不是对象", missing=["reply_comment"])
    if _is_canonical_comment(reply):
        canonical = _canonical_comment(reply, where)
        if canonical["parent_id"] is None:
            canonical["parent_id"] = parent_id
        return canonical
    cid = reply.get("cid")
    if cid is None or not str(cid).strip():
        raise AdapterError(f"{where} 缺 cid", missing=["cid", "id"])
    text = reply.get("text")
    if text is None or not str(text).strip():
        raise AdapterError(f"{where}（cid={cid}）缺文本 text", missing=["text"])
    user = reply.get("user")
    author = user.get("nickname") if isinstance(user, dict) else None
    return {
        "platform_comment_id": str(cid),
        "parent_id": parent_id,
        "author": author,
        "text": text,
        "created_at": reply.get("create_time"),
        "like_count": reply.get("digg_count", reply.get("like_count")),
    }


def _douyin_comments(raw) -> list:
    raw = _as_obj(raw)
    if isinstance(raw, list):
        return _canonical_comment_list(raw)
    if not isinstance(raw, dict):
        raise AdapterError("raw 必须是对象或数组；缺少 comments 数组", missing=["comments"])
    container = raw.get("comments")
    if not isinstance(container, list):
        raise AdapterError("缺少评论数组 comments", missing=["comments"])
    out = []
    for i, entry in enumerate(container):
        if not isinstance(entry, dict):
            raise AdapterError(f"第 {i} 条评论不是对象", missing=["comments"])
        if _is_canonical_comment(entry) and "cid" not in entry:
            out.append(_canonical_comment(entry, f"第 {i} 条评论"))
            continue
        canonical, replies = _douyin_entry(entry, i)
        out.append(canonical)
        for j, reply in enumerate(replies):
            out.append(_douyin_reply(
                reply, canonical["platform_comment_id"],
                f"第 {i} 条评论（cid={canonical['platform_comment_id']}）的子回复 {j}",
            ))
    return out


def _douyin_metrics(raw) -> dict:
    raw = _as_obj(raw)
    if not isinstance(raw, dict):
        raise AdapterError("metrics raw 必须是对象", missing=["statistics"])
    if isinstance(raw, dict) and any(k in raw for k in CANONICAL_METRIC_KEYS):
        return _canonical_metrics(raw)
    stats = raw.get("statistics")
    if stats is None and isinstance(raw.get("item"), dict):
        stats = raw["item"].get("statistics")
    if not isinstance(stats, dict):
        raise AdapterError("缺少 statistics 对象", missing=["statistics"])
    mapped = {
        "views": stats.get("play_count", stats.get("views")),
        "likes": stats.get("digg_count", stats.get("likes")),
        "comments": stats.get("comment_count", stats.get("comments")),
        "collects": stats.get("collect_count", stats.get("collects")),
        "shares": stats.get("share_count", stats.get("shares")),
    }
    return _canonical_metrics(mapped)


# ─── canonical metrics 校验 ─────────────────────────────────────────────────


def _canonical_metrics(obj) -> dict:
    if not isinstance(obj, dict):
        raise AdapterError("metrics 必须是对象", missing=list(CANONICAL_METRIC_KEYS))
    metrics, missing, invalid = {}, [], []
    for key in CANONICAL_METRIC_KEYS:
        value = obj.get(key)
        if value is None:
            missing.append(key)
        elif isinstance(value, bool) or not isinstance(value, int) or value < 0:
            invalid.append(key)
        else:
            metrics[key] = value
    if missing or invalid:
        parts = []
        if missing:
            parts.append("缺字段: " + ", ".join(missing))
        if invalid:
            parts.append("非数字: " + ", ".join(invalid))
        raise AdapterError("metrics 不合法（" + "；".join(parts) + "）",
                           missing=missing + invalid)
    return metrics


# ─── 注册表与入口 ────────────────────────────────────────────────────────────

ADAPTERS = {
    "xiaohongshu": {"comments": _xhs_comments, "metrics": _xhs_metrics},
    "douyin": {"comments": _douyin_comments, "metrics": _douyin_metrics},
}


def available_platforms() -> list:
    """已注册评论/指标适配器的平台（升序）。"""
    return sorted(ADAPTERS)


def normalize_comments(platform: str, raw) -> list:
    """按 platform 适配器把平台返回形状归一成 canonical 评论行列表；失败抛 AdapterError。"""
    adapter = ADAPTERS.get(platform)
    if adapter is None:
        raise AdapterError(f"unknown_platform: {platform}（available: {available_platforms()}）",
                           missing=[])
    return adapter["comments"](raw)


def normalize_metrics(platform: str, raw) -> dict:
    """按 platform 适配器把平台返回形状归一成 canonical 指标字典。

    未注册平台仅在 raw 已是 canonical 指标字典（5 个键齐全）时直通；否则抛 AdapterError。
    """
    raw = _as_obj(raw)
    adapter = ADAPTERS.get(platform)
    if adapter is not None:
        return adapter["metrics"](raw)
    if isinstance(raw, dict) and all(k in raw for k in CANONICAL_METRIC_KEYS):
        return _canonical_metrics(raw)
    raise AdapterError(
        f"平台 {platform} 未注册适配器，需提供 canonical metrics {list(CANONICAL_METRIC_KEYS)}",
        missing=list(CANONICAL_METRIC_KEYS),
    )