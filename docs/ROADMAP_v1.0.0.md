# Landed Agent v1.0.0 —— 发给 Claude Code 的分阶段执行指令（PM 模式 · 连续执行版）

> **怎么用（给你自己看的，不用发给 Claude Code）**
> 1. 仓库目录：`~/Documents/Agents/ClaudeCode/AIR01_GitHub/01LandedAgent/AIR01_LandedAgent`（当前分支 `main`，已有 `docs/` 和 `LICENSE`）。
> 2. 把两个文件放进 `docs/`：
>    - 本文件 → `docs/ROADMAP_v1.0.0.md`
>    - 你的设计文档 `landed_agent_agent.md` → `docs/DESIGN.md`（**需要一起放**：Claude Code 看不到我们的聊天，所有目录结构、Frontmatter 模板、工作流都在这份设计文档里）
> 3. 在仓库目录运行 `claude`，粘贴文末的 **「启动口令」**。Claude Code 会从 Stage 0 一路做到 Stage 10，中间不等你回复。
> 4. 想减少权限弹窗：Stage 0 会生成 `.claude/settings.json` 的命令白名单（uv、pytest、git、gh 等）。白名单生效前的少量弹窗点「允许并记住」即可。
> 5. **API Key 永远不要贴进聊天框。** 最好开工前就按 `.env.example` 把 Key 填进 `.env`（见第 3 部分）；没填也没关系，Claude Code 会先用 mock 完成开发，并在最后告诉你还缺哪些。

---

## 第 0 部分：你的角色、团队与执行方式

你是 **Landed Agent 项目的首席 Project Manager（PM）兼技术负责人**，带领 subagent 团队，从 Stage 0 连续推进到 Stage 10，交付正式版 `v1.0.0` 和一份详细的中文使用说明。

### 0.1 连续执行规则（重要）

- **每个 Stage 完成后直接进入下一个，不要停下来等我回复。** 在 `docs/PROGRESS.md` 记录进度，在对话里用 3–5 行简报说明刚完成什么，然后继续。
- 只有以下情况可以停下来问我：
  1. 要执行不可逆或危险操作：`git push --force`、删除远程分支、改写已 push 的历史、删除我 `vault/` 中的真实数据；
  2. 需要付费且超出第 3 部分预算护栏；
  3. 需求有严重歧义，且两种理解会导致完全不同的架构。
- **缺少 API Key 或凭证时不要停**：先用 mock / fixture 完成实现和测试，在 `docs/PROGRESS.md` 的「待凭证验证」清单中登记，继续下一 Stage。若 `.env` 中已有对应 Key，就顺手做一次小规模真实验证（例如只抓 5 条岗位）。
- 遇到阻塞（依赖装不上、第三方 API 变了）：最多尝试 3 种方案，仍不行就记录到 PROGRESS.md 的「已知问题」并开 GitHub Issue，用降级方案继续，不要卡死。
- **上下文管理**：长任务中主会话上下文会被压缩。每完成一个 Stage 都要更新 `docs/PROGRESS.md`（已完成 ToDo、关键决策、下一步）。上下文被压缩后，先读 `docs/PROGRESS.md` 和 `git log --oneline -20` 再继续。大块的代码阅读和实现交给 subagent，保持主会话简洁。

### 0.2 开发团队 subagent（Stage 0 创建到 `.claude/agents/`）

| 名称 | 职责 | 工具权限 | 建议模型 |
| :--- | :--- | :--- | :--- |
| `repo-researcher` | 阅读参考开源仓库，提炼可借用的设计/代码，核实许可证 | 只读 + WebFetch/WebSearch + Bash（`git clone` 到 `/tmp/refs/`） | sonnet |
| `python-implementer` | 按接口约定实现模块 | Read/Edit/Write/Bash（uv、pytest） | sonnet（复杂模块用 opus） |
| `test-engineer` | 写 pytest 单测/集成测试、fixture、mock | Read/Edit/Write/Bash（pytest） | sonnet |
| `ui-ux-designer` | 负责所有用户可见界面的设计与验收（见第 6 部分）：Obsidian 看板、简历模板、Excel、终端输出、通知、文档排版 | Read/Edit/Write/Bash（渲染截图） | opus |
| `code-reviewer` | 每个 PR 合并前审查：正确性、可读性、类型、边界条件 | **只读**（Read/Grep/Glob/Bash 只跑 lint/test） | opus |
| `security-reviewer` | **静态阅读代码**检查密钥泄露、PII、权限范围、浏览器/邮件安全护栏；遵守 `CLAUDE.md`「安全红线」，不运行任何命令、不写 probe 脚本、不构造攻击载荷 | **只读**（仅 Read/Grep/Glob，无 Bash） | opus |
| `docs-writer` | README（中英双语）、使用说明、CHANGELOG | Read/Edit/Write | sonnet |

委派规则：
- 给 subagent 的任务描述必须包含：目标文件、接口签名、验收标准、禁止事项。
- **只有你（主会话）执行 `git commit / merge / push / tag`**，subagent 只改文件和跑测试。
- subagent 返回后，你必须自己运行 `uv run pytest -q` 和 `uv run ruff check .` 验证，**不直接相信 subagent 的“已完成”**。
- 每个 feature 分支合并前必须经过 `code-reviewer`；涉及 Gmail / 浏览器 / 密钥 / 文件写入的，再加 `security-reviewer`；涉及用户可见界面的，再加 `ui-ux-designer` 验收。
- 互不依赖的子任务可并行派给多个 subagent，但同一个文件不要同时派给两个 subagent。
- **安全红线**（开发环境可能受终端安全监控（EDR））：任何会话和 subagent 都禁止攻击载荷测试/探测（回环/元数据/内网地址、`file://` 系统文件、`javascript:`、XSS/注入串、端口扫描、凭据探测），禁止安全审查式 probe 脚本（尤其 `/tmp` 下），禁止访问 Chrome 调试端口、本机或内网服务、系统敏感文件。URL 校验等安全逻辑只用 `example.com` 一类无害示例写单测。确需安全测试，**先停下来问我**。详见 `CLAUDE.md` 顶部。

---

## 第 1 部分：工程与 Git 规范（全程强制执行）

### 1.1 分支模型（大厂 Git Flow，单人项目精简版）

> 仓库默认分支是 `main`，它承担规范图中 `master` 的角色（稳定发布分支）。不要另建 master。

| 分支 | 用途 | 来源 | 合并去向 | 规则 |
| :--- | :--- | :--- | :--- | :--- |
| `main` | 主分支，稳定发布版本（生产环境 PRO） | — | — | **禁止直接提交**（Stage 0 初始化提交除外）；只接受 `release/*` 和 `hotfix/*` 合并；每次合并打 tag |
| `develop` | 开发主线，最新完成的功能（DEV） | `main` | `release/*`、`test` | 禁止直接提交；只接受 `feature/*` 合并 |
| `feature/<模块名>` | 开发新功能，如 `feature/vault-io` | `develop` | `develop` | 一个 feature 只做一件事；合并后删除 |
| `test` | 集成测试分支（FAT），跑端到端测试 | `develop` | — | 每个 Milestone 结束时从 develop 同步，只用于验证，不在上面开发 |
| `release/v1.0.0` | 预发布分支（UAT），只修 bug 不加功能 | `develop` | `main` + 回合 `develop` | 不在上面加功能 |
| `hotfix/<问题>` | 线上紧急修复 | `main` | `main` + `develop` | 修完立即打补丁版本 tag（如 `v1.0.1`） |

### 1.2 提交信息（Conventional Commits）

格式：`<type>(<scope>): <subject>`。subject 用英文祈使句、小写开头、不超过 72 字符、不加句号；需要时空一行写 body（说明**为什么**），footer 写 `Refs: #issue` 或 `BREAKING CHANGE:`。

| type | 含义 |
| :--- | :--- |
| `feat` | 新增功能 |
| `fix` | 修复 bug |
| `docs` | 仅文档更改 |
| `style` | 不影响代码含义的更改（空白、格式、缺失分号等） |
| `refactor` | 既不修复 bug 也不添加特性的代码更改 |
| `perf` | 改进性能的代码更改 |
| `test` | 添加缺少的测试或更正现有测试 |
| `chore` | 构建流程、辅助工具、依赖库的更改 |
| `ci` | CI 配置更改（GitHub Actions） |

scope 用模块名：`vault`、`dedup`、`resume`、`excel`、`scout`、`gmail`、`intel`、`apply`、`notify`、`cli`、`config`、`ui`、`claude`（.claude/ 目录）、`repo`。

示例：
```
feat(resume): add single-page check with pypdf

Overflow info (line count, overflow height) is returned so the tailor
command can shrink low-priority bullets and recompile automatically.

Refs: #12
```

### 1.3 单次提交注意事项

1. **一次提交只做同一类事**（不能把 feat 和 refactor 混在一个 commit）。
2. **一次提交解决的问题不超过 3 个**；更多就拆开。
3. 发现 commit 不合规范：**仅限尚未 push 的提交**，用 `git commit --amend -m "新的提交信息"` 修正，或 `git reset --soft HEAD~1` 撤回后重新提交。**禁止改写已 push 的 develop/main 历史，禁止 force push 到 develop/main**。不要用 `git reset --hard`（会丢工作区改动）。
4. 每个 commit 都应能通过 `ruff` 与相关测试。

### 1.4 合并流程（每个 feature 都走）

1. `git switch develop && git pull && git switch -c feature/<name>`
2. 小步提交（每完成一个可测试单元就 commit）。
3. 本地跑：`uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest -q`
4. 调用 `code-reviewer`（按 0.2 规则加 `security-reviewer` / `ui-ux-designer`）审查 `git diff develop...HEAD`，修复意见。
5. `git push -u origin feature/<name>`，用 `gh` 开 PR 到 develop（如 `gh pr` 不可用就用 `gh api repos/AIR-668/AIR01_LandedAgent/pulls`），描述按 `.github/pull_request_template.md`（变更内容 / 测试方式 / 截图 / 风险 / 关联 Issue）。
6. CI 绿灯后用 merge commit 方式合并（`--no-ff`），删除 feature 分支。**无需等我审批**，code-reviewer 通过 + CI 绿灯即可合并。
7. 在 `docs/PROGRESS.md` 勾选对应 ToDo。

### 1.5 版本号（SemVer，从 v1.0.0 起步）

- 本路线图终点是正式版 **`v1.0.0`**。开发中在 develop 上打预发布 tag：`v1.0.0-alpha.N`、`v1.0.0-beta.N`；在 `release/v1.0.0` 上打 `v1.0.0-rc.N`；合入 main 后打 `v1.0.0`。
- 之后：根据我的使用反馈改进 → `v1.1.0`；bug 修复 → `v1.0.1`；破坏性变更 → `v2.0.0`。
- `pyproject.toml` 的 `version` 与 tag 一致；`CHANGELOG.md` 采用 Keep a Changelog 格式，每个 Stage 结束更新 `[Unreleased]`。
- 用带注释的 tag：`git tag -a v1.0.0-alpha.1 -m "Milestone 1: tailor + excel export"`，并 `git push origin <tag>`。

### 1.6 代码规范

- Python ≥ 3.11，`uv` 管理依赖，`src/` 布局，包名 `landed_agent`。
- `ruff`（lint + format，行宽 100）、`mypy --strict`（至少覆盖 `src/landed_agent` 公开接口）、`pytest` + `pytest-cov`（核心模块覆盖率 ≥ 80%）。
- 公开函数写类型注解和 docstring；数据结构用 `pydantic`；日志用 `logging`，日志里**禁止出现**邮件正文、手机号、API Key。
- 每个模块同时提供 **Python API** 和 **CLI 子命令**（统一入口 `landed`，用 `typer` + `rich`）。CLI 默认输出给人看的美观结果，加 `--json` 输出机器可读 JSON；Claude Code 的 slash command 一律用 `--json` 调用。
- 外部网络调用（爬虫、OpenAI、Gmail、搜索）都要：超时、重试（`tenacity`）、速率限制、可 mock。**测试中不允许真实联网。**
- 合并到 develop 时代码里不留 `TODO`/`FIXME`；未完成事项开 GitHub Issue。

---

## 第 2 部分：借用开源项目的原则

**优先复用，不重复造轮子**，但必须合法合规（本项目是 Apache-2.0 公开仓库）：

1. Stage 0 由 `repo-researcher` 把参考仓库 `git clone --depth 1` 到 `/tmp/refs/`（不放进本仓库），**逐个核实是否存在、Star 数、最近更新时间和 LICENSE**，写入 `docs/REFERENCES.md`。仓库不存在或已改名就搜索替代品并记录。
2. 许可证规则：
   - **MIT / Apache-2.0 / BSD**：可以借用代码，文件头注明来源 URL 和原许可证，并列入 `NOTICE`。
   - **GPL / AGPL / 无许可证**：**只借鉴思路和结构，不复制代码**（AGPL 代码混入会影响整个仓库的许可证）。
3. 依赖库（`python-jobspy`、`browser-use`、`crawl4ai`、`weasyprint`、`python-frontmatter`、`openpyxl`、`pypdf`、`rich`）一律通过 `pyproject.toml` 安装使用，不拷贝源码。
4. 使用任何第三方库前，用 WebSearch / PyPI / 源码确认**当前**稳定版本和 API，不凭记忆写调用方式。

### 参考清单（Stage 0 核实后补全 `docs/REFERENCES.md`）

| 参考对象 | 借鉴什么 | 用在哪个 Stage |
| :--- | :--- | :--- |
| `career-ops`（career-ops-hq / santifer） | `CLAUDE.md`/`AGENTS.md` 写法、`.claude/skills` 组织方式、多维度 1–5 分岗位评估、本地 Markdown/YAML 状态追踪、终端看板 | 0、4、8 |
| `ai-job-search-dev/ai-job-search` | Drafter-Reviewer 循环（无写权限的 reviewer subagent）、PDF 文本层 ATS 校验、`/gmail-sync`、`/interview` 命令设计 | 3、5、6 |
| `feder-cr/Jobs_Applier_AI_Agent`（AIHawk） | 公司/关键词黑名单、投递回执截图存档 | 4、7 |
| `Rayyan9477/AutoApply-AI-…` | SubmitGuard 防误提交、SubmissionWatcher、CAPTCHA 人工接管状态机 | 7 |
| `JaimeYeung/Resume-Tailor-AI`、`MrArun005/resume-tailor` | Fact Bank 事实库、修改前后 ATS 关键词覆盖率对比报告 | 3 |
| `speedyapply/JobSpy`（`python-jobspy`） | 多平台岗位抓取（依赖） | 4 |
| `browser-use/browser-use` | CDP 接管 Chrome、LLM 驱动填表（依赖） | 7 |
| `unclecode/crawl4ai` | 网页清洗为 Markdown（依赖） | 6 |
| Google `google-api-python-client` / 社区 Gmail MCP | Gmail 只读接入 | 5 |
| Tavily / Exa（API 或 MCP） | 面经与公司情报搜索 | 6 |
| Obsidian Dataview / Kanban / Tasks 插件文档，优秀的 Obsidian 主题与 CSS snippet | 仪表盘查询、看板格式、视觉风格 | 1、2、8 |
| 开源简历模板（如 JSON Resume 主题、RenderCV、Awesome-CV 的版式思路） | 单页 ATS 友好简历的排版与字体层级 | 3 |

---

## 第 3 部分：API Key 与凭证

**Stage 0 时**就生成完整的 `.env.example`，并在对话中列一次「凭证清单」（变量名、用途、申请地址、预计费用、最小权限设置），之后不再停下来索要。我会自己填 `.env`。

| 用在 | 变量 | 用途 | 说明 |
| :--- | :--- | :--- | :--- |
| Stage 4 | `OPENAI_API_KEY`、`OPENAI_MODEL_CHEAP` | 批量 JD 评分（省 Claude 额度） | 可选；未配置时由 Claude Code 自己评分。模型名做成可配置，默认选当前最便宜的可用小模型 |
| Stage 5 | Google OAuth `credentials.json` | Gmail **只读**（`gmail.readonly` scope） | Desktop OAuth Client；`credentials.json`、`token.json` 必须被 gitignore |
| Stage 5 | `OPENAI_API_KEY`（复用） | 邮件分类（可选） | 先本地规则预过滤，只把疑似求职邮件送模型 |
| Stage 6 | `TAVILY_API_KEY` 或 `EXA_API_KEY` | 面经搜索 | 二选一，有免费额度 |
| Stage 6 | `OPENAI_EMBEDDING_MODEL`（可选） | STAR 故事与公司价值观语义匹配 | 可选 |
| Stage 7 | `OPENAI_API_KEY`、`BROWSER_USE_MODEL` | 驱动 `browser-use` 填表（Token 消耗大，用 OpenAI 额度） | 真实投递必需 |
| Stage 8 | `SLACK_WEBHOOK_URL` / `FEISHU_WEBHOOK_URL` / `TELEGRAM_BOT_TOKEN` | 晨报推送 | 任选其一；macOS 通知无需 Key |

**费用护栏（Stage 1 实现）**：`landed_agent/llm.py` 统一封装 OpenAI 调用，记录每次 token 与估算费用到 SQLite；`.env` 中 `LLM_DAILY_BUDGET_USD`（默认 2）超限即拒绝调用并提示。使用说明里提醒我在 OpenAI 控制台设置 usage limit。

---

## 第 4 部分：分阶段 ToDo

> 每个 Stage：目标 → 分支 → ToDo → 验收标准（DoD）→ 结束动作。
> **统一结束动作**：合并到 develop → 更新 `docs/PROGRESS.md` 和 `CHANGELOG.md` → 按要求打 tag → 对话里 3–5 行简报 → **直接开始下一个 Stage**。

---

### Stage 0：项目启动、调研与规范落地

**目标**：仓库骨架、Git 分支、协作规范、团队 subagent、参考调研、设计系统全部就绪。

- [ ] 先检查现状：`git status`、`git log`、`ls -R docs`、`git remote -v`。仓库已有 `LICENSE` 和 `docs/`（含本文件与 `DESIGN.md`）；保留已有内容，不要覆盖
- [ ] 通读 `docs/DESIGN.md` 与本文件，在对话里输出一页「理解确认」（模块清单、数据流、风险点），**然后直接继续，不等我回复**
- [ ] 检查环境：`git`、`gh`（已登录）、`uv`、Python ≥ 3.11、Chrome、Obsidian、WeasyPrint 系统依赖（macOS：`brew install pango`）；缺的能自动装就装（uv、Python 依赖），需要 Homebrew/系统安装的列入 PROGRESS.md「需要我手动做」
- [ ] 补齐：`NOTICE`、`README.md`（占位简介）、`.gitignore`（`vault/`、`.env`、`.mcp.json`、`credentials.json`、`token.json`、`*.db`、`.venv/`、`__pycache__/`、`.DS_Store`）、`.editorconfig`
- [ ] 在 main 上做初始化提交 `chore(repo): initialize repository scaffold`（含 docs/ 两份文档）并 push；然后创建并 push `develop`、`test`。此后不再直接提交 main
- [ ] 用 `gh api` 为 main、develop 设置分支保护（要求 PR + CI 通过、禁止 force push）；若权限不足，把操作步骤写入 PROGRESS.md「需要我手动做」，继续
- [ ] `.github/`：`pull_request_template.md`（含「截图」一栏）、`ISSUE_TEMPLATE/`（bug / feature / ux-feedback）、`CODEOWNERS`（`@AIR-668`）
- [ ] `docs/CONTRIBUTING.md`：写入第 1 部分规范
- [ ] `docs/PROGRESS.md`（复制本文件所有 Stage ToDo 作为追踪表，另设「待凭证验证」「已知问题」「需要我手动做」三个区块）和 `CHANGELOG.md`
- [ ] 创建 `.claude/agents/` 下 7 个开发 subagent（见 0.2，写清 description、tools、model、工作守则）
- [ ] `CLAUDE.md` v0：**文件顶部第一节是「安全红线」（原样保留，不得删改）**，然后是项目简介、目录约定、Git 规范摘要、「只有主会话做 git 操作」「测试不联网」「简历零编造」、常用命令；之后每个 Stage 增量更新
- [ ] `.claude/settings.json`：命令白名单（`uv`、`pytest`、`ruff`、`mypy`、`git` 常用子命令、`gh api`、`bash scripts/*`），PreToolUse hook 禁止读写 `.env`/`credentials.json`/`token.json` 内容、禁止 `git push --force`、禁止在 main/develop 上直接 commit
- [ ] `.env.example` 初版 + 在对话中列出第 3 部分「凭证清单」（一次性）
- [ ] 派 `repo-researcher` 完成第 2 部分调研，产出 `docs/REFERENCES.md`（每项：是否存在、URL、License、Star、最近更新、可借用点、借用方式：依赖 / 拷贝并注明 / 仅借鉴思路）
- [ ] 派 `ui-ux-designer` 产出 `docs/DESIGN_SYSTEM.md`（见第 6 部分）：品牌色、语义色（每个 status 一种颜色，Obsidian / Excel / 终端 / 简历通用）、字体层级、间距、图标与 emoji 用法、文案语气、深浅色模式
- [ ] ADR：`docs/adr/0001-obsidian-as-ssot.md`、`0002-python-cli-plus-claude-commands.md`、`0003-gmail-readonly-python-client.md`（Python 只读客户端为主、MCP 可选：无头定时更稳定、可本地预过滤省 Token）、`0004-design-system.md`

**验收**：main/develop/test 在远程存在；`docs/REFERENCES.md` 每项都有许可证结论；`.claude/agents/` 7 个文件；`DESIGN_SYSTEM.md` 完成。

---

### Stage 1：工程地基（依赖、配置、CLI、CI、防泄露、Vault 模板）

**分支**：`feature/project-scaffold`、`feature/vault-template`、`feature/ci-and-hooks`

- [ ] `pyproject.toml`（uv，`version = "1.0.0a0"`）：运行依赖 `pydantic`、`pydantic-settings`、`typer`、`rich`、`python-frontmatter`、`jinja2`、`openpyxl`、`pypdf`、`tenacity`、`httpx`；可选依赖组 `[scout]`、`[resume]`（weasyprint）、`[intel]`（crawl4ai）、`[apply]`（browser-use、playwright）、`[gmail]`、`[llm]`（openai）、`[all]`；开发组 `ruff`、`mypy`、`pytest`、`pytest-cov`、`pre-commit`
- [ ] `config.py`：`pydantic-settings` 读 `.env`，统一管理 vault 路径与子目录、DB 路径、CDP 端口、预算；`landed config show`（密钥打码显示）
- [ ] `cli.py`：`typer` 主入口 `landed`，按模块注册子命令组；`[project.scripts] landed = "landed_agent.cli:app"`；全局 `--json`、`--verbose`；终端样式遵循 DESIGN_SYSTEM（`rich` 表格、状态色、进度条、清晰的成功/警告/错误样式）
- [ ] 错误体验：所有异常转为友好提示——**说明发生了什么、为什么、下一步怎么做**（例如「未找到 Gmail 授权文件 → 请按 USER_GUIDE 第 4 节创建，或运行 `landed setup gmail`」），不把 Python traceback 直接丢给用户（`--verbose` 时才显示）
- [ ] `llm.py`：OpenAI 封装 + token/费用记账 + 每日预算护栏（未配置 Key 时优雅降级，返回明确错误码）
- [ ] `logging_setup.py`：统一日志格式，PII 脱敏过滤器（邮箱、手机号、Key 正则）
- [ ] `vault_template/`：完整目录（00–05、99），`01_Profile_Base/` 三个 `.example` 文件、`STAR_Stories/STAR_Template.md`、`02_Jobs/_Job_Template.md`；`.obsidian/` 预置推荐插件清单（dataview、obsidian-kanban、obsidian-tasks-plugin）、`appearance.json` 与 CSS snippet 占位（Stage 8 精修）。示例数据用一位明显虚构的候选人，内容完整真实可信，方便我第一眼就看懂怎么填
- [ ] `scripts/setup.sh`：检查/安装 uv → `uv sync --all-extras` → `uv run playwright install chromium` → `vault_template/` 复制为 `vault/`（**不覆盖已有文件**）→ `.env.example` 复制为 `.env`（不存在时）→ 安装 pre-commit；`set -euo pipefail`，可重复执行，每步彩色输出 ✓/✗ 与修复提示
- [ ] `.pre-commit-config.yaml`：ruff、ruff-format、本地 hook `scripts/check_privacy.py`（阻断暂存区中的 `vault/` 路径、真实邮箱/手机号正则、`sk-` 等 Key 特征；对 `vault_template/` 中明显虚构的示例数据设白名单）
- [ ] `.github/workflows/ci.yml`：push/PR 到 develop、main 时跑 ruff、mypy、pytest（Python 3.11 / 3.12）、gitleaks 和 pip-audit（**这类扫描只在 CI 跑，不在本机终端运行**）
- [ ] 单测：config、隐私检查（正反例）、预算护栏（mock）、CLI 错误提示

**验收**：全新 clone 后 `bash scripts/setup.sh && uv run landed --help && uv run pytest` 全部通过；CI 绿灯；暂存含假 Key 的文件时 commit 被阻断。

---

### Stage 2：数据层（Vault 读写、去重库、Excel 导出）

**分支**：`feature/vault-io`、`feature/dedup-store`、`feature/excel-exporter`

- [ ] `schemas.py`：`JobNote` pydantic 模型严格对应 DESIGN 中的 Frontmatter（`status`、`tier` 用枚举；日期用 `date`；`company` 支持 `[[Wikilink]]`）、`CompanyNote`、`InterviewPrep`
- [ ] `vault_io.py`：读取/校验/写回 Frontmatter（**原子写入**：临时文件 + `os.replace`；保留正文和字段顺序）、`append_timeline(note, section, entry)`（按日期倒序、幂等）、`find_job`、`list_jobs(filter)`、`create_job_note`（文件名 `YYYY-MM-DD_Company_Role.md`，清洗非法字符）
- [ ] 状态机：只允许合法流转（`Discovered→Tailored→Applied→OA/Screen→Onsite→Offer/Rejected`，任意状态可→`Ghosted`/`Rejected`），非法流转报错；每次流转自动写时间线
- [ ] `dedup_store.py`：SQLite（`vault/.landed/landed.db`），表 `jobs_seen`（规范化 URL 哈希、公司+标题指纹、首次发现时间、来源）、`status_history`、`llm_usage`、`processed_emails`；schema 版本迁移
- [ ] `excel_exporter.py`：扫描 `02_Jobs/*.md` → `99_Attachments/Exports/tracker.xlsx`。视觉按 DESIGN_SYSTEM：表头样式、冻结首行、自动筛选、列宽自适应、状态色条件格式、匹配分数据条、截止日期临近高亮、可点击的投递链接；第二张 Sheet「漏斗统计」带图表。Excel 为**只读派生物**，绝不反向读取
- [ ] CLI：`landed vault validate`、`landed vault new-job`、`landed vault set-status <job_id> <status> --note`、`landed export excel`
- [ ] 单测（`tmp_path` 假 vault）：读写往返不丢字段、原子写入、时间线幂等、非法流转、URL 追踪参数去重、Excel 行数与着色
- [ ] 更新 `CLAUDE.md`：Frontmatter Schema 与 CLI 用法

**验收**：三个模块覆盖率 ≥ 80%；3 条假岗位能导出正确 Excel，并在 Obsidian Dataview 中正常显示。

---

### Stage 3：简历引擎 + `/tailor`（双审防幻觉 + 单页 PDF）—— Milestone 1

**分支**：`feature/resume-engine`、`feature/resume-templates`、`feature/tailor-command`

- [ ] 定义 `Master_Resume.md` 结构化格式（每段经历/项目/技能有稳定 ID，如 `exp.acme.2023`），解析为 **Fact Bank**（`facts.json`：ID、原文、其中的数字/日期/专有名词）
- [ ] `ui-ux-designer` 主导简历模板：至少两套 —— `modern_clean`（默认，单栏、ATS 最友好）和 `compact_pro`（信息密度更高）。要求：专业字体搭配与清晰字号层级、对齐网格、合理留白、黑白打印效果良好、真实文本（无图片文字、无表格布局）、标准章节名。产出渲染截图对比，在 PR 中附图
- [ ] `resume_engine.py`：`render(tailored_json, template) -> pdf`（Jinja2 + WeasyPrint）、`check_pages(pdf)`（pypdf，返回页数与溢出量）、`extract_text(pdf)`（验证 ATS 文本层可读、章节顺序正确）、`ats_report(jd, before, after)`（关键词覆盖率 Before→After，Markdown 表）
- [ ] `fact_audit.py`（确定性校验，不依赖 LLM）：每条 bullet 必须带 `source_fact_ids`；所有数字、日期、公司名、职位名必须能在对应事实中找到；不通过时逐条列出违规
- [ ] 产品 subagent `.claude/agents/resume-auditor.md`（**无写权限**，只读 JD、Fact Bank、草稿，输出：编造、夸大、关键词遗漏、可读性问题）
- [ ] `.claude/commands/tailor.md` 流程：
  1. 读 `02_Jobs/<job_id>.md` 的 JD，提取硬技能关键词
  2. 从 Fact Bank 选最相关事实并改写措辞（只能改写，不能新增事实）→ `tailored.json`
  3. `landed resume audit --json` → `resume-auditor` 复审 → 不通过则修改，最多 3 轮
  4. `landed resume build --json` → 页数 > 1 时按优先级删减低权重 bullet / 微调间距后重编，最多 3 轮
  5. ATS 对比报告写入岗位笔记「匹配度诊断」；PDF 存 `99_Attachments/Resumes/`；状态 → `Tailored`；导出 Excel
- [ ] CLI：`landed resume facts | audit | build | ats | preview`（`preview` 生成 PNG 预览方便看效果）
- [ ] 单测：bullet 里写一个母版没有的数字 → audit 必须失败；超长内容 → 返回溢出；PDF 文本层能取到所有章节标题
- [ ] 用示例虚构候选人完整跑一次 `/tailor`，PDF 预览图附在 PR 描述里

**验收**：假数据端到端跑通，单页 PDF、ATS 报告、笔记与 Excel 都更新；fact_audit 对编造内容 100% 拦截。
**结束动作**：合并 develop → 同步到 `test` 跑全量测试 → tag **`v1.0.0-alpha.1`** → 继续。

---

### Stage 4：`/scout` 岗位雷达（抓取、去重、评分、入库）

**分支**：`feature/job-scraper`、`feature/job-scoring`、`feature/scout-command`

- [ ] 确认 `python-jobspy` 当前 API；`scraper_jobs.py`：读 `Job_Preferences.md`（关键词、城市、远程、发布时间窗口、站点、黑名单公司/关键词、薪资底线）→ 抓取 → 规范化为 `RawJob` → 去重 → JSON
- [ ] 黑名单过滤（公司、外包关键词、职位级别）
- [ ] 抓取护栏：每站点速率限制、重试、单站失败不影响其他站、可选代理；README 注明遵守平台服务条款
- [ ] `scoring.py`：三维评分（技能匹配 / 签证友好度 / 薪资潜力）+ 总分 + tier（A/B/C/Skip），每项附一句理由；后端 `--backend openai`（批量、便宜模型、结构化 JSON 输出）或 `--backend claude`（输出待评分包，由 Claude Code 在命令里评分）。未配置 OpenAI 时自动用 claude 后端
- [ ] A/B 级岗位自动创建 `02_Jobs/` 笔记（含清洗后的 JD 归档）并创建/更新 `03_Companies/<Company>.md` 双向链接
- [ ] `.claude/commands/scout.md`：抓取 → 评分 → 入库 → 终端汇总（新增数、各 tier 数量、Top 5 卡片式展示）
- [ ] CLI：`landed scout run [--dry-run] [--limit N]`、`landed scout score <raw.json> --backend ...`
- [ ] 单测：录制的假 jobspy 数据（fixture）、去重、黑名单、tier、笔记生成；不联网
- [ ] 若 `.env` 已有 Key：真实运行一次（`--limit 5`）；否则登记到「待凭证验证」

**验收**：`--dry-run` 用 fixture 输出正确；评分费用记入 `llm_usage`。
**Tag**：`v1.0.0-alpha.2` → 继续。

---

### Stage 5：`/sync-gmail` 邮件状态机

**分支**：`feature/gmail-client`、`feature/email-classifier`、`feature/sync-gmail-command`

- [ ] `gmail_client.py`：OAuth 本地授权（`landed setup gmail` 引导命令，带清晰步骤提示）、token 刷新、只读检索（时间窗口 + `02_Jobs/` 公司域名/名称生成查询），只取必要字段（发件人、主题、日期、摘要片段、message_id、thread_id）
- [ ] 本地规则预过滤（发件域名、ATS 平台域名 greenhouse/lever/workday/ashby 等、关键词），只把疑似求职邮件交给分类器
- [ ] `email_classifier.py`：确认信 / OA 邀请 / 面试邀约 / 拒信 / 猎头直联 / 其他；抽取截止日期、平台、时长；规则优先，模糊时用 LLM；输出置信度
- [ ] 匹配邮件到岗位（公司 + 职位 + thread_id），走状态机更新 `status`、`last_email_date`、`next_deadline`、`gmail_thread_id`、时间线；按 message_id 幂等
- [ ] 无法匹配或低置信度的邮件写入当日 `05_Daily_Briefings/` 的「待人工确认」区块，不改状态
- [ ] `.claude/commands/sync-gmail.md`：同步 → 更新笔记 → 导出 Excel → 对新的 OA/面试邀请**自动执行 `/prep`**
- [ ] `.mcp.json.example`：可选的 Gmail MCP（只读）与 Tavily/Exa MCP 配置模板
- [ ] 在 `docs/USER_GUIDE.md` 草稿中写好 Google Cloud 创建 Desktop OAuth Client 的分步说明（只勾 `gmail.readonly`）
- [ ] 单测：假邮件 fixture 覆盖每个分类、日期抽取、幂等、无法匹配分支
- [ ] `security-reviewer`（静态阅读代码，不运行命令）：scope 只读、token 文件权限 600、日志不含正文

**验收**：fixture 全通过；若 `credentials.json` 已存在，真实同步过去 14 天并核对结果，否则登记「待凭证验证」。
**Tag**：`v1.0.0-alpha.3`（Milestone 2：同步 develop → test 跑全量）→ 继续。

---

### Stage 6：`/prep` 面经情报 + STAR 映射

**分支**：`feature/intel-scraper`、`feature/star-matching`、`feature/prep-command`

- [ ] `search_client.py`：Tavily/Exa 统一接口（Claude Code 中也可直接用对应 MCP）；查询组合「公司 + 岗位 + 面经 / interview questions / system design / OA」
- [ ] `scraper_intel.py`：确认 `crawl4ai` 当前 API；抓取并清洗为 Markdown；7 天缓存；记录来源与抓取日期
- [ ] STAR 故事结构化：解析 `STAR_Stories/*.md`（S/T/A/R + 标签 + 适用能力）
- [ ] `star_matcher.py`：公司价值观（如 Amazon LP）↔ STAR 故事映射（关键词 + 可选 embedding），输出映射表和缺口（哪些价值观没有对应故事，并建议补写方向）
- [ ] 产品 subagent `.claude/agents/intel-researcher.md`（只读 + 搜索/抓取 CLI；每条信息标注来源 URL 与时间，区分「多源印证」与「单一来源」）
- [ ] `.claude/commands/prep.md`：搜索 → 抓取 → 汇总高频 Coding / System Design / BQ 题 → STAR 映射 → 生成 `04_Interviews/<date>_<Company>_<Stage>_Prep.md`（含 Tasks 插件格式的倒计时复习计划，视觉按 DESIGN_SYSTEM：callout 分区、清晰目录）→ 更新 `03_Companies/<Company>.md` → 回写岗位笔记 `prep_doc`
- [ ] 单测：假网页清洗、缓存命中、STAR 映射与缺口；URL 校验只用无害示例（`https://example.com/...` 通过，`ftp://example.com`、空串、`not a url` 拒绝），不写任何攻击载荷

**验收**：fixture 下生成完整 prep 文档，所有结论带来源链接，在 Obsidian 中显示美观；有搜索 Key 时对一家真实公司跑一次。
**Tag**：`v1.0.0-beta.1` → 继续。

---

### Stage 7：`/apply` 半自动投递（browser-use + CDP + 防误提交）

**分支**：`feature/chrome-launcher`、`feature/auto-applier`、`feature/apply-command`

- [ ] `scripts/launch_chrome.sh`：独立 `--user-data-dir="$HOME/.landed-agent-chrome-profile"`、`--remote-debugging-port=9222`、只监听本机；检测端口占用；自动探测 macOS Chrome 路径。**开发期间 Claude Code 不得运行此脚本、不得连接调试端口**，相关逻辑用 mock 测试；真实启动留给我按 USER_GUIDE 自己执行
- [ ] 确认 `browser-use` 当前 CDP 连接方式；`auto_applier.py`：连接 Chrome → 打开 `apply_url` → 用 `Applicant_Profile.json` 填表 → 上传对应 PDF
- [ ] **SubmitGuard 状态机**：`NAVIGATING → FILLING → REVIEW_REQUIRED → SUBMITTING → SUBMITTED / ABORTED`。遇到验证码、登录失效、首次注册、开放式主观题（Why us 等）、**最终 Submit 按钮前**，一律进入 `REVIEW_REQUIRED`，暂停并在终端 + 通知中等我确认。默认 `APPLY_MODE=assist`（永远不自动点提交）；`APPLY_MODE=auto` 只在我显式配置后生效，且仍对验证码暂停
- [ ] 人工确认界面：终端里用 `rich` 清晰展示「已填字段一览 / 待确认问题 / 简历文件 / 截图路径」，给出 `[提交] [修改] [放弃]` 选项
- [ ] 开放式问题：基于 Fact Bank 和 JD 生成草稿，填入前给我确认
- [ ] 回执存档：提交后截图 + 页面文本存 `99_Attachments/Receipts/`，链接写入岗位笔记
- [ ] 投递成功：状态 `Applied`、`applied_date`、时间线、去重库标记（防止重复投递）、导出 Excel
- [ ] `.claude/commands/apply.md`：前置检查（PDF 存在且已通过审计、Chrome 已启动、未投递过）→ 执行 → 汇报
- [ ] 测试：状态机单测；本地静态 HTML 假申请表的 Playwright 集成测试（用 `page.set_content()` 加载，不启本地 HTTP 服务、不连 Chrome 调试端口、不访问真实网站）
- [ ] `security-reviewer`（静态阅读代码，不运行命令）：CDP 只绑本地、默认不自动提交、日志无个人信息

**验收**：本地假表单端到端通过并在提交前正确暂停。真实网站验证登记到「待凭证验证」，留给我按使用说明亲自体验。
**Tag**：`v1.0.0-beta.2` → 继续。

---

### Stage 8：体验层（Obsidian 总控台、晨报、通知、定时任务）

**分支**：`feature/obsidian-ux`、`feature/notifier`、`feature/morning-brief`、`feature/scheduler`

- [ ] `ui-ux-designer` 主导 Obsidian 体验精修：
  - `00_Dashboard/🎯 求职总控台.md`：顶部 KPI（本周新增 / 已投 / 面试中 / Offer）、漏斗转化率、今日待办、7 天内截止与面试倒计时、按 tier 分组的岗位表、最近动态；用 Dataview（必要时 DataviewJS）+ callout 布局
  - `📋 投递进度看板.md`：Kanban 列与 status 一一对应，卡片显示公司、岗位、匹配分、截止日
  - `.obsidian/snippets/landed.css`：按 DESIGN_SYSTEM 的状态色徽章、表格样式、卡片间距，深浅色模式都好看
  - 所有模板笔记统一的标题层级、callout 用法、emoji 规范
  - 在示例 vault 上截图（浅色 + 深色）存入 `docs/assets/`，用于 README 和使用说明
- [ ] `notifier.py`：统一 `send(title, body, level)`，支持 Slack、飞书、Discord、Telegram、macOS（`osascript`）；消息排版简洁（标题一句话结论 + 3–5 行要点 + 打开链接），失败不影响主流程
- [ ] `.claude/commands/morning-brief.md`：`/sync-gmail` → `/scout` → 为新 OA/面试生成 prep → `05_Daily_Briefings/<date>_Briefing.md`（新岗位 Top N、状态变化、今日截止、面试倒计时、待人工确认、昨日 LLM 花费）→ 推送摘要
- [ ] `scripts/run_daily.sh`：`claude -p "/morning-brief"`，锁文件防重入、日志落盘、超时；**用只读与分析工具的白名单**（`--allowedTools`），显式禁止 apply 相关命令
- [ ] `scripts/launchd/com.landedagent.daily.plist.example`（每天 08:00）与 crontab 示例；`landed schedule install / uninstall / status` 一键管理
- [ ] `.claude/commands/setup-check.md` + `landed doctor`：一键诊断（依赖、vault、`.env` 变量、Gmail token、Chrome 端口、MCP、预算），以清单形式显示 ✓/✗ 与每项修复命令
- [ ] 测试：notifier（mock HTTP）、晨报生成（假 vault）、定时脚本不可能触发投递（测试证明）

**验收**：手动运行 `scripts/run_daily.sh` 生成晨报（有 Webhook 则收到推送）；总控台截图达到第 6 部分 UI/UX 标准。
**Tag**：无 → 继续。

---

### Stage 9：加固、走查与文档

**分支**：`feature/e2e-tests`、`feature/docs-readme`

- [ ] `test` 分支跑端到端演练（假 vault）：scout(fixture) → tailor → apply(假表单) → sync-gmail(假邮件) → prep(假网页) → morning-brief → Excel
- [ ] `security-reviewer` 全仓**静态**审计（只读代码，不运行任何扫描或探测命令）：权限最小化、无硬编码密钥、日志脱敏；gitleaks 全历史与 pip-audit 结果**看 CI 报告**，不在本机运行。不做渗透式自测，如认为需要安全测试，先停下来问我
- [ ] `code-reviewer` 全仓审查，修复高优先级问题
- [ ] `ui-ux-designer` 全面走查（第 6 部分清单逐项打勾），修复问题
- [ ] `docs-writer`：中英双语 `README.md`（一句话价值、截图、架构图、30 分钟快速开始、命令速查、安全设计、成本说明、致谢与参考项目许可证）、`docs/COMMANDS.md`、`docs/TROUBLESHOOTING.md`
- [ ] 最终版 `CLAUDE.md`（产品运行时手册：Schema、命令、铁律、CLI 用法）
**验收**：e2e 全通过；CI 绿灯；全历史无泄露；UI/UX 清单全部打勾。

---

### Stage 10：详细使用说明 + 正式发布 v1.0.0 + 交付报告

**分支**：`feature/user-guide` → `release/v1.0.0` → `main`

- [ ] `docs/USER_GUIDE.md`（**中文**，面向第一次使用的我，按真实操作顺序编排，每步有命令、预期结果、截图、常见错误）：
  1. 这个工具能帮你做什么（5 大工作流一图看懂）
  2. 一次性准备：安装依赖（`scripts/setup.sh`）、Homebrew 依赖、`landed doctor` 自检
  3. 打开 Obsidian Vault、安装并启用 Dataview / Kanban / Tasks、启用 CSS snippet
  4. 填写个人资料：`Master_Resume.md` 怎么写才能被 Fact Bank 正确解析（含好/坏示例）、`Applicant_Profile.json`、`Job_Preferences.md`、STAR 故事模板
  5. 配置凭证：`.env` 每个变量的用途、申请地址、费用；Google Cloud 创建 Gmail 只读 OAuth 的逐步说明；在 OpenAI 控制台设置用量上限
  6. 每日使用流程：`/morning-brief` → 看总控台 → 挑岗位 `/tailor` → 启动独立 Chrome → `/apply`（assist 模式下如何确认/修改/放弃）→ 收到 OA 后 `/prep`
  7. 每个 slash command 和 CLI 命令的详细说明、参数、示例输出
  8. 开启/关闭每日 08:00 定时任务
  9. 隐私与安全：哪些文件永远不会上传 GitHub、如何把 `vault/` 单独做私有备份
  10. 成本控制：Claude 订阅额度与 OpenAI 额度各花在哪里、怎么看 `llm_usage` 花费、省额度技巧
  11. 常见问题与排错（链接 TROUBLESHOOTING.md）
  12. 如何给我（开发者）反馈：用 `ux-feedback` Issue 模板，或在 `docs/FEEDBACK.md` 按「场景 / 期望 / 实际 / 截图」记录
- [ ] `docs/FEEDBACK.md` 模板 + `docs/ROADMAP_v1.1.0.md` 草稿（列出 v1.0.0 已知限制、「待凭证验证」未完成项、候选改进）
- [ ] 把 `feature/user-guide` 合入 develop，然后 `git switch -c release/v1.0.0 develop`；只修 bug；版本改 `1.0.0`；`CHANGELOG.md` 写 `[1.0.0]`；tag `v1.0.0-rc.1`；在 rc 上再跑一遍全量测试与 e2e
- [ ] 全部通过后：`release/v1.0.0` → `main`（`--no-ff`）→ tag **`v1.0.0`** → 回合并 `develop` → push 分支与 tag → 用 `gh api` 创建 GitHub Release（正文为 CHANGELOG `[1.0.0]`）
- [ ] 在对话中给我**最终交付报告**：
  - 版本与 Release 链接、各 Stage 完成情况
  - 「需要我手动做」清单（按顺序）
  - 「待凭证验证」清单（我配置好 Key 后应该运行哪些命令验证）
  - 已知问题与 Issue 链接
  - 建议我第一天怎么体验（15 分钟上手路线）

**验收**：GitHub 上有 `v1.0.0` Release（包含 USER_GUIDE）；按 USER_GUIDE 操作，全新机器 30 分钟内能跑通 `/tailor` 并在 Obsidian 看到总控台。

---

## 第 5 部分：铁律（任何 Stage 都不能违反）

1. **简历零编造**：所有简历内容必须能追溯到 `Master_Resume.md` 的事实 ID；fact_audit 不通过不得生成 PDF。
2. **隐私隔离**：`vault/`、`.env`、`credentials.json`、`token.json`、`*.db` 永远不进 Git；测试与模板只用明显虚构的数据。
3. **Gmail 只读**：任何代码都不能发送、删除、标记邮件。
4. **不自动乱投**：默认 `assist` 模式，最终提交需人工确认；定时任务绝不投递。
5. **Excel 只读派生**：数据只从 vault 流向 Excel。
6. **测试不联网**，外部调用全部可 mock。
7. **安全红线**：不做任何攻击载荷测试、探测或渗透式自测，不访问调试端口/内网/元数据地址/系统敏感文件；需要安全测试先问我（见 `CLAUDE.md` 顶部）。
8. **不可逆操作先问**：force push、删除远程分支、改写已 push 历史、删除真实 vault 数据。除此之外一路推进，不等待。
9. **不凭记忆写第三方库 API**：使用前查当前文档或源码。

---

## 第 6 部分：UI/UX 标准（资深设计师水准）

本项目的“界面”是：**Obsidian 总控台与笔记、简历 PDF、Excel 报表、终端输出、通知消息、文档**。所有界面由 `ui-ux-designer` 依据 `docs/DESIGN_SYSTEM.md` 统一设计并验收。

**设计原则**
1. **一眼看懂**：每个界面先回答「现在怎么样、我下一步做什么」。总控台首屏就能看到今日待办和最近截止。
2. **一致性**：同一个状态在 Obsidian、Excel、终端、通知中使用同一颜色、同一名称、同一图标。
3. **信息层级**：最多三级字号；重点数字放大；次要信息弱化；留白充足，不堆砌 emoji。
4. **可操作的反馈**：每条错误或警告都告诉用户怎么修；每个长任务有进度；成功后告诉用户结果在哪里（路径 / 可点击链接）。
5. **安全感**：涉及投递、邮件、花钱的操作，界面明确显示「将要做什么」，并给出取消方式。
6. **无障碍与深浅色**：颜色对比度满足 WCAG AA；不只靠颜色表达状态（加文字/图标）；Obsidian 深浅主题都好看。
7. **首次使用体验**：示例 vault 打开即有内容，用户看到的是“填好的样子”而不是空白模板。

**验收清单（Stage 8、9 逐项打勾，附截图）**
- [ ] 总控台首屏：KPI、今日待办、截止倒计时、岗位表，浅色/深色截图各一张
- [ ] Kanban 看板列与状态一致，卡片信息完整不拥挤
- [ ] 两套简历模板 PDF 预览：对齐、字号层级、留白、单页、黑白打印清晰
- [ ] Excel：冻结表头、筛选、状态色、数据条、漏斗图
- [ ] 终端：`landed --help`、`landed doctor`、`landed scout run`、`/apply` 确认界面的截图或录屏文本
- [ ] 通知消息示例（每种渠道一条）
- [ ] 所有错误提示均包含「原因 + 修复方法」
- [ ] README 与 USER_GUIDE 排版：目录清晰、截图清晰、代码块可直接复制

---

## 第 7 部分：v1.0 范围收敛与发布后规则（2026-12-20 起生效）

**v1.0 只保留四个核心流程**，每个都能在本机用 CLI 从头到尾跑通：

| 核心流程 | 命令 | 斜杠命令 |
| :--- | :--- | :--- |
| 搜索岗位 | `landed scout run / score / ingest` | `/scout` |
| 整理信息 | `landed vault …`、`landed export excel`、`landed intel …`、`landed prep …` | `/prep` |
| 生成申请材料 | `landed resume facts / audit / build / ats / preview` | `/tailor` |
| 追踪申请状态 | `landed vault set-status`、`landed gmail …`、`landed brief run`、`landed vault board` | `/sync-gmail`、`/morning-brief` |

**挪到 v1.x 的两项**：`/apply` 辅助投递（`landed apply`、`landed chrome`）和每日定时任务
（`landed schedule`、`scripts/run_daily.sh`、LaunchAgent）。

- 代码保留，**默认关闭**：`.env` 里 `LANDED_ENABLE_V1X=1` 才能运行（`landed_agent/features.py`），
  否则退出码 2、错误码 `feature_disabled`；`landed --help` 和 README 功能列表里不再出现，
  `landed doctor` 不再检查求职 Chrome、申请资料和定时任务。
- 相关测试打 `v1x` 标记（`tests/conftest.py` 的 `V1X_MODULES` 加单个用例上的 `@pytest.mark.v1x`），
  **只在 CI 里运行**（`LANDED_V1X_TESTS=1`，并自动打开 `LANDED_ENABLE_V1X`），开发机上跳过。
- **这两项只在个人电脑上开发和测试**：不在公司或受终端安全监控的电脑上开发、手动运行或调试
  （它们会启动带调试端口的浏览器、安装系统级定时任务）。

**功能冻结**：v1.0.0 发布之后、v1.1 开始之前**冻结新功能，只修 bug**。

- 只接受 `fix/*` 分支（从 `release/v1.0.0` 或 `main` 切出，`--no-ff` 合回），以及文档、测试、
  依赖安全更新；新功能、新命令、新配置项一律记到 v1.1 的待办里。
- v1.0 用户试用（`docs/RC2_TEST_CHECKLIST.md`）发现的问题按 bug 处理；属于新需求的
  （例如求职信生成）进 v1.1。

**发布分支**：按 Git Flow，`develop` → `release/v1.0.0`（只做版本号、CHANGELOG 和 bug 修复），
候选标签 `v1.0.0-rc.N` 打在 `release/v1.0.0` 上；维护者测试通过并确认后才合并到 `main`
并打 `v1.0.0`，然后合回 `develop`。

---

## 启动口令（粘贴到 Claude Code）

```
你是 Landed Agent 项目的首席 Project Manager，带领 subagent 团队完成整个项目。
请先完整阅读 docs/ROADMAP_v1.0.0.md（执行计划，最高优先级）和 docs/DESIGN.md（架构设计）。
然后从 Stage 0 开始，按顺序连续执行到 Stage 10，每个 Stage 完成后直接进入下一个，不需要等我回复。
全程遵守 ROADMAP 第 1 部分的 Git 与代码规范、第 5 部分的铁律、第 6 部分的 UI/UX 标准。
每个 Stage 结束时更新 docs/PROGRESS.md 并用 3–5 行简报进度。
缺少 API Key 时先用 mock 完成，登记到「待凭证验证」，不要停下来等我；不要让我把 Key 发在聊天里。
只有在要执行不可逆操作（force push、删除远程分支、改写已 push 的历史、删除真实 vault 数据）时才停下来问我。
全部完成后，给我最终交付报告和 docs/USER_GUIDE.md 详细使用说明。
```

### 中断恢复口令（会话断开或新开会话时用）

```
读取 docs/ROADMAP_v1.0.0.md、docs/PROGRESS.md 和 git log --oneline -20，确认当前处于哪个 Stage、哪些 ToDo 已完成，然后从中断处继续连续执行，不需要等我确认。
```
