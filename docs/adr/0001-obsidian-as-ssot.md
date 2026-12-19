# ADR 0001 — Obsidian vault as the single source of truth

- **Status:** Accepted · 2026-12-19
- **Deciders:** PM / tech lead

## Context
Job-search state (jobs, statuses, deadlines, companies, interview prep) must be readable by a human
every day and writable by automation many times a day. Keeping a Markdown tracker and an Excel
tracker in sync bidirectionally causes conflicts and corrupted formatting.

## Decision
- The Obsidian vault (`vault/`, git-ignored) is the **only** source of truth.
- One job = one atomic note in `02_Jobs/` whose YAML frontmatter holds the structured state; prose
  sections (diagnosis, timeline, archived JD) live in the body.
- Views are derived: Dataview dashboard, Kanban board, and `tracker.xlsx` (exported one-way, never
  read back).
- All writes go through `landed_agent.vault_io` (schema validation + atomic `os.replace` +
  preserved key order and body).
- Machine-only state that is not useful to read (dedup fingerprints, processed email IDs, LLM spend)
  lives in SQLite at `vault/.landed/landed.db` — rebuildable, never authoritative for job status.

## Consequences
- ✅ Automation edits a few bytes of frontmatter per change; merge conflicts are rare and local.
- ✅ The user can edit any note by hand; the next run validates and respects it.
- ⚠️ Schema drift is possible when the user hand-edits — mitigated by `landed vault validate`.
- ⚠️ Kanban plugin is GPL-3.0: we only *produce* its Markdown format, we never vendor its code.
