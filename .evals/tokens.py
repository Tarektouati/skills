#!/usr/bin/env python3
"""Token cost of a skill, from existing ase eval results. No model calls.

    python3 .evals/tokens.py .evals/workspace/<skill>-workspace [--iteration N] [--save PATH] [--json]

ase's `tokens` is uncached input + output only. Claude Code caches almost all of its context, so
nearly every input token is a cache read or write, and ase leaves those out. This report counts
total input (uncached + cache read + cache write), output, turns and cost, with and without the
skill, and splits the difference into:

- listing tax: cases where the skill did not fire. The skill's description is still in the
  system prompt, so this is what the skill costs every session.
- on-fire cost: cases where it fired. SKILL.md, references, and extra turns that each re-read
  the whole context.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from statistics import mean

METRICS = ("input", "cache_write", "output", "turns", "cost")


def load(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError):
        return None


def fired_from_hook(outputs: Path, should_trigger: bool) -> str:
    """'yes', 'no', 'error' (agent got no answer) or 'unknown', from the post-grade hook."""
    hooks = load(outputs / "post_grade_hooks.json") or []
    for hook in hooks:
        try:
            results = json.loads(hook.get("stdout") or "[]")
        except json.JSONDecodeError:
            continue
        for r in results:
            text = r.get("text", "")
            if text.startswith("agent got an answer"):
                return "error"
            if text.startswith("skill fired") or text.startswith("skill did not fire"):
                # No transcript means the hook couldn't tell, not that the skill didn't fire.
                if str(r.get("evidence", "")).startswith("no Claude Code transcript found"):
                    return "unknown"
                return "yes" if bool(r.get("passed")) == should_trigger else "no"
    return "unknown"


def read_run(run_dir: Path) -> dict | None:
    timing = load(run_dir / "timing.json")
    meta = load(run_dir / "run_meta.json")
    if not timing or not meta:
        return None
    stdout = load(run_dir / "outputs" / "stdout.log")
    if not isinstance(stdout, dict):
        stdout = {}
    uncached = timing.get("non_cached_input_tokens") or 0
    read = timing.get("cached_tokens") or 0
    write = timing.get("cache_creation_tokens") or 0
    return {
        "meta": meta,
        "error": bool(stdout.get("is_error")) or timing.get("exit_code") not in (0, None),
        "input": uncached + read + write,
        "cache_write": write,
        "output": timing.get("output_tokens") or 0,
        "turns": stdout.get("num_turns") or 0,
        "cost": timing.get("cost_usd") or 0.0,
    }


def run_dirs(arm: Path) -> list[Path]:
    """ase puts runs in arm/run-<i>/ when --runs > 1, else in arm/ directly."""
    runs = sorted(p for p in arm.glob("run-*") if p.is_dir())
    return runs or ([arm] if arm.is_dir() else [])


def averages(runs: list[dict]) -> dict | None:
    if not runs:
        return None
    return {m: mean(r[m] for r in runs) for m in METRICS}


def rounded(values: dict | None) -> dict | None:
    if values is None:
        return None
    return {m: round(v, 4) if m == "cost" else round(v, 1) if m == "turns" else int(round(v))
            for m, v in values.items()}


def delta(a: dict | None, b: dict | None) -> dict | None:
    if a is None or b is None:
        return None
    return {m: a[m] - b[m] for m in METRICS}


def frontmatter(skill_md: Path) -> tuple[int | None, bool]:
    """(~description tokens, whether the description is in the model's skill listing)."""
    if not skill_md.is_file():
        return None, True
    text = skill_md.read_text(encoding="utf-8")
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    if not m:
        return None, True
    d = re.search(r"^description:\s*(.*?)(?=^\S[^:\n]*:|\Z)", m.group(1), re.S | re.M)
    # A skill with disable-model-invocation only runs when the user asks for it by name,
    # so its description is not listed in the system prompt.
    listed = not re.search(r"^disable-model-invocation:\s*true\s*$", m.group(1), re.M)
    return (round(len(d.group(1).strip()) / 4) if d else None), listed


def sizes(evals_meta: dict, description: int | None) -> dict:
    size = evals_meta.get("skill_size") or {}
    out = {"description": description}
    for f in size.get("content_files", []):
        path = f.get("path", "")
        if path == "SKILL.md":
            body_words = (size.get("skill_md") or {}).get("body_words")
            # ~1.3 tokens per English word, the same ballpark as chars/4.
            out["SKILL.md body"] = round(body_words * 1.3) if body_words else round(f["bytes"] / 4)
        elif path != "README.md":  # README is for humans; the agent doesn't load it
            out[path] = round(f.get("bytes", 0) / 4)
    return out


def build(workspace: Path, iteration: int | None) -> dict:
    iterations = sorted((int(p.name.split("-")[1]), p) for p in workspace.glob("iteration-*")
                        if p.name.split("-")[1].isdigit())
    if not iterations:
        sys.exit(f"tokens: no iteration-N in {workspace}")
    if iteration is None:
        iteration, it_dir = iterations[-1]
    else:
        it_dir = workspace / f"iteration-{iteration}"
        if not it_dir.is_dir():
            sys.exit(f"tokens: {it_dir} not found")

    evals_meta = load(it_dir / "evals_meta.json") or {}
    should = {str(e["id"]): bool(e.get("should_trigger", True)) for e in evals_meta.get("evals", [])}
    skill = evals_meta.get("skill_name") or workspace.name.removesuffix("-workspace")
    repo = Path(__file__).resolve().parent.parent

    cases: dict[str, dict] = {}
    run_meta: dict = {}
    for agent_dir in sorted(it_dir.glob("eval-*/claude-code")):
        arms: dict[str, list[dict]] = {"with": [], "without": []}
        fired: list[str] = []
        eval_id = None
        for arm in ("with", "without"):
            for run_dir in run_dirs(agent_dir / f"{arm}_skill"):
                run = read_run(run_dir)
                if run is None:
                    continue
                run_meta = run_meta or run["meta"]
                eval_id = str(run["meta"].get("eval_id"))
                st = should.get(eval_id, True)
                if arm == "with":
                    f = "error" if run["error"] else fired_from_hook(run_dir / "outputs", st)
                    fired.append(f)
                    if f == "error":
                        continue
                elif run["error"]:
                    continue
                arms[arm].append(run)
        if eval_id is None:
            continue
        good = [f for f in fired if f in ("yes", "no")]
        if good:
            status = "yes" if good.count("yes") >= good.count("no") else "no"
        else:
            status = fired[0] if fired else "unknown"
        w, wo = averages(arms["with"]), averages(arms["without"])
        cases[eval_id] = {
            "should_trigger": should.get(eval_id, True),
            "fired": status,
            "runs_with": len(arms["with"]),
            "runs_without": len(arms["without"]),
            "with": rounded(w),
            "without": rounded(wo),
            "delta": rounded(delta(w, wo)),
        }

    def bucket(status: str, metrics: tuple[str, ...]) -> dict:
        ds = [c["delta"] for c in cases.values() if c["fired"] == status and c["delta"]]
        out = {"cases": len(ds)}
        if ds:
            out.update(rounded({m: mean(d[m] for d in ds) for m in METRICS}) or {})
            out = {k: v for k, v in out.items() if k == "cases" or k in metrics}
        return out

    description, listed = frontmatter(repo / skill / "SKILL.md")
    return {
        "skill": skill,
        "skill_hash": evals_meta.get("skill_hash"),
        "iteration": iteration,
        "model": run_meta.get("model"),
        "ase_version": run_meta.get("harness_version"),
        "agent_cli_version": run_meta.get("agent_cli_version"),
        "cases_total": len(should) or len(cases),
        "description_listed": listed,
        "sizes": sizes(evals_meta, description),
        "summary": {
            "listing_tax": bucket("no", ("cache_write", "input")),
            "on_fire": bucket("yes", METRICS),
        },
        "cases": cases,
    }


def fmt(m: str, v) -> str:
    if v is None:
        return "-"
    if m == "cost":
        return f"${v:.4f}"
    if m == "turns":
        return f"{v:g}"
    return f"{v:,}"


def fmt_delta(m: str, v) -> str:
    if v is None:
        return "-"
    sign = "+" if v > 0 else ""
    return sign + fmt(m, v).replace("$-", "-$")


def render(report: dict) -> str:
    lines = [f"{report['skill']}  iteration {report['iteration']}  model {report['model']}  "
             f"ase {report['ase_version']}"]
    if len(report["cases"]) < report["cases_total"]:
        lines.append(f"partial iteration: {len(report['cases'])} of {report['cases_total']} cases")
    lines.append("")
    labels = {"input": "total input", "cache_write": "cache write", "output": "output",
              "turns": "turns", "cost": "cost"}
    header = f"{'case':<30} {'fired':<7} {'metric':<12} {'with':>10} {'without':>10} {'Δ':>10}"
    lines += [header, "-" * len(header)]
    for case_id, c in report["cases"].items():
        multi = c["runs_with"] > 1 or c["runs_without"] > 1
        name = f"{case_id} (n={c['runs_with']}/{c['runs_without']})" if multi else case_id
        fired = c["fired"] + ("" if c["should_trigger"] else "*")
        for i, m in enumerate(METRICS):
            w = (c["with"] or {}).get(m)
            wo = (c["without"] or {}).get(m)
            d = (c["delta"] or {}).get(m)
            lines.append(f"{name if i == 0 else '':<30} {fired if i == 0 else '':<7} {labels[m]:<12} "
                         f"{fmt(m, w):>10} {fmt(m, wo):>10} {fmt_delta(m, d):>10}")
    lines.append("* should_trigger=false")
    lines.append("total input = uncached + cache read + cache write")

    s = report["summary"]
    lines += ["", "Summary (mean Δ with − without)"]
    tax = s["listing_tax"]
    if tax["cases"]:
        lines.append(f"  listing tax  ({tax['cases']} cases, skill did not fire): "
                     f"cache write {fmt_delta('cache_write', tax['cache_write'])}, "
                     f"total input {fmt_delta('input', tax['input'])}"
                     + ("" if report["description_listed"] else " (description not listed, so ~0 expected)"))
    else:
        lines.append("  listing tax  (no case where the skill did not fire)")
    fire = s["on_fire"]
    if fire["cases"]:
        lines.append(f"  on-fire cost ({fire['cases']} cases, skill fired): "
                     + ", ".join(f"{labels[m]} {fmt_delta(m, fire[m])}" for m in METRICS))
    else:
        lines.append("  on-fire cost (no case where the skill fired)")

    lines += ["", "Sizes (~tokens, chars/4)"]
    for name, tokens in report["sizes"].items():
        line = f"  {name:<40} ~{tokens:,}" if tokens is not None else f"  {name:<40} -"
        if name == "description" and not report["description_listed"]:
            line += "  (not listed: disable-model-invocation)"
        lines.append(line)

    unknown = [k for k, c in report["cases"].items() if c["fired"] in ("unknown", "error")]
    if unknown:
        lines += ["", f"not counted in the summary (error or unknown trigger): {', '.join(unknown)}"]
    if all(c["runs_with"] <= 1 and c["runs_without"] <= 1 for c in report["cases"].values()):
        lines += ["", f"single run per case is noisy: made eval {report['skill']} -- --runs 3"]
    return "\n".join(lines)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("workspace", type=Path, help="e.g. .evals/workspace/keep-digging-workspace")
    p.add_argument("--iteration", type=int, help="default: the latest")
    p.add_argument("--save", type=Path, help="write the report as JSON, e.g. <skill>/evals/tokens.json")
    p.add_argument("--json", action="store_true", help="print JSON instead of the table")
    args = p.parse_args()

    report = build(args.workspace, args.iteration)
    text = json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    if args.save:
        args.save.parent.mkdir(parents=True, exist_ok=True)
        args.save.write_text(text, encoding="utf-8")
    if args.json:
        print(text, end="")
    else:
        print(render(report))
    if args.save:
        print(f"\nsaved {args.save}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
