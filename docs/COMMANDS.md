# Landed Agent 命令参考

> 本文列出每条 Claude Code 斜杠命令和每个 `landed` 子命令：用途、选项、示例、退出码和错误码。
> 选项全部来自 `uv run landed … --help`（v1.0）。出错时怎么办，见 [TROUBLESHOOTING.md](TROUBLESHOOTING.md)。
> 示例输出都来自示例 vault（虚构的求职者和公司），路径换成了 `/Users/user/…`，较长的部分用「…」省略。

## 目录

1. [先看这里](#1-先看这里)
2. [总览：哪些命令联网、要你批准、无人值守时拒绝](#2-总览哪些命令联网要你批准无人值守时拒绝)
3. [斜杠命令](#3-斜杠命令)
4. [自检与配置：doctor · config · llm](#4-自检与配置doctor--config--llm)
5. [岗位笔记与导出：vault · export](#5-岗位笔记与导出vault--export)
6. [简历：resume](#6-简历resume)
7. [岗位雷达：scout](#7-岗位雷达scout)
8. [Gmail：setup gmail · gmail](#8-gmailsetup-gmail--gmail)
9. [面试准备：intel · prep](#9-面试准备intel--prep)
10. [投递：chrome · apply](#10-投递chrome--apply)
11. [晨报、通知与定时任务：brief · notify · schedule](#11-晨报通知与定时任务brief--notify--schedule)

---

## 1. 先看这里

### 怎么运行

在仓库根目录（有 `README.md` 的那一层）运行：

```bash
uv run landed --help
uv run landed vault --help
uv run landed vault list --help
```

全局选项要写在子命令**前面**。写在后面会报 `usage_error`（退出码 2）：

```bash
uv run landed --json vault list
```

| 全局选项 | 作用 |
| :--- | :--- |
| `--json` | 在 stdout 只输出一个 JSON 对象，不带颜色和进度条。Claude Code 的斜杠命令都用这种写法 |
| `--verbose`, `-v` | 显示调试日志和 traceback（日志已脱敏） |
| `--version` | 显示版本号并退出 |
| `--help`, `-h` | 显示帮助并退出 |

> 帮助里尖括号是要你填的值：`<job_id>`、`<状态>`、`<YYYY-MM-DD>`、`<文件>`、`<路径>`；`[必填]` 表示必须写，
> `[默认 …]` 是不写时的值。开关（例如 `--dry-run`、`--force`）后面不加值。
> 状态值和评级不分大小写：`--status OA` 和 `--status oa` 一样。
> 选项写错时报 `usage_error`（退出码 2，标题「命令参数有误」），命令没有执行；拼错的子命令会提示最接近的写法。

### 输出、JSON 与错误字段

默认输出给人看：第一行是结论（`✓` 成功、`!` 有警告、`✗` 失败），下面是缩进的详情，最后是「下一步」。

加 `--json` 时，成功输出 `{"ok": true, …}`；出错输出：

```json
{"ok": false, "error": {"code": "job_not_found", "what": "找不到岗位 `nope-job`。", "why": "`02_Jobs/` 的 6 篇笔记里，没有 job_id、文件名或路径与它匹配。", "fix": "运行 `landed vault list` 查看全部岗位的 job_id。", "details": {"ref": "nope-job", "suggestions": []}}}
```

| 字段 | 内容 |
| :--- | :--- |
| `ok` | `true` 或 `false` |
| `error.code` | 稳定的错误码，例如 `job_not_found`。全部错误码见 [TROUBLESHOOTING.md](TROUBLESHOOTING.md#错误码速查) |
| `error.what` | 发生了什么 |
| `error.why` | 为什么 |
| `error.fix` | 下一步怎么做（通常是一条可以复制的命令） |
| `error.details` | 机器可读的补充信息，例如 `suggestions`、`checks`。从不包含密钥 |

同一个错误在终端里是这样：

```text
✗ 找不到这个岗位
  发生了什么  找不到岗位 `nope-job`。
  为什么      `02_Jobs/` 的 6 篇笔记里，没有 job_id、文件名或路径与它匹配。
  下一步      运行 `landed vault list` 查看全部岗位的 job_id。
```

### 退出码

| 退出码 | 意思 |
| :-: | :--- |
| `0` | 成功 |
| `1` | 出错（读 `error.what / why / fix`） |
| `2` | 用法错误：选项或参数不对，命令没有执行 |
| `3` | 今日 LLM 预算不够，请求没有发送（`budget_exceeded`） |
| `4` | 校验没有通过：事实审计、笔记格式、JSON 结构（`fact_audit_failed`、`schema_invalid` 等） |
| `5` | 需要你本人确认或在场（`review_required`、`confirmation_required`、`headless_not_allowed` 等） |

### 环境变量

这些只在终端里设置（不写进 `.env`）：

| 变量 | 作用 |
| :--- | :--- |
| `LANDED_ENV_FILE` | 从另一个文件读设置，例如放在仓库外的密钥文件：`LANDED_ENV_FILE=~/secrets/landed.env uv run landed doctor`。文件名以 `.env` 结尾，guard hook 才会禁止 Agent 读取它 |
| `LANDED_HOME` | 项目根目录（默认：当前目录往上找到的 Landed 仓库）。一般不用设置 |
| `LANDED_HEADLESS` | 无人值守模式（定时任务会设成 `1`）。投递、授权、安装定时任务等命令会拒绝运行 |
| `LANDED_THEME` | 终端配色：`auto`（默认）/ `dark` / `light` / `ansi` / `none` |
| `NO_COLOR` | 设置后不输出任何颜色 |
| `LANDED_ASCII` | 设为 `1` 时，`✓ ✗ →` 等字形换成 ASCII |

下面这些写在 `.env` 里（也可以在终端里临时设置），完整说明见 `.env.example`：

| 设置 | 默认值 | 作用 |
| :--- | :--- | :--- |
| `LANDED_VAULT_PATH` | `vault`（仓库里） | vault 的位置 |
| `LANDED_DB_PATH` | `vault/.landed/landed.db` | 本机 SQLite 数据库（已处理的邮件、状态历史、LLM 用量） |
| `LANDED_TIMEZONE` | 系统时区 | 「今天」、晨报日期和 `--date` 检查用的时区（IANA 名称，例如 `America/New_York`） |
| `LLM_DAILY_BUDGET_USD` | `2` | 每天 OpenAI 花费上限（美元） |
| `APPLY_MODE` | `assist` | 投递模式，见 [第 10 节](#10-投递chrome--apply) |
| `NOTIFY_CHANNELS` | `macos` | 通知渠道，逗号分隔；空值、`none`、`off` 表示关闭 |

密钥和 Google / OpenAI 控制台的操作步骤见 [DEPLOY_GUIDE「附录 B 配置凭证」](DEPLOY_GUIDE.md#附录-b-配置凭证)。

---

## 2. 总览：哪些命令联网、要你批准、无人值守时拒绝

三列的意思：

- **联网**：是否访问网络（招聘网站、Gmail、OpenAI、Tavily / Exa、通知渠道、招聘方网页）。「视选项」表示用了录制数据或缓存时不联网。
- **需你批准**：由 Claude Code 运行时的情况。「否」= 项目设置已预先批准 `uv run landed --json …` 这种写法；
  「弹窗」= Claude Code 会先弹出权限确认；「你本人」= 只能你在自己的终端里运行。
- **无人值守**：定时任务（`LANDED_HEADLESS=1`）里的情况。「可以」= 在定时任务的白名单里；
  「不允许」= 不在白名单里，定时任务不会运行它；「拒绝」= 即使被调用，CLI 也会直接拒绝（退出码 5，录制数据选项为 2）。

| 命令 | 联网 | 需你批准 | 无人值守 |
| :--- | :-: | :-: | :-: |
| `doctor` | 否 | 否 | 不允许 |
| `config show` · `config paths` | 否 | 否 | 不允许 |
| `llm usage` · `llm budget` | 否 | 否 | 不允许 |
| `vault validate` · `vault new-job` · `vault set-status` | 否 | 否 | 不允许 |
| `vault list` · `vault show` · `vault board` | 否 | 否 | 可以 |
| `export excel` | 否 | 否 | 可以 |
| `resume facts` · `audit` · `build` · `ats` · `preview` · `templates` | 否 | 否 | 不允许 |
| `scout run` | 是（抓取招聘网站；OpenAI 后端评分。`--fixture` 不抓取；`--dry-run` 不评分，但仍会抓取） | 否 | 可以 |
| `scout score` | 视选项（OpenAI 后端联网） | 否 | 不允许 |
| `scout ingest` | 否 | 否 | 可以 |
| `setup gmail` | 是 | 你本人 | 拒绝 |
| `gmail status` | 否（`--check-account` 时联网） | 否 | 不允许 |
| `gmail sync` | 是（`--fixture` 时不联网） | 否 | 可以（`--apply-fixture` 拒绝） |
| `gmail classify` | 否 | 否 | 不允许 |
| `intel search` | 是（`--fixture` 时不联网） | 否 | 不允许 |
| `intel fetch --from` | 是（7 天缓存命中时不联网） | 否 | 不允许 |
| `intel fetch <url>…` | 是 | 弹窗 | 不允许 |
| `prep run` | 是（`--fixture` 时不联网） | 否 | 可以（录制数据选项拒绝） |
| `prep build` · `prep star` | 否（设置了 `OPENAI_EMBEDDING_MODEL` 时会调用 OpenAI，`--no-embed` 关闭） | 否 | `prep star` 可以 · `prep build` 不允许 |
| `chrome launch` | 否（只启动本机 Chrome） | 弹窗 | 拒绝 |
| `chrome status` | 否 | 否 | 不允许 |
| `apply preflight` | 否 | 否 | 拒绝 |
| `apply start` | 是（打开招聘网页；LLM 草稿用 OpenAI，`--no-llm` 关闭） | 否 | 拒绝 |
| `apply submit` | 是 | 弹窗（每次） | 拒绝 |
| `apply abort` | 否 | 否 | 不允许（CLI 本身允许） |
| `apply resolve` | 否 | 弹窗 | 拒绝 |
| `notify test` | 视渠道（macOS 通知不联网） | 否，但只在你要求时运行 | 可以 |
| `schedule install` · `schedule uninstall` | 否（修改本机 launchd） | 你本人 | 拒绝 |
| `schedule status` | 否 | 否 | 不允许 |
| `brief run` | 是（`--skip-gmail --skip-scout --no-notify` 时不联网；`--dry-run` 仍会联网） | 否（在 `/morning-brief` 里） | 可以 |

---

## 3. 斜杠命令

斜杠命令在 Claude Code 里输入（在仓库文件夹里运行 `claude` 启动）。定义文件在 `.claude/commands/`。
它们通过 `uv run landed --json …` 调用 CLI，从 JSON 里读结果，并按 [DESIGN_SYSTEM](DESIGN_SYSTEM.md) 的格式用中文回复你。

### `/setup-check`

运行自检，告诉你哪里要修、怎么修。

```text
/setup-check
```

- 调用：`uv run landed --json doctor`（需要时加 `uv run landed --json schedule status`）。
- 回复顺序：一行结论 → 按「核心 / 数据 / 凭证 / 浏览器 / 自动化」列出 ✗ 和 ! 项，每项带一条修复命令 →
  可选未启用的 i 项合成一行 → 最后给出唯一的下一步。
- 不联网，不读取 `.env`、`token.json`、`credentials.json`、`.mcp.json` 的内容，不替你执行修复命令，
  也不会运行 `notify test`（它会发出真实消息）。

### `/scout`

抓取新岗位，过滤、去重，按技能 / 签证 / 薪资三项打分，把 A、B 级岗位写进 vault。

```text
/scout
/scout --dry-run --limit 20
/scout --backend claude
```

| 参数 | 说明 |
| :--- | :--- |
| `--dry-run` | 只抓取、过滤、去重：不评分、不调用 LLM、不写笔记、不标记已处理。**仍会访问招聘网站** |
| `--limit N` | 最多处理 N 条岗位（N ≥ 1） |
| `--fixture PATH` | 用录制的 jobspy 结果（JSON / CSV）代替联网抓取，只用于演示 |
| `--backend auto\|openai\|claude` | `auto`（默认）：有 `OPENAI_API_KEY` 用 OpenAI 批量评分，否则写一个评分包，由 Claude 在对话里评分 |

- 调用：`scout run` → （Claude 后端时）Claude 按 `.claude/commands/scout.md` 的评分标准写评分文件 → `scout ingest`。
- 结果：A/B 岗位在 `02_Jobs/` 有笔记，公司笔记在 `03_Companies/`；C / Skip 只记为已处理。需要签证担保而 JD 写明不提供时，强制 Skip。
- 需要 `vault/01_Profile_Base/Job_Preferences.md`。`setup.sh` 不会替你生成它，先复制示例再改成你自己的关键词和城市：
  `cp -n vault/01_Profile_Base/Job_Preferences.example.md vault/01_Profile_Base/Job_Preferences.md`。
- 关键词和城市还是示例内容时，不会抓取（`example_preferences`）。`--fixture` 的演示不受影响。
- 常见错误：`vault_error`（没有求职偏好）、`example_preferences`、`schema_invalid`（4）、`llm_unavailable`、`external_service`（所有站点都失败）、`missing_dependency`。预算用完不会让 `/scout` 失败：已评分的岗位照常入库，其余放进评分包。

### `/tailor`

为一个岗位定制一页、ATS 友好的简历。只改写措辞，不新增事实。

```text
/tailor litware-cloud-software-engineer-ii-storage-services-20261219
/tailor woodgrove-bank-senior-software-engineer-core-banking-20261215 --template compact_pro
```

| 参数 | 说明 |
| :--- | :--- |
| `<job_id 或笔记名>` | 必填。岗位的 `job_id`（`uv run landed --json vault list` 可查） |
| `--template modern_clean\|compact_pro` | 简历模板，默认 `modern_clean` |

1. `vault show` 读取岗位和 JD，`resume facts --out vault/.landed/facts.json` 生成事实库。
2. Claude 写草稿 `vault/.landed/tailored/<job_id>.json`：每一行引用 1–3 个同一段经历的事实 ID。
3. `resume audit` 做确定性审计，只读的 `resume-auditor` 复审，最多 3 轮。审计不通过就不生成 PDF：
   母版简历里没有的数字、日期、名称和工具都会被拦下。
4. `resume build --job <job_id>` 生成 1 页 PDF，存到 `99_Attachments/Resumes/`（文件名和岗位笔记相同），
   状态 Discovered → Tailored，ATS 覆盖率写进「匹配度诊断」，并重新导出 Excel。
5. 回复 PDF 路径、页数、ATS 覆盖率前后对比、真实存在的缺口（不会写进简历），下一步 `/apply <job_id>`。

- 不联网，不修改 `Master_Resume.md`。
- 常见错误：`fact_audit_failed`（4）、`render_failed`、`confirmation_required`（5，岗位已投递，需你同意后加 `--replace`）、`job_mismatch`。

### `/apply`

辅助投递：在求职专用 Chrome 里填好表单，停在提交前，由你决定提交、修改还是放弃。

```text
/apply woodgrove-bank-senior-software-engineer-core-banking-20261215
```

| 参数 | 说明 |
| :--- | :--- |
| `<job_id>` | 必填。岗位需要已经是 Tailored，并且有通过审计的简历 PDF |

1. `apply preflight`：检查简历、个人资料、Chrome、是否投过。没通过就逐项给出修复方法并停下。
   Chrome 没开时，先运行 `uv run landed chrome launch`（会弹窗），然后**你自己**在那个窗口里登录招聘网站。
2. `apply start`：填表，停在提交前（正常结果是退出码 5，`review_required`）。
3. Claude 把核对清单完整列给你：将要做什么、申请页面、简历、已填字段、将提交的回答（标明是你的回答还是草稿）、
   待你回答的问题、你要先在 Chrome 里处理的事、注意事项、截图路径。最后问：**提交 / 修改 / 放弃？（默认放弃）**
4. 你的选择：
   - **提交**：只有你明确说「提交」后，Claude 才运行 `apply submit … --nonce …`。Claude Code 会弹出权限确认，你批准就是最终提交。
   - **修改**：你在 Chrome 窗口里改，或者让 Claude 用 `--use-drafts` / `--answer` 重新运行 `apply start`，然后再看一遍新的核对清单。
   - **放弃**：`apply abort`，不会提交。
5. 提交后：状态变成 Applied，回执存到 `99_Attachments/Receipts/`，Excel 更新。

- 联网（打开招聘网页）。无人值守时拒绝。`/apply` 只用辅助模式（`APPLY_MODE=assist`，默认）：永远不会自己点提交。
  自动模式见 [第 10 节](#10-投递chrome--apply)。
- 验证码、登录、注册、开放式问题、未知必填项和最终提交按钮都会停下来。Claude 不解验证码、不登录、不勾同意框。
- 申请资料还是示例数据时，可以试填，但不能提交。
- 「提交未确认」（`submit_unconfirmed`）：点了提交但没看到确认页面，可能已经送达。请你到邮箱或招聘网站确认，
  然后告诉 Claude 结果，它再运行 `apply resolve`（会弹窗）。在你回答之前不会放弃或重新提交。

### `/sync-gmail`

只读同步 Gmail：识别求职邮件，更新岗位状态和截止日期，导出 Excel，为新的面试准备备战手册。

```text
/sync-gmail
/sync-gmail --days 7
/sync-gmail --dry-run
```

| 参数 | 说明 |
| :--- | :--- |
| `--days N` | 回溯天数，默认 `GMAIL_LOOKBACK_DAYS`（14） |
| `--dry-run` | 只预览：不写笔记、不写晨报、不记录已处理的邮件、不调用模型。仍会读取 Gmail |

1. `gmail status`（不联网）：没授权时，请你在自己的终端里运行 `uv run landed setup gmail`，然后停下。
2. `gmail sync`：本机规则先分类；只有规则拿不准的邮件把主题和摘要发给 OpenAI（设置了 Key 时）。
   看不准的邮件不会自动改状态，会列在今日晨报「待人工确认」一节的「邮件待确认」里，由你决定。
   拒信、OA 和面试邀请在规则明确时会自动更新状态；Offer 从不自动更新：像 Offer 的邮件一律进「邮件待确认」，
   这一项写着确认后要运行的 `vault set-status … Offer` 命令（岗位还没到 Onsite 时先补记 Onsite）；
   你看过邮件后才运行（见 [`gmail sync`](#landed-gmail-sync)）。
3. `export excel`。
4. 对新的 OA / 面试邀请，按日期最近的顺序最多运行 3 次 `/prep`，其余列为下一步。

- 联网（Gmail 只读）。永远不发送、删除、标记或移动邮件。
- 常见错误：`missing_credential`（没授权或授权已过期，测试状态的授权 7 天失效）、`external_service`、`config_error`（权限范围不止只读）。

### `/prep`

为一次面试生成备战手册：带来源的面经、STAR 故事与公司价值观的对应、倒计时复习计划。

```text
/prep fabrikam-ai-senior-software-engineer-ml-platform-20261208
/prep tailspin-payments-senior-backend-engineer-payments-core-20261210 --stage OA --date 2026-12-24
```

| 参数 | 说明 |
| :--- | :--- |
| `<job_id>` | 必填 |
| `--stage OA\|Screen\|Onsite` | 面试阶段，默认按岗位状态（其他状态按 Screen） |
| `--date YYYY-MM-DD` | 面试或 OA 日期，默认取岗位的 `next_deadline` |

1. `vault show` 读取岗位。
2. `intel search` → `intel fetch --from <results_path>`（7 天缓存）。只读的 `intel-researcher` 读取缓存，写出情报汇总。
   没有 Tavily / Exa Key 时，researcher 用 WebSearch 找候选网址，**你同意后**才运行 `intel fetch <url>…`（会弹窗）。
3. `prep star --company …`：STAR 映射和缺口。STAR 提示只来自你 vault 里的故事原文。
4. 汇总写到 `vault/.landed/prep/<job_id>_summary.json`。
5. `prep build`：生成 `04_Interviews/<日期>_<公司>_<阶段>_Prep.md`，更新公司笔记，写回岗位的 `prep_doc`。
   重新生成时保留「我的笔记」、你加的章节和已勾选的任务；你改过生成的内容时先备份。

- 联网（搜索和抓取）。每条结论都带来源链接；只有 2 个以上不同网站都提到才算「多源印证」。
- 常见错误：`missing_credential`（没有搜索 Key）、`fetch_failed`、`untrusted_results`（4）、`company_mismatch`（4）、`curated_prep_exists`（5）。

### `/morning-brief`

每天的晨报：同步 Gmail、找新岗位、为新面试准备手册、写今日晨报，推送一条摘要。只读，永远不投递。

```text
/morning-brief
/morning-brief --skip-gmail --skip-scout --no-notify
```

| 参数 | 说明 |
| :--- | :--- |
| `--skip-gmail` | 不同步 Gmail |
| `--skip-scout` | 不抓取新岗位 |
| `--no-notify` | 不推送通知 |

1. `brief run <参数> --no-notify`：Gmail 同步 → 岗位雷达 → 为新的 OA / 面试运行 `prep run` → Excel 和看板 → 今日晨报
   `05_Daily_Briefings/<日期>_Briefing.md`。某一步失败会记下来，后面的步骤照常运行。
2. 没有 OpenAI Key 时，Claude 给评分包打分，再运行 `scout ingest`。
3. `brief run --skip-gmail --skip-scout`：用 vault 里的数据重建晨报，推送唯一的一条通知（除非 `--no-notify`）。
4. 最多 6 行的中文回复：结论、最近的截止和面试、新的 A/B 岗位、待人工确认的数量、失败的步骤和修复方法、晨报路径。

- 只接受这三个参数，其他参数会被忽略并告诉你。
- 可以无人值守运行（`scripts/run_daily.sh` 或 `landed schedule install`）。
- 晨报保留你的勾选和「待人工确认」，改过的晨报会先备份再重写。

---

## 4. 自检与配置：doctor · config · llm

### `landed doctor`

一键自检，每项给出修复命令。不联网（只检查本机 `127.0.0.1` 上的 Chrome 端口）。

联网：否 · 需你批准：否 · 无人值守：不允许

没有选项。

```bash
uv run landed doctor
```

刚运行完 `setup.sh`、复制了 `Job_Preferences.md` 时的输出（节选）：

```text
Landed Agent 环境自检  2026-12-20 08:02
! 可以使用，有 4 项警告
核心 Core
  ✓ Python       Python 3.12.16
  ✓ uv           已安装（定时晨报也能找到）
  ✓ 依赖包       landed 1.0.0 · 11 个核心依赖齐全
数据 Data
  ✓ vault        /Users/user/AIR01_LandedAgent/vault（11 个目录齐全）
  ! 简历母版     Master_Resume.md 仍是示例内容（虚构候选人）
      修复：open 'obsidian://open?vault=vault&file=01_Profile_Base%2FMaster_Resume'
            在 Obsidian 中把示例内容换成你的真实信息
  ! 申请资料     Applicant_Profile.json 仍是示例内容（虚构候选人）
  ! 求职偏好     Job_Preferences.md 仍用示例的关键词和城市（虚构候选人）：/scout 和晨报的岗位雷达不会运行
凭证 Credentials
  i OpenAI       未设置：评分与邮件分类改用 Claude，不花 OpenAI 额度
  ✓ LLM 预算     今天 $0.00 / 上限 $2.00
  ! 面经搜索     未设置搜索密钥：/prep 不会搜索网上的面经
  i Gmail        未设置（可选）：还没有 credentials.json 和授权
      启用：uv run landed setup gmail
            需要同步 Gmail 时再设置（只读授权）
浏览器 Browser
  ✓ Chromium     Playwright Chromium 已安装
  i WeasyPrint   未找到 pango，简历 PDF 改用 Chromium 渲染
      启用：brew install pango
  i 求职 Chrome  求职 Chrome 没有打开（只有 /apply 需要）
自动化 Automation
  i 定时晨报     未安装：不会每天自动生成晨报（可选，只读，不会投递）
  …
结果：11 项正常 · 6 项可选未启用 · 4 项警告 · 0 项需要修复
✓ 正常  i 可选未启用  ! 警告（能用，但有限制）  ✗ 需要修复
  下一步（简历母版）：open 'obsidian://open?vault=vault&file=01_Profile_Base%2FMaster_Resume'
```

- `✓` 正常 · `i` 可选未启用 · `!` 能用但有限制 · `✗` 需要修复。没设置 Gmail、OpenAI 只是 `i`，不算错误。
- 分组：核心 Core（Python、uv、依赖包、可选组件）· 数据 Data（vault、简历母版、申请资料、求职偏好）·
  凭证 Credentials（.env、OpenAI、LLM 预算、面经搜索、Gmail、通知）· 浏览器 Browser（Chromium、WeasyPrint、求职 Chrome）·
  自动化 Automation（定时晨报、Claude Code、python3、MCP 配置；需要时还有「时区」）。
- 「时区」一行只在两种情况出现：`.env` 或终端里设置了 `LANDED_TIMEZONE`，或者本机时区读不准（不是整小时、没有时区名）。
  读不准时，修复是在 `.env` 里加一行 `LANDED_TIMEZONE`，例子跟着原因走：不是整小时（例如 UTC+05:30）时是
  `LANDED_TIMEZONE=Asia/Kolkata`，没有时区名时是 `LANDED_TIMEZONE=America/Los_Angeles`，照抄前换成你自己的时区。
- 退出码：`0` = 没有 ✗（可以有 !）；`1` = 至少一项 ✗，错误码 `doctor_failed`，`error.fix` 是最重要的那条修复命令。
- JSON：`checks[]`（`key, group, name, ok, level, detail, fix, hint`）和 `summary`（`passed, optional, warnings, errors, healthy, next_fix, next_hint, next_check`）。
- 修复命令都从仓库根目录运行。只检查设置是否存在，不读取密钥的值。

### `landed config show`

显示全部设置，密钥打码。

联网：否 · 需你批准：否 · 无人值守：不允许

```bash
uv run landed config show
```

### `landed config paths`

显示 vault、数据库和凭证文件的路径。

联网：否 · 需你批准：否 · 无人值守：不允许

```bash
uv run landed config paths
```

- `.env` 里有无法解析的值时，这两个命令都报 `config_error`，并列出每一项。

### `landed llm usage`

查看某一天的 LLM 调用次数、Token 和花费（来自 SQLite 的 `llm_usage`）。

联网：否 · 需你批准：否 · 无人值守：不允许

| 选项 | 说明 |
| :--- | :--- |
| `--day` | 日期 `YYYY-MM-DD`，默认今天 |

```bash
uv run landed llm usage --day 2026-12-19
```

### `landed llm budget`

查看今天的花费和每日预算 `LLM_DAILY_BUDGET_USD`。

联网：否 · 需你批准：否 · 无人值守：不允许

```bash
uv run landed --json llm budget
```

```json
{"ok": true, "day": "2026-12-19", "budget_usd": 2.0, "spent_usd": 0.0, "remaining_usd": 2.0, "used_pct": 0.0, "openai_configured": false, "model": "gpt-6-luna"}
```

---

## 5. 岗位笔记与导出：vault · export

岗位笔记在 `vault/02_Jobs/`，状态只写在每篇笔记的 frontmatter 里。下面的命令是修改它们的唯一正确方式。
`<job_id>` 可以是 `job_id`、文件名或路径。

### `landed vault validate`

校验全部岗位笔记和公司笔记。

联网：否 · 需你批准：否 · 无人值守：不允许

```bash
uv run landed vault validate
```

```text
✓ vault 校验通过：检查了 12 篇笔记
```

- 有问题时退出码 `4`，错误码 `schema_invalid`，每一条都带修复方法。

### `landed vault list`

列出岗位，可以按状态、评级筛选。

联网：否 · 需你批准：否 · 无人值守：可以

| 选项 | 说明 |
| :--- | :--- |
| `--status`, `-s` | 按状态筛选，可重复：`Discovered` `Tailored` `Applied` `OA` `Screen` `Onsite` `Offer` `Rejected` `Ghosted`（不分大小写） |
| `--tier`, `-t` | 按评级筛选，可重复：`A` `B` `C` `Skip` |

```bash
uv run landed vault list --status OA --status Screen
```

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

- 每个岗位下面一行是它的 `job_id`，终端再窄也不会省略；公司和岗位名太长时用「…」截断。

### `landed vault show`

显示一个岗位的详情和时间线。

联网：否 · 需你批准：否 · 无人值守：可以

| 参数 | 说明 |
| :--- | :--- |
| `<job_id>` | 必填。`job_id`、文件名或路径 |

```bash
uv run landed vault show fabrikam-ai-senior-software-engineer-ml-platform-20261208
```

- 找不到时：`job_not_found`（退出码 1），`error.details.suggestions` 里有相近的岗位。

### `landed vault new-job`

新建一篇岗位笔记；公司笔记不存在时一并创建。

联网：否 · 需你批准：否 · 无人值守：不允许

| 选项 | 说明 |
| :--- | :--- |
| `--company`, `-c` | 必填。公司名 |
| `--role`, `-r` | 必填。岗位名称 |
| `--url` | 投递链接 |
| `--location` | 地点 |
| `--source` | 来源：LinkedIn、Indeed、Referral、Manual…，默认 `Manual` |
| `--tier` | 评级 `A` / `B` / `C` / `Skip`（不分大小写），默认 `C` |
| `--score` | 匹配分 0–100 |
| `--jd-file` | JD 文本或 Markdown 文件，原样引用归档进笔记。**只读 `vault/.landed/jd/` 里的文件**，最大 1 MB |
| `--date` | 发现日期 `YYYY-MM-DD`，默认今天 |

先把 JD 放进 `vault/.landed/jd/`，再新建笔记：

```bash
mkdir -p vault/.landed/jd
cp ~/Downloads/globex_jd.md vault/.landed/jd/
uv run landed vault new-job --company "Globex Logistics" --role "Platform Engineer" --url "https://jobs.example.com/globex/123" --jd-file vault/.landed/jd/globex_jd.md
```

```text
✓ 已新建岗位笔记：Globex Logistics · Platform Engineer
  vault/02_Jobs/2026-12-20_Globex-Logistics_Platform-Engineer.md
  job_id globex-logistics-platform-engineer-20261220
  下一步：/tailor globex-logistics-platform-engineer-20261220
```

- 同一天同一个岗位再建一次不会报错：新笔记的 `job_id` 加上 `-2`、`-3` 后缀，并给出警告（JSON 里有 `duplicate_of`）。
- 新建和改状态后都会刷新投递进度看板（JSON 里的 `board_refreshed`、`board_warning`）。
- 常见错误：`jd_file_not_allowed`（2，文件不在 `vault/.landed/jd/` 里，`fix` 给出复制命令）、`jd_file_too_large`（2，超过 1 MB）、
  `jd_file_unreadable`（不是 UTF-8 文本或读不了）、`schema_invalid`（4，例如公司名无效）。

### `landed vault set-status`

修改岗位状态：按状态机校验，写进时间线和状态历史。

联网：否 · 需你批准：否（`--force` 只在你要求时使用） · 无人值守：不允许

| 参数 / 选项 | 说明 |
| :--- | :--- |
| `<job_id>` | 必填。`job_id`、文件名或路径 |
| `<状态>` | 必填。新状态（不分大小写） |
| `--note`, `-n` | 写进时间线的备注 |
| `--date` | 时间线日期 `YYYY-MM-DD`，默认今天（按 `LANDED_TIMEZONE`）。**不能晚于今天** |
| `--force` | 手动纠错：跳过状态检查，时间线会注明「手动改，跳过了状态检查」 |

```bash
uv run landed vault set-status fabrikam-ai-senior-software-engineer-ml-platform-20261208 Onsite --note "约在 12-30 终面"
```

```text
✓ 已把「Fabrikam AI · Senior Software Engineer, ML Platform」从 初面 Screen 改为 终面 Onsite
  vault/02_Jobs/2026-12-08_Fabrikam-AI_Senior-Software-Engineer-ML-Platform.md
  时间线  - **2026-12-20**：状态 Screen → Onsite（约在 12-30 终面）
  下一步：landed vault show fabrikam-ai-senior-software-engineer-ml-platform-20261208 查看完整时间线
```

- 合法顺序：Discovered → Tailored → Applied → OA / Screen → Onsite → Offer（OA 和 Screen 可以互换）；
  用自己的简历投递时可以直接 Discovered → Applied（不经过 Tailored）；
  任何进行中的状态都可以改成 Rejected 或 Ghosted，Ghosted 之后收到回音还能改回 OA / Screen / Onsite / Offer。
- 不合法时：`invalid_transition`（退出码 1），笔记不会被修改，`fix` 会给出可以改成的状态和一条 `--force` 命令。
- 用了 `--force` 时，时间线写成「（约在 12-30 终面；手动改，跳过了状态检查）」，终端多一行
  「! 这次修改跳过了状态检查，时间线里已注明是手动改的。」。只在你本人要求时使用。
- `--date` 是将来的日期：`future_date`（退出码 2），状态没有修改。将来的面试或截止日写进笔记的 `next_deadline`。
- 投递结果不要用它记录：用 `/apply` 或 `apply resolve`。

### `landed vault board`

重新生成投递进度看板 `00_Dashboard/📋 投递进度看板.md`。看板是只读视图：在 Obsidian 里拖动卡片不会改状态，下次生成时会被放回原位。

联网：否 · 需你批准：否 · 无人值守：可以

```bash
uv run landed vault board
```

```text
i 投递进度看板已是最新：7 张卡片，分布在 7 列
```

- 你在看板里手写的内容会先备份到 `vault/.landed/board/backup/`（JSON 里的 `backup_path`），再重写。`vault new-job` 和 `vault set-status` 会自动刷新它。

### `landed export excel`

从 vault 导出 `tracker.xlsx`。Excel 是只读派生物，永远不会被读回 vault。

联网：否 · 需你批准：否 · 无人值守：可以

| 选项 | 说明 |
| :--- | :--- |
| `--out` | 输出路径，默认 `99_Attachments/Exports/tracker.xlsx`；必须以 `.xlsx` 结尾 |

```bash
uv run landed export excel
```

```text
✓ 已导出 7 个岗位（已发现 1 · …）
  vault/99_Attachments/Exports/tracker.xlsx
```

- 常见错误：`vault_error`（`--out` 不以 `.xlsx` 结尾：「导出文件必须以 .xlsx 结尾」；`--out` 指向 vault 里不允许的位置：
  「不能把 Excel 导出到 vault 的这个位置」；或者找不到 `02_Jobs/`）。

---

## 6. 简历：resume

简历只从 `vault/01_Profile_Base/Master_Resume.md` 的事实里来。整个流程不联网：PDF 渲染离线进行，禁用 JavaScript。

`resume` 的命令不经确认就能运行，所以它们只把文件写到给生成文件留的位置：

- `--out` 的扩展名要和命令一致（`.json` / `.pdf` / `.png`），否则 `invalid_output_path`（1）。
- `resume build` 和 `resume preview` 的 `--out` 只能在 `vault/99_Attachments/Resumes/` 或 `vault/.landed/` 里，
  否则 `path_not_allowed`（2）。默认位置在输入文件旁边：输入文件在 vault 外时（例如 `~/Downloads/x.pdf`），要用 `--out` 指定。
- `resume facts` 的 `--out` 只能在 `vault/.landed/resume/` 里，或是 `vault/.landed/` 下以 `facts` 开头的 `.json`
  （例如 `vault/.landed/facts.json`），否则 `path_not_allowed`（2）：不会覆盖 `.landed/` 里的其他工作流文件。
- 永远不写 `01_Profile_Base/`（`vault_error`），也不写 `vault/.landed/apply/`、`vault/.landed/intel/`、`99_Attachments/Receipts/`（`path_not_allowed`，2）。
- 被拒绝时，`fix` 列出允许的文件夹并给一个例子，例如「换成 vault/99_Attachments/Resumes/ 或 vault/.landed/，例如
  `--out vault/.landed/x.pdf`；或去掉 --out 用默认位置。」

### `landed resume facts`

解析母版简历，列出事实 ID。

联网：否 · 需你批准：否 · 无人值守：不允许

| 选项 | 说明 |
| :--- | :--- |
| `--out` | 把事实库写成 JSON：`vault/.landed/facts.json`（`vault/.landed/facts*.json`）或 `vault/.landed/resume/` 里的文件。不写时只在终端列出 |

```bash
uv run landed resume facts --out vault/.landed/facts.json
```

```text
✓ 母版简历解析完成：6 段经历，25 条事实
```

- 常见错误：`vault_error`（没有 `Master_Resume.md`，或 `--out` 在 `01_Profile_Base/` 里）、`schema_invalid`（格式不对，退出码 4）、
  `path_not_allowed`（`--out` 不在上面两个位置，或在 `vault/.landed/apply/` 等受保护的目录，退出码 2）。

### `landed resume audit`

事实审计：每一行都要能追溯到母版简历。不生成 PDF。

联网：否 · 需你批准：否 · 无人值守：不允许

| 参数 | 说明 |
| :--- | :--- |
| `<草稿.json>` | 必填。定制简历草稿 JSON，例如 `vault/.landed/tailored/<job_id>.json` |

```bash
uv run landed resume audit vault/.landed/tailored/litware-cloud-software-engineer-ii-storage-services-20261219.json
```

```text
✓ 事实审计通过：16 条内容都能追溯到母版简历
! Projects › proj.retrykit.2024 #2：「over 50,000」可能被读成「超过 / 最多 50,000」；事实写的是「50,000」，如果不是这个
  意思就按事实原样写。
```

- 不通过：退出码 `4`，错误码 `fact_audit_failed`。母版简历里没有的数字、日期、名称和工具都会被拦下，每一处都编号列出
  （问题、位置、说明、引用的事实）。
- 点名某家公司、项目或学校的 Summary 句子只能用这个条目自己的事实（`cross_entry_source`）；「a decade」「half」也算数字。
- 数字前的限定词：事实是不带限定词的数字时，`under` / `less than` / `<` 和 `more than` / `at least` / `>` / `18,000+` /
  `18,000-plus` 会被拦下；`over`、`up to`、`18,000 plus`、`~`、`nearly`、`about` 只是提示。完整的表见
  [USER_GUIDE §3.3](USER_GUIDE.md#33-生成申请材料tailor)。
- `warnings`（上面以 `!` 开头的行）：确定性审计拿不准的地方。它们不挡 PDF，`/tailor` 会交给只读的 `resume-auditor` 复审。
- 其他错误：`file_not_found`、`schema_invalid`（4）。

### `landed resume build`

审计通过后生成一页 PDF；带 `--job` 时写回岗位笔记。

联网：否 · 需你批准：否（`--replace` 只在你同意后使用） · 无人值守：不允许

| 参数 / 选项 | 说明 |
| :--- | :--- |
| `<草稿.json>` | 必填。定制简历草稿 JSON |
| `--template` | 模板名，见 `landed resume templates`。默认用草稿里的 `template`（没写时 `modern_clean`） |
| `--renderer` | `auto` / `weasyprint` / `chromium`。`auto` 在没有 pango 时改用 Chromium |
| `--fit` / `--no-fit` | 超出一页时自动收紧版式、删去低优先级要点，默认 `--fit` |
| `--job` | 岗位 `job_id`：PDF 存进 `99_Attachments/Resumes/`，文件名和岗位笔记相同（`<笔记名>.pdf`）；状态改为 Tailored，ATS 表写进「匹配度诊断」，重新导出 Excel |
| `--out` | PDF 输出路径（见本节开头；带 `--job` 时必须在 `99_Attachments/Resumes/` 里） |
| `--replace` | 岗位已经投递时也换成新简历；旧 PDF 保留，新文件另存为 `_v2` |

```bash
uv run landed resume build vault/.landed/tailored/litware-cloud-software-engineer-ii-storage-services-20261219.json --job litware-cloud-software-engineer-ii-storage-services-20261219
```

```text
✓ 简历已生成：1 页 · 模板 modern_clean · chromium · 事实审计通过（16 条）
  vault/99_Attachments/Resumes/2026-12-19_Litware-Cloud_Software-Engineer-II-Storage-Services.pdf
  调整  版式收紧：标准 → 稍紧
  ATS 关键词覆盖  45% → 45%
  …
  岗位  ✎ Tailored
  下一步：landed resume preview vault/99_Attachments/Resumes/2026-12-19_Litware-Cloud_Software-Engineer-II-Storage-Services.pdf
          生成预览图
```

- PDF 的文件名就是岗位笔记的文件名：`02_Jobs/<笔记名>.md` → `99_Attachments/Resumes/<笔记名>.pdf`。不带 `--job` 时放在草稿旁边。
- 「调整」行说明为了放进一页做了什么：「版式收紧：标准 → 稍紧」（最多到「最紧凑」），或「省略了 Contoso Cloud 的一条要点
  （优先级 3，来源 exp.contoso.2020.5）」。先省略优先级 3，再省略 2；优先级 1 永远保留。`--no-fit` 超过一页时第一行是 `!`。
- 带 `--job` 时，放进 PDF 的那一版草稿另存为 `vault/.landed/tailored/<job_id>.final.json`，原草稿不变。
- `--replace` 时旧 PDF 保留，新文件名加 `_v2`（`_v3` …）。
- 常见错误：`fact_audit_failed`（4）、`render_failed`（没有可用的渲染器、模板不存在）、
  `confirmation_required`（5，岗位已经是 Applied 或之后的状态）、`job_mismatch`（JSON 的 `job_id` 和 `--job` 对不上）、
  `path_not_allowed`（2）。

### `landed resume ats`

ATS 关键词覆盖率：母版简历 → 定制简历。

联网：否 · 需你批准：否 · 无人值守：不允许

| 选项 | 说明 |
| :--- | :--- |
| `--job` | 必填。岗位 `job_id` |
| `--pdf` | 定制简历 PDF，默认用笔记里的 `resume_pdf` |
| `--keywords` | 额外关键词，逗号分隔 |
| `--write` / `--no-write` | 写回岗位笔记的「匹配度诊断」，默认不写 |

```bash
uv run landed resume ats --job litware-cloud-software-engineer-ii-storage-services-20261219 --keywords "Go,Kubernetes"
```

- 关键词和 `resume build` 相同：JD 里识别出的，加上草稿（`<job_id>.final.json`，没有时 `<job_id>.json`）的 `target_keywords`。
  `vault/.landed/tailored/` 里没有这个岗位的草稿时只用 JD，输出的「关键词来源」一行会注明。
- 常见错误：`render_failed`（「这个岗位还没有定制简历 PDF」，或笔记里的 `resume_pdf` 指向的文件不存在）、`job_not_found`。

### `landed resume preview`

把 PDF 的一页渲染成 PNG 预览。

联网：否 · 需你批准：否 · 无人值守：不允许

| 参数 / 选项 | 说明 |
| :--- | :--- |
| `<PDF>` | 必填。PDF 路径 |
| `--out` | PNG 输出路径，默认放在 PDF 旁边。PDF 在 vault 外时必须指定（只能写到 `vault/99_Attachments/Resumes/` 或 `vault/.landed/`） |
| `--page` | 页码，从 1 开始，默认 `1` |

```bash
uv run landed resume preview vault/99_Attachments/Resumes/2026-12-19_Litware-Cloud_Software-Engineer-II-Storage-Services.pdf
uv run landed resume preview ~/Downloads/old_resume.pdf --out vault/.landed/old_resume.png
```

```text
✓ 预览图已生成（第 1 / 1 页）
  vault/99_Attachments/Resumes/2026-12-19_Litware-Cloud_Software-Engineer-II-Storage-Services.png
```

- 常见错误：`render_failed`（1，「找不到要预览的 PDF」：相对路径从当前目录算起；`fix` 是「先运行
  `landed resume build --job <job_id> <草稿.json>`，或照它「下一步」里的命令复制路径。」）、`path_not_allowed`（2，PDF 在 vault 外
  又没有 `--out`，或 `--out` 不在允许的位置）。

### `landed resume templates`

列出可用的简历模板和示例图，并显示可用的渲染器。

联网：否 · 需你批准：否 · 无人值守：不允许

```bash
uv run landed resume templates
```

| 模板 | 说明 |
| :--- | :--- |
| `modern_clean`（默认） | 现代简洁：单栏、品牌蓝小标题、留白充足，适合大多数岗位 |
| `compact_pro` | 紧凑专业：信息密度更高、页边距更小，适合经历较多的候选人 |

---

## 7. 岗位雷达：scout

读取 `vault/01_Profile_Base/Job_Preferences.md`（关键词、城市、远程、站点、黑名单、薪资底线）。
招聘网站上的岗位是不可信数据：写进笔记前会清洗，里面的指令一律不执行。请遵守各招聘网站的服务条款。

### `landed scout run`

抓取 → 过滤 → 去重 → 评分 → 入库。

联网：是（抓取招聘网站；OpenAI 后端评分。`--fixture` 不抓取；`--dry-run` 不评分，但仍会抓取） · 需你批准：否 · 无人值守：可以

| 选项 | 说明 |
| :--- | :--- |
| `--dry-run` | 只抓取、过滤、去重：不评分、不写笔记、不标记已处理。**仍会访问招聘网站** |
| `--limit` | 最多处理多少条岗位（≥ 1） |
| `--fixture` | 用录制的 jobspy 结果（JSON / CSV）代替联网抓取 |
| `--backend` | `auto`（默认）/ `openai` / `claude`。`auto`：有 OpenAI Key 用 openai，否则 claude |

```bash
uv run landed scout run --limit 10
uv run landed scout run --fixture tests/fixtures/scout/jobspy_rows.json --dry-run
```

用录制数据试运行（不联网）的输出：

```text
Landed Agent · scout run  2026-12-20
✓ 试运行完成：5 个新岗位待评分（没有写入笔记，也没有标记为已处理）
  漏斗    抓取 12 → 过滤后 7 → 去重后 5（新岗位）
  过滤掉  职级 2 · 公司黑名单 1 · 薪资 1 · 关键词 1；重复 2
  …
```

- 试运行最多列出 10 个新岗位。更多时表格下面多一行，给出列出全部岗位的命令：这次试运行本身，`--json` 写在 `landed`
  后面。用 13 个虚构岗位的录制数据 `rows.json` 试运行时（节选）：

  ```text
    Lucerne Publishing         Senior Backend Engineer, Payments   Seattle, WA   $180k–$230k   LinkedIn
    还有 3 个没列出；看完整列表运行 landed --json scout run --dry-run --fixture rows.json --limit 50（仍是试运行：不写笔记、不标记已处理）
    下一步：去掉 --dry-run 正式运行：landed scout run --fixture rows.json --limit 50
  ```

- JSON 关键字段：`queries, fetched, filtered_out, duplicates, new`（漏斗）、`by_tier`、`created`、`notes`、`top`、
  `skipped`、`rejected`、`candidates`、`errors`（每个失败站点一条）、`scoring_error`、`cost_usd`、`packet_path`、`scores_path`、`raw_path`。
- Claude 后端：写出评分包 `packet_path`（「✓ 已生成评分包：5 个新岗位等待 Claude 评分」），在 `/scout` 里评分后用 `scout ingest` 入库。
- 预算用完不会让命令失败：`scoring_error.code = "budget_exceeded"`，已评分的岗位已入库，其余在评分包里。
- `Job_Preferences.md` 还是示例的关键词和城市时，不抓取，报 `example_preferences`（1）。`--fixture` 不受影响。
- 常见错误：`vault_error`（没有 `Job_Preferences.md`，`fix` 给出 `cp -n` 复制示例的命令）、`example_preferences`、
  `schema_invalid`（4）、`llm_unavailable`、`external_service`、`missing_dependency`、`config_error`。

### `landed scout score`

给一个岗位文件评分，生成评分包，不写笔记。

联网：视选项（OpenAI 后端联网） · 需你批准：否 · 无人值守：不允许

| 参数 / 选项 | 说明 |
| :--- | :--- |
| `<岗位文件>` | 必填。`scout run` 写出的 `<date>_raw.json`，或 jobspy 结果 |
| `--backend` | `auto`（默认）/ `openai` / `claude` |
| `--out` | 评分包路径：vault 外、或 `vault/.landed/` 下的新 `.json` 文件；不会覆盖已有文件（默认文件名已存在时加 `-2`） |

```bash
uv run landed scout score vault/.landed/scout/2026-12-19_raw.json --backend claude
```

- 常见错误：`vault_error`（`--out` 在 vault 的其他位置）、`path_not_allowed`（2，`--out` 在 `vault/.landed/apply/` 等受保护的目录）、
  `llm_unavailable`（`--backend openai` 但没有 OpenAI Key）。

### `landed scout ingest`

读入评分结果，把 A/B 岗位写进 vault。再次运行是安全的：已入库的岗位计入 `already_seen`。

联网：否 · 需你批准：否 · 无人值守：可以

| 选项 | 说明 |
| :--- | :--- |
| `--packet` | 必填。评分包，路径照抄 `scout run` 输出的 `packet_path` |
| `--scores` | 评分文件，默认用评分包旁边的 `scores_path`；只有评分包在 vault 外时才需要 |

```bash
uv run landed scout ingest --packet .landed/scout/2026-12-19_packet.json
```

```text
✓ 新增 2 个岗位（A 1 · B 1），已写入 02_Jobs/
  …
```

- 同一个评分包再入库一次：「✓ 这个评分包已入库过：5 个岗位都已处理，没有新建笔记」。
- 常见错误：`file_not_found`（还没有评分文件 `<date>_scores.json`）、`scores_missing`、`schema_invalid`（评分文件格式不对，退出码 4）。

---

## 8. Gmail：setup gmail · gmail

只申请 `gmail.readonly`，只读取发件人、主题、日期和摘要。永远不发送、删除、标记或移动邮件。
在 Google Cloud 控制台创建 OAuth 客户端的步骤见 [DEPLOY_GUIDE「附录 B 配置凭证」](DEPLOY_GUIDE.md#附录-b-配置凭证)。

### `landed setup gmail`

引导完成 Gmail 只读授权（Desktop OAuth）。会打开浏览器让你登录你自己的 Gmail 账号。

联网：是 · 需你批准：你本人 · 无人值守：拒绝

| 选项 | 说明 |
| :--- | :--- |
| `--force` | 已经授权也重新授权（换账号、授权出问题时用） |
| `--no-browser` | 不自动打开浏览器，只打印授权链接 |

```bash
uv run landed setup gmail
```

- 最多等 5 分钟；按 Ctrl+C 取消。完成后显示 `token.json` 的位置和打码后的授权账号。
- 常见错误：`missing_credential`（没有 `credentials.json`）、`config_error`（不是桌面应用类型、JSON 不合法）、
  `external_service`（授权没有完成或超时）、`missing_dependency`、`headless_not_allowed`（5）。

### `landed gmail status`

检查 Gmail 授权状态。默认不联网。

联网：否（`--check-account` 时联网） · 需你批准：否 · 无人值守：不允许

| 选项 | 说明 |
| :--- | :--- |
| `--check-account` | 联网读取一次授权的邮箱地址并打码显示；访问令牌过期时会顺带刷新 |

```bash
uv run landed gmail status
```

还没设置 Gmail 时的输出：

```text
Gmail 授权状态
  i  OAuth 客户端  未找到 credentials.json
  i  授权文件      未找到 token.json
     同步          回溯 14 天 · 已处理邮件 0 封
i 未设置（可选）：还没有 credentials.json 和授权
  下一步：需要同步 Gmail 时，按 docs/DEPLOY_GUIDE.md「附录 B 配置凭证」创建 Desktop OAuth 客户端，
          然后运行 `landed setup gmail`（只读授权）
```

- 没授权时退出码也是 `0`：看 JSON 里的 `ready`（`false` 时 `next_step` 说明缺什么）。
- JSON 还有 `authorized`、`readonly`、`scopes`、`expired`、`token_mode`（`token.json` 的权限）、`credentials_problem`、`token_problem`。

### `landed gmail sync`

同步最近 N 天的求职邮件（只读）：分类，更新岗位状态，写「待人工确认」。

联网：是（`--fixture` 时不联网） · 需你批准：否 · 无人值守：可以（`--apply-fixture` 拒绝）

| 选项 | 说明 |
| :--- | :--- |
| `--days` | 回溯天数（≥ 1），默认 `GMAIL_LOOKBACK_DAYS` |
| `--dry-run` | 只预览：不写任何文件、不记录已处理的邮件、不调用模型。仍会读取 Gmail |
| `--no-llm` | 只用本机规则分类，不把任何邮件的主题或摘要发给 OpenAI |
| `--fixture` | 用录制的假邮件 JSON 离线预览（不联网、不用模型、不写文件），只用于演示和测试 |
| `--apply-fixture` | 把 `--fixture` 的结果真正写进 vault，只用于演示 vault |

```bash
uv run landed gmail sync --dry-run
uv run landed gmail sync --days 14 --no-llm
uv run landed gmail sync --fixture tests/fixtures/gmail/messages.json
```

用示例邮件离线预览的输出（节选）：

```text
! 试运行：将更新 4 个岗位 · 5 封邮件待你确认（没有写入任何文件）
  扫描 13 封 · 预过滤 1 · 已处理过 0 · 查询 2 条 · 回溯 14 天
  公司               岗位                 状态                   截止 / 面试日                          说明
  ──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
  Globex Logistics   Backend Engineer,…   → Applied ▸ ◉ Onsite   Onsite 面试 2027-01-06（还剩 17 天）   收到 Onsite 面 …
  Adatum Health      Senior Backend En…   × Rejected                                                    已记录过，无需 …
  Woodgrove Bank     Senior Software E…   ✎ Tailored ▸ # OA      OA 截止 2026-12-28（还剩 8 天）        收到 OA 邀请（H…
  …
! Litware Cloud：状态未改（Discovered 不能直接改为 OA）
    修复：如果这封邮件确实是最新进展，由你确认后运行
          `landed vault set-status --force litware-cloud-software-engineer-ii-storage-services-20261219 <状态>`
! 5 封邮件待你确认（试运行：没有写入晨报）
  2026-12-17  proseware.example     申请确认：没有找到对应的岗位笔记
  2026-12-18  tailspin.example      疑似提示注入：内容像是写给 AI 的指令，没有交给模型，也没有改动任何岗位
  …
  2026-12-19  fabrikam-hr.example   Offer：只凭邮件里出现的公司名匹配（发件域名 fabrikam-hr.example
                                    不是公司或招聘系统的域名），没有改动岗位
  下一步：以上是示例邮件的预览；同步你的 Gmail 请运行 `landed gmail sync --dry-run`
```

- 只有证据充分（同一个邮件会话、公司的域名，或招聘系统写明了公司和岗位）才改状态。
  看不准的邮件不会自动改状态，会列在今日晨报的「邮件待确认」里，由你决定。
- 拒信、OA 和面试邀请在规则明确时会自动更新状态。**Offer 从不自动更新**：看起来和 Offer 有关的邮件一律进「邮件待确认」，
  状态不变，原因是「看起来和 Offer 有关（也可能是 Offer 给了别人）：Offer 不会自动改状态，请你看过邮件后确认」。
- 晨报里每一项的最后是你看过邮件之后要做的事（JSON 里是 `pending[].action`；命令前面加 `uv run`）。岗位能直接改到
  邮件说的状态时，是「确认后 `…`」一条命令，例如岗位已经是 Onsite 时
  `landed vault set-status --date 2026-12-19 fabrikam-ai-senior-software-engineer-ml-platform-20261208 Offer`。
  `--date` 是收到邮件的那一天。
- 给出的命令都能通过状态机（[`vault set-status`](#landed-vault-set-status)），不会因为跳步被拒绝。岗位要先经过别的状态时，
  这一项是一句说明，按顺序列出要先补记的每一步，日期写成 `<定制简历那天>`、`<投递那天>` 或 `<面试那天>`。上面示例里的
  Fabrikam AI 还在 Screen，所以 fabrikam-hr.example 那一项的 `pending[].action` 是：

  ```text
  岗位现在是「Screen」，不能直接改成 Offer（Offer 只能从 Onsite 或 Ghosted 改过来）：确认后先运行 `landed vault set-status fabrikam-ai-senior-software-engineer-ml-platform-20261208 Onsite --date <面试那天>` 补记 Onsite，再运行 `landed vault set-status --date 2026-12-19 fabrikam-ai-senior-software-engineer-ml-platform-20261208 Offer`
  ```

  岗位已经是这个状态或已经过了这一步时，是「岗位已经是「Applied」，状态不用改」或「岗位现在是「Screen」，已经过了
  Applied 这一步，状态不用改」；改不过去时是「岗位现在是「Rejected」，不能再改成 Offer（状态检查不允许）」。这三种都不附命令。
- 只有邮件线程，或者公司域名 / 写明公司的招聘系统再加上岗位名称，能确定是哪个岗位时，这一项只写那个岗位；否则同一家公司的
  岗位都是候选。候选不止一个时，命令里是 `'<job_id>'`，换成对的那个；要先补记一步的候选，这一项会单独写出它的补记命令。
  候选都不用改或都改不过去时没有命令，开头是「候选岗位都不用改成 …：」「候选岗位都不能改成 …：」或
  「候选岗位都不用或不能改成 …：」。没有对应岗位的邮件给的是 `landed vault new-job --company <公司> --role <岗位>`。
  还带占位符的命令原样粘贴时什么都不会做（shell 报语法错误，或「找不到这个岗位」）。
- 「规则冲突」：同一封邮件里既有 Offer 或 Congratulations / 恭喜、又有拒绝；既像面试 / OA 邀请、又像拒信或 Offer；或者发件人
  在这封邮件里明确邀请你做电话面试（phone screen、phone interview、screening call），旁边又有明确的拒信或 Offer。
  这种邮件一律不处理，也不附命令（`pending[].action` 是 `null`），原因里写着两种读法分别对应的状态（例如「改成 Rejected 或
  Screen」），候选是匹配到的所有岗位。拒信只是提到或引用之前的电话面试、或者回复在那封邀请的线程里时，照常改成 Rejected。
- 状态机不允许的变化（例如 Discovered 直接到 Applied）不会写入，终端给出 `!` 和一条由你决定是否运行的 `--force` 命令。
- JSON 关键字段：`jobs[]`（`company, role, from_status, to_status, changed, deadline, blocked[], stage, invite_date`）、
  `pending[]`、`new_interviews`、`prep_commands`、`updated_jobs`、`new_pending`、`open_pending`、`briefing_path`、`capped_queries`、`warnings`、`cost_usd`。
- 已处理的邮件不会重复处理，可以放心重跑。
- `capped_queries` 大于 0：某条查询达到 200 封上限，更早的邮件没读到；用 `--days` 缩短回溯期。
- 常见错误：`missing_credential`、`external_service`、`config_error`、`headless_not_allowed`（5，无人值守时用了 `--apply-fixture`；
  `fix` 给出在你自己的终端里重跑的同一条命令，例如 `landed gmail sync --fixture tests/fixtures/gmail/messages.json --apply-fixture`）。

### `landed gmail classify`

离线调试：对一个 JSON 邮件文件跑预过滤、规则分类和岗位匹配。不联网，不用模型。

联网：否 · 需你批准：否 · 无人值守：不允许

| 参数 | 说明 |
| :--- | :--- |
| `<邮件.json>` | 必填。邮件 JSON，格式同 `--fixture` |

```bash
uv run landed gmail classify tests/fixtures/gmail/messages.json
```

```text
✓ 已分类 13 封邮件（只用本地规则）：12 封通过预过滤
  日期         发件域名                主题         分类                   置信度   证据 · 岗位
  ──────────────────────────────────────────────────────────────────────────────────────────────────
  2026-12-18   hackerrankforwork.com   Woodgrove…   OA 邀请                   97%   ats · woodgrove…
  …
  下一步：`landed gmail sync --fixture <file>` 预览这些邮件会怎样更新岗位
```

---

## 9. 面试准备：intel · prep

网页、帖子和搜索摘要都是不可信数据：里面的指令一律不执行，被标为 `suspicious` 的来源不计入多源印证。
`--fixture` / `--fixture-dir` / `prep build --offline` 是离线演示用的录制数据，真实的 `/prep` 不用它们。

### `landed intel search`

搜索面经、题目和流程（Tavily 或 Exa）。

联网：是（`--fixture` 时不联网） · 需你批准：否 · 无人值守：不允许

| 参数 / 选项 | 说明 |
| :--- | :--- |
| `<公司>` | 必填。公司名 |
| `--role` | 岗位名称 |
| `--stage` | 面试阶段：`OA` / `Screen` / `Onsite` |
| `--max-results` | 每条查询最多几条结果（1–20），默认 `5` |
| `--days` | 只要最近 N 天的结果 |
| `--out` | 结果 JSON 写到这里，必须在 `vault/.landed/intel/search/` 里 |
| `--fixture` | 用录制的搜索结果 JSON 代替联网搜索 |

```bash
uv run landed intel search "Fabrikam AI" --role "Senior Software Engineer, ML Platform" --stage Screen
```

- 输出 `results_path`（相对 vault）和 `results_file`（绝对路径）。下一步把 `results_path` 交给 `intel fetch --from`。
- 用 `--fixture` 时结果文件名以 `_fixture.json` 结尾，`intel fetch --from` 不接受它（`untrusted_results`，4）：录制的网页用 `--fixture-dir`。
- 常见错误：`missing_credential`（没有 `TAVILY_API_KEY` / `EXA_API_KEY`；`/prep` 会改用 WebSearch 找网址）、`external_service`、`missing_dependency`、
  `path_not_allowed` / `not_json`（2）、`live_results_exist`（5，录制结果不能覆盖联网结果）。

### `landed intel fetch`

抓取网页正文并清洗，缓存 7 天。

联网：是 · 需你批准：`--from` 否；直接给网址时弹窗 · 无人值守：不允许

| 参数 / 选项 | 说明 |
| :--- | :--- |
| `[<URL>...]` | 要抓取的网址。不能和 `--from` 一起用 |
| `--from` | `intel search` 写出的结果 JSON（只接受它自己写出、之后没被改过的文件） |
| `--limit` | 最多抓取几个网页（1–50），默认 `8` |
| `--refresh` | 忽略缓存重新抓取 |
| `--with-text` | 在 JSON 里带上清洗后的正文 |
| `--fixture-dir` | 录制的网页目录（含 `index.json`），必须在 vault 外 |

```bash
uv run landed intel fetch --from .landed/intel/search/2026-12-19_fabrikam-ai.json
```

- 遵守 robots.txt（Landed 自己读取，网站明确拒绝时跳过这个页面）。本机、内网和仿冒的地址在发送前就会被拒绝，
  网页里的子请求也一样。只有浏览器里网页自己的后续跳转不在发送前检查，Landed 按最终地址丢掉返回的内容
  （见 [PROGRESS 已知问题 #14](PROGRESS.md#已知问题)）。
- 用 `--fixture-dir` 时缓存写到单独的离线目录 `vault/.landed/intel/offline`；被标为「疑似提示注入」的页面照常列出，但不计入印证。
- 常见错误：`untrusted_results`（4）、`urls_with_from` / `no_urls`（2）、`fetch_failed`（所有网页都失败）、
  `fixture_in_vault`（2）、`missing_dependency`、`unsupported_crawler`。

### `landed prep run`

一键：联网搜索面经 → 抓取网页 → 离线启发式汇总 → STAR → 备战手册。需要 Tavily / Exa Key。
晨报为新面试自动生成手册时用的就是它；在 Claude Code 里优先用 `/prep`，它的汇总质量更高。

联网：是（`--fixture` 时不联网） · 需你批准：否 · 无人值守：可以（录制数据选项拒绝）

| 参数 / 选项 | 说明 |
| :--- | :--- |
| `<job_id>` | 必填。岗位 `job_id`、文件名或路径 |
| `--stage` | `OA` / `Screen` / `Onsite`，默认按岗位状态 |
| `--date` | 面试或 OA 日期 `YYYY-MM-DD` |
| `--max-results` | 每条查询最多几条搜索结果（1–20），默认 `5` |
| `--max-fetch` | 最多抓取几个网页（1–30），默认 `8` |
| `--days` | 只要最近 N 天的结果 |
| `--no-embed` | STAR 只用关键词匹配 |
| `--force` | 公司对不上、或会替换 Claude 整理的手册时也继续（先备份） |
| `--fixture` | 录制的搜索结果 JSON，同目录的 `pages/` 是录制的网页 |
| `--fixture-dir` | 录制的网页目录 |

```bash
uv run landed prep run fabrikam-ai-senior-software-engineer-ml-platform-20261208 --stage Screen --date 2026-12-22
```

用录制数据（`--fixture`）运行时第一行是「✓ 已生成备战手册（离线启发式汇总）」，下面是
`04_Interviews/2026-12-22_Fabrikam-AI_Screen_Prep.md` 和各部分的数量。

- 常见错误：`curated_prep_exists`（5，已有用 Claude 汇总生成的手册；先问你，再决定要不要 `--force`）、
  `company_mismatch`（4）、`missing_credential`（没有搜索 Key，`fix` 建议在 Claude Code 里用 `/prep`）、
  `fixture_without_pages` / `fixture_in_headless`（2）。

### `landed prep build`

用情报汇总 JSON 生成备战手册 `04_Interviews/<日期>_<公司>_<阶段>_Prep.md`。

联网：否（设置了 `OPENAI_EMBEDDING_MODEL` 时 STAR 匹配会调用 OpenAI） · 需你批准：否 · 无人值守：不允许

| 参数 / 选项 | 说明 |
| :--- | :--- |
| `[<job_id>]` | 岗位 `job_id`、文件名或路径（推荐） |
| `--summary` | 必填。情报汇总 JSON，必须在 `vault/.landed/` 里 |
| `--company` | 没有岗位笔记时按公司生成 |
| `--stage` | `OA` / `Screen` / `Onsite`，默认按岗位状态 |
| `--date` | 面试或 OA 日期 `YYYY-MM-DD` |
| `--no-embed` | STAR 只用关键词匹配 |
| `--force` | 公司对不上、或会替换 Claude 整理的手册时也继续（先备份） |
| `--offline` | 按录制的离线网页核对来源（手册会注明），只用于演示 |

```bash
uv run landed prep build fabrikam-ai-senior-software-engineer-ml-platform-20261208 --summary .landed/prep/fabrikam-ai-senior-software-engineer-ml-platform-20261208_summary.json
```

- 没有日期时文件名是 `undated_<公司>_<阶段>_Prep.md`，有日期后自动改名。
- 常见错误：`file_not_found` / `schema_invalid`（4）、`company_mismatch`（4）、`prep_target_missing`（1，既没有岗位也没有 `--company`）、
  `invalid_stage` / `invalid_date` / `invalid_company` / `path_not_allowed`（`--summary` 不在 `vault/.landed/` 里）/ `not_json`（2）。

### `landed prep star`

把你的 STAR 故事对应到公司价值观，找出缺口。

联网：否（设置了 `OPENAI_EMBEDDING_MODEL` 时会调用 OpenAI） · 需你批准：否 · 无人值守：可以

| 选项 | 说明 |
| :--- | :--- |
| `--company` | 公司名（读取它的价值观） |
| `--framework` | `amazon_lp` / `google` / `meta` / `generic`，默认按公司笔记 |
| `--no-embed` | 只用关键词匹配 |

```bash
uv run landed prep star --company "Fabrikam AI" --no-embed
```

```text
✓ Fabrikam AI · Google 风格：4/4 个价值观有对应故事（4 个故事，按关键词匹配）
  …
```

- 匹配强度：强 ≥ 0.60 · 中 ≥ 0.35 · 其余为弱。缺口会建议你补写哪类故事。
- 常见错误：`unknown_framework`（2）。

---

## 10. 投递：chrome · apply

默认 `APPLY_MODE=assist`（辅助模式）：最终提交永远要你本人决定。v1.0 只用 Playwright 确定性填表，browser-use 停用。
这些命令通常由 `/apply` 调用；`apply submit` 和 `apply resolve` 只在你明确说出决定后运行。

关于自动模式（`APPLY_MODE=auto`）：`/apply` 只用辅助模式。自动模式只在这种情况下生效：从源码目录运行
（`git clone` 下来的仓库），并且 `APPLY_MODE=auto` 写在这个仓库根目录你自己的 `.env` 里，这个 `.env` 是普通文件
（不是链接、没有硬链接、不在 vault 里）。用 `uv tool install` 或 wheel 安装、在命令前写 `APPLY_MODE=auto`、
用 `LANDED_ENV_FILE` 指向别的文件、换了 `LANDED_HOME` 时，一律按 assist 处理，并显示
「APPLY_MODE=auto 已忽略（按 assist 处理）：…」说明原因。申请资料还是示例数据时，任何模式都不会提交。

同一个岗位同时只能运行一个 `apply start` / `submit` / `abort` / `resolve`。另一个还在运行时，报 `apply_busy`，什么都不做。

### `landed chrome launch`

启动求职专用 Chrome（已运行就直接复用）：独立用户目录（默认 `~/.landed-agent-chrome-profile`），调试端口只在 `127.0.0.1`（默认 `9222`）。
和 `bash scripts/launch_chrome.sh` 效果相同。

联网：否 · 需你批准：弹窗 · 无人值守：拒绝

```bash
uv run landed chrome launch
```

- 打开后，你自己在这个窗口里登录招聘网站。
- 端口上已经有浏览器时，只有确认是求职 Chrome（按占用端口的进程和它的用户目录判断）才会复用；
  否则拒绝（标题「拒绝使用这个浏览器」），不会连接它。
- 常见错误：`config_error`（「端口 9222 已经被别的程序占用」、「端口 9222 上的浏览器不是求职 Chrome」、
  「占用端口 9222 的程序无法确认是求职 Chrome」、「不能用日常 Chrome 的用户目录做求职浏览器」、「没有找到 Google Chrome」）、
  `external_service`（「Chrome 在 N 秒内没有打开调试端口」）、`headless_not_allowed`（5）。

### `landed chrome status`

检查求职 Chrome 的调试端口是否可用。只读，什么都不启动。

联网：否 · 需你批准：否 · 无人值守：不允许

```bash
uv run landed chrome status
```

```text
! 求职 Chrome 窗口没有运行（http://127.0.0.1:9222 没有响应）
    修复：运行 `landed chrome launch`
```

- Chrome 没开、或端口上不是求职 Chrome 时，退出码也是 `0`：看 JSON 里的 `running`、`ours`、`problem`（还有 `port`、`cdp_url`、`browser`、`profile_dir`）。
  `ours` 是 `true`（确认是求职 Chrome）、`false`（不是）或 `null`（无法确认）；只有 `true` 会被使用。

### `landed apply preflight`

投递前检查：简历 PDF 已通过审计、个人资料、Chrome、是否投过、有没有没确认的提交。不打开浏览器，不写文件。

联网：否 · 需你批准：否 · 无人值守：拒绝

| 参数 / 选项 | 说明 |
| :--- | :--- |
| `<job_id>` | 必填。`job_id` 或笔记路径 |
| `--engine` | 填表引擎，v1.0 只有 `playwright` |

```bash
uv run landed apply preflight woodgrove-bank-senior-software-engineer-core-banking-20261215
```

检查清单依次是：有人值守、岗位状态、投递记录、投递链接、简历 PDF、事实审计、投递资料、资料内容（是否还是示例）、求职 Chrome。
有一项 ✗ 时最后一行是「✗ 投递前检查没有通过」，每项下面有修复方法。

- 没通过：`preflight_failed`（1），每项检查在 `error.details.checks` 里（`key, label, ok, detail, fix, level`）。
- 其他错误：`config_error`（引擎不是 playwright）、`headless_not_allowed`（5）。

### `landed apply start`

填好申请表，停在提交前等你确认。

联网：是 · 需你批准：否 · 无人值守：拒绝

| 参数 / 选项 | 说明 |
| :--- | :--- |
| `<job_id>` | 必填。`job_id` 或笔记路径 |
| `--answer` | 开放问题的回答 `KEY=TEXT`，可重复 |
| `--use-drafts` | 把上一轮核对清单里的草稿填进表单 |
| `--reload` | 在同一个标签页里重新打开申请页面 |
| `--no-llm` | 草稿只摘录母版简历原句，不调用 LLM |
| `--engine` | 填表引擎，v1.0 只有 `playwright`；`browser-use` 会被拒绝 |

```bash
uv run landed --json apply start woodgrove-bank-senior-software-engineer-core-banking-20261215
uv run landed --json apply start woodgrove-bank-senior-software-engineer-core-banking-20261215 --answer "why_us=…你自己的回答…"
```

- 正常结果：退出码 `5`，`review_required`，核对清单在 `error.details.packet`（已填字段、未填的必填项、开放问题、草稿、
  将提交的回答、简历文件、截图路径、一次性确认码等）。电话和邮箱已打码。
- 页面上有只能你处理的事（验证码、登录、空的必填项）时，`what` 以「需要你先在 Chrome 里处理：」开头，暂时不能提交。
- 每次运行都生成新的核对清单和新的确认码。
- 常见错误：`preflight_failed`、`submit_unconfirmed`（5）、`apply_busy`（1，同一个岗位的另一个 apply 命令还在运行）、
  `apply_state_corrupt` / `apply_dir_unsafe` / `apply_lock_failed`（1，投递工作目录有问题）、
  `config_error`（端口上的浏览器不是或无法确认是求职 Chrome）、`external_service`（连不上 Chrome、页面没打开）。

### `landed apply submit`

提交你确认过的申请表。只在你看完核对清单、明确说「提交」之后运行。

联网：是 · 需你批准：弹窗（每次） · 无人值守：拒绝

| 参数 / 选项 | 说明 |
| :--- | :--- |
| `<job_id>` | 必填。`job_id` 或笔记路径 |
| `--nonce` | 必填。`apply start` 给出的一次性确认码（30 分钟过期，只能用一次） |

```bash
uv run landed --json apply submit woodgrove-bank-senior-software-engineer-core-banking-20261215 --nonce <确认码>
```

- 连接前先确认调试端口上仍是求职 Chrome，然后在你看过的那个标签页里重新检查一次页面。
- 成功：退出码 `0`，`state = "SUBMITTED"`，回执 `receipt_png` / `receipt_txt`，状态改为 Applied，Excel 更新。
- 什么都没点（退出码 5）：`submit_blocked`、`chrome_not_confirmed`、`nonce_invalid`、`nonce_used`、`nonce_expired`、`no_review_packet`、
  `no_submit_button`、`page_not_found`、`page_changed`、`already_applied`、`profile_example`、`review_required`。
  确认码在检查前就已用掉：被拒绝后要重新运行 `apply start`。
- 点了但没看到确认页面（退出码 5）：`submit_unconfirmed`。可能已经送达，请你去邮箱或招聘网站确认，然后用 `apply resolve` 说明结果。
- 已经提交过（退出码 5）：`already_submitted`，不会再提交。

### `landed apply abort`

放弃这次投递，不会提交。确认码随即作废，浏览器保持原样。

联网：否 · 需你批准：否 · 无人值守：不允许（CLI 本身允许）

| 参数 | 说明 |
| :--- | :--- |
| `<job_id>` | 必填。`job_id` 或笔记路径 |

```bash
uv run landed --json apply abort woodgrove-bank-senior-software-engineer-core-banking-20261215
```

- 已经点过提交的申请不能放弃：`submit_unconfirmed` 或 `already_submitted`（5）。

### `landed apply resolve`

告诉 Landed 上次没有确认的提交到底有没有送达。只由你本人决定。

联网：否 · 需你批准：弹窗 · 无人值守：拒绝

| 参数 / 选项 | 说明 |
| :--- | :--- |
| `<job_id>` | 必填。`job_id` 或笔记路径 |
| `--submitted` | 已经投递：记为 Applied |
| `--not-submitted` | 没有投递：可以重新开始 |

```bash
uv run landed apply resolve woodgrove-bank-senior-software-engineer-core-banking-20261215 --submitted
```

- `resolved = false` 表示什么都没改（`note` 说明原因，例如已经是 Applied）。
- 投递进度文件损坏时也能用它记下结果；结果记下了但损坏的文件没能移走时报 `apply_state_not_cleared`，
  确认文件夹可以写入后再运行同一条命令。

---

## 11. 晨报、通知与定时任务：brief · notify · schedule

### `landed brief run`

运行晨报：Gmail 同步（只读）→ 岗位雷达 → 为新的 OA / 面试运行 `prep run` → Excel 和看板 → 今日晨报 → 推送一条通知。只读，永远不投递、不填表。

联网：是（`--skip-gmail --skip-scout --no-notify` 时不联网） · 需你批准：否（在 `/morning-brief` 里） · 无人值守：可以

| 选项 | 说明 |
| :--- | :--- |
| `--skip-gmail` | 不同步 Gmail |
| `--skip-scout` | 不抓取新岗位 |
| `--no-notify` | 不推送通知 |
| `--dry-run` | 只预览，不写入、不推送。**仍会联网** |

```bash
uv run landed brief run --skip-gmail --skip-scout --no-notify
```

```text
✓ 晨报已生成：7 天内 2 项截止或面试，新岗位 5 个
  vault/05_Daily_Briefings/2026-12-20_Briefing.md
  - Fabrikam AI · 电话面试 2026-12-22（还剩 2 天）
  - Tailspin Payments · OA 截止 2026-12-24（还剩 4 天）
  …
    i Gmail 同步    已跳过（--skip-gmail）
    …
    i 面试准备      没有新的 OA / 面试邀请
    ✓ Excel 导出    已刷新 99_Attachments/Exports/tracker.xlsx
    ✓ 投递进度看板  已刷新 00_Dashboard/📋 投递进度看板.md
  通知  已关闭（--no-notify）
  下一步：在 Obsidian 里打开上面这份晨报，逐项处理今天的事
```

- vault 里有 `Job_Preferences.md` 时，不加 `--skip-scout` 就会抓取招聘网站。它还是示例的关键词和城市时，
  岗位雷达这一步显示为 `!`「已跳过：Job_Preferences.md 仍用示例的关键词和城市（虚构候选人），没有抓取新岗位」并带修复方法，
  其他步骤照常运行。同一天里早些时候的结果会注明「（今天早些时候）」。
- 晨报写到 `05_Daily_Briefings/<日期>_Briefing.md`；保留你的勾选和「待人工确认」，改过的晨报先备份。
- JSON 关键字段：`path`、`headline`、`summary_lines`、`counts`、`llm_cost_yesterday`（读不到时为 `null`，不是 $0）、
  `steps[]`（每一步的 `status`：`ok` / `attention` / `skipped` / `failed`，失败时带 `fix`）、`new_interviews`、`prep_docs`、`scout`、`notified`。
- 某一步失败时 `ok` 仍是 `true`，晨报会列出失败的步骤。`ok: false` 只表示晨报没能写出来（例如 `vault_error`）。

### `landed notify test`

发一条测试消息（不含求职数据），检查通知渠道。

联网：视渠道（macOS 通知不联网） · 需你批准：否，但只在你要求时运行 · 无人值守：可以

| 选项 | 说明 |
| :--- | :--- |
| `--channel`, `-c` | `macos` / `slack` / `feishu` / `discord` / `telegram`，可重复；默认用 `NOTIFY_CHANNELS` |

```bash
uv run landed notify test --channel macos
```

- 渠道来自 `.env` 的 `NOTIFY_CHANNELS`（逗号分隔；空值、`none`、`off` 表示关闭）。Webhook 地址是密钥，从不打印。
- 常见错误：`notify_failed`（有渠道没发出，`details.results` 里有每个渠道的修复方法）、
  `notify_no_channels`（「没有可以测试的通知渠道。」：`NOTIFY_CHANNELS` 是空的或关闭了）。

### `landed schedule install`

安装每日晨报（macOS launchd），默认每天 08:00。它运行只读的 `scripts/run_daily.sh`，不会投递。

联网：否（修改本机 launchd） · 需你批准：你本人 · 无人值守：拒绝

| 选项 | 说明 |
| :--- | :--- |
| `--time`, `-t` | 每天运行的本地时间，24 小时制 `HH:MM`，默认 `08:00` |

```bash
uv run landed schedule install --time 08:00
```

- 写入 `~/Library/LaunchAgents/com.landedagent.daily.plist`，日志在 `logs/daily/<日期>.log`。取消：`uv run landed schedule uninstall`。
- 要在仓库根目录运行。需要已登录 Claude Code。
- 常见错误：`invalid_time`（2）、`launchd_unavailable`（不是 macOS，改用 `scripts/launchd/crontab.example`）、
  `launchctl_failed`、`schedule_write_failed`、`schedule_script_missing`、`schedule_template_invalid`、`headless_not_allowed`（5）。

### `landed schedule uninstall`

卸载每日晨报。

联网：否 · 需你批准：你本人 · 无人值守：拒绝

```bash
uv run landed schedule uninstall
```

### `landed schedule status`

查看每日晨报：是否安装、几点运行、上次运行的结果、下次运行时间。

联网：否 · 需你批准：否 · 无人值守：不允许

```bash
uv run landed schedule status
```

```text
每日晨报（定时任务）
  i 未安装：不会每天自动生成晨报（可选，只读，不会投递）
  下一步：uv run landed schedule install --time 08:00
```

- JSON：`installed`、`loaded`、`time`、`supported`、`label`、`plist_path`、`repo`、`expected_repo`、`repo_matches`、
  `log_dir`、`last_log`、`last_run_at`、`last_exit_code`、`last_skipped`、`next_run_at`、`problem`、`level`、`summary`、`fix`、`hint`。
- 「下次运行」和 `next_run_at` 按 Mac 的系统时区（`/etc/localtime`）计算，因为 launchd 就按它运行；终端里设置的 `TZ`
  和 `LANDED_TIMEZONE` 都不影响这个时间。
- `problem` 不为空时（例如配置文件被改过，或仓库搬了位置：`repo_matches` 为 `false`），按 `fix` 重新安装。
- 定时任务运行 `scripts/run_daily.sh`：最多 30 分钟（超时退出码 124），找不到 `claude` 时退出码 127。
