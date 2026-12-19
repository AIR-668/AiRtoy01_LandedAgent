---
type: company
name: "Globex Logistics"
domains: ["globex.example"]
careers_url: "https://careers.globex.example"
ats: "workday"
values_framework: "generic"
tags: [logistics, supply-chain]
---

# Globex Logistics

## 概览
- **业务**：每日配送约 200 万个包裹的物流公司，总部位于贝尔维尤（虚构公司）。
- **技术**：Java / Kotlin 为主，实时路由与派单服务，每秒约 5 万条 GPS 与扫描事件。
- **签证**：JD 明确担保 H-1B 与 OPT STEM 延期。

## 在招岗位
```dataview
TABLE role AS "岗位", status AS "状态", tier AS "评级", match_score AS "匹配分", next_deadline AS "截止/面试日"
FROM "02_Jobs"
WHERE company = this.file.link
SORT discovered_date DESC
```

## 面试情报
- 暂无信息，申请后若收到面试邀请再补充。

## 价值观与 STAR 映射
- 暂无官方价值观清单；先准备通用主题：Ownership、客户导向、数据驱动决策。
- 映射：客户导向 → [[STAR_黑五峰值扩容]]。
