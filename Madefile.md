# Tasks

Run with [made](https://github.com/Tarektouati/made): `made` lists the tasks, `made <task> [args]` runs one.
Tool versions are pinned in `.prototools`; run `proto install` once per clone.

## Evals

Every skill has an eval suite in `<skill>/evals/evals.json`, in the
[agentskills.io format](https://agentskills.io/skill-creation/evaluating-skills).
[agent-skill-eval](https://pypi.org/project/agent-skill-eval/) (`ase`) runs each case
against Claude Code (`claude -p`), with and without the skill, and an LLM judge grades the
prose assertions. These runs are local only: they need `ANTHROPIC_API_KEY` (the judge uses
the same key through Anthropic's OpenAI-compatible endpoint) and cost tokens. CI only runs
`made eval-validate`, with no model calls.

- **Fixtures**: `<skill>/evals/files/` is copied into a fresh git workspace for each case.
- **Stubs**: `herdr`, `gh` and `glab` are fakes (`.evals/stubs/`) that log every call to
  `.stubs/calls.log` and answer from canned files in the case's `.stubs/<tool>/`. The agent
  runs with permissions skipped, so nothing real is ever reachable.
- **Setup**: a case can ship `.stubs/setup.sh`, run once in its workspace before the agent
  starts (flock uses it to make real branches and worktrees behind the canned answers).
- **Extra checks**: `<skill>/evals/checks.json` holds regex checks on the output and the
  stub call log, and `.evals/hooks/post_grade.py` checks from the Claude Code transcript
  whether the skill fired.
- **Results** land in `.evals/workspace/` (ignored by git).

To add a case, append it to the skill's `evals.json` (and `checks.json` for regex checks),
then run `made eval-validate` and `made eval <skill> -- --eval-id <id>`.

### setup
Installs the pinned toolchain (made, node, python, uv) and the pinned Claude Code CLI.
```bash
proto install
npm ci --prefix .evals --no-audit --no-fund
```

### eval-validate
Validates every evals.json against the ase schema. No model calls.
```bash
.evals/ase.sh validate-all --root .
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
