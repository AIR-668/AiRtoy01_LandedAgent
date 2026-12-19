---
type: master_resume
name: "Avery Lin"
headline: "Backend Engineer · Payments & Distributed Systems"
email: "avery.lin@example.com"
phone: "+1 (555) 010-0142"
location: "Seattle, WA"
links:
  - {label: "LinkedIn", url: "https://www.linkedin.com/in/avery-lin-demo"}
  - {label: "GitHub", url: "https://github.com/avery-lin-demo"}
work_authorization: "H-1B holder, requires transfer sponsorship"
---

%%
示例数据：Avery Lin 是虚构人物，所有公司、学校与数字均为虚构。setup.sh 已在 vault/ 里生成 Master_Resume.md，请直接在那份里用自己的真实经历覆盖；本文件只作参考，工具不读。
ID 规则（解析器依赖，请勿破坏）：
- 条目标题  ### [<id>] 职位 | 组织     例：### [exp.northwind.2023] Senior Software Engineer | Northwind Payments
- 条目元信息  > 地点 | 起 – 止 | tags: a, b   （日期 YYYY-MM 或 YYYY，止可写 Present）
- 要点  - [<条目id>.<序号>] 一句话事实      例：- [exp.northwind.2023.1] ...
- ID 全部小写、用 . 分隔、全库唯一；写入后不要再改（STAR 故事和已生成的简历按 ID 引用）。
- 每个要点只写一个可验证的事实，并带上数字（延迟、吞吐、百分比、团队规模）。
- 没有 [id] 的行会被忽略并给出警告。
%%

## Summary
- [summary.1] Backend engineer with 6 years building payment, ledger and metering systems in Go and Java, with a focus on correctness under high load.
- [summary.2] Led a 6-engineer squad that moved a settlement ledger to 18,000 TPS and cut p99 latency by 38%; comfortable owning designs from RFC through on-call.

## Experience
### [exp.northwind.2023] Senior Software Engineer | Northwind Payments
> Seattle, WA | 2023-03 – Present | tags: payments, distributed-systems, go, kafka, postgresql

- [exp.northwind.2023.1] Led the redesign of the settlement ledger into an event-sourced service on Go, PostgreSQL and Kafka, cutting p99 latency 38% (420 ms → 260 ms).
- [exp.northwind.2023.2] Designed an idempotency-key framework for payment APIs adopted by 14 services, eliminating duplicate-charge incidents (11 in the two prior quarters, 0 since).
- [exp.northwind.2023.3] Scaled the ledger write path from 4,200 to 18,000 TPS ahead of Black Friday 2025 using partitioned Kafka consumers and batched writes, with zero downtime.
- [exp.northwind.2023.4] Led a 6-engineer squad and mentored 4 engineers; redesigned the on-call rotation and alert rules, reducing pages by 45%.
- [exp.northwind.2023.5] Built a reconciliation pipeline matching $2.1B of monthly payment volume against bank files, shrinking manual reconciliation from 3 days to 4 hours.
- [exp.northwind.2023.6] Introduced quarterly failover drills for a 3-region deployment, improving regional failover recovery time from 25 min to 6 min.

### [exp.contoso.2020] Software Engineer | Contoso Cloud
> Seattle, WA | 2020-07 – 2023-02 | tags: billing, metering, java, kubernetes, redis

- [exp.contoso.2020.1] Built a multi-tenant usage-metering service in Java processing 1.2B events per day with at-least-once delivery and deduplication.
- [exp.contoso.2020.2] Migrated 30 services from VMs to Kubernetes, reducing infrastructure cost 27% (about $310k per year).
- [exp.contoso.2020.3] Cut p95 latency of the billing API from 480 ms to 190 ms through Redis caching and PostgreSQL query and index tuning.
- [exp.contoso.2020.4] Implemented a Redis-backed token-bucket rate limiter protecting 200+ endpoints, absorbing 3 traffic spikes that previously caused outages.
- [exp.contoso.2020.5] Rebuilt the CI pipeline with remote caching, reducing build time from 28 to 9 minutes for a 40-engineer organization.

## Projects
### [proj.ledgerlint.2022] LedgerLint (open source) | Personal project
> Remote | 2022-01 – 2022-08 | tags: python, static-analysis, fintech

- [proj.ledgerlint.2022.1] Built a Python static-analysis tool that flags non-atomic balance updates and missing idempotency keys in payment code; 410 GitHub stars.
- [proj.ledgerlint.2022.2] Ran the tool on 3 internal services at Contoso Cloud and found 17 real race-condition risks, all fixed within one quarter.

### [proj.retrykit.2024] RetryKit | Personal project
> Remote | 2024-03 – 2024-09 | tags: go, reliability, open-source

- [proj.retrykit.2024.1] Wrote a Go library for retries with jittered exponential backoff and idempotency-key propagation; adopted by 9 external repositories.
- [proj.retrykit.2024.2] Added property-based tests covering 50,000 randomized failure schedules per run, catching 4 ordering bugs before release.

## Education
### [edu.lakeside.2019] M.S. Computer Science | Lakeside Institute of Technology
> Seattle, WA | 2017-09 – 2019-06

- [edu.lakeside.2019.1] Thesis: a Raft-based replicated key-value store with linearizable reads; 3x read throughput over the leader-only baseline.
- [edu.lakeside.2019.2] Teaching assistant for Distributed Systems (120 students); GPA 3.9/4.0.

### [edu.eastvale.2017] B.S. Computer Science | Eastvale University
> Eastvale, OR | 2013-09 – 2017-06

- [edu.eastvale.2017.1] Graduated with honors; Dean's List for 6 of 8 semesters.

## Skills
- [skills.languages] Languages: Go, Java, Python, SQL, TypeScript
- [skills.infra] Infrastructure: Kubernetes, Docker, Terraform, AWS, Linux
- [skills.data] Data and messaging: PostgreSQL, Redis, Kafka, Elasticsearch
- [skills.practices] Practices: Event sourcing, idempotency design, observability (Prometheus, OpenTelemetry), on-call and incident response

## Certifications
- [cert.lakeside.2022] Distributed Systems Professional Certificate, Lakeside Institute Extension (2022)
