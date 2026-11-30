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

#### Scenario: 盘涨到阈值先告警
- **WHEN** 盘占用越过阈值但尚未满
- **THEN** healthz 报 degraded、探针告警，早于"渲染被拒"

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
