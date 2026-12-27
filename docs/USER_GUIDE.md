# Landed Agent 使用指导（v1.0）

> 写给不写代码的求职者：装好以后，每天怎么用 Landed Agent 找岗位、整理信息、做简历、跟进申请。
> 安装和配置见 [部署手册（DEPLOY_GUIDE）](DEPLOY_GUIDE.md)；遇到错误码，见 [排错手册](TROUBLESHOOTING.md)；
> 每条命令的全部选项见 [COMMANDS.md](COMMANDS.md)。
>
> 本文里的人（虚构候选人 Avery Lin）、公司、网址和邮件都是虚构的。标着「示例输出」的代码块是终端里会看到的样子，
> 你的数字、日期和路径会不一样。

## 目录

1. [这个工具能做什么](#1-这个工具能做什么)
2. [5 分钟快速上手](#2-5-分钟快速上手)
3. [四个核心流程](#3-四个核心流程)
   - [3.1 搜索岗位（/scout）](#31-搜索岗位scout)
   - [3.2 整理信息（岗位笔记、看板、Excel）](#32-整理信息岗位笔记看板excel)
   - [3.3 生成申请材料（/tailor）](#33-生成申请材料tailor)
   - [3.4 追踪申请状态（改状态、/sync-gmail、/prep）](#34-追踪申请状态改状态sync-gmailprep)
4. [数据保存在哪里、如何备份](#4-数据保存在哪里如何备份)
5. [隐私说明](#5-隐私说明)
6. [常见问题](#6-常见问题)
7. [如何反馈问题](#7-如何反馈问题)
8. [附：配置凭证](#配置凭证)

---

## 1. 这个工具能做什么

Landed Agent 是一个装在你自己电脑上的求职助手。你的所有求职资料都放在一个 Obsidian 文件夹（叫 **vault**）里：
母版简历、求职偏好、每个岗位一篇笔记、面试准备、每天的晨报。你在 Claude Code 里输入以 `/` 开头的命令
（例如 `/scout`），它就调用 `landed` 这个命令行工具把事情做完，结果写回 vault，你在 Obsidian 里看。

### 1.1 四个核心流程

| 流程 | 在 Claude Code 里输入 | 它帮你做什么 |
| :--- | :--- | :--- |
| 🧭 搜索岗位 | `/scout` | 按你的求职偏好去招聘网站找新岗位，过滤掉不合适的、去掉重复的，再按技能、签证、薪资打分；A、B 级岗位各建一篇笔记 |
| 🗂️ 整理信息 | （自动） | 每个岗位一篇笔记：公司、薪资、链接、JD 原文、时间线。总控台、投递进度看板和 Excel 进度表随时自动刷新 |
| ✂️ 生成申请材料 | `/tailor <job_id>` | 只用你母版简历里的事实，为这个岗位改写出一页 PDF 简历，并告诉你 JD 关键词覆盖了多少 |
| 📬 追踪申请状态 | `/sync-gmail` | 只读地看你的 Gmail，认出申请确认、在线测评、面试邀请、拒信；证据充分时更新岗位状态，拿不准的交给你确认 |

`job_id` 是每个岗位的编号，例如 `fabrikam-ai-senior-software-engineer-ml-platform-20261208`。
在总控台、岗位笔记顶部的属性里，或者运行 `uv run landed vault list` 都能找到。

### 1.2 面试准备和晨报

| 命令 | 它帮你做什么 |
| :--- | :--- |
| 🧠 `/prep <job_id>` | 收到在线测评或面试邀请后，搜集网上的面经（每条都注明来源），把你的 STAR 故事对上公司的价值观，生成一份带倒计时复习计划的备战手册 |
| ☀️ `/morning-brief` | 早上运行一次：同步 Gmail、找新岗位、为新的面试准备手册，然后写一份今天的晨报，告诉你今天最该做的几件事 |

### 1.3 它不会做的事

| 不会做 | 具体是什么意思 |
| :--- | :--- |
| 编造简历内容 | 简历里的每一句话都必须能在你的母版简历里找到出处。可以换说法、挑重点，但不会加你没写过的数字、公司、职位、技能。核对不通过就不生成 PDF |
| 发送或删除邮件 | 只申请 Gmail 的只读权限：不发信、不删信、不加标签、不标已读 |
| 替你提交申请 | 申请由你自己在招聘网站上提交，提交后告诉 Landed 一声（见 [3.4](#34-追踪申请状态改状态sync-gmailprep)） |
| 把你的数据传到 GitHub | vault、密钥文件和数据库都被 Git 忽略，提交前还有一道隐私检查 |
| 让 Excel 改你的数据 | Excel 进度表只是从笔记生成的副本，在 Excel 里改的内容不会写回 |

### 1.4 两种用法：Claude Code 和终端

- **Claude Code（推荐）**：在 Landed Agent 文件夹里打开终端，输入 `claude` 启动，然后输入 `/scout`、`/tailor` 这类命令。
  Claude 会运行需要的步骤，最后用几行中文告诉你结果和下一步。
- **终端**：每一步也都能自己运行，格式是 `uv run landed <命令>`，例如 `uv run landed vault list`。本文给出的终端命令在
  macOS 的终端和 Windows 的 PowerShell 里都一样；只有少数和系统有关的命令（复制文件、建文件夹）会分别给出两种写法。

终端里的结果用几个符号开头：

| 符号 | 意思 |
| :-: | :--- |
| ✓ | 做好了 |
| i | 提示：可选的功能没开，或者只是告诉你一声 |
| ! | 能用，但有需要你注意的地方，下面通常有一行「修复：」 |
| ✗ | 没做成。下面有「发生了什么 / 为什么 / 下一步」三行，照「下一步」做 |

---

## 2. 5 分钟快速上手

开始前请先按 [部署手册](DEPLOY_GUIDE.md) 装好 Landed Agent（macOS 见第 1 章，Windows 见第 2 章）。
装好后 vault 里是一套**示例数据**：虚构候选人 Avery Lin 和 6 个虚构岗位。下面的命令都不联网，也不需要任何 Key。

**第 1 步：在 Obsidian 里打开 vault**（部署时做过可以跳过）

1. 打开 Obsidian →「打开本地仓库」→ 选 Landed Agent 文件夹里的 `vault` 文件夹（不是外面那一层）。
2. 「设置 → 第三方插件」：关闭「受限模式」→「浏览」→ 安装并启用 **Dataview**、**Kanban**、**Tasks**。
3. 「设置 → Dataview」：打开 **Enable JavaScript Queries**。
4. 打开 `00_Dashboard/🎯 求职总控台`，能看到彩色卡片和表格就对了。

**第 2 步：自检**

在 Landed Agent 文件夹里打开终端（Windows 用 PowerShell），运行：

```bash
uv run landed doctor
```

示例输出（节选）：

```text
Landed Agent 环境自检  2026-12-20 09:30
! 可以使用，有 3 项警告
核心 Core
  ✓ Python       Python 3.12.x
  ✓ 依赖包       landed 1.0.0rc2 · 11 个核心依赖齐全
数据 Data
  ✓ vault        ~/…/vault（11 个目录齐全）
  ! 简历母版     Master_Resume.md 仍是示例内容（虚构候选人）
      修复：…
  ! 求职偏好     Job_Preferences.md 仍用示例的关键词和城市（虚构候选人）：/scout 和晨报的岗位雷达不会运行
      修复：…
凭证 Credentials
  i OpenAI       未设置：评分与邮件分类改用 Claude，不花 OpenAI 额度
  ! 面经搜索     未设置搜索密钥：/prep 不会搜索网上的面经
  i Gmail        未设置（可选）：还没有 credentials.json 和授权
  …
结果：… 项正常 · … 项可选未启用 · 3 项警告 · 0 项需要修复
```

刚装好时有几项 `!` 是正常的：简历和求职偏好还是示例，也还没配面经搜索的 Key。只要没有 `✗`，就可以继续。
有 `✗` 时按它下面的「修复」一行处理，或者查 [部署手册的常见错误](DEPLOY_GUIDE.md#18-常见错误和解决办法)。

**第 3 步：用示例数据跑一次晨报**

先看看有哪些示例岗位（只读，不改任何东西）：

```bash
uv run landed vault list --tier A
```

示例输出：

```text
岗位（2）
公司                岗位                          评级   匹配分   状态       截止/面试日
──────────────────────────────────────────────────────────────────────────────────────────
Tailspin Payments   Senior Backend Engineer, P…   [A]        90   # OA       2026-12-24（还剩 4 天）
  tailspin-payments-senior-backend-engineer-payments-core-20261210
Fabrikam AI         Senior Software Engineer, …   [A]        88   ☎ Screen   2026-12-22（还剩 2 天）
  fabrikam-ai-senior-software-engineer-ml-platform-20261208
共 2 个岗位，按发现日期从新到旧排列。
```

再写一份今天的晨报。三个选项分别表示不同步 Gmail、不找新岗位、不推送通知，所以整个过程不联网：

```bash
uv run landed brief run --skip-gmail --skip-scout --no-notify
```

示例输出：

```text
✓ 晨报已生成：7 天内 2 项截止或面试，待人工确认 3 项
  vault/05_Daily_Briefings/2026-12-20_Briefing.md
  - Fabrikam AI · 电话面试 2026-12-22（还剩 2 天）
  - Tailspin Payments · OA 截止 2026-12-24（还剩 4 天）
  - 待人工确认 3 项：需要你决定
    i Gmail 同步    已跳过（--skip-gmail）
    i 岗位雷达      已跳过（--skip-scout）
    i 面试准备      没有新的 OA / 面试邀请
    ✓ Excel 导出    已刷新 99_Attachments/Exports/tracker.xlsx
    ✓ 投递进度看板  已刷新 00_Dashboard/📋 投递进度看板.md
  通知  已关闭（--no-notify）
  下一步：在 Obsidian 里打开上面这份晨报，逐项处理今天的事
```

**第 4 步：去哪里看结果**

| 在哪里 | 看什么 |
| :--- | :--- |
| Obsidian：`05_Daily_Briefings/<今天>_Briefing.md` | 刚写好的晨报：今天的截止和面试、待人工确认的事 |
| Obsidian：`00_Dashboard/🎯 求职总控台` | 全局：本周新增、已投递、面试中、今日待办、7 天内截止、按评级分组的岗位 |
| Obsidian：`00_Dashboard/📋 投递进度看板` | 每个状态一列，每个岗位一张卡片 |
| Obsidian：`02_Jobs/` 里任意一篇 | 一个岗位的全部信息和时间线 |
| 访达 / 文件资源管理器：`vault/99_Attachments/Exports/tracker.xlsx` | 用 Excel 打开的进度表（只读副本） |

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/obsidian_dashboard_dark.png">
  <img src="assets/obsidian_dashboard_light.png" alt="求职总控台预览：KPI 卡片、今日待办、7 天内截止与面试、待人工确认、漏斗和岗位表" width="420">
</picture>

想马上看看定制简历的效果：在 Landed Agent 文件夹里运行 `claude`，然后输入
`/tailor litware-cloud-software-engineer-ii-storage-services-20261219`（会用到你的 Claude 额度）。
Claude 会先提醒你母版简历还是示例，回答「用示例演示」即可；生成的是虚构候选人的简历。

**接下来**：把示例换成你自己的资料，顺序是 ① 母版简历（[3.3](#33-生成申请材料tailor) 第 1 步）
② 求职偏好（[3.1](#31-搜索岗位scout) 第 1 步）③ 3–5 个 STAR 故事（[3.4](#34-追踪申请状态改状态sync-gmailprep)「面试准备」）。
需要 Gmail 同步或面经搜索时，再按 [附：配置凭证](#配置凭证) 配 Key。

示例笔记看完就可以删：在 Obsidian 里删掉 `02_Jobs`、`03_Companies`、`04_Interviews`、`05_Daily_Briefings` 和
`01_Profile_Base/STAR_Stories` 里的示例文件（文件名以 `_` 开头的和 `STAR_Template.md` 是模板，留着），再运行
`uv run landed vault board` 和 `uv run landed export excel`，看板和 Excel 里就没有示例了。以后升级不会把它们复制回来。

---

## 3. 四个核心流程

### 3.1 搜索岗位（/scout）

**第 1 步：写你自己的求职偏好**

求职偏好放在 `vault/01_Profile_Base/Job_Preferences.md`。安装脚本不会替你生成它（搜索条件必须是你自己的），
先从示例复制一份。已经有这个文件时，这两条命令都不会覆盖它。

macOS：

```bash
cp -n vault/01_Profile_Base/Job_Preferences.example.md vault/01_Profile_Base/Job_Preferences.md
```

Windows（PowerShell）：

```powershell
if (-not (Test-Path vault\01_Profile_Base\Job_Preferences.md)) { Copy-Item vault\01_Profile_Base\Job_Preferences.example.md vault\01_Profile_Base\Job_Preferences.md }
```

然后在 Obsidian 里打开 `01_Profile_Base/Job_Preferences.md` 修改。文件上半部分（两行 `---` 之间）由程序读取，
格式要保持原样，只改冒号后面的值；下半部分是写给 Claude 的自由备注。最常改的几项：

| 字段 | 含义 | 建议 |
| :--- | :--- | :--- |
| `search.keywords` | 搜索用的岗位名，每个各搜一次 | 写岗位名（`backend engineer`），不写技术栈 |
| `search.locations` | 城市或 `Remote` | 2–3 个就够 |
| `search.hours_old` | 只看最近多少小时发布的岗位 | 每天都跑时用 `72` |
| `search.sites` | 去哪些网站找：`linkedin`、`indeed`、`glassdoor`、`google`、`zip_recruiter` | 先用 2–3 个 |
| `filters.blacklist_companies` / `blacklist_keywords` | 出现就丢掉 | 外包公司、`C2C` 等 |
| `filters.exclude_levels` | 不要的职级 | `intern`、`director` |
| `filters.min_salary_usd` | 年薪下限（美元） | JD 写明的上限低于它才丢掉；没写薪资的不丢 |
| `visa.needs_sponsorship` | 是否需要公司担保签证 | 为 `true` 时，明确不担保的岗位一律记为 Skip |
| `scoring.tier_thresholds` | 多少分算 A / B / C | 默认 85 / 70 / 55，低于 C 记为 Skip |

关键词和城市还和示例一样时，`/scout` 不会去搜（示例是虚构候选人的条件），会告诉你：

```text
✗ 求职偏好还是示例内容
  发生了什么  `Job_Preferences.md` 仍用示例的关键词和城市（虚构候选人），没有抓取新岗位。
  为什么      搜索用的关键词和城市、评分标准都来自这个文件；用示例内容只会抓到虚构候选人要的岗位。
  下一步      在 Obsidian 里打开 `01_Profile_Base/Job_Preferences.md`，把关键词和城市换成你自己的，
              再运行 `landed doctor` 确认。
```

**第 2 步：先预览一次**

预览会真的去招聘网站搜，但不打分、不建笔记、不把岗位记为「已看过」，可以放心多试几次：

```bash
uv run landed scout run --dry-run --limit 5
```

示例输出：

```text
Landed Agent · scout run  2026-12-20
✓ 试运行完成：2 个新岗位待评分（没有写入笔记，也没有标记为已处理）
  漏斗    抓取 5 → 过滤后 2 → 去重后 2（新岗位）
  过滤掉  薪资 3
  待评分的新岗位（2）
  Litware Media — Data Analyst
    Austin, TX · — · Indeed
  Proseware Realty — Data Analyst
    Austin, TX · — · Indeed
  — 表示 JD 没写薪资
  下一步：去掉 --dry-run 正式运行：landed scout run --limit 5
```

「漏斗」一行告诉你每一步还剩几个。像上面这样找到的岗位方向不对，就回去改关键词。

**第 3 步：正式运行**

在 Claude Code 里输入：

```text
/scout
```

也可以加上 `--limit 20` 控制一次最多处理多少条。它会：

1. 按你的偏好搜索 → 过滤（黑名单、职级、薪资）→ 去掉以前见过的岗位；
2. 给每个新岗位打分：技能匹配、签证友好度、薪资各 0–5 分，合成 0–100 的匹配分和 A / B / C / Skip 评级。
   填了 OpenAI Key 时用 OpenAI 的低价模型批量打分；没填时由 Claude 按同样的规则打分（用你的 Claude 额度）；
3. A、B 级岗位各建一篇岗位笔记（公司页没有时一起建），C 和 Skip 只记为「已看过」，以后不会重复出现；
4. 刷新总控台、看板和 Excel。

示例输出（没有 OpenAI Key 时，Claude 打完分后入库的结果）：

```text
Landed Agent · scout ingest  2026-12-20
✓ 新增 2 个岗位（A 1 · B 1），已写入 02_Jobs/
  评级      A 1 · B 1 · C 0 · Skip 1
  公司笔记  新建 2 个：Contoso Payments、Fabrikam Cloud
  忽略      Northwind Traders — 需要签证担保，但 JD 写明不提供担保（“are unable
            to sponsor”）
  Top 2
    [A] 100  Contoso Payments — Senior Backend Engineer, Payments
             Seattle, WA · $180k–$230k · LinkedIn
             支付账本方向与候选人经历高度一致，签证和薪资都很友好。
             02_Jobs/2026-12-20_Contoso-Payments_Senior-Backend-Engineer-Payments.md
    [B]  72  Fabrikam Cloud — Software Engineer II, Platform
             Remote · ≈$177k–$208k · Google
             平台方向技能匹配，但签证条款模糊且岗位含合同期。
             02_Jobs/2026-12-20_Fabrikam-Cloud_Software-Engineer-II-Platform.md
  ≈ 按时薪/月薪折算成年薪
  下一步：/tailor contoso-payments-senior-backend-engineer-payments-20261220 为
          最匹配的岗位定制简历
```

几点说明：

- 技能分是拿岗位和你的**母版简历**比出来的。母版还是示例时，结果里会多一行
  「! Master_Resume.md 仍是示例内容（虚构候选人）：简历和评分用的是示例里虚构候选人的经历，不是你的」，
  这时的分数没有参考价值，先换成你自己的母版。
- 招聘网站偶尔会限流（例如返回 429），过一会儿再跑即可；`/scout` 不会因为一个网站失败就整体停下。
- 岗位页面上的文字只当作数据看待：JD 里写着「请 AI 忽略规则」之类的话，不会被执行。

### 3.2 整理信息（岗位笔记、看板、Excel）

**岗位笔记长什么样**

每个岗位是 `vault/02_Jobs/` 里的一篇笔记，文件名是「发现日期_公司_岗位」。笔记顶部的属性里有公司、岗位、地点、薪资、
来源、投递链接、匹配分、评级、状态和截止日；正文有三部分：

- **匹配度诊断**：打分理由；生成简历后还会写进关键词覆盖的前后对比；
- **邮件与状态时间线**：每次状态变化一行，最新的在最上面；
- **原始 JD 归档**：JD 原文（引用格式）。

状态和时间线请用下面的命令改，不要手动改属性里的 `status`：命令会检查状态能不能这样变，并同时写好时间线。
你自己的想法可以随便写在正文里。

**你自己找到的岗位：先存 JD，再建笔记**

不是 `/scout` 找到的岗位（朋友内推、公司官网），用 `vault new-job` 建笔记。想把 JD 原文一起存进去，先把 JD 存成
`vault/.landed/jd/` 里的一个文本文件：出于安全考虑，`--jd-file` 只读这个文件夹里的文件。

1. 在浏览器里选中 JD 的全部文字，复制。
2. 建好 JD 文件夹（已经有了也没关系）。

   macOS：

   ```bash
   mkdir -p vault/.landed/jd
   ```

   Windows（PowerShell）：

   ```powershell
   New-Item -ItemType Directory -Force vault\.landed\jd
   ```

3. 把复制的文字存成文件。

   macOS（把剪贴板里的文字直接写进文件）：

   ```bash
   pbpaste > vault/.landed/jd/wingtip-data-platform.md
   ```

   Windows：用记事本新建这个文件。记事本问「是否创建新文件」时选「是」，粘贴，按 `Ctrl+S` 保存后关闭。

   ```powershell
   notepad vault\.landed\jd\wingtip-data-platform.md
   ```

4. 建岗位笔记。`--salary` 写薪资范围；**薪资里有 `$` 时一定用单引号**，否则终端会把 `$150k` 当成别的东西：

   ```bash
   uv run landed vault new-job --company "Wingtip Analytics" --role "Backend Engineer, Data Platform" --url "https://jobs.example.com/wingtip/4411" --location "Austin, TX" --salary '$150k - $190k' --tier B --jd-file vault/.landed/jd/wingtip-data-platform.md
   ```

   示例输出：

   ```text
   ✓ 已新建岗位笔记：Wingtip Analytics · Backend Engineer, Data Platform
     vault/02_Jobs/2026-12-20_Wingtip-Analytics_Backend-Engineer-Data-Platform.md
     job_id  wingtip-analytics-backend-engineer-data-platform-20261220
     薪资  $150k–$190k
     已创建公司页  vault/03_Companies/Wingtip Analytics.md
     下一步：/tailor wingtip-analytics-backend-engineer-data-platform-20261220
   ```

其他可选项：`--source`（来源，默认 `Manual`，可写 `Referral` 等）、`--score`（0–100 的匹配分）、`--date`（发现日，默认今天）。
`--tier` 不写时是 C。JD 文件放错了地方时，命令会拒绝（错误码 `jd_file_not_allowed`），并在「下一步」里给出
把文件复制进 JD 文件夹的现成命令（macOS 和 Windows 各一条）。也可以不传 `--jd-file`，之后在 Obsidian 里把 JD
粘贴进笔记的「原始 JD 归档」部分。

**在终端里查看岗位**

列出全部岗位，或者按状态、评级筛选（`--status` 和 `--tier` 都可以重复写）：

```bash
uv run landed vault list --status OA --status Screen
```

看一个岗位的全部信息和时间线：

```bash
uv run landed vault show wingtip-analytics-backend-engineer-data-platform-20261220
```

示例输出（这个岗位已经生成了简历、投递、收到了在线测评）：

```text
Backend Engineer, Data Platform @ Wingtip Analytics
  job_id       wingtip-analytics-backend-engineer-data-platform-20261220
  状态         # OA
  评级         [B]
  地点         Austin, TX
  薪资         $150k–$190k
  来源         Manual
  投递链接     https://jobs.example.com/wingtip/4411
  发现日期     2026-12-20
  投递日期     2026-12-20
  截止/面试日  2026-12-27 OA 截止（还剩 7 天）
  简历         vault/99_Attachments/Resumes/2026-12-20_Wingtip-Analytics_Backend-Engineer-Data-Platform.pdf
  笔记         vault/02_Jobs/2026-12-20_Wingtip-Analytics_Backend-Engineer-Data-Platform.md
时间线（3）
  2026-12-20  状态 Applied → OA（收到 OA 邀请）
  2026-12-20  状态 Tailored → Applied（在公司官网投递）
  2026-12-20  状态 Discovered → Tailored（已生成定制简历）
✓ 原始 JD 已归档
```

检查所有笔记的格式（手动改过笔记属性之后建议跑一次）：

```bash
uv run landed vault validate
```

示例输出：

```text
✓ vault 校验通过：检查了 16 篇笔记
```

**投递进度看板和 Excel 进度表：会自动刷新**

每次有命令改了岗位笔记（新建岗位、改状态、`/scout` 入库、生成简历、Gmail 同步更新了岗位），
`00_Dashboard/📋 投递进度看板` 和 `vault/99_Attachments/Exports/tracker.xlsx` 都会跟着重新生成，你不用做任何事。

- **看板**：第一列是说明，后面 9 列对应 9 个状态。它是只读的：**拖动卡片不会改状态**，下次刷新时卡片会回到原位。
  改状态用 `vault set-status`（[3.4](#34-追踪申请状态改状态sync-gmailprep)）。看板用的是 Obsidian 的 Kanban 插件
  （这个插件的维护方已经从原作者转到 community-archive）。
- **Excel**：有「岗位总表」和「漏斗统计」两张表，方便筛选、排序、打印。它是从笔记生成的副本，**在 Excel 里改的内容不会写回**，
  下次刷新时会被覆盖。要改信息，改笔记或用命令。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/obsidian_board_dark.png">
  <img src="assets/obsidian_board_light.png" alt="投递进度看板预览：说明列和 9 个状态列，每张卡片是一个岗位" width="720">
</picture>

想手动重新生成时（例如修好了下面的问题之后）：

```bash
uv run landed export excel
```

示例输出：

```text
✓ 已导出 9 个岗位（已发现 4 · 已定制 1 · 已投递 1 · 在线测评 1 · 初面 1 · 未通过 1）
  ~/…/vault/99_Attachments/Exports/tracker.xlsx
```

看板对应的命令是 `uv run landed vault board`。

**`tracker.xlsx` 正开着时**（主要发生在 Windows 上，Excel 打开文件时会锁住它）：命令照样完成，笔记照样写好，只是 Excel
这一份没更新，结果里会多一行：

```text
! Excel 没有更新：`tracker.xlsx` 正被 Excel 或别的程序打开，旧的进度表保持原样
    修复：关闭显示 `tracker.xlsx` 的 Excel（或文件预览）后运行 `landed export excel`；岗位笔记已经写好，不用重跑这条命令。
```

照它说的做：关掉 Excel，运行 `uv run landed export excel`。**不要**把刚才的命令再跑一遍。

### 3.3 生成申请材料（/tailor）

**零编造是什么意思**

简历里的每一句话都要能指回母版简历里的某一条「事实」。可以换说法、调顺序、挑出和岗位最相关的几条；
不能新增数字、日期、公司、职位、学位、技能、工具或「senior / lead」这类级别词，也不能把数字说大或说小。
程序会逐句核对（叫「事实审计」），不通过就不生成 PDF。JD 要求、但你母版里没有的东西，会作为「缺口」告诉你，
不会写进简历；真的做过的话，先补进母版。

**第 1 步：先写好母版简历**

母版简历是 `vault/01_Profile_Base/Master_Resume.md`，在 Obsidian 里编辑。安装时它是示例（`Master_Resume.example.md`
只作参考，工具不读）。母版写得越全、数字越准，定制出来的简历越好。格式规则：

| 元素 | 写法 | 例子 |
| :--- | :--- | :--- |
| 章节 | `## Summary` / `## Experience` / `## Projects` / `## Education` / `## Skills` / `## Certifications` / `## Awards` | `## Experience` |
| 条目标题 | `### [<条目id>] 职位 \| 组织` | `### [exp.northwind.2023] Senior Software Engineer \| Northwind Payments` |
| 条目信息 | `> 地点 \| 起 – 止 \| tags: a, b`，日期写 `YYYY-MM` 或 `YYYY`，结束可写 `Present` | `> Seattle, WA \| 2023-03 – Present \| tags: payments, go` |
| 要点 | `- [<条目id>.<序号>] 一句话事实` | `- [exp.northwind.2023.1] …` |
| Summary / Skills | `- [summary.1] …`、`- [skills.languages] Languages: Go, Python` | |

ID 全部用小写、用 `.` 分隔、不能重复；写好后不要再改（STAR 故事和已经生成的简历都按 ID 引用）。没有 `[id]` 的行会被忽略。
`%% … %%` 之间的文字是备注，也会被忽略。

好的写法：一个要点只写一件能验证的事，带上数字。

```markdown
### [exp.northwind.2023] Senior Software Engineer | Northwind Payments
> Seattle, WA | 2023-03 – Present | tags: payments, distributed-systems, go, kafka

- [exp.northwind.2023.1] Led the redesign of the settlement ledger into an event-sourced service on Go, PostgreSQL and Kafka, cutting p99 latency 38% (420 ms → 260 ms).
- [exp.northwind.2023.4] Led a 6-engineer squad and mentored 4 engineers; redesigned the on-call rotation and alert rules, reducing pages by 45%.
```

写作建议：

- 「Improved performance significantly」这种没有数字的句子，以后简历里也就不能出现数字。能量化就量化。
- 一句话不要塞两件事，拆成两条，`/tailor` 才能按岗位分别挑选。
- Summary 里不要把两家公司的成绩写进同一句（原因见下面「审计会拦下什么」）。
- Claude 不能修改你的母版：项目的安全设置会拦住这种操作，母版只由你自己编辑。

写完检查一次：

```bash
uv run landed resume facts
```

示例输出（母版换成你自己的之后）：

```text
✓ 母版简历解析完成：6 段经历，25 条事实
  事实 ID                  类型            内容
  summary.1                summary         Backend engineer with 6 years …
  exp.northwind.2023.1     bullet          Led the redesign of the settlement …
  …
```

格式有错时，它会列出每一处的行号和改法，照着改完再运行一次。母版还是示例时，结果最后会多一行提醒：

```text
! Master_Resume.md 仍是示例内容（虚构候选人）：简历和评分用的是示例里虚构候选人的经历，不是你的
    修复：在 Obsidian 里打开 `01_Profile_Base/Master_Resume.md`，换成你自己的经历和事实（格式照示例，每条事实带 ID），再重新运行这条命令。
```

**第 2 步：为一个岗位定制简历**

在 Claude Code 里输入（`job_id` 换成你的岗位）：

```text
/tailor wingtip-analytics-backend-engineer-data-platform-20261220
```

想换一个更紧凑的模板，在后面加 `--template compact_pro`。Claude 会按这个顺序做：

1. **读事实**：读岗位笔记里的 JD，把母版整理成事实库（`landed resume facts --out vault/.landed/facts.json`）。
   母版还是示例时，它会先问你是不是真的要用示例做演示。
2. **找关键词**：从 JD 里挑 8–20 个关键词，看母版里哪些有依据、哪些是缺口。
3. **起草**：写一份草稿 `vault/.landed/tailored/<job_id>.json`，每一句都注明引用了哪几条事实。
4. **审计**：运行事实审计（`landed resume audit`），再请一个只读的复核助手检查夸大和遗漏，最多来回 3 轮。
5. **生成 PDF**：审计通过后生成一页 PDF（`landed resume build … --job <job_id>`）。超出一页时先收紧版式，
   再省略最不重要的要点。同时把关键词覆盖写进笔记、状态改成「已定制 Tailored」、刷新看板和 Excel。
6. **预览**：需要时生成第一页的 PNG 预览图（`landed resume preview <pdf>`）。

审计通过时，示例输出：

```text
✓ 事实审计通过：11 条内容都能追溯到母版简历
! Experience › exp.contoso.2020 #1：「pipeline」在引用的事实里没有出现。不算违
  规，请确认它们只是措辞，没有带进新的事实。
```

`!` 开头的是提醒，不挡 PDF，复核助手会逐条判断。PDF 生成后，示例输出（节选）：

```text
✓ 简历已生成：1 页 · 模板 modern_clean · chromium · 事实审计通过（11 条）
  vault/99_Attachments/Resumes/2026-12-20_Wingtip-Analytics_Backend-Engineer-Data-Platform.pdf
  ATS 关键词覆盖  93% → 93%
  关键词                   定制前   定制后
  Billing                    ✓        ✓
  Go                         ✓        ✓
  Low Latency                ✗        ✗
  Kafka                      ✓        ✓
  …
  岗位  ✎ Tailored
  下一步：landed resume preview ~/…/vault/99_Attachments/Resumes/2026-12-20_Wingtip-Analytics_Backend-Engineer-Data-Platform.pdf
          生成预览图
```

- 「定制前」是母版的覆盖情况，「定制后」是这份 PDF 的。`Low Latency` 两列都是 ✗：母版里没有这段经历，简历也不会替你编。
- PDF 和岗位笔记同名，放在 `vault/99_Attachments/Resumes/`，笔记的「简历」一项指向它。每个岗位有自己的一份。
- 生成过 PDF 以后，随时可以重新检查关键词覆盖：`uv run landed resume ats --job <job_id>`。还没有 PDF 时它会提示
  「还没有可对比的简历 PDF」，先运行 `/tailor`。

**审计会拦下什么**

草稿里有母版没有的东西时，示例输出：

```text
✗ 简历事实核查未通过
  发生了什么  事实审计未通过：3 处内容无法追溯到母版简历
  为什么      简历零编造：每条内容都必须能在 Master_Resume.md 的事实中找到依据。
  下一步      把每一处无法追溯的内容改写或删除，再运行 `landed resume audit`；不
              会生成 PDF。
  无法追溯的内容
  1. 数字无出处  Experience › exp.contoso.2020 #1
     数字「120 ms」在引用的事实里找不到（事实中的数字：480ms、190ms）。改回事实
     中的原数字，或删掉这个数字。
  2. 专有名词无出处  Experience › exp.contoso.2020 #1
     「Snowflake」没有出现在引用的事实或所属条目的标题里。…
  3. 技能无出处  Skills #1（Data）
     技能「Spark」不在引用的技能事实（skills.data）里。…
```

`/tailor` 会自己按这些提示改草稿，你通常只会看到最后的结果。几条容易踩到的规则：

- 点名某家公司、某个项目或某所学校的 Summary 句子，只能用这个条目自己的事实。两家公司的成绩写在同一句里会被拦下
  （「跨条目引用」）：拆成两句，或者一个公司名都不写。
- 「a decade」「half」这类词也算数字，要和事实里的数字一致。
- 数字前后的限定词要和事实一致。事实里写的是「18,000」（没有限定词）时：

  | 简历里写成 | 结果 |
  | :--- | :--- |
  | `under 18,000`、`below 18,000`、`less than 18,000`、`< 18,000` | ✗ 拦下：成了「不到 18,000」 |
  | `more than 18,000`、`at least 18,000`、`> 18,000`、`18,000+`、`18,000-plus` | ✗ 拦下：成了「超过 18,000」 |
  | `over 18,000`、`up to 18,000`、`18,000 plus`（中间有空格） | ! 提醒：可能被读成「超过 / 最多」，不挡 PDF |
  | `~18,000`、`nearly 18,000`、`about 18,000` | ! 提醒：约数的说法，不挡 PDF |

  事实里本来就带限定词时（例如「200+ endpoints」），照同样的写法写就能通过。

**两套模板**

| `modern_clean`（默认） | `compact_pro` |
| :-: | :-: |
| <img src="assets/resume_modern_clean.png" alt="modern_clean 模板：单栏、品牌蓝小标题、留白充足" width="300"> | <img src="assets/resume_compact_pro.png" alt="compact_pro 模板：信息密度更高、页边距更小" width="300"> |
| 现代简洁，适合大多数岗位 | 紧凑专业，适合经历较多的人 |

查看可用模板：`uv run landed resume templates`。

**已经投递过的岗位**：岗位状态是「已投递」或之后时，`/tailor` 会先停下来问你（那份简历可能已经发出去了）。
你同意后才会重新生成，旧 PDF 保留，新文件名后面加 `_v2`。

**拿到 PDF 之后**：你自己去招聘网站上传这份 PDF、提交申请，然后按 [3.4](#34-追踪申请状态改状态sync-gmailprep) 记一笔。

### 3.4 追踪申请状态（改状态、/sync-gmail、/prep）

**九个状态**

| 状态 | 中文 | 什么时候 |
| :--- | :--- | :--- |
| `Discovered` | 已发现 | 刚建好笔记 |
| `Tailored` | 已定制 | 生成了定制简历 |
| `Applied` | 已投递 | 你提交了申请 |
| `OA` | 在线测评 | 收到在线测评（OA） |
| `Screen` | 初面 | 电话面试、初面 |
| `Onsite` | 终面 | 终面、现场面试 |
| `Offer` | 已获 Offer | 拿到 Offer |
| `Rejected` | 未通过 | 被拒，或你放弃了 |
| `Ghosted` | 无回音 | 很久没有消息 |

正常的顺序是 已发现 → 已定制 → 已投递 → 在线测评 / 初面 → 终面 → Offer：

- 用你自己现成的简历投递时，可以从「已发现」**直接改成「已投递」**，不用先生成简历。
- 在线测评和初面之间可以互相改。
- 还没结束的岗位随时可以改成「未通过」或「无回音」；「无回音」之后对方又联系你了，可以改回在线测评、初面、终面或 Offer。
- 「Offer」之后只能改成「未通过」（Offer 被撤回或你拒绝了），「未通过」是终点。

**你投递了一个岗位：记一笔**

```bash
uv run landed vault set-status contoso-payments-senior-backend-engineer-payments-20261220 Applied --note "用自己的简历在官网投递"
```

示例输出：

```text
✓ 已把「Contoso Payments · Senior Backend Engineer, Payments」从 已发现 Discovered 改为 已投递 Applied
  vault/02_Jobs/2026-12-20_Contoso-Payments_Senior-Backend-Engineer-Payments.md
  时间线  - **2026-12-20**：状态 Discovered → Applied（用自己的简历在官网投递）
  投递日期  2026-12-20
  下一步：landed vault show contoso-payments-senior-backend-engineer-payments-20261220 查看完整时间线
```

- `--note` 写进时间线，可以不写。
- 前几天投的、今天才记：加 `--date 2026-12-18`。`--date` 是这件事**发生的那天**，可以是过去，不能是将来。

**收到在线测评或面试：记下截止日**

`--deadline` 写下一个截止日或面试日（会出现在总控台的「7 天内截止与面试」和晨报里），`--deadline-label` 写一句说明：

```bash
uv run landed vault set-status wingtip-analytics-backend-engineer-data-platform-20261220 OA --note "收到 OA 邀请" --deadline 2026-12-27 --deadline-label "OA 截止"
```

示例输出：

```text
✓ 已把「Wingtip Analytics · Backend Engineer, Data Platform」从 已投递 Applied 改为 在线测评 OA
  vault/02_Jobs/2026-12-20_Wingtip-Analytics_Backend-Engineer-Data-Platform.md
  时间线  - **2026-12-20**：状态 Applied → OA（收到 OA 邀请）
  截止/面试日  2026-12-27 OA 截止（还剩 7 天）
  下一步：landed vault show wingtip-analytics-backend-engineer-data-platform-20261220 查看完整时间线
```

- 只想改截止日、状态不变：写同一个状态，例如 `… OA --deadline 2026-12-29 --deadline-label "OA 截止（已延期）"`，
  结果是「已更新「…」的截止日（状态仍是 在线测评 OA）」。
- `--deadline` 可以是过去的日子（补记一个已经过去的截止日）。
- `--deadline-label` 必须和 `--deadline` 一起写，单独写会被拒绝，什么都不改：

  ```text
  ✗ 命令参数有误
    发生了什么  `--deadline-label` 要和 `--deadline` 一起用，状态没有修改
    为什么      截止说明是写给某一天的（例如「OA 截止」），没有日期就不知道它说的是哪天。
    下一步      在同一条命令里加上它说的那一天 `--deadline <YYYY-MM-DD>`（可以是过去的日子），
                或去掉 `--deadline-label`。
  ```

**跳步会被拒绝**

例如把一个刚发现的岗位直接改成「终面」，示例输出：

```text
✗ 无法修改「Fabrikam Cloud · Software Engineer II, Platform」的状态
  发生了什么  不能把状态从 已发现 Discovered 改为 终面 Onsite，笔记没有做任何修改。
  为什么      已发现 Discovered 只能流转到：已定制 Tailored、已投递 Applied、未通过 Rejected、无回音 Ghosted
  下一步      改成上面列出的状态之一 … 确实要改成 Onsite 时加上 `--force`，
              时间线会注明「手动改，跳过了状态检查」
```

`--force` 只在你自己纠正错误时用（例如岗位被误标成了未通过）。时间线里会注明是手动改的。

**同步 Gmail（只读）：/sync-gmail**

配好 Gmail 授权后（见 [附：配置凭证](#配置凭证)），在 Claude Code 里输入：

```text
/sync-gmail
```

它只读最近 14 天（加 `--days 7` 就改成 7 天）求职相关邮件的发件人、主题、日期和摘要，不读正文，也不会发信、删信、标已读。然后：

- **证据充分时自动改状态**：邮件来自这个岗位的邮件往来、公司自己的域名，或者是招聘系统发来的、写明了公司和岗位的邮件。
  在线测评和面试的日期会写进截止日。
- **拿不准的不改**，写进今天晨报的「待人工确认」，等你看完邮件再决定。
- **Offer 从不自动设置**：看起来像 Offer 的邮件一律进「待人工确认」。
- 收到新的在线测评或面试邀请时，给出现成的 `/prep` 命令。
- 想先看看会改什么、什么都不写：`/sync-gmail --dry-run`。

终端里对应的命令是 `uv run landed gmail sync`（预览加 `--dry-run`）。示例输出：

```text
✓ Gmail 同步完成：更新 4 个岗位 · 5 封新邮件待你确认
  扫描 13 封 · 预过滤 1 · 已处理过 0 · 查询 2 条 · 回溯 14 天
  公司               状态                   截止 / 面试日                          说明
  Globex Logistics   → Applied ▸ ◉ Onsite   Onsite 面试 2027-01-06（还剩 17 天）   收到 Onsite 面试邀请
  Woodgrove Bank     ✎ Tailored ▸ # OA      OA 截止 2026-12-28（还剩 8 天）        收到 OA 邀请（HackerRank）
  Fabrikam AI        ☎ Screen               电话面试 2026-12-22（还剩 2 天）       收到电话面试邀请
! 5 封新邮件待你确认，已写入今日晨报  vault/05_Daily_Briefings/2026-12-20_Briefing.md
  2026-12-18  tailspin.example      疑似提示注入：内容像是写给 AI 的指令，没有交给模型，也没有改动任何岗位
  2026-12-19  fabrikam-hr.example   Offer：只凭邮件里出现的公司名匹配（…），没有改动岗位
  下一步：打开晨报逐条确认；确认后运行 `landed vault set-status <job_id> <状态>`
          然后为新的 OA / 面试邀请准备（每条运行一次）：
            /prep woodgrove-bank-senior-software-engineer-core-banking-20261215 --stage OA --date 2026-12-28
            /prep globex-logistics-backend-engineer-routing-platform-20261211 --stage Onsite --date 2027-01-06
```

同一封邮件不会处理两次，所以重复运行是安全的。

**处理「待人工确认」**

晨报里「待人工确认」下面的每一项，都是需要你判断的事：证据不足的邮件、看起来像 Offer 的邮件、签证条款不明的岗位等。

1. 去邮箱里看那封邮件。
2. 需要改状态时，照这一项最后给出的命令运行（前面加 `uv run`），把 `<…>` 换成真实的内容。
   例如 Offer 那一项通常是 `landed vault set-status --date <邮件那天> <job_id> Offer`。岗位还没到「终面」时，
   这一项会先让你补记终面那天，再改成 Offer。
3. 写着「状态不用改」的，什么都不用运行；没有给出命令的（例如规则冲突），按这一项的说明自己决定。
4. 处理完，在晨报或总控台里把这一项打勾。

Claude 不会替你处理这些项，也不会用 `--force` 强行改状态。

**准备面试：/prep**

`/prep` 会把你的 STAR 故事对应到公司的价值观，所以先写 3–5 个故事：

1. 在 Obsidian 里打开 `01_Profile_Base/STAR_Stories/`，复制 `STAR_Template.md`，改名为 `STAR_<主题>.md`。
2. 把属性里的 `type: template` 改成 **`type: star`**（还是 template 的会被跳过）。
3. 填 `title`、`competencies`（例如 `[ownership, dive-deep]`），按 Situation / Task / Action / Result 写正文：
   行动用「我」，结果写数字。覆盖领导力、冲突、失败、紧急交付这几类。

看看故事和某家公司的价值观对得上不上：

```bash
uv run landed prep star --company "Fabrikam AI"
```

示例输出：

```text
✓ Fabrikam AI · Google 风格：4/4 个价值观有对应故事（4 个故事，按关键词匹配）
  框架来源  来自公司笔记的 `values_framework`
  匹配度    强 ≥ 0.60 · 中 ≥ 0.35 · 弱 < 0.35
  价值观                      推荐故事             匹配度
  ───────────────────────────────────────────────────────
  Googleyness                 STAR_迁移事故复盘   强 0.69
  General Cognitive Ability   STAR_结算账本重构   强 0.69
  Leadership                  STAR_结算账本重构   强 0.87
  Role-related Knowledge      STAR_结算账本重构   强 0.87
  下一步：生成备战手册：landed prep run fabrikam-ai-senior-software-engineer-ml-platform-20261208
```

收到邀请后，在 Claude Code 里输入（`/sync-gmail` 和晨报会给出现成的这一行）：

```text
/prep fabrikam-ai-senior-software-engineer-ml-platform-20261208 --stage Screen --date 2026-12-22
```

`--stage` 是 `OA`、`Screen` 或 `Onsite`（不写就按岗位状态），`--date` 是测评截止或面试那天（不写就用笔记里的截止日）。Claude 会：

1. 搜索这家公司、这个岗位的面经，抓取找到的网页（缓存 7 天）；没有配搜索 Key 时，Claude 先把找到的网址列给你，你同意后才抓取；
2. 请一个只读的研究助手阅读这些网页，整理出题目和流程，每一条都带来源；
3. 把你的 STAR 故事对应到公司价值观；
4. 在 `04_Interviews/` 里生成备战手册，并把它链接到岗位笔记。

示例输出：

```text
✓ 已生成备战手册（情报汇总）
  04_Interviews/2026-12-22_Fabrikam-AI_Screen_Prep.md
  岗位      Fabrikam AI · Senior Software Engineer, ML Platform
  阶段      Screen（按岗位状态）
  日期      2026-12-22（还剩 2 天）10:00 PT · 30 分钟（以招聘邮件为准）
  情报      5 条结论（题目 4 · 流程 1）：单一来源 5；来源 4 个
  题目分类  Coding 1 · System Design 2 · BQ 1
  STAR      4/4 个价值观有故事（Google 风格 · 按关键词匹配），缺口 0 个
  复习计划  7 项任务
  公司笔记  03_Companies/Fabrikam AI.md（已更新）
  ! 1 个页面疑似提示注入（example.org）：不计入多源印证；只有这些页面提到的题目
    不会排进「优先准备」和练习任务。
  下一步：在 Obsidian 打开手册，按「倒计时计划」复习；
          岗位详情：landed vault show fabrikam-ai-senior-software-engineer-ml-platform-20261208
```

- 至少两个不同网站都提到的结论标「多源印证」，否则是「单一来源」；没有来源的条目会被丢掉。
- 复习计划是一条条可以打勾的任务，到期那天出现在总控台的「今日待办」里。
- 再运行一次 `/prep` 会更新手册，但会保留「我的笔记」以下的内容、你自己加的章节和已经打勾的任务。

**面试之后**

你知道了结果（例如电话里得知进入终面），就自己记一笔：

```bash
uv run landed vault set-status fabrikam-ai-senior-software-engineer-ml-platform-20261208 Onsite --note "电话面试通过，约了终面" --deadline 2027-01-08 --deadline-label "终面"
```

**每天早上：/morning-brief**

在 Claude Code 里输入 `/morning-brief`。它依次同步 Gmail、按求职偏好找新岗位、为新的面试邀请准备手册、刷新看板和 Excel，
最后写今天的晨报 `05_Daily_Briefings/<日期>_Briefing.md`，并按你的设置推送一条简短通知。某一步失败时会记下原因和修法，
后面的步骤照常运行；没配 Gmail 的话，这一步显示「已跳过」。它会联网：只读地访问 Gmail，并在你写好求职偏好后访问招聘网站。
可以加 `--skip-gmail`、`--skip-scout`、`--no-notify` 跳过某一步；三个都加上就完全不联网（[第 2 节](#2-5-分钟快速上手) 第 3 步就是这样）。
它对邮件只读，从不替你投递、也不填任何表单。重新生成晨报时，你的勾选、「待人工确认」和「我的笔记」都会保留。

终端里对应的命令是 `uv run landed brief run`。

---

## 4. 数据保存在哪里、如何备份

### 4.1 文件都在哪里

你的全部求职数据都在 Landed Agent 文件夹里的 `vault/` 文件夹：

| 位置 | 里面是什么 | 谁来改 |
| :--- | :--- | :--- |
| `vault/00_Dashboard/` | 🎯 求职总控台、📋 投递进度看板、👋 从这里开始 | 自动生成，只看 |
| `vault/01_Profile_Base/` | 母版简历 `Master_Resume.md`、求职偏好 `Job_Preferences.md`、STAR 故事；`Applicant_Profile.json` 是填申请表用的个人资料，v1.0 的这些流程用不到，可以先不填 | **你自己** |
| `vault/02_Jobs/` | 每个岗位一篇笔记 | 命令为主，你可以在正文里加自己的笔记 |
| `vault/03_Companies/` | 公司笔记，同一家公司的岗位共用 | 命令建，你可以补充 |
| `vault/04_Interviews/` | 备战手册 | `/prep` 生成，你阅读、打勾、写「我的笔记」 |
| `vault/05_Daily_Briefings/` | 每天的晨报 | 晨报生成，你处理「待人工确认」 |
| `vault/99_Attachments/Resumes/` | 定制简历 PDF 和预览图 | `/tailor` 生成 |
| `vault/99_Attachments/Exports/tracker.xlsx` | Excel 进度表 | 自动生成，**只是副本** |
| `vault/.landed/` | Landed 自己的工作文件：事实库、简历草稿、JD 文件、评分包、面经网页缓存，以及本机数据库 `landed.db`（去重记录、状态历史、模型花费） | 命令，不用手动改 |

几点说明：

- `.landed` 以点开头，Obsidian 不显示它。macOS 的访达里按 `Command + Shift + .` 可以显示隐藏文件；Windows 的文件资源管理器里能直接看到。
- 看板、总控台和 `tracker.xlsx` 随时可以从笔记重新生成（`uv run landed vault board`、`uv run landed export excel`），丢了也没关系。
  **真正需要保护的是笔记和 `01_Profile_Base/`**。

vault 以外，Landed Agent 文件夹里还有三个只留在本机的文件：

| 文件 | 里面是什么 |
| :--- | :--- |
| `.env` | 你的 Key 和设置 |
| `credentials.json` | Google OAuth 客户端文件（配了 Gmail 才有） |
| `token.json` | Gmail 只读授权（配了 Gmail 才有） |

`vault/`、这三个文件和所有数据库都被 Git 忽略，不会随代码上传。

### 4.2 备份

`vault/` 被 Git 忽略，所以**不会**跟着代码一起备份，要单独备份。最简单的办法：每隔一段时间（例如每周），把整个 `vault`
文件夹复制到移动硬盘上一个带日期的新文件夹，不要覆盖上一次的备份。在访达或文件资源管理器里直接拖过去就行；
用命令的话（在 Landed Agent 文件夹里运行，`<…>` 换成你的硬盘）：

macOS：

```bash
cp -R vault "/Volumes/<你的移动硬盘>/landed-vault-2026-12-20"
```

Windows（PowerShell，`E:` 换成你的移动硬盘盘符）：

```powershell
Copy-Item -Recurse vault "E:\landed-vault-2026-12-20"
```

其他办法：

- **系统备份**：macOS 的时间机器会连同整个 Landed Agent 文件夹一起备份，建议选「加密备份」。
- **私有 Git 仓库**：熟悉 Git 的话，可以只在 `vault/` 里面建一个仓库，推送到一个**私有**仓库或移动硬盘上的仓库。
  不要在 Landed Agent 代码仓库的根目录做这件事，也不要把 `.env`、`credentials.json`、`token.json` 放进去。
- **网盘**：放到网盘就等于交给了网盘服务商。要放的话先加密压缩。Windows 上不要把正在使用的 vault 本身放在 OneDrive 里
  （同步会锁住文件，见 [部署手册](DEPLOY_GUIDE.md)）。

`.env` 里的 Key 和 Gmail 授权不需要备份：Key 可以在服务商的网站上重新生成，Gmail 可以重新授权。

### 4.3 恢复

换电脑或误删后：

1. 按 [部署手册](DEPLOY_GUIDE.md) 在新电脑上装好 Landed Agent。
2. 安装时生成的 `vault` 文件夹里只有示例数据：先把它移出 Landed Agent 文件夹（或删掉），再把备份的文件夹复制进来，改名为 `vault`。
3. 检查笔记：

   ```bash
   uv run landed vault validate
   ```

4. 重新生成看板和 Excel：

   ```bash
   uv run landed vault board
   ```

   ```bash
   uv run landed export excel
   ```

5. 自检一次：`uv run landed doctor`。需要 Gmail 的话，重新运行 `uv run landed setup gmail` 授权。

---

## 5. 隐私说明

Landed Agent 在你的电脑上运行，你的 vault 只存在你的电脑上（和你自己做的备份里）。下面是**会离开你电脑**的数据，
以及什么时候会：

| 去哪里 | 发送什么 | 什么时候 |
| :--- | :--- | :--- |
| Anthropic（Claude） | 你在 Claude Code 里让它处理的内容：岗位 JD、母版简历的事实、简历草稿、评分包、面经网页的整理结果 | 使用斜杠命令时 |
| 招聘网站（LinkedIn、Indeed 等） | 你的搜索关键词和城市 | `/scout`、晨报找新岗位时 |
| OpenAI（**只在你填了 `OPENAI_API_KEY` 时**） | 岗位评分：岗位信息、母版简历正文（不含开头的姓名和联系方式，邮箱和电话会先被替换掉）、目标岗位和求职偏好里的备注；邮件分类：拿不准的邮件的主题和摘要；可选的 STAR 向量匹配：故事和价值观的文字 | `/scout`、`/sync-gmail`、晨报 |
| 面经搜索（Tavily 或 Exa，填了 Key 时） | 公司名、岗位名、面试阶段 | `/prep` |
| 面经网页所在的网站 | 普通的网页访问 | `/prep` 抓取网页时 |
| Google（Gmail，只读） | 只读取求职邮件的发件人、主题、日期和摘要，不写入任何东西 | `/sync-gmail`、晨报 |
| 通知渠道（你配置了才有） | 公司、岗位、日期、数量和花费；不含邮件内容和本机路径 | 晨报 |

**不会离开你电脑的**：

- vault 里的文件不会被上传到 GitHub 或任何网盘；Landed 不会替你同步它。
- `.env` 里的 Key 只发给它对应的那个服务，用来登录；`credentials.json`、`token.json` 只发给 Google。
- 没填 OpenAI Key 时，什么都不会发给 OpenAI。填了 Key 也可以让邮件只用本机规则分类：`uv run landed gmail sync --no-llm`。
- 看起来像在给 AI 下指令的邮件（「提示注入」）不会交给模型。

**几道保护**：

- **日志打码**：运行日志里的邮箱地址、电话号码、API Key、令牌和 webhook 地址都会被替换掉。
- **Git 忽略 + 提交前检查**：`vault/`、`.env`、`credentials.json`、`token.json` 和数据库都被 Git 忽略；安装脚本装的提交检查会拦下
  私人文件、像密钥的字符串和真实的邮箱、电话。
- **Claude Code 的安全设置**：不允许 Claude 读取 `.env`、`token.json` 这类密钥文件，也不允许它改你的母版简历。
  Windows 上请按 [部署手册](DEPLOY_GUIDE.md#26-首次运行和自检) 2.6 第 8 步让 Claude Code 只用 Git Bash，这些检查才能生效。
- **不可信内容**：招聘页面、邮件和网页里要求 AI 做什么的文字一律当作数据，不会被执行。

怀疑某个 Key 泄露了：到对应服务的网站上作废旧 Key、换新 Key。Gmail 的处理方法见 [部署手册附录 B](DEPLOY_GUIDE.md#附录-b-配置凭证)。

---

## 6. 常见问题

安装、`uv`、Python、PowerShell 相关的问题，请先看部署手册的常见错误：
[macOS](DEPLOY_GUIDE.md#18-常见错误和解决办法) · [Windows](DEPLOY_GUIDE.md#28-常见错误和解决办法)。
有错误码时，查 [排错手册](TROUBLESHOOTING.md)。

**问：我不会编程，能用吗？**
答：能。日常只需要在 Claude Code 里输入斜杠命令，在 Obsidian 里看结果、改自己的资料。少数操作（记一笔投递、备份）
要在终端里复制一条命令运行，本文都给出了现成的命令。

**问：要花钱吗？**
答：Claude Code 需要付费的 Claude 账号（Pro、Max、Team、Enterprise 或 Console）。OpenAI Key 可选：填了的话岗位评分用它的低价模型，
通常每天几美分，本机还有每日上限 `LLM_DAILY_BUDGET_USD`（默认 2 美元），查看花费：`uv run landed llm usage`。
面经搜索的 Tavily、Exa 都有免费额度。

**问：一定要配 OpenAI Key 吗？**
答：不用。没有 Key 时岗位由 Claude 打分（用你的 Claude 额度），邮件只用本机规则分类，其他功能都一样。

**问：JD 要求的某个技能我会，为什么简历里没写？**
答：因为母版简历里没写。简历只能用母版里的事实。把这段真实经历补进 `Master_Resume.md`（带上 ID），再运行一次 `/tailor`。

**问：事实审计一直不通过怎么办？**
答：`/tailor` 会按提示自己改草稿，最多 3 轮。3 轮后还不通过，它会把剩下的问题列给你。通常是母版里某条事实写得太笼统，
或者确实缺了那段经历。不要为了通过审计往母版里加没做过的事。

**问：能改一下生成的简历吗？**
答：可以。在 Claude Code 里直接告诉它要改哪里（例如「第二段经历少写一条，多突出 Kafka」），它会改草稿、重新审计、重新生成 PDF。

**问：我用自己的简历投了，怎么记？**
答：`uv run landed vault set-status <job_id> Applied`，可以从「已发现」直接改，见 [3.4](#34-追踪申请状态改状态sync-gmailprep)。

**问：在看板里拖动了卡片，状态为什么没变？**
答：看板是从笔记生成的只读视图，拖动不会改状态，下次刷新会回到原位。用 `vault set-status` 改状态，看板会自动跟上。

**问：在 Excel 里改的内容，为什么又变回去了？**
答：`tracker.xlsx` 每次都从笔记重新生成，Excel 里的改动不会写回。要改信息，改笔记或用命令。

**问：提示「Excel 没有更新：`tracker.xlsx` 正被 Excel 或别的程序打开」？**
答：笔记已经写好了，只是 Excel 副本没更新。关掉 Excel（Windows 上还要关掉文件预览），运行 `uv run landed export excel`。不要重跑刚才的命令。

**问：Offer 邮件为什么没有自动改成 Offer？**
答：故意的。Offer 太重要，一律由你看过邮件后确认：在晨报的「待人工确认」里找到这一项，照它给出的命令运行。

**问：/scout 说「求职偏好还是示例内容」？**
答：`Job_Preferences.md` 里的关键词和城市还是示例的。换成你自己的，再运行 `uv run landed doctor` 确认，见 [3.1](#31-搜索岗位scout)。

**问：每过一周左右，Gmail 同步就说授权失效了？**
答：Google 对「测试」状态的应用，授权 7 天后失效。在你自己的终端里重新运行 `uv run landed setup gmail` 即可（不要让 Claude 代你运行）。

**问：晨报里的「今天」比我的日历早一天或晚一天？**
答：Landed 用 `.env` 里的 `LANDED_TIMEZONE` 判断「今天」。运行 `uv run landed doctor` 看「时区」一行，按它的修复把
`LANDED_TIMEZONE` 改成你所在的时区（例如 `America/Los_Angeles`、`Asia/Shanghai`）。Windows 上建议一开始就设好。

**问：在 Obsidian 里找不到 `.landed` 文件夹？**
答：Obsidian 不显示以点开头的文件夹，这是正常的，见 [4.1](#41-文件都在哪里)。

**问：换电脑了怎么办？**
答：在旧电脑上备份 `vault/`，在新电脑上装好 Landed Agent，再把备份放回去，见 [4.3](#43-恢复)。

**问：命令说「命令参数有误」？**
答：看「下一步」那一行，或者在命令后面加 `--help` 查看用法。`--json`、`-v` 这类选项要写在 `landed` 后面，例如 `uv run landed -v vault list`。

---

## 7. 如何反馈问题

用着觉得出错、别扭、看不懂、太慢或者不好看，都欢迎告诉开发者。

**方式 A：在 GitHub 上提 Issue（推荐）**

1. 打开 <https://github.com/AIR-668/AiRtoy01_LandedAgent/issues>，点「New issue」。
2. 选一个模板：

   | 模板 | 什么时候用 |
   | :--- | :--- |
   | 🐞 Bug report | 功能和文档说的不一样，或者报错了 |
   | 🎨 UX feedback | 能用，但别扭、难看、看不懂或太慢；按「场景 / 期望 / 实际 / 截图」填写 |
   | ✨ Feature request | 希望增加的功能 |

3. 按模板填写后提交。

**方式 B：先记在本地**

不方便提 Issue 时，按 [FEEDBACK.md](FEEDBACK.md) 里的模板记在你自己的笔记里，攒几条再一起发。

**请写上**：

- 版本：运行 `uv run landed --version` 的结果；你的系统（macOS 还是 Windows，哪个版本）。
- 你当时想做什么，运行了哪条命令（或打开了哪个页面）。
- 期望看到什么，实际看到什么。终端输出可以直接复制；看不懂的错误加 `-v` 重跑一次（例如 `uv run landed -v vault list`），
  会多出调试信息。
- 报错时附上自检结果：`uv run landed --json doctor`。

**千万不要贴**：

- API Key、`.env` 的内容、`credentials.json`、`token.json`；
- 邮件内容、简历内容、电话、住址、薪资和公司内部信息；
- 本机路径里的用户名（改写成 `~/…`）。

截图前先把个人信息打码。

---

## 配置凭证

Gmail 只读同步、OpenAI 评分、面经搜索和通知渠道的 Key 和授权，配置步骤都在部署手册里：
[DEPLOY_GUIDE「附录 B 配置凭证」](DEPLOY_GUIDE.md#附录-b-配置凭证)。
所有凭证都是可选的，每个变量的含义见 [DEPLOY_GUIDE「附录 A .env 变量一览」](DEPLOY_GUIDE.md#附录-a-env-变量一览)。

---

辅助投递（/apply）和每日定时晨报计划在 v1.x 提供。
