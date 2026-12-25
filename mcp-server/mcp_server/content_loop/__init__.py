"""视频内容闭环台账读面（content_loop）。

- state: 内容状态机（CONTENT_STATUSES / ALLOWED_TRANSITIONS / validate_transition）
- store: content_items 读面（get_item / distributions）
- inbox: 闸口待办读面（M8 build_inbox）
- replay: 闭环回放时间线（M9 build_timeline）
- metrics: 指标体系与周复盘（M11）
- console / console_server: 只读内容控制台（M12）
"""

CONTENT_LOOP_VERSION = 1