---
type: company
name: "Adatum Health"
domains: ["adatum.example"]
careers_url: "https://careers.adatum.example"
ats: "other"
values_framework: "generic"
tags: [healthcare, claims]
---

# Adatum Health

## 概览
- **业务**：为区域健康保险计划处理每月约 600 万笔理赔（虚构公司）。
- **签证**：明确表示目前无法担保工作签证。已拒绝本次申请，不再投递其他岗位，除非政策变化。

## 在招岗位
```dataview
TABLE role AS "岗位", status AS "状态", tier AS "评级", match_score AS "匹配分", next_deadline AS "截止/面试日"
FROM "02_Jobs"
WHERE company = this.file.link
SORT discovered_date DESC
```

## 面试情报
- 无（在筛选阶段被拒）。

## 价值观与 STAR 映射
- 无需准备。
