#!/bin/sh
# agent.sh — wait for a Claude Code agent in Herdr, approve its plan, or send it work in plan mode.
#
# Usage: agent.sh wait NAME [--timeout SECONDS]   until it is blocked or really idle; prints its screen
#        agent.sh approve NAME FILE               accept the plan menu, then send FILE as the go-ahead
#        agent.sh plan NAME FILE                  switch to plan mode, then send FILE
#
# approve changes nothing when the agent is not in the expected state. plan sends nothing then, but
# can leave the agent in another permission mode, and says so.
# wait exits 3 on a timeout, 4 when the agent no longer exists. Run it in the background: it can take long.
set -eu
. "$(dirname "$0")/lib.sh"

usage() { sed -n '4,10p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }

[ $# -ge 2 ] || usage
cmd=$1 name=$2
shift 2
require_herdr

readable() { [ -s "$1" ] || die "$1 is missing or empty, nothing sent"; }

case "$cmd" in
  wait)
    timeout=3600
    if [ $# -gt 0 ]; then
      [ "$1" = --timeout ] && [ $# -eq 2 ] && is_uint "$2" || usage
      timeout=$2
    fi
    end=$(($(now) + timeout))
    quiet=0 gone=0
    while :; do
      status=$(agent_status "$name")
      if [ "$status" = gone ]; then gone=$((gone + 1)); else gone=0; fi
      if [ "$gone" -ge 3 ]; then
        echo "gone: $name no longer exists"
        exit 4
      fi
      case "$status" in
        blocked) break ;;
        idle | done)
          # An agent that waits for its own background shells also shows as done.
          if screen "$name" | tail -6 | grep -Eq '[0-9]+ shells?'; then quiet=0; else quiet=$((quiet + 1)); fi
          [ "$quiet" -ge 3 ] && break
          ;;
        *) quiet=0 ;;
      esac
      if [ "$(now)" -ge "$end" ]; then
        echo "timeout: $name is $status"
        exit 3
      fi
      sleep "$POLL"
    done
    echo "status: $status"
    screen "$name"
    ;;
  approve)
    [ $# -eq 1 ] || usage
    readable "$1"
    shown=$(screen "$name")
    printf '%s\n' "$shown" | grep -q 'Would you like to proceed' || die "$name shows no plan menu, nothing sent"
    # The options can change between versions: only press 1 when it is the one we mean.
    printf '%s\n' "$shown" | grep -Eq '1\. Yes, and use auto mode' ||
      die "option 1 of $name's menu is not \"Yes, and use auto mode\", nothing sent"
    herdr agent send-keys "$name" 1 >/dev/null
    i=0
    while screen "$name" | grep -q 'Would you like to proceed'; do
      i=$((i + 1))
      [ "$i" -lt 15 ] || die "the plan menu of $name is still open, go-ahead not sent"
      sleep "$((POLL > 0 ? 1 : 0))"
    done
    send_prompt "$name" "$1"
    echo "approved: $name, go-ahead sent"
    ;;
  plan)
    [ $# -eq 1 ] || usage
    readable "$1"
    status=$(agent_status "$name")
    case "$status" in idle | done) ;; *) die "$name is $status, nothing sent" ;; esac
    # The number of modes differs, so only the footer tells when the cycle is back at its start.
    first=$(screen "$name" | tail -3)
    footer=$first moved=0 i=0
    until printf '%s\n' "$footer" | grep -q 'plan mode on'; do
      if [ "$footer" != "$first" ]; then
        moved=1
      elif [ "$moved" = 1 ]; then
        die "$name has no plan mode, it is back in the mode it started in, nothing sent"
      fi
      i=$((i + 1))
      [ "$i" -le 5 ] ||
        die "pressed shift+tab 5 times without reaching plan mode, nothing sent: the permission mode of $name may have changed, read its screen"
      herdr agent send-keys "$name" shift+tab >/dev/null
      sleep "$((POLL > 0 ? 1 : 0))"
      footer=$(screen "$name" | tail -3)
    done
    send_prompt "$name" "$1"
    wait_working "$name" || die "sent to $name, but it did not start: read its screen"
    echo "planning: $name"
    ;;
  *) usage ;;
esac
