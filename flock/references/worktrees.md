# Worktree flows (edge cases)

Read this only when `SKILL.md` §3 isn't enough: you need a JSON field, a spawn failed, you're spawning several at once, opening a PR, or troubleshooting. The confirmation gate in `SKILL.md` applies to every state-changing step here.

## Herdr worktree model

- A Herdr worktree is a `git worktree` plus a workspace that is open on it. The CLI:
  ```
  herdr worktree list   [--workspace ID | --cwd PATH]
  herdr worktree create [--workspace ID | --cwd PATH] [--branch NAME] [--base REF] [--path PATH] [--label TEXT] [--no-focus]
  herdr worktree open   [--workspace ID | --cwd PATH] (--path PATH | --branch NAME) [--label TEXT] [--no-focus]
  herdr worktree remove --workspace ID [--force]
  ```
- The default checkout path is `<[worktrees] directory>/<repo>/<branch-slug>`. The directory setting defaults to `~/.herdr/worktrees`; check `herdr --default-config`, or the user's `config.toml`, for the value.
- **`worktree list`** returns `.result.source{repo_root, repo_name, source_workspace_id}` and `.result.worktrees[]{branch, path, is_linked_worktree, is_prunable, is_detached, open_workspace_id}`.
- **`worktree create`** returns `.result.workspace.workspace_id`, `.result.root_pane.pane_id` (start the agent here), `.result.tab.tab_id`, and `.result.worktree{branch, path, open_workspace_id}`.
- **`worktree create --cwd <repo>`** also opens the primary checkout as a workspace if it isn't already open. Tell the user when that happens, and count that workspace as one you created.
- **`worktree remove --workspace ID`** deletes the checkout and closes its workspace.
  - On `dirty_worktree_requires_force`, tell the user what is dirty (`git -C <path> status --short`). Use `--force` only if they explicitly approve losing those changes.
  - It needs the worktree to be open. For a closed one, run `worktree open --path … --no-focus` first; confirm that as part of the same batch.
- `workspace list` includes `.worktree{checkout_path, is_linked_worktree, repo_root}` for workspaces that are worktrees, so you can find a worktree's workspace without guessing.

## Spawn details

- On success, `wt-spawn.sh --yes` prints `{ok, workspace_id, pane_id, path, branch, agent, kind}`.
- On failure it prints `{ok:false, failed_step, created, error}`. When `agent_start` fails, `created` includes `agent` and `kind` with `agent_started: false`: the agent may still be running in the pane.
- `agent_not_ready` with a trust dialog: only if the user tells you to answer it, run `herdr agent send-keys <name> <keys>`, then `herdr agent wait <name>`, then send the prompt with `herdr agent prompt` (after confirming that too).
- **Several spawns in one request**: dry-run each one, show all the plans together, and let the user approve a subset (multi-select). Then run the approved ones one at a time.

## Status details

`scripts/wt-status.sh [--cwd <repo>] [--base <ref>] [--no-pr] [--json]`

- **The table**: per worktree, the branch (the primary checkout is marked), the workspace, its agents as `name:status`, the dirty file count, `+ahead/-behind` vs `origin/<base>` (or the local base), upstream plus unpushed count (`gone` if the tracked upstream was deleted), the PR number and state, and the path, marked if it's missing or prunable.
- **`--json`**: `worktrees[]{branch, path, linked, head, workspace_id, agents[], dirty, ahead, behind, upstream, upstream_gone, unpushed, contained_in_base, pr}`. `dirty` is `null` when git couldn't read the worktree. `pr` is `{number, state, url, head_oid, head_matches}`, where `head_matches` means the PR's head commit is the worktree's HEAD.
- **PR lookup** is one `gh pr list` of the newest 200 for the whole repo, so older branches show no PR. `pr` is `null` when `gh` fails (no GitHub remote, logged out). Pass `--no-pr` for speed.
- For fresh ahead/behind numbers, ask the user whether to run `git fetch` first.

## Cleanup details

`scripts/wt-cleanup-candidates.sh [--cwd <repo>] [--all]`

- `pr_merged` also catches squash merges. It only counts when the merged PR's head is the worktree's HEAD, so a reused branch name or commits added after the merge don't qualify.
- `agent_active`: an agent in that workspace isn't `idle` or `done` (`working`, `blocked` or `unknown`). If the user insists on touching it anyway, read the agent's screen and warn them first.
- For `prunable` or missing checkouts: `git -C <repo_root> worktree prune`.
- Remote branch deletion (`git push origin --delete <b>`) only if the user asks for it specifically, with its own confirmation.

## Open a PR

1. Propose `git -C <path> push -u origin <branch>` and `gh pr create --head <branch> --base <base> --title … --body …`. Show the title and body.
2. Confirm. Pushing and creating the PR are outward-facing, and each approval covers only what you showed.
3. Report the PR URL.

Optionally, ask the worktree's agent to write the PR description first (`agent prompt`, which needs confirmation), then show its text to the user before creating the PR.

For a sync conflict, the `resolving-merge-conflicts` skill can help with a resolution if it's available.

## Troubleshooting

- `herdr worktree …` fails asking for repository trust: Herdr needs per-request Git trust for this repo. Explain that, and only add `--trust-repository` after the user confirms they trust the repo.
- `workspace_group_close_required`: you tried to close a primary workspace that has linked worktrees. Don't add `--group`. Remove the linked worktrees individually, with confirmation, or leave everything as it is.
- Missing path, but git still lists it: `git worktree prune`, with confirmation. `herdr worktree list` shows it as `is_prunable`.
- Version skew: check `herdr status`. If a flag is missing, check `herdr worktree` help on the installed binary. Don't upgrade or restart the server.
