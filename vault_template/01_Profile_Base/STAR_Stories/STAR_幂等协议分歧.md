---
type: star
title: "Aligning with the Risk team on an idempotency contract"
competencies: [have-backbone, earn-trust, customer-obsession, invent-and-simplify]
tags: [conflict, cross-team, api-design]
source_fact_ids: [exp.northwind.2023.2]
---

## Situation
支付 API 偶发重复扣款，过去两个季度共 11 起事故。我提出要求所有写接口必须携带幂等键（idempotency key）。但 Risk 团队的反欺诈服务坚持每次请求都要实时调用风控，并认为「缓存幂等结果会绕过风控检查」，双方僵持了两周。

## Task
我是 API 平台一侧的负责人，需要在季度末之前定下统一协议；既要消除重复扣款，又不能削弱风控的有效性。

## Action
1. 先约 Risk 的技术负责人单独 1 对 1，让对方讲清真正担心的场景：同一幂等键被复用于不同金额。
2. 回到数据：拿出 11 起事故的复盘，其中 9 起是网络重试，只有 2 起可能与欺诈相关。
3. 提出折中方案：幂等键绑定请求指纹（金额 + 收款方 + 币种），指纹不一致就拒绝并触发风控；指纹一致才返回缓存结果。
4. 写了一个 2 天的原型和压测，证明额外开销 p99 仅 +3 ms，然后双方共同署名发布协议文档。

## Result
该框架被 14 个服务采用，此后两个季度重复扣款事故为 0；Risk 团队后来主动把指纹校验加入了他们的评审清单。我学到的是：分歧时先找出对方真正担心的具体场景，再用数据和原型把讨论从立场拉回事实。
