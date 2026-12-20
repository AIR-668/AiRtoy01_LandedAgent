#!/usr/bin/env bash
# One-off publisher for the maintainer, once GitHub write access works.
# Pushes develop/test/version/* and candidate tags (never --force, never deletes remote branches),
# then sets branch protection when `gh` is available. main, the final tags and the v1.0.0 release
# go out only with --with-main: use it after you have tested version/v1 and merged it into main.
#
# Usage: scripts/publish_to_github.sh [--yes] [--dry-run] [--with-main]
#   --yes        do not prompt before each step
#   --dry-run    only print what would be done
#   --with-main  also push main (only after you tested the version line and merged it into main)
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

REPO="AIR-668/AiRtoy01_LandedAgent"
REMOTE="origin"
# Required status checks = job names in .github/workflows/ci.yml
CHECKS=("lint-type-test (py3.11)" "lint-type-test (py3.12)" "secrets")

YES=0
DRY=0
MAIN=0
for arg in "$@"; do
  case "$arg" in
    --yes) YES=1 ;;
    --dry-run) DRY=1 ;;
    --with-main) MAIN=1 ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg (use --yes, --dry-run, --with-main)"; exit 2 ;;
  esac
done

if [ -t 1 ]; then
  GREEN=$'\033[32m'; RED=$'\033[31m'; YELLOW=$'\033[33m'; BOLD=$'\033[1m'; RESET=$'\033[0m'
else
  GREEN=""; RED=""; YELLOW=""; BOLD=""; RESET=""
fi
ok() { echo "${GREEN}✓${RESET} $*"; }
warn() { echo "${YELLOW}!${RESET} $*"; }
fail() { echo "${RED}✗${RESET} $*"; exit 1; }

# confirm "question" -> returns 0 to proceed
confirm() {
  if [ "$DRY" -eq 1 ]; then
    echo "${BOLD}[dry-run]${RESET} would: $1"
    return 1
  fi
  [ "$YES" -eq 1 ] && return 0
  local reply
  read -r -p "${BOLD}$1${RESET} [y/N] " reply
  [ "$reply" = "y" ] || [ "$reply" = "Y" ]
}

# Step 1: connectivity and push permission --------------------------------------------------
echo "${BOLD}Step 1: verify remote access${RESET}"
git ls-remote "$REMOTE" >/dev/null 2>&1 || fail "cannot reach $REMOTE. Fix: check 'git remote -v' and your GitHub credentials (gh auth login)."
ok "git ls-remote works"
if git show-ref --verify --quiet refs/heads/develop; then
  git push --dry-run "$REMOTE" develop >/dev/null 2>&1 || fail "push dry-run to develop failed. Fix: you need write access to $REPO (token scope 'repo' / SSH key)."
  ok "push dry-run succeeded"
else
  warn "no local develop branch; skipping push dry-run"
fi

# Step 2: push branches and tags (no --force) -----------------------------------------------
echo "${BOLD}Step 2: push branches and tags${RESET}"
branches=()
names=(develop test)
[ "$MAIN" -eq 1 ] && names=(main develop test)
for b in "${names[@]}"; do
  if git show-ref --verify --quiet "refs/heads/$b"; then branches+=("$b"); fi
done
while IFS= read -r b; do
  [ -n "$b" ] && branches+=("$b")
done < <(git for-each-ref --format='%(refname:short)' 'refs/heads/version/*')
[ "$MAIN" -eq 1 ] || warn "main is not pushed (add --with-main after you have tested and merged the version line)"

if [ "${#branches[@]}" -eq 0 ]; then
  warn "no branches to push"
else
  tag_scope="all tags"
  [ "$MAIN" -eq 1 ] || tag_scope="candidate tags (v*-*) only"
  if confirm "push branches: ${branches[*]} (and $tag_scope) to $REMOTE?"; then
    for b in "${branches[@]}"; do
      git push "$REMOTE" "$b"
      ok "pushed $b"
    done
    if [ "$MAIN" -eq 1 ]; then
      git push "$REMOTE" --tags
      ok "pushed tags"
    else
      # A final tag (v1.0.0) belongs to main's merge commit: it goes out only with --with-main.
      candidates=()
      while IFS= read -r t; do
        [ -n "$t" ] && candidates+=("refs/tags/$t")
      done < <(git tag -l 'v*-*')
      if [ "${#candidates[@]}" -gt 0 ]; then
        git push "$REMOTE" "${candidates[@]}"
        ok "pushed candidate tags"
      fi
      warn "final tags (vX.Y.Z) are pushed only with --with-main"
    fi
  fi
fi

# Step 3: GitHub settings via gh --------------------------------------------------------------
echo "${BOLD}Step 3: branch protection and release${RESET}"
CHANGELOG_NOTES() {
  awk '/^## \[1\.0\.0\]/{f=1; next} /^## \[/{f=0} f' CHANGELOG.md
}

if command -v gh >/dev/null 2>&1 && gh auth status >/dev/null 2>&1; then
  checks_json=""
  for c in "${CHECKS[@]}"; do
    checks_json+="{\"context\":\"$c\"},"
  done
  checks_json="[${checks_json%,}]"
  payload="{\"required_status_checks\":{\"strict\":false,\"checks\":${checks_json}},\"enforce_admins\":false,\"required_pull_request_reviews\":{\"required_approving_review_count\":0},\"restrictions\":null,\"allow_force_pushes\":false,\"allow_deletions\":false}"
  warn "version/* lines: add a protection rule for the pattern version/* in Settings > Branches"
  for b in main develop; do
    if confirm "set branch protection on $b (PR required, 0 approvals, checks: ${CHECKS[*]})?"; then
      echo "$payload" | gh api -X PUT "repos/$REPO/branches/$b/protection" --input - >/dev/null \
        && ok "branch protection set on $b" \
        || warn "could not protect $b (branch must exist on GitHub; free private repos may not support protection)"
    fi
  done

  if [ "$MAIN" -eq 0 ]; then
    warn "no GitHub release without --with-main (the release belongs to the tested main)"
  elif git rev-parse -q --verify refs/tags/v1.0.0 >/dev/null; then
    if gh release view v1.0.0 --repo "$REPO" >/dev/null 2>&1; then
      ok "release v1.0.0 already exists"
    else
      notes="$(CHANGELOG_NOTES)"
      [ -n "$notes" ] || notes="Release v1.0.0"
      if confirm "create GitHub release v1.0.0 with the CHANGELOG [1.0.0] notes?"; then
        gh release create v1.0.0 --repo "$REPO" --title "v1.0.0" --notes "$notes"
        ok "release v1.0.0 created"
      fi
    fi
  else
    warn "tag v1.0.0 not found locally; skipping release"
  fi
else
  warn "gh is missing or not authenticated. Manual steps:"
  cat <<MANUAL
  1. brew install gh && gh auth login   (then re-run this script), or in the GitHub UI:
  2. Settings > Branches > add protection rules for 'main', 'develop' and the pattern 'version/*':
       require a pull request (0 approvals), require status checks: ${CHECKS[*]},
       block force pushes, block deletions, do not enforce for admins.
MANUAL
  if [ "$MAIN" -eq 1 ]; then
    echo "  3. Releases > Draft a new release > tag v1.0.0, paste the [1.0.0] section of CHANGELOG.md."
  fi
fi

[ "$DRY" -eq 1 ] && echo "${BOLD}dry-run finished; nothing was changed.${RESET}"
echo "${GREEN}Done.${RESET}"
