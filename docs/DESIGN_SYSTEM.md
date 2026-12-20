# Landed Agent 设计系统（DESIGN_SYSTEM）

> **单一设计真相源。** Obsidian、简历 PDF、Excel、终端、通知、文档都按本文件实现，不另起炉灶。
> 版本 1.0 · 2026-12-19 · 维护者 `ui-ux-designer` · 决策记录见 `docs/adr/0004-design-system.md`
>
> 改色流程：先改本文件 §3 → 跑附录 A 的对比度回归测试 → 同步 `landed_agent.ui`（终端 / Excel / 通知）
> 和 `vault_template/.obsidian/snippets/landed.css`。**代码里不允许出现本文件以外的颜色值。**

| 消费方 | 读取什么 |
| :--- | :--- |
| `landed_agent.ui`（Python） | §3 色板 `PALETTE`、标签、图标；§8.1 Rich Theme；§8.4 Excel 样式；§8.5 通知格式 |
| `vault_template/.obsidian/snippets/landed.css` | §8.2 CSS 自定义属性（浅色 + 深色） |
| `templates/resume/{modern_clean,compact_pro}.{html,css}` | §4、§5、§8.3 |
| `.claude/commands/*.md` 与所有 CLI 文案 | §6 图标、§7 文案 |

---

## 1. 设计原则

| # | 原则 | Do（这样做） | Don't（别这样） |
| :-- | :--- | :--- | :--- |
| 1 | **一眼看懂**：每个界面先回答「现在怎么样、下一步做什么」 | 晨报标题写结论：「☀️ 晨报：7 天内 2 项截止或面试，待人工确认 1 项」 | 「晨报已生成」「Task completed」 |
| 2 | **处处一致**：同一状态在所有界面同名、同色、同图标 | OA 在 Obsidian、Excel、终端、通知里都是青色 `💻 OA` / `# OA` | 终端写 Assessment（黄色），Excel 写「笔试」（红色） |
| 3 | **层级克制**：每个界面最多三级字号；重点数字放大，次要信息弱化 | KPI 数字 1.75em 粗体，标签同正文字号的弱化色 | 一屏五种字号；每行都加 emoji |
| 4 | **反馈可操作**：错误说明怎么修；长任务有进度；成功说明结果在哪里 | `✗ … 下一步：运行 landed setup gmail` + 结果路径 | `Error: FileNotFoundError` + traceback |
| 5 | **安全感**：投递、邮件、花钱前先说「将要做什么 + 如何取消」，默认选项永远是安全的那个 | `[1 提交] [2 修改] [3 放弃（默认）]` | `Continue? [Y/n]`，回车即提交 |
| 6 | **无障碍 + 深浅色**：WCAG AA；状态永远是「文字 + 图标 + 颜色」三件套 | `🚫 Rejected` 红色徽章 | 只有一个红点 / 绿点 |
| 7 | **首次即完整**：示例 vault 打开就是「填好的样子」 | 虚构候选人 + 3 条示例岗位 + 已渲染的总控台 | 空表格和 `TODO: fill in` |

---

## 2. 品牌

### 2.1 名称

- 产品名 **Landed Agent**（两个单词，首字母大写）；口语简称 Landed。CLI 命令 `landed`，Python 包 `landed_agent`，GitHub 仓库 `AiRtoy01_LandedAgent`（本地文件夹名 `AIR01_LandedAgent`）。
- 不要写成：`LandedAgent`（仓库名除外）、`landed agent`、`Landed AI`、`LANDED`。
- 一句话：*An AI job-search agent that helps you go from searching to landed.* ／「从找工作到上岸，一路帮你。」
- 字标（v1 只用文字，无 logo 图片）：**Landed** 用 700 字重 + 品牌色，Agent 用 400 字重 + `ink-600`。终端横幅：`Landed Agent` 用 `ld.brand`，版本号用 `ld.muted`。
- 气质：**稳重、可靠、克制**。这个工具会碰邮件、钱和求职申请，视觉上不要活泼、不要渐变、不要庆祝动效。

### 2.2 品牌色与中性色

品牌主色 **Harbor Blue**（港湾蓝，「安全靠岸」的意思）；中性色是偏冷的 Slate Ink。

| Token | 浅色模式 | 深色模式 | 用途 |
| :--- | :--- | :--- | :--- |
| `brand` | `#1F5A99`（harbor-600，白底 7.05:1） | `#8CB4E0`（harbor-300，`#1E1E1E` 上 7.72:1） | 链接、主按钮、进度条、tier A、info |
| `brand-strong` | `#174A80`（harbor-700，9.02:1） | `#B3CDEB` | Excel 表头底色、modern_clean 简历强调色 |
| `brand-tint` | `#E6EFF8`（harbor-100） | `#1A2D44` | tier B / info 的浅底 |
| `databar` | `#5F93D0`（harbor-400；白底 3.20:1，上面的 ink-900 文字 5.55:1） | 同左 | Excel 数据条、非文字图形 |
| `accent` | `#0F766E`（Signal Teal，5.47:1） | `#5EC7B7`（8.20:1） | **只用于**品牌时刻（字标、README 头图）和终端里可复制的命令。不进徽章、表格、图表，以免和 OA 的青色混淆 |
| `text` | `#111827`（ink-900，17.74:1） | `#E6E9EE`（13.70:1） | 正文 |
| `text-muted` | `#6B7280`（ink-500，4.83:1，最浅的可用文字色） | `#A3ACB9`（7.27:1） | 元信息、标签、时间戳 |
| `text-secondary` | `#4B5563`（ink-600，7.56:1） | `#C2C8D0` | 次要正文 |
| `border` | `#DDE2E9`（ink-200） | `#3A3F47` | 分割线（装饰用，不承载信息） |
| `surface` | `#FFFFFF` | `#1E1E1E`（Obsidian 默认深色底） | 页面底色；**Obsidian 里不覆盖主题底色** |
| `surface-raised` | `#F7F8FA`（ink-50） | `#262A30` | 卡片、KPI 块 |
| `ink-300 / ink-400` | `#C3CAD4` / `#98A2B0` | `#4B5563` / `#6B7280` | 只用于边框、禁用态、图形；**不能用作文字**（< 4.5:1） |

完整色阶：harbor 50 `#EEF4FB` · 100 `#E6EFF8` · 200 `#B3CDEB` · 300 `#8CB4E0` · 400 `#5F93D0` · 500 `#2F70B8` · 600 `#1F5A99` · 700 `#174A80` · 800 `#123A64` · 900 `#0D2A49`；
ink 0 `#FFFFFF` · 50 `#F7F8FA` · 100 `#EEF1F5` · 200 `#DDE2E9` · 300 `#C3CAD4` · 400 `#98A2B0` · 500 `#6B7280` · 600 `#4B5563` · 700 `#374151` · 800 `#1F2937` · 900 `#111827`。

---

## 3. 语义状态色板（核心）

### 3.1 规则

1. **一个状态 = 一个标签 + 一个图标 + 一种颜色**，三者永远一起出现，绝不只靠颜色表达状态。
2. 标签有三种写法，按场景选，不能混用：

| 写法 | 格式 | 用在 |
| :--- | :--- | :--- |
| 机器值 | `Applied` | frontmatter、JSON、CLI 参数、Excel 状态列、Kanban 列匹配键 |
| 紧凑显示 | 图标 + English：`📤 Applied`（终端用字形：`→ Applied`） | 徽章、表格单元格、终端表格 |
| 完整显示 | 图标 + 中文 + English：`📤 已投递 Applied` | Kanban 列标题、图例、通知、错误文案、晨报 |

3. 同一组内（status / tier / level）颜色互不重复。跨组只在语义相同时复用：`Offer` = `success`，`Rejected` = `error`，tier `B` = `info` = 品牌浅底。
4. 徽章 = 浅色底 + 深色字（深色模式反过来：深色底 + 浅色字）。只有 tier `A` 是实心徽章（最高优先级）。
5. 下表每一对前景/背景色都达到 WCAG AA（≥ 4.5:1）。前景色单独放在页面底色上也达标：浅色前景在 `#FFFFFF` 上 ≥ 4.83:1（tier A 的白字除外，它只配自己的底色），在 `#F7F8FA` 上 ≥ 4.55:1；深色前景在 `#1E1E1E` 上 ≥ 6.40:1，在 `#282C34` 上 ≥ 5.38:1。

### 3.2 色板总表

对比度 = 前景色与它自己背景色的比值（WCAG 2.x）。rich 列写法：`深色终端` / `浅色终端`。Excel 列写法：`填充色` / `字色`（openpyxl 用 aRGB，前面加 `FF`）。

| Key | 中文 | Emoji | 字形 | 浅色前景 | 浅色背景 | 对比度 | 深色前景 | 深色背景 | 对比度 | rich 样式（深色 / 浅色） | Excel 填充 / 字色 |
| :--- | :--- | :-: | :-: | :--- | :--- | --: | :--- | :--- | --: | :--- | :--- |
| `Discovered` | 已发现 | 🆕 | `○` | `#4B5563` | `#EEF1F5` | 6.67 | `#B8C0CC` | `#2A2F37` | 7.34 | `"bold #B8C0CC"` / `"bold #4B5563"` | `EEF1F5` / `4B5563` |
| `Tailored` | 已定制 | 📄 | `✎` | `#5B3CC4` | `#F1EDFF` | 6.34 | `#C4B5FD` | `#2D2650` | 7.56 | `"bold #C4B5FD"` / `"bold #5B3CC4"` | `F1EDFF` / `5B3CC4` |
| `Applied` | 已投递 | 📤 | `→` | `#1D5BBF` | `#E8F1FD` | 5.58 | `#8EBBFF` | `#162E4F` | 6.96 | `"bold #8EBBFF"` / `"bold #1D5BBF"` | `E8F1FD` / `1D5BBF` |
| `OA` | 在线测评 | 💻 | `#` | `#0B6E80` | `#E2F4F7` | 5.21 | `#6DD3E3` | `#0E3640` | 7.45 | `"bold #6DD3E3"` / `"bold #0B6E80"` | `E2F4F7` / `0B6E80` |
| `Screen` | 初面 | 📞 | `☎` | `#875A00` | `#FCF2D4` | 5.38 | `#F0C35A` | `#3A2E0F` | 8.02 | `"bold #F0C35A"` / `"bold #875A00"` | `FCF2D4` / `875A00` |
| `Onsite` | 终面 | 🤝 | `◉` | `#A01D74` | `#FCEAF5` | 6.24 | `#F39BCF` | `#431A3A` | 7.19 | `"bold #F39BCF"` / `"bold #A01D74"` | `FCEAF5` / `A01D74` |
| `Offer` | 已获 Offer | 🛬 | `★` | `#11703D` | `#E3F4E9` | 5.39 | `#6FD69A` | `#123A25` | 7.10 | `"bold #6FD69A"` / `"bold #11703D"` | `E3F4E9` / `11703D` |
| `Rejected` | 未通过 | 🚫 | `×` | `#B42318` | `#FDECEA` | 5.75 | `#FF9B91` | `#47201D` | 6.94 | `"bold #FF9B91"` / `"bold #B42318"` | `FDECEA` / `B42318` |
| `Ghosted` | 无回音 | 🔇 | `…` | `#6A5D53` | `#F2EFEC` | 5.55 | `#CBBDB1` | `#35302B` | 7.12 | `"bold #CBBDB1"` / `"bold #6A5D53"` | `F2EFEC` / `6A5D53` |
| tier `A` | 必投精改 | 🥇 | `[A]` | `#FFFFFF` | `#1F5A99` | 7.05 | `#FFFFFF` | `#2B64A3` | 6.08 | `"bold #FFFFFF on #2B64A3"` / `"bold #FFFFFF on #1F5A99"` | `1F5A99` / `FFFFFF` |
| tier `B` | 常规投递¹ | 🥈 | `[B]` | `#1F5A99` | `#E6EFF8` | 6.06 | `#9CC3EE` | `#1A2D44` | 7.62 | `"bold #9CC3EE"` / `"bold #1F5A99"` | `E6EFF8` / `1F5A99` |
| tier `C` | 备选 | 🥉 | `[C]` | `#4B5563` | `#F3F4F6` | 6.87 | `#C2C8D0` | `#2C3036` | 7.87 | `"#C2C8D0"` / `"#4B5563"` | `F3F4F6` / `4B5563` |
| tier `Skip` | 忽略 | ⏭️ | `[-]` | `#6B7280` | `#FFFFFF` | 4.83 | `#9AA1AC` | `#1E1E1E` | 6.40 | `"#9AA1AC"` / `"#6B7280"` | 无填充 / `6B7280` |
| `success` | 成功 | ✅ | `✓` | `#11703D` | `#E3F4E9` | 5.39 | `#6FD69A` | `#123A25` | 7.10 | `"bold #6FD69A"` / `"bold #11703D"` | `E3F4E9` / `11703D` |
| `info` | 提示 | ℹ️ | `i` | `#1F5A99` | `#E6EFF8` | 6.06 | `#9CC3EE` | `#1A2D44` | 7.62 | `"#9CC3EE"` / `"#1F5A99"` | `E6EFF8` / `1F5A99` |
| `warning` | 注意 | ⚠️ | `!` | `#B04A0C` | `#FEF0E6` | 4.91 | `#FDB27D` | `#43260F` | 7.78 | `"bold #FDB27D"` / `"bold #B04A0C"` | `FEF0E6` / `B04A0C` |
| `error` | 错误 | ❌ | `✗` | `#B42318` | `#FDECEA` | 5.75 | `#FF9B91` | `#47201D` | 6.94 | `"bold #FF9B91"` / `"bold #B42318"` | `FDECEA` / `B42318` |

¹ DESIGN.md 里 B 写的是「自动投递」。界面上统一写「常规投递」，因为默认 `APPLY_MODE=assist`，最终提交永远要人工确认，不能让文案暗示会自动提交（铁律 4）。

### 3.3 漏斗分组

`Pipeline 准备中 → Active 进行中 → Outcome 已结束`。下表的顺序同时就是 Kanban 列顺序、Excel 状态排序键（0–8）和漏斗图顺序。

| 分组 | 中文 | 包含 status | 分组标题色 | 对应 KPI |
| :--- | :--- | :--- | :--- | :--- |
| Pipeline | 准备中 | Discovered → Tailored | `text-secondary` | 本周新增 |
| Active | 进行中 | Applied → OA → Screen → Onsite | `brand` | 已投递（`applied_date` 非空）、面试中（OA + Screen + Onsite） |
| Outcome | 已结束 | Offer · Rejected · Ghosted | `text` | Offer |

合法流转（错误文案要引用它）：`Discovered → Tailored → Applied → OA / Screen → Onsite → Offer / Rejected`（也可以 `Discovered → Applied`：用自己的简历投递），任何状态都可以转到 `Rejected` / `Ghosted`。

### 3.4 截止日期紧迫度

只对 Rejected / Ghosted 以外的岗位生效（Offer 的答复截止照常提醒）；超过 7 天的截止日不做任何高亮。面试日已经过去不算逾期：写「已过去 N 天」，不上紧迫度颜色。

| 紧迫度 | 条件 | 颜色 token | 文案 |
| :--- | :--- | :--- | :--- |
| `overdue` | `next_deadline < 今天` | `error` | 已逾期 N 天 |
| `soon` | 0–3 天 | `warning`（加粗） | 今天截止 / 明天截止 / 还剩 N 天 |
| `upcoming` | 4–7 天 | `info` | 还剩 N 天 |
| （无） | 面试日 < 今天（OA / Screen / Onsite 的面试，不是截止） | 不上色（正文色） | 已过去 N 天 |

---

## 4. 字体排印

**每个界面最多三级字号。** 元信息不新增字号，用 L3 字号 + 弱化色来区分。

| 界面 | L1 | L2 | L3 | 字体 | 补充 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| Obsidian | 1.75em / 700：KPI 数字；H1 用主题默认样式 | 1.15em / 600：H2 | 1em / 400：正文、表格、元信息（`--text-muted`） | 继承 Obsidian（`--font-text`），**不覆盖** | 数字用 `font-variant-numeric: tabular-nums`；徽章是组件，0.875em / 600 |
| 简历 modern_clean | 姓名 20pt / 700 | 章节标题 11pt / 700，全大写，字距 0.06em | 正文 10pt / 400；日期和地点也是 10pt，用 muted 色 | Source Sans 3 | 行高：姓名 1.1，正文 1.3 |
| 简历 compact_pro | 姓名 18pt / 600 | 章节标题 10pt / 600，全大写，字距 0.08em | 正文 9.5pt / 400 | IBM Plex Sans | 正文行高 1.22 |
| Excel | 14pt 粗体：只用于「漏斗统计」表标题 | 11pt 粗体：表头 | 11pt 常规：正文 | Calibri（中文由 Excel 自动回退到 等线 / 苹方） | 不用斜体 |
| 终端 | `bold`：结果行、面板标题、表头 | 常规：正文 | `ld.muted`：元信息、路径说明 | 用户的终端字体 | 不用斜体、闪烁、反色（tier A 徽章除外）；下划线只给链接用 |
| 通知 | 标题（平台自带粗体） | — | 要点 + 链接 | 平台默认 | |

简历字体栈（WeasyPrint 会内嵌子集化字体，文本层可选可搜）：

```css
/* modern_clean */  font-family: "Source Sans 3", "Source Sans Pro", "Helvetica Neue", Helvetica, Arial, sans-serif;
/* compact_pro  */  font-family: "IBM Plex Sans", "Helvetica Neue", Helvetica, Arial, sans-serif;
/* 两套都要：避免 fi/fl 连字被 ATS 读成一个怪字符 */
font-variant-ligatures: none; font-feature-settings: "liga" 0, "clig" 0; font-kerning: normal;
```

两套字体都是 SIL OFL 1.1，WOFF2 放在 `templates/resume/fonts/`（TTF 全套约 1.7 MB，WOFF2 只有 456 KB；两个渲染器都能读），附 `OFL.txt` 并写入 `NOTICE`。只有简历里出现中日韩字符时，才在字体栈末尾追加 `"PingFang SC", "Noto Sans CJK SC"`。

---

## 5. 间距与布局

### 5.1 4-pt 间距刻度（Obsidian 用 px，简历用 pt）

| Token | 值 | 用途 |
| :--- | :--- | :--- |
| `space-0.5` | 2 | **只用于**徽章上下内边距和简历 bullet 之间的间隙 |
| `space-1` | 4 | 图标与文字的间距；简历章节标题到首个条目的距离 |
| `space-2` | 8 | 表格单元格上下内边距；简历条目之间 |
| `space-3` | 12 | 卡片内边距（上下）、卡片间距、简历章节间距、bullet 缩进 |
| `space-4` | 16 | 卡片内边距（左右）、模块内分组 |
| `space-6` | 24 | Obsidian H2 段前间距 |
| `space-8` | 32 | 大模块分隔 |
| 圆角 | 4 / 8 / 999 | 小元素 / 卡片 / 徽章胶囊 |

### 5.2 简历网格（US Letter 8.5 × 11 in，单栏）

| 项 | modern_clean | compact_pro |
| :--- | :--- | :--- |
| `@page` 页边距 | `size: Letter; margin: 0.6in 0.7in` | `size: Letter; margin: 0.5in 0.55in` |
| 页眉 → 第一个章节 | 12pt | 8pt |
| 章节间距（标题上方） | 12pt | 8pt |
| 章节标题 → 内容 | 4pt（标题下边线下方 2pt padding） | 4pt |
| 条目之间 | 8pt | 4pt |
| 条目标题行 → bullet | 2pt | 2pt |
| bullet 缩进 / 间隙 | `padding-left: 12pt` 悬挂缩进 / 2pt | 12pt / 0 |
| 正文宽度 | 7.1in（约每行 95 字符） | 7.4in |

### 5.3 Obsidian

KPI 卡片内边距 `12px 16px`、间距 `12px`；callout 之间 1 个空行；表格单元格 `8px 12px`；徽章 `2px 8px`；H2 段前 `24px`、段后 `8px`。

### 5.4 Excel 列宽

`width = clamp(max(显示长度(表头), P90(显示长度(值))) + 2, 最小值, 最大值)`；显示长度里中文 / 全角字符算 2。各列最小值和最大值见 §8.4。不自动换行；表头行高 24pt，正文行高用默认值。

---

## 6. 图标与 Emoji

### 6.1 固定词表（加新 emoji 必须先改本表）

| Emoji | 含义 | Emoji | 含义 |
| :-: | :--- | :-: | :--- |
| 🎯 | 总控台 Dashboard | 🧠 | `/prep` 面试准备、`04_Interviews/` |
| 📋 | 投递进度看板 Board | ☀️ | `/morning-brief` 晨报、`05_Daily_Briefings/` |
| 🧭 | `/scout` 岗位雷达 | 🩺 | `landed doctor` / `/setup-check` 自检 |
| ✂️ | `/tailor` 定制简历 | 🏢 | 公司笔记 `03_Companies/` |
| 📨 | `/apply` 投递 | 👤 | 个人资料 `01_Profile_Base/` |
| 📬 | `/sync-gmail` 邮件同步 | 📊 | Excel 报表 · 🧾 投递回执 · 💰 LLM 花费 |

再加上 §3.2 里的 status / tier / level emoji。**Tasks 插件语法里的 emoji**（📅 截止、⏳ 计划、🛫 开始、✅ 完成日期、🔁 重复、⏫ 🔼 🔽 优先级）不受本词表限制，但只能出现在 Tasks 任务行里。

### 6.2 规则

1. 每个标题最多一个 emoji，放在开头，后面跟一个空格：`## 🧠 面试准备`。callout 标题不加 emoji（callout 自带图标）。
2. 正文不放装饰性 emoji。emoji 只做状态 / tier / level 的标记，后面必须紧跟文字标签，绝不单独出现。
3. 各界面：**简历零 emoji、零图标**；**Excel 零 emoji**（状态列是机器值）；**终端用字形不用 emoji**（emoji 宽度不稳定，会让表格错位）；**通知**只在标题开头放一个 emoji；commit message、代码标识符、JSON 里都不放 emoji；文件名里只有 `00_Dashboard/` 下的三个入口文件带 emoji：DESIGN.md 规定的两个总控台文件，加上新手引导 `👋 从这里开始.md`（让它在侧边栏排在最前）。
4. 带 VS16 的 emoji（✂️ ☀️ ⚠️ ℹ️ ⏭️）在源码里必须带上 `U+FE0F`，才能稳定显示成彩色 emoji。
5. 终端字形的 ASCII 兜底（stdout 编码不是 UTF-8 时用；`#`、`!`、`i`、`[A]` 本身就是 ASCII，保持不变）：`○`=`o`、`✎`=`~`、`→`=`>`、`☎`=`@`、`◉`=`*`、`★`=`$`、`×`=`-`、`…`=`.`、`✓`=`+`、`✗`=`x`。

---

## 7. 文案与语气

### 7.1 语气

- **简洁、冷静、可执行。** 先说结论，再说细节；对用户用「你」；不用感叹号；不责备用户（写「未找到 credentials.json」，不写「你没有配置」）。
- 用具体数字代替形容词：写「新增 12 个岗位」，不写「发现了很多岗位」。
- 按钮和选项用动词：提交 / 修改 / 放弃 / 打开。链接文字要说明去哪：写「打开今日晨报」，不写「点这里」。
- 每个空状态都给下一步：「未来 7 天没有截止。去 📋 看板挑一个 A 级岗位运行 `/tailor`。」

### 7.2 中英混排

- 中文与英文、数字之间加一个半角空格：`投递 3 个岗位`、`运行 landed doctor`。中文句子用全角标点，英文句子用半角标点。
- 专有名词保留原写法：Gmail、OA、Offer、PDF、ATS、LinkedIn。命令、路径、字段名用反引号包起来。
- 全大写和字间距只能用在英文上，绝不用在中文上。

### 7.3 错误文案（强制格式：发生了什么 / 为什么 / 下一步）

```text
✗ 无法读取 Gmail
  发生了什么  没有找到 Gmail 授权文件 credentials.json。
  为什么      首次使用要在 Google Cloud 创建一个只读（gmail.readonly）的 Desktop OAuth 客户端。
  下一步      按 DEPLOY_GUIDE「附录 B 配置凭证」创建并下载，然后运行 `landed setup gmail`。

✗ 今日 LLM 预算已用完，岗位评分已暂停
  发生了什么  今天已花费 $2.04，达到每日上限 $2.00；还有 38 个岗位未评分。
  为什么      预算护栏会在调用前拦截，防止意外扣费。已评分的 12 个岗位已保存到 vault/02_Jobs/。
  下一步      · 明天（本地时间 00:00）自动恢复；或
              · 在 .env 中调高 LLM_DAILY_BUDGET_USD 后重跑 `landed scout run`；或
              · 改用不花 OpenAI 额度的 `landed scout score --backend claude <raw.json>`

✗ 无法把「Stripe · Senior SWE」从 已发现 Discovered 改为 终面 Onsite
  发生了什么  这不是合法的状态流转，笔记没有做任何修改。
  为什么      Discovered 之后只能进入 Tailored（或 Rejected / Ghosted），顺序是 Tailored → Applied → OA/Screen → Onsite。
  下一步      如果这些步骤确实已经发生，请按顺序逐个设置（每一步都会写进时间线）：
              landed vault set-status stripe-swe-20261218 Tailored
```

`--json` 模式下出错输出 `{"ok": false, "error": {"code": "invalid_transition", "what": "…", "why": "…", "fix": "…"}}`，三个字段和上面三行一一对应（对应 `LandedError`）。Traceback 只在 `--verbose` 时显示。

**唯一的例外：推送通知里的出错消息**（§8.5）。「❌ 晨报未完成」只写「发生了什么」和固定的下一步「在终端运行 landed brief run 查看原因和修复方法」，不写「为什么」：原因里常有异常文本和本地路径，不能发到聊天渠道。完整的三行照常在终端和 `--json` 里给出。

### 7.4 成功文案：做了什么 + 结果在哪里 + 下一步

```text
✓ 简历已生成（1 页 · ATS 关键词覆盖率 62% → 88%）
  vault/99_Attachments/Resumes/2026-12-18_Stripe_SWE.pdf
  下一步：/apply stripe-swe-20261218
```

路径显示成相对 vault 根目录的路径，背后挂绝对路径的 `file://` 链接（rich `[link=…]`，支持 OSC 8 的终端可以直接点开）。

### 7.5 危险 / 花钱操作：将要做什么 + 如何取消

```text
! 将要做什么  用 OpenAI 给 120 个岗位评分
  预计花费    ≈ $0.18（今日已用 $0.42 / 上限 $2.00）
  如何取消    现在选 N 或按 Ctrl+C；中途取消会保留已评分的结果
  继续吗？[y/N]
```

- 默认选项永远是安全的那个（`N` / 放弃）。预计花费超过可配置阈值（默认 $0.50）时需要确认；`--yes` 和定时任务只打印不询问。
- 定时任务、安装 launchd 这类操作也要说明它**不会**做什么：「每天 08:00 运行晨报（只读，不会投递）· 取消：`landed schedule uninstall`」。

### 7.6 格式

| 类型 | 格式 | 示例 |
| :--- | :--- | :--- |
| 日期 | `YYYY-MM-DD`（数据和显示都用这个） | `2026-12-24` |
| 相对日期 | 跟在绝对日期后面的括号里 | `2026-12-24（还剩 3 天）`、`2026-12-19（今天）`、`2026-12-20（明天）`、`2026-12-17（已逾期 2 天）`、面试日已过：`2026-12-17（已过去 2 天）`；不带日期时写今天截止、明天截止 |
| 时间 | 24 小时制，本地时区 | `2026-12-26 10:00`；时间戳：`更新于 2026-12-19 08:02` |
| 时长 | 中文单位；跟在日期后面时用 ` · ` 隔开，OA 写「限时」 | `60 分钟`、`1 分 32 秒`、`2026-12-22（还剩 3 天）10:00 PT · 30 分钟`、`2026-12-24（还剩 5 天）· 限时 90 分钟` |
| 金额（LLM） | `$` + 两位小数；不足一美分写 `<$0.01` | `$1.23`、`$0.42 / $2.00` |
| 薪资 | `$` + k，区间用 en dash | `$185k–$240k` |
| 数字 | 千分位 | `1,234` |
| 百分比 | 覆盖率取整数；转化率保留 1 位小数 | `88%`、`12.5%` |
| 匹配分 | 0–100 的整数，不带 `%` 和 `/100` | `92`（表头写「匹配分」） |
| 简历日期（唯一例外） | 英文月份缩写 + en dash | `Jan 2023 – Present` |

### 7.7 固定用语

同一个东西在所有界面（终端、晨报、doctor、开始页、命令说明）用同一个说法，不换同义词。

| 说法 | 指什么 |
| :--- | :--- |
| 关键词和城市 | `Job_Preferences.md` 里的 `search.keywords` 和 `search.locations`，也就是岗位雷达的搜索条件。不写「关键词、地点」「搜索词」「地区」；签证、黑名单和薪资下限是筛选条件，不算在内，需要时另外点名 |

---

## 8. 各界面规范

### 8.1 终端（`rich`）

**主题选择**：`LANDED_THEME=auto|dark|light|ansi|none`（默认 `auto`）。`auto` 先读 `COLORFGBG` 的最后一段：0–6 或 8 → `dark`，其他数字 → `light`；读不到就用 `ansi`（交给用户的终端配色，这样最安全）。设置了 `NO_COLOR` 或 stdout 不是 TTY 时不输出任何样式（`--help` 也一样：在终端里也没有粗体和暗色，`ui.no_style()`）。

```python
# src/landed_agent/ui/theme.py —— 与 DESIGN_SYSTEM §3 / §8.1 一一对应，改色只改这里
from rich.theme import Theme

# key: (light_fg, light_bg, dark_fg, dark_bg)
PALETTE: dict[str, tuple[str, str, str, str]] = {
    "status.discovered": ("#4B5563", "#EEF1F5", "#B8C0CC", "#2A2F37"),
    "status.tailored": ("#5B3CC4", "#F1EDFF", "#C4B5FD", "#2D2650"),
    "status.applied": ("#1D5BBF", "#E8F1FD", "#8EBBFF", "#162E4F"),
    "status.oa": ("#0B6E80", "#E2F4F7", "#6DD3E3", "#0E3640"),
    "status.screen": ("#875A00", "#FCF2D4", "#F0C35A", "#3A2E0F"),
    "status.onsite": ("#A01D74", "#FCEAF5", "#F39BCF", "#431A3A"),
    "status.offer": ("#11703D", "#E3F4E9", "#6FD69A", "#123A25"),
    "status.rejected": ("#B42318", "#FDECEA", "#FF9B91", "#47201D"),
    "status.ghosted": ("#6A5D53", "#F2EFEC", "#CBBDB1", "#35302B"),
    "tier.a": ("#FFFFFF", "#1F5A99", "#FFFFFF", "#2B64A3"),
    "tier.b": ("#1F5A99", "#E6EFF8", "#9CC3EE", "#1A2D44"),
    "tier.c": ("#4B5563", "#F3F4F6", "#C2C8D0", "#2C3036"),
    "tier.skip": ("#6B7280", "#FFFFFF", "#9AA1AC", "#1E1E1E"),
    "level.success": ("#11703D", "#E3F4E9", "#6FD69A", "#123A25"),
    "level.info": ("#1F5A99", "#E6EFF8", "#9CC3EE", "#1A2D44"),
    "level.warning": ("#B04A0C", "#FEF0E6", "#FDB27D", "#43260F"),
    "level.error": ("#B42318", "#FDECEA", "#FF9B91", "#47201D"),
}
BASE: dict[str, dict[str, str]] = {
    "dark": {"ld.brand": "bold #8CB4E0", "ld.accent": "#5EC7B7", "ld.cmd": "bold #5EC7B7",
             "ld.muted": "#A3ACB9", "ld.border": "#4B5563", "ld.path": "#8CB4E0",
             "ld.title": "bold", "ld.th": "bold", "ld.num": "bold"},
    "light": {"ld.brand": "bold #1F5A99", "ld.accent": "#0F766E", "ld.cmd": "bold #0F766E",
              "ld.muted": "#6B7280", "ld.border": "#C3CAD4", "ld.path": "#1F5A99",
              "ld.title": "bold", "ld.th": "bold", "ld.num": "bold"},
}
PLAIN = {"tier.c", "tier.skip", "level.info"}  # 不加粗
SOLID = {"tier.a"}                              # 实心徽章


def build_theme(mode: str) -> Theme:
    """mode: "dark" | "light"。生成 ld.<key> 和 ld.<key>.badge 两组样式。"""
    i = 0 if mode == "light" else 2
    styles = dict(BASE[mode])
    for key, pal in PALETTE.items():
        fg, bg = pal[i], pal[i + 1]
        if key in SOLID:
            styles[f"ld.{key}"] = f"bold {fg} on {bg}"
        else:
            styles[f"ld.{key}"] = fg if key in PLAIN else f"bold {fg}"
        styles[f"ld.{key}.badge"] = f"{fg} on {bg}"
    brand = BASE[mode]["ld.brand"].removeprefix("bold ")
    styles |= {"bar.complete": brand, "bar.pulse": brand, "progress.spinner": brand,
               "bar.finished": PALETTE["level.success"][i], "progress.percentage": "bold",
               "progress.elapsed": BASE[mode]["ld.muted"], "progress.remaining": BASE[mode]["ld.muted"]}
    return Theme(styles)


ANSI = Theme({  # 跟随终端自身配色；.badge 变体与基础样式相同
    "ld.brand": "bold blue", "ld.accent": "cyan", "ld.cmd": "bold cyan", "ld.muted": "dim",
    "ld.border": "dim", "ld.path": "blue", "ld.title": "bold", "ld.th": "bold", "ld.num": "bold",
    "ld.status.discovered": "bold", "ld.status.tailored": "bold magenta",
    "ld.status.applied": "bold blue", "ld.status.oa": "bold cyan", "ld.status.screen": "bold yellow",
    "ld.status.onsite": "bold bright_magenta", "ld.status.offer": "bold green",
    "ld.status.rejected": "bold red", "ld.status.ghosted": "dim",
    "ld.tier.a": "bold reverse", "ld.tier.b": "bold", "ld.tier.c": "none", "ld.tier.skip": "dim",
    "ld.level.success": "bold green", "ld.level.info": "blue",
    "ld.level.warning": "bold yellow", "ld.level.error": "bold red",
})
```

> 实现前对照已安装的 `rich` 核对 `bar.*` 和 `progress.*` 这几个内置样式名（铁律 8）。创建 Console 时用 `Console(theme=…, highlight=False)`，避免 rich 自动给数字和路径乱上色。

**输出骨架**（每个命令都按这个顺序）：

1. 标题行（可选，只给长命令）：`Landed Agent · scout run` + `ld.muted` 时间。
2. 进度：预计超过 2 秒的任务都要有进度提示。总数已知用进度条（`SpinnerColumn`、描述、`BarColumn(bar_width=30)`、`MofNCompleteColumn`、`TimeElapsedColumn`），总数未知只用 spinner；`transient=True`；描述写成「正在抓取 LinkedIn（2/4）」。进度输出到 **stderr**。
3. **结果行（必须有）**：`✓` / `!` / `✗` + 结论，用 `ld.level.*` 样式，输出到 stdout。
4. 详情：缩进 2 格。路径用 `ld.path`，可复制的命令用 `ld.cmd`。
5. `下一步：…`（有下一步就写）。固定写成「下一步：」（全角冒号，`ui.NEXT_LABEL`；每个命令都用 `ui.print_next_step` 输出，不自己拼标签；要说明这一步是为哪一项时写成「下一步（简历母版等 2 项）：」，即 `context=`），折行后和冒号后的第一个字对齐；正文或提示行里有命令在冒号后放不下（例如很长的 `landed vault show <id>`）、比「下一步：」再缩进 2 格能放下时，「下一步：」单独一行，正文和提示行换到下一行、比「下一步：」再缩进 2 格；那里也放不下时不换，命令单独占一行超出也不断开。命令（`ld.cmd`，提示行里的也是）从不从中间断开；只有错误的三行（§7.3）用对齐的「下一步」一栏，不加冒号。

**终端里的中文换行**（结果行、详情、警告、错误、下一步和 `--help` 用同一套规则，`ui.break_offsets`）：两个汉字之间、汉字和英文之间可以断开；英文单词、`<占位符>`、反引号里的命令、路径、短的「…」引号（16 个字以内）和完整的状态（`未通过 Rejected`、`已获 Offer`）不拆开；句末标点不放在行首，开括号不放在行尾；数字和后面的量词在一起（`3 项`），比较符号和数字在一起（`≤ 2`）；不出现只有一两个汉字的行（`全）`、`3 项` 会从上一行拉下几个字，变成 `录齐全）`、`确认 3 项`；前面是英文单词或反引号命令时，放得下就连它一起移下来：`` `landed doctor` 确认。``，而不是 `确认。` 单独一行）。折行的内容从第一行正文的位置开始，不回到第 0 列。一行放不下的命令和路径不拆开，单独占一行（可以直接复制）。

**表格**：`Table(box=box.SIMPLE_HEAD, header_style="ld.th", show_edge=False, pad_edge=False)`；数字右对齐；长文本 `overflow="ellipsis", no_wrap=True, max_width=40`；最多 7 列。状态单元格写成 `Text.assemble((glyph, style), " ", (label, style))`，比如 `# OA`。tier A 渲染成 `" A "` 并用 `ld.tier.a`。终端宽度不够时按这个顺序删列：来源 → 地点 → 评级 → 匹配分（公司、岗位、状态、截止日始终保留）。`job_id` 从不删、从不截断：留着 `job_id` 这一列会把公司、岗位挤得比内容还窄时，它移到所在行的下一行单独显示（`ld.muted`，缩进 2 格；比终端还宽时折行），其余列再按上面的顺序删。表格为空时输出一行 muted 文字和下一步。

**面板**：`Panel(…, box=box.ROUNDED, title_align="left", border_style="ld.border", padding=(0, 1), expand=False)`。面板只用于两种场景：确认危险操作（`border_style="ld.level.warning"`）和多段汇总。普通结果不要套面板。

**命令帮助（`--help`）**：占位符只有一种写法，由 `cli_help.polish()` 统一生成，命令里不用逐个写 `metavar=`；显式写了 `metavar=` 时以它为准。

| 参数 | 占位符 | 例子 |
| :--- | :--- | :--- |
| 开关 | 不写 | `--dry-run` |
| 固定取值，连起来不超过 12 个字符 | 按规范大小写原样列出 | `--tier A\|B\|C\|Skip` |
| 固定取值，更长 | 中文名词；帮助文字后另起一行「可选：…」，不分大小写时注明 | `--status <状态>`，`可选：Discovered / … / Ghosted（不分大小写）` |
| 只有一个取值 | 这个值本身 | `--engine playwright` |
| 有固定格式 | 格式本身 | `<YYYY-MM-DD>`、`<HH:MM>`、`<KEY=TEXT>` |
| 数字 | `<N>`；有上限时写范围 | `--days <N>`、`--max-results <1–20>` |
| 标识符 | 字段名 | `<job_id>` |
| 文件、目录、其他文本 | 中文名词；知道是哪种文件就写出来 | `<文件>`、`<目录>`、`<路径>`、`<文本>`、`<草稿.json>`、`<PDF>` |

不出现 Python 的类型名和格式串：`<bool>`、`<str>`、`<list[…]>`、`<int range> [x>=1]`、`<%Y-%m-%d>`、`{ref}`、`CHANNEL`。用法行里的参数也写占位符：`landed vault set-status [OPTIONS] <job_id> <状态>`。

**建议命令里的占位符**（修复、下一步、晨报里的「确认后」）：不加引号的 `<占位符>` 在 shell 里是重定向，所以命令里有占位符时，最后一个词必须是占位符，选项写在前面：`landed vault set-status --force <job_id> <状态>`，不写 `<状态> --force`（照抄时 `> --force` 会写出一个名为 `--force` 的文件）。最后一个 `>` 后面没有文件名，整行就是语法错误，什么都不会运行。已知状态前的 `<job_id>` 加引号（`'<job_id>' Offer`），是一个不存在的岗位 ID。不用 `"…"` 当占位符：照抄会真的写进时间线，或建出一个叫「…」的岗位。

帮助文字先写中文，再写一句很短的英文：`时间线日期，默认今天。Timeline date.`（中文句末和英文之间自动补一个空格，方便折行）。最要紧的提醒放在最前面：`只预览：仍会联网，但不写入、不推送。`。补充说明另起一段（`\n\n`）；命令列表里只显示第一段。帮助文字按中文的习惯换行：两个汉字之间、汉字和英文之间都可以断开，英文单词和 `<占位符>` 不拆开；句末标点（。，、；：）」）不放在行首，开括号（（「）不放在行尾；不用「…」截断。不出现只有一两个汉字的行（段落末行也一样：`知。` 会从上一行拉下一两个字，变成 `送通知。`）。每个命令的 `--help` 在 60 列和 80 列下都要完整（`tests/test_cli_help.py` 逐个检查）。`--help -h` 写「显示帮助。Show this help.」。Typer 自动加的标记也写中文：`[必填]`、`[默认 auto]`、`[环境变量 NAME]`、`（已弃用）`。

**用法错误**（值写错、缺参数、选项后面缺值、开关后面跟了值、未知的选项或子命令、多了参数）：和其他错误一样用 §7.3 的三行，标题「命令参数有误」，退出码 2，不显示 Click 的英文提示框；「下一步」指向出错的那个命令的 `--help`。全局选项（`--json`、`-v`、`--verbose`）写在子命令后面时，提示把它移到 `landed` 后面；其他错误不提全局选项。多了参数时，只有多出来的词像是前一个选项的值，才举加引号的例子（用这个选项本身）。`--json` 时 `code` 是 `usage_error`（命令自己定义的更具体：`invalid_date`、`invalid_stage`、`invalid_time` 等），`details` 的键见 INTERFACES.md「Usage errors」：`param`、`option`、`placeholder`、`value`、`allowed`、`extra`、`command`、`suggestions`；`landed --json vault` 这类缺子命令的情况，stdout 也只有这个 JSON。错误里引用的用户输入先转义控制字符（ESC 显示成 `\x1b`，双向控制符显示成 `\u202e`），不让它清屏、改颜色或打乱这一行；`details` 里保留原样。所有错误面板、警告和提示都这样转义（不只用法错误：笔记、网页、邮件里的文字也会出现在错误里）。

```text
✗ 命令参数有误
  发生了什么  `--status` 的值不对：`bogus`。
  为什么      可选值：Discovered / Tailored / Applied / OA / Screen / Onsite /
              Offer / Rejected / Ghosted（不分大小写）。
  下一步      换成其中一个，例如 `--status Discovered`；运行
              `landed vault list --help` 查看用法。
```

**`--json`**：完全绕过 rich。stdout 只输出一个 JSON（`ensure_ascii=False`，中文原样输出；控制字符和双向控制符一律写成 `\uXXXX`，结构为扁平的 `{"ok": true, …字段}`，出错为 `{"ok": false, "error": {…}}`，见 `docs/dev/INTERFACES.md` §0），不输出颜色、spinner、进度；日志只在 `--verbose` 时输出到 stderr。

`landed doctor` 的样子：

```text
Landed Agent 环境自检                                   2026-12-19 08:02
  ✓ Python 3.12.1
  ✓ vault  ~/…/01LandedAgent/vault（6 个目录齐全）
  ! WeasyPrint 系统依赖  未找到 pango，简历 PDF 无法生成
      修复：brew install pango
  i Gmail  未设置（可选）：还没有 credentials.json 和授权
      启用：uv run landed setup gmail
            需要同步 Gmail 时再设置（只读授权）
结果：8 项正常 · 1 项可选未启用 · 1 项警告 · 0 项需要修复
```

`/apply` 提交前的确认界面（SubmitGuard 处于 `REVIEW_REQUIRED` 状态）：

```text
╭─ ! 需要你确认：即将提交申请 ───────────────────────────────────────╮
│ 将要做什么  向 Stripe 提交「Senior Software Engineer, Payments」    │
│ 简历        vault/99_Attachments/Resumes/2026-12-18_Stripe_SWE.pdf  │
│ 已填字段    18 项（完整列表见面板下方）                             │
│ 待确认问题  1 项：Why Stripe?（草稿来自 Fact Bank，见下方）         │
│ 截图        vault/99_Attachments/Receipts/…/review.png              │
│ 如何取消    选 3 或按 Ctrl+C；浏览器停在当前页，不会提交             │
╰─────────────────────────────────────────────────────────────────────╯
  1 提交   2 修改   3 放弃（默认）
  请选择 [1/2/3] (3):
```

### 8.2 Obsidian

**页面级 CSS 类**：总控台 frontmatter 写 `cssclasses: [landed-dashboard]`，晨报写 `cssclasses: [landed-note, landed-briefing]`，其他模板笔记写 `cssclasses: [landed-note]`。总控台在阅读和编辑视图都隐藏 Properties，晨报只在阅读视图隐藏；`landed.css` 用的是 Obsidian 文档里的 CSS 变量 `--metadata-display-reading` / `--metadata-display-editing`（LIBRARY_APIS §18.4）。标题层级：每篇笔记只有一个 H1，章节用 H2；H3 只用在 prep 文档的题目列表里，样式和正文同字号加粗，不算新的字号层级。

**callout 用法**（同一种用途只用一种 callout；标题用中文且不超过 12 字，可带数量，比如「今日待办（3）」；不嵌套；长参考内容用 `-` 默认折叠）：

| 用途 | callout |
| :--- | :--- |
| 页面结论 / 一页速览：晨报开头、匹配度诊断、prep 速览 | `[!summary]` |
| 今日待办、倒计时复习计划（里面放 Tasks 任务行） | `[!todo]` |
| 7 天内截止与面试；需要注意的事项 | `[!warning]` |
| 已逾期、fact_audit 不通过、同步出错 | `[!danger]` |
| 待人工确认（低置信度 / 匹配不上的邮件）；总控台的「待人工确认」Tasks 查询 | `[!question]` |
| STAR 话术建议、面试技巧 | `[!tip]` |
| 背景信息、来源列表（标注「多源印证」「单一来源」或「单一来源 · 同一网站」+ 抓取日期；没抓取过的来源不写日期） | `[!info]` |
| 示例回答 | `[!example]` |
| 原始 JD 归档 | `[!quote]-`（默认折叠） |
| 拿到 Offer、流程完成 | `[!success]` |

**备战手册的标签**：
- **来源**：「多源印证」表示至少两个不同网站都提到；「单一来源」表示只有一个网站提到；同一网站的多个页面合起来只算一个网站，标「单一来源 · 同一网站」。标着「疑似提示注入」或「没有抓取记录」的页面不计入。
- **STAR 匹配度**：写成「强 0.72」这样，标签后面跟分数。强 ≥ 0.60，中 ≥ 0.35，弱 < 0.35。图例和第一次出现的分数放在一起。
- **首屏**：H1 之后先放 `[!summary]`，里面依次写岗位、面试或截止时间（「2026-12-22（还剩 3 天）10:00 PT · 30 分钟」）、今天要做、优先准备、情报、STAR，有情报质量提示时最后加一行「提示：N 条情报质量提示，见 [[#来源]]」。用 `--force` 越过公司不符时，「注意」行放最前。情报质量提示放在来源下面，用默认折叠的 `[!warning]-`。

**时间线条目**（倒序，一行一条）：`- **2026-12-20** 状态 Applied → OA：收到 HackerRank OA 邀请（截止 2026-12-24，60 分钟）`。

**总控台首屏**（约 900px 高，不滚动就能看到 KPI、今日待办和最近截止；960 × 900 和 700px 宽都要量）：

```text
┌──────────────────────────────────────────────────────────────────────┐
│ 🎯 求职总控台                                              (H1)       │
│ 更新于 2026-12-19 08:02 · 数据来自 02_Jobs · 打开今日晨报  (muted)    │
│ ▌info  使用提示 ›                              (`[!info]-` 默认折叠) │
│ ┌────────────┐ ┌────────────┐ ┌────────────┐ ┌────────────┐          │
│ │ 12         │ │ 9          │ │ 2          │ │ 0          │  ← L1 数字 │
│ │ 本周新增   │ │ 已投递     │ │ 面试中     │ │ Offer      │  ← muted  │
│ └────────────┘ └────────────┘ └────────────┘ └────────────┘          │
│ ▌todo  今日待办                                                       │
│ ▌ ☐ Stripe OA：刷 2 道练习题 📅 2026-12-19                            │
│ ▌ 列表为空表示今天没有到期任务；备战手册里的复习任务到期后会出现在这里…   │
│ ▌warning  7 天内截止与面试                                             │
│ ▌ 截止/面试日           公司（悬停看岗位） 事项      状态     备战手册  │
│ ▌ 2026-12-18（已逾期 1 天） Notion        补充材料  📤 Applied —       │
│ ▌ 2026-12-24（还剩 5 天）   Stripe        OA 截止   💻 OA     备战手册  │
├──────────────────────────── 首屏到此 ────────────────────────────────┤
│ ▌question  待人工确认（Tasks：所有晨报 `## 待人工确认` 下没勾的项）     │
│ ## 漏斗       阶段 · 中文 · 累计到达 · 占已发现 · 上一阶段转化率        │
│ ## 岗位（按评级）  A / B / C 三组表：公司 · 岗位 · 匹配分 · 状态 · 截止/面试日 │
│ ## 最近动态   最近 10 条时间线                                         │
└──────────────────────────────────────────────────────────────────────┘
```

截止/面试日一列合并日期和倒计时：「2026-12-22（还剩 3 天）」；已经过去的面试写「已过去 N 天」，不算逾期，也不上色。7 天内截止和按评级的岗位表只排除 Rejected / Ghosted，Offer 的答复截止照常显示。7 天内截止表只给公司加链接，岗位放在链接的 `title` 里（悬停可见），表格因此窄一些。备战手册一列：有文档就链接；OA / 面试还没到、没有文档时写「待生成」，面试已经过去写「—」（没有要准备的了）。

窄屏时的实际表现（`scripts/obsidian_preview.py` 的 Chromium 预览量过 960 / 700 / 600 / 400px）：日期和「（还剩 N 天）」是两个不换行的片段，列宽不够时只在两者之间换行，不会把日期或倒计时拆开，700px 及更窄时这一列是两行（总控台和晨报都一样，晨报的岗位列较长，960px 下也是两行）；公司名可以在空格处换行。总控台的每张表都包在 `.ld-scroll` 里，晨报的表格本身是可横向滚动的块：表格比笔记宽时在自己的框里左右滚动，页面本身不会变宽（400px 下 7 天表约 476px 宽，放在 300px 的框里滚动；700px 和 600px 下不用滚动）。

**待人工确认**：总控台用 `> [!question] 待人工确认` 放一个 Tasks 查询（`not done` · `path includes 05_Daily_Briefings` · `heading includes 待人工确认` · `sort by path reverse`），列出所有晨报里还没处理的项；晨报文件名以日期开头，所以按路径倒序就是最新的晨报在前（LIBRARY_APIS §18.1）。查询下面的说明写「所有晨报里还没勾选的……最新的晨报在前」，不写「今天」。晨报里 `## 待人工确认` 下的任务列表**故意不放进 callout**（刻意偏离上面「待人工确认用 `[!question]`」的规则）：Tasks 不读取 callout 里的标题，而且在 Live Preview 里勾选 callout 里的任务有已知问题（Tasks issue #1768，见 LIBRARY_APIS §18.1），放在 callout 外面才能在晨报和总控台里都可靠地勾选。`gmail sync` 写入的 `[!question]` callout（Stage 5）仍在这个 H2 下面，所以总控台的查询照样能按标题找到它们。

Dataview 和 Excel 里同含义的列必须同名：公司、岗位、评级、匹配分、状态、截止/面试日、投递日（Dataview 另有「备战手册」）。岗位表要过滤掉 `tier = "Skip"`。注意：DESIGN.md 示例查询里的 `status != "Skip"` 应该改成 `tier != "Skip"`，因为 Skip 是 tier 不是 status。每个区块为空时显示空状态文案（§7.1）。

徽章 HTML（DataviewJS 生成；emoji 用 `aria-hidden` 包起来，屏幕阅读器只读文字）：

```js
const ICON = {Discovered:"🆕",Tailored:"📄",Applied:"📤",OA:"💻",Screen:"📞",Onsite:"🤝",Offer:"🛬",Rejected:"🚫",Ghosted:"🔇"};
const badge = s => `<span class="ld-badge" data-ld="status-${s.toLowerCase()}"><span aria-hidden="true">${ICON[s]}</span> ${s}</span>`;
// 查表前先确认 s 是字符串、并且是 ICON 自己的键：typeof s === "string" && Object.hasOwn(ICON, s)
// KPI：<div class="ld-kpis"><div class="ld-kpi"><span class="ld-kpi__value">12</span><span class="ld-kpi__label">本周新增</span></div>…</div>
// 截止/面试日（显示为「2026-12-22（还剩 3 天）」）：
//   <span class="ld-countdown" data-ld="soon">2026-12-22</span><span class="ld-countdown" data-ld="soon">（还剩 3 天）</span>
// 已经过去的面试不带 data-ld：<span class="ld-countdown">2026-12-17</span><span class="ld-countdown">（已过去 2 天）</span>
```

**Kanban**（`📋 投递进度看板.md`，名字统一叫「投递进度看板」）：9 状态列 + 1 说明列。第一列是说明列 `## ℹ️ 只读看板`，不对应任何状态，里面只有一张卡片：「拖动卡片不会修改岗位状态」、改状态的命令和「卡片和列在刷新时按岗位笔记重写，自己的内容请写进晨报的「我的笔记」」三行，因为在看板里拖动卡片**不会**改变 frontmatter，看板每次都整份重新生成；Kanban 插件重新保存时会丢掉列外面的文字，所以说明只能放在列里。刷新前如果旧看板里有生成器不会写的行（手动加的卡片或列、勾选过的卡片），先把旧文件另存到 `vault/.landed/board/backup/<看板名>.<YYYYMMDD-HHMMSS>.md`（时间按 `LANDED_TIMEZONE`）再重写：`vault board`、`vault set-status`、`vault new-job` 都打印同一条警告、备份路径和「备份在隐藏的 .landed 文件夹里：访达里按 ⌘⇧. 显示」，JSON 里是 `backup_path` / `board_backup_path`（相对 vault 的路径），晨报的「看板」步骤显示为需要注意。不备份的情况：用户只是拖动了生成的卡片；Kanban 自己改写的设置块（`%% kanban:settings`，比如折叠了一列）；在生成的卡片里改了文字（卡片的第二行可以是任何文字，这样岗位改名或删除后旧卡片不会被当成手写内容，代价是卡片里手改的文字会被直接覆盖，说明卡片因此写「按岗位笔记重写」）。生成器的措辞变了（列标题、说明卡片）时，每个现有看板会在下次刷新时备份一次。看板是符号链接、没有读取权限或不是 UTF-8 文本时，不读、不备份、不重写，命令报一条 what / why / fix 错误（`vault set-status` / `new-job` 里只是一条「看板没有刷新」警告）。后面 9 列与 status 一一对应，按 §3.3 的顺序排列，列标题用完整显示写法，比如 `## 📤 Applied · 已投递`（代码按其中的 English 机器值匹配）；中文名本身已含 English 时不重复，Offer 列写 `## 🛬 已获 Offer`。`Rejected`、`Ghosted` 两列默认折叠（`list-collapse` 每列一项，共 10 项）。用户把卡片拖到别的列以后，下次 `landed vault board` 会按 frontmatter 把它放回原列。卡片固定三行，不放 emoji、标签和薪资：

```markdown
- [ ] 拖动卡片不会修改岗位状态<br>改状态：`landed vault set-status <job_id> <状态>`<br>卡片和列在刷新时按岗位笔记重写，自己的内容请写进晨报的「我的笔记」
- [ ] [[2026-12-18_Stripe_Senior_SWE|Stripe]]<br>Senior SWE, Payments<br>匹配 92 · A @{2026-12-24}
```

第一行是公司（链接到岗位笔记），第二行是岗位（超过 32 个字符就用 `…` 截断），第三行是匹配分和评级；没有截止日就省略 `@{}`，Rejected / Ghosted 的卡片也不放日期（Offer 保留答复截止）。换行写法和 `@{}` 日期写法已对照 Kanban 插件 2.0.51 核对（LIBRARY_APIS §18.2）。

**CSS snippet**（`.obsidian/snippets/landed.css`，可直接粘贴）：

```css
.theme-light {
  --ld-brand: #1F5A99; --ld-brand-tint: #E6EFF8; --ld-databar: #5F93D0;
  --ld-status-discovered-fg: #4B5563; --ld-status-discovered-bg: #EEF1F5; --ld-status-tailored-fg: #5B3CC4; --ld-status-tailored-bg: #F1EDFF;
  --ld-status-applied-fg: #1D5BBF; --ld-status-applied-bg: #E8F1FD; --ld-status-oa-fg: #0B6E80; --ld-status-oa-bg: #E2F4F7;
  --ld-status-screen-fg: #875A00; --ld-status-screen-bg: #FCF2D4; --ld-status-onsite-fg: #A01D74; --ld-status-onsite-bg: #FCEAF5;
  --ld-status-offer-fg: #11703D; --ld-status-offer-bg: #E3F4E9; --ld-status-rejected-fg: #B42318; --ld-status-rejected-bg: #FDECEA;
  --ld-status-ghosted-fg: #6A5D53; --ld-status-ghosted-bg: #F2EFEC; --ld-tier-a-fg: #FFFFFF; --ld-tier-a-bg: #1F5A99;
  --ld-tier-b-fg: #1F5A99; --ld-tier-b-bg: #E6EFF8; --ld-tier-c-fg: #4B5563; --ld-tier-c-bg: #F3F4F6;
  --ld-tier-skip-fg: #6B7280; --ld-tier-skip-bg: transparent; --ld-level-success-fg: #11703D; --ld-level-success-bg: #E3F4E9;
  --ld-level-info-fg: #1F5A99; --ld-level-info-bg: #E6EFF8; --ld-level-warning-fg: #B04A0C; --ld-level-warning-bg: #FEF0E6;
  --ld-level-error-fg: #B42318; --ld-level-error-bg: #FDECEA;
}
.theme-dark {
  --ld-brand: #8CB4E0; --ld-brand-tint: #1A2D44; --ld-databar: #5F93D0;
  --ld-status-discovered-fg: #B8C0CC; --ld-status-discovered-bg: #2A2F37; --ld-status-tailored-fg: #C4B5FD; --ld-status-tailored-bg: #2D2650;
  --ld-status-applied-fg: #8EBBFF; --ld-status-applied-bg: #162E4F; --ld-status-oa-fg: #6DD3E3; --ld-status-oa-bg: #0E3640;
  --ld-status-screen-fg: #F0C35A; --ld-status-screen-bg: #3A2E0F; --ld-status-onsite-fg: #F39BCF; --ld-status-onsite-bg: #431A3A;
  --ld-status-offer-fg: #6FD69A; --ld-status-offer-bg: #123A25; --ld-status-rejected-fg: #FF9B91; --ld-status-rejected-bg: #47201D;
  --ld-status-ghosted-fg: #CBBDB1; --ld-status-ghosted-bg: #35302B; --ld-tier-a-fg: #FFFFFF; --ld-tier-a-bg: #2B64A3;
  --ld-tier-b-fg: #9CC3EE; --ld-tier-b-bg: #1A2D44; --ld-tier-c-fg: #C2C8D0; --ld-tier-c-bg: #2C3036;
  --ld-tier-skip-fg: #9AA1AC; --ld-tier-skip-bg: transparent; --ld-level-success-fg: #6FD69A; --ld-level-success-bg: #123A25;
  --ld-level-info-fg: #9CC3EE; --ld-level-info-bg: #1A2D44; --ld-level-warning-fg: #FDB27D; --ld-level-warning-bg: #43260F;
  --ld-level-error-fg: #FF9B91; --ld-level-error-bg: #47201D;
}
.ld-badge { display: inline-flex; align-items: center; gap: 4px; padding: 2px 8px; border-radius: 999px;
  font-size: 0.875em; font-weight: 600; line-height: 1.4; white-space: nowrap;
  color: var(--_fg); background: var(--_bg); font-variant-numeric: tabular-nums; }
.ld-badge[data-ld="status-discovered"] { --_fg: var(--ld-status-discovered-fg); --_bg: var(--ld-status-discovered-bg); }
.ld-badge[data-ld="status-tailored"]   { --_fg: var(--ld-status-tailored-fg); --_bg: var(--ld-status-tailored-bg); }
.ld-badge[data-ld="status-applied"]    { --_fg: var(--ld-status-applied-fg); --_bg: var(--ld-status-applied-bg); }
.ld-badge[data-ld="status-oa"]         { --_fg: var(--ld-status-oa-fg); --_bg: var(--ld-status-oa-bg); }
.ld-badge[data-ld="status-screen"]     { --_fg: var(--ld-status-screen-fg); --_bg: var(--ld-status-screen-bg); }
.ld-badge[data-ld="status-onsite"]     { --_fg: var(--ld-status-onsite-fg); --_bg: var(--ld-status-onsite-bg); }
.ld-badge[data-ld="status-offer"]      { --_fg: var(--ld-status-offer-fg); --_bg: var(--ld-status-offer-bg); }
.ld-badge[data-ld="status-rejected"]   { --_fg: var(--ld-status-rejected-fg); --_bg: var(--ld-status-rejected-bg); }
.ld-badge[data-ld="status-ghosted"]    { --_fg: var(--ld-status-ghosted-fg); --_bg: var(--ld-status-ghosted-bg); }
.ld-badge[data-ld="tier-a"]            { --_fg: var(--ld-tier-a-fg); --_bg: var(--ld-tier-a-bg); }
.ld-badge[data-ld="tier-b"]            { --_fg: var(--ld-tier-b-fg); --_bg: var(--ld-tier-b-bg); }
.ld-badge[data-ld="tier-c"]            { --_fg: var(--ld-tier-c-fg); --_bg: var(--ld-tier-c-bg); }
.ld-badge[data-ld="tier-skip"] { --_fg: var(--ld-tier-skip-fg); --_bg: var(--ld-tier-skip-bg);
  border: 1px dashed var(--background-modifier-border); }
a.tag[href="#tier-A"] { color: var(--ld-tier-a-fg); background: var(--ld-tier-a-bg); }
a.tag[href="#tier-B"] { color: var(--ld-tier-b-fg); background: var(--ld-tier-b-bg); }
a.tag[href="#tier-C"] { color: var(--ld-tier-c-fg); background: var(--ld-tier-c-bg); }
.ld-countdown[data-ld="overdue"]  { color: var(--ld-level-error-fg); font-weight: 600; }
.ld-countdown[data-ld="soon"]     { color: var(--ld-level-warning-fg); font-weight: 600; }
.ld-countdown[data-ld="upcoming"] { color: var(--ld-level-info-fg); }
.ld-kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 12px; margin: 16px 0 24px; }
.ld-kpi { padding: 12px 16px; border: 1px solid var(--background-modifier-border); border-radius: 8px;
  background: var(--background-secondary); }
.ld-kpi__value { display: block; font-size: 1.75em; font-weight: 700; line-height: 1.2; font-variant-numeric: tabular-nums; }
.ld-kpi__label { display: block; color: var(--text-muted); }
.landed-dashboard h2, .landed-note h2 { font-size: 1.15em; font-weight: 600; margin: 24px 0 8px; }
.landed-note h3 { font-size: 1em; font-weight: 600; }
.landed-dashboard table { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; }
.landed-dashboard th { text-align: left; font-weight: 600; color: var(--text-muted);
  padding: 8px 12px; border-bottom: 1px solid var(--background-modifier-border); }
.landed-dashboard td { padding: 8px 12px; border-bottom: 1px solid var(--background-modifier-border); vertical-align: top; }
.landed-dashboard tr:hover td { background: var(--background-modifier-hover); }
```

表格规则：最多 7 列；Markdown 表格的数字列用 `---:` 右对齐；状态列显示徽章；不用斑马纹（状态色已经提供了足够的视觉节奏）。

### 8.3 简历 PDF

**两套模板都要遵守**：单页 US Letter；单栏的真实文本，不用表格或多栏排版，不用图片、图标、照片、技能进度条，也不用隐藏关键词；联系方式写在正文里，**不放**页眉页脚（`@top-*` / `@bottom-*`），因为有些 ATS 会忽略页眉页脚区域；章节名只用 Summary、Experience、Projects、Education、Skills；左对齐，不两端对齐，`hyphens: manual`；`<html lang="en">`，PDF 标题设为 `Jane Doe — Résumé`。DOM 顺序就是阅读顺序：条目标题在前，右对齐的日期在后（用 flex `justify-content: space-between`，日期加 `white-space: nowrap`）。链接去掉协议显示（`linkedin.com/in/janedoe`），颜色和正文相同、不加下划线，但保留 PDF 超链接。

**黑白打印**：所有文字对比度 ≥ 7:1——ink `#1A1A1A`（17.4）、muted `#4D4D4D`（8.45）、modern_clean 的强调色 `#174A80`（9.02，打印出来是深灰）。分割线 ≥ 0.5pt。不用颜色单独表达任何信息。

| 项 | `modern_clean`（默认） | `compact_pro` |
| :--- | :--- | :--- |
| 适用 | 最 ATS 友好，留白充足；经历 1–8 年 | 信息密度高；经历或项目较多时用 |
| 字体 | Source Sans 3，400 / 600 / 700 | IBM Plex Sans，400 / 600 |
| 页眉 | 姓名左对齐 20pt / 700，颜色 `#174A80`；下一行是联系方式，10pt muted，用 ` · ` 分隔，最多 5 项：`Seattle, WA · jane@example.com · (555) 010-0123 · linkedin.com/in/janedoe · github.com/janedoe` | 姓名 18pt / 600 ink 在左；联系方式 9.5pt muted 分两行右对齐（flex，DOM 里在姓名后面） |
| 章节标题 | 11pt / 700 全大写，字距 0.06em，`#174A80`；下边线 0.75pt `#C9D2DD`，padding-bottom 2pt | 10pt / 600 全大写，字距 0.08em，ink；下边线 0.5pt `#1A1A1A` |
| 条目标题行 | **Role**（700）` · `Company, City（400）……右侧日期（muted） | **Company**（600）` · `Role · City（400）……右侧日期（muted） |
| 正文 | 10pt / 1.3，ink `#1A1A1A` | 9.5pt / 1.22 |
| Bullet | `•` 实心圆点，悬挂缩进 12pt；每条不超过 2 行；每段经历 3–5 条 | `•`，12pt；每段经历 2–4 条 |
| Skills | 每类一行：`Languages:`（600）` Python, Go, SQL` | 同左 |
| 颜色 | ink、muted 和一个强调色 `#174A80` | 只用黑灰，没有强调色 |
| 自动压缩下限 | 正文最小 9.5pt | 正文最小 9pt |

- **默认章节顺序**：Summary → Experience → Projects → Education → Skills。应届生预设：Summary → Education → Projects → Experience → Skills（用 `section_order` 配置）。
- **超出一页时的压缩顺序**（`/tailor` 第 4 步，最多 3 轮，按顺序执行）：① 删掉权重最低的 bullet → ② 正文行高 1.3 → 1.25 → 1.2 → ③ 章节间距 12pt → 8pt → ④ 正文字号降 0.5pt（不能低于上面的下限）→ ⑤ 页边距降到 0.5in。**姓名和章节标题的字号永远不缩。**
- 上传给雇主的文件名建议用 `Jane_Doe_Resume.pdf`，不带公司名（vault 里的存档名仍按 DESIGN.md 的规则）。

### 8.4 Excel（`tracker.xlsx`，只读派生）

**Sheet 1「岗位总表」**：表头行底色 `174A80`，字体 Calibri 11 粗体白色，垂直居中，行高 24pt；`ws.freeze_panes = "C2"`（冻结表头和「公司、岗位」两列）；`ws.auto_filter.ref = f"A1:N{last_row}"`；正文 Calibri 11，字色 `111827`；每行底部一条细线 `DDE2E9`，不画竖线，不用斑马纹。默认排序：截止/面试日升序（空值排最后）→ 匹配分降序。

| 列 | 表头 | 字段 | 宽度（最小–最大） | 格式 |
| :-- | :--- | :--- | :--- | :--- |
| A | 公司 | `company`（去掉 `[[ ]]`） | 14–28 | 左对齐 |
| B | 岗位 | `role` | 24–48 | 左对齐 |
| C | 评级 | `tier` | 6 | 居中，tier 条件色 |
| D | 匹配分 | `match_score` | 8 | 右对齐，`0`，数据条 |
| E | 状态 | `status`（机器值） | 12 | 居中，status 条件色 |
| F | 截止/面试日 | `next_deadline` | 12 | `yyyy-mm-dd`，紧迫度规则 |
| G | 投递日 | `applied_date` | 12 | `yyyy-mm-dd` |
| H | 最近邮件 | `last_email_date` | 12 | `yyyy-mm-dd` |
| I | 地点 | `location` | 16–30 | 左对齐 |
| J | 薪资 | `salary_range`（按 §7.6 显示：`$185k–$240k`，笔记原文不改） | 14–22 | 左对齐 |
| K | 来源 | `source` | 10–14 | 左对齐 |
| L | 投递链接 | `apply_url` | 10 | 显示「打开」+ 超链接 |
| M | 笔记 | `obsidian://open?…` | 10 | 显示「笔记」+ 超链接 |
| N | job_id | `job_id` | 22 | 字色 `6B7280` |

```python
from openpyxl.formatting.rule import CellIsRule, DataBarRule, FormulaRule
from openpyxl.styles import Font, PatternFill

def fill(hex6: str) -> PatternFill:
    return PatternFill(fill_type="solid", start_color="FF" + hex6, end_color="FF" + hex6)

# 状态色（tier 列 C 同理；A 用实心 1F5A99 / FFFFFF，Skip 不填充）
for label, (fg, bg) in STATUS_LIGHT.items():          # 来自 PALETTE 的浅色 fg/bg，去掉 "#"
    ws.conditional_formatting.add(f"E2:E{n}", CellIsRule(operator="equal", formula=[f'"{label}"'],
        fill=fill(bg), font=Font(color="FF" + fg, bold=True)))
ws.conditional_formatting.add(f"D2:D{n}", DataBarRule(start_type="num", start_value=0,
    end_type="num", end_value=100, color="FF5F93D0", showValue=True))
live = '$E2<>"Rejected",$E2<>"Ghosted",ISNUMBER($F2)'   # Offer 的答复截止也要高亮
for formula, level in [(f"AND({live},$F2<TODAY())", "error"),                        # 已逾期
                       (f"AND({live},$F2>=TODAY(),$F2-TODAY()<=3)", "warning"),      # ≤ 3 天
                       (f"AND({live},$F2-TODAY()>3,$F2-TODAY()<=7)", "info")]:       # ≤ 7 天
    fg, bg = LEVEL_LIGHT[level]
    ws.conditional_formatting.add(f"F2:F{n}", FormulaRule(formula=[formula], stopIfTrue=True,
        fill=fill(bg), font=Font(color="FF" + fg, bold=level != "info")))
# 超链接：cell.hyperlink = url; cell.value = "打开"; cell.font = Font(color="FF1F5A99", underline="single")
```

> 实现前对照已安装的 openpyxl 核对 `DataBarRule` 和 `FormulaRule` 的参数（铁律 8）。条件格式里用 `TODAY()`，这样文件每次打开时高亮都是最新的。

**Sheet 2「漏斗统计」**：A1 写「投递漏斗」（14pt 粗体）；A2 写「更新于 2026-12-19 08:02 · 数据来自 vault/02_Jobs（只读派生，请勿在此编辑）」（11pt，`6B7280`）。从 A4 开始放表：阶段 | 中文 | 累计到达 | 占已发现 | 上一阶段转化率（`0.0%`），共 7 行（Discovered → Offer），下面空一行，再写 Rejected / Ghosted 的数量。旁边放一个横向条形图：`BarChart(type="bar")`，锚点 `H4`，16 × 8.5 cm；标题「投递漏斗（累计到达）」；不要图例和网格线；显示数值标签；`gapWidth=60`；分类轴 `scaling.orientation="maxMin"`（从上到下按漏斗顺序）；系列实心填充 `1F5A99`，只有 Offer 这根柱子用 `11703D`。不用 3D、渐变和阴影。

### 8.5 通知

**统一消息模型**：`send(title, bullets, link, level)`（代码：`notifier.Notification(title, lines, url, level, link_text)`）

- `title`：一句话结论，**开头只放一个 emoji**（日常消息用功能 emoji ☀️ 🧭 📬，告警用 ⚠️，出错用 ❌），最多 40 个字符。晨报的标题按 macOS subtitle 的 30 个字符来写：超过时只留最急的一件事（「⚠️ 晨报部分完成：7 天内 2 项截止或面试」），出错标题的原因也缩到放得下（文件名换成「晨报文件」：「❌ 晨报未完成：无法写入晨报文件」；原因里只有被隐藏的路径时写「晨报没有写入」，标题里永远不出现「（路径已隐藏）」），不让任何渠道从中间截断。
- `bullets`：3–5 条，每条最多 60 个字符，格式 `公司 · 事件 · 日期（相对时间）`。晨报的要点按固定优先级排，最多 5 条：截止和面试（最多 2 条）→ 出错的步骤 → 「待人工确认 N 项：需要你决定」→ 进行中的面试没生成备战手册（带真实的 `/prep` 命令，太长就写「命令见晨报」）→ 面试已过、状态还没更新（「Fabrikam AI 面试已过 4 天：记得更新状态」，链接到「今日截止」；有它时，空闲日的补充要点不再写「去看板挑一个 A 级岗位运行 `/tailor`」，这一条就是下一步）→ 新岗位（含 A / B 时）→ 状态变化 → 只有 C 的新岗位 → 花费（放最后，只在未知、大于 $0 或接近每日预算时出现）。有待人工确认时，标题不能写「今天没有紧急事项」。要点是纯文本：不放 emoji 和 Markdown 转义（「A 3 · B 5 · C 4」），也不以「。」结尾（macOS 用「；」把要点连起来）。要点放不下时先缩短公司或岗位，带日期的那一段（「Offer 答复截止 2026-12-21（还剩 2 天）」）从不截断。
- 晨报出错（写不进晨报、找不到 vault）：标题「❌ 晨报未完成：<原因>」，要点只有「发生了什么」和固定的下一步「在终端运行 landed brief run 查看原因和修复方法」；不放本地路径，也**不放「为什么」**（§7.3 的例外：原因里常有异常文本和路径），也没有链接。详情留在终端和日志里。
- `link`：一个，文字说明去哪（`link_text`「打开今日晨报」），目标是 `obsidian://open?vault=…&file=…`。只有 Slack 把它作为可点的链接发出去（mrkdwn `<url|打开今日晨报>`）；飞书、Discord、Telegram 只让 `http(s)` 链接可点，`obsidian://` 链接就改成一行文字「打开今日晨报（在 Obsidian 中）」，不带路径和文件名（`notifier._link_as_text`）；macOS 不放链接。
- **隐私**：只放公司、岗位、日期、数量和花费；绝不放邮件正文、联系人姓名或邮箱、薪资底线，也不放本地路径。
- 发送失败只记一条 warning 日志，不中断主流程。

| 渠道 | 平台硬限制（实现前查官方文档复核） | 本产品限制 | 级别颜色 |
| :--- | :--- | :--- | :--- |
| Slack（Incoming Webhook） | section 文本 3000 字符 | 全文 ≤ 600 字符 | 不上色，靠标题 emoji |
| 飞书（自定义机器人） | 请求体 ≤ 20 KB | 全文 ≤ 600 字符 | 用 post 格式；靠 emoji |
| Discord（Webhook embed） | title 256、description 4096 | 全文 ≤ 600 字符 | embed `color`：success 1142845 · info 2054809 · warning 11553292 · error 11805464 |
| Telegram（Bot `sendMessage`） | 4096 字符 | 全文 ≤ 600 字符 | 靠 emoji；`parse_mode: "HTML"`，文本要转义 `< > &` |
| macOS（`osascript`） | 显示约 2 行 | subtitle ≤ 30 字符，正文 ≤ 90 字符（最多 2 条要点用「；」连接，因为要点里本身可能有 ` · `；短的要点用不完的字数让给另一条） | 不放链接（点了只会打开脚本编辑器） |

示例（和 `notifier` 的代码发出的内容一致；Slack、飞书、Telegram 第一条、macOS 是 2026-12-19 的同一条晨报）：

```text
Slack   {"text": "☀️ 晨报：7 天内 2 项截止或面试，待人工确认 1 项\n• Stripe · OA 截止 2026-12-24（还剩 5 天）\n• …",
         "blocks": [
           {"type": "header", "text": {"type": "plain_text", "text": "☀️ 晨报：7 天内 2 项截止或面试，待人工确认 1 项"}},
           {"type": "section", "text": {"type": "plain_text", "text":
             "• Stripe · OA 截止 2026-12-24（还剩 5 天）\n• Datadog · 终面 2026-12-26（还剩 7 天）\n• 待人工确认 1 项：需要你决定\n• 新岗位 12 个：A 3 · B 5 · C 4\n• 昨日花费 $0.42"}},
           {"type": "section", "text": {"type": "mrkdwn", "verbatim": true, "text":
             "<obsidian://open?vault=vault&amp;file=05_Daily_Briefings%2F2026-12-19_Briefing|打开今日晨报>"}}]}

飞书    {"msg_type": "post", "content": {"post": {"zh_cn": {"title": "☀️ 晨报：7 天内 2 项截止或面试，待人工确认 1 项",
         "content": [[{"tag": "text", "text": "• Stripe · OA 截止 2026-12-24（还剩 5 天）"}],
                     [{"tag": "text", "text": "• Datadog · 终面 2026-12-26（还剩 7 天）"}],
                     [{"tag": "text", "text": "• 待人工确认 1 项：需要你决定"}],
                     [{"tag": "text", "text": "• 新岗位 12 个：A 3 · B 5 · C 4"}],
                     [{"tag": "text", "text": "• 昨日花费 $0.42"}],
                     [{"tag": "text", "text": "打开今日晨报（在 Obsidian 中）"}]]}}}}

Discord {"embeds": [{"title": "⚠️ Stripe OA 明天截止", "color": 11553292,
         "description": "• 截止 2026-12-24 23:59（明天）\n• 平台 HackerRank · 60 分钟\n• 备战手册已生成，在 Obsidian 的今日晨报里打开"}]}

Telegram <b>☀️ 晨报：7 天内 2 项截止或面试，待人工确认 1 项</b>
         • Stripe · OA 截止 2026-12-24（还剩 5 天）
         • Datadog · 终面 2026-12-26（还剩 7 天）
         • 待人工确认 1 项：需要你决定
         • 新岗位 12 个：A 3 · B 5 · C 4
         • 昨日花费 $0.42
         打开今日晨报（在 Obsidian 中）

Telegram <b>❌ 晨报未完成：无法写入晨报文件</b>    ← 出错消息：没有「为什么」，没有链接
         • 发生了什么：无法写入 2026-12-19_Briefing.md，原文件没有被修改
         • 下一步：在终端运行 landed brief run 查看原因和修复方法

macOS   osascript -e 'on run argv' -e 'display notification (item 1 of argv) with title "Landed Agent" subtitle (item 2 of argv)' -e 'end run' -- "Stripe · OA 截止 2026-12-24（还剩 5 天）；Datadog · 终面 2026-12-26（还剩 7 天）" "☀️ 晨报：7 天内 2 项截止或面试，待人工确认 1 项"
```

macOS 通知必须用 `argv` 传参，**不能**把文本拼进 AppleScript 字符串里：岗位名属于不可信数据（铁律 9），拼接会导致注入。

### 8.6 文档（README / USER_GUIDE）

每篇一个 H1，正文最多用到 H3；超过 3 个章节就在开头放目录。代码块标注语言，并且可以直接复制：不写 `$ ` 提示符，命令和输出分成两个代码块。截图放在 `docs/assets/`，浅色和深色各一张，README 里用 `<picture>` + `prefers-color-scheme` 切换。

---

## 9. 深浅色与无障碍

**深浅色规则**

- Obsidian：所有颜色都走 `--ld-*` 变量，并且在 `.theme-light` 和 `.theme-dark` 里都要定义；不覆盖 Obsidian 的底色和字体；在默认主题和 Minimal 主题下，浅色、深色各截图验收一次。
- 徽章在两种模式下都是「浅底深字 / 深底浅字」，不做反色；只有 tier A 是实心。
- 终端按 §8.1 选择主题；不确定背景色时退回 `ansi`。
- Excel、简历、打印件只做浅色。通知跟随平台的深浅色。

**无障碍清单**

- [ ] 所有文字 ≥ 4.5:1（≥ 18.66px 的粗体或 ≥ 24px 的文字 ≥ 3:1）；承载信息的图形（数据条、图表柱、焦点框）≥ 3:1。
- [ ] 状态永远是「文字 + 图标 + 颜色」；去掉颜色之后，靠标签和图标仍然能看懂。
- [ ] 在 Obsidian 里，emoji 用 `aria-hidden="true"` 包起来；链接文字要能说明去向。
- [ ] 遵守 `NO_COLOR`；不是 TTY 时不输出样式；`--json` 输出里没有任何样式。
- [ ] 最小字号：简历 9pt，Excel 11pt，Obsidian 不小于 0.875em。
- [ ] 每个交互提示都有安全默认值，Ctrl+C 时友好退出（打印「已取消，没有做任何修改」）。
- [ ] 不用闪烁和自动滚动；spinner 只在任务运行期间显示（`transient=True`）。
- [ ] 中文不用全大写和字间距；中英文之间有空格。

---

## 10. 验收清单（ROADMAP 第 6 部分，Stage 8、9 逐项打勾，附截图）

- [ ] 总控台首屏：KPI、今日待办、截止倒计时、岗位表，浅色/深色截图各一张
- [ ] Kanban 看板列与状态一致，卡片信息完整不拥挤
- [ ] 两套简历模板 PDF 预览：对齐、字号层级、留白、单页、黑白打印清晰
- [ ] Excel：冻结表头、筛选、状态色、数据条、漏斗图
- [ ] 终端：`landed --help`、`landed doctor`、`landed scout run`、`/apply` 确认界面的截图或录屏文本
- [ ] 通知消息示例（每种渠道一条）
- [ ] 所有错误提示均包含「原因 + 修复方法」（推送通知里的「❌ 晨报未完成」除外：只有发生了什么 + 固定的下一步，见 §7.3、§8.5）
- [ ] README 与 USER_GUIDE 排版：目录清晰、截图清晰、代码块可直接复制

本文件补充的检查项：

- [ ] 代码和 CSS 里没有本文件以外的颜色值（`grep -rE '#[0-9A-Fa-f]{6}'` 只命中 `src/landed_agent/ui.py`、`landed.css` 和两套简历模板的 CSS `src/landed_agent/templates/resume/{modern_clean,compact_pro}/style.css`）
- [ ] 每个 status 在 Obsidian、Kanban、Excel、终端、通知五处的标签、图标、颜色与 §3.2 一致
- [ ] 每条错误都有「发生了什么 / 为什么 / 下一步」（唯一例外：推送通知里的出错消息不写「为什么」，§7.3）；每条成功消息都给出结果路径
- [ ] 投递、花钱、安装定时任务前都会显示「将要做什么 + 如何取消」，并且默认选项是安全的

---

## 附录 A：对比度回归测试

改色后不靠人工核对：`tests/test_ui_palette.py` 用 WCAG 2.x 相对亮度公式断言 `PALETTE` 里每一对
`(light_fg, light_bg)`、`(dark_fg, dark_bg)` 的对比度都 ≥ 4.5:1，同时断言 `landed.css` 里的十六进制色值与 `PALETTE` 一致。
