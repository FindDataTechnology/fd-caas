# Design: add-video-fleet-cadence（M10 舰队日节奏面）

## 约束

- 只读：`validate_cadence_contract` / `build_cadence_board` 及其工具层不写任何表、不开新表、不改 schema；
  调用前后各表行数不变。
- 不联网、不读 cookie / CDP / 平台登录态：9 个 KPI slot 全部来自本地 sqlite 台账（M1–M7 已落地的表）。
- 不依赖 facet/fleet-packs 仓库路径：契约常量内嵌本模块（上架时冻结的 packId / members / slots / edges），
  fd-caas 的 CI 与 Stories 探针只靠本仓即可跑。
- 时间一律按 **Asia/Shanghai（UTC+8 固定偏移，无夏令时）** 切日；台账里既有带时区 ISO 串
  （`2026-12-25T12:00:00+00:00`），也有 SQLite `CURRENT_TIMESTAMP` 的 naive 串（`2026-12-25 12:00:00`，
  视为 UTC），必须统一归一化后比较，不能按字面字符串截前 10 位。
- 契约来源（2026-12-26 上架冻结）：`video-studio-roles` pack `RrFgtQunCVzOemf4np5AWQ` v1、
  `video-studio-fleet` pack `C6OQ8iJdICGH9dC9uBv0EQ` v1；模板 `_governance.gate_roles=["video-reviewer"]`。

## 方案

### 1. 模块 `mcp-server/mcp_server/content_loop/cadence.py`

```python
CADENCE_VERSION = 1
FLEET_REF = "video-studio-fleet";  ROLES_REF = "video-studio-roles"
FLEET_PACK_ID = "C6OQ8iJdICGH9dC9uBv0EQ"
ROLES_PACK_ID = "RrFgtQunCVzOemf4np5AWQ"
GATE_ROLES = ("video-reviewer",)
MIN_CRON_GAP_MINUTES = 30
DAY_TZ_OFFSET_HOURS = 8            # Asia/Shanghai，固定 +08:00
```

#### 1.1 常量表

`MEMBERS`（7 条，顺序即交接顺序）：

| ref | preset | title | cron (CST) | 当天时刻 |
|---|---|---|---|---|
| analyst | video-analyst | 归因位 | `0 7 * * *` | 07:00 |
| scout | video-scout | 选题位 | `30 8 * * *` | 08:30 |
| writer | video-writer | 编导位 | `15 9 * * *` | 09:15 |
| producer | video-producer | 制作位 | `0 10 * * *` | 10:00 |
| reviewer | video-reviewer | 闸位 | `45 10 * * *` | 10:45 |
| publisher | video-publisher | 分发位 | `30 11 * * *` | 11:30 |
| engager | video-engager | 互动位 | `0 13,19 * * *` | 13:00、19:00 |

`HANDOFF_EDGES`（6 条，与已上架 v1 manifest 的 `fleet.orchestration.edges` 中 `kind=handoff` 一致）：
`analyst→scout→writer→producer→reviewer→publisher→engager`。

`KPI_SLOTS`（9 条，顺序固定；`role` 是负责该槽的 member ref）：

| # | key | label | role | unit |
|---|---|---|---|---|
| 1 | topics_picked | 立项选题 | scout | 个 |
| 2 | scripts_done | 脚本包 | writer | 份 |
| 3 | clips_rendered | 成片 | producer | 支 |
| 4 | issues_caught | 拦截 | reviewer | 处 |
| 5 | distributions_done | 分发 | publisher | 次 |
| 6 | replies_sent | 回复 | engager | 条 |
| 7 | leads_found | 线索 | engager | 条 |
| 8 | metrics_collected | 数据快照 | analyst | 条 |
| 9 | lessons_distilled | 复盘结论 | analyst | 条 |

#### 1.2 契约复核 `validate_cadence_contract(contract=None) -> dict`

`contract` 缺省用内置 `{"members": MEMBERS, "handoff_edges": HANDOFF_EDGES, "gate_roles": list(GATE_ROLES),
"kpi_slots": KPI_SLOTS, "pack_ids": {...}}`；可注入自定义契约（测试与调用方自检用）。逐项复核，收集
`errors`（字符串列表，空即通过）：

1. `len(members) == 7` 且 `ref` 集合 == 内置 7 个 ref，无重复；
2. 9 个 `kpi_slots` key 全覆盖、无重复，且每条 slot 的 `role` 是一个存在的 member ref；
3. `gate_roles == ["video-reviewer"]`（唯一闸位，多一个/少一个都错）；
4. `handoff_edges` 归一化（允许 `{"from","to"}` 或 `[from,to]`）后与内置 6 条集合相等，且成单链
   （每个 member 入度/出度 ≤1，首 analyst 尾 engager）；
5. 每个 member 的 cron 可解析（`cron_times`），把 8 个时刻（engager 两个）去重升序后，相邻间隔
   （分钟）的最小值 `min_cron_gap_minutes` ≥ `MIN_CRON_GAP_MINUTES`（内置契约期望 = 45）；
6. 每个 member 的 `preset` 以 `video-` 开头且 `roles_pack` 指向 `video-studio-roles`；
7. `pack_ids.fleet == FLEET_PACK_ID` 且 `pack_ids.roles == ROLES_PACK_ID`（上架冻结值）。

返回：

```python
{
  "version": CADENCE_VERSION, "ok": bool, "errors": [...],
  "fleet_ref": FLEET_REF, "roles_ref": ROLES_REF,
  "pack_ids": {"fleet": ..., "roles": ...},
  "members": [{"ref","preset","title","cron","times":[int,...]}, ...],
  "handoff_edges": [{"from","to"}, ...],
  "gate_roles": [...],
  "kpi_slots": [{"key","label","role","unit"}, ...],
  "min_cron_gap_minutes": int | None,
}
```

`cron_times(member_or_cron) -> list[int]`：接受 member dict（取 `cron`）或 cron 字符串；只支持 5 段式
`M H[,H...] * * *`（分钟 0-59、小时 0-23 的逗号列表，其余三段必须为 `*`）；返回 `hour*60+minute` 升序列表；
任何不合规 → `ValueError("invalid_cron")`。

#### 1.3 日边界 `normalize_day(day=None, now=None) -> str`

- `now`：`None` → `datetime.now(timezone.utc)`；`datetime` → naive 视为 UTC；`str` → `fromisoformat`
  （`Z` → `+00:00`），naive 视为 UTC；非法 → `ValueError("invalid_now")`。
- `day`：`None` → `now` 换到 `timezone(timedelta(hours=8))` 后的 `YYYY-MM-DD`；`str` 必须严格匹配
  `YYYY-MM-DD` 且是合法日历日，否则 `ValueError("invalid_day")`。
- 窗口 `window`：`{"start": <day 00:00:00+08:00 的 UTC ISO>, "end": <次日 00:00:00+08:00 的 UTC ISO>}`，
  半开区间 `[start, end)`；返回形如 `{"start":"2026-12-25T16:00:00+00:00","end":"2026-12-26T16:00:00+00:00"}`。

#### 1.4 时间归一化 `_epoch(ts) -> float | None`

- 输入：`str`（带/不带时区 ISO、`Z` 结尾、`YYYY-MM-DD HH:MM:SS`）；`None` / 空串 / 不可解析 → `None`；
- naive 一律按 UTC 解释；返回 epoch 秒。

#### 1.5 日 board `build_cadence_board(day=None, now=None) -> dict`

返回：

```python
{
  "version": CADENCE_VERSION, "day": "YYYY-MM-DD", "window": {"start","end"},
  "members": [...同契约...], "gate_roles": [...],
  "slots": [{"key","label","role","unit","value": int|None, "status": "ok"|"no_data", "display": str}, ...],
  "counts": {"slots_total": 9, "ok": int, "no_data": int},
}
```

**每个槽位两条 SQL：`source_any`（源表是否有任何数据）与 `value`（窗口内计数）。**
`source_any == 0` → `status="no_data"`、`value=None`、`display="无数据"`；
否则 `status="ok"`、`value=<int>`、`display=str(value)`（0 就显示 `"0"`）。

| # | key | source_any（源表有数据？） | value（窗口内计数） |
|---|---|---|---|
| 1 | topics_picked | `SELECT 1 FROM content_items LIMIT 1` | `content_items` 中 `created_at ∈ 窗口` 的行数 |
| 2 | scripts_done | `SELECT 1 FROM content_items LIMIT 1` | `content_items` 中 `script` 非空（dict/list 非空或非空 JSON 串；坏/空/`null` 不算）且 `updated_at ∈ 窗口` 的行数 |
| 3 | clips_rendered | `SELECT 1 FROM assets LIMIT 1` | `assets` 中 `type='video'` 且 `created_at ∈ 窗口` 的行数 |
| 4 | issues_caught | `SELECT 1 FROM content_items LIMIT 1` | `content_items` 中 `review` 为 dict、`reviewed_at ∈ 窗口`，且（`passed is False` 或 `issues` 非空）的行数（按片计，不按 issue 条数） |
| 5 | distributions_done | `SELECT 1 FROM distribution LIMIT 1` | `distribution` 中 `published_at ∈ 窗口` 的行数 |
| 6 | replies_sent | `SELECT 1 FROM comment_messages LIMIT 1` | `comment_messages` 中 `direction='out'` 且 `sent_at ∈ 窗口` 的行数 |
| 7 | leads_found | `SELECT 1 FROM reply_log LIMIT 1` | `reply_log` 中 `action='record'`、`detail` JSON 的 `outcome=='escalated'` 且 `created_at ∈ 窗口` 的行数 |
| 8 | metrics_collected | `SELECT 1 FROM metrics_snapshots LIMIT 1` | `metrics_snapshots` 中 `fetched_at ∈ 窗口` 且 `payload.status=='ok'` 的行数（error 快照不算） |
| 9 | lessons_distilled | `SELECT 1 FROM content_notes LIMIT 1` | `content_notes` 中 `kind='lesson'` 且 `created_at ∈ 窗口` 的行数 |

实现约定：

- 表可能尚未建（旧库/单测只建了部分表）：对每个源表先查 `sqlite_master` 有无该表，缺表 → 视同
  `source_any=0`（该槽 `no_data`），不抛 `OperationalError`；
- 过滤在 Python 侧做：`SELECT <时间列>, <其它判断列> FROM <表>`，`_epoch()` 归一化后比较
  `start ≤ t < end`；列值缺失/`None`/坏 JSON 跳过该行；
- 连接用 `database.get_connection()`（`VAAS_DB_PATH` 生效）；一次调用只开一条连接、`with` 块内用完即关；
- 不修改任何行；`members` / `gate_roles` 来自内置契约（不读 fleet 表）。

### 2. 工具层（`mcp-server/mcp_server/tools/content_loop.py` 追加 2 个）

```python
@mcp.tool()
def fleet_cadence_contract() -> dict:
    """复核视频工作室舰队契约（7 岗 / 6 handoff / 唯一闸位 video-reviewer / 9 KPI slot / 错峰 ≥30min）。只读。"""
    return {"ok": True, **validate_cadence_contract()}

@mcp.tool()
def fleet_cadence_board(day: str | None = None) -> dict:
    """按自然日（Asia/Shanghai）读 9 个 KPI slot 的真实计数；数据源无数据时显示「无数据」而不是 0。只读。"""
    try: return {"ok": True, **build_cadence_board(day=day)}
    except ValueError as e: return {"ok": False, "error": str(e)}   # "invalid_day"
```

- 仅本地 stdio 面：两个名字都进 `main.py` 的 `CANONICAL_TOOLS` 与 `HOSTED_EXCLUDED`。
- 工具层不吞非 `ValueError` 异常（DB 打不开等让上层 MCP 报错，不伪造数据）。

### 3. 登记面

- `mcp-server/mcp_server/main.py`：`CANONICAL_TOOLS` 加 `fleet_cadence_contract`、`fleet_cadence_board`；
  `HOSTED_EXCLUDED` 同加两个（hosted 仍 23）。
- `mcp-server/tool-surface.json`：`content-loop`（level=internal）组加这两个工具。
- `mcp-server/tests/test_hosted_surface.py`：STDIO 清单与计数 51 → 53（在 M9 的 51 之后）。

### 4. 测试

`mcp-server/tests/test_content_loop_cadence.py`（模块层，tmp sqlite）：

- 契约：内置契约 `ok is True`、`len(members)==7`、`len(kpi_slots)==9`、`gate_roles==["video-reviewer"]`、
  `len(handoff_edges)==6`、`min_cron_gap_minutes==45`；注入坏契约各返回 `ok is False` 且 `errors` 提到对应项：
  缺一个 member / 多一个 gate_role（`["video-reviewer","video-publisher"]`）/ cron 改成 `50 8 * * *`（与
  08:30 相隔 20 分钟 < 30）/ 删一个 kpi_slot / 断一条 handoff 边 / 换 packId；
- `cron_times`：`"0 13,19 * * *"` → `[780, 1140]`；`"30 8 * * *"` → `[510]`；`"x 8 * * *"` /
  `"0 25 * * *"` / 段数不对 → `ValueError("invalid_cron")`；
- `normalize_day`：`now=2026-12-25T20:00:00+00:00`（= CST 12-26 04:00）→ `"2026-12-26"`；
  `day="2026-12-26"` → window `start=="2026-12-25T16:00:00+00:00"`、`end=="2026-12-26T16:00:00+00:00"`；
  `"2026-13-01"` / `"20261226"` / `"2026-02-30"` → `ValueError("invalid_day")`；
- 空库（`init_schema` 后无业务行）：`slots` 9 条全 `status=="no_data"`、`value is None`、`display=="无数据"`，
  `counts == {"slots_total": 9, "ok": 0, "no_data": 9}`；
- 造数日（D=`2026-12-26` CST，窗口 = UTC `12-25T16:00` ~ `12-26T16:00`）：按 §1.5 的九条规则各插至少 1 条
  命中行，再插边界行（D 前一天 CST 23:59 与 D 次日 CST 00:00 各 1 条不命中）；断言九槽 `value` 分别等于
  命中行数、`status=="ok"`；`metrics_snapshots` 的 `payload.status=="error"` 行不计入；混合时间格式
  （`+00:00` ISO / `+08:00` ISO / SQLite naive）都正确归日；
- 部分源表有数据：只插 `content_items` 一行（其它表空）→ `topics_picked` 与 `scripts_done` 为 `ok`
  （前者 1、后者 0），其余 7 槽 `no_data`/`None`；缺表（只建 `content_items`）→ 仍不抛错、缺表槽 `no_data`。

`mcp-server/tests/test_content_loop_cadence_tool.py`（工具层）：

- `fleet_cadence_contract()` → `ok is True`、`min_cron_gap_minutes == 45`；
- `fleet_cadence_board()`（空库）→ `ok is True`、9 槽 `no_data`、`display=="无数据"`；
- `fleet_cadence_board(day="2026-12-26")`（造数后）→ 9 槽真实计数；
- `fleet_cadence_board(day="bad")` → `{"ok": False, "error": "invalid_day"}`；
- 只读：调用前后 `sqlite_master` 与各表行数快照逐一相等；
- 注册：`fleet_cadence_contract` / `fleet_cadence_board` 在 `CANONICAL_TOOLS` 与 `HOSTED_EXCLUDED`、
  `tool-surface.json` 的 `content-loop` 组；stdio 计数 53（hosted 仍 23）。

### 5. 故事探针（卡 1.3：`mcp-server/scripts/story_probe_fleet_cadence.py`，终端 implement 卡）

- CLI：`<scenario-id | all>`；**import `mcp_server` 之前**设 `VAAS_DB_PATH=<tmp>/vaas.db`；每场景独立
  `TemporaryDirectory`；经工具层 `mcp_server.tools.content_loop` 走真实路径。通过打印 `PROBE OK <scenario-id>`
  退出 0，失败 `PROBE FAIL <scenario-id>: <原因>` 退出 1，未知参数退出 2。
- `acc-cvl-fleet-1`（契约/编制复核）：
  a) `c = fleet_cadence_contract()`：`ok is True`、`errors == []`；
  b) `[m["ref"] for m in c["members"]]` == `["analyst","scout","writer","producer","reviewer","publisher","engager"]`，
     每个 member 有 `preset`（`video-*`）与 `times`（engager 两条）；
  c) `c["handoff_edges"]` 归一化后等于 6 条链：`analyst→scout→writer→producer→reviewer→publisher→engager`；
  d) `c["gate_roles"] == ["video-reviewer"]`；
  e) `c["min_cron_gap_minutes"] == 45 >= 30`；`[s["key"] for s in c["kpi_slots"]]` 为 9 个 slot 的固定顺序；
  f) `c["pack_ids"] == {"fleet": "C6OQ8iJdICGH9dC9uBv0EQ", "roles": "RrFgtQunCVzOemf4np5AWQ"}`。
- `acc-cvl-fleet-2`（日周期后 board 读面）：
  a) `init_schema()` → 空库 `b0 = fleet_cadence_board("2026-12-26")`：`ok is True`、9 槽全
     `status=="no_data"`、`value is None`、`display=="无数据"`、`counts["no_data"]==9`（**不是 0**）；
  b) 用 SQL 往 9 个槽的源表各插命中 `2026-12-26`（CST）窗口的行（topics 2 / scripts 1 / clips 1 / issues 1 /
     distributions 1 / replies 1 / leads 1 / metrics 1 / lessons 2），另插 1 条 `2026-12-25`（CST）的旧行不命中；
  c) `b = fleet_cadence_board("2026-12-26")`：`ok is True`、`b["day"]=="2026-12-26"`、
     `counts == {"slots_total": 9, "ok": 9, "no_data": 0}`；九槽 `value` 依次
     `{"topics_picked":2,"scripts_done":1,"clips_rendered":1,"issues_caught":1,"distributions_done":1,
     "replies_sent":1,"leads_found":1,"metrics_collected":1,"lessons_distilled":2}` 且 `status=="ok"`、
     `display==str(value)`；`b["gate_roles"]==["video-reviewer"]`；
  d) 同一库查 `2026-12-25` → 旧行命中、新行不串入（值全为 0 或 1，按 a) 的旧行断言），证明按 CST 日窗切分。

### 6. 验收环境

- 判据在 worktree 根目录（runCwd）执行：`mcp-server/.venv/bin/python -m pytest -q mcp-server/tests/<file>`。
- 全量：`mcp-server/.venv/bin/python -m pytest -q mcp-server/tests`（CI 同款口径，从仓库根跑）。
- selfcheck：`mcp-server/.venv/bin/python mcp-server/scripts/selfcheck_surface.py`。
- 不联网；不需要任何平台登录态 / cookie / CDP。

## 取舍

- **为什么契约内嵌在 fd-caas 而不是运行时去 fleet-packs / facet 拉**：CI 与探针必须离线可跑；上架后
  packId + members 是冻结事实，内嵌后可在回归里立刻发现「有人改了模板没同步契约」（改模板要同步改常量，
  否则 `validate_cadence_contract` 的注入测试与故事探针会红）。真正的运行时以 facet 的 fleet 记录为准，
  本模块只做「上架版契约」的镜像。
- **为什么「无数据」只在源表整个为空时出现，而不是「窗口内 0 条」**：窗口内 0 条是真实业务事实（今天没选题
  就是 0 个），必须显示 0；源表整个为空意味着这条采集/落库链路还没跑过或还没接上，此时报 0 是把「不知道」
  伪装成「没有」——正是 `us-cvl-fleet-cadence` 验收明确要避免的。
- **为什么 `issues_caught` 按片计而不是按 issue 条数**：`review.issues` 条数受写法影响（一条片可能拆 3 条
  或合并 1 条），按片计口径稳定，也与 `review_submit` 的「passed=false 必须带 issues」语义对齐。
- **为什么 `leads_found` 读 `reply_log(action='record', outcome='escalated')` 而不是 `comment_threads.status`**：
  M6 的 `engagement_record(outcome)` 把结论写在 reply_log 审计里（带 `created_at`），thread 的状态列没有
  自己的时间戳，无法归日；只有审计行能确定「今天升级了几条线索」。
- **为什么 `metrics_collected` 只数 `payload.status=="ok"`**：M1 明确 error 快照不是 0 值而是失败记录；
  如果把失败也算「采到快照」，归因位会误以为今天拿到了数据。
- **为什么口径只有 2 个工具（contract + board）而不是拆 9 个**：board 一屏给全 9 槽，看板/值班位一次调用
  就够；拆 9 个只会把 N 次调用和 N 套时间窗算法重新引入。

## 验证

1. `mcp-server/.venv/bin/python -m pytest -q mcp-server/tests/test_content_loop_cadence.py mcp-server/tests/test_content_loop_cadence_tool.py mcp-server/tests/test_hosted_surface.py`
2. `mcp-server/.venv/bin/python -m pytest -q mcp-server/tests` → 全量绿
3. `mcp-server/.venv/bin/python mcp-server/scripts/selfcheck_surface.py` → `SELFCHECK OK（hosted）`
4. `openspec validate add-video-fleet-cadence --strict` → valid
5. `node <paas-tide-pump>/scripts/check-product-blueprint.mjs --root . --strict product-blueprints/caas-video-loop.yaml` → OK（10 stories, version 9）
6. `mcp-server/.venv/bin/python mcp-server/scripts/story_probe_fleet_cadence.py all` → 2 个 `PROBE OK`