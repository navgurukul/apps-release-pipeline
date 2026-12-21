"""The release gate: reads where an app's release stands, decides the next step, and takes it.

Plain code and plain rules, no AI in the go/no-go. Each hourly run reads the facts, decides one step and,
with the app's mode set to "auto" in registry/apps.toml, takes it. In "dry-run" it takes nothing: it says
what it would do, and for Play it asks Play whether the change would go through (an edit validated, not
committed).

Play apps (platform "play"):
  - start:  the newest internal build goes to production at the first stage once it has been on internal
            for tester_hours, with no open blocker issue, the health command not failing, releases not
            frozen, inside the window.
  - widen:  a rollout moves to the next stage (20% -> 50% -> everyone) once it has had that stage's hours,
            with the same conditions.
  - halt:   at any hour, a rollout or a build that reached everyone in the last watch_days is halted when
            a blocker issue was opened after it reached production, or Play's crash or ANR rate for it is
            over the limit with at least min_users user-days of data.

Desktop (Tauri) apps (platform "desktop-tauri"), released as GitHub releases that installed copies poll:
  - promote: the newest prerelease becomes the latest release (every installed copy updates to it) once
             it has been out for tester_hours, under the same conditions as a Play start.
  - halt:    a latest release promoted in the last watch_days with a blocker opened after its promotion is
             put back to a prerelease and the stable release before it is made latest again, so copies
             that haven't updated stay where they are. Copies that already updated keep it: ship a fix.

A blocker is an open issue in the app's repo with the label `blocker` (people and the QA agent open them).
Releases are frozen while the repo variable RELEASE_FREEZE is "true"; halts still go.

  python -I tools/gate.py --repo navgurukul/tidbit-mobile [--registry registry/apps.toml]
      [--health ok|fail|none] [--frozen true|false] [--report report.md] [--decision decision.json]

Environment: GH_TOKEN (the app repo's token: issues read, deployments write, contents write for desktop),
PLAY_SERVICE_ACCOUNT for Play apps.
"""
import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kit import GitHub, Log, app_for, hours_between, in_window, iso, load_registry, now, parse_time  # noqa: E402


def stage_name(f):
    return "everyone" if f >= 1 else f"{f * 100:g}%"


# ============================================================================== decisions (pure)

def common_holds(limits, facts):
    """Reasons a step forward can't be taken now, shared by every platform. Empty: nothing holds it."""
    holds = []
    if facts["frozen"]:
        holds.append("releases are frozen (repo variable RELEASE_FREEZE)")
    if facts["health"] == "fail":
        holds.append("the app's health command failed")
    if facts["blockers"]:
        nums = ", ".join(f"#{b['number']}" for b in facts["blockers"])
        holds.append(f"open blocker issue(s): {nums}")
    if not in_window(limits["window"], facts["now"]):
        w = limits["window"]
        holds.append(f"outside the release window ({'/'.join(w['days'])} {w['from_hour_ist']}:00-"
                     f"{w['to_hour_ist']}:00 IST)")
    return holds


def blockers_since(facts, since):
    return [b for b in facts["blockers"] if since and b["created_at"] >= since]


def bad_vitals(limits, v):
    """Why the vitals fail, or None. Below min_users user-days they never fail: too little data."""
    if not v or v.get("users", 0) < limits["min_users"]:
        return None
    if v.get("crash_rate") is not None and v["crash_rate"] > limits["crash_rate_max"]:
        return f"crash rate {v['crash_rate']:.2%} over {limits['crash_rate_max']:.2%} ({v['users']} user-days)"
    if v.get("anr_rate") is not None and v["anr_rate"] > limits["anr_rate_max"]:
        return f"ANR rate {v['anr_rate']:.2%} over {limits['anr_rate_max']:.2%} ({v['users']} user-days)"
    return None


def stage_index(stages, fraction):
    """The index of the stage a rollout is at: the largest stage at or below its fraction."""
    at = [i for i, s in enumerate(stages) if s <= fraction + 1e-9]
    return at[-1] if at else 0


def decide_play(limits, facts):
    """facts: now, frozen, health, blockers, internal {code, since}, production {completed, rolling, halted},
    rolling_since, stage_since, completed_since, vitals {code: {...}}. Returns the decision dict."""
    t, stages, prod = facts["now"], limits["stages"], facts["production"]
    rolling, completed = prod.get("rolling"), prod.get("completed")
    none = {"action": "none", "reasons": []}

    if rolling:
        code, fraction = rolling["code"], rolling["fraction"]
        new = blockers_since(facts, facts.get("rolling_since"))
        bad = bad_vitals(limits, facts["vitals"].get(code))
        if new or bad:
            why = ([f"blocker #{b['number']} opened after it reached production: {b['title']}" for b in new]
                   + ([bad] if bad else []))
            return {"action": "halt", "code": code, "from": fraction, "reasons": why}
        holds = common_holds(limits, facts)
        i = stage_index(stages, fraction)
        need = limits["stage_hours"][min(i, len(limits["stage_hours"]) - 1)]
        had = hours_between(facts["stage_since"], t) if facts.get("stage_since") else 0
        if had < need:
            holds.append(f"{had:.0f} of {need} hours at {stage_name(fraction)}")
        if holds:
            return dict(none, waiting=f"build {code} at {stage_name(fraction)}", reasons=holds)
        to = next(s for s in stages if s > fraction + 1e-9)
        return {"action": "widen", "code": code, "from": fraction, "to": to,
                "reasons": [f"{had:.0f} hours at {stage_name(fraction)} with no blocker"]}

    # The build everyone has, in its watch.
    if completed and facts.get("completed_since") and \
            hours_between(facts["completed_since"], t) < limits["watch_days"] * 24:
        code = completed["code"]
        new = blockers_since(facts, facts.get("rolling_since") or facts["completed_since"])
        bad = bad_vitals(limits, facts["vitals"].get(code))
        if new or bad:
            why = ([f"blocker #{b['number']} opened after it reached production: {b['title']}" for b in new]
                   + ([bad] if bad else []))
            return {"action": "halt", "code": code, "from": 1.0, "reasons": why}

    internal = facts.get("internal") or {}
    ahead = [c for c in [(completed or {}).get("code")] + prod.get("halted", []) if c is not None]
    cand = internal.get("code")
    if cand is None or (ahead and cand <= max(ahead)):
        halted = [c for c in prod.get("halted", []) if c is not None]
        if halted and (cand is None or cand <= max(halted)):
            return dict(none, waiting=f"build {max(halted)} is halted: a person decides, or a newer build "
                                      "reaches internal", reasons=[])
        return dict(none, waiting="no internal build newer than production", reasons=[])
    holds = common_holds(limits, facts)
    had = hours_between(internal["since"], t) if internal.get("since") else 0
    if had < limits["tester_hours"]:
        holds.append(f"{had:.0f} of {limits['tester_hours']} hours on internal testing")
    if holds:
        return dict(none, waiting=f"build {cand} on internal", reasons=holds)
    return {"action": "start", "code": cand, "from": 0.0, "to": stages[0],
            "reasons": [f"{had:.0f} hours on internal testing with no blocker"]}


def version_key(tag):
    nums = re.findall(r"\d+", tag)
    return tuple(int(n) for n in nums) if nums else (0,)


def decide_desktop(limits, facts):
    """facts: now, frozen, health, blockers, releases [{tag, prerelease, draft, published_at}], latest_tag,
    promoted_at {tag: time}. Returns the decision dict."""
    t = facts["now"]
    # Version tags only: a rolling feed release such as `testers` is never a candidate.
    rel = [r for r in facts["releases"] if not r["draft"] and re.search(r"\d", r["tag"])]
    latest = next((r for r in rel if r["tag"] == facts.get("latest_tag")), None)
    none = {"action": "none", "reasons": []}

    if latest:
        since = facts["promoted_at"].get(latest["tag"])
        if since and hours_between(since, t) < limits["watch_days"] * 24:
            new = blockers_since(facts, since)
            if new:
                before = sorted((r for r in rel if not r["prerelease"] and
                                 version_key(r["tag"]) < version_key(latest["tag"])),
                                key=lambda r: version_key(r["tag"]))
                if not before:
                    return dict(none, waiting=f"{latest['tag']} has blocker(s) but no stable release before it "
                                              "to go back to: ship a fix", reasons=[])
                return {"action": "halt", "tag": latest["tag"], "back_to": before[-1]["tag"],
                        "reasons": [f"blocker #{b['number']} opened after it went to everyone: {b['title']}"
                                    for b in new]}

    floor = version_key(latest["tag"]) if latest else (-1,)
    cands = sorted((r for r in rel if r["prerelease"] and version_key(r["tag"]) > floor),
                   key=lambda r: version_key(r["tag"]))
    if not cands:
        return dict(none, waiting="no prerelease newer than the latest release", reasons=[])
    cand = cands[-1]
    holds = common_holds(limits, facts)
    had = hours_between(cand["published_at"], t) if cand.get("published_at") else 0
    if had < limits["tester_hours"]:
        holds.append(f"{had:.0f} of {limits['tester_hours']} hours as a prerelease")
    if holds:
        return dict(none, waiting=f"{cand['tag']} as a prerelease", reasons=holds)
    return {"action": "promote", "tag": cand["tag"],
            "reasons": [f"{had:.0f} hours as a prerelease with no blocker"]}


# ===================================================================================== Play facts

def play_facts(app, gh, log, play, frozen, health, t):
    tracks = play.tracks()
    entries = log.entries()

    def newest(releases, status):
        found = [r for r in releases if r.get("status") == status and r.get("versionCodes")]
        return max(found, key=lambda r: max(int(c) for c in r["versionCodes"]), default=None)

    def code_of(r):
        return None if r is None else max(int(c) for c in r["versionCodes"])

    internal_r = newest(tracks.get("internal", []), "completed")
    production = tracks.get("production", [])
    rolling_r = newest(production, "inProgress")
    completed_r = newest(production, "completed")
    halted = [code_of(r) for r in production if r.get("status") == "halted" and r.get("versionCodes")]
    notes = []

    internal = None
    if internal_r:
        code = code_of(internal_r)
        seen = [e for e in entries if e["event"] == "internal" and e.get("code") == code]
        if not seen:
            log.add("internal", code=code)  # a build that reached internal without the kit's upload
            notes.append(f"First saw build {code} on internal now: its tester hours count from now.")
            since = t
        else:
            since = seen[-1]["at"]
        internal = {"code": code, "since": since}

    rolling = stage_since = rolling_since = None
    if rolling_r:
        rolling = {"code": code_of(rolling_r), "fraction": float(rolling_r.get("userFraction", 0))}
        stages = [e for e in entries if e["event"] == "stage" and e.get("code") == rolling["code"]]
        here = [e for e in stages if abs(float(e.get("fraction", -1)) - rolling["fraction"]) < 1e-9]
        if not here:
            log.add("stage", code=rolling["code"], fraction=rolling["fraction"], by="seen")
            notes.append(f"Build {rolling['code']} at {stage_name(rolling['fraction'])} was set outside the gate: "
                         "its stage hours count from now.")
            stage_since = t
        else:
            stage_since = here[0]["at"]
        rolling_since = stages[-1]["at"] if stages else stage_since

    completed = completed_since = None
    if completed_r:
        completed = {"code": code_of(completed_r)}
        done = [e for e in entries if e["event"] == "stage" and e.get("code") == completed["code"]
                and float(e.get("fraction", 0)) >= 1]
        completed_since = done[0]["at"] if done else None
        if not rolling:
            firsts = [e for e in entries if e["event"] == "stage" and e.get("code") == completed["code"]]
            rolling_since = firsts[-1]["at"] if firsts else completed_since

    vitals = {}
    for code, since in [((rolling or {}).get("code"), rolling_since), ((completed or {}).get("code"), completed_since)]:
        if code is not None and since is not None and code not in vitals:
            vitals[code] = play.vitals(code, since)

    return {"now": t, "frozen": frozen, "health": health, "blockers": gh.blockers(), "internal": internal,
            "production": {"rolling": rolling, "completed": completed, "halted": halted},
            "stage_since": stage_since, "rolling_since": rolling_since, "completed_since": completed_since,
            "vitals": vitals, "notes": notes}


def play_apply(app, play, log, d, commit):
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


# ================================================================================== desktop facts

def desktop_facts(gh, log, frozen, health, t):
    rel = [{"id": r["id"], "tag": r["tag_name"], "prerelease": r["prerelease"], "draft": r["draft"],
            "published_at": parse_time(r.get("published_at"))} for r in gh.pages("/releases", limit=100)]
    try:
        latest_tag = gh.call("GET", "/releases/latest").get("tag_name")
    except SystemExit:
        latest_tag = None
    entries = log.entries()
    promoted = {}
    for e in reversed(entries):  # oldest first, so the newest promotion of a tag wins
        if e["event"] == "promote":
            promoted[e["tag"]] = e["at"]
    notes = []
    if latest_tag and latest_tag not in promoted:
        # Made latest outside the gate (by hand, or published straight to everyone): watch from its publication.
        r = next((r for r in rel if r["tag"] == latest_tag), None)
        if r and r["published_at"]:
            promoted[latest_tag] = r["published_at"]
            notes.append(f"{latest_tag} was made latest outside the gate: its watch counts from its publication.")
    return {"now": t, "frozen": frozen, "health": health, "blockers": gh.blockers(), "releases": rel,
            "latest_tag": latest_tag, "promoted_at": promoted, "notes": notes}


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

def report(app, facts, d, mode, done):
    lines = [f"## Release gate: {app.get('name', app['key'])} ({app['platform']}, {mode})", ""]
    act = d["action"]
    if act == "none":
        lines.append(f"**No step now.** {d.get('waiting', '').capitalize()}.")
    else:
        what = {"start": f"send build {d.get('code')} to production at {stage_name(d.get('to', 0))}",
                "widen": f"widen build {d.get('code')} from {stage_name(d.get('from', 0))} to {stage_name(d.get('to', 0))}",
                "halt": (f"halt build {d.get('code')}" if "code" in d else
                         f"put {d.get('tag')} back to a prerelease and make {d.get('back_to')} latest again"),
                "promote": f"make {d.get('tag')} the latest release for every installed copy"}[act]
        verb = "Done" if done else ("Would" if mode == "dry-run" else "Decided")
        lines.append(f"**{verb}: {what}.**")
    if d.get("reasons"):
        lines += ["", "Why:"] + [f"- {r}" for r in d["reasons"]]
    if facts.get("notes"):
        lines += [""] + [f"> {n}" for n in facts["notes"]]
    if facts.get("blockers"):
        lines += ["", "Open blockers: " + ", ".join(f"#{b['number']} {b['title']}" for b in facts["blockers"])]
    for code, v in (facts.get("vitals") or {}).items():
        rate = lambda x: "no data" if x is None else f"{x:.2%}"  # noqa: E731
        lines.append(f"\nBuild {code} on Play: crash {rate(v.get('crash_rate'))}, ANR {rate(v.get('anr_rate'))}, "
                     f"{v.get('users', 0)} user-days, data to {iso(v.get('covered_until')) or 'none yet'}.")
    return "\n".join(lines) + "\n"


def jsonable(x):
    if isinstance(x, dict):
        return {k: jsonable(v) for k, v in x.items()}
    if isinstance(x, list):
        return [jsonable(v) for v in x]
    if hasattr(x, "isoformat"):
        return iso(x)
    return x


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--repo", required=True)
    p.add_argument("--registry", default="")
    p.add_argument("--health", choices=["ok", "fail", "none"], default="none")
    p.add_argument("--frozen", default="false")
    p.add_argument("--report", default="")
    p.add_argument("--decision", default="")
    p.add_argument("--ref", default="main", help="the app repo's default branch")
    a = p.parse_args()

    app = app_for(load_registry(a.registry or None), a.repo)
    limits, mode = app["limits"], app["mode"]
    gh = GitHub(a.repo)
    log = Log(gh, ref=a.ref)
    t = now()
    frozen = a.frozen.strip().lower() == "true"

    if app["platform"] == "play":
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from play import Play
        play = Play(app["package"])
        facts = play_facts(app, gh, log, play, frozen, a.health, t)
        d = decide_play(limits, facts)
        done = False
        if d["action"] != "none":
            d = play_start_details(play, d)
            play_apply(app, play, log, d, commit=(mode == "auto"))  # dry-run: Play validates, nothing changes
            done = mode == "auto"
    else:
        facts = desktop_facts(gh, log, frozen, a.health, t)
        d = decide_desktop(limits, facts)
        done = False
        if d["action"] != "none" and mode == "auto":
            desktop_apply(gh, log, facts, d)
            done = True

    text = report(app, facts, d, mode, done)
    print(text)
    if a.report:
        Path(a.report).write_text(text, encoding="utf-8")
    if a.decision:
        Path(a.decision).write_text(json.dumps(jsonable(dict(d, mode=mode, done=done, app=app["key"])), indent=2),
                                    encoding="utf-8")


if __name__ == "__main__":
    main()
