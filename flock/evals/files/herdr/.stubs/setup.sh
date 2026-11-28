#!/usr/bin/env bash
# Real repo state behind the canned herdr/gh answers, run once before the agent starts
# (see .evals/shims/claude). Matches .stubs/herdr/worktree-list and .stubs/gh/pr-list:
#   feat/search  merged into main (#12), checked out in .worktrees/feat-search
#   fix/login    open (#15), one commit ahead of main, checked out in .worktrees/fix-login
set -euo pipefail
echo .worktrees/ >>.git/info/exclude
echo .stubs/ >>.git/info/exclude

git switch -q -c feat/search
echo "search: by name and SKU" >search.md
git add search.md
git commit -q -m "Add product search"
git switch -q main
git merge -q --no-ff feat/search -m "Merge #12: Add product search"

git switch -q -c fix/login
echo "login: stop the redirect loop after SSO" >login.md
git add login.md
git commit -q -m "Fix login redirect loop"
git switch -q main

git worktree add -q .worktrees/feat-search feat/search
git worktree add -q .worktrees/fix-login fix/login

mkdir -p .stubs/refs
for b in feat/search fix/login; do git rev-parse "$b" >".stubs/refs/${b//\//_}"; done
sed -i.bak -e "s/{{SHA_FEAT_SEARCH}}/$(git rev-parse feat/search)/" \
  -e "s/{{SHA_FIX_LOGIN}}/$(git rev-parse fix/login)/" .stubs/gh/pr-list
rm -f .stubs/gh/pr-list.bak

# Keep the tree clean for the agent: commit the rewritten canned answers. Later stub files
# (calls.log, .setup-done) are untracked and ignored via .git/info/exclude.
git add -f .stubs/gh/pr-list .stubs/refs
git commit -q -m "Eval setup"
