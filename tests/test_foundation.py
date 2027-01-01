"""The foundation's other parts: chance, the health check, the bundle checks, the daily summary and the
registry's switches. Run: python -I -m unittest discover -s tests"""
import contextlib
import datetime as dt
import io
import struct
import sys
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import health  # noqa: E402
from bundle_check import download_bytes, load_alignments, page_problems  # noqa: E402
from kit import RegistryError, app_for, load_registry  # noqa: E402
from stats import clearly_more, tail  # noqa: E402
from summary import text_for  # noqa: E402


class Chance(unittest.TestCase):
    def test_tail(self):
        self.assertAlmostEqual(tail(1, 1, 0.5), 0.5)
        self.assertEqual(tail(0, 10, 0.1), 1.0)
        self.assertLess(tail(30, 1000, 0.01), 1e-6)

    def test_luck_is_not_clearly_more(self):
        # Ella's build 21: 4% of phones crashing, 30 phones, against 2% before. Not enough to tell.
        self.assertFalse(clearly_more(1, 30, 20, 1000, least=2, ratio=2, prior=[1, 20], chance=0.001))

    def test_clearly_more(self):
        self.assertTrue(clearly_more(15, 40, 10, 500, least=3, ratio=3, prior=[1, 20], chance=0.001))


class Health(unittest.TestCase):
    CFG = dict(health.ACTIVITY)

    def test_activity(self):
        self.assertEqual(health.judge_activity(self.CFG, 2, [5, 4, 6])["result"], health.SKIP)
        self.assertEqual(health.judge_activity(self.CFG, 30, [40, 50, 45])["result"], health.PASS)
        self.assertEqual(health.judge_activity(self.CFG, 5, [40, 50, 45])["result"], health.FAIL)

    def test_balance(self):
        self.assertEqual(health.judge_balance([{"currency": "USD", "total_balance": "42.10"}])["result"], health.PASS)
        self.assertEqual(health.judge_balance([{"currency": "USD", "total_balance": "3.00"}])["result"], health.FAIL)
        self.assertEqual(health.judge_balance([])["result"], health.FAIL)

    def test_expiry(self):
        today = dt.date(2026, 12, 21)
        self.assertEqual(health.judge_expiry("", today)["result"], health.PASS)
        self.assertEqual(health.judge_expiry("PLAY_KEY=2027-06-01", today)["result"], health.PASS)
        self.assertEqual(health.judge_expiry("# note\nPLAY_KEY=2027-01-01", today)["result"], health.WARN)
        self.assertEqual(health.judge_expiry("PLAY_KEY=2026-12-01", today)["result"], health.FAIL)
        self.assertEqual(health.judge_expiry("PLAY_KEY=soon", today)["result"], health.FAIL)

    def test_message_on_failure_then_quiet_then_back(self):
        app = {"key": "crumbs", "name": "Crumbs"}
        bad = [{"name": "https://x", "result": health.FAIL, "why": "answered 500"}]
        good = [{"name": "https://x", "result": health.PASS, "why": "answered 200"}]
        self.assertIn("A health check failed", health.message(app, bad, ["success"]))
        self.assertEqual(health.message(app, bad, ["failure", "success"]), "")
        self.assertIn("Still failing", health.message(app, bad, ["failure"] * 6 + ["success"]))
        self.assertIn("Back to normal", health.message(app, good, ["failure"]))
        self.assertEqual(health.message(app, good, ["success"]), "")

    def run_check(self, result, before):
        """One run of the check with its outputs, as health.yml reads them."""
        row = {"name": "https://x", "result": result, "why": "why"}
        github = mock.Mock(**{"return_value.call.return_value": {"workflow_runs": [{"conclusion": c} for c in before]}})
        got = {}
        with mock.patch.multiple(health, run_checks=lambda app, t: [row], GitHub=github, out=got.__setitem__), \
                mock.patch.object(sys, "argv", ["health.py", "--repo", "navgurukul/crumbs"]), \
                contextlib.redirect_stdout(io.StringIO()):
            try:
                health.main()
                got["exit"] = 0
            except SystemExit as e:
                got["exit"] = e.code
        return got

    def test_only_back_to_normal_may_go_unsent(self):
        # With no webhook a message that isn't optional fails the run. "Back to normal" must not: the next run would
        # find that failure before it, have the same news, and fail again, for good.
        good = self.run_check(health.PASS, ["failure"])
        self.assertEqual((good["send"], good["optional"], good["exit"]), ("true", "true", 0))
        for before in (["success"], ["failure"] * 6):
            bad = self.run_check(health.FAIL, before)
            self.assertEqual((bad["send"], bad["optional"], bad["exit"]), ("true", "false", 1))
        quiet = self.run_check(health.PASS, ["success"])
        self.assertEqual((quiet["send"], quiet["optional"], quiet["exit"]), ("false", "false", 0))


def elf64(align):
    """A minimal 64-bit little-endian ELF with one loadable segment aligned to `align`."""
    head = bytearray(64)
    head[:6] = b"\x7fELF\x02\x01"
    struct.pack_into("<Q", head, 0x20, 64)  # segment table right after the header
    struct.pack_into("<HH", head, 0x36, 56, 1)
    entry = bytearray(56)
    struct.pack_into("<I", entry, 0, 1)  # PT_LOAD
    struct.pack_into("<Q", entry, 48, align)
    return bytes(head + entry)


def bundle(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    buf.seek(0)
    return zipfile.ZipFile(buf)


class Bundle(unittest.TestCase):
    def test_alignments(self):
        self.assertEqual(load_alignments(elf64(16384)), [16384])
        with self.assertRaises(ValueError):
            load_alignments(b"not an elf")

    def test_16k_pages(self):
        z = bundle({"base/lib/arm64-v8a/libgood.so": elf64(16384), "base/lib/arm64-v8a/libold.so": elf64(4096),
                    "base/lib/armeabi-v7a/libnarrow.so": elf64(4096)})
        problems, passed = page_problems(z)
        self.assertEqual(passed, 1)
        self.assertEqual(len(problems), 1)
        self.assertIn("libold.so", problems[0])

    def test_download_counts_only_what_an_arm64_phone_gets(self):
        z = bundle({"base/lib/arm64-v8a/a.so": b"a" * 1000, "base/lib/x86_64/b.so": bytes(range(256)) * 400,
                    "BUNDLE-METADATA/x": bytes(range(256)) * 400, "base/dex/classes.dex": b"d" * 1000})
        self.assertLess(download_bytes(z), 200)


class Summary(unittest.TestCase):
    def test_waiting(self):
        text = text_for({"app": "Crumbs", "action": "none", "waiting": "build 12 on internal",
                         "reasons": ["5 of 20 hours on internal testing"], "health": "ok", "mode": "dry-run"},
                        False, set())
        self.assertIn("build 12 on internal", text)
        self.assertIn("5 of 20 hours", text)
        self.assertIn("Dry run", text)

    def test_freeze_and_hold_show(self):
        text = text_for({"app": "Tidbit", "action": "none", "waiting": "x", "reasons": []}, True, {"42"})
        self.assertIn("Frozen", text)
        self.assertIn("42", text)


class Switches(unittest.TestCase):
    def broken(self, key, **row):
        reg = load_registry()
        reg["apps"][key] = dict(reg["apps"][key], **row)
        return reg

    def test_the_rows_switch_what_they_can(self):
        reg = load_registry()
        self.assertTrue(app_for(reg, "navgurukul/crumbs")["bundle"]["page_16k"])
        self.assertIn("checks", app_for(reg, "navgurukul/tidbit-mobile"))
        self.assertTrue(app_for(reg, "navgurukul/ella_tauri")["health"]["deepseek"])

    def test_a_gradle_app_checks(self):
        reg = load_registry()
        reg["apps"]["crumbs"] = dict(reg["apps"]["crumbs"], checks={"java": "17", "run": ["./gradlew --no-daemon testDebugUnitTest"]})
        self.assertEqual(app_for(reg, "navgurukul/crumbs")["checks"]["java"], "17")

    def test_blackout_days_reach_every_app(self):
        self.assertIn("2026-12-25", app_for(load_registry(), "navgurukul/tidbit-mobile")["limits"]["blackout_dates"])

    def test_bad_switches_fail(self):
        for key, repo, row in [
                ("crumbs", "navgurukul/crumbs", {"usage": {"url": "http://plain"}}),
                ("crumbs", "navgurukul/crumbs", {"health": {"urls": ["http://plain"]}}),
                ("crumbs", "navgurukul/crumbs", {"health": {"activity": True}}),
                ("crumbs", "navgurukul/crumbs", {"checks": {"run": []}}),
                ("crumbs", "navgurukul/crumbs", {"checks": {"java": "temurin-17", "run": ["./gradlew test"]}}),
                ("crumbs", "navgurukul/crumbs", {"checks": {"node": "lts", "run": ["npm test"]}}),
                ("crumbs", "navgurukul/crumbs", {"min_build": {"apply": "report"}}),
                ("ella-desktop", "navgurukul/ella_tauri", {"bundle": {"page_16k": True}}),
                ("ella-desktop", "navgurukul/ella_tauri", {"crashlytics": {"project": "1", "app": "x"}})]:
            with self.subTest(row=row), self.assertRaises(RegistryError):
                app_for(self.broken(key, **row), repo)


if __name__ == "__main__":
    unittest.main()
