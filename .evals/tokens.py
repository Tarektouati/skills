#!/usr/bin/env python3
"""Token cost of a skill, from existing ase eval results. No model calls.

    python3 .evals/tokens.py .evals/workspace/<skill>-workspace [--iteration N] [--save PATH] [--json]
                             [--baseline PATH|-] [--force]

ase's `tokens` is uncached input + output only. Claude Code caches almost all of its context, so
nearly every input token is a cache read or write, and ase leaves those out. This report counts
total input (uncached + cache read + cache write), output, requests, tool turns and cost, with and
without the skill, and splits the difference into:

- listing tax: cases where the skill did not fire. The skill's description is still in the
  system prompt, so this is what the skill costs every session.
- on-fire cost: cases where it fired. SKILL.md, references, and extra turns that each re-read
  the whole context.

Requests are model calls, each of which re-reads the cached context, so they are what costs
tokens. The post-grade hook counts them from the transcript (outputs/requests.json); older runs
don't have it and show `-`. Tool turns (claude -p's num_turns) go up with every tool call and are
kept for reference only.

Cache warmth guard: the cache has a 1-hour TTL, so runs close together can find part of each
other's prompt already cached. Total input doesn't change, but tokens move from cache write to
cache read, and cache write and cost go with them. In a case where the skill doesn't fire and both
arms make n requests, the with-skill prompt is longer by the skill's listing, L tokens per request:
on a clean cache it writes them once and reads them on the n − 1 later requests, so the cache-read
gap is L·(n − 1) and the total-input gap is L·n. Warmth moves X tokens from write to read without
changing total input, so X = read gap − input gap·(n − 1)/n. That measures L from the run itself
(it varies between runs: ~125 to ~250 for keep-digging) instead of estimating it. When |X| > SKEW
(medians over the runs whose request count both arms share), the report warns, and --save refuses
to write unless --force is given. Cases where the arms made different numbers of requests can't
be compared and are listed as not checked. Runs without a request count (no transcript found) are
left out; only when no run in the case has one (results from before counts were recorded) does the
guard fall back to the plain cache-read gap.

Each report records the run's date, model, Claude Code CLI version and ase version, so a baseline
says what it was measured on. --baseline compares this run with a saved report (made eval-tokens pipes in the committed
<skill>/evals/tokens.json). Changes smaller than NOISE are marked `~`: with 3 runs per case,
total input still moves by a few hundred tokens between identical runs.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean, median

METRICS = ("input", "cache_write", "output", "requests", "turns", "cost")
LABELS = {"input": "total input", "cache_write": "cache write", "output": "output",
          "requests": "requests", "turns": "tool turns", "cost": "cost"}
# Changes below these are within run-to-run noise and get a `~`.
NOISE = {"input": 500, "cache_write": 100, "output": 100, "requests": 0.5, "turns": 0.5, "cost": 0.002}
# Tokens moved between cache write and read (X above) past which the cache was warmer for one arm,
# in a case where the skill didn't fire. Clean keep-digging runs show |X| < 20; a skewed one ~1.9k.
SKEW = 500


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
    requests = load(run_dir / "outputs" / "requests.json")
    return {
        "meta": meta,
        "error": bool(stdout.get("is_error")) or timing.get("exit_code") not in (0, None),
        "input": uncached + read + write,
        "cache_write": write,
        "cache_read": read,
        "output": timing.get("output_tokens") or 0,
        "requests": requests.get("requests") if isinstance(requests, dict) else None,
        "turns": stdout.get("num_turns") or 0,
        "cost": timing.get("cost_usd") or 0.0,
    }


def run_dirs(arm: Path) -> list[Path]:
    """ase puts runs in arm/run-<i>/ when --runs > 1, else in arm/ directly."""
    runs = sorted(p for p in arm.glob("run-*") if p.is_dir())
    return runs or ([arm] if arm.is_dir() else [])


def mean_of(values) -> float | None:
    """Mean of the values that are known; None when none are (e.g. requests in older runs)."""
    known = [v for v in values if v is not None]
    return mean(known) if known else None


def averages(runs: list[dict]) -> dict | None:
    if not runs:
        return None
    return {m: mean_of(r[m] for r in runs) for m in METRICS}


def rounded(values: dict | None) -> dict | None:
    if values is None:
        return None
    return {m: None if v is None else round(v, 4) if m == "cost" else round(v, 1) if m in ("turns", "requests")
            else int(round(v)) for m, v in values.items()}


def delta(a: dict | None, b: dict | None) -> dict | None:
    if a is None or b is None:
        return None
    return {m: None if a[m] is None or b[m] is None else a[m] - b[m] for m in METRICS}


def cache_skew_of(with_runs: list[dict], without_runs: list[dict]) -> float | None:
    """X, the tokens warmth moved from cache write to read (with − without; see the docstring).
    None when the arms made no common number of requests, so they can't be compared."""
    if not with_runs or not without_runs:
        return None
    gap = lambda m, w, wo: median(r[m] for r in w) - median(r[m] for r in wo)
    if all(r["requests"] is None for r in with_runs + without_runs):
        # Older results without request counts: the plain cache-read gap.
        return gap("cache_read", with_runs, without_runs)
    # A run without a count (no transcript found) would bring the listing's reads back into the gap.
    with_runs = [r for r in with_runs if r["requests"] is not None]
    without_runs = [r for r in without_runs if r["requests"] is not None]
    shared = {r["requests"] for r in with_runs} & {r["requests"] for r in without_runs}
    if not shared:
        return None
    n = max(sorted(shared), key=lambda k: sum(r["requests"] == k for r in with_runs + without_runs))
    w = [r for r in with_runs if r["requests"] == n]
    wo = [r for r in without_runs if r["requests"] == n]
    return gap("cache_read", w, wo) - gap("input", w, wo) * (n - 1) / n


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


def run_date(it_dir: Path) -> str | None:
    """The day the iteration ran: the first timestamp in ase's progress.jsonl, else the
    modification time of evals_meta.json."""
    try:
        with (it_dir / "progress.jsonl").open(encoding="utf-8") as f:
            for line in f:
                try:
                    ts = json.loads(line).get("ts")
                except (json.JSONDecodeError, AttributeError):
                    continue
                if isinstance(ts, str) and re.match(r"\d{4}-\d{2}-\d{2}", ts):
                    return ts[:10]
    except OSError:
        pass
    meta = it_dir / "evals_meta.json"
    if meta.is_file():
        return datetime.fromtimestamp(meta.stat().st_mtime, timezone.utc).date().isoformat()
    return None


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
    skew: dict[str, int] = {}
    unchecked: list[str] = []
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
        if status == "no" and arms["with"] and arms["without"]:
            extra = cache_skew_of(arms["with"], arms["without"])
            if extra is None:
                unchecked.append(eval_id)
            elif abs(extra) > SKEW:
                skew[eval_id] = int(extra)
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
            out.update(rounded({m: mean_of(d[m] for d in ds) for m in METRICS}) or {})
            out = {k: v for k, v in out.items() if k == "cases" or k in metrics}
        return out

    description, listed = frontmatter(repo / skill / "SKILL.md")
    return {
        "skill": skill,
        "skill_hash": evals_meta.get("skill_hash"),
        "iteration": iteration,
        "date": run_date(it_dir),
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
        "cache_skew": skew,
        "cache_unchecked": unchecked,
    }


def fmt(m: str, v) -> str:
    if v is None:
        return "-"
    if m == "cost":
        return f"${v:.4f}"
    if m in ("turns", "requests"):
        return f"{v:g}"
    return f"{v:,}"


def fmt_delta(m: str, v) -> str:
    if v is None:
        return "-"
    sign = "+" if v > 0 else ""
    return sign + fmt(m, v).replace("$-", "-$")


def render(report: dict) -> str:
    lines = [f"{report['skill']}  iteration {report['iteration']}  {report.get('date') or 'date ?'}  "
             f"model {report['model']}  CLI {report.get('agent_cli_version')}  ase {report['ase_version']}"]
    if len(report["cases"]) < report["cases_total"]:
        lines.append(f"partial iteration: {len(report['cases'])} of {report['cases_total']} cases")
    lines.append("")
    labels = LABELS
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
    skew = report.get("cache_skew") or {}
    if skew:
        extra = ", ".join(f"{k} {fmt_delta('input', v)}" for k, v in skew.items())
        lines += ["", f"cache warmth skew in {', '.join(skew)} (tokens moved from cache write to read, with − without: "
                      f"{extra}): cache write and cost are unreliable; rerun after an hour"]
    unchecked = report.get("cache_unchecked") or []
    if unchecked:
        lines += ["", f"not checked for cache skew (no request count both arms share): "
                      f"{', '.join(unchecked)}; more runs (--runs 3) make a match likelier"]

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


def change(m: str, old, new) -> dict | None:
    if old is None or new is None:
        return None
    diff = new - old
    diff = round(diff, 4) if m == "cost" else round(diff, 1) if m in ("turns", "requests") else int(diff)
    pct = round(100 * diff / abs(old), 1) if old else None
    return {"baseline": old, "current": new, "change": diff, "pct": pct,
            "noise": abs(diff) < NOISE.get(m, 0)}


def compare(baseline: dict, current: dict) -> dict:
    """Current report vs a saved one: summary buckets, sizes, and each case's with-vs-without delta."""
    warnings = []
    if baseline.get("model") != current.get("model"):
        warnings.append(f"model differs: baseline {baseline.get('model')}, now {current.get('model')}")
    for key, name in (("agent_cli_version", "CLI"), ("ase_version", "ase")):
        if baseline.get(key) != current.get(key):
            warnings.append(f"comparison crosses versions: {name} {baseline.get(key)} (baseline, "
                            f"{baseline.get('date') or 'date unknown'}) -> {current.get(key)} (now)")
    b_cases, c_cases = baseline.get("cases", {}), current.get("cases", {})
    runs = lambda cases: sorted({(c.get("runs_with"), c.get("runs_without")) for c in cases.values()})
    if runs(b_cases) != runs(c_cases):
        warnings.append(f"runs per case differ: baseline {runs(b_cases)}, now {runs(c_cases)} (with/without)")

    bs, cs = baseline.get("summary", {}), current.get("summary", {})
    summary = {}
    for bucket, metrics in (("listing_tax", ("cache_write",)), ("on_fire", METRICS)):
        summary[bucket] = {m: change(m, bs.get(bucket, {}).get(m), cs.get(bucket, {}).get(m)) for m in metrics}
        summary[bucket]["cases"] = [bs.get(bucket, {}).get("cases", 0), cs.get(bucket, {}).get("cases", 0)]

    b_sizes, c_sizes = baseline.get("sizes", {}), current.get("sizes", {})
    sizes = {}
    for name in dict.fromkeys([*b_sizes, *c_sizes]):
        ch = change("input", b_sizes.get(name), c_sizes.get(name))
        # Sizes come from the files, not from a run, so no change in them is noise.
        sizes[name] = {**ch, "noise": False} if ch else {"baseline": b_sizes.get(name), "current": c_sizes.get(name)}

    cases = {}
    for case_id in dict.fromkeys([*b_cases, *c_cases]):
        b, c = b_cases.get(case_id), c_cases.get(case_id)
        if b is None or c is None:
            cases[case_id] = {"status": "added" if b is None else "removed"}
            continue
        cases[case_id] = {
            "fired": [b.get("fired"), c.get("fired")],
            "delta": {m: change(m, (b.get("delta") or {}).get(m), (c.get("delta") or {}).get(m))
                      for m in ("input", "requests", "turns", "cost")},
        }

    same = (baseline.get("skill_hash"), baseline.get("iteration")) == \
           (current.get("skill_hash"), current.get("iteration"))
    return {
        "baseline": {k: baseline.get(k) for k in ("iteration", "skill_hash", "model", "date", "agent_cli_version")},
        "same_run": same,
        "skill_changed": baseline.get("skill_hash") != current.get("skill_hash"),
        "warnings": warnings,
        "summary": summary,
        "sizes": sizes,
        "cases": cases,
    }


def fmt_change(m: str, ch: dict | None) -> str:
    if ch is None:
        return "-"
    pct = f" ({ch['pct']:+g}%)" if ch.get("pct") is not None else ""
    return ("~" if ch.get("noise") else "") + fmt_delta(m, ch["change"]) + pct


def render_compare(cmp: dict, current: dict) -> str:
    b = cmp["baseline"]
    short = lambda h: (h or "?")[:12]
    lines = ["", f"vs baseline: iteration {b['iteration']} skill {short(b['skill_hash'])} "
                 f"-> iteration {current['iteration']} skill {short(current['skill_hash'])}"]
    if cmp["same_run"]:
        lines.append(f"  same run as the baseline: made eval {current['skill']} -- --runs 3 makes a new one")
    elif not cmp["skill_changed"]:
        lines.append("  skill unchanged since the baseline: differences are run-to-run noise")
    lines += [f"  warning: {w}" for w in cmp["warnings"]]

    header = f"  {'':<26} {'baseline':>10} {'now':>10} {'change':>20}"
    lines += ["", header]
    for bucket, title in (("listing_tax", "listing tax"), ("on_fire", "on-fire")):
        n_old, n_new = cmp["summary"][bucket]["cases"]
        if n_old != n_new:
            lines.append(f"  {title}: {n_old} -> {n_new} cases, so the means cover different cases")
        for m, ch in cmp["summary"][bucket].items():
            if m == "cases":
                continue
            label = f"{title} {LABELS[m]}"
            lines.append(f"  {label:<26} {fmt(m, (ch or {}).get('baseline')):>10} "
                         f"{fmt(m, (ch or {}).get('current')):>10} {fmt_change(m, ch):>20}")

    lines += ["", "  Sizes (~tokens)"]
    for name, ch in cmp["sizes"].items():
        old, new = ch.get("baseline"), ch.get("current")
        tail = fmt_change("input", ch) if "change" in ch else ("new" if old is None else "removed")
        lines.append(f"  {name:<40} {fmt('input', old):>8} {fmt('input', new):>8} {tail:>16}")

    lines += ["", "  Per case: change in Δ (with − without)",
              f"  {'case':<30} {'total input':>16} {'requests':>10} {'tool turns':>10} {'cost':>12}"]
    for case_id, c in cmp["cases"].items():
        if "status" in c:
            lines.append(f"  {case_id:<30} {c['status']}")
            continue
        d = c["delta"]
        line = (f"  {case_id:<30} {fmt_change('input', d['input']).split(' (')[0]:>16} "
                f"{fmt_change('requests', d.get('requests')).split(' (')[0]:>10} "
                f"{fmt_change('turns', d['turns']).split(' (')[0]:>10} "
                f"{fmt_change('cost', d['cost']).split(' (')[0]:>12}")
        if c["fired"][0] != c["fired"][1]:
            line += f"  fired {c['fired'][0]} -> {c['fired'][1]}: moved bucket"
        lines.append(line)
    lines.append("  ~ = within run-to-run noise")
    return "\n".join(lines)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("workspace", type=Path, help="e.g. .evals/workspace/keep-digging-workspace")
    p.add_argument("--iteration", type=int, help="default: the latest")
    p.add_argument("--save", type=Path, help="write the report as JSON, e.g. <skill>/evals/tokens.json")
    p.add_argument("--json", action="store_true", help="print JSON instead of the table")
    p.add_argument("--baseline", help="a saved report to compare with; - reads it from stdin")
    p.add_argument("--force", action="store_true", help="--save even when the cache warmth guard fires")
    args = p.parse_args()

    report = build(args.workspace, args.iteration)
    text = json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    refused = bool(args.save and report["cache_skew"] and not args.force)
    cmp = None
    if args.baseline:
        raw = sys.stdin.read() if args.baseline == "-" else Path(args.baseline).read_text(encoding="utf-8")
        cmp = compare(json.loads(raw), report)
    if args.save and not refused:  # the saved file is always the plain report, never the comparison
        args.save.parent.mkdir(parents=True, exist_ok=True)
        args.save.write_text(text, encoding="utf-8")
    if args.json:
        out = {**report, "vs_baseline": cmp} if cmp else report
        print(json.dumps(out, indent=2, sort_keys=True, ensure_ascii=False))
    else:
        print(render(report) + (render_compare(cmp, report) if cmp else ""))
    if refused:
        print(f"\nnot saved {args.save}: cache warmth skew (rerun after an hour, or --force to save anyway)",
              file=sys.stderr)
        return 1
    if args.save:
        print(f"\nsaved {args.save}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
