---
type: company
name: "Litware Cloud"
domains: ["litware.example"]
careers_url: "https://careers.litware.example"
ats: "lever"
values_framework: "amazon_lp"
tags: [cloud, storage]
---

# Litware Cloud

## 概览
- **业务**：公有云厂商，Storage Services 团队负责对象与块存储（虚构公司）。
- **技术**：C++ / Rust / Go，关注持久性与修复调度。
- **签证**：JD 未提及。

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
- 框架：Amazon Leadership Principles 风格（Ownership、Dive Deep、Deliver Results）。
- 映射：Dive Deep → [[STAR_结算账本重构]]；Deliver Results → [[STAR_黑五峰值扩容]]。
