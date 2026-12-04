# render-plane-operations Specification

## Purpose
渲染面（代码生成视频的唯一出片执行体）的可运营性：让"能不能出片"被每日探针 + 定时读者实时证明、故障能归因能告警、宿主盘/镜像不静默涨满、部署可复现且引擎升版有确定性门。

## Requirements

### Requirement: 渲染链每日探针（健康 + 真实出片，四态）

渲染链 SHALL 登记在 `chain-probes.json`，由集群内定时读者每日无人值守求值，退出码四态（ok / degraded / down / undetermined）。探针 MUST：
- 读渲染面 `/healthz`，判 `doctor` 中 `Disk`、`Chrome`、引擎版本三项；
- 打一次**极小真实 composition 出片**（非只 ping `/v1/version`），断言产物非空；
- 任一不健康 MUST 降为 degraded/down 并**点名原因类别**（见归因要求）。

仅 `/healthz` 200 或仅 `/v1/version` 命中 MUST NOT 判为 ok。缺登记 SHALL 使每日机检报红并点名。

#### Scenario: 盘满时探针红并归因为 disk
- **WHEN** 渲染宿主磁盘接近满、`doctor.Disk` 失败
- **THEN** 探针判 degraded/down、原因=`doctor:disk`，读者告警

#### Scenario: 只 ping 不算通过
- **WHEN** `/v1/version` 正常但真实出片失败
- **THEN** 探针判 down（render-failed），不判 ok

### Requirement: 故障归因分类

探针/读者失败 MUST 分为可区分类别：`unreachable`（连不上）、`doctor:disk` / `doctor:chrome` / `doctor:engine`（健康自检某项失败）、`render-failed`（出片请求失败）。同类不得压成同一应答。

#### Scenario: 网络断 vs 盘满可区分
- **WHEN** 渲染面不可达 vs 可达但 Disk 失败
- **THEN** 分别为 `unreachable` 与 `doctor:disk`，告警文案不同

### Requirement: 宿主盘与镜像自愈（GC + 阈值信号）

渲染宿主 SHALL 有定时镜像回收（`docker image prune` 保留最近 N 个、绝不删正在运行的）与磁盘阈值信号：盘占用超阈值时 `/healthz` MUST 体现为 degraded 并可被探针读到，使"涨满"在拒绝出片前就被发现。GC 与阈值 MUST 自带防误删（不删运行中容器镜像、不删挂载数据）。

资产 TTL 回收 MUST 引用感知：删除候选前 MUST 查当前活动引用（含已入队作业的 pin）；被引用的资产 MUST NOT 删除，无论其文件年龄。每个 server 实例 MUST 把自己的引用写到独立 pin 文件，成功写只清除自己的未信任哨兵；GC MUST 读取所有实例 pin 的并集。pin 清单缺失、某实例写失败留下新鲜哨兵、并集读取不完整或存在新鲜写临时文件时，GC MUST 不删（保守失败方向），MUST NOT 退化为按文件年龄盲删。

#### Scenario: 盘涨到阈值先告警
- **WHEN** 盘占用越过阈值但尚未满
- **THEN** healthz 报 degraded、探针告警，早于"渲染被拒"

#### Scenario: 超龄但被引用不删
- **WHEN** 某资产文件年龄超过 TTL，但仍被一个活动/排队作业引用（在 pin 清单中）
- **THEN** GC 保留该资产

#### Scenario: 超龄且无引用才删
- **WHEN** 某资产文件年龄超过 TTL 且不在 pin 清单中
- **THEN** GC 删除该资产

#### Scenario: 读不到引用状态不盲删
- **WHEN** GC 无法读取 pin 清单
- **THEN** 不删除任何资产，并记录可归因的原因

#### Scenario: 多实例引用取并集
- **WHEN** 两个 server 实例各 pin 一个不同的超龄资产
- **THEN** GC 读两个实例 pin 文件的并集，两个资产都保留

#### Scenario: 某实例写失败不盲删
- **WHEN** 一个 server 实例 pin 落盘失败、留有自己的未信任哨兵，而另一实例写成功
- **THEN** 成功实例 MUST NOT 清除失败实例的哨兵；GC 判清单不可信、不删除任何资产，且 `/healthz` 暴露本实例写失败计数（成功后复位）

### Requirement: GC 死实例自愈与并发容错

超过 3 个心跳未更新的 per-instance pin 文件、未信任哨兵与写临时文件 SHALL 被 GC 视为死实例遗留并回收；当所有 pin 文件都明确陈旧（无活实例）时，GC SHALL 继续正常回收而非永久拒删。pin 文件 SHALL 自带写入方声明的心跳周期，GC 据此判陈旧，避免 server/GC 的 `VAAS_RENDER_PIN_HEARTBEAT_S` 不一致时误删活实例 pin。实例标识 SHALL 在多副本下唯一（默认 hostname+pid，可用 `VAAS_RENDER_INSTANCE_ID` 覆盖），避免容器内 pid 撞名互截 pin。GC 在 `unlink` 每个候选前 MUST 重读 pin；期间新增的引用 MUST 救回该资产。单个候选的 `stat` 失败 MUST 跳过该项并继续，不得中断整轮。中断上传的 `.tmp`/`.part` 残留 SHALL 在宽松 TTL 后被回收；TTL 配置在 server 与 GC 两侧 MUST 同口径。

#### Scenario: 死实例遗留自愈
- **WHEN** 某实例崩溃，留下超过 3 个心跳未更新的 pin 文件、哨兵或写临时文件
- **THEN** GC 回收这些陈旧文件并恢复正常判定，资产不再被永久保护、GC 不再永久停摆

#### Scenario: 仅死实例 pin 时可删
- **WHEN** 资产目录只剩超过 3 个心跳未更新的死实例 pin 文件、没有任何活实例 pin
- **THEN** GC 剔除陈旧文件后继续回收未被引用的超龄资产，不得因 `live=0` 永久拒删

#### Scenario: 心跳 env 不一致不误删
- **WHEN** server 声明的心跳周期长于 GC 进程的 `VAAS_RENDER_PIN_HEARTBEAT_S`
- **THEN** GC 按 pin 文件内声明的心跳判陈旧，活实例 pin 与其资产保留

#### Scenario: unlink 前新 pin 救回候选
- **WHEN** GC 已选定一个超龄无引用候选，但在删除前该资产被新作业 pin
- **THEN** GC 重读 pin 命中后跳过删除

#### Scenario: 单项 stat 失败不中断
- **WHEN** 某候选在扫描期间被并发删除，`stat` 抛错
- **THEN** GC 跳过该项并继续处理其余候选

#### Scenario: 中断上传残留回收
- **WHEN** 资产目录存在超过宽松 TTL 的 `.tmp`/`.part` 残留
- **THEN** GC 回收这些残留，新鲜的残留保留

### Requirement: 可复现部署与回滚

渲染面的部署 MUST 来自清单或版本化脚本（非仅宿主手工 `docker run`），滚动与回滚 SHALL 为命令化步骤并配 runbook；正在运行的镜像 tag 与回滚目标 tag MUST 可查。部署 MUST 保持既有运行姿态（网络、shm、端口、env 由镜像承载）。

#### Scenario: 版本可滚可回
- **WHEN** 需要升级或回滚引擎
- **THEN** 依 runbook 单命令完成，回滚目标 tag 明确可查

### Requirement: 引擎升版的确定性门

引擎版本交付 MUST 经 `render-plane/test/selftest.mjs`（引擎版本断言 + 同 composition 双跑字节一致）通过后方可上产；未过门 MUST NOT 替换生产渲染面。

#### Scenario: 双跑不一致不许上产
- **WHEN** 新引擎双跑产物字节不一致
- **THEN** 门禁失败，禁止上产
