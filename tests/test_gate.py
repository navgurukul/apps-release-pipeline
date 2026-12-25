"""The gate's decisions, from made-up facts, with the registry's own defaults (Ella's rules).
Run: python -I -m unittest discover -s tests"""
import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
from gate import decide_desktop, decide_min_build, decide_play, play_facts, version_key  # noqa: E402
from kit import UTC, app_for, load_registry  # noqa: E402

LIMITS = app_for(load_registry(), "navgurukul/crumbs")["limits"]
DESKTOP = app_for(load_registry(), "navgurukul/ella_tauri")["limits"]
# Monday 21 December 2026, 12:00 IST: a train day, inside the window, no blackout.
NOW = dt.datetime(2026, 12, 21, 6, 30, tzinfo=UTC)


def ago(hours):
    return NOW - dt.timedelta(hours=hours)


def blocker(n, hours_ago):
    return {"number": n, "title": f"Issue {n}", "created_at": ago(hours_ago)}


def use(learners=0, sessions=0, judged=0, stuck=0, last=1):
    return {"learners": learners, "sessions": sessions, "judged": judged, "stuck": stuck,
            "last_session": ago(last) if last is not None else None}


def play(**over):
    facts = {"now": NOW, "frozen": False, "held": set(), "health": "off", "blockers": [],
             "internal": {"code": 12, "since": ago(30)},
             "production": {"rolling": None, "completed": {"code": 11}, "halted": [], "before": 10},
             "stage_since": None, "rolling_since": None, "completed_since": ago(24 * 10), "vitals": {},
             "usage": None, "crash": None, "crashlytics": False, "native": False, "min_build": None}
    facts.update(over)
    return facts


def rolling(fraction=0.2, stage_hours_ago=50, since_hours_ago=50, **over):
    return play(production={"rolling": {"code": 12, "fraction": fraction}, "completed": {"code": 11},
                            "halted": [], "before": 10},
                stage_since=ago(stage_hours_ago), rolling_since=ago(since_hours_ago), **over)


def tuesday():
    t = NOW + dt.timedelta(days=1)
    return {"now": t, "internal": {"code": 12, "since": t - dt.timedelta(hours=30)}}


class Start(unittest.TestCase):
    def test_starts_a_tested_build_on_a_train_day(self):
        d = decide_play(LIMITS, play())
        self.assertEqual((d["action"], d["code"], d["to"]), ("start", 12, 0.2))

    def test_not_a_train_day(self):
        d = decide_play(LIMITS, play(**tuesday()))
        self.assertEqual(d["action"], "none")
        self.assertTrue(any("not a train day" in r for r in d["reasons"]))

    def test_any_day_without_train_days(self):
        self.assertEqual(decide_play(dict(LIMITS, train_days=[]), play(**tuesday()))["action"], "start")

    def test_waits_for_tester_hours(self):
        d = decide_play(LIMITS, play(internal={"code": 12, "since": ago(5)}))
        self.assertIn("5 of 20 hours on internal testing", d["reasons"])

    def test_waits_for_testers_with_learner_data(self):
        d = decide_play(LIMITS, play(usage={"12": use(1, 4), "11": use(50, 200)}))
        self.assertEqual(d["action"], "none")
        self.assertIn("testers: 1 of 3 learners", d["reasons"])
        self.assertIn("testers: 4 of 15 sessions", d["reasons"])

    def test_starts_with_enough_testers(self):
        d = decide_play(LIMITS, play(usage={"12": use(5, 40, 5, 0), "11": use(50, 200, 50, 1)}))
        self.assertEqual(d["action"], "start")

    def test_stuck_testers_hold_the_start(self):
        d = decide_play(LIMITS, play(usage={"12": use(30, 90, 30, 12), "11": use(400, 2000, 400, 8)}))
        self.assertEqual(d["action"], "none")
        self.assertTrue(any("got stuck" in r for r in d["reasons"]))

    def test_held_build(self):
        d = decide_play(LIMITS, play(held={"12"}))
        self.assertTrue(any("held" in r for r in d["reasons"]))

    def test_blackout_day(self):
        christmas = dt.datetime(2026, 12, 25, 6, 30, tzinfo=UTC)
        d = decide_play(dict(LIMITS, train_days=[]),
                        play(now=christmas, internal={"code": 12, "since": christmas - dt.timedelta(hours=30)}))
        self.assertTrue(any("blackout" in r for r in d["reasons"]))

    def test_failed_or_stale_health_holds(self):
        self.assertTrue(any("health check failed" in r for r in decide_play(LIMITS, play(health="fail"))["reasons"]))
        self.assertTrue(any("no hourly health check" in r
                            for r in decide_play(LIMITS, play(health="stale"))["reasons"]))

    def test_open_blocker_and_freeze_hold(self):
        self.assertEqual(decide_play(LIMITS, play(blockers=[blocker(7, 100)]))["action"], "none")
        self.assertEqual(decide_play(LIMITS, play(frozen=True))["action"], "none")

    def test_evening_is_outside_window(self):
        evening = dt.datetime(2026, 12, 21, 11, 0, tzinfo=UTC)  # 16:30 IST
        self.assertEqual(decide_play(LIMITS, play(now=evening))["action"], "none")

    def test_halted_build_waits_for_a_person_and_a_newer_one_starts(self):
        halted = {"rolling": None, "completed": {"code": 11}, "halted": [12], "before": 10}
        self.assertIn("halted", decide_play(LIMITS, play(production=halted))["waiting"])
        d = decide_play(LIMITS, play(production=halted, internal={"code": 13, "since": ago(30)}))
        self.assertEqual((d["action"], d["code"]), ("start", 13))


class Rollout(unittest.TestCase):
    def test_widens_after_stage_hours(self):
        d = decide_play(LIMITS, rolling())
        self.assertEqual((d["action"], d["from"], d["to"]), ("widen", 0.2, 0.5))

    def test_first_stage_needs_48_hours(self):
        self.assertIn("30 of 48 hours at 20%", decide_play(LIMITS, rolling(stage_hours_ago=30))["reasons"])

    def test_native_change_stays_longer(self):
        self.assertIn("50 of 72 hours at 20%", decide_play(LIMITS, rolling(native=True))["reasons"])

    def test_last_stage_goes_to_everyone(self):
        d = decide_play(LIMITS, rolling(fraction=0.5, stage_hours_ago=30))
        self.assertEqual((d["action"], d["to"]), ("widen", 1.0))

    def test_widening_waits_for_learners(self):
        d = decide_play(LIMITS, rolling(usage={"12": use(2, 10), "11": use(100, 500)}))
        self.assertEqual(d["action"], "none")
        self.assertIn("2 of 6 learners", d["reasons"])

    def test_cap_with_learners_arriving_widens(self):
        d = decide_play(LIMITS, rolling(stage_hours_ago=100, usage={"12": use(2, 10, last=3), "11": use(100, 500)}))
        self.assertEqual(d["action"], "widen")

    def test_cap_with_no_learners_halts(self):
        d = decide_play(LIMITS, rolling(stage_hours_ago=100, usage={"12": use(2, 10, last=60), "11": use(100, 500)}))
        self.assertEqual(d["action"], "halt")

    def test_cap_never_halts_when_learner_data_failed(self):
        self.assertEqual(decide_play(LIMITS, rolling(stage_hours_ago=100, usage={}, usage_ok=False))["action"], "none")

    def test_new_blocker_halts_old_one_holds(self):
        self.assertEqual(decide_play(LIMITS, rolling(blockers=[blocker(9, 2)]))["action"], "halt")
        self.assertEqual(decide_play(LIMITS, rolling(blockers=[blocker(9, 100)]))["action"], "none")

    def test_stuck_learners_halt(self):
        d = decide_play(LIMITS, rolling(usage={"12": use(40, 120, 40, 15), "11": use(500, 2000, 500, 10)}))
        self.assertEqual(d["action"], "halt")
        self.assertIn("got stuck", d["reasons"][0])

    def test_a_few_stuck_learners_dont_halt(self):
        d = decide_play(LIMITS, rolling(usage={"12": use(40, 120, 40, 2), "11": use(500, 2000, 500, 10)}))
        self.assertEqual(d["action"], "widen")

    def test_new_crashlytics_crash_halts(self):
        crash = {"new": {"users": 50, "crashed": 3, "issues": [{"id": "x", "title": "NPE", "subtitle": "Main", "users": 3}]},
                 "old": {"users": 500, "crashed": 5, "issues": [{"id": "y", "title": "OOM", "subtitle": "", "users": 5}]}}
        d = decide_play(LIMITS, rolling(crash=crash, crashlytics=True))
        self.assertEqual(d["action"], "halt")
        self.assertIn("new crash", d["reasons"][0])

    def test_known_crash_under_a_new_id_doesnt_halt(self):
        crash = {"new": {"users": 50, "crashed": 1, "issues": [{"id": "z", "title": "OOM", "subtitle": "", "users": 1}]},
                 "old": {"users": 500, "crashed": 5, "issues": [{"id": "y", "title": "OOM", "subtitle": "", "users": 5}]}}
        self.assertEqual(decide_play(LIMITS, rolling(crash=crash, crashlytics=True))["action"], "widen")

    def test_play_vitals_halt_without_crashlytics(self):
        d = decide_play(LIMITS, rolling(vitals={12: {"users": 400, "crash_rate": 0.03, "anr_rate": 0.001}}))
        self.assertEqual(d["action"], "halt")

    def test_play_vitals_wait_for_everyone_with_crashlytics(self):
        d = decide_play(LIMITS, rolling(crashlytics=True, vitals={12: {"users": 400, "crash_rate": 0.03, "anr_rate": 0}}))
        self.assertEqual(d["action"], "widen")

    def test_few_users_never_halt(self):
        d = decide_play(LIMITS, rolling(vitals={12: {"users": 20, "crash_rate": 0.5, "anr_rate": 0.5}}))
        self.assertEqual(d["action"], "widen")

    def test_halts_ignore_freeze_window_and_hold(self):
        night = dt.datetime(2026, 12, 21, 20, 0, tzinfo=UTC)
        d = decide_play(LIMITS, rolling(now=night, frozen=True, held={"12"},
                                        blockers=[{"number": 3, "title": "x", "created_at": night}]))
        self.assertEqual(d["action"], "halt")


class Watch(unittest.TestCase):
    def watched(self, **over):
        return play(internal={"code": 11, "since": ago(200)}, completed_since=ago(48), rolling_since=ago(100), **over)

    def test_blocker_in_watch_halts_the_build_everyone_has(self):
        d = decide_play(LIMITS, self.watched(blockers=[blocker(5, 10)]))
        self.assertEqual((d["action"], d["code"], d["from"]), ("halt", 11, 1.0))

    def test_play_vitals_halt_in_watch_with_crashlytics(self):
        d = decide_play(LIMITS, self.watched(crashlytics=True,
                                             vitals={11: {"users": 400, "crash_rate": 0.03, "anr_rate": 0}}))
        self.assertEqual(d["action"], "halt")

    def test_after_watch_raises_min_build(self):
        mb = {"ready": True, "code": 11, "why": "450 of 520 active learners are on 11 or newer"}
        d = decide_play(LIMITS, play(internal={"code": 11, "since": ago(500)}, min_build=mb))
        self.assertEqual((d["action"], d["code"]), ("min_build", 11))


class FakeLog:
    def __init__(self, *entries):
        self.said, self.added = list(entries), []

    def entries(self):
        return self.said

    def add(self, event, **entry):
        self.added.append(dict(entry, event=event))


class FakePlay:
    """Build 4 is everyone's, and the newest on internal, as after a first release sent by hand."""
    asked = ()

    def tracks(self):
        live = [{"status": "completed", "versionCodes": ["4"]}]
        return {"internal": live, "production": live}

    def vitals(self, code, since):
        self.asked += ((code, since),)
        return {"users": 0, "crash_rate": None, "anr_rate": None, "covered_until": None}


class FakeGitHub:
    def __init__(self, *blockers):
        self.open = list(blockers)

    def blockers(self):
        return self.open


class ReleasedByHand(unittest.TestCase):
    INTERNAL = {"event": "internal", "code": 4, "at": ago(60)}

    def facts(self, log, play, *blockers, t=NOW):
        app = {"limits": dict(LIMITS, native_paths=[])}
        return play_facts(app, FakeGitHub(*blockers), log, play, False, set(), t)

    def test_its_watch_starts_when_the_gate_first_sees_it(self):
        log, play = FakeLog(self.INTERNAL), FakePlay()
        facts = self.facts(log, play)
        self.assertEqual(log.added, [{"event": "stage", "code": 4, "fraction": 1.0, "by": "seen"}])
        self.assertEqual(facts["completed_since"], NOW)
        self.assertEqual(play.asked, ((4, NOW),))
        self.assertTrue(any("outside the gate" in n for n in facts["notes"]))
        self.assertEqual(decide_play(LIMITS, facts)["action"], "none")

    def test_a_blocker_in_its_watch_halts_it(self):
        log = FakeLog({"event": "stage", "code": 4, "fraction": 1.0, "by": "seen", "at": ago(20)}, self.INTERNAL)
        facts = self.facts(log, FakePlay(), blocker(9, 2))
        self.assertEqual(log.added, [])
        d = decide_play(LIMITS, facts)
        self.assertEqual((d["action"], d["code"]), ("halt", 4))


class MinBuild(unittest.TestCase):
    CFG = {"share": 0.6, "days": 3}

    def test_ready_after_watch_with_enough_learners_on_it(self):
        self.assertTrue(decide_min_build(LIMITS, self.CFG, 11, ago(24 * 8), NOW, (450, 520), None, [])["ready"])

    def test_not_ready(self):
        for since, share, already, blockers in [
                (ago(24 * 3), (450, 520), None, []),  # still in its watch
                (ago(24 * 8), (100, 520), None, []),  # too few learners on it
                (ago(24 * 8), (450, 520), 11, []),  # already the minimum
                (ago(24 * 8), (450, 520), None, [blocker(1, 1)]),  # an open blocker
                (ago(24 * 8), None, None, [])]:  # learner data failed
            self.assertFalse(decide_min_build(LIMITS, self.CFG, 11, since, NOW, share, already, blockers)["ready"])

    def test_off_without_config(self):
        self.assertIsNone(decide_min_build(LIMITS, None, 11, ago(24 * 8), NOW, (450, 520), None, []))


def desktop(**over):
    rel = [{"tag": "v0.1.31", "prerelease": False, "draft": False, "published_at": ago(24 * 6)},
           {"tag": "v0.1.30", "prerelease": False, "draft": False, "published_at": ago(24 * 11)},
           {"tag": "v0.1.32", "prerelease": True, "draft": False, "published_at": ago(50)},
           {"tag": "testers", "prerelease": True, "draft": False, "published_at": ago(50)},
           {"tag": "v0.1.33", "prerelease": True, "draft": True, "published_at": None}]
    facts = {"now": NOW, "frozen": False, "held": set(), "health": "off", "blockers": [], "releases": rel,
             "latest_tag": "v0.1.31", "promoted_at": {"v0.1.31": ago(24 * 6)}, "usage": None}
    facts.update(over)
    return facts


class Desktop(unittest.TestCase):
    def test_promotes_a_tested_prerelease(self):
        d = decide_desktop(DESKTOP, desktop())
        self.assertEqual((d["action"], d["tag"]), ("promote", "v0.1.32"))

    def test_waits_for_tester_hours_and_testers(self):
        self.assertEqual(decide_desktop(dict(DESKTOP, tester_hours=72), desktop())["action"], "none")
        d = decide_desktop(DESKTOP, desktop(usage={"0.1.32": use(1, 3), "0.1.31": use(80, 300)}))
        self.assertIn("testers: 1 of 3 learners", d["reasons"])

    def test_feed_release_and_drafts_are_never_candidates(self):
        rel = [r for r in desktop()["releases"] if r["tag"] != "v0.1.32"]
        self.assertEqual(decide_desktop(DESKTOP, desktop(releases=rel))["action"], "none")

    def test_held_prerelease(self):
        self.assertEqual(decide_desktop(DESKTOP, desktop(held={"v0.1.32"}))["action"], "none")

    def test_new_blocker_puts_the_one_before_back(self):
        d = decide_desktop(DESKTOP, desktop(blockers=[blocker(8, 5)]))
        self.assertEqual((d["action"], d["tag"], d["back_to"]), ("halt", "v0.1.31", "v0.1.30"))

    def test_stuck_learners_put_the_one_before_back(self):
        d = decide_desktop(DESKTOP, desktop(usage={"0.1.31": use(60, 200, 60, 20), "0.1.30": use(300, 900, 300, 6)}))
        self.assertEqual(d["action"], "halt")

    def test_blocker_older_than_the_promotion_only_holds(self):
        self.assertEqual(decide_desktop(DESKTOP, desktop(blockers=[blocker(8, 24 * 9)]))["action"], "none")

    def test_nothing_to_go_back_to_means_ship_a_fix(self):
        rel = [r for r in desktop()["releases"] if r["tag"] != "v0.1.30"]
        d = decide_desktop(DESKTOP, desktop(releases=rel, blockers=[blocker(8, 5)]))
        self.assertIn("ship a fix", d["waiting"])

    def test_versions_sort_as_numbers(self):
        self.assertLess(version_key("v0.1.9"), version_key("v0.1.10"))


if __name__ == "__main__":
    unittest.main()
