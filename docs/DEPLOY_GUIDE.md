# Landed Agent 部署手册

> 这份手册写给第一次安装 Landed Agent 的人：一步一步从空电脑装到能跑通第一条命令。
> 用 Mac 的看[第 1 章 macOS](#第-1-章-macos)，用 Windows 的看[第 2 章 Windows](#第-2-章-windows)。
> 装好以后怎么用，见 [使用指导（USER_GUIDE）](USER_GUIDE.md)；遇到错误码，见 [排错手册](TROUBLESHOOTING.md)。

## 开始之前

**v1.0 能做什么**：四个核心流程，加上面试准备、晨报和自检。

| 流程 | Claude Code 里输入 | 对应的 `landed` 命令 |
| :--- | :--- | :--- |
| 搜索岗位 | `/scout` | `landed scout` |
| 整理信息 | （在 Obsidian 里看总控台和看板） | `landed vault new-job / list / show / board`，`landed export excel` |
| 生成申请材料 | `/tailor <job_id>` | `landed resume` |
| 追踪申请状态 | `/sync-gmail` | `landed vault set-status`，`landed gmail` |
| 面试准备 | `/prep <job_id>` | `landed prep`，`landed intel` |
| 每日晨报 | `/morning-brief` | `landed brief run` |
| 自检 | `/setup-check` | `landed doctor` |

辅助投递 `/apply` 和每日定时晨报计划在 v1.x 推出（默认关闭，只支持 macOS），本手册不涉及。

**阅读约定**

- 每个代码块是一条命令，复制后在终端里运行，等它结束再运行下一条。`bash` 代码块用于 macOS 的「终端」，
  `powershell` 代码块用于 Windows 的 PowerShell。
- 尖括号是占位符，要换成你自己的内容，例如 `<你的文件夹>`、`<job_id>`。尖括号本身不要保留。
- 除非特别说明，命令都在 **Landed Agent 文件夹**（有 `README.md` 的那一层）里运行。
- 所有密钥（API Key、Webhook 地址）只写进这个文件夹里的 `.env` 文件。`.env` 永远不会进入 Git；
  不要把密钥贴进聊天、截图或任何文档。
- 本手册只用包管理器（Homebrew、winget、uv）或从官网手动下载的安装包安装软件，不使用「下载一段脚本再直接执行」的安装方式。

## 目录

- [第 1 章 macOS](#第-1-章-macos)
  1. [系统要求](#11-系统要求)
  2. [安装 Python 和 uv（以及 Git、Claude Code、Obsidian）](#12-安装-python-和-uv以及-gitclaude-codeobsidian)
  3. [获取代码](#13-获取代码)
  4. [安装依赖](#14-安装依赖)
  5. [配置 .env](#15-配置-env)
  6. [首次运行和自检](#16-首次运行和自检)
  7. [升级和卸载](#17-升级和卸载)
  8. [常见错误和解决办法](#18-常见错误和解决办法)
- [第 2 章 Windows](#第-2-章-windows)
  1. [系统要求](#21-系统要求)
  2. [安装 Python 和 uv（以及 Git、Claude Code、Obsidian）](#22-安装-python-和-uv以及-gitclaude-codeobsidian)
  3. [获取代码](#23-获取代码)
  4. [安装依赖](#24-安装依赖)
  5. [配置 .env](#25-配置-env)
  6. [首次运行和自检](#26-首次运行和自检)
  7. [升级和卸载](#27-升级和卸载)
  8. [常见错误和解决办法](#28-常见错误和解决办法)
  9. [Windows 上的已知限制](#29-windows-上的已知限制)
- [附录 A .env 变量一览](#附录-a-env-变量一览)
- [附录 B 配置凭证](#附录-b-配置凭证)

---

## 第 1 章 macOS

### 1.1 系统要求

| 项目 | 要求 |
| :--- | :--- |
| 系统 | macOS 15（Sequoia）或更新。Claude Code 本身支持 macOS 13 起，但 Homebrew 官方只完整支持 macOS 15 及以上；Apple Silicon（M 系列芯片）最省事，Intel Mac 上 Homebrew 属于第三级支持，有些软件要现场编译 |
| 内存 | 4 GB 以上（Claude Code 的最低要求） |
| 磁盘 | 至少 3 GB 可用空间：Python 依赖约 1 GB，Playwright 的 Chromium 约 1 GB，另留下载缓存 |
| Python | 3.11、3.12 或 3.13（`pyproject.toml` 写的是 `>=3.11,<3.14`，仓库默认用 3.12）。**不用自己装**：uv 会自动下载 |
| Git | 需要（用 `git clone` 获取代码、以后升级）。只下载 ZIP 时可以不装 |
| Claude Code | 用斜杠命令（`/scout`、`/tailor` 等）时需要，要用 Pro、Max、Team、Enterprise 或 Console 账号登录（免费版不包含 Claude Code）。不装它，`landed` 命令照样能用 |
| Obsidian | 推荐（可选）：总控台、看板和岗位笔记都在 Obsidian 里看。需要 macOS 12 或更新 |
| 网络 | 安装依赖、抓取岗位、同步 Gmail 时需要联网 |

v1.0 不需要 Google Chrome。

### 1.2 安装 Python 和 uv（以及 Git、Claude Code、Obsidian）

打开「终端」（启动台 → 其他 → 终端，或用聚焦搜索「终端」）。

**第 1 步：Xcode 命令行工具（提供 git 和 python3）**

```bash
xcode-select --install
```

会弹出一个系统窗口，点「安装」。已经装过时会提示已安装，直接下一步。
Landed Agent 的安全检查（Claude Code 的 guard hook）用系统的 `python3` 运行，所以这一步不能省。装好后确认：

```bash
git --version
```

```bash
python3 --version
```

**第 2 步：Homebrew（软件包管理器）**

先看是否已经装过：

```bash
brew --version
```

能显示版本号就跳到第 3 步。没有的话，到 Homebrew 的 GitHub 发布页
（<https://github.com/Homebrew/brew/releases/latest>）下载 `.pkg` 安装包，双击安装。`.pkg` 安装包只支持
Apple Silicon；Intel Mac 请按 Homebrew 官网（<https://brew.sh>）的说明自行安装。
装好后**打开一个新的终端窗口**再运行 `brew --version`。如果仍提示 `command not found: brew`，按安装程序最后给出的
「Next steps」把 Homebrew 加进 PATH。

**第 3 步：uv（Python 包和版本管理器）**

```bash
brew install uv
```

```bash
uv --version
```

**第 4 步：Python**

不用单独安装。第 1.4 节运行 `uv sync` 时，uv 会按仓库里的 `.python-version`（3.12）自动下载一份只给这个项目用的
Python。想提前装好，也可以运行：

```bash
uv python install 3.12
```

**第 5 步：Claude Code**

```bash
brew install --cask claude-code
```

```bash
claude --version
```

第一次运行 `claude` 时按浏览器提示登录。用 Homebrew 安装的 Claude Code 不会自动更新，以后用
`brew upgrade claude-code` 升级。

**第 6 步：Obsidian（推荐）**

```bash
brew install --cask obsidian
```

也可以从 Obsidian 官网（<https://obsidian.md>）下载安装。

**第 7 步（可选）：pango，让简历用 WeasyPrint 渲染**

```bash
brew install pango
```

不装也行：简历 PDF 会自动改用 Chromium 渲染（见 1.4）。

### 1.3 获取代码

建议放在**本机的普通文件夹**里，例如 `~/Code`。不要放进 iCloud 云盘同步的「桌面」「文稿」文件夹：
`vault/` 是你的私人求职数据，`.venv/` 有上千个小文件，同步既慢又会把数据传到云端。

```bash
mkdir -p ~/Code
```

```bash
cd ~/Code
```

**选哪个版本**

| 你想要 | 用什么 |
| :--- | :--- |
| 稳定版 | 默认的 `main` 分支（维护者测试通过后才合并进来，正式标签如 `v1.0.0` 打在这里） |
| 测试候选版本 | 标签 `v1.0.0-rc.2`（候选版本的标签打在 `release/v1.0.0` 分支上）；发布页上有更新的 `rc` 时用最新的那个 |
| 日常开发版 | `develop` 分支，不保证稳定，普通用户不要用 |

**方法 A：用 Git 下载（推荐，以后升级方便）**

稳定版：

```bash
git clone https://github.com/AIR-668/AiRtoy01_LandedAgent.git
```

测试候选版本 `v1.0.0-rc.2`：

```bash
git clone --branch v1.0.0-rc.2 https://github.com/AIR-668/AiRtoy01_LandedAgent.git
```

用标签下载时 Git 会提示 `detached HEAD`，这是正常的。然后进入文件夹：

```bash
cd AiRtoy01_LandedAgent
```

**方法 B：下载 ZIP**

1. 打开 <https://github.com/AIR-668/AiRtoy01_LandedAgent>。
2. 测试候选版本时，在页面左上角的分支菜单里切到「Tags」，选 `v1.0.0-rc.2`；要稳定版就保持 `main`。
3. 点绿色的「Code」→「Download ZIP」，在访达里双击解压。
4. 解压出的文件夹名类似 `AiRtoy01_LandedAgent-1.0.0-rc.2`，把它移到 `~/Code`，然后进入：

```bash
cd ~/Code/<解压出的文件夹名>
```

ZIP 版本不是 Git 仓库：以后升级要重新下载 ZIP（见 1.7），`setup.sh` 也会跳过安装 pre-commit 钩子（只有给项目提交代码的人才需要它）。

### 1.4 安装依赖

**最简单的做法**：直接运行 1.6 里的 `bash scripts/setup.sh`，它会完成本节的全部内容。想自己一步一步来，按下面做。

**第 1 步：安装 Python 依赖**

```bash
uv sync --all-extras
```

一定要加 `--all-extras`。单独运行 `uv sync` 只装核心依赖，岗位抓取（scout）、简历 PDF（resume）、面经（intel）、
Gmail（gmail）、OpenAI（llm）这些可选组件都不会装，用到时会报 `missing_dependency`。也不要只写一组，例如
`uv sync --extra gmail`：`uv sync` 会让环境和命令完全一致，只写一组就会把其他组卸掉。

**第 2 步：简历 PDF 的渲染器**

`landed resume build` 生成 PDF 时有两种渲染器，`.env` 里的 `RESUME_RENDERER=auto`（默认）会自动挑：

| 渲染器 | 需要什么 | 什么时候用 |
| :--- | :--- | :--- |
| WeasyPrint | Python 包已经随 `--all-extras` 装好；还需要系统库 pango（`brew install pango`） | 有 pango 时优先用它 |
| Playwright Chromium | 运行一次下面的命令，下载 Chromium | 没有 pango 时的备用渲染器 |

建议两个都准备，至少装 Chromium：

```bash
uv run playwright install chromium
```

想用 WeasyPrint 就装 pango：

```bash
brew install pango
```

装了 pango 仍然提示 WeasyPrint 无法使用（Apple Silicon 的 Mac 上 Python 有时找不到 Homebrew 的库），
最简单的办法是改用 Chromium：在 `.env` 里写 `RESUME_RENDERER=chromium`。

**第 3 步（只在 `/prep` 提示时）：crawl4ai 的浏览器**

`/prep` 抓取面经网页用 crawl4ai。如果它报错说缺少依赖或浏览器，运行下面这条（它一启动就开始下载，没有确认步骤）：

```bash
uv run crawl4ai-setup
```

### 1.5 配置 .env

`.env` 放在 Landed Agent 文件夹里，保存你的设置和密钥。`bash scripts/setup.sh` 会从 `.env.example` 复制一份，
并把权限设成 600（只有你能读）。还没有 `.env` 时，运行 1.6 的 `setup.sh` 即可。

用文本编辑器打开：

```bash
open -e .env
```

- **每一项都是可选的。** 什么都不填，示例数据也能跑通 `/tailor`；缺少某个 Key 时，对应功能会降级（例如改用 Claude 评分）。
- 密钥只写在 `.env` 里。`.env` 已被 `.gitignore` 忽略，永远不会进入 Git；Claude Code 的 guard hook 也禁止 Claude 读取它。
- 时区默认跟随 Mac 的系统时区，一般不用设置 `LANDED_TIMEZONE`。
- `LANDED_ENABLE_V1X` 保持 `0`（v1.x 功能未正式发布）。

每个变量的用途和示例值见 [附录 A](#附录-a-env-变量一览)；OpenAI、Gmail、面经搜索和通知的申请步骤见 [附录 B](#附录-b-配置凭证)。

改完保存，检查结果（密钥只显示是否设置，不显示值）：

```bash
uv run landed config show
```

### 1.6 首次运行和自检

**第 1 步：运行安装脚本**

```bash
bash scripts/setup.sh
```

它可以重复运行，不需要 `sudo`，不删除、不覆盖任何已有文件。依次做这些事，每一步打印 ✓ 或 !：

1. 找 uv；没有时用 Homebrew 安装（`brew install uv`），没有 Homebrew 就停下来告诉你先装它。
2. `uv sync --all-extras`：安装全部 Python 依赖。
3. `uv run playwright install chromium`：下载 Chromium（失败只给警告）。
4. 把 `vault_template/` 复制成 `vault/`（只补缺少的文件，已有的不动），再把 `vault/01_Profile_Base/` 里的
   `Master_Resume.example.md`、`Applicant_Profile.example.json` 各复制一份去掉 `.example` 的版本。
   **求职偏好 `Job_Preferences.md` 不会替你生成**。示例笔记（虚构的岗位、公司、面试准备、晨报和 STAR 故事）只在第一次
   创建 `vault/` 时复制；之后再运行，`02_Jobs`、`03_Companies`、`04_Interviews`、`05_Daily_Briefings` 和 `STAR_Stories`
   这几个放你自己笔记的文件夹里不再补文件，你删掉的示例不会回来。
5. 没有 `.env` 时从 `.env.example` 复制，权限设成 600。
6. 在 Git 仓库里安装 pre-commit 钩子（ZIP 版本跳过）。
7. 检查 pango，没有时提示 `brew install pango`。

最后列出「下一步」。如果其中有一行「把 uv 加进 PATH」，说明新装的 uv 当前终端还找不到：按你用的 shell 复制那一行运行，
或者打开一个新的终端窗口。

**第 2 步：写你自己的求职偏好**

先复制示例（`-n` 不会覆盖已有文件），之后在 Obsidian 里把关键词、城市和签证情况改成你自己的。
还是示例的关键词和城市时，`/scout` 和晨报不会抓取岗位（`example_preferences`）。

```bash
cp -n vault/01_Profile_Base/Job_Preferences.example.md vault/01_Profile_Base/Job_Preferences.md
```

**第 3 步：自检**

```bash
uv run landed doctor
```

在 Claude Code 里输入 `/setup-check` 效果相同。它不联网，也不读取密钥的值。清单按「核心 / 数据 / 凭证 / 浏览器 / 自动化」
分组，每一项前面有一个标记：

| 标记 | 意思 | 要不要处理 |
| :-: | :--- | :--- |
| ✓ | 正常 | 不用 |
| i | 可选功能还没启用 | 需要这个功能时再设置 |
| ! | 能用，但有限制 | 建议按它下面的「修复」一行处理 |
| ✗ | 坏了，对应的功能用不了 | 必须处理 |

- ! 和 ✗ 下面都有一条「修复」命令，可以直接复制运行；最后一行「下一步」是最该先做的那一条。
- 有任何 ✗ 时退出码是 1（错误码 `doctor_failed`），没有 ✗ 时是 0。修完再运行一次 `uv run landed doctor`。
- 刚装完时结论通常是「! 可以使用，有几项警告」：简历母版和求职偏好还是示例内容，也还没有面经搜索的 Key。
  OpenAI、Gmail、定时晨报（v1.x，默认关闭）等显示 i。这些都正常，示例数据足够跑通 `/tailor`。

**第 4 步：在 Obsidian 里打开 vault**

1. 打开 Obsidian →「打开本地仓库」→ 选 Landed Agent 文件夹里的 `vault` 文件夹。
2. 「设置 → 第三方插件」：关闭「受限模式」→「浏览」→ 安装并启用 **Dataview**、**Kanban**、**Tasks**。
3. 「设置 → Dataview」：打开 **Enable JavaScript Queries**（总控台的表格需要它）。
4. 打开 `00_Dashboard/🎯 求职总控台.md`，应该能看到 KPI 卡片和表格，而不是代码块。第一次使用先读 `00_Dashboard/👋 从这里开始.md`。

**第 5 步：第一条命令**

不联网、只读 vault 里已有的数据，看看示例岗位：

```bash
uv run landed vault list
```

用示例数据写一份今天的晨报（不联网、不推送）：

```bash
uv run landed brief run --skip-gmail --skip-scout --no-notify
```

再试一次完整的简历流程：在 Landed Agent 文件夹里启动 Claude Code，

```bash
claude
```

然后在 Claude Code 里依次输入（第一次会问你是否信任这个文件夹，选信任）：

```text
/setup-check
/tailor litware-cloud-software-engineer-ii-storage-services-20261219
```

完成后 PDF 在 `vault/99_Attachments/Resumes/`，Excel 报表 `vault/99_Attachments/Exports/tracker.xlsx` 已更新。
接下来怎么换成你自己的资料，见 [使用指导](USER_GUIDE.md)。

### 1.7 升级和卸载

**升级前先备份 `vault/`**（它是你的数据，见下面「备份」）。

**用 Git 下载的：**

稳定版（`main`）：

```bash
git pull
```

测试新的候选版本：先取回新标签，再切换过去（把 `<新标签>` 换成发布页上的标签，例如 `v1.0.0-rc.3`）：

```bash
git fetch --tags
```

```bash
git checkout <新标签>
```

`vault/`、`.env`、`credentials.json`、`token.json` 都被 Git 忽略，升级不会动它们。然后更新依赖并补齐新增的模板文件
（放你自己笔记的文件夹除外）：

```bash
uv sync --all-extras
```

```bash
uv run playwright install chromium
```

```bash
bash scripts/setup.sh
```

```bash
uv run landed doctor
```

`setup.sh` 只补 `vault/` 里缺少的文件，不会覆盖你改过的笔记，也不会把你删掉的示例岗位、公司、面试准备、晨报和
STAR 故事复制回来（删掉的文件夹会重新建好，是空的）。
Playwright 升级后需要配套的 Chromium，所以第二条命令也要运行。

**用 ZIP 下载的：**

1. 下载新版本的 ZIP，解压成一个**新文件夹**（不要覆盖旧文件夹）。
2. 把旧文件夹里的 `vault/`、`.env`，以及（如果有）`credentials.json`、`token.json` 复制到新文件夹的同一位置。
   `.env` 等以点开头的文件在访达里默认隐藏，按 `Command + Shift + .` 可以显示。
3. 在新文件夹里运行上面的 `bash scripts/setup.sh` 和 `uv run landed doctor`。
4. 确认一切正常后，再删除旧文件夹。

**备份**

`vault/` 是你全部的求职数据（岗位笔记、简历、面经、`.landed/` 里的数据库）。先退出正在运行的 `landed` 命令和
Claude Code，再整个复制到你信任的位置（例如移动硬盘）。把 `<备份位置>` 换成目标文件夹，`<日期>` 换成今天，例如 `2026-12-20`：

```bash
cp -R vault "<备份位置>/landed-vault-backup-<日期>"
```

注意：备份到 iCloud 云盘同步的文件夹，就等于上传到了云端。

**卸载**

1. 先备份 `vault/`（见上面）。需要保留密钥时，把 `.env` 也另存到安全的地方。
2. 用过 Gmail 同步的，到 <https://myaccount.google.com/permissions> 移除你创建的应用的访问权限。
3. （可选）删除 Playwright 下载的浏览器，要在删除文件夹之前运行：

   ```bash
   uv run playwright uninstall
   ```

4. 在访达里把整个 Landed Agent 文件夹拖进废纸篓。项目自己的虚拟环境 `.venv/` 在这个文件夹里，会一起删除。
   只想重装依赖、不卸载时，只删除 `.venv/` 再重新安装：

   ```bash
   rm -rf .venv
   ```

   ```bash
   uv sync --all-extras
   ```

5. （可选）卸载用 Homebrew 装的工具。其他项目还在用的就留着：

   ```bash
   uv cache clean
   ```

   ```bash
   brew uninstall uv
   ```

   ```bash
   brew uninstall pango
   ```

   ```bash
   brew uninstall --cask claude-code
   ```

   ```bash
   brew uninstall --cask obsidian
   ```

### 1.8 常见错误和解决办法

先运行 `uv run landed doctor`，它会给每个问题一条修复命令。下面是最常见的情况；更多错误码见 [排错手册](TROUBLESHOOTING.md)。

**1. 终端提示 `command not found: uv`，或 doctor 显示「✗ 找不到 uv」**

uv 还没装，或者装好了但当前终端还不知道它的位置。先打开一个新的终端窗口再试；还不行就用 Homebrew 安装：

```bash
brew install uv
```

doctor 显示「uv 装在 …，但当前终端的 PATH 里没有它」时，照它的「修复」一行运行（那一行把这个目录加进 PATH）。

**2. 「依赖安装失败（uv sync）」，或 doctor 显示「Python 3.x，需要 3.11 或更新版本」**

网络不通，或者没有合适的 Python。检查网络后，让 uv 装一份 Python，再重新安装依赖：

```bash
uv python install 3.12
```

```bash
uv sync --all-extras
```

**3. 提示没有安装某个可选依赖（`missing_dependency`）**

可选组件没装，通常是运行了不带 `--all-extras` 的 `uv sync`：

```bash
uv sync --all-extras
```

**4. 「WeasyPrint 无法使用」或 doctor 显示「i 未找到 pango」**

WeasyPrint 需要系统库 pango。没有 pango 时，`RESUME_RENDERER=auto` 会自动改用 Chromium，**这不算故障**。
想用 WeasyPrint 就装 pango；装了仍然报错时，在 `.env` 里写 `RESUME_RENDERER=chromium`。

```bash
brew install pango
```

**5. 生成简历时报 `render_failed`「Chromium 渲染器无法使用」或「没有可用的 PDF 渲染器」**

Playwright 的 Chromium 还没下载：

```bash
uv run playwright install chromium
```

**6. doctor 显示「✗ /usr/bin/python3 只是占位程序：还没装 Xcode 命令行工具」或「✗ 找不到 python3」**

Claude Code 的安全检查（guard hook）用 `python3` 运行，没有它，Claude Code 的每一步都会被拦下。安装 Xcode 命令行工具：

```bash
xcode-select --install
```

**7. 「`Job_Preferences.md` 仍用示例的关键词和城市，没有抓取新岗位」（`example_preferences`）**

求职偏好还是示例内容（一个虚构的候选人）。在 Obsidian 里打开 `01_Profile_Base/Job_Preferences.md`，把关键词和城市换成你自己的，
再运行 `uv run landed doctor` 确认。文件还不存在时，先按 1.6 第 2 步复制示例。

**8. 「不能读取 JD 文件 …，什么都没有创建」（`jd_file_not_allowed`，退出码 2）**

`vault new-job --jd-file` 只读取放在 `vault/.landed/jd/` 里的文件。先建好这个文件夹，再把 JD 文件复制进去：

```bash
mkdir -p vault/.landed/jd
```

```bash
cp -n "<JD 文件的完整路径>" vault/.landed/jd/
```

然后用复制后的路径重新运行，例如 `--jd-file vault/.landed/jd/<文件名>.md`。也可以不传 `--jd-file`，之后把 JD 粘贴进笔记。

**9. Gmail 没有授权：doctor 显示「✗ 尚未授权」「✗ 授权已过期」，或同步报 `missing_credential`**

在你自己的终端里（不要让 Claude 代你运行）授权一次，浏览器会自动打开授权页面：

```bash
uv run landed setup gmail
```

测试状态的 Google 应用，授权 7 天后失效，失效后再运行一次即可。还没有 `credentials.json` 的，先按 [附录 B](#附录-b-配置凭证) 创建。

**10. 「辅助投递是 v1.x 功能，v1.0 默认关闭」（`feature_disabled`，退出码 2）**

`landed apply`、`landed chrome`、`landed schedule` 在 v1.0 里默认关闭。v1.0 里请在招聘网站上自己投递，投完把岗位状态改成 Applied：

```bash
uv run landed vault set-status <job_id> Applied
```

每天的晨报手动生成：

```bash
uv run landed brief run
```

**11. 「`.env` 中有 N 项设置无法解析」或「时区设置无效」（`config_error`）**

`.env` 里某个值写错了，例如 `LANDED_TIMEZONE` 不是 IANA 时区名（要写成 `America/New_York`、`Asia/Shanghai` 这样）。
错误信息会列出是哪几项（不会显示值）。对照 `.env.example` 改好后检查：

```bash
uv run landed config show
```

**12. 「`--json` 要写在子命令前面。」（`usage_error`，退出码 2）**

`--json`、`--verbose` 是全局选项，要写在 `landed` 后面、子命令前面：

```bash
uv run landed --json vault list
```

---

## 第 2 章 Windows

Windows 版的 v1.0 支持四个核心流程、面试准备、晨报和自检，但有几项限制，装之前先看一眼 [2.9 Windows 上的已知限制](#29-windows-上的已知限制)。

**这一章的约定**

- 用 **Windows Terminal**（Windows 11 自带，开始菜单里叫「终端」；Windows 10 可以从应用商店 Microsoft Store 安装）里的
  **PowerShell**。不需要、也不要「以管理员身份运行」。
- 下面的命令都是 PowerShell 写法，Windows 自带的 PowerShell 5.1 就能运行。一次复制一条，不要用 `&&` 把几条连起来（5.1 不支持）。
- 路径用反斜杠 `\`；**路径里有空格时，整段路径用双引号括起来**，例如：

  ```powershell
  cd "C:\Users\Your Name\Code\AiRtoy01_LandedAgent"
  ```

- `$HOME` 是你的用户文件夹（例如 `C:\Users\<你的用户名>`），PowerShell 会自动替换。

### 2.1 系统要求

| 项目 | 要求 |
| :--- | :--- |
| 系统 | Windows 10（1809 或更新）或 Windows 11，64 位（Claude Code 的最低要求） |
| 内存 | 4 GB 以上 |
| 磁盘 | 至少 3 GB 可用空间：Python 依赖约 1 GB，Playwright 的 Chromium 约 1 GB，另留下载缓存 |
| 文件夹 | 放在**本机 NTFS 磁盘**、你自己的用户文件夹里（例如 `C:\Users\<你的用户名>\Code`）。不要放进 OneDrive 同步的文件夹（「桌面」「文档」常被 OneDrive 同步），不要放在网络驱动器或 U 盘上 |
| Python | 3.11、3.12 或 3.13（仓库默认 3.12）。**项目用的 Python 由 uv 自动下载**；另外还要一个能用 `python3` 命令启动的 Python，给 Claude Code 的安全检查用（见 2.2） |
| Git | 推荐安装 Git for Windows：用 `git clone` 获取代码，而且 Claude Code 要靠它自带的 Git Bash 运行命令和本项目的安全检查 |
| Claude Code | 用斜杠命令时需要，要用 Pro、Max、Team、Enterprise 或 Console 账号登录（免费版不包含）。不装它，`landed` 命令照样能用 |
| Obsidian | 推荐（可选） |
| winget | Windows 10 / 11 自带的软件包管理器。在 PowerShell 里运行 `winget --version` 能显示版本号即可；没有时在 Microsoft Store 里更新「应用安装程序」（App Installer） |

v1.0 不需要 Google Chrome。

### 2.2 安装 Python 和 uv（以及 Git、Claude Code、Obsidian）

打开 Windows Terminal（PowerShell）。每装完一个工具，**关掉终端再重新打开**，新装的命令才找得到。

**第 1 步：uv**

```powershell
winget install --id=astral-sh.uv -e
```

重新打开终端后确认：

```powershell
uv --version
```

不想用 winget 时，可以从 uv 的 GitHub 发布页（<https://github.com/astral-sh/uv/releases>）手动下载 Windows 版的压缩包，
解压后把 `uv.exe` 所在的文件夹加进系统的 PATH 环境变量。

**第 2 步：Git for Windows（包含 Git Bash）**

```powershell
winget install --id Git.Git -e --source winget
```

也可以从 Git 官网（<https://git-scm.com/install/windows>）下载安装包手动安装，安装时保留「加入 PATH」的默认选项。确认：

```powershell
git --version
```

**第 3 步：给安全检查用的 Python（要能用 `python3` 启动）**

本项目 `.claude/settings.json` 里的两个安全检查（guard hook）用 `python3 …` 运行。Windows 上的 Python 通常只有
`python` 和 `py` 命令；Python 官方的 **Python install manager**（Python 安装管理器）额外带一个 `python3` 命令，所以用它：

```powershell
winget install 9NQ7512CXL7T -e --accept-package-agreements --disable-interactivity
```

`9NQ7512CXL7T` 是它在应用商店里的编号（Python 官方文档给出的写法）。应用商店用不了时，也可以从
<https://www.python.org/downloads/> 下载 Python install manager，双击安装。装好后重新打开终端，装一个 Python 版本：

```powershell
py install default
```

确认 `python3` 能用：

```powershell
python3 --version
```

如果 `python3` 打开了应用商店、什么都不显示或提示找不到：开始菜单搜索「管理应用执行别名」（Manage app execution aliases），
确认「Python (default)」等 Python 相关的别名是打开的；已经打开的，关掉再打开一次刷新。

项目本身用的 Python **不用另装**：2.4 运行 `uv sync` 时，uv 会按 `.python-version`（3.12）自动下载一份。想提前装好：

```powershell
uv python install 3.12
```

**第 4 步：Claude Code**

```powershell
winget install Anthropic.ClaudeCode
```

```powershell
claude --version
```

第一次运行 `claude` 时按浏览器提示登录。用 winget 安装的 Claude Code 不会自动更新，以后用
`winget upgrade Anthropic.ClaudeCode` 升级。

装了 Git for Windows 时，Claude Code 用 Git Bash 运行命令（它会自动在 `C:\Program Files\Git` 下找）。找不到时，按
Claude Code 官方文档在设置里写上 `CLAUDE_CODE_GIT_BASH_PATH`（指向 `C:\Program Files\Git\bin\bash.exe`）。

**第 5 步：确认 Git Bash 里也有 `python3`**

安全检查是在 Git Bash 里运行的，所以 PowerShell 里能用还不够。从开始菜单打开「Git Bash」，运行：

```bash
python3 --version
```

能显示版本号就行。如果提示 `command not found` 或没有任何输出，回到第 3 步检查「应用执行别名」，再重新打开 Git Bash 试。
这一点我们还没有在每种 Windows 环境里实际验证过；如果还是不行，请按 [FEEDBACK.md](FEEDBACK.md) 反馈。
在此之前，Claude Code 里的安全检查无法运行，不要在这个文件夹里使用斜杠命令（`landed` 命令本身不受影响）。

**第 6 步：Obsidian（推荐）**

从 Obsidian 官网（<https://obsidian.md>）下载 Windows 安装包安装；或者在 winget 里搜索 Obsidian，按搜索结果里的编号安装：

```powershell
winget search Obsidian
```

**不需要 pango**：Windows 上简历 PDF 用 Chromium 渲染（见 2.4）。

### 2.3 获取代码

先建一个放代码的文件夹（不在 OneDrive 里），再进入它：

```powershell
New-Item -ItemType Directory -Force -Path "$HOME\Code"
```

```powershell
cd "$HOME\Code"
```

**选哪个版本**：稳定版用默认的 `main` 分支；测试候选版本用标签 `v1.0.0-rc.2`（候选版本的标签打在 `release/v1.0.0` 分支上，
发布页上有更新的 `rc` 时用最新的）；`develop` 分支不保证稳定，普通用户不要用。

**方法 A：用 Git 下载（推荐）**

稳定版：

```powershell
git clone https://github.com/AIR-668/AiRtoy01_LandedAgent.git
```

测试候选版本 `v1.0.0-rc.2`：

```powershell
git clone --branch v1.0.0-rc.2 https://github.com/AIR-668/AiRtoy01_LandedAgent.git
```

提示 `detached HEAD` 是正常的。进入文件夹：

```powershell
cd "$HOME\Code\AiRtoy01_LandedAgent"
```

**方法 B：下载 ZIP**

1. 打开 <https://github.com/AIR-668/AiRtoy01_LandedAgent>。
2. 测试候选版本时，在左上角的分支菜单里切到「Tags」，选 `v1.0.0-rc.2`；要稳定版就保持 `main`。
3. 点绿色的「Code」→「Download ZIP」。在文件资源管理器里右键 ZIP →「全部解压缩」，解压到 `C:\Users\<你的用户名>\Code`。
4. 解压出的文件夹名类似 `AiRtoy01_LandedAgent-1.0.0-rc.2`（有时外面还多套一层同名文件夹，进到有 `README.md` 的那一层）：

```powershell
cd "$HOME\Code\<解压出的文件夹名>"
```

ZIP 版本不是 Git 仓库，以后升级要重新下载 ZIP（见 2.7）。

### 2.4 安装依赖

`scripts/setup.sh` 是 bash 脚本，Windows 上请按本节和 2.6 的 PowerShell 步骤逐条做，效果和它一样。

**第 1 步：安装 Python 依赖**

```powershell
uv sync --all-extras
```

一定要加 `--all-extras`：单独运行 `uv sync` 只装核心依赖，岗位抓取、简历 PDF、面经、Gmail、OpenAI 这些可选组件都不会装。
也不要只写一组（例如 `uv sync --extra gmail`），那样会把其他组卸掉。

如果安装只卡在 `browser-use` 上（它属于 `apply` 这一组，只给 v1.x 的辅助投递用，Windows 上本来就用不到），
可以把 v1.0 用到的几组逐个写出来、跳过 `apply`：

```powershell
uv sync --extra scout --extra resume --extra intel --extra gmail --extra llm
```

这样装完，doctor 的「可选组件」一项会显示「! 未安装：apply（/apply 填表）」，在 Windows 上可以忽略。以后运行
`uv sync` 时也要用这同一条命令，不要再加 `--all-extras`。

**第 2 步：简历 PDF 的渲染器：Playwright Chromium**

Windows 上不装 pango。WeasyPrint 的 Python 包会随依赖装上，但缺少 pango 时用不了，`RESUME_RENDERER=auto` 会自动改用
Chromium。所以这一步是必需的：

```powershell
uv run playwright install chromium
```

**第 3 步（只在 `/prep` 提示时）：crawl4ai 的浏览器**

`/prep` 抓取面经网页用 crawl4ai。它报错说缺少依赖或浏览器时运行（一启动就开始下载）：

```powershell
uv run crawl4ai-setup
```

### 2.5 配置 .env

**第 1 步：创建 `.env`**（已经有了就不会覆盖）

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

Windows 上不需要 `chmod 600`：Landed Agent 放在你自己的用户文件夹里时，文件沿用这个文件夹的访问权限，
其他普通用户读不到（管理员除外）。

**第 2 步：用记事本打开**

```powershell
notepad .env
```

**第 3 步：Windows 上建议改的几行**

| 设置 | 改成 | 为什么 |
| :--- | :--- | :--- |
| `NOTIFY_CHANNELS` | `NOTIFY_CHANNELS=none` | 不写这一行时 Windows 上默认不推送；写成 `macos` 会让 `landed doctor` 显示 ✗（Windows 没有 macOS 系统通知）。想推送到手机就写 `slack`、`feishu`、`discord` 或 `telegram`（可以逗号分隔写几个） |
| `LANDED_TIMEZONE` | 你所在的 IANA 时区，例如 `LANDED_TIMEZONE=Asia/Shanghai` 或 `LANDED_TIMEZONE=America/New_York` | Landed 在 Windows 上读不到系统时区的名字，只能按当前的时差推算，夏令时切换后「今天」可能差一小时，doctor 会给出 ! |
| `RESUME_RENDERER`（可选） | `RESUME_RENDERER=chromium` | Windows 上本来就用 Chromium；写明后不用每次先试 WeasyPrint |
| `LANDED_ENABLE_V1X` | 保持 `0` | v1.x 的辅助投递和定时晨报在 Windows 上不支持 |

写 `LANDED_TIMEZONE` 时**另起一行**写完整的 `LANDED_TIMEZONE=<时区>`，不要只删掉示例行开头的 `#`（那一行末尾还带着一段注释）。
路径类的设置（例如 `LANDED_VAULT_PATH`）用正斜杠更稳妥，例如 `LANDED_VAULT_PATH=C:/Users/<user>/LandedVault`
（`<user>` 换成你的用户名）。

保存时编码选 **UTF-8**（Windows 10 / 11 的记事本默认就是）。

- **每一项都是可选的**，缺少某个 Key 时对应功能会降级。每个变量的用途和示例值见 [附录 A](#附录-a-env-变量一览)，
  申请 Key 的步骤见 [附录 B](#附录-b-配置凭证)。
- 密钥只写在 `.env` 里。`.env` 已被 `.gitignore` 忽略，永远不会进入 Git；不要贴进聊天或截图。

**第 4 步：检查**

```powershell
uv run landed config show
```

**关于 `PYTHONUTF8=1`**：`landed` 自己读写文件一律用 UTF-8，在 Windows 上输出到管道或文件时也会改成 UTF-8，一般不用设置。
只有某个第三方组件报 `UnicodeDecodeError` 或 `'gbk' codec can't decode` 这类错误时，再把它设成你的用户环境变量
（写进 `.env` 不起作用，因为 Python 启动时就要读到它）。设置后重新打开终端：

```powershell
setx PYTHONUTF8 1
```

### 2.6 首次运行和自检

`scripts/setup.sh` 是 bash 脚本。下面用 PowerShell 一步一步做和它相同的事（2.4 已经做了前两步）。每条都可以重复运行，不会覆盖已有文件。

**第 1 步：确认依赖和 Chromium 已装好**（2.4 做过就跳过）

```powershell
uv sync --all-extras
```

```powershell
uv run playwright install chromium
```

**第 2 步：用模板建 vault**

把 `vault_template` 复制成 `vault`，**只复制 `vault` 里还没有的文件**（`robocopy` 是 Windows 自带的复制工具，
`/XC /XN /XO` 表示已经存在的文件一律跳过）：

```powershell
if (Test-Path vault\*) { robocopy vault_template vault /E /XF *; robocopy vault_template vault /E /XC /XN /XO /XD 02_Jobs 03_Companies 04_Interviews 05_Daily_Briefings STAR_Stories } else { robocopy vault_template vault /E /XC /XN /XO }
```

第一次运行时 `vault` 还不存在（或是空的），整个模板都会复制过去，包括示例笔记（虚构的岗位、公司、面试准备、晨报和 STAR 故事）。
以后再运行（例如升级时，见 2.7），先补齐缺少的文件夹（`/XF *` 表示一个文件都不复制），再补齐其余缺少的文件，`/XD` 跳过
`02_Jobs`、`03_Companies`、`04_Interviews`、`05_Daily_Briefings` 和 `STAR_Stories` 这几个放你自己笔记的文件夹：
你删掉的示例不会被复制回来，删掉的文件夹会重新建好（空的）。macOS 的 `setup.sh` 也是这样做的。

`robocopy` 会打印统计表（升级时两张）。它的退出码 0–7 都表示成功，8 及以上才是出错。

**第 3 步：从示例生成简历母版和申请资料**（文件已存在时什么都不做）

```powershell
if (-not (Test-Path vault\01_Profile_Base\Master_Resume.md)) { Copy-Item vault\01_Profile_Base\Master_Resume.example.md vault\01_Profile_Base\Master_Resume.md }
```

```powershell
if (-not (Test-Path vault\01_Profile_Base\Applicant_Profile.json)) { Copy-Item vault\01_Profile_Base\Applicant_Profile.example.json vault\01_Profile_Base\Applicant_Profile.json }
```

（`Applicant_Profile.json` 只给 v1.x 的辅助投递用，v1.0 不读取；复制它只是和 macOS 的 `setup.sh` 保持一致。）

**第 4 步：`.env`**（2.5 做过就跳过）

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

**第 5 步：写你自己的求职偏好**

`setup.sh` 不会替你生成求职偏好。先复制示例，再在 Obsidian 里把关键词、城市和签证情况改成你自己的
（还是示例内容时 `/scout` 和晨报不会抓取岗位）：

```powershell
if (-not (Test-Path vault\01_Profile_Base\Job_Preferences.md)) { Copy-Item vault\01_Profile_Base\Job_Preferences.example.md vault\01_Profile_Base\Job_Preferences.md }
```

`setup.sh` 的另外两步在 Windows 上不用做：pre-commit 钩子只有给项目提交代码的人才需要（需要时运行
`uv run pre-commit install`）；pango 检查 Windows 上用不到。

**第 6 步：自检**

```powershell
uv run landed doctor
```

标记的意思和 macOS 一样：✓ 正常，i 可选功能还没启用，! 能用但有限制，✗ 坏了必须处理；有任何 ✗ 时退出码是 1（`doctor_failed`）。
最后一行「下一步」是最该先做的那一条。

刚装完时，Windows 上通常会看到：

- 简历母版、求职偏好「仍是示例内容」或「仍用示例的关键词和城市」(!)，面经搜索没有 Key (!)：正常，之后换成你自己的。
- WeasyPrint「未找到 pango，简历 PDF 改用 Chromium 渲染」(i)：正常，Windows 上就是这样。
- 定时晨报「v1.x 功能，v1.0 默认关闭」(i)、OpenAI、Gmail (i)：正常。
- 「通知 macOS ✗ 只有 macOS 支持系统通知」：按 2.5 把 `NOTIFY_CHANNELS` 改成 `none`。
- 「时区 ! 没有找到本机时区的名字」：按 2.5 写上 `LANDED_TIMEZONE`。

**注意**：doctor 打开文件的修复（`notepad …`）和安装命令（`winget …`）可以直接运行；其余个别修复仍是 macOS 写法
（例如 `cp -n …`），在 PowerShell 里不能原样运行，对照 [2.9](#29-windows-上的已知限制) 里的表换成 PowerShell 写法。终端里的 ✓ ✗ 符号显示成方块时，先运行下面这条再重跑（只对当前窗口有效）：

```powershell
$env:LANDED_ASCII = "1"
```

**第 7 步：在 Obsidian 里打开 vault**

1. 打开 Obsidian →「打开本地仓库」→ 选 Landed Agent 文件夹里的 `vault` 文件夹。
2. 「设置 → 第三方插件」：关闭「受限模式」→「浏览」→ 安装并启用 **Dataview**、**Kanban**、**Tasks**。
3. 「设置 → Dataview」：打开 **Enable JavaScript Queries**。
4. 打开 `00_Dashboard/🎯 求职总控台.md`，应该能看到 KPI 卡片和表格。第一次使用先读 `00_Dashboard/👋 从这里开始.md`。

**第 8 步：Claude Code 的设置（推荐）**

装了 Git for Windows、并用 claude.ai 或 Console 账号登录时，Claude Code 除了 Git Bash，还会默认打开一个 PowerShell 工具。
本项目的安全检查目前只检查 Bash 工具（Git Bash）运行的命令，所以建议只让 Claude Code 用 Git Bash：在 Landed Agent 文件夹里新建（或打开）
`.claude\settings.local.json`（这个文件被 Git 忽略，只在你的电脑上生效）：

```powershell
notepad .claude\settings.local.json
```

记事本问是否新建文件时选「是」，写入下面的内容并保存（文件里已经有内容时，把 `env` 这一段合并进去）：

```json
{
  "env": {
    "CLAUDE_CODE_USE_POWERSHELL_TOOL": "0"
  }
}
```

**第 9 步：第一条命令**

不联网、只读 vault 里已有的数据：

```powershell
uv run landed vault list
```

用示例数据写一份今天的晨报（不联网、不推送）：

```powershell
uv run landed brief run --skip-gmail --skip-scout --no-notify
```

在 Landed Agent 文件夹里启动 Claude Code：

```powershell
claude
```

然后在 Claude Code 里依次输入（第一次会问是否信任这个文件夹，选信任）：

```text
/setup-check
/tailor litware-cloud-software-engineer-ii-storage-services-20261219
```

完成后 PDF 在 `vault\99_Attachments\Resumes\`，Excel 报表在 `vault\99_Attachments\Exports\tracker.xlsx`。
**再次运行命令前，先关掉 Excel 里打开的 `tracker.xlsx` 和 PDF 阅读器里打开的简历**：Windows 不允许替换正被打开的文件（见 2.8）。

### 2.7 升级和卸载

**升级前先备份 `vault/`**（见下面「备份」），并关掉 Excel、PDF 阅读器和 Obsidian 里正打开的文件。

**用 Git 下载的：**

稳定版（`main`）：

```powershell
git pull
```

测试新的候选版本（把 `<新标签>` 换成发布页上的标签，例如 `v1.0.0-rc.3`）：

```powershell
git fetch --tags
```

```powershell
git checkout <新标签>
```

`vault/`、`.env`、`credentials.json`、`token.json` 都被 Git 忽略，升级不会动它们。然后更新依赖、补齐新增的模板文件
（放你自己笔记的文件夹除外），再自检：

```powershell
uv sync --all-extras
```

```powershell
uv run playwright install chromium
```

和 2.6 第 2 步是同一条命令：只补缺少的文件，不覆盖你改过的笔记，也不会把你删掉的示例笔记复制回来。

```powershell
if (Test-Path vault\*) { robocopy vault_template vault /E /XF *; robocopy vault_template vault /E /XC /XN /XO /XD 02_Jobs 03_Companies 04_Interviews 05_Daily_Briefings STAR_Stories } else { robocopy vault_template vault /E /XC /XN /XO }
```

```powershell
uv run landed doctor
```

**用 ZIP 下载的：**

1. 下载新版本的 ZIP，解压成一个**新文件夹**，不要覆盖旧文件夹。
2. 把旧文件夹里的 `vault`、`.env`，以及（如果有）`credentials.json`、`token.json` 复制到新文件夹的同一位置。
   文件资源管理器里打开「查看 → 显示 → 文件扩展名」，免得把文件名看错。
3. 在新文件夹里运行上面的 `uv sync --all-extras`、`uv run playwright install chromium`、`robocopy …` 和 `uv run landed doctor`。
4. 确认一切正常后，再删除旧文件夹。

**备份**

`vault` 是你全部的求职数据（岗位笔记、简历、面经，以及 `vault\.landed\` 里的数据库）。先退出正在运行的 `landed` 命令和
Claude Code，再把它整个复制到你信任的位置（例如移动硬盘）。把 `<备份文件夹>` 换成目标位置，路径有空格时保留双引号：

```powershell
robocopy vault "<备份文件夹>\landed-vault-backup" /E
```

注意：备份到 OneDrive 同步的文件夹，就等于上传到了云端。

**卸载**

1. 先备份 `vault`（见上面）。需要保留密钥时，把 `.env` 也另存到安全的地方。
2. 用过 Gmail 同步的，到 <https://myaccount.google.com/permissions> 移除你创建的应用的访问权限。
3. （可选）删除 Playwright 下载的浏览器，要在删除文件夹之前、在 Landed Agent 文件夹里运行：

   ```powershell
   uv run playwright uninstall
   ```

4. 关掉所有打开着这个文件夹里文件的程序，在文件资源管理器里删除整个 Landed Agent 文件夹。项目的虚拟环境 `.venv` 在这个文件夹里，
   会一起删除。只想重装依赖、不卸载时，只删除 `.venv` 再重新安装：

   ```powershell
   Remove-Item -Recurse -Force .venv
   ```

   ```powershell
   uv sync --all-extras
   ```

5. （可选）卸载用 winget 装的工具。其他项目还在用的就留着：

   ```powershell
   uv cache clean
   ```

   ```powershell
   winget uninstall --id=astral-sh.uv -e
   ```

   ```powershell
   winget uninstall Anthropic.ClaudeCode
   ```

   ```powershell
   winget uninstall --id Git.Git -e
   ```

   Python install manager 和 Obsidian 在「设置 → 应用 → 已安装的应用」里卸载。

### 2.8 常见错误和解决办法

先运行 `uv run landed doctor`。它的个别「修复」命令仍是 macOS 写法，换成 PowerShell 写法的对照表见 [2.9](#29-windows-上的已知限制)。
更多错误码见 [排错手册](TROUBLESHOOTING.md)。

**1. 「uv : 无法将“uv”项识别为 cmdlet、函数、脚本文件或可运行程序的名称」（英文系统是 `The term 'uv' is not recognized`）**

uv 还没装，或者装好后没有重新打开终端。先关掉终端重新打开；还不行就安装：

```powershell
winget install --id=astral-sh.uv -e
```

**2. `uv sync` 失败**

- 网络不通：检查网络后重试。
- 缺合适的 Python：让 uv 装一份，再重新安装依赖。

  ```powershell
  uv python install 3.12
  ```

  ```powershell
  uv sync --all-extras
  ```

- 只在 `browser-use`（`apply` 组，v1.x 才用）上失败：跳过这一组（详见 2.4 第 1 步）。

  ```powershell
  uv sync --extra scout --extra resume --extra intel --extra gmail --extra llm
  ```

**3. 提示没有安装某个可选依赖（`missing_dependency`）**

```powershell
uv sync --all-extras
```

**4. 「WeasyPrint 无法使用」或 doctor 显示「i 未找到 pango」**

Windows 上这是正常的：简历 PDF 用 Chromium 渲染。doctor 给的修复是确认 Chromium 已经装好；想让它不再先试 WeasyPrint，
在 `.env` 里写 `RESUME_RENDERER=chromium`。

```powershell
uv run playwright install chromium
```

**5. 生成简历时报 `render_failed`「Chromium 渲染器无法使用」或「没有可用的 PDF 渲染器」**

```powershell
uv run playwright install chromium
```

**6. 「无法更新 `tracker.xlsx`：文件正被其他程序打开（例如 Excel），原文件没有被修改。」（`file_in_use`）**

Windows 不允许替换正被打开的文件。Landed 会自动重试几次，还是不行就停下来，**原文件不会被改坏**。关掉正在显示这个文件的程序
（Excel、PDF 阅读器，或者文件资源管理器的预览窗格），再重新运行同一条命令。简历 PDF 也一样。

**7. doctor 显示「通知 macOS ✗ 只有 macOS 支持系统通知」**

`.env` 里写了 `NOTIFY_CHANNELS=macos`（旧版本的 `.env.example` 默认这样写）。用记事本打开 `.env`，改成 `NOTIFY_CHANNELS=none`（或者 `slack` 等），保存后重跑 doctor：

```powershell
notepad .env
```

**8. doctor 显示「时区 ! 没有找到本机时区的名字，暂按当前偏移计算」**

Windows 上读不到系统时区的名字。在 `.env` 里另起一行写上你的时区，例如 `LANDED_TIMEZONE=Asia/Shanghai`，保存后重跑 doctor。

**9. doctor 显示「✗ 找不到 python3：安全检查（guard hook）无法运行」**

按 2.2 第 3 步装 Python install manager，然后**分别在 PowerShell 和 Git Bash 里**确认 `python3 --version` 能运行。
doctor 自己给出的 `winget install --id Python.Python.3.12 -e` 装的是旧式安装包，未必带 `python3` 命令，建议改用 Python install manager。
注意：PowerShell 里 doctor 显示 ✓，不代表 Git Bash 里也能用，一定要在 Git Bash 里试一次（2.2 第 5 步）。

**10. Claude Code 报「Claude Code on Windows requires either Git for Windows (for bash) or PowerShell」，或安全检查失败时提示 `Git Bash wasn't found`**

Claude Code 找不到 Git Bash。按 2.2 第 2 步安装 Git for Windows，然后**新开一个 Claude Code 会话**。Git 装在别的位置时，按
Claude Code 官方文档设置 `CLAUDE_CODE_GIT_BASH_PATH`（要指向 `bash.exe`，不是 `git-bash.exe`）。

**11. 「`Job_Preferences.md` 仍用示例的关键词和城市，没有抓取新岗位」（`example_preferences`）**

在 Obsidian 里打开 `01_Profile_Base/Job_Preferences.md`，把关键词和城市换成你自己的，再运行 `uv run landed doctor`。
文件还不存在时，先按 2.6 第 5 步复制示例。

**12. 「不能读取 JD 文件 …，什么都没有创建」（`jd_file_not_allowed`，退出码 2）**

`vault new-job --jd-file` 只读取 `vault\.landed\jd\` 里的文件。错误信息给出的 `mkdir -p … && cp …` 是 macOS 写法，
在 PowerShell 里这样做：

```powershell
New-Item -ItemType Directory -Force -Path vault\.landed\jd
```

```powershell
Copy-Item "<JD 文件的完整路径>" vault\.landed\jd\
```

然后用复制后的路径重新运行，例如 `--jd-file vault\.landed\jd\<文件名>.md`。

**13. Gmail 没有授权（doctor「✗ 尚未授权」「✗ 授权已过期」，或 `missing_credential`）**

在你自己的终端里运行，浏览器会自动打开授权页面：

```powershell
uv run landed setup gmail
```

提示找不到 `credentials.json`、而文件明明在：文件资源管理器默认隐藏扩展名，文件实际可能叫 `credentials.json.json`。用下面的命令看真实文件名，
再改名为 `credentials.json`：

```powershell
Get-ChildItem credentials*
```

**14. 「辅助投递是 v1.x 功能，v1.0 默认关闭」（`feature_disabled`，退出码 2）**

`landed apply`、`landed chrome`、`landed schedule` 在 v1.0 里关闭，而且在 Windows 上即使打开也不支持。请在招聘网站上自己投递，投完记录状态：

```powershell
uv run landed vault set-status <job_id> Applied
```

**15. 终端里的中文显示成乱码或方块**

- 用 Windows Terminal，不要用老式的「命令提示符」窗口。
- 只有把 `landed` 的输出交给 PowerShell 处理（用 `|` 管道或 `>` 保存到文件）时才乱码：`landed` 输出的是 UTF-8，
  先让当前 PowerShell 窗口按 UTF-8 读取，再运行原来的命令：

  ```powershell
  [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
  ```

- ✓ ✗ 等符号显示成方块：设置 `$env:LANDED_ASCII = "1"`，换成 ASCII 符号（见 2.6 第 6 步）。

### 2.9 Windows 上的已知限制

**不支持的功能**

- **辅助投递 `/apply` 和每日定时晨报是只支持 macOS 的 v1.x 功能。** 定时晨报用的是 macOS 的 launchd，在 Windows 上
  `landed schedule` 会报 `launchd_unavailable`；辅助投递要用文件锁（Windows 没有），会报 `apply_unsupported_platform`。
  v1.0 里它们本来就默认关闭（`feature_disabled`）。每天的晨报请手动运行 `/morning-brief` 或 `uv run landed brief run`。
- **没有 macOS 系统通知。** 通知渠道只能用 `slack`、`feishu`、`discord`、`telegram`，或者 `none`（不推送）。
  `.env` 里没有 `NOTIFY_CHANNELS` 这一行（`.env.example` 里这一行是注释）时，Windows 上默认就是不推送；
  如果你写了 `macos`，要改掉（2.5）。
- **`scripts/*.sh` 都是 bash 脚本**（`setup.sh`、`ci_local.sh` 等），不能在 PowerShell 里运行。安装请按本章的 PowerShell 步骤；
  `setup.sh` 在 Git Bash 里能否完整运行，我们还没有验证。
- **没有 WeasyPrint**：Windows 上不装 pango，简历 PDF 只用 Chromium 渲染。

**和 macOS 行为不同、但已经处理好的地方**

- **文件被占用**：Excel 打开着 `tracker.xlsx`、PDF 阅读器打开着简历时，Windows 不允许替换文件。Landed 会短暂重试，
  仍被占用就报 `file_in_use` 并保持原文件不变。关掉那个程序后重跑同一条命令即可。
- **Windows 保留的文件名**：公司名正好是 `CON`、`NUL`、`AUX`、`COM1` 这类 Windows 设备名时，公司笔记的文件名会自动加一个 `_`
  （例如 `CON_.md`），这样在 Mac 上建的 vault 拿到 Windows 上也能打开。
- **中文输出**：`landed` 在 Windows 上输出到管道或文件时自动改用 UTF-8，`--json` 的结果不会因为系统代码页而乱码
  （PowerShell 那一侧怎么读，见 2.8 第 15 条）。
- **Gmail 授权文件**：Windows 没有 `chmod 600` 这种权限位，Landed 不会去改 `token.json` 的权限，靠的是文件夹的访问权限。
  所以要把 Landed Agent 放在你自己的用户文件夹（`C:\Users\<你的用户名>\…`）里。
- **时区**：读不到系统时区的名字，只能按当前时差推算，所以请在 `.env` 里写 `LANDED_TIMEZONE`（2.5）。

**Claude Code 相关**

- 本项目的安全检查（`.claude/hooks/guard.py` 和 `scripts/hooks/soc_guard.py`）用 `python3` 运行，Windows 上要靠 Git Bash
  和一个能用 `python3` 启动的 Python（2.2 第 3、5 步）。
- 安全检查目前只检查 Bash 工具（Git Bash）运行的命令和读写文件的操作，**不检查 Claude Code 的 PowerShell 工具运行的命令**。
  请按 2.6 第 8 步设置 `CLAUDE_CODE_USE_POWERSHELL_TOOL=0`，让 Claude Code 只用 Git Bash。
- 斜杠命令里的示例命令按 bash 写法编写，在 Git Bash 里运行。

**doctor 和错误信息里的部分修复命令是 macOS 写法**

在 Windows 上，`landed doctor` 打开文件的修复已经是 `notepad …`，打开笔记是 `Start-Process 'obsidian://…'`，
安装命令是 `winget install …`。其余「修复」一行和部分错误信息的「下一步」仍按 macOS 终端写，在 PowerShell 里这样换：

| macOS 写法 | 做什么 | PowerShell 里这样做 |
| :--- | :--- | :--- |
| `open -e .env` | 用文本编辑器打开文件 | `notepad .env` |
| `open 'obsidian://…'` | 在 Obsidian 里打开笔记 | `Start-Process 'obsidian://…'`，或直接在 Obsidian 里打开这篇笔记 |
| `cp -n <示例文件> <目标文件>` | 复制示例，不覆盖已有文件 | `if (-not (Test-Path <目标文件>)) { Copy-Item <示例文件> <目标文件> }` |
| `cp -n .env.example .env && chmod 600 .env` | 从示例创建 `.env` | `if (-not (Test-Path .env)) { Copy-Item .env.example .env }`（不需要 chmod） |
| `bash scripts/setup.sh` | 建 vault、补齐文件 | 按 2.6 第 2–5 步逐条运行 |
| `mkdir -p <文件夹> && cp -Rn vault_template/. <文件夹>/` | 按模板建 vault，不覆盖 | `robocopy vault_template <文件夹> /E /XC /XN /XO` |
| `mkdir -p <文件夹> <文件夹> …` | 只建 vault 里缺少的文件夹 | `New-Item -ItemType Directory -Force -Path <文件夹>, <文件夹>`（几个文件夹之间用逗号隔开） |
| `mkdir -p <文件夹> && cp <文件> <文件夹>/` | 复制 JD 文件 | 见 2.8 第 12 条 |
| `chmod 600 token.json` | 收紧授权文件的权限 | Windows 上不需要（见上面「Gmail 授权文件」） |
| `ls -l <文件>` | 看文件信息 | `Get-Item <文件>` |
| `export LANDED_TIMEZONE=…` | 当前终端里临时设置 | `$env:LANDED_TIMEZONE = "…"` |
| `LANDED_ENV_FILE=<文件> uv run landed doctor` | 从别的文件读设置 | 先运行 `$env:LANDED_ENV_FILE = "<文件>"`，再运行 `uv run landed doctor` |

---

## 附录 A .env 变量一览

所有变量都是**可选的**：不写就用默认值，缺少的 Key 会让对应功能降级。表里的示例值都是虚构的，不要照抄成真的 Key；
密钥（Key、Token、Webhook 地址）只写进 `.env`，`.env` 永远不会进入 Git，Landed 也从不打印它们的值。

**路径和时区**

| 变量 | 作用 | 必填 | 示例值 |
| :--- | :--- | :-: | :--- |
| `LANDED_VAULT_PATH` | Obsidian vault 的位置；相对路径从 Landed Agent 文件夹算 | 否 | `vault`（默认） |
| `LANDED_DB_PATH` | 本机状态数据库（去重、状态历史、LLM 用量） | 否 | 留空 = `vault/.landed/landed.db` |
| `LANDED_TIMEZONE` | 计算「今天」、截止倒计时和晨报日期用的时区（IANA 名称） | 否；**Windows 建议填** | `Asia/Shanghai`、`America/New_York`；留空 = 系统时区 |

**OpenAI（可选，按用量付费）**

| 变量 | 作用 | 必填 | 示例值 |
| :--- | :--- | :-: | :--- |
| `OPENAI_API_KEY` | 批量给岗位打分、给规则拿不准的邮件分类、可选的语义匹配。留空时改用 Claude 评分和本机规则 | 否 | 留空，或填你自己的 Key（`sk-…`） |
| `OPENAI_MODEL_CHEAP` | 评分和邮件分类用的低价模型 | 否 | `gpt-6-luna`（默认） |
| `OPENAI_EMBEDDING_MODEL` | 可选：STAR 故事和公司价值观的语义匹配 | 否 | 留空；或 `text-embedding-3-small` |
| `LLM_DAILY_BUDGET_USD` | 本机每日 OpenAI 花费上限（美元），每次调用前检查，超出就不发请求（退出码 3） | 否 | `2`（默认） |
| `BROWSER_USE_MODEL` | v1.x 辅助投递用；v1.0 不使用 | 否 | 不用改 |

**Gmail（只读）**

| 变量 | 作用 | 必填 | 示例值 |
| :--- | :--- | :-: | :--- |
| `GMAIL_CREDENTIALS_PATH` | 你在 Google Cloud 下载的桌面应用 OAuth 客户端文件 | 否 | `credentials.json`（默认，放在 Landed Agent 文件夹） |
| `GMAIL_TOKEN_PATH` | `landed setup gmail` 授权后生成的只读令牌 | 否 | `token.json`（默认） |
| `GMAIL_LOOKBACK_DAYS` | `/sync-gmail` 往回看多少天 | 否 | `14`（默认） |

**面经搜索（`/prep`，二选一）**

| 变量 | 作用 | 必填 | 示例值 |
| :--- | :--- | :-: | :--- |
| `TAVILY_API_KEY` | 用 Tavily 搜索面经 | 否 | 留空，或填你自己的 Key（`tvly-…`） |
| `EXA_API_KEY` | 用 Exa 搜索面经 | 否 | 留空，或填你自己的 Key |

**简历**

| 变量 | 作用 | 必填 | 示例值 |
| :--- | :--- | :-: | :--- |
| `RESUME_RENDERER` | PDF 渲染器：`auto`（有 pango 用 WeasyPrint，否则 Chromium）/ `weasyprint` / `chromium` | 否 | `auto`（默认）；Windows 可写 `chromium` |
| `RESUME_TEMPLATE` | 默认简历模板：`modern_clean` / `compact_pro` | 否 | `modern_clean`（默认） |

**通知（晨报推送）**

| 变量 | 作用 | 必填 | 示例值 |
| :--- | :--- | :-: | :--- |
| `NOTIFY_CHANNELS` | 推送渠道，逗号分隔：`macos`、`slack`、`feishu`、`discord`、`telegram`；`none`、`off` 或留空 = 不推送 | 否 | macOS：`macos`；**Windows：`none`** |
| `SLACK_WEBHOOK_URL` | Slack 的 Incoming Webhook 地址（必须是 `https://`） | 用 slack 时填 | `https://…`（Slack 给你的完整地址） |
| `FEISHU_WEBHOOK_URL` | 飞书群自定义机器人的 Webhook 地址 | 用 feishu 时填 | `https://…` |
| `DISCORD_WEBHOOK_URL` | Discord 频道的 Webhook 地址 | 用 discord 时填 | `https://…` |
| `TELEGRAM_BOT_TOKEN` | Telegram 机器人的 token | 用 telegram 时填 | 留空，或填 @BotFather 给你的 token |
| `TELEGRAM_CHAT_ID` | 接收消息的 Telegram 会话 ID | 用 telegram 时填 | 你的会话 ID |

**v1.x 功能（v1.0 默认关闭，不用改）**

| 变量 | 作用 | 必填 | 示例值 |
| :--- | :--- | :-: | :--- |
| `LANDED_ENABLE_V1X` | 打开 v1.x 的辅助投递和定时晨报（未正式发布，只支持 macOS） | 否 | `0`（默认，保持不变） |
| `APPLY_MODE` | v1.x 辅助投递的模式；`assist` = 最终提交永远由你确认 | 否 | `assist`（默认） |
| `APPLY_ENGINE` | v1.x 填表引擎 | 否 | `playwright`（默认） |
| `CHROME_CDP_PORT` | v1.x 求职专用 Chrome 的调试端口 | 否 | 不用改 |
| `CHROME_PROFILE_DIR` | v1.x 求职专用 Chrome 的独立用户目录 | 否 | 不用改 |

**只在终端里临时设置、不写进 `.env` 的变量**

| 变量 | 作用 |
| :--- | :--- |
| `LANDED_ENV_FILE` | 改从另一个文件读取全部设置（例如把 Key 放在仓库外）。文件名请以 `.env` 结尾 |
| `LANDED_HOME` | 在别的文件夹里运行 `landed` 时，指定 Landed Agent 文件夹的位置 |
| `LANDED_ASCII` | 设成 `1` 时，把 ✓ ✗ 等符号换成 ASCII |
| `LANDED_THEME` | 终端配色：`auto` / `dark` / `light` / `ansi` / `none` |
| `NO_COLOR` | 设置后终端输出不带颜色 |
| `PYTHONUTF8` | 只在 Windows 上第三方组件报编码错误时设置（见 2.5） |
| `LANDED_HEADLESS` | 只给 v1.x 定时任务用，表示「无人值守」。不要自己设置 |

---

## 附录 B 配置凭证

每个凭证都是可选的，需要哪个功能再配哪个。所有 Key 只写进 `.env`（Windows 用 `notepad .env`，macOS 用 `open -e .env` 打开）。

### OpenAI（岗位批量评分、邮件分类）

1. 登录 OpenAI 开发者平台（<https://platform.openai.com/api-keys>），创建一个 API Key。建议单独为 Landed Agent 建一个项目或 Key，出问题时可以只停用它。
2. 写进 `.env`：`OPENAI_API_KEY=` 后面接你的 Key。
3. **在 OpenAI 控制台给这个项目设用量上限**：项目设置的 **Limits** 页，填每月花费上限（Monthly spend limit）；想让它真的拦住请求，
   打开 **Enforce a hard limit**。预付费账户默认打开了自动充值（Auto recharge），想把余额当作上限就关掉它。
4. 本机的每日上限 `LLM_DAILY_BUDGET_USD`（默认 2 美元）是第二道保险。查看今天的花费：`uv run landed llm budget`。

不填 OpenAI Key 也能用：岗位在 `/scout` 里由 Claude 打分，邮件只用本机规则分类。

### Gmail（只读同步，`/sync-gmail`）

Landed Agent 只申请 `gmail.readonly`（只读）一个权限，只读发件人、主题、日期和摘要，不读正文，不会发送、删除、标记或移动邮件。
整个过程约 10 分钟，只做一次。

1. **建项目**：打开 Google Cloud 控制台（<https://console.cloud.google.com>），用你要同步的 Google 账号登录，在页面顶部的项目选择器里新建一个项目
   （名称随意，例如 `landed-agent`），然后切换到这个项目。
2. **启用 Gmail API**：左侧菜单 →「API 和服务」→「库」→ 搜索 **Gmail API** →「启用」。不启用时同步会报 403。
3. **配置同意屏幕**：左侧菜单 →「Google Auth Platform」（旧版叫「OAuth 同意屏幕」）→ 按向导填写：应用名称随意（例如 `Landed Agent`），
   支持邮箱和联系邮箱选你自己的账号，用户类型选 **外部（External）**，发布状态保持 **测试（Testing）**。
   在「目标对象」页把**你自己的 Gmail 账号加为测试用户**（不加会提示 access_denied）。
   在「数据访问」页只添加 `https://www.googleapis.com/auth/gmail.readonly` 这一个范围；勾了别的 Gmail 范围，Landed 会拒绝使用授权。
4. **建桌面客户端**：「客户端」→「创建客户端」→ 应用类型选 **桌面应用（Desktop app）**→「创建」→ 在弹出的窗口里点「下载 JSON」
   （这个窗口只出现一次）。把下载的文件放进 Landed Agent 文件夹，改名为 `credentials.json`。
   macOS 的访达和 Windows 的文件资源管理器默认隐藏扩展名，改名时只输入 `credentials`，否则会变成 `credentials.json.json`。
5. **授权**：在你自己的终端里（不要让 Claude 代你运行），在 Landed Agent 文件夹里运行 `uv run landed setup gmail`。
   浏览器会自动打开授权页面（打不开时加 `--no-browser`，复制终端里的链接）。选第 3 步加的测试账号；看到「Google 尚未验证此应用」时点「继续」
   （没有「继续」就先点「高级」）。确认只申请一项只读权限后继续。终端显示「Gmail 只读授权完成」和打码后的账号即可。
6. **检查**：`uv run landed gmail status`（不联网），再试运行一次 `uv run landed gmail sync --dry-run`（不改任何笔记）。

注意：

- 测试状态的应用，授权 **7 天后失效**，失效后重新运行一次 `uv run landed setup gmail` 即可；想换账号用 `uv run landed setup gmail --force`。
- `credentials.json` 和 `token.json` 只留在本机，都被 Git 忽略，不要发给任何人或上传网盘。怀疑泄露时，到
  <https://myaccount.google.com/permissions> 移除这个应用的访问权限，删除本机的 `token.json`，再重新授权。

### 面经搜索（`/prep`）

Tavily（<https://app.tavily.com>）和 Exa（<https://dashboard.exa.ai>）二选一，都有免费额度。注册后在控制台复制 Key，写进 `.env` 的
`TAVILY_API_KEY=` 或 `EXA_API_KEY=`。没有搜索 Key 时，`/prep` 仍能做 STAR 映射；Claude 自己找到的网址会先列给你，由你批准后才抓取。

### 通知（晨报推送到手机）

macOS 默认用系统通知（`NOTIFY_CHANNELS=macos`），不需要 Key；Windows 请用下面的渠道或 `none`。

| 渠道 | 在哪里获取 | `.env` 里写 |
| :--- | :--- | :--- |
| Slack | Slack 应用 → Incoming Webhooks | `NOTIFY_CHANNELS=slack` 和 `SLACK_WEBHOOK_URL=` |
| 飞书 | 飞书群 → 群机器人 → 自定义机器人 | `NOTIFY_CHANNELS=feishu` 和 `FEISHU_WEBHOOK_URL=` |
| Discord | 频道设置 → 整合 → Webhook | `NOTIFY_CHANNELS=discord` 和 `DISCORD_WEBHOOK_URL=` |
| Telegram | 找 @BotFather 创建机器人 | `NOTIFY_CHANNELS=telegram`、`TELEGRAM_BOT_TOKEN=` 和 `TELEGRAM_CHAT_ID=` |

几个渠道可以一起用，例如 `NOTIFY_CHANNELS=macos,slack`。通知里只有公司、岗位、日期、数量和花费，不放邮件正文和本地路径。
配好后发一条测试消息（会真的发出去，内容不含求职数据）：

```bash
uv run landed notify test --channel slack
```

Windows 上命令相同：

```powershell
uv run landed notify test --channel slack
```
