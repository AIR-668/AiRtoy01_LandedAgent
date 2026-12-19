#!/usr/bin/env bash
# Landed Agent first-run installer. Idempotent, never needs sudo, never deletes anything.
# Usage: scripts/setup.sh
set -euo pipefail

case "${1:-}" in
  -h|--help) sed -n '2,3p' "$0"; exit 0 ;;
esac

cd "$(dirname "${BASH_SOURCE[0]}")/.."
ROOT="$(pwd)"

if [ -t 1 ]; then
  GREEN=$'\033[32m'; RED=$'\033[31m'; YELLOW=$'\033[33m'; BOLD=$'\033[1m'; RESET=$'\033[0m'
else
  GREEN=""; RED=""; YELLOW=""; BOLD=""; RESET=""
fi
ok() { echo "${GREEN}✓${RESET} $*"; }
warn() { echo "${YELLOW}!${RESET} $*"; }
fail() { echo "${RED}✗${RESET} $*"; exit 1; }

export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"

# 1. uv ------------------------------------------------------------------------------------
if command -v uv >/dev/null 2>&1; then
  ok "uv found ($(uv --version))"
else
  warn "uv not found; installing with the official installer"
  curl -LsSf https://astral.sh/uv/install.sh | sh || fail "uv install failed. Fix: install manually (brew install uv) and re-run."
  export PATH="$HOME/.local/bin:$PATH"
  command -v uv >/dev/null 2>&1 || fail "uv still not on PATH. Fix: open a new terminal or add ~/.local/bin to PATH, then re-run."
  ok "uv installed"
fi

# 2. dependencies --------------------------------------------------------------------------
uv sync --all-extras || fail "uv sync failed. Fix: check your network and that Python >= 3.11 is available (uv python install 3.12)."
ok "Python dependencies synced"

# 3. Playwright Chromium -------------------------------------------------------------------
if uv run playwright install chromium; then
  ok "Playwright Chromium installed"
else
  warn "Playwright Chromium install failed. Fix: run 'uv run playwright install chromium' later; PDF fallback and browser apply need it."
fi

# 4. vault ---------------------------------------------------------------------------------
if [ -d vault_template ]; then
  mkdir -p vault
  cp -Rn vault_template/. vault/ 2>/dev/null || true
  ok "vault/ populated from vault_template/ (existing files untouched)"
  PROFILE_DIR="vault/01_Profile_Base"
  if [ -d "$PROFILE_DIR" ]; then
    created=0
    while IFS= read -r -d '' example; do
      target="${example/.example./.}"
      if [ "$target" != "$example" ] && [ ! -e "$target" ]; then
        cp "$example" "$target"
        created=$((created + 1))
      fi
    done < <(find "$PROFILE_DIR" -type f \( -name '*.example.md' -o -name '*.example.json' \) -print0)
    ok "profile files ready ($created new copy/copies of *.example.* created; edit them with your real data)"
  else
    warn "$PROFILE_DIR missing in vault/. Fix: check vault_template/01_Profile_Base exists."
  fi
else
  warn "vault_template/ not found; skipping vault creation. Fix: git pull, then re-run scripts/setup.sh."
fi

# 5. .env ----------------------------------------------------------------------------------
if [ -f .env ]; then
  ok ".env already exists (left untouched)"
elif [ -f .env.example ]; then
  cp .env.example .env
  chmod 600 .env
  ok ".env created from .env.example (chmod 600); fill in your keys"
else
  warn ".env.example missing; cannot create .env."
fi

# 6. pre-commit ----------------------------------------------------------------------------
if [ -d .git ] || git rev-parse --git-dir >/dev/null 2>&1; then
  hooks_path="$(git config --get core.hooksPath || true)"
  if [ -n "$hooks_path" ]; then
    warn "core.hooksPath is set ($hooks_path); skipping pre-commit install. Fix: unset it ('git config --unset core.hooksPath') or wire pre-commit into your hooks manually."
  elif uv run pre-commit install; then
    ok "pre-commit hooks installed"
  else
    warn "pre-commit install failed. Fix: run 'uv run pre-commit install' manually."
  fi
else
  warn "not a git repository; skipping pre-commit install."
fi

# 7. pango (WeasyPrint) --------------------------------------------------------------------
if { command -v pkg-config >/dev/null 2>&1 && pkg-config --exists pango; } \
  || { command -v brew >/dev/null 2>&1 && brew list pango >/dev/null 2>&1; }; then
  ok "pango found (WeasyPrint PDF rendering available)"
else
  warn "pango not found. Fix: brew install pango. Without it, résumé PDFs fall back to Playwright Chromium (RESUME_RENDERER=auto)."
fi

# Next steps -------------------------------------------------------------------------------
echo
echo "${BOLD}Next steps${RESET}"
echo "  1. Open ${ROOT}/vault as a vault in Obsidian and enable Dataview, Kanban and Tasks."
echo "  2. Fill in .env (OPENAI_API_KEY etc.; every key is optional) and edit vault/01_Profile_Base/."
echo "  3. Run: uv run landed doctor"
