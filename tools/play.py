"""Google Play for the Technical OS: upload a bundle to a track, read the tracks and a build's vitals, and
change the production track. Based on Ella's tool/play_release.py and tool/play_rollout.py.

  python -I tools/play.py next-version-code --package org.example.app
      One more than the highest version code Play has seen on any track, for the next build.
  python -I tools/play.py upload app.aab --package org.example.app --track internal --notes-file notes.txt
      [--name "{code} (1.0.3) a1b2c3d4"]   ({code} becomes the bundle's version code)
      Uploads the bundle and makes it the track's live release. A brand-new app, which Play only takes
      as a draft, gets a draft release instead, and the run says so. The notes go out as en-US; with
      --notes-by-language "en-IN: notes.txt" (a line per language) each file goes out in its own language
      and --notes-file isn't used.
  python -I tools/play.py notes "en-IN: notes.txt"
      Checks notes per language and prints them, without asking Play.

The service account key (JSON) comes from PLAY_SERVICE_ACCOUNT. Uploading to testing tracks needs
"Release apps to testing tracks" for the app in Play Console; the gate (tools/gate.py) also needs "Release
to production" and, to read vitals, "View app information"; the Cloud project needs the Google Play
Developer Reporting API turned on. README: Play access.
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kit import UTC  # noqa: E402

MAX_NOTES = 500  # Play's limit per language
LANGUAGE = re.compile(r"[a-z]{2,3}(-[A-Za-z0-9]{2,8})*")  # as Play writes them: en-IN, hi-IN, es-419, fil
TRANSIENT = {429, 500, 502, 503, 504}
ATTEMPTS = 5
PLAY_DAY = dt.timezone(dt.timedelta(hours=-8))  # Play's reporting days are Pacific; -8 is close enough here


def session():
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2 import service_account
    raw = os.environ.get("PLAY_SERVICE_ACCOUNT", "").strip()
    if not raw:
        sys.exit("PLAY_SERVICE_ACCOUNT is not set (README: Play access).")
    creds = service_account.Credentials.from_service_account_info(json.loads(raw), scopes=[
        "https://www.googleapis.com/auth/androidpublisher",
        "https://www.googleapis.com/auth/playdeveloperreporting"])
    return AuthorizedSession(creds)


class PlayError(SystemExit):
    def __init__(self, method, url, status, text):
        super().__init__(f"Play API {method} {url.split('?')[0]} failed: {status} {text[:800]}")
        self.status, self.text = status, text


class Play:
    def __init__(self, package, s=None):
        self.package = package
        self.s = s or session()
        self.api = f"https://androidpublisher.googleapis.com/androidpublisher/v3/applications/{package}"
        self.upload_api = f"https://androidpublisher.googleapis.com/upload/androidpublisher/v3/applications/{package}"
        self.reporting = f"https://playdeveloperreporting.googleapis.com/v1beta1/apps/{package}"

    # A request, tried again with backoff when Google answers 429 or 5xx or the connection drops.
    def call(self, method, url, **kwargs):
        import requests
        kwargs.setdefault("timeout", 120)
        for attempt in range(1, ATTEMPTS + 1):
            if hasattr(kwargs.get("data"), "seek"):
                kwargs["data"].seek(0)
            try:
                r = self.s.request(method, url, **kwargs)
            except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
                if attempt == ATTEMPTS:
                    raise
                problem = type(e).__name__
            else:
                if r.status_code < 300:
                    return r.json() if r.content else {}
                if r.status_code not in TRANSIENT or attempt == ATTEMPTS:
                    raise PlayError(method, url, r.status_code, r.text)
                problem = r.status_code
            wait = 5 * 2 ** (attempt - 1)
            print(f"Play API {method} {url.split('?')[0]}: {problem}, trying again in {wait}s", file=sys.stderr)
            time.sleep(wait)

    def drop(self, edit):
        try:
            self.s.delete(f"{self.api}/edits/{edit}", timeout=60)  # tidies up; an unused edit expires anyway
        except Exception:  # noqa: BLE001
            pass

    def tracks(self):
        """{track name: [releases]}, as Play has them now."""
        edit = self.call("POST", f"{self.api}/edits")["id"]
        try:
            tracks = self.call("GET", f"{self.api}/edits/{edit}/tracks").get("tracks", [])
        finally:
            self.drop(edit)
        return {t["track"]: t.get("releases", []) for t in tracks}

    def next_version_code(self):
        edit = self.call("POST", f"{self.api}/edits")["id"]
        try:
            tracks = self.call("GET", f"{self.api}/edits/{edit}/tracks").get("tracks", [])
            bundles = self.call("GET", f"{self.api}/edits/{edit}/bundles").get("bundles", [])
        finally:
            self.drop(edit)
        codes = [int(c) for t in tracks for r in t.get("releases", []) for c in r.get("versionCodes", [])]
        codes += [int(b["versionCode"]) for b in bundles]
        return max(codes, default=0) + 1

    def upload(self, aab, track, notes, name):
        """Makes the bundle the track's live release. notes: one text, sent as en-US, or {language: text}."""
        edit = self.call("POST", f"{self.api}/edits")["id"]
        with open(aab, "rb") as f:
            bundle = self.call("POST", f"{self.upload_api}/edits/{edit}/bundles?uploadType=media", data=f,
                               headers={"Content-Type": "application/octet-stream"}, timeout=900)
        code = str(bundle["versionCode"])
        release = {"versionCodes": [code], "status": "completed", "name": (name or "{code}").replace("{code}", code)}
        texts = {"en-US": notes} if isinstance(notes, str) else notes
        release_notes = [{"language": lang, "text": text[:MAX_NOTES]} for lang, text in texts.items() if text]
        if release_notes:
            release["releaseNotes"] = release_notes
        self.call("PUT", f"{self.api}/edits/{edit}/tracks/{track}", json={"track": track, "releases": [release]})
        try:
            self.call("POST", f"{self.api}/edits/{edit}:commit")
            return code, "completed"
        except PlayError as e:
            # An app that has never been published takes draft releases only.
            if e.status != 400 or "draft" not in e.text.lower():
                raise
        release["status"] = "draft"
        self.call("PUT", f"{self.api}/edits/{edit}/tracks/{track}", json={"track": track, "releases": [release]})
        self.call("POST", f"{self.api}/edits/{edit}:commit")
        return code, "draft"

    def change_track(self, track, change, commit=True):
        """Reads the track in a fresh edit, lets change(releases) return the new list (None: no change), and
        commits it, or only validates it when commit is False (a dry run asks Play whether it would go
        through). Returns True when a change was sent."""
        edit = self.call("POST", f"{self.api}/edits")["id"]
        try:
            releases = self.call("GET", f"{self.api}/edits/{edit}/tracks/{track}").get("releases", [])
            new = change(releases)
            if new is None:
                return False
            self.call("PUT", f"{self.api}/edits/{edit}/tracks/{track}", json={"track": track, "releases": new})
            self.call("POST", f"{self.api}/edits/{edit}:{'commit' if commit else 'validate'}")
            return True
        finally:
            if not commit:
                self.drop(edit)

    # Vitals: Play's user-perceived crash and ANR rates of one version code, weighted by each day's users.
    def daily_end(self, metric_set):
        info = self.call("GET", f"{self.reporting}/{metric_set}")
        for f in info.get("freshnessInfo", {}).get("freshnesses", []):
            if f.get("aggregationPeriod") == "DAILY":
                t = f["latestEndTime"]
                return dt.date(t["year"], t["month"], t["day"])
        return None

    def rows(self, metric_set, metrics, code, first_day, end_day):
        def day(d):
            return {"year": d.year, "month": d.month, "day": d.day, "timeZone": {"id": "America/Los_Angeles"}}
        body = {"timelineSpec": {"aggregationPeriod": "DAILY", "startTime": day(first_day), "endTime": day(end_day)},
                "dimensions": ["versionCode"], "metrics": metrics + ["distinctUsers"],
                "filter": f"versionCode = {code}", "pageSize": 1000}
        found, token = [], None
        while True:
            if token:
                body["pageToken"] = token
            page = self.call("POST", f"{self.reporting}/{metric_set}:query", json=body)
            found += page.get("rows", [])
            token = page.get("nextPageToken")
            if not token:
                return found

    def vitals(self, code, since):
        """{users, crash_rate, anr_rate, covered_until} from `since` to the end of Play's latest full day.
        users are user-days (a person on four days counts four). Rates are None when Play has no data yet."""
        empty = {"users": 0, "crash_rate": None, "anr_rate": None, "covered_until": None}
        if code is None or since is None:
            return empty
        ends = [self.daily_end("crashRateMetricSet"), self.daily_end("anrRateMetricSet")]
        if None in ends:
            return empty
        end_day = min(ends)  # exclusive
        first_day = since.astimezone(PLAY_DAY).date()
        covered = dt.datetime.combine(end_day, dt.time(), PLAY_DAY).astimezone(UTC)
        if end_day <= first_day:
            return dict(empty, covered_until=covered)
        crash_rate, users = weighted(self.rows("crashRateMetricSet", ["userPerceivedCrashRate"], code,
                                               first_day, end_day), "userPerceivedCrashRate")
        anr_rate, _ = weighted(self.rows("anrRateMetricSet", ["userPerceivedAnrRate"], code, first_day, end_day),
                               "userPerceivedAnrRate")
        return {"users": users, "crash_rate": crash_rate, "anr_rate": anr_rate, "covered_until": covered}


def metric(row, name):
    for m in row.get("metrics", []):
        if m.get("metric") == name:
            value = m.get("decimalValue", {}).get("value")
            return None if value is None else float(value)
    return None


def weighted(rows, name):
    total = users = 0.0
    for row in rows:
        rate, n = metric(row, name), metric(row, "distinctUsers") or 0
        if rate is None or n == 0:
            continue
        total += rate * n
        users += n
    return (total / users if users else None), int(users)


def read_notes(path):
    """Release notes from a file: lines starting with # are left out, at most 500 characters."""
    if not path or not Path(path).exists():
        return ""
    lines = [l.rstrip() for l in Path(path).read_text(encoding="utf-8").splitlines() if not l.lstrip().startswith("#")]
    text = "\n".join(lines).strip()
    if len(text) > MAX_NOTES:
        sys.exit(f"The release notes are {len(text)} characters; Play takes at most {MAX_NOTES}. ({path})")
    return text


def read_notes_by_language(lines):
    """{language: notes} from a line per language, `hi-IN: store/release-notes-hi.txt`. Each file is read as
    read_notes does. A file that isn't there is an error; one without text leaves its language out."""
    notes = {}
    for line in filter(None, map(str.strip, lines.splitlines())):
        lang, _, path = (part.strip() for part in line.partition(":"))
        if not LANGUAGE.fullmatch(lang) or not path:
            sys.exit(f'Release notes per language are lines like "hi-IN: store/release-notes-hi.txt", not "{line}".')
        if lang in notes:
            sys.exit(f"Release notes per language name {lang} twice.")
        if not Path(path).is_file():
            sys.exit(f"The {lang} release notes, {path}, aren't there.")
        notes[lang] = read_notes(path)
        if not notes[lang]:
            print(f"::warning::{path} has no text, so this release has no {lang} notes.", file=sys.stderr)
    return notes


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    n = sub.add_parser("next-version-code")
    n.add_argument("--package", required=True)
    u = sub.add_parser("upload")
    u.add_argument("aab")
    u.add_argument("--package", required=True)
    u.add_argument("--track", default="internal")
    u.add_argument("--notes-file", default="")
    u.add_argument("--notes-by-language", default="")
    u.add_argument("--name", default="")
    s = sub.add_parser("notes")
    s.add_argument("by_language")
    a = p.parse_args()
    if a.cmd == "notes":
        print("\n\n".join(f"{lang}:\n{text}" for lang, text in read_notes_by_language(a.by_language).items() if text))
        return
    play = Play(a.package)
    if a.cmd == "next-version-code":
        print(play.next_version_code())
        return
    by_language = a.notes_by_language.strip()
    notes = read_notes_by_language(by_language) if by_language else read_notes(a.notes_file)
    code, status = play.upload(a.aab, a.track, notes, a.name)
    if status == "draft":
        print(f"::warning::Play took version code {code} only as a draft on {a.track}: the app has never been "
              "published. Finish its first release in Play Console (README: First release).")
    else:
        print(f"Released version code {code} to the {a.track} track.")
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"version_code={code}\nstatus={status}\n")


if __name__ == "__main__":
    main()
