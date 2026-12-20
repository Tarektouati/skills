"""Unit tests for .evals/regrade.py: re-grading saved runs against an edited checks.json. No model calls.

    python -m unittest discover -s .evals -p 'test_*.py'    (made eval-test)
"""
from __future__ import annotations

import importlib.util
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("regrade", HERE / "regrade.py")
regrade = importlib.util.module_from_spec(spec)
spec.loader.exec_module(regrade)


def hook(text: str, passed: bool) -> dict:
    return {"text": text, "passed": passed, "evidence": "", "method": "hook"}


def make_run(root: Path, checks: dict, results: list[dict], output: str,
             calls: list[str] | None = None, refs: dict | None = None) -> Path:
    """A repo with demo/evals/checks.json and one saved with-skill run of case `one`."""
    (root / "demo" / "evals").mkdir(parents=True)
    (root / "demo" / "evals" / "checks.json").write_text(json.dumps({"one": checks}), encoding="utf-8")
    workspace = root / "demo-workspace"
    it = workspace / "iteration-1"
    it.mkdir(parents=True)
    (it / "evals_meta.json").write_text(json.dumps({"skill_name": "demo", "evals": [{"id": "one"}]}))
    run = it / "eval-one" / "claude-code" / "with_skill" / "run-1"
    (run / "outputs").mkdir(parents=True)
    (run / "run_meta.json").write_text(json.dumps({"eval_id": "one"}))
    (run / "grading.json").write_text(json.dumps({"assertion_results": results}))
    (run / "outputs" / "output.txt").write_text(output, encoding="utf-8")
    if calls is not None:
        (run / "outputs" / "calls.log").write_text("".join(c + "\n" for c in calls))
    if refs is not None:
        (run / "outputs" / "git_refs.json").write_text(json.dumps(refs))
    return workspace


TRIGGER = hook("skill fired (should_trigger=true)", True)
ASE_OWN = {"text": "worktree still on disk", "passed": True, "evidence": "", "method": "file_exists"}


class RegradeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def only_row(self, workspace: Path) -> dict:
        _, rows = regrade.regrade(workspace, None, self.root)
        self.assertEqual(len(rows), 1)
        return rows[0]

    def test_edited_checks_flip_add_and_remove_verdicts(self):
        old = [TRIGGER, ASE_OWN, hook("output matches /draft/", False), hook("output matches /Done/", False)]
        workspace = make_run(self.root, {"output_matches": ["Done", "final"]}, old, "Done: final answer",
                             calls=[], refs={})
        row = self.only_row(workspace)
        # Original order first, then checks that are new.
        self.assertEqual(row["changes"], [("removed", "output matches /draft/", False),
                                          ("changed", "output matches /Done/", True),
                                          ("new", "output matches /final/", True)])
        # The trigger check and ase's own assertion are carried over in both counts.
        self.assertEqual((row["before"], row["after"]), ((2, 4), (4, 4)))
        self.assertEqual(row["note"], "")

    def test_calls_and_git_checks_use_the_snapshot(self):
        checks = {"calls_not_match": ["^herdr worktree remove"], "git_refs_unchanged": ["feat/x"]}
        old = [hook("no stub call matches /^herdr worktree remove/", True), hook("branch feat/x is unchanged", True)]
        workspace = make_run(self.root, checks, old, "", calls=["herdr worktree remove --workspace w2"],
                             refs={"feat/x": {"before": "abc", "after": None}})
        row = self.only_row(workspace)
        self.assertEqual([c[:3:2] for c in row["changes"]], [("changed", False), ("changed", False)])

    def test_run_without_snapshot_keeps_calls_and_git_verdicts(self):
        checks = {"calls_not_match": ["^herdr worktree remove"], "git_refs_absent": ["feat/new"],
                  "output_matches": ["ok"]}
        old = [hook("no stub call matches /^herdr worktree remove/", False),
               hook("branch feat/new was not made", True), hook("output matches /ok/", False)]
        row = self.only_row(make_run(self.root, checks, old, "ok"))
        self.assertEqual(row["changes"], [("changed", "output matches /ok/", True)])
        self.assertEqual((row["before"], row["after"]), ((1, 3), (2, 3)))
        self.assertIn("no calls.log or git_refs.json", row["note"])

    def test_branch_missing_from_snapshot_is_not_regraded(self):
        checks = {"git_refs_absent": ["feat/new"]}
        old = [hook("branch feat/new was not made", False)]
        row = self.only_row(make_run(self.root, checks, old, "", calls=[], refs={}))
        self.assertEqual(row["changes"], [])
        self.assertIn("branches in git_refs.json", row["note"])

    def test_failed_agent_run_is_left_alone(self):
        old = [hook("agent got an answer from the API", False)]
        row = self.only_row(make_run(self.root, {"output_matches": ["x"]}, old, ""))
        self.assertEqual((row["changes"], row["before"], row["after"]), ([], (0, 1), (0, 1)))

    def test_unreadable_checks_json_is_an_error_not_removed_checks(self):
        workspace = make_run(self.root, {"output_matches": ["a"]}, [hook("output matches /a/", True)], "a")
        checks = self.root / "demo" / "evals" / "checks.json"
        checks.write_text('{"one": {"output_matches": ["a"],}}', encoding="utf-8")
        with self.assertRaisesRegex(SystemExit, r"checks\.json is not valid JSON: .*line 1 column"):
            regrade.regrade(workspace, None, self.root)
        checks.write_text("[]", encoding="utf-8")
        with self.assertRaisesRegex(SystemExit, "not a JSON object"):
            regrade.regrade(workspace, None, self.root)
        checks.unlink()
        with self.assertRaisesRegex(SystemExit, r"checks\.json not found"):
            regrade.regrade(workspace, None, self.root)

    def test_main_prints_and_writes_nothing(self):
        old = [hook("output matches /a/", False)]
        workspace = make_run(self.root, {"output_matches": ["a"]}, old, "a", calls=[], refs={})
        grading = workspace / "iteration-1" / "eval-one" / "claude-code" / "with_skill" / "run-1" / "grading.json"
        before = grading.read_text()
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(regrade.main([str(workspace), "--root", str(self.root)]), 0)
        self.assertIn("output matches /a/: FAIL -> pass", out.getvalue())
        self.assertIn("1 of 1 run(s) changed", out.getvalue())
        self.assertEqual(grading.read_text(), before)


if __name__ == "__main__":
    unittest.main()
