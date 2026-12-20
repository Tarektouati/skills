#!/usr/bin/env python3
"""Re-grade a saved ase run against the current checks.json, without running the agent. No model calls.

    python3 .evals/regrade.py .evals/workspace/<skill>-workspace [--iteration N] [--root DIR]

Edit <skill>/evals/checks.json, then run this to see which verdicts change on the last run. For each
run it recomputes the checks.json checks from outputs/output.txt and the post-grade hook's snapshot
(outputs/calls.log, outputs/git_refs.json), then prints each check whose verdict changed, was added
or was removed, and each run's pass count before and after.

- Carried over unchanged: the trigger check (the transcripts may be gone), a failed agent run, and
  ase's own evals.json assertions (graded by ase from files in the deleted workspace).
- Runs without a snapshot (recorded before the hook saved one): calls_* and git_* checks can't be
  re-run, so their original verdicts are kept and the run is marked.

It writes nothing: grading.json, benchmark.json and what made eval-report / eval-tokens read stay as
ase wrote them. `ase grade` isn't used: it doesn't run post-grade hooks, rewrites grading.json
without their results, and sets up an LLM grader. Standard library only.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))
import tokens  # noqa: E402  run_dirs, load: the same ase-layout readers as eval-tokens

_spec = importlib.util.spec_from_file_location("post_grade", HERE / "hooks" / "post_grade.py")
post_grade = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(post_grade)

CALL_KEYS = ("calls_match", "calls_not_match")
GIT_KEYS = ("git_refs_absent", "git_refs_unchanged")
CARRIED = ("skill fired", "skill did not fire", "agent got an answer", "post-grade hook succeeded")


def is_check(text: str, keys: tuple[str, ...]) -> bool:
    """Whether a result text comes from one of these checks.json keys (see post_grade.regex_checks)."""
    if keys is CALL_KEYS:
        return text.startswith(("a stub call matches", "no stub call matches"))
    return text.startswith("branch ")


def load_checks(path: Path) -> dict:
    """checks.json, or exit with the reason: read as empty, it would look like every check was removed."""
    try:
        checks = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SystemExit(f"regrade: {path} not found") from None
    except json.JSONDecodeError as e:
        raise SystemExit(f"regrade: {path} is not valid JSON: {e}") from None
    if not isinstance(checks, dict):
        raise SystemExit(f"regrade: {path} is not a JSON object")
    return checks


def regrade_run(run: Path, spec: dict) -> dict:
    grading = tokens.load(run / "grading.json") or {}
    results = grading.get("assertion_results", [])
    ase_own = [r for r in results if r.get("method") != "hook"]
    hook = [r for r in results if r.get("method") == "hook"]
    carried = [r for r in hook if r.get("text", "").startswith(CARRIED)]
    old = [r for r in hook if r not in carried]
    if any(r["text"].startswith("agent got an answer") for r in carried):
        return {"before": (sum(r["passed"] for r in results), len(results)),
                "after": (sum(r["passed"] for r in results), len(results)),
                "changes": [], "note": "agent run failed: nothing to re-grade"}

    outputs = run / "outputs"
    output = (outputs / "output.txt").read_text(encoding="utf-8", errors="replace") \
        if (outputs / "output.txt").is_file() else ""
    calls_file, refs_file = outputs / "calls.log", outputs / "git_refs.json"
    snapshot = tokens.load(refs_file) if refs_file.is_file() else None
    missing = []
    effective = dict(spec)
    if not calls_file.is_file() and any(k in spec for k in CALL_KEYS):
        missing.append("calls.log")
    if any(k in spec for k in GIT_KEYS) and (
            not isinstance(snapshot, dict) or set(post_grade.ref_names(spec)) - set(snapshot)):
        missing.append("git_refs.json" if not isinstance(snapshot, dict) else "branches in git_refs.json")
    kept = []
    for keys, name in ((CALL_KEYS, "calls.log"), (GIT_KEYS, "git_refs.json")):
        if any(name in m for m in missing):
            for k in keys:
                effective.pop(k, None)
            kept += [r for r in old if is_check(r["text"], keys)]
    calls = calls_file.read_text(encoding="utf-8").splitlines() if calls_file.is_file() else []
    refs = post_grade.snapshot_refs(snapshot if isinstance(snapshot, dict) else {})
    new = post_grade.regex_checks(effective, output, calls, run, refs) + kept

    before = {r["text"]: bool(r["passed"]) for r in old}
    after = {r["text"]: bool(r["passed"]) for r in new}
    changes = []
    for text in dict.fromkeys([*before, *after]):
        b, a = before.get(text), after.get(text)
        if b is None:
            changes.append(("new", text, a))
        elif a is None:
            changes.append(("removed", text, b))
        elif a != b:
            changes.append(("changed", text, a))
    fixed = ase_own + carried
    return {"before": (sum(r["passed"] for r in fixed + old), len(fixed + old)),
            "after": (sum(r["passed"] for r in fixed) + sum(after.values()), len(fixed) + len(after)),
            "changes": changes,
            "note": f"no {' or '.join(missing)}: calls/git checks kept from the original grading" if missing else ""}


def regrade(workspace: Path, iteration: int | None, root: Path) -> tuple[str, list[dict]]:
    iterations = sorted((int(p.name.split("-")[1]), p) for p in workspace.glob("iteration-*")
                        if p.name.split("-")[1].isdigit())
    if not iterations:
        raise SystemExit(f"regrade: no iteration-N in {workspace}")
    if iteration is None:
        n, it_dir = iterations[-1]
    elif iteration in dict(iterations):
        n, it_dir = iteration, dict(iterations)[iteration]
    else:
        raise SystemExit(f"regrade: {workspace}/iteration-{iteration} not found")
    meta = tokens.load(it_dir / "evals_meta.json") or {}
    skill = meta.get("skill_name") or workspace.name.removesuffix("-workspace")
    checks = load_checks(root / skill / "evals" / "checks.json")
    rows = []
    for arm in ("with", "without"):
        for arm_dir in sorted(it_dir.glob(f"eval-*/claude-code/{arm}_skill")):
            for run in tokens.run_dirs(arm_dir):
                run_meta = tokens.load(run / "run_meta.json") or {}
                eval_id = str(run_meta.get("eval_id") or arm_dir.parent.parent.name.removeprefix("eval-"))
                row = regrade_run(run, checks.get(eval_id, {}))
                label = run.name if run.name.startswith("run-") else "run-1"  # ase skips run-N for 1 run
                rows.append({"case": eval_id, "arm": arm, "run": label, **row})
    rows.sort(key=lambda r: (r["case"], r["arm"] != "with", r["run"]))
    return f"{skill} iteration {n}", rows


def render(title: str, rows: list[dict]) -> str:
    mark = {True: "pass", False: "FAIL"}
    lines = [f"{title}: re-graded against checks.json as it is now (nothing written)", "",
             f"{'case':<30} {'arm':<8} {'run':<6} {'before':>7} {'after':>7}"]
    for r in rows:
        (bp, bt), (ap, at) = r["before"], r["after"]
        lines.append(f"{r['case']:<30} {r['arm']:<8} {r['run']:<6} {f'{bp}/{bt}':>7} {f'{ap}/{at}':>7}"
                     + ("" if (bp, bt) == (ap, at) else "  *"))
        for kind, text, passed in r["changes"]:
            verdict = mark[passed] if kind != "changed" else f"{mark[not passed]} -> {mark[passed]}"
            lines.append(f"    {kind:<8} {text[:90]}: {verdict}")
        if r["note"]:
            lines.append(f"    note: {r['note']}")
    changed = sum(bool(r["changes"]) for r in rows)
    lines += ["", f"{changed} of {len(rows)} run(s) changed"]
    return "\n".join(lines)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("workspace", type=Path, help="e.g. .evals/workspace/flock-workspace")
    p.add_argument("--iteration", type=int, help="default: the latest")
    p.add_argument("--root", type=Path, default=REPO, help="repo root holding <skill>/evals/checks.json")
    args = p.parse_args(argv)
    title, rows = regrade(args.workspace, args.iteration, args.root)
    print(render(title, rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
