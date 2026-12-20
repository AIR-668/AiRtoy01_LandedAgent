#!/usr/bin/env bash
# Run the full local CI gate (scripts/ci_local.sh) against EXACTLY the committed content of a ref,
# in a throw-away git worktree. Uncommitted files in your working tree cannot influence the result.
#
# Usage: bash scripts/ci_worktree.sh [REF]      (default: HEAD)
set -euo pipefail

REF="${1:-HEAD}"
ROOT="$(git rev-parse --show-toplevel)"
SHA="$(git -C "$ROOT" rev-parse --short "$REF")"
WT="${TMPDIR:-/tmp}/landed-ci-${SHA}-$$"

export PATH="$HOME/.local/bin:$PATH"

cleanup() { git -C "$ROOT" worktree remove --force "$WT" >/dev/null 2>&1 || true; }
trap cleanup EXIT

printf '▶ CI for %s (%s) in %s\n' "$REF" "$SHA" "$WT"
git -C "$ROOT" worktree add --detach "$WT" "$REF" >/dev/null
cd "$WT"
# --locked: refuse a uv.lock that is out of date with pyproject.toml (works offline from the cache).
uv sync --all-extras --locked --quiet
bash scripts/ci_local.sh
printf '✓ CI passed for %s (%s)\n' "$REF" "$SHA"
