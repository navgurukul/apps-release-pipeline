"""Picks where a job runs: on our own machines when one that fits it is online, and on GitHub's when none is
(README: When our machines are offline).

    RUNNER='["self-hosted","ng-heavy"]' RUNNER_STATUS_TOKEN=... python3 -I tools/pick_runner.py navgurukul

Writes the output `runner`, in the form `runs-on: fromJSON(...)` reads. This runs on a GitHub machine, so GitHub is
taking jobs at that moment: whenever it can't tell how our machines are, it picks GitHub's, and no job is left waiting.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kit import out  # noqa: E402

GITHUB = '"ubuntu-latest"'


class CantTell(Exception):
    pass


def labels_of(runner):
    """The labels a job asks for, from the variable's value: one label, or a list of them."""
    try:
        value = json.loads(runner)
    except ValueError:
        value = None
    labels = [value] if isinstance(value, str) else value
    if not isinstance(labels, list) or not labels or not all(isinstance(x, str) for x in labels):
        raise CantTell(f"{runner!r} isn't a label or a list of labels")
    return {x.lower() for x in labels}


def pick(runner, machines):
    """(where the job runs, why). A busy machine is online: the job waits its turn there, since each job ends within its
    time limit. An offline one may not come back for days."""
    labels = labels_of(runner)
    fit = [m for m in machines if labels <= {x["name"].lower() for x in m["labels"]}]
    if not fit:
        raise CantTell(f"the organization has no machine with the labels {', '.join(sorted(labels))}")
    online = [m for m in fit if m["status"] == "online"]
    if not online:
        return GITHUB, "Our machines for this job are offline, so it runs on GitHub's."
    if all(m["busy"] for m in online):
        return runner, "Our machines for this job are online and busy, so it waits its turn there."
    return runner, "One of our machines for this job is online and free, so it runs there."


def read(url, token):
    """One page of GitHub's answer. Two short tries: the job that waits for this one shouldn't wait long."""
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
        "Authorization": f"Bearer {token}", "User-Agent": "navgurukul-apps-release-pipeline"})
    for attempt in (1, 2):
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 404):
                raise CantTell(f"GitHub refused RUNNER_STATUS_TOKEN ({e.code}): it may have expired, or lack its one permission")
            why = f"GitHub answered {e.code}"
        except (OSError, ValueError) as e:
            why = f"GitHub didn't answer ({e})"
        if attempt == 1:
            time.sleep(2)
    raise CantTell(why)


def machines_of(org, token):
    """The organization's own machines. Those registered for a single repository are not in this list."""
    if not token:
        raise CantTell("RUNNER_STATUS_TOKEN isn't here. Pull requests from Dependabot and from forks never get it; "
                       "for others, the app's calling workflow has to pass it on")
    api = (os.environ.get("GITHUB_API_URL") or "https://api.github.com").rstrip("/")
    machines, page = [], 1
    while True:
        got = read(f"{api}/orgs/{org}/actions/runners?per_page=100&page={page}", token)
        machines += got["runners"]
        if not got["runners"] or len(machines) >= got["total_count"]:
            return machines
        page += 1


def main(argv):
    runner = os.environ.get("RUNNER", "")
    try:
        choice, why = pick(runner, machines_of(argv[1], os.environ.get("RUNNER_STATUS_TOKEN", "")))
        print(why)
    except CantTell as e:
        choice = GITHUB
        print(f"::warning::Can't tell whether our machines are online, so this runs on GitHub's: {e} "
              "(README: When our machines are offline).")
    out("runner", choice)


if __name__ == "__main__":
    main(sys.argv)
