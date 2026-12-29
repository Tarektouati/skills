# shellcheck shell=sh
# Shared helpers for the ship-issues scripts. Source, don't execute.

POLL=${SHIP_POLL:-10}   # seconds between two looks at an agent (tests set 0)

die() { # die <message> [exit code]
  printf 'ship-issues: %s\n' "$1" >&2
  exit "${2:-1}"
}

need() {
  for _bin in "$@"; do
    command -v "$_bin" >/dev/null 2>&1 || die "missing required command: $_bin"
  done
}

require_herdr() {
  [ "${HERDR_ENV:-}" = 1 ] || die "not running inside a Herdr pane (HERDR_ENV != 1)"
  need herdr jq
}

is_uint() { case "$1" in '' | *[!0-9]*) return 1 ;; esac; }

now() { date +%s; }

# agent_status <name>: idle, done, working, blocked, unknown, or gone when no such agent exists.
# Herdr itself says unknown for a live agent it can't classify. Its errors are JSON on stderr.
agent_status() {
  _s=$(herdr agent get "$1" 2>&1 | jq -r '.result.agent.agent_status //
    (if .error.code == "agent_not_found" then "gone" else empty end)' 2>/dev/null) || true
  printf '%s\n' "${_s:-unknown}"
}

# screen <name>: the visible screen without blank lines. Prints nothing, without failing,
# when it is blank or can't be read: under set -e a failure would end the caller silently.
screen() {
  herdr agent read "$1" --source visible --format text 2>/dev/null | grep -v '^[[:space:]]*$' || true
}

# send_prompt <name> <file>: deliver the file's text as a prompt.
send_prompt() {
  _out=$(herdr agent prompt "$1" "$(cat "$2")" 2>&1) || die "prompt to $1 failed, read its screen before sending again: $_out"
  _err=$(printf '%s' "$_out" | jq -r '.error // empty' 2>/dev/null) || true
  [ -z "$_err" ] || die "prompt to $1 failed, read its screen before sending again: $_err"
}

# wait_working <name>: true once the agent has started on a prompt.
wait_working() {
  _i=0
  while [ "$_i" -lt 15 ]; do
    [ "$(agent_status "$1")" = working ] && return 0
    _i=$((_i + 1))
    sleep "$((POLL > 0 ? 1 : 0))"
  done
  return 1
}
