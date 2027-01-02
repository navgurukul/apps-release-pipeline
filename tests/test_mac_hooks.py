"""The scripts that our Macs run before and after a job. Run: python -I -m unittest discover -s tests

They are taken out of machines/setup-mac.sh and run the way GitHub runs them, in a folder that stands in for the Mac's own.
Stand-ins for id, ps and df keep them away from this machine's real users and programs.
"""
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

SETUP = (Path(__file__).resolve().parent.parent / "machines" / "setup-mac.sh").read_text(encoding="utf-8")
AS_GITHUB = ["bash", "--noprofile", "--norc", "-e", "-o", "pipefail"]
ENDED = 4999999  # higher than any program's number on a Mac or on Linux, so it's never one that runs


def script(mark):
    """The script between <<'MARK' and MARK."""
    return re.search(rf"<<'{mark}'\n(.*?)^{mark}$", SETUP, re.S | re.M).group(1)


class Hooks(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.ours = self.root / "ng-runners"
        for name, mark in (("before-shared-job", "BEFORE"), ("after-shared-job", "AFTER"), ("after-job", "CLEAN")):
            text = script(mark).replace("/usr/local/ng-runners", str(self.ours)).replace("/Users", f"{self.root}/Users")
            self.write(self.ours / "bin" / f"{name}.sh", text)
        self.user("ghr-quick-1")
        self.lists()
        self.write(self.root / "stand-ins/df", "echo size; echo disk 500 400 100")

    def write(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text if text.startswith("#!") else f"#!/bin/bash\n{text}\n", encoding="utf-8")
        path.chmod(0o755)

    def user(self, name):
        self.write(self.root / "stand-ins/id", f'[ "$1" = -un ] && echo {name} || echo 499')
        self.lane = self.root / "Users" / name / "lane"
        self.checkout = self.lane / "runner/_work/app/app"
        for folder in (self.checkout, self.lane / "runner/_diag", self.lane / "tmp", self.lane / "kept/none"):
            folder.mkdir(parents=True, exist_ok=True)
        if not (self.lane / "home").is_symlink():
            (self.lane / "home").symlink_to(self.lane / "kept/none")

    def lists(self, *programs):
        """What ps shows: these programs, and nothing else of this user. The script's own parents end at once."""
        rows = "".join(f"echo {pid} 1; " for pid in programs)
        self.write(self.root / "stand-ins/ps", f'[ "$1" = -o ] && exit 0; {rows}true')

    def run_hook(self, name, *words, **values):
        env = {"PATH": f"{self.root}/stand-ins:{os.environ['PATH']}", **values}
        return subprocess.run([*AS_GITHUB, str(self.ours / "bin" / f"{name}.sh"), *words], env=env, text=True,
                              capture_output=True, timeout=60)

    def passes(self, *args, **values):
        ran = self.run_hook(*args, **values)
        self.assertEqual(ran.returncode, 0, ran.stdout + ran.stderr)
        return ran

    def test_nothing_left_running_fails_no_job(self):
        # The list always has the ps that made it, which has ended by the time the script gets to it.
        for place in ("ghr-quick-1", "ghr-heavy-1", "ghr-heavy-2"):
            with self.subTest(place=place):
                self.user(place)
                self.lists(ENDED)
                (self.checkout / "left.txt").touch()
                (self.lane / "tmp/left.txt").touch()
                self.passes("after-shared-job")
                self.assertEqual(list(self.checkout.parent.rglob("*.txt")) + list((self.lane / "tmp").iterdir()), [])
                self.assertTrue(self.checkout.parent.is_dir())

    def test_a_program_still_running_is_stopped(self):
        # The second one ignores the polite signal, as some build tools do.
        polite = subprocess.Popen(["sleep", "60"])
        stubborn = subprocess.Popen(["bash", "-c", "trap '' TERM; echo ready; while :; do sleep 1; done"],
                                    stdout=subprocess.PIPE)
        self.addCleanup(stubborn.stdout.close)
        stubborn.stdout.readline()
        for program in (polite, stubborn):
            self.addCleanup(program.wait)
            self.addCleanup(program.kill)
        self.lists(ENDED, polite.pid, stubborn.pid)
        self.passes("after-shared-job")
        self.assertEqual([polite.wait(5), stubborn.wait(5)], [-15, -9])

    def test_folders_that_are_missing_fail_no_job(self):
        (self.lane / "tmp").rmdir()
        (self.lane / "runner/_diag").rmdir()
        self.passes("after-shared-job")

    def test_little_room_gives_up_the_oldest_downloads(self):
        for name, age in (("r-old", 100), ("r-new", 200)):
            used = self.lane / "kept" / name / ".used"
            used.parent.mkdir()
            used.touch()
            os.utime(used, (age, age))
        # Room for everything again once the oldest is gone.
        self.write(self.root / "stand-ins/df", f'echo size; [ -e "{self.lane}/kept/r-old" ] && echo d 5 4 1 || echo d 5 4 90')
        self.assertIn("removing kept downloads of old", self.passes("after-shared-job").stdout)
        self.assertEqual(sorted(p.name for p in (self.lane / "kept").iterdir()), ["none", "r-new"])
        # Nothing left to give up, and still no room: the job that just passed stays passed.
        self.write(self.root / "stand-ins/df", "echo size; echo d 5 4 1")
        self.passes("after-shared-job")
        self.passes("after-shared-job")

    def test_the_next_job_starts_after_one_that_was_cut_off(self):
        event = self.root / "event.json"
        self.write(self.root / "stand-ins/jq", 'grep -q "\\"private\\": true" "$3" && echo true || echo false')
        (self.ours / "android-licences").mkdir()
        (self.ours / "android-licences/android-sdk-license").write_text("accepted")
        values = {"GITHUB_REPOSITORY": "navgurukul/crumbs", "GITHUB_EVENT_PATH": str(event)}
        event.write_text(json.dumps({"repository": {"private": True}}))
        for place in ("ghr-quick-1", "ghr-heavy-1"):
            with self.subTest(place=place):
                self.user(place)
                self.lists(ENDED)
                (self.checkout / "left.txt").touch()
                self.passes("before-shared-job", **values)
                self.assertFalse((self.checkout / "left.txt").exists())
                self.assertEqual((self.lane / "home").resolve(), self.lane / "kept/r-crumbs")
                self.assertTrue((self.lane / "home/android-sdk/licenses/android-sdk-license").is_file())
        event.write_text(json.dumps({"repository": {"private": False}}))
        self.assertEqual(self.run_hook("before-shared-job", **values).returncode, 1)

    def test_ellas_own_clean_up_fails_no_job(self):
        runner = self.root / "Users/ghr-ella-mobile/runner-1"
        workspace = runner / "_work/ella/ella"
        workspace.mkdir(parents=True)
        (workspace / "left.txt").touch()
        # No tmp, no _diag: each find here ends with an error.
        self.passes("after-job", GITHUB_WORKSPACE=str(workspace), RUNNER_TEMP=str(runner / "_work/_temp"))
        self.assertEqual(list(workspace.iterdir()), [])
        self.passes("after-job", GITHUB_WORKSPACE=str(workspace), RUNNER_TEMP=str(self.root / "gone/away/x"))


if __name__ == "__main__":
    unittest.main()
