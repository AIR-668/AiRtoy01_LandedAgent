---
description: 🩺 Diagnose the installation (dependencies, vault, .env keys, Gmail token, Chrome port, MCP, budget, schedule) with a fix for every failing item
allowed-tools: Bash(uv run landed --json doctor:*), Bash(uv run landed doctor:*), Bash(uv run landed --json schedule status:*), Read
---

# /setup-check

```bash
uv run landed --json doctor
```

Exit 0 = no ✗ item (warnings are allowed); exit 1 = at least one ✗ item, and the JSON then also has
`ok: false` plus `error.fix` = the most important fix. Either way the JSON holds:

- `checks[]`: `{key, group, name, ok, level, detail, fix, hint}`. `group` is `Core` / `Data` /
  `Credentials` / `Browser` / `Automation`. `level` is `success` (✓), `info` (i, optional and not
  set up, nothing broken), `warning` (!, works with limits) or `error` (✗, broken).
  `fix` is one shell command, run from the repository root, ready to copy; `hint` (may be null)
  is the plain-language explanation of what to do after or instead of running it.
- `summary`: `{passed, optional, warnings, errors, healthy, next_fix, next_hint, next_check}`.
  `passed` counts ✓ only; `optional` counts i.

## How to answer

Answer in the user's language (Chinese if they write Chinese). Keep it short and honest: say only
what the JSON says, never "everything works" while any ✗ or ! remains, and never guess why a check
failed beyond `detail`.

1. **Verdict first**, one line: ✗ "有 N 项需要修复，对应的功能暂时用不了" / ! "可以使用，有 N 项警告" /
   ✓ "一切就绪", then the tally "N 项正常 · N 项可选未启用 · N 项警告 · N 项需要修复" (the same
   words as `landed doctor`).
2. **Then the ✗ and ! items**, grouped 核心 / 数据 / 凭证 / 浏览器 / 自动化 (Core / Data /
   Credentials / Browser / Automation), one line each: glyph, `name`, `detail`. Under each, the
   `hint` as prose (if any) and the `fix` in its own fenced `bash` block, never inside a sentence.
   When several items have the same `fix` (for example all three profile files), show the
   command once, list the items it fixes, and keep each item's own `hint` (never "同上").
3. **i items on one compact line**: "可选未启用：WeasyPrint、求职 Chrome、定时晨报（需要时运行
   对应的启用命令）"; show their commands only if the user asks.
4. **Finish with the single next step**: `summary.next_fix` (the first ✗, else the first !) in a
   `bash` block on its own (nothing else inside the block), plus `summary.next_hint` as one
   sentence. Say that the fix commands run from the repository root; if the user's shell is
   elsewhere, put `cd <repository>` first.

`uv run landed setup gmail` is interactive (a browser sign-in): tell the user to run it themselves.

## Never

- Print secret values: the doctor only reports set / not set. Do not open `.env`, `token.json`,
  `credentials.json` or `.mcp.json` yourself, and do not run a fix on the user's behalf unless
  they ask.
- Run `uv run landed notify test` unless the user asks: it sends a real test message.

Related checks the user may ask for: `uv run landed --json schedule status` (the daily brief
schedule: `level`, `summary`, `fix`, `hint` follow the same rules).
