"""Tests of the ship-issues scripts against a fake herdr and a fake gh. No model calls, no network.

    python -m unittest discover -s .evals -p 'test_*.py'    (made eval-test)

The fake answers from a scenario: {"<leading words of the call>": [answer, answer, ...]}. Each call
takes the next answer of the longest matching key, and the last one repeats. An answer is the text
to print, [text, exit code], or [text, exit code, "stderr"] to print it there.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "ship-issues" / "scripts"
SHA, OTHER = "a" * 40, "b" * 40

FAKE = '''#!/usr/bin/env python3
import json, os, sys
root = os.environ["FAKE_ROOT"]
call = " ".join([os.path.basename(sys.argv[0])] + sys.argv[1:])
with open(root + "/calls.log", "a") as f:
    f.write(call.replace("\\n", " ") + "\\n")
state = root + "/state.json"
scenario = json.load(open(state))
keys = [k for k in scenario if call == k or call.startswith(k + " ")]
if keys:
    key = max(keys, key=len)
    answers = scenario[key]
    answer = answers.pop(0) if len(answers) > 1 else answers[0]
    json.dump(scenario, open(state, "w"))
    text, code, *err = answer if isinstance(answer, list) else (answer, 0)
    print(text, file=sys.stderr if err else sys.stdout)
    sys.exit(code)
print("{}")
'''


def agent(status: str) -> str:
    return json.dumps({"result": {"agent": {"agent_status": status}}})


def checks(*buckets: str) -> list:
    rows = [{"name": f"job{i}", "bucket": b, "link": f"https://github.com/o/r/actions/runs/7/job/{i}"}
            for i, b in enumerate(buckets)]
    return [json.dumps(rows), 0 if set(buckets) <= {"pass", "skipping"} else 1]


class ScriptTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "bin").mkdir()
        for tool in ("herdr", "gh"):
            path = self.root / "bin" / tool
            path.write_text(FAKE, encoding="utf-8")
            path.chmod(0o755)
        self.prompt = self.root / "prompt.md"
        self.prompt.write_text("Build it now.", encoding="utf-8")

    def environment(self, scenario: dict) -> dict:
        (self.root / "state.json").write_text(json.dumps(scenario), encoding="utf-8")
        return {**os.environ, "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}", "FAKE_ROOT": str(self.root),
                "SHIP_POLL": "0", "HERDR_ENV": "1"}

    def run_script(self, name: str, *args, scenario: dict) -> subprocess.CompletedProcess:
        return subprocess.run([str(SCRIPTS / name), *map(str, args)], env=self.environment(scenario),
                              capture_output=True, text=True, timeout=60)

    def calls(self, prefix: str) -> list[str]:
        log = self.root / "calls.log"
        lines = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
        return [line for line in lines if line.startswith(prefix)]


class AgentTest(ScriptTest):
    MENU = "Would you like to proceed?\n 1. Yes, and use auto mode\n 2. Yes, manually approve edits"
    GONE = [json.dumps({"error": {"code": "agent_not_found", "message": "agent target a not found"}}), 1, "stderr"]

    def test_wait_returns_when_blocked(self):
        r = self.run_script("agent.sh", "wait", "a", scenario={
            "herdr agent get": [agent("working"), agent("blocked")], "herdr agent read": [self.MENU]})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("status: blocked", r.stdout)
        self.assertIn("Would you like to proceed", r.stdout)

    def test_wait_is_not_fooled_by_background_shells(self):
        r = self.run_script("agent.sh", "wait", "a", scenario={
            "herdr agent get": [agent("done")],
            "herdr agent read": ["waiting\n2 shells", "waiting\n1 shell", "all finished"]})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("all finished", r.stdout)
        # Two reads with shells, three quiet ones, one to print.
        self.assertEqual(len(self.calls("herdr agent read")), 6)

    def test_wait_times_out_on_an_unknown_agent(self):
        r = self.run_script("agent.sh", "wait", "a", "--timeout", "0", scenario={"herdr agent get": ["{}"]})
        self.assertEqual(r.returncode, 3)
        self.assertIn("unknown", r.stdout)

    def test_wait_reports_blocked_on_a_blank_screen(self):
        r = self.run_script("agent.sh", "wait", "a", scenario={
            "herdr agent get": [agent("blocked")], "herdr agent read": ["\n\n"]})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("status: blocked", r.stdout)

    def test_wait_stops_when_the_agent_is_gone(self):
        r = self.run_script("agent.sh", "wait", "a", "--timeout", "5", scenario={"herdr agent get": [self.GONE]})
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertIn("gone: a", r.stdout)
        self.assertEqual(len(self.calls("herdr agent get")), 3)

    def test_wait_goes_on_when_the_agent_comes_back(self):
        r = self.run_script("agent.sh", "wait", "a", scenario={
            "herdr agent get": [self.GONE, self.GONE, agent("unknown"), self.GONE, self.GONE, agent("blocked")],
            "herdr agent read": [self.MENU]})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("status: blocked", r.stdout)

    def test_wait_takes_unreadable_output_as_unknown(self):
        r = self.run_script("agent.sh", "wait", "a", "--timeout", "0", scenario={"herdr agent get": ["not json"]})
        self.assertEqual(r.returncode, 3)
        self.assertIn("unknown", r.stdout)

    def test_approve_says_why_when_the_screen_cannot_be_read(self):
        r = self.run_script("agent.sh", "approve", "a", self.prompt, scenario={"herdr agent read": [["", 1]]})
        self.assertEqual(r.returncode, 1)
        self.assertIn("no plan menu", r.stderr)
        self.assertEqual(self.calls("herdr agent send-keys") + self.calls("herdr agent prompt"), [])

    def test_approve_needs_the_menu(self):
        r = self.run_script("agent.sh", "approve", "a", self.prompt, scenario={"herdr agent read": ["just text"]})
        self.assertEqual(r.returncode, 1)
        self.assertIn("no plan menu", r.stderr)
        self.assertEqual(self.calls("herdr agent send-keys") + self.calls("herdr agent prompt"), [])

    def test_approve_refuses_another_first_option(self):
        r = self.run_script("agent.sh", "approve", "a", self.prompt, scenario={
            "herdr agent read": ["Would you like to proceed?\n 1. Yes, and bypass permissions"]})
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.calls("herdr agent send-keys"), [])

    def test_approve_sends_the_go_ahead_after_the_menu_closed(self):
        r = self.run_script("agent.sh", "approve", "a", self.prompt, scenario={
            "herdr agent read": [self.MENU, self.MENU, "building"]})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.calls("herdr agent send-keys"), ["herdr agent send-keys a 1"])
        self.assertEqual(self.calls("herdr agent prompt"), ["herdr agent prompt a Build it now."])

    def test_plan_switches_the_mode_first(self):
        r = self.run_script("agent.sh", "plan", "a", self.prompt, scenario={
            "herdr agent get": [agent("idle"), agent("working")],
            "herdr agent read": ["auto mode on", "plan mode on"]})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.calls("herdr agent send-keys"), ["herdr agent send-keys a shift+tab"])
        self.assertEqual(len(self.calls("herdr agent prompt")), 1)

    def test_plan_says_the_mode_may_have_changed(self):
        # The footer isn't visible, so nothing tells which mode the keys led to.
        r = self.run_script("agent.sh", "plan", "a", self.prompt, scenario={
            "herdr agent get": [agent("idle")], "herdr agent read": ["my status line"]})
        self.assertEqual(r.returncode, 1)
        self.assertIn("may have changed", r.stderr)
        self.assertEqual(len(self.calls("herdr agent send-keys")), 5)
        self.assertEqual(self.calls("herdr agent prompt"), [])

    def test_plan_stops_back_in_the_first_mode(self):
        r = self.run_script("agent.sh", "plan", "a", self.prompt, scenario={
            "herdr agent get": [agent("idle")],
            "herdr agent read": ["auto mode on", "manual mode on", "accept edits on", "auto mode on"]})
        self.assertEqual(r.returncode, 1)
        self.assertIn("back in the mode it started in", r.stderr)
        self.assertEqual(len(self.calls("herdr agent send-keys")), 3)
        self.assertEqual(self.calls("herdr agent prompt"), [])

    def test_plan_is_not_stopped_by_a_warning_after_the_prompt(self):
        r = self.run_script("agent.sh", "plan", "a", self.prompt, scenario={
            "herdr agent get": [agent("idle"), agent("working")], "herdr agent read": ["plan mode on"],
            "herdr agent prompt": ["warning: old client\n{}"]})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("planning: a", r.stdout)

    def test_plan_leaves_a_busy_agent_alone(self):
        r = self.run_script("agent.sh", "plan", "a", self.prompt, scenario={"herdr agent get": [agent("working")]})
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.calls("herdr agent send-keys") + self.calls("herdr agent prompt"), [])


class ReviewTest(ScriptTest):
    TRUST = "Do you trust the contents of this directory?\n[a] Trust this workspace"
    READY = "Plan, search, build anything\nPlan (shift+tab to cycle)"
    SPLIT = json.dumps({"result": {"pane": {"pane_id": "w1:p2"}}})

    def review(self, **extra) -> subprocess.CompletedProcess:
        scenario = {"herdr pane split": [self.SPLIT], "herdr agent read": [self.TRUST, self.TRUST, self.READY],
                    "herdr agent get": [agent("working")], **extra}
        return self.run_script("review.sh", "w1:p1", self.root, "review-1", self.prompt, scenario=scenario)

    def test_trusts_then_sends(self):
        r = self.review()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.calls("herdr agent send-keys"), ["herdr agent send-keys review-1 a"])
        self.assertEqual(len(self.calls("herdr agent prompt")), 1)
        self.assertIn("--kind cursor --pane w1:p2 -- --plan", self.calls("herdr agent start")[0])

    def test_retries_a_busy_pane(self):
        r = self.review(**{"herdr agent start": [["agent_pane_busy", 1], "{}"]})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.calls("herdr agent start")), 2)

    def test_a_start_blocked_by_the_trust_prompt_goes_on(self):
        error = json.dumps({"error": {"code": "agent_not_ready", "message": "agent is blocked"}})
        r = self.review(**{"herdr agent start": [[error, 1, "stderr"]]})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.calls("herdr agent start")), 1)
        self.assertEqual(self.calls("herdr agent send-keys"), ["herdr agent send-keys review-1 a"])
        self.assertEqual(len(self.calls("herdr agent prompt")), 1)

    def test_another_start_error_sends_nothing(self):
        r = self.review(**{"herdr agent start": [["agent_name_taken", 1, "stderr"]]})
        self.assertEqual(r.returncode, 1)
        self.assertIn("could not start", r.stderr)
        self.assertEqual(self.calls("herdr agent send-keys") + self.calls("herdr agent prompt"), [])

    def test_not_ready_sends_nothing(self):
        r = self.review(**{"herdr agent read": [self.TRUST]})
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.calls("herdr agent prompt"), [])
        self.assertEqual(len(self.calls("herdr agent send-keys")), 1)

    def test_fails_when_the_prompt_stays_unsent(self):
        r = self.review(**{"herdr agent get": [agent("idle")]})
        self.assertEqual(r.returncode, 1)
        self.assertIn("did not start", r.stderr)
        self.assertEqual(self.calls("herdr agent send-keys")[-1], "herdr agent send-keys review-1 enter")
        self.assertEqual(len(self.calls("herdr agent prompt")), 1)


class CiWatchTest(ScriptTest):
    def watch(self, *args, prs=(f"5={SHA}",), **scenario) -> subprocess.CompletedProcess:
        base = {"gh pr view": [SHA]}
        return self.run_script("ci-watch.sh", "--repo", "o/r", *args, *prs, scenario={**base, **scenario})

    def test_marks_ready_only_after_every_pr_passed(self):
        r = self.watch("--ready", prs=(f"5={SHA}", f"6={SHA}"), **{
            "gh pr checks 5": [checks("pass", "skipping")],
            "gh pr checks 6": [checks("pending", "pass"), checks("pass", "pass")]})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.calls("gh pr ready")), 2)
        log = (self.root / "calls.log").read_text(encoding="utf-8")
        self.assertGreater(log.index("gh pr ready"), log.rindex("gh pr checks"))

    def test_without_ready_changes_nothing(self):
        r = self.watch(**{"gh pr checks": [checks("pass")]})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.calls("gh pr ready"), [])

    def test_waits_for_jobs_that_appear_late(self):
        r = self.watch(**{"gh pr checks": [checks("pass"), checks("pass", "pending"), checks("pass", "fail")]})
        self.assertEqual(r.returncode, 1)
        self.assertIn("failed: job1", r.stdout)

    def test_a_failure_stops(self):
        r = self.watch("--ready", "--retries", "3", prs=(f"5={SHA}", f"6={SHA}"), **{
            "gh pr checks 5": [checks("fail", "cancel")], "gh pr checks 6": [checks("pass")]})
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.calls("gh run rerun") + self.calls("gh pr ready"), [])

    def test_reruns_a_job_that_never_got_a_machine(self):
        r = self.watch("--ready", "--retries", "2", **{
            "gh pr checks": [checks("pass", "cancel")] * 2 + [checks("pass", "pending"), checks("pass", "pass")],
            "gh api": ["0"]})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.calls("gh run rerun"), ["gh run rerun 7 --repo o/r --failed"])
        self.assertEqual(len(self.calls("gh pr ready")), 1)

    def test_reruns_are_capped(self):
        r = self.watch("--retries", "2", **{"gh pr checks": [checks("cancel")], "gh api": ["0"]})
        self.assertEqual(r.returncode, 1)
        self.assertEqual(len(self.calls("gh run rerun")), 2)

    def test_a_job_cancelled_while_running_is_not_rerun(self):
        r = self.watch("--retries", "2", **{"gh pr checks": [checks("pass", "cancel")], "gh api": ["4"]})
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.calls("gh run rerun"), [])

    def test_a_changed_commit_stops(self):
        r = self.watch("--ready", **{"gh pr view": [OTHER], "gh pr checks": [checks("pass")]})
        self.assertEqual(r.returncode, 1)
        self.assertIn("changed", r.stdout)
        self.assertEqual(self.calls("gh pr ready"), [])

    def test_a_commit_pushed_at_the_end_is_not_marked_ready(self):
        r = self.watch("--ready", **{"gh pr view": [SHA, SHA, OTHER], "gh pr checks": [checks("pass")]})
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.calls("gh pr ready"), [])

    def test_no_checks_times_out(self):
        r = self.watch("--ready", "--timeout", "0", **{"gh pr checks": [["", 1]]})
        self.assertEqual(r.returncode, 3)
        self.assertEqual(self.calls("gh pr ready"), [])

    NONE = ["no checks reported on the 'fix/1' branch", 1, "stderr"]

    def test_a_pr_without_checks_stops_early(self):
        r = self.watch("--ready", "--timeout", "30", prs=(f"5={SHA}", f"6={SHA}"), **{
            "gh pr checks 5": [self.NONE], "gh pr checks 6": [checks("pass")]})
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("#5 no checks reported", r.stdout)
        self.assertIn("#6 passed", r.stdout)
        self.assertEqual(self.calls("gh pr ready"), [])

    def test_checks_may_appear_late(self):
        late = [self.NONE] * 7 + [checks("pending")] + [self.NONE] * 7 + [checks("pass")]
        r = self.watch("--timeout", "30", **{"gh pr checks": late})
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_other_gh_errors_are_not_missing_checks(self):
        r = self.watch("--timeout", "2", **{"gh pr checks": [["HTTP 502", 1, "stderr"]]})
        self.assertEqual(r.returncode, 3, r.stdout)
        self.assertGreater(len(self.calls("gh pr checks")), 8)

    def test_a_kill_ends_it(self):
        env = self.environment({"gh pr view": [SHA], "gh pr checks": [checks("pending")]})
        env["TMPDIR"] = str(self.root)
        p = subprocess.Popen([str(SCRIPTS / "ci-watch.sh"), "--repo", "o/r", "--ready", f"5={SHA}"], env=env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(p.kill)
        end = time.monotonic() + 20
        while not self.calls("gh pr checks") and time.monotonic() < end:
            time.sleep(0.05)
        p.send_signal(signal.SIGTERM)
        self.assertEqual(p.wait(timeout=20), 143)
        self.assertEqual(list(self.root.glob("ship-ci.*")), [])
        self.assertEqual(self.calls("gh pr ready"), [])

    def test_needs_a_full_commit_id(self):
        r = self.watch(prs=("5=abc1234",))
        self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main()
