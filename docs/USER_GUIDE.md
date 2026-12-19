# Landed Agent 用户指南

> **草稿（Stage 5）**：目前只有「配置凭证」一章，内容是 Gmail 只读授权。其余章节和整体结构由 PM
> 在 Stage 10 补全，届时编号和交叉引用可能调整。

## 配置凭证

`/sync-gmail` 和 `landed gmail sync` 需要读取你的 Gmail。Landed Agent 只申请一个权限：
**`gmail.readonly`（只读）**，而且只读取邮件的发件人、主题、日期和摘要（snippet），不读正文；
它不会发送、删除、标记、归档或移动任何邮件。

整个过程大约 10 分钟，只需要做一次。你需要一个 Google 账号，并且已经在 Landed Agent 文件夹
（有 README.md 的那一层）里运行过下面的命令（安装 Gmail 相关依赖）：

```bash
uv sync --all-extras
```

### 两个文件只留在本机

- `credentials.json`：你在 Google Cloud 创建的客户端密钥（第 4 步下载）。
- `token.json`：授权后生成。**它等于你邮箱的只读钥匙**：拿到它的人可以读你的邮件主题和摘要。
  它的文件权限是 600（只有你能读），并且已写进 `.gitignore`。

credentials.json 和 token.json 只留在本机：不要发给任何人、上传网盘或提交 Git。
`scripts/check_privacy.py` 也会拦截它们。怀疑泄露时立刻按下面「撤销授权」操作，然后重新授权。

### 1. 创建项目

1. 打开 <https://console.cloud.google.com/> 并登录你要同步的 Google 账号。
2. 点顶部的项目选择器 →「新建项目」。
3. 项目名称随意（例如 `landed-agent`），「位置」保持默认 →「创建」。
4. 创建完成后，在项目选择器里**切换到这个新项目**（后面的步骤都在这个项目里做）。

### 2. 启用 Gmail API

1. 左侧菜单 →「API 和服务」→「库」。
2. 搜索 **Gmail API**，打开它，点「启用」。

没有启用这一项时，同步会报 403（「Gmail 拒绝了这次只读请求」）。

### 3. 配置 OAuth 同意屏幕

新版控制台里这一页叫 **Google Auth Platform**（「品牌塑造 / 目标对象 / 客户端 / 数据访问」几个子页面）；
旧版叫「API 和服务」→「OAuth 同意屏幕」。内容是一样的：

1. 应用名称随意（例如 `Landed Agent`），用户支持邮箱和开发者联系邮箱填你自己的邮箱。
2. 用户类型（目标对象）选 **外部（External）**。
3. 发布状态保持 **测试（Testing）**，不要点「发布应用」。
4. 在「测试用户」里点「添加用户」，**添加你自己的 Gmail 地址**。不在测试用户列表里的账号无法完成授权
   （浏览器会提示 access_denied）。
5. 「数据访问」/「范围」→「添加或移除范围」→ 搜索 `gmail.readonly` →
   **只勾选** `https://www.googleapis.com/auth/gmail.readonly` →「更新」→「保存」。
   不要勾选任何其他 Gmail 范围（`gmail.modify`、`gmail.send`、`mail.google.com` 等）：
   Landed Agent 会拒绝使用带有其他权限的 token。

### 4. 创建桌面客户端并下载 `credentials.json`

1. 「客户端」（旧版：「凭据」→「创建凭据」→「OAuth 客户端 ID」）→「创建客户端」。
2. 应用类型选 **桌面应用（Desktop app）**，名称随意 →「创建」。
   选成「Web 应用」时 Landed Agent 会提示类型不对，需要重新创建。
3. 在弹出的窗口里点「下载 JSON」。下载的文件名类似 `client_secret_1234….apps.googleusercontent.com.json`。
4. 把它放进 **Landed Agent 文件夹（有 README.md 的那一层）**，并改名为 `credentials.json`。
   macOS 的访达默认隐藏扩展名，改名时只输入 `credentials`，否则会变成 `credentials.json.json`。
   想放在别处时，在 `.env` 里设置 `GMAIL_CREDENTIALS_PATH=/你的/路径/credentials.json`。

### 5. 运行 `landed setup gmail`

在你自己的终端里（不是定时任务），在 Landed Agent 文件夹里运行：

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

### 6. 检查并试运行

先检查授权状态（不联网）：

```bash
uv run landed gmail status
```

一切正常时输出类似：

```text
Gmail 授权状态
  ✓  OAuth 客户端  credentials.json
  ✓  授权文件      token.json · 权限 600
  ✓  权限范围      gmail.readonly（只读）
     同步          回溯 14 天
✓ 已授权（只读），可以同步 Gmail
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

### 哪些内容会发给 OpenAI

大多数邮件由本机规则分类，不离开你的电脑。只有规则拿不准的邮件，并且你在 `.env` 里设置了
`OPENAI_API_KEY` 时，才会把这封邮件的**主题和摘要**（不含正文、发件人地址和附件）发给 OpenAI 的低价模型
做分类，花费记在 `cost_usd` 和每日预算里。看起来像在给 AI 下指令的邮件（疑似提示注入）永远不会发出去。
模型的判断本身不会改动任何岗位：没有本机规则佐证的邮件一律放进晨报的「待人工确认」。

不想发送任何邮件内容时：

```bash
uv run landed gmail sync --no-llm
```

`--no-llm` 只用本机规则；也可以不设置 `OPENAI_API_KEY`（这会同时关闭其他需要 OpenAI 的功能）。

### 授权 7 天后失效：如何重新授权

OAuth 应用处于 **测试（Testing）** 状态时，Google 签发的 refresh token **7 天后失效**。失效后同步会提示
「Gmail 授权已过期或已被撤销」（错误码 `missing_credential`），`landed gmail status` 会显示
「授权已过期，暂时不能同步 Gmail」。这时重新运行一次即可：

```bash
uv run landed setup gmail
```

token 看起来还有效，但你想换账号或重新授权时：

```bash
uv run landed setup gmail --force
```

重新授权会覆盖 `token.json`，已经处理过的邮件不会重复处理。保持测试状态最简单，代价就是大约每周重新授权一次。

### 撤销授权

怀疑 `token.json` 或 `credentials.json` 泄露时立刻撤销：

1. 打开 <https://myaccount.google.com/permissions>，找到你的应用 →「移除访问权限」。泄露的 token 随即失效。
2. 删除本机的 `token.json`。
3. 如果泄露的是 `credentials.json`：在 Google Cloud 控制台「客户端」页面删除这个客户端，按第 4 步新建一个。
4. 需要继续同步时，重新运行 `uv run landed setup gmail`。

### 定时任务（无人值守）

授权必须由你本人在浏览器里完成，所以设置了 `LANDED_HEADLESS=1` 的定时任务里，
`landed setup gmail` 会直接拒绝运行（退出码 5）。定时的晨报遇到授权失效时只会报告
`missing_credential`，等你回来在终端里运行 `uv run landed setup gmail`。

### 常见问题

| 现象 | 原因 | 处理 |
| :--- | :--- | :--- |
| 没有找到 Google OAuth 客户端文件 `credentials.json` | 还没做第 4 步，或文件不在 Landed Agent 文件夹 | 完成第 4 步，或设置 `GMAIL_CREDENTIALS_PATH` |
| 文件明明在，却提示找不到 | macOS 隐藏了扩展名，文件实际叫 `credentials.json.json` | 在终端运行 `ls` 查看，改名为 `credentials.json` |
| `credentials.json` 不是 Desktop app 类型 | 创建的是「Web 应用」客户端 | 按第 4 步重新创建「桌面应用」客户端 |
| 「Google 尚未验证此应用」页面没有「继续」 | 新版界面把按钮收起来了 | 点「高级」→「转至〈你的应用名称〉（不安全）」 |
| 浏览器提示 access_denied | 账号不在测试用户列表 | 第 3 步把自己的 Gmail 地址加为测试用户 |
| 等待浏览器授权超时 / 授权没有完成 | 5 分钟内没有完成授权，或本机端口被占用 | 重新运行 `uv run landed setup gmail`；浏览器打不开时加 `--no-browser` 复制链接 |
| Gmail 授权已过期或已被撤销 | 测试状态的授权 7 天后失效，或你撤销了授权 | 见上面「授权 7 天后失效」 |
| 没有安装 Gmail 相关依赖 | 没有安装可选依赖 | 在 Landed Agent 文件夹运行 `uv sync --all-extras` |
| Gmail 拒绝了这次只读请求（403） | 没有启用 Gmail API | 完成第 2 步，然后 `uv run landed setup gmail --force` |
| 包含只读以外的 Gmail 权限，已拒绝使用 | 授权时勾选了其他范围 | 撤销授权、删除 `token.json`，重新授权时只勾选 `gmail.readonly` |
| 授权文件没有记录授权范围 | `token.json` 不完整或被改过 | 重新运行 `uv run landed setup gmail`（会覆盖这个文件） |
| 授权文件其他用户也能读取 | `token.json` 权限不是 600 | 通常会自动修复；修复失败时运行 `chmod 600 token.json` |
| 同步提示某条查询达到 200 封上限 | 回溯期内的求职邮件太多 | 用 `--days` 缩短回溯天数，分几次同步 |
