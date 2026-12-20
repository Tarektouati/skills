#!/usr/bin/env python3
"""Structural lint of every skill (each top-level folder with a SKILL.md). No model calls.

    python3 .evals/lint.py [--root DIR]

Rules, one function each, every one returning a list of failure messages:
  frontmatter  `name` is the folder name; `description` is there, at most 1024 characters
  invocation   "Invoke only via" in the description or README <=> disable-model-invocation: true
  links        relative links and references/... and scripts/... paths named in SKILL.md and
               README.md exist; every file in references/ is named in SKILL.md
  evals        evals.json case ids and checks.json keys match both ways; no empty check object;
               every check is one the post-grade hook knows, of the right type and not empty;
               triggers.json ids exist in evals.json
  fixtures     every path in a case's `files` exists under evals/
  regexes      every regex in checks.json compiles (a bad one crashes the post-grade hook)

Prints every failure and exits 1 if there is any. Standard library only.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from triggers import frontmatter  # noqa: E402  the same frontmatter parser as the trigger tier

REPO = Path(__file__).resolve().parent.parent
MAX_DESCRIPTION = 1024
INVOKE_ONLY = "Invoke only via"
PATH_REF = re.compile(r"(?<![\w.-])((?:references|scripts)/[\w./-]*[\w-])")
# Every checks.json key .evals/hooks/post_grade.py reads, and its type. The hook ignores anything else.
CHECK_TYPES = {"output_matches": list, "output_not_matches": list, "output_max_lines": int, "fenced_max_lines": int,
               "output_max_matches": dict, "count_matches": list, "calls_match": list, "calls_not_match": list,
               "git_refs_absent": list, "git_refs_unchanged": list}
LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    except json.JSONDecodeError as e:
        return e


def check_frontmatter(skill: Path) -> list[str]:
    fm = frontmatter(read(skill / "SKILL.md"))
    out = []
    if fm.get("name") != skill.name:
        out.append(f"frontmatter name {fm.get('name')!r} is not the folder name {skill.name!r}")
    description = fm.get("description", "")
    if not description:
        out.append("frontmatter has no description")
    elif len(description) > MAX_DESCRIPTION:
        out.append(f"description is {len(description)} characters (max {MAX_DESCRIPTION})")
    return out


def check_invocation(skill: Path) -> list[str]:
    fm = frontmatter(read(skill / "SKILL.md"))
    says = INVOKE_ONLY in fm.get("description", "") or INVOKE_ONLY in read(skill / "README.md")
    disabled = fm.get("disable-model-invocation", "").lower() == "true"
    if says and not disabled:
        return [f'says "{INVOKE_ONLY}" but lacks disable-model-invocation: true']
    if disabled and not says:
        return [f'has disable-model-invocation: true but neither description nor README says "{INVOKE_ONLY}"']
    return []


def check_links(skill: Path) -> list[str]:
    out = []
    for name in ("SKILL.md", "README.md"):
        text = read(skill / name)
        for target in LINK.findall(text):
            if re.match(r"[a-z][a-z0-9+.-]*:", target) or target.startswith("#"):
                continue  # URL, mailto: or an anchor in the same file
            path = target.split("#")[0]
            if path and not (skill / path).exists():
                out.append(f"{name}: link target {target} does not exist")
        for ref in sorted(set(PATH_REF.findall(text))):
            if not (skill / ref).exists():
                out.append(f"{name}: {ref} does not exist")
    skill_md = read(skill / "SKILL.md")
    refs = skill / "references"
    for f in sorted(p for p in refs.rglob("*") if p.is_file()) if refs.is_dir() else []:
        rel = f.relative_to(skill).as_posix()
        if rel not in skill_md:
            out.append(f"{rel} is never named in SKILL.md")
    return out


def eval_cases(skill: Path) -> list[dict] | None:
    suite = load_json(skill / "evals" / "evals.json")
    return suite.get("evals", []) if isinstance(suite, dict) else None


def check_spec(case: str, spec) -> list[str]:
    """Checks the hook would silently skip or misread: unknown key, wrong type, empty list."""
    if not isinstance(spec, dict):
        return [f"checks.json entry {case} is not an object"]
    out = []
    for key, value in spec.items():
        want = CHECK_TYPES.get(key)
        if want is None:
            out.append(f"checks.json entry {case}: unknown check {key}")
        elif type(value) is not want:
            out.append(f"checks.json entry {case}: {key} is not a {want.__name__}")
        elif value in ([], {}):
            out.append(f"checks.json entry {case}: {key} is empty")
    return out


def check_evals(skill: Path) -> list[str]:
    cases = eval_cases(skill)
    if cases is None:
        return ["evals/evals.json is missing or not valid JSON"]
    checks = load_json(skill / "evals" / "checks.json")
    if not isinstance(checks, dict):
        return ["evals/checks.json is missing or not a JSON object"]
    ids = [str(c.get("id")) for c in cases]
    out = [f"case {i} has no entry in checks.json" for i in ids if i not in checks]
    out += [f"checks.json key {k} is not a case in evals.json" for k in checks if k not in ids]
    out += [f"checks.json entry {k} is empty" for k, v in checks.items() if v in ({}, [], None)]
    out += [msg for k, v in checks.items() if v not in ({}, [], None) for msg in check_spec(k, v)]
    triggers = load_json(skill / "evals" / "triggers.json")
    if isinstance(triggers, dict):
        for kind in ("positive", "negative"):
            for case in triggers.get(kind, []):
                if case.get("id") and str(case["id"]) not in ids:
                    out.append(f"triggers.json {kind} id {case['id']} is not a case in evals.json")
    elif triggers is not None:
        out.append("evals/triggers.json is not a valid JSON object")
    return out


def check_fixtures(skill: Path) -> list[str]:
    out = []
    for case in eval_cases(skill) or []:
        for f in case.get("files", []):
            if not (skill / "evals" / f).is_file():
                out.append(f"case {case.get('id')}: fixture {f} does not exist under evals/")
    return out


def check_regexes(skill: Path) -> list[str]:
    checks = load_json(skill / "evals" / "checks.json")
    out = []
    for case, spec in (checks.items() if isinstance(checks, dict) else []):
        if not isinstance(spec, dict):
            continue
        # Wrong types are the evals rule's to report; reading them here would crash before it prints.
        spec = {k: v for k, v in spec.items() if type(v) is CHECK_TYPES.get(k)}
        patterns = [(k, p) for k in ("output_matches", "output_not_matches", "calls_match", "calls_not_match")
                    for p in spec.get(k, [])]
        patterns += [("output_max_matches", p) for p in spec.get("output_max_matches", {})]
        patterns += [("count_matches", rule.get(f)) for rule in spec.get("count_matches", [])
                     if isinstance(rule, dict) for f in ("number", "count")]
        for key, pattern in patterns:
            try:
                re.compile(pattern)
            except (re.error, TypeError) as e:
                out.append(f"{case}: {key} /{pattern}/ doesn't compile: {e}")
    return out


RULES = {"frontmatter": check_frontmatter, "invocation": check_invocation, "links": check_links,
         "evals": check_evals, "fixtures": check_fixtures, "regexes": check_regexes}


def lint(root: Path) -> list[str]:
    failures = []
    for skill_md in sorted(root.glob("*/SKILL.md")):
        skill = skill_md.parent
        for rule, check in RULES.items():
            failures += [f"{skill.name}: {rule}: {msg}" for msg in check(skill)]
    return failures


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--root", type=Path, default=REPO, help="repo root (default: this repo)")
    args = p.parse_args(argv)
    skills = sorted(s.parent.name for s in args.root.glob("*/SKILL.md"))
    failures = lint(args.root)
    for f in failures:
        print(f)
    if failures:
        print(f"\nlint: {len(failures)} failure(s)", file=sys.stderr)
        return 1
    print(f"lint: {len(skills)} skill(s) clean ({', '.join(skills)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
