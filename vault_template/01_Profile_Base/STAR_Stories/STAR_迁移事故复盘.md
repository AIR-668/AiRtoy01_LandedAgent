---
type: star
title: "A failed cutover that lost billing events, and what I changed"
competencies: [ownership, learn-and-be-curious, insist-on-highest-standards]
tags: [failure, incident, learning]
source_fact_ids: [exp.contoso.2020.1]
---

## Situation
在 Contoso Cloud 时，我负责的计量服务（usage metering，日处理 12 亿事件）要从旧队列切换到新的 Kafka 集群。我在一个周二下午执行了切换，没有做回放演练，只在预发布环境做了功能验证。

## Task
切换需要在 30 分钟窗口内完成，且不能丢任何计费事件。结果切换后一个消费者组配置错误，导致约 22 分钟的事件没有被去重逻辑正确处理，其中约 1.8 万条被漏计。

## Action
1. 发现告警后 6 分钟内回滚到旧队列，并在事故频道里如实说明原因，没有等到查清再通知。
2. 当晚从原始日志回放补回全部事件，第二天上午完成对账，确认 0 条永久丢失，并主动联系 3 位受影响的内部客户说明情况。
3. 写无责复盘（blameless postmortem），指出根因不是配置失误本身，而是缺少回放演练和切换检查清单。
4. 推动落地三项改进：影子流量对比、切换前强制回放演练、带自动回滚条件的切换清单。

## Result
漏计事件在 24 小时内全部补回，没有客户被错误计费。此后一年内团队 11 次类似切换均零事故，这份清单被推广到其他 4 个团队。我的体会是：速度来自可回滚的流程，而不是省略验证。
