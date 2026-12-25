# fleet-cadence Specification

## Purpose
舰队日节奏读面：复核视频工作室 7 岗契约（members / handoff 边 / 唯一闸位 / 错峰 cron / 9 个 KPI slot），
并按自然日（Asia/Shanghai）聚合 9 个 KPI slot 的真实计数——数据源无数据时显示「无数据」而不是 0。

## Requirements

### Requirement: 舰队契约复核返回形状

`fleet_cadence_contract()` MUST 返回 `{ok, errors, version, fleet_ref, roles_ref, pack_ids, members,
handoff_edges, gate_roles, kpi_slots, min_cron_gap_minutes}`；`members` 每条 MUST 含 `ref`、`preset`、
`cron` 与解析后的 `times`；`kpi_slots` 每条 MUST 含 `key`、`label`、`role`、`unit`。全部复核项通过时
`ok is True` 且 `errors == []`；任一不满足 MUST `ok is False` 并在 `errors` 指出对应项。

#### Scenario: 内置已上架契约复核通过

- **WHEN** 调 `fleet_cadence_contract()`
- **THEN** `ok is True`、`errors == []`、`len(members) == 7`、`len(handoff_edges) == 6`、
  `gate_roles == ["video-reviewer"]`、`len(kpi_slots) == 9`、`min_cron_gap_minutes == 45`

#### Scenario: 上架冻结值可读

- **WHEN** 读 `fleet_cadence_contract()` 的 `pack_ids` 与 members 的 `ref`
- **THEN** `pack_ids == {"fleet":"C6OQ8iJdICGH9dC9uBv0EQ","roles":"RrFgtQunCVzOemf4np5AWQ"}`，
  `[m["ref"] for m in members]` 为 analyst / scout / writer / producer / reviewer / publisher / engager

### Requirement: 契约违规判不通过

`validate_cadence_contract(contract)` MUST 接受可注入契约并对以下违规判 `ok is False`：member 数 ≠ 7 或
ref 重复、`gate_roles` ≠ `["video-reviewer"]`、handoff 边集合与 6 条链不等或不成单链、KPI slot 缺项/重复、
cron 相邻间隔 < 30 分钟、`pack_ids` 与冻结值不符。

#### Scenario: 缺岗被拒

- **WHEN** 用缺一个 member 的契约调 `validate_cadence_contract(contract)`
- **THEN** `ok is False`，`errors` 提到 member 数或缺失的 ref

#### Scenario: 多闸位被拒

- **WHEN** 用 `gate_roles=["video-reviewer","video-publisher"]` 的契约调 `validate_cadence_contract(contract)`
- **THEN** `ok is False`，`errors` 提到 gate_roles

#### Scenario: 断一条边被拒

- **WHEN** 从 handoff 边里删掉 `publisher→engager` 后调 `validate_cadence_contract(contract)`
- **THEN** `ok is False`，`errors` 提到 handoff 边

### Requirement: 错峰 cron 解析与间距

`cron_times(member_or_cron)` MUST 解析 5 段式 `M H[,H...] * * *`（分钟 0-59、小时 0-23 逗号列表，其余三段
为 `*`）并返回当天分钟数升序列表（`hour*60+minute`）；非法格式 MUST 抛 `ValueError("invalid_cron")`。
`validate_cadence_contract` MUST 取全部时刻升序去重后相邻差值的最小值为 `min_cron_gap_minutes`。

#### Scenario: 一天两班的互动位解析为两个时刻

- **WHEN** 调 `cron_times("0 13,19 * * *")`
- **THEN** 返回 `[780, 1140]`（13:00 与 19:00）

#### Scenario: 相邻间隔不足 30 分钟被判违规

- **WHEN** 把 writer 的 cron 改成 `50 8 * * *`（与 scout 的 08:30 仅隔 20 分钟）后调
  `validate_cadence_contract`
- **THEN** `ok is False`、`min_cron_gap_minutes == 20`、`errors` 提到 cron 间距

#### Scenario: 非法 cron 被拒

- **WHEN** 调 `cron_times("x 8 * * *")`、`cron_times("0 25 * * *")`、`cron_times("0 8 * *")`
- **THEN** 都抛 `ValueError("invalid_cron")`

### Requirement: 日窗口按 Asia/Shanghai 切分

`build_cadence_board(day=None, now=None)` MUST 把 `day`（`YYYY-MM-DD`，UTC+8 固定偏移）解释为半开区间
`[day 00:00+08:00, 次日 00:00+08:00)`；`day` 缺省 MUST 取 `now` 换算到 UTC+8 后的自然日；非法 `day` MUST 抛
`ValueError("invalid_day")`（工具层返回 `{ok:false, error:"invalid_day"}`）。台账时间戳 MUST 归一化为 epoch
（naive 串视为 UTC）后判窗口命中；坏时间戳 MUST 跳过不抛错。

#### Scenario: 跨 UTC 日的 CST 归属

- **WHEN** 以 `now=2026-12-25T20:00:00+00:00`（CST 2026-12-26 04:00）调 `normalize_day(None, now)`，
  并对 `day="2026-12-26"` 调 `build_cadence_board`
- **THEN** `day == "2026-12-26"`，`window == {"start":"2026-12-25T16:00:00+00:00","end":"2026-12-26T16:00:00+00:00"}`；
  `created_at="2026-12-25 17:00:00"`（naive=UTC）的行命中，`created_at="2026-12-25T15:59:59+00:00"` 的行不命中

#### Scenario: 非法 day 被拒

- **WHEN** 调 `fleet_cadence_board(day="2026-13-01")` 与 `fleet_cadence_board(day="20261226")`
- **THEN** 都返回 `ok=false, error="invalid_day"`，不抛异常

### Requirement: 九槽结构与固定顺序

`slots` MUST 按固定顺序返回 9 条 `{key, label, role, unit, value, status, display}`，key 依次为
`topics_picked` / `scripts_done` / `clips_rendered` / `issues_caught` / `distributions_done` /
`replies_sent` / `leads_found` / `metrics_collected` / `lessons_distilled`；`counts` MUST 为
`{slots_total, ok, no_data}`。

#### Scenario: 九槽顺序固定

- **WHEN** 调 `fleet_cadence_board()`（任意库）
- **THEN** `[s["key"] for s in slots]` 等于上述 9 个 key 的固定顺序，`counts["slots_total"] == 9`

### Requirement: 内容制作分发槽取值口径

`topics_picked` MUST 数 `content_items.created_at` 在窗口的行；`scripts_done` MUST 数 `content_items.script`
非空且 `updated_at` 在窗口的行；`clips_rendered` MUST 数 `assets.type='video'` 且 `created_at` 在窗口的行；
`issues_caught` MUST 数 `review` 为 dict、`reviewed_at` 在窗口且（`passed is False` 或 `issues` 非空）的行；
`distributions_done` MUST 数 `distribution.published_at` 在窗口的行。

#### Scenario: 前五槽命中与不串日

- **WHEN** 往这 5 槽源表各插命中 `2026-12-26`（CST）的行（topics 2 条 / 其余各 1 条），再插 1 条
  `2026-12-25`（CST）的 `content_items` 后调 `fleet_cadence_board("2026-12-26")`
- **THEN** 五槽 `value` 依次为 `2,1,1,1,1`、`status=="ok"`、`display==str(value)`

#### Scenario: 通过但带 issues 的审片不算拦截

- **WHEN** 插一条 `review={"passed": True, "issues": ["小瑕疵"], "reviewed_at": "<窗口内>"}` 的 content_item
  后调 `fleet_cadence_board("2026-12-26")`
- **THEN** `issues_caught` 不增加

### Requirement: 互动归因槽取值口径

`replies_sent` MUST 数 `comment_messages.direction='out'` 且 `sent_at` 在窗口的行；`leads_found` MUST 数
`reply_log.action='record'`、`detail.outcome='escalated'` 且 `created_at` 在窗口的行；`metrics_collected`
MUST 数 `metrics_snapshots.fetched_at` 在窗口且 `payload.status='ok'` 的行；`lessons_distilled` MUST 数
`content_notes.kind='lesson'` 且 `created_at` 在窗口的行。

#### Scenario: 后四槽命中与 error 快照不计数

- **WHEN** 往这 4 槽源表各插命中 `2026-12-26`（CST）的行（replies / leads / metrics 各 1 条、lessons 2 条），
  再插 1 条 `payload.status=="error"` 且 `fetched_at` 在窗口内的 `metrics_snapshots` 后调
  `fleet_cadence_board("2026-12-26")`
- **THEN** 四槽 `value` 依次为 `1,1,1,2` 且 `status=="ok"`

### Requirement: 无数据不是 0

某槽的源表 MUST 先查「是否有任何数据」：源表整个为空（或缺表）→ 该槽 MUST 返回 `status="no_data"`、
`value=None`、`display="无数据"`；源表有数据但窗口内 0 条 → MUST 返回 `status="ok"`、`value=0`、
`display="0"`。

#### Scenario: 空库九槽全是无数据

- **WHEN** 对只跑过 `init_schema`、无任何业务行的库调 `fleet_cadence_board("2026-12-26")`
- **THEN** 9 槽全 `status=="no_data"`、`value is None`、`display=="无数据"`、
  `counts == {"slots_total":9,"ok":0,"no_data":9}`

#### Scenario: 源表有数据但当日 0 条显示 0

- **WHEN** 只插一条 `content_items`（`created_at` 在 `2026-12-25`）后查 `fleet_cadence_board("2026-12-26")`
- **THEN** `topics_picked` 与 `scripts_done` 为 `status=="ok"`、`value==0`、`display=="0"`；其余 7 槽
  `status=="no_data"`、`value is None`

#### Scenario: 缺表不抛错

- **WHEN** 对只建了 `content_items` 一表的库调 `fleet_cadence_board("2026-12-26")`
- **THEN** `ok is True`，缺表的槽为 `no_data`，不抛 `OperationalError`

### Requirement: 只读

`fleet_cadence_contract` 与 `fleet_cadence_board` MUST NOT 写入或修改任何表（调用前后所有表行数与
`sqlite_master` 一致）。

#### Scenario: 调用前后各表行数不变

- **WHEN** 对台账各表行数快照后依次调 `fleet_cadence_contract()` 与 `fleet_cadence_board("2026-12-26")`
- **THEN** 调用后所有表行数与快照逐一相等
