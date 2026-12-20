"""Unit tests for the structural lint (.evals/lint.py): one clean and one broken fixture per rule.
No model calls.

    python -m unittest discover -s .evals -p 'test_*.py'    (made eval-test)
"""
from __future__ import annotations

import importlib.util
import io
import json
import re
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("lint", HERE / "lint.py")
lint = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lint)


class Fixture:
    """A clean skill `demo` in a temp repo; tests break one thing at a time."""

    def __init__(self, root: Path):
        self.skill = root / "demo"
        (self.skill / "references").mkdir(parents=True)
        (self.skill / "evals" / "files").mkdir(parents=True)
        (self.skill / "references" / "guide.md").write_text("guide", encoding="utf-8")
        (self.skill / "evals" / "files" / "a.txt").write_text("a", encoding="utf-8")
        self.skill_md(name="demo", description="Do demo things.",
                      body="Read `references/guide.md` only for edge cases. See [the guide](references/guide.md).")
        self.write("README.md", "# demo\n")
        self.evals([{"id": "one", "prompt": "p", "files": ["files/a.txt"]}])
        self.checks({"one": {"output_matches": ["x"]}})

    def write(self, rel: str, text: str) -> None:
        (self.skill / rel).write_text(text, encoding="utf-8")

    def skill_md(self, name: str, description: str, body: str = "", extra: str = "") -> None:
        self.write("SKILL.md", f'---\nname: {name}\ndescription: "{description}"\n{extra}---\n\n{body}\n')

    def evals(self, cases: list[dict]) -> None:
        self.write("evals/evals.json", json.dumps({"skill_name": "demo", "evals": cases}))

    def checks(self, checks: dict) -> None:
        self.write("evals/checks.json", json.dumps(checks))


class LintTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.f = Fixture(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def failures(self, rule: str) -> list[str]:
        return lint.RULES[rule](self.f.skill)

    def test_clean_fixture_passes_every_rule(self):
        self.assertEqual(lint.lint(self.root), [])

    def test_frontmatter(self):
        self.f.skill_md(name="other", description="x" * 1025, body="`references/guide.md`")
        self.assertEqual(self.failures("frontmatter"), [
            "frontmatter name 'other' is not the folder name 'demo'",
            "description is 1025 characters (max 1024)"])
        self.f.skill_md(name="demo", description="", body="`references/guide.md`")
        self.assertEqual(self.failures("frontmatter"), ["frontmatter has no description"])

    def test_invocation_both_ways(self):
        self.f.skill_md("demo", "Do demo things. Invoke only via /demo.", "`references/guide.md`")
        self.assertIn("lacks disable-model-invocation", self.failures("invocation")[0])
        self.f.skill_md("demo", "Do demo things.", "`references/guide.md`", extra="disable-model-invocation: true\n")
        self.assertIn("neither description nor README", self.failures("invocation")[0])
        self.f.write("README.md", "Invoke only via `/demo`.\n")
        self.assertEqual(self.failures("invocation"), [])

    def test_links(self):
        self.f.skill_md("demo", "Do demo things.",
                        "Run `<skill>/scripts/run.sh`. See [x](docs/x.md#top), [web](https://e.com), [here](#top).")
        self.f.write("README.md", "`references/gone.md`\n")
        self.assertEqual(self.failures("links"), [
            "SKILL.md: link target docs/x.md#top does not exist",
            "SKILL.md: scripts/run.sh does not exist",
            "README.md: references/gone.md does not exist",
            "references/guide.md is never named in SKILL.md"])

    def test_evals_parity_and_empty_checks(self):
        self.f.evals([{"id": "one", "prompt": "p"}, {"id": "two", "prompt": "p"}])
        self.f.checks({"one": {}, "stale": {"output_matches": ["x"]}})
        self.assertEqual(self.failures("evals"), [
            "case two has no entry in checks.json",
            "checks.json key stale is not a case in evals.json",
            "checks.json entry one is empty"])

    def test_checks_the_hook_would_skip_or_misread(self):
        self.f.checks({"one": {"output_match": ["x"], "output_matches": [], "output_max_matches": {},
                               "calls_match": "herdr", "output_max_lines": 0}})
        self.assertEqual(self.failures("evals"), [
            "checks.json entry one: unknown check output_match",
            "checks.json entry one: output_matches is empty",
            "checks.json entry one: output_max_matches is empty",
            "checks.json entry one: calls_match is not a list"])
        self.f.checks({"one": ["x"]})
        self.assertEqual(self.failures("evals"), ["checks.json entry one is not an object"])

    def test_known_checks_are_the_ones_the_hook_reads(self):
        hook = (HERE / "hooks" / "post_grade.py").read_text(encoding="utf-8")
        read = set(re.findall(r'spec\.get\("(\w+)"', hook)) | set(re.findall(r'"(\w+)" in spec', hook))
        self.assertEqual(set(lint.CHECK_TYPES), read)

    def test_triggers_ids_exist(self):
        self.f.write("evals/triggers.json", json.dumps(
            {"floor": 0.1, "positive": [{"prompt": "p", "id": "one"}], "negative": [{"prompt": "n", "id": "gone"}]}))
        self.assertEqual(self.failures("evals"), ["triggers.json negative id gone is not a case in evals.json"])

    def test_fixtures(self):
        self.f.evals([{"id": "one", "prompt": "p", "files": ["files/a.txt", "files/.stubs/setup.sh"]}])
        self.assertEqual(self.failures("fixtures"), ["case one: fixture files/.stubs/setup.sh does not exist under evals/"])

    def test_regexes_compile(self):
        self.f.checks({"one": {"output_matches": ["ok", "x|(?i)y"], "output_max_matches": {"(": 1},
                               "count_matches": [{"number": "(\\d+) items", "count": "["}]}})
        failures = self.failures("regexes")
        self.assertEqual([f.split(" doesn't")[0] for f in failures], [
            "one: output_matches /x|(?i)y/", "one: output_max_matches /(/", "one: count_matches /[/"])

    def test_regexes_leave_wrong_types_to_the_evals_rule(self):
        self.f.checks({"one": {"output_matches": 5, "output_max_matches": None, "count_matches": ["x"]}})
        self.assertEqual(self.failures("regexes"), [])

    def test_main_prints_every_failure_and_exits_1(self):
        self.f.checks({})
        self.f.skill_md("other", "Do demo things.", "`references/guide.md`")
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(lint.main(["--root", str(self.root)]), 1)
        self.assertEqual(out.getvalue().splitlines(), [
            "demo: frontmatter: frontmatter name 'other' is not the folder name 'demo'",
            "demo: evals: case one has no entry in checks.json"])
        self.assertIn("2 failure(s)", err.getvalue())


if __name__ == "__main__":
    unittest.main()
