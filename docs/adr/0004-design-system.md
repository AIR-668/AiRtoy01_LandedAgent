# ADR 0004 — One design system for every surface

- **Status:** Accepted · 2026-12-19

## Context
Landed Agent's "UI" is spread over Obsidian notes and CSS, résumé PDFs, Excel, terminal output,
notifications and docs. Without a shared system the same status would get different names, colors
and icons on each surface.

## Decision
- `docs/DESIGN_SYSTEM.md` is the single design source of truth: brand + neutral palette, a semantic
  status palette (one color + label + icon per job status / tier / message level, WCAG AA in light
  and dark), typography (≤ 3 levels per surface), spacing scale, emoji vocabulary, copy tone and the
  mandatory error pattern *what happened / why / how to fix*.
- Code consumes it through one module (`landed_agent.ui`): Rich theme, status styles, Excel fills
  and notification formatting all read the same constants, so a palette change is a one-file edit.
- The `ui-ux-designer` subagent signs off every user-visible change against the ROADMAP part-6
  checklist, with screenshots in `docs/assets/`.

## Consequences
- ✅ Consistent, accessible, recognisable output everywhere.
- ⚠️ Every new surface must map onto existing tokens first; new tokens need a design-system update.
