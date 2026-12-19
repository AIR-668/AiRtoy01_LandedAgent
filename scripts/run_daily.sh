#!/usr/bin/env bash
# Headless morning brief for launchd / cron:  claude -p "/morning-brief"
#
# Safety: this job is READ-ONLY and ANALYTICAL. It can sync Gmail (read-only), scout, prep and
# write the briefing, but it can never apply, push or run free-form shell:
#   1. `claude --restricted` ignores the user/project/local settings (so the developer allow-list
#      does not leak in); only scripts/headless.settings.json applies: an exact allow-list of
#      `uv run landed --json <read-only workflow>` commands, dontAsk mode, explicit denies;
#   2. LANDED_HEADLESS=1 switches .claude/hooks/guard.py to a strict allow-list (single read-only
#      landed command, no shell operators, writes only inside vault/) and makes `landed apply`
#      refuse to run (enforced by the apply module itself from Stage 7 on);
#   3. no MCP servers (--strict-mcp-config), no web tools; /morning-brief itself never applies.
#
# Usage: bash scripts/run_daily.sh [--dry-run] [--timeout SECONDS] [-- extra /morning-brief args]
set -euo pipefail
umask 077  # logs contain company names and contacts

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

TIMEOUT_S=1800
DRY_RUN=0
EXTRA_ARGS=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) DRY_RUN=1; shift ;;
    --timeout) TIMEOUT_S="$2"; shift 2 ;;
    --) shift; EXTRA_ARGS=("$@"); break ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) echo "unknown option: $1 (see --help)" >&2; exit 2 ;;
  esac
done

export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
export LANDED_HEADLESS=1

LOG_DIR="$ROOT/logs/daily"
mkdir -p "$LOG_DIR"
LOG_FILE="$LOG_DIR/$(date +%Y-%m-%d).log"
LOCK_DIR="${TMPDIR:-/tmp}/landed-agent-daily.lock"

log() { printf '%s %s\n' "$(date '+%Y-%m-%dT%H:%M:%S')" "$*" | tee -a "$LOG_FILE"; }

# ── lock (mkdir is atomic) ───────────────────────────────────────────────────
if ! mkdir "$LOCK_DIR" 2>/dev/null; then
  if [[ -f "$LOCK_DIR/pid" ]] && kill -0 "$(cat "$LOCK_DIR/pid")" 2>/dev/null; then
    log "another run is in progress (pid $(cat "$LOCK_DIR/pid")); exiting"
    exit 0
  fi
  log "removing stale lock"
  rm -rf "$LOCK_DIR"
  mkdir "$LOCK_DIR"
fi
echo $$ > "$LOCK_DIR/pid"
trap 'rm -rf "$LOCK_DIR"' EXIT

# ── restricted headless Claude (see header) ──────────────────────────────────
SETTINGS_FILE="$ROOT/scripts/headless.settings.json"
[[ -f "$SETTINGS_FILE" ]] || { echo "missing $SETTINGS_FILE" >&2; exit 1; }

PROMPT="/morning-brief"
[[ ${#EXTRA_ARGS[@]} -gt 0 ]] && PROMPT+=" ${EXTRA_ARGS[*]}"
CMD=(claude -p "$PROMPT"
  --restricted
  --tools "Bash,Read,Write"
  --strict-mcp-config
  --permission-mode dontAsk
  --settings "$SETTINGS_FILE")

if [[ "$DRY_RUN" -eq 1 ]]; then
  printf 'would run (LANDED_HEADLESS=%s, timeout %ss):\n' "$LANDED_HEADLESS" "$TIMEOUT_S"
  printf '  %q' "${CMD[@]}"; printf '\n'
  exit 0
fi

command -v claude >/dev/null 2>&1 || { log "claude CLI not found on PATH"; exit 127; }

log "starting morning brief (timeout ${TIMEOUT_S}s)"
"${CMD[@]}" >>"$LOG_FILE" 2>&1 &
CHILD=$!
( sleep "$TIMEOUT_S" && kill -TERM "$CHILD" 2>/dev/null && echo "timeout after ${TIMEOUT_S}s" >>"$LOG_FILE" ) &
WATCHDOG=$!
STATUS=0
wait "$CHILD" || STATUS=$?
kill "$WATCHDOG" 2>/dev/null || true
log "finished with exit code $STATUS (log: $LOG_FILE)"
exit "$STATUS"
