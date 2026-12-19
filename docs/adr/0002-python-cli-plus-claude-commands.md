# ADR 0002 — Deterministic Python CLI + Claude Code slash commands

- **Status:** Accepted · 2026-12-19

## Context
Claude Code is excellent at judgement (rewording bullets, reading JDs, summarising interview intel)
but non-deterministic and token-metered. Parsing YAML, writing files atomically, hashing URLs,
counting PDF pages and enforcing budgets must be exact, testable and cheap.

## Decision
- Everything deterministic lives in the `landed_agent` package and is exposed as `landed <group>
  <command>` (Typer + Rich). Every command supports `--json` for machine consumption.
- `.claude/commands/*.md` orchestrate workflows (`/scout`, `/tailor`, `/apply`, `/sync-gmail`,
  `/prep`, `/morning-brief`, `/setup-check`) by calling the CLI with `--json` and applying judgement
  between calls.
- Product subagents with **no write access** (`resume-auditor`, `intel-researcher`) provide an
  independent second opinion (Drafter–Reviewer loop, borrowed as an idea from ai-job-search, MIT).
- Expensive batch LLM work (scoring, email classification, browser-use) can be routed to a cheap
  OpenAI model through `landed_agent.llm`, which records spend and enforces a daily budget.

## Consequences
- ✅ Unit-testable core with ≥ 80 % coverage; slash commands stay short.
- ✅ The same CLI works without Claude Code (cron, CI, power users).
- ⚠️ Two layers to document — `docs/COMMANDS.md` covers both.
