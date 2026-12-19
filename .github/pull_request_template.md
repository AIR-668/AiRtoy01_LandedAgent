## 变更内容 / What changed

<!-- One or two sentences on WHAT and WHY. Link the roadmap stage / ToDo. -->

## 测试方式 / How it was tested

- [ ] `uv run ruff check . && uv run ruff format --check .`
- [ ] `uv run mypy src`
- [ ] `uv run pytest -q`
- [ ] Manual check (describe):

## 截图 / Screenshots

<!-- Required for any user-visible change: Obsidian notes, résumé PDF, Excel, terminal output, notifications. -->

## 风险 / Risk

<!-- What could break? Does this touch Gmail, the browser, secrets, or file writes? Rollback plan? -->

- [ ] No real personal data, secrets or `vault/` content in this diff
- [ ] Gmail stays read-only; no code path submits an application without human confirmation

## 关联 Issue / Related issues

Refs: #
