---
type: job_preferences
search:
  keywords: ["backend engineer", "software engineer payments", "distributed systems engineer"]
  locations: ["Seattle, WA", "Remote"]
  remote_ok: true
  hours_old: 72
  sites: [linkedin, indeed, google]
  results_per_search: 25
  country_indeed: "USA"
filters:
  blacklist_companies: ["Initech Staffing"]
  blacklist_keywords: ["C2C", "contract-to-hire", "staffing agency"]
  exclude_levels: ["intern", "principal", "director"]
  min_salary_usd: 150000
visa:
  needs_sponsorship: true
  status: "H-1B (requires transfer sponsorship)"
scoring:
  weights: {skill: 0.5, visa: 0.3, salary: 0.2}
  tier_thresholds: {A: 85, B: 70, C: 55}
---

# 求职偏好（示例：Avery Lin）

> 上方 frontmatter 由程序读取，请保持 YAML 合法；下方正文是写给 Agent 的自由备注。先把本文件复制为 `Job_Preferences.md`，在项目目录运行 `cp -n vault/01_Profile_Base/Job_Preferences.example.md vault/01_Profile_Base/Job_Preferences.md`，再改那份（`setup.sh` 不会替你复制）。关键词和城市还和示例一样时，`/scout` 和晨报的岗位雷达不会运行。本文件只作参考，工具不按它搜索。

## 字段说明

### search：怎么搜
- `keywords`：每个关键词各搜一次（`/scout`）。用岗位名而不是技术栈，例如 `backend engineer`。
- `locations`：城市或 `Remote`，每个城市与每个关键词组合搜索；`Remote` 表示只搜远程岗位。
- `remote_ok`：是否接受远程岗位。
- `hours_old`：只看最近多少小时内发布的岗位，`72` 即 3 天，适合每天跑。
- `sites`：数据源，可选 `linkedin`、`indeed`、`glassdoor`、`google`、`zip_recruiter`。
- `results_per_search`：每次搜索最多取多少条，越大越慢、也越容易触发反爬。
- `country_indeed`：Indeed 的国家站点，美国填 `USA`。
- `proxies`（可选）：代理列表，例如 `["user:pass@host:port"]`；经常被限流时再配置。

### filters：怎么过滤
- `blacklist_companies`：不想投的公司（外包、猎头公司等），命中即丢弃。
- `blacklist_keywords`：JD 中出现即丢弃的词，例如 `C2C`、`contract-to-hire`。
- `exclude_levels`：职级关键词黑名单，`principal`、`director` 这类超出你范围的级别。
- `min_salary_usd`：年薪下限（美元）。JD 写明的年薪上限低于它时直接过滤掉；JD 没写薪资或不是美元时不过滤，交给薪资分判断。时薪、月薪会先折算成年薪。

### visa：身份
- `needs_sponsorship`：是否需要雇主担保签证。为 `true` 时，JD 明确写「unable to sponsor / no sponsorship」、要求美国公民身份或安全许可的岗位一律记为 Skip（分数照常给出，笔记里写明原因）。
- `status`：当前身份，仅作为打分与填表的参考。

### scoring：怎么打分
- `weights`：三个维度的权重（技能匹配、签证友好度、薪资潜力），建议加起来为 1。
- `tier_thresholds`：`match_score` 大于等于阈值即落入该档位；低于 C 档记为 Skip。
  - A（至少 85 分）：必投，精细定制简历。
  - B（70–84 分）：常规投递。
  - C（55–69 分）：备选，有空再看。

## 给 Agent 的备注
- 优先支付、账务、基础设施类团队；对纯前端、纯数据分析岗位不感兴趣。
- 最早到岗时间 2027-02-01；愿意搬家，但更偏好西雅图或远程。
- 面试排期尽量避开周日。
