"""The app registry (registry/apps.toml) from the command line.

  python -I tools/registry.py check
      Checks every row, as the kit's own CI does on each change.
  python -I tools/registry.py get --repo navgurukul/tidbit-mobile --field package
      Prints one field of an app's row (with its platform's defaults filled in).
  python -I tools/registry.py counter
      Asks the install counter that is running whether it works and takes every app that counts its installs, once a day
      (.github/workflows/install-counter.yml). A change to its list of apps does nothing until the function is deployed.
"""
import argparse
import json
import re
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kit import KIT, RegistryError, app_for, load_registry, resolve  # noqa: E402

COUNTER = "https://axusjxagwvbfwalcijfn.supabase.co/functions/v1/installs"


def check_installs(apps):
    """Every Play app says whether it counts its installs (installs/README.md), and the counter takes the counts of
    those that do. Returns the names of the ones that don't yet.

    Only this check looks at it: a missing `installs` stops a pull request here, never an app's release."""
    handler = (KIT / "installs" / "function" / "handler.ts").read_text(encoding="utf-8")
    taken = set(re.findall(r'^  "([\w.]+)",', handler.split("export const APPS = [", 1)[1].split("];", 1)[0], re.M))
    for key, row in apps.items():
        if row.get("platform") != "play":
            if "installs" in row:
                raise RegistryError(f"apps.{key}: installs is for Play apps.")
        elif not isinstance(row.get("installs"), bool):
            raise RegistryError(f"apps.{key}: say whether the app counts its installs by link (installs = true or false; "
                                "installs/README.md: Adding an app).")
        elif row["installs"] and row.get("package") not in taken:
            raise RegistryError(f"apps.{key}: installs = true, but {row.get('package')} isn't in APPS in "
                                "installs/function/handler.ts, so the counter refuses its counts.")
    return [row.get("name", key) for key, row in apps.items() if row.get("installs") is False]


def check_counter(apps, answer):
    """The counter's answer to a GET: "ok", then the package of each app it takes, one a line."""
    first, *taken = answer.split() or [""]
    if first != "ok":
        raise RegistryError(f"The install counter doesn't work: it says {answer[:200]!r}. Apps keep their counts meanwhile.")
    refused = [row.get("name", key) for key, row in apps.items() if row.get("installs") and row.get("package") not in taken]
    if refused:
        raise RegistryError(f"The install counter refuses {', '.join(refused)}. Their phones keep their counts and try again: "
                            "deploy installs/function (installs/README.md: Where it runs).")


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--registry", default="")
    g = sub.add_parser("get")
    g.add_argument("--registry", default="")
    g.add_argument("--repo", required=True)
    g.add_argument("--field", required=True)
    sub.add_parser("counter").add_argument("--registry", default="")
    a = p.parse_args()
    try:
        reg = load_registry(a.registry or None)
        if a.cmd == "check":
            repos = {}
            for key, row in reg.get("apps", {}).items():
                if row.get("gate") == "own":
                    continue  # an app with its own release gate is listed for the org's view only
                resolve(key, row, reg.get("defaults", {}), reg.get("calendar"))
                repo = row["repo"].lower()
                if repo in repos:
                    raise RegistryError(f"apps.{key} and apps.{repos[repo]} share {row['repo']}: one repository, one app.")
                repos[repo] = key
            waiting = check_installs(reg.get("apps", {}))
            print(f"{len(reg.get('apps', {}))} apps, all rows fine.")
            if waiting:
                print(f"Not counting installs by link yet: {', '.join(waiting)}.")
        elif a.cmd == "counter":
            try:
                with urllib.request.urlopen(COUNTER, timeout=30) as r:
                    answer = r.read().decode("utf-8", "replace")
            except OSError as e:
                raise RegistryError(f"The install counter doesn't answer: {e}. Apps keep their counts meanwhile.") from e
            check_counter(reg.get("apps", {}), answer)
            print("The install counter works and takes every app that counts its installs.")
        else:
            value = app_for(reg, a.repo).get(a.field)
            if value is None:
                raise RegistryError(f"{a.repo}'s row has no {a.field}.")
            print(value if isinstance(value, str) else json.dumps(value))
    except RegistryError as e:
        print(f"::error::{e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
