"""Fails when a pull request's title or description, or a commit it adds, carries an AI attribution line, such as
"Generated with Claude Code" or "Co-Authored-By: Claude" (README: No AI attribution).

    PR_TITLE=... PR_BODY=... python3 -I tools/attribution.py <base>..<head>
"""
import os
import re
import subprocess
import sys

AI = r"(?:Claude|Codex|ChatGPT|Copilot|Cursor|Gemini|Devin|Jules)"
LINE = re.compile(
    rf"""^[\s>*_\-]*(?:🤖\s*)?[*_]*(?:
        (?:Generated|Created|Made|Written|Built)\s+(?:with|by|using)\s+\[?{AI}\b(?:\s+Code)?\]?(?:\s*\(https?://[^)\s]*\))?
      | Co-Authored-By:\s*{AI}\b.*
    )[*_.\s]*$""",
    re.I | re.X | re.M,
)


def found(text):
    """The attribution lines in a text. A sentence that only talks about them does not count."""
    return [m.group(0).strip() for m in LINE.finditer((text or "").replace("\r\n", "\n"))]


def main(argv):
    bad = [("the description", x) for x in found(os.environ.get("PR_TITLE")) + found(os.environ.get("PR_BODY"))]
    if len(argv) > 1:
        log = subprocess.run(["git", "log", "--format=%h%x00%B%x1e", argv[1]], capture_output=True, text=True, check=True).stdout
        for entry in log.split("\x1e"):
            sha, _, message = entry.strip().partition("\x00")
            bad += [(f"commit {sha}", x) for x in found(message)]
    for where, line in bad:
        print(f"::error::AI attribution in {where}: {line}")
    if bad:
        print("Take these lines out of the description, and out of the commits on your branch, then push again.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
