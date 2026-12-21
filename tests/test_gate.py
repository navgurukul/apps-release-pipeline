"""The gate's decisions, from made-up facts. Run: python -I -m unittest discover -s tests"""
import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
from gate import decide_desktop, decide_play, version_key  # noqa: E402
from kit import UTC  # noqa: E402

LIMITS = {"tester_hours": 24, "stages": [0.2, 0.5, 1.0], "stage_hours": [24, 24], "watch_days": 7,
          "min_users": 100, "crash_rate_max": 0.0109, "anr_rate_max": 0.0047,
          "window": {"days": ["Mon", "Tue", "Wed", "Thu", "Fri"], "from_hour_ist": 10, "to_hour_ist": 17}}
# Tuesday 22 December 2026, 12:00 IST: inside the window.
NOW = dt.datetime(2026, 12, 22, 6, 30, tzinfo=UTC)


def ago(hours):
    return NOW - dt.timedelta(hours=hours)


def play(**over):
    facts = {"now": NOW, "frozen": False, "health": "none", "blockers": [],
             "internal": {"code": 12, "since": ago(30)},
             "production": {"rolling": None, "completed": {"code": 11}, "halted": []},
             "stage_since": None, "rolling_since": None, "completed_since": ago(24 * 10), "vitals": {}}
    facts.update(over)
    return facts


def blocker(n, hours_ago):
    return {"number": n, "title": f"Issue {n}", "created_at": ago(hours_ago)}


class PlayStart(unittest.TestCase):
    def test_starts_a_tested_build(self):
        d = decide_play(LIMITS, play())
        self.assertEqual((d["action"], d["code"], d["to"]), ("start", 12, 0.2))

    def test_waits_for_tester_hours(self):
        d = decide_play(LIMITS, play(internal={"code": 12, "since": ago(5)}))
        self.assertEqual(d["action"], "none")
        self.assertIn("5 of 24 hours on internal testing", d["reasons"])

    def test_nothing_newer_than_production(self):
        d = decide_play(LIMITS, play(internal={"code": 11, "since": ago(50)}))
        self.assertEqual(d["action"], "none")

    def test_open_blocker_holds(self):
        d = decide_play(LIMITS, play(blockers=[blocker(7, 100)]))
        self.assertEqual(d["action"], "none")
        self.assertTrue(any("#7" in r for r in d["reasons"]))

    def test_frozen_holds(self):
        self.assertEqual(decide_play(LIMITS, play(frozen=True))["action"], "none")

    def test_failed_health_holds(self):
        self.assertEqual(decide_play(LIMITS, play(health="fail"))["action"], "none")

    def test_outside_window_holds(self):
        saturday = dt.datetime(2026, 12, 26, 6, 30, tzinfo=UTC)
        d = decide_play(LIMITS, play(now=saturday, internal={"code": 12, "since": saturday - dt.timedelta(hours=30)}))
        self.assertEqual(d["action"], "none")
        self.assertTrue(any("outside the release window" in r for r in d["reasons"]))

    def test_evening_is_outside_window(self):
        evening = dt.datetime(2026, 12, 22, 12, 0, tzinfo=UTC)  # 17:30 IST
        d = decide_play(LIMITS, play(now=evening))
        self.assertEqual(d["action"], "none")

    def test_halted_build_waits_for_a_person(self):
        d = decide_play(LIMITS, play(internal={"code": 12, "since": ago(50)},
                                     production={"rolling": None, "completed": {"code": 11}, "halted": [12]}))
        self.assertEqual(d["action"], "none")
        self.assertIn("halted", d["waiting"])

    def test_newer_build_after_a_halt_starts(self):
        d = decide_play(LIMITS, play(internal={"code": 13, "since": ago(50)},
                                     production={"rolling": None, "completed": {"code": 11}, "halted": [12]}))
        self.assertEqual((d["action"], d["code"]), ("start", 13))

    def test_first_production_release(self):
        d = decide_play(LIMITS, play(production={"rolling": None, "completed": None, "halted": []},
                                     completed_since=None))
        self.assertEqual(d["action"], "start")


def rolling(fraction=0.2, stage_hours_ago=30, since_hours_ago=30, **over):
    return play(production={"rolling": {"code": 12, "fraction": fraction}, "completed": {"code": 11}, "halted": []},
                stage_since=ago(stage_hours_ago), rolling_since=ago(since_hours_ago), **over)


class PlayRollout(unittest.TestCase):
    def test_widens_after_stage_hours(self):
        d = decide_play(LIMITS, rolling())
        self.assertEqual((d["action"], d["from"], d["to"]), ("widen", 0.2, 0.5))

    def test_last_stage_goes_to_everyone(self):
        d = decide_play(LIMITS, rolling(fraction=0.5))
        self.assertEqual((d["action"], d["to"]), ("widen", 1.0))

    def test_waits_inside_stage(self):
        d = decide_play(LIMITS, rolling(stage_hours_ago=3))
        self.assertEqual(d["action"], "none")
        self.assertIn("3 of 24 hours at 20%", d["reasons"])

    def test_fraction_set_by_hand_between_stages(self):
        d = decide_play(LIMITS, rolling(fraction=0.3))
        self.assertEqual((d["action"], d["to"]), ("widen", 0.5))

    def test_new_blocker_halts(self):
        d = decide_play(LIMITS, rolling(blockers=[blocker(9, 2)]))
        self.assertEqual((d["action"], d["code"]), ("halt", 12))

    def test_old_blocker_only_holds(self):
        d = decide_play(LIMITS, rolling(blockers=[blocker(9, 100)]))
        self.assertEqual(d["action"], "none")

    def test_bad_crash_rate_halts(self):
        d = decide_play(LIMITS, rolling(vitals={12: {"users": 400, "crash_rate": 0.03, "anr_rate": 0.001}}))
        self.assertEqual(d["action"], "halt")
        self.assertIn("crash rate", d["reasons"][0])

    def test_bad_anr_rate_halts(self):
        d = decide_play(LIMITS, rolling(vitals={12: {"users": 400, "crash_rate": 0.001, "anr_rate": 0.02}}))
        self.assertEqual(d["action"], "halt")

    def test_few_users_never_halt(self):
        d = decide_play(LIMITS, rolling(vitals={12: {"users": 20, "crash_rate": 0.5, "anr_rate": 0.5}}))
        self.assertEqual(d["action"], "widen")

    def test_halts_outside_window(self):
        night = dt.datetime(2026, 12, 22, 20, 0, tzinfo=UTC)
        d = decide_play(LIMITS, rolling(now=night, blockers=[{"number": 3, "title": "x", "created_at": night}]))
        self.assertEqual(d["action"], "halt")

    def test_frozen_holds_widening_not_halts(self):
        self.assertEqual(decide_play(LIMITS, rolling(frozen=True))["action"], "none")
        self.assertEqual(decide_play(LIMITS, rolling(frozen=True, blockers=[blocker(4, 1)]))["action"], "halt")


class PlayWatch(unittest.TestCase):
    def test_blocker_in_watch_halts_build_everyone_has(self):
        d = decide_play(LIMITS, play(internal={"code": 11, "since": ago(200)}, completed_since=ago(48),
                                     rolling_since=ago(100), blockers=[blocker(5, 10)]))
        self.assertEqual((d["action"], d["code"], d["from"]), ("halt", 11, 1.0))

    def test_after_watch_no_halt(self):
        d = decide_play(LIMITS, play(internal={"code": 11, "since": ago(500)}, completed_since=ago(24 * 8),
                                     rolling_since=ago(24 * 9), blockers=[blocker(5, 10)]))
        self.assertEqual(d["action"], "none")


def desktop(**over):
    rel = [{"tag": "v0.1.31", "prerelease": False, "draft": False, "published_at": ago(24 * 6)},
           {"tag": "v0.1.30", "prerelease": False, "draft": False, "published_at": ago(24 * 11)},
           {"tag": "v0.1.32", "prerelease": True, "draft": False, "published_at": ago(50)},
           {"tag": "testers", "prerelease": True, "draft": False, "published_at": ago(50)},
           {"tag": "v0.1.33", "prerelease": True, "draft": True, "published_at": None}]
    facts = {"now": NOW, "frozen": False, "health": "none", "blockers": [], "releases": rel,
             "latest_tag": "v0.1.31", "promoted_at": {"v0.1.31": ago(24 * 6)}}
    facts.update(over)
    return facts


class Desktop(unittest.TestCase):
    def test_promotes_tested_prerelease(self):
        d = decide_desktop(LIMITS | {"tester_hours": 48}, desktop())
        self.assertEqual((d["action"], d["tag"]), ("promote", "v0.1.32"))

    def test_waits_for_tester_hours(self):
        d = decide_desktop(LIMITS | {"tester_hours": 72}, desktop())
        self.assertEqual(d["action"], "none")

    def test_feed_and_drafts_are_never_candidates(self):
        rel = [r for r in desktop()["releases"] if r["tag"] != "v0.1.32"]
        d = decide_desktop(LIMITS, desktop(releases=rel))
        self.assertEqual(d["action"], "none")

    def test_new_blocker_puts_latest_back(self):
        d = decide_desktop(LIMITS, desktop(blockers=[blocker(8, 5)]))
        self.assertEqual((d["action"], d["tag"], d["back_to"]), ("halt", "v0.1.31", "v0.1.30"))

    def test_blocker_older_than_promotion_holds(self):
        d = decide_desktop(LIMITS, desktop(blockers=[blocker(8, 24 * 9)]))
        self.assertEqual(d["action"], "none")

    def test_no_stable_before_means_ship_a_fix(self):
        rel = [r for r in desktop()["releases"] if r["tag"] != "v0.1.30"]
        d = decide_desktop(LIMITS, desktop(releases=rel, blockers=[blocker(8, 5)]))
        self.assertEqual(d["action"], "none")
        self.assertIn("ship a fix", d["waiting"])

    def test_versions_sort_as_numbers(self):
        self.assertLess(version_key("v0.1.9"), version_key("v0.1.10"))


if __name__ == "__main__":
    unittest.main()
