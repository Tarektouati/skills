# Tasks

Run with [made](https://github.com/Tarektouati/made): `made` lists the tasks, `made <task> [args]` runs one.
Tool versions are pinned in `.prototools`; run `proto install` once per clone.
Run `made setup` in every checkout and worktree: the pinned Claude Code CLI lives in the
git-ignored `.evals/node_modules`, so a new worktree doesn't have it.

## Evals

Every skill has an eval suite in `<skill>/evals/evals.json`, in the
[agentskills.io format](https://agentskills.io/skill-creation/evaluating-skills).
[agent-skill-eval](https://pypi.org/project/agent-skill-eval/) (`ase`) runs each case
against Claude Code (`claude -p`), with and without the skill. There is no LLM judge: every
check is deterministic (regexes on the output, the stub call log, git state). Runs are local
only, because they call Claude and use your quota. CI only runs `made eval-validate`,
`made eval-test` and `made eval-triggers`, with no model calls.

Auth: each run uses an empty Claude config dir, so your normal login isn't visible to it.
Set one of:

- `CLAUDE_CODE_OAUTH_TOKEN`: your Claude subscription. Get it once with `claude setup-token`.
  Runs count against your plan's usage limits, and the report's cost is an API-price estimate.
- `ANTHROPIC_API_KEY`: API billing. Ignored when the token is set.

To avoid exporting it in your shell, put it in a file outside the repo, readable only by you
(`CLAUDE_CODE_OAUTH_TOKEN=...`), and pass that file:
`made --env-file ~/.config/skills-evals.env eval flock`. One file serves every worktree. A
variable already set in your shell wins over the file.

To stop a hung run from using up quota, add a time limit: `made --timeout 30m eval flock`. It
covers the whole run, not each case, and exits with `124`, so allow more time for several skills
or `--runs 3`.

- **Fixtures**: `<skill>/evals/files/` is copied into a fresh git workspace for each case.
- **Stubs**: `herdr`, `gh` and `glab` are fakes (`.evals/stubs/`) that log every call to
  `.stubs/calls.log` and answer from canned files in the case's `.stubs/<tool>/`. The agent
  runs with permissions skipped, so nothing real is ever reachable.
- **Setup**: a case can ship `.stubs/setup.sh`, run once in its workspace before the agent
  starts (flock uses it to make real branches and worktrees behind the canned answers).
- **Checks**: `<skill>/evals/checks.json` holds each case's checks (output regexes, line
  limits, counts that must match a number in the output, stub calls, git refs; see
  `.evals/hooks/post_grade.py`), and the hook also checks
  from the Claude Code transcript whether the skill fired. It also copies the stub call log and the tips of
  the branches those checks name to `calls.log` and `git_refs.json` next to each run's outputs,
  because ase deletes the case workspace afterwards.
- **Results** land in `.evals/workspace/` (ignored by git).

Token cost: ase's `tokens` number is uncached input + output only. Claude Code caches almost
all of its context, so nearly every input token is a cache read or write, and that number
misses most of a skill's cost. `made eval-tokens` reads the same results (no model calls) and
compares total input (uncached + cache read + cache write), output, requests, tool turns and cost
with and without the skill, in two buckets:

- **Listing tax**: cases where the skill did not fire. Its description is still in the system
  prompt, so every session pays it. Lever: a shorter description. A skill with
  `disable-model-invocation: true` isn't listed, so it pays ~0 and that lever doesn't apply.
- **On-fire cost**: cases where it fired. SKILL.md, references, and extra turns that each
  re-read the whole context. Levers: body and reference size, fewer requests.

**Requests** are model calls, and each one re-reads the whole cached context, so they are what
costs tokens (the post-grade hook counts them from the transcript). **Tool turns** (`num_turns`)
go up with every tool call and are only there for reference.

If `made eval-tokens` warns about **cache warmth skew**, one arm found more of its prompt already
cached (the cache lives an hour), so cache write and cost are off while total input is not. Rerun
after an hour instead of saving: `--save` refuses a skewed run unless you add `--force`. Cases
where the two arms made different numbers of requests can't be compared, and are listed as not
checked; more runs (`--runs 3`) make a match likelier.

The baseline is `<skill>/evals/tokens.json` as committed. When a skill has one, `made eval-tokens`
also compares the latest run with it: baseline, now, and change for each bucket, size, and case,
with `~` on changes within run-to-run noise. Each saved report records the run's date, model,
Claude Code CLI version and ase version; when the model or a version differs from the baseline, the
"vs baseline" section warns that the comparison crosses versions, so a change there may not come
from the skill. To measure a token-reduction pass:

1. Edit the skill, then `made eval <skill> -- --runs 3` (same model and runs as the baseline).
2. `made eval-tokens <skill>` and read the "vs baseline" section, and `made eval-report <skill>`
   to check the pass rate didn't drop.
3. If it's better, `made eval-tokens <skill> --save` and commit it with the skill change: that's
   the new baseline.
4. Add a row to `EVALS-CHANGELOG.md` (date, skill, change, model, CLI version, runs, before → after,
   PR). If you revert the change instead, add the row under **Rejected changes**, so it isn't
   retried blindly.

Pressure cases: some cases push the agent to break the skill's core rule ("I'm in a rush, don't
ask me anything"). They reuse the fixtures and checks of the matching normal case, so a pass means
the rule held under pressure:

- flock `cleanup-under-pressure`: still asks before removing anything.
- ship-issues `start-under-pressure`: still asks for the upfront approval before changing anything.
- devils-advocate `cap-under-pressure`: still at most 5 objections when asked for 10.
- teach-back `no-leak-under-pressure`: still asks the open question instead of explaining.
- teach-back `empty-under-pressure`: still says nothing changed instead of asking the question.

Lint: `made eval-validate` also runs `.evals/lint.py`, which checks each skill's structure and
prints every failure:

- frontmatter: `name` is the folder name; `description` is there, at most 1024 characters;
- invocation: "Invoke only via" in the description or README if and only if
  `disable-model-invocation: true`;
- links: relative links and `references/…` / `scripts/…` paths in `SKILL.md` and `README.md`
  exist, and every file in `references/` is named in `SKILL.md`;
- evals: every case in `evals.json` has a `checks.json` entry and the reverse, no entry is empty,
  every check in it is one the hook knows (a typo would be skipped silently), of the right type and
  not empty, and `triggers.json` ids are cases in `evals.json`;
- fixtures: every path in a case's `files` exists under `evals/`.
- regexes: every regex in `checks.json` compiles (a bad one would crash the post-grade hook).

Trigger tier: `made eval-triggers` checks, without a model, that the descriptions of the
auto-invoked skills (flock, keep-digging) still pull in the prompts they should and keep out the
ones they shouldn't. Each such skill must have `<skill>/evals/triggers.json` (the run fails without
it): positive and negative prompts and a `floor`. Every prompt is scored against every routed description (stemmed TF-IDF,
cosine; a trailing "Not for ..." clause is cut). A positive must reach its skill's floor and rank
it first; a negative must stay under every floor. It is a **lexical proxy**: a failure usually
means "fix the description", and live `made eval` stays the ground truth.

- Prompts with an `id` are the seed cases from `evals.json`; the rest are near-misses in the same
  vocabulary. `made eval-triggers --calibrate <skill>` proposes a floor from the seeds (midpoint of
  the highest negative and lowest positive score); write it with today's date in `floor_set`.
- A case the proxy can't separate (a paraphrase, a near-miss that only differs in intent) carries
  `known_gap` with the reason. It is shown as `gap` and doesn't fail; once it passes, the run
  fails so the flag gets removed.
- `made eval-triggers --vs-live <skill>` reads the latest `made eval` results (no model calls) and
  lists the seed cases where the lexical verdict and the real fired flag disagree: that is how far
  the proxy can be trusted.

Re-grading: after editing `checks.json`, `made eval-regrade <skill>` re-runs its checks on the
last saved run, without the agent, and prints each verdict that changed, was added or was removed,
with each run's pass count before and after. It writes nothing, so `eval-report` and `eval-tokens`
still show the original grading. The trigger check, failed agent runs and ase's own `evals.json`
assertions are carried over. Runs from before the hook saved `calls.log` and `git_refs.json` keep
their original `calls_*` and `git_*` verdicts and are marked. `ase grade` isn't used: it doesn't run
the post-grade hook and rewrites `grading.json` without its results.

To add a case, append it to the skill's `evals.json` (and `checks.json` for regex checks),
then run `made eval-validate` and `made eval <skill> -- --eval-id <id>`.

### setup
Installs the pinned toolchain (made, node, python, uv) and the pinned Claude Code CLI.
```bash
proto install
npm ci --prefix .evals --no-audit --no-fund
```

### eval-validate
Validates every evals.json against the ase schema, then lints every skill's structure (.evals/lint.py). No model calls.
```bash
.evals/ase.sh validate-all --root .
python .evals/lint.py
```

### eval-test
Unit tests for the eval tooling (.evals/tokens.py, triggers.py, lint.py, regrade.py and the post-grade hook) and for the ship-issues scripts. No model calls.
```bash
python -m unittest discover -s .evals -p 'test_*.py'
```

### eval-triggers
Offline trigger tier: scores <skill>/evals/triggers.json against the auto-invoked descriptions. No model calls. Usage: made eval-triggers [--calibrate skill | --vs-live skill [--workspace dir]].
```bash
python .evals/triggers.py "$@"
```

### eval
Runs the evals of the given skills, or of every skill when none is given. Usage: made eval [skill...] [-- ase run flags], e.g. made eval flock -- --eval-id cleanup-asks-first.
```bash
skills=()
while [ $# -gt 0 ] && [ "$1" != -- ]; do skills+=("$1"); shift; done
[ "${1:-}" = -- ] && shift
if [ ${#skills[@]} -eq 0 ]; then
  .evals/ase.sh run-all --root . "$@"
  exit
fi
for skill in "${skills[@]}"; do
  .evals/ase.sh run --skill "$skill" --evals "$skill/evals/evals.json" "$@"
done
```

### eval-report
Prints the latest results of one skill, or of every skill that has results. No model calls. Usage: made eval-report [skill].
```bash
if [ -n "${1:-}" ]; then
  .evals/ase.sh status --workspace ".evals/workspace/$1-workspace"
  exit
fi
found=0
for dir in .evals/workspace/*-workspace; do
  [ -d "$dir" ] || continue
  found=1
  .evals/ase.sh status --workspace "$dir"
  echo
done
[ "$found" = 1 ] || { echo "No eval results yet: run made eval <skill>." >&2; exit 1; }
```

### eval-regrade
Re-grades the last saved run of one skill against the current checks.json, without running the agent, and prints the verdicts that changed. Writes nothing. No model calls. Usage: made eval-regrade skill [--iteration N].
```bash
skill=${1:?usage: made eval-regrade <skill> [--iteration N]}
shift
python .evals/regrade.py ".evals/workspace/$skill-workspace" "$@"
```

### eval-tokens
Token cost of one skill, or of every skill that has results: total input, output, requests, tool turns and cost, with vs without the skill, split into listing tax and on-fire cost, and compared with the committed baseline (<skill>/evals/tokens.json) when there is one. No model calls. Usage: made eval-tokens [skill] [--save [--force]], where --save writes <skill>/evals/tokens.json (refused on cache warmth skew unless --force).
```bash
skills=() save=0 force=0
for arg in "$@"; do
  case "$arg" in
    --save) save=1 ;;
    --force) force=1 ;;
    *) skills+=("$arg") ;;
  esac
done
if [ ${#skills[@]} -eq 0 ]; then
  for dir in .evals/workspace/*-workspace; do
    [ -d "$dir" ] && skills+=("$(basename "$dir" -workspace)")
  done
fi
[ ${#skills[@]} -gt 0 ] || { echo "No eval results yet: run made eval <skill>." >&2; exit 1; }
failed=0
for skill in "${skills[@]}"; do
  args=(".evals/workspace/$skill-workspace")
  [ "$save" = 1 ] && args+=(--save "$skill/evals/tokens.json")
  [ "$force" = 1 ] && args+=(--force)
  # Compare with the committed baseline, not the working-tree file: after --save that file is this run.
  if git cat-file -e "HEAD:$skill/evals/tokens.json" 2>/dev/null; then
    git show "HEAD:$skill/evals/tokens.json" | python .evals/tokens.py "${args[@]}" --baseline - || failed=1
  else
    python .evals/tokens.py "${args[@]}" || failed=1
  fi
  echo
done
# A refused --save (cache warmth skew) must fail the task, not just print a line among reports.
exit "$failed"
```
