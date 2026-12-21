"""Crashlytics for the gate, as Ella's store gate reads it (ella_mobile app/tool/store_rollout.py): the phones
Crashlytics saw on a build and those that crashed, and the crashes by name.

An app with Firebase Crashlytics sets `crashlytics = { project = "<project number>", app = "<Firebase app id>" }`
in its registry row (neither is a secret: both ship in the app). The key is CRASHLYTICS_SERVICE_ACCOUNT, or else
the Play key again; it needs the Firebase Crashlytics Viewer role on the Firebase project.
"""
import json
import os
import time

TRIES = 4
CLOUD = "https://www.googleapis.com/auth/cloud-platform"


def summary_of(data):
    groups = (data or {}).get("groups") or [{}]
    metrics = (groups[0].get("metrics") or [{}])[0]
    return {"users": int(metrics.get("totalUsersCount") or 0), "crashed": int(metrics.get("impactedUsersCount") or 0)}


def issues_of(data):
    out = []
    for group in (data or {}).get("groups") or []:
        issue, metrics = group.get("issue") or {}, (group.get("metrics") or [{}])[0]
        out.append({"id": issue.get("id") or "", "title": issue.get("title") or "",
                    "subtitle": issue.get("subtitle") or "", "users": int(metrics.get("impactedUsersCount") or 0)})
    return out


class Crashlytics:
    def __init__(self, project, app):
        self.base = f"https://firebasecrashlytics.googleapis.com/v1alpha/projects/{project}/apps/{app}/reports"
        self.problem = ""
        self._s = None

    def session(self):
        if self._s is None:
            raw = (os.environ.get("CRASHLYTICS_SERVICE_ACCOUNT") or os.environ.get("PLAY_SERVICE_ACCOUNT") or "").strip()
            if not raw:
                raise RuntimeError("no service account key is set")
            from google.auth.transport.requests import AuthorizedSession
            from google.oauth2 import service_account
            self._s = AuthorizedSession(service_account.Credentials.from_service_account_info(json.loads(raw), scopes=[CLOUD]))
        return self._s

    def report(self, name, version, since, until, types, size):
        """One report, or None when Crashlytics can't be read (self.problem says why); after one failure
        nothing more is asked in this run."""
        from kit import iso
        if self.problem:
            return None
        params = [("filter.interval.start_time", iso(since)), ("filter.interval.end_time", iso(until)),
                  ("filter.version.display_names", version), ("page_size", str(size))]
        params += [("filter.issue.error_types", t) for t in types]
        try:
            s = self.session()
            for attempt in range(1, TRIES + 1):
                r = s.get(f"{self.base}/{name}", params=params, timeout=30)
                if r.status_code == 200:
                    time.sleep(2)  # Crashlytics answers "internal error" when asked too fast
                    return r.json()
                if r.status_code not in (429, 500, 502, 503, 504) or attempt == TRIES:
                    self.problem = f"Crashlytics answered {r.status_code}"
                    return None
                time.sleep(10 * attempt)
        except Exception as e:  # noqa: BLE001 (a network error, a key that isn't one)
            self.problem = f"Crashlytics couldn't be asked ({type(e).__name__})"
        return None

    def build(self, version, since, until):
        """{"users", "crashed", "issues"} for one build ("1.0.3 (42)"), or None."""
        summary = self.report("appSummary", version, since, until, ["FATAL"], 5)
        issues = self.report("topIssues", version, since, until, ["FATAL", "ANR"], 100)
        if summary is None or issues is None:
            return None
        return dict(summary_of(summary), issues=issues_of(issues))
