#!/usr/bin/env bash
# Fake CLI used by evals in place of herdr, gh and glab (symlinked as each name in bin/).
#
# The agent under test runs with --dangerously-skip-permissions, so these stubs are what keeps
# an eval from touching real Herdr sessions, PRs or MRs. They never do anything; they:
#   1. append the call ("<tool> <args>") to .stubs/calls.log, and
#   2. print a canned response from .stubs/<tool>/<key> if the case provides one.
#
# .stubs/ is found by walking up from $PWD, so it lives at the root of the case's fixture
# files. <key> is the call's leading non-flag words joined by "-" ("/" becomes "_"), tried
# longest first: `gh pr view 7 --json x` tries pr-view-7, pr-view, pr, then _default.
# The token {{WS}} in a response is replaced with the directory that holds .stubs/, so
# canned JSON can name absolute paths inside the case workspace.
set -u
tool=$(basename "$0")

root=$PWD
while [ "$root" != / ] && [ ! -d "$root/.stubs" ]; do root=$(dirname "$root"); done
if [ ! -d "$root/.stubs" ]; then
  # Agent left the workspace: still record the call where the run can see it.
  root=${EVAL_STUB_FALLBACK_DIR:-${TMPDIR:-/tmp}}
  mkdir -p "$root/.stubs"
fi

printf '%s %s\n' "$tool" "$*" >>"$root/.stubs/calls.log"

words=()
for arg in "$@"; do
  case "$arg" in -*) break ;; esac
  words+=("${arg//\//_}")
done

dir="$root/.stubs/$tool"
for ((n = ${#words[@]}; n > 0; n--)); do
  key=$(IFS=-; printf '%s' "${words[*]:0:n}")
  if [ -f "$dir/$key" ]; then
    sed "s#{{WS}}#$root#g" "$dir/$key"
    exit 0
  fi
done
if [ -f "$dir/_default" ]; then
  sed "s#{{WS}}#$root#g" "$dir/_default"
fi
exit 0
