#!/bin/sh
# ci-watch.sh — wait for the checks of pull requests, and optionally mark them ready for review.
#
# Usage: ci-watch.sh --repo OWNER/REPO [--retries N] [--ready] [--timeout SECONDS] PR=SHA...
#   PR=SHA     the pull request and the full commit its checks must be for
#   --retries  re-run cancelled jobs that never got a machine, at most N times per PR (default 0)
#   --ready    once every check of every PR passed: mark the drafts ready for review
#
# Exit: 0 all passed, 1 something needs a person (a failure, a changed commit, no checks), 3 timeout.
# It never merges. Run it in the background.
set -eu
. "$(dirname "$0")/lib.sh"
POLL=${SHIP_POLL:-45}
NO_CHECKS=8 # looks in a row without any check before giving up on a PR, about 5 minutes

usage() { sed -n '4,10p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }

repo='' retries=0 ready=0 timeout=21000
while [ $# -gt 0 ]; do
  case "$1" in
    --repo) [ $# -ge 2 ] || usage; repo=$2; shift 2 ;;
    --retries) [ $# -ge 2 ] && is_uint "$2" || usage; retries=$2; shift 2 ;;
    --timeout) [ $# -ge 2 ] && is_uint "$2" || usage; timeout=$2; shift 2 ;;
    --ready) ready=1; shift ;;
    -*) usage ;;
    *) break ;;
  esac
done
[ -n "$repo" ] && [ $# -gt 0 ] || usage
for arg in "$@"; do
  printf '%s' "$arg" | grep -Eq '^[0-9]+=[0-9a-f]{40}$' || die "$arg is not PR=SHA with a full commit id" 2
done
need gh jq

tmp=$(mktemp -d "${TMPDIR:-/tmp}/ship-ci.XXXXXX")
trap 'rm -rf "$tmp"' EXIT
trap 'exit 143' HUP INT TERM # without an exit, the loop would go on after a kill

get() { cat "$tmp/$1" 2>/dev/null || printf '%s' "$2"; }
put() { printf '%s' "$2" >"$tmp/$1"; }
finish() { # finish <pr> <passed|stopped> <message>
  put "$1.state" "$2"
  echo "#$1 $3"
}
head_of() { gh pr view "$1" --repo "$repo" --json headRefOid --jq .headRefOid 2>/dev/null || true; }

# never_ran <checks-json>: true when every cancelled check is a job that never got a machine.
# Such a job is cancelled by GitHub after waiting, with no steps. A job cancelled by hand
# while still queued looks the same, which is why the retries are capped.
never_ran() {
  links=$(printf '%s' "$1" | jq -r '.[] | select(.bucket == "cancel") | .link')
  for link in $links; do
    job=$(printf '%s' "$link" | sed -n 's#.*/actions/runs/[0-9]*/job/\([0-9]*\).*#\1#p')
    [ -n "$job" ] || return 1
    steps=$(gh api "repos/$repo/actions/jobs/$job" --jq '.steps | length' 2>/dev/null) || return 1
    [ "$steps" = 0 ] || return 1
  done
}

look() { # look <pr> <sha>
  pr=$1 sha=$2
  head=$(head_of "$pr")
  [ -n "$head" ] || return 0 # GitHub did not answer: try again on the next round
  if [ "$head" != "$sha" ]; then
    finish "$pr" stopped "changed: its head is $head, not $sha"
    return 0
  fi
  # Exits non-zero while checks are pending or failed, and still prints them.
  checks=$(gh pr checks "$pr" --repo "$repo" --json name,bucket,link 2>"$tmp/err") || true
  # Checks can take a while to appear, but some PRs never get any.
  if grep -q 'no checks reported' "$tmp/err"; then
    none=$(($(get "$pr.none" 0) + 1))
    put "$pr.none" "$none"
    [ "$none" -lt "$NO_CHECKS" ] ||
      finish "$pr" stopped "no checks reported: no workflow runs for it, or it has a merge conflict"
    return 0
  fi
  counts=$(printf '%s' "$checks" | jq -r '
    def n(b): map(select(.bucket == b)) | length;
    "\(length) \(n("pending")) \(n("pass")) \(n("fail")) \(n("cancel"))"' 2>/dev/null) || return 0
  [ -n "$counts" ] || return 0
  put "$pr.none" 0
  # shellcheck disable=SC2086 # five numbers
  set -- $counts
  # Later jobs appear only when earlier ones end: believe the same settled counts twice.
  if [ "$1" = 0 ] || [ "$2" != 0 ] || [ "$(get "$pr.last" '')" != "$counts" ]; then
    put "$pr.last" "$counts"
    return 0
  fi
  if [ "$4" != 0 ]; then
    finish "$pr" stopped "failed: $(printf '%s' "$checks" | jq -r '[.[] | select(.bucket == "fail") | "\(.name) \(.link)"] | join(", ")')"
  elif [ "$5" != 0 ]; then
    tries=$(get "$pr.tries" 0)
    names=$(printf '%s' "$checks" | jq -r '[.[] | select(.bucket == "cancel") | .name] | join(", ")')
    if ! never_ran "$checks"; then
      finish "$pr" stopped "cancelled while running, or not a GitHub Actions job: $names"
    elif [ "$tries" -ge "$retries" ]; then
      finish "$pr" stopped "no machine for $names, after $tries re-runs"
    else
      put "$pr.tries" $((tries + 1))
      put "$pr.last" ''
      echo "#$pr re-run $((tries + 1)): no machine for $names"
      for run in $(printf '%s' "$checks" | jq -r '.[] | select(.bucket == "cancel") | .link' |
        sed -n 's#.*/actions/runs/\([0-9]*\)/.*#\1#p' | sort -u); do
        gh run rerun "$run" --repo "$repo" --failed >/dev/null ||
          { finish "$pr" stopped "could not re-run $run"; return 0; }
      done
    fi
  elif [ "$3" = 0 ]; then
    finish "$pr" stopped "no check passed (all skipped)"
  else
    finish "$pr" passed "passed: $3 checks"
  fi
}

end=$(($(now) + timeout))
while :; do
  open=0
  for arg in "$@"; do
    [ -n "$(get "${arg%%=*}.state" '')" ] || look "${arg%%=*}" "${arg#*=}"
    [ -n "$(get "${arg%%=*}.state" '')" ] || open=1
  done
  [ "$open" = 1 ] || break
  if [ "$(now)" -ge "$end" ]; then
    for arg in "$@"; do
      [ -n "$(get "${arg%%=*}.state" '')" ] || echo "#${arg%%=*} timeout: checks missing or still running"
    done
    exit 3
  fi
  sleep "$POLL"
done

for arg in "$@"; do
  [ "$(get "${arg%%=*}.state" '')" = passed ] || exit 1
done
[ "$ready" = 1 ] || exit 0
# A push may have landed meanwhile: check every PR before touching the first.
for arg in "$@"; do
  [ "$(head_of "${arg%%=*}")" = "${arg#*=}" ] || die "#${arg%%=*} changed or cannot be read, nothing marked ready"
done
for arg in "$@"; do
  gh pr ready "${arg%%=*}" --repo "$repo" >/dev/null
  echo "#${arg%%=*} ready for review"
done
