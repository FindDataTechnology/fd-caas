"""内容台账状态机（M1 / add-video-content-loop）。

状态链：idea → scripted → produced → reviewed → confirmed → publishing → published → engaging →
analyzed → learned（终态）。同状态更新视为幂等。
"""

CONTENT_STATUSES = (
    "idea",
    "scripted",
    "produced",
    "reviewed",
    "confirmed",
    "publishing",
    "published",
    "engaging",
    "analyzed",
    "learned",
)

ALLOWED_TRANSITIONS = {
    "idea": ("scripted",),
    "scripted": ("produced",),
    "produced": ("reviewed", "scripted"),
    "reviewed": ("confirmed", "produced", "scripted"),
    "confirmed": ("publishing", "reviewed"),
    "publishing": ("published",),
    "published": ("engaging",),
    "engaging": ("analyzed",),
    "analyzed": ("learned",),
    "learned": (),
}


def validate_transition(current: str, target: str) -> bool:
    """校验 current → target 是否合法；同状态幂等；非法抛 ValueError。"""
    if current == target:
        return True
    allowed = ALLOWED_TRANSITIONS.get(current)
    if allowed is None or target not in allowed:
        nxt = "/".join(allowed) if allowed else "无（终态）"
        raise ValueError(
            f"非法状态跃迁：{current} → {target}；当前状态 {current}，允许的下一状态：{nxt}"
        )
    return True