# Landed Agent 排错手册

> 先按「现象」找到你遇到的情况；如果你手里有错误码（`error.code`），直接查[错误码速查](#错误码速查)。
> 每条命令的选项见 [COMMANDS.md](COMMANDS.md)。Gmail、OpenAI 和搜索服务在控制台里的设置步骤见
> [USER_GUIDE 第 5 节「配置凭证」](USER_GUIDE.md)。

## 目录

1. [第一步：运行 `landed doctor`](#第一步运行-landed-doctor)
2. [怎么读错误信息](#怎么读错误信息)
3. [安装与环境](#安装与环境)
4. [Obsidian 显示不对](#obsidian-显示不对)
5. [简历 `/tailor`](#简历-tailor)
6. [岗位雷达 `/scout`](#岗位雷达-scout)
7. [Gmail 同步 `/sync-gmail`](#gmail-同步-sync-gmail)
8. [面试准备 `/prep`](#面试准备-prep)
9. [辅助投递 `/apply`](#辅助投递-apply)
10. [晨报、通知与定时任务](#晨报通知与定时任务)
11. [vault、数据库与配置](#vault数据库与配置)
12. [LLM 预算与 OpenAI](#llm-预算与-openai)
13. [错误码速查](#错误码速查)
14. [还是解决不了](#还是解决不了)

---

## 第一步：运行 `landed doctor`

不管遇到什么问题，先在仓库根目录（有 `README.md` 的那一层）运行自检。它不联网，也不读取密钥的值：

```bash
uv run landed doctor
```

在 Claude Code 里也可以输入 `/setup-check`，效果相同。

每一项是 `✓` 正常、`i` 可选未启用、`!` 能用但有限制、`✗` 需要修复。`✗` 和 `!` 下面有一行「修复」命令，
复制到终端运行即可；最后一行「下一步」是最该先做的那一条。修完再运行一次 `uv run landed doctor`。

- 有任何 `✗` 时退出码是 `1`（`doctor_failed`），没有 `✗` 时是 `0`。
- 刚装完时结论是「! 可以使用，有 4 项警告」，这是正常的：简历母版、申请资料、求职偏好还是示例内容（`!`），
  也没有搜索 Key（`!`）。Gmail、OpenAI、定时晨报、求职 Chrome 等可选项是 `i`，不算问题。

常见的几行：

| 行 | 显示 | 意思和修复 |
| :--- | :--- | :--- |
| 简历母版 / 申请资料 | `✗` 未找到 | 文件不存在。按 `fix` 从示例复制一份（`bash scripts/setup.sh`，vault 不在仓库里时是一条 `cp -n` 命令），不会覆盖已有文件 |
| 简历母版 / 申请资料 | `!` 仍是示例内容（虚构候选人） | 在 Obsidian（简历）或文本编辑器（申请资料）里换成你的真实信息 |
| 求职偏好 | `!` 未找到 Job_Preferences.md | `/scout` 和晨报的岗位雷达不会运行。复制示例：`cp -n vault/01_Profile_Base/Job_Preferences.example.md vault/01_Profile_Base/Job_Preferences.md` |
| 求职偏好 | `!` 仍用示例的关键词和城市 | 换成你自己的关键词和城市，否则不会抓取（`example_preferences`） |
| 面经搜索 | `!` 未设置搜索密钥 | `/prep` 不会自动搜索网上的面经。在 `.env` 里填 `TAVILY_API_KEY` 或 `EXA_API_KEY`；或在 Claude Code 里用 `/prep`（WebSearch） |
| OpenAI | `i` 未设置 | 评分与邮件分类改用 Claude，不花 OpenAI 额度 |
| LLM 预算 | `✓` 今天 $0.00 / 上限 $2.00 | 读不了用量数据库时是 `✗`，`fix` 给出检查命令 |
| Gmail | `i` 未设置（可选） | 需要同步 Gmail 时运行 `uv run landed setup gmail`。设置过但授权无效、过期或范围不对时是 `✗` |
| WeasyPrint | `i` 未找到 pango | 简历 PDF 改用 Chromium 渲染，不影响使用 |
| 求职 Chrome | `i` 没有打开 | 只有 `/apply` 需要：`uv run landed chrome launch` |
| 时区 | `✓` 或 `!` | 只在设置了 `LANDED_TIMEZONE`、或本机时区读不准时出现；和系统时区一致时是 `✓`。见[晨报日期差一天](#晨报日期差一天或提示时区不一致) |

## 怎么读错误信息

每条错误都有三部分：

```text
✗ 找不到这个岗位
  发生了什么  找不到岗位 `nope-job`。
  为什么      `02_Jobs/` 的 6 篇笔记里，没有 job_id、文件名或路径与它匹配。
  下一步      运行 `landed vault list` 查看全部岗位的 job_id。
```

- 想看错误码：在子命令前加 `--json`，读 `error.code`。

  ```bash
  uv run landed --json vault show nope-job
  ```

- 想看 traceback：加 `--verbose`（日志会脱敏，不含邮件正文、电话和 API Key）。

  ```bash
  uv run landed --verbose vault show nope-job
  ```

| 退出码 | 意思 |
| :-: | :--- |
| `0` | 成功 |
| `1` | 出错，按「下一步」处理 |
| `2` | 选项或参数写错了，命令没有执行 |
| `3` | 今日 LLM 预算不够，请求没有发送 |
| `4` | 校验没有通过（事实审计、笔记格式、JSON 结构） |
| `5` | 需要你本人确认或在场 |

---

## 安装与环境

### 终端提示 `command not found: uv`

**原因**：uv 装在 `~/.local/bin`，当前终端还不知道这个位置。`scripts/setup.sh` 装完 uv 后，旧的终端窗口不会自动更新。
这时 `setup.sh` 最后的「下一步」里有一行「把 uv 加进 PATH」，按你用的 shell 复制运行即可。

**处理**：复制 `setup.sh` 给出的那一行，或打开一个新的终端窗口再试。zsh（macOS 默认）是这一行：

```bash
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.zshrc && source ~/.zshrc
```

也可以用 Homebrew 安装：`brew install uv`。然后重新运行 `bash scripts/setup.sh`。
`landed doctor` 的「uv」一行会检查定时晨报能不能找到 uv，找不到时给出一条 `ln -sf` 命令。

### `setup.sh` 提示「依赖安装失败（uv sync）」或「uv 安装失败」

**原因**：网络不通，或者本机没有 Python 3.11 到 3.13 之间的版本。uv 本身装不上时，用 Homebrew 装：`brew install uv`。

**处理**：检查网络后重试；缺 Python 时让 uv 安装一个：

```bash
uv python install 3.12
bash scripts/setup.sh
```

### 提示没有安装某个可选依赖（`missing_dependency`）

**原因**：对应功能的可选依赖组没有装。`scripts/setup.sh` 会装全部依赖组；单独运行 `uv sync` 不会。

**处理**：

```bash
uv sync --all-extras
```

| 缺少的东西 | 只装这一组 |
| :--- | :--- |
| python-jobspy（`/scout` 抓取） | `uv sync --extra scout` |
| Gmail 相关依赖 | `uv sync --extra gmail` |
| crawl4ai、tavily-python、exa-py（`/prep`） | `uv sync --extra intel`，然后运行 `crawl4ai-setup` |
| Playwright（`/apply`） | `uv sync --extra apply` |
| OpenAI SDK | `uv sync --extra llm` |

### Playwright Chromium 没有安装

**现象**：`landed doctor` 的 Chromium 一项不是 ✓；生成简历时报 `render_failed`「Chromium 渲染器无法使用」或「没有可用的 PDF 渲染器」。

**原因**：没有 pango 时，简历 PDF 用 Playwright 自带的 Chromium 渲染，它要单独下载。

**处理**：

```bash
uv run playwright install chromium
```

### WeasyPrint 无法使用 / 没有 pango

**现象**：`landed doctor` 显示「i WeasyPrint 未找到 pango，简历 PDF 改用 Chromium 渲染」，或者生成简历时报
`render_failed`「WeasyPrint 无法使用」。

**原因**：WeasyPrint 需要系统库 pango。没有 pango 时 `RESUME_RENDERER=auto` 会自动改用 Chromium，**这不算故障**。

**处理**（任选一种）：

- 装 pango：`brew install pango`。
- 继续用 Chromium：不用做什么；或者在 `.env` 里写 `RESUME_RENDERER=chromium`，或给 `resume build` 加 `--renderer chromium`。
- 装了 pango 仍然报错：在 Apple Silicon 的 Mac 上，Python 可能找不到 Homebrew 的库（`/opt/homebrew/lib`）。
  最简单的办法是改用 Chromium 渲染。

### 「`--json` 要写在子命令前面。」（`usage_error`，退出码 2）

**原因**：`--json`、`--verbose` 是全局选项，要写在子命令前面。

**处理**：

```bash
uv run landed --json vault list
```

### 其他用法错误「命令参数有误」（`usage_error`，退出码 2）

**原因**：选项名拼错、缺少必填参数、值不在允许的范围里（例如 `--status` 写了不存在的状态）。命令没有执行。
子命令拼错时（例如 `vault lsit`），错误里会提示最接近的写法「你是不是想写 `landed vault list`？」。

**处理**：按 `why` 改，或查看这条命令的帮助，例如：

```bash
uv run landed vault list --help
```

---

## Obsidian 显示不对

下面这些都在 Obsidian 的「设置」里改。改完回到 `00_Dashboard/🎯 求职总控台.md` 看效果。

### 总控台显示的是代码块，不是表格

**原因**：Dataview 没有安装或没有启用，或者没有打开 JavaScript 查询。

**处理**：

1. 「设置 → 第三方插件」：关闭「受限模式」。
2. 「浏览」：搜索并安装、启用 **Dataview**、**Kanban**、**Tasks**。
3. 「设置 → Dataview」：打开 **Enable JavaScript Queries**。

### 状态徽章、KPI 卡片没有颜色和样式

**原因**：CSS 代码片段 `landed` 被关掉了（示例 vault 默认已打开），或者 `vault/.obsidian/snippets/landed.css` 不见了。

**处理**：「设置 → 外观 → CSS 代码片段」，打开 `landed`；列表里没有它时，从 `vault_template/.obsidian/snippets/` 复制回来。
浅色、深色主题都适用。
总控台和晨报顶部的属性（Properties）区块也是这个片段隐藏的。

### 标题显示了两遍

**原因**：Obsidian 的「显示行内标题」会在笔记顶部再显示一次文件名。

**处理**：「设置 → 外观」，关闭「显示行内标题」（Show inline title）。

### 投递进度看板是一个普通列表

**原因**：Kanban 插件没有安装或没有启用。注意：Kanban 插件的维护方已经从原作者转到 community-archive。

**处理**：在「第三方插件 → 浏览」里安装并启用 Kanban，然后重新打开 `00_Dashboard/📋 投递进度看板.md`。

### 拖动看板卡片后，卡片又回到原来的列

**原因**：这是设计如此。看板是从岗位笔记生成的只读视图，状态只写在岗位笔记的 frontmatter 里。

**处理**：用命令改状态，看板会自动刷新：

```bash
uv run landed vault set-status <job_id> <状态>
```

想手动刷新看板：`uv run landed vault board`。

### 「今日待办」「待人工确认」是空的，或者勾选没有效果

**原因**：Tasks 插件没有启用；或者你在编辑视图（Live Preview）里勾选了 callout 里的任务，
这时 Tasks 不会补上完成日期。

**处理**：启用 Tasks；在总控台的查询结果里勾选，或者切换到阅读视图再勾选。

### Excel 或看板没有更新

**原因**：它们是派生文件，只在命令运行后刷新（`vault new-job`、`vault set-status` 会自动刷新看板）。

**处理**：

```bash
uv run landed export excel
uv run landed vault board
```

不要手动改 `tracker.xlsx` 或看板：下次生成时会被覆盖。

---

## 简历 `/tailor`

### 事实审计没有通过（`fact_audit_failed`，退出码 4）

**原因**：草稿里有母版简历里没有的内容，例如数字、日期、公司、职位或工具。审计会拦下这些内容，这时不会生成 PDF。

**处理**：`/tailor` 会自己按列出的每一处改写或删除，最多 3 轮。手动处理时：

```bash
uv run landed resume audit vault/.landed/tailored/<job_id>.json
```

按列出的每一处（编号、问题、位置、说明、引用的事实），从引用的事实改写，或者删掉这一行。容易漏看的几种：

- 点名某家公司、项目或学校的 Summary 句子，只能用这个条目自己的事实（「跨条目引用」）。两家公司的成绩要分开写，或者不点名。
- 「a decade」「half」也是数字，要和事实一致。
- 事实里是不带限定词的数字时，`under` / `less than` / `more than` / `at least` / `18,000+` / `18,000-plus` 会被拦下；
  `over`、`up to`、`~`、`nearly` 只是 `!` 提示，不挡 PDF。完整的表见 [USER_GUIDE §6.3](USER_GUIDE.md#63-挑岗位定制简历tailor-job_id)。

如果缺的是你**真实做过**的事，先把它写进
`vault/01_Profile_Base/Master_Resume.md`（只有你能改这个文件，Agent 不能），再重跑 `/tailor`。

### PDF 超过一页

**原因**：内容太多。`resume build` 默认 `--fit`：先收紧版式，再依次省略优先级 3、2 的要点（优先级 1 永远保留），
每一步都在「调整」行里写明，例如「版式收紧：标准 → 稍紧」「省略了 Contoso Cloud 的一条要点（优先级 3，来源 exp.contoso.2020.5）」。
仍然放不下时，第一行是「! 简历已生成，但超过一页」，下面给出修复方法。

**处理**：让 `/tailor` 缩短最长的几条要点后重新生成，或者换信息密度更高的模板：

```bash
uv run landed resume build vault/.landed/tailored/<job_id>.json --job <job_id> --template compact_pro
```

### 简历 PDF 生成失败（`render_failed`）

| 提示 | 处理 |
| :--- | :--- |
| 没有可用的 PDF 渲染器 | `uv run playwright install chromium`（最快），或 `brew install pango` |
| WeasyPrint 无法使用 | `brew install pango`，或加 `--renderer chromium` |
| Chromium 渲染器无法使用 | `uv run playwright install chromium` |
| 未知的简历模板 | `uv run landed resume templates` 查看模板名，或去掉 `--template` |
| 模板文件缺失 | `uv sync --all-extras` |
| 这个岗位还没有定制简历 PDF（`resume ats`） | 先运行 `/tailor <job_id>`，或用 `--pdf` 指定 |
| 找不到要预览的 PDF（`resume preview`） | 相对路径从当前目录算起。先运行 `uv run landed resume build --job <job_id> <草稿.json>`，或照它「下一步」里的命令复制 PDF 路径 |
| 生成 PDF 失败 | 加 `--verbose` 看详情；也可以换一个渲染器（`--renderer chromium` / `weasyprint`） |

### 岗位已经投递，提示需要确认（`confirmation_required`，退出码 5）

**原因**：岗位已经是 Applied 或之后的状态，旧简历可能已经发给招聘方了。

**处理**：确认要换新简历时加 `--replace`。旧 PDF 会保留，新文件另存为 `_v2`。

### 找不到母版简历

**原因**：`vault/01_Profile_Base/Master_Resume.md` 不存在（`vault_error`）。

**处理**：运行 `bash scripts/setup.sh`，它会从示例生成这个文件（不覆盖已有文件）；然后按
`Master_Resume.example.md` 的格式写上你的经历，保留 `[id]` 写法。

### 定制简历和岗位对不上（`job_mismatch`）

**原因**：简历 JSON 里的 `job_id` 和 `--job` 指向的岗位不是同一个。

**处理**：检查 `--job`，或为这个岗位重新运行 `/tailor`。

### 输出路径不可用（`path_not_allowed` 退出码 2 · `invalid_output_path` 退出码 1）

**原因**：`resume` 的命令不经确认就能运行，所以只把文件写到给生成文件留的位置：

- 扩展名要和命令一致（`resume facts` 是 `.json`，`build` 是 `.pdf`，`preview` 是 `.png`），否则 `invalid_output_path`。
- `resume build` / `resume preview` 的 `--out` 只能在 `vault/99_Attachments/Resumes/` 或 `vault/.landed/` 里；
  `vault/.landed/apply/`、`vault/.landed/intel/`、`99_Attachments/Receipts/` 不行；`01_Profile_Base/` 永远不行（`vault_error`）。
- `resume facts` 的 `--out` 只能在 `vault/.landed/resume/` 里，或是 `vault/.landed/facts*.json`（例如 `vault/.landed/facts.json`）。
- 预览 vault 外的 PDF 时默认位置（PDF 旁边）也在允许的目录之外，所以要用 `--out` 指定。

错误里会写明允许的位置，并给一个例子：

```text
✗ 输出路径不可用
  发生了什么  输出文件只能放在 vault/99_Attachments/Resumes/ 或 vault/.landed/ 里：old_resume.png
  …
  下一步      默认位置在输入文件旁边，不在 vault/99_Attachments/Resumes/ 或 vault/.landed/ 里：用
              `--out vault/.landed/x.png` 指定输出位置。
```

**处理**：去掉 `--out` 用默认位置，或按 `fix` 换到允许的目录，例如：

```bash
uv run landed resume preview ~/Downloads/old_resume.pdf --out vault/.landed/old_resume.png
```

---

## 岗位雷达 `/scout`

### 「缺少求职偏好」（`vault_error`）

**原因**：`vault/01_Profile_Base/Job_Preferences.md` 不存在。`scripts/setup.sh` 不会替你生成它，因为搜索条件只能由你来定。

**处理**：从示例复制一份（`-n` 不会覆盖已有文件），在 Obsidian 里改成你自己的关键词和城市：

```bash
cp -n vault/01_Profile_Base/Job_Preferences.example.md vault/01_Profile_Base/Job_Preferences.md
```

然后先试运行：

```bash
uv run landed scout run --dry-run
```

注意：`--dry-run` 不评分、不写笔记，但**仍会访问招聘网站**。

### 「求职偏好还是示例内容」（`example_preferences`）

**原因**：`Job_Preferences.md` 仍用示例的关键词和城市（虚构候选人）。为了不抓取别人要的岗位，`/scout` 不会抓取，
晨报的岗位雷达这一步显示为 `!`「已跳过」，其他步骤照常运行。用 `--fixture` 的离线演示不受影响。

**处理**：在 Obsidian 里打开 `01_Profile_Base/Job_Preferences.md`，把关键词和城市换成你自己的，再运行
`uv run landed doctor` 确认「求职偏好」一行不再是 `!`。

### `Job_Preferences.md` 写错了（`schema_invalid`，退出码 4）

**原因**：YAML 格式不对（冒号、引号、缩进、括号），或字段值不符合要求。

**处理**：按错误里列出的每一处修改。值里含有 `: ` 或 `#` 时要加双引号。frontmatter 第一行必须是
`type: job_preferences`。改好后运行 `uv run landed scout run --dry-run` 检查。

### 所有站点都抓取失败（`external_service`）

**原因**：招聘网站限流或要求验证。一个站点失败不会影响其他站点；全部失败才会报这个错。

**处理**：

- 稍后再试。
- 在 `Job_Preferences.md` 里减少 `search.sites` 或 `results_per_search`，必要时配置 `search.proxies`。
- 只想试一遍流程：用录制数据离线运行。

  ```bash
  uv run landed scout run --dry-run --fixture tests/fixtures/scout/jobspy_rows.json
  ```

### 搜索参数无效（`config_error`）

**原因**：jobspy 不接受某个搜索参数，例如 `search.country_indeed`、`hours_old`、`sites`。

**处理**：改 `Job_Preferences.md` 里对应的字段，然后运行 `uv run landed scout run --dry-run`。

### 选了 `--backend openai`，但没有 OpenAI Key（`llm_unavailable`）

**处理**：改用 `--backend claude`（或默认的 `auto`），由 Claude 在 `/scout` 里评分，不花 OpenAI 额度；
或者在 `.env` 里填 `OPENAI_API_KEY`。

### 评分包或评分文件有问题

| 错误码 | 原因 | 处理 |
| :--- | :--- | :--- |
| `scores_missing` | 没有指定评分文件 | 加 `--scores <评分文件>` 重新运行 `scout ingest` |
| `file_not_found` | 评分包或岗位文件路径不对 | 用 `scout run` 输出的 `packet_path` / `raw_path`；它们都在 `vault/.landed/scout/` 下 |
| `schema_invalid`（4） | 评分文件格式不对 | `skill` / `visa` / `salary` 写 1–5 的整数，理由写一句话，`strengths` / `gaps` 写字符串列表 |
| `vault_error` | `scout score --out` 指向已有文件或 vault 里不允许的位置 | 换一个新的 `.json` 文件名，或去掉 `--out` |

### 没有新岗位

**原因**：抓到的岗位都被过滤掉了（黑名单、职级、薪资、关键词、远程），或者之前已经处理过。

**处理**：看输出里「过滤掉」一行的分类，调整 `Job_Preferences.md`。已经处理过的岗位不会重复打分。

---

## Gmail 同步 `/sync-gmail`

在 Google Cloud 控制台里的每一步见 [USER_GUIDE 第 5 节「配置凭证」](USER_GUIDE.md)。先运行这条（不联网）：

```bash
uv run landed gmail status
```

| 现象 | 错误码 | 处理 |
| :--- | :--- | :--- |
| 没有找到 Google OAuth 客户端文件 `credentials.json` | `missing_credential` | 按 USER_GUIDE 第 5 节「配置凭证」下载，放进仓库根目录并改名为 `credentials.json`，或设置 `GMAIL_CREDENTIALS_PATH` |
| 文件明明在，却提示找不到 | `missing_credential` | macOS 隐藏了扩展名，文件实际叫 `credentials.json.json`。在终端运行 `ls` 查看后改名 |
| 不是 Desktop app（桌面应用）类型的 OAuth 客户端 | `config_error` | 在 Google Cloud 新建「桌面应用」客户端，下载 JSON 覆盖这个文件 |
| `credentials.json` 不是合法的 JSON，或缺少 client_id / client_secret | `config_error` | 在 Google Cloud 控制台重新下载 OAuth 客户端 JSON |
| 没有找到 Gmail 授权文件 `token.json` | `missing_credential` | 在你自己的终端运行 `uv run landed setup gmail` |
| Gmail 授权已过期或已被撤销 | `missing_credential` | 测试状态的授权 7 天失效。运行 `uv run landed setup gmail` |
| 浏览器提示 access_denied | — | 账号不在测试用户列表：在 OAuth 同意屏幕里把你自己的 Gmail 账号加为测试用户 |
| 等待浏览器授权超时，授权没有完成 | `external_service` | 重新运行 `uv run landed setup gmail`；浏览器打不开时加 `--no-browser` 复制链接 |
| Gmail 拒绝了这次只读请求（403） | `external_service` | 在 Google Cloud 启用 Gmail API，然后运行 `uv run landed setup gmail --force` |
| 刷新 Gmail 授权时连不上 Google | `external_service` | 检查网络后重试 `uv run landed gmail sync` |
| 包含只读以外的 Gmail 权限，已拒绝使用 | `config_error` | 在 <https://myaccount.google.com/permissions> 撤销这个应用，删除 `token.json`，重新授权时只勾选 `gmail.readonly` |
| 授权文件没有记录授权范围 | `missing_credential` | 重新运行 `uv run landed setup gmail`（会覆盖这个文件） |
| 授权文件其他用户也能读取 | `config_error` | 运行 `chmod 600 token.json`，或删除它后重新授权 |
| 无法写入 Gmail 授权文件 | `config_error` | 确认 `token.json` 所在的目录存在并且可写，然后重新运行 `uv run landed setup gmail` |
| 某条查询达到 200 封上限 | — | 用 `--days` 缩短回溯天数，分几次同步 |
| 定时任务里提示不能授权 | `headless_not_allowed` | 授权必须你本人在浏览器里完成。在你自己的终端运行 `uv run landed setup gmail` |
| 定时任务里用了 `--apply-fixture` | `headless_not_allowed` | 示例邮件只能在你自己的终端里写进演示 vault：在自己的终端运行错误「下一步」里给出的同一条命令，例如 `uv run landed gmail sync --fixture tests/fixtures/gmail/messages.json --apply-fixture`（不设置 `LANDED_HEADLESS`） |

### 邮件说状态变了，岗位状态却没变

**原因**：看不准的邮件不会自动改状态，会列在今日晨报「待人工确认」一节的「邮件待确认」里。只有证据充分
（同一个邮件会话、公司自己的域名，或写明公司和岗位的招聘系统）才会改。状态机不允许的变化
（例如岗位还是 Discovered 就收到确认信）也不会写入，同步结果里会有一条 `!` 说明。

**处理**：在晨报里核对这封邮件。确认无误后，按这一项最后的说明运行命令（前面加 `uv run`）：

- 「确认后 `…`」：运行这一条。
- 「岗位现在是「Discovered」，不能直接改成 Applied（Applied 只能从 Tailored 改过来）」这样的说明，后面跟着先补记
  Tailored、再改成 Applied 的命令：按顺序运行。给出的命令都能通过状态检查。
- 「状态不用改」或「不能再改成 …（状态检查不允许）」：不用运行任何命令。

命令里还有 `<状态>`、`'<job_id>'`、`<投递那天>` 这样的占位符时，先换成实际的值：原样粘贴时它不会运行。
「规则冲突」的邮件不附命令，原因里写着两种读法对应的状态，你确认是哪一种后自己运行 `uv run landed vault set-status`。
同一封邮件里既有明确的电话面试邀请（phone screen、phone interview、screening call）、又有拒信或 Offer 的说法时，也是规则冲突；
拒信只是提到或引用之前的电话面试时，照常改成 Rejected。

### 收到 Offer，岗位状态没有变成 Offer

**原因**：这是设计如此。`gmail sync` 和 `/sync-gmail` 从不自动把状态改成 Offer（提到 offer 的邮件也可能是在说 Offer 给了别人）：
这种邮件一律列进「邮件待确认」，原因是「看起来和 Offer 有关（也可能是 Offer 给了别人）：Offer 不会自动改状态，请你看过邮件后确认」，
状态不变。同一封邮件里既有 Offer / 恭喜（Congratulations）又有拒绝的内容，或者 Offer 旁边还有明确的电话面试邀请时，
是「规则冲突」，一律不处理。拒信、OA 和面试邀请在规则明确时仍会自动更新。

**处理**：在晨报里看过这封邮件、确认是给你的 Offer 后，按这一项最后的说明运行命令，前面加 `uv run`。岗位已经是 Onsite 时
只有一条，例如：

```bash
uv run landed vault set-status --date 2026-12-19 fabrikam-ai-senior-software-engineer-ml-platform-20261208 Offer
```

只有 Onsite（或 Ghosted）能直接改成 Offer。岗位还停在 Applied、OA 或 Screen 时，这一项先让你补记终面：

```text
岗位现在是「Screen」，不能直接改成 Offer（Offer 只能从 Onsite 或 Ghosted 改过来）：确认后先运行 `landed vault set-status fabrikam-ai-senior-software-engineer-ml-platform-20261208 Onsite --date <面试那天>` 补记 Onsite，再运行 `landed vault set-status --date 2026-12-19 fabrikam-ai-senior-software-engineer-ml-platform-20261208 Offer`
```

把 `<面试那天>` 换成终面那天，先运行第一条（例如
`uv run landed vault set-status fabrikam-ai-senior-software-engineer-ml-platform-20261208 Onsite --date 2026-12-17`），
再运行第二条。`--date` 是收到邮件的那一天。同一家公司有几个岗位、看不出是哪一个时，命令里是 `'<job_id>'`，换成对的那个
岗位的 `job_id`；哪个候选要先补记 Onsite，这一项会单独写出它的补记命令。

---

## 面试准备 `/prep`

### 没有搜索服务的 API Key（`missing_credential`）

**处理**：在 Claude Code 里运行 `/prep <job_id>`：它用 WebSearch 找网址，不需要 Key；找到的网址会先给你看，
你同意后才抓取。想用 Tavily 或 Exa，把 `TAVILY_API_KEY` 或 `EXA_API_KEY` 写进你的密钥文件（不要贴进聊天）。

### 网页都没有抓取成功（`fetch_failed`）

**处理**：检查网络后重试。网站拒绝抓取时，`/prep` 可以用 WebFetch 读取（这样的来源会标为「没有抓取记录」，
不计入多源印证），更推荐让你批准 `intel fetch <url>` 单独抓取。

### 结果文件不能直接用来抓取（`untrusted_results`，退出码 4）

**原因**：`intel fetch --from` 只接受 `intel search` 联网写出、之后没被改过的结果文件。

**处理**：重新运行 `intel search`，把它输出的 `results_path` 交给 `--from`。不要自己写或改结果文件。

### 公司对不上（`company_mismatch`，退出码 4）

**原因**：情报汇总（或录制的搜索结果）写的是另一家公司，用错会把别家的面经写进你的手册。

**处理**：检查汇总 JSON 里的 `company`。确认没问题后，才加 `--force` 重新运行（手册顶部会注明）。

### 会替换 Claude 整理的手册（`curated_prep_exists`，退出码 5）

**原因**：现有的备战手册是用 `/prep` 里 Claude 写的汇总生成的；`prep run` 的离线启发式汇总质量更低。

**处理**：想更新情报就在 Claude Code 里运行 `/prep <job_id>`。确定要替换才加 `--force`（原手册会先备份）。

### crawl4ai 版本不对（`unsupported_crawler`）

**处理**：`uv sync --extra intel`，安装锁定的 crawl4ai 版本后重试。

### 录制数据相关的错误（退出码 2）

| 错误码 | 原因 | 处理 |
| :--- | :--- | :--- |
| `fixture_without_pages` | `--fixture` 旁边没有录制的网页 `pages/index.json` | 加 `--fixture-dir <目录>`；要联网就去掉 `--fixture` |
| `fixture_in_vault` | 录制网页放在 vault 里 | 把目录移到 vault 外 |
| `fixture_in_headless` | 定时任务里用了录制数据 | 去掉这些选项；离线试跑请在你自己的终端里运行 |

录制数据只用于离线演示。真实的 `/prep` 不需要它们。

---

## 辅助投递 `/apply`

### 求职 Chrome 没有打开，或连不上

**现象**：`apply preflight` 的 Chrome 一项没通过；或者 `external_service`「连不上求职专用 Chrome」。

**处理**：

```bash
uv run landed chrome launch
```

然后**你自己**在这个 Chrome 窗口里登录招聘网站，再重新运行 `/apply <job_id>`。

| 提示 | 错误码 | 处理 |
| :--- | :--- | :--- |
| 端口 9222 已经被别的程序占用 | `config_error` | 查看占用者：`lsof -nP -iTCP:9222`，关掉它；或在 `.env` 里换 `CHROME_CDP_PORT` |
| 端口 9222 上的浏览器不是求职 Chrome（拒绝使用这个浏览器） | `config_error` | 关闭那个浏览器（或那个程序），再运行 `uv run landed chrome launch`；也可以在 `.env` 里换 `CHROME_CDP_PORT` |
| 占用端口 9222 的程序无法确认是求职 Chrome（拒绝使用这个浏览器） | `config_error` | 看不到占用端口的进程：可能是别的用户的程序，或系统没有 `lsof`。关闭它（`lsof -nP -iTCP:9222` 查看），或换 `CHROME_CDP_PORT`；Linux 上先安装 lsof |
| 拒绝连接这个调试端口上的程序（拒绝连接非本机的 Chrome） | `config_error` | 关闭占用这个端口的程序，再运行 `uv run landed chrome launch` |
| 不能用日常 Chrome 的用户目录做求职浏览器 | `config_error` | 在 `.env` 里把 `CHROME_PROFILE_DIR` 设为 `~/.landed-agent-chrome-profile` |
| Chrome 调试端口只能是本机地址（127.0.0.1） | `config_error` | 用 `uv run landed chrome launch` 启动；只在 `.env` 里改 `CHROME_CDP_PORT` |
| 没有找到 Google Chrome | `config_error` | 安装 Google Chrome 后重试 |
| Chrome 在 N 秒内没有打开调试端口 | `external_service` | 关掉这个求职 Chrome 的所有窗口后重试，或运行 `bash scripts/launch_chrome.sh --print` 手动启动 |
| 没有安装 Playwright | `config_error` | `uv sync --extra apply` |

只有确认是求职 Chrome（按占用端口的进程和它的用户目录判断）才会被使用。`uv run landed chrome status` 的 JSON 里
`ours` 是 `true` 才算确认；`false` 是别的浏览器，`null` 是无法确认。

### 投递前检查没有通过（`preflight_failed`）

**处理**：按每一项的「修复」处理。最常见的几项：

- 没有定制简历，或简历没通过审计：先运行 `/tailor <job_id>`。
- 已经投递过：不会重复投递。用 `uv run landed vault show <job_id>` 查看记录。
- 上次的提交没有确认：见下面「点了提交，但没看到确认页面」。
- 找不到申请资料：把 `vault_template/01_Profile_Base/Applicant_Profile.example.json` 复制为
  `vault/01_Profile_Base/Applicant_Profile.json`，换成你自己的信息（`first_name`、`last_name`、`email` 必填）。

### 填好了表单，但不能提交

**`review_required`（退出码 5）是正常结果**：assist 模式下表单填好后一定停下来等你决定。

| 情况 | 错误码 | 处理 |
| :--- | :--- | :--- |
| 「需要你先在 Chrome 里处理：…」 | `review_required` | 验证码、登录、注册、同意框、空的必填项只能你处理。在 Chrome 窗口里处理好后，重新运行 `apply start` |
| 申请资料还是示例数据 | `profile_example` | 把 `vault/01_Profile_Base/Applicant_Profile.json` 换成你自己的姓名、邮箱和电话，再运行 `apply start` |
| 一次性确认码不对、已用过或已过期 | `nonce_invalid` · `nonce_used` · `nonce_expired` | 确认码只能用一次，30 分钟过期。重新运行 `apply start`，看过新的核对清单再提交 |
| 还没有核对清单 | `no_review_packet` | 先运行 `apply start` |
| 找不到你确认过的标签页 / 标签页换了页面 | `page_not_found` · `page_changed` | 重新运行 `apply start`，看过新的核对清单再提交 |
| 页面上没有找到最终的提交按钮 | `no_submit_button` | 多步表单还没到最后一步：在 Chrome 里点到最后一步，再运行 `apply start`。如果你已经在浏览器里手动提交了，收到确认邮件后运行 `/sync-gmail` |
| 这个岗位已经投递过 | `already_applied` | 不会重复投递 |
| 没有确认是求职 Chrome，没有提交 | `chrome_not_confirmed` | 求职 Chrome 关了：`uv run landed chrome launch`；端口上是别的程序：关掉它。然后重新运行 `apply start`（这个确认码已经用过） |
| 自动模式没有开启 / 这次不能自动提交 | `auto_not_enabled` · `auto_not_ready` | 运行 `apply start`，看完核对清单后由你决定是否提交 |
| 这个填表引擎暂不可用 | `config_error` | browser-use 在 v1.0 停用。在 `.env` 里写 `APPLY_ENGINE=playwright`；复杂表单请在 Chrome 里手动填好再运行 `apply start` |
| 无效的设置：APPLY_MODE | `config_error` | 在 `.env` 里把 `APPLY_MODE` 设为 `assist` |

### 提示「APPLY_MODE=auto 已忽略（按 assist 处理）：…」

**原因**：自动模式只认你自己写在仓库根目录 `.env` 里的 `APPLY_MODE=auto`，而且要从源码目录（`git clone` 下来的仓库）运行。
下面这些情况一律按 assist 处理，冒号后面写着是哪一种：

- 用 `uv tool install` 或 wheel 安装（「不是从源码目录运行」）；
- 在命令前写了 `APPLY_MODE=auto`，或用 `uv run --env-file …` 传入（「它来自命令的环境变量」）；
- `LANDED_ENV_FILE` 指向别的文件，或 `LANDED_HOME` 换了项目目录；
- 仓库根目录的 `.env` 不存在、是链接、有硬链接、不是普通文件，或放在 vault 里；
- `.env` 里没有写 `APPLY_MODE=auto`。

**处理**：这只是提醒，辅助模式照常工作，最终提交由你决定。`/apply` 本来就只用辅助模式。

### 「这个岗位正在处理」（`apply_busy`）

**原因**：同一个岗位的另一个 `apply start` / `submit` / `abort` / `resolve` 还在运行。同时运行可能重复投递，
或覆盖刚记下的提交结果，所以这次什么都没有做。

**处理**：等另一个命令结束后再运行；查看当前状态：

```bash
uv run landed --json apply preflight <job_id>
```

### 投递工作目录不能用（`apply_dir_unsafe` · `apply_lock_failed`）

**原因**：`vault/.landed/apply/<job_id>/` 是一个链接或不是普通文件夹（`apply_dir_unsafe`），或者里面的锁文件 `.lock`
没能锁上（`apply_lock_failed`，例如磁盘不支持文件锁、不可写）。什么都没有做。

**处理**：按错误里的「下一步」处理：删除那个链接（或换成普通文件夹），或删除 `.lock`（它只是一个空的锁文件），
确认 vault 所在的磁盘可以写入后重试。

### 点了提交，但没看到确认页面（`submit_unconfirmed`，退出码 5）

**原因**：提交按钮已经点了（或者提交过程被 Ctrl+C、关闭终端、超时打断），但没有看到招聘方的确认页面。
申请**可能已经送达**，所以不会记成 Applied，也不能放弃或重新提交。

**处理**：

1. 到你的邮箱或招聘网站确认这份申请有没有送达。
2. 告诉 Claude 结果，或者自己运行对应的一条：

   ```bash
   uv run landed apply resolve <job_id> --submitted
   ```

   ```bash
   uv run landed apply resolve <job_id> --not-submitted
   ```

不确定时什么都不要做，确认后再运行。不要再提交一次：那样可能投两次。

### 投递进度文件已损坏（`apply_state_corrupt`）

**原因**：保存的投递进度读不出来，不知道上次有没有点下提交。

**处理**：和「点了提交，但没看到确认页面」一样：先确认，再运行 `apply resolve … --submitted` 或 `--not-submitted`。

### 「结果已经记下，但损坏的投递进度没能移走」（`apply_state_not_cleared`）

**原因**：`apply resolve` 已经记下你说的结果，但损坏的进度文件没能移走。

**处理**：确认 `vault/.landed/apply/<job_id>/` 可以写入后，再运行同一条 `apply resolve` 命令。

### 投递流程状态不对（`invalid_apply_state`）

**处理**：重新运行 `apply start` 开始新的一轮。

### 已经提交（`already_submitted`，退出码 5）

**原因**：确认页面已经出现过，这份申请已经提交。

**处理**：不会再提交。如果岗位仍是 Tailored，运行 `uv run landed apply resolve <job_id> --submitted` 补上记录。

---

## 晨报、通知与定时任务

### 晨报里有失败的步骤

**原因**：`brief run` 某一步失败时会记下来，后面的步骤照常运行。缺少 Gmail 授权或搜索 Key 时，那一步显示为「跳过」并附上修复方法。

**处理**：按晨报「运行记录」里每一步的修复方法处理。需要更多细节时：

```bash
uv run landed --verbose brief run --skip-gmail --skip-scout --no-notify
```

- `brief run --dry-run` 不写文件、不推送，但**仍会联网**。完全离线请用 `--skip-gmail --skip-scout --no-notify`。
- vault 里有 `Job_Preferences.md` 时，不加 `--skip-scout` 就会抓取招聘网站。
- 晨报里「昨日 LLM 花费」显示未知：本地花费账本读不出来（见 [vault、数据库与配置](#vault数据库与配置)）。

### 没有收到通知

| 情况 | 错误码 | 处理 |
| :--- | :--- | :--- |
| 没有可以测试的通知渠道 | `notify_no_channels` | 在 `.env` 里设置 `NOTIFY_CHANNELS=macos`（可加 `slack,feishu,discord,telegram`） |
| 有渠道没发出 | `notify_failed` | 按 `details.results` 里每个渠道的修复方法处理，然后重新测试 |

```bash
uv run landed notify test --channel macos
```

`notify test` 会发出一条真实的测试消息（不含求职数据）。Webhook 地址是密钥，不会被打印。

### 定时晨报没有运行

**先看状态**：

```bash
uv run landed schedule status
```

**再看日志**：`logs/daily/<日期>.log`（只有你能读，已脱敏）。

| 情况 | 错误码 / 退出码 | 处理 |
| :--- | :--- | :--- |
| 未安装 | — | `uv run landed schedule install --time 08:00` |
| 配置文件被改过，或仓库搬了位置 | `schedule status` 的 `problem` | 在新的仓库根目录重新运行 `uv run landed schedule install` |
| 这台电脑上没有 launchd | `launchd_unavailable` | 不是 macOS：运行 `crontab -e`，粘贴 `scripts/launchd/crontab.example` 里的那一行，把 `__REPO__` 换成仓库的绝对路径 |
| launchctl 无法安装或卸载 | `launchctl_failed` | 先运行 `launchctl bootout gui/$(id -u)/com.landedagent.daily`，再重新安装或卸载 |
| 无法写入定时任务的配置文件 | `schedule_write_failed` | 确认 `~/Library/LaunchAgents` 属于你并且可写：`ls -ld ~/Library/LaunchAgents` |
| 找不到 `scripts/run_daily.sh` | `schedule_script_missing` | 在仓库根目录里运行 `uv run landed schedule install` |
| 无法生成定时任务的配置文件 | `schedule_template_invalid` | 用仓库里的原版恢复 `scripts/launchd/com.landedagent.daily.plist.example`，再重新安装 |
| 时间格式不对 | `invalid_time`（2） | 写成 24 小时制 `HH:MM`，例如 `--time 08:00` |
| 日志里退出码 127 | — | 定时任务找不到 `claude`。确认 Claude Code 已安装并登录；`uv run landed doctor` 的「Claude Code」一项应为 ✓ |
| 日志里退出码 124 | — | 超时（默认 30 分钟）。网络慢时可以先手动跑一次看看卡在哪一步 |
| 日志里写着另一个运行持有锁 | 退出码 0 | 上一次还没结束，这次自动跳过，不需要处理 |

想先看定时任务会执行什么（不联网、不运行 Claude）：

```bash
bash scripts/run_daily.sh --dry-run
```

真正手动跑一次就去掉 `--dry-run`。它会联网（Gmail 只读、招聘网站），但不会投递。

### 晨报日期差一天，或提示时区不一致

**原因**：「今天」、晨报日期和 `--date` 的检查都按 `LANDED_TIMEZONE` 算，没设置时用系统时区。`landed doctor` 在两种情况下
显示一行「! 时区」：

- 设置了 `LANDED_TIMEZONE`，但和系统时区不同：「晨报日期按 LANDED_TIMEZONE（…），系统时区是 …」。
- 没有设置，而本机时区读不准：不是整小时（例如 UTC+05:30）时，暂按最近的整小时算，这一行写明「今天」在午夜前后
  可能差多少分钟；找不到时区名时，暂按当前偏移算，夏令时切换后会差一小时。

**处理**：按这一行的修复，在 `.env` 里写上你所在的时区（IANA 名称）。本机时区读不准时，修复里的例子跟着原因走：
不是整小时时是 `Asia/Kolkata`，找不到时区名时是 `America/Los_Angeles`。例如 UTC+05:30 时：

```text
  ! 时区         本机时区（UTC+05:30）不是整小时，暂按 UTC+06:00 计算，「今天」在午夜前后可能
                 差 30 分钟
      修复：open -e .env
            加一行 LANDED_TIMEZONE=Asia/Kolkata，换成你的时区
```

例子只是写法示范，要换成你自己的时区，例如 `LANDED_TIMEZONE=America/Los_Angeles`。定时晨报的运行时间按 Mac 的
系统时区算，不受 `LANDED_TIMEZONE` 和终端里的 `TZ` 影响。

在终端里 `export` 过 `LANDED_TIMEZONE` 时，它比 `.env` 优先，要改 shell 配置里的那一行。写错时区名会报 `config_error`「时区设置无效」。

### 无人值守时提示「需要你本人操作」（`headless_not_allowed`，退出码 5）

**原因**：设置了 `LANDED_HEADLESS` 时，投递（`apply` 的各个命令）、`chrome launch`、`setup gmail`、`schedule install/uninstall`
和 `gmail sync --apply-fixture` 都会拒绝运行。这是故意的：这些操作需要你在场。

**处理**：在你自己的终端里运行错误里给出的命令，并且不要设置 `LANDED_HEADLESS`。

---

## vault、数据库与配置

### 找不到 vault 目录（`vault_error`）

**处理**：运行 `bash scripts/setup.sh`（把 `vault_template/` 复制为 `vault/`），或在 `.env` 里改 `LANDED_VAULT_PATH`，
然后查看实际用的路径：

```bash
uv run landed config paths
```

### 笔记格式有问题（`schema_invalid`，退出码 4）

**处理**：

```bash
uv run landed vault validate
```

按每一条的「修复」改笔记。frontmatter 每行一个 `key: value`；值里含有 `: ` 或 `#` 时加双引号。
文件要是 UTF-8 编码。

### 不能把状态改成这个（`invalid_transition`）

**原因**：状态只能按顺序走：Discovered → Tailored → Applied → OA / Screen → Onsite → Offer；
任何进行中的状态都可以改成 Rejected 或 Ghosted。笔记没有被修改。错误的标题是「无法修改「公司 · 岗位」的状态」，
`fix` 列出现在可以改成的状态。

**处理**：如果这些步骤确实发生过，按顺序逐个设置，每一步都会写进时间线：

```bash
uv run landed vault set-status contoso-robotics-backend-engineer-20261219 Tailored
```

只有手动纠错时才用 `--force`：时间线会注明「手动改，跳过了状态检查」。

### 日期还没到（`future_date`，退出码 2）

**原因**：`vault set-status --date` 写了将来的日期。时间线记的是已经发生的事，不能晚于今天（按 `LANDED_TIMEZONE`）。状态没有修改。

**处理**：写实际发生的那一天，或去掉 `--date` 用今天。将来的面试或截止日写进笔记的 `next_deadline`。

### 不能读取 JD 文件（`jd_file_not_allowed` · `jd_file_too_large` · `jd_file_unreadable`）

**原因**：`vault new-job --jd-file` 只读 `vault/.landed/jd/` 里的普通文本或 Markdown 文件，最大 1 MB。
别处的文件可能是私密文件（例如 `~/.ssh` 里的密钥），不会被存进笔记。什么都没有创建。

| 错误码 | 退出码 | 处理 |
| :--- | :-: | :--- |
| `jd_file_not_allowed` | 2 | 把 JD 复制进 `vault/.landed/jd/`（错误里给出了 `mkdir -p … && cp …` 命令），再用 `--jd-file` 传入；也可以不传，之后把 JD 粘贴进笔记 |
| `jd_file_too_large` | 2 | 只保留 JD 正文，另存为小于 1 MB 的文件 |
| `jd_file_unreadable` | 1 | 确认文件存在、可读，并且是 UTF-8 文本 |

### 找不到岗位（`job_not_found`）

**处理**：`uv run landed vault list` 查看全部岗位；用 `--json` 时 `error.details.suggestions` 里有相近的岗位。
笔记必须在 `02_Jobs/` 里。

### 同一个 job_id 有多篇笔记（`vault_error`）

**原因**：手动复制或改过笔记后，两篇笔记写了同一个 `job_id`。（`vault new-job` 遇到重复时会自动给新笔记加 `-2`、`-3` 后缀，不会报错。）

**处理**：保留其中一篇，或者把另一篇的 `job_id` 改成唯一值（例如加 `-2` 后缀），然后运行 `uv run landed vault validate`。

### 无法打开或升级本地数据库（`db_error` · `db_migration_failed`）

**原因**：SQLite 数据库所在的目录不可写，或文件损坏。默认位置是 `vault/.landed/landed.db`。

**处理**：确认目录可写；也可以在 `.env` 里用 `LANDED_DB_PATH` 换一个位置。升级失败时，可以**先备份**再删除这个
数据库文件，下次运行会自动重建。注意：重建后会丢失「已看过的岗位」、状态历史和 LLM 花费记录，之前处理过的岗位
可能被重新打分。岗位笔记本身不受影响。

### 状态已写进笔记，但状态历史没记上（`status_history_failed`）

**原因**：笔记已经正确更新，只是本地数据库写入失败。

**处理**：不需要重试。检查 `LANDED_DB_PATH` 指向的数据库是否存在并且可写；状态历史只用于统计。

### `.env` 里的设置无法解析（`config_error`）

**处理**：参照 `.env.example` 修改错误里列出的每一项，然后检查：

```bash
uv run landed config show
```

`LANDED_TIMEZONE` 不写时用系统时区；要写就写有效的 IANA 时区名，例如 `America/New_York`、`Asia/Shanghai`。
密钥文件放在仓库外时，用 `LANDED_ENV_FILE=<文件> uv run landed …` 交给 CLI，文件名以 `.env` 结尾。

### 备份失败（`backup_failed`）

**原因**：重新生成备战手册、看板或晨报前，需要先备份你改过的旧文件，但备份没有写成功，所以没有覆盖。

**处理**：稍后重试；确认 vault 所在的磁盘可写、空间充足。

---

## LLM 预算与 OpenAI

### 今日 LLM 预算不足，请求未发送（`budget_exceeded`，退出码 3）

**原因**：今天的花费加上这次调用的最坏估算会超过 `LLM_DAILY_BUDGET_USD`（默认 $2.00）。请求没有发出，也没有扣费。

**处理**（任选一种）：

- 等到明天本地时间 00:00，预算自动恢复。
- 在 `.env` 里调高 `LLM_DAILY_BUDGET_USD` 后重跑。
- 改用不花 OpenAI 额度的方式，例如 `/scout --backend claude`。

大多数命令不会因为预算失败：`/scout` 把剩下的岗位放进 Claude 评分包，Gmail 改用本机规则，投递草稿改用母版简历原句。
查看花费：

```bash
uv run landed llm budget
```

另外建议在 OpenAI 控制台给项目设置用量上限，步骤见 [USER_GUIDE 第 5 节「配置凭证」](USER_GUIDE.md)。

### OpenAI 暂不可用（`llm_unavailable`）

**处理**：在 `.env` 里填 `OPENAI_API_KEY`，或改用 `--backend claude`。提示没有安装 OpenAI SDK 时运行 `uv sync --extra llm`。

### OpenAI 请求失败或返回的结果不对（`external_service`）

**原因**：网络、限流，或模型没有按要求返回结构化结果。可能产生的花费已经按估算记账。

**处理**：重试一次；反复出现时，换一个模型（`.env` 的 `OPENAI_MODEL_CHEAP`）。

---

## 错误码速查

按字母排序。退出码见[怎么读错误信息](#怎么读错误信息)。

| 错误码 | 退出码 | 意思 | 怎么修 |
| :--- | :-: | :--- | :--- |
| `already_applied` | 5 | 岗位已经投递过（或状态不是 Tailored），没有提交 | 不会重复投递；`landed vault show <job_id>` 查看记录 |
| `already_submitted` | 5 | 这份申请已经提交，不能放弃或重来 | 岗位仍是 Tailored 时运行 `apply resolve <job_id> --submitted` 补记录 |
| `apply_busy` | 1 | 这个岗位的另一个 apply 命令还在运行，这次什么都没做 | 等它结束；`landed --json apply preflight <job_id>` 查看状态 |
| `apply_dir_unsafe` | 1 | 投递工作目录是链接或不是普通文件夹，什么都没做 | 删除它（或换成普通文件夹）后重试 |
| `apply_lock_failed` | 1 | 无法锁定这个岗位的投递进度，什么都没做 | 删除 `.lock`（空的锁文件），或确认磁盘可写、支持文件锁后重试 |
| `apply_state_corrupt` | 1 | 投递进度文件损坏，不知道是否点过提交 | 到邮箱或招聘网站确认，再运行 `apply resolve … --submitted` 或 `--not-submitted` |
| `apply_state_not_cleared` | 1 | 结果已经记下，但损坏的投递进度没能移走 | 确认文件夹可写后，再运行同一条 `apply resolve` |
| `auto_not_enabled` | 5 | 自动模式没有开启，没有自动提交 | 运行 `apply start`，在核对清单里决定是否提交 |
| `auto_not_ready` | 5 | 页面上有要你回答或确认的内容，不能自动提交 | 运行 `apply start`，看完核对清单后由你决定 |
| `backup_failed` | 1 | 重写前没能备份你改过的文件，没有覆盖 | 稍后重试 |
| `budget_exceeded` | 3 | 今日 LLM 预算不够，请求没有发送 | 等到本地 00:00，或调高 `LLM_DAILY_BUDGET_USD`，或改用 Claude 后端 |
| `chrome_not_confirmed` | 5 | 没有确认调试端口上是求职 Chrome，没有提交 | `landed chrome launch`（或关掉占用端口的程序），再重新运行 `apply start` |
| `cli_error` | 1 | 命令行出错，命令没有执行 | 运行 `landed <命令> --help` 查看用法 |
| `company_mismatch` | 4 | 情报汇总或录制结果写的是另一家公司 | 改汇总里的 `company`；确认后才加 `--force` |
| `config_error` | 1 | `.env` 或环境里的某个设置缺失或无效（时区、端口、填表引擎、OAuth 客户端类型、Gmail 权限范围、jobspy 参数等） | 按 `fix` 修改对应设置；`landed config show` 检查 |
| `confirmation_required` | 5 | 需要你确认才能继续（例如岗位已投递时换简历） | 你同意后加 `--replace` 等对应选项 |
| `curated_prep_exists` | 5 | `prep run` 会替换 Claude 整理的备战手册 | 运行 `/prep <job_id>`；确定替换才加 `--force` |
| `db_error` | 1 | 打不开本地数据库 | 确认目录可写；或用 `LANDED_DB_PATH` 换位置 |
| `db_migration_failed` | 1 | 数据库升级失败，数据库保持原样 | 先备份再删除数据库文件（位置见 `landed config paths`），下次自动重建 |
| `doctor_failed` | 1 | 自检有 ✗ 项 | 先运行 `fix` 里的命令，再运行 `uv run landed doctor` |
| `example_preferences` | 1 | `Job_Preferences.md` 还是示例的关键词和城市，没有抓取 | 在 Obsidian 里换成你自己的关键词和城市，再运行 `landed doctor` |
| `external_service` | 1 | 第三方服务出错：招聘网站、Gmail、OpenAI、搜索服务、Chrome 或招聘网页 | 按 `fix`：多数是检查网络后重试 |
| `fact_audit_failed` | 4 | 简历里有内容追溯不到母版简历，没有生成 PDF | 逐条改写或删除，再运行 `landed resume audit` |
| `fetch_failed` | 1 | 网页都没有抓取成功 | 检查网络后重试；或让你批准 `intel fetch <url>` |
| `file_not_found` | 1 或 4 | 找不到指定的文件（定制简历、评分包、岗位文件、邮件 JSON、情报汇总、搜索结果） | 检查路径；照抄上一步命令输出的路径。情报汇总和搜索结果文件为退出码 4 |
| `fixture_in_headless` | 2 | 无人值守时用了录制数据 | 去掉 `--fixture` / `--fixture-dir` / `--offline` |
| `fixture_in_vault` | 2 | 录制的网页放在 vault 里 | 把目录移到 vault 外 |
| `fixture_invalid` | 4 | 离线网页目录里没有可用的 `index.json` | 放一个 `index.json`：`{"pages": {"https://…": "page.md"}}` |
| `fixture_without_pages` | 2 | `--fixture` 旁边没有录制的网页 | 加 `--fixture-dir <目录>`，或去掉 `--fixture` |
| `future_date` | 2 | `vault set-status --date` 是将来的日期，状态没有修改 | 写实际发生的那一天，或去掉 `--date` |
| `headless_not_allowed` | 5 | 无人值守时不能做这件事（投递、启动 Chrome、Gmail 授权、安装定时任务、`--apply-fixture`） | 在你自己的终端运行，不设置 `LANDED_HEADLESS` |
| `invalid_apply_state` | 1 | 投递流程的状态顺序不对 | 重新运行 `apply start` |
| `invalid_company` | 2 | 公司名为空（去掉非法字符后什么都没剩） | 写公司的正式名称，例如 `--company "Fabrikam AI"` |
| `invalid_date` | 2 | `--date` 格式不对 | 写成 `YYYY-MM-DD`，例如 `--date 2026-12-22` |
| `invalid_output_path` | 1 | 输出文件的扩展名不对 | 换一个以要求的扩展名结尾的文件名，或去掉 `--out` |
| `invalid_stage` | 2 | 面试阶段不对（汇总里的阶段不对时为 4） | 用 `OA`、`Screen` 或 `Onsite` |
| `invalid_time` | 2 | `--time` 不是有效的时间 | 例如 `--time 08:00` |
| `invalid_transition` | 1 | 不合法的状态跳转（或不存在的状态），笔记没有修改 | 按顺序逐个设置；手动纠错才用 `--force` |
| `jd_file_not_allowed` | 2 | `--jd-file` 不在 `vault/.landed/jd/` 里，什么都没有创建 | 把 JD 复制进 `vault/.landed/jd/` 再传入，或不传 `--jd-file` |
| `jd_file_too_large` | 2 | `--jd-file` 超过 1 MB | 只保留 JD 正文 |
| `jd_file_unreadable` | 1 | 读不了 `--jd-file` | 确认文件存在、可读、是 UTF-8 文本 |
| `job_mismatch` | 1 | 定制简历的 `job_id` 和 `--job` 对不上 | 检查 `--job`，或重新运行 `/tailor` |
| `job_not_found` | 1 | 找不到这个岗位 | `landed vault list` 查看全部 `job_id` |
| `launchctl_failed` | 1 | launchctl 无法安装或卸载定时晨报 | `launchctl bootout gui/$(id -u)/com.landedagent.daily`，再重试 |
| `launchd_unavailable` | 1 | 这台电脑上没有 launchd | 改用 `scripts/launchd/crontab.example` |
| `live_results_exist` | 5 | 录制结果不能覆盖联网搜索的结果 | 去掉 `--out`，或换一个新文件名 |
| `llm_unavailable` | 1 | 没有 OpenAI Key 或 SDK | 填 `OPENAI_API_KEY`，或改用 `--backend claude` |
| `missing_credential` | 1 | 缺少凭证：Gmail 的 `credentials.json` / `token.json`（或授权过期），或搜索 Key | Gmail：`uv run landed setup gmail`；搜索：用 `/prep` 或把 Key 写进密钥文件 |
| `missing_dependency` | 1 | 没有安装可选依赖 | `uv sync --all-extras`（或只装对应的 `--extra`） |
| `no_review_packet` | 5 | 还没有核对清单，没有提交 | 先运行 `apply start` |
| `no_submit_button` | 5 | 页面上没有最终的提交按钮，没有提交 | 在 Chrome 里点到最后一步，再运行 `apply start` |
| `no_urls` | 2 | 没有要抓取的网址 | `intel fetch <url>…` 或 `intel fetch --from <results.json>` |
| `nonce_expired` | 5 | 一次性确认码已过期（30 分钟），没有提交 | 重新运行 `apply start` |
| `nonce_invalid` | 5 | 一次性确认码不对，没有提交 | 用最新一轮 `apply start` 给出的确认码 |
| `nonce_used` | 5 | 一次性确认码已经用过，没有提交 | 重新运行 `apply start` |
| `not_json` | 2 | 选项要求 `.json` 文件 | 改用 `.json` 文件 |
| `notify_failed` | 1 | 有通知渠道没发出 | 按 `details.results` 里每个渠道的修复方法处理 |
| `notify_no_channels` | 1 | 通知已关闭，没有可测试的渠道 | 设置 `NOTIFY_CHANNELS=macos`，或加 `--channel macos` |
| `page_changed` | 5 | 你确认之后标签页换了页面，没有提交 | 重新运行 `apply start` |
| `page_not_found` | 5 | 找不到你确认过的标签页，没有提交 | 重新运行 `apply start` |
| `path_not_allowed` | 2 | 路径不在允许的目录里（例如 `--summary` 必须在 `vault/.landed/`；`resume build` / `preview` 的 `--out` 只能在 `99_Attachments/Resumes/` 或 `.landed/`，`resume facts` 的只能在 `.landed/resume/` 或 `.landed/facts*.json`；任何 `--out` 都不能写进 `.landed/apply/`、`.landed/intel/`、`Receipts/`） | 按 `fix` 换到允许的位置，或去掉 `--out` |
| `preflight_failed` | 1 | 投递前检查没有通过 | 按 `error.details.checks` 每一项的 `fix` 处理 |
| `prep_target_missing` | 1 | 没有指定岗位或公司 | 写上 `job_id`，或加 `--company "公司名"` |
| `profile_example` | 5 | 申请资料还是示例数据，没有提交 | 把 `Applicant_Profile.json` 换成你自己的信息 |
| `render_failed` | 1 | 简历 PDF 或预览图生成失败 | 见[简历 PDF 生成失败](#简历-pdf-生成失败render_failed) |
| `review_required` | 5 | 表单已填好，停在提交前（正常结果），或页面要求你先处理某件事 | 看核对清单，决定提交 / 修改 / 放弃 |
| `schedule_script_missing` | 1 | 找不到 `scripts/run_daily.sh` | 在仓库根目录运行 `uv run landed schedule install` |
| `schedule_template_invalid` | 1 | 无法生成定时任务的配置文件 | 恢复 `scripts/launchd/com.landedagent.daily.plist.example` 后重新安装 |
| `schedule_write_failed` | 1 | 无法写入 `~/Library/LaunchAgents` | 确认目录属于你并且可写 |
| `schema_invalid` | 4 | 笔记、求职偏好、评分文件、定制简历或其他 JSON 的格式不对 | 按 `error.details` 列出的字段修改后重跑 |
| `scores_missing` | 1 | 没有指定评分文件 | 加 `--scores <评分文件>` |
| `status_history_failed` | 1 | 笔记已更新，但状态历史没写进数据库 | 不需要重试；检查数据库是否可写 |
| `submit_blocked` | 5 | 现在还不能提交，什么都没点 | 按 `fix` 处理，通常是重新运行 `apply start` |
| `submit_unconfirmed` | 5 | 点了提交但没看到确认页面，可能已经送达 | 到邮箱或招聘网站确认，再运行 `apply resolve` |
| `unexpected_error` | 1 | 程序遇到了意料之外的错误 | 加 `--verbose` 重跑；问题重复出现时提交 issue |
| `unknown_framework` | 2 | 未知的价值观框架 | 用 `amazon_lp` / `google` / `meta` / `generic` |
| `unsupported_crawler` | 1 | crawl4ai 版本不支持拦截子请求，没有抓取 | `uv sync --extra intel` |
| `untrusted_results` | 4 | `--from` 的文件不是 `intel search` 联网写出的原始结果 | 重新运行 `intel search`，用它输出的路径 |
| `urls_with_from` | 2 | `--from` 不能和网址一起用 | 二选一 |
| `usage_error` | 2 | 选项或参数写错了，命令没有执行 | 运行 `landed <命令> --help`；`--json` 写在子命令前面 |
| `vault_error` | 1 | vault 或其中的文件找不到、读不了、写不了，或位置不允许（包括没有 `Master_Resume.md`、`Job_Preferences.md`、`Applicant_Profile.json`） | 按 `fix`：多数是 `cp -n` 复制示例、运行 `bash scripts/setup.sh` 或检查 `LANDED_VAULT_PATH` |

---

## 还是解决不了

1. 再运行一次 `uv run landed doctor`，确认没有 ✗。
2. 加 `--json` 拿到错误码，加 `--verbose` 拿到 traceback。
3. 按 [`.github/ISSUE_TEMPLATE/bug.yml`](../.github/ISSUE_TEMPLATE/bug.yml) 提交问题；体验上的建议用
   [`ux-feedback.yml`](../.github/ISSUE_TEMPLATE/ux-feedback.yml)。

提交前请检查：**不要附上** `.env`、密钥文件、`credentials.json`、`token.json`，也不要附上 `vault/` 里的简历、
岗位笔记或晨报。日志已经脱敏，但发出去之前仍请自己看一遍。
