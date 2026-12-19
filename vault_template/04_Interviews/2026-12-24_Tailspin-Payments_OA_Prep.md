---
type: interview_prep
company: "[[Tailspin Payments]]"
job_id: "tailspin-payments-senior-backend-engineer-payments-core-20261210"
stage: "OA"
interview_date: 2026-12-24
generated: 2026-12-19
sources:
  - "https://www.example.com/interview-experiences/tailspin-payments-backend-oa"
  - "https://www.example.com/forum/tailspin-payments-senior-backend-2026"
  - "https://blog.tailspin.example/engineering/idempotent-ledger"
---

# Tailspin Payments · OA 备战手册

> [!summary] 概览
> 岗位：[[2026-12-10_Tailspin-Payments_Senior-Backend-Engineer-Payments-Core|Senior Backend Engineer, Payments Core]]；截止：2026-12-24（还剩 5 天）（示例数据）

## 流程概览
- **形式**：在线测评，90 分钟，2 道 Coding + 1 道系统设计简答（单一来源）。
- **平台**：HackerRank 风格在线 IDE，支持 Go / Java / Python，不允许切换标签页。
- **通过后**：技术电话面（45 分钟）→ Onsite 4 轮（多源印证）。
- **评分重点**：正确性与边界处理优先于极致优化；系统设计题看取舍说明。

## 高频题

### Coding
| 题目 | 方向 | 来源 | 可信度 |
| :-- | :-- | :-- | :-- |
| 交易流水去重与按账户汇总 | Hash map / 滑动窗口 | [面经 A](https://www.example.com/interview-experiences/tailspin-payments-backend-oa) | 单一来源 |
| 支付路由：最低手续费路径 | 图 / Dijkstra | [面经 A](https://www.example.com/interview-experiences/tailspin-payments-backend-oa)、[论坛帖](https://www.example.com/forum/tailspin-payments-senior-backend-2026) | 多源印证 |
| 限流器：每商户每秒 N 次 | 滑动窗口 / 令牌桶 | [论坛帖](https://www.example.com/forum/tailspin-payments-senior-backend-2026) | 单一来源 |

### System Design
| 题目 | 关键点 | 来源 | 可信度 |
| :-- | :-- | :-- | :-- |
| 设计幂等的支付授权 API | 幂等键、请求指纹、重试语义 | [工程博客](https://blog.tailspin.example/engineering/idempotent-ledger) | 单一来源 |
| 设计对账管道 | 分区、顺序保证、差异报告 | [面经 A](https://www.example.com/interview-experiences/tailspin-payments-backend-oa) | 单一来源 |

### BQ
| 题目 | 来源 | 可信度 |
| :-- | :-- | :-- |
| 讲一次你对系统可靠性负责的经历 | [论坛帖](https://www.example.com/forum/tailspin-payments-senior-backend-2026) | 单一来源 |
| 讲一次与其他团队意见不一致的经历 | [面经 A](https://www.example.com/interview-experiences/tailspin-payments-backend-oa) | 单一来源 |

## STAR 映射表
| 公司价值观 | 推荐故事 | 备注 |
| :-- | :-- | :-- |
| Ownership | [[STAR_结算账本重构]] | 强调主动牵头、量化结果（p99 -38%） |
| Customer first | [[STAR_黑五峰值扩容]] | 突出商户视角与零停机 |
| 协作与分歧 | [[STAR_幂等协议分歧]] | 用数据说服 Risk 团队 |
| 从失败中学习 | [[STAR_迁移事故复盘]] | 重点讲改进清单 |

## 缺口建议
> [!warning] 简历与 JD 的差距
> - JD 提到 `gRPC`、`Temporal`：母版简历没有对应经历。如果有真实经验，请先补充到 Master_Resume 再重新定制；没有则不要在面试中声称有。
> - 系统设计题务必讲清楚「幂等键 + 请求指纹」，这与你的真实经历（`exp.northwind.2023.2`）直接相关。

## 倒计时计划
- [x] 阅读 JD 与公司工程博客 ✅ 2026-12-19
- [ ] 刷 3 道图论题（Dijkstra、拓扑排序） 📅 2026-12-20
- [ ] 刷 3 道滑动窗口 / 限流器题 📅 2026-12-21
- [ ] 模拟一次 90 分钟限时 OA 📅 2026-12-22
- [ ] 复习 4 个 STAR 故事，各说一遍（每个 ≤ 2 分钟） 📅 2026-12-23
- [ ] 检查网络、IDE 与摄像头；早睡 📅 2026-12-23
- [ ] 完成 OA 📅 2026-12-24
