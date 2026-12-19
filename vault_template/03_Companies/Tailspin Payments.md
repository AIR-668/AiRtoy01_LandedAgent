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

## 价值观与 STAR 映射
- 官方强调 *Ownership*、*Customer first*、*Simple over clever*。
- 映射：Ownership → [[STAR_结算账本重构]]；Customer first → [[STAR_黑五峰值扩容]]；协作分歧 → [[STAR_幂等协议分歧]]。
