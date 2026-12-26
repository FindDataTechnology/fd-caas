# Unified MCP Interface

单一 MCP 服务器 + 命名空间化工具面：合并三个旧 server，提供统一、可发现的生成/发布/资产接口。

## Purpose
VAAS 统一 MCP 接口面：单服务器命名空间化工具、本地 stdio 与托管 HTTP 双模式、签名下载与计价用量端点的行为契约。

## Requirements

### Requirement: 单一 MCP 服务器

系统 SHALL 以唯一一个 MCP 服务器（`.mcp.json` 中一条 `vaas` 注册，指向 `mcp-server/`）暴露全部工具。`vaas-video-assets`（`.claude/mcp/vaas-assets-server.py`）SHALL 被移除，其工具并入统一服务器。规划中的 `vaas-publish` server MUST NOT 另起新进程。

#### Scenario: 客户端仅连一个 server
- **WHEN** 任意 MCP 客户端配置本项目
- **THEN** `.mcp.json` 只含一个 vaas 服务器条目
- **AND** 生成、渲染、发布、资产、模板、注册表全部工具都来自该服务器

#### Scenario: 旧 server 已下线
- **WHEN** 统一服务器上线后
- **THEN** `.claude/mcp/vaas-assets-server.py` 不再被 `.mcp.json` 引用
- **AND** 通用素材与模板发现经统一服务器的 `assets.*` 与 `templates.*` 命名空间调用

### Requirement: 工具命名空间

系统 SHALL 按命名空间组织工具：`generate.*`（voice/image/video 提交与状态/音色目录）、`render.*`（video/still/document 确定性渲染出口）、`publish.*`（video/docs）、`assets.*`（list/get/stats）、`templates.*`（list/get）、`registry.*`（list_generators/describe_generator）。编排类知识（内容策划、场景撰写、类型选型）MUST NOT 以 MCP 工具形态暴露——它们以技能（skill）载体分发。

#### Scenario: 命名空间可被检索
- **WHEN** 客户端列出统一服务器的全部工具
- **THEN** 工具按上述命名空间前缀分组
- **AND** 每个工具可从其命名空间名推断职责
- **AND** 工具清单中不存在 orchestrate 前缀工具与纯返回提示模板的工具

### Requirement: 发布编排接口
`publish.*` 工具 SHALL 提供发布就绪校验（视频/封面/状态检查）、配置读取、模拟发布（dry-run）与真实发布。发布成功后 SHALL 通过统一库记录 `distribution` 与 stage 更新。发布前 SHALL 要求用户确认（不可撤销操作）。

#### Scenario: dry-run 不实际上传
- **WHEN** 客户端调用 `publish.video(..., dry_run=true)`
- **THEN** 返回将执行的平台命令与配置预览
- **AND** 不触发任何实际上传或平台登录

#### Scenario: 发布前确认
- **WHEN** 客户端请求真实发布
- **THEN** 系统在未获用户明确确认时不得执行上传
- **AND** 确认后逐平台执行并回写 distribution 记录

### Requirement: 托管 HTTP 传输

MCP 服务器 SHALL 支持托管 HTTP 模式（流式 HTTP 传输），供謙面网关注册与远程租户调用；本地 `.mcp.json` 的 stdio 接入 MUST 保持不变且为默认。托管模式 MUST 提供健康检查端点供目录探活。发布面工具在托管模式 MUST 不可用。

#### Scenario: 本地接入不变

- **WHEN** 本机客户端按 `.mcp.json` 以 stdio 连接
- **THEN** 全部生成/渲染/发布/资产/模板/注册表工具照常可用
- **AND** 不需要密钥库与租户身份

#### Scenario: 托管模式工具面收窄

- **WHEN** 租户经托管实例列出工具
- **THEN** 可见生成、渲染、资产、模板与注册表工具
- **AND** 发布面工具不存在于工具列表且调用被拒绝

### Requirement: 托管模式身份要求

托管模式下，涉及内容读写的调用 SHALL 携带租户身份（网关注入的已验证身份头）；身份缺失或不可信时变更类调用 MUST 被拒绝（fail-closed），只读的注册表发现类工具 MUST 仍可用。服务 MUST 校验请求持有该实例的服务凭证。

#### Scenario: 缺身份变更被拒

- **WHEN** 托管实例收到未携带租户身份的资产生成调用
- **THEN** 返回身份缺失错误且不产生任何资产或计费
- **AND** 携带有效身份的同调用成功

### Requirement: 签名下载端点

托管实例 SHALL 提供产物下载端点：URL 由 HMAC 签名绑定资产标识、归属租户与过期时间（默认 24 小时，可配）；过期或签名不符 MUST 返回错误；跨租户持有他人签名链接 MUST 被拒绝。生成类工具的响应 SHALL 直接包含有效下载地址；签名 base URL MUST 来自显式部署配置，MUST NOT 在配置缺失时回落到请求 Host 头（避免内网 host:port 进入租户响应）——配置缺失时响应 SHALL 省略下载地址并给出可行动提示。签名密钥 SHALL 存放于密钥库服务默认路径。

#### Scenario: 生成响应即含可下载链接

- **WHEN** 租户完成一次图片生成
- **THEN** 响应中的下载地址在有效期内可直接取回该图片
- **AND** 内容与生成的文件一致

#### Scenario: 过期与跨租户链接失效

- **WHEN** 使用过期签名或把他人的签名链接换用自己身份访问
- **THEN** 均被拒绝且不泄露产物内容

#### Scenario: 未配置公网基址不泄内网地址

- **WHEN** 托管实例未配置公网基址时完成一次生成
- **THEN** 响应不附内网地址下载链接，并提示需配置公网基址后可用
- **AND** 资产仍可经列表/再次签发取得

### Requirement: 计价用量记录与报表

托管实例 SHALL 为每次生成调用记录用量（归属租户、工具、供应商、模型、数量、单位、凭证来源）； SHALL 提供只读计价汇总端点（按租户×工具聚合，单价来自可配置定价表），端点 MUST 要求服务凭证。定价表初值不属于代码契约，MUST 可在部署侧调整而无需改代码。托管模式下定价表缺失、为空或不可读 MUST 在启动或计价时响亮失败（拒绝以全零静默折算），并输出可行动的修复提示；计费数量 MUST 来自产物实测（音频实测字符/时长、视频以 ffprobe 实测成片时长），MUST NOT 采用上游自报或硬编码值；记账单位 SHALL 归一（second/image/char/doc 口径一致），凭证来源枚举 MUST 与实际解析通道一致。

#### Scenario: 用量可查可折价

- **WHEN** 管理员以服务凭证查询计价汇总
- **THEN** 返回按租户与工具聚合的用量与折算金额
- **AND** 金额随定价表调整而变化，无需重新部署代码

#### Scenario: 用量与凭证来源对账

- **WHEN** 某租户的一批调用分别走了线池凭证与服务默认凭证
- **THEN** 汇总能按凭证来源拆分该租户用量
- **AND** 与逐条用量记录合计一致

#### Scenario: 定价表缺失响亮失败

- **WHEN** 托管实例启动时定价表文件不存在或解析失败
- **THEN** 实例明确报错（或计价端点返回未配置错误）而非默默全零折算
- **AND** 错误信息指出所缺文件与配置项

#### Scenario: 视频按实测时长计费

- **WHEN** 一个请求 8 秒的异步视频作业实际产出 7.4 秒成片
- **THEN** 用量记录的数量为实测 7.4 秒
- **AND** 资产元数据携带同一实测时长

### Requirement: 生成工具文本源契约

生成类工具接受文本源时 SHALL 语义明确：`generate_voice` 的 `file_path` MUST 读取该文件的内容作为台词文本；`text` 与 `file_path` 同时提供 MUST 显式报错（invalid_input），MUST NOT 任选其一静默处理；`file_path` 指向空文件或读取失败 MUST 如实报错，MUST NOT 以路径字符串本身作为台词继续合成。

#### Scenario: file_path 读内容合成

- **WHEN** 租户仅以 `file_path` 提交一段口播稿
- **THEN** 合成产物以该文件的文本内容为台词
- **AND** 计费字符数等于文件实际文本长度

#### Scenario: 双文本源被拒

- **WHEN** 调用同时携带 `text` 与 `file_path`
- **THEN** 返回 invalid_input 明确错误
- **AND** 不产生任何产物或计费

### Requirement: 参数安全与文件名白名单

调用方可影响产物文件名的参数（`format`/`output_format` 等）MUST 经枚举白名单校验（音频 mp3/wav，图像 png/jpeg 等），非白名单值 MUST 在生成前被拒绝；任何产物落盘路径 MUST 收敛于 downloads 产物目录内，调用方输入 MUST NOT 使写入逃逸该目录。托管实例的工具响应与账本记录 MUST 只含相对路径，MUST NOT 出现服务器文件系统绝对路径。

#### Scenario: 恶意扩展名被拒

- **WHEN** 调用方以 `format="mp3/../../x"` 发起语音生成
- **THEN** 请求在合成前被拒绝（invalid_input）
- **AND** 产物目录外无任何文件被创建

#### Scenario: 资产响应零绝对路径

- **WHEN** 租户经托管实例读取自己名下的资产详情
- **THEN** file_path 与相关字段均为 downloads 相对路径
- **AND** 响应不含 /app、/root 等服务器路径布局信息

### Requirement: 参数诚实与降级披露

车道不支持的请求参数 MUST NOT 静默吞掉：`speed` 在 provider 不支持时响应 SHALL 携 `warnings` 说明按默认速率合成；`reference_image` 等未实现的输入参数 SHALL 从工具面移除或显式拒绝（不支持即报错），MUST NOT 收下参数假装处理；`generate_image(n>1)` MUST 实际产出 n 张（provider 不支持 n 时 SHALL warning 或报错），且全部产物逐张写入资产账本。

#### Scenario: 不支持变速时明说

- **WHEN** 租户在不支持变速的车道上以 `speed=1.5` 合成语音
- **THEN** 产物正常返回但响应 warnings 说明该车道不支持变速
- **AND** 账本记录请求值与实际生效值

#### Scenario: 多张图全部入账

- **WHEN** 租户以 `n=4` 生成图像且车道支持
- **THEN** 4 张产物文件与 4 条（或含变体计数的）资产记录一致
- **AND** 无任何一张文件游离于账本之外

### Requirement: 上游错误脱敏分类

面向调用方的错误 MUST 收敛为分类与短消息（invalid_input / credential_unavailable / lane_down / upstream_transient / upstream_error / timeout），上游原始响应体、网关内部细节与子进程命令行 MUST NOT 出现在工具返回中；完整错误上下文 SHALL 仅记录于服务端日志供运维对账。

#### Scenario: 503 原文不外泄

- **WHEN** 词元网关对图像请求返回含账号状态的 503 body
- **THEN** 租户收到的错误为分类码 + 人类可读短消息（如 lane_down）
- **AND** 响应中不出现上游 body、账号标识或桥命令行

### Requirement: 调用挂钟上限

工具调用 MUST 有挂钟上限：车道子进程 SHALL 配置超时（env 可调、有默认值），超时按 timeout 分类返回；异步作业的状态查询 SHALL 为单次上游读取并秒级返回，MUST NOT 在任何环节于子进程内阻塞轮询至分钟级。客户端重试状态查询 MUST NOT 触发重复提交付费创建。

#### Scenario: 状态查询快速返回

- **WHEN** 租户反复轮询一个仍在生成的视频作业
- **THEN** 每次 `video_job_status` 在上游单次读取后返回（秒级）
- **AND** 作业保持 running 状态

#### Scenario: 上游挂起不拖死调用

- **WHEN** 车道上游长时间无响应
- **THEN** 调用在配置的超时上限处返回 timeout 分类错误
- **AND** 服务端子进程被回收，无孤儿进程残留

### Requirement: 信源与核验工具进入托管工具面

系统 SHALL 在统一工具面新增 `source_*` 命名空间（至少含 `source_search`）与引用核验入口，
二者 MUST 为确定性、可计量的工具，MUST 在托管模式可用并遵守既有托管身份与 fail-closed 约束。
托管工具面 MUST NOT 因新增这些工具而暴露写作编排类知识。

#### Scenario: 托管实例可检索信源

- **WHEN** 托管租户调用 `source_search`
- **THEN** 返回带统一 provenance 的命中
- **AND** 该次调用按租户计量

#### Scenario: 写作编排不进工具面

- **WHEN** 检查托管实例的工具清单
- **THEN** 含 `source_*` 与核验入口
- **AND** 不含写作/选题/结构等编排类工具（它们以技能承载）

### Requirement: 写作编排以技能承载不进工具面

各严肃文本族的选题、结构、证据纪律 SHALL 以技能（skill）形式分发，MUST NOT 以 MCP 工具形态
暴露于本地或托管工具面。工具面只暴露确定性能力（信源检索、核验、渲染），编排知识由技能在
对话中驱动。

#### Scenario: 编排知识位于技能

- **WHEN** 用户需要选题或写作结构
- **THEN** 由技能在对话中提供
- **AND** 工具清单中不存在对应的编排工具

### Requirement: 内容闭环本地工具面

系统 SHALL 在本地 stdio 工具面注册 8 个内容闭环工具：`content_item_create`、`content_item_get`、
`content_item_list`、`content_item_update`、`engagement_collect`、`engagement_list`、
`metrics_collect`、`metrics_query`。这 8 个工具 MUST 仅本地可用：hosted 形态（`VAAS_HOSTED=1`）
MUST NOT 注册它们，hosted 工具面 MUST 保持 23 个不变。`mcp-server/tool-surface.json` MUST 把
它们登记为 `internal` 级别的新组（`content-loop`）。

#### Scenario: 本地 stdio 工具面多出 8 个内容闭环工具

- **WHEN** 本地 stdio 形态列出工具
- **THEN** 含上述 8 个工具，stdio 工具总数为 38（23 hosted + 6 publish + 1 维护 + 8 content-loop）

#### Scenario: 托管形态不暴露内容闭环工具

- **WHEN** 在 `VAAS_HOSTED=1` 下启动并列出工具
- **THEN** 仍为 23 个，且不含上述 8 个工具中的任何一个

#### Scenario: 工具面清单自检通过

- **WHEN** 在 hosted 形态下运行 `mcp-server/scripts/selfcheck_surface.py`
- **THEN** 退出码 0（commercial 集等于 hosted 运行时工具面，internal 组不出现）

### Requirement: 抓取工具面（本地）

系统 SHALL 在本地 stdio 工具面新增 2 个抓取工具：`engagement_fetch`、`metrics_fetch`。
这 2 个工具 MUST 仅本地可用：hosted 形态（`VAAS_HOSTED=1`）MUST NOT 注册它们，hosted 工具面
MUST 保持 23 个不变。`mcp-server/tool-surface.json` 的 `content-loop`（level=internal）组 MUST
登记它们。本地 stdio 工具面总数 MUST 从 40 增至 42。

#### Scenario: 本地 stdio 工具面多出 2 个抓取工具

- **WHEN** 本地 stdio 形态列出工具
- **THEN** 含 `engagement_fetch` 与 `metrics_fetch`，stdio 工具总数为 42
  （23 hosted + 6 publish + 1 维护 + 8 content-loop + 2 lessons + 2 fetch）

#### Scenario: 托管形态不暴露抓取工具

- **WHEN** 在 `VAAS_HOSTED=1` 下启动并列出工具
- **THEN** 仍为 23 个，且不含 `engagement_fetch` / `metrics_fetch`

#### Scenario: 工具面清单自检通过

- **WHEN** 在 hosted 形态下运行 `mcp-server/scripts/selfcheck_surface.py`
- **THEN** 退出码 0（commercial 集等于 hosted 运行时工具面，internal 组不出现）

### Requirement: 归因工具面（本地）

系统 SHALL 在本地 stdio 工具面新增 2 个归因工具：`lessons_derive`、`lessons_list`。
这 2 个工具 MUST 仅本地可用：hosted 形态（`VAAS_HOSTED=1`）MUST NOT 注册它们，hosted 工具面
MUST 保持 23 个不变。`mcp-server/tool-surface.json` 的 `content-loop`（level=internal）组 MUST
登记它们。本地 stdio 工具面总数 MUST 从 38 增至 40。

#### Scenario: 本地 stdio 工具面多出 2 个归因工具

- **WHEN** 本地 stdio 形态列出工具
- **THEN** 含 `lessons_derive` 与 `lessons_list`，stdio 工具总数为 40
  （23 hosted + 6 publish + 1 维护 + 8 content-loop + 2 lessons）

#### Scenario: 托管形态不暴露归因工具

- **WHEN** 在 `VAAS_HOSTED=1` 下启动并列出工具
- **THEN** 仍为 23 个，且不含 `lessons_derive` / `lessons_list`

#### Scenario: 工具面清单自检通过

- **WHEN** 在 hosted 形态下运行 `mcp-server/scripts/selfcheck_surface.py`
- **THEN** 退出码 0（commercial 集等于 hosted 运行时工具面，internal 组不出现）

### Requirement: 剪辑工具面（本地）

系统 SHALL 在本地 stdio 工具面新增 2 个剪辑工具：`edit_plan`、`edit_render`。这 2 个工具 MUST
仅本地可用：hosted 形态（`VAAS_HOSTED=1`）MUST NOT 注册它们，hosted 工具面 MUST 保持 23 个不变。
`mcp-server/tool-surface.json` 的 `content-loop`（level=internal）组 MUST 登记它们。
本地 stdio 工具面总数 MUST 从 42 增至 44。

#### Scenario: 本地 stdio 工具面多出 2 个剪辑工具

- **WHEN** 本地 stdio 形态列出工具
- **THEN** 含 `edit_plan` 与 `edit_render`，stdio 工具总数为 44
  （23 hosted + 6 publish + 1 维护 + 8 content-loop + 2 lessons + 2 fetch + 2 edit）

#### Scenario: 托管形态不暴露剪辑工具

- **WHEN** 在 `VAAS_HOSTED=1` 下启动并列出工具
- **THEN** 仍为 23 个，且不含 `edit_plan` / `edit_render`

#### Scenario: 工具面清单自检通过

- **WHEN** 在 hosted 形态下运行 `mcp-server/scripts/selfcheck_surface.py`
- **THEN** 退出码 0（commercial 集等于 hosted 运行时工具面，internal 组不出现）

### Requirement: 回复闸工具面（本地）

系统 SHALL 在本地 stdio 工具面新增 4 个回复闸工具：`engagement_classify`、`engagement_draft`、
`engagement_reply`、`engagement_record`。这 4 个工具 MUST 仅本地可用：hosted 形态
（`VAAS_HOSTED=1`）MUST NOT 注册它们，hosted 工具面 MUST 保持 23 个不变。
`mcp-server/tool-surface.json` 的 `content-loop`（level=internal）组 MUST 登记它们。
本地 stdio 工具面总数 MUST 从 44 增至 48。

#### Scenario: 本地 stdio 工具面多出 4 个回复闸工具

- **WHEN** 本地 stdio 形态列出工具
- **THEN** 含 `engagement_classify`、`engagement_draft`、`engagement_reply`、`engagement_record`，
  stdio 工具总数为 48（23 hosted + 6 publish + 1 维护 + 8 content-loop + 2 lessons + 2 fetch + 2 edit + 4 reply）

#### Scenario: 托管形态不暴露回复闸工具

- **WHEN** 在 `VAAS_HOSTED=1` 下启动并列出工具
- **THEN** 仍为 23 个，且不含这 4 个工具中的任何一个

#### Scenario: 工具面清单自检通过

- **WHEN** 在 hosted 形态下运行 `mcp-server/scripts/selfcheck_surface.py`
- **THEN** 退出码 0（commercial 集等于 hosted 运行时工具面，internal 组不出现）

### Requirement: 审片闸工具面（本地）

系统 SHALL 在本地 stdio 工具面新增 1 个审片闸工具：`review_submit`。该工具 MUST 仅本地可用：hosted 形态
（`VAAS_HOSTED=1`）MUST NOT 注册它，hosted 工具面 MUST 保持 23 个不变。`mcp-server/tool-surface.json` 的
`content-loop`（level=internal）组 MUST 登记它。本地 stdio 工具面总数 MUST 从 48 增至 49。

#### Scenario: 本地 stdio 工具面多出 review_submit

- **WHEN** 本地 stdio 形态列出工具
- **THEN** 含 `review_submit`，stdio 工具总数为 49
  （23 hosted + 6 publish + 1 维护 + 8 content-loop + 2 lessons + 2 fetch + 2 edit + 4 reply + 1 review）

#### Scenario: 托管形态不暴露审片闸工具

- **WHEN** 在 `VAAS_HOSTED=1` 下启动并列出工具
- **THEN** 仍为 23 个，且不含 `review_submit`

#### Scenario: 工具面清单自检通过

- **WHEN** 在 hosted 形态下运行 `mcp-server/scripts/selfcheck_surface.py`
- **THEN** 退出码 0（commercial 集等于 hosted 运行时工具面，internal 组不出现）

### Requirement: 闸口待办工具面（本地）

系统 SHALL 在本地 stdio 工具面新增 1 个闸口待办工具：`inbox_list`。该工具 MUST 仅本地可用：hosted 形态
（`VAAS_HOSTED=1`）MUST NOT 注册它，hosted 工具面 MUST 保持 23 个不变。`mcp-server/tool-surface.json` 的
`content-loop`（level=internal）组 MUST 登记它。本地 stdio 工具面总数 MUST 从 49 增至 50。

#### Scenario: 本地 stdio 工具面多出 inbox_list

- **WHEN** 本地 stdio 形态列出工具
- **THEN** 含 `inbox_list`，stdio 工具总数为 50
  （23 hosted + 6 publish + 1 维护 + 8 content-loop + 2 lessons + 2 fetch + 2 edit + 4 reply + 1 review + 1 inbox）

#### Scenario: 托管形态不暴露闸口待办工具

- **WHEN** 在 `VAAS_HOSTED=1` 下启动并列出工具
- **THEN** 仍为 23 个，且不含 `inbox_list`

#### Scenario: 工具面清单自检通过

- **WHEN** 在 hosted 形态下运行 `mcp-server/scripts/selfcheck_surface.py`
- **THEN** 退出码 0（commercial 集等于 hosted 运行时工具面，internal 组不出现）

### Requirement: 闭环回放工具面（本地）

系统 SHALL 在本地 stdio 工具面新增 1 个回放工具：`content_item_timeline`。该工具 MUST 仅本地可用：hosted
形态（`VAAS_HOSTED=1`）MUST NOT 注册它，hosted 工具面 MUST 保持 23 个不变。`mcp-server/tool-surface.json`
的 `content-loop`（level=internal）组 MUST 登记它。本地 stdio 工具面总数 MUST 从 50 增至 51。

#### Scenario: 本地 stdio 工具面多出 content_item_timeline

- **WHEN** 本地 stdio 形态列出工具
- **THEN** 含 `content_item_timeline`，stdio 工具总数为 51
  （23 hosted + 6 publish + 1 维护 + 8 content-loop + 2 lessons + 2 fetch + 2 edit + 4 reply + 1 review + 1 inbox + 1 replay）

#### Scenario: 托管形态不暴露回放工具

- **WHEN** 在 `VAAS_HOSTED=1` 下启动并列出工具
- **THEN** 仍为 23 个，且不含 `content_item_timeline`

#### Scenario: 工具面清单自检通过

- **WHEN** 在 hosted 形态下运行 `mcp-server/scripts/selfcheck_surface.py`
- **THEN** 退出码 0（commercial 集等于 hosted 运行时工具面，internal 组不出现）

### Requirement: 舰队节奏工具面（本地）

系统 SHALL 在本地 stdio 工具面新增 2 个只读工具：`fleet_cadence_contract` 与 `fleet_cadence_board`。
两个工具 MUST 仅本地可用：hosted 形态（`VAAS_HOSTED=1`）MUST NOT 注册它们，hosted 工具面 MUST 保持 23 个
不变。`mcp-server/tool-surface.json` 的 `content-loop`（level=internal）组 MUST 登记这两个工具。本地 stdio
工具面总数 MUST 从 51 增至 53。

#### Scenario: 本地 stdio 工具面多出两个舰队节奏工具

- **WHEN** 本地 stdio 形态列出工具
- **THEN** 含 `fleet_cadence_contract` 与 `fleet_cadence_board`，stdio 工具总数为 53
  （23 hosted + 6 publish + 1 维护 + 10 content-loop + 2 lessons + 2 fetch + 2 edit + 4 reply + 1 review + 1 inbox + 1 replay）

#### Scenario: 托管形态不暴露舰队节奏工具

- **WHEN** 在 `VAAS_HOSTED=1` 下启动并列出工具
- **THEN** 仍为 23 个，且不含 `fleet_cadence_contract` / `fleet_cadence_board`

#### Scenario: 工具面清单自检通过

- **WHEN** 在 hosted 形态下运行 `mcp-server/scripts/selfcheck_surface.py`
- **THEN** 退出码 0（commercial 集等于 hosted 运行时工具面，internal 组不出现）

### Requirement: 指标读面工具（本地）

系统 SHALL 在本地 stdio 工具面提供 5 个只读指标工具：`metric_dictionary`、`metrics_weekly_review`、
`metrics_scorecard`、`metrics_trend` 与 `metrics_weekly_report`；五者 MUST 仅本地可用，hosted 形态
（`VAAS_HOSTED=1`）MUST NOT 注册且保持 23 个。`mcp-server/tool-surface.json` 的 `content-loop` 组 MUST 登记五者。
本地 stdio 工具面总数 MUST 为 62（content-loop 32）。带 `anchor` 的工具合法时 MUST 返回 `{ok:true,**读面}`，
非法 anchor MUST 返回 `{ok:false,error:"invalid_day"}`，非法 weeks MUST 返回 `{ok:false,error:"invalid_weeks"}`。

#### Scenario: 本地 stdio 工具面多出两个指标工具

- **WHEN** 本地 stdio 形态列出工具
- **THEN** 含 `metric_dictionary`、`metrics_weekly_review`、`metrics_scorecard`、`metrics_trend` 与
  `metrics_weekly_report`，stdio 工具总数为 62（23 hosted + 6 publish + 1 维护 + 32 content-loop）

#### Scenario: 托管形态不暴露指标工具

- **WHEN** 在 `VAAS_HOSTED=1` 下启动并列出工具
- **THEN** 仍为 23 个，且不含 `metric_dictionary` / `metrics_weekly_review` / `metrics_scorecard` /
  `metrics_trend` / `metrics_weekly_report`

#### Scenario: 工具面清单自检通过

- **WHEN** 在 hosted 形态下运行 `mcp-server/scripts/selfcheck_surface.py`
- **THEN** 退出码 0（commercial 集等于 hosted 运行时工具面，internal 组不出现）

#### Scenario: 周报工具只读与参数校验

- **WHEN** 调 `metrics_weekly_report(anchor="2026-12-30", weeks=2)`、非法 anchor "bad" 与非法 weeks 0/13/True/"4"
- **THEN** 合法调用返回 `{ok:true, version:1, week_start:"2026-12-28", ...}` 且不写任何表；非法 anchor 返回
  `{ok:false,error:"invalid_day"}`；非法 weeks 返回 `{ok:false,error:"invalid_weeks"}`

### Requirement: 平台健康工具（本地）

系统 SHALL 在本地 stdio 工具面新增 2 个工具：`platform_health`（读面/干跑探针）与
`platform_health_reset`（解除熔断）。两者 MUST 仅本地可用：hosted 形态（`VAAS_HOSTED=1`）MUST NOT 注册，
hosted 工具面 MUST 保持 23 个。`mcp-server/tool-surface.json` 的 `content-loop`（level=internal）组 MUST
登记这两个工具。本地 stdio 工具面总数 MUST 从 55 增至 57。

#### Scenario: 本地 stdio 工具面多出两个平台健康工具

- **WHEN** 本地 stdio 形态列出工具
- **THEN** 含 `platform_health` 与 `platform_health_reset`，stdio 工具总数为 57
  （23 hosted + 6 publish + 1 维护 + 27 content-loop + 2 lessons + 2 fetch + 2 edit + 4 reply + 1 review + 1 inbox + 1 replay）

#### Scenario: 托管形态不暴露平台健康工具

- **WHEN** 在 `VAAS_HOSTED=1` 下启动并列出工具
- **THEN** 仍为 23 个，且不含 `platform_health` / `platform_health_reset`

#### Scenario: 工具面清单自检通过

- **WHEN** 在 hosted 形态下运行 `mcp-server/scripts/selfcheck_surface.py`
- **THEN** 退出码 0（commercial 集等于 hosted 运行时工具面，internal 组不出现）

### Requirement: 内容批量同步工具面（本地）

系统 SHALL 在本地 stdio 工具面提供 `content_sync`（批量采集已发布内容的评论与指标，支持 `if_due_hours`
去重）与 `content_sync_history`（查询同步运行记录与失败摘要）两个工具。两者 MUST 仅本地可用：hosted
形态（`VAAS_HOSTED=1`）MUST NOT 注册，hosted 工具面 MUST 保持 23 个。`mcp-server/tool-surface.json`
的 `content-loop`（level=internal）组 MUST 登记这两个工具。本地 stdio 工具面总数 MUST 从 57 增至 59。

#### Scenario: 本地 stdio 工具面多出批量同步工具

- **WHEN** 本地 stdio 形态列出工具
- **THEN** 含 `content_sync` 与 `content_sync_history`，stdio 工具总数为 59
  （23 hosted + 6 publish + 1 维护 + 29 content-loop + 2 lessons + 2 fetch + 2 edit + 4 reply + 1 review + 1 inbox + 1 replay）

#### Scenario: 托管形态不暴露批量同步工具

- **WHEN** 在 `VAAS_HOSTED=1` 下启动并列出工具
- **THEN** 仍为 23 个，且不含 `content_sync` / `content_sync_history`

#### Scenario: 工具面清单自检通过

- **WHEN** 在 hosted 形态下运行 `mcp-server/scripts/selfcheck_surface.py`
- **THEN** 退出码 0（commercial 集等于 hosted 运行时工具面，internal 组不出现）
