"""The app registry (registry/apps.toml) from the command line.

  python -I tools/registry.py check
      Checks every row, as the kit's own CI does on each change.
  python -I tools/registry.py get --repo navgurukul/tidbit-mobile --field package
      Prints one field of an app's row (with its platform's defaults filled in).
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kit import RegistryError, app_for, load_registry, resolve  # noqa: E402


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--registry", default="")
    g = sub.add_parser("get")
    g.add_argument("--registry", default="")
    g.add_argument("--repo", required=True)
    g.add_argument("--field", required=True)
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
            print(f"{len(reg.get('apps', {}))} apps, all rows fine.")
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
