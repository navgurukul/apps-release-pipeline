"""The release gate: reads where an app's release stands, decides the next step, and takes it. Ella's store gate
(ella_mobile app/tool/store_rollout.py) made shared: the same rules for every app, each one switched on by
what the app can tell it (registry/apps.toml).

Plain code and plain rules, no AI in the go/no-go. Each hourly run reads the facts, decides one step and, with
the app's mode set to "auto", takes it. In "dry-run" it takes nothing: it says what it would do, and for Play it
asks Play whether the change would go through (an edit validated, not committed).

Play apps (platform "play"):
  start   On a train day (train_days, or any day in the window when none are set), the newest internal build
          goes to production at the first stage once it has had tester_hours on internal and, with learner
          data, tester_min_learners and tester_min_sessions there, and no more stuck learners than the
          build in production.
  widen   A rollout moves to the next stage once it has had the stage's min_hours (native_min_hours when the
          build changes native code) and, with learner data, the stage's min_learners and min_sessions. At
          the stage's cap_hours it widens anyway while learners still arrive, and halts if none came in
          silence_hours. Without learner data, time alone moves it.
  halt    At any hour, a rollout, or a build that reached everyone in the last watch_days, halts on: a
          blocker issue opened after it reached production; clearly more stuck learners than the build
          before; with Crashlytics, a new crash on new_crash_min_users phones or clearly more phones
          crashing than the build before; Play's crash or ANR rate over its limit with min_users user-days
          (with Crashlytics, as on Ella, only once everyone has the build).
  min build  After its watch, with learner data and `min_build` set, a build that min_build.share of active
          learners run becomes the lowest build the app asks for (reported, or set where the row says).

Desktop (Tauri) apps (platform "desktop-tauri"), released as GitHub releases that installed copies poll:
  promote The newest prerelease becomes the latest release under the same conditions as a Play start (its
          hours as a prerelease, and with learner data its testers).
  halt    A latest release in its watch with a blocker opened after its promotion, or clearly more stuck
          learners than the release before, goes back to a prerelease and the stable release before it is
          made latest again.

Every step forward also waits for: no open blocker, releases not frozen (repo variable RELEASE_FREEZE), the
build not held (repo variable RELEASE_HOLD, a comma list of version codes or tags), not a blackout day
(blackout_dates), inside the window, and with the hourly health check on, its newest run green and fresh.
Halts never wait for any of these.

  python -I tools/gate.py --repo navgurukul/tidbit-mobile [--registry registry/apps.toml] [--frozen true]
      [--held "42,43"] [--report report.md] [--decision decision.json] [--no-apply]

Environment: GH_TOKEN (the app repo's token: issues and actions read, deployments write, contents write for
desktop), PLAY_SERVICE_ACCOUNT (Play), USAGE_TOKEN (learner data), CRASHLYTICS_SERVICE_ACCOUNT (optional),
SUPABASE_ACCESS_TOKEN (min build set as a Supabase secret).
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kit import IST, GitHub, Log, app_for, hours_between, in_window, iso, load_registry, now, parse_time  # noqa: E402
from stats import clearly_more  # noqa: E402

DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def stage_name(f):
    return "everyone" if f >= 1 else f"{f * 100:g}%"


def plural(n, word):
    return f"{n} {word}" + ("" if n == 1 else "s")


# ================================================================================ decisions (pure)

def stage_rule(limits, fraction):
    """The rule for the stage a build is at: the largest stage not above its share (a build a person put at
    30% is judged as at 20%), or the first one."""
    rules = sorted(limits["stage_rules"], key=lambda r: r["at"])
    at_or_under = [r for r in rules if r["at"] <= fraction + 1e-9]
    return at_or_under[-1] if at_or_under else rules[0]


def today_ist(t):
    return t.astimezone(IST).date().isoformat()


def is_train_day(limits, t):
    days = limits.get("train_days") or []
    return not days or DAY_NAMES[t.astimezone(IST).weekday()] in days


def forward_holds(limits, facts, build, *, start=False):
    """Why a step forward for `build` can't be taken now. Empty: nothing holds it."""
    holds = []
    if facts["frozen"]:
        holds.append("releases are frozen (repo variable RELEASE_FREEZE)")
    if build is not None and str(build) in facts.get("held", set()):
        holds.append(f"{build} is held (repo variable RELEASE_HOLD)")
    if today_ist(facts["now"]) in set(limits.get("blackout_dates") or []):
        holds.append("today is a blackout day")
    health = facts.get("health", "off")
    if health == "fail":
        holds.append("the newest hourly health check failed")
    elif health == "stale":
        holds.append(f"no hourly health check in the last {limits['health_fresh_hours']} hours")
    if facts["blockers"]:
        holds.append("open blocker issue(s): " + ", ".join(f"#{b['number']}" for b in facts["blockers"]))
    if not in_window(limits["window"], facts["now"]):
        w = limits["window"]
        holds.append(f"outside the release window ({'/'.join(w['days'])} {w['from_hour_ist']}:00-"
                     f"{w['to_hour_ist']}:00 IST)")
    if start and not is_train_day(limits, facts["now"]):
        holds.append(f"not a train day ({'/'.join(limits['train_days'])})")
    return holds


def blockers_since(facts, since):
    return [b for b in facts["blockers"] if since and b["created_at"] >= since]


def bad_vitals(limits, v, everyone, crashlytics):
    """Why Play's rates fail, or None. Below min_users user-days they never fail; with Crashlytics, as on
    Ella, they fail only once everyone has the build (before that Crashlytics judges crashes)."""
    if not v or v.get("users", 0) < limits["min_users"] or (crashlytics and not everyone):
        return None
    if v.get("crash_rate") is not None and v["crash_rate"] > limits["crash_rate_max"]:
        return f"Play's crash rate {v['crash_rate']:.2%} is over {limits['crash_rate_max']:.2%} ({v['users']} user-days)"
    if v.get("anr_rate") is not None and v["anr_rate"] > limits["anr_rate_max"]:
        return f"Play's ANR rate {v['anr_rate']:.2%} is over {limits['anr_rate_max']:.2%} ({v['users']} user-days)"
    return None


def stuck_problem(limits, usage, build, prev):
    """Why learners on `build` are clearly more often stuck than on `prev`, or None."""
    if not usage or build is None or prev is None:
        return None
    u, u0 = usage.get(str(build)), usage.get(str(prev))
    if not u or not u0:
        return None
    if clearly_more(u["stuck"], u["judged"], u0["stuck"], u0["judged"], least=limits["stuck_min_learners"],
                    ratio=limits["stuck_ratio"], prior=limits["stuck_prior"], chance=limits["chance"]):
        return (f"{u['stuck']} of {u['judged']} learners got stuck on {build} "
                f"({prev}: {u0['stuck']} of {u0['judged']})")
    return None


def crash_problems(limits, crash, build, prev):
    """Crashlytics' verdict on `build` against `prev`: a new crash, or clearly more phones crashing."""
    if not crash or crash.get("new") is None or crash.get("old") is None:
        return []
    new, old, out = crash["new"], crash["old"], []
    known_ids = {i["id"] for i in old["issues"]}
    known_names = {(i.get("title"), i.get("subtitle")) for i in old["issues"]}
    fresh = [i for i in new["issues"] if i["users"] >= limits["new_crash_min_users"] and i["id"] not in known_ids
             and (i.get("title"), i.get("subtitle")) not in known_names]
    if fresh:
        worst = max(fresh, key=lambda i: i["users"])
        name = " – ".join(x for x in (worst.get("title"), worst.get("subtitle")) if x)[:90] or worst["id"]
        out.append(f"a new crash on {plural(worst['users'], 'phone')} that {prev} hasn't had: {name}")
    if clearly_more(new["crashed"], new["users"], old["crashed"], old["users"], least=limits["crash_min_users"],
                    ratio=limits["crash_ratio"], prior=limits["crash_prior"], chance=limits["chance"]):
        out.append(f"{new['crashed']} of {new['users']} phones crashed on {build} "
                   f"({prev}: {old['crashed']} of {old['users']})")
    return out


def halt_reasons(limits, facts, code, since, prev, everyone):
    why = [f"blocker #{b['number']} opened after it reached production: {b['title']}"
           for b in blockers_since(facts, since)]
    stuck = stuck_problem(limits, facts.get("usage"), code, prev)
    if stuck:
        why.append(stuck)
    why += crash_problems(limits, facts.get("crash"), code, prev)
    bad = bad_vitals(limits, facts["vitals"].get(code), everyone, facts.get("crashlytics", False))
    if bad:
        why.append(bad)
    return why


def counts_short(have, need_learners, need_sessions):
    out = []
    if have["learners"] < need_learners:
        out.append(f"{have['learners']} of {need_learners} learners")
    if have["sessions"] < need_sessions:
        out.append(f"{have['sessions']} of {need_sessions} sessions")
    return out


def decide_play(limits, facts):
    """facts: now, frozen, held, health, blockers, internal {code, since}, production {rolling, completed,
    halted, before}, stage_since, rolling_since, completed_since, vitals {code: ...}, usage {code: ...} or
    None, crash {"new", "old"} or None, crashlytics (bool), native (bool), min_build {...} or None."""
    t, stages, prod = facts["now"], limits["stages"], facts["production"]
    rolling, completed = prod.get("rolling"), prod.get("completed")
    usage = facts.get("usage")
    none = {"action": "none", "reasons": []}

    if rolling:
        code, fraction = rolling["code"], rolling["fraction"]
        prev = (completed or {}).get("code")
        why = halt_reasons(limits, facts, code, facts.get("rolling_since"), prev, everyone=False)
        if why:
            return {"action": "halt", "code": code, "from": fraction, "reasons": why}
        rule = stage_rule(limits, fraction)
        had = hours_between(facts["stage_since"], t) if facts.get("stage_since") else 0
        need = rule["min_hours"]
        if facts.get("native") and rule.get("native_min_hours"):
            need = max(need, min(rule["native_min_hours"], rule["cap_hours"]))
        short = [] if had >= need else [f"{had:.0f} of {need} hours at {stage_name(fraction)}"]
        if usage is not None:
            have = usage.get(str(code)) or {"learners": 0, "sessions": 0, "last_session": None}
            short += counts_short(have, rule.get("min_learners", 0), rule.get("min_sessions", 0))
            if had >= rule["cap_hours"] and short and facts.get("usage_ok", True):
                last = have.get("last_session")
                if last is None or hours_between(last, t) > limits["silence_hours"]:
                    return {"action": "halt", "code": code, "from": fraction,
                            "reasons": [f"its {rule['cap_hours']} hours at {stage_name(fraction)} are up and no "
                                        f"learner has used it in {limits['silence_hours']} hours"]}
                short = []  # the stage is over and learners still arrive: it widens anyway
        holds = forward_holds(limits, facts, code) + short
        if holds:
            return dict(none, waiting=f"build {code} at {stage_name(fraction)}", reasons=holds)
        to = next(s for s in stages if s > fraction + 1e-9)
        return {"action": "widen", "code": code, "from": fraction, "to": to,
                "reasons": [f"{had:.0f} hours at {stage_name(fraction)} with no blocker"]}

    # The build everyone has, in its watch.
    if completed and facts.get("completed_since"):
        code, prev = completed["code"], prod.get("before")
        if hours_between(facts["completed_since"], t) < limits["watch_days"] * 24:
            why = halt_reasons(limits, facts, code, facts.get("rolling_since") or facts["completed_since"], prev,
                               everyone=True)
            if why:
                return {"action": "halt", "code": code, "from": 1.0, "reasons": why}

    internal = facts.get("internal") or {}
    ahead = [c for c in [(completed or {}).get("code")] + prod.get("halted", []) if c is not None]
    cand = internal.get("code")
    if cand is None or (ahead and cand <= max(ahead)):
        halted = [c for c in prod.get("halted", []) if c is not None]
        if halted and (cand is None or cand <= max(halted)):
            return dict(none, waiting=f"build {max(halted)} is halted: a person decides, or a newer build "
                                      "reaches internal", reasons=[])
        mb = facts.get("min_build")
        if mb and mb.get("ready"):
            return {"action": "min_build", "code": mb["code"], "reasons": [mb["why"]]}
        return dict(none, waiting="no internal build newer than production",
                    reasons=[mb["why"]] if mb and mb.get("why") else [])
    holds = forward_holds(limits, facts, cand, start=True)
    had = hours_between(internal["since"], t) if internal.get("since") else 0
    if had < limits["tester_hours"]:
        holds.append(f"{had:.0f} of {limits['tester_hours']} hours on internal testing")
    if usage is not None:
        have = usage.get(str(cand)) or {"learners": 0, "sessions": 0}
        holds += [f"testers: {x}" for x in counts_short(have, limits["tester_min_learners"],
                                                          limits["tester_min_sessions"])]
        stuck = stuck_problem(limits, usage, cand, (completed or {}).get("code"))
        if stuck:
            holds.append(stuck)
    if holds:
        return dict(none, waiting=f"build {cand} on internal", reasons=holds)
    return {"action": "start", "code": cand, "from": 0.0, "to": stages[0],
            "reasons": [f"{had:.0f} hours on internal testing with no blocker"]}


def version_key(tag):
    nums = re.findall(r"\d+", tag)
    return tuple(int(n) for n in nums) if nums else (0,)


def build_of(tag):
    return tag[1:] if tag.startswith("v") else tag


def decide_desktop(limits, facts):
    """facts: now, frozen, held, health, blockers, releases [{tag, prerelease, draft, published_at}], latest_tag,
    promoted_at {tag: time}, usage {version: ...} or None."""
    t = facts["now"]
    # Version tags only: a rolling feed release such as `testers` is never a candidate.
    rel = [r for r in facts["releases"] if not r["draft"] and re.search(r"\d", r["tag"])]
    latest = next((r for r in rel if r["tag"] == facts.get("latest_tag")), None)
    stable = sorted((r for r in rel if not r["prerelease"]), key=lambda r: version_key(r["tag"]))
    usage = facts.get("usage")
    none = {"action": "none", "reasons": []}

    if latest:
        since = facts["promoted_at"].get(latest["tag"])
        before = [r for r in stable if version_key(r["tag"]) < version_key(latest["tag"])]
        if since and hours_between(since, t) < limits["watch_days"] * 24:
            why = [f"blocker #{b['number']} opened after it went to everyone: {b['title']}"
                   for b in blockers_since(facts, since)]
            stuck = stuck_problem(limits, usage, build_of(latest["tag"]),
                                  build_of(before[-1]["tag"]) if before else None)
            if stuck:
                why.append(stuck)
            if why:
                if not before:
                    return dict(none, waiting=f"{latest['tag']} has a blocker but no stable release before it to "
                                              "go back to: ship a fix", reasons=why)
                return {"action": "halt", "tag": latest["tag"], "back_to": before[-1]["tag"], "reasons": why}

    floor = version_key(latest["tag"]) if latest else (-1,)
    cands = sorted((r for r in rel if r["prerelease"] and version_key(r["tag"]) > floor),
                   key=lambda r: version_key(r["tag"]))
    if not cands:
        return dict(none, waiting="no prerelease newer than the latest release", reasons=[])
    cand = cands[-1]
    holds = forward_holds(limits, facts, cand["tag"], start=True)
    had = hours_between(cand["published_at"], t) if cand.get("published_at") else 0
    if had < limits["tester_hours"]:
        holds.append(f"{had:.0f} of {limits['tester_hours']} hours as a prerelease")
    if usage is not None:
        have = usage.get(build_of(cand["tag"])) or {"learners": 0, "sessions": 0}
        holds += [f"testers: {x}" for x in counts_short(have, limits["tester_min_learners"],
                                                          limits["tester_min_sessions"])]
        stuck = stuck_problem(limits, usage, build_of(cand["tag"]), build_of(latest["tag"]) if latest else None)
        if stuck:
            holds.append(stuck)
    if holds:
        return dict(none, waiting=f"{cand['tag']} as a prerelease", reasons=holds)
    return {"action": "promote", "tag": cand["tag"], "reasons": [f"{had:.0f} hours as a prerelease with no blocker"]}


def decide_min_build(limits, mb_cfg, completed_code, completed_since, t, share, already, blockers):
    """Whether the build everyone has can become the minimum build. share: (on_or_above, active) or None."""
    if not mb_cfg or completed_code is None or completed_since is None:
        return None
    if already is not None and already >= completed_code:
        return {"ready": False, "code": completed_code, "why": f"the minimum build is already {already}"}
    if hours_between(completed_since, t) < limits["watch_days"] * 24:
        return {"ready": False, "code": completed_code, "why": ""}
    if blockers:
        return {"ready": False, "code": completed_code, "why": "an open blocker keeps the minimum build where it is"}
    if share is None:
        return {"ready": False, "code": completed_code, "why": "learner data couldn't be read for the minimum build"}
    on, active = share
    need = mb_cfg.get("share", 0.6)
    if active == 0 or on / active < need:
        return {"ready": False, "code": completed_code,
                "why": f"{on} of {active} active learners are on {completed_code} or newer; the minimum build "
                       f"moves at {need:.0%}"}
    return {"ready": True, "code": completed_code,
            "why": f"{on} of {active} active learners are on {completed_code} or newer, after its "
                   f"{limits['watch_days']}-day watch"}


# ====================================================================================== Play facts

def code_of(r):
    return None if r is None else max(int(c) for c in r["versionCodes"])


def native_changed(paths, sha_from, sha_to):
    """Whether native code changed between two commits; a doubt counts as a change (native code can't be
    taken back)."""
    if not paths:
        return False
    if not sha_from or not sha_to:
        return True
    r = subprocess.run(["git", "diff", "--no-renames", "--name-only", sha_from, sha_to, "--", *paths],
                       capture_output=True, text=True)
    return r.returncode != 0 or bool(r.stdout.strip())


def health_state(gh, app, limits, t):
    """"off" without the hourly health check, else "ok", "fail" or "stale" from its newest run on main."""
    if not app.get("health"):
        return "off"
    workflow = app["health"].get("workflow", "health.yml")
    try:
        runs = gh.call("GET", f"/actions/workflows/{workflow}/runs?branch=main&status=completed&per_page=1"
                       ).get("workflow_runs") or []
    except SystemExit:
        return "stale"
    if not runs:
        return "stale"
    if hours_between(parse_time(runs[0]["updated_at"]), t) > limits["health_fresh_hours"]:
        return "stale"
    return "ok" if runs[0]["conclusion"] == "success" else "fail"


def play_facts(app, gh, log, play, frozen, held, t, usage_client=None, crash_client=None, share_reader=None):
    limits = app["limits"]
    tracks = play.tracks()
    entries = log.entries()
    notes = []

    def newest(releases, status):
        found = [r for r in releases if r.get("status") == status and r.get("versionCodes")]
        return max(found, key=code_of, default=None)

    def upload(code):
        return next((e for e in entries if e["event"] == "upload" and e.get("code") == code), {})

    internal_r = newest(tracks.get("internal", []), "completed")
    production = tracks.get("production", [])
    rolling_r, completed_r = newest(production, "inProgress"), newest(production, "completed")
    halted = [code_of(r) for r in production if r.get("status") == "halted" and r.get("versionCodes")]

    internal = None
    if internal_r:
        code = code_of(internal_r)
        seen = [e for e in entries if e["event"] == "internal" and e.get("code") == code]
        if not seen:
            log.add("internal", code=code)
            notes.append(f"First saw build {code} on internal now: its tester hours count from now.")
        internal = {"code": code, "since": seen[-1]["at"] if seen else t}

    rolling = stage_since = rolling_since = None
    if rolling_r:
        rolling = {"code": code_of(rolling_r), "fraction": float(rolling_r.get("userFraction", 0))}
        stages = [e for e in entries if e["event"] == "stage" and e.get("code") == rolling["code"]]
        here = [e for e in stages if abs(float(e.get("fraction", -1)) - rolling["fraction"]) < 1e-9]
        if not here:
            log.add("stage", code=rolling["code"], fraction=rolling["fraction"], by="seen")
            notes.append(f"Build {rolling['code']} at {stage_name(rolling['fraction'])} was set outside the gate: "
                         "its stage hours count from now.")
        stage_since = here[0]["at"] if here else t
        rolling_since = stages[-1]["at"] if stages else stage_since

    completed = completed_since = None
    if completed_r:
        completed = {"code": code_of(completed_r)}
        firsts = [e for e in entries if e["event"] == "stage" and e.get("code") == completed["code"]]
        done = [e for e in firsts if float(e.get("fraction", 0)) >= 1]
        if done:
            completed_since = done[0]["at"]
        else:
            log.add("stage", code=completed["code"], fraction=1.0, by="seen")
            completed_since = t
            notes.append(f"Build {completed['code']} reached everyone outside the gate: its "
                         f"{limits['watch_days']}-day watch counts from now.")
        if not rolling:
            rolling_since = firsts[-1]["at"] if firsts else completed_since
    # The production build before the one everyone has, for comparisons in its watch.
    reached = sorted({e["code"] for e in entries if e["event"] == "stage" and float(e.get("fraction", 0)) >= 1
                      and completed and e.get("code") is not None and e["code"] < completed["code"]})
    before = reached[-1] if reached else None

    vitals = {}
    for code, since in [((rolling or {}).get("code"), rolling_since), ((completed or {}).get("code"), completed_since)]:
        if code is not None and since is not None and code not in vitals:
            vitals[code] = play.vitals(code, since)

    # The build being judged, the build it is compared with, and since when.
    if rolling:
        judged, prev, since = rolling["code"], (completed or {}).get("code"), rolling_since
    elif completed and completed_since and hours_between(completed_since, t) < limits["watch_days"] * 24:
        judged, prev, since = completed["code"], before, rolling_since or completed_since
    else:
        judged, prev, since = (internal or {}).get("code"), (completed or {}).get("code"), (internal or {}).get("since")

    usage, usage_ok = None, True
    if usage_client is not None and judged is not None and since is not None:
        try:
            usage = usage_client.builds([judged, prev], since, t)
        except Exception as e:  # noqa: BLE001 (UsageError, or a network error)
            usage, usage_ok = {}, False
            notes.append(f"Learner data couldn't be read ({e}): no learner minimum can pass, and stuck learners "
                         "can't be judged.")

    crash = None
    if crash_client is not None and judged is not None and prev is not None and since is not None:
        name, name0 = upload(judged).get("version_name"), upload(prev).get("version_name")
        if name and name0:
            new = crash_client.build(f"{name} ({judged})", since, t)
            old = crash_client.build(f"{name0} ({prev})", since, t)
            crash = {"new": new, "old": old}
            if new is None or old is None:
                notes.append(f"Crashlytics couldn't be read: {crash_client.problem}.")
        else:
            notes.append("Crashlytics needs each build's version name, which the kit's upload records; a build "
                         "uploaded another way can't be looked up.")

    native = False
    if limits.get("native_paths") and rolling:
        native = native_changed(limits["native_paths"], upload(prev).get("sha") if prev else None,
                                upload(rolling["code"]).get("sha"))

    blockers = gh.blockers()
    min_build = None
    if app.get("min_build") and completed:
        already = max([e["code"] for e in entries if e["event"] == "min_build" and e.get("code")], default=None)
        share = None
        if share_reader and completed_since and hours_between(completed_since, t) >= limits["watch_days"] * 24:
            try:
                share = share_reader(completed["code"], app["min_build"].get("days", 3))
            except Exception:  # noqa: BLE001
                share = None
        min_build = decide_min_build(limits, app["min_build"], completed["code"], completed_since, t, share,
                                     already, blockers)

    return {"now": t, "frozen": frozen, "held": held, "health": health_state(gh, app, limits, t),
            "blockers": blockers, "internal": internal,
            "production": {"rolling": rolling, "completed": completed, "halted": halted, "before": before},
            "stage_since": stage_since, "rolling_since": rolling_since, "completed_since": completed_since,
            "vitals": vitals, "usage": usage, "usage_ok": usage_ok, "crash": crash, "crashlytics": crash_client is not None,
            "native": native, "min_build": min_build, "notes": notes}


def play_apply(play, log, d, commit):
    """Takes (commit) or rehearses the decision on Play. Re-reads production in the same edit and changes
    nothing if it no longer stands where the decision saw it."""
    code, action = str(d["code"]), d["action"]

    def change(releases):
        mine = [r for r in releases if code in [str(c) for c in r.get("versionCodes", [])]]
        if action == "start":
            if mine or any(r.get("status") == "inProgress" for r in releases):
                raise SystemExit("Production changed since the check; nothing was sent.")
            keep = [r for r in releases if r.get("status") == "completed"]
            new = {"versionCodes": [code], "name": d.get("name") or code}
            if d.get("notes"):
                new["releaseNotes"] = d["notes"]
            if d["to"] >= 1:
                return [dict(new, status="completed")]
            return keep + [dict(new, status="inProgress", userFraction=d["to"])]
        if action == "widen":
            if not any(r.get("status") == "inProgress" and abs(float(r.get("userFraction", 0)) - d["from"]) < 1e-9
                       for r in mine):
                raise SystemExit("Production changed since the check; nothing was sent.")
            out = []
            for r in releases:
                if r.get("status") == "inProgress" and r in mine:
                    r = dict(r)
                    if d["to"] >= 1:
                        r["status"] = "completed"
                        r.pop("userFraction", None)
                    else:
                        r["userFraction"] = d["to"]
                    out.append(r)
                elif d["to"] >= 1 and r.get("status") == "completed":
                    continue  # the new build replaces it for everyone
                else:
                    out.append(r)
            return out
        if action == "halt":
            if not any(r.get("status") in ("inProgress", "completed") for r in mine):
                raise SystemExit("Production changed since the check; nothing was sent.")
            return [dict(r, status="halted") if r in mine and r.get("status") in ("inProgress", "completed")
                    else r for r in releases]
        raise ValueError(action)

    play.change_track("production", change, commit=commit)
    if commit:
        if action == "halt":
            log.add("halt", code=int(code))
        else:
            log.add("stage", code=int(code), fraction=d["to"], by="gate")


def play_start_details(play, d):
    """The release name and notes a start carries over from the internal release."""
    if d["action"] != "start":
        return d
    internal = play.tracks().get("internal", [])
    r = next((r for r in internal if str(d["code"]) in [str(c) for c in r.get("versionCodes", [])]), {})
    return dict(d, name=r.get("name"), notes=r.get("releaseNotes"))


def min_build_apply(app, log, d, commit):
    """Raises the app's minimum build where its row says (min_build.apply): "report" says so only;
    "supabase-secret" sets a Supabase function secret, as Ella's ELLA_MIN_BUILD. Never lowers it: the gate
    only offers a build above the last it set."""
    cfg = app["min_build"]
    how = cfg.get("apply", "report")
    if not commit:
        return
    if how == "supabase-secret":
        import os
        import urllib.request
        token = os.environ.get("SUPABASE_ACCESS_TOKEN", "")
        if not token:
            raise SystemExit("SUPABASE_ACCESS_TOKEN is not set, so the minimum build wasn't raised.")
        body = json.dumps([{"name": cfg["secret"], "value": str(d["code"])}]).encode()
        req = urllib.request.Request(f"https://api.supabase.com/v1/projects/{cfg['project_ref']}/secrets", data=body,
                                     method="POST", headers={"Authorization": f"Bearer {token}",
                                                             "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60):
            pass
    log.add("min_build", code=int(d["code"]), apply=how)


# ================================================================================== desktop facts

def desktop_facts(app, gh, log, frozen, held, t, usage_client=None):
    limits = app["limits"]
    rel = [{"id": r["id"], "tag": r["tag_name"], "prerelease": r["prerelease"], "draft": r["draft"],
            "published_at": parse_time(r.get("published_at"))} for r in gh.pages("/releases", limit=100)]
    try:
        latest_tag = gh.call("GET", "/releases/latest").get("tag_name")
    except SystemExit:
        latest_tag = None
    promoted, notes = {}, []
    for e in reversed(log.entries()):  # oldest first, so the newest promotion of a tag wins
        if e["event"] == "promote":
            promoted[e["tag"]] = e["at"]
    if latest_tag and latest_tag not in promoted:
        r = next((r for r in rel if r["tag"] == latest_tag), None)
        if r and r["published_at"]:
            promoted[latest_tag] = r["published_at"]
            notes.append(f"{latest_tag} was made latest outside the gate: its watch counts from its publication.")
    usage = None
    if usage_client is not None:
        live = [r for r in rel if not r["draft"] and re.search(r"\d", r["tag"])]
        newest = sorted(live, key=lambda r: version_key(r["tag"]))[-3:]
        since = min((r["published_at"] for r in newest if r["published_at"]), default=None)
        if newest and since:
            try:
                usage = usage_client.builds([build_of(r["tag"]) for r in newest], since, t)
            except Exception as e:  # noqa: BLE001
                usage = {}
                notes.append(f"Learner data couldn't be read ({e}).")
    return {"now": t, "frozen": frozen, "held": held, "health": health_state(gh, app, limits, t),
            "blockers": gh.blockers(), "releases": rel, "latest_tag": latest_tag, "promoted_at": promoted,
            "usage": usage, "notes": notes}


def desktop_apply(gh, log, facts, d):
    by_tag = {r["tag"]: r for r in facts["releases"]}
    if d["action"] == "promote":
        gh.call("PATCH", f"/releases/{by_tag[d['tag']]['id']}", {"prerelease": False, "make_latest": "true"})
        log.add("promote", tag=d["tag"])
    elif d["action"] == "halt":
        gh.call("PATCH", f"/releases/{by_tag[d['back_to']]['id']}", {"make_latest": "true"})
        gh.call("PATCH", f"/releases/{by_tag[d['tag']]['id']}", {"prerelease": True, "make_latest": "false"})
        log.add("halt", tag=d["tag"], back_to=d["back_to"])


# ========================================================================================= report

def what(d):
    act = d["action"]
    if act == "start":
        return f"send build {d['code']} to production at {stage_name(d['to'])}"
    if act == "widen":
        return f"widen build {d['code']} from {stage_name(d['from'])} to {stage_name(d['to'])}"
    if act == "halt":
        return (f"halt build {d['code']}" if "code" in d else
                f"put {d['tag']} back to a prerelease and make {d['back_to']} latest again")
    if act == "promote":
        return f"make {d['tag']} the latest release for every installed copy"
    return f"make {d['code']} the lowest build the app asks for"


def report(app, facts, d, mode, done):
    lines = [f"## Release gate: {app.get('name', app['key'])} ({app['platform']}, {mode})", ""]
    if d["action"] == "none":
        lines.append(f"**No step now.** {d.get('waiting', '').capitalize()}.")
    else:
        verb = "Done" if done else ("Would" if mode == "dry-run" else "Decided")
        lines.append(f"**{verb}: {what(d)}.**")
    if d.get("reasons"):
        lines += ["", "Why:" if d["action"] != "none" else "Waiting for:"] + [f"- {r}" for r in d["reasons"]]
    if facts.get("notes"):
        lines += [""] + [f"> {n}" for n in facts["notes"]]
    signals = [f"health check {facts.get('health', 'off')}"]
    for b, u in sorted((facts.get("usage") or {}).items()):
        signals.append(f"{b}: {plural(u['learners'], 'learner')}, {plural(u['sessions'], 'session')}, "
                       f"{u['stuck']} of {u['judged']} stuck")
    for code, v in (facts.get("vitals") or {}).items():
        rate = lambda x: "no data" if x is None else f"{x:.2%}"  # noqa: E731
        signals.append(f"Play on {code}: crash {rate(v.get('crash_rate'))}, ANR {rate(v.get('anr_rate'))}, "
                       f"{v.get('users', 0)} user-days")
    crash = facts.get("crash")
    if crash and crash.get("new") and crash.get("old"):
        signals.append(f"Crashlytics: {crash['new']['crashed']} of {crash['new']['users']} phones crashed "
                       f"(build before: {crash['old']['crashed']} of {crash['old']['users']})")
    lines += ["", "Signals: " + "; ".join(signals) + "."]
    if facts.get("blockers"):
        lines += ["", "Open blockers: " + ", ".join(f"#{b['number']} {b['title']}" for b in facts["blockers"])]
    return "\n".join(lines) + "\n"


def jsonable(x):
    if isinstance(x, dict):
        return {k: jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, set, tuple)):
        return [jsonable(v) for v in x]
    if hasattr(x, "isoformat"):
        return iso(x)
    return x


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--repo", required=True)
    p.add_argument("--registry", default="")
    p.add_argument("--frozen", default="false")
    p.add_argument("--held", default="")
    p.add_argument("--report", default="")
    p.add_argument("--decision", default="")
    p.add_argument("--ref", default="main", help="the app repo's default branch")
    p.add_argument("--no-apply", action="store_true", help="decide and report only (the daily summary)")
    a = p.parse_args()

    app = app_for(load_registry(a.registry or None), a.repo)
    limits, mode = app["limits"], app["mode"]
    gh = GitHub(a.repo)
    log = Log(gh, ref=a.ref)
    t = now()
    frozen = a.frozen.strip().lower() == "true"
    held = {h.strip() for h in a.held.split(",") if h.strip()}
    usage_client = None
    if app.get("usage"):
        from usage import Usage
        usage_client = Usage(app["usage"]["url"])

    done = False
    if app["platform"] == "play":
        from play import Play
        play = Play(app["package"])
        crash_client = None
        if app.get("crashlytics"):
            from crash import Crashlytics
            crash_client = Crashlytics(app["crashlytics"]["project"], app["crashlytics"]["app"])
        facts = play_facts(app, gh, log, play, frozen, held, t, usage_client, crash_client,
                           usage_client.share if usage_client else None)
        d = decide_play(limits, facts)
        if not a.no_apply and d["action"] == "min_build":
            min_build_apply(app, log, d, commit=(mode == "auto"))
            done = mode == "auto"
        elif not a.no_apply and d["action"] != "none":
            d = play_start_details(play, d)
            play_apply(play, log, d, commit=(mode == "auto"))  # dry-run: Play validates, nothing changes
            done = mode == "auto"
    else:
        facts = desktop_facts(app, gh, log, frozen, held, t, usage_client)
        d = decide_desktop(limits, facts)
        if not a.no_apply and d["action"] != "none" and mode == "auto":
            desktop_apply(gh, log, facts, d)
            done = True

    text = report(app, facts, d, mode, done)
    print(text)
    if a.report:
        Path(a.report).write_text(text, encoding="utf-8")
    if a.decision:
        Path(a.decision).write_text(json.dumps(jsonable(dict(d, mode=mode, done=done, app=app.get("name", app["key"]),
                                                             health=facts.get("health"))), indent=2),
                                    encoding="utf-8")


if __name__ == "__main__":
    main()
