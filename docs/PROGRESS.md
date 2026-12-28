# Landed Agent — Progress Tracker (v1.0.0)

> 恢复口令：读取 `docs/ROADMAP_v1.0.0.md`、本文件和 `git log --oneline -20`，确认当前 Stage 后继续。
> 规则：每个 Stage 结束时更新「当前状态」「Stage 简报」与勾选 ToDo。

## 当前状态

| 项目 | 值 |
| :--- | :--- |
| 当前 Stage | `v1.0.0-rc.2` 已在 `release/v1.0.0` 上，等你按 `docs/RC2_TEST_CHECKLIST.md` 在 Mac / Windows 上测试；说 OK 之后才合入 `main` 并打 `v1.0.0` |
| 当前分支 | `develop`；发布分支 `release/v1.0.0`（2026-12-20 从 develop 切出）；rc.1 所在的 `version/v1` 只在本地、从未推送 |
| 最新 tag | `v1.0.0-rc.2`（`release/v1.0.0`，已推送）；`v1.0.0-rc.1` 只在本地打过、从未推送，已删除 |
| 远程同步 | GitHub `AIR-668/AiRtoy01_LandedAgent`：`develop`、`release/v1.0.0`、`v1.0.0-rc.2` 已推送（普通 push）；`main` 等你测试后再合并 |

### Windows RC2 verification

The W1–W30 sample run covered spaced paths, UTF-8 output, desktop file locks and the upgrade
from `v1.0.0-rc.2` to `release/v1.0.0`. All 67 files matched the pre-upgrade manifest and
17 notes passed validation. The reviewer confirmed the live dashboard, board and tasks.
W27 used the underlying offline CLI. W28 requires the interactive Claude Code runtime and
remains outside this verification. Release approval stays with the maintainer.

## Stage 简报

| Stage | 状态 | 完成日期 | 简报 |
| :--- | :--- | :--- | :--- |
| 0 | ✅ 完成 | 2026-12-19 | 规范、7 个开发 subagent、guard hook、REFERENCES、DESIGN_SYSTEM、ADR 0001–0004、接口契约全部就绪；远程推送受限（403） |
| 1 | ✅ 完成 | 2026-12-19 | 核心包（错误三段式、配置打码、设计令牌 UI、日志脱敏、SQLite 迁移、LLM 预算原子预留）、隐私门禁 + 加固 guard hook、CI（SHA 固定）、受限 headless 日跑、示例 vault；全新 clone 验收通过（453 测试），假 Key 提交被阻断 |
| 2 | ✅ 完成 | 2026-12-19 | vault 读写（字节级往返、原子/独占写、时间线幂等、JD 引用归档、防正文注入）、状态机、SQLite 去重库（URL 规范化 + 指纹、无 URL 岗位不冲突）、Excel 追踪表（条件格式、数据条、漏斗图、防公式注入）；`landed vault …` / `landed export excel`；覆盖率 93–100% |
| 3 | ✅ 完成 | 2026-12-19 | Fact Bank（稳定 ID、数字/日期/专有名词）、确定性 fact_audit（44 种对抗式编造 100% 拦截）、两套简历模板（modern_clean / compact_pro，内嵌字体、离线渲染）、单页适配、ATS 前后对比、`landed resume …` 与 `/tailor` + 只读 `resume-auditor`；虚构候选人端到端：审计通过 → 1 页 PDF → 笔记/状态/Excel 全部更新（[预览](assets/tailor_demo_litware.png)） |
| 4 | ✅ 完成 | 2026-12-19 | `Job_Preferences.md` 校验、jobspy 抓取（每站限速/重试/熔断、单站失败不影响其他站）、黑名单/职级/薪资过滤、去重、三维评分 + tier（OpenAI 批量或 Claude 评分包）、签证硬性否决、A/B 自动建笔记 + 公司笔记；JD 归档防 DataviewJS/Templater 注入；**真实运行**：LinkedIn 5 个岗位、OpenAI 评分 $0.0018、2 篇 B 级笔记 |
| 5 | ✅ 完成 | 2026-12-19 | 只读 Gmail（仅 `gmail.readonly`，只调 messages.list/get，token 600）、本地规则 + 分类器（模型判断不能单独改状态）、强证据匹配（线程 / 公司域名 / 招聘系统 + 公司全称 + 岗位）才改状态，其余进晨报「待人工确认」并在之后重新核对；防 Dataview 注入；`landed setup gmail` 引导授权；安全审查发现的「只凭公司名就改错岗位」已修复。真实同步待 `credentials.json` |
| 6 | ✅ 完成 | 2026-12-19 | 面经情报：Tavily / Exa 统一检索（结果的 SHA-256 记在 SQLite，只有 CLI 自己写的结果才能拿去抓取）、crawl4ai 抓取（遵守 robots.txt、7 天缓存、清洗网页并标记可疑指令）、STAR 只从你 vault 里的故事挑选并列出缺口、备战手册（时间与倒计时、今天要做、优先准备、带来源和强 / 中 / 弱标注的情报、Tasks 复习计划，重建时保留你的笔记和勾选）；`landed intel …` / `landed prep …`、`/prep` + 只读 `intel-researcher`；安全审查 6 轮的问题全部修复（含用大小写不同的 vault 路径绕过录制页限制）。真实检索待搜索 Key |
| 7 | ✅ 完成 | 2026-12-19 | 半自动投递（默认 assist 模式；auto 只能在你自己的 `.env` 里打开，仍会对验证码、登录和开放题暂停）：专用 Chrome 只监听 127.0.0.1、拒绝日常浏览器配置；投递前检查（简历已过审计、个人资料、Chrome、是否投过）；Playwright 确定性填表，个人或含糊的问题一律留给你；完整核对清单和截图路径；最终提交要你在对话里说「提交」并在权限弹窗里批准，口令一次性、30 分钟过期；提交被打断或没确认时保持「提交未确认」，直到你用 `apply resolve` 说明结果，状态文件损坏也按这个处理；browser-use 在 v1.0 关闭（它会在你电脑上执行 AI 生成的代码）；代码 / 安全 / UI 审查 4 轮全部修复；本地假表单用无头 Chromium 端到端通过。真实网站待你亲自体验 |
| 8 | ✅ 完成 | 2026-12-19 | 体验层：总控台（KPI、今日待办、7 天内截止与面试倒计时、按级别分组的岗位表，窄屏不溢出）、自动生成的投递进度看板（手动加的内容刷新前先备份）、每日晨报（结论标题 + 3–5 条要点、待人工确认、运行记录，保留你的勾选和笔记）、`landed brief run`；通知（macOS、Slack、飞书、Discord、Telegram，纯文本、防 @ 注入、不显示路径）、`landed doctor` 自检、`landed schedule` 管理每天 08:00 的只读定时任务；离线晨报在临时 vault 上通过。真实 Obsidian 截图、试跑定时任务和通知渠道待你确认 |
| 9 | ✅ 完成 | 2026-12-20 | 全仓加固：安全审计（gitleaks 全历史无泄露、pip-audit 无已知漏洞、权限收紧建议见「需要我手动做」）、代码审查、UI/UX 走查后拆成 3 个修复分支（vault/apply 5 轮、体验一致性 6 轮、简历/Gmail 12 轮，每轮由独立复核员对抗性实测）+ 清理分支；关键改动：`/sync-gmail` 永不自动设 Offer、事实审计的上下限规则、简历输出只写 vault、`--jd-file` 只读 `vault/.landed/jd/`、时区默认跟随系统、auto 投递只认源码目录自己的 `.env`；端到端演练测试；README / COMMANDS / TROUBLESHOOTING / CLAUDE.md 定稿；版本分支 `version/vN` 模型 |
| 10 | 🟡 待你测试 | 2026-12-20 | 使用说明 `USER_GUIDE.md`（中文，按真实操作顺序）、`FEEDBACK.md`、`ROADMAP_v1.1.0.md` 草稿；文档终审发现并修好 7 处命令行行为（Offer 建议不再给被状态机拒绝的命令、证据不足时不只点名一个岗位、电话面试邀请 + 拒信改为规则冲突等，代码复核 3 轮、安全复核 2 轮）和只装部分可选组件时启动就崩的问题；测试浏览器不再残留；端到端演练不再依赖日期；`version/v1` 上打 `v1.0.0-rc.1`，`main` 等你说 OK |
| rc.2 | 🟡 待你测试 | 2026-12-20 | 安全红线收尾（SOC-safe 附录 + `soc_guard.py` hook，单一干净提交）；v1.0 收敛为四个核心流程（搜索、整理、生成申请材料、追踪状态），`/apply` 和定时晨报改为 v1.x、默认关闭、测试只在 CI 跑；核心流程补齐（Discovered → Applied、`--deadline`、`--salary`、写入后自动刷新看板和 Excel、示例简历警告、`/tailor` 不再在没有 PDF 时跑 ATS）；Windows 兼容（能启动、文件被占用时重试并提示、保留设备名、UTF-8 输出、hook 编码、tzdata）；会启动浏览器的测试改为只在 CI 跑；CI 在 Linux 上全绿（Chromium `--no-sandbox`、失败注释、两处 Linux 时序测试）；`DEPLOY_GUIDE.md`、重写的 `USER_GUIDE.md`、`RC2_TEST_CHECKLIST.md`；`release/v1.0.0` 上打 `v1.0.0-rc.2` |

## 关键决策

| 日期 | 决策 | 理由 |
| :--- | :--- | :--- |
| 2026-12-19 | 本地完整执行 Git Flow，远程推送延后 | 本机凭证登录的是另一个 GitHub 账号，对 `AIR-668/AIR01_LandedAgent` 无写权限（HTTP 403）；未安装 `gh`（2026-12-20 已解决，见下方） |
| 2026-12-19 | 不自动执行 Homebrew 安装 | 按 ROADMAP Stage 0 约定，Homebrew/系统依赖列入「需要我手动做」 |
| 2026-12-19 | 简历渲染增加 Playwright Chromium 降级 | 本机无 pango，WeasyPrint 无法加载；同一套 HTML/CSS 两种渲染器 |
| 2026-12-19 | Kanban 看板为自动生成的派生视图；看板/总控台过滤用 `tier != "Skip"`（DESIGN.md 示例里的 `status != "Skip"` 是笔误）；Tier B 文案为「常规投递」 | 状态只在 frontmatter 修改，避免双向同步；铁律 4 不暗示自动投递 |
| 2026-12-19 | `APPLY_ENGINE=playwright`（确定性填表）为默认，browser-use 为可选（已被下方「v1.0 完全停用 browser-use」取代） | browser-use 1.0 以本机用户身份执行 LLM 生成的 Python，存在提示注入风险 |
| 2026-12-19 | 测试中的假密钥在运行时拼接 | 本机另有一个 secret 扫描的 pre-commit/pre-push hook，CI 也跑 gitleaks |
| 2026-12-19 | 定时任务用 `claude --restricted` + 专用 `scripts/headless.settings.json`；guard hook 在 `LANDED_HEADLESS=1` 下只放行单条只读 `landed --json` 命令 | 安全审查发现 `--allowedTools` 只能追加权限，开发者白名单会泄漏进无人值守运行 |
| 2026-12-19 | guard hook 额外拦截删除远程分支/`--mirror`/`--prune`、修改型 `gh api`、`--no-verify`、`git clean -x`、对 `vault/` 的 rm/find/mv | 铁律 7：不可逆操作先问用户；隐私门禁只在 git hook 里，不能被跳过 |
| 2026-12-19 | LLM 预算在 SQLite `BEGIN IMMEDIATE` 内先预留最坏估算再调用，失败调用按估算记账 | 代码审查证明「先查后调」在并发下可超支 3.5×，且失败调用被记为 $0 |
| 2026-12-19 | 每个分支在临时 git worktree 中提交与合并 | 主工作区同时有多个 subagent 在写不同 Stage 的文件，worktree 保证每个提交只含本分支内容 |
| 2026-12-19 | Agent 不能修改 `Master_Resume.md`（guard hook 拦截文件工具 + Bash 写入的常见方式；CLI 拒绝写入 `01_Profile_Base/`） | 母版若可被改，编造的「事实」也能通过审计；`LANDED_ALLOW_MASTER_EDIT=1` 由用户自己启动时开启，headless 永不开启 |
| 2026-12-19 | 已投递岗位重新生成简历需 `--replace`（退出码 5），旧 PDF 保留、新文件另存 `_v2` | 防止覆盖当时实际投出的版本 |
| 2026-12-19 | 简历渲染离线：Chromium `offline` + 禁用 JS + 仅允许 `data:`；WeasyPrint 仅 `data:` | 模板与用户文本永远不会触发网络或读本地文件 |
| 2026-12-19 | 密钥文件放仓库外、以 `.env` 结尾，用 `LANDED_ENV_FILE=<文件> uv run landed …` 交给 CLI 读取 | Agent 与 shell 都不持有密钥值；guard hook 禁止直接读取 |
| 2026-12-19 | 所有写入笔记的 JD 文本经 `neutralize_markdown`（转义代码围栏、删除图片引用/非 http 链接定义、禁用 Templater） | Obsidian 的 Dataview JS 会执行 JD 里的代码块，抓来的岗位是不可信数据 |
| 2026-12-19 | 需要签证担保时，JD 明确拒绝担保或签证分 = 1 → 强制 Skip（不改分数） | 用户无法接受的岗位不应占用 A/B 名额 |
| 2026-12-19 | 邮件只有在强证据下才改岗位状态；只凭公司名、只凭模型判断、日期早于岗位、非法跳转一律进「待人工确认」 | 审查中「tick the box」把 Box 岗位改成 Rejected、newsletter 把 Apple 的 Offer 改成 Rejected |
| 2026-12-19 | `gmail sync --fixture` 默认只预览；`--apply-fixture` 在 headless 下拒绝 | 防止无人值守时用伪造的 fixture 篡改状态 |
| 2026-12-19 | `landed setup gmail` / `gmail status --check-account` 显示打码后的授权账号（只调 `users.getProfile`，仍是 `gmail.readonly`） | 授权到错的邮箱时能立刻发现；令牌失效时 `ready=false` |
| 2026-12-19 | **偏离 ROADMAP**：v1.0 完全停用 browser-use（`APPLY_ENGINE=browser_use` 报错，不提供环境变量重新开启），投递只用 Playwright 确定性填表 + 人工最终提交 | 安全审查证明 browser-use 的 LLM 动作可以绕过 `submit_guard` 直接点击提交；铁律 4 优先于「智能填表」 |
| 2026-12-19 | guard hook：任何同时出现 `landed` 与 `apply` 的 Bash 命令都弹出权限确认，只有 `uv run landed --json apply preflight\|start\|abort …` 这一种精确写法例外；提及 `submit_application` 也确认；提交信息含 `$(`/反引号不再豁免；无人值守时异常输入一律拒绝 | 审查找到 `$'submit'`、变量、xargs、`bash -c`、eval、`python -c` 等 13 种绕过「只匹配 submit 单词」的方法；改为白名单后都会到用户面前 |
| 2026-12-19 | 项目 `.claude/settings.json` 把 `Bash(uv:*)` / `Bash(uvx:*)` 收窄为 `uv sync`、`uv lock`、`uv run pytest\|ruff\|mypy\|pre-commit\|pip-audit\|landed`，并为 `apply submit` 加 ask 规则 | 原规则等于预批准任意 `uv run python -c …`；收窄后其余命令交给权限确认 |
| 2026-12-19 | `/prep` 的 `intel-researcher` 不再有 Bash；`--out` 只能写 `vault/.landed/intel/`，`--from`/`--summary` 只读 `vault/.landed/` | 安全审查证明 `intel search --out` 能覆盖 `Master_Resume.md`；网页内容是不可信数据 |
| 2026-12-19 | `/prep` 的 STAR 提示只根据你 vault 里的故事原文生成，汇总文件里的 `star_hints` 一律忽略 | 安全审查：逐词校验仍能放过编造的头衔、公司名和中文数字（铁律 1） |
| 2026-12-19 | `--fixture` / `--fixture-dir` 只读录制数据，绝不回退到联网抓取，无人值守运行时禁用；`intel fetch --from` 只接受 `intel search` 用真实搜索服务写出、且 SHA-256 记在 SQLite 里的结果文件；无人值守运行只能写 `vault/.landed/prep/` | 安全审查：Agent 写一个结果文件就能让 CLI 不经确认去抓任意网址（可用来外传数据） |
| 2026-12-20 | **偏离 ROADMAP 细节**：`/sync-gmail` 永远不自动把状态改成 Offer；像 Offer 的邮件一律进「待人工确认」，附带 `landed vault set-status --date <邮件日期> <job_id> Offer`（岗位还没到 Onsite 时先补记 Onsite）；Offer 或「恭喜 / Congratulations」与拒信信号同时出现时是冲突，也不自动判为 Rejected | 10 轮对抗性复核中，规则一直分不清「Offer 给了谁」（「offer went to a teammate」「accepted by another candidate」「已向另一位候选人发出录用通知」都曾被改成 Offer）；ROADMAP Stage 5 的分类本来就没有 Offer；Offer 很少，确认一次几乎没有成本，错判代价很大 |
| 2026-12-20 | 事实审计的上下限：「+」「-plus」（任何破折号）「<」「>」超出母版事实 = 违规；「over」「up to」「~」、空格分开的「plus」= 警告，交 `resume-auditor` 复审 | 「18,000-plus TPS」这类夸大曾无警告通过；「plus」也常是连词，一律违规会卡住诚实的句子 |
| 2026-12-20 | 简历 `build` / `preview --out` 只写 `vault/99_Attachments/Resumes/` 或 `vault/.landed/`，`facts --out` 只写 `vault/.landed/resume/` 或 `vault/.landed/facts*.json`；`--jd-file` 只读 `vault/.landed/jd/` | 全仓安全审计：CLI 不应替 Agent 读写 vault 以外的任意文件 |
| 2026-12-20 | `/apply` 的 auto 模式只在源码目录自己的普通 `.env` 里生效（`uv tool install`、`LANDED_HOME`、软 / 硬链接、别处的密钥文件一律按 assist 处理） | 防止别处的配置文件不知不觉打开自动提交（铁律 4） |
| 2026-12-20 | `LANDED_TIMEZONE` 默认跟随系统时区（已有 `.env` 里取消注释的值保持不变） | 原默认 `America/Los_Angeles` 让不在西海岸的用户「今天」和 08:00 定时错位 |
| 2026-12-20 | **偏离 ROADMAP**：用长期分支 `version/v1` 代替 `release/v1.0.0`：候选版本 `v1.0.0-rc.N` 打在 `version/v1`，你测试确认后才 `--no-ff` 合入 `main` 并在合并提交上打 `v1.0.0`；之后的小版本从 `version/v1` 拉 `fix/*`，测试后再进 `main` 并回合 `develop`；guard hook 禁止直接提交 `version/*` | 你的要求：先在版本分支上测试，没问题再和 main 合并，之后在 Version1 上继续迭代小版本 |
| 2026-12-20 | GitHub 远程改为 `AIR-668/AiRtoy01_LandedAgent`（公开）；首次推送前把本地未推送历史里的工作邮箱改写为 GitHub noreply 地址（作者名不变），并把 `docs/DESIGN.md`、`docs/ROADMAP_v1.0.0.md` 里的本机用户目录换成 `~/`；远程已有的 `d0896b7` 不改；改写前完整备份到 `~/Backups/` | 公开仓库不应暴露工作邮箱和本机账户名；发布不可撤回，本地改写可以从备份恢复 |
| 2026-12-20 | **安全红线**（开发环境可能受终端安全监控（EDR））写入 `CLAUDE.md` 顶部、ROADMAP、DESIGN：不做攻击载荷测试 / 探测 / 渗透式自测；测试只用无害示例（`example.com`、RFC 5737 文档地址 `192.0.2.x`、mock 的 DNS 结果）；会打开或连接本机端口的测试（带调试端口的无头 Chromium、假监听程序、`scripts/launch_chrome.sh`）标记 `local_port`，只在 GitHub Actions 里跑（`LANDED_LOCAL_PORT_TESTS=1`），本机 `uv run pytest` 时跳过，conftest 在本机连回环地址也拦截；gitleaks 移出 pre-commit 和 `scripts/ci_local.sh`，只在 CI 跑；`security-reviewer` 只读代码、无 Bash | 一次安全审查在 `/tmp` 写 probe 脚本、把 SSRF/XSS 载荷传给 URL 校验函数，触发了安全告警 |
| 2026-12-20 | 安全红线收尾：`chore/security-redline-clean` 把红线改动合成一个干净提交（旧提交 `a9d0e83` 不进入新分支，`develop` 历史不改写），加「SOC-safe 开发习惯」附录和 `scripts/hooks/soc_guard.py`（PreToolUse，匹配规则分段存放）；本仓库 git 身份改为 `AIR-668` + noreply 邮箱；远程旧分支 `chore/security-redline` 已删除 | 你的决定：不 force push、不改写历史，措辞靠新提交覆盖 |
| 2026-12-20 | **v1.0 范围收敛**：只保留搜索岗位、整理信息、生成申请材料、追踪申请状态四个核心流程；`/apply` 和每日定时任务挪到 v1.x，默认关闭（`LANDED_ENABLE_V1X`），代码保留，测试只在 CI 跑，只在个人电脑上开发；v1.0.0 发布后到 v1.1 之前冻结新功能，只修 bug（ROADMAP 第 7 部分） | 你的要求：先把核心流程打磨好再扩展 |
| 2026-12-20 | **回到 Git Flow 的 `release/vX.Y.Z`**：rc.2 起候选版本打在 `release/v1.0.0`（取代 `version/v1`）；rc.1 标签只在本地、从未推送，已在本地删除 | 你的要求：按 Git Flow 开 `release/v1.0.0` 分支 |
| 2026-12-20 | 会启动真实浏览器的测试（`browser`、`pdf`、`e2e`）和 v1.x 测试一样只在 GitHub Actions 里跑（`LANDED_BROWSER_TESTS=1`）；本机 `uv run pytest -q` 跳过它们 | 你的要求：不在本机运行端口和浏览器类测试 |
| 2026-12-20 | 支持 Windows：部署手册提供 PowerShell 写法，代码修好只支持 Unix 的地方（文件锁、`dir_fd`、文件被占用、保留设备名、UTF-8 输出、hook 编码、tzdata）；`/apply` 和定时任务仍只支持 macOS（v1.x） | 你要在 Mac 和 Windows 上都试用 rc.2 |

## 需要我手动做

1. **测试 `release/v1.0.0` 上的 `v1.0.0-rc.2`，没问题再告诉我「OK」**：按 `docs/DEPLOY_GUIDE.md` 部署，按 `docs/RC2_TEST_CHECKLIST.md` 在 Mac 和 Windows 上逐项试用并填「实际结果」。我只推送 `develop`、`release/v1.0.0` 和 rc 标签，`main` 和正式 tag 都不动。你说 OK 后，我在 `release/v1.0.0` 上把版本改成 `1.0.0`，用 `--no-ff` 合入 `main`，在合并提交上打 `v1.0.0`，再合回 `develop`，然后推送 `main` 和 `v1.0.0`。GitHub Release 需要 `gh`（见 #2），没有 `gh` 时在网页上「Releases → Draft a new release」选 `v1.0.0`，正文贴 `CHANGELOG.md` 的 `[1.0.0]`。
2. **安装 Homebrew 依赖**：`brew install gh pango`（gh：PR / 分支保护 / Release；pango：WeasyPrint 渲染，未安装时自动用 Chromium 渲染）。按「安全红线」，gitleaks 只在 GitHub Actions 里运行，本机不运行；我之前装在 `~/.local/bin/gitleaks` 的那份不再使用，你可以自己删掉。

3. **在 Obsidian 里看一眼示例 vault**：用 Obsidian 打开 `vault/`（`bash scripts/setup.sh` 已生成），在「设置 → 第三方插件」安装并启用 Dataview、Kanban、Tasks，在「外观 → CSS 代码片段」启用 `landed`；打开 `00_Dashboard/🎯 求职总控台.md` 确认 KPI 卡片和表格正常显示（我无法操作 Obsidian 图形界面）。另外请逐项确认下面这些（`docs/assets/` 里的 PNG 只是静态预览，不是 Obsidian 实际截图）：
   - 「设置 → 外观」里关掉「显示行内标题」，否则总控台和晨报的标题会重复一次（Obsidian 文档没写这个设置在配置文件里的键名，所以模板没替你关）；
   - 总控台和晨报顶部的属性（Properties）区块已经被 CSS 隐藏；
   - 「设置 → 社区插件 → Dataview」里打开「Enable JavaScript Queries」，总控台的表格才能显示，表格里的链接可以点；
   - 总控台「今日待办」和「待人工确认」两个 Tasks 查询能列出任务，在查询结果里直接勾选可以生效；
   - 投递进度看板：Rejected / Ghosted 两列默认折叠，卡片上的日期标签显示正常，第一列是「ℹ️ 只读看板」；
   - 默认主题和 Minimal 主题、浅色和深色各看一次；
   - 截 3 张真实截图（总控台、看板、晨报）发给我，替换 README 里的静态预览；
   - 晨报里的表格在「阅读视图」和「实时预览」里都正常（表格设成了可横向滚动的块）；手机上在表格里左右滑动是滚动表格，而不是打开侧边栏；倒计时那一格是粗体；
   - 看板上已经过去的日期（例如面试已过的卡片）是不是被标成了逾期样式；
   - `vault/.landed/board/backup/` 里的备份不会出现在 Tasks、Dataview 和看板里；
   - 「待人工确认」查询的 `sort by path reverse`（最新的晨报在前）在你安装的 Tasks 版本里有效；在总控台勾选后，晨报标题里的「（N）」会不会跟着变；
   - 默认主题里 `warning` 和 `question` 两种提示框颜色相同，只靠图标和标题区分，看看是否容易分清。
   - Stage 9 走查补充：Kanban 插件（2.0.51）里卡片的换行（`<br>`）、日期和折叠列显示正常；Tasks 的 `%% task %%` 注释不显示，提示框（callout）里的任务能直接勾选；表格里带 `\|` 的 wikilink 能点开；公司笔记里的 Dataview 能列出这家公司的所有岗位；`landed` 代码片段在深色模式下文字对比度够；笔记里的 `obsidian://` 链接能打开。
4. **（v1.x，现在不用做）试跑一次每日任务**：`bash scripts/run_daily.sh`（需已登录 Claude Code）。确认 `/morning-brief` 在 `--restricted` 模式下能加载项目命令；若不能，把日志 `logs/daily/<日期>.log` 发给我（日志已脱敏）。
5. **连接你自己的 Gmail（只读）**，详细步骤见 `docs/DEPLOY_GUIDE.md`「附录 B 配置凭证」：
   ① 在 Google Cloud 创建项目并启用 Gmail API；② OAuth 同意屏幕选「外部」并保持「测试」状态，把**你自己的求职 Gmail 账号**加为测试用户，范围只勾 `gmail.readonly`；③ 创建「桌面应用」OAuth 客户端，下载 JSON，改名为 `credentials.json` 放进仓库根目录；④ 在你自己的终端运行 `uv run landed setup gmail`，用这个账号登录；⑤ 终端会显示打码后的授权账号（如 `al…ex@example.com`），确认无误后运行 `uv run landed gmail sync --dry-run`。测试状态的应用刷新令牌 7 天过期，过期后重新运行 `uv run landed setup gmail`。
6. **Google Calendar / Drive**：你已经确认可以接入，而且只用只读权限。v1.0 没有实现（ROADMAP / DESIGN 里没有这两项），已列进 `docs/ROADMAP_v1.1.0.md`：Calendar 用 `calendar.readonly`（读面试日程，给 `/prep` 填日期和倒计时），Drive 用 `drive.readonly` 或只能访问本应用文件的 `drive.file`。接入时要在同一个 Google Cloud 项目里启用对应的 API，并重新授权一次。**任何写权限（例如自动建日历事件）都要你另外明确同意才会加。**
7. **（建议）收紧 `.claude/settings.json` 的预批准规则**：权限设置由你决定，我没有改。Stage 9 安全审计建议：
   - `Bash(pre-commit:*)` 只保留 `pre-commit run --all-files`；
   - `git fetch / pull / push` 只预批准 `origin`，其余改为每次询问；
   - 去掉 `Bash(git checkout:*)`；
   - `gh api` / `gh pr` / `gh issue` 改为每次询问；
   - `uv sync` 只预批准 `uv sync --frozen`，`uv lock` 改为询问；
   - `.claude/commands/setup-check.md` 里不带路径的 `Read` 改成只读 `./vault/**` 和 `./docs/**`。
8. **（建议）固定 MCP 版本**：配置 `.mcp.json` 时，把 `.mcp.json.example` 里的 `tavily-mcp` / `exa-mcp-server` 写成具体版本（例如 `tavily-mcp@<版本号>`），避免每次自动拉最新版。
9. **GitHub 分支保护**：没有 `gh` 时，在「Settings → Branches」给 `main`、`develop` 和规则 `release/*`、`version/*` 加保护（禁止强推、禁止删除，必需检查选 CI 的 `lint-type-test` 和 `secrets`）。装好 `gh` 后，`bash scripts/publish_to_github.sh` 会替你设置 `main` 和 `develop`。

## 待凭证验证

> 密钥文件放在仓库外并以 `.env` 结尾（例：`~/secrets/landed.env`），用 `LANDED_ENV_FILE=<文件> uv run landed …` 交给 CLI 读取；guard hook 禁止 Agent 直接读它。

| # | 功能 | 需要的凭证 | 验证命令 | 状态 |
| :--- | :--- | :--- | :--- | :--- |
| 1 | OpenAI 岗位评分（`/scout --backend openai`） | `OPENAI_API_KEY` | `LANDED_ENV_FILE=<密钥文件> uv run landed --json scout run --limit 5 --backend openai` | ✅ 2026-12-19 真实运行（临时 vault）：1 次调用 `gpt-6-luna`，8,697 / 1,919 tokens，$0.0018，已记入 `llm_usage`；5 个岗位评出 B 2 · C 3，2 篇笔记入库 |
| 2 | 真实招聘网站抓取（python-jobspy） | 无（遵守各站服务条款） | 同上 | 🟡 LinkedIn ✅（5 条，字段完整）；`--limit 5` 只跑了 1 次查询，Indeed / Google 待你首次正式运行 `landed scout run` 时确认 |
| 3 | Gmail 只读同步（`/sync-gmail`） | `credentials.json`（Google Cloud Desktop OAuth Client，只勾 `gmail.readonly`） | `uv run landed setup gmail` → `uv run landed gmail sync --days 14 --dry-run` → 核对后去掉 `--dry-run` | ⏳ 未提供凭证；离线 fixture 全部通过（12 封假邮件覆盖每个分类）。步骤见 `docs/USER_GUIDE.md`「Gmail 授权」 |
| 4 | 面经搜索（`/prep`：Tavily / Exa + crawl4ai 抓取） | `TAVILY_API_KEY` 或 `EXA_API_KEY`（写进同一个密钥文件） | `LANDED_ENV_FILE=<密钥文件> uv run landed --json prep run <job_id> --stage Screen`（一键：搜索 → 抓取 → 汇总 → 备战手册） | ⏳ 未提供密钥；离线 fixture 与 MockTransport 全部通过。没有密钥时 `/prep` 只用 STAR 映射和用户自己的资料 |
| 5 | 半自动投递（`/apply`：真实招聘网站 + 你自己的 Chrome） | 无密钥；需要 `bash scripts/launch_chrome.sh` 打开专用 Chrome 并登录招聘网站 | `uv run landed --json apply preflight <job_id>` → `apply start` → 你核对表单后说「提交」 | ⏳ 只在本地 fixture 表单上验证；真实网站的表单结构、验证码、登录墙待你第一次投递时确认 |
| 6 | 通知渠道（飞书 / Slack / Discord / Telegram） | 对应的 webhook / bot token | `LANDED_ENV_FILE=<密钥文件> uv run landed notify test --channel slack` | ⏳ 未提供；macOS 系统通知不需要密钥。测试全部用 MockTransport |
| 7 | 每日定时晨报（launchd） | 无（需已登录 Claude Code） | `uv run landed schedule install --time 08:00` → 第二天 `uv run landed schedule status` | ⏳ 安装/卸载只在假 launchctl 上测试过；我没有在你的系统里安装 LaunchAgent |

## 已知问题

| # | 问题 | 影响 | 降级方案 | Issue |
| :--- | :--- | :--- | :--- | :--- |
| 1 | 无法推送到 GitHub（403） | 无 PR、无远程 CI、无分支保护、无 Release | ✅ 2026-12-20 已解决：你修好了推送权限，远程改为 `AIR-668/AiRtoy01_LandedAgent`；合并门禁仍是本地 `scripts/ci_worktree.sh`（CI 在 GitHub 上随推送运行） | — |
| 2 | fact_audit 的已知边界：母版里没有的小写普通词、与日常词同形的品牌名只给 warning；「计数名词」按词重叠判断；派生比例（如 4200→18000 写成「4×」）会被接受 | 极少数措辞需人工判断 | `/tailor` 把每条 warning 交给只读 `resume-auditor` 复审 | — |
| 3 | guard hook 对 Bash 修改母版是「绊线」而非沙箱（glob、编码路径可绕过） | 恶意脚本理论上可改母版 | 文件工具完全禁止 + CLI 拒绝写 `01_Profile_Base/`；`/tailor` 只预批准 `Edit(./vault/.landed/tailored/**)` | — |
| 4 | `-category:promotions` 查询词与 `CATEGORY_PROMOTIONS` 标签名来自 Gmail 公开文档惯例，未在本地库源码中核实 | 推广邮件可能未被排除（只会多扫描，不会改错状态） | 真实同步时核对 `gmail status` / 扫描数 | — |
| 5 | Testing 状态的 OAuth 应用刷新令牌 7 天过期 | 每周需重新授权 | `landed gmail status` 提示；见 USER_GUIDE「Gmail 授权」 | — |
| 6 | 项目 `.claude/settings.json` 仍预批准 `Bash(uv run landed:*)`，交互使用时大部分 `landed` 子命令不弹窗 | 网页 / 邮件里的提示注入理论上能诱导执行未经确认的只读或写 vault 的命令 | `Bash(uv:*)` 已收窄（见关键决策）；`apply` 相关命令一律由 guard hook 弹窗确认；无人值守运行用独立的 `headless.settings.json`（只读白名单 + 显式禁止 apply / intel） | — |
| 7 | Stage 8 开发在跑审查探针时向 `hooks.slack.com` 发出过 1 次真实 HTTPS POST（探针里的假 webhook，返回 404 `no_team`，没有任何数据送达） | 无（不是测试代码；测试全部注入 MockTransport） | 之后只运行读过且使用 MockTransport / 假 launchctl 的探针；审查任务的提示里明确禁止真实请求 | — |
| 8 | `schemas.clean_company_name` / `vault_io.filename_part` 保留反引号和 `%`，来自招聘网站的公司名可能把行内代码带进文件名和 wikilink | Obsidian 里显示为代码样式（Dataview `$=` 理论上可执行） | ✅ Stage 6 已修复：`clean_company_name` 去掉反引号、`%` 和不可见字符，`prep build --company` 和 `vault new-job` 都有测试 | — |
| 9 | guard hook 对 `apply submit` 的确认是「绊线」：先用 Write 写一个脚本再运行、或用解释器拼接字符串（`'sub'+'mit'`、`importlib`）能绕过 hook 的确认 | 只有在 `bypassPermissions` / `acceptEdits` 这类不弹窗的模式下，才可能不经你确认就提交 | 这些命令都不在预批准列表里，默认模式会正常弹出权限确认；`apply submit` 还要求 30 分钟内一次性的 nonce；USER_GUIDE 提醒用 `/apply` 时不要开启跳过权限的模式；Stage 9 评估「nonce 只显示给人、由你输入」 | — |
| 10 | `logging_setup.redact` 认不出 7 位本地电话、SSN 和即时通讯账号 | 日志里理论上可能留下这类个人信息（`/prep` 自己会丢掉含这些内容的行，备战手册不受影响） | ✅ Stage 9 已修复：`redact` 认出 `555-0123` / `555 0123` 这类 7 位本地号码（`<phone>`）、美国 SSN（`<ssn>`，跳过从不发放的 000 / 666 / 9xx 开头）、微信 `wxid_…` 和「微信：xxx」、「QQ：12345678」、「Telegram / TG：@handle」和 `t.me/…` 链接（`<handle>`，保留前面的标签）；日期、时间、ISO 周、职位编号、金额、薪资区间、版本号、百分比、路径都有反例测试；3+4 位数字只有读起来像区间（第二组不以 0 开头且比第一组大），并且后面跟单位（`300-5000元`、`800-1500 美元`、`per month`、`bytes`、`employees`、紧挨着的 `万` `千` `人`）或前面是薪资 / 预算词（「月薪 800-1500」「salary: 300-5000」）时才不当成电话，「Phone: 555-0123 Hours」「Call 555-0123 K. Lee」「电话 555-0123 万先生」「Apple Pay: 555-0123」这类联系方式行照样替换；所有新模式都是线性时间（5 万字符的恶意空白有测试）。剩余边界：`redact` 既用于日志，也用于 `/prep` 判断一行网页内容是否含个人信息（`prep_builder._personal`，另加 `_PII_LINE`），含个人信息的行不进备战手册。(1) 既没有单位也没有薪资词的 3+4 位区间（如「范围 300-5000」）仍会被替换成 `<phone>`，在 `/prep` 里这一行会被当成个人信息丢掉（`_PII_LINE` 本来就会丢掉任何 `123-4567` 形式的行，包括「月薪 800-1500」）。(2) 反过来，第二组比第一组大、又正好紧挨货币或单位词、或跟在薪资词后面的真实 7 位号码不会被 `redact` 替换：日志里会留下；`/prep` 里短横线形式多数仍被 `_PII_LINE` 认出（「salary: 555-2345」「555-2345 per call」），但紧挨汉字单位的「555-2345元」和空格形式的「salary: 555 2345」两边都认不出，这一行可能进入备战手册 | — |
| 11 | Stage 8B 开发做演示时，临时 vault 里放了示例的 `Job_Preferences.md`，`brief run` 没加 `--skip-scout`，于是真实抓取了一次公开招聘网站（LinkedIn 返回 429）。用的是虚构的示例偏好，没有发出任何个人数据 | 无（是演示，不是测试；测试全部注入假的 runner） | 审查和演示一律加 `--skip-gmail --skip-scout`；USER_GUIDE 写明：vault 里有 `Job_Preferences.md` 时，`brief run` 会联网抓取 | — |
| 12 | 新建岗位笔记时，招聘网站上的岗位名原样写进笔记的 H1（`vault_io.py`，Stage 2 起就是这样），HTML 和 Dataview 行内查询（`` `= …` ``）会在 Obsidian 里生效 | 恶意招聘页理论上能在你的岗位笔记里显示 HTML 或跑一条 Dataview 查询（Dataview 默认不开 JS） | ✅ Stage 9 已修复：新笔记的 H1 由 `vault_io.job_heading` 生成，岗位名和公司名走与看板 / 晨报相同的 `safe_label`（`[[`、`]]`、`\|`、`$=`、反引号、`#tag`、`<img>`、`%%` 都换成不生效的同形字符），`clean_company_name` 之后公司名里还可能留下 `$` `=` `{}` `~`，有这些字符时 H1 只写纯文本、不写 wikilink；公司笔记的 H1 同样处理。已有笔记的 H1 不改写（`set_status` 等只改时间线） | — |
| 13 | `gmail_client.py`、`scout.py`、`scraper_jobs.py` 的修复提示里还提到 `tests/fixtures` | 用户可能看到开发用的离线数据路径 | ✅ Stage 9 已修复：三处提示改成用户真正要做的事（`landed gmail sync --dry-run`、`landed setup gmail`、`uv sync --extra scout`、`landed scout run --dry-run`、检查 `Job_Preferences.md`）；`tests/test_errors.py` 新增一条测试扫描 `src/landed_agent/` 所有模块的字符串常量（文档字符串除外），出现 `tests/fixtures` 就失败 | — |
| 14 | `/prep` 抓取网页时，crawl4ai 检查 robots.txt 的请求和网页的重定向不经过 `request_guard` | 恶意页面理论上能让程序向本机或内网地址发一次 GET（拿不到返回内容） | robots.txt ✅ Stage 9 已修复：Landed 自己读 robots.txt（`scraper_intel.RobotsPolicy`：httpx、不跟随重定向、不读代理环境变量，每一跳都过 `check_url` 并检查解析出的地址；只跟随同一主机的 https 跳转，最多 5 次；只要不压缩的内容（`Accept-Encoding: identity`，压缩后发来的直接跳过，不解压），最多读 512 KiB 原始字节；整个站点的检查连同跳转有 5 秒的期限（连接、等回应头、每读一块各最多用剩余时间的三分之一，回应头到了和每读一块后都再看一次时间，所以对方故意拖延时最多约 6.7 秒就停）；401 / 403 / 5xx / 超时 / 连不上 / 跳到别处 / 跳转地址格式不对都只跳过这个页面并写明原因，不会让整批抓取失败），crawl4ai 自己的检查关掉（`check_robots_txt=False`）。有意比 RFC 9309 严格：RFC 把所有 4xx 都当成「没有 robots.txt、全部允许」，Landed 把 401 / 403（网站明确拒绝读取）当成不允许。**仍然存在**：浏览器里网页本身的重定向跳转（第一跳之后）不经过 Playwright 的 route，Landed 只能事后按最终地址丢弃内容，所以公开页面跳到本机 / 内网地址时，浏览器仍会发出一次拿不到内容的 GET。Playwright 1.66.1 / crawl4ai 0.9.6 没有能在浏览器里拦下后续跳转的小改法（`route.fetch(max_redirects=0)` 会把所有页面请求改走 Playwright 自己的 HTTP 客户端，且不能把 http 跳转改成 https 重新请求），分析见 LIBRARY_APIS §3 | — |
| 15 | （已接受的风险）项目预批准了 `uv run pytest`。如果先用 Write 往 `tests/` 写一个文件，再运行 pytest，就能执行任意 Python 代码，包括驱动浏览器或调用提交函数 | 只有 CLAUDE.md §6.7 的规则在约束（不写、不运行驱动浏览器或提交的代码）；默认权限模式下 Write 会先弹窗问你 | 用 `/apply` 时不要开启 `acceptEdits` 或跳过权限的模式；USER_GUIDE 写明这一点 | — |
| 16 | （已接受的风险）`APPLY_MODE=auto` 时，可以不经你逐次确认就提交 | 设计如此：只能在你自己的密钥 / `.env` 文件里打开（Agent 不能写 `.env`），表单里只要有没人确认过的回答就不会自动提交，也从不自动提交开放式回答 | 默认是 `assist`；USER_GUIDE 说明 auto 模式的边界 | — |
| 17 | （已接受的风险）`apply submit` / `apply resolve` 的权限弹窗只有在你读过聊天里的完整审核内容后才有保护作用 | 习惯性点「允许」会让确认失去意义 | `/apply` 每次都把公司、岗位、网站、简历文件和每条回答完整列出来，弹窗的说明写清这一步会做什么 | — |
| 18 | 求职 Chrome 永远确认不了是不是「我们的」：`verify_profile` 和 `launch_chrome.sh` 读 `<CHROME_PROFILE_DIR>/DevToolsActivePort`，但 Chrome 只在 `--remote-debugging-port=0` 时写这个文件（已在 Chromium 源码中核实，LIBRARY_APIS §19），固定端口 9222 时从来不写 | `chrome status` 总是 `ours: null`，每次 `apply preflight` 都有 `chrome_profile` 警告；端口上换成别的浏览器时 `ours: false` 也不会触发 | ✅ Stage 9 已修复：保留固定端口（端口 0 会让 Chrome 进入自动化模式，招聘网站能看到 `navigator.webdriver`），改为用 `lsof` + `ps`（Linux 读 `/proc/<pid>/cmdline`；`ps` 用 UTF-8 locale，中文路径不会被转义）查看占用端口的进程，要求它带 `--user-data-dir=<求职用户目录>`（绝对路径）和这个调试端口。无法确认（看不到进程：别的用户或 root 的程序，或没有 `lsof`）时一律拒绝：preflight 报错、不填表，`chrome launch` 和脚本不复用，`apply submit` 连接前再查一次。CLI 和脚本规则一致，并有测试（单元测试用注入的探针；另有两条测试用真实的 `lsof` / `ps`：一个本地假端点，和测试用 Chromium） | — |
| 19 | 邮件分类的剩余边界（v1.1）：有些拒信（例如「the offer went to a teammate」）也会显示「看起来和 Offer 有关」并附带 Offer 命令；少数拒信（「the offer went to someone internally」）没有命中规则，进「待人工确认」的「其他」；不提「你」的真 Offer 也要你确认 | 不会改错状态（Offer 从不自动设置），只是确认时要看一眼邮件 | 提示写明「也可能是 Offer 给了别人」；USER_GUIDE 说明 Offer 一律由你确认 | — |
| 20 | 事实审计的剩余边界：数字后面 4 个词以上的「plus」（「1.2B events per day plus」）不提示；「north of」「in excess of」「upwards of」「beyond」只按生词给警告，没有当成上下限 | 极少见的写法可能夸大数字 | `resume-auditor` 复审所有警告；v1.1 把这些词加成上下限 | — |
| 21 | 浏览器里网页自身的后续重定向不经过 Playwright route（见 #14） | 公开页面跳到本机 / 内网地址时，浏览器仍会发出一次拿不到内容的 GET | Landed 按最终地址丢弃内容；v1.1 评估在 crawl4ai 之外自己控制跳转 | — |
| 22 | 电话面试邀请和拒信 / Offer 同时出现时的识别边界：「When / Once … we'll invite you to a phone screen」「…if the role interests you」、同一句里前面有否定，仍按纯拒信处理（与改动前相同）；非英文的引用头（「a écrit :」「写道：」）不会被截掉；Offer 邮件里顺带邀请和福利团队通电话会变成规则冲突 | 少数混合邮件可能被当成拒信；后几种只是多一条待人工确认 | 晨报里的拒信可以用 `vault set-status --force` 手动纠正；v1.0.1 扩充识别 | — |
| 23 | 证据充分但状态机不允许的变化（例：Discovered 的岗位收到投递确认）在 `blocked` 里给的是 `landed vault set-status --force <id> <状态>`，状态是占位符；同类的待人工确认项给的是合法的补记步骤 | 两处建议写法不一致 | 照待人工确认项的补记步骤操作；v1.0.1 统一 | — |
| 24 | `gmail sync --dry-run` 本次没有新的待确认邮件、但今天晨报里还有时，会打印「! 0 封邮件待你确认」；写入待确认项后结尾总有一条通用的 `landed vault set-status <job_id> <状态>` 下一步，即使每一项都有自己的命令 | 提示措辞容易误解 | 以每一项自己的「确认后」为准；v1.0.1 改措辞 | — |
| 25 | 回复标题「Re: Invitation to a phone interview」配拒信是规则冲突（原有规则会读标题），「Re: Invitation to a phone screen」配拒信按拒信处理 | 两种写法结果不同（都不会改错状态） | 冲突项看过邮件后手动改；v1.0.1 统一只看正文 | — |

---

## ToDo 追踪（复制自 ROADMAP 第 4 部分）

### Stage 0：项目启动、调研与规范落地
- [x] 先检查现状：`git status`、`git log`、`ls -R docs`、`git remote -v`。仓库已有 `LICENSE` 和 `docs/`（含本文件与 `DESIGN.md`）；保留已有内容，不要覆盖
- [x] 通读 `docs/DESIGN.md` 与本文件，在对话里输出一页「理解确认」（模块清单、数据流、风险点），**然后直接继续，不等我回复**
- [x] 检查环境：`git`、`gh`（已登录）、`uv`、Python ≥ 3.11、Chrome、Obsidian、WeasyPrint 系统依赖（macOS：`brew install pango`）；缺的能自动装就装（uv、Python 依赖），需要 Homebrew/系统安装的列入 PROGRESS.md「需要我手动做」
- [x] 补齐：`NOTICE`、`README.md`（占位简介）、`.gitignore`（`vault/`、`.env`、`.mcp.json`、`credentials.json`、`token.json`、`*.db`、`.venv/`、`__pycache__/`、`.DS_Store`）、`.editorconfig`
- [x] ⚠️（本地已完成，推送 403 → 见「需要我手动做」#1）在 main 上做初始化提交 `chore(repo): initialize repository scaffold`（含 docs/ 两份文档）并 push；然后创建并 push `develop`、`test`。此后不再直接提交 main
- [x] ⚠️（无 gh 且无写权限 → 已写入 `scripts/publish_to_github.sh` 与「需要我手动做」#1）用 `gh api` 为 main、develop 设置分支保护（要求 PR + CI 通过、禁止 force push）；若权限不足，把操作步骤写入 PROGRESS.md「需要我手动做」，继续
- [x] `.github/`：`pull_request_template.md`（含「截图」一栏）、`ISSUE_TEMPLATE/`（bug / feature / ux-feedback）、`CODEOWNERS`（`@AIR-668`）
- [x] `docs/CONTRIBUTING.md`：写入第 1 部分规范
- [x] `docs/PROGRESS.md`（复制本文件所有 Stage ToDo 作为追踪表，另设「待凭证验证」「已知问题」「需要我手动做」三个区块）和 `CHANGELOG.md`
- [x] 创建 `.claude/agents/` 下 7 个开发 subagent（见 0.2，写清 description、tools、model、工作守则）
- [x] `CLAUDE.md` v0：项目简介、目录约定、Git 规范摘要、「只有主会话做 git 操作」「测试不联网」「简历零编造」、常用命令；之后每个 Stage 增量更新
- [x] `.claude/settings.json`：命令白名单（`uv`、`pytest`、`ruff`、`mypy`、`git` 常用子命令、`gh api`、`bash scripts/*`），PreToolUse hook 禁止读写 `.env`/`credentials.json`/`token.json` 内容、禁止 `git push --force`、禁止在 main/develop 上直接 commit
- [x] `.env.example` 初版 + 在对话中列出第 3 部分「凭证清单」（一次性）
- [x] 派 `repo-researcher` 完成第 2 部分调研，产出 `docs/REFERENCES.md`（每项：是否存在、URL、License、Star、最近更新、可借用点、借用方式：依赖 / 拷贝并注明 / 仅借鉴思路）
- [x] 派 `ui-ux-designer` 产出 `docs/DESIGN_SYSTEM.md`（见第 6 部分）：品牌色、语义色（每个 status 一种颜色，Obsidian / Excel / 终端 / 简历通用）、字体层级、间距、图标与 emoji 用法、文案语气、深浅色模式
- [x] ADR：`docs/adr/0001-obsidian-as-ssot.md`、`0002-python-cli-plus-claude-commands.md`、`0003-gmail-readonly-python-client.md`（Python 只读客户端为主、MCP 可选：无头定时更稳定、可本地预过滤省 Token）、`0004-design-system.md`

**验收**：main/develop/test 在远程存在；`docs/REFERENCES.md` 每项都有许可证结论；`.claude/agents/` 7 个文件；`DESIGN_SYSTEM.md` 完成。

### Stage 1：工程地基（依赖、配置、CLI、CI、防泄露、Vault 模板）

**分支**：`feature/project-scaffold`、`feature/vault-template`、`feature/ci-and-hooks`
- [x] `pyproject.toml`（uv，`version = "1.0.0a0"`）：运行依赖 `pydantic`、`pydantic-settings`、`typer`、`rich`、`python-frontmatter`、`jinja2`、`openpyxl`、`pypdf`、`tenacity`、`httpx`；可选依赖组 `[scout]`、`[resume]`（weasyprint）、`[intel]`（crawl4ai）、`[apply]`（browser-use、playwright）、`[gmail]`、`[llm]`（openai）、`[all]`；开发组 `ruff`、`mypy`、`pytest`、`pytest-cov`、`pre-commit`
- [x] `config.py`：`pydantic-settings` 读 `.env`，统一管理 vault 路径与子目录、DB 路径、CDP 端口、预算；`landed config show`（密钥打码显示）
- [x] `cli.py`：`typer` 主入口 `landed`，按模块注册子命令组；`[project.scripts] landed = "landed_agent.cli:app"`；全局 `--json`、`--verbose`；终端样式遵循 DESIGN_SYSTEM（`rich` 表格、状态色、进度条、清晰的成功/警告/错误样式）
- [x] 错误体验：所有异常转为友好提示——**说明发生了什么、为什么、下一步怎么做**（例如「未找到 Gmail 授权文件 → 请按 USER_GUIDE 第 4 节创建，或运行 `landed setup gmail`」），不把 Python traceback 直接丢给用户（`--verbose` 时才显示）
- [x] `llm.py`：OpenAI 封装 + token/费用记账 + 每日预算护栏（未配置 Key 时优雅降级，返回明确错误码）
- [x] `logging_setup.py`：统一日志格式，PII 脱敏过滤器（邮箱、手机号、Key 正则）
- [x] `vault_template/`：完整目录（00–05、99），`01_Profile_Base/` 三个 `.example` 文件、`STAR_Stories/STAR_Template.md`、`02_Jobs/_Job_Template.md`；`.obsidian/` 预置推荐插件清单（dataview、obsidian-kanban、obsidian-tasks-plugin）、`appearance.json` 与 CSS snippet 占位（Stage 8 精修）。示例数据用一位明显虚构的候选人，内容完整真实可信，方便我第一眼就看懂怎么填
- [x] `scripts/setup.sh`：检查/安装 uv → `uv sync --all-extras` → `uv run playwright install chromium` → `vault_template/` 复制为 `vault/`（**不覆盖已有文件**）→ `.env.example` 复制为 `.env`（不存在时）→ 安装 pre-commit；`set -euo pipefail`，可重复执行，每步彩色输出 ✓/✗ 与修复提示
- [x] `.pre-commit-config.yaml`：ruff、ruff-format、`gitleaks`、本地 hook `scripts/check_privacy.py`（阻断暂存区中的 `vault/` 路径、真实邮箱/手机号正则、`sk-` 等 Key 特征；对 `vault_template/` 中明显虚构的示例数据设白名单）
- [x] `.github/workflows/ci.yml`：push/PR 到 develop、main 时跑 ruff、mypy、pytest（Python 3.11 / 3.12）和 gitleaks
- [x] 单测：config、隐私检查（正反例）、预算护栏（mock）、CLI 错误提示

**验收**（✅ 2026-12-19：本地 clone `develop` → setup.sh 全绿、`landed --help`、453 passed；暂存含假 Key 文件被 Landed privacy gate 阻断；CI 以 `scripts/ci_worktree.sh` 本地等价执行，GitHub Actions 待推送后运行）：全新 clone 后 `bash scripts/setup.sh && uv run landed --help && uv run pytest` 全部通过；CI 绿灯；暂存含假 Key 的文件时 commit 被阻断。

### Stage 2：数据层（Vault 读写、去重库、Excel 导出）

**分支**：`feature/vault-io`、`feature/dedup-store`、`feature/excel-exporter`
- [x] `schemas.py`：`JobNote` pydantic 模型严格对应 DESIGN 中的 Frontmatter（`status`、`tier` 用枚举；日期用 `date`；`company` 支持 `[[Wikilink]]`）、`CompanyNote`、`InterviewPrep`
- [x] `vault_io.py`：读取/校验/写回 Frontmatter（**原子写入**：临时文件 + `os.replace`；保留正文和字段顺序）、`append_timeline(note, section, entry)`（按日期倒序、幂等）、`find_job`、`list_jobs(filter)`、`create_job_note`（文件名 `YYYY-MM-DD_Company_Role.md`，清洗非法字符）
- [x] 状态机：只允许合法流转（`Discovered→Tailored→Applied→OA/Screen→Onsite→Offer/Rejected`，任意状态可→`Ghosted`/`Rejected`），非法流转报错；每次流转自动写时间线
- [x] `dedup_store.py`：SQLite（`vault/.landed/landed.db`），表 `jobs_seen`（规范化 URL 哈希、公司+标题指纹、首次发现时间、来源）、`status_history`、`llm_usage`、`processed_emails`；schema 版本迁移
- [x] `excel_exporter.py`：扫描 `02_Jobs/*.md` → `99_Attachments/Exports/tracker.xlsx`。视觉按 DESIGN_SYSTEM：表头样式、冻结首行、自动筛选、列宽自适应、状态色条件格式、匹配分数据条、截止日期临近高亮、可点击的投递链接；第二张 Sheet「漏斗统计」带图表。Excel 为**只读派生物**，绝不反向读取
- [x] CLI：`landed vault validate`、`landed vault new-job`、`landed vault set-status <job_id> <status> --note`、`landed export excel`
- [x] 单测（`tmp_path` 假 vault）：读写往返不丢字段、原子写入、时间线幂等、非法流转、URL 追踪参数去重、Excel 行数与着色
- [x] 更新 `CLAUDE.md`：Frontmatter Schema 与 CLI 用法

**验收**（✅ 2026-12-19：vault_io 97%、dedup_store 100%、excel_exporter 93%；示例 vault 6 个岗位导出 tracker.xlsx 正确；Dataview 查询语法经审查，Obsidian 内的实际显示列入「需要我手动做」#3）：三个模块覆盖率 ≥ 80%；3 条假岗位能导出正确 Excel，并在 Obsidian Dataview 中正常显示。

### Stage 3：简历引擎 + `/tailor`（双审防幻觉 + 单页 PDF）—— Milestone 1

**分支**：`feature/resume-engine`、`feature/resume-templates`、`feature/tailor-command`
- [x] 定义 `Master_Resume.md` 结构化格式（每段经历/项目/技能有稳定 ID，如 `exp.acme.2023`），解析为 **Fact Bank**（`facts.json`：ID、原文、其中的数字/日期/专有名词）
- [x] `ui-ux-designer` 主导简历模板：至少两套 —— `modern_clean`（默认，单栏、ATS 最友好）和 `compact_pro`（信息密度更高）。要求：专业字体搭配与清晰字号层级、对齐网格、合理留白、黑白打印效果良好、真实文本（无图片文字、无表格布局）、标准章节名。产出渲染截图对比，在 PR 中附图
- [x] `resume_engine.py`：`render(tailored_json, template) -> pdf`（Jinja2 + WeasyPrint）、`check_pages(pdf)`（pypdf，返回页数与溢出量）、`extract_text(pdf)`（验证 ATS 文本层可读、章节顺序正确）、`ats_report(jd, before, after)`（关键词覆盖率 Before→After，Markdown 表）
- [x] `fact_audit.py`（确定性校验，不依赖 LLM）：每条 bullet 必须带 `source_fact_ids`；所有数字、日期、公司名、职位名必须能在对应事实中找到；不通过时逐条列出违规
- [x] 产品 subagent `.claude/agents/resume-auditor.md`（**无写权限**，只读 JD、Fact Bank、草稿，输出：编造、夸大、关键词遗漏、可读性问题）
- [x] `.claude/commands/tailor.md` 流程：
  1. 读 `02_Jobs/<job_id>.md` 的 JD，提取硬技能关键词
  2. 从 Fact Bank 选最相关事实并改写措辞（只能改写，不能新增事实）→ `tailored.json`
  3. `landed resume audit --json` → `resume-auditor` 复审 → 不通过则修改，最多 3 轮
  4. `landed resume build --json` → 页数 > 1 时按优先级删减低权重 bullet / 微调间距后重编，最多 3 轮
  5. ATS 对比报告写入岗位笔记「匹配度诊断」；PDF 存 `99_Attachments/Resumes/`；状态 → `Tailored`；导出 Excel
- [x] CLI：`landed resume facts | audit | build | ats | preview`（`preview` 生成 PNG 预览方便看效果）
- [x] 单测：bullet 里写一个母版没有的数字 → audit 必须失败；超长内容 → 返回溢出；PDF 文本层能取到所有章节标题
- [x] 用示例虚构候选人完整跑一次 `/tailor`，PDF 预览图附在 PR 描述里

**验收**：假数据端到端跑通，单页 PDF、ATS 报告、笔记与 Excel 都更新；fact_audit 对编造内容 100% 拦截。

**结束动作**：合并 develop → 同步到 `test` 跑全量测试 → tag **`v1.0.0-alpha.1`** → 继续。

### Stage 4：`/scout` 岗位雷达（抓取、去重、评分、入库）

**分支**：`feature/job-scraper`、`feature/job-scoring`、`feature/scout-command`
- [x] 确认 `python-jobspy` 当前 API；`scraper_jobs.py`：读 `Job_Preferences.md`（关键词、城市、远程、发布时间窗口、站点、黑名单公司/关键词、薪资底线）→ 抓取 → 规范化为 `RawJob` → 去重 → JSON
- [x] 黑名单过滤（公司、外包关键词、职位级别）
- [x] 抓取护栏：每站点速率限制、重试、单站失败不影响其他站、可选代理；README 注明遵守平台服务条款
- [x] `scoring.py`：三维评分（技能匹配 / 签证友好度 / 薪资潜力）+ 总分 + tier（A/B/C/Skip），每项附一句理由；后端 `--backend openai`（批量、便宜模型、结构化 JSON 输出）或 `--backend claude`（输出待评分包，由 Claude Code 在命令里评分）。未配置 OpenAI 时自动用 claude 后端
- [x] A/B 级岗位自动创建 `02_Jobs/` 笔记（含清洗后的 JD 归档）并创建/更新 `03_Companies/<Company>.md` 双向链接
- [x] `.claude/commands/scout.md`：抓取 → 评分 → 入库 → 终端汇总（新增数、各 tier 数量、Top 5 卡片式展示）
- [x] CLI：`landed scout run [--dry-run] [--limit N]`、`landed scout score <raw.json> --backend ...`
- [x] 单测：录制的假 jobspy 数据（fixture）、去重、黑名单、tier、笔记生成；不联网
- [x] 若 `.env` 已有 Key：真实运行一次（`--limit 5`）；否则登记到「待凭证验证」

**验收**：`--dry-run` 用 fixture 输出正确；评分费用记入 `llm_usage`。

**Tag**：`v1.0.0-alpha.2` → 继续。

### Stage 5：`/sync-gmail` 邮件状态机

**分支**：`feature/gmail-client`、`feature/email-classifier`、`feature/sync-gmail-command`
- [x] `gmail_client.py`：OAuth 本地授权（`landed setup gmail` 引导命令，带清晰步骤提示）、token 刷新、只读检索（时间窗口 + `02_Jobs/` 公司域名/名称生成查询），只取必要字段（发件人、主题、日期、摘要片段、message_id、thread_id）
- [x] 本地规则预过滤（发件域名、ATS 平台域名 greenhouse/lever/workday/ashby 等、关键词），只把疑似求职邮件交给分类器
- [x] `email_classifier.py`：确认信 / OA 邀请 / 面试邀约 / 拒信 / 猎头直联 / 其他；抽取截止日期、平台、时长；规则优先，模糊时用 LLM；输出置信度
- [x] 匹配邮件到岗位（公司 + 职位 + thread_id），走状态机更新 `status`、`last_email_date`、`next_deadline`、`gmail_thread_id`、时间线；按 message_id 幂等
- [x] 无法匹配或低置信度的邮件写入当日 `05_Daily_Briefings/` 的「待人工确认」区块，不改状态
- [x] `.claude/commands/sync-gmail.md`：同步 → 更新笔记 → 导出 Excel → 对新的 OA/面试邀请**自动执行 `/prep`**
- [x] `.mcp.json.example`：可选的 Gmail MCP（只读）与 Tavily/Exa MCP 配置模板
- [x] 在 `docs/USER_GUIDE.md` 草稿中写好 Google Cloud 创建 Desktop OAuth Client 的分步说明（只勾 `gmail.readonly`）
- [x] 单测：假邮件 fixture 覆盖每个分类、日期抽取、幂等、无法匹配分支
- [x] `security-reviewer`：scope 只读、token 文件权限 600、日志不含正文

**验收**：fixture 全通过；若 `credentials.json` 已存在，真实同步过去 14 天并核对结果，否则登记「待凭证验证」。

**Tag**：`v1.0.0-alpha.3`（Milestone 2：同步 develop → test 跑全量）→ 继续。

### Stage 6：`/prep` 面经情报 + STAR 映射

**分支**：`feature/intel-scraper`、`feature/star-matching`、`feature/prep-command`（实际合并为一个分支 `feature/prep-command`：三部分共用 guard 和 CLI，分开合并会互相依赖）
- [x] `search_client.py`：Tavily/Exa 统一接口（Claude Code 中也可直接用对应 MCP）；查询组合「公司 + 岗位 + 面经 / interview questions / system design / OA」
- [x] `scraper_intel.py`：确认 `crawl4ai` 当前 API；抓取并清洗为 Markdown；7 天缓存；记录来源与抓取日期
- [x] STAR 故事结构化：解析 `STAR_Stories/*.md`（S/T/A/R + 标签 + 适用能力）
- [x] `star_matcher.py`：公司价值观（如 Amazon LP）↔ STAR 故事映射（关键词 + 可选 embedding），输出映射表和缺口（哪些价值观没有对应故事，并建议补写方向）
- [x] 产品 subagent `.claude/agents/intel-researcher.md`（只读 + 搜索/抓取 CLI；每条信息标注来源 URL 与时间，区分「多源印证」与「单一来源」）
- [x] `.claude/commands/prep.md`：搜索 → 抓取 → 汇总高频 Coding / System Design / BQ 题 → STAR 映射 → 生成 `04_Interviews/<date>_<Company>_<Stage>_Prep.md`（含 Tasks 插件格式的倒计时复习计划，视觉按 DESIGN_SYSTEM：callout 分区、清晰目录）→ 更新 `03_Companies/<Company>.md` → 回写岗位笔记 `prep_doc`
- [x] 单测：假网页清洗、缓存命中、STAR 映射与缺口

**验收**：fixture 下生成完整 prep 文档，所有结论带来源链接，在 Obsidian 中显示美观；有搜索 Key 时对一家真实公司跑一次。

**Tag**：`v1.0.0-beta.1` → 继续。

### Stage 7：`/apply` 半自动投递（browser-use + CDP + 防误提交）

**分支**：`feature/chrome-launcher`、`feature/auto-applier`、`feature/apply-command`（实际合并为一个分支 `feature/apply-command`：三部分共用 submit_guard 和 CLI）
- [x] `scripts/launch_chrome.sh`：独立 `--user-data-dir="$HOME/.landed-agent-chrome-profile"`、`--remote-debugging-port=9222`、只监听 127.0.0.1；检测端口占用；自动探测 macOS Chrome 路径
- [x] 确认 `browser-use` 当前 CDP 连接方式（已核实，但 v1.0 关闭 browser-use，只用 Playwright 通过 CDP 连接，见「关键决策」）；`auto_applier.py`：连接 Chrome → 打开 `apply_url` → 用 `Applicant_Profile.json` 填表 → 上传对应 PDF
- [x] **SubmitGuard 状态机**：`NAVIGATING → FILLING → REVIEW_REQUIRED → SUBMITTING → SUBMITTED / ABORTED`。遇到验证码、登录失效、首次注册、开放式主观题（Why us 等）、**最终 Submit 按钮前**，一律进入 `REVIEW_REQUIRED`，暂停并在终端 + 通知中等我确认（实际：终端和对话里暂停；/apply 只在你在场时运行，所以不发通知）。默认 `APPLY_MODE=assist`（永远不自动点提交）；`APPLY_MODE=auto` 只在我显式配置后生效，且仍对验证码暂停
- [x] 人工确认界面：终端里用 `rich` 清晰展示「已填字段一览 / 待确认问题 / 简历文件 / 截图路径」，给出 `[提交] [修改] [放弃]` 选项（实际：你在对话里回复「提交」/ 修改答案后重新 `apply start` / `apply abort`，提交还要过权限弹窗）
- [x] 开放式问题：基于 Fact Bank 和 JD 生成草稿，填入前给我确认
- [x] 回执存档：提交后截图 + 页面文本存 `99_Attachments/Receipts/`，链接写入岗位笔记
- [x] 投递成功：状态 `Applied`、`applied_date`、时间线、去重库标记（防止重复投递）、导出 Excel
- [x] `.claude/commands/apply.md`：前置检查（PDF 存在且已通过审计、Chrome 已启动、未投递过）→ 执行 → 汇报
- [x] 测试：状态机单测；本地静态 HTML 假申请表的 Playwright 集成测试（不访问真实网站）
- [x] `security-reviewer`：CDP 只绑本地、默认不自动提交、日志无个人信息

**验收**：本地假表单端到端通过并在提交前正确暂停。真实网站验证登记到「待凭证验证」，留给我按使用说明亲自体验。

**Tag**：`v1.0.0-beta.2` → 继续。

### Stage 8：体验层（Obsidian 总控台、晨报、通知、定时任务）

**分支**：`feature/obsidian-ux`、`feature/notifier`、`feature/morning-brief`、`feature/scheduler`（实际合并为两个分支：`feature/ops-layer` = 通知、定时任务、自检；`feature/morning-brief` = 总控台、看板、晨报）
- [x] `ui-ux-designer` 主导 Obsidian 体验精修：
  - `00_Dashboard/🎯 求职总控台.md`：顶部 KPI（本周新增 / 已投 / 面试中 / Offer）、漏斗转化率、今日待办、7 天内截止与面试倒计时、按 tier 分组的岗位表、最近动态；用 Dataview（必要时 DataviewJS）+ callout 布局
  - `📋 投递进度看板.md`：Kanban 列与 status 一一对应，卡片显示公司、岗位、匹配分、截止日
  - `.obsidian/snippets/landed.css`：按 DESIGN_SYSTEM 的状态色徽章、表格样式、卡片间距，深浅色模式都好看
  - 所有模板笔记统一的标题层级、callout 用法、emoji 规范
  - 在示例 vault 上截图（浅色 + 深色）存入 `docs/assets/`，用于 README 和使用说明
- [x] `notifier.py`：统一 `send(title, body, level)`（实际：`send(Notification(title, lines, url, level))`），支持 Slack、飞书、Discord、Telegram、macOS（`osascript`）；消息排版简洁（标题一句话结论 + 3–5 行要点 + 打开链接），失败不影响主流程
- [x] `.claude/commands/morning-brief.md`：`/sync-gmail` → `/scout` → 为新 OA/面试生成 prep → `05_Daily_Briefings/<date>_Briefing.md`（新岗位 Top N、状态变化、今日截止、面试倒计时、待人工确认、昨日 LLM 花费）→ 推送摘要
- [x] `scripts/run_daily.sh`：`claude -p "/morning-brief"`，锁文件防重入、日志落盘、超时；**用只读与分析工具的白名单**（`--allowedTools`；实际写在 `scripts/headless.settings.json` 的 `permissions.allow`，配合 `--restricted`、`--tools Bash,Read,Write` 和 guard hook），显式禁止 apply 相关命令
- [x] `scripts/launchd/com.landedagent.daily.plist.example`（每天 08:00）与 crontab 示例；`landed schedule install / uninstall / status` 一键管理
- [x] `.claude/commands/setup-check.md` + `landed doctor`：一键诊断（依赖、vault、`.env` 变量、Gmail token、Chrome 端口、MCP、预算），以清单形式显示 ✓/✗ 与每项修复命令
- [x] 测试：notifier（mock HTTP）、晨报生成（假 vault）、定时脚本不可能触发投递（测试证明）

**验收**：手动运行 `scripts/run_daily.sh` 生成晨报（有 Webhook 则收到推送）；总控台截图达到第 6 部分 UI/UX 标准。
实际：在临时 vault 上离线运行 `landed brief run --skip-gmail --skip-scout --no-notify` 生成了晨报、刷新了 Excel 和看板；`run_daily.sh --dry-run` 打印出受限的 headless 命令。真正的 `run_daily.sh`（会启动 headless Claude、联网、写你的 vault）留给你：见「需要我手动做」#4。总控台截图目前是静态预览，真实截图见 #3。

**Tag**：无 → 继续。

### Stage 9：加固、走查与文档

**分支**：`feature/e2e-tests`、`feature/docs-readme`（实际：审查后的修复分支 `fix/vault-apply`、`fix/ux-consistency`、`fix/resume-gmail`，清理分支 `chore/stage9-cleanup`，`chore/version-branch-model`，文档 `feature/docs-readme`）
- [x] `test` 分支跑端到端演练（假 vault）：scout(fixture) → tailor → apply(假表单) → sync-gmail(假邮件) → prep(假网页) → morning-brief → Excel（`tests/test_e2e.py`：2026-12-20 把 `test` 快进到 develop `798d6d8`，演练 2 项通过；`test` 上完整 CI：5663 通过 / 1 跳过，gitleaks 全历史无泄露。当天 03:07 起演练失败：示例 vault 里写死的截止日（12-22、12-24）进了晨报摘要，挤掉了演练岗位自己的截止日；改成演练前清掉示例截止日，并让测试浏览器带看门狗、整组退出（此前有两组无头 Chromium 残留约 11.5 小时，已停掉）。修复和文档终审发现的命令行问题合并后，`test` 快进到 `d85de3a`：演练 2 项通过、无残留浏览器，完整 CI 通过，gitleaks 全历史 173 个提交无泄露）
- [x] `security-reviewer` 全仓审计：`gitleaks detect` 全历史无泄露（每次 CI 都扫全历史）、`pip-audit` 无已知漏洞（2026-12-19）、权限最小化（`.claude/settings.json` 的收紧建议见「需要我手动做」#7，由你决定）
- [x] `code-reviewer` 全仓审查，修复高优先级问题（按模块拆成 3 个修复分支，每轮都由独立复核员实测；简历 / Gmail 分支 12 轮）
- [x] `ui-ux-designer` 全面走查（第 6 部分清单逐项打勾），修复问题（`fix/ux-consistency` 6 轮 + 清理分支；只能在真实 Obsidian 里确认的项目列在「需要我手动做」#3）
- [x] `docs-writer`：中英双语 `README.md`（一句话价值、截图、架构图、30 分钟快速开始、命令速查、安全设计、成本说明、致谢与参考项目许可证）、`docs/COMMANDS.md`、`docs/TROUBLESHOOTING.md`
- [x] 最终版 `CLAUDE.md`（产品运行时手册：Schema、命令、铁律、CLI 用法）

**验收**：e2e 全通过；CI 绿灯；全历史无泄露；UI/UX 清单全部打勾。
实际：e2e 全通过；CI 绿灯；全历史无泄露；UI/UX 清单中能在终端和临时 vault 里验证的项目全部通过，只能在真实 Obsidian 里看的项目列在「需要我手动做」#3。

### Stage 10：详细使用说明 + 正式发布 v1.0.0 + 交付报告

**分支**：`feature/user-guide` → `release/v1.0.0` → `main`
- [x] `docs/USER_GUIDE.md`（**中文**，面向第一次使用的我，按真实操作顺序编排，每步有命令、预期结果、截图、常见错误）：（2026-12-20 完成：2072 行，样例都来自离线临时 vault 的真实运行；独立复核员重跑 45+ 条命令后修正）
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
- [x] `docs/FEEDBACK.md` 模板 + `docs/ROADMAP_v1.1.0.md` 草稿（列出 v1.0.0 已知限制、「待凭证验证」未完成项、候选改进）（2026-12-20 完成；`ROADMAP_v1.1.0.md` 列出已知问题 #1–#25 中仍未关闭的项）
- [x] 把 `feature/user-guide` 合入 develop，然后 `git switch -c release/v1.0.0 develop`；只修 bug；版本改 `1.0.0`；`CHANGELOG.md` 写 `[1.0.0]`；tag `v1.0.0-rc.1`；在 rc 上再跑一遍全量测试与 e2e（**偏离**：按你的版本分支要求，发布线是长期的 `version/v1`，不建 `release/v1.0.0`；版本先改 `1.0.0rc1`，CHANGELOG 写 `[1.0.0-rc.1]`，正式的 `1.0.0` 在你测试通过、合入 main 之前再改）
- [ ] 全部通过后：`release/v1.0.0` → `main`（`--no-ff`）→ tag **`v1.0.0`** → 回合并 `develop` → push 分支与 tag → 用 `gh api` 创建 GitHub Release（正文为 CHANGELOG `[1.0.0]`）（**等你测试 `v1.0.0-rc.2` 并说 OK**：之后在 `release/v1.0.0` 上改版本为 `1.0.0` → 合入 `main` → 在合并提交上打 `v1.0.0` → 回合并 `develop` → 推送 → 创建 Release）
- [ ] 在对话中给我**最终交付报告**：
  - 版本与 Release 链接、各 Stage 完成情况
  - 「需要我手动做」清单（按顺序）
  - 「待凭证验证」清单（我配置好 Key 后应该运行哪些命令验证）
  - 已知问题与 Issue 链接
  - 建议我第一天怎么体验（15 分钟上手路线）

**验收**：GitHub 上有 `v1.0.0` Release（包含 USER_GUIDE）；按 USER_GUIDE 操作，全新机器 30 分钟内能跑通 `/tailor` 并在 Obsidian 看到总控台。
