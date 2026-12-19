---
type: company
name: "Fabrikam AI"
domains: ["fabrikam.example"]
careers_url: "https://jobs.fabrikam.example"
ats: "ashby"
values_framework: "google"
tags: [ai, ml-platform]
---

# Fabrikam AI

## 概览
- **业务**：面向企业的基础模型产品公司，远程优先（虚构公司）。
- **团队**：ML Platform 负责训练与数据基础设施，约 25 人；技术栈 Go、Python、Kubernetes、Ray。
- **签证**：按职级逐案评估，高级别岗位有担保先例，需在电话面试中确认。

## 在招岗位
```dataview
TABLE role AS "岗位", status AS "状态", tier AS "评级", match_score AS "匹配分", next_deadline AS "截止/面试日"
FROM "02_Jobs"
WHERE company = this.file.link
SORT discovered_date DESC
```

## 面试情报
- 待补充：电话面试后记录面试官姓名、问题与反馈。
- 内推人提示：电话面试会有 1 道系统设计讨论（流式数据管道方向）。

## 价值观与 STAR 映射
- 参考 Google 风格框架：*Googleyness*、*Role-related knowledge*、*Leadership*、*General cognitive ability*。
- 映射：Leadership → [[STAR_结算账本重构]]；Googleyness（谦逊、从失败中学习）→ [[STAR_迁移事故复盘]]。
