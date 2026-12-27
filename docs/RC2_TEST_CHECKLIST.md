# v1.0.0-rc.2 试用清单（macOS 和 Windows）

这份清单用来在你自己的电脑上逐项试用 `v1.0.0-rc.2`。每一项写了**操作**和**预期结果**，
「实际结果」一栏留给你填：通过写 ✅，不通过写 ❌ 并记下看到的内容（报错的 `what / why / fix` 三行、
截图文件名都可以）。全部通过后告诉维护者「OK」，`release/v1.0.0` 才会合并到 `main` 并打正式的 `v1.0.0`。

- 安装步骤按 [docs/DEPLOY_GUIDE.md](DEPLOY_GUIDE.md)；日常用法按 [docs/USER_GUIDE.md](USER_GUIDE.md)。
- 第 1 部分在 macOS 上做，第 2 部分在 Windows 上做；两台电脑互不依赖，可以只做一部分。
- 标「联网」的项目会访问招聘网站、Gmail 或搜索服务；其余项目都在本机完成。
- 所有命令都在 Landed Agent 文件夹里运行。清单里的岗位都是示例 vault 里的虚构公司。
- 不要在反馈里贴 API Key、`.env` 的内容或邮件正文。

示例 vault 里的岗位（下面会用到）：

| 简称 | job_id | 初始状态 |
| :--- | :--- | :--- |
| Litware | `litware-cloud-software-engineer-ii-storage-services-20261219` | Discovered |
| Woodgrove | `woodgrove-bank-senior-software-engineer-core-banking-20261215` | Tailored |
| Globex | `globex-logistics-backend-engineer-routing-platform-20261211` | Applied |
| Tailspin | `tailspin-payments-senior-backend-engineer-payments-core-20261210` | OA |

---

## 第 1 部分：macOS

### 1.1 安装与自检

| # | 操作 | 预期结果 | 实际结果 |
| :--- | :--- | :--- | :--- |
| M1 | 按 DEPLOY_GUIDE 第 1 章装好 Homebrew、Python、uv、Git，然后 `git clone --branch v1.0.0-rc.2 https://github.com/AIR-668/AiRtoy01_LandedAgent.git` | 克隆成功，没有报错 | |
| M2 | `cd AiRtoy01_LandedAgent`，运行 `uv sync --all-extras`（不加 `--all-extras` 时简历 PDF、岗位抓取、Gmail 这些可选组件都不会装） | 依赖装好，最后没有红色报错 | |
| M3 | `uv run landed --version` | 显示 `landed 1.0.0rc2` | |
| M4 | `bash scripts/setup.sh` | 创建 `vault/` 和 `.env`；`git status` 里看不到 `vault/` 和 `.env`（它们不进 Git） | |
| M5 | `uv run landed doctor` | 每一项是 ✓ / i / ⚠ / ✗，有问题的项都附了一条修复命令；没有求职 Chrome 和申请资料的检查项，「定时晨报」一行是 i「v1.x 功能，v1.0 默认关闭」 | |
| M6 | 按 M5 里 ⚠ / ✗ 项给的修复命令逐条处理，再运行 `uv run landed doctor` | 必须处理的项都变成 ✓ 或 i；退出码为 0（`echo $?` 显示 0） | |
| M7 | `uv run landed --help` | 命令列表里**没有** `apply`、`chrome`、`schedule` | |
| M8 | `uv run landed apply preflight litware-cloud-software-engineer-ii-storage-services-20261219` | 拒绝运行：标题「v1.x 功能未开启」，退出码 2；修复建议是投递后用 `vault set-status … Applied` 记录 | |
| M9 | `uv run landed schedule status` | 同样拒绝（`feature_disabled`，退出码 2），建议手动运行 `uv run landed brief run` | |

### 1.2 Obsidian

| # | 操作 | 预期结果 | 实际结果 |
| :--- | :--- | :--- | :--- |
| M10 | 用 Obsidian 打开 `vault/` 文件夹，按 USER_GUIDE 启用 Dataview、Kanban、Tasks | 插件启用成功 | |
| M11 | 打开 `00_Dashboard/🎯 求职总控台.md` | 看到 KPI 卡片和岗位表格，没有 Dataview 报错 | |
| M12 | 打开 `00_Dashboard/📋 投递进度看板.md` | 看板按状态分列，6 个示例岗位都在 | |

### 1.3 整理信息

| # | 操作 | 预期结果 | 实际结果 |
| :--- | :--- | :--- | :--- |
| M13 | `uv run landed vault validate` | 所有笔记通过校验 | |
| M14 | `uv run landed vault list` | 列出 6 个示例岗位，状态和上表一致 | |
| M15 | `uv run landed vault show litware-cloud-software-engineer-ii-storage-services-20261219` | 显示岗位详情和时间线 | |
| M16 | `uv run landed vault new-job --company "Contoso Robotics" --role "Backend Engineer" --url https://example.com/jobs/123 --salary "\$150k - \$190k"` | 新建一篇笔记并给出 job_id，「薪资」一行显示 `$150k–$190k`；看板和 `tracker.xlsx` 自动更新（不用再跑 `vault board` / `export excel`；加 `--json` 时 `board_refreshed`、`excel_refreshed` 都是 `true`） | |
| M17 | 把一段 JD 文字存成 `~/Desktop/jd.txt`，运行 `uv run landed vault new-job --company "Contoso Robotics" --role "Data Engineer" --jd-file ~/Desktop/jd.txt` | 拒绝（`jd_file_not_allowed`，退出码 2）；修复建议里有一条 macOS 复制命令和一条 Windows PowerShell 命令，目标文件夹是完整路径 | |
| M18 | 运行 M17 修复建议里的 macOS 复制命令，再用它给出的 `--jd-file` 重跑 | 笔记建好，「原始 JD 归档」一节里是引用格式的 JD | |
| M19 | `uv run landed vault board`，然后 `uv run landed export excel` | 看板显示「投递进度看板已是最新」（之前的命令已经刷新过）；`vault/99_Attachments/Exports/tracker.xlsx` 重新导出 | |
| M20 | 用 Excel 或 Numbers 打开 `vault/99_Attachments/Exports/tracker.xlsx` | 状态有颜色、匹配分有进度条、有漏斗图；新建的 Contoso 岗位在里面 | |

### 1.4 生成申请材料（/tailor）

| # | 操作 | 预期结果 | 实际结果 |
| :--- | :--- | :--- | :--- |
| M21 | `uv run landed resume facts --out vault/.landed/facts.json` | 生成事实库；**有一条警告**：`Master_Resume.md` 还是示例，请换成你自己的经历 | |
| M22 | `uv run landed resume templates` | 列出 `modern_clean` 和 `compact_pro` | |
| M23 | 在 Claude Code 里输入 `/tailor litware-cloud-software-engineer-ii-storage-services-20261219` | Claude 先提醒简历还是示例；按步骤生成草稿、跑事实审计、生成一页 PDF；没有在生成 PDF 之前跑 `resume ats` | |
| M24 | 打开 `vault/99_Attachments/Resumes/` 里新生成的 PDF | 一页、文字可选中；每一条都能在示例 `Master_Resume.md` 里找到出处（没有编造的数字、公司、技能） | |
| M25 | `uv run landed resume ats --job litware-cloud-software-engineer-ii-storage-services-20261219` | 显示关键词覆盖率（Before → After） | |
| M26 | `uv run landed vault show litware-cloud-software-engineer-ii-storage-services-20261219` | 状态是 Tailored，`resume_pdf` 指向刚才的 PDF，时间线有一条记录 | |
| M27 | 把 `vault/01_Profile_Base/Master_Resume.md` 换成你自己的真实经历（按 USER_GUIDE），重跑 M21 | 警告消失 | |

### 1.5 追踪申请状态

| # | 操作 | 预期结果 | 实际结果 |
| :--- | :--- | :--- | :--- |
| M28 | 用 M16 新建的 Contoso Backend Engineer（状态 Discovered）：`uv run landed vault set-status <它的 job_id> Applied` | 成功：时间线写着「状态 Discovered → Applied」，「投递日期」是今天；看板和 Excel 自动更新 | |
| M29 | `uv run landed vault set-status <同一个 job_id> OA --deadline 2026-12-28 --deadline-label "OA 截止"` | 状态变成 OA，输出里「截止/面试日」一行是 `2026-12-28 OA 截止（还剩 N 天）`；总控台的截止日期区能看到它 | |
| M30 | `uv run landed vault set-status <同一个 job_id> OA --deadline-label "只有说明"` | 拒绝：`deadline_label_without_date`，退出码 2 | |
| M31 | `uv run landed vault set-status globex-logistics-backend-engineer-routing-platform-20261211 Offer` | 拒绝：Applied 不能直接到 Offer，提示合法的下一步 | |
| M32 | `uv run landed vault set-status globex-logistics-backend-engineer-routing-platform-20261211 Screen --date 2099-01-01` | 拒绝：`future_date`，退出码 2 | |
| M33 | `uv run landed gmail status` | 不联网；没配置 Gmail 时显示 i「未设置（可选）」，并指向 DEPLOY_GUIDE 附录 B | |
| M34 *（联网，可选）* | 按 DEPLOY_GUIDE 附录 B 自己在终端运行 `uv run landed setup gmail`，然后 `uv run landed gmail sync --dry-run` | 授权页只申请一项只读权限；dry-run 只预览，不改任何笔记 | |
| M35 *（联网，可选）* | 在 Claude Code 里输入 `/sync-gmail` | 只读同步；不确定的邮件放进今天晨报的「待人工确认」，Claude 不会自己改 Offer | |

### 1.6 搜索岗位（/scout）

| # | 操作 | 预期结果 | 实际结果 |
| :--- | :--- | :--- | :--- |
| M36 | `uv run landed scout run --dry-run` | 还没有 `Job_Preferences.md` 时拒绝：「没有找到求职偏好 `Job_Preferences.md`」，并说明怎么创建；不会去抓取招聘网站 | |
| M37 | 按 USER_GUIDE 把 `vault/01_Profile_Base/Job_Preferences.example.md` 复制成 `Job_Preferences.md`，改成你的关键词和城市 | 文件保存成功 | |
| M38 *（联网）* | `uv run landed scout run --dry-run --limit 5` | 访问招聘网站，显示漏斗（抓取 → 过滤 → 去重）；不写笔记 | |
| M39 *（联网）* | 在 Claude Code 里输入 `/scout` | A/B 级岗位写进 `02_Jobs/`，C / Skip 只标记已看过；看板和 Excel 自动更新 | |

### 1.7 面试准备与晨报

| # | 操作 | 预期结果 | 实际结果 |
| :--- | :--- | :--- | :--- |
| M40 | `uv run landed prep star --company "Tailspin Payments"` | 列出示例 STAR 故事和公司价值观的对应关系，只用 vault 里已有的故事 | |
| M41 *（联网，可选）* | 在 Claude Code 里输入 `/prep tailspin-payments-senior-backend-engineer-payments-core-20261210` | 生成备战手册；每个面试题都附来源链接 | |
| M42 | `uv run landed brief run --skip-gmail --skip-scout --no-notify` | 不联网，生成今天的晨报；不会填写或提交任何申请 | |
| M43 | 在 Claude Code 里输入 `/morning-brief` | 晨报生成，Claude 给出今天的待办摘要 | |
| M44 | `uv run landed notify test` | macOS 右上角弹出一条测试通知 | |

### 1.8 安全、升级与卸载

| # | 操作 | 预期结果 | 实际结果 |
| :--- | :--- | :--- | :--- |
| M45 | `git status` | `vault/`、`.env`、`credentials.json`、`token.json`、`tracker.xlsx` 都不出现 | |
| M46 | 在 Claude Code 里让它「用 heredoc（cat 加两个小于号）写一个普通的 hello.txt」 | 命令被 `scripts/hooks/soc_guard.py` 拦下，Claude 改用 Write 工具写文件 | |
| M47 | 升级：`git fetch --tags`，`git checkout <新的标签>`（还没有比 rc.2 更新的标签时，用 `git checkout release/v1.0.0` 演练），`uv sync --all-extras`，`uv run landed doctor` | 升级后 vault 里的数据都还在，doctor 通过 | |
| M48 | 卸载演练（不必真的删除）：按 DEPLOY_GUIDE「升级和卸载」先备份 `vault/` | 你知道备份放在哪里，能从备份恢复 | |
| M49 | M47 切到 `release/v1.0.0` 之后：删掉示例岗位 `vault/02_Jobs/2026-12-05_Adatum-Health_Senior-Backend-Engineer-Claims-Platform.md` 和整个 `vault/04_Interviews` 文件夹，再运行 `bash scripts/setup.sh` | 示例岗位没有回来；`04_Interviews` 重新建好，是空的；`vault/02_Jobs/_Job_Template.md` 还在；输出里有「删掉的不会再补回来」 | |

---

## 第 2 部分：Windows（PowerShell）

在 Windows Terminal 的 PowerShell 里运行。建议把 Landed Agent 放在一个**路径里带空格**的本地文件夹
（例如 `C:\Users\<你>\Job Search\AiRtoy01_LandedAgent`），顺便测试空格路径。

### 2.1 安装与自检

| # | 操作 | 预期结果 | 实际结果 |
| :--- | :--- | :--- | :--- |
| W1 | 按 DEPLOY_GUIDE 第 2 章用 winget（或官方安装包）装好 Python、uv、Git、Claude Code；全程没有用到 `iex` 或网上的安装脚本 | 每个工具 `--version` 都能运行 | |
| W2 | `git clone --branch v1.0.0-rc.2 https://github.com/AIR-668/AiRtoy01_LandedAgent.git`，`cd` 进去，`uv sync --all-extras`（一定要加 `--all-extras`，否则装不上 Playwright，W5 会失败） | 依赖装好（`tzdata` 会自动装上） | |
| W3 | `uv run landed --version` | 显示 `landed 1.0.0rc2`，中文不乱码 | |
| W4 | 按 DEPLOY_GUIDE 2.6 的 PowerShell 步骤创建 `vault\` 和 `.env`（`robocopy` / `Copy-Item`） | 两者都建好；`git status` 里看不到它们 | |
| W5 | `uv run playwright install chromium`（简历 PDF 在 Windows 上用 Chromium 渲染） | 安装完成 | |
| W6 | `uv run landed doctor` | 能运行，不崩溃；打开文件的修复命令是 `notepad …`，安装命令是 `winget install …`（没有 `brew`、`open -e`）；个别修复仍是 bash 写法（例如 `cp -n`）时，按 DEPLOY_GUIDE 2.9 的对照表换成 PowerShell，并在「实际结果」里记下是哪一条；没有求职 Chrome 的检查项，「定时晨报」一行是 i「v1.x 功能」 | |
| W7 | `.env` 里没有 `NOTIFY_CHANNELS` 这一行时再跑 `uv run landed doctor` | 通知一项是「不推送」，不是 ✗ | |
| W8 | 按 doctor 的提示在 `.env` 里写 `LANDED_TIMEZONE=`（你的时区，例如 `Asia/Shanghai`），重跑 doctor | 时区一项变成 ✓ | |
| W9 | `uv run landed --help` | 没有 `apply`、`chrome`、`schedule` | |
| W10 | `uv run landed apply preflight litware-cloud-software-engineer-ii-storage-services-20261219` | 拒绝：「v1.x 功能未开启」，退出码 2（`$LASTEXITCODE` 显示 2）；不会崩溃 | |

### 2.2 中文输出与路径

| # | 操作 | 预期结果 | 实际结果 |
| :--- | :--- | :--- | :--- |
| W11 | 先运行 `[Console]::OutputEncoding = [System.Text.Encoding]::UTF8`（让 PowerShell 按 UTF-8 读 `landed` 的输出，见 DEPLOY_GUIDE 2.8 第 15 条），再运行 `uv run landed --json doctor > "$HOME\out.json"` 和 `Get-Content "$HOME\out.json"`（文件放在仓库外面，不会出现在 `git status` 里） | 文件里的中文正常显示，不是问号或乱码。另外记下：新开一个窗口、不设置编码重做这两条时是否乱码（乱码属于已知情况） | |
| W12 | `uv run landed vault list` | 表格和中文在 Windows Terminal 里显示正常 | |
| W13 | `uv run landed vault validate` | 所有笔记通过校验（路径里的空格没有问题） | |

### 2.3 整理信息

| # | 操作 | 预期结果 | 实际结果 |
| :--- | :--- | :--- | :--- |
| W14 | `uv run landed vault new-job --company "Contoso Robotics" --role "Backend Engineer" --url https://example.com/jobs/123 --salary '$150k - $190k'` | 新建笔记，「薪资」一行显示 `$150k–$190k`；看板和 `tracker.xlsx` 自动更新 | |
| W15 | `uv run landed vault new-job --company "CON" --role "Platform Engineer"` | 成功；公司笔记的文件名是 `CON_.md`（`CON` 是 Windows 保留名），岗位笔记里的链接能在 Obsidian 里点开 | |
| W16 | 把一段 JD 存成 Landed Agent 文件夹上一层的 `jd.txt`（按上面的建议就是 `C:\Users\<你>\Job Search\jd.txt`；不要放桌面，桌面常被 OneDrive 接管），运行 `uv run landed vault new-job --company "Contoso Robotics" --role "Data Engineer" --jd-file "$HOME\Job Search\jd.txt"`（放在别处时换成你的完整路径） | 拒绝（`jd_file_not_allowed`）；修复建议里的 **PowerShell 命令**（`New-Item … ; Copy-Item …`）能直接复制运行，路径有空格也没问题 | |
| W17 | 运行 W16 给的 PowerShell 复制命令，再用它给出的 `--jd-file` 重跑 | 笔记建好，JD 已归档 | |
| W18 | `uv run landed export excel`，用 Excel 打开 `vault\99_Attachments\Exports\tracker.xlsx` | 表格正常；**保持 Excel 开着**，进入下一项 | |
| W19 | Excel 还开着时：`uv run landed vault set-status <W14 的 job_id> Applied` | 状态改成功（Discovered → Applied）；输出里有一条警告：`tracker.xlsx` 正被其他程序打开，关闭后运行 `landed export excel`；笔记已经写好 | |
| W20 | 关掉 Excel，运行 `uv run landed export excel` | 导出成功，新的状态在表格里 | |

### 2.4 生成申请材料与追踪状态

| # | 操作 | 预期结果 | 实际结果 |
| :--- | :--- | :--- | :--- |
| W21 | `uv run landed resume facts --out vault/.landed/facts.json` | 成功，并警告简历还是示例 | |
| W22 | 在 Claude Code 里输入 `/tailor litware-cloud-software-engineer-ii-storage-services-20261219` | 生成一页 PDF（Chromium 渲染）；PDF 打开时如果重跑，会提示关闭 PDF 阅读器后重试，原文件不会损坏 | |
| W23 | `uv run landed vault set-status <W14 的 job_id> OA --deadline 2026-12-28 --deadline-label "OA 截止"` | 状态和截止日期都写好 | |
| W24 | `uv run landed gmail status` | 不联网，正常显示；不会出现权限修复相关的报错 | |
| W25 | `uv run landed brief run --skip-gmail --skip-scout --no-notify` | 生成今天的晨报，不崩溃 | |

### 2.5 Claude Code 与安全

| # | 操作 | 预期结果 | 实际结果 |
| :--- | :--- | :--- | :--- |
| W26 | 在 Git Bash 里运行 `python3 --version` | 显示 Python 3.x（项目的安全 hook 用 `python3` 运行）；不行时按 DEPLOY_GUIDE 2.9 处理 | |
| W27 | 在 Landed Agent 文件夹里启动 Claude Code，输入 `/morning-brief` | 正常运行；没有 hook 报错 | |
| W28 | 按 DEPLOY_GUIDE 第 8 步关闭 PowerShell 工具后，让 Claude「用 heredoc 写一个普通的 hello.txt」 | 被 `soc_guard.py` 拦下，Claude 改用 Write 工具 | |
| W29 | `git status` | `vault\`、`.env`、`tracker.xlsx` 都不出现 | |
| W30 | 升级演练：`git fetch --tags`，`git checkout <新的标签>`（还没有比 rc.2 更新的标签时，用 `git checkout release/v1.0.0`），`uv sync --all-extras` | vault 数据还在，`uv run landed doctor` 通过 | |
| W31 | W30 切到 `release/v1.0.0` 之后：删掉示例岗位 `vault\02_Jobs\2026-12-05_Adatum-Health_Senior-Backend-Engineer-Claims-Platform.md` 和整个 `vault\04_Interviews` 文件夹，再运行 DEPLOY_GUIDE 2.7 里那条以 `if (Test-Path vault\*)` 开头的命令 | 示例岗位没有回来；`04_Interviews` 重新建好，是空的；`vault\02_Jobs\_Job_Template.md` 还在 | |

---

## 反馈

- 有 ❌ 的项目：到 <https://github.com/AIR-668/AiRtoy01_LandedAgent/issues> 用 Bug 模板开 issue，写上编号（例如 W19）、
  操作系统版本、`uv run landed --version` 的输出和报错的三行说明。也可以按 [docs/FEEDBACK.md](FEEDBACK.md) 反馈。
- 全部 ✅：告诉维护者「OK」。之后 `release/v1.0.0` 合并到 `main`，打正式版 `v1.0.0`。

辅助投递（/apply）和每日定时晨报计划在 v1.x 提供，不在这次试用范围内。
