# render-plane-operations (delta)

## MODIFIED Requirements

### Requirement: 宿主盘与镜像自愈（GC + 阈值信号）

渲染宿主 SHALL 有定时镜像回收（`docker image prune` 保留最近 N 个、绝不删正在运行的）与磁盘阈值信号：盘占用超阈值时 `/healthz` MUST 体现为 degraded 并可被探针读到，使"涨满"在拒绝出片前就被发现。GC 与阈值 MUST 自带防误删（不删运行中容器镜像、不删挂载数据）。

资产 TTL 回收 MUST 引用感知：删除候选前 MUST 查当前活动引用（含已入队作业的 pin）；被引用的资产 MUST NOT 删除，无论其文件年龄。引用状态以 server 写出的 pin 清单为准。读不到 pin 清单时 GC MUST 不删（保守失败方向），MUST NOT 退化为按文件年龄盲删。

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
