"""Unit tests for the eval tooling: the post-grade hook's request count and tokens.py's
cache warmth guard. No model calls: every run is a small fixture in a temp dir.

    python3 -m unittest discover -s .evals -p 'test_*.py'    (made eval-test)
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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


def make_workspace(root: Path, arms: dict[str, list[tuple[int, int | None]]], case: str = "no-trigger") -> Path:
    """An ase workspace with one should_trigger=false case where the skill didn't fire.

    arms maps "with"/"without" to runs of (cache_read, requests); requests None means the
    run has no requests.json, like results from before the hook counted them."""
    workspace = root / "fixture-workspace"
    iteration = workspace / "iteration-1"
    write_json(iteration / "evals_meta.json",
               {"skill_name": "fixture", "evals": [{"id": case, "should_trigger": False}]})
    hook = [{"stdout": json.dumps([{"text": "skill did not fire (should_trigger=false)", "passed": True,
                                    "evidence": "no invocation"}])}]
    for arm, runs in arms.items():
        for i, (cache_read, requests) in enumerate(runs, 1):
            run = iteration / f"eval-{case}" / "claude-code" / f"{arm}_skill" / f"run-{i}"
            write_json(run / "timing.json", {"non_cached_input_tokens": 10, "cached_tokens": cache_read,
                                             "cache_creation_tokens": 1000, "output_tokens": 100,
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

    def test_listed_description_read_on_later_requests_is_not_skew(self):
        # 5 requests on a cold cache: the with-skill arm re-reads its ~158-token description 4 times.
        arms = {"with": [(12_632, 5)] * 3, "without": [(12_000, 5)] * 3}
        with mock.patch.object(tokens, "frontmatter", return_value=(158, True)):
            self.assertEqual(self.skew(arms), {})
        with mock.patch.object(tokens, "frontmatter", return_value=(158, False)):  # not listed: no allowance
            self.assertEqual(self.skew(arms), {"no-trigger": 632})

    def test_skew_beyond_the_description_is_still_flagged(self):
        arms = {"with": [(14_632, 5)] * 3, "without": [(12_000, 5)] * 3}
        with mock.patch.object(tokens, "frontmatter", return_value=(158, True)):
            self.assertEqual(self.skew(arms), {"no-trigger": 2000})

    def test_falls_back_to_all_runs_without_request_counts(self):
        self.assertEqual(self.skew({"with": [(14_000, None)] * 3, "without": [(12_000, None)] * 3}),
                         {"no-trigger": 2000})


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

    def test_clean_run_is_saved(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = make_workspace(Path(tmp), {"with": [(12_000, 1)] * 3, "without": [(12_000, 1)] * 3})
            out = Path(tmp) / "tokens.json"
            proc = self.run_tokens(workspace, "--save", str(out))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue(out.exists())


if __name__ == "__main__":
    unittest.main()
