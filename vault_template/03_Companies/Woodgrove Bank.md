---
type: company
name: "Woodgrove Bank"
domains: ["woodgrove.example"]
careers_url: "https://careers.woodgrove.example"
ats: "workday"
values_framework: "generic"
tags: [banking, finance]
---

# Woodgrove Bank

## 概览
- **业务**：区域性银行，正在把核心存贷系统从大型机迁到云原生平台（虚构公司）。
- **团队**：Core Banking 约 40 人，Java 为主，强合规与审计要求。
- **签证**：JD 未写明是否担保，投递前需向招聘官确认。

## 在招岗位
```dataview
TABLE role AS "岗位", status AS "状态", tier AS "评级", match_score AS "匹配分", next_deadline AS "截止/面试日"
FROM "02_Jobs"
WHERE company = this.file.link
SORT discovered_date DESC
```

## 面试情报
- 暂无信息。

## 价值观与 STAR 映射
- 银行类公司常看重风险意识与审计思维。
- 映射：Dive deep → [[STAR_结算账本重构]]；质量与复盘 → [[STAR_迁移事故复盘]]。
