"""Whether an app changed since its last release, and the testers' notes for a new one. From Ella's nightly
build (ella_mobile play-internal.yml).

  python -I tools/changes.py --repo OWNER/NAME --paths "src app.json ':(exclude)src/content/packs'"
      [--notes-file store/release-notes.txt] [--by-hand true] [--ref main]

Run in a checkout of the app with its history (fetch-depth: 0). The last release is the newest commit the
kit uploaded (an `upload` entry in the release-gate log, tools/kit.py Log). Writes the outputs `build`
(true/false), `since` (that commit, or empty) and `notes`: the notes file without its # lines when it
exists, else the title of each pull request (or commit) since the last release that touched the paths,
newest first, cut at a whole line to Play's 500 characters.
"""
import argparse
import shlex
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kit import GitHub, Log, out  # noqa: E402
from play import read_notes  # noqa: E402

MAX = 500


def git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout


def is_ancestor(sha):
    return subprocess.run(["git", "merge-base", "--is-ancestor", sha, "HEAD"], capture_output=True).returncode == 0


def titles(log_text):
    found = []
    for entry in log_text.split("\x1e"):
        subject, _, body = entry.strip("\n").partition("\x1f")
        if not subject:
            continue
        if subject.startswith("Merge pull request "):
            lines = [l.strip() for l in body.splitlines() if l.strip()]
            subject = lines[0] if lines else subject
        subject = subject.replace("[skip ci]", "").strip()
        if subject and subject not in found:
            found.append(subject)
    return found


def cut(items):
    notes, left = "", len(items)
    for item in items:
        more = f"\n…and {left - 1} more" if left > 1 else ""
        line = ("\n" if notes else "") + "• " + item
        if len(notes + line + more) > MAX:
            notes += f"\n…and {left} more" if notes else ("• " + item)[:MAX]
            break
        notes += line
        left -= 1
    return notes


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--repo", required=True)
    p.add_argument("--paths", required=True, help="git pathspecs, shell-quoted, space separated")
    p.add_argument("--notes-file", default="")
    p.add_argument("--by-hand", default="false")
    p.add_argument("--ref", default="main")
    a = p.parse_args()
    paths = shlex.split(a.paths)

    since = ""
    for e in Log(GitHub(a.repo), ref=a.ref).entries():
        if e["event"] == "upload" and e.get("sha") and is_ancestor(e["sha"]):
            since = e["sha"]
            break

    if not since:
        print("No earlier release by the kit found: building.")
        build = True
    else:
        changed = git("diff", "--no-renames", "--name-only", since, "HEAD", "--", *paths).split()
        if changed:
            print(f"App changes since the last release ({since[:8]}):\n" + "\n".join(changed[:50]))
            build = True
        elif a.by_hand == "true":
            print(f"No app change since the last release ({since[:8]}), but started by hand: building.")
            build = True
        else:
            print(f"No app change since the last release ({since[:8]}): nothing to build.")
            build = False

    notes = read_notes(a.notes_file) if a.notes_file else ""
    if notes and since and build and not git("diff", "--name-only", since, "HEAD", "--", a.notes_file).strip():
        print(f"::warning::{a.notes_file} hasn't changed since the last release, so testers see the same notes again.")
    if not notes:
        log = git("log", "--first-parent", "--no-renames", "--format=%s%x1f%b%x1e", f"{since}..HEAD", "--", *paths) \
            if since else ""
        notes = cut(titles(log) or titles(git("log", "-1", "--format=%s%x1f%b%x1e")))
    print("Notes:\n" + notes)
    out("build", str(build).lower())
    out("since", since)
    out("notes", notes)


if __name__ == "__main__":
    main()
