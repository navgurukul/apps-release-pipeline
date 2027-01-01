"""The hourly health check, from Ella's (ella_mobile app/tool/health_check.py), for any app: each check runs when
the app's row turns it on (`health` in registry/apps.toml).

  urls      each address answers (2xx, or a status the row lists as ok), tried twice
  activity  learners still start sessions: the last hours against the same hours on earlier weeks (needs usage)
  deepseek  the DeepSeek account still has money for answers (DEEPSEEK_BALANCE_KEY, a key kept for reading it)
  expiry    no secret the releases use runs out soon: the repo variable SECRET_EXPIRY, one NAME=YYYY-MM-DD a
            line (dates, never secrets). One running out within 14 days warns; one past its date fails.

  python -I tools/health.py --repo navgurukul/crumbs [--registry registry/apps.toml] [--report report.md]

Exits 1 when a check fails, so the run shows red, and the release gate holds every step forward while the
newest run is red or older than health_fresh_hours. Writes `send`, `text` and `optional` (GITHUB_OUTPUT): Slack
hears when the health turns bad, every six hours while it stays bad, and when it is good again. Only that last one is
optional: with no webhook it must not fail a healthy run, or the next run would find a failure before it and fail too.
"""
import argparse
import datetime as dt
import json
import os
import statistics
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kit import GitHub, app_for, load_registry, now, out  # noqa: E402

PASS, FAIL, WARN, SKIP = "pass", "fail", "warn", "skip"
ACTIVITY = {"hours": 3, "weeks": [1, 2, 3], "min_expected": 15, "min_share": 0.4}
DEEPSEEK_MIN = {"USD": 10, "CNY": 70}
WARN_DAYS = 14
REPEAT_RUNS = 6
BACK_TO_NORMAL = "🟢 *Back to normal*"


def judge_activity(cfg, now_count, earlier):
    """Fails only on a clear drop at a time of day that usually has enough sessions to tell."""
    expected = statistics.median(earlier) if earlier else 0
    if expected < cfg["min_expected"]:
        return {"name": "Learner activity", "result": SKIP,
                "why": f"{now_count} sessions in the last {cfg['hours']} hours; too few at this time of day to judge"}
    ok = now_count >= cfg["min_share"] * expected
    return {"name": "Learner activity", "result": PASS if ok else FAIL,
            "why": f"{now_count} sessions in the last {cfg['hours']} hours against {expected:g} usually"}


def judge_balance(balances):
    """balances: [{"currency", "total_balance"}] as DeepSeek answers."""
    low = [f"{b['currency']} {b['total_balance']}" for b in balances
           if b.get("currency") in DEEPSEEK_MIN and float(b.get("total_balance") or 0) < DEEPSEEK_MIN[b["currency"]]]
    known = [b for b in balances if b.get("currency") in DEEPSEEK_MIN]
    if not known:
        return {"name": "DeepSeek balance", "result": FAIL, "why": "DeepSeek gave no balance in USD or CNY"}
    if len(low) == len(known):
        return {"name": "DeepSeek balance", "result": FAIL, "why": "low: " + ", ".join(low) + ". Top it up."}
    return {"name": "DeepSeek balance", "result": PASS,
            "why": ", ".join(f"{b['currency']} {b['total_balance']}" for b in known)}


def judge_expiry(text, today):
    rows, worst = [], PASS
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, day = line.partition("=")
        try:
            left = (dt.date.fromisoformat(day.strip()) - today).days
        except ValueError:
            rows.append(f"{name.strip()}: date {day.strip()!r} isn't YYYY-MM-DD")
            worst = FAIL
            continue
        if left < 0:
            rows.append(f"{name.strip()} ran out on {day.strip()}")
            worst = FAIL
        elif left <= WARN_DAYS:
            rows.append(f"{name.strip()} runs out in {left} days ({day.strip()})")
            worst = worst if worst == FAIL else WARN
    if not rows:
        return {"name": "Secrets", "result": PASS, "why": "none runs out in the next 14 days"}
    return {"name": "Secrets", "result": worst, "why": "; ".join(rows) + ". Renew it and update SECRET_EXPIRY."}


def check_url(entry):
    url = entry["url"] if isinstance(entry, dict) else entry
    ok = set(entry.get("ok", [])) if isinstance(entry, dict) else set()
    status = None
    for attempt in range(2):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "navgurukul-apps-release-pipeline"}),
                                        timeout=30) as r:
                status = r.status
        except urllib.error.HTTPError as e:
            status = e.code
        except (urllib.error.URLError, TimeoutError) as e:
            status = f"no answer ({type(e).__name__})"
        if (isinstance(status, int) and (200 <= status < 300 or status in ok)):
            return {"name": url, "result": PASS, "why": f"answered {status}"}
        if attempt == 0:
            time.sleep(20)
    return {"name": url, "result": FAIL, "why": f"answered {status}"}


def deepseek_balance():
    key = os.environ.get("DEEPSEEK_BALANCE_KEY", "")
    if not key:
        return {"name": "DeepSeek balance", "result": FAIL, "why": "DEEPSEEK_BALANCE_KEY is not set"}
    req = urllib.request.Request("https://api.deepseek.com/user/balance",
                                 headers={"Authorization": f"Bearer {key}", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return judge_balance(json.loads(r.read()).get("balance_infos") or [])
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        return {"name": "DeepSeek balance", "result": FAIL, "why": f"couldn't be read ({type(e).__name__})"}


def run_checks(app, t):
    h = app.get("health") or {}
    rows = [check_url(u) for u in h.get("urls", [])]
    if h.get("activity"):
        from usage import Usage
        try:
            cfg = dict(ACTIVITY, **h.get("activity_limits", {}))
            got, earlier = Usage(app["usage"]["url"]).activity(cfg["hours"], cfg["weeks"])
            rows.append(judge_activity(cfg, got, earlier))
        except Exception as e:  # noqa: BLE001
            rows.append({"name": "Learner activity", "result": FAIL, "why": f"learner data couldn't be read ({e})"})
    if h.get("deepseek"):
        rows.append(deepseek_balance())
    if h.get("expiry"):
        rows.append(judge_expiry(os.environ.get("SECRET_EXPIRY", ""), t.date()))
    return rows


def message(app, rows, previous):
    """What Slack hears. previous: conclusions of the runs before this one, newest first."""
    failed = [r for r in rows if r["result"] == FAIL]
    warned = [r for r in rows if r["result"] == WARN]
    name = app.get("name", app["key"])
    bad_before = previous[:1] == ["failure"]
    if failed:
        streak = next((i for i, c in enumerate(previous) if c != "failure"), len(previous))
        if bad_before and streak % REPEAT_RUNS:
            return ""
        lines = [f"🔴 *Needs you* · Health · {name}", f"*{'Still failing' if bad_before else 'A health check failed'}: "
                 "releases wait until it passes.*"]
        lines += [f"• {r['name']}: {r['why']}" for r in failed]
        return "\n".join(lines)
    if bad_before:
        return f"{BACK_TO_NORMAL} · Health · {name}\n*Every health check passes again.*"
    if warned and (dt.datetime.now(dt.timezone.utc).hour == 3):  # once a day
        return "\n".join([f"🟡 *Soon* · Health · {name}"] + [f"• {r['name']}: {r['why']}" for r in warned])
    return ""


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--repo", required=True)
    p.add_argument("--registry", default="")
    p.add_argument("--report", default="")
    a = p.parse_args()
    app = app_for(load_registry(a.registry or None), a.repo)
    rows = run_checks(app, now())
    if not rows:
        print("::warning::This app's row turns on no health check.")
    previous = []
    try:
        wf = (app.get("health") or {}).get("workflow", "health.yml")
        runs = GitHub(a.repo).call("GET", f"/actions/workflows/{wf}/runs?branch=main&status=completed&per_page=12")
        previous = [r["conclusion"] for r in runs.get("workflow_runs") or []]
    except SystemExit:
        pass
    mark = {PASS: "✅", FAIL: "❌", WARN: "⚠️", SKIP: "➖"}
    text = "\n".join([f"## Health: {app.get('name', app['key'])}", ""] +
                     [f"- {mark[r['result']]} **{r['name']}**: {r['why']}" for r in rows]) + "\n"
    print(text)
    if a.report:
        Path(a.report).write_text(text, encoding="utf-8")
    tell = message(app, rows, previous)
    out("send", str(bool(tell)).lower())
    out("text", tell or "-")
    out("optional", str(tell.startswith(BACK_TO_NORMAL)).lower())
    if any(r["result"] == FAIL for r in rows):
        sys.exit(1)


if __name__ == "__main__":
    main()
