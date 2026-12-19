---
type: star
title: "Scaling the ledger 4x in seven weeks before Black Friday"
competencies: [deliver-results, bias-for-action, customer-obsession, dive-deep]
tags: [deadline, scalability, customer]
source_fact_ids: [exp.northwind.2023.3, exp.northwind.2023.5]
---

## Situation
2025 年 10 月初，最大的商户客户预告黑五当周交易量会是去年的 4 倍，预计峰值约 18,000 TPS，而账本写入路径当时的稳定上限是 4,200 TPS。距离黑五只剩 7 周，且该客户占当季支付量的 12%。

## Task
我负责写入路径的容量规划和上线，要求峰值期间零停机、对账结果不受影响，并且不能冻结其他团队的发布。

## Action
1. 第 1 周用真实流量回放定位瓶颈：单分区消费者与逐条写库。
2. 第 2-4 周把 Kafka 主题扩到 48 个分区，按账户哈希分区保证同账户有序，写库改为批量提交。
3. 第 5 周每两天做一次压测，逐步加到 22,000 TPS，并把对账管道改成增量模式，避免峰值期的全量扫描。
4. 黑五当周我值班并设定三条明确的降级开关；每天向商户客户的对接人发一份简短的容量报告。

## Result
黑五当天实际峰值 17,600 TPS，p99 保持在 270 ms 以内，零停机、零对账差异。商户客户在季度回顾中点名感谢，并把续约合同延长到 3 年。我学到的是：把大目标拆成每周可验证的小压测，比最后一周才冲刺可靠得多。
