#!/usr/bin/env bash
# Local merge gate: mirrors .github/workflows/ci.yml. Run before every merge into develop/main.
# Usage: scripts/ci_local.sh
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

if [ -t 1 ]; then
  GREEN=$'\033[32m'; RED=$'\033[31m'; YELLOW=$'\033[33m'; BOLD=$'\033[1m'; RESET=$'\033[0m'
else
  GREEN=""; RED=""; YELLOW=""; BOLD=""; RESET=""
fi

export PATH="$HOME/.local/bin:$PATH"
START=$SECONDS

step() {
  local name="$1"
  shift
  echo "${BOLD}> ${name}${RESET}"
  if "$@"; then
    echo "${GREEN}✓${RESET} ${name}"
  else
    echo "${RED}✗${RESET} ${name} failed (after $((SECONDS - START))s)"
    exit 1
  fi
}

# --locked: fail when uv.lock no longer matches pyproject.toml (never rewrite it silently).
step "uv sync --locked" uv sync --locked --all-extras --quiet
step "ruff check" uv run ruff check .
step "ruff format --check" uv run ruff format --check .
step "mypy src" uv run mypy src
step "pytest (with coverage)" uv run pytest -q --cov --cov-report=term-missing:skip-covered
step "privacy gate" python3 scripts/check_privacy.py --all

if command -v gitleaks >/dev/null 2>&1; then
  # --log-opts="--all": every branch and tag, not only the commits reachable from HEAD.
  step "gitleaks (full history)" gitleaks git --redact --verbose --exit-code 1 --log-opts="--all" .
else
  echo "${YELLOW}! gitleaks skipped — install with brew install gitleaks${RESET}"
fi

echo "${GREEN}${BOLD}✓ all checks passed${RESET} in $((SECONDS - START))s"
