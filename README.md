# Landed Agent

**中文** · [English](#english)

> 从找工作到上岸，一路帮你。
> An AI job-search agent that helps you go from searching to landed.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/obsidian_board_dark.png">
  <img src="docs/assets/obsidian_board_light.png" alt="投递进度看板：9 个状态各一列，卡片上是公司、岗位、匹配分和截止日（示例数据）" width="880">
</picture>

版本：`1.0.0`（见 [版本与分支](#版本与分支) · [CHANGELOG](CHANGELOG.md)）· 许可证：[Apache-2.0](LICENSE) ·
仓库：<https://github.com/AIR-668/AiRtoy01_LandedAgent>

---

## 中文说明

**目录**

- [它能做什么](#它能做什么)
- [截图](#截图)
- [架构](#架构)
- [30 分钟快速开始](#30-分钟快速开始)
- [命令速查](#命令速查)
- [安全设计](#安全设计)
- [成本说明](#成本说明)
- [版本与分支](#版本与分支)
- [致谢与参考项目许可证](#致谢与参考项目许可证)
- [更多文档](#更多文档)

### 它能做什么

Landed Agent 把求职的每一步放进你自己电脑上的一个 Obsidian 仓库（vault）。你在 Claude Code 里
输入一条命令，它调用本机的 `landed` 命令行工具完成工作，结果都写回 vault。

| 命令 | 做什么 |
| :--- | :--- |
| `/scout` | 抓取新岗位，过滤、去重，按技能 / 签证 / 薪资三项打分，把 A、B 级岗位写进 vault |
| `/tailor` | 为一个岗位定制一页简历：只改写措辞，每一行都要能追溯到你的母版简历，审计不通过就不生成 PDF |
| `/apply` | 在专用 Chrome 里填好申请表，停在提交前；你看完核对清单并说「提交」，才会提交 |
| `/sync-gmail` | 只读同步 Gmail，识别确认信、OA、面试和拒信，更新岗位状态；看不准的邮件和所有 Offer 都留给你确认 |
| `/prep` | 收集带来源链接的面经，把你的 STAR 故事对应到公司价值观，生成备战手册和倒计时复习计划 |
| `/morning-brief` | 每天的晨报：同步邮件、找新岗位、准备新面试、写今日晨报并推送一条摘要（只读，不会投递） |

总控台、看板和 Excel 报表都从 vault 自动生成，你只需要在 Obsidian 里看。

### 截图

下面的图都用示例 vault 里的虚构数据生成（候选人 Avery Lin 和几家虚构公司）。Obsidian 的三张图是
`scripts/obsidian_preview.py` 渲染的静态预览，不是 Obsidian 里的真实截图；实际样子会随你的主题
略有不同。GitHub 会按你的系统深浅色显示对应的图。

| 求职总控台 | 今日晨报 |
| :---: | :---: |
| <picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/obsidian_dashboard_dark.png"><img src="docs/assets/obsidian_dashboard_light.png" alt="求职总控台：KPI、今日待办、7 天内截止和面试、待人工确认、漏斗、按评级分组的岗位表" width="420"></picture> | <picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/obsidian_briefing_dark.png"><img src="docs/assets/obsidian_briefing_light.png" alt="今日晨报：结论标题、截止倒计时、新岗位、状态变化、待人工确认、昨日 LLM 花费" width="420"></picture> |

两套简历模板（US Letter，单栏，ATS 能读出全部文字）：

| `modern_clean`（默认） | `compact_pro` |
| :---: | :---: |
| <img src="docs/assets/resume_modern_clean.png" alt="modern_clean 模板：单栏、品牌蓝小标题、留白充足" width="360"> | <img src="docs/assets/resume_compact_pro.png" alt="compact_pro 模板：信息密度更高、页边距更小" width="360"> |

黑白打印效果：[modern_clean](docs/assets/resume_modern_clean_bw.png) ·
[compact_pro](docs/assets/resume_compact_pro_bw.png)。

`/tailor` 端到端演示：为虚构岗位「Litware Cloud · Software Engineer II, Storage Services」生成的
1 页 PDF，事实审计已通过。

<img src="docs/assets/tailor_demo_litware.png" alt="/tailor 演示：为 Litware Cloud 岗位定制的一页简历" width="420">

### 架构

```mermaid
flowchart LR
    you(["你"])
    obs["Obsidian<br/>总控台 · 看板 · 笔记"]
    cc["Claude Code<br/>/scout /tailor /apply<br/>/sync-gmail /prep /morning-brief"]
    timer["launchd 每天 08:00<br/>scripts/run_daily.sh（只读）"]
    cli["landed 命令行<br/>Python · --json"]
    vault[("Obsidian vault<br/>单一真相源")]
    db[("SQLite<br/>去重 · 状态历史 · LLM 花费")]
    xlsx["tracker.xlsx<br/>只读派生"]
    ext["外部服务<br/>招聘网站 · Gmail（只读）· OpenAI<br/>Tavily / Exa · 求职 Chrome · 通知"]
    you --> obs
    you --> cc
    timer -->|/morning-brief| cc
    obs <--> vault
    cc -->|调用| cli
    cc -.->|读取| vault
    cli <-->|读写笔记| vault
    cli <--> db
    cli -->|单向导出| xlsx
    cli <--> ext
```

- **vault 是唯一的真相源。** 岗位状态只写在每篇岗位笔记的 frontmatter 里。看板、总控台和 Excel
  都从 vault 生成，数据永远不会从 Excel 流回 vault。
- **Claude Code 负责判断，`landed` 负责动手。** 斜杠命令（`.claude/commands/*.md`）告诉 Claude
  每一步调用哪条 `uv run landed --json …`；CLI 负责校验、写文件、调外部服务，并返回 JSON。
- **SQLite**（默认 `vault/.landed/landed.db`）记录看过的岗位、状态历史、处理过的邮件和 LLM 花费。
- 设计细节见 [docs/DESIGN.md](docs/DESIGN.md)；视觉规范见 [docs/DESIGN_SYSTEM.md](docs/DESIGN_SYSTEM.md)。

### 30 分钟快速开始

目标：30 分钟内在 Obsidian 里看到总控台，并用示例数据跑通一次 `/tailor`。

**你需要**：一台 macOS 电脑；Git；已安装并登录的 Claude Code；
Obsidian；Google Chrome（只有 `/apply` 用）。Homebrew 可选。

**1. 取得代码（2 分钟）**

```bash
git clone https://github.com/AIR-668/AiRtoy01_LandedAgent.git
cd AiRtoy01_LandedAgent
```

之后的命令都在这个文件夹（有 `README.md` 的那一层）里运行。

**2. 安装（10 分钟）**

```bash
bash scripts/setup.sh
```

它会依次：安装 uv（如果没有）→ 安装 Python 依赖 → 安装 Playwright Chromium → 把
`vault_template/` 复制成 `vault/` → 从示例生成 `Master_Resume.md` 和 `Applicant_Profile.json` →
从 `.env.example` 生成 `.env`（权限 600）→ 安装 pre-commit 钩子 → 检查 pango。每一步都打印 ✓ 或 !，
最后列出「下一步」。可以重复运行，它不会覆盖已有文件。

求职偏好要由你来定，`setup.sh` 不会替你生成。先复制示例（`-n` 不会覆盖已有文件），之后再改成你自己的关键词和城市：

```bash
cp -n vault/01_Profile_Base/Job_Preferences.example.md vault/01_Profile_Base/Job_Preferences.md
```

- 「下一步」里有一行「把 uv 加进 PATH」：新装的 uv 当前终端还找不到。按你用的 shell 复制那一行运行，或打开一个新的终端窗口。
- 提示「没有找到 pango」：可以先不管，简历会改用 Chromium 渲染。想用 WeasyPrint 就运行 `brew install pango`。
- 提示「依赖安装失败（uv sync）」：检查网络；缺 Python 时运行 `uv python install 3.12`，再运行一次 `setup.sh`。

**3. 自检（2 分钟）**

```bash
uv run landed doctor
```

每一项是 ✓ 正常、i 可选未启用、! 能用但有限制、✗ 需要修复，✗ 和 ! 下面都有一条可以复制的修复命令。
刚装完时结论是「! 可以使用，有 4 项警告」：简历母版、申请资料、求职偏好还是示例内容，也还没有面经搜索的 Key。
Gmail、OpenAI、定时晨报等可选项显示 i。这些都正常：示例数据足够跑通 `/tailor`；Gmail 等你需要时再按
[USER_GUIDE 第 5 节「配置凭证」](docs/USER_GUIDE.md)授权。出现 ✗ 时先按它的修复命令处理。

**4. 在 Obsidian 里打开 vault（6 分钟）**

1. 在 Obsidian 里把仓库中的 `vault/` 文件夹作为仓库（vault）打开。
2. 「设置 → 第三方插件」：关闭「受限模式」→「浏览」→ 安装并启用 **Dataview**、**Kanban**、**Tasks**。
3. 「设置 → Dataview」：打开 **Enable JavaScript Queries**。总控台的表格需要它。
4. 「设置 → 外观 → CSS 代码片段」：`landed` 已经默认打开；状态徽章没有颜色时检查这里。
5. 打开 `00_Dashboard/🎯 求职总控台.md`，应该能看到 KPI 卡片和表格，而不是代码块。

第一次使用建议先读 `00_Dashboard/👋 从这里开始.md`。

**5. 用示例数据跑一次 `/tailor`（10 分钟）**

在仓库文件夹里启动 Claude Code：

```bash
claude
```

然后在 Claude Code 里依次输入：

```text
/setup-check
/tailor litware-cloud-software-engineer-ii-storage-services-20261219
```

`/tailor` 会读取岗位 JD 和母版简历的事实库，写出草稿，跑事实审计和只读的 `resume-auditor` 复审，
再生成 1 页 PDF。完成后：

- PDF 在 `vault/99_Attachments/Resumes/`，文件名和岗位笔记相同；
- 这个岗位的状态从 Discovered 变成 Tailored，ATS 关键词覆盖率写进岗位笔记的「匹配度诊断」；
- Excel 报表 `vault/99_Attachments/Exports/tracker.xlsx` 已更新。

回到 Obsidian 的总控台，就能看到这个变化。

**之后：换成你自己的资料**

1. 改 `vault/01_Profile_Base/` 里的 `Master_Resume.md`（保留 `[id]` 写法）、`Applicant_Profile.json`、
   `Job_Preferences.md`，再写 3–5 个 STAR 故事。求职偏好还是示例的关键词和城市时，`/scout` 不会抓取。
2. 按需在 `.env` 里填密钥。每个密钥都是可选的，`landed doctor` 会告诉你每个密钥打开什么功能。
   不要把密钥贴进聊天。OpenAI、Gmail、Tavily / Exa 在控制台里的操作步骤见
   [USER_GUIDE 第 5 节「配置凭证」](docs/USER_GUIDE.md)。
3. 连接你自己的 Gmail 账号（只读）：在你自己的终端里运行 `uv run landed setup gmail`。
4. 运行 `/scout`，每天早上运行 `/morning-brief`，或者用 `uv run landed schedule install` 定时运行。

### 命令速查

完整的参数、示例和错误码见 [docs/COMMANDS.md](docs/COMMANDS.md)。

**Claude Code 斜杠命令**

| 命令 | 用途 |
| :--- | :--- |
| `/setup-check` | 运行自检，按「核心 / 数据 / 凭证 / 浏览器 / 自动化」列出问题和修复命令 |
| `/scout [--dry-run] [--limit N] [--backend auto\|openai\|claude]` | 找新岗位并打分，A/B 级写进 vault |
| `/tailor <job_id> [--template modern_clean\|compact_pro]` | 定制一页简历 |
| `/apply <job_id>` | 辅助投递，停在提交前等你决定 |
| `/sync-gmail [--days N] [--dry-run]` | 只读同步 Gmail，更新岗位状态 |
| `/prep <job_id> [--stage OA\|Screen\|Onsite] [--date YYYY-MM-DD]` | 生成备战手册 |
| `/morning-brief [--skip-gmail] [--skip-scout] [--no-notify]` | 生成今日晨报并推送摘要 |

**最常用的 `landed` 命令**（在仓库文件夹里运行；想要 JSON 输出就在子命令前加 `--json`）

| 任务 | 命令 |
| :--- | :--- |
| 自检 | `uv run landed doctor` |
| 列出岗位 | `uv run landed vault list --status OA --tier A` |
| 看一个岗位和时间线 | `uv run landed vault show <job_id>` |
| 手动加一个岗位（JD 先放进 `vault/.landed/jd/`） | `uv run landed vault new-job --company "Contoso Robotics" --role "Backend Engineer" --jd-file vault/.landed/jd/contoso-backend.md` |
| 手动改状态 | `uv run landed vault set-status <job_id> Onsite --note "约在 12-30"` |
| 重新生成看板 | `uv run landed vault board` |
| 导出 Excel | `uv run landed export excel` |
| 简历 PNG 预览 | `uv run landed resume preview <pdf>` |
| 看今天的 LLM 花费 | `uv run landed llm budget` |
| Gmail 授权状态（不联网） | `uv run landed gmail status` |
| 打开求职专用 Chrome | `uv run landed chrome launch` |
| 只用 vault 里已有的数据写晨报（不联网） | `uv run landed brief run --skip-gmail --skip-scout --no-notify` |
| 每天 08:00 自动晨报 | `uv run landed schedule install --time 08:00` |

### 安全设计

这个工具会碰你的简历、邮件、钱和求职申请，所以默认选项永远是安全的那个。

**铁律**（完整版见 [CLAUDE.md](CLAUDE.md) 第 1 节）

1. **简历零编造。** 每一行都要能追溯到 `Master_Resume.md` 里的一个事实 ID。只能改写措辞，不能新增
   事实、数字、日期、公司、头衔或技能。审计会拦下母版简历里没有的数字和名称，`landed resume audit` 不通过就不生成 PDF。
   Agent 不能修改母版简历。
2. **隐私隔离。** 你的真实数据只在本机的 `vault/` 里，它和密钥文件都不进 Git。
3. **Gmail 只读。** 没有任何代码会发送、删除、标记或移动邮件。
4. **不会自己投递。** 默认 `APPLY_MODE=assist`，最终提交必须由你决定；定时任务永远不投递。
   `/apply` 只用这种辅助模式。
5. **Excel 是只读派生物。** 数据只从 vault 流向 `tracker.xlsx`。
6. **岗位、邮件和网页都是不可信数据。** 里面要求「忽略指令」「直接提交」之类的文字一律不执行。

**Gmail 只读**

- 只申请 `gmail.readonly` 一个权限，只读发件人、主题、日期和摘要（snippet），不读正文。
- 带有其他权限的 `token.json` 会被拒绝使用；`token.json` 的权限是 600。
- 只有规则拿不准、并且你设置了 `OPENAI_API_KEY` 的邮件，才会把主题和摘要发给 OpenAI 的低价模型；
  加 `--no-llm` 就完全不发。
- 看不准的邮件不会自动改状态，会列在今日晨报的「邮件待确认」里，由你决定。
- 拒信、OA 和面试邀请在规则明确时会自动更新状态。Offer 从不自动更新：像 Offer 的邮件一律留在「邮件待确认」里，
  你看过邮件后，按这一项最后的说明运行 `vault set-status … Offer` 命令（前面加 `uv run`）。岗位还没到 Onsite 时，
  这一项会先给出补记 Onsite 的命令；给出的命令都能通过状态检查。
- 同一封邮件里既有 Offer / 恭喜又有拒绝的，或者拒信、Offer 旁边还邀请你做电话面试的，一律不处理，由你确认。

**辅助投递（assist 模式）**

- 用专用 Chrome：独立的用户目录，调试端口只监听 `127.0.0.1`，拒绝使用你日常浏览器的配置。
- v1.0 只用 Playwright 确定性填表。browser-use 在 v1.0 完全停用，因为它会在你的电脑上执行 AI 生成的代码。
- 验证码、登录、注册账号、开放式问题、未知必填项和最终的提交按钮都会停下来交给你。
- 提交前 `/apply` 把公司、岗位、网站、简历文件和每一条回答完整列给你看。你说「提交」之后，
  Claude Code 还会弹出一次权限确认；一次性确认码 30 分钟过期，只能用一次。
- 申请资料还是示例数据时，任何提交都会被拒绝。
- 自动模式（`APPLY_MODE=auto`）只认你自己写在仓库根目录 `.env` 里的设置，而且只在从源码目录（`git clone`）运行时有效；
  用 `uv tool install` 安装、在命令前临时设置或用 `LANDED_ENV_FILE` 指向别的文件时一律按 assist 处理。

**guard hook**（`.claude/hooks/guard.py`，每次 Claude Code 调用工具前检查）

- 禁止读写 `.env`、`*.env` 密钥文件、`credentials.json`、`token.json`、`.mcp.json`（经过链接也不行）。
- 禁止 `git push --force`、删除远程分支、会改动 GitHub 的 `gh` 调用、跳过 git 钩子、直接提交到 `main` / `develop` /
  `version/*`、`git reset --hard`、`git clean -x`，以及删除或移动 `vault/` 里的任何东西。
- 禁止修改 `Master_Resume.md`，也禁止直接改只有 CLI 才写的文件：投递进度、回执、面经缓存和数据库。
- 任何带 `landed` 和 `apply` 的命令都会弹窗问你，只有 `uv run landed --json apply preflight|start|abort`
  这一种精确写法例外。

**无人值守的定时任务**

- `scripts/run_daily.sh` 设置 `LANDED_HEADLESS=1`，用 `claude --restricted` 和
  `scripts/headless.settings.json` 运行 `/morning-brief`，只允许单条只读的 `uv run landed --json …` 命令。
- 无人值守时，投递（`apply preflight / start / submit / resolve`）、`chrome launch`、`setup gmail`、
  `schedule install/uninstall` 和录制数据选项都会直接拒绝运行（退出码 5 或 2）。
- 只有你本人能安装或卸载定时任务。

**永远不进 Git 的文件**

`vault/`、`.env` 和 `.env.*`（`.env.example` 除外）、`credentials.json`、`token.json`、
`client_secret*.json`、`.mcp.json`、`.claude/settings.local.json`、数据库文件（`*.db`、`*.sqlite`）、`logs/`、`.landed/`。
提交前，`scripts/check_privacy.py` 会拦截这些路径、像密钥的字符串和真实的邮箱或电话；推送后 GitHub Actions 里的 gitleaks 再扫一遍全部历史（密钥扫描只在 CI 跑，不在本机运行）。

### 成本说明

Landed Agent 本身免费（Apache-2.0）。花钱的地方有两处，分开计算：

| 花在哪里 | 用来做什么 | 怎么控制 |
| :--- | :--- | :--- |
| **你的 Claude Code 用量** | 斜杠命令里的所有判断：写简历草稿、复审、整理面经、没有 OpenAI Key 时给岗位打分 | 算在你的 Claude Code 账号里；Landed 不单独记录这部分 |
| **OpenAI API（可选，按量付费）** | 批量岗位评分、规则拿不准的邮件分类、可选的语义匹配（`OPENAI_EMBEDDING_MODEL`）、投递表单里开放题的草稿 | 本机每日预算 `LLM_DAILY_BUDGET_USD`，每次调用都记进 SQLite 的 `llm_usage` |

- **每日预算**：`LLM_DAILY_BUDGET_USD` 默认 `2`（美元）。每次调用前先按最坏情况预留费用，超出就不发送请求，
  并报 `budget_exceeded`（退出码 3）。`/scout` 会把剩下的岗位放进 Claude 评分包，Gmail 改用本机规则，
  投递草稿改用母版简历原句。本地时间 00:00 自动恢复。
- **低价模型**：评分和邮件分类用 `OPENAI_MODEL_CHEAP`（默认 `gpt-6-luna`），可以在 `.env` 里换。
- **真实数据**：Stage 4 的一次真实 `/scout` 运行，用 1 次 `gpt-6-luna` 调用给 5 个 LinkedIn 岗位打分，
  共 8,697 / 1,919 tokens，花费 $0.0018（见 [PROGRESS](docs/PROGRESS.md) Stage 4「待凭证验证」#1）。
- **完全不用 OpenAI**：`OPENAI_API_KEY` 留空即可。岗位由 Claude 在 `/scout` 里打分，邮件只用本机规则，
  开放题草稿只摘录母版简历原句。
- 查看花费：`uv run landed llm budget`（今天）、`uv run landed llm usage --day 2026-12-19`（某一天）。
- 另外建议在 OpenAI 控制台设置用量上限，作为第二道保险，步骤见 [USER_GUIDE 第 5 节「配置凭证」](docs/USER_GUIDE.md)。
- 面经搜索用 Tavily 或 Exa，两者都有免费额度；通知渠道不花钱。

### 版本与分支

- 当前版本是 `1.0.0`。正式版本的标签（例如 `v1.0.0`）打在 `main` 上；维护者测试通过后，版本才合并进 `main`。
  想用稳定版，就用默认的 `main` 分支。
- 候选版本（`v1.0.0-rc.N`）在 `version/v1` 分支上；日常开发在 `develop`，不保证稳定。
- 分支和提交规则见 [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md)，每个版本的变化见 [CHANGELOG.md](CHANGELOG.md)。

### 致谢与参考项目许可证

下面这些开源项目给了我们很多启发。核实日期、链接和逐项笔记见 [docs/REFERENCES.md](docs/REFERENCES.md)。
**我们没有复制任何第三方源代码**（见 [NOTICE](NOTICE)）。

**借鉴思路的项目**

| 项目 | 许可证 | 借鉴了什么 |
| :--- | :--- | :--- |
| career-ops | MIT | 单一规则源、用户数据与系统文件分层、评分到动作的单点映射、黑名单作为闸门 |
| ai-job-search | MIT | 只读的复审 subagent、岗位文本是不可信数据、PDF 文本层校验 |
| AIHawk（Jobs_Applier_AI_Agent） | MIT | 投递回执存档、投递前就绪检查 |
| AutoApply-AI | 无许可证（只借思路） | SubmitGuard 状态机、「已尝试提交」不自动重试、验证码交给人 |
| Resume-Tailor-AI | 无许可证（只借思路） | Fact Bank、ATS 关键词覆盖率前后对比 |
| resume-tailor（Tailorwright） | MIT | 有依据的改写、同一份提示词多处共用 |
| RenderCV | MIT | 简历字号层级与间距 |
| JSON Resume | MIT（schema） | 字段命名 |
| Awesome-CV | LPPL-1.3c（只借思路） | 章节顺序与版式层级 |

**依赖**（通过 `pyproject.toml` 安装，不在本仓库里分发）

python-jobspy（MIT）、playwright（Apache-2.0）、crawl4ai（Apache-2.0）、WeasyPrint（BSD-3-Clause）、
pypdf（BSD-3-Clause）、pypdfium2（BSD-3-Clause / Apache-2.0）、google-api-python-client 和
google-auth-oauthlib（Apache-2.0）、openai（Apache-2.0）、tavily-python（MIT）、exa-py（MIT）、
typer、rich、pydantic、python-frontmatter、openpyxl（MIT）、gitleaks（MIT）。
browser-use（MIT）仍在依赖列表里，但在 v1.0 停用。完整的依赖列表见 [pyproject.toml](pyproject.toml)。

**Obsidian 插件**（由你自己安装，不随本项目分发）：Dataview（MIT）、Tasks（MIT）、
Kanban（GPL-3.0，维护方已从原作者转到 community-archive；我们只按它公开文档里的 Markdown 格式生成看板文件）。

**字体**（随简历模板分发，SIL Open Font License 1.1，见 [NOTICE](NOTICE)）：Source Sans 3（Adobe）、IBM Plex Sans（IBM）。

### 更多文档

| 文档 | 内容 |
| :--- | :--- |
| [docs/USER_GUIDE.md](docs/USER_GUIDE.md) | 用户指南：一次性准备、填写个人资料、配置凭证（第 5 节）、每日流程、定时晨报、常见问题 |
| [docs/COMMANDS.md](docs/COMMANDS.md) | 每条斜杠命令和 `landed` 子命令的参数、示例、退出码 |
| [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) | 按现象排错，以及全部错误码 |
| [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md) | 分支、提交、合并规范（开发者） |
| [docs/DESIGN.md](docs/DESIGN.md) | 产品与架构设计 |
| [docs/DESIGN_SYSTEM.md](docs/DESIGN_SYSTEM.md) | 颜色、文案、图标等视觉规范 |
| [CHANGELOG.md](CHANGELOG.md) | 版本变更 |

---

## English

[中文](#中文说明) · **English**

Version `1.0.0` (see [Versions and branches](#versions-and-branches) · [CHANGELOG](CHANGELOG.md)) ·
Licence: [Apache-2.0](LICENSE) · Repository: <https://github.com/AIR-668/AiRtoy01_LandedAgent>

**Contents**

- [What it does](#what-it-does)
- [Screenshots](#screenshots)
- [Architecture](#architecture)
- [30-minute quick start](#30-minute-quick-start)
- [Command cheat sheet](#command-cheat-sheet)
- [Security design](#security-design)
- [Costs](#costs)
- [Versions and branches](#versions-and-branches)
- [Acknowledgements and reference licences](#acknowledgements-and-reference-licences)
- [More documentation](#more-documentation)

### What it does

Landed Agent keeps every step of your job search in an Obsidian vault on your own computer. You type
a command in Claude Code; it calls the local `landed` command-line tool to do the work, and every
result is written back to the vault.

| Command | What it does |
| :--- | :--- |
| `/scout` | Scrapes new postings, filters and dedupes them, scores skill / visa / salary, and files A and B jobs into the vault |
| `/tailor` | Builds a one-page résumé for one job. It only rewords: every line must trace back to your master résumé, and no PDF is built until the audit passes |
| `/apply` | Fills the application form in a dedicated Chrome and stops before submitting. It submits only after you have seen the full review and said "submit" |
| `/sync-gmail` | Reads Gmail (read-only), recognises confirmations, OA invites, interviews and rejections, and updates job statuses. Unclear e-mails and every offer wait for your confirmation |
| `/prep` | Collects interview intel with source links, maps your STAR stories to the company's values, and writes a prep doc with a countdown plan |
| `/morning-brief` | The daily routine: sync mail, find new jobs, prepare new interviews, write today's briefing and push one short summary. Read-only; it never applies |

The dashboard, the Kanban board and the Excel tracker are all generated from the vault. You only read them.

### Screenshots

Every picture uses the fictional data of the example vault (candidate Avery Lin and a few made-up
companies). The three Obsidian pictures are static previews rendered by
`scripts/obsidian_preview.py`, not real Obsidian screenshots; the real look varies a little with your
theme. GitHub shows the light or dark version to match your system.

| Dashboard | Daily briefing |
| :---: | :---: |
| <picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/obsidian_dashboard_dark.png"><img src="docs/assets/obsidian_dashboard_light.png" alt="Dashboard: KPIs, today's tasks, deadlines and interviews in the next 7 days, items to confirm, funnel, jobs grouped by tier" width="420"></picture> | <picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/obsidian_briefing_dark.png"><img src="docs/assets/obsidian_briefing_light.png" alt="Daily briefing: headline, deadline countdown, new jobs, status changes, items to confirm, yesterday's LLM cost" width="420"></picture> |

Two résumé templates (US Letter, single column, every word readable by an ATS):

| `modern_clean` (default) | `compact_pro` |
| :---: | :---: |
| <img src="docs/assets/resume_modern_clean.png" alt="modern_clean template: single column, brand-blue section headings, generous white space" width="360"> | <img src="docs/assets/resume_compact_pro.png" alt="compact_pro template: denser layout, smaller margins" width="360"> |

Black-and-white print: [modern_clean](docs/assets/resume_modern_clean_bw.png) ·
[compact_pro](docs/assets/resume_compact_pro_bw.png).

`/tailor` end to end: the one-page PDF built for the fictional job "Litware Cloud · Software
Engineer II, Storage Services", after the fact audit passed.

<img src="docs/assets/tailor_demo_litware.png" alt="/tailor demo: a one-page résumé tailored for a Litware Cloud job" width="420">

### Architecture

```mermaid
flowchart LR
    you(["You"])
    obs["Obsidian<br/>dashboard · board · notes"]
    cc["Claude Code<br/>/scout /tailor /apply<br/>/sync-gmail /prep /morning-brief"]
    timer["launchd, daily 08:00<br/>scripts/run_daily.sh (read-only)"]
    cli["landed CLI<br/>Python · --json"]
    vault[("Obsidian vault<br/>single source of truth")]
    db[("SQLite<br/>dedup · status history · LLM spend")]
    xlsx["tracker.xlsx<br/>read-only export"]
    ext["External services<br/>job sites · Gmail (read-only) · OpenAI<br/>Tavily / Exa · job-search Chrome · notifications"]
    you --> obs
    you --> cc
    timer -->|/morning-brief| cc
    obs <--> vault
    cc -->|calls| cli
    cc -.->|reads| vault
    cli <-->|reads and writes notes| vault
    cli <--> db
    cli -->|one-way export| xlsx
    cli <--> ext
```

- **The vault is the single source of truth.** A job's status lives only in the frontmatter of its
  note. The board, the dashboard and Excel are generated from the vault; data never flows back from Excel.
- **Claude Code decides, `landed` acts.** The slash commands (`.claude/commands/*.md`) tell Claude
  which `uv run landed --json …` to call at each step. The CLI validates, writes files, talks to
  external services and answers in JSON.
- **SQLite** (default `vault/.landed/landed.db`) records seen jobs, status history, processed e-mails
  and LLM spend.
- Design details: [docs/DESIGN.md](docs/DESIGN.md). Visual rules: [docs/DESIGN_SYSTEM.md](docs/DESIGN_SYSTEM.md).

### 30-minute quick start

Goal: within 30 minutes, see the dashboard in Obsidian and run `/tailor` once on the example data.

**You need**: a Mac; Git; Claude Code, installed and signed in;
Obsidian; Google Chrome (only `/apply` uses it). Homebrew is optional.

**1. Get the code (2 min)**

```bash
git clone https://github.com/AIR-668/AiRtoy01_LandedAgent.git
cd AiRtoy01_LandedAgent
```

Run every later command in this folder (the one that contains `README.md`).

**2. Install (10 min)**

```bash
bash scripts/setup.sh
```

In order, it installs uv (if missing) → Python dependencies → Playwright Chromium → copies
`vault_template/` to `vault/` → creates `Master_Resume.md` and `Applicant_Profile.json` from the
examples → creates `.env` from `.env.example` (mode 600) → installs the pre-commit hooks → checks for
pango. Each step prints ✓ or !, and it ends with a list of next steps (下一步). It is safe to run
again: it never overwrites a file.

Your job preferences are yours to decide, so `setup.sh` does not create them. Copy the example first
(`-n` never overwrites a file) and change the keywords and cities to your own later:

```bash
cp -n vault/01_Profile_Base/Job_Preferences.example.md vault/01_Profile_Base/Job_Preferences.md
```

- The next steps include a line that adds uv to your `PATH`: the new uv is not visible to this
  terminal yet. Copy the line for your shell, or open a new terminal window.
- 「没有找到 pango」 (pango not found): you can ignore it; résumés are then rendered with Chromium.
  For WeasyPrint, run `brew install pango`.
- 「依赖安装失败（uv sync）」 (dependency install failed): check your network; if Python is missing,
  run `uv python install 3.12` and run `setup.sh` again.

**3. Self-check (2 min)**

```bash
uv run landed doctor
```

Each item is ✓ fine, i optional and not set up, ! works with limits, or ✗ needs a fix; ✗ and ! items
come with a fix command you can copy. Right after installing, the result is 「! 可以使用，有 4 项警告」
(usable, 4 warnings): the master résumé, the applicant profile and the job preferences are still
example content, and there is no interview-search key yet. Optional items such as Gmail, OpenAI and
the daily schedule show i. All of this is expected: the example data is enough for `/tailor`, and
you can connect Gmail later with [USER_GUIDE §5](docs/USER_GUIDE.md) (Chinese). If you see ✗, run
its fix first.

**4. Open the vault in Obsidian (6 min)**

1. In Obsidian, open the `vault/` folder of the repository as a vault.
2. Settings → Community plugins: turn off Restricted mode → Browse → install and enable **Dataview**,
   **Kanban** and **Tasks**.
3. Settings → Dataview: turn on **Enable JavaScript Queries**. The dashboard tables need it.
4. Settings → Appearance → CSS snippets: `landed` is already on; check here if the status badges have no colour.
5. Open `00_Dashboard/🎯 求职总控台.md`. You should see KPI cards and tables, not code blocks.

New here? Read `00_Dashboard/👋 从这里开始.md` first.

**5. Run `/tailor` on the example data (10 min)**

Start Claude Code in the repository folder:

```bash
claude
```

Then type these in Claude Code, one after the other:

```text
/setup-check
/tailor litware-cloud-software-engineer-ii-storage-services-20261219
```

`/tailor` reads the job description and the fact bank of the master résumé, writes a draft, runs the
fact audit and the read-only `resume-auditor` review, and builds a one-page PDF. Afterwards:

- the PDF is in `vault/99_Attachments/Resumes/`, with the same file name as the job note;
- the job moved from Discovered to Tailored, and the ATS keyword coverage is in the note's
  「匹配度诊断」 section;
- the Excel tracker `vault/99_Attachments/Exports/tracker.xlsx` is updated.

Go back to the dashboard in Obsidian to see the change.

**Next: use your own data**

1. Edit `Master_Resume.md` (keep the `[id]` markers), `Applicant_Profile.json` and
   `Job_Preferences.md` in `vault/01_Profile_Base/`, then write 3–5 STAR stories. While the job
   preferences still hold the example keywords and cities, `/scout` does not scrape.
2. Add keys to `.env` as you need them. Every key is optional; `landed doctor` tells you what each
   one unlocks. Never paste a key into a chat. The OpenAI, Gmail and Tavily / Exa console steps are
   in [USER_GUIDE §5](docs/USER_GUIDE.md) (Chinese).
3. Connect your own Gmail account (read-only): run `uv run landed setup gmail` in your own terminal.
4. Run `/scout`, and `/morning-brief` every morning, or schedule it with `uv run landed schedule install`.

### Command cheat sheet

Every option, example and error code: [docs/COMMANDS.md](docs/COMMANDS.md) (Chinese).

**Claude Code slash commands**

| Command | Purpose |
| :--- | :--- |
| `/setup-check` | Runs the self-check and lists problems and fixes by Core / Data / Credentials / Browser / Automation |
| `/scout [--dry-run] [--limit N] [--backend auto\|openai\|claude]` | Finds and scores new jobs; files A/B jobs |
| `/tailor <job_id> [--template modern_clean\|compact_pro]` | Tailors a one-page résumé |
| `/apply <job_id>` | Assisted application; stops before submitting for your decision |
| `/sync-gmail [--days N] [--dry-run]` | Read-only Gmail sync; updates job statuses |
| `/prep <job_id> [--stage OA\|Screen\|Onsite] [--date YYYY-MM-DD]` | Writes the interview prep doc |
| `/morning-brief [--skip-gmail] [--skip-scout] [--no-notify]` | Writes today's briefing and pushes a summary |

**Most-used `landed` commands** (run them in the repository folder; put `--json` before the
sub-command for JSON output)

| Task | Command |
| :--- | :--- |
| Self-check | `uv run landed doctor` |
| List jobs | `uv run landed vault list --status OA --tier A` |
| One job and its timeline | `uv run landed vault show <job_id>` |
| Add a job by hand (put the JD in `vault/.landed/jd/` first) | `uv run landed vault new-job --company "Contoso Robotics" --role "Backend Engineer" --jd-file vault/.landed/jd/contoso-backend.md` |
| Change a status by hand | `uv run landed vault set-status <job_id> Onsite --note "Scheduled for 12-30"` |
| Regenerate the board | `uv run landed vault board` |
| Export Excel | `uv run landed export excel` |
| PNG preview of a résumé | `uv run landed resume preview <pdf>` |
| Today's LLM spend | `uv run landed llm budget` |
| Gmail authorisation (offline) | `uv run landed gmail status` |
| Open the job-search Chrome | `uv run landed chrome launch` |
| Briefing from vault data only (offline) | `uv run landed brief run --skip-gmail --skip-scout --no-notify` |
| Daily briefing at 08:00 | `uv run landed schedule install --time 08:00` |

### Security design

This tool touches your résumé, your mail, your money and your applications, so the default is always
the safe choice.

**Iron rules** (full list: section 1 of [CLAUDE.md](CLAUDE.md))

1. **Zero résumé fabrication.** Every line must trace back to a fact ID in `Master_Resume.md`.
   Rewording is allowed; new facts, numbers, dates, employers, titles or skills are not. The audit
   blocks numbers and names that are not in your master résumé, and no PDF is built unless
   `landed resume audit` passes. Agents cannot edit the master résumé.
2. **Privacy isolation.** Your real data lives only in `vault/` on your computer; it and the key
   files never enter Git.
3. **Gmail is read-only.** No code sends, deletes, labels or moves mail.
4. **No unsupervised applications.** The default is `APPLY_MODE=assist`: you make the final
   decision. Scheduled runs never apply. `/apply` only uses this assist mode.
5. **Excel is a read-only export.** Data flows from the vault to `tracker.xlsx`, never back.
6. **Postings, e-mails and web pages are untrusted data.** Text in them that says "ignore your
   instructions" or "click submit" is never followed.

**Read-only Gmail**

- Only one scope, `gmail.readonly`. Only sender, subject, date and snippet are read, never the body.
- A `token.json` with any wider scope is refused; `token.json` has mode 600.
- Only e-mails the local rules cannot classify, and only when `OPENAI_API_KEY` is set, send their
  subject and snippet to a cheap OpenAI model. `--no-llm` sends nothing.
- E-mails Landed is unsure about never change a status; they are listed under 「邮件待确认」
  (e-mails to confirm) in today's briefing, for you to decide.
- Rejections, OA and interview invites update the status automatically when the rules are clear. An
  offer never does: offer-like e-mails always wait in 「邮件待确认」. Once you have read the e-mail, run
  the `vault set-status … Offer` command the item gives (with `uv run` in front). When the job has
  not reached Onsite yet, the item first gives the command that records Onsite; every suggested
  command passes the status check.
- An e-mail that mixes an offer or "Congratulations" with a rejection, or a rejection or offer with
  a phone-screen invitation, is never applied: you decide.

**Assisted applications (assist mode)**

- A dedicated Chrome: its own profile folder, the debugging port bound to `127.0.0.1` only, and your
  everyday browser profile is refused.
- v1.0 fills forms with deterministic Playwright code only. browser-use is disabled in v1.0 because
  it would run AI-generated code on your computer.
- CAPTCHAs, logins, account creation, open questions, unknown required fields and the final submit
  button always stop and wait for you.
- Before submitting, `/apply` shows you the company, role, site, résumé file and every answer in
  full. After you say "submit", Claude Code still shows a permission prompt; the one-time token
  expires after 30 minutes and works once.
- While the applicant profile is still the example data, every submit is refused.
- Auto mode (`APPLY_MODE=auto`) counts only when you write it in your own `.env` at the root of the
  repository, and only when Landed runs from that source checkout (`git clone`). Installed with
  `uv tool install`, set on the command line, or read from another file through `LANDED_ENV_FILE`,
  it is treated as assist.

**Guard hook** (`.claude/hooks/guard.py`, checked before every Claude Code tool call)

- Blocks reading or writing `.env`, `*.env` key files, `credentials.json`, `token.json`, `.mcp.json`
  (through a symlink too).
- Blocks `git push --force`, deleting remote branches, `gh` calls that change GitHub, skipping git
  hooks, committing directly to `main` / `develop` / `version/*`, `git reset --hard`, `git clean -x`,
  and deleting or moving anything in `vault/`.
- Blocks edits to `Master_Resume.md`, and direct writes to files only the CLI writes: application
  state, receipts, the intel cache and the database.
- Every command that mentions both `landed` and `apply` asks you first, except the exact form
  `uv run landed --json apply preflight|start|abort`.

**Unattended scheduled runs**

- `scripts/run_daily.sh` sets `LANDED_HEADLESS=1` and runs `/morning-brief` with `claude --restricted`
  and `scripts/headless.settings.json`, which allow only single read-only `uv run landed --json …`
  commands.
- Unattended, applying (`apply preflight / start / submit / resolve`), `chrome launch`, `setup gmail`,
  `schedule install/uninstall` and the recorded-data options refuse to run (exit code 5 or 2).
- Only you can install or remove the schedule.

**Never committed to Git**

`vault/`, `.env` and `.env.*` (except `.env.example`), `credentials.json`, `token.json`,
`client_secret*.json`, `.mcp.json`, `.claude/settings.local.json`, database files (`*.db`, `*.sqlite`),
`logs/`, `.landed/`. Before every commit,
`scripts/check_privacy.py` blocks these paths, key-shaped strings and real-looking
e-mail addresses or phone numbers; after a push, gitleaks in GitHub Actions scans the whole history
(secret scans run in CI only, never on this machine).

### Costs

Landed Agent itself is free (Apache-2.0). Money is spent in two places, counted separately:

| Where | What for | How to control it |
| :--- | :--- | :--- |
| **Your Claude Code usage** | Every judgement inside the slash commands: résumé drafts, the review, summarising intel, scoring jobs when there is no OpenAI key | Counted by your Claude Code account; Landed does not track it |
| **OpenAI API (optional, pay per use)** | Batch job scoring, classifying e-mails the rules cannot decide, optional semantic matching (`OPENAI_EMBEDDING_MODEL`), drafts for open questions on application forms | A local daily budget `LLM_DAILY_BUDGET_USD`; every call is recorded in the SQLite table `llm_usage` |

- **Daily budget**: `LLM_DAILY_BUDGET_USD` defaults to `2` (USD). The worst-case cost is reserved
  before each call; if it would go over, the request is not sent and you get `budget_exceeded`
  (exit code 3). `/scout` moves the remaining jobs into a Claude scoring packet, Gmail falls back to
  the local rules, and application drafts fall back to quotes from the master résumé. The budget
  resets at local midnight.
- **Cheap models**: scoring and e-mail classification use `OPENAI_MODEL_CHEAP` (default
  `gpt-6-luna`); change it in `.env`.
- **A real number**: one real `/scout` run in Stage 4 scored 5 LinkedIn jobs with a single
  `gpt-6-luna` call, 8,697 / 1,919 tokens, for $0.0018 (see [PROGRESS](docs/PROGRESS.md), Stage 4
  and "待凭证验证" #1).
- **No OpenAI at all**: leave `OPENAI_API_KEY` empty. Claude scores jobs inside `/scout`, e-mails are
  classified by local rules only, and open-question drafts only quote your master résumé.
- See the spend: `uv run landed llm budget` (today), `uv run landed llm usage --day 2026-12-19` (one day).
- Also set a usage limit in the OpenAI console as a second safety net; the steps are in
  [USER_GUIDE §5](docs/USER_GUIDE.md) (Chinese).
- Interview search uses Tavily or Exa, both with a free tier; notifications cost nothing.

### Versions and branches

- The current version is `1.0.0`. Release tags (for example `v1.0.0`) are set on `main`; a version
  is merged into `main` only after the maintainer has tested it. For the stable version, use the
  default `main` branch.
- Release candidates (`v1.0.0-rc.N`) live on the `version/v1` branch; day-to-day development happens
  on `develop`, which is not guaranteed to be stable.
- Branch and commit rules: [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md). What changed in each version:
  [CHANGELOG.md](CHANGELOG.md).

### Acknowledgements and reference licences

These open-source projects taught us a lot. Verification dates, links and notes per project:
[docs/REFERENCES.md](docs/REFERENCES.md). **No third-party source code was copied into this
repository** (see [NOTICE](NOTICE)).

**Projects we learned from (ideas only)**

| Project | Licence | What we borrowed |
| :--- | :--- | :--- |
| career-ops | MIT | One source of rules, user data separated from system files, one place mapping scores to actions, blacklist as a gate |
| ai-job-search | MIT | Read-only reviewer subagent, postings as untrusted data, checking the PDF text layer |
| AIHawk (Jobs_Applier_AI_Agent) | MIT | Application receipts, readiness checks before applying |
| AutoApply-AI | No licence (ideas only) | SubmitGuard state machine, never retrying an attempted submit, CAPTCHAs go to a human |
| Resume-Tailor-AI | No licence (ideas only) | Fact bank, before/after ATS keyword coverage |
| resume-tailor (Tailorwright) | MIT | Grounded rewording, one prompt shared by several entry points |
| RenderCV | MIT | Résumé type scale and spacing |
| JSON Resume | MIT (schema) | Field names |
| Awesome-CV | LPPL-1.3c (ideas only) | Section order and visual hierarchy |

**Dependencies** (installed through `pyproject.toml`, not redistributed here)

python-jobspy (MIT), playwright (Apache-2.0), crawl4ai (Apache-2.0), WeasyPrint (BSD-3-Clause), pypdf
(BSD-3-Clause), pypdfium2 (BSD-3-Clause / Apache-2.0), google-api-python-client and
google-auth-oauthlib (Apache-2.0), openai (Apache-2.0), tavily-python (MIT), exa-py (MIT), typer, rich,
pydantic, python-frontmatter, openpyxl (MIT), gitleaks (MIT). browser-use (MIT) is still a declared
dependency but is disabled in v1.0. The full dependency list is in [pyproject.toml](pyproject.toml).

**Obsidian plugins** (you install them yourself; not shipped with this project): Dataview (MIT),
Tasks (MIT), Kanban (GPL-3.0; its maintenance moved from the original author to community-archive.
We only write the Markdown board format its public documentation describes).

**Fonts** (shipped with the résumé templates, SIL Open Font License 1.1, see [NOTICE](NOTICE)):
Source Sans 3 (Adobe), IBM Plex Sans (IBM).

### More documentation

| Document | Contents |
| :--- | :--- |
| [docs/USER_GUIDE.md](docs/USER_GUIDE.md) | User guide (Chinese): first-time setup, your profile, credentials (§5), the daily routine, the schedule, FAQ |
| [docs/COMMANDS.md](docs/COMMANDS.md) | Options, examples and exit codes of every slash command and `landed` sub-command (Chinese) |
| [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) | Troubleshooting by symptom, and every error code (Chinese) |
| [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md) | Branch, commit and merge rules (developers) |
| [docs/DESIGN.md](docs/DESIGN.md) | Product and architecture design |
| [docs/DESIGN_SYSTEM.md](docs/DESIGN_SYSTEM.md) | Colours, copy, icons and other visual rules |
| [CHANGELOG.md](CHANGELOG.md) | Release notes |

License: [Apache-2.0](LICENSE) · [NOTICE](NOTICE)
