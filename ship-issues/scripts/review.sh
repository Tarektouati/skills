#!/bin/sh
# review.sh — start a Cursor agent in plan mode next to an issue's agent and give it a review.
#
# Usage: review.sh PANE CWD NAME FILE
#   PANE  the pane of the issue's Claude agent, split to the right
#   CWD   the worktree, which this script lets Cursor trust: only pass one you created
#   NAME  the new agent's name, for example review-42
#   FILE  the review prompt (see references/briefs.md)
#
# It fails, without sending the prompt again, when the review did not visibly start.
set -eu
. "$(dirname "$0")/lib.sh"

[ $# -eq 4 ] || { sed -n '4,10p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
pane=$1 cwd=$2 name=$3 file=$4
require_herdr
[ -d "$cwd" ] || die "$cwd is not a directory"
[ -s "$file" ] || die "$file is missing or empty"
second=$((POLL > 0 ? 1 : 0))

new=$(herdr pane split "$pane" --direction right --cwd "$cwd" --no-focus | jq -r '.result.pane.pane_id // empty')
[ -n "$new" ] || die "could not split $pane"
echo "pane: $new"

# A new pane's shell can still be starting (agent_pane_busy).
try=1
while :; do
  sleep "$((second * 3))"
  out=$(herdr agent start "$name" --kind cursor --pane "$new" -- --plan 2>&1) && break
  # Herdr's documented answer for an agent blocked at startup: it runs, and the loop below looks for
  # the trust prompt. (Herdr 0.9.5 reports Cursor's trust prompt as a normal start.)
  printf '%s' "$out" | grep -q agent_not_ready && break
  printf '%s' "$out" | grep -q agent_pane_busy || die "could not start $name in $new: $out"
  try=$((try + 1))
  [ "$try" -le 3 ] || die "$new stays busy, $name not started"
done

ready() { screen "$name" | tail -9 | grep -q 'Plan (shift+tab'; }

trusted=0 i=0
until ready; do
  if [ "$trusted" = 0 ] && screen "$name" | grep -q '\[a\] Trust this workspace'; then
    herdr agent send-keys "$name" a >/dev/null
    trusted=1
    echo "trusted: $cwd"
  fi
  i=$((i + 1))
  # The old trust prompt can stay on the screen, so only the input box tells that it is ready.
  [ "$i" -lt 45 ] || die "$name is not ready in plan mode, review not sent"
  sleep "$second"
done

send_prompt "$name" "$file"
if ! wait_working "$name"; then
  # Text sent too early waits in the input box.
  herdr agent send-keys "$name" enter >/dev/null
  wait_working "$name" || die "the review was sent to $name but did not start: read its screen"
fi
echo "reviewing: $name"
