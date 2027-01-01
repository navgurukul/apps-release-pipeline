"""Fails when a pull request's title or description, or a commit it adds, carries an AI attribution line, such as
"Generated with Claude Code" or "Co-Authored-By: Claude" (README: No AI attribution).

    PR_TITLE=... PR_BODY=... python3 -I tools/attribution.py <base>..<head>
"""
import os
import re
import subprocess
import sys

TOOL = (
    r"(?:GitHub\s+)?(?:Claude|Codex|ChatGPT|Copilot|Cursor|Gemini|Devin|Jules)\b"
    r"(?:[ -](?:Code|CLI|Agent|Assistant|Chat|Opus|Sonnet|Haiku|Fable|Pro|Flash|Mini|GPT|AI|v?\d[\w.\-]*)\b){0,4}"
)
# A co-author line counts only for a tool: people are called Claude and Jules too, but with a surname or an address.
COAUTHOR = (
    r"(?:(?:Claude|Cursor|Gemini|Devin|Jules)|Claude\s+(?:Code|Opus|Sonnet|Haiku|Fable)\b.*|(?:GitHub\s+)?Copilot\b.*|Codex\b.*|ChatGPT\b.*|Cursor\s+Agent\b.*"
    r"|.*<(?:[^>]*@(?:anthropic|openai|cursor)\.com|[^>]*(?:copilot|codex|devin-ai|labs-jules)[^>]*@users\.noreply\.github\.com)>.*)"
)
LINE = re.compile(
    rf"""^[\s>*_\-]*(?:🤖\s*)?[*_]*(?:
        (?:Generated|Created|Made|Written|Built)\s+(?:with|by|using)\s+[*_]*\[?[*_]*{TOOL}[*_]*\]?(?:\s*\(https?://[^)\s]*\))?
      | Co-Authored-By:\s*{COAUTHOR}
    )[*_.\s]*$""",
    re.I | re.X | re.M,
)


def found(text):
    """The attribution lines in a text. A sentence that only talks about them does not count."""
    return [m.group(0).strip() for m in LINE.finditer((text or "").replace("\r\n", "\n"))]


def main(argv):
    bad = [("the description", x) for x in found(os.environ.get("PR_TITLE")) + found(os.environ.get("PR_BODY"))]
    if len(argv) > 1:
        log = subprocess.run(["git", "log", "-z", "--format=%h%n%B", argv[1]], capture_output=True, text=True, check=True).stdout
        for entry in log.split("\0"):
            sha, _, message = entry.strip().partition("\n")
            bad += [(f"commit {sha}", x) for x in found(message)]
    for where, line in bad:
        print(f"::error::AI attribution in {where}: {line}")
    if bad:
        print("Take these lines out of the description, and out of the commits on your branch, then push again.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
