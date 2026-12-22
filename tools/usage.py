"""Learner data for the gate and the health check: the usage contract an app can expose.

Ella's gate judges a build on its learners as well as on time: did enough of them use it, and do more of them
get stuck than on the build before. Any app gets the same by answering three GET requests at one HTTPS
address of its own (its row's `usage.url` in registry/apps.toml), most often a Supabase function or an API
route. Each request carries `Authorization: Bearer <USAGE_TOKEN>`, a secret of the app's `play` (or `release`)
environment, and the answer is JSON. Counts are of anonymous learners: no names, no ids leave the app.

  GET <url>/builds?builds=27,28&since=2026-12-20T04:30:00Z&until=2026-12-21T04:30:00Z
      {"builds": {"28": {"learners": 41, "sessions": 130, "judged": 35, "stuck": 2, "last_session": "...Z"},
                  "27": {...}}}
      For each build (Play version code, or desktop version without its v): between since and until,
      learners  people who started at least one session on it;
      sessions  sessions started on it;
      judged    learners old enough to judge (their first session at least an hour before until);
      stuck     of those, learners whose every session failed at its start: what "failed" means is the
                app's own (Ella: opened talks and never spoke; a quiz app: never answered a question);
      last_session  the newest session's time, or null.
      A build nobody used answers zeros (or is left out).
  GET <url>/activity?hours=3&weeks=1,2,3
      {"now": 52, "earlier": [61, 48, 57]}: sessions started in the last `hours`, and in the same hours 1, 2
      and 3 weeks before. The hourly health check calls a clear drop a problem.
  GET <url>/share?build=28&days=3
      {"on_or_above": 410, "active": 520}: learners active in the last `days` days, and those of them on the
      build or a newer one. For the minimum-build step.

An app that can't answer leaves `usage` out of its row; the gate then goes on time, crashes and blockers.
"""
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request


class UsageError(Exception):
    pass


class Usage:
    def __init__(self, url, token=None):
        if not url.startswith("https://"):
            raise UsageError("usage.url must be an https address.")
        self.url = url.rstrip("/")
        self.token = token if token is not None else os.environ.get("USAGE_TOKEN", "")
        if not self.token:
            raise UsageError("USAGE_TOKEN is not set, so learner data can't be read.")

    def get(self, path, params):
        url = f"{self.url}/{path}?{urllib.parse.urlencode(params)}"
        for attempt in range(1, 4):
            req = urllib.request.Request(url, headers={"Authorization": f"Bearer {self.token}",
                                                       "Accept": "application/json",
                                                       "User-Agent": "navgurukul-apps-release-pipeline"})
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    return json.loads(r.read() or b"{}")
            except urllib.error.HTTPError as e:
                if e.code < 500 or attempt == 3:
                    raise UsageError(f"the usage address answered {e.code} to /{path}")
            except (urllib.error.URLError, TimeoutError, ValueError) as e:
                if attempt == 3:
                    raise UsageError(f"the usage address couldn't be read ({type(e).__name__})")
            time.sleep(5 * attempt)

    def builds(self, builds, since, until):
        """{build (str): {learners, sessions, judged, stuck, last_session}} with zeros for a build not given."""
        from kit import iso, parse_time
        builds = [str(b) for b in builds if b is not None]
        if not builds:
            return {}
        got = (self.get("builds", {"builds": ",".join(builds), "since": iso(since), "until": iso(until)})
               .get("builds") or {})
        out = {}
        for b in builds:
            row = got.get(b) or {}
            out[b] = {k: int(row.get(k) or 0) for k in ("learners", "sessions", "judged", "stuck")}
            out[b]["last_session"] = parse_time(row.get("last_session"))
        return out

    def activity(self, hours, weeks):
        got = self.get("activity", {"hours": hours, "weeks": ",".join(str(w) for w in weeks)})
        return int(got.get("now") or 0), [int(x) for x in got.get("earlier") or []]

    def share(self, build, days):
        got = self.get("share", {"build": build, "days": days})
        return int(got.get("on_or_above") or 0), int(got.get("active") or 0)
