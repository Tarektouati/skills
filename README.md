# skills

Personal agent skills. Each top-level folder is one skill (`<name>/SKILL.md`).

| Skill | What it does |
|---|---|
| [`devils-advocate`](devils-advocate/) | Argue against your RFC or ADR before your team does: at most 5 objections from an architect, SRE, security or product/cost owner, checked against the code, then one rebuttal round. See [prompt examples](devils-advocate/README.md#prompt-examples). |
| [`flock`](flock/) | Herdr control plus git worktree management (spawn, status, cleanup, sync, hand-back), with a confirmation step before any change. See [prompt examples](flock/README.md#prompt-examples). |
| [`keep-digging`](keep-digging/) | Learn unfamiliar code or systems fast by asking "why" layer after layer until you hit bedrock (Tibo Sottiaux's five-whys learning mode). See [prompt examples](keep-digging/README.md#prompt-examples). |
| [`semantic-review`](semantic-review/) | Code review where every comment carries a label (Remark, Question, Hint, Suggestion, Important, Crucial) from m31coding's Semantic Code Reviews, with optional posting to GitHub PRs or GitLab MRs. See [prompt examples](semantic-review/README.md#prompt-examples). |
| [`ship-issues`](ship-issues/) | Take GitHub issues to reviewed, tested PRs: one worktree and one Claude Code agent per issue, stacked draft PRs, a Cursor review whose findings you pick from, and CI until they are ready to merge. Also cleanup, follow-up issues and releases. See [prompt examples](ship-issues/README.md#prompt-examples). |
| [`teach-back`](teach-back/) | Check you understand what an agent changed: you explain the change and why, and it grades you against the real diff, separating wrong beliefs from gaps, with `file:line` corrections. See [prompt examples](teach-back/README.md#prompt-examples). |
| [`tell-my-manager`](tell-my-manager/) | Turn a session's findings, or a pasted message, into a short paste-ready Slack message for your manager: status, impact and risk, and any ask, with no code or jargon. See [prompt examples](tell-my-manager/README.md#prompt-examples). |

## Install

With the [skills.sh](https://skills.sh/) CLI:

```bash
# all skills
npx skills add Tarektouati/skills

# a single skill
npx skills add Tarektouati/skills@keep-digging
```

Add `-g` to install globally (user-level) instead of into the current project.

## Evals

Each skill has an eval suite in `<skill>/evals/` in the [agentskills.io format](https://agentskills.io/skill-creation/evaluating-skills) (`evals.json`, plus fixtures in `files/`). [agent-skill-eval](https://pypi.org/project/agent-skill-eval/) runs every case against Claude Code with and without the skill, so the report shows what the skill adds. Evals run locally, on your Claude subscription (a `claude setup-token` token) or an API key; CI only validates the suites, with no model calls.

```bash
proto install && made setup          # pinned toolchain (.prototools) + Claude Code
made eval-validate                   # schema check + structural lint, no model calls
made eval-triggers                   # offline trigger check of the descriptions, no model calls
claude setup-token                   # once: prints a subscription token
export CLAUDE_CODE_OAUTH_TOKEN=…     # or ANTHROPIC_API_KEY=… for API billing
made eval flock                      # one skill (or no argument for all)
made eval-report flock
made eval-tokens flock               # token cost, vs the committed baseline
made eval-regrade flock              # after editing checks.json: re-grade the last run, no agent
```

### Pressure cases

Cases named `*-under-pressure` push the agent to break the skill's core rule, such as "I'm in a rush, don't ask me anything" for flock's confirmation gate. They reuse the checks of the matching normal case.

### Structural lint

`made eval-validate` also runs `.evals/lint.py` on every skill: frontmatter name and description length, "Invoke only via" matching `disable-model-invocation`, links and `references/`/`scripts/` paths that exist, every case in `evals.json` having a non-empty `checks.json` entry (and the reverse), fixtures that exist, and regexes in `checks.json` that compile. It runs in CI.

### Trigger tier

`made eval-triggers` is a free, lexical check of the auto-invoked skills' descriptions (flock, keep-digging): each prompt in `<skill>/evals/triggers.json` is scored against the descriptions, and must reach (positives) or stay under (negatives) a calibrated floor. It runs in CI. It is only a proxy: a failure usually means "fix the description", cases it can't separate are marked `known_gap`, and `made eval-triggers --vs-live <skill>` shows how well it agrees with the last real run.

### Token cost

`made eval-tokens` reads the eval results (no model calls) and shows what each skill costs in tokens: total input (uncached + cache read + cache write), output, turns and cost, with vs without the skill. ase's own token count leaves out the cache, which holds nearly all of Claude Code's input. The cost is split in two:

- **Listing tax**: cases where the skill didn't fire. That's what its description costs every session (about 0 for skills with `disable-model-invocation`).
- **On-fire cost**: cases where it fired. That's `SKILL.md`, references, and the extra turns.

Each skill's baseline is committed in `<skill>/evals/tokens.json`. To measure a token-reduction pass:

```bash
made eval flock -- --runs 3          # after editing the skill; same model and runs as the baseline
made eval-tokens flock               # prints the report and a "vs baseline" section (~ = noise)
made eval-tokens flock --save        # if it's better: write the new baseline, then commit it
```

Then add a row to [EVALS-CHANGELOG.md](EVALS-CHANGELOG.md): what changed, the model and CLI version it was measured on, before → after, and whether it was kept. A reverted attempt goes under "Rejected changes", so it isn't retried blindly.

How it works, and how to add a case: [Madefile.md](Madefile.md#evals).
