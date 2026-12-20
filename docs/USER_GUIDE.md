# Landed Agent 使用指南（v1.0）

> 写给第一次使用 Landed Agent 的你。按真实的操作顺序排列：每一步都有可以直接复制的命令、
> 应该看到的结果，以及常见错误和修法。示例里的人、公司、邮箱和电话都是虚构的。

> [!TIP]
> **15 分钟上手路线**（用示例数据，不需要任何 API Key）
>
> 1. 安装：`bash scripts/setup.sh`（约 5 分钟，见 [§2](#2-一次性准备)）
> 2. 自检：`uv run landed doctor`（1 分钟，见 [§2](#2-一次性准备)）
> 3. 用 Obsidian 打开 `vault/`，装好 Dataview、Kanban、Tasks（约 5 分钟，见 [§3](#3-打开-obsidian-vault)）
> 4. 在 Claude Code 里运行 `/tailor litware-cloud-software-engineer-ii-storage-services-20261219`，
>    给示例岗位生成一页简历（约 3 分钟，见 [§6](#6-每日使用流程)）
> 5. 回到 🎯 求职总控台，看到 Litware Cloud 变成 📄 已定制 Tailored（1 分钟）
>
> 再用 15 分钟把示例资料换成你自己的（[§4](#4-填写个人资料)）。这样 30 分钟内，你就能在
> Obsidian 里看到总控台，并且有了第一份按岗位定制的简历。

## 目录

1. [这个工具能帮你做什么](#1-这个工具能帮你做什么)
2. [一次性准备](#2-一次性准备)
3. [打开 Obsidian Vault](#3-打开-obsidian-vault)
4. [填写个人资料](#4-填写个人资料)
5. [配置凭证](#5-配置凭证)
6. [每日使用流程](#6-每日使用流程)
7. [命令参考](#7-命令参考)
8. [定时晨报](#8-定时晨报)
9. [隐私与安全](#9-隐私与安全)
10. [成本控制](#10-成本控制)
11. [常见问题与排错](#11-常见问题与排错)
12. [给开发者反馈](#12-给开发者反馈)

---

## 1. 这个工具能帮你做什么

Landed Agent 是一个在你电脑上运行的求职助手。所有数据都放在一个 Obsidian 文件夹（vault）里；
你在 Claude Code 里输入 slash 命令（`/scout`、`/tailor` 等），它调用 `landed` 命令行工具完成具体的事。

### 1.1 五大工作流一图看懂

```mermaid
flowchart LR
    S["🧭 /scout<br/>岗位雷达"] --> V[("Obsidian vault<br/>唯一数据源")]
    V --> T["✂️ /tailor<br/>零编造的一页简历"]
    T --> A["📨 /apply<br/>辅助投递，你来点提交"]
    A --> V
    G["📬 /sync-gmail<br/>只读邮件同步"] --> V
    G -- "收到 OA / 面试邀请" --> P["🧠 /prep<br/>备战手册"]
    P --> V
    MB["☀️ /morning-brief<br/>每日晨报（只读）"] -.-> S
    MB -.-> G
    MB -.-> P
    V --> D["🎯 总控台 · 📋 看板 · 📊 Excel"]
```

| 工作流 | 命令 | 做什么 | 联网 / 花钱 |
| :--- | :--- | :--- | :--- |
| 🧭 岗位雷达 | `/scout` | 按你的求职偏好抓取新岗位，过滤、去重、按技能 / 签证 / 薪资打分，A / B 级岗位写进 `02_Jobs/` | 访问招聘网站；打分用 OpenAI 低价模型，或用 Claude |
| ✂️ 定制简历 | `/tailor <job_id>` | 只用你母版简历里的事实改写措辞，事实审计通过后生成一页 PDF | 只用 Claude，不访问其他网站 |
| 📨 辅助投递 | `/apply <job_id>` | 在独立的求职 Chrome 里填好申请表，停在提交前，等你决定 | 打开招聘网站；开放题草稿可选用 OpenAI |
| 📬 邮件同步 | `/sync-gmail` | 只读你的 Gmail，识别确认信、OA、面试、拒信、Offer；证据充分时更新岗位状态，Offer 只提醒、由你确认 | Gmail 只读；拿不准的邮件可选用 OpenAI 分类 |
| 🧠 面试准备 | `/prep <job_id>` | 搜索面经、抓取网页，生成带来源和倒计时复习计划的备战手册 | Tavily / Exa 搜索和网页；Claude 汇总 |

`/morning-brief`（☀️ 晨报）每天把邮件同步、岗位雷达、面试准备串起来跑一遍，写出当天的晨报，
并推送一条简短通知。它是只读的，**从不投递，也不填任何表单**。

### 1.2 五条安全承诺

| 承诺 | 具体含义 |
| :--- | :--- |
| 简历零编造 | 每一行都要能追溯到 `Master_Resume.md` 里的一条事实；事实审计不通过就不生成 PDF |
| Gmail 只读 | 只申请 `gmail.readonly`；不发送、不删除、不标记、不归档任何邮件 |
| 不会替你乱投 | 默认 `APPLY_MODE=assist`：最终的「提交」永远由你决定；定时任务永远不投递 |
| 隐私隔离 | `vault/`、`.env`、`credentials.json`、`token.json`、`*.db` 永远不进 Git |
| Excel 只是派生 | 数据只从 vault 流向 `tracker.xlsx`，在 Excel 里改的内容不会写回 |

### 1.3 vault 里有什么

| 文件夹 | 用途 | 你要做什么 |
| :--- | :--- | :--- |
| `00_Dashboard/` | 🎯 求职总控台、📋 投递进度看板、👋 从这里开始 | 只看 |
| `01_Profile_Base/` | 母版简历、申请资料、求职偏好、STAR 故事 | **最重要，先填这里**（§4） |
| `02_Jobs/` | 每个岗位一篇笔记，状态在 frontmatter 里 | 基本由 Landed Agent 维护 |
| `03_Companies/` | 公司笔记，同一公司的多个岗位共用 | 偶尔补充 |
| `04_Interviews/` | 备战手册 | 阅读、打勾、写「我的笔记」 |
| `05_Daily_Briefings/` | 每日晨报 | 阅读，处理「待人工确认」 |
| `99_Attachments/` | 定制简历 PDF、投递回执、Excel 导出 | 只看 |

---

## 2. 一次性准备

### 2.1 你需要准备

| 需要 | 用途 | 说明 |
| :--- | :--- | :--- |
| 一台 Mac（macOS） | 运行全部功能 | 通知和定时任务用的是 macOS 自带的功能 |
| Git | 下载代码 | 终端里运行 `git --version`；没有时 macOS 会提示安装命令行工具 |
| Claude Code（已登录） | 运行 `/scout`、`/tailor` 等 slash 命令 | 按 Claude Code 官方文档安装，运行 `claude` 登录一次 |
| Obsidian | 查看总控台、看板、晨报 | 从 Obsidian 官网下载 |
| Google Chrome | `/apply` 用的独立求职浏览器 | 只在投递时需要 |
| Homebrew（可选） | 安装 `pango`，让简历用 WeasyPrint 渲染 | 不装也能生成 PDF（自动改用 Chromium） |

### 2.2 下载代码并运行安装脚本

```bash
git clone <仓库地址> landed-agent
cd landed-agent
bash scripts/setup.sh
```

之后本指南里的所有命令，都在这个文件夹（有 `README.md` 的那一层）里运行。

`setup.sh` 可以重复运行，不需要 `sudo`，也不会删除任何文件。它依次做 7 件事：

1. 找 `uv`（Python 包管理器），没有就用官方安装脚本安装；
2. `uv sync --all-extras` 安装全部 Python 依赖；
3. 安装 Playwright Chromium（备用的 PDF 渲染器，也是投递时填表要用的浏览器驱动）；
4. 把 `vault_template/` 复制成 `vault/`（已有的文件不动），并把 `Master_Resume.example.md`、
   `Applicant_Profile.example.json` 复制成你要编辑的 `Master_Resume.md`、`Applicant_Profile.json`
   （`Job_Preferences.example.md` 不复制，见下文）；
5. 用 `.env.example` 创建 `.env`（权限 600；已有 `.env` 时不动它）；
6. 安装 pre-commit 隐私钩子（阻止私人数据进入 Git）；
7. 检查 `pango`。

最后几行应该类似（这些是脚本里固定的提示文字）：

```text
✓ 已用 vault_template/ 补齐 vault/（已有的文件不动）
✓ 个人资料文件已就绪（新复制了 2 份 *.example.*，求职偏好除外；请改成你的真实信息）
✓ 已用 .env.example 创建 .env（chmod 600）；请填写你的 Key
✓ pre-commit 钩子已安装
! 没有找到 pango。修复：brew install pango。没有它时，简历 PDF 改用 Playwright Chromium 生成（RESUME_RENDERER=auto）。

下一步
  1. 用 Obsidian 打开 ~/…/landed-agent/vault，启用 Dataview、Kanban 和 Tasks 插件。
  2. 写你自己的求职偏好（/scout 和晨报按它抓取岗位）：复制示例，再改关键词、城市和签证情况。
     cp -n vault/01_Profile_Base/Job_Preferences.example.md vault/01_Profile_Base/Job_Preferences.md
  3. 填写 .env（OPENAI_API_KEY 等，每个 Key 都可以不填），并修改 vault/01_Profile_Base/。
  4. 运行：uv run landed doctor
```

`Job_Preferences.md`（求职偏好）不会自动创建，因为它决定 `/scout` 去哪里搜什么，必须由你亲自填写。
上面第 2 步就是复制它的命令，填法见 §4.3。

**常见错误**

| 现象 | 原因 | 处理 |
| :--- | :--- | :--- |
| `uv 安装失败` | 网络问题，或公司网络拦截了安装脚本 | 改用 `brew install uv`，然后重新运行 `bash scripts/setup.sh` |
| 最后多了一步「把 uv 加进 PATH」 | uv 装在了你的终端还不认识的目录 | 照着提示复制那一行（zsh 或 bash）运行，再打开一个新终端 |
| `依赖安装失败（uv sync）` | 没有网络，或没有 Python 3.11+ | 检查网络；运行 `uv python install 3.12` 后重试 |
| `Playwright Chromium 安装失败` | 下载中断 | 稍后运行 `uv run playwright install chromium` |
| `已设置 core.hooksPath，跳过安装 pre-commit` | 你的 Git 全局配置了别的钩子目录 | 运行 `git config --unset core.hooksPath` 后重跑 setup，或自己把 pre-commit 接进去 |

### 2.3 Homebrew 依赖（可选）

```bash
brew install pango
```

装好后简历 PDF 用 WeasyPrint 渲染；不装时 `RESUME_RENDERER=auto` 会自动改用 Playwright Chromium，
两种渲染器用的是同一套模板。

### 2.4 自检：`landed doctor`

```bash
uv run landed doctor
```

刚装好、还没有填资料时，输出类似（节选；路径换成了 `~/…`）：

```text
Landed Agent 环境自检  2026-12-19 21:17
! 可以使用，有 4 项警告
核心 Core
  ✓ Python       Python 3.12.16
  ✓ uv           已安装（定时晨报也能找到）
  …
数据 Data
  ✓ vault        ~/…/landed-agent/vault（11 个目录齐全）
  ! 简历母版     Master_Resume.md 仍是示例内容（虚构候选人）
      修复：open 'obsidian://open?vault=vault&file=01_Profile_Base%2FMaster_Resume'
            在 Obsidian 中把示例内容换成你的真实信息
  ! 申请资料     Applicant_Profile.json 仍是示例内容（虚构候选人）
      …
  ! 求职偏好     未找到 Job_Preferences.md：/scout 和晨报的岗位雷达不会运行
      修复：cp -n ~/…/vault/01_Profile_Base/Job_Preferences.example.md ~/…/vault/01_Profile_Base/Job_Preferences.md
            复制示例（不覆盖已有文件），再改成你的关键词和城市
凭证 Credentials
  ✓ .env         ~/…/landed-agent/.env 已找到（只检查是否设置，不读取值）
  i OpenAI       未设置：评分与邮件分类改用 Claude，不花 OpenAI 额度
      启用：open -e ~/…/landed-agent/.env
            需要时填 OPENAI_API_KEY（platform.openai.com/api-keys）
  ✓ LLM 预算     今天 $0.00 / 上限 $2.00
  ! 面经搜索     未设置搜索密钥：/prep 不会搜索网上的面经
      …
  i Gmail        未设置（可选）：还没有 credentials.json 和授权
      启用：uv run landed setup gmail
            需要同步 Gmail 时再设置（只读授权）
  …
浏览器 Browser
  ✓ Chromium     Playwright Chromium 已安装
  i WeasyPrint   未找到 pango，简历 PDF 改用 Chromium 渲染
      启用：brew install pango
  i 求职 Chrome  求职 Chrome 没有打开（只有 /apply 需要）
      启用：uv run landed chrome launch
自动化 Automation
  i 定时晨报     未安装：不会每天自动生成晨报（可选，只读，不会投递）
      启用：uv run landed schedule install --time 08:00
  ✓ Claude Code  已安装（定时晨报也能找到）
  …
结果：11 项正常 · 6 项可选未启用 · 4 项警告 · 0 项需要修复
✓ 正常  i 可选未启用  ! 警告（能用，但有限制）  ✗ 需要修复
  下一步（简历母版）：open 'obsidian://open?vault=vault&file=01_Profile_Base%2FMaster_Resume'
```

怎么读：

- `✓` 正常；`i` 可选功能还没启用，没有坏；`!` 能用，但有限制；`✗` 坏了，对应的功能用不了。
- 每个 `!` 和 `✗` 下面都有一条「修复」命令，`i` 下面是一条「启用」命令（想用这个功能时再运行），都在仓库根目录
  直接复制运行。最后一行「下一步」是最该先做的那一条。
- 有 `✗` 时退出码是 1；只有 `!` 和 `i` 时是 0。

**时区一行**：「自动化」一组里有时会多一行「时区」。晨报的日期、「今天」和倒计时都按 `LANDED_TIMEZONE` 计算，
它默认跟随 Mac 的系统时区（§5.2），所以一般不会出现这一行。会出现的情况：

- 你明确设置了 `LANDED_TIMEZONE`，并且和系统时区一致：`✓ 时区  America/New_York（与系统一致）`。
- 你明确设置了 `LANDED_TIMEZONE`，但和系统时区不同（例如 `.env` 里还留着旧版本的那一行，见 §5.2）：
  给出警告，并写出要改成的那一行：

  ```text
    ! 时区         晨报日期按 LANDED_TIMEZONE（America/Los_Angeles），系统时区是 America/New_York
        修复：open -e ~/…/landed-agent/.env
              改成 LANDED_TIMEZONE=America/New_York
  ```

  这个值是在终端里 `export` 的时，修复会写成 `export LANDED_TIMEZONE=America/New_York`，并提醒你把 shell 配置里那一行也改掉。
- 你没有设置 `LANDED_TIMEZONE`，而 Landed 找不到 Mac 的时区名、只知道当前的 UTC 偏移（例如终端里设置了
  `TZ=IST-5:30` 这种写法）：只能暂按最近的整小时计算，所以给出警告：

  ```text
    ! 时区         本机时区（UTC+05:30）不是整小时，暂按 UTC+06:00 计算，「今天」在午夜前后可能
                   差 30 分钟
        修复：open -e ~/…/landed-agent/.env
              加一行 LANDED_TIMEZONE=Asia/Kolkata，换成你的时区
  ```

  偏移是整小时时，这一行写的是「没有找到本机时区的名字，暂按当前偏移（…）计算，夏令时切换后会差一小时」，
  修复里的例子是 `LANDED_TIMEZONE=America/Los_Angeles`。例子只是示范写法：按提示在 `.env` 里写上你自己的
  IANA 时区名之后，这个警告就不再出现。

在 Claude Code 里也可以输入 `/setup-check`：它运行同一个自检，先给结论，再逐条解释 `!` 和 `✗`，最后给出一条下一步命令。

提反馈时要写版本号（§12），查看方法：

```bash
uv run landed --version
```

```text
landed 1.0.0
```

---

## 3. 打开 Obsidian Vault

### 3.1 把 `vault/` 作为仓库打开

1. 打开 Obsidian。第一次打开时会看到一个欢迎窗口，右侧列着几种打开方式；找到「打开本地文件夹作为仓库」
   （英文界面为 *Open folder as vault*）这一行，点它右边的「打开」（*Open*）按钮。
   已经打开过别的仓库时，先点左侧边栏最下方的仓库名（*Vault profile*）→「管理仓库…」（*Manage vaults…*），
   就能回到这个窗口。
2. 在弹出的访达窗口里，选中 Landed Agent 文件夹里的 **`vault`** 子文件夹（不是仓库根目录），点「打开」。
3. 如果 Obsidian 询问是否信任这个仓库的作者，选择信任，否则第三方插件无法启用。

<!-- screenshot-wanted: Obsidian start screen with "Open folder as vault" highlighted and the vault/ folder selected -->

打开成功后，左侧文件列表里是 `00_Dashboard`、`01_Profile_Base` 这些文件夹。先看 `00_Dashboard/👋 从这里开始.md`：
它介绍每个文件夹，并带你在示例数据里逛一圈。

### 3.2 安装并启用 Dataview、Kanban、Tasks

1. 打开 **设置**（左下角的齿轮）→ 左侧菜单 **第三方插件**（*Community plugins*）。页面上写着受限模式
   （*Restricted mode*）开着时，点 **开启第三方插件**（*Turn on community plugins*），把受限模式关掉。
2. 点 **浏览**（*Browse*），在搜索框里依次搜 **Dataview**、**Kanban**、**Tasks**：点进插件页面 →
   **安装**（*Install*）→ 装好后同一个页面上的 **启用**（*Enable*）。三个都装好后，回到「第三方插件」页面，
   「已安装插件」列表里这三项右边的开关都应该是打开的。
3. 在「已安装插件」列表里点 Dataview 右边的齿轮，打开 **Enable JavaScript Queries** 开关（总控台的各个区块都需要它）。
4. 回到 `🎯 求职总控台`，应该看到 KPI 卡片和表格，而不是代码块。

<!-- screenshot-wanted: Obsidian Settings > Community plugins with Dataview, Kanban and Tasks installed and enabled, and the Dataview "Enable JavaScript Queries" toggle -->

### 3.3 启用 CSS 代码片段

**设置 → 外观 → CSS 代码片段**，确认 `landed` 是打开的（示例 vault 默认已经打开）。状态徽章、KPI 卡片、
倒计时颜色和看板卡片间距都靠它，浅色和深色主题都适用。

可选：在 **设置 → 外观** 里关闭 **显示行内标题**（Show inline title），总控台和晨报顶部就不会再显示一遍文件名。

Landed Agent 新建的岗位笔记和公司笔记（`/scout`、`landed vault new-job`）会在属性里带一行
`cssclasses: [landed-note]`，让这个片段给标题和表格套上统一的版式；晨报和备战手册也一样。这一项是可选的：
删掉它，或换成你自己的类名（写成列表，和 `tags` 一样，例如 `cssclasses: [landed-note, my-style]`），
`landed vault validate` 都不会报错；以前建的、没有这一行的笔记也照样有效，Landed 不会替它们补上。
只有写成列表以外的东西（例如 `cssclasses: {a: 1}`）时，`vault validate` 才会提示「`cssclasses` 应为字符串列表」。

### 3.4 你会看到什么

下面是示例 vault 渲染出来的预览图（虚构数据），实际样子会随你的 Obsidian 主题略有不同。

**🎯 求职总控台**：首屏是 KPI、今日待办、7 天内截止与面试，往下是待人工确认、漏斗、按评级分组的岗位表和最近动态。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/obsidian_dashboard_dark.png">
  <img src="assets/obsidian_dashboard_light.png" alt="求职总控台预览：KPI 卡片、今日待办、7 天内截止与面试、待人工确认、漏斗和岗位表" width="420">
</picture>

**📋 投递进度看板**：第一列是说明，后面 9 列对应 9 个状态。它是只读的派生视图：拖动卡片不会改状态，
改状态请用 `landed vault set-status`（§6.7），看板会自动刷新。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/obsidian_board_dark.png">
  <img src="assets/obsidian_board_light.png" alt="投递进度看板预览：说明列和 9 个状态列，每张卡片是一个岗位" width="720">
</picture>

**☀️ 晨报**：开头一句结论和 3–5 条要点，下面是新岗位、状态变化、今日截止、面试倒计时、待人工确认、昨日 LLM 花费和运行记录。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/obsidian_briefing_dark.png">
  <img src="assets/obsidian_briefing_light.png" alt="晨报预览：今日重点、新岗位、状态变化、面试倒计时、待人工确认" width="420">
</picture>

**常见错误**

| 现象 | 原因 | 处理 |
| :--- | :--- | :--- |
| 总控台里是一段段代码，没有表格 | Dataview 没装、没启用，或没开 JavaScript Queries | 按 §3.2 第 2、3 步检查 |
| 看板显示成普通 Markdown 列表 | Kanban 插件没启用 | 启用 Kanban，然后重新打开 `📋 投递进度看板` |
| 「今日待办」「待人工确认」一直是空的 | Tasks 插件没启用，或确实没有到期任务 | 启用 Tasks；空的时候区块里会写明下一步 |
| 徽章和卡片没有颜色 | CSS 代码片段 `landed` 没打开 | 按 §3.3 打开 |
| 标题显示了两遍 | 「显示行内标题」开着 | 按 §3.3 关闭 |
| 插件列表里没有「浏览」按钮 | 受限模式还开着 | 先关闭受限模式 |

---

## 4. 填写个人资料

这一步决定了 Landed Agent 能为你做到多好。四个文件都在 `vault/01_Profile_Base/`。`.example` 结尾的文件
只是参考，工具不读。

### 4.1 `Master_Resume.md`：母版简历（事实库）

母版里的每一条要点都是一条「事实」，有自己的 ID。`/tailor` 只能引用这些事实来改写措辞，不能新增数字、
日期、公司、职位或技能。所以**母版要写全、写准，并且带上真实的数字**。

格式规则（解析器依赖它们）：

| 元素 | 写法 | 例子 |
| :--- | :--- | :--- |
| 章节 | `## Summary` / `## Experience` / `## Projects` / `## Education` / `## Skills` / `## Certifications` / `## Awards` | `## Experience` |
| 条目标题 | `### [<条目id>] 职位 \| 组织` | `### [exp.northwind.2023] Senior Software Engineer \| Northwind Payments` |
| 条目元信息 | `> 地点 \| 起 – 止 \| tags: a, b`，日期写 `YYYY-MM` 或 `YYYY`，结束可写 `Present` | `> Seattle, WA \| 2023-03 – Present \| tags: payments, go` |
| 要点 | `- [<条目id>.<序号>] 一句话事实` | `- [exp.northwind.2023.1] …` |
| Summary / Skills | `- [summary.1] …`、`- [skills.languages] Languages: Go, Python` | |

ID 全部小写、用 `.` 分隔、全库唯一；写好之后不要再改（STAR 故事和已经生成的简历都按 ID 引用）。
`%% … %%` 和 HTML 注释会被忽略，可以用来写备注。

**好的写法**：一个要点只写一个可以验证的事实，带上数字。

```markdown
### [exp.northwind.2023] Senior Software Engineer | Northwind Payments
> Seattle, WA | 2023-03 – Present | tags: payments, distributed-systems, go, kafka

- [exp.northwind.2023.1] Led the redesign of the settlement ledger into an event-sourced service on Go, PostgreSQL and Kafka, cutting p99 latency 38% (420 ms → 260 ms).
- [exp.northwind.2023.4] Led a 6-engineer squad and mentored 4 engineers; redesigned the on-call rotation and alert rules, reducing pages by 45%.
```

**不好的写法**：

```markdown
### [exp.fabrikam.2021] Software Engineer | Fabrikam
> Austin, TX | Mar 2021 – now | tags: go

- Improved performance significantly.
- [exp.fabrikam.2021.1] Cut API p95 latency from 300 ms to 120 ms with Redis caching.
- [Exp.Fabrikam.2021.2] Mentored 3 engineers.
- [exp.fabrikam.2021.1] Duplicate id line.
```

写完后检查：

```bash
uv run landed resume facts
```

上面这段「不好的写法」会得到：

```text
✗ 数据格式不符合要求
  发生了什么  Master_Resume.md 有 3 处格式错误（第一处在第 14 行）
  为什么      第 14 行：日期「Mar 2021 – now」无法识别：请写成 `YYYY-MM – YYYY-MM` 或
              `YYYY – YYYY`，结束可以写 Present。
              第 18 行：要点 ID「Exp.Fabrikam.2021.2」不属于条目「exp.fabrikam.2021」，应以
              `exp.fabrikam.2021.` 开头。
              第 19 行：ID「exp.fabrikam.2021.1」重复（第 17 行已经用过）。
  下一步      按 Master_Resume.md 开头 %% 注释里的 ID 规则修改这些行（条目 `### [id] 职位 | 组织`，
              要点 `- [条目id.序号] 事实`），然后重新运行 `landed resume facts`。
```

改好格式之后，没有 ID 的那一行只会给出警告并被忽略：

```text
✓ 母版简历解析完成：1 段经历，3 条事实
  …
! 第 16 行：这一行没有 [id]，已忽略：「- Improved performance signif…」
```

示例母版解析出来是这样：

```text
✓ 母版简历解析完成：6 段经历，25 条事实
  事实 ID                  类型            内容
  ──────────────────────────────────────────────────────────────────────
  summary.1                summary         Backend engineer with 6 years building payment, …
  exp.northwind.2023.1     bullet          Led the redesign of the settlement ledger into an …
  …
  cert.lakeside.2022       certification   Distributed Systems Professional Certificate, …
```

写作建议：

- 「Improved performance significantly」这种没有数字的句子，以后简历里也就不能出现数字。能量化就量化。
- 不要一句话塞两件事；拆成两条，`/tailor` 才能按岗位分别挑选。
- Summary 里不要把两家公司的成绩写在同一句里：简历里点名某家公司（或项目、学校）的句子，只能引用这个条目的事实（§6.3）。
- 母版由你自己在 Obsidian 里编辑。Claude Code 默认不能修改它，这是为了防止「编造的事实」混进母版。

### 4.2 `Applicant_Profile.json`：填表用的申请资料

`/apply` 填申请表时从这里取姓名、邮箱、电话、地址、链接、工作许可、学历、当前公司、期望薪资、
EEO 自愿披露项和常见筛选问题的回答。打开它，把每个值换成你的真实信息（链接没有就留空字符串）。节选：

```json
{
  "first_name": "Jordan",
  "last_name": "Example",
  "email": "jordan@example.com",
  "phone": "+1 (555) 010-0199",
  "work_authorization": {"authorized_us": true, "requires_sponsorship": false, "visa_status": ""}
}
```

只要它还是示例内容，`landed doctor` 就会提示 `!`，`/apply` 可以「试填」看看效果，但**提交不可用**
（「提交（暂不可用：申请资料还是示例）」）。

### 4.3 `Job_Preferences.md`：求职偏好

`setup.sh` 不会替你创建这个文件。从示例复制一份（`-n` 表示已有文件时不覆盖），然后在 Obsidian 里编辑：

```bash
cp -n vault/01_Profile_Base/Job_Preferences.example.md vault/01_Profile_Base/Job_Preferences.md
```

上半部分 frontmatter 由程序读取（保持 YAML 合法），下半部分正文是写给 Agent 的自由备注。

| 字段 | 含义 | 建议 |
| :--- | :--- | :--- |
| `search.keywords` | 每个关键词各搜一次 | 用岗位名（`backend engineer`），不要用技术栈 |
| `search.locations` | 城市或 `Remote`，和每个关键词组合搜索 | 2–3 个就够 |
| `search.remote_ok` | 是否接受远程岗位 | |
| `search.hours_old` | 只看最近多少小时发布的岗位 | 每天跑时用 `72` |
| `search.sites` | 数据源：`linkedin`、`indeed`、`glassdoor`、`google`、`zip_recruiter` | 先用 2–3 个 |
| `search.results_per_search` | 每次搜索最多取多少条 | 越大越慢，也越容易被限流 |
| `search.country_indeed` | Indeed 的国家站点 | 美国填 `USA` |
| `filters.blacklist_companies` / `blacklist_keywords` | 命中就丢弃 | 外包、猎头公司、`C2C` 等 |
| `filters.exclude_levels` | 不要的职级 | `intern`、`principal`、`director` |
| `filters.min_salary_usd` | 年薪下限（美元） | JD 写明的上限低于它才过滤；没写薪资的不过滤 |
| `visa.needs_sponsorship` / `visa.status` | 是否需要雇主担保签证 | 为 `true` 时，明确不担保的岗位一律记为 Skip |
| `scoring.weights` | 技能 / 签证 / 薪资三项权重，加起来为 1 | 默认 0.5 / 0.3 / 0.2 |
| `scoring.tier_thresholds` | 达到多少分算 A / B / C，低于 C 记为 Skip | 默认 85 / 70 / 55 |

只要 `search.keywords` 和 `search.locations`（关键词和城市）还和示例一样，哪怕别的字段已经改过，
`/scout` 都会拒绝运行（错误码 `example_preferences`），在发出任何请求之前就停下：示例偏好是虚构候选人的，
用它去搜只会浪费时间和额度。终端里看到的是：

```text
✗ 求职偏好还是示例内容
  发生了什么  `Job_Preferences.md` 仍用示例的关键词和城市（虚构候选人），没有抓取新岗位。
  为什么      搜索用的关键词和城市、评分标准都来自这个文件；用示例内容只会抓到虚构候选人要的岗位。
  下一步      在 Obsidian 里打开 `01_Profile_Base/Job_Preferences.md`，把关键词和城市换成你自己的，
              再运行 `landed doctor` 确认。
```

晨报不会因此中断：岗位雷达这一步显示「已跳过」，其他步骤照常运行（§6.1）。`landed doctor` 的「求职偏好」
一项也会提示。把关键词和城市换成你自己的之后再运行即可。

### 4.4 STAR 故事

`/prep` 会把你的 STAR 故事和公司价值观对应起来，告诉你每个价值观讲哪个故事、还缺什么故事。

1. 在 `01_Profile_Base/STAR_Stories/` 里复制 `STAR_Template.md`，改名为 `STAR_<主题>.md`。
2. 把 frontmatter 里的 `type: template` 改成 **`type: star`**（模板会被跳过）。
3. 填 `title`、`competencies`（例如 `[ownership, dive-deep, deliver-results]`）、`tags`，
   可选 `source_fact_ids`（对应母版里的要点 ID）。
4. 按 `## Situation` / `## Task` / `## Action` / `## Result` 写正文：行动用「我」不用「我们」，结果写数字。
5. 先写 3–5 个，覆盖领导力、冲突、失败、紧急交付这几类。

检查对应关系：

```bash
uv run landed prep star --company "Fabrikam AI"
```

```text
✓ Fabrikam AI · Google 风格：4/4 个价值观有对应故事（4 个故事，按关键词匹配）
  框架来源  来自公司笔记的 `values_framework`
  匹配度    强 ≥ 0.60 · 中 ≥ 0.35 · 弱 < 0.35
  价值观                      推荐故事             匹配度
  ───────────────────────────────────────────────────────
  Googleyness                 STAR_迁移事故复盘   强 0.69
                              STAR_幂等协议分歧
  General Cognitive Ability   STAR_结算账本重构   强 0.69
                              STAR_幂等协议分歧
  …
  下一步：生成备战手册：landed prep run fabrikam-ai-senior-software-engineer-ml-platform-20261208
```

### 4.5 常见错误

| 现象 | 原因 | 处理 |
| :--- | :--- | :--- |
| `数据格式不符合要求`（`resume facts`） | 日期、ID 或条目标题格式不对 | 按错误里列出的行号逐条改，见 §4.1 |
| `这一行没有 [id]，已忽略` | 要点没有写 ID | 加上 `[条目id.序号]`；只是备注的话可以放进 `%% … %%` |
| `缺少求职偏好` / `未找到 Job_Preferences.md` | 还没从示例复制 | 运行 §4.3 的 `cp -n` 命令 |
| `求职偏好还是示例内容`（`example_preferences`） | 关键词和城市还和示例一样 | 把关键词和城市换成你自己的（§4.3） |
| STAR 故事没有出现在匹配结果里 | `type` 还是 `template` | 改成 `type: star` |

---

## 5. 配置凭证

所有凭证都是**可选的**：缺少某个 Key 时，对应的功能会降级（例如改用 Claude 评分），`landed doctor`
会告诉你每个 Key 能解锁什么。

### 5.1 `.env` 文件

- 位置：仓库根目录的 `.env`（`setup.sh` 已经从 `.env.example` 复制好，权限 600）。用文本编辑器打开：

  ```bash
  open -e .env
  ```

- `.env` 已被 `.gitignore` 忽略。**不要把 Key 粘贴到聊天里，也不要提交到 Git。**
- 想把 Key 放在仓库外面（更安全）时，在仓库外建一个以 `.env` 结尾的文件，例如 `~/secrets/landed.env`，
  运行命令时这样指定（只能写在命令前面，写进 `.env` 里无效）：

  ```bash
  LANDED_ENV_FILE=~/secrets/landed.env uv run landed doctor
  ```

  这样运行时，所有设置都从这个文件读，但写在它里面的 `APPLY_MODE=auto` 不会生效，投递一律按 assist 处理（§6.5）。

- 检查当前设置（密钥只显示是否设置，不显示值）：

  ```bash
  uv run landed config show
  ```

  ```text
  Landed Agent 配置
  设置                     值
  ──────────────────────────────────────────────────────
  LANDED_VAULT_PATH        ~/…/landed-agent/vault
  …
  OPENAI_API_KEY           (not set)
  OPENAI_MODEL_CHEAP       gpt-6-luna
  …
  APPLY_MODE               assist
  …
  NOTIFY_CHANNELS          macos
  …
  配置来源  ~/…/landed-agent/.env
  ```

  文件路径用 `uv run landed config paths` 查看（§7.3）。

### 5.2 每个变量的用途、来源和费用

| 变量 | 用途 | 默认值 | 从哪里获取 | 费用 |
| :--- | :--- | :--- | :--- | :--- |
| `LANDED_VAULT_PATH` | Obsidian vault 的位置，相对路径从仓库根目录算 | `vault` | 不用改 | 免费 |
| `LANDED_DB_PATH` | 本机状态数据库（去重、状态历史、LLM 用量） | `<vault>/.landed/landed.db` | 一般不用改 | 免费 |
| `LANDED_TIMEZONE` | 计算「今天」、截止倒计时和晨报日期用的时区 | 跟随 Mac 的系统时区；`.env.example` 里这一行是注释掉的 | 需要和系统不同时，写 IANA 时区名，例如 `LANDED_TIMEZONE=America/New_York` | 免费 |
| `OPENAI_API_KEY` | 岗位批量评分、拿不准的邮件分类、`/apply` 开放题草稿、可选的 STAR 向量匹配 | 空（改用 Claude 或本地规则） | OpenAI 开发者平台（platform.openai.com），登录后创建 API Key | 按用量计费，见 §10 |
| `OPENAI_MODEL_CHEAP` | 评分和邮件分类用的低价模型 | `gpt-6-luna` | 不用改 | 见 §10 |
| `OPENAI_EMBEDDING_MODEL` | 可选：STAR 故事和公司价值观的向量匹配（例如 `text-embedding-3-small`） | 空（只用关键词匹配） | 同一个 OpenAI Key | 很低，见 §10 |
| `BROWSER_USE_MODEL` | browser-use 填表用的模型；v1.0 里 browser-use 已停用，这个值不会被使用 | `gpt-6-luna` | 不用改 | 无 |
| `LLM_DAILY_BUDGET_USD` | 本机的每日 OpenAI 花费上限（美元），每次调用前按最坏情况预估并拦截 | `2` | 自己定 | 它本身就是省钱工具 |
| `GMAIL_CREDENTIALS_PATH` | 你在 Google Cloud 下载的 Desktop OAuth 客户端文件 | `credentials.json` | 按 §5.4 第 4 步下载 | Gmail API 本身不收费 |
| `GMAIL_TOKEN_PATH` | 授权后生成的只读令牌（权限 600） | `token.json` | `uv run landed setup gmail` 自动生成 | 免费 |
| `GMAIL_LOOKBACK_DAYS` | `/sync-gmail` 往回看多少天 | `14` | 自己定 | 免费 |
| `TAVILY_API_KEY` | `/prep` 搜索面经（和 Exa 二选一） | 空 | Tavily 官网（tavily.com）注册后在控制台复制 | 有免费额度，超出后按官网价格 |
| `EXA_API_KEY` | `/prep` 搜索面经（和 Tavily 二选一） | 空 | Exa 官网（exa.ai）注册后在控制台复制 | 有免费额度，超出后按官网价格 |
| `APPLY_MODE` | `assist`：最终提交永远由你确认；`auto`：页面完全不需要你处理时可以自动提交 | `assist` | 只能在你自己的 `.env` 里改（§6.5） | 免费 |
| `APPLY_ENGINE` | 填表引擎；v1.0 只有 `playwright`（确定性填表，不用 LLM、不执行代码） | `playwright` | 不用改 | 免费 |
| `CHROME_CDP_PORT` | 求职 Chrome 的调试端口（只监听 127.0.0.1） | `9222` | 端口被占用时换一个，例如 `9333` | 免费 |
| `CHROME_PROFILE_DIR` | 求职 Chrome 的独立用户目录（不是你日常用的浏览器） | `~/.landed-agent-chrome-profile` | 一般不用改 | 免费 |
| `RESUME_RENDERER` | 简历 PDF 渲染器：`auto` / `weasyprint` / `chromium` | `auto`（没有 pango 时用 Chromium） | 不用改 | 免费 |
| `RESUME_TEMPLATE` | 默认简历模板：`modern_clean` / `compact_pro` | `modern_clean` | 看 §6.3 的两张示例图再选 | 免费 |
| `NOTIFY_CHANNELS` | 晨报推送渠道，逗号分隔：`macos,slack,feishu,discord,telegram`；`none` 或留空 = 不推送 | `macos` | 见 §5.6 | 免费 |
| `SLACK_WEBHOOK_URL` | Slack Incoming Webhook 地址（必须是 `https://`） | 空 | 在 Slack 里为一个频道添加 Incoming Webhook | 免费 |
| `FEISHU_WEBHOOK_URL` | 飞书群自定义机器人的 Webhook 地址 | 空 | 在飞书群里添加自定义机器人 | 免费 |
| `DISCORD_WEBHOOK_URL` | Discord 频道 Webhook 地址 | 空 | 在 Discord 频道设置里创建 Webhook | 免费 |
| `TELEGRAM_BOT_TOKEN` | Telegram 机器人的 token | 空 | 在 Telegram 里找 @BotFather 创建机器人 | 免费 |
| `TELEGRAM_CHAT_ID` | 接收消息的会话 ID | 空 | 给你的机器人发一条消息后，用 Bot API 的 `getUpdates` 查到 | 免费 |

Webhook 地址和机器人 token 都是密钥：Landed Agent 从不打印它们。

> [!NOTE]
> **从旧版本升级：检查 `LANDED_TIMEZONE`**。旧版的 `.env.example` 里有一行没有注释掉的
> `LANDED_TIMEZONE=America/Los_Angeles`，而 `setup.sh` 不会改动已有的 `.env`。只要你的 `.env` 里还有这样一行
> （行首没有 `#`），它就继续生效：明确写出的值总是优先，不会改成跟随系统时区。你本来就在这个时区，就不用管它；
> 想跟随 Mac 的系统时区，就在这一行行首加 `#` 或删掉它；想用别的时区，就把值改成你的 IANA 时区名。
> 这个值和系统时区不同时，`landed doctor` 的「时区」一项会提示，并写出要改成的那一行（§2.4）。

下面这几个变量只在终端里临时设置，不写进 `.env`：

| 变量 | 用途 |
| :--- | :--- |
| `LANDED_ENV_FILE` | 改从另一个文件读取设置（见 §5.1） |
| `LANDED_HOME` | 在别的目录运行 `landed` 时，指定 Landed Agent 文件夹的位置（指向别的文件夹时 `APPLY_MODE=auto` 不生效，见 §6.5） |
| `LANDED_THEME` | 终端配色：`auto` / `dark` / `light` / `ansi` / `none` |
| `NO_COLOR` | 设置后终端输出不带颜色 |
| `LANDED_ASCII` | `LANDED_ASCII=1` 时把 `✓ → …` 这类符号换成 ASCII |
| `LANDED_HEADLESS` | 定时任务专用，表示「无人值守」，会禁止投递和授权。不要自己设置 |

### 5.3 OpenAI：Key、用量上限和每日预算

1. 登录 OpenAI 开发者平台（platform.openai.com），创建一个 API Key。建议单独为 Landed Agent 建一个
   项目或 Key，出问题时可以只停用它。
2. 把它写进 `.env`：

   ```bash
   OPENAI_API_KEY=sk-…
   ```

3. **在 OpenAI 的控制台里设置用量上限**：打开组织设置，选中你为 Landed Agent 建的项目，进入它的 **Limits** 页。
   页面上有两个要填的框：**Monthly spend limit**（每月花费上限，例如 $5）和 **Alert when spend reaches**
   （花到多少时发邮件提醒）。想让它真的拦住请求，再打开 **Enforce a hard limit**；不打开时它只记账、发提醒，
   不会停掉请求。即使打开了，拦截也不是即时的，记下的花费可能略超上限。整个组织的上限在组织设置的 **Limits** 页的
   **Spend** 一栏。预付费账户的余额用完后请求会被拒绝（同样可能稍有延迟），但 **自动充值**（Auto recharge）
   默认是打开的：想把余额当作上限，就关掉自动充值，或者给它设一个每月上限。
   <!-- screenshot-wanted: OpenAI platform billing / usage limits page with a monthly budget set (no account details visible) -->
4. 再设本机的每日上限（第二道保险）：

   ```bash
   LLM_DAILY_BUDGET_USD=2
   ```

   每次调用（包括重试）之前，Landed Agent 都会按最坏情况预估花费；超过当天剩余预算时，请求不会发出，
   命令以退出码 3 结束（`budget_exceeded`），第二天本地时间 00:00 自动恢复。
5. 确认：

   ```bash
   uv run landed llm budget
   ```

   ```text
   今天（2026-12-19）已花费 $0.00 / $2.00 · 剩余 $2.00 · 已用 0.0%
   ```

没有设置 Key 时，这条命令会多一行提示：

```text
! 未配置 OPENAI_API_KEY，需要 OpenAI 的步骤会改用 Claude。
    修复：在 `.env` 中填写 OPENAI_API_KEY 即可启用，并在 OpenAI 控制台设置用量上限。
```

### 5.4 Gmail 授权（只读）

`/sync-gmail` 和 `landed gmail sync` 需要读取你的 Gmail。Landed Agent 只申请一个权限：
**`gmail.readonly`（只读）**，而且只读取邮件的发件人、主题、日期和摘要（snippet），不读正文；
它不会发送、删除、标记、归档或移动任何邮件。

整个过程大约 10 分钟，只需要做一次。你需要一个 Google 账号（你自己的 Gmail 账号），并且已经运行过
`bash scripts/setup.sh`（它已经装好了 Gmail 相关依赖；单独补装时运行 `uv sync --all-extras`）。

**两个文件只留在本机**

- `credentials.json`：你在 Google Cloud 创建的客户端密钥（第 4 步下载）。
- `token.json`：授权后生成。**它等于你邮箱的只读钥匙**：拿到它的人可以读你的邮件主题和摘要。
  它的文件权限是 600（只有你能读），并且已写进 `.gitignore`。

`credentials.json` 和 `token.json` 只留在本机：不要发给任何人、上传网盘或提交 Git。
`scripts/check_privacy.py` 也会拦截它们。怀疑泄露时立刻按下面「撤销授权」操作，然后重新授权。

**第 1 步：创建项目**

1. 打开 Google Cloud 控制台（console.cloud.google.com），登录你要同步的 Google 账号。
2. 点页面顶部、Google Cloud 标志右边显示项目名的那个下拉按钮（项目选择器），在弹出的窗口里点「新建项目」。
3. 项目名称随意（例如 `landed-agent`），「位置」保持默认 →「创建」。
4. 创建完成后，在项目选择器里**切换到这个新项目**（后面的步骤都在这个项目里做）。

<!-- screenshot-wanted: Google Cloud console project picker with "New project" and the new project selected -->

**第 2 步：启用 Gmail API**

1. 左侧菜单 →「API 和服务」→「库」。
2. 搜索 **Gmail API**，打开它，点「启用」。

没有启用这一项时，同步会报 403（「Gmail 拒绝了这次只读请求」）。

<!-- screenshot-wanted: Google Cloud API Library page for Gmail API with the Enable button -->

**第 3 步：配置 OAuth 同意屏幕**

新版控制台里这一页叫 **Google Auth Platform**（「品牌塑造 / 目标对象 / 客户端 / 数据访问」几个子页面）；
旧版叫「API 和服务」→「OAuth 同意屏幕」。内容是一样的。

从左侧菜单打开「Google Auth Platform」→「品牌塑造」（*Branding*）。这个项目第一次进来时，页面上写着
「Google Auth Platform 尚未配置」（*Google Auth platform not configured yet*），点「开始」（*Get Started*）。
向导会依次让你填：应用信息（应用名称、用户支持邮箱）→ 目标对象（用户类型）→ 联系信息（开发者联系邮箱）→
完成（勾选同意《Google API 服务：用户数据政策》，*I agree to the Google API Services: User Data Policy*）→
「继续」→「创建」。创建好之后，再到「目标对象」（*Audience*）页添加测试用户、到「数据访问」（*Data Access*）页
添加范围。每一项这样填：

1. 应用名称随意（例如 `Landed Agent`），用户支持邮箱和开发者联系邮箱都选你自己的 Gmail 账号。
2. 用户类型（目标对象）选 **外部（External）**。
3. 发布状态保持 **测试（Testing）**，不要点「发布应用」。
4. 在「目标对象」页的「测试用户」里点「添加用户」，**添加你自己的 Gmail 账号** →「保存」。不在测试用户列表里的账号无法完成授权
   （浏览器会提示 access_denied）。
5. 「数据访问」/「范围」→「添加或移除范围」→ 搜索 `gmail.readonly` →
   **只勾选** `https://www.googleapis.com/auth/gmail.readonly` →「更新」→「保存」。
   不要勾选任何其他 Gmail 范围（`gmail.modify`、`gmail.send`、`mail.google.com` 等）：
   Landed Agent 会拒绝使用带有其他权限的 token。

<!-- screenshot-wanted: Google Auth Platform "Audience" page (External, Testing, one test user) and the "Data access" scope picker with only gmail.readonly ticked -->

**第 4 步：创建桌面客户端并下载 `credentials.json`**

1. 「客户端」（旧版：「凭据」→「创建凭据」→「OAuth 客户端 ID」）→「创建客户端」。
2. 应用类型选 **桌面应用（Desktop app）**，名称随意 →「创建」。
   选成「Web 应用」时 Landed Agent 会提示类型不对，需要重新创建。
3. 在弹出的窗口里点「下载 JSON」。下载的文件名类似 `client_secret_1234….apps.googleusercontent.com.json`。
   **这个窗口只出现一次**：Google 只在创建客户端的那一刻让你看到和下载完整的客户端密钥，之后控制台只显示它的
   最后 4 位。关掉窗口前没有下载的话，最简单的办法是在「客户端」页面删掉这个客户端，再按本步重新创建一个。
   创建好的客户端会出现在「客户端」页面的「OAuth 2.0 客户端 ID」列表里。
4. 把它放进 **Landed Agent 文件夹（有 README.md 的那一层）**，并改名为 `credentials.json`。
   macOS 的访达默认隐藏扩展名，改名时只输入 `credentials`，否则会变成 `credentials.json.json`。
   想放在别处时，在 `.env` 里设置 `GMAIL_CREDENTIALS_PATH=~/…/credentials.json`。

<!-- screenshot-wanted: Google Auth Platform "Create client" form with Application type = Desktop app, and the download-JSON dialog -->

**第 5 步：运行 `landed setup gmail`**

在你自己的终端里（不是定时任务，也不要让 Claude 代你运行），在 Landed Agent 文件夹里运行：

```bash
uv run landed setup gmail
```

1. 终端会先打印授权步骤，然后自动打开浏览器（最多等待 5 分钟）。没有自动打开时，复制终端里打印的
   链接到浏览器；也可以加 `--no-browser`，只打印链接。按 Ctrl+C 取消；在授权页点「取消」不会授予任何权限。
2. 选择第 3 步里添加为测试用户的那个账号。
3. 看到「Google 尚未验证此应用」时，点「继续」：这是你自己创建、处于测试状态的应用，所以会有这个提示。
   有的界面没有「继续」，要先点「高级」，再点「转至 Landed Agent（不安全）」（这里显示的是你在第 3 步填的应用名称）。
4. 确认页面只申请一项**只读**权限（英文界面为 *View your email messages and settings*，即「查看您的电子邮件和设置」）→「继续」。
5. 浏览器显示「授权完成」后回到终端，终端会显示「Gmail 只读授权完成」、`token.json` 的位置
   （默认在 Landed Agent 文件夹，可用 `GMAIL_TOKEN_PATH` 修改），以及打码后的**授权账号**
   （例如 `ch…ee@example.com`）。确认它是你自己的求职邮箱；选错账号时运行
   `uv run landed setup gmail --force` 重新授权。

<!-- screenshot-wanted: Google "this app isn't verified" warning page with the Advanced / Go to Landed Agent links, and the consent page listing only the read-only Gmail permission -->

**第 6 步：检查并试运行**

先检查授权状态（不联网）：

```bash
uv run landed gmail status
```

还没开始设置时（两个文件都没有）：

```text
Gmail 授权状态
  i  OAuth 客户端  未找到 credentials.json
  i  授权文件      未找到 token.json
     同步          回溯 14 天 · 已处理邮件 0 封
i 未设置（可选）：还没有 credentials.json 和授权
  下一步：需要同步 Gmail 时，按 docs/USER_GUIDE.md「配置凭证」创建 Desktop OAuth 客户端，然后运行
          `landed setup gmail`（只读授权）
```

一切正常时输出类似：

```text
Gmail 授权状态
  ✓  OAuth 客户端  credentials.json
  ✓  授权文件      token.json · 权限 600
  ✓  权限范围      gmail.readonly（只读）
     同步          回溯 14 天 · 已处理邮件 0 封
✓ 已授权（只读），可以同步 Gmail
  下一步：想确认授权的是哪个邮箱：`landed gmail status --check-account`
```

想再确认授权的是哪个邮箱时加 `--check-account`。它会联网读取一次邮箱地址（只读，Gmail 的
`getProfile`）并打码显示；访问令牌过期时会像同步一样顺带刷新并保存 `token.json`，不写入其他文件。
授权已被撤销时这里会显示 ✗ 和重新授权的命令：

```bash
uv run landed gmail status --check-account
```

```text
  ✓  账号          ch…ee@example.com
```

然后试运行一次（试运行不会修改任何笔记、不写晨报、不调用模型）：

```bash
uv run landed gmail sync --dry-run
```

确认结果没问题后，去掉 `--dry-run` 正式同步，或者在 Claude Code 里运行 `/sync-gmail`。

**哪些邮件会改岗位状态**

只有证据充分时才会自动改状态：邮件属于这个岗位的 Gmail 线程、来自公司自己的域名，或者来自招聘系统并且
写明了公司全称和岗位。其他邮件和看不准的邮件都不会自动改状态，会列在当天晨报「待人工确认」下面的
「邮件待确认」里，由你确认。

拒信、OA 和面试邀请在证据充分时照常自动更新。Offer 是例外：同步**从不**自动把岗位改成 Offer，因为一封提到
offer 的邮件也可能是在说 Offer 给了别人。看起来和 Offer 有关的邮件一律列在「邮件待确认」里，状态不变；
能对上岗位时，这一项的最后写着你确认之后要做什么。示例岗位 Fabrikam AI 还在 Screen（初面），而 Offer 只能从
Onsite（或 Ghosted）改过来，所以这一项先让你补记终面。晨报里的这一项类似（节选）：

```text
> - [ ] **Fabrikam AI？** 看起来和 Offer 有关（也可能是 Offer 给了别人）：Offer 不会自动改状态，请你看过邮件后确认 · `主题: Your offer: Senior Software Engineer, ML Platform`（fabrikam.example · 2026-12-19） · 候选 [[…|Senior Software Engineer, ML Platform]] · 岗位现在是「Screen」，不能直接改成 Offer（Offer 只能从 Onsite 或 Ghosted 改过来）：确认后先运行 `landed vault set-status fabrikam-ai-senior-software-engineer-ml-platform-20261208 Onsite --date <面试那天>` 补记 Onsite，再运行 `landed vault set-status --date 2026-12-19 fabrikam-ai-senior-software-engineer-ml-platform-20261208 Offer`
```

你打开邮件、确认这是给你的 Offer 之后，在 Landed Agent 文件夹里按顺序运行这两条命令，前面都加上 `uv run`（§6.7）。
第一条里的 `<面试那天>` 换成终面那天（邮件里没有这个日期）；原样粘贴时 shell 会报语法错误，什么都不会改。
第二条的 `--date` 是收到邮件的那一天，时间线会记在那天。岗位已经是 Onsite 时，这一项的最后只有一条命令：
「确认后 `landed vault set-status --date 2026-12-19 fabrikam-ai-senior-software-engineer-ml-platform-20261208 Offer`」。

「邮件待确认」里给出的命令都能通过状态检查，不会因为跳步被拒绝。其他邮件也是这样：

- 岗位要先经过别的状态：先列出要补记的每一步，日期写成 `<定制简历那天>`、`<投递那天>` 或 `<面试那天>`，由你换成
  实际的那一天。例如还是 Discovered 的岗位收到申请确认：「岗位现在是「Discovered」，不能直接改成 Applied（Applied
  只能从 Tailored 改过来）」，后面先给补记 Tailored 的命令，再给改成 Applied 的命令；
- 岗位已经是这个状态，或者已经过了这一步：「岗位已经是「Applied」，状态不用改」「岗位现在是「Screen」，已经过了
  Applied 这一步，状态不用改」，不附命令；
- 岗位改不过去：「岗位现在是「Rejected」，不能再改成 Offer（状态检查不允许）」，也不附命令。

只有邮件线程，或者公司自己的域名 / 写明公司的招聘系统再加上岗位名称，能确定是哪个岗位时，这一项才只写这一个岗位。
其他情况（例如只凭邮件里的公司名，或者邮件没写岗位名称），同一家公司的岗位都列在「候选」里。候选不止一个时，
命令里写的是 `'<job_id>'`：换成「候选」里对的那个岗位的 `job_id`。原样粘贴时，命令会以「找不到这个岗位」停下，
什么都不会改。要先补记一步的候选会单独写出，例如 Fabrikam AI 还有一个已经到 Onsite 的岗位、Offer 邮件里没写岗位名称时：

```text
确认是哪个岗位后运行 `landed vault set-status --date 2026-12-19 '<job_id>' Offer`；如果是 `fabrikam-ai-senior-software-engineer-ml-platform-20261208`（现在是「Screen」），要先运行 `landed vault set-status fabrikam-ai-senior-software-engineer-ml-platform-20261208 Onsite --date <面试那天>` 补记 Onsite
```

候选岗位都不用改、或者都改不过去时没有命令，开头是「候选岗位都不用改成 Applied：」「候选岗位都不能改成 Offer：」
或「候选岗位都不用或不能改成 Offer：」，后面逐个说明每个岗位。

下面这几种邮件也不会自动改状态，同样列在「邮件待确认」里，但不附命令（一条现成的命令就等于替你选了一边），
而是写明两种读法分别对应的状态，例如「规则冲突：这封邮件既像「拒信」又像「Offer」，没有改状态；打开邮件确认是哪一种，
再用 `landed vault set-status` 改成 Rejected 或 Offer」。即使能确定是哪个岗位，「候选」里也列出匹配到的所有岗位：

- 同一封邮件里既有 Offer 或「Congratulations / 恭喜」，又有拒绝的说法（例如「恭喜你进入终面……很遗憾，这次不再推进」）；
- 一封邮件同时像面试 / OA 邀请、又像拒信或 Offer（例如一个岗位没通过，同时邀请你面试另一个岗位）；
- 发件人在这封邮件里明确邀请你做电话面试（phone screen、phone interview、screening call），同时又有明确的拒信或
  Offer 说法。例如「Unfortunately, we will not be moving forward with your application for the Backend Engineer,
  Routing Platform role. We'd like to invite you to a phone screen for our Data Platform Engineer opening instead.」，
  原因是「规则冲突：这封邮件既像「拒信」又像「面试邀请」，没有改状态；打开邮件确认是哪一种，再用
  `landed vault set-status` 改成 Rejected 或 Screen」。

拒信只是提到之前的电话面试（例如「thank you for taking the time to speak with us during the phone screen」）、
引用了那封邀请，或者回复在电话面试那封邮件的线程里时，仍然是普通的拒信，照常改成 Rejected。

**哪些内容会发给 OpenAI**

大多数邮件由本机规则分类，不离开你的电脑。只有规则拿不准的邮件，并且你在 `.env` 里设置了
`OPENAI_API_KEY` 时，才会把这封邮件的**主题和摘要**（不含正文、发件人地址和附件）发给 OpenAI 的低价模型
做分类，花费记在 `cost_usd` 和每日预算里。看起来像在给 AI 下指令的邮件（疑似提示注入）永远不会发出去。
模型的判断本身不会改动任何岗位：没有本机规则佐证的邮件一律放进晨报的「待人工确认」。

不想发送任何邮件内容时：

```bash
uv run landed gmail sync --no-llm
```

`--no-llm` 只用本机规则；也可以不设置 `OPENAI_API_KEY`（这会同时关闭其他需要 OpenAI 的功能）。

**授权 7 天后失效：如何重新授权**

OAuth 应用处于 **测试（Testing）** 状态时，Google 签发的 refresh token **7 天后失效**。失效后同步会提示
「Gmail 授权已过期或已被撤销」（错误码 `missing_credential`）。`landed gmail status` 默认不联网，
看不出授权已经失效；加 `--check-account` 时它会去 Gmail 问一次，失效时显示 ✗ 和重新授权的命令。这时重新运行一次即可：

```bash
uv run landed setup gmail
```

token 看起来还有效，但你想换账号或重新授权时：

```bash
uv run landed setup gmail --force
```

重新授权会覆盖 `token.json`，已经处理过的邮件不会重复处理。保持测试状态最简单，代价就是大约每周重新授权一次。

**撤销授权**

怀疑 `token.json` 或 `credentials.json` 泄露时立刻撤销：

1. 打开 <https://myaccount.google.com/permissions>，找到你的应用 →「移除访问权限」。泄露的 token 随即失效。
2. 删除本机的 `token.json`。
3. 如果泄露的是 `credentials.json`：在 Google Cloud 控制台「客户端」页面删除这个客户端，按第 4 步新建一个。
4. 需要继续同步时，重新运行 `uv run landed setup gmail`。

**定时任务（无人值守）里的 Gmail**

授权必须由你本人在浏览器里完成，所以设置了 `LANDED_HEADLESS=1` 的定时任务里，
`landed setup gmail` 会直接拒绝运行（退出码 5）。定时的晨报遇到授权失效时只会报告
`missing_credential`，等你回来在终端里运行 `uv run landed setup gmail`。

**Gmail 常见问题**

| 现象 | 原因 | 处理 |
| :--- | :--- | :--- |
| 没有找到 Google OAuth 客户端文件 `credentials.json` | 还没做第 4 步，或文件不在 Landed Agent 文件夹 | 完成第 4 步，或设置 `GMAIL_CREDENTIALS_PATH` |
| 文件明明在，却提示找不到 | macOS 隐藏了扩展名，文件实际叫 `credentials.json.json` | 在终端运行 `ls` 查看，改名为 `credentials.json` |
| `credentials.json` 不是 Desktop app 类型 | 创建的是「Web 应用」客户端 | 按第 4 步重新创建「桌面应用」客户端 |
| 「Google 尚未验证此应用」页面没有「继续」 | 新版界面把按钮收起来了 | 点「高级」→「转至〈你的应用名称〉（不安全）」 |
| 浏览器提示 access_denied | 账号不在测试用户列表 | 第 3 步把你自己的 Gmail 账号加为测试用户 |
| 等待浏览器授权超时 / 授权没有完成 | 5 分钟内没有完成授权，或本机端口被占用 | 重新运行 `uv run landed setup gmail`；浏览器打不开时加 `--no-browser` 复制链接 |
| Gmail 授权已过期或已被撤销 | 测试状态的授权 7 天后失效，或你撤销了授权 | 见上面「授权 7 天后失效」 |
| 没有安装 Gmail 相关依赖 | 没有安装可选依赖 | 在 Landed Agent 文件夹运行 `uv sync --all-extras` |
| Gmail 拒绝了这次只读请求（403） | 没有启用 Gmail API | 完成第 2 步，然后 `uv run landed setup gmail --force` |
| 包含只读以外的 Gmail 权限，已拒绝使用 | 授权时勾选了其他范围 | 撤销授权、删除 `token.json`，重新授权时只勾选 `gmail.readonly` |
| 授权文件没有记录授权范围 | `token.json` 不完整或被改过 | 重新运行 `uv run landed setup gmail`（会覆盖这个文件） |
| 授权文件其他用户也能读取 | `token.json` 权限不是 600 | 通常会自动修复；修复失败时运行 `chmod 600 token.json` |
| 同步提示某条查询达到 200 封上限 | 回溯期内的求职邮件太多 | 用 `--days` 缩短回溯天数，分几次同步 |

### 5.5 面经搜索：Tavily 或 Exa

`/prep` 用它们搜索面经、题目和面试流程。二选一即可，把 Key 写进 `.env`：

```bash
TAVILY_API_KEY=tvly-…
```

没有搜索 Key 时，`/prep` 仍然能做 STAR 映射；Claude 可以用自己的网页搜索找候选网址，但**每个网址在抓取前
都会先列给你看，由你在权限弹窗里批准**。

### 5.6 通知渠道

macOS 系统通知不需要任何 Key，默认就是 `NOTIFY_CHANNELS=macos`。想同时推送到手机：

```bash
NOTIFY_CHANNELS=macos,slack
SLACK_WEBHOOK_URL=https://…
```

通知里只有公司、岗位、日期、数量和花费：不放邮件正文、联系人、薪资底线，也不放本地路径。

配好后自己发一条测试消息（它会真的发出去，内容不含求职数据）：

```bash
uv run landed notify test --channel slack
```

成功时显示「测试通知已发到 1 个渠道，请查看手机或电脑上的消息」。

---

## 6. 每日使用流程

```text
☀️ /morning-brief → 🎯 看总控台 → ✂️ /tailor <job_id> → 启动求职 Chrome → 📨 /apply <job_id> → （收到 OA / 面试）🧠 /prep <job_id>
```

在 Landed Agent 文件夹里运行 `claude` 打开 Claude Code，下面的 slash 命令都在 Claude Code 里输入。
`job_id` 是岗位笔记里的 `job_id`（例如 `litware-cloud-software-engineer-ii-storage-services-20261219`），
在总控台、晨报或 `uv run landed vault list` 里都能找到。

### 6.1 早上：`/morning-brief`

```text
/morning-brief
```

它依次做：Gmail 只读同步 → 岗位雷达（`scout run --backend auto`）→ 对新的 OA / 面试邀请生成启发式备战手册 →
刷新 Excel 和看板 → 写今天的晨报 `05_Daily_Briefings/<日期>_Briefing.md` → 推送一条通知。某一步失败时会记录下来，
后面的步骤照常运行；缺少 Gmail 或搜索凭证的步骤会标为「已跳过」并给出修复方法。

没有 OpenAI Key 时，岗位雷达会生成一个评分包，由 Claude 按 `/scout` 的评分规则打分并入库（用的是 Claude 额度）。

可选参数：`--skip-gmail`（不同步邮件）、`--skip-scout`（不抓新岗位）、`--no-notify`（不推送）。

还没有 `Job_Preferences.md`，或者它的关键词和城市还和示例一样（`example_preferences`）时，岗位雷达这一步
不会抓取，在运行记录里显示为 `!` 已跳过，并附上修复方法；其他步骤照常运行。例如：

```text
    ! 岗位雷达    已跳过：Job_Preferences.md 仍用示例的关键词和城市（虚构候选人），没有抓取新岗位
                  修复：在 Obsidian 里打开 `01_Profile_Base/Job_Preferences.md`，把关键词和城市换成
                        你自己的，再运行 `landed doctor` 确认。
```

Claude 最后用不超过 6 行告诉你：结论、最近的截止和面试、新的 A / B 岗位、待人工确认几项、失败的步骤和修法、晨报路径。
想先离线看看效果：

```bash
uv run landed brief run --skip-gmail --skip-scout --no-notify --dry-run
```

```text
i 晨报预览（没有写入）：7 天内 2 项截止或面试，待人工确认 3 项
  vault/05_Daily_Briefings/2026-12-19_Briefing.md
  - Fabrikam AI · 电话面试 2026-12-22（还剩 3 天）
  - Tailspin Payments · OA 截止 2026-12-24（还剩 5 天）
  - 待人工确认 3 项：需要你决定
  - 状态变化：Fabrikam AI → 初面
  - 新岗位 1 个：C 1
    i Gmail 同步  已跳过（--skip-gmail）
    i 岗位雷达    已跳过（--skip-scout）
    i 面试准备    没有新的 OA / 面试邀请
  通知  预览模式不推送
  下一步：landed brief run --skip-gmail --skip-scout --no-notify
          去掉 --dry-run 正式运行：写入晨报
```

**处理「待人工确认」**：晨报里 `## 待人工确认` 下的每一项都是需要你判断的事（证据不足的邮件、签证政策不明等）。
核实后在晨报或总控台里勾选它；如果确实需要改状态，按这一项最后的说明运行命令（前面加 `uv run`，§5.4、§6.7）。
写着「状态不用改」的什么都不用运行；规则冲突这类没有给出命令的，按这一项的说明自己运行 `uv run landed vault set-status`。
Claude 不会替你处理这些项，也不会用 `--force` 强行改状态。

重新生成晨报时，你的勾选、「待人工确认」和「我的笔记」都会保留；手动改过的晨报会先备份再重写。

### 6.2 看总控台

在 Obsidian 打开 `00_Dashboard/🎯 求职总控台`（预览图见 §3.4）：

1. **KPI**：本周新增、已投递、面试中、Offer。
2. **今日待办**：备战手册里到期的复习任务，可以直接勾选。
3. **7 天内截止与面试**：日期后面带倒计时，例如「2026-12-22（还剩 3 天）」。
4. **待人工确认**：所有晨报里还没勾选的项，最新的在前。
5. **岗位（按评级）**：A / B / C 三组。先从 A 组里挑一个还没定制简历的岗位，进入下一步。

终端里也能看：

```bash
uv run landed vault list --tier A
```

```text
岗位（2）
公司                岗位                          评级   匹配分   状态       截止/面试日
────────────────────────────────────────────────────────────────────────────────────────────────────
Tailspin Payments   Senior Backend Engineer, P…   [A]        90   # OA       2026-12-24（还剩 5 天）
  tailspin-payments-senior-backend-engineer-payments-core-20261210
Fabrikam AI         Senior Software Engineer, …   [A]        88   ☎ Screen   2026-12-22（还剩 3 天）
  fabrikam-ai-senior-software-engineer-ml-platform-20261208
共 2 个岗位，按发现日期从新到旧排列。
```

### 6.3 挑岗位定制简历：`/tailor <job_id>`

```text
/tailor litware-cloud-software-engineer-ii-storage-services-20261219
```

可选 `--template compact_pro`（默认 `modern_clean`）。Claude 会：

1. 读取岗位笔记和事实库（`landed vault show`、`landed resume facts --out vault/.landed/facts.json`）；
2. 从 JD 里提取 8–20 个关键词，和你的母版对比（`landed resume ats`）；母版里没有的关键词是「缺口」，不会写进简历；
3. 起草 `vault/.landed/tailored/<job_id>.json`：每一行引用 1–3 条它所属条目的事实；
4. 跑确定性事实审计（`landed resume audit`），再请只读的 `resume-auditor` 子代理复审，最多 3 轮；
5. 审计通过后生成一页 PDF（`landed resume build … --job <job_id>`），超出一页时自动收紧版式、删掉低优先级要点。

生成 PDF 这一步的输出类似（节选）：

```text
✓ 简历已生成：1 页 · 模板 modern_clean · chromium · 事实审计通过（16 条）
  vault/99_Attachments/Resumes/2026-12-19_Litware-Cloud_Software-Engineer-II-Storage-Services.pdf
  调整  版式收紧：标准 → 稍紧
  ATS 关键词覆盖  45% → 45%
  关键词                  定制前   定制后
  ───────────────────────────────────────
  Storage Services          ✗        ✗
  Replication               ✓        ✓
  On-Call                   ✓        ✓
  C++                       ✗        ✗
  Rust                      ✗        ✗
  …
  岗位  ✎ Tailored
  下一步：landed resume preview vault/99_Attachments/Resumes/2026-12-19_Litware-Cloud_Software-Engineer-II-Storage-Services.pdf
          生成预览图
```

「定制前」「定制后」两列一样，说明这几个缺口在母版里本来就没有，简历也不会替你补上（零编造）。

「调整」几行说明为了放进一页做了什么：先收紧版式（「版式收紧：标准 → 稍紧」，最多到「最紧凑」），还放不下时再省略
低优先级的要点，例如「省略了 Contoso Cloud 的一条要点（优先级 3，来源 exp.contoso.2020.5）」。先省略优先级 3，
再省略优先级 2；优先级 1 的要点永远保留。完整的草稿不会被改动，PDF 对应的那一版另存为
`vault/.landed/tailored/<job_id>.final.json`。

同时，岗位笔记的「匹配度诊断」写入 ATS 关键词覆盖的前后对比，状态从 🆕 已发现 Discovered 变成 📄 已定制 Tailored，Excel 也会刷新。

简历 PDF 保存在 `99_Attachments/Resumes/`，文件名和岗位笔记的文件名相同：岗位笔记
`02_Jobs/2026-12-19_Litware-Cloud_Software-Engineer-II-Storage-Services.md` 的简历是
`99_Attachments/Resumes/2026-12-19_Litware-Cloud_Software-Engineer-II-Storage-Services.pdf`，笔记的 `resume_pdf`
会指向它。所以每个岗位都有自己的一份 PDF：同一天同一家公司的第二个同名岗位（笔记名以 `-2` 结尾）也不会覆盖第一份。

示例岗位定制出来的简历（虚构候选人）：

<img src="assets/tailor_demo_litware.png" alt="为示例岗位 Litware Cloud 定制的一页简历预览" width="420">

两套模板：

| `modern_clean`（默认） | `compact_pro` |
| :-: | :-: |
| <img src="assets/resume_modern_clean.png" alt="modern_clean 模板：单栏、品牌蓝小标题、留白充足" width="300"> | <img src="assets/resume_compact_pro.png" alt="compact_pro 模板：信息密度更高、页边距更小" width="300"> |
| 现代简洁，适合大多数岗位 | 紧凑专业，适合经历较多的候选人 |

黑白打印的效果见 [modern_clean 黑白版](assets/resume_modern_clean_bw.png) 和 [compact_pro 黑白版](assets/resume_compact_pro_bw.png)。

**事实审计会拦下什么**

```text
✗ 简历事实核查未通过
  发生了什么  事实审计未通过：6 处内容无法追溯到母版简历
  为什么      简历零编造：每条内容都必须能在 Master_Resume.md 的事实中找到依据。
  下一步      把每一处无法追溯的内容改写或删除，再运行 `landed resume audit`；不会生成 PDF。
  无法追溯的内容
  1. 专有名词无出处  Summary #1
     职位、级别、学位或荣誉「staff」在引用的事实和条目标题里找不到。头衔和荣誉只能照抄母版；没有就删掉。
     引用事实  summary.1
  2. 数字无出处  Summary #2
     数字「9」在引用的事实里找不到（事实中的数字：6、18000、38%）。改回事实中的原数字，或删掉这个数字。
     引用事实  summary.2
  …
  6. 数字无出处  Experience › exp.northwind.2023 #4
     「under 6 min」的限定词和事实对不上（事实里写的是「6 min」）：under / nearly / over / 200+ / 200-plus 这
     类写法会把数字变成另一种说法。用事实里同一类的限定词，或去掉限定词。
     引用事实  exp.northwind.2023.6
```

上面这次被拦下的原因包括：数字改了（「9」「25,000」）、加了母版里没有的技术（「Rust」）和级别词（「staff」）、
把「38%」写成「by half」、把「6 min」写成「under 6 min」。

- 简历里点名某家公司、某个项目或某所学校的 Summary 句子，只能引用这个条目自己的事实，整句里的数字和技术都要来自
  这个条目。把两家公司的成绩写在同一句里会被拦下（「跨条目引用」），要拆成两句，或者一个公司名都不写。
- 「a decade」「half」这类用词表示的数字也算数字，必须和事实里的数字一致。
- 数字前后的限定词也要和事实一致。事实里写的是「18,000」（没有限定词）时：

  | 简历里写成 | 结果 |
  | :--- | :--- |
  | `under 18,000`、`below 18,000`、`less than 18,000`、`< 18,000` | ✗ 拦下：成了「不到 18,000」 |
  | `more than 18,000`、`at least 18,000`、`> 18,000`、`18,000+`、`18,000-plus`（无论哪种横线） | ✗ 拦下：成了「超过 18,000」 |
  | `over 18,000`、`up to 18,000`、`18,000 plus`（中间有空格） | ! 提示：可能被读成「超过 / 最多」，不挡 PDF |
  | `~18,000`、`nearly 18,000`、`about 18,000` | ! 提示：约数的说法，不挡 PDF |

  事实里本来就带限定词时（例如「200+ endpoints」），照着同一种写法写就能通过。`!` 提示会在审计通过的那一行
  下面列出，`/tailor` 会把它们交给只读的 `resume-auditor` 复审。

**其他情况**

- 岗位已经投递过（Applied 或之后）时，`build` 会以退出码 5 停下：那份简历可能已经发出去了。Claude 会把当前
  的 `resume_pdf` 给你看并询问；你同意后才会用 `--replace` 重新生成（旧 PDF 会保留，新文件另存一份，
  同名时加 `_v2`）。终端里看到的是：

  ```text
  ✗ 需要你确认后才能继续
    发生了什么  这个岗位已经是「OA」状态，简历可能已经投出
    为什么      重新生成会把笔记里的 resume_pdf 换成新文件，之后就看不出当时投的是哪一版。
    下一步      确认要换成新简历时加 --replace（旧 PDF 会保留，新文件另存一份）。
  ```
- 想自己看看 PDF 第一页的样子：照抄「下一步」那条命令（前面加 `uv run`），PNG 会放在 PDF 旁边。预览 vault 以外的
  PDF 时要用 `--out` 指定 PNG 的位置（§7.5）。

### 6.4 启动独立的求职 Chrome

`/apply` 不会碰你日常用的浏览器。它用一个独立的 Chrome（单独的用户目录 `~/.landed-agent-chrome-profile`，
调试端口只监听 127.0.0.1）：

```bash
uv run landed chrome launch
```

成功时显示「求职 Chrome 窗口已启动：…」，下一步是「在求职 Chrome 窗口里登录招聘网站，然后运行
landed apply preflight <job_id>」。

1. 屏幕上会多出一个新的 Chrome 窗口，里面是一个新标签页。它用的是单独的用户目录，所以没有你平时的
   书签、扩展、登录状态和保存的密码，这是有意的；你平时用的 Chrome 窗口不受影响。在**这个新窗口**里登录招聘网站
   （LinkedIn、Greenhouse、Workday 等），之后投递都在这个窗口里进行，投递过程中不要关掉它。
2. 也可以让 Claude 帮你启动，但 `chrome launch` 每次都会弹出权限确认。
3. 检查状态（只读）：

   ```bash
   uv run landed chrome status
   ```

   ```text
   ! 求职 Chrome 窗口没有运行（http://127.0.0.1:9222 没有响应）
       修复：运行 `landed chrome launch`
   ```

<!-- screenshot-wanted: the isolated job-search Chrome window right after `landed chrome launch` (separate profile, signed in to a job site with fictional data) -->

端口上跑的不是求职 Chrome（比如别的浏览器或代理占用了 9222）时，`chrome launch` 会拒绝复用，`/apply` 也不会用它：
关掉那个程序（`lsof -nP -iTCP:9222` 可以看到是谁），或在 `.env` 里换一个 `CHROME_CDP_PORT`。

### 6.5 投递：`/apply <job_id>`（assist 模式）

> [!CAUTION]
> - 用 `/apply` 时保持 Claude Code 默认的权限模式（需要确认的操作都会弹窗）。**不要**切换到 `acceptEdits`、
>   `bypassPermissions` 这类自动批准的模式，也不要用跳过权限的参数启动 Claude Code：
>   最终提交的确认就是那个权限弹窗。
> - v1.0 以 assist 为主：不经过你，什么都不会提交。`APPLY_MODE=auto` 只在一种情况下生效：从你用 `setup.sh`
>   装好的这个源码文件夹运行，并且这个值写在文件夹根目录你自己的 `.env` 里（一个普通文件）。下面这些情况一律按
>   assist 处理，并提示「APPLY_MODE=auto 已忽略」：在命令前面加 `APPLY_MODE=auto` 这类环境变量；`LANDED_HOME`
>   或当前目录里的另一个 `pyproject.toml` 把项目文件夹换成了别处；`LANDED_ENV_FILE` 指向别的文件；`.env` 是
>   符号链接或硬链接，或者放在 vault 里面；用 `uv tool install` 这类方式安装的 `landed`（不是从源码文件夹运行）
>   永远是 assist。auto 模式下，页面上只要有验证码、登录、开放题或任何需要你处理的内容，照样会停下来等你。
> - 定时任务和其他无人值守运行**永远不会投递**：`landed apply` 在那里直接拒绝（`headless_not_allowed`）。

```text
/apply litware-cloud-software-engineer-ii-storage-services-20261219
```

**第 1 步：投递前检查**（不打开浏览器、不写文件）。检查简历已生成且通过审计、申请资料、求职 Chrome、
是否投过、有没有上次没确认的提交。没通过的项会附带修复方法，例如先 `/tailor`、先 `landed chrome launch`。
申请资料还是示例时，Claude 会说「可以试填，但还不能提交：申请资料还是示例」。

**第 2 步：填表，停在提交前**。Landed Agent 在求职 Chrome 里打开申请页，按 `Applicant_Profile.json` 和简历填好
能确定的字段，上传简历，然后停下。个人的或含糊的问题一律留给你。

**第 3 步：Claude 把完整的核对清单给你看**：

1. 将要做什么（公司 + 岗位）、申请页面网址、上传的简历文件；
2. 已填字段一览（电话和邮箱打码显示）；
3. 将提交的回答（每条完整原文，并标明是「你的回答」还是「草稿」）；
4. 待你回答的开放题和草稿（草稿只来自母版简历：「摘录母版简历原句」或「LLM 根据母版简历改写，已通过事实核对」）；
5. 你现在要做的事（验证码、登录、同意框、不认识的必填项：在 Chrome 窗口里处理）；
6. 注意事项；
7. 截图路径，例如 `vault/.landed/apply/<job_id>/review.png`（里面有你的个人信息，请自己打开看）；
8. 最后问你：**提交 / 修改 / 放弃？（默认放弃）**

<!-- screenshot-wanted: the /apply review in Claude Code (fictional applicant) ending with 「提交 / 修改 / 放弃？（默认放弃）」, and the Claude Code permission prompt for `apply submit` -->

**你的三个选择**

| 你说 | 会发生什么 |
| :--- | :--- |
| 修改 | 你直接在 Chrome 窗口里改；或者告诉 Claude 某个问题的回答（它用 `--answer "<key>=<你的原话>"` 填入），或同意用刚才看到的草稿（`--use-drafts`）。每次都会重新生成核对清单，再问你一次 |
| 放弃 | 运行 `apply abort`，什么都不会提交 |
| 提交 | 只有在你看过这份清单、明确说「提交」之后才会进行。Claude 会先告诉你：接下来会弹出一个 Claude Code 权限确认，**批准它就是最终提交**。弹窗里写着要运行的命令 `uv run landed --json apply submit <job_id> --nonce …`：允许就提交，拒绝就什么都不提交。一次性确认码 30 分钟内有效、只能用一次 |

提交前页面会再检查一次；页面变了、找不到提交按钮或确认码过期时，什么都不会点，Claude 会告诉你怎么处理
（通常是在 Chrome 里处理好，再重新开始第 2 步）。你在权限弹窗里拒绝，也什么都不会提交。

**结果**

成功时：

```text
已提交：Litware Cloud · Software Engineer II, Storage Services
投递日期：2026-12-19 · 状态 Applied · Excel 已更新
回执：vault/99_Attachments/Receipts/…/receipt.png、…/receipt.txt
下一步：等招聘方回信，之后运行 /sync-gmail 同步邮件
```

**提交未确认**（`submit_unconfirmed`，也包括提交时按了 Ctrl+C、关了终端或超时）：按钮已经点了（或可能点了），
但没看到确认页面，所以**可能已经投出去了**，也**没有**记为 Applied。请去邮箱或招聘网站确认，然后告诉 Claude 结果；
它在你说明之后才运行（会弹出权限确认）：

```bash
uv run landed apply resolve litware-cloud-software-engineer-ii-storage-services-20261219 --submitted
```

确认没有投出去时用 `--not-submitted`，然后可以重新开始。不确定时什么都不做，**不要再提交一次**（可能会投两次）。

同一个岗位同一时间只能运行一条投递命令（`apply start` / `submit` / `abort` / `resolve`）：比如一个会话正在填表，
另一个会话对同一个岗位运行 `/apply`，后者会立刻停下，提示「这个岗位正在处理」（错误码 `apply_busy`），
什么都不会改。这是为了防止重复投递，或者覆盖刚记下的提交结果。等前一条命令结束后再试；想看当前进度，运行
`uv run landed apply preflight <job_id>`。

**不用 Claude，在终端里投递**：在你自己的终端里运行下面的命令，填好后会显示同样的核对界面，并让你选
`1 提交   2 修改   3 放弃（默认）`，直接回车就是放弃：

```bash
uv run landed apply start litware-cloud-software-engineer-ii-storage-services-20261219
```

### 6.6 收到 OA 或面试邀请：`/prep <job_id>`

`/sync-gmail`（或晨报）发现新的 OA / 面试邀请时，会给出现成的命令，例如：

```text
/prep fabrikam-ai-senior-software-engineer-ml-platform-20261208 --stage Screen --date 2026-12-22
```

`--stage` 是 `OA` / `Screen` / `Onsite`（默认按岗位状态），`--date` 是面试或 OA 截止日期。Claude 会：

1. 用 Tavily / Exa 搜索面经，抓取并清洗找到的网页（缓存 7 天，遵守 robots.txt）；
2. 请只读的 `intel-researcher` 子代理阅读缓存的网页，写出带来源的情报汇总；
3. 把你的 STAR 故事映射到公司价值观（`landed prep star`）；
4. 生成备战手册（`landed prep build`）。

```text
✓ 已生成备战手册（情报汇总）
  04_Interviews/2026-12-22_Fabrikam-AI_Screen_Prep.md
  岗位      Fabrikam AI · Senior Software Engineer, ML Platform
  阶段      Screen（按岗位状态）
  日期      2026-12-22（还剩 3 天）10:00 PT · 30 分钟（以招聘邮件为准）
  情报      5 条结论（题目 4 · 流程 1）：单一来源 5；来源 4 个
  题目分类  Coding 1 · System Design 2 · BQ 1
  STAR      4/4 个价值观有故事（Google 风格 · 按关键词匹配），缺口 0 个
  复习计划  7 项任务
  今天要做  通读本手册和来源，标出不熟的题；限时练 3 道与岗位相关的 Coding 题（每道 ≤ 45 分钟）
  公司笔记  03_Companies/Fabrikam AI.md（已更新）
  …
  ! 已忽略 2 条没有来源链接的条目（…）：每条结论都必须带来源。
  …
  ! 1 个页面疑似提示注入（example.org）：不计入多源印证；只有这些页面提到的题目不会排进「优先准备」
    和练习任务。
  …
  下一步：在 Obsidian 打开手册，按「倒计时计划」复习；
          岗位详情：landed vault show fabrikam-ai-senior-software-engineer-ml-platform-20261208
```

- 每条结论都带来源：至少两个不同网站都提到才标「多源印证」，否则是「单一来源」。没有来源的条目会被丢掉。
- 复习计划是 Tasks 任务，到期后出现在总控台的「今日待办」里。
- 重新生成时，`## 我的笔记` 以及之后的内容、你自己加的章节和已勾选的任务都会保留；你改过的生成内容会先备份。
- 没有搜索 Key 时，Claude 会先把候选网址列给你，你批准后才抓取（§5.5）。

### 6.7 面试之后：更新状态

大多数状态变化由 `/sync-gmail` 根据邮件自动完成，Offer 除外：Offer 邮件只会列在晨报的「邮件待确认」里，
状态不变。你看过邮件后，按这一项最后的说明运行命令（前面加 `uv run`）。岗位已经是 Onsite 时只有一条，例如
`uv run landed vault set-status --date 2026-12-19 fabrikam-ai-senior-software-engineer-ml-platform-20261208 Offer`；
岗位还在 Applied、OA 或 Screen 时，这一项先给出补记 Onsite 的命令，再给出这一条（§5.4）。
你自己知道结果时（例如电话里得知进入终面），也这样手动更新：

```bash
uv run landed vault set-status fabrikam-ai-senior-software-engineer-ml-platform-20261208 Onsite --note "电话面试通过，约了终面"
```

```text
✓ 已把「Fabrikam AI · Senior Software Engineer, ML Platform」从 初面 Screen 改为 终面 Onsite
  vault/02_Jobs/2026-12-08_Fabrikam-AI_Senior-Software-Engineer-ML-Platform.md
  时间线  - **2026-12-19**：状态 Screen → Onsite（电话面试通过，约了终面）
  下一步：landed vault show fabrikam-ai-senior-software-engineer-ml-platform-20261208 查看完整时间线
```

状态只能按顺序流转：`Discovered → Tailored → Applied → OA / Screen → Onsite → Offer`（OA 和 Screen 之间可以互转）。
还没结束的岗位随时可以改成 `Rejected` 或 `Ghosted`；`Ghosted` 之后对方又回音了，可以再改成 OA、Screen、Onsite
或 Offer；`Offer` 之后只能改成 `Rejected`（Offer 被撤回或你拒绝了）；`Rejected` 是终点。跳步时会被拒绝，
并告诉你可以改成哪些状态：

```text
✗ 无法修改「Contoso Robotics · Backend Engineer」的状态
  发生了什么  不能把状态从 已发现 Discovered 改为 终面 Onsite，笔记没有做任何修改。
  为什么      已发现 Discovered 只能流转到：已定制 Tailored、未通过 Rejected、无回音 Ghosted
  下一步      改成上面列出的状态之一，例如：
              `landed vault set-status contoso-robotics-backend-engineer-20261219 Tailored`
              确实要改成 Onsite（例如手动纠错）时加上 `--force`，时间线会注明
              「手动改，跳过了状态检查」：
              `landed vault set-status contoso-robotics-backend-engineer-20261219 Onsite --force`
```

`--date` 可以补记过去的日期（例如 `--date 2026-12-17`），但不能晚于今天（按 `LANDED_TIMEZONE` 算）：
时间线记的是这次变化发生的那一天。写了将来的日期时什么都不会改（错误码 `future_date`）：

```text
✗ 命令参数有误
  发生了什么  `--date 2026-12-25` 还没到，状态没有修改
  为什么      时间线日期是这次变化发生的那一天，不能晚于今天（2026-12-19，时区 America/Los_Angeles）。
  下一步      写实际发生的那一天，或去掉 `--date` 用今天；将来的面试或截止日写进笔记的 `next_deadline`。
```

`--force` 只用于你自己的手动纠错（例如一个岗位被误标成了 Rejected）：它跳过状态检查，时间线那一行的括号里
会注明「手动改，跳过了状态检查」，输出里也会多一行提醒：

```bash
uv run landed vault set-status adatum-health-senior-backend-engineer-claims-platform-20261205 Screen --force --note "误标为未通过，其实还在初面"
```

```text
✓ 已把「Adatum Health · Senior Backend Engineer, Claims Platform」从 未通过 Rejected 改为 初面 Screen
  vault/02_Jobs/2026-12-05_Adatum-Health_Senior-Backend-Engineer-Claims-Platform.md
  时间线  - **2026-12-19**：状态 Rejected → Screen（误标为未通过，其实还在初面；手动改，跳过了状态检查）
! 这次修改跳过了状态检查，时间线里已注明是手动改的。
  下一步：landed vault show adatum-health-senior-backend-engineer-claims-platform-20261205 查看完整时间线
```

投递记录不要用 `set-status` 改，用 `/apply`（§6.5）。

---

## 7. 命令参考

本节列出每个命令的作用、关键参数和示例输出。每个参数的完整说明见 [COMMANDS.md](COMMANDS.md)，
也可以随时运行 `uv run landed <组> <命令> --help`。

### 7.1 Slash 命令（在 Claude Code 里输入）

| 命令 | 作用 | 参数 | 联网 / 花钱 |
| :--- | :--- | :--- | :--- |
| `/setup-check` | 🩺 运行 `landed doctor`，解释每个 `!` 和 `✗`，给出下一步 | 无 | 不联网 |
| `/scout` | 🧭 抓取 → 过滤 → 去重 → 评分 → A / B 岗位写进 `02_Jobs/` | `--dry-run`、`--limit N`、`--backend auto\|openai\|claude` | 招聘网站；OpenAI 或 Claude |
| `/tailor <job_id>` | ✂️ 零编造、一页、对 ATS 友好的简历 PDF | `--template modern_clean\|compact_pro` | Claude |
| `/apply <job_id>` | 📨 填表，停在提交前，等你确认（§6.5） | 无 | 招聘网站；可选 OpenAI 草稿 |
| `/sync-gmail` | 📬 只读同步邮件，更新状态和截止日（Offer 由你确认），导出 Excel，提示要准备的面试 | `--days N`、`--dry-run` | Gmail（只读）；可选 OpenAI |
| `/prep <job_id>` | 🧠 带来源的面经情报、STAR 映射、倒计时复习计划 | `--stage OA\|Screen\|Onsite`、`--date YYYY-MM-DD` | Tavily / Exa、网页；Claude |
| `/morning-brief` | ☀️ 同步、雷达、面试准备、晨报、一条通知（从不投递） | `--skip-gmail`、`--skip-scout`、`--no-notify` | 同上，全部只读 |

`/scout` 的 `--dry-run` 只抓取、过滤、去重：不评分、不调用模型、不写笔记、不标记已处理。

### 7.2 CLI 约定

- 写法：`uv run landed [--json] [-v] <组> <命令> [参数]`。全局选项 `--json`（输出一个 JSON 对象）、
  `-v` / `--verbose`（调试日志和 traceback）、`--version` 要写在 `landed` 后面、组名前面。
- 输出里「下一步：landed …」的意思是在仓库根目录运行 `uv run landed …`。
- 出错时总是三行：发生了什么 / 为什么 / 下一步。

| 退出码 | 含义 |
| :-: | :--- |
| 0 | 成功 |
| 1 | 出错（看「下一步」） |
| 2 | 命令参数有误（看提示里的 `--help`） |
| 3 | LLM 每日预算用完 |
| 4 | 校验或事实审计没通过 |
| 5 | 需要你确认（例如投递前的核对、替换已发出的简历） |

### 7.3 自检与配置：`doctor` · `config` · `llm`

| 命令 | 作用 | 关键参数 |
| :--- | :--- | :--- |
| `landed doctor` | 一键自检，每项给出修复命令 | 无 |
| `landed config show` | 显示全部设置，密钥打码 | 无 |
| `landed config paths` | 显示 vault、数据库和凭证文件的路径，以及是否存在 | 无 |
| `landed llm usage` | 某一天的 LLM 调用次数、Token 和花费 | `--day YYYY-MM-DD`（默认今天） |
| `landed llm budget` | 今天的花费和 `LLM_DAILY_BUDGET_USD` | 无 |

`doctor` 和 `config show` 的输出见 §2.4、§5.1，`llm` 见 §10。`config paths`：

```text
Landed Agent 路径
    名称                     路径
──────────────────────────────────────────────────────────
✓   project_root             ~/…/landed-agent
✓   env_file                 ~/…/landed-agent/.env
✓   db_path                  ~/…/landed-agent/vault/.landed/landed.db
✗   gmail_credentials_path   ~/…/landed-agent/credentials.json
✗   gmail_token_path         ~/…/landed-agent/token.json
…
```

### 7.4 岗位笔记与报表：`vault` · `export`

| 命令 | 作用 | 关键参数 |
| :--- | :--- | :--- |
| `landed vault validate` | 校验全部岗位和公司笔记，有错误时退出码 4 | 无 |
| `landed vault list` | 列出岗位 | `--status <状态>`、`--tier A\|B\|C\|Skip`（都可重复） |
| `landed vault show <job_id>` | 一个岗位的详情和时间线 | `<job_id>` 也可以是文件名或路径 |
| `landed vault new-job` | 手动新建岗位笔记（公司页不存在时一并创建） | `--company`、`--role`（必填）、`--url`、`--location`、`--source`、`--tier`、`--score`、`--jd-file`、`--date` |
| `landed vault set-status <job_id> <状态>` | 按状态机改状态，写时间线和状态历史 | `--note`、`--date`、`--force`（只用于手动纠错） |
| `landed vault board` | 重新生成投递进度看板（不改岗位笔记） | 无 |
| `landed export excel` | 从 vault 导出 `tracker.xlsx`（只读派生） | `--out <路径>` |

```bash
uv run landed vault validate
```

```text
✓ vault 校验通过：检查了 12 篇笔记
```

```bash
uv run landed vault show tailspin-payments-senior-backend-engineer-payments-core-20261210
```

```text
Senior Backend Engineer, Payments Core @ Tailspin Payments
  job_id       tailspin-payments-senior-backend-engineer-payments-core-20261210
  状态         # OA
  评级         [A]
  匹配分       90（技能 5 · 签证 4 · 薪资 4）
  地点         Seattle, WA (hybrid)
  薪资         $180k–$235k
  …
  截止/面试日  2026-12-24 OA 截止（还剩 5 天）
  简历         vault/99_Attachments/Resumes/2026-12-12_Tailspin-Payments_Senior-Backend-Engineer-Payments-Core.pdf
  面试准备     vault/04_Interviews/2026-12-24_Tailspin-Payments_OA_Prep.md
  笔记         vault/02_Jobs/2026-12-10_Tailspin-Payments_Senior-Backend-Engineer-Payments-Core.md
时间线（4）
  2026-12-17  收到在线测评（OA）邀请，截止 2026-12-24，时长 90 分钟（2 道 Coding + 1
              道系统设计简答）。状态 Applied → OA
  2026-12-12  状态 Tailored → Applied（网页提交，已保存回执截图）
  …
✓ 原始 JD 已归档
```

手动添加一个岗位。JD 原文要先放进 vault 的 JD 文件夹 `vault/.landed/jd/`：`--jd-file` 只读这个文件夹
（及其子文件夹）里的文件。

```bash
mkdir -p vault/.landed/jd
pbpaste > vault/.landed/jd/contoso-backend.md
uv run landed vault new-job --company "Contoso Robotics" --role "Backend Engineer" --url https://jobs.example.com/123 --tier B --score 78 --jd-file vault/.landed/jd/contoso-backend.md
```

（`pbpaste` 把剪贴板里复制好的 JD 存成文件。）

```text
✓ 已新建岗位笔记：Contoso Robotics · Backend Engineer
  vault/02_Jobs/2026-12-19_Contoso-Robotics_Backend-Engineer.md
  job_id  contoso-robotics-backend-engineer-20261219
  已创建公司页  vault/03_Companies/Contoso Robotics.md
  下一步：/tailor contoso-robotics-backend-engineer-20261219
```

`--jd-file` 指向这个文件夹以外的文件（例如「下载」文件夹里的）时，命令会拒绝，什么都不创建（错误码
`jd_file_not_allowed`），并直接给出复制命令：

```text
✗ 命令参数有误
  发生了什么  不能读取 JD 文件 `/Users/user/Downloads/contoso-backend.md`，什么都没有创建
  为什么      `--jd-file` 只读 vault 的 JD 文件夹 `/Users/user/landed-agent/vault/.landed/jd/` 里的
              文件（符号链接按它指向的位置算）；别处的文件可能是私密文件（例如 `~/.ssh` 里的密钥），
              不会被存进笔记。
  下一步      先复制到 vault 的 JD 文件夹：
              `mkdir -p '/Users/user/landed-agent/vault/.landed/jd' && cp '/Users/user/Downloads/contoso-backend.md' '/Users/user/landed-agent/vault/.landed/jd/'`
              再改用复制后的文件：
              `--jd-file '/Users/user/landed-agent/vault/.landed/jd/contoso-backend.md'`
              也可以不传 `--jd-file`，之后把 JD 粘贴进笔记。
```

照着运行那两条命令即可（去掉两边的反引号）。即使放进了 JD 文件夹，看起来像密钥或数据库的文件
（例如 `.env`、`*.pem`、`*.db`、`token.json`、隐藏文件夹里的文件）、内容里有私钥或 OAuth 密钥的文件、
符号链接和硬链接也会被拒绝；超过 1 MiB 的文件会提示太大（`jd_file_too_large`）。

`set-status` 的输出见 §6.7。看板和 Excel：

```text
i 投递进度看板已是最新：7 张卡片，分布在 6 列
  vault/00_Dashboard/📋 投递进度看板.md
```

```text
✓ 已导出 7 个岗位（已发现 2 · 已定制 1 · 已投递 1 · 在线测评 1 · 初面 1 · 未通过 1）
  ~/…/vault/99_Attachments/Exports/tracker.xlsx
```

Excel 是只读派生：状态变化后会自动重新导出，在 Excel 里改的内容不会写回 vault，下次导出会被覆盖。

### 7.5 简历：`resume`

| 命令 | 作用 | 关键参数 |
| :--- | :--- | :--- |
| `landed resume facts` | 解析母版简历，列出事实 ID | `--out <路径>` 写成 JSON |
| `landed resume audit <草稿.json>` | 事实审计（不生成 PDF），不通过时退出码 4 | 无 |
| `landed resume build <草稿.json>` | 审计通过后生成一页 PDF | `--job <job_id>`、`--template`、`--renderer`、`--no-fit`、`--out`、`--replace` |
| `landed resume ats --job <job_id>` | ATS 关键词覆盖：母版 → 定制简历 | `--pdf`、`--keywords`、`--write`（写进「匹配度诊断」） |
| `landed resume preview <PDF>` | 把 PDF 某一页渲染成 PNG | `--out`、`--page N` |
| `landed resume templates` | 列出简历模板和示例图 | 无 |

`--out` 一般不用写，默认位置就是对的：带 `--job` 的 PDF 放进 `vault/99_Attachments/Resumes/`（和岗位笔记同名），
不带 `--job` 时放在草稿旁边；预览图放在 PDF 旁边；`facts` 不带 `--out` 时只在终端列出事实，`/tailor` 把事实库写到
`vault/.landed/facts.json`。`resume` 的命令不经确认就能运行，所以自己写 `--out` 时，只能写到给生成文件留的位置：

| 命令 | `--out` 只能写到 |
| :--- | :--- |
| `build`、`preview` | `vault/99_Attachments/Resumes/` 或 `vault/.landed/` 里；带 `--job` 时 PDF 只能在 `vault/99_Attachments/Resumes/` 里 |
| `facts` | `vault/.landed/resume/` 里，或 `vault/.landed/` 下以 `facts` 开头的 `.json` 文件（例如 `vault/.landed/facts.json`） |

- 文件名必须以这个命令的扩展名结尾（`build` 是 `.pdf`，`preview` 是 `.png`，`facts` 是 `.json`），否则是
  `invalid_output_path`；
- 其他位置（vault 以外、`02_Jobs/` 等笔记文件夹）一律拒绝，错误码 `path_not_allowed`，什么都不写。提示里会列出允许的
  文件夹，并给一个例子：

  ```text
  ✗ 输出路径不可用
    发生了什么  输出文件只能放在 vault/99_Attachments/Resumes/ 或 vault/.landed/ 里：x.pdf
    为什么      resume 命令可以不经确认直接运行，所以它只写 vault 里给生成文件留的位置，不会覆盖 vault 之外的文件（例如
                ~/.claude/settings.json）或你的笔记。这些目录本身指向 vault 之外（符号链接）时也不行。
    下一步      换成 vault/99_Attachments/Resumes/ 或 vault/.landed/，例如 `--out vault/.landed/x.pdf`；或去掉 --out 用默
                认位置。
  ```

- `vault/.landed/apply/`、`vault/.landed/intel/`（`/apply` 的投递进度、`/prep` 的搜索结果）也不能写，同样是
  `path_not_allowed`；`01_Profile_Base/` 永远不能写（母版简历和申请资料只由你本人编辑）。
- 预览 vault 以外的 PDF（例如「下载」文件夹里的旧简历）时，默认位置（PDF 旁边）不在允许的文件夹里，要用 `--out` 指定：

  ```bash
  uv run landed resume preview ~/Downloads/old_resume.pdf --out vault/.landed/old_resume.png
  ```

`facts`、`audit`、`build` 的输出见 §4.1 和 §6.3。其他几个：

```bash
uv run landed resume ats --job litware-cloud-software-engineer-ii-storage-services-20261219
```

```text
  ATS 关键词覆盖  45% → 45%
  关键词                  定制前   定制后
  ───────────────────────────────────────
  Storage Services          ✗        ✗
  Replication               ✓        ✓
  …
i 关键词来源：JD + 草稿 litware-cloud-software-engineer-ii-storage-services-20261219.final.json 的 target_keywords，与
  `resume build` 相同
i 仍未覆盖：Storage Services、C++、Rust、Paxos、file systems、performance profiling（只有母版简历里真实存在的经历才能补
  上，不要编造）
```

`ats` 和 `build` 用同一组关键词：JD 里识别出的，加上草稿里的 `target_keywords`。`vault/.landed/tailored/` 里没有这个
岗位的草稿时只用 JD，「关键词来源」一行会注明，覆盖率可能和 `build` 显示的不同。

```bash
uv run landed resume preview vault/99_Attachments/Resumes/2026-12-19_Litware-Cloud_Software-Engineer-II-Storage-Services.pdf
```

```text
✓ 预览图已生成（第 1 / 1 页）
  vault/99_Attachments/Resumes/2026-12-19_Litware-Cloud_Software-Engineer-II-Storage-Services.png
```

```bash
uv run landed resume templates
```

```text
  简历模板
  模板                   说明                                                        示例图
  ──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
  modern_clean（默认）   现代简洁：单栏、品牌蓝小标题、留白充足，适合大多数岗位      docs/assets/resume_modern_clean.png
  compact_pro            紧凑专业：信息密度更高、页边距更小，适合经历较多的候选人    docs/assets/resume_compact_pro.png
i 可用渲染器：chromium
```

### 7.6 岗位雷达：`scout`

| 命令 | 作用 | 关键参数 |
| :--- | :--- | :--- |
| `landed scout run` | 抓取 → 过滤 → 去重 → 评分 → 入库 | `--dry-run`、`--limit N`、`--backend auto\|openai\|claude` |
| `landed scout score <岗位文件>` | 给一个岗位文件重新评分，生成评分包（不写笔记） | `--backend`、`--out <文件>` |
| `landed scout ingest --packet <文件>` | 读入 Claude 的评分结果，把 A / B 岗位写进 vault | `--scores <文件>` |

`--backend auto`（默认）：有 OpenAI Key 时用 OpenAI 批量评分，否则生成评分包交给 Claude。`scout run` 抓取时有进度条
（「正在抓取 LinkedIn（2/4）」），结束时的第一行是结论，例如：

- 有新岗位：`新增 2 个岗位（B 2），已写入 02_Jobs/`，下一步是 `/tailor <job_id> 为最匹配的岗位定制简历`；
- 没有 OpenAI Key：`已生成评分包：12 个新岗位等待 Claude 评分`，下一步是在 Claude Code 里运行 `/scout` 完成评分；
- 试运行：`试运行完成：12 个新岗位待评分（没有写入笔记，也没有标记为已处理）`；
- 什么都没有：`没有新岗位：抓取 40 个，都被过滤或之前已处理过`；
- 找到的岗位你都已经有笔记了：`没有新岗位：找到的 3 个岗位都已有你的笔记`（这些笔记不会被改动，也不会重复建）。

结论下面是漏斗和被过滤掉的原因，例如（测试用的虚构岗位）：

```text
✓ 试运行完成：5 个新岗位待评分（没有写入笔记，也没有标记为已处理）
  漏斗    抓取 12 → 过滤后 7 → 去重后 5（新岗位）
  过滤掉  职级 2 · 公司黑名单 1 · 薪资 1 · 关键词 1；重复 2
  待评分的新岗位（5）
  公司                岗位                                地点           薪资
  ───────────────────────────────────────────────────────────────────────────────────
  Contoso Payments    Senior Backend Engineer, Payments   Seattle, WA    $180k–$230k
  Fabrikam Cloud      Software Engineer II, Platform      Remote         ≈$177k–$208k
  …
  ≈ 按时薪/月薪折算成年薪 · — 表示 JD 没写薪资
```

试运行最多列出 10 个新岗位。更多时，表格下面会写还有几个没列出，并给出列出全部岗位的命令：它就是这次试运行加上
`--json`（写在 `landed` 后面），同样不写笔记、不标记已处理，可以放心再跑一次。

A / B 岗位会建笔记和公司笔记；C / Skip 只标记为已处理，不建笔记。需要签证担保而 JD 明确不担保的岗位一律记为 Skip。
关键词和城市还和示例一样时，`scout run` 不会抓取，以 `example_preferences` 停下（§4.3）。

还没有求职偏好时：

```text
✗ 缺少求职偏好
  发生了什么  没有找到求职偏好 `Job_Preferences.md`。
  为什么      /scout 需要从这里读取关键词、城市、站点、黑名单和评分权重。
  下一步      …
```

处理方法见 §4.3。

### 7.7 Gmail：`setup` · `gmail`

| 命令 | 作用 | 关键参数 |
| :--- | :--- | :--- |
| `landed setup gmail` | 引导完成 Gmail 只读授权（只由你本人在终端运行） | `--force`（重新授权）、`--no-browser`（只打印链接） |
| `landed gmail status` | 检查授权状态，默认不联网 | `--check-account`（联网读取授权的邮箱，打码显示） |
| `landed gmail sync` | 只读同步最近 N 天的求职邮件，更新岗位状态（Offer 除外，见下） | `--days N`、`--dry-run`、`--no-llm` |
| `landed gmail classify <邮件.json>` | 离线调试：用保存的邮件 JSON 试跑分类和岗位匹配 | 无 |

`setup gmail` 和 `gmail status` 的输出见 §5.4。`gmail sync` 结束时的第一行类似
「Gmail 同步完成：更新 2 个岗位 · 1 封新邮件待你确认」；试运行时是「试运行：将更新 2 个岗位 · 1 封邮件待你确认（没有写入任何文件）」；
没有新邮件时是「没有新的求职邮件（扫描 30 封，28 封已处理过）」。

`gmail sync` 从不自动把岗位改成 Offer：Offer 邮件只列在「邮件待确认」里，你看过邮件后按这一项最后的说明运行
`vault set-status` 命令（前面加 `uv run`，§5.4）。终端里列出的待确认邮件只有日期、发件域名和原因，命令和说明在晨报里。
`--json` 输出的 `pending[].action` 是同样的内容：一条 `landed …` 命令；岗位要先补记别的状态、状态不用改或改不过去时，
是一句说明（里面的命令放在反引号里）；规则冲突和疑似提示注入的邮件是 `null`。

`gmail classify` 只显示每封邮件被分成哪一类，不改任何岗位（下面用的是测试用的虚构邮件）：

```text
✓ 已分类 13 封邮件（只用本地规则）：12 封通过预过滤
  日期         发件域名                主题         分类                   置信度   证据 · 岗位
  ─────────────────────────────────────────────────────────────────────────────────────────
  2026-12-18   hackerrankforwork.com   Woodgrove…   OA 邀请                   97%   ats · woodgrove…
  2026-12-17   myworkday.com           Thank you…   申请确认                  94%   ats · woodgrove…
  2026-12-19   hire.lever.co           Your appl…   申请确认                  94%   ats · litware-c…
  …
  下一步：`landed gmail sync --fixture <file>` 预览这些邮件会怎样更新岗位
```

`gmail sync` 还有 `--fixture` / `--apply-fixture` 两个参数，只用于开发和演示，正常使用时不要加。

### 7.8 面试准备：`intel` · `prep`

| 命令 | 作用 | 关键参数 |
| :--- | :--- | :--- |
| `landed intel search "<公司>"` | 用 Tavily / Exa 搜索面经、题目和流程 | `--role`、`--stage OA\|Screen\|Onsite`、`--max-results <1–20>`、`--days N` |
| `landed intel fetch --from <结果文件>` | 抓取并清洗搜索结果里的网页（缓存 7 天） | `--limit <1–50>`、`--refresh`；也可以直接给网址（会先请你确认） |
| `landed prep star --company "<公司>"` | STAR 故事 ↔ 公司价值观，找出缺口 | `--framework amazon_lp\|google\|meta\|generic`、`--no-embed` |
| `landed prep build <job_id> --summary <文件>` | 用情报汇总 JSON 生成备战手册 | `--stage`、`--date`、`--force`（先备份） |
| `landed prep run <job_id>` | 不用 Claude 的一键版：搜索 → 抓取 → 启发式汇总 → 备战手册 | `--stage`、`--date`、`--max-fetch`、`--force` |

`intel search` 成功时显示「找到 10 条搜索结果（Tavily，2 条查询）」和结果文件路径；`intel fetch` 显示
「抓取了 6/8 个网页（其中 2 个来自缓存）」，每个网页一行（网站 · 标题 · 字数）。`intel fetch --from` 只接受
`intel search` 自己写出的结果文件；搜索结果或网页里像是在给 AI 下指令的内容会被标为「疑似提示注入」。

`prep star` 和 `prep build` 的输出见 §4.4 和 §6.6。`--summary` 必须是 `vault/.landed/` 里的 `.json` 文件。
`prep run` 生成的手册用的是启发式汇总，质量不如 `/prep`；已有 `/prep` 生成的手册时，它会以退出码 5 停下，
除非你加 `--force`（旧手册会先备份）。

### 7.9 投递：`chrome` · `apply`

| 命令 | 作用 | 关键参数 |
| :--- | :--- | :--- |
| `landed chrome launch` | 启动求职专用 Chrome（已运行则复用；在 Claude Code 里会弹出权限确认） | 无 |
| `landed chrome status` | 求职 Chrome 是否在运行（只读） | 无 |
| `landed apply preflight <job_id>` | 投递前检查（不打开浏览器、不写文件） | 无 |
| `landed apply start <job_id>` | 填好申请表，停在提交前 | `--answer "<KEY>=<TEXT>"`（可重复）、`--use-drafts`、`--reload`、`--no-llm` |
| `landed apply submit <job_id> --nonce <确认码>` | 提交你确认过的申请表（总会弹出权限确认） | `--nonce` 必填 |
| `landed apply abort <job_id>` | 放弃这次投递，不会提交 | 无 |
| `landed apply resolve <job_id>` | 告诉 Landed 上次未确认的提交有没有送达（只由你决定） | `--submitted` / `--not-submitted` |

`--engine` 在 v1.0 只有 `playwright` 一个值（browser-use 已停用）。完整流程和输出见 §6.4、§6.5。
`preflight` 通过时显示「投递前检查通过：<公司> · <岗位>」和检查表，下一步是 `landed apply start <job_id>`；
`apply start` 在终端里显示「需要你确认：即将提交申请」面板和 `1 提交   2 修改   3 放弃（默认）`；
`apply submit` 成功时显示「已提交，招聘网站显示了确认页面：状态 → Applied」和回执路径。

### 7.10 晨报、通知和定时任务：`brief` · `notify` · `schedule`

| 命令 | 作用 | 关键参数 |
| :--- | :--- | :--- |
| `landed brief run` | 运行晨报（只读，不会投递） | `--skip-gmail`、`--skip-scout`、`--no-notify`、`--dry-run` |
| `landed notify test` | 发一条测试消息（不含求职数据，会真的发出） | `--channel macos\|slack\|feishu\|discord\|telegram`（可重复） |
| `landed schedule install` | 安装每日晨报（默认 08:00） | `--time HH:MM` |
| `landed schedule uninstall` | 卸载每日晨报 | 无 |
| `landed schedule status` | 每日晨报是否安装、上次和下次运行时间 | 无 |

`brief run` 联网（Gmail 只读 + 招聘网站）；只想离线重建晨报时加 `--skip-gmail --skip-scout`。`--dry-run` 只预览，
仍会联网，但不写入、不推送。输出见 §6.1，`schedule` 见 §8，`notify test` 见 §5.6。

---

## 8. 定时晨报

每天 08:00 自动运行一次 `/morning-brief`，你起床时晨报已经写好，通知也到了。它是**只读**的：从不投递、
从不填表、不能运行任意命令。

### 8.1 它怎么运行

macOS 的 launchd 在设定时间运行 `scripts/run_daily.sh`，脚本以无人值守模式（`LANDED_HEADLESS=1`）启动受限的 Claude Code：

- `claude --restricted` 只加载 `scripts/headless.settings.json`，不读你自己的权限设置；
- 只允许 Bash、Read、Write 三个工具，没有 slash 命令工具（所以调用不了 `/apply`），没有网页工具，没有 MCP；
- 安全钩子只放行单条只读的 `uv run landed --json …` 命令，`landed apply` 在这里直接拒绝；
- 最长运行 30 分钟，超时会被停止；同一时间只会有一个在跑。

先预览它会运行的命令（不会真的运行）：

```bash
bash scripts/run_daily.sh --dry-run
```

```text
would run (LANDED_HEADLESS=1, timeout 1800s):
  claude  -p  /morning-brief  --restricted  --tools  Bash\,Read\,Write  --strict-mcp-config  --permission-mode  dontAsk  --settings  ~/…/landed-agent/scripts/headless.settings.json
```

建议在安装之前手动试跑一次（需要已登录 Claude Code，会用掉一次晨报的 Claude 额度）：

```bash
bash scripts/run_daily.sh
```

### 8.2 开启

```bash
uv run landed schedule install --time 08:00
```

成功时：

```text
✓ 已安装每日晨报：每天 08:00 运行（只读，不会投递）
  配置文件  ~/Library/LaunchAgents/com.landedagent.daily.plist
  日志      ~/…/landed-agent/logs/daily
  …
  取消      uv run landed schedule uninstall
  下一步：bash scripts/run_daily.sh --dry-run
          预览定时任务会运行的命令（不会真的运行）
```

想换时间，用新的 `--time` 再运行一次（显示「已更新每日晨报」）。时间是 Mac 的本地时间，24 小时制。

晨报里的「今天」默认也按 Mac 的系统时区计算，所以 08:00 的任务写的就是当天的晨报；只有你明确设置了和系统不同的
`LANDED_TIMEZONE`（例如旧版本 `.env` 里留下的那一行，见 §5.2）时两者才会不一致，`landed doctor` 的「时区」一项会提示（§2.4）。

### 8.3 查看状态和日志

```bash
uv run landed schedule status
```

没安装时：

```text
每日晨报（定时任务）
  i 未安装：不会每天自动生成晨报（可选，只读，不会投递）
  下一步：uv run landed schedule install --time 08:00
```

安装后会显示配置文件、日志目录、上次运行（以及结果）和下次运行时间。下次运行时间按 Mac 的系统时区计算，
因为 launchd 就按它运行；终端里设置的 `TZ` 不影响这个时间。每天的日志在 `logs/daily/YYYY-MM-DD.log`（权限 600，
已脱敏，不进 Git）。`landed doctor` 的「定时晨报」一项也会显示同样的信息。

Mac 在 08:00 处于睡眠时，launchd 会在唤醒后补跑一次；关机时不会补跑。

### 8.4 关闭

```bash
uv run landed schedule uninstall
```

```text
✓ 已卸载每日晨报，之后不会再自动运行。
  下一步：uv run landed schedule install
          想恢复每天自动运行时用这条命令
```

休假或暂停求职时卸载即可，数据不受影响。

不想用 launchd 时，`scripts/launchd/crontab.example` 里有一条等价的 crontab 写法。

**常见错误**

| 现象 | 原因 | 处理 |
| :--- | :--- | :--- |
| 日志里 `finished with exit code 127` | 定时任务找不到 `claude` | 确认 `claude` 在 `~/.local/bin`、`/opt/homebrew/bin` 或 `/usr/local/bin` 之一；`landed doctor` 的「Claude Code」一项会检查 |
| 日志里 `skipped (another run is in progress)` | 上一次还没结束 | 正常；连续出现时看上一次的日志 |
| 日志里 `exit code 124` | 超过 30 分钟被停止 | 通常是招聘网站太慢；第二天会再跑。也可以在 `Job_Preferences.md` 里减少 `sites` 或 `results_per_search` |
| 晨报里 Gmail 一步是 `missing_credential` | 7 天的 Gmail 授权过期了 | 在你自己的终端运行 `uv run landed setup gmail`（§5.4） |
| 08:00 没有运行 | 没安装、Mac 关机，或安装后移动了仓库 | `uv run landed schedule status`；移动过仓库就重新 `schedule install` |

---

## 9. 隐私与安全

### 9.1 永远不会上传到 GitHub 的文件

| 文件 | 里面是什么 |
| :--- | :--- |
| `vault/` | 你的简历、岗位笔记、邮件摘要、面试笔记、投递回执、`vault/.landed/` 里的本机状态 |
| `.env`（以及 `.env.*`，`.env.example` 除外） | 你的 Key 和设置 |
| `credentials.json` | Google OAuth 客户端密钥 |
| `token.json` | Gmail 只读令牌 |
| `*.db`（以及 `*.sqlite`） | 去重库、状态历史、LLM 用量 |

`.mcp.json`、`logs/`、`.landed/` 也被忽略。三道防线：

1. `.gitignore` 忽略上面这些文件；
2. `setup.sh` 安装的 pre-commit 钩子（`scripts/check_privacy.py`）在每次提交前拦截私人文件、像密钥的字符串、
   真实的邮箱和电话；
3. 项目的 Claude Code 安全钩子（guard hook）阻止 Agent 读取 `.env`、`token.json` 等密钥文件，
   也阻止它绕过 CLI 直接改母版简历、投递记录和数据库。

### 9.2 哪些数据会离开你的电脑

| 去哪里 | 发送什么 | 什么时候 |
| :--- | :--- | :--- |
| 招聘网站（LinkedIn、Indeed 等） | 你的搜索关键词和地点 | `/scout`、晨报的岗位雷达 |
| OpenAI | 岗位 JD 和你的求职偏好（评分）；拿不准的邮件的主题和摘要（分类）；开放题草稿用的母版要点 | 设置了 `OPENAI_API_KEY` 时 |
| Anthropic（Claude） | 你在 Claude Code 里处理的内容：JD、母版事实、评分包、情报汇总等 | 使用 slash 命令时 |
| Tavily / Exa | 公司名、岗位名、面试阶段 | `/prep` |
| Gmail（只读） | 读取，不写入 | `/sync-gmail`、晨报 |
| 通知渠道 | 公司、岗位、日期、数量、花费 | 晨报 |

### 9.3 把 `vault/` 单独做私有备份

`vault/` 是你最重要的数据，但它被 Git 忽略，不会跟着代码一起备份。任选一种方式：

**方式 A：Time Machine（最简单）**。打开 Time Machine，备份盘选择「加密备份」。它会连同 `vault/`、`.env`、`token.json`
一起备份；恢复时把整个 Landed Agent 文件夹放回原处即可。

**方式 B：一个单独的私有 Git 仓库**。只在 `vault/` 里面建仓库，推送到一个**私有**仓库（或者外接硬盘上的裸仓库）：

```bash
cd vault
git init
git add .
git commit -m "vault backup"
```

- 远程仓库必须是私有的；放在第三方服务器上就意味着交给了那个服务商，最稳妥的是外接硬盘上的裸仓库。
- 只备份 `vault/`，**不要**把 `.env`、`credentials.json`、`token.json` 放进这个仓库。
- 不要在 Landed Agent 代码仓库的根目录做这件事，也不要用 `git add -f` 强行加入 `vault/`。

**方式 C：定期复制到外接硬盘**。每次复制到一个新的、带日期的空文件夹（例如 `landed-vault-2026-12-19`），不要覆盖上一次的备份。

### 9.4 使用时的几条安全习惯

- 招聘页面、邮件和网页都是「不可信数据」：里面要求 AI 改变行为的文字会被忽略，Claude 会在回复里提到这种尝试。
- `/apply` 时不要切换到自动批准的权限模式（§6.5）；看清楚完整的核对清单再批准提交的权限弹窗。
- `review.png`、回执截图里有你的个人信息，不要上传到 Issue 或聊天里。
- 怀疑 Key 泄露：在对应服务的控制台里作废旧 Key、换新 Key；Gmail 按 §5.4「撤销授权」处理。

---

## 10. 成本控制

### 10.1 钱花在哪里

| 额度 | 用在 | 怎么省 |
| :--- | :--- | :--- |
| Claude 订阅（Claude Code 的用量） | `/tailor` 起草和复审、`/prep` 阅读网页和写汇总、`/morning-brief`、没有 OpenAI Key 时的岗位评分、每天的定时晨报 | 见 §10.3 |
| OpenAI（按 Token 付费） | 岗位批量评分、拿不准的邮件分类、`/apply` 开放题草稿、可选的 STAR 向量匹配 | `LLM_DAILY_BUDGET_USD` + OpenAI 控制台上限（§5.3） |
| Tavily / Exa | `/prep` 的搜索 | 免费额度通常够用 |

参考价格（代码里的价格表，2026-12-19 按 OpenAI 价格页核对过；以官网为准）：

| 模型 | 输入 | 输出 |
| :--- | --: | --: |
| `gpt-6-luna`（默认低价模型） | $0.10 / 100 万 Token | $0.50 / 100 万 Token |
| `text-embedding-3-small`（可选向量） | $0.02 / 100 万 Token | — |

实测：一次真实运行给 5 个岗位评分，1 次调用、8,697 / 1,919 Token，花费 $0.0018。照这个比例，每天评 100 个岗位大约 $0.04。

### 10.2 查看花费：`llm_usage`

每次 OpenAI 调用都记在本机数据库的 `llm_usage` 表里（失败的调用按预估记账）。查看今天：

```bash
uv run landed llm usage
```

```text
LLM 用量 · 2026-12-19
用途             调用   失败   输入 Token   输出 Token     花费
───────────────────────────────────────────────────────────────
scout_scoring       1      0        8,697        1,919   <$0.01
email_classify      1      0        2,100          300   <$0.01
按模型
模型         调用   失败   输入 Token   输出 Token     花费
───────────────────────────────────────────────────────────
gpt-6-luna      2      0       10,797        2,219   <$0.01
合计 <$0.01 / 每日上限 $2.00 · 2 次调用
```

查看某一天加 `--day 2026-12-18`；还没有调用时显示「2026-12-19 没有 LLM 调用记录。需要 OpenAI 的步骤运行后，会在这里看到花费。」。今天离上限还有多少：

```bash
uv run landed llm budget
```

```text
今天（2026-12-19）已花费 <$0.01 / $2.00 · 剩余 $2.00 · 已用 0.1%
```

晨报的「昨日 LLM 花费」也会写前一天的合计和本月累计。

### 10.3 省额度的技巧

- **配一个 OpenAI Key 用于评分**：`gpt-6-luna` 评 100 个岗位只要几美分，比让 Claude 读完整个评分包省得多。
- **把求职偏好收紧**：`hours_old: 72`、合理的 `results_per_search`、黑名单和 `exclude_levels`，先过滤掉的岗位不花任何额度。
- **先预览漏斗**：`/scout --dry-run --limit 20` 只抓取和过滤，不评分、不调用模型。
- **只为 A / B 岗位跑 `/tailor`**；想微调时直接改 `vault/.landed/tailored/<job_id>.json`，再运行
  `uv run landed resume build vault/.landed/tailored/<job_id>.json --job <job_id>`，不用再让 Claude 起草一遍。
- **邮件只用本地规则**：`gmail sync --no-llm`；开放题草稿只摘原句：`apply start --no-llm`；STAR 只用关键词：不设
  `OPENAI_EMBEDDING_MODEL`，或加 `--no-embed`。
- **晨报按需跳过**：`/morning-brief --skip-scout`（今天不想看新岗位）、`--skip-gmail`。
- **定时任务一天只跑一次**；休假时 `uv run landed schedule uninstall`。
- **把每日预算设低一点**（例如 `LLM_DAILY_BUDGET_USD=1`），配合 OpenAI 控制台的月上限。

---

## 11. 常见问题与排错

完整的问题清单见 [TROUBLESHOOTING.md](TROUBLESHOOTING.md)。最常见的几个：

| # | 现象 | 原因 | 处理 |
| :-: | :--- | :--- | :--- |
| 1 | `landed doctor`：! 求职偏好 未找到 Job_Preferences.md | 求职偏好需要你自己从示例复制 | `cp -n vault/01_Profile_Base/Job_Preferences.example.md vault/01_Profile_Base/Job_Preferences.md`，再编辑（§4.3） |
| 2 | `/scout` 拒绝运行：`example_preferences` | 关键词和城市还和示例一样 | 把关键词和城市换成你自己的（§4.3） |
| 3 | 总控台里是代码块，没有表格 | Dataview 没启用，或没开 JavaScript Queries | 按 §3.2 检查；受限模式要先关闭 |
| 4 | 找不到 `credentials.json`，但文件明明在 | 文件其实叫 `credentials.json.json` | 在终端运行 `ls`，改名为 `credentials.json`（§5.4） |
| 5 | Gmail 授权已过期或已被撤销（`missing_credential`） | 测试状态的授权 7 天失效 | 在你自己的终端运行 `uv run landed setup gmail` |
| 6 | 简历事实核查未通过（退出码 4） | 草稿里有母版没有的数字、名称、技术或级别词，或者数字的限定词和事实对不上 | 让 `/tailor` 按列出的每一处改写或删掉（§6.3）；真的缺的经历写进求职信或面试准备，不要为了过审计往母版里加 |
| 7 | 今日 LLM 预算已用完（退出码 3，`budget_exceeded`） | 达到 `LLM_DAILY_BUDGET_USD` | 等到本地时间 00:00；或调高预算；或改用 `--backend claude` |
| 8 | `/apply` 说求职 Chrome 没有运行，或端口上的浏览器不是求职 Chrome | 没启动，或别的程序占了 9222 | `uv run landed chrome launch`；被占用时 `lsof -nP -iTCP:9222` 找到并关掉那个程序，或在 `.env` 换 `CHROME_CDP_PORT`（§6.4） |
| 9 | `/apply` 说「可以试填，但还不能提交：申请资料还是示例」，或终端里显示「1 提交（暂不可用：申请资料还是示例）」 | `Applicant_Profile.json` 还是示例 | 换成你的真实信息（§4.2） |
| 10 | 提交未确认（`submit_unconfirmed`） | 点了提交但没看到确认页 | 去邮箱或招聘网站确认，再用 `apply resolve … --submitted` 或 `--not-submitted` 告诉 Landed；不要再提交一次（§6.5） |
| 11 | 晨报的日期或「今天」比你的日历早一天或晚一天 | 明确设置的 `LANDED_TIMEZONE` 和 Mac 的系统时区不同（常见于旧版本 `.env` 里留下的那一行） | 看 `landed doctor` 的「时区」一行，按它的修复改 `.env`（§2.4、§5.2） |
| 12 | 晨报里的 Offer 一项没有直接改成 Offer 的命令，而是先让你补记 Onsite | 岗位还在 Applied、OA 或 Screen，而 Offer 只能从 Onsite（或 Ghosted）改过来 | 把 `<面试那天>` 换成终面那天，按顺序运行这一项的两条命令，前面都加 `uv run`（§5.4） |

### 11.1 你可能遇到的错误码

终端里出错时显示一个标题和「发生了什么 / 为什么 / 下一步」三行；错误码在 `--json` 输出的 `error.code` 里，
Claude Code 告诉你出错时也会提到它。下面这几个是 v1.0 新增或最容易遇到的：

| 错误码 | 你会看到 | 为什么 | 怎么修 |
| :--- | :--- | :--- | :--- |
| `example_preferences` | 求职偏好还是示例内容 | `Job_Preferences.md` 的关键词和城市还和示例（虚构候选人）一样，`/scout` 什么都没抓 | 把关键词和城市换成你自己的，再运行 `uv run landed doctor` 确认（§4.3） |
| `jd_file_not_allowed` | 命令参数有误：不能读取 JD 文件 …，什么都没有创建 | `--jd-file` 只读 `vault/.landed/jd/` 里的普通文件；别处的文件、链接和像密钥的文件一律不读 | 按「下一步」里的两条命令把 JD 复制进 `vault/.landed/jd/`，再用复制后的路径；也可以不传 `--jd-file`（§7.4） |
| `future_date` | 命令参数有误：`--date …` 还没到，状态没有修改 | 时间线记的是变化发生的那一天，不能晚于今天（按 `LANDED_TIMEZONE` 算） | 写实际发生的那一天，或去掉 `--date`；将来的面试或截止日写进笔记的 `next_deadline`（§6.7）。明明是今天却被拒，先看 `landed doctor` 的「时区」一行 |
| `path_not_allowed` | 输出路径不可用：输出文件只能放在 … 里，或不能把生成的文件写进 … | `resume` 的 `--out` 只能写进给生成文件留的文件夹（§7.5）；任何 `--out` 都不能写进 `/apply` 的投递进度、`/prep` 的搜索结果或投递回执所在的文件夹；`/prep` 的 `--summary` / `--from` / `--out` 也只能用 vault 里规定的文件夹 | 去掉 `--out` 用默认位置，或按「下一步」换一个位置（§7.5、§7.8） |
| `apply_busy` | 这个岗位正在处理 | 另一个 `apply start` / `submit` / `abort` / `resolve` 正在处理同一个岗位；这次什么都没有做 | 等那条命令结束后再运行；用 `uv run landed apply preflight <job_id>` 查看当前状态（§6.5） |
| `apply_dir_unsafe` | 无法使用这个岗位的投递工作目录，什么都没有做 | `vault/.landed/`、`vault/.landed/apply/` 或 `vault/.landed/apply/<job_id>/` 是符号链接，或不是普通文件夹 | 按「下一步」删除点名的那一项（或换成普通文件夹）后重试 |
| `chrome_not_confirmed` | 现在还不能提交：没有确认是求职 Chrome，没有提交 | 提交前最后一次检查时，求职 Chrome 已经关了，或端口上的程序不是（或无法确认是）求职 Chrome | 用 `uv run landed chrome launch` 打开求职 Chrome（端口被别的程序占用时先关掉它，或在 `.env` 换 `CHROME_CDP_PORT`），然后重新运行 `landed apply start <job_id>`：刚才的确认码已经用过，要重新核对一遍（§6.4、§6.5） |

### 11.2 两个小提示

- 出现「命令参数有误」时，看「下一步」里的 `--help`。`--json`、`-v` 要写在 `landed` 后面：`uv run landed --json vault list`。
- 遇到看不懂的错误，加 `-v` 重跑一次（`uv run landed -v …`）可以看到调试日志；把日志贴到 Issue 之前，先删掉里面的个人信息。

---

## 12. 给开发者反馈

用着觉得别扭、看不懂、太慢或者不好看，都欢迎告诉我。两种方式：

**方式 A：在 GitHub 上提一个 UX 反馈 Issue**

1. 打开这个项目的 GitHub 仓库页面，点顶部的「Issues」→「New issue」。
2. 选择模板 **🎨 UX feedback**。
3. 选「Surface / 界面」（Obsidian 总控台、笔记、看板、简历 PDF、Excel、终端输出、通知、文档），然后按
   **场景 / 期望 / 实际 / 截图** 四栏填写。
4. 截图前先把个人信息（姓名、邮箱、电话、公司内部信息）打码。

**方式 B：记在 [FEEDBACK.md](FEEDBACK.md) 里**

不方便提 Issue 时，按 `docs/FEEDBACK.md` 里的模板记一条，攒几条再一起发给我。

写得越具体越好：你当时想做什么、运行了哪条命令、期望看到什么、实际看到什么。终端输出可以直接复制（先删掉个人信息）。
