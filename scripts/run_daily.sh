#!/usr/bin/env bash
# Headless morning brief for launchd / cron:  claude -p "/morning-brief"
#
# Safety: this job is READ-ONLY and ANALYTICAL. It can sync Gmail (read-only), scout, prep and
# write the briefing, but it can never apply, push or run free-form shell:
#   1. `claude --restricted` ignores the user/project/local settings (so the developer allow-list
#      does not leak in); only scripts/headless.settings.json applies. Its `permissions.allow` is
#      the --allowedTools-style read/analysis allow-list (exact `uv run landed --json <read-only
#      workflow>` prefixes), with dontAsk mode and explicit denies for every apply spelling;
#   2. `--tools Bash,Read,Write` removes every other built-in tool (no Skill / slash-command tool,
#      so the model cannot invoke /apply; no web tools); no MCP servers (--strict-mcp-config);
#   3. LANDED_HEADLESS=1 switches .claude/hooks/guard.py to a strict allow-list (single read-only
#      landed command, no shell operators, file tools write only vault/.landed/prep/ and
#      vault/.landed/scout/) and makes `landed apply` refuse to run; extra /morning-brief
#      arguments are limited to known flags.
#
# Usage: bash scripts/run_daily.sh [--dry-run] [--timeout SECONDS] [-- --skip-gmail|--skip-scout|--no-notify]
# Logs: logs/daily/YYYY-MM-DD.log (mode 600). Exit codes: 0 ok / skipped (another run holds
#       the lock), 1 no lock tool, 2 usage, 124 timeout, 127 claude not found, otherwise the
#       exit code of claude.
set -euo pipefail
umask 077  # logs contain company names and contacts

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

TIMEOUT_S=1800
GRACE_S=15
DRY_RUN=0
EXTRA_ARGS=()
ALLOWED_EXTRA=" --skip-gmail --skip-scout --no-notify "

usage() { sed -n '2,19p' "$0"; }
while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) DRY_RUN=1; shift ;;
    --timeout)
      [[ $# -ge 2 ]] || { echo "--timeout needs a number of seconds" >&2; exit 2; }
      TIMEOUT_S="$2"; shift 2 ;;
    --) shift; EXTRA_ARGS=("$@"); break ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown option: $1 (see --help)" >&2; exit 2 ;;
  esac
done

if ! [[ "$TIMEOUT_S" =~ ^[0-9]+$ ]] || [[ "$TIMEOUT_S" -lt 1 ]]; then
  echo "--timeout must be a positive number of seconds, got: $TIMEOUT_S" >&2
  exit 2
fi
# Only the documented /morning-brief flags may reach the prompt: nothing can smuggle in /apply.
if [[ ${#EXTRA_ARGS[@]} -gt 0 ]]; then
  for arg in "${EXTRA_ARGS[@]}"; do
    if [[ "$ALLOWED_EXTRA" != *" $arg "* ]]; then
      echo "refusing /morning-brief argument: $arg (allowed:$ALLOWED_EXTRA)" >&2
      exit 2
    fi
  done
fi

# launchd / cron start with a minimal PATH; append the usual install locations (never prepend,
# so an explicitly configured PATH keeps priority).
export PATH="$PATH:$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin"
export LANDED_HEADLESS=1

LOG_DIR="${LANDED_DAILY_LOG_DIR:-$ROOT/logs/daily}"
LOG_FILE="$LOG_DIR/$(date +%Y-%m-%d).log"
# Inside the repo (not $TMPDIR) so launchd, cron and a manual run all share the same lock.
LOCK_FILE="${LANDED_DAILY_LOCK_FILE:-$LOG_DIR/.daily.lock}"
TIMED_OUT_FILE="$LOG_DIR/.timed_out.$$"

log() { printf '%s %s\n' "$(date '+%Y-%m-%dT%H:%M:%S')" "$*" | tee -a "$LOG_FILE"; }

# ── restricted headless Claude (see header) ──────────────────────────────────
SETTINGS_FILE="$ROOT/scripts/headless.settings.json"
[[ -f "$SETTINGS_FILE" ]] || { echo "missing $SETTINGS_FILE" >&2; exit 1; }

PROMPT="/morning-brief"
if [[ ${#EXTRA_ARGS[@]} -gt 0 ]]; then
  PROMPT+=" ${EXTRA_ARGS[*]}"
fi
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

mkdir -p "$LOG_DIR"

# ── lock against re-entry: a kernel lock (flock(2)) on fd 9 ──────────────────
# The kernel drops it when this script ends, is killed (even SIGKILL) or the Mac reboots, so
# there is no stale lock to clean up and no pid that can be reused. /usr/bin/lockf (macOS) or
# flock (Linux) take it without waiting. A run that finds the lock taken logs one parseable
# `skipped (…)` line, which `landed schedule status` / `landed doctor` show as a warning.
STUCK_AFTER_S=$((TIMEOUT_S + GRACE_S + 60))
# take_lock: 0 = taken, 1 = held by another run, 2 = no lock tool or the tool failed.
take_lock() {
  local code=0
  if [[ -x /usr/bin/lockf ]]; then
    /usr/bin/lockf -s -t 0 9 || code=$?
    [[ "$code" -eq 75 ]] && return 1  # EX_TEMPFAIL: already locked
  elif command -v flock >/dev/null 2>&1; then
    flock -n 9 || code=$?
    [[ "$code" -eq 1 ]] && return 1
  else
    LOCK_ERROR="no lock tool: needs /usr/bin/lockf or flock"
    return 2
  fi
  [[ "$code" -eq 0 ]] && return 0
  LOCK_ERROR="could not take the lock (exit $code)"
  return 2
}
exec 9>>"$LOCK_FILE"
LOCK_ERROR=""
lock_status=0
take_lock || lock_status=$?
if [[ "$lock_status" -eq 2 ]]; then
  log "finished with exit code 1 ($LOCK_ERROR)"
  exit 1
fi
if [[ "$lock_status" -ne 0 ]]; then
  holder_pid="" holder_since=""
  read -r holder_pid holder_since _ < "$LOCK_FILE" 2>/dev/null || true
  if [[ "$holder_pid" =~ ^[0-9]+$ && "$holder_since" =~ ^[0-9]+$ ]] \
    && (( $(date +%s) - holder_since > STUCK_AFTER_S )); then
    log "skipped (previous run has held the lock for more than ${STUCK_AFTER_S}s: pid $holder_pid)"
  else
    log "skipped (another run is in progress)"
  fi
  exit 0
fi
printf '%s %s\n' "$$" "$(date +%s)" > "$LOCK_FILE"  # who holds it, since when (for the log)
trap 'rm -f "$TIMED_OUT_FILE"' EXIT

if ! command -v claude >/dev/null 2>&1; then
  log "finished with exit code 127 (claude CLI not found on PATH)"
  exit 127
fi

log "starting morning brief (timeout ${TIMEOUT_S}s, read-only, never applies)"
# fd 9 is closed for claude: processes it leaves behind cannot keep the lock.
"${CMD[@]}" 9>&- >>"$LOG_FILE" 2>&1 &
CHILD=$!

# Watchdog: polls once a second (exits as soon as the run ends), then TERM, then KILL.
(
  waited=0
  while kill -0 "$CHILD" 2>/dev/null; do
    if [[ "$waited" -ge "$TIMEOUT_S" ]]; then
      : > "$TIMED_OUT_FILE"
      echo "timeout after ${TIMEOUT_S}s; stopping the run" >>"$LOG_FILE"
      kill -TERM "$CHILD" 2>/dev/null || true
      grace=0
      while kill -0 "$CHILD" 2>/dev/null && [[ "$grace" -lt "$GRACE_S" ]]; do
        sleep 1; grace=$((grace + 1))
      done
      kill -KILL "$CHILD" 2>/dev/null || true
      exit 0
    fi
    sleep 1; waited=$((waited + 1))
  done
) &
WATCHDOG=$!

STATUS=0
wait "$CHILD" || STATUS=$?
wait "$WATCHDOG" 2>/dev/null || true
if [[ -f "$TIMED_OUT_FILE" ]]; then
  STATUS=124
fi
log "finished with exit code $STATUS (log: $LOG_FILE)"
exit "$STATUS"
