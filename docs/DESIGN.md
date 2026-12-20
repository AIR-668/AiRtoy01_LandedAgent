---
title: Landed Agent —— 全自动求职与面试管家 Agent 完整想法、架构设计与开源参考笔记
repo: https://github.com/AIR-668/AIR01_LandedAgent.git
local_path: ~/Documents/Agents/ClaudeCode/AIR01_GitHub/01LandedAgent/
license: Apache License 2.0
tags: [project-design, claude-code, agent, job-hunt, obsidian, mcp, github-repos]
status: design-ready
updated: 2026-12-19
---

# Landed Agent —— 全自动求职与面试管家 Agent 完整笔记

## 项目基础信息

* **项目名称**：`Landed Agent`
* **一句话简介**：`An AI job-search agent that helps you go from searching to landed.`
* **GitHub 仓库**：`https://github.com/AIR-668/AIR01_LandedAgent.git`（Public，Apache License 2.0）
* **本地项目路径**：`~/Documents/Agents/ClaudeCode/AIR01_GitHub/01LandedAgent/`
* **Python 包名**：`landed_agent`
* **核心底座**：Claude Code + MCP 生态 + Obsidian Vault (SSOT) + 开源执行引擎（`python-jobspy` / `browser-use` / `Crawl4AI` / `WeasyPrint`）

---

## 第一部分：项目命名与 Landed Agent 完整架构设计（Obsidian + Claude Code）

### 一、 项目命名方案（直白、好记、寓意吉利）

主推命名：**`Landed Agent`**，GitHub 仓库为 **`AIR01_LandedAgent`**。英文求职语境中 “Landed (an offer / a job)” 直接代表“成功上岸、斩获 Offer”，一眼就能看懂项目定位，无需猜测和额外解释，同时自带“稳稳落地、拿到好结果”的吉利寓意。

| 候选名称 | 寓意与气质 | 适用风格 |
| :--- | :--- | :--- |
| **`Landed Agent`**（主推） | Landed = 成功上岸 / 斩获 Offer，直白清晰、零理解成本 | 专业实用、一目了然、GitHub 辨识度高 |
| **`OfferKoi`**（锦鲤录） | Offer + 锦鲤，直白好记 | 偏轻松接地气 |
| **`KoiLeap`**（跃鲤） | 鲤鱼跃龙门，锦鲤好运 + 职场跃迁 | 偏文化寓意、极客品牌感 |
| **`QingYun`**（青云） | “好风凭借力，送我上青云” | 东方雅致、大气稳重 |

### 二、 系统顶层架构设计（Single Source of Truth 原则）

引入 **Obsidian** 后，最彻底、最优雅的架构是确立 **“Obsidian Markdown 为唯一真相源（SSOT），Excel 为自动派生的只读分析报表”**，避免双向同步 `tracker.md` 和 `tracker.xlsx` 时出现格式错乱与冲突。

```text
┌─────────────────────────────────────────────────────────────────────────┐
│                    Layer 1: 交互与可视化层 (Obsidian Vault)               │
│  [Dashboard 实时看板]  [Kanban 投递漏斗]  [公司/岗位图谱]  [面经 & STAR 库]  │
│        ▲                                                   │            │
│        │ (读写 YAML Frontmatter & Markdown)                 ▼ (单向导出) │
│        │                                             [tracker.xlsx]     │
├────────┼────────────────────────────────────────────────────────────────┤
│        ▼          Layer 2: 大脑与编排层 (Claude Code Harness)             │
│  CLAUDE.md (全局铁律) │ .claude/commands/ (工作流) │ settings.json (护栏) │
│  [双审机制：简历生成 Agent + 事实防幻觉校验 Agent]                           │
├─────────────────────────────────────────────────────────────────────────┤
│                    Layer 3: 连接与感知层 (MCP Servers)                    │
│   Gmail MCP (OAuth 只读)  │  Search/Exa/Tavily MCP  │  Filesystem MCP    │
├─────────────────────────────────────────────────────────────────────────┤
│                  Layer 4: 开源执行引擎层 (Python Toolbox)                 │
│  python-jobspy (岗位雷达) │ WeasyPrint/LaTeX (单页PDF)                    │
│  browser-use + CDP (拟人填表) │ Crawl4AI (面经清洗) │ openpyxl (报表同步)  │
└─────────────────────────────────────────────────────────────────────────┘
```

#### 核心设计升级点（充分利用无限 API）
1. **单文件一岗位（Atomic Notes）**：不再把所有投递硬塞进一张巨型 Markdown 表格，而是每个岗位生成独立 `.md` 文件，靠 YAML Frontmatter 存储状态，由 Obsidian 的 **Dataview / Kanban** 插件动态聚合视图。这样 Claude Code 每次只修改几十字节的元数据，零冲突、永不写崩格式。
2. **双 Agent 简历质检闭环（Generator + Auditor）**：简历改写引入独立审查环节——生成完毕后自动校验是否编造经历、检测 ATS 关键词覆盖率，并用脚本测量渲染后的 PDF 页数；一旦溢出第 2 页，自动回炉精简重编，确保输出严丝合缝的单页精品简历。
3. **面经与个人故事库自动耦合**：收到面试邀请时，不仅全网抓取公司面经，还会自动读取 Obsidian 里的 `STAR_Stories/` 经历素材库，输出“针对该公司价值观（如 Amazon LP、Google Googleyness）的定制回答映射表”。
4. **代码仓与隐私库物理隔离**：开源在 GitHub 的 `AIR01_LandedAgent` 仓库只包含引擎代码和空白 Obsidian 模板（`vault_template/`）；真实的简历、求职记录、面经笔记全部存放在 `.gitignore` 忽略的 `vault/` 目录中（可单独挂载私有 Git 仓库或 iCloud/Obsidian Sync 跨设备同步）。

### 三、 Obsidian Vault 数据建模与管理设计

将 `~/Documents/Agents/ClaudeCode/AIR01_GitHub/01LandedAgent/vault/` 直接作为 Obsidian 知识库打开，配合 3 个必备社区插件：**Dataview**（动态表格与统计）、**Kanban**（拖拽式状态看板）、**Tasks**（面试与 OA 截止日期提醒）。

#### 1. Obsidian Vault 目录结构
```text
vault/                                  # 在 Obsidian 中直接作为 Vault 打开（Git 忽略）
├── 00_Dashboard/
│   ├── 🎯 求职总控台.md                 # Dataview 动态仪表盘（漏斗转化率、今日待办、面试倒计时）
│   └── 📋 投递进度看板.md               # Obsidian Kanban 视图
├── 01_Profile_Base/                    # 【个人母库】Claude 唯一允许引用的事实来源
│   ├── Master_Resume.md                # 全量模块化简历（所有项目、量化数据、技术栈）
│   ├── Applicant_Profile.json          # 自动填表用的结构化基础信息（教育、工签、链接等）
│   ├── Job_Preferences.md              # 目标岗位、薪资底线、黑名单公司、偏好城市
│   └── STAR_Stories/                   # 行为面个人故事库（按 Leadership/Conflict/Failure 分类）
│       ├── STAR_高并发架构重构.md
│       └── STAR_跨团队需求推进.md
├── 02_Jobs/                            # 【岗位原子库】每个岗位一篇独立笔记
│   └── 2026-12-18_Stripe_Senior_SWE.md
├── 03_Companies/                       # 【公司情报库】同一公司多个岗位共用双向链接
│   └── Stripe.md                       # 汇总公司动态、技术栈、高频考题、薪酬区间
├── 04_Interviews/                      # 【面经突击手册】收到邀请后自动生成
│   └── 2026-12-22_Stripe_OA_Prep.md
├── 05_Daily_Briefings/                 # 【每日晨报】定时任务生成的早间汇总
│   └── 2026-12-18_Briefing.md
└── 99_Attachments/
    ├── Resumes/                        # 编译好的定制 PDF 简历（可直接嵌入笔记预览）
    └── Exports/
        └── tracker.xlsx                # 自动从 02_Jobs/ 编译导出的 Excel 总表
```

#### 2. 岗位原子笔记模板（`02_Jobs/*.md`）
```markdown
---
type: job
job_id: "stripe-swe-20261218"
company: "[[Stripe]]"
role: "Senior Software Engineer, Payments"
location: "Remote / Seattle, WA"
salary_range: "$185k - $240k"
source: "LinkedIn"
apply_url: "https://stripe.com/jobs/listing/..."
match_score: 92
tier: "A"                    # A: 必投精改 / B: 自动投递 / C: 备选 / Skip: 忽略
status: "OA"                 # Discovered / Tailored / Applied / OA / Screen / Onsite / Offer / Rejected / Ghosted
applied_date: 2026-12-18
last_email_date: 2026-12-20
next_deadline: 2026-12-24
resume_pdf: "[[99_Attachments/Resumes/2026-12-18_Stripe_SWE.pdf]]"
prep_doc: "[[04_Interviews/2026-12-22_Stripe_OA_Prep]]"
gmail_thread_id: "18c9f3a2b10e4d12"
tags: [backend, distributed-systems, tier-A]
---

# Senior Software Engineer, Payments @ [[Stripe]]

## 匹配度诊断（AI 自动生成）
- **核心优势**：分布式事务与高吞吐支付链路经验高度匹配。
- **关键词缺口**：JD 强调 `Ruby` 与 `Idempotency Key`，简历中已强化幂等性设计表述。

## 邮件与状态时间线（Gmail MCP 自动追加）
- **2026-12-20**：收到 HackerRank OA 邀请（截止 12/24，时长 60 分钟）。
- **2026-12-18**：完成定制简历编译并通过浏览器提交申请。

## 原始 JD 归档
> （由爬虫清洗后的完整 Markdown JD，防止原链接失效后无法复习）
```

#### 3. Obsidian 总控台动态查询示例（`00_Dashboard/🎯 求职总控台.md`）
```dataview
TABLE
  company AS "公司",
  role AS "岗位",
  tier AS "评级",
  match_score AS "匹配分",
  status AS "当前状态",
  next_deadline AS "截止/面试日",
  prep_doc AS "面经手册"
FROM "02_Jobs"
WHERE status != "Rejected" AND status != "Ghosted" AND status != "Skip"
SORT match_score DESC, applied_date DESC
```

### 四、 五大核心自动化工作流闭环

| 指令 | 职责 | 底层工具链 | 关键工程策略 |
| :--- | :--- | :--- | :--- |
| **`/scout`** | 每日岗位雷达与初筛 | `python-jobspy` + 本地去重数据库 (`sqlite`) | 按 `Job_Preferences.md` 抓取多平台岗位；URL/标题哈希去重；AI 结合背景进行三维评分（技能匹配、签证友好度、薪资潜力），自动为 A/B 级岗位在 `02_Jobs/` 生成笔记。 |
| **`/tailor [job_id]`** | 防幻觉定制简历与编译 | Claude 双审 + `WeasyPrint` (HTML/CSS→PDF) 或 `LaTeX` | **Step 1**：提取 JD 硬技能关键词，从 `Master_Resume.md` 裁剪最相关项目并重写措辞。<br>**Step 2（事实审计）**：独立校验所有数字、公司名、时间线是否 100% 源自母版。<br>**Step 3（版式自检）**：渲染 PDF 并用 `pypdf` 检测页数，若 `> 1` 页则自动压缩行距或精简低权重词句并重编。 |
| **`/apply [job_id]`** | 安全可控的半/全自动投递 | `browser-use` + 独立 Chrome Profile (CDP) | 连接独立求职专用 Chrome（带 `--remote-debugging-port=9222`），自动上传对应 PDF 并填表。**强制护栏**：遇到验证码、首次账号注册、开放式主观问答题（如“Why us?”）或点击最终 Submit 前，支持按配置暂停并通知人工确认，防止乱交低质量表单。 |
| **`/sync-gmail`** | Gmail 状态机感知与报表同步 | Gmail MCP (`readonly`) + `openpyxl` | 仅检索过去 N 天内与 `02_Jobs/` 中公司域名/关键词匹配的邮件；用状态机精准分类（确认信/OA/约面/拒信/猎头直联）；更新对应岗位笔记的 YAML 状态与时间线，并自动重新生成 `tracker.xlsx`。若检测到 **OA 或面试邀请**，自动询问或直接触发 `/prep`。 |
| **`/prep [公司或job_id]`** | 全网面经爬取与备战管家 | `Crawl4AI` + Search MCP (Tavily/Exa) | 针对目标公司抓取近期高频 Coding 题、System Design 考题、面试流程、近期技术博客与新闻；读取 `STAR_Stories/` 匹配定制化 BQ 话术，同时更新 `03_Companies/` 档案并在 `04_Interviews/` 生成结构化突击指南。 |

### 五、 GitHub 开源仓库架构与安全护栏

#### 1. 本地目录与仓库目录树
* **本地绝对路径**：`~/Documents/Agents/ClaudeCode/AIR01_GitHub/01LandedAgent/`
* **远程 GitHub 仓库**：`https://github.com/AIR-668/AIR01_LandedAgent.git`

```text
01LandedAgent/                       # 对应 GitHub: AIR-668/AIR01_LandedAgent
├── CLAUDE.md                        # 【核心大脑】项目架构说明、简历零编造红线、工具调用规范
├── LICENSE                          # Apache License 2.0
├── .mcp.json.example                # MCP 模板（Gmail、Tavily/Exa、Filesystem）
├── .env.example                     # 环境变量模板（API Keys、Chrome CDP 端口、推送 Webhook）
├── .gitignore                       # 严格屏蔽 vault/、.env、.mcp.json、token.json、*.db
├── pyproject.toml                   # 使用 uv 管理的现代 Python 依赖配置（包名 landed_agent）
├── .claude/
│   ├── settings.local.json.example  # 权限白名单（允许读写 vault/、跑 Python、只读 Gmail）
│   └── commands/
│       ├── setup-check.md           # /setup-check：一键环境诊断与初始化引导
│       ├── scout.md                 # /scout：抓岗位、去重、打分入库
│       ├── tailor.md                # /tailor：双审定制简历 + 单页 PDF 编译
│       ├── apply.md                 # /apply：CDP 接管浏览器填表
│       ├── sync-gmail.md            # /sync-gmail：扫邮件更新 Obsidian & Excel
│       ├── prep.md                  # /prep：全网面经爬取 + STAR 故事匹配
│       └── morning-brief.md         # /morning-brief：组合调度（/sync-gmail + /scout + 推送）
├── src/
│   └── landed_agent/
│       ├── config.py                # 统一路径与配置管理（Pydantic Settings）
│       ├── vault_io.py              # 解析与安全写回 Obsidian YAML Frontmatter
│       ├── dedup_store.py           # SQLite 岗位指纹去重与状态历史库
│       ├── scraper_jobs.py          # 封装 python-jobspy
│       ├── scraper_intel.py         # 封装 Crawl4AI + 搜索聚合清洗面经
│       ├── resume_engine.py         # HTML/CSS(WeasyPrint) 或 LaTeX 编译 + PDF 单页校验
│       ├── auto_applier.py          # 封装 browser-use + CDP 隔离浏览器 + 人工接管钩子
│       ├── excel_exporter.py        # 扫描 vault/02_Jobs/ 生成带条件格式的 tracker.xlsx
│       └── notifier.py              # 每日晨报与面试提醒推送（Slack/飞书/Telegram/macOS 通知）
├── templates/
│   └── resume/                      # 排版精美的单页简历模板（Jinja2 HTML/CSS + LaTeX 可选）
│       ├── modern_clean.html
│       └── modern_clean.css
├── vault_template/                  # 【空白 Obsidian 模板库】供初始化复制为本地 vault/
│   ├── .obsidian/                   # 预置推荐插件清单与基础配置
│   ├── 00_Dashboard/
│   ├── 01_Profile_Base/
│   │   ├── Master_Resume.example.md
│   │   ├── Applicant_Profile.example.json
│   │   └── Job_Preferences.example.md
│   ├── 02_Jobs/
│   ├── 03_Companies/
│   ├── 04_Interviews/
│   └── 05_Daily_Briefings/
├── scripts/
│   ├── setup.sh                     # 一键部署脚本（安装 uv、依赖、Playwright、初始化 vault/）
│   ├── launch_chrome.sh             # 启动独立隔离的求职专用 Chrome（带 9222 调试端口）
│   └── run_daily.sh                 # 供 launchd/crontab 调用的无头自动化脚本
└── README.md                        # 中英双语完整部署与使用手册
```

#### 2. 关键安全与稳定性护栏
* **Gmail 最小权限原则**：Google Cloud OAuth 仅申请 `https://www.googleapis.com/auth/gmail.readonly`，彻底杜绝 Agent 误删邮件或错发回复的风险。
* **浏览器物理隔离**：`scripts/launch_chrome.sh` 强制使用独立目录（`~/.landed-agent-chrome-profile`），只登录求职账号（LinkedIn/Workday/Greenhouse），与存有网银和主密码的日常浏览器彻底隔离。
* **Git 防泄露双保险**：除了完善的 `.gitignore`，在 `scripts/setup.sh` 中自动安装轻量级 Git `pre-commit` Hook——若检测到任何暂存文件包含 `vault/`、真实手机号/邮箱正则或 API Key 特征，直接阻断 `git commit`。
* **开发期安全红线**（开发环境可能受终端安全监控（EDR））：开发与测试过程中禁止任何攻击载荷测试、探测或渗透式自测；不访问 Chrome 调试端口、本机/内网/元数据服务和系统敏感文件；URL 校验等安全逻辑只用 `example.com` 一类无害示例写单测；gitleaks、pip-audit 等扫描只在 GitHub Actions CI 中运行。确需安全测试，先征得用户同意。详见仓库根目录 `CLAUDE.md`。
* **Headless 定时无人值守策略**：定时任务（`scripts/run_daily.sh` 调用 `claude -p "/morning-brief"`）**仅运行只读与分析任务**（扫 Gmail、抓新岗位、打分、给新面试生成面经手册、推送晨报），**绝不在定时后台自动点提交投递**。

### 六、 分阶段落地路线图
1. **Milestone 1（第 1 天跑通核心闭环）**：初始化本地仓库与 Obsidian `vault/` → 跑通 `/tailor`（双审改简历 + 单页 PDF 校验）与 `excel_exporter.py`（Obsidian 自动导出 Excel）。
2. **Milestone 2（第 2～3 天接入外部感知）**：配置 Gmail 只读 OAuth 与 MCP → 跑通 `/sync-gmail` 与 `/scout`（JobSpy 自动抓岗位入 Obsidian）→ 配置每日早 8 点定时晨报。
3. **Milestone 3（第 4～5 天拉满全能管家）**：接入 `Crawl4AI` 跑通 `/prep` 面经与 STAR 映射 → 配置独立 Chrome CDP 调试 `/apply` 半自动/全自动填表。

### 七、 可直接发给 Claude Code 的终极初始化 Prompt

在终端进入 `~/Documents/Agents/ClaudeCode/AIR01_GitHub/01LandedAgent/`，克隆或关联远程仓库 `https://github.com/AIR-668/AIR01_LandedAgent.git`，启动 Claude Code 后直接粘贴以下 Prompt：

```markdown
请你作为首席 AI 系统架构师，帮我在当前目录 `~/Documents/Agents/ClaudeCode/AIR01_GitHub/01LandedAgent/` 构建一个开源级别、专为 Claude Code 优化的个人全自动求职与面试管家 Agent 项目，项目名称为 `Landed Agent`，对应的公开 GitHub 仓库为 `https://github.com/AIR-668/AIR01_LandedAgent.git`（Apache License 2.0）。

我有充足的 API 额度，因此架构设计以“最高质量、零幻觉、强模块化、开箱即用”为第一目标。本项目以 **Obsidian Vault** 作为核心数据层和唯一真相源（SSOT），所有岗位、公司情报、面经和状态追踪都以带 YAML Frontmatter 的 Markdown 原子笔记管理，并自动派生同步 `tracker.xlsx`。

### 一、 架构与目录要求
请严格按以下职责划分创建完整代码和配置（禁止留 `TODO` 占位符）：
1. **代码与隐私物理隔离**：
   - 所有真实个人数据与笔记存放在 `vault/` 目录（必须加入 `.gitignore`）。
   - 仓库内提供完整的 `vault_template/`（包含 `00_Dashboard/` 里的 Dataview 动态总控台和 Kanban 模板、`01_Profile_Base/` 的 `.example` 模板文件、以及 `02_Jobs/`、`03_Companies/`、`04_Interviews/`、`05_Daily_Briefings/`、`99_Attachments/` 目录）。
   - 编写 `.gitignore` 并在 `scripts/setup.sh` 中配置基础 `pre-commit` 防泄露检查，防止隐私文件和密钥被提交到公开的 GitHub 仓库 `AIR-668/AIR01_LandedAgent`。
2. **Python 工具箱（使用 `uv` + `pyproject.toml` 管理，包名 `landed_agent`）**：
   - `src/landed_agent/vault_io.py`：使用 `python-frontmatter` 安全读写 Obsidian 笔记的 YAML 元数据与正文，并提供在笔记指定章节追加时间线记录的辅助函数。
   - `src/landed_agent/dedup_store.py`：使用 SQLite 记录已抓取岗位的 URL/公司+标题指纹，避免重复抓取和重复投递。
   - `src/landed_agent/scraper_jobs.py`：封装 `python-jobspy`，读取 `vault/01_Profile_Base/Job_Preferences.md` 的配置批量抓取最新岗位、去重，并输出待评分的 JSON 列表。
   - `src/landed_agent/resume_engine.py`：使用 `Jinja2` + `WeasyPrint`（提供一套现代极简、ATS 友好的 `templates/resume/modern_clean.html` & `.css` 模板）将定制后的 JSON/Markdown 简历编译为 PDF，并使用 `pypdf` 自动校验页数（若超过 1 页返回具体溢出信息以便 Agent 自动压缩重编）。
   - `src/landed_agent/excel_exporter.py`：扫描 `vault/02_Jobs/*.md` 的 YAML Frontmatter，使用 `openpyxl` 导出带表头样式、状态颜色条件格式和列宽自适应的 `vault/99_Attachments/Exports/tracker.xlsx`。
   - `src/landed_agent/scraper_intel.py`：封装 `crawl4ai` 抓取并清洗指定 URL 列表的网页内容为干净 Markdown，供 Claude 整理公司面经与技术动态。
   - `src/landed_agent/auto_applier.py`：封装 `browser-use` + Playwright，通过 CDP（默认 `http://localhost:9222`）接管独立隔离的 Chrome 浏览器，读取 `Applicant_Profile.json` 与指定 PDF 简历填写申请表单；内置人工接管机制（遇到验证码、登录失效、或提交前的最终确认时暂停等待终端输入）。
   - `src/landed_agent/notifier.py`：支持通过 Webhook（Slack/飞书/Discord）或 macOS 系统通知发送每日晨报与高优先级面试提醒。
3. **Claude Code 原生大脑与工作流**：
   - 编写高质量 `CLAUDE.md`：定义 Landed Agent 的系统架构、Obsidian Frontmatter 严格 Schema、**简历零编造铁律（双审校验流程：生成 + 独立事实核查 + 单页校验）**、以及所有 Python CLI 的调用方式。
   - 编写 `.mcp.json.example`（包含只读 Gmail MCP、Tavily/Exa 搜索 MCP 配置模板）与 `.claude/settings.local.json.example`（安全权限白名单）。
   - 在 `.claude/commands/` 下创建 7 个完整的 Slash Commands：`setup-check.md`、`scout.md`、`tailor.md`、`apply.md`、`sync-gmail.md`、`prep.md`、`morning-brief.md`。
     - 特别要求：`/sync-gmail` 检测到新的 OA 或面试邀请时，自动更新对应岗位笔记状态、导出 Excel，并主动提示或触发 `/prep`；`/prep` 在整理面经时需同时读取 `vault/01_Profile_Base/STAR_Stories/` 生成针对性的行为面映射表。
4. **一键部署与运维脚本**：
   - `scripts/setup.sh`：检查并安装 `uv`、同步依赖、安装 Playwright 浏览器、从 `vault_template/` 初始化本地 `vault/`（不覆盖已有文件）、创建 `.env` 模板副本。
   - `scripts/launch_chrome.sh`：使用独立的 `--user-data-dir="$HOME/.landed-agent-chrome-profile"` 和 `--remote-debugging-port=9222` 启动 Chrome。
   - `scripts/run_daily.sh`：供 macOS `launchd` / `crontab` 定时调用的 Headless 脚本（执行 `claude -p "/morning-brief"`，仅做只读抓取、邮件同步与晨报推送，不自动提交投递）。
   - 编写结构清晰、图文并茂（含架构图和 Obsidian 插件配置指引）的 `README.md`。

### 二、 执行顺序
1. 先输出最终确认的文件清单与模块接口约定；
2. 逐步创建所有文件并确保 Python 代码语法正确、可直接通过 `uv run` 测试；
3. 为核心模块（`vault_io.py`、`resume_engine.py`、`excel_exporter.py`）编写基础 pytest 单元测试并运行验证；
4. 最后给出我在本地首次运行 `scripts/setup.sh`、打开 Obsidian Vault、配置 Gmail 只读 OAuth 以及首次推送到 `https://github.com/AIR-668/AIR01_LandedAgent.git` 的简明操作清单。
```

---

## 第二部分：5 大最火/最智能开源求职项目完整参考（截图原文整理）

> 以下内容整理自截图 `IMG_3629.jpg`～`IMG_3636.jpg`（含 `career-ops`、`ai-job-search`、`AIHawk`、`AutoApply-AI`、`Resume-Tailor-AI` / `Tailorwright` 完整解析与终极融合建议）。

### 一、 最契合你的“Claude Code 原生求职管家”（强烈推荐直接 Fork 魔改）

#### 1. `career-ops-hq/career-ops`（88k+ Stars，目前最火）
* **定位**：专为 Claude Code、Codex 等 AI CLI 打造的本地端到端求职与职业运营系统。
* **为什么最值得参考**：
  * **原生的多 CLI 技能架构**：仓库内置了完整的 `AGENTS.md`、`CLAUDE.md` 以及 `.claude/skills/career-ops` 目录，打开 Claude Code 即可直接通过指令驱动整个流程。
  * **智能评估与零 Token 扫描**：支持扫描 150+ 招聘源，对每个岗位进行 5 个维度的 1–5 分深度打分评估（低于 4.0 分自动劝退），并生成针对 ATS 优化的 PDF 简历和 Greenhouse/Ashby/Lever 表单的现成回答。
  * **本地状态追踪**：全部数据基于本地 Markdown/YAML 管理，无云端隐私泄露风险，甚至自带终端看板（Go Terminal Dashboard）查看投递漏斗。
* **你的二次开发空间**：它的设计理念是“辅助填表 + 人工点最终提交（Human-in-the-loop）”。你有无限 API，可以在它的基础上加上 **Gmail MCP 自动读邮件更新状态** 以及 **定时面经爬虫 Skill**，把它升级为全自动管家。

#### 2. `ai-job-search-dev/ai-job-search`（架构最硬核的 Claude Code 框架）
* **定位**：完全建立在 Claude Code 之上的本地求职 Agent 框架，主打“Fork it and own it（Fork 下来完全归你掌控）”。
* **为什么最智能（架构极佳）**：
  * **多智能体对抗审稿机制（Drafter-Reviewer Loop）**：当你运行 `/apply` 时，主 Agent 负责用 LaTeX 撰写定制简历和 Cover Letter，同时会拉起一个**没有文件修改权限的独立子智能体（`application-reviewer` Subagent）**去调研目标公司背景、挑刺简历漏洞，逼迫主 Agent 反复修改，直到简历严格控制在两页以内，最后还会解析生成 PDF 的文本层以验证 ATS 机器可读性。
  * **全生命周期 Slash Commands**：开箱即用 `/setup`（建档）、`/scrape`（抓岗位）、`/rank`（匹配排序）、`/apply`（定制生成）、`/interview`（面试准备）、`/outcome`（结果复盘），并且原生支持 `/gmail-sync` 和 `/notion-sync` 扩展指令。
* **你的二次开发空间**：它的工作流（尤其是 `/gmail-sync` 和 `/interview`）几乎完美命中了你的所有痛点，你可以直接参考它的 `.claude/commands` 和子智能体分工方式。

### 二、 最强的“无人值守浏览器自动投递”参考项目

#### 3. `feder-cr/Jobs_Applier_AI_Agent`（即著名的 AIHawk / Auto_Jobs_Applier_AIHawk）
* **定位**：最早引爆全网的“睡觉时自动海投”开源机器人。
* **核心亮点**：自动读取你的简历提取技能与意向城市，从 38 个公开数据源检索最新岗位，自动打分筛选后，直接接管浏览器填写申请表、上传定制简历、点击发送，并把提交成功后的回执页面截图保存归档。
* **借鉴点**：可以学习它的**黑名单过滤机制**（避开特定公司或外包）以及**投递回执截图存档（Receipt Screenshot）**的工程习惯，防止投递记录丢失。

#### 4. `Rayyan9477/AutoApply-AI-Agentic-Browser-Automation-for-Job-Search`
* **定位**：基于现代 `browser-use` 引擎和语义搜索（Exa API）构建的企业级自动求职 Copilot。
* **核心亮点**：它在浏览器自动填表层（基于 `browser-use` + CDP 协议）做了非常严谨的工程防护，包括 **SubmitGuard（防误提交守卫）**、**SubmissionWatcher（提交状态监控）** 以及 **CAPTCHA 验证码人工接管中断机制（Human-in-the-loop rendezvous）**。
* **借鉴点**：如果你要自己写浏览器自动填表模块，强烈建议抄它的“防误触”和“遇到验证码暂停通知人类”的状态机设计。

### 三、 专精“高颜值简历定制与 ATS 评分”的参考项目

#### 5. `JaimeYeung/Resume-Tailor-AI` & `MrArun005/resume-tailor`（Tailorwright）
* **核心亮点**：
  * **Fact Bank（事实库）概念**：强制 AI 只能从你的真实经历事实库中重新排列组合、提炼关键词，严禁 AI 产生幻觉编造不存在的项目经历。
  * **修改前后 ATS 对比报告**：每次改完简历都会生成一份关键字覆盖率对比报告（Before -> After）和投递历史快照，让你清楚知道 AI 改了哪里。

### 💡 终极融合建议（结合无限 API + Claude Code）
1. **以 `ai-job-search` 或 `career-ops` 为骨架**：直接学习它们的 `CLAUDE.md`、子智能体 Review 机制和 Slash Commands 目录结构。
2. **引入 `AutoApply-AI` 的 `browser-use` CDP 模块**：实现本地 Chrome 接管与验证码人工暂停机制（SubmitGuard + SubmissionWatcher）。
3. **补齐专属情报模块**：写一个每天定时执行的 `Crawl4AI` + 搜索脚本，专门针对投递成功的公司爬取面经，实现“投递 -> Gmail 收到面试通知 -> 自动生成该公司最新面经手册”的完整闭环。

---

## 第三部分：早期讨论与工具选型评估归档

### 一、 核心工具/架构选型对比

| 工具 / 方案 | 定位与特点 | 对需求的支持度 | 推荐指数 |
| :--- | :--- | :--- | :--- |
| **Claude Code + MCP 生态** | 终端里的全能本地 Agent，原生支持通过 MCP 连接外部工具和本地文件系统。 | **极高**。可直接读取本地简历模板（LaTeX/Markdown/Word），调用 MCP 读写 Gmail 状态，自动更新本地 `jobs.md` 或 `.xlsx`，并能控制浏览器填表。 | ⭐⭐⭐⭐⭐ |
| **开源专用项目（如 AIHawk / JobSpy）** | GitHub 上专门针对自动海投、JD 匹配改简历的成熟开源项目。 | **高**。专门针对 LinkedIn/Indeed 等平台的表单填写和简历定制做了工程化处理，省去自己调教浏览器防封和表单 DOM 解析的麻烦。 | ⭐⭐⭐⭐⭐ |
| **OpenAI Codex CLI / 类似 Agent** | 同样是命令行编程 Agent，擅长写脚本处理数据（解析网页、操作 Excel）。 | **中高**。写 Python 爬虫和生成 Excel/MD 表格极强，但在跨应用权限打通（如安全读取 Gmail 邮件线程）上，MCP 生态不如 Claude 成熟。 | ⭐⭐⭐⭐ |
| **自建 Harness（DeepSeek API + LangGraph/CrewAI）** | 自己用 Python 写工作流框架，调用 DeepSeek 等高性价比模型。 | **中**。API 成本极低，适合大规模批量跑 JD 匹配打分；但涉及“登录态浏览器自动投递”和“OAuth 授权读 Gmail”时，工程开发和维护成本很高。 | ⭐⭐⭐ |
| **Antigravity 等通用框架** | 偏重底层或特定场景的 Agent 编排。 | **一般**。杀鸡用牛刀，且缺少开箱即用的求职网站填表适配，不如成熟的本地 CLI Agent 见效快。 | ⭐⭐ |

### 二、 Claude Pro ($20/月) 订阅额度评估与省额度策略（备忘）

* **结论**：每天精选 5～15 个岗位“改简历 + 查 Gmail + 更新表格”，$20/月完全够用；但全自动浏览器填表（Playwright MCP）属于“Token 吞金兽”，连续填表 2～3 个岗位即可触发 5 小时冷却上限。
* **各环节消耗**：改写定制简历（低，3k–8k Tokens/次）、更新 Excel/MD（极低）、每日扫 Gmail（低–中）、浏览器自动填表（极高，数万至十几万 Tokens/次）。
* **省额度混合打法**：
  1. 浏览器填表分流给本地规则插件（Simplify / Jobright）或廉价 API（DeepSeek / Gemini Flash 驱动 `browser-use`）。
  2. 每改完 2～3 份简历或处理完邮件就执行 `/clear` 清空上下文。
  3. 日常默认选 Sonnet，仅深度重构简历架构时切 Opus。
  4. 查 Gmail 先用本地 Python 脚本按关键词过滤出 3～5 封疑似求职邮件，再喂给 Claude 解析。

---

## 第四部分：讨论到的所有 GitHub Repo 汇总清单

### 1. 本项目自建仓库
* **`AIR-668/AIR01_LandedAgent`**（`https://github.com/AIR-668/AIR01_LandedAgent.git`）
  * **本地路径**：`~/Documents/Agents/ClaudeCode/AIR01_GitHub/01LandedAgent/`
  * **定位**：`Landed Agent` 主仓库（Apache License 2.0，Public），基于 Claude Code + Obsidian Vault (SSOT) 的全自动求职与面试管家 Agent。

### 2. 核心参考 / 可直接 Fork 魔改的开源求职 Agent 项目
* **`career-ops-hq/career-ops`**（88k+ Stars）
  * 原生适配 Claude Code / Codex 的端到端求职与职业运营系统，内置 `AGENTS.md`、`CLAUDE.md`、`.claude/skills/career-ops`，支持 150+ 招聘源扫描、5 维度 1–5 分评估、ATS 优化 PDF 与 Go 终端看板。
* **`ai-job-search-dev/ai-job-search`**
  * 原生 Claude Code 本地求职框架，主打多智能体对抗审稿（`application-reviewer` Subagent + Drafter-Reviewer Loop）、LaTeX 简历与 ATS 文本层校验，以及全生命周期 Slash Commands（含 `/gmail-sync`、`/interview`、`/notion-sync`）。
* **`feder-cr/Jobs_Applier_AI_Agent`**（AIHawk / `Auto_Jobs_Applier_AIHawk`）
  * 经典无人值守自动海投机器人，支持 38 个数据源、黑名单过滤与投递回执截图存档（Receipt Screenshot）。
* **`Rayyan9477/AutoApply-AI-Agentic-Browser-Automation-for-Job-Search`**
  * 基于 `browser-use` + CDP + Exa API 的自动求职 Copilot，核心亮点为 SubmitGuard（防误提交守卫）、SubmissionWatcher 与 CAPTCHA 人工接管中断机制。
* **`JaimeYeung/Resume-Tailor-AI`** & **`MrArun005/resume-tailor`**（Tailorwright）
  * 专精简历定制与 ATS 评分，提出 Fact Bank（事实库）防幻觉机制，并生成修改前后 ATS 关键词覆盖率对比报告（Before -> After）。

### 3. 推荐集成的底层开源执行引擎
* **`browser-use`**（`browser-use/browser-use`）：视觉 + DOM 树 AI 浏览器控制框架，支持 CDP 接管本地 Chrome，抗 Workday/Greenhouse 页面变动。
* **`python-jobspy`**（SpeedyApply / `cullenwatson/JobSpy`）：高并发 Python 招聘岗位聚合爬虫库，支持 LinkedIn、Indeed、Glassdoor、ZipRecruiter。
* **`Crawl4AI`**（`unclecode/crawl4ai`）：将一亩三分地、Reddit、Glassdoor、Blind 等复杂网页清洗为干净 Markdown 的开源爬虫引擎。

### 4. 配套开源工具与生态协议
* **`Playwright` / Playwright MCP**：底层浏览器自动化与 MCP 控制协议。
* **Gmail MCP Server**（官方或社区开源实现）：只读 OAuth 接入 Gmail 追踪求职邮件状态。
* **Tavily MCP / Exa MCP**：全网实时搜索与面经/公司情报检索。
* **`WeasyPrint` / `Pandoc` / `LaTeX`**：纯文本母版编译高颜值单页 PDF 简历的排版引擎。
* **`LangGraph` / `CrewAI`**：方案对比阶段提及的 Python 多智能体编排框架。
* *(附：截图中顺带出现的学术顶会 DDL 开源项目：`ccf-deadlines` / CCFDDL，与求职项目无关，仅作备忘记录。)*