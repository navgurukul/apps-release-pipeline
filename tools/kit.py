"""Shared helpers for the Technical OS's tools: the registry, GitHub's REST API, and time.

Only the standard library, so every tool runs on a bare runner; tools/play.py alone needs google-auth
(.github/requirements/play-api.txt).
"""
import datetime as dt
import json
import os
import sys
import time
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

UTC = dt.timezone.utc
IST = dt.timezone(dt.timedelta(hours=5, minutes=30), "IST")
KIT = Path(__file__).resolve().parent.parent
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
PLATFORMS = {"play", "desktop-tauri"}
MODES = {"dry-run", "auto"}


# ---------------------------------------------------------------------------------------------- time

def now():
    return dt.datetime.now(UTC)


def parse_time(text):
    """An ISO 8601 time as GitHub writes it (2026-12-21T08:00:00Z), or None for empty."""
    if not text:
        return None
    return dt.datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(UTC)


def iso(t):
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if t else ""


def hours_between(start, end):
    return (end - start).total_seconds() / 3600


def in_window(window, t):
    """Whether t falls on one of the window's days, between its hours (IST, end excluded)."""
    local = t.astimezone(IST)
    return DAYS[local.weekday()] in window["days"] and window["from_hour_ist"] <= local.hour < window["to_hour_ist"]


# ------------------------------------------------------------------------------------------ registry

class RegistryError(Exception):
    pass


def load_registry(path=None):
    path = Path(path) if path else KIT / "registry" / "apps.toml"
    with open(path, "rb") as f:
        return tomllib.load(f)


def app_for(registry, repo):
    """The registry row of the app whose repository is `repo`, with its platform's defaults filled in.

    One repository holds one app. A row may set any limit; what it leaves out comes from
    [defaults.<platform>]."""
    rows = [(key, row) for key, row in registry.get("apps", {}).items()
            if row.get("repo", "").lower() == repo.lower()]
    if not rows:
        raise RegistryError(f"{repo} has no row in registry/apps.toml. Add one (README: Onboarding an app).")
    if len(rows) > 1:
        raise RegistryError(f"{repo} has {len(rows)} rows in registry/apps.toml: one repository, one app.")
    key, row = rows[0]
    if row.get("gate") == "own":
        raise RegistryError(f"{repo} runs its own release gate (gate = \"own\" in registry/apps.toml), not technical-os's.")
    return resolve(key, row, registry.get("defaults", {}))


def resolve(key, row, defaults):
    platform = row.get("platform")
    if platform not in PLATFORMS:
        raise RegistryError(f"apps.{key}: platform must be one of {sorted(PLATFORMS)}, not {platform!r}.")
    mode = row.get("mode", "dry-run")
    if mode not in MODES:
        raise RegistryError(f"apps.{key}: mode must be one of {sorted(MODES)}, not {mode!r}.")
    limits = dict(defaults.get(platform, {}))
    limits.update(row.get("limits", {}))
    app = dict(row, key=key, mode=mode, limits=limits)
    check_limits(key, platform, limits)
    if platform == "play" and not row.get("package"):
        raise RegistryError(f"apps.{key}: a Play app needs its package name.")
    if not row.get("owners"):
        raise RegistryError(f"apps.{key}: name at least one owner (GitHub login).")
    if "proxy" not in row:
        raise RegistryError(f"apps.{key}: say where the app's AI and other paid API calls go (proxy), "
                            "or \"none\" if it makes none. Keys never ship in the app.")
    return app


def check_limits(key, platform, limits):
    need = {"tester_hours", "watch_days", "window"}
    if platform == "play":
        need |= {"stages", "stage_hours", "min_users", "crash_rate_max", "anr_rate_max"}
    missing = sorted(need - set(limits))
    if missing:
        raise RegistryError(f"apps.{key}: limits missing {missing} (set them in [defaults.{platform}]).")
    window = limits["window"]
    bad_days = [d for d in window.get("days", []) if d not in DAYS]
    if bad_days or not window.get("days"):
        raise RegistryError(f"apps.{key}: window.days must be some of {DAYS}.")
    if not 0 <= window.get("from_hour_ist", -1) < window.get("to_hour_ist", -1) <= 24:
        raise RegistryError(f"apps.{key}: window hours must satisfy 0 <= from_hour_ist < to_hour_ist <= 24.")
    if platform == "play":
        stages = limits["stages"]
        if not stages or stages[-1] != 1.0 or any(not 0 < s <= 1 for s in stages) \
                or any(a >= b for a, b in zip(stages, stages[1:])):
            raise RegistryError(f"apps.{key}: stages must rise from above 0 to exactly 1.0, such as [0.2, 0.5, 1.0].")
        if len(limits["stage_hours"]) != len(stages) - 1:
            raise RegistryError(f"apps.{key}: stage_hours needs one entry for each stage before 1.0 "
                                f"({len(stages) - 1}), the hours a build stays there before it widens.")


# ----------------------------------------------------------------------------------------- GitHub API

class GitHub:
    """GitHub's REST API with the workflow's token. Three tries on a 5xx or a dropped connection."""

    def __init__(self, repo, token=None, api=None):
        self.repo = repo
        self.token = token if token is not None else os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN", "")
        self.api = (api or os.environ.get("GITHUB_API_URL") or "https://api.github.com").rstrip("/")

    def call(self, method, path, body=None):
        url = path if path.startswith("http") else f"{self.api}/repos/{self.repo}{path}"
        data = None if body is None else json.dumps(body).encode()
        for attempt in range(1, 4):
            req = urllib.request.Request(url, data=data, method=method, headers={
                "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                "Authorization": f"Bearer {self.token}", "User-Agent": "navgurukul-technical-os"})
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    raw = r.read()
                    return json.loads(raw) if raw else {}
            except urllib.error.HTTPError as e:
                if e.code < 500 or attempt == 3:
                    raise SystemExit(f"GitHub {method} {url} failed: {e.code} {e.read()[:500]!r}")
            except (urllib.error.URLError, TimeoutError) as e:
                if attempt == 3:
                    raise SystemExit(f"GitHub {method} {url} failed: {e}")
            time.sleep(5 * attempt)

    def pages(self, path, limit=300):
        out, page = [], 1
        sep = "&" if "?" in path else "?"
        while len(out) < limit:
            got = self.call("GET", f"{path}{sep}per_page=100&page={page}")
            if not got:
                break
            out += got
            if len(got) < 100:
                break
            page += 1
        return out[:limit]

    def blockers(self, label="blocker"):
        """Open issues with the label, oldest first: [{number, title, created_at (datetime)}]."""
        issues = self.pages(f"/issues?state=open&labels={urllib.request.quote(label)}")
        return sorted(({"number": i["number"], "title": i["title"], "created_at": parse_time(i["created_at"])}
                       for i in issues if "pull_request" not in i), key=lambda i: i["created_at"])


class Log:
    """What the gate has done and seen, kept as GitHub deployments to one environment of the app's repo
    (`release-gate` unless named), so it outlives runs and shows in the repo's Environments tab.

    Each entry is a deployment whose payload is {"kit": 1, "event": ..., ...} with a success status. Only
    entries created by github-actions[bot] on the default branch count: anyone with write access can create
    a deployment, but only this repo's workflows on main act as that bot there."""

    def __init__(self, gh, environment="release-gate", ref="main"):
        self.gh, self.environment, self.ref = gh, environment, ref

    def entries(self, limit=200):
        out = []
        for d in self.gh.pages(f"/deployments?environment={self.environment}", limit=limit):
            if (d.get("creator") or {}).get("login") != "github-actions[bot]" or d.get("ref") != self.ref:
                continue
            payload = d.get("payload")
            if isinstance(payload, str):
                try:
                    payload = json.loads(payload)
                except ValueError:
                    continue
            if not isinstance(payload, dict) or payload.get("kit") != 1:
                continue
            out.append(dict(payload, at=parse_time(d["created_at"]), id=d["id"]))
        return sorted(out, key=lambda e: e["at"], reverse=True)  # newest first

    def add(self, event, **fields):
        d = self.gh.call("POST", "/deployments", {
            "ref": self.ref, "environment": self.environment, "auto_merge": False, "required_contexts": [],
            "description": f"technical-os: {event}"[:140], "payload": dict(fields, kit=1, event=event),
            "transient_environment": False, "production_environment": False})
        self.gh.call("POST", f"/deployments/{d['id']}/statuses", {"state": "success"})
        return d["id"]


def out(name, value, path=None):
    """Writes a step output (GITHUB_OUTPUT), or prints it outside Actions."""
    path = path or os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            if "\n" in str(value):
                f.write(f"{name}<<KIT_EOF\n{value}\nKIT_EOF\n")
            else:
                f.write(f"{name}={value}\n")
    else:
        print(f"{name}={value}")


def fail(message):
    print(f"::error::{message}")
    sys.exit(1)
