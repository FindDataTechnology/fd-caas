"""视频内容闭环台账（content_loop）。

- state: 内容状态机（CONTENT_STATUSES / ALLOWED_TRANSITIONS / validate_transition）
- store: content_items 台账写读面（create_item / get_item / list_items / update_item）
- adapters: 平台评论/指标归一化适配器（M1）
- collect: 评论/指标幂等落库与查询（M1）
- inbox: 闸口待办读面（M8 build_inbox）
- replay: 闭环回放时间线（M9 build_timeline）
- metrics: 指标体系与周复盘（M11）
- console / console_server: 只读内容控制台（M12）
"""

from .state import CONTENT_STATUSES, ALLOWED_TRANSITIONS, validate_transition
from .store import (
    create_item,
    get_item,
    list_items,
    update_item,
    distributions_for_slug,
)

CONTENT_LOOP_VERSION = 1

__all__ = [
    "CONTENT_LOOP_VERSION",
    "CONTENT_STATUSES",
    "ALLOWED_TRANSITIONS",
    "validate_transition",
    "create_item",
    "get_item",
    "list_items",
    "update_item",
    "distributions_for_slug",
]