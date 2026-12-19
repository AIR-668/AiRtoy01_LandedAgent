# ADR 0003 — Gmail via a read-only Python client (MCP optional)

- **Status:** Accepted · 2026-12-19

## Context
`/sync-gmail` runs both interactively and headless every morning. Options: a Gmail MCP server
inside Claude Code, or our own Python client using `google-api-python-client`.

## Decision
- Primary path: `landed_agent.gmail_client` with OAuth Desktop flow and **only** the
  `https://www.googleapis.com/auth/gmail.readonly` scope. Token stored at `GMAIL_TOKEN_PATH` with
  mode 600, refreshed automatically.
- Local rule-based pre-filter (sender domains, ATS platforms, keywords, known company domains) runs
  before any LLM sees a message; only metadata + snippet are fetched (never full bodies by default).
- A Gmail MCP server is documented in `.mcp.json.example` as an optional, read-only extra.

## Why not MCP-first
1. Headless scheduled runs are more reliable without an MCP process and interactive OAuth.
2. Local pre-filtering saves tokens (most mail never reaches a model).
3. We can *prove* read-only in tests (no send/modify/trash methods are referenced anywhere).
4. Community Gmail MCP servers change or get archived (e.g. GongRzhe/Gmail-MCP-Server, 2025).

## Consequences
- ✅ Deterministic, testable with fake service objects, cheaper.
- ⚠️ The user must create a Google Cloud Desktop OAuth client once (`landed setup gmail` guides it).
