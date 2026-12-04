# render-plane-operations (delta)

## MODIFIED Requirements

### Requirement: 宿主盘与镜像自愈（GC + 阈值信号）

渲染宿主 SHALL 有定时镜像回收（`docker image prune` 保留最近 N 个、绝不删正在运行的）与磁盘阈值信号：盘占用超阈值时 `/healthz` MUST 体现为 degraded 并可被探针读到，使"涨满"在拒绝出片前就被发现。GC 与阈值 MUST 自带防误删（不删运行中容器镜像、不删挂载数据）。

资产 TTL 回收 MUST 引用感知：删除候选前 MUST 查当前活动引用（含已入队作业的 pin）；被引用的资产 MUST NOT 删除，无论其文件年龄。每个 server 实例 MUST 把自己的引用写到独立 pin 文件，GC MUST 读取所有实例 pin 的并集。pin 清单缺失、写失败、读取不完整或因心跳停更而陈旧时，GC MUST 不删（保守失败方向），MUST NOT 退化为按文件年龄盲删。GC 在 `unlink` 每个候选前 MUST 重读 pin；期间新增的引用 MUST 救回该资产。单个候选的 `stat` 失败 MUST 跳过该项并继续，不得中断整轮。中断上传的 `.tmp`/`.part` 残留 SHALL 在宽松 TTL 后被回收；TTL 配置在 server 与 GC 两侧 MUST 同口径。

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

#### Scenario: 写失败或清单陈旧不盲删
- **WHEN** pin 落盘失败留下不可信哨兵，或 pin 文件超过 3 个心跳未更新
- **THEN** GC 判清单不可信、不删除任何资产，且 `/healthz` 暴露写失败计数

#### Scenario: unlink 前新 pin 救回候选
- **WHEN** GC 已选定一个超龄无引用候选，但在删除前该资产被新作业 pin
- **THEN** GC 重读 pin 命中后跳过删除

#### Scenario: 单项 stat 失败不中断
- **WHEN** 某候选在扫描期间被并发删除，`stat` 抛错
- **THEN** GC 跳过该项并继续处理其余候选

#### Scenario: 中断上传残留回收
- **WHEN** 资产目录存在超过宽松 TTL 的 `.tmp`/`.part` 残留
- **THEN** GC 回收这些残留，新鲜的残留保留
