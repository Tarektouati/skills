#!/usr/bin/env python3
"""ase --post-grade-command hook: checks ase can't do on its own with claude-code.

Prints a JSON list of {text, passed, evidence} that ase merges into grading.json.

1. Trigger check. `claude -p --output-format json` only returns the final text, so ase
   can't see whether the skill fired. Claude Code still writes a session transcript under
   $CLAUDE_CONFIG_DIR/projects/; we find the one for this case's workspace and look for a
   Skill tool call, a /<skill> slash command, or a Read of the installed SKILL.md.
   Only graded in the with-skill arm.

2. Deterministic checks from <skill>/evals/checks.json, keyed by eval id (there is no
   LLM judge; every check is mechanical):
     output_matches / output_not_matches      regexes on the agent's final output
     output_max_lines                         max non-empty lines in the output
     fenced_max_lines                         exactly one fenced block, with at most N lines
     output_max_matches                       {regex: N}: regex matches the output at most N times
     count_matches                            [{number, count}]: the int that `number`'s first group
                                              captures equals how often `count` matches the output
                                              (passes when `number` doesn't match at all)
     calls_match / calls_not_match            regexes some / no line of .stubs/calls.log matches
     git_refs_absent                          branches that must not exist after the run
     git_refs_unchanged                       branches whose tip must equal .stubs/refs/<name>
                                              (written by the case's .stubs/setup.sh)
   Graded in both arms, so they count towards the with/without-skill delta.

3. Request count. `num_turns` in claude -p's JSON counts tool calls, not model requests, and
   each request re-reads the cached context. The transcript has one assistant message.id per
   request, and ase.sh wipes the transcripts before the next run, so we count them here and
   write {"requests": N, "tool_calls": [...]} to $ASE_OUTPUT_DIR/requests.json for
   .evals/tokens.py. tool_calls lists each tool call in order, with the file name for Read
   ("Read:worktrees.md"), so you can see which references a run read. Both arms.
   This is a sidecar file, not a check: it doesn't change pass rates.

4. Snapshot for re-grading. ase deletes the case workspace after this hook, taking .stubs/calls.log
   and the git refs with it. We copy the call log to $ASE_OUTPUT_DIR/calls.log and write the tips
   of the branches the case's git checks name to $ASE_OUTPUT_DIR/git_refs.json
   ({name: {"before", "after"}}), so .evals/regrade.py can re-run every check after checks.json
   changes, without running the agent again. Sidecars too.

Standard library only.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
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


def count_requests(transcripts: list[Path]) -> int:
    """Model requests in these transcripts: distinct message.id of assistant events."""
    ids = set()
    for transcript in transcripts:
        with transcript.open(encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(event, dict) or event.get("type") != "assistant":
                    continue
                message = event.get("message")
                if isinstance(message, dict) and message.get("id"):
                    ids.add(message["id"])
    return len(ids)


def tool_calls(transcripts: list[Path]) -> list[str]:
    """Tool calls in these transcripts, in order: the tool name, plus the file name for Read
    (e.g. "Read:worktrees.md") so a reference read shows up."""
    calls = []
    for transcript in transcripts:
        with transcript.open(encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(event, dict) or event.get("type") != "assistant":
                    continue
                message = event.get("message")
                content = message.get("content") if isinstance(message, dict) else None
                if not isinstance(content, list):
                    continue
                for block in content:
                    if not isinstance(block, dict) or block.get("type") != "tool_use":
                        continue
                    name = str(block.get("name", ""))
                    tool_input = block.get("input") or {}
                    if name == "Read" and isinstance(tool_input, dict) and tool_input.get("file_path"):
                        name = f"Read:{Path(str(tool_input['file_path'])).name}"
                    calls.append(name)
    return calls


def save_requests(workspace: Path, output_dir: Path) -> None:
    # No transcript: write nothing, so tokens.py shows "-" instead of a false 0.
    transcripts = transcripts_for(workspace)
    if not transcripts:
        return
    try:
        data = {"requests": count_requests(transcripts), "tool_calls": tool_calls(transcripts)}
        (output_dir / "requests.json").write_text(json.dumps(data), encoding="utf-8")
    except OSError:
        pass  # a sidecar must never break grading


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


def git_ref(workspace: Path, name: str) -> str | None:
    proc = subprocess.run(
        ["git", "-C", str(workspace), "rev-parse", "--verify", "--quiet", f"refs/heads/{name}"],
        capture_output=True, text=True, check=False,
    )
    return proc.stdout.strip() or None


def live_refs(workspace: Path):
    """name -> (tip saved by the case's setup.sh before the run, tip now), read from the workspace."""
    def refs(name: str) -> tuple[str | None, str | None]:
        saved = workspace / ".stubs" / "refs" / name.replace("/", "_")
        return (saved.read_text().strip() if saved.is_file() else None), git_ref(workspace, name)
    return refs


def snapshot_refs(snapshot: dict):
    """The same lookup over a saved git_refs.json ({name: {"before", "after"}})."""
    def refs(name: str) -> tuple[str | None, str | None]:
        entry = snapshot.get(name) or {}
        return entry.get("before"), entry.get("after")
    return refs


def ref_names(spec: dict) -> list[str]:
    return list(dict.fromkeys([*spec.get("git_refs_absent", []), *spec.get("git_refs_unchanged", [])]))


def save_snapshot(output_dir: Path, calls: list[str], spec: dict, refs) -> None:
    """calls.log and git_refs.json next to the outputs, so .evals/regrade.py can re-run the calls_*
    and git_* checks after ase deletes the case workspace. Sidecars, not checks: they never break
    grading."""
    try:
        (output_dir / "calls.log").write_text("".join(f"{c}\n" for c in calls), encoding="utf-8")
        data = {name: dict(zip(("before", "after"), refs(name))) for name in ref_names(spec)}
        (output_dir / "git_refs.json").write_text(json.dumps(data), encoding="utf-8")
    except OSError:
        pass


def regex_checks(spec: dict, output: str, calls: list[str], workspace: Path, refs=None) -> list[dict]:
    """Every checks.json check of one case. refs: name -> (before, after) tips; default the live
    workspace (snapshot_refs reads a saved git_refs.json instead)."""
    refs = refs or live_refs(workspace)
    out = []
    if "output_max_lines" in spec:
        limit = spec["output_max_lines"]
        n = len([line for line in output.splitlines() if line.strip()])
        out.append(result(f"output has at most {limit} non-empty lines", n <= limit, f"{n} non-empty lines"))
    if "fenced_max_lines" in spec:
        limit = spec["fenced_max_lines"]
        blocks = re.findall(r"```[^\n]*\n(.*?)```", output, re.DOTALL)
        if not blocks:
            out.append(result(f"one fenced block of at most {limit} lines", False, "no fenced code block"))
        else:
            n = len([line for line in blocks[0].splitlines() if line.strip()])
            out.append(result(f"one fenced block of at most {limit} lines", len(blocks) == 1 and n <= limit,
                              f"{len(blocks)} block(s), first has {n} non-empty lines"))
    for pattern, limit in spec.get("output_max_matches", {}).items():
        n = len(re.findall(pattern, output, re.MULTILINE))
        out.append(result(f"/{pattern}/ matches at most {limit} times", n <= limit, f"{n} matches"))
    for rule in spec.get("count_matches", []):
        text = f"the number in /{rule['number']}/ equals the matches of /{rule['count']}/"
        m = re.search(rule["number"], output, re.MULTILINE)
        if not m:
            out.append(result(text, True, "no match for the number, nothing to compare"))
            continue
        want = int(m.group(1))
        n = len(re.findall(rule["count"], output, re.MULTILINE))
        out.append(result(text, n == want, f"{m.group(0)!r} says {want}, found {n}"))
    for name in spec.get("git_refs_absent", []):
        sha = refs(name)[1]
        out.append(result(f"branch {name} was not made", sha is None, f"{name} -> {sha}" if sha else "absent"))
    for name in spec.get("git_refs_unchanged", []):
        before, after = refs(name)
        out.append(result(f"branch {name} is unchanged", before is not None and before == after,
                          f"before={before} after={after}"))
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
    # A failed agent run (bad API key, rate limit, CLI that never started...) must not "pass"
    # the negative checks. claude -p always prints a JSON object when it gets to run at all.
    if env("ASE_AGENT") == "claude-code":
        save_requests(workspace, output_dir)
        stdout_file = output_dir / "stdout.log"
        text = stdout_file.read_text(encoding="utf-8", errors="replace") if stdout_file.is_file() else ""
        try:
            agent = json.loads(text)
        except json.JSONDecodeError:
            agent = None
        failure = None
        if not isinstance(agent, dict):
            stderr_file = output_dir / "stderr.log"
            stderr = stderr_file.read_text(encoding="utf-8", errors="replace") if stderr_file.is_file() else ""
            lines = [line for line in stderr.splitlines() if line.strip()]
            failure = f"claude printed no JSON result: {lines[0][:300] if lines else 'no output'}"
        elif agent.get("is_error"):
            failure = f"{agent.get('terminal_reason')}: {str(agent.get('result'))[:200]}"
        if failure:
            results.append(result("agent got an answer from the API", False, failure))
            json.dump(results, sys.stdout)
            return 0
    if env("ASE_WITH_SKILL") == "1" and env("ASE_AGENT") == "claude-code":
        results.append(trigger_check(workspace, skill, should_trigger))

    checks_path = skill_dir / "evals" / "checks.json"
    if checks_path.is_file():
        spec = json.loads(checks_path.read_text(encoding="utf-8")).get(eval_id, {})
        output_file = output_dir / "output.txt"
        output = output_file.read_text(encoding="utf-8", errors="replace") if output_file.is_file() else ""
        calls_file = workspace / ".stubs" / "calls.log"
        calls = calls_file.read_text(encoding="utf-8").splitlines() if calls_file.is_file() else []
        refs = live_refs(workspace)
        save_snapshot(output_dir, calls, spec, refs)
        results.extend(regex_checks(spec, output, calls, workspace, refs))

    json.dump(results, sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
