"""Our machines or GitHub's. Run: python -I -m unittest discover -s tests"""
import contextlib
import io
import json
import re
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import pick_runner  # noqa: E402
from pick_runner import GITHUB, CantTell, pick  # noqa: E402

HEAVY = '["self-hosted","ng-heavy"]'


def machine(label, status="online", busy=False):
    """One of our machines, as GitHub lists it."""
    return {"name": f"mac-{label}", "status": status, "busy": busy,
            "labels": [{"name": n} for n in ("self-hosted", "macOS", "ARM64", label)]}


def answer(*machines, total=None):
    body = {"total_count": len(machines) if total is None else total, "runners": list(machines)}
    return contextlib.closing(io.BytesIO(json.dumps(body).encode()))


class Pick(unittest.TestCase):
    def test_online_goes_to_our_machine(self):
        self.assertEqual(pick(HEAVY, [machine("ng-heavy"), machine("ng-quick", "offline")])[0], HEAVY)

    def test_busy_waits_its_turn_there(self):
        choice, why = pick(HEAVY, [machine("ng-heavy", busy=True), machine("ng-heavy", "offline")])
        self.assertEqual(choice, HEAVY)
        self.assertIn("busy", why)

    def test_offline_goes_to_github(self):
        self.assertEqual(pick(HEAVY, [machine("ng-heavy", "offline")])[0], GITHUB)

    def test_only_a_machine_with_every_label_counts(self):
        # The place held back as ng-spare and the quick one are online, and neither takes a long job.
        self.assertEqual(pick(HEAVY, [machine("ng-spare"), machine("ng-quick"), machine("ng-heavy", "offline")])[0], GITHUB)
        with self.assertRaises(CantTell):
            pick(HEAVY, [machine("ng-spare")])

    def test_labels_as_github_reads_them(self):
        self.assertEqual(pick('"Self-Hosted"', [machine("ng-heavy")])[0], '"Self-Hosted"')
        for value in ("", "self-hosted", "[]", "[1]", '{"group": "ng-shared"}'):
            with self.subTest(value=value), self.assertRaises(CantTell):
                pick(value, [machine("ng-heavy")])


class Run(unittest.TestCase):
    """A whole run, with GitHub's answers in place of GitHub."""

    def run_it(self, *answers, token="token", runner=HEAVY):
        got, log = {}, io.StringIO()
        with mock.patch.object(pick_runner, "out", got.__setitem__), \
                mock.patch.object(pick_runner.urllib.request, "urlopen", side_effect=answers) as self.asked, \
                mock.patch.object(pick_runner.time, "sleep"), \
                mock.patch.dict(pick_runner.os.environ, {"RUNNER": runner, "RUNNER_STATUS_TOKEN": token}), \
                contextlib.redirect_stdout(log):
            pick_runner.main(["pick_runner.py", "navgurukul"])
        return got["runner"], log.getvalue()

    def refusal(self, code):
        return urllib.error.HTTPError("https://api.github.com", code, "no", {}, None)

    def test_online(self):
        self.assertEqual(self.run_it(answer(machine("ng-heavy"))), (HEAVY, mock.ANY))

    def test_reads_every_page(self):
        self.assertEqual(self.run_it(answer(machine("ng-quick"), total=2), answer(machine("ng-heavy"), total=2))[0], HEAVY)
        self.assertEqual(self.asked.call_count, 2)

    def test_no_key_goes_to_github_and_says_so(self):
        choice, log = self.run_it(token="")
        self.assertEqual((choice, self.asked.call_count), (GITHUB, 0))
        self.assertIn("::warning::", log)

    def test_as_the_workflows_start_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "output"
            r = subprocess.run([sys.executable, "-I", str(ROOT / "tools/pick_runner.py"), "navgurukul"], capture_output=True,
                               text=True, env={"RUNNER": HEAVY, "GITHUB_OUTPUT": str(output)})
            self.assertEqual((r.returncode, output.read_text(encoding="utf-8")), (0, f"runner={GITHUB}\n"), r.stderr)

    def test_an_expired_key_goes_to_github_and_says_so(self):
        for code in (401, 403, 404):
            with self.subTest(code=code):
                choice, log = self.run_it(self.refusal(code))
                self.assertEqual(choice, GITHUB)
                self.assertIn("may have expired", log)

    def test_a_failed_look_is_tried_once_more(self):
        self.assertEqual(self.run_it(self.refusal(502), answer(machine("ng-heavy")))[0], HEAVY)
        choice, log = self.run_it(self.refusal(502), TimeoutError("timed out"))
        self.assertEqual(choice, GITHUB)
        self.assertIn("::warning::", log)


class Workflows(unittest.TestCase):
    """The two workflows that can use our machines, as text: what the real job does when the pick gave no answer."""

    def each(self):
        """(the variable, the job that picks, the real job) of each workflow."""
        for name, variable, job in (("checks.yml", "TEST_RUNNER", "all"), ("secret-scan.yml", "HELPER_RUNNER", "gitleaks")):
            text = (ROOT / ".github/workflows" / name).read_text(encoding="utf-8")
            yield variable, *re.search(rf"\n  pick:\n(.*?\n)\n  {job}:\n(.*)", text, re.S).groups()

    def steps(self, job):
        return re.split(r"^      - ", job.split("    steps:\n", 1)[1], flags=re.M)[1:]

    def test_only_apps_with_our_machines_pick(self):
        for variable, picking, _ in self.each():
            self.assertIn(f"if: ${{{{ contains(vars.{variable}, 'self-hosted') }}}}\n", picking)
            self.assertIn(f"RUNNER: ${{{{ vars.{variable} }}}}\n", picking)

    def test_refused_by_github_goes_to_our_machine(self):
        # GitHub refused the pick, so it refuses the real job too: with no answer, the variable says where.
        for variable, picking, running in self.each():
            self.assertIn("continue-on-error: true\n    outputs:", picking)
            self.assertIn(f"needs.pick.outputs.runner || vars.{variable} || '{GITHUB}') }}}}\n", running)

    def test_stuck_or_broken_goes_to_github(self):
        # The first step has GitHub's as the answer, and every step after it ends before the job's own limit.
        for _, picking, _ in self.each():
            self.assertIn("runner: ${{ steps.pick.outputs.runner || steps.started.outputs.runner }}\n", picking)
            first, *later = self.steps(picking)
            self.assertIn(f"id: started\n        run: echo 'runner={GITHUB}' >> \"$GITHUB_OUTPUT\"", first)
            limits = [int(re.search(r"\n        timeout-minutes: (\d+)\n", step).group(1)) for step in later]
            self.assertTrue(all("\n        continue-on-error: true\n" in step for step in later))
            self.assertLess(sum(limits) + 1, int(re.search(r"\n    timeout-minutes: (\d+)\n", picking).group(1)))

    def test_cancelled_during_the_pick_fails(self):
        # Skipped would count as passed. It fails on a GitHub machine, since ours may be offline.
        for _, _, running in self.each():
            self.assertIn("    if: ${{ !cancelled() || needs.pick.result == 'cancelled' }}\n", running)
            self.assertIn("fromJSON(needs.pick.result == 'cancelled' && '\"ubuntu-slim\"' || ", running)
            first = self.steps(running)[0]
            self.assertIn("if: ${{ needs.pick.result == 'cancelled' }}\n", first)
            self.assertIn("exit 1", first)


if __name__ == "__main__":
    unittest.main()
