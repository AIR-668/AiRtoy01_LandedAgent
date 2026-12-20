# Landed Agent v1.1.0 路线图（草稿）

> 状态：草稿，等你挑选和排序。来源：`docs/PROGRESS.md` 的「已知问题」和「待凭证验证」、
> `docs/dev/INTERFACES.md` 的「Guard hook limits (v1.0)」，以及写 v1.0 使用指南时在临时 vault 里实测发现的问题。
> 每一项后面是一句「为什么要做」。勾选表示决定纳入 v1.1.0，不表示已完成。

## 目录

1. [v1.0.0 已知限制](#1-v100-已知限制)
2. [待凭证验证](#2-待凭证验证)
3. [候选改进](#3-候选改进)

---

## 1. v1.0.0 已知限制

### 1.1 来自 PROGRESS「已知问题」（仍未关闭的）

- [ ] **#1 GitHub 上的门禁**：推送已恢复（2026-12-20）；分支保护规则和 GitHub Release 要你在 GitHub 上设置，合并门禁仍是本地 `scripts/ci_worktree.sh`。
- [ ] **#2 事实审计的边界**：母版里没有的小写普通词、和日常词同形的品牌名只给 warning；「计数名词」按词重叠判断；
  派生比例（4200 → 18000 写成「4×」）会被接受。这些目前全靠 `resume-auditor` 复审兜底。
- [ ] **#3 Guard hook 防母版被改只是「绊线」**：Bash 里用 glob、编码过的路径可以绕过；真正的防线是文件工具禁写和 CLI 拒写。
- [ ] **#4 Gmail 推广邮件过滤词未核实**：`-category:promotions` 和 `CATEGORY_PROMOTIONS` 来自公开文档的惯例，没有在真实邮箱里验证（最坏情况是多扫描几封）。
- [ ] **#5 Testing 状态的 OAuth 授权 7 天失效**：每周要重新授权一次，定时晨报会在失效那天跳过 Gmail。
- [ ] **#6 项目仍预批准大部分 `uv run landed` 子命令**：网页或邮件里的提示注入理论上能诱导执行不弹窗的只读或写入命令。
- [ ] **#9 `apply submit` 的确认是「绊线」**：先写脚本再运行、或用解释器拼字符串能绕过 hook；只有在不弹窗的权限模式下才会真的出事。
  待做：评估「确认码只显示给人、由你自己输入」。
- [ ] **#14 浏览器里的网页重定向不经过 `request_guard`**：公开页面跳到本机或内网地址时，浏览器仍会发出一次拿不到内容的 GET。
- [ ] **#15（已接受）预批准了 `uv run pytest`**：先往 `tests/` 写文件再跑 pytest 等于执行任意代码。
- [ ] **#16（已接受）`APPLY_MODE=auto` 可以不经逐次确认提交**：设计如此，但需要持续确认边界。v1.0 只认源码文件夹里你自己的普通 `.env`
  （命令前的环境变量、指向别处的 `LANDED_ENV_FILE` / `LANDED_HOME`、符号链接或硬链接的 `.env`、`uv tool install` 安装都按 assist 处理）。
- [ ] **#17（已接受）权限弹窗的保护作用依赖你认真看**：习惯性点「允许」会让最终确认失去意义。
- [ ] **#19 邮件分类：「Offer 给了别人」**：有些拒信也显示「看起来和 Offer 有关」并附带 Offer 命令；少数拒信没有命中规则，进「其他」。不会改错状态，只是确认时要看一眼邮件。
- [ ] **#20 事实审计的剩余上下限**：数字后 4 个词以上的「plus」不提示；「north of」「in excess of」「upwards of」「beyond」只给生词警告。
- [ ] **#21 网页自身的后续重定向不经过 Playwright route**（见 #14）。
- [ ] **#22 电话面试邀请 + 拒信 / Offer 的识别边界**：「When / Once … we'll invite you to a phone screen」「…if the role interests you」、同一句里前面有否定，仍按纯拒信处理；非英文引用头不会被截掉；Offer 里顺带邀请和福利团队通电话会变成规则冲突。
- [ ] **#23 `blocked` 里的 `--force` 建议**：证据充分但状态机不允许的变化给的是 `landed vault set-status --force <id> <状态>`，与待人工确认项的补记步骤不一致。
- [ ] **#24 `gmail sync` 的两处措辞**：试运行时「! 0 封邮件待你确认」；写入待确认项后总有一条通用的 `set-status <job_id> <状态>` 下一步。
- [ ] **#25 回复标题的处理不一致**：「Re: Invitation to a phone interview」配拒信是规则冲突，「Re: … phone screen」配拒信按拒信处理（都不会改错状态）。

### 1.2 Guard hook 的已知边界（INTERFACES「Guard hook limits (v1.0)」）

hook 是一道绊线，不是沙箱。下面这些写法它看不出来，v1.1.0 要决定哪些值得补、哪些写进文档就够：

- [ ] **硬链接，以及改了名字的符号链接指向受保护文件夹**：hook 按路径名判断，链接让同一个文件换了名字。
- [ ] **运行时才拼出来的路径**：变量、glob、花括号展开、命令替换、代码里拼出的路径，hook 只能看到字面文本。
- [ ] **写入位置取决于当前目录的命令**：`cd` 之后的相对路径、`curl -O`、不带 `-O` 的 `wget`、不带 `-C` 的 `tar -x`、
  不带 `-d` 的 `unzip`、从文件读补丁的 `patch`。
- [ ] **从文件或其他程序读进来的命令**：`sh script.sh`、`python3 script.py`、`cat … | sh`、node 异步 exec；
  藏在 `xargs`、`find -exec`、`xcrun`、`script` 后面的写入。
- [ ] **算不出结果的输出被当作命令的一部分执行**。
- [ ] **git 别名**（例如别名后的 `git branch -D` 会被放行）。
- [ ] **超过 3 层的嵌套**，以及 **超过 256 KB 的命令只按文本检查**。
- [ ] **`LANDED_DB_PATH` 只认 hook 自己进程里的值**：命令前临时改这个变量，hook 判断的数据库位置可能和 CLI 实际用的不一致。

---

## 2. 待凭证验证

v1.0 里这些功能只在离线数据或假服务上测过，需要你提供凭证（或亲自操作）后才能确认：

- [ ] **#2 真实招聘网站抓取（Indeed、Google）**：只验证过 LinkedIn（5 条），其他站点的字段完整性和限速表现未知。
- [ ] **#3 Gmail 只读同步**：从授权到 `gmail sync --dry-run` 再到正式同步，整条链路还没在真实邮箱上跑过；顺带核实 §1.1 #4。
- [ ] **#4 面经搜索（Tavily / Exa + 网页抓取）**：搜索结果格式、免费额度和抓取成功率都未在真实 Key 上验证。
- [ ] **#5 真实网站上的 `/apply`**：Greenhouse、Lever、Workday 等真实申请页的填表覆盖率、提交确认页识别和回执保存未验证。
- [ ] **#6 通知渠道（飞书 / Slack / Discord / Telegram）**：只有 macOS 系统通知验证过，其他渠道只在模拟服务上测过。
- [ ] **#7 launchd 定时晨报**：安装和卸载只在假 `launchctl` 上测过，需要真实跑一个早上确认唤醒补跑和日志。
- [ ] **`run_daily.sh` 在 `--restricted` 下能否加载项目的 `/morning-brief`**（PROGRESS「需要我手动做」#4）：不能的话定时晨报整个不可用。
- [ ] **Obsidian 实机检查和 3 张真实截图**（「需要我手动做」#3）：现在 README 和使用指南里的总控台、看板、晨报图是 Chromium 静态预览，不是 Obsidian 实拍。
- [ ] **使用指南里缺的截图**：Obsidian 打开 vault、插件设置、Google Cloud 授权各步骤、OpenAI 用量上限页、求职 Chrome、
  `/apply` 核对清单（`USER_GUIDE.md` 里的 `screenshot-wanted` 注释）。

---

## 3. 候选改进

### 3.1 简历引擎

- [ ] **更严格的事实审计：名词和单位匹配**：「计数名词」改成按词干 + 单位对齐（engineers ≠ services，ms ≠ s），派生比例要求母版里有这个比例，补上 §1.1 #2 的缺口。
- [ ] **`resume ats --job` 和 `resume build` 的覆盖率对齐**：同一份简历，`build` 显示 67% → 61%，`ats --job` 显示 50% → 50%
  （`ats` 不读草稿里的 `target_keywords`），用户会以为数字算错了。
- [ ] **CERTIFICATIONS 章节和设计规范对齐**：两套模板会渲染 Certifications / Awards，但 `DESIGN_SYSTEM.md` 的 ATS 规则写着
  「章节名只用 Summary、Experience、Projects、Education、Skills」，二者要统一（改规范或改模板）。
- [ ] **`resume templates` 窄终端下的显示**：80 / 100 列时示例图路径被截断，`modern_clean` 一行出现两次「（默认）」。

### 3.2 CLI 与路径

- [ ] **共享的路径显示函数**：`vault board`、`resume build` 显示 vault 相对路径，`export excel`、`resume facts --out`、`resume preview`
  显示绝对路径；统一成一个 helper（vault 内显示相对路径，其他显示 `~/…`），也避免在终端里暴露用户名。
- [ ] **`resume build` 的「下一步」路径要能直接运行**：vault 不在默认位置（`LANDED_VAULT_PATH` 指向别处）时，提示的
  `landed resume preview vault/99_Attachments/…pdf` 找不到文件。
- [ ] **错误标题按场景区分**：`resume preview` 找不到 PDF、`resume ats` 岗位还没有简历时，标题都是「简历 PDF 生成失败」，
  但这两种情况根本没有在生成 PDF。
- [ ] **版本号**：工作区里 `landed --version` 仍是 `1.0.0a0`，发布前确认改成正式版本。

### 3.3 Obsidian 与设计系统

- [ ] **时间线格式和设计规范对齐**：CLI 写 `- **2026-12-19**：状态 Screen → Onsite（…）`，`DESIGN_SYSTEM.md` §8.2 写
  `- **2026-12-20** 状态 Applied → OA：…`，Dataview 查询和人眼都要适应两种格式。
- [ ] **截止日的显示格式**：`vault show` 显示「2026-12-24 OA 截止（还剩 5 天）」，而 DESIGN_SYSTEM §7.6 要求相对日期紧跟在
  日期后面（薪资已经改成 `$180k–$235k`）。
- [ ] **Excel 颜色来自设计令牌**：`excel_exporter.py` 里的 `174A80`、`1F5A99` 等是手抄的十六进制值，设计令牌一改就会不同步。
- [ ] **用真实截图替换静态预览**：见 §2，Obsidian 实际渲染（主题、行内标题、Dataview 版本）和静态预览可能有差别。
- [ ] **可选的「关闭行内标题」自动化**：现在要用户手动在设置里关，因为配置键名没有文档；如果后续确认了键名可以写进模板。

### 3.4 投递

- [ ] **browser-use 后端**：v1.0 已停用（`--engine` 只有 `playwright`，`BROWSER_USE_MODEL` 不会被使用）。v1.1.0 决定是在沙箱和
  同样的提交确认下重新启用，还是从配置和文档里彻底移除。
- [ ] **`/apply` 需要你时发通知**：遇到验证码、登录、开放题或提交未确认时推送一条通知（不含个人信息），你不用一直盯着终端。
- [ ] **确认码只给人看、由人输入**（§1.1 #9）：让「先写脚本再运行」这类绕过办法失效。
- [ ] **在 `doctor` 里显示 auto 模式是否生效**：v1.0 只在 `apply preflight` 的提醒里说「APPLY_MODE=auto 已忽略」和原因；
  `doctor` 可以直接显示 auto 来自哪个文件、这次是否生效。

### 3.5 邮件与日历集成

- [ ] **核实推广邮件过滤**（§1.1 #4）：在真实邮箱上确认 `-category:promotions` 生效。
- [ ] **减少每周重新授权**：评估把 OAuth 应用从测试状态发布的条件和代价（`gmail.readonly` 属于受限范围，可能需要 Google 审核），
  或者至少在授权到期前一天的晨报里提醒。
- [ ] **可选的只读 Google Calendar**（`calendar.readonly`）：读取面试日程，自动填 `/prep` 的日期和倒计时，少一个手动步骤。
- [ ] **可选的只读 Google Drive**（`drive.readonly` 或 `drive.file`）：从 Drive 读 JD 或面试材料；需要你先决定是否接入（「需要我手动做」#6）。

### 3.6 定时任务与时区

- [ ] **45 分钟时区的提示用词**：`doctor` 已能在找不到时区名时提示设置 `LANDED_TIMEZONE`，但 +05:45（`Asia/Kathmandu`）
  也写成「可能差半小时」，实际差 15 分钟；晨报的「今天」和 08:00 定时也要在这类时区下实测一次。
- [ ] **只在工作日运行的选项**：`schedule install --weekdays`，周末不消耗 Claude 额度。
- [ ] **Gmail 授权失效时的晨报提示更醒目**：现在只是一步「已跳过」，容易被忽略一整周。

### 3.7 文档

- [ ] **`COMMANDS.md`、`TROUBLESHOOTING.md` 和使用指南合并后统一校对**：三份文档分别在不同分支写成，交叉链接和错误码要逐个对一遍。
- [ ] **使用指南里剩下的 `verify-after-merge` 注释**：大部分已按真实输出核对并删掉；剩下的几条（简历 PDF 文件名、
  `resume --out` 的位置限制、Summary 句子的引用规则、同时像邀请和拒信 / Offer 的邮件）要等简历 / Gmail 分支合并后再核对。
- [ ] **英文版使用指南**：目前只有中文版。
