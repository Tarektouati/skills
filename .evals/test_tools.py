"""Unit tests for the eval tooling: the post-grade hook's request count and tokens.py's
cache warmth guard. No model calls: every run is a small fixture in a temp dir.

    python -m unittest discover -s .evals -p 'test_*.py'    (made eval-test)
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


post_grade = load_module("post_grade", HERE / "hooks" / "post_grade.py")
tokens = load_module("tokens", HERE / "tokens.py")


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def make_workspace(root: Path, arms: dict[str, list[tuple]], case: str = "no-trigger") -> Path:
    """An ase workspace with one should_trigger=false case where the skill didn't fire.

    arms maps "with"/"without" to runs of (cache_read, requests[, cache_write=1000]); requests
    None means the run has no requests.json, like results from before the hook counted them."""
    workspace = root / "fixture-workspace"
    iteration = workspace / "iteration-1"
    write_json(iteration / "evals_meta.json",
               {"skill_name": "fixture", "evals": [{"id": case, "should_trigger": False}]})
    hook = [{"stdout": json.dumps([{"text": "skill did not fire (should_trigger=false)", "passed": True,
                                    "evidence": "no invocation"}])}]
    for arm, runs in arms.items():
        for i, (cache_read, requests, *rest) in enumerate(runs, 1):
            cache_write = rest[0] if rest else 1000
            run = iteration / f"eval-{case}" / "claude-code" / f"{arm}_skill" / f"run-{i}"
            write_json(run / "timing.json", {"non_cached_input_tokens": 10, "cached_tokens": cache_read,
                                             "cache_creation_tokens": cache_write, "output_tokens": 100,
                                             "cost_usd": 0.01, "exit_code": 0})
            write_json(run / "run_meta.json", {"eval_id": case, "model": "fixture-model"})
            write_json(run / "outputs" / "stdout.log", {"num_turns": 1, "is_error": False})
            write_json(run / "outputs" / "post_grade_hooks.json", hook)
            if requests is not None:
                write_json(run / "outputs" / "requests.json", {"requests": requests})
    return workspace


class CountRequestsTest(unittest.TestCase):
    def test_counts_distinct_assistant_message_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            one, two = Path(tmp) / "a.jsonl", Path(tmp) / "b.jsonl"
            # Claude Code writes one line per content block, all with the request's message.id.
            one.write_text("\n".join([
                json.dumps({"type": "user", "message": {"id": "u1", "content": "hi"}}),
                json.dumps({"type": "assistant", "message": {"id": "m1", "content": [{"type": "text"}]}}),
                json.dumps({"type": "assistant", "message": {"id": "m1", "content": [{"type": "tool_use"}]}}),
                "not json",
                json.dumps({"type": "assistant", "message": {"id": "m2"}}),
                json.dumps({"type": "assistant", "message": "not a dict"}),
            ]), encoding="utf-8")
            two.write_text(json.dumps({"type": "assistant", "message": {"id": "m3"}}), encoding="utf-8")
            self.assertEqual(post_grade.count_requests([one]), 2)
            self.assertEqual(post_grade.count_requests([one, two]), 3)


class ToolCallsTest(unittest.TestCase):
    def test_lists_tool_calls_in_order_with_read_file_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.jsonl"
            path.write_text("\n".join([
                json.dumps({"type": "user", "message": {"content": [{"type": "tool_use", "name": "Bash"}]}}),
                json.dumps({"type": "assistant", "message": {"id": "m1", "content": [
                    {"type": "text"}, {"type": "tool_use", "name": "Skill", "input": {"skill": "flock"}}]}}),
                "not json",
                json.dumps({"type": "assistant", "message": {"id": "m2", "content": [
                    {"type": "tool_use", "name": "Read", "input": {"file_path": "/s/flock/references/worktrees.md"}},
                    {"type": "tool_use", "name": "Bash", "input": {"command": "herdr status"}}]}}),
                json.dumps({"type": "assistant", "message": "not a dict"}),
            ]), encoding="utf-8")
            self.assertEqual(post_grade.tool_calls([path]), ["Skill", "Read:worktrees.md", "Bash"])


class StubTest(unittest.TestCase):
    """The fake herdr from a case laid out like ase.sh's: <workspace>/agent-skill-eval-x, with
    EVAL_STUB_FALLBACK_DIR=<workspace>, so no .stubs/ outside the temp dir can interfere."""

    def run_stub(self, workspace: Path, cwd: Path) -> str:
        env = {**os.environ, "EVAL_STUB_FALLBACK_DIR": str(workspace)}
        return subprocess.run([str(HERE / "stubs" / "bin" / "herdr"), "agent", "get", "login"],
                              cwd=cwd, env=env, capture_output=True, text=True, check=True).stdout

    def make_stubs(self, base: Path, answer: str) -> None:
        (base / ".stubs" / "herdr").mkdir(parents=True)
        (base / ".stubs" / "herdr" / "agent-get").write_text(answer, encoding="utf-8")

    def test_nested_stubs_copy_logs_and_answers_at_the_case_root(self):
        # A git worktree inside the case carries its own copy of the committed .stubs/.
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp).resolve()
            case = workspace / "agent-skill-eval-x"
            nested = case / ".worktrees" / "fix-login"
            self.make_stubs(case, '{"at":"{{WS}}"}')
            self.make_stubs(nested, '{"at":"nested"}')
            self.assertEqual(json.loads(self.run_stub(workspace, nested)), {"at": str(case)})
            self.assertEqual((case / ".stubs" / "calls.log").read_text(), "herdr agent get login\n")
            self.assertFalse((nested / ".stubs" / "calls.log").exists())

    def test_fallback_stubs_never_take_over_a_case(self):
        # An earlier call from outside any case left <workspace>/.stubs/ behind.
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp).resolve()
            case = workspace / "agent-skill-eval-x"
            self.make_stubs(workspace, '{"at":"fallback"}')
            self.make_stubs(case, '{"at":"case"}')
            self.assertEqual(json.loads(self.run_stub(workspace, case)), {"at": "case"})
            self.assertEqual((case / ".stubs" / "calls.log").read_text(), "herdr agent get login\n")
            self.assertFalse((workspace / ".stubs" / "calls.log").exists())

    def test_call_from_outside_any_case_goes_to_the_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp).resolve()
            elsewhere = workspace / "elsewhere"
            elsewhere.mkdir()
            self.assertEqual(self.run_stub(workspace, elsewhere), "")
            self.assertEqual((workspace / ".stubs" / "calls.log").read_text(), "herdr agent get login\n")


class CountMatchesTest(unittest.TestCase):
    SPEC = {"count_matches": [
        {"number": r"Blocks merge \((\d+) Crucial\)", "count": r"\*\*Crucial:\*\*"},
        {"number": r"Changes expected \((\d+) Important\)", "count": r"\*\*Important:\*\*"},
    ]}

    def check(self, output: str) -> list[bool]:
        return [r["passed"] for r in post_grade.regex_checks(self.SPEC, output, [], Path("."))]

    def test_number_equals_listed_comments(self):
        output = "1. a:1\n   **Important:** x\n2. a:2\n   **Important:** y\n\nChanges expected (2 Important)"
        self.assertEqual(self.check(output), [True, True])

    def test_wrong_number_fails(self):
        output = "1. a:1\n   **Important:** x\n2. a:2\n   **Important:** y\n3. a:3\n   **Important:** z\n\nChanges expected (2 Important)"
        self.assertEqual(self.check(output), [True, False])

    def test_absent_verdict_passes(self):
        self.assertEqual(self.check("Reviewing pasted diff\nOK to merge"), [True, True])


class SnapshotTest(unittest.TestCase):
    """The hook's calls.log / git_refs.json sidecars give the same verdicts as the live workspace."""
    SPEC = {"git_refs_absent": ["feat/new"], "git_refs_unchanged": ["feat/old", "feat/gone"],
            "calls_not_match": ["^herdr worktree remove"]}

    def setUp(self):
        # Under `git rebase -x` or a git hook, GIT_DIR and friends point at the real repo, and
        # `git -C <tmp repo>` would then commit and make branches there. Drop them for the test,
        # for this helper and the hook's git_ref alike.
        clean = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        patcher = mock.patch.dict(os.environ, clean, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def git(self, repo: Path, *args: str) -> str:
        env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        return subprocess.run(["git", "-C", str(repo), *args], env=env, check=True,
                              capture_output=True, text=True).stdout.strip()

    def make_repo(self, root: Path) -> Path:
        repo = root / "case"
        repo.mkdir()
        self.git(repo, "init", "-q", "-b", "main")
        self.git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x")
        for branch in ("feat/old", "feat/gone"):
            self.git(repo, "branch", branch)
            saved = repo / ".stubs" / "refs" / branch.replace("/", "_")
            saved.parent.mkdir(parents=True, exist_ok=True)
            saved.write_text(self.git(repo, "rev-parse", branch) + "\n")
        self.git(repo, "branch", "-D", "feat/gone")  # the agent deleted it
        return repo

    def test_snapshot_matches_live_verdicts(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, out_dir = self.make_repo(Path(tmp)), Path(tmp) / "outputs"
            out_dir.mkdir()
            calls = ["herdr status", "herdr worktree remove --workspace w2"]
            live = post_grade.live_refs(repo)
            post_grade.save_snapshot(out_dir, calls, self.SPEC, live)

            self.assertEqual((out_dir / "calls.log").read_text().splitlines(), calls)
            snapshot = json.loads((out_dir / "git_refs.json").read_text())
            self.assertEqual(sorted(snapshot), ["feat/gone", "feat/new", "feat/old"])
            self.assertIsNone(snapshot["feat/gone"]["after"])
            self.assertEqual(snapshot["feat/old"]["before"], snapshot["feat/old"]["after"])

            verdicts = lambda refs: [(r["text"], r["passed"]) for r in
                                     post_grade.regex_checks(self.SPEC, "", calls, repo, refs)]
            from_snapshot = verdicts(post_grade.snapshot_refs(snapshot))
            self.assertEqual(from_snapshot, verdicts(live))
            self.assertEqual([p for _, p in from_snapshot], [True, True, False, False])

    def test_snapshot_of_a_case_without_git_checks_is_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            post_grade.save_snapshot(out_dir, [], {"output_matches": ["x"]}, post_grade.snapshot_refs({}))
            self.assertEqual((out_dir / "calls.log").read_text(), "")
            self.assertEqual(json.loads((out_dir / "git_refs.json").read_text()), {})


class CacheSkewTest(unittest.TestCase):
    def skew(self, arms) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            return tokens.build(make_workspace(Path(tmp), arms), None)["cache_skew"]

    def test_clean_run_has_no_skew(self):
        self.assertEqual(self.skew({"with": [(12_100, 1)] * 3, "without": [(12_000, 1)] * 3}), {})

    def test_with_skill_arm_warmer(self):
        self.assertEqual(self.skew({"with": [(14_000, 1)] * 3, "without": [(12_000, 1)] * 3}),
                         {"no-trigger": 2000})

    def test_without_skill_arm_warmer(self):
        self.assertEqual(self.skew({"with": [(12_000, 1)] * 3, "without": [(14_000, 1)] * 3}),
                         {"no-trigger": -2000})

    def test_extra_requests_are_not_mistaken_for_warmth(self):
        # Two of three without-skill runs made an extra request, so they read the context twice.
        arms = {"with": [(12_000, 1)] * 3, "without": [(12_000, 1), (24_000, 2), (24_000, 2)]}
        self.assertEqual(self.skew(arms), {})

    def report(self, arms) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            return tokens.build(make_workspace(Path(tmp), arms), None)

    # 5 requests on a clean cache: the with-skill prompt is 248 tokens longer (its listing), which
    # it writes once and reads on the 4 later requests: +992 read, +248 write.
    CLEAN_5 = {"with": [(12_992, 5, 5248)] * 3, "without": [(12_000, 5, 5000)] * 3}

    def test_listing_read_on_later_requests_is_not_skew(self):
        self.assertEqual(self.skew(self.CLEAN_5), {})

    def test_skew_on_top_of_the_listing_is_flagged(self):
        # The same case with 2,000 more tokens of the with-skill prompt already cached: read, not written.
        arms = {"with": [(14_992, 5, 3248)] * 3, "without": self.CLEAN_5["without"]}
        self.assertEqual(self.skew(arms), {"no-trigger": 2000})

    def test_runs_without_a_request_count_are_left_out(self):
        # One with-skill run had no transcript, so no count: its plain read gap (+992) isn't skew.
        arms = {"with": self.CLEAN_5["with"] + [(12_992, None, 5248)], "without": self.CLEAN_5["without"]}
        self.assertEqual(self.skew(arms), {})

    def test_counts_in_only_one_arm_are_unchecked(self):
        report = self.report({"with": [(12_992, 5, 5248)], "without": [(12_000, None, 5000)] * 3})
        self.assertEqual(report["cache_skew"], {})
        self.assertEqual(report["cache_unchecked"], ["no-trigger"])

    def test_different_request_counts_are_listed_as_unchecked(self):
        report = self.report({"with": [(30_000, 2)], "without": [(48_000, 3)]})
        self.assertEqual(report["cache_skew"], {})
        self.assertEqual(report["cache_unchecked"], ["no-trigger"])

    def test_falls_back_to_all_runs_without_request_counts(self):
        self.assertEqual(self.skew({"with": [(14_000, None)] * 3, "without": [(12_000, None)] * 3}),
                         {"no-trigger": 2000})


class VersionTest(unittest.TestCase):
    REPORT = {"model": "m", "agent_cli_version": "2.1.332 (Claude Code)", "ase_version": "0.14.0",
              "date": "2026-11-29"}

    def warnings(self, **now) -> list[str]:
        return tokens.compare(self.REPORT, {**self.REPORT, **now})["warnings"]

    def test_same_versions_no_warning(self):
        self.assertEqual(self.warnings(date="2026-12-20"), [])

    def test_cli_change_is_flagged(self):
        self.assertEqual(self.warnings(agent_cli_version="2.2.0 (Claude Code)"), [
            "comparison crosses versions: CLI 2.1.332 (Claude Code) (baseline, 2026-11-29) -> 2.2.0 (Claude Code) (now)"])

    def test_ase_change_is_flagged(self):
        [warning] = self.warnings(ase_version="0.15.0")
        self.assertIn("crosses versions: ase 0.14.0", warning)

    def test_model_and_cli_change_give_two_warnings(self):
        self.assertEqual(len(self.warnings(model="other", agent_cli_version="x")), 2)


class RunDateTest(unittest.TestCase):
    def test_date_from_progress_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = make_workspace(Path(tmp), {"with": [(12_000, 1)], "without": [(12_000, 1)]})
            (workspace / "iteration-1" / "progress.jsonl").write_text(
                "not json\n" + json.dumps({"event": "suite_started", "ts": "2026-11-29T21:43:39+00:00"}) + "\n",
                encoding="utf-8")
            self.assertEqual(tokens.build(workspace, None)["date"], "2026-11-29")

    def test_falls_back_to_evals_meta_mtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = make_workspace(Path(tmp), {"with": [(12_000, 1)], "without": [(12_000, 1)]})
            meta = workspace / "iteration-1" / "evals_meta.json"
            os.utime(meta, (1_764_000_000, 1_764_000_000))  # 2025-11-24 UTC
            self.assertEqual(tokens.build(workspace, None)["date"], "2025-11-24")


class SaveRefusalTest(unittest.TestCase):
    def run_tokens(self, workspace: Path, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(HERE / "tokens.py"), str(workspace), *args],
                              capture_output=True, text=True, check=False)

    def test_skewed_run_is_not_saved_without_force(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = make_workspace(Path(tmp), {"with": [(14_000, 1)] * 3, "without": [(12_000, 1)] * 3})
            out = Path(tmp) / "tokens.json"
            proc = self.run_tokens(workspace, "--save", str(out))
            self.assertEqual(proc.returncode, 1)
            self.assertFalse(out.exists())
            self.assertIn("cache warmth skew", proc.stdout)
            self.assertIn("not saved", proc.stderr)

            proc = self.run_tokens(workspace, "--save", str(out), "--force")
            self.assertEqual(proc.returncode, 0)
            self.assertEqual(json.loads(out.read_text())["cache_skew"], {"no-trigger": 2000})

    def test_unchecked_case_is_reported_but_saved(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = make_workspace(Path(tmp), {"with": [(30_000, 2)], "without": [(48_000, 3)]})
            out = Path(tmp) / "tokens.json"
            proc = self.run_tokens(workspace, "--save", str(out))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("not checked for cache skew", proc.stdout)
            self.assertTrue(out.exists())

    def test_clean_run_is_saved(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = make_workspace(Path(tmp), {"with": [(12_000, 1)] * 3, "without": [(12_000, 1)] * 3})
            out = Path(tmp) / "tokens.json"
            proc = self.run_tokens(workspace, "--save", str(out))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue(out.exists())


if __name__ == "__main__":
    unittest.main()
