#!/usr/bin/env bash
# Launch the isolated job-search Chrome used by /apply.
#
#  * separate profile dir (never your everyday browser: no banking sessions, no saved passwords)
#  * remote debugging bound to 127.0.0.1 only
#  * refuses to start if the port is already taken by something that is not our Chrome
#
# Usage: bash scripts/launch_chrome.sh [--port 9222] [--profile DIR] [--status] [--print]
set -euo pipefail

PORT="${CHROME_CDP_PORT:-9222}"
PROFILE_DIR="${CHROME_PROFILE_DIR:-$HOME/.landed-agent-chrome-profile}"
MODE="launch"

if [[ -t 1 ]]; then
  GREEN=$'\033[32m'; RED=$'\033[31m'; YELLOW=$'\033[33m'; DIM=$'\033[2m'; RESET=$'\033[0m'
else
  GREEN=""; RED=""; YELLOW=""; DIM=""; RESET=""
fi
ok()   { printf '%s✓%s %s\n' "$GREEN" "$RESET" "$1"; }
warn() { printf '%s!%s %s\n' "$YELLOW" "$RESET" "$1"; }
fail() { printf '%s✗%s %s\n' "$RED" "$RESET" "$1" >&2; [[ $# -gt 1 ]] && printf '  %s→ %s%s\n' "$DIM" "$2" "$RESET" >&2; exit 1; }

usage() {
  cat <<'EOF'
Launch the isolated job-search Chrome (CDP on 127.0.0.1).

Options:
  --port N        remote debugging port (default: $CHROME_CDP_PORT or 9222)
  --profile DIR   user data dir (default: $CHROME_PROFILE_DIR or ~/.landed-agent-chrome-profile)
  --status        only report whether the debugging endpoint is up
  --print         print the Chrome command instead of running it
  -h, --help      show this help
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --port) PORT="$2"; shift 2 ;;
    --profile) PROFILE_DIR="$2"; shift 2 ;;
    --status) MODE="status"; shift ;;
    --print) MODE="print"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) fail "unknown option: $1" "run with --help" ;;
  esac
done

PROFILE_DIR="${PROFILE_DIR/#\~/$HOME}"
[[ "$PORT" =~ ^[0-9]+$ ]] || fail "port must be a number: $PORT"

endpoint_up() {
  curl -s -m 2 "http://127.0.0.1:${PORT}/json/version" 2>/dev/null | grep -q '"Browser"'
}

port_in_use() {
  lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1
}

find_chrome() {
  local candidates=(
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    "$HOME/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    "/Applications/Google Chrome Beta.app/Contents/MacOS/Google Chrome Beta"
    "/Applications/Chromium.app/Contents/MacOS/Chromium"
  )
  local c
  for c in "${candidates[@]}"; do
    if [[ -x "$c" ]]; then printf '%s' "$c"; return 0; fi
  done
  for c in google-chrome google-chrome-stable chromium chromium-browser; do
    if command -v "$c" >/dev/null 2>&1; then command -v "$c"; return 0; fi
  done
  return 1
}

if [[ "$MODE" == "status" ]]; then
  if endpoint_up; then ok "Chrome debugging endpoint is up on 127.0.0.1:${PORT}"; exit 0; fi
  warn "No Chrome debugging endpoint on 127.0.0.1:${PORT} — start it with: bash scripts/launch_chrome.sh"
  exit 1
fi

if endpoint_up; then
  ok "Job-search Chrome is already running on 127.0.0.1:${PORT} (profile: ${PROFILE_DIR})"
  exit 0
fi
if port_in_use; then
  fail "port ${PORT} is already in use by another program" \
       "free it (lsof -nP -iTCP:${PORT}) or set CHROME_CDP_PORT to another port in .env"
fi

CHROME="$(find_chrome)" || fail "Google Chrome not found" "install Chrome from https://www.google.com/chrome/"

ARGS=(
  "--user-data-dir=${PROFILE_DIR}"
  "--remote-debugging-port=${PORT}"
  "--remote-debugging-address=127.0.0.1"
  "--no-first-run"
  "--no-default-browser-check"
  "--disable-features=Translate"
)

if [[ "$MODE" == "print" ]]; then
  printf '%q ' "$CHROME" "${ARGS[@]}"; printf '\n'; exit 0
fi

mkdir -p "$PROFILE_DIR"
chmod 700 "$PROFILE_DIR"
nohup "$CHROME" "${ARGS[@]}" >/dev/null 2>&1 &

for _ in $(seq 1 30); do
  if endpoint_up; then
    ok "Job-search Chrome started on 127.0.0.1:${PORT}"
    printf '  %sprofile: %s%s\n' "$DIM" "$PROFILE_DIR" "$RESET"
    printf '  Next: log in to LinkedIn / Workday / Greenhouse in THIS window only, then run /apply <job_id>.\n'
    exit 0
  fi
  sleep 0.5
done
fail "Chrome did not open the debugging port within 15 s" \
     "close all windows of this profile and retry, or run with --print to start it manually"
