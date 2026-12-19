---
type: company
name: "Tailspin Payments"
domains: ["tailspin.example"]
careers_url: "https://jobs.tailspin.example"
ats: "greenhouse"
values_framework: "generic"
tags: [fintech, payments]
---

# Tailspin Payments

## 概览
- **业务**：为约 4 万家商户处理银行卡与银行转账支付，总部位于西雅图（虚构公司）。
- **规模**：约 900 名员工，工程团队约 300 人；技术栈 Go、Kafka、PostgreSQL、gRPC。
- **签证**：公开声明为合格候选人担保 H-1B，接受 OPT / STEM OPT。

## 在招岗位
```dataview
TABLE role AS "岗位", status AS "状态", tier AS "评级", match_score AS "匹配分", next_deadline AS "截止/面试日"
FROM "02_Jobs"
WHERE company = this.file.link
SORT discovered_date DESC
```

## 面试情报
- 流程（来自职位页，单一来源）：在线测评 OA → 技术电话面 → 4 轮 Onsite（Coding、System Design、BQ、跨团队协作）。
- OA 的具体题目与近期面经见 [[2026-12-24_Tailspin-Payments_OA_Prep]]。

%% landed:prep-intel-oa start %%
> [!info] 面试情报 · OA
> - 备战手册：[[04_Interviews/2026-12-24_Tailspin-Payments_OA_Prep|OA 截止 2026-12-24 · 更新于 2026-12-19]]
> - 流程：Online assessment: 90 minutes on a HackerRank-style IDE, 2 coding questions and 1 short system design answer（多源印证：[example.com](https://www.example.com/interview-experiences/tailspin-payments-backend-oa)、[forum.example.net](https://forum.example.net/t/tailspin-payments-senior-backend-2026)）
> - 流程：After the OA: a 45-minute technical phone screen, then a 4-round onsite（单一来源：[example.com](https://www.example.com/interview-experiences/tailspin-payments-backend-oa)）
> - 高频题：OA 3 · System Design 2 · BQ 1
> - 情报：8 条结论（题目 6 · 流程 2）：多源印证 3 · 单一来源 5；来源 3 个（录制的离线示例数据）
> - 最值得准备：Design an idempotent payment authorization API (idempotency keys, request fingerprints, safe retries)（多源印证：[example.com](https://www.example.com/interview-experiences/tailspin-payments-backend-oa)、[forum.example.net](https://forum.example.net/t/tailspin-payments-senior-backend-2026)、[blog.example.org](https://blog.example.org/tailspin-engineering/idempotent-ledger)）
%% landed:prep-intel-oa end %%

## 价值观与 STAR 映射
- 官方强调 *Ownership*、*Customer first*、*Simple over clever*。
- 映射：Ownership → [[STAR_结算账本重构]]；Customer first → [[STAR_黑五峰值扩容]]；协作分歧 → [[STAR_幂等协议分歧]]。

%% landed:prep-star start %%
> [!tip] STAR 映射 · 通用价值观
> - 更新于 2026-12-19
> - Ownership → [[STAR_结算账本重构]]、[[STAR_迁移事故复盘]]
> - Collaboration & Conflict → [[STAR_幂等协议分歧]]
> - Customer Focus → [[STAR_黑五峰值扩容]]、[[STAR_幂等协议分歧]]
> - Technical Depth → [[STAR_结算账本重构]]、[[STAR_幂等协议分歧]]
> - Delivering under Pressure → [[STAR_黑五峰值扩容]]、[[STAR_结算账本重构]]
> - Learning from Failure → [[STAR_迁移事故复盘]]
> - Leadership & Influence → [[STAR_结算账本重构]]
> - 缺口：Dealing with Ambiguity（补写建议见 [[04_Interviews/2026-12-24_Tailspin-Payments_OA_Prep#缺口建议|备战手册]]）
%% landed:prep-star end %%
