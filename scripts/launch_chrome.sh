#!/usr/bin/env bash
# Launch the isolated job-search Chrome used by /apply.
#
#  * separate profile dir (never your everyday browser: no banking sessions, no saved passwords);
#    the everyday Chrome / Chromium profile directories are refused
#  * remote debugging bound to 127.0.0.1 only
#  * refuses to start if the port is already taken by something that is not our Chrome
#  * never runs in unattended mode (LANDED_HEADLESS)
#
# Same behaviour as `landed chrome launch` (src/landed_agent/auto_applier.py).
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
PROFILE_DIR="${PROFILE_DIR%/}"
[[ "$PORT" =~ ^[0-9]+$ ]] || fail "port must be a number: $PORT"
(( PORT >= 1 && PORT <= 65535 )) || fail "port must be between 1 and 65535: $PORT"
[[ -n "$PROFILE_DIR" ]] || fail "the profile directory must not be empty"

# Real path of a directory that may not exist yet: the deepest existing parent is resolved
# (symlinks included) and the missing tail is appended as written.
real_dir() {
  local path="$1" rest="" base
  [[ "$path" == /* ]] || path="$PWD/$path"
  while [[ ! -d "$path" && "$path" != "/" ]]; do
    rest="/$(basename "$path")${rest}"
    path="$(dirname "$path")"
  done
  base="$(cd -P "$path" && pwd -P)"
  [[ "$base" == "/" ]] && base=""
  printf '%s%s' "$base" "$rest"
}

lower() { printf '%s' "$1" | tr '[:upper:]' '[:lower:]'; }

case "/${PROFILE_DIR}/" in
  */../*) fail "the profile directory must not contain '..': $PROFILE_DIR" \
               "use a plain folder, e.g. ~/.landed-agent-chrome-profile" ;;
esac

# Same rule as auto_applier._same_dir: real paths, case-insensitive (APFS), equal or nested.
profile_real="$(lower "$(real_dir "$PROFILE_DIR")")"
for everyday in \
  "$HOME/Library/Application Support/Google/Chrome" \
  "$HOME/Library/Application Support/Chromium" \
  "$HOME/.config/google-chrome" \
  "$HOME/.config/chromium"; do
  everyday_real="$(lower "$(real_dir "$everyday")")"
  if [[ "$profile_real" == "$everyday_real" || "$profile_real" == "$everyday_real"/* ]]; then
    fail "refusing to use your everyday Chrome profile for job applications: $PROFILE_DIR" \
         "set CHROME_PROFILE_DIR to a separate folder, e.g. ~/.landed-agent-chrome-profile"
  fi
done

version_json() {
  curl -s -m 2 --noproxy '*' "http://127.0.0.1:${PORT}/json/version" 2>/dev/null || true
}

endpoint_up() {
  version_json | grep -q '"Browser"'
}

# yes / no / unknown: is the browser on the port using PROFILE_DIR? Chrome writes
# <user-data-dir>/DevToolsActivePort (the port, then /devtools/browser/<id>); both must match.
ours() {
  local marker="$PROFILE_DIR/DevToolsActivePort" ws_path port_line path_line
  ws_path="$(version_json | sed -n 's|.*"webSocketDebuggerUrl"[[:space:]]*:[[:space:]]*"ws://[^/"]*\(/[^"]*\)".*|\1|p' | head -n 1)"
  [[ -r "$marker" && -n "$ws_path" ]] || { printf 'unknown'; return; }
  port_line="$(sed -n 1p "$marker")"
  path_line="$(sed -n 2p "$marker")"
  if [[ "$port_line" == "$PORT" && "$path_line" == "$ws_path" ]]; then printf 'yes'; else printf 'no'; fi
}

report_running() {
  case "$(ours)" in
    yes) ok "Job-search Chrome is running on 127.0.0.1:${PORT} (profile: ${PROFILE_DIR})"; return 0 ;;
    no) fail "the browser on 127.0.0.1:${PORT} is not the job-search Chrome (it does not use ${PROFILE_DIR})" \
             "close it, or set CHROME_CDP_PORT to another port in .env" ;;
    *) warn "a Chrome debugging endpoint is up on 127.0.0.1:${PORT}, but it could not be checked against ${PROFILE_DIR}"
       printf '  %smake sure it is the window you started with this script%s\n' "$DIM" "$RESET"
       return 0 ;;
  esac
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

headless="$(printf '%s' "${LANDED_HEADLESS:-}" | tr '[:upper:]' '[:lower:]' | tr -d '[:space:]')"
if [[ "$MODE" != "status" && -n "$headless" && ! "$headless" =~ ^(0|false|no|off)$ ]]; then
  fail "LANDED_HEADLESS is set: the job-search browser is never started unattended" \
       "run this yourself in a terminal (without LANDED_HEADLESS)"
fi

if [[ "$MODE" == "status" ]]; then
  if endpoint_up; then report_running; exit 0; fi
  warn "No Chrome debugging endpoint on 127.0.0.1:${PORT} — start it with: bash scripts/launch_chrome.sh"
  exit 1
fi

if endpoint_up; then
  report_running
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
