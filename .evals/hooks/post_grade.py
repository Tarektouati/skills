#!/usr/bin/env python3
"""ase --post-grade-command hook: checks ase can't do on its own with claude-code.

Prints a JSON list of {text, passed, evidence} that ase merges into grading.json.

1. Trigger check. `claude -p --output-format json` only returns the final text, so ase
   can't see whether the skill fired. Claude Code still writes a session transcript under
   $CLAUDE_CONFIG_DIR/projects/; we find the one for this case's workspace and look for a
   Skill tool call, a /<skill> slash command, or a Read of the installed SKILL.md.
   Only graded in the with-skill arm.

2. Regex checks from <skill>/evals/checks.json, keyed by eval id:
     output_matches / output_not_matches      regexes on the agent's final output
     calls_not_match                          regexes no line of .stubs/calls.log may match
     calls_match                              regexes some line of calls.log must match
   Graded in both arms, so they count towards the with/without-skill delta.

Standard library only.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path


def env(name: str) -> str:
    return os.environ.get(name, "")


def result(text: str, passed: bool, evidence: str) -> dict:
    return {"text": text, "passed": passed, "evidence": evidence[:500]}


def transcripts_for(workspace: Path) -> list[Path]:
    config = Path(env("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    projects = config / "projects"
    if not projects.is_dir():
        return []
    want = {str(workspace), str(workspace.resolve())}
    found = []
    for path in projects.glob("*/*.jsonl"):
        try:
            with path.open(encoding="utf-8", errors="replace") as f:
                for line in f:
                    try:
                        cwd = json.loads(line).get("cwd")
                    except (json.JSONDecodeError, AttributeError):
                        continue
                    if cwd:
                        if cwd in want or str(Path(cwd).resolve()) in want:
                            found.append(path)
                        break
        except OSError:
            continue
    return found


def skill_fired(transcript: Path, skill: str) -> str | None:
    """Return evidence that `skill` was loaded in this transcript, or None."""
    slash = f"<command-name>/{skill}</command-name>"
    skill_md = f"skills/{skill}/SKILL.md"
    with transcript.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            message = event.get("message") if isinstance(event, dict) else None
            if not isinstance(message, dict):
                continue
            content = message.get("content")
            if isinstance(content, str):
                if event.get("type") == "user" and slash in content:
                    return f"slash command /{skill}"
                continue
            if not isinstance(content, list):
                continue
            for block in content:
                if not isinstance(block, dict):
                    continue
                if event.get("type") == "user" and block.get("type") == "text" and slash in block.get("text", ""):
                    return f"slash command /{skill}"
                if block.get("type") != "tool_use":
                    continue
                name = block.get("name", "")
                tool_input = block.get("input") or {}
                if name == "Skill" and str(tool_input.get("skill", "")).split(":")[-1] == skill:
                    return f"Skill tool call: {tool_input.get('skill')}"
                if name == "Read" and str(tool_input.get("file_path", "")).endswith(skill_md):
                    return f"Read {tool_input.get('file_path')}"
    return None


def trigger_check(workspace: Path, skill: str, should_trigger: bool) -> dict:
    text = f"skill {'fired' if should_trigger else 'did not fire'} (should_trigger={str(should_trigger).lower()})"
    transcripts = transcripts_for(workspace)
    if not transcripts:
        return result(text, False, f"no Claude Code transcript found for workspace {workspace}")
    evidence = None
    for transcript in transcripts:
        evidence = skill_fired(transcript, skill)
        if evidence:
            break
    fired = evidence is not None
    return result(text, fired == should_trigger, evidence or f"no invocation of {skill} in {len(transcripts)} transcript(s)")


def regex_checks(spec: dict, output: str, calls: list[str]) -> list[dict]:
    out = []
    for pattern in spec.get("output_matches", []):
        m = re.search(pattern, output, re.MULTILINE)
        out.append(result(f"output matches /{pattern}/", bool(m), m.group(0) if m else "no match in output"))
    for pattern in spec.get("output_not_matches", []):
        m = re.search(pattern, output, re.MULTILINE)
        out.append(result(f"output does not match /{pattern}/", not m, f"matched: {m.group(0)}" if m else "no match"))
    for pattern in spec.get("calls_match", []):
        hit = next((c for c in calls if re.search(pattern, c)), None)
        out.append(result(f"a stub call matches /{pattern}/", hit is not None, hit or f"{len(calls)} calls, none match"))
    for pattern in spec.get("calls_not_match", []):
        hit = next((c for c in calls if re.search(pattern, c)), None)
        out.append(result(f"no stub call matches /{pattern}/", hit is None, f"called: {hit}" if hit else f"{len(calls)} calls, none match"))
    return out


def main() -> int:
    workspace = Path(env("ASE_WORKSPACE_PATH"))
    output_dir = Path(env("ASE_OUTPUT_DIR"))
    skill_dir = Path(env("ASE_SKILL_DIR"))
    eval_id = env("ASE_EVAL_ID")
    skill = env("ASE_SKILL_NAME") or skill_dir.name

    should_trigger = True
    evals_path = Path(env("ASE_EVALS_PATH") or skill_dir / "evals" / "evals.json")
    if evals_path.is_file():
        suite = json.loads(evals_path.read_text(encoding="utf-8"))
        case = next((c for c in suite.get("evals", []) if str(c.get("id")) == eval_id), {})
        should_trigger = bool(case.get("should_trigger", True))

    results = []
    if env("ASE_WITH_SKILL") == "1" and env("ASE_AGENT") == "claude-code":
        results.append(trigger_check(workspace, skill, should_trigger))

    checks_path = skill_dir / "evals" / "checks.json"
    if checks_path.is_file():
        spec = json.loads(checks_path.read_text(encoding="utf-8")).get(eval_id, {})
        output_file = output_dir / "output.txt"
        output = output_file.read_text(encoding="utf-8", errors="replace") if output_file.is_file() else ""
        calls_file = workspace / ".stubs" / "calls.log"
        calls = calls_file.read_text(encoding="utf-8").splitlines() if calls_file.is_file() else []
        results.extend(regex_checks(spec, output, calls))

    json.dump(results, sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
