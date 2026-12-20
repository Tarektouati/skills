"""Unit tests for the offline trigger tier (.evals/triggers.py). No model calls: every repo is a
small fixture in a temp dir.

    python -m unittest discover -s .evals -p 'test_*.py'    (made eval-test)
"""
from __future__ import annotations

import importlib.util
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("triggers", HERE / "triggers.py")
triggers = importlib.util.module_from_spec(spec)
spec.loader.exec_module(triggers)


def make_skill(root: Path, name: str, description: str, user_invoked: bool = False, suite: dict | None = None):
    d = root / name
    (d / "evals").mkdir(parents=True)
    extra = "disable-model-invocation: true\n" if user_invoked else ""
    (d / "SKILL.md").write_text(f'---\nname: {name}\ndescription: "{description}"\n{extra}---\n\n# {name}\n',
                                encoding="utf-8")
    if suite is not None:
        (d / "evals" / "triggers.json").write_text(json.dumps(suite), encoding="utf-8")


GARDEN = "Water, prune and repot garden plants. Use when the user asks about watering or pruning plants."
KITCHEN = "Plan meals and write recipes for dinner. Not for watering plants or garden chores."


class StemTest(unittest.TestCase):
    def test_suffixes_meet_their_root(self):
        for a, b in [("digging", "dig"), ("merged", "merge"), ("caching", "cache"), ("worktrees", "worktree"),
                     ("queries", "query"), ("searches", "search"), ("panes", "pane")]:
            self.assertEqual(triggers.stem(a), triggers.stem(b), (a, b))

    def test_short_and_double_s_words_are_kept(self):
        self.assertEqual(triggers.stem("pass"), "pass")
        self.assertEqual(triggers.stem("only"), "only")

    def test_tokenize_drops_stopwords_but_keeps_why_and_how(self):
        self.assertEqual(triggers.tokenize("Why does the cache, and how?"), ["why", "cach", "how"])

    def test_apostrophes_join_the_word(self):
        self.assertEqual(triggers.tokenize("Don't stop at the surface"), ["stop", "surfac"])


class CorpusTest(unittest.TestCase):
    def test_not_for_clause_is_cut(self):
        self.assertEqual(triggers.routed_text(KITCHEN), "Plan meals and write recipes for dinner. ")

    def test_only_auto_invoked_skills_are_in_the_corpus(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_skill(root, "garden", GARDEN)
            make_skill(root, "manual", "Water plants by hand.", user_invoked=True)
            self.assertEqual(list(triggers.auto_invoked(root)), ["garden"])

    def test_prompt_ranks_its_skill_first(self):
        corpus = triggers.Corpus({"garden": GARDEN, "kitchen": KITCHEN})
        scores = corpus.score("how often should I water my plants")
        self.assertGreater(scores["garden"], scores["kitchen"])
        # "watering plants" only appears in kitchen's Not-for clause, so kitchen gets nothing.
        self.assertEqual(scores["kitchen"], 0.0)
        self.assertEqual(corpus.score("what is 17 * 23")["garden"], 0.0)


class VerdictTest(unittest.TestCase):
    FLOORS = {"garden": 0.2, "kitchen": 0.2}

    def test_positive(self):
        self.assertEqual(triggers.verdict("positive", "garden", {"garden": 0.5, "kitchen": 0.1}, self.FLOORS),
                         (True, ""))
        self.assertFalse(triggers.verdict("positive", "garden", {"garden": 0.1, "kitchen": 0.0}, self.FLOORS)[0])
        passed, reason = triggers.verdict("positive", "garden", {"garden": 0.3, "kitchen": 0.4}, self.FLOORS)
        self.assertFalse(passed)
        self.assertIn("ranks below kitchen", reason)

    def test_negative_must_stay_under_every_floor(self):
        self.assertTrue(triggers.verdict("negative", "garden", {"garden": 0.1, "kitchen": 0.1}, self.FLOORS)[0])
        passed, reason = triggers.verdict("negative", "garden", {"garden": 0.1, "kitchen": 0.3}, self.FLOORS)
        self.assertFalse(passed)
        self.assertIn("kitchen", reason)


class SuiteTest(unittest.TestCase):
    def run_suite(self, garden_suite: dict) -> tuple[int, str, list[dict]]:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_skill(root, "garden", GARDEN, suite=garden_suite)
            make_skill(root, "kitchen", KITCHEN, suite={"floor": 0.2, "positive": [], "negative": []})
            out = io.StringIO()
            with redirect_stdout(out):
                code = triggers.main(["--root", str(root)])
            rows, _ = triggers.evaluate(root)
            return code, out.getvalue(), rows

    def suite(self, **extra_negative) -> dict:
        return {"floor": 0.2, "positive": [{"prompt": "prune my garden plants", "id": "p1"}],
                "negative": [{"prompt": "what is 17 * 23", "id": "n1", "why": "math"},
                             {"prompt": "water the plants", "why": "near miss", **extra_negative}]}

    def test_failing_negative_fails_the_run(self):
        code, out, rows = self.run_suite(self.suite())
        self.assertEqual(code, 1)
        self.assertEqual([r["status"] for r in rows], ["pass", "pass", "FAIL"])
        self.assertIn("1 FAIL", out)

    def test_known_gap_is_shown_but_does_not_fail(self):
        code, out, rows = self.run_suite(self.suite(known_gap="same vocabulary"))
        self.assertEqual(code, 0)
        self.assertEqual(rows[-1]["status"], "gap")
        self.assertIn("same vocabulary", rows[-1]["reason"])

    def test_known_gap_that_passes_fails_the_run(self):
        suite = self.suite()
        suite["negative"][0]["known_gap"] = "was a gap"
        code, _, rows = self.run_suite(suite)
        self.assertEqual(code, 1)
        self.assertEqual(rows[1]["status"], "GAP PASSES")


class MissingSuiteTest(unittest.TestCase):
    def test_auto_invoked_skill_without_a_suite_fails_the_run(self):
        suite = {"floor": 0.2, "positive": [{"prompt": "prune my garden plants"}], "negative": []}
        for garden_suite, missing in ((suite, ["kitchen"]), (None, ["garden", "kitchen"])):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                make_skill(root, "garden", GARDEN, suite=garden_suite)
                make_skill(root, "kitchen", KITCHEN)
                make_skill(root, "manual", "Water plants by hand.", user_invoked=True)  # needs no suite
                err = io.StringIO()
                with redirect_stdout(io.StringIO()), redirect_stderr(err):
                    self.assertEqual(triggers.main(["--root", str(root)]), 1)
                self.assertEqual(err.getvalue().splitlines(), [
                    f"triggers: {s} is auto-invoked but has no {s}/evals/triggers.json" for s in missing])


class CalibrateTest(unittest.TestCase):
    def row(self, kind, garden, id_="x", status="pass", skill="garden"):
        return {"skill": skill, "kind": kind, "id": id_, "scores": {"garden": garden}, "status": status}

    def test_midpoint_of_seed_cases_only(self):
        rows = [self.row("positive", 0.40), self.row("positive", 0.20),
                self.row("negative", 0.06), self.row("negative", 0.02, skill="kitchen"),
                self.row("negative", 0.90, id_=None),            # grown, not a seed
                self.row("negative", 0.50, status="gap")]        # known gap
        result = triggers.calibrate(rows, "garden")
        self.assertEqual(result["floor"], 0.13)
        self.assertFalse(result["overlap"])

    def test_overlap_is_reported(self):
        result = triggers.calibrate([self.row("positive", 0.1), self.row("negative", 0.3)], "garden")
        self.assertTrue(result["overlap"])


def make_results(workspace: Path, runs: dict[str, tuple[bool, list[bool]]]) -> None:
    """An ase workspace: runs maps eval id to (should_trigger, the hook's passed flag per with-skill run)."""
    it = workspace / "iteration-1"
    it.mkdir(parents=True)
    (it / "evals_meta.json").write_text(json.dumps(
        {"evals": [{"id": i, "should_trigger": st} for i, (st, _) in runs.items()]}), encoding="utf-8")
    for eval_id, (st, passes) in runs.items():
        for n, passed in enumerate(passes, 1):
            run = it / f"eval-{eval_id}" / "claude-code" / "with_skill" / f"run-{n}"
            (run / "outputs").mkdir(parents=True)
            (run / "run_meta.json").write_text(json.dumps({"eval_id": eval_id}), encoding="utf-8")
            hook = [{"text": f"skill {'fired' if st else 'did not fire'} (should_trigger={str(st).lower()})",
                     "passed": passed, "evidence": "x"}]
            (run / "outputs" / "post_grade_hooks.json").write_text(json.dumps([{"stdout": json.dumps(hook)}]),
                                                                    encoding="utf-8")


class VsLiveTest(unittest.TestCase):
    def test_majority_fired_flag_per_case(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "garden-workspace"
            # p1 fired in 2 of 3 runs; n1 (should not fire) fired in 2 of 3, so its check failed twice.
            make_results(ws, {"p1": (True, [True, True, False]), "n1": (False, [False, False, True])})
            self.assertEqual(triggers.live_fired(ws), {"p1": "yes", "n1": "yes"})

    def test_report_lists_disagreements(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_skill(root, "garden", GARDEN, suite={
                "floor": 0.2, "positive": [{"prompt": "prune my garden plants", "id": "p1"}],
                "negative": [{"prompt": "what is 17 * 23", "id": "n1", "why": "math"}]})
            make_skill(root, "kitchen", KITCHEN)
            make_results(root / ".evals" / "workspace" / "garden-workspace",
                         {"p1": (True, [True]), "n1": (False, [False])})
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(triggers.main(["--root", str(root), "--vs-live", "garden"]), 0)
            self.assertIn("agreement: 1/2", out.getvalue())
            self.assertRegex(out.getvalue(), r"n1 .* no +yes  DISAGREE")

    def test_no_results_is_not_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_skill(root, "garden", GARDEN, suite={"floor": 0.2, "positive": [], "negative": []})
            err = io.StringIO()
            with redirect_stderr(err):
                self.assertEqual(triggers.main(["--root", str(root), "--vs-live", "garden"]), 0)
            self.assertIn("run made eval garden", err.getvalue())


if __name__ == "__main__":
    unittest.main()
