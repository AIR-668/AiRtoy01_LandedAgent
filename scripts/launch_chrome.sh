#!/usr/bin/env bash
# Launch the isolated job-search Chrome used by /apply.
#
#  * separate profile dir (never your everyday browser: no banking sessions, no saved passwords);
#    the everyday Chrome / Chromium profile directories are refused
#  * remote debugging bound to 127.0.0.1 only
#  * a running endpoint is reused only when it is confirmed to be the job-search Chrome: every
#    process listening on 127.0.0.1:PORT must have been started with --user-data-dir=PROFILE_DIR
#    and --remote-debugging-port=PORT (lsof + ps or /proc). Anything else, or a process that
#    cannot be seen, is refused. Chrome writes DevToolsActivePort only for an ephemeral
#    --remote-debugging-port=0 (which also marks the browser as automation-controlled), never
#    for this fixed port.
#  * never runs in unattended mode (LANDED_HEADLESS)
#
# Same behaviour as `landed chrome launch` (src/landed_agent/auto_applier.py).
#
# Usage: bash scripts/launch_chrome.sh [--port 9222] [--profile DIR] [--status] [--print]
set -euo pipefail

PORT="${CHROME_CDP_PORT:-9222}"
PROFILE_DIR="${CHROME_PROFILE_DIR:-$HOME/.landed-agent-chrome-profile}"
MODE="launch"
PROC_DIR="/proc"  # Linux: the exact argv of a process
OS_NAME="$(uname -s)"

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
  --status        only report whether the job-search Chrome is up on that port
  --print         print the Chrome command instead of running it
  -h, --help      show this help
EOF
}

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

version_json() {
  curl -s -m 2 --noproxy '*' "http://127.0.0.1:${PORT}/json/version" 2>/dev/null || true
}

endpoint_up() {
  version_json | grep -q '"Browser"'
}

# The system lsof / ps: well-known paths first (`uv run` puts .venv/bin first on PATH), then PATH.
system_tool() {
  local name="$1" path
  shift
  for path in "$@"; do
    if [[ -x "$path" ]]; then printf '%s' "$path"; return 0; fi
  done
  if command -v "$name" >/dev/null 2>&1; then command -v "$name"; return 0; fi
  return 1
}
lsof_tool() { system_tool lsof /usr/sbin/lsof /usr/bin/lsof /sbin/lsof /bin/lsof; }
ps_tool() { system_tool ps /bin/ps /usr/bin/ps; }

# The argv of process $1 joined by spaces. Linux: /proc/<pid>/cmdline (exact). Otherwise ps
# with a UTF-8 locale: under the C locale macOS ps vis-escapes non-ASCII (`M-fM-1...`).
command_line() {
  local pid="$1" line locale="C.UTF-8" ps
  if [[ -r "$PROC_DIR/$pid/cmdline" ]]; then
    line="$(tr '\0' ' ' <"$PROC_DIR/$pid/cmdline")"
    line="${line% }"
    if [[ -n "$line" ]]; then printf '%s' "$line"; return 0; fi
  fi
  ps="$(ps_tool)" || return 1
  if [[ "$OS_NAME" == "Darwin" ]]; then locale="en_US.UTF-8"; fi
  LC_ALL="$locale" "$ps" -ww -o command= -p "$pid" 2>/dev/null
}

# PIDs listening on PORT for 127.0.0.1 (`127.0.0.1` or `*`; [::1] is another socket).
listener_pids() {
  local lsof
  lsof="$(lsof_tool)" || return 1
  "$lsof" -nP -iTCP:"$PORT" -sTCP:LISTEN -Fpn 2>/dev/null | awk '
    /^p[0-9]+$/ { pid = substr($0, 2); next }
    /^p/ { pid = ""; next }
    /^n/ && pid != "" {
      host = substr($0, 2); sub(/:[^:]*$/, "", host)
      if ((host == "127.0.0.1" || host == "*") && !(pid in seen)) { seen[pid] = 1; print pid }
    }' || true
}

# Text after the last " --flag=" or " -flag=" (Chrome accepts both; the last value wins).
flag_tail() {
  local line=" $1" best="" tail prefix found=0
  for prefix in "--" "-"; do
    tail="${line##*" ${prefix}$2="}"
    if [[ "$tail" != "$line" ]]; then
      if [[ "$found" == 0 || ${#tail} -lt ${#best} ]]; then best="$tail"; fi
      found=1
    fi
  done
  if [[ "$found" == 0 ]]; then return 1; fi
  printf '%s' "$best"
}

# yes / no for one command line (same rules as auto_applier._launched_as_ours).
launched_as_ours() {
  local command="${1%% -- *}" port_tail data_tail data_dir="" end  # no switch after " -- "
  port_tail="$(flag_tail "$command" remote-debugging-port)" || { printf 'no'; return; }
  [[ "${port_tail%% *}" == "$PORT" ]] || { printf 'no'; return; }
  data_tail="$(flag_tail "$command" user-data-dir)" || { printf 'no'; return; }
  # we always launch with an absolute path: a relative one is never the job-search Chrome
  [[ "$data_tail" == /* ]] || { printf 'no'; return; }
  # ps joins argv with spaces: the longest prefix cut at a space that is a directory
  # (4096 = PATH_MAX on Linux: nothing longer can be a folder)
  data_tail="${data_tail:0:4097}"
  for (( end = ${#data_tail}; end > 0; end-- )); do
    (( end <= 4096 )) || continue
    if (( end == ${#data_tail} )) || [[ "${data_tail:end:1}" == " " ]]; then
      if [[ -d "${data_tail:0:end}" ]]; then data_dir="${data_tail:0:end}"; break; fi
    fi
  done
  # -ef: same device and inode (symlinks and case variants are the same folder)
  if [[ -n "$data_dir" && -d "$PROFILE_DIR" && "$data_dir" -ef "$PROFILE_DIR" ]]; then
    printf 'yes'
  else
    printf 'no'
  fi
}

# yes / no / unknown: was every process listening on 127.0.0.1:PORT started with
# --user-data-dir=PROFILE_DIR and --remote-debugging-port=PORT? unknown: no lsof / ps, or a
# process they cannot see (another user's, root's).
ours() {
  local pids pid command
  local -a commands=()
  pids="$(listener_pids)" || { printf 'unknown'; return; }
  [[ -n "$pids" ]] || { printf 'unknown'; return; }
  for pid in $pids; do
    command="$(command_line "$pid")" || { printf 'unknown'; return; }
    [[ -n "$command" ]] || { printf 'unknown'; return; }
    commands+=("$command")
  done
  for command in "${commands[@]}"; do
    if [[ "$(launched_as_ours "$command")" == "no" ]]; then printf 'no'; return; fi
  done
  printf 'yes'
}

# Only the confirmed job-search Chrome is reused; anything else on the port is refused.
report_running() {
  case "$(ours)" in
    yes) ok "Job-search Chrome is running on 127.0.0.1:${PORT} (profile: ${PROFILE_DIR})"; return 0 ;;
    no) fail "the program on 127.0.0.1:${PORT} is not the job-search Chrome (it was not started with ${PROFILE_DIR})" \
             "close it, or set CHROME_CDP_PORT to another port in .env" ;;
    *) fail "the program on 127.0.0.1:${PORT} could not be confirmed as the job-search Chrome" \
            "close it (see: lsof -nP -iTCP:${PORT}; if lsof shows nothing it belongs to another user) or set CHROME_CDP_PORT to another port in .env; on Linux install lsof first" ;;
  esac
}

# In use when lsof sees a listener, or when anything accepts a connection (a listener of
# another user is invisible to lsof).
port_in_use() {
  local lsof
  if lsof="$(lsof_tool)" && "$lsof" -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
    return 0
  fi
  (exec 3<>"/dev/tcp/127.0.0.1/${PORT}") 2>/dev/null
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

main() {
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

  case "/${PROFILE_DIR}/" in
    */../*) fail "the profile directory must not contain '..': $PROFILE_DIR" \
                 "use a plain folder, e.g. ~/.landed-agent-chrome-profile" ;;
  esac
  # Chrome gets an absolute path, so `ps` shows the folder the ownership check compares.
  [[ "$PROFILE_DIR" == /* ]] || PROFILE_DIR="$PWD/$PROFILE_DIR"

  # Same rule as auto_applier._same_dir: real paths, case-insensitive (APFS), equal or nested.
  local profile_real everyday everyday_real headless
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

  local chrome
  chrome="$(find_chrome)" || fail "Google Chrome not found" "install Chrome from https://www.google.com/chrome/"

  local args=(
    "--user-data-dir=${PROFILE_DIR}"
    "--remote-debugging-port=${PORT}"
    "--remote-debugging-address=127.0.0.1"
    "--no-first-run"
    "--no-default-browser-check"
    "--disable-features=Translate"
  )

  if [[ "$MODE" == "print" ]]; then
    printf '%q ' "$chrome" "${args[@]}"; printf '\n'; exit 0
  fi

  mkdir -p "$PROFILE_DIR"
  chmod 700 "$PROFILE_DIR"
  nohup "$chrome" "${args[@]}" >/dev/null 2>&1 &

  local _
  for _ in $(seq 1 30); do
    if endpoint_up; then
      case "$(ours)" in
        no) fail "the program now on 127.0.0.1:${PORT} is not the Chrome just started" \
                 "close it, or set CHROME_CDP_PORT to another port in .env" ;;
        unknown) warn "started, but /apply will refuse it until its process can be seen (on Linux install lsof)" ;;
      esac
      ok "Job-search Chrome started on 127.0.0.1:${PORT}"
      printf '  %sprofile: %s%s\n' "$DIM" "$PROFILE_DIR" "$RESET"
      printf '  Next: log in to LinkedIn / Workday / Greenhouse in THIS window only, then run /apply <job_id>.\n'
      exit 0
    fi
    sleep 0.5
  done
  fail "Chrome did not open the debugging port within 15 s" \
       "close all windows of this profile and retry, or run with --print to start it manually"
}

# Run when executed (also `bash -s < launch_chrome.sh`, where BASH_SOURCE is empty and `set -u`
# would stop on it); tests `source` the script to call its functions with fake tools.
if [[ "${BASH_SOURCE[0]:-$0}" == "$0" ]]; then
  main "$@"
fi
