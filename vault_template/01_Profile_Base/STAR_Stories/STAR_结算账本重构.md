---
type: star
title: "Re-architecting the settlement ledger under peak load"
competencies: [ownership, dive-deep, deliver-results, think-big]
tags: [leadership, technical-depth, architecture]
source_fact_ids: [exp.northwind.2023.1, exp.northwind.2023.4]
---

## Situation
入职 Northwind Payments 第一年，结算账本（settlement ledger）是整个支付链路的瓶颈：同步写 PostgreSQL，p99 延迟 420 ms，每逢促销日就出现对账延迟，财务团队每月要手工修 20 多笔差异。没有人明确负责这套系统的演进。

## Task
我主动提出牵头重新设计，目标是 p99 降到 300 ms 以内、不停机迁移、并且保证账务强一致。我需要带一个 6 人小组，并说服 Finance Engineering 和 Risk 两个相关团队接受新的数据流。

## Action
1. 先用 3 周做 profiling，确认 70% 的延迟来自行级锁争用，而不是数据库规格不足。
2. 写 RFC：改为事件溯源（event sourcing），Kafka 作为写入日志，PostgreSQL 退化为读模型；列出 3 个备选方案和各自的风险。
3. 把迁移拆成 5 个阶段，用影子写（shadow write）对比新旧账本，连续 14 天零差异后才切流量。
4. 每周向 Finance 和 Risk 同步一次差异报告，并给 4 位初级工程师分配了独立模块，每人配一次设计评审。

## Result
p99 延迟从 420 ms 降到 260 ms（下降 38%），迁移全程零停机，月度手工对账差异从 20 多笔降到 0。该设计后来成为公司内其他两个团队的参考模板。我的体会是：先用数据证明瓶颈在哪，再谈架构，比直接推方案更容易获得跨团队支持。
