# ship-issues

Takes GitHub issues to reviewed, tested pull requests. One Claude Code agent per issue plans and builds in its own worktree, Cursor reviews each PR, you pick the findings to fix, and the PRs are marked ready once CI passes.

- `SKILL.md`: the workflow, the upfront approval, and the rules.
- `references/briefs.md`: the texts sent to agents and reviewers, and the PR layout.
- `references/after-merge.md`: cleanup, and drafting follow-up issues.
- `references/release.md`: release notes, tag, checks and version bump.
- `scripts/`: POSIX sh + jq, tested in `.evals/test_ship_issues.py`.
  - `agent.sh`: wait for an agent, approve its plan, or send it work in plan mode.
  - `review.sh`: start a Cursor agent in plan mode and check that the review really started.
  - `ci-watch.sh`: wait for CI, re-run jobs that never got a machine, and mark PRs ready.

## Install

With the [skills.sh](https://skills.sh/) CLI:

```bash
npx skills add Tarektouati/skills@ship-issues
```

Add `-g` to install globally (user-level) instead of into the current project.

It runs inside Herdr and needs `herdr`, `jq`, `git`, `gh` (logged in), Claude Code and `cursor-agent`. It uses the skills [`flock`](../flock/) and [`semantic-review`](../semantic-review/) (the latter must be installed where Cursor finds it), and for two or more issues `gh-stack` with its `gh` extension ([github/gh-stack](https://github.com/github/gh-stack)).

## How it works

Invoke only via `/ship-issues`: it pushes branches and opens PRs, so it never starts by itself.

| It stops for you | Why |
|---|---|
| At the start | One approval for the routine steps: worktrees, pushes, draft PRs, reviews, CI re-runs, ready for review |
| At each agent's plan | You approve the design. The agent then builds it in Claude Code's auto mode: it edits files and runs commands without asking again |
| At the review findings | You pick what gets fixed |
| At the merge | You merge |

- Deleting, posting issues, tags and releases always get their own question.
- "Don't ask me anything" doesn't skip the approval at the start.
- The Cursor review never posts to GitHub.

## Prompt examples

```
/ship-issues 42 43 57
/ship-issues https://github.com/acme/shop/issues/42
/ship-issues the stack is merged
/ship-issues draft an issue for the race we found
/ship-issues draft the release notes
```
