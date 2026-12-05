#!/usr/bin/env bash
# Run ase (agent-skill-eval) with this repo's eval setup. Used by the Madefile tasks.
#
#   .evals/ase.sh run --skill flock --evals flock/evals/evals.json [ase flags]
#   .evals/ase.sh run-all [ase flags]
#   .evals/ase.sh validate-all
#
# The agent model can be overridden with EVAL_AGENT_MODEL.
set -euo pipefail

repo=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
evals="$repo/.evals"
ase_version=0.14.0
# Call the real uv binary, not proto's shim: the shim puts ~/.local/bin ahead of PATH, which
# would let a personal `claude` (or herdr/gh) shadow the wrapper and stubs set up below.
uv_bin=uv
if command -v proto >/dev/null 2>&1; then
  found=$(proto bin uv 2>/dev/null | sed -E 's/.*"message":"([^"]+)".*/\1/' | tail -n 1)
  [ -x "$found" ] && uv_bin=$found
fi
ase=("$uv_bin" tool run --from "agent-skill-eval==$ase_version" ase)

cmd=${1:?usage: ase.sh <ase command> [args...]}
shift

case "$cmd" in
  run | run-all) ;;
  *) exec "${ase[@]}" "$cmd" "$@" ;; # validate, report, status...: no model calls
esac

# shims/claude execs the pinned CLI from .evals/node_modules, which is git-ignored, so each
# checkout and worktree needs its own install. Without it every run exits at once and grades
# as a failed agent run.
if [ ! -x "$evals/node_modules/.bin/claude" ]; then
  echo "evals: pinned Claude Code CLI missing; run made setup (npm ci --prefix .evals) in this checkout" >&2
  exit 1
fi

# Auth for the agent under test. The config dir below is empty, so a normal Claude Code
# login isn't visible: use a subscription token (`claude setup-token`) or an API key.
# An API key wins over the token in Claude Code, so drop it when a token is given.
if [ -n "${CLAUDE_CODE_OAUTH_TOKEN:-}" ]; then
  unset ANTHROPIC_API_KEY
  echo "evals: using your Claude subscription (CLAUDE_CODE_OAUTH_TOKEN); the cost line is an API-price estimate" >&2
elif [ -z "${ANTHROPIC_API_KEY:-}" ]; then
  echo "evals: set CLAUDE_CODE_OAUTH_TOKEN (run \`claude setup-token\`) or ANTHROPIC_API_KEY" >&2
  exit 1
fi

workspace="$evals/workspace"
mkdir -p "$workspace"

# The agent under test runs `claude -p --dangerously-skip-permissions`. Isolate it:
# - its own empty config dir, so globally installed skills, plugins, hooks and CLAUDE.md
#   can't leak into either arm (and the post-grade hook can read its transcripts);
# - stub herdr/gh/glab first on PATH, so nothing real is ever reached;
# - the pinned claude CLI from .evals/node_modules, through shims/claude, which first runs
#   the case's .stubs/setup.sh if it has one.
export CLAUDE_CONFIG_DIR="$workspace/claude-config"
rm -rf "$CLAUDE_CONFIG_DIR"
mkdir -p "$CLAUDE_CONFIG_DIR"
# - a fresh global git config: a user's global excludes (e.g. `.claude/` in
#   ~/.gitignore_global) make ase's `git add` of the installed skill fail, and their
#   hooks or commit signing must not run inside eval workspaces either;
export GIT_CONFIG_GLOBAL="$workspace/gitconfig"
export GIT_CONFIG_NOSYSTEM=1
printf '[init]\n\tdefaultBranch = main\n[commit]\n\tgpgsign = false\n' >"$GIT_CONFIG_GLOBAL"
# - no case workspaces (or worktrees agents made next to them) left from earlier runs;
rm -rf "$workspace"/agent-skill-eval-* "$workspace/.stubs"
export PATH="$evals/stubs/bin:$evals/shims:$PATH"
export EVAL_STUB_FALLBACK_DIR="$workspace"
export HERDR_ENV=1
unset HERDR_WORKSPACE_ID HERDR_TAB_ID HERDR_PANE_ID GH_TOKEN GITHUB_TOKEN GITLAB_TOKEN

# Every check is deterministic (structured assertions + the post-grade hook): no LLM judge.
# Fail before any model call if the agent would see a real claude, herdr, gh or glab.
preflight="for t in claude herdr gh glab; do p=\$(command -v \$t); case \$p in '$evals'/stubs/bin/*|'$evals'/shims/*) ;; *) echo \"eval preflight: \$t resolves to \$p\" >&2; exit 1 ;; esac; done"

"${ase[@]}" "$cmd" \
  --agent claude-code \
  --pre-run-command "$preflight" \
  --agent-model "claude-code=${EVAL_AGENT_MODEL:-claude-sonnet-5-5}" \
  --post-grade-command "python '$evals/hooks/post_grade.py'" \
  --workspace "$workspace" \
  "$@"
