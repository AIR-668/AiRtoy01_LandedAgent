---
type: interview_prep
company: "[[Tailspin Payments]]"
job_id: "tailspin-payments-senior-backend-engineer-payments-core-20261210"
stage: "OA"
interview_date: 2026-12-24
generated: 2026-12-19
sources:
  - "https://www.example.com/interview-experiences/tailspin-payments-backend-oa"
  - "https://forum.example.net/t/tailspin-payments-senior-backend-2026"
  - "https://blog.example.org/tailspin-engineering/idempotent-ledger"
cssclasses: [landed-note]
tags: [interview-prep, stage-oa]
intel_method: "summary"
intel_offline: true
landed_hash: "6b0a887fd3c2a8c2"
---

# Tailspin Payments · OA 备战手册

> [!summary] 一页速览
> - **岗位**：[[2026-12-10_Tailspin-Payments_Senior-Backend-Engineer-Payments-Core|Senior Backend Engineer, Payments Core]]
> - **OA 截止**：2026-12-24（还剩 5 天）· 限时 90 分钟
> - **今天要做**：通读本手册和来源，标出不熟的题
> - **优先准备**：Design an idempotent payment authorization API (idempotency keys, request fingerprints, safe retries)（多源印证）
> - **情报**：8 条结论（题目 6 · 流程 2）：多源印证 3 · 单一来源 5；3 个来源（录制的离线示例数据）
> - **STAR**：7/8 个价值观有故事（通用价值观 · 按关键词匹配），缺口 1 个

## 目录
- [[#流程概览]]
- [[#高频题]]
- [[#STAR 映射表]]
- [[#缺口建议]]
- [[#倒计时计划]]
- [[#来源]]
- [[#我的笔记]]

## 流程概览
- Online assessment: 90 minutes on a HackerRank-style IDE, 2 coding questions and 1 short system design answer（多源印证：[example.com](https://www.example.com/interview-experiences/tailspin-payments-backend-oa)、[forum.example.net](https://forum.example.net/t/tailspin-payments-senior-backend-2026)）
- After the OA: a 45-minute technical phone screen, then a 4-round onsite（单一来源：[example.com](https://www.example.com/interview-experiences/tailspin-payments-backend-oa)）

## 高频题
说明：多源印证 = 至少两个不同网站都提到；单一来源 = 只有一个网站提到（同一网站的多个页面算一个）。标着「疑似提示注入」或「没有抓取记录」的页面不计入。

### OA
| 题目 | 来源 | 可信度 |
| :-- | :-- | :-- |
| Deduplicate card transactions by idempotency key, then sum the amounts per account | [example.com](https://www.example.com/interview-experiences/tailspin-payments-backend-oa)、[forum.example.net](https://forum.example.net/t/tailspin-payments-senior-backend-2026) | 多源印证 |
| Cheapest payment route between two currencies on a fee graph (Dijkstra) | [example.com](https://www.example.com/interview-experiences/tailspin-payments-backend-oa) | 单一来源 |
| Per-merchant rate limiter: at most N requests per second (sliding window) | [forum.example.net](https://forum.example.net/t/tailspin-payments-senior-backend-2026) | 单一来源 |

### System Design
| 题目 | 来源 | 可信度 |
| :-- | :-- | :-- |
| Design an idempotent payment authorization API (idempotency keys, request fingerprints, safe retries) | [example.com](https://www.example.com/interview-experiences/tailspin-payments-backend-oa)、[forum.example.net](https://forum.example.net/t/tailspin-payments-senior-backend-2026)、[blog.example.org](https://blog.example.org/tailspin-engineering/idempotent-ledger) | 多源印证 |
| Reconciliation pipeline between the ledger and the daily bank files | [example.com](https://www.example.com/interview-experiences/tailspin-payments-backend-oa) | 单一来源 |

### BQ
| 题目 | 来源 | 可信度 |
| :-- | :-- | :-- |
| Tell me about a time you owned a reliability problem end to end | [forum.example.net](https://forum.example.net/t/tailspin-payments-senior-backend-2026) | 单一来源 |

> [!quote]- 原文摘录（2）
> 网页原话，仅供参考。
> - 「dedupe transactions by idempotency key and total them per account」 — [forum.example.net](https://forum.example.net/t/tailspin-payments-senior-backend-2026)
> - 「an idempotent authorization API that survives client retries and network timeouts」 — [blog.example.org](https://blog.example.org/tailspin-engineering/idempotent-ledger)

## STAR 映射表
价值观框架：通用价值观（默认：公司笔记没有写 `values_framework`）· 按关键词匹配

匹配度：强 ≥ 0.60 · 中 ≥ 0.35 · 弱 < 0.35。

| 公司价值观 | 推荐故事 | 匹配度 |
| :-- | :-- | :-- |
| Ownership | [[STAR_结算账本重构]]、[[STAR_迁移事故复盘]] | 强 0.91 |
| Collaboration & Conflict | [[STAR_幂等协议分歧]] | 强 0.87 |
| Customer Focus | [[STAR_黑五峰值扩容]]、[[STAR_幂等协议分歧]] | 强 0.78 |
| Technical Depth | [[STAR_结算账本重构]]、[[STAR_幂等协议分歧]] | 强 0.87 |
| Delivering under Pressure | [[STAR_黑五峰值扩容]]、[[STAR_结算账本重构]] | 强 1.00 |
| Learning from Failure | [[STAR_迁移事故复盘]] | 强 0.87 |
| Leadership & Influence | [[STAR_结算账本重构]] | 强 0.78 |
| Dealing with Ambiguity | — | — |

> [!tip] STAR 话术建议
> - **Ownership** → [[STAR_结算账本重构]]：重点讲：我主动提出牵头重新设计，目标是 p99 降到 300 ms 以内、不停机迁移、并且保证账务强一致；用结果收尾：p99 延迟从 420 ms 降到 260 ms（下降 38%），迁移全程零停机，月度手工对账差异从 20 多笔降到 0
> - **Collaboration & Conflict** → [[STAR_幂等协议分歧]]：重点讲：我学到的是：分歧时先找出对方真正担心的具体场景，再用数据和原型把讨论从立场拉回事实；用结果收尾：该框架被 14 个服务采用，此后两个季度重复扣款事故为 0；Risk 团队后来主动把指纹校验加入了他们的评审清单
> - **Customer Focus** → [[STAR_黑五峰值扩容]]：重点讲：黑五当周我值班并设定三条明确的降级开关；每天向商户客户的对接人发一份简短的容量报告；用结果收尾：黑五当天实际峰值 17,600 TPS，p99 保持在 270 ms 以内，零停机、零对账差异
> - **Technical Depth** → [[STAR_结算账本重构]]：重点讲：先用 3 周做 profiling，确认 70% 的延迟来自行级锁争用，而不是数据库规格不足；用结果收尾：p99 延迟从 420 ms 降到 260 ms（下降 38%），迁移全程零停机，月度手工对账差异从 20 多笔降到 0
> - **Delivering under Pressure** → [[STAR_黑五峰值扩容]]：重点讲：第 1 周用真实流量回放定位瓶颈：单分区消费者与逐条写库；用结果收尾：黑五当天实际峰值 17,600 TPS，p99 保持在 270 ms 以内，零停机、零对账差异
> - **Learning from Failure** → [[STAR_迁移事故复盘]]：重点讲：发现告警后 6 分钟内回滚到旧队列，并在事故频道里如实说明原因，没有等到查清再通知；用结果收尾：漏计事件在 24 小时内全部补回，没有客户被错误计费
> - **Leadership & Influence** → [[STAR_结算账本重构]]：重点讲：写 RFC：改为事件溯源（event sourcing），Kafka 作为写入日志，PostgreSQL 退化为读模型；列出 3 个备选方案和各自的风险；用结果收尾：p99 延迟从 420 ms 降到 260 ms（下降 38%），迁移全程零停机，月度手工对账差异从 20 多笔降到 0

## 缺口建议
> [!warning] 缺少故事的价值观（1）
> - **Dealing with Ambiguity**：补写一次目标或需求不清楚、你先澄清问题再推进的经历。复制「STAR_Template.md」为「STAR_主题.md」，在 competencies 里写上 ambiguity。

## 倒计时计划
> [!todo] 倒计时复习计划（7）
> - [ ] Tailspin Payments OA：通读本手册和来源，标出不熟的题 %% task:read %% 📅 2026-12-19
> - [ ] Tailspin Payments OA：补写 STAR 故事：Dealing with Ambiguity %% task:gaps %% 📅 2026-12-20
> - [ ] Tailspin Payments OA：练习高频题：Deduplicate card transactions by idempotency key, then sum the amounts per account；Cheapest payment route between two currencies on a fee graph (Dijkstra) %% task:practice %% 📅 2026-12-21
> - [ ] Tailspin Payments OA：复习 STAR 故事，各讲一遍（每个 ≤ 2 分钟）：STAR_结算账本重构、STAR_迁移事故复盘、STAR_幂等协议分歧、STAR_黑五峰值扩容 %% task:stories %% 📅 2026-12-22
> - [ ] Tailspin Payments OA：模拟一次限时 OA（计时、不切换标签页） %% task:mock %% 📅 2026-12-23
> - [ ] Tailspin Payments OA：检查网络、电脑和 OA 平台的登录；早睡 %% task:check %% 📅 2026-12-23
> - [ ] Tailspin Payments OA：完成 OA %% task:interview %% 📅 2026-12-24

## 来源
> [!info] 来源（3）
> 来源是录制的离线示例数据，不是联网抓取的网页。
> 8 条结论（题目 6 · 流程 2）：多源印证 3 · 单一来源 5。
> - [example.com · Tailspin Payments backend OA experience (fictional)](https://www.example.com/interview-experiences/tailspin-payments-backend-oa) · 发布 2026-11-28 · 抓取 2026-12-19
> - [forum.example.net · Tailspin Payments senior backend OA thread (fictional)](https://forum.example.net/t/tailspin-payments-senior-backend-2026) · 发布 2026-12-06 · 抓取 2026-12-19
> - [blog.example.org · How Tailspin Payments keeps the ledger idempotent (fictional engineering blog)](https://blog.example.org/tailspin-engineering/idempotent-ledger) · 发布 2026-10-15 · 抓取 2026-12-19
>
> 公开面经只有三篇（都是虚构的示例数据），题目只能作参考。
> OA 之后向招聘官确认 onsite 有几轮、每轮考什么。

## 我的笔记
> 重新运行 /prep 时，这一节、你自己加的章节和已勾选的任务都会保留；手册里其他地方的改动会先备份到 `.landed/prep/backup/`。

%% 记录面试官、真实题目和反馈。 %%
