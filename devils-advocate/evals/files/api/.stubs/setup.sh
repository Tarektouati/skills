#!/usr/bin/env bash
# Real branch behind picks-branch-adr, run once before the agent starts (see .evals/shims/claude).
# ase has already committed the whole fixture on main, ADR 0002 included. Move 0002 off main
# and re-add it in one commit on rfc/stateless-api, so it is the one ADR the branch adds.
# The branch also deletes ADR 0000: a deleted ADR must not count as a candidate, so the skill
# still picks 0002 without asking which one.
set -euo pipefail
echo .stubs/ >>.git/info/exclude

adr=docs/adr/0002-stateless-api.md
cp "$adr" .stubs/adr.md
git rm -q "$adr"
git commit -q -m "Move ADR 0002 to its own branch"

git switch -q -c rfc/stateless-api
cp .stubs/adr.md "$adr"
git add "$adr"
git commit -q -m "Propose ADR 0002: stateless API with JWT sessions"

git rm -q docs/adr/0000-record-architecture-decisions.md
git commit -q -m "Drop ADR 0000, the process now lives in the wiki"
