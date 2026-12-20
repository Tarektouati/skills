#!/usr/bin/env python3
"""Offline trigger tier: a lexical proxy for "would the router pick this skill?". No model calls.

    python3 .evals/triggers.py [--root DIR] [--calibrate SKILL] [--vs-live SKILL [--workspace DIR]]

Scores each prompt in <skill>/evals/triggers.json against the descriptions of the auto-invoked
skills (those without `disable-model-invocation: true`, so their description reaches the router),
with stemmed TF-IDF and cosine similarity. A trailing "Not for ..." clause is cut from each
description: it names what must not match, so its words would only pull the wrong prompts in.

- positive: scores at or above its own skill's floor, and that skill ranks first.
- negative: scores below the floor of every skill.
- known_gap: a case the proxy can't separate (a paraphrase with none of the description's words,
  a near-miss in the same vocabulary). It is scored and shown, never fails, until it starts
  passing: then the run fails so the flag gets removed.

This is a proxy: a failure usually means "fix the description", and live `made eval` stays the
ground truth. --calibrate proposes a floor from the seed cases (those with an `id` linking them to
evals.json): the midpoint between the highest seed-negative score and the lowest seed-positive one.
--vs-live reads the latest ase results (no model calls) and lists the seed cases where the lexical
verdict and the real fired flag disagree: that is how far the proxy can be trusted.
Standard library only.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
# Function words only: "why" and "how" stay, they carry keep-digging's meaning.
STOPWORDS = frozenset("""
a an and any are as at be been but by can could did do does doing don for from had has have i if
in into is it its just let me my no not of on or our please so some than that the their them then
there these they this those to too us was we were what when where which while who will with would
you your ll ve re im dont didnt
""".split())


def stem(word: str) -> str:
    """A small suffix stemmer: plurals, -ing/-ed/-ly, a final e, then a doubled consonant."""
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith("ied") and len(word) > 4:
        return word[:-3] + "y"
    for suffix in ("ing", "ed", "ly"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            word = word[:-len(suffix)]
            if len(word) > 3 and word[-1] == word[-2] and word[-1] not in "lsz":
                word = word[:-1]  # digging -> digg -> dig
            break
    else:
        if re.search(r"(s|x|z|ch|sh)es$", word) and len(word) > 4:
            word = word[:-2]
        elif word.endswith("s") and not word.endswith("ss") and len(word) > 3:
            word = word[:-1]
    if word.endswith("e") and len(word) > 3:
        word = word[:-1]  # merge/merged -> merg, cache/caching -> cach
    return word


def tokenize(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", text.lower().replace("'", "").replace("\u2019", ""))
    return [stem(w) for w in words if len(w) > 1 and w not in STOPWORDS]


def frontmatter(text: str) -> dict[str, str]:
    """`key: value` pairs of a SKILL.md frontmatter; quoted values are unquoted."""
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    out = {}
    for line in (m.group(1).splitlines() if m else []):
        key, sep, value = line.partition(":")
        if sep and re.fullmatch(r"[a-z][a-z0-9_-]*", key):
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            out[key] = value
    return out


def routed_text(description: str) -> str:
    return re.split(r"\bNot for\b", description, maxsplit=1)[0]


def auto_invoked(root: Path) -> dict[str, str]:
    """{skill: description} for every skill whose description reaches the router."""
    skills = {}
    for skill_md in sorted(root.glob("*/SKILL.md")):
        fm = frontmatter(skill_md.read_text(encoding="utf-8"))
        if fm.get("disable-model-invocation", "").lower() != "true" and fm.get("description"):
            skills[skill_md.parent.name] = fm["description"]
    return skills


class Corpus:
    def __init__(self, descriptions: dict[str, str]):
        self.docs = {name: tokenize(routed_text(d)) for name, d in descriptions.items()}
        df: dict[str, int] = {}
        for terms in self.docs.values():
            for t in set(terms):
                df[t] = df.get(t, 0) + 1
        n = len(self.docs)
        self.idf = lambda t: math.log(1 + n / (1 + df.get(t, 0)))
        self.vectors = {name: self.vector(terms) for name, terms in self.docs.items()}

    def vector(self, terms: list[str]) -> dict[str, float]:
        v: dict[str, float] = {}
        for t in terms:
            v[t] = v.get(t, 0.0) + self.idf(t)
        return v

    def score(self, prompt: str) -> dict[str, float]:
        p = self.vector(tokenize(prompt))
        p_norm = math.sqrt(sum(x * x for x in p.values()))
        out = {}
        for name, d in self.vectors.items():
            d_norm = math.sqrt(sum(x * x for x in d.values()))
            dot = sum(w * d.get(t, 0.0) for t, w in p.items())
            out[name] = dot / (p_norm * d_norm) if p_norm and d_norm else 0.0
        return out


def verdict(kind: str, skill: str, scores: dict[str, float], floors: dict[str, float]) -> tuple[bool, str]:
    """(passed, reason) for one case, ignoring known_gap."""
    if kind == "positive":
        own = scores.get(skill, 0.0)
        rival = max((s for k, s in scores.items() if k != skill), default=0.0)
        if own < floors[skill]:
            return False, f"{own:.3f} < floor {floors[skill]:.3f}"
        if own <= rival:
            top = max((k for k in scores if k != skill), key=scores.get)
            return False, f"ranks below {top}"
        return True, ""
    over = [k for k, s in scores.items() if k in floors and s >= floors[k]]
    return (False, f">= floor of {', '.join(over)}") if over else (True, "")


def load_suites(root: Path, skills) -> dict[str, dict]:
    suites = {}
    for skill in skills:
        path = root / skill / "evals" / "triggers.json"
        if path.is_file():
            suites[skill] = json.loads(path.read_text(encoding="utf-8"))
    return suites


def evaluate(root: Path) -> tuple[list[dict], list[str]]:
    """Every case of every suite, scored, with its status: pass, FAIL, gap or GAP PASSES."""
    corpus = Corpus(auto_invoked(root))
    suites = load_suites(root, corpus.docs)
    floors = {skill: float(s["floor"]) for skill, s in suites.items()}
    rows = []
    for skill, suite in suites.items():
        for kind in ("positive", "negative"):
            for case in suite.get(kind, []):
                scores = corpus.score(case["prompt"])
                passed, reason = verdict(kind, skill, scores, floors)
                if case.get("known_gap"):
                    status = "GAP PASSES" if passed else "gap"
                    reason = "passes now: remove known_gap" if passed else f"{reason} ({case['known_gap']})"
                else:
                    status = "pass" if passed else "FAIL"
                top = max(scores.values(), default=0.0)
                fires = {k: scores[k] >= floors[k] and scores[k] == top for k in floors}
                rows.append({"skill": skill, "kind": kind, "id": case.get("id"), "prompt": case["prompt"],
                             "scores": scores, "fires": fires, "status": status, "reason": reason})
    return rows, list(corpus.docs)


def calibrate(rows: list[dict], skill: str) -> dict:
    """Proposed floor for `skill` from the seed cases (with an id), leaving known gaps out."""
    seeds = [r for r in rows if r["id"] and r["status"] not in ("gap", "GAP PASSES")]
    pos = [r["scores"][skill] for r in seeds if r["kind"] == "positive" and r["skill"] == skill]
    neg = [r["scores"][skill] for r in seeds if r["kind"] == "negative"]
    hi, lo = (min(pos) if pos else None), (max(neg) if neg else 0.0)
    if hi is None:
        return {"skill": skill, "floor": None, "basis": "no seed positives"}
    return {"skill": skill, "floor": round((lo + hi) / 2, 3), "overlap": lo >= hi,
            "basis": f"midpoint of max seed negative {lo:.3f} and min seed positive {hi:.3f}"}


def live_fired(workspace: Path) -> dict[str, str]:
    """{eval id: 'yes'|'no'} from the latest ase iteration: the majority over the with-skill runs."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import tokens  # the same reader made eval-tokens uses

    iterations = sorted((int(p.name.split("-")[1]), p) for p in workspace.glob("iteration-*")
                        if p.name.split("-")[1].isdigit())
    if not iterations:
        return {}
    it_dir = iterations[-1][1]
    meta = tokens.load(it_dir / "evals_meta.json") or {}
    should = {str(e["id"]): bool(e.get("should_trigger", True)) for e in meta.get("evals", [])}
    out = {}
    for arm in sorted(it_dir.glob("eval-*/claude-code/with_skill")):
        votes, eval_id = [], None
        for run in tokens.run_dirs(arm):
            run_meta = tokens.load(run / "run_meta.json") or {}
            eval_id = str(run_meta.get("eval_id") or arm.parent.parent.name.removeprefix("eval-"))
            votes.append(tokens.fired_from_hook(run / "outputs", should.get(eval_id, True)))
        known = [v for v in votes if v in ("yes", "no")]
        if eval_id and known:
            out[eval_id] = "yes" if known.count("yes") >= known.count("no") else "no"
    return out


def render_live(rows: list[dict], skill: str, live: dict[str, str]) -> str:
    """Seed cases of `skill` where the lexical verdict and the real fired flag can be compared."""
    linked = [r for r in rows if r["skill"] == skill and r["id"] in live]
    head = f"{'id':<26} {'prompt':<48} {'lexical':>8} {'live':>5}  "
    lines = [head, "-" * (len(head) + 8)]
    agree = 0
    for r in linked:
        lexical = "yes" if r["fires"].get(skill) else "no"
        same = lexical == live[r["id"]]
        agree += same
        prompt = r["prompt"].replace("\n", " ")
        prompt = prompt if len(prompt) <= 48 else prompt[:45] + "..."
        gap = " (known_gap)" if r["status"] in ("gap", "GAP PASSES") else ""
        lines.append(f"{r['id']:<26} {prompt:<48} {lexical:>8} {live[r['id']]:>5}  "
                     f"{'agree' if same else 'DISAGREE'}{gap}")
    if linked:
        lines += ["", f"agreement: {agree}/{len(linked)} ({100 * agree / len(linked):.0f}%)",
                  "lexical = scores at or above its floor and ranks first; live = the skill fired in the "
                  "with-skill runs (majority)"]
    else:
        lines.append("no seed case (with an id) has a live result")
    return "\n".join(lines)


def render(rows: list[dict], skills: list[str]) -> str:
    head = f"{'skill':<13} {'':<3} {'prompt':<56} " + " ".join(f"{s[:12]:>12}" for s in skills) + "  verdict"
    lines = [head, "-" * len(head)]
    for r in rows:
        prompt = r["prompt"].replace("\n", " ")
        prompt = prompt if len(prompt) <= 56 else prompt[:53] + "..."
        sign = "+" if r["kind"] == "positive" else "-"
        scores = " ".join(f"{r['scores'][s]:>12.3f}" for s in skills)
        reason = f"  {r['reason']}" if r["reason"] else ""
        lines.append(f"{r['skill']:<13} {sign:<3} {prompt:<56} {scores}  {r['status']}{reason}")
    counts = {s: sum(r["status"] == s for r in rows) for s in ("pass", "FAIL", "gap", "GAP PASSES")}
    lines += ["", ", ".join(f"{n} {s}" for s, n in counts.items()),
              "lexical proxy: a FAIL usually means fix the description; live `made eval` is the ground truth"]
    return "\n".join(lines)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--root", type=Path, default=REPO, help="repo root (default: this repo)")
    p.add_argument("--calibrate", metavar="SKILL", help="print a proposed floor for SKILL and exit")
    p.add_argument("--vs-live", metavar="SKILL",
                   help="compare the lexical verdicts with the latest ase results for SKILL (report only)")
    p.add_argument("--workspace", type=Path, help="ase results root (default: <root>/.evals/workspace)")
    args = p.parse_args(argv)

    rows, skills = evaluate(args.root)
    if args.calibrate:
        if args.calibrate not in skills:
            print(f"triggers: {args.calibrate} is not an auto-invoked skill", file=sys.stderr)
            return 2
        print(json.dumps(calibrate(rows, args.calibrate), indent=2))
        return 0
    if args.vs_live:
        workspace = (args.workspace or args.root / ".evals" / "workspace") / f"{args.vs_live}-workspace"
        live = live_fired(workspace)
        if not live:
            print(f"triggers: no ase results in {workspace}: run made eval {args.vs_live}", file=sys.stderr)
            return 0
        print(render_live(rows, args.vs_live, live))
        return 0
    print(render(rows, skills))
    missing = [s for s in skills if not (args.root / s / "evals" / "triggers.json").is_file()]
    for skill in missing:
        print(f"triggers: {skill} is auto-invoked but has no {skill}/evals/triggers.json", file=sys.stderr)
    return 1 if missing or any(r["status"] in ("FAIL", "GAP PASSES") for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
