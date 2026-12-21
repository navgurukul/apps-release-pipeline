"""The daily summary, as Ella's (ella_mobile daily-summary.yml): one Slack message each morning on where an
app's release stands, from the release gate's own reading of it (tools/gate.py --no-apply). It changes nothing.

  python -I tools/summary.py decision.json [--frozen true] [--held 42,43]

Writes `text` (GITHUB_OUTPUT): the gate's decision in a line or two, what it waits for, the health check, and
any freeze or hold a person set. What needs a person still comes when it happens, from the gate and the
health check.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gate import what  # noqa: E402
from kit import out  # noqa: E402

HEALTH = {"ok": "passing", "fail": "failing", "stale": "not run in the last hours", "off": "not set up"}


def text_for(d, frozen, held):
    app = d.get("app", "the app")
    lines = [f"☀️ *Daily* · Releases · {app}"]
    if d.get("action", "none") == "none":
        lines.append(f"*No step today so far:* {d.get('waiting') or 'nothing to release'}.")
    else:
        verb = "The gate would" if d.get("mode") == "dry-run" else "Next, the gate will"
        lines.append(f"*{verb} {what(d)}.*")
    reasons = d.get("reasons") or []
    if reasons:
        label = "Waiting for" if d.get("action", "none") == "none" else "Why"
        lines.append(f"*{label}:* " + "; ".join(reasons[:4]) + ("; and more" if len(reasons) > 4 else ""))
    lines.append(f"*Health check:* {HEALTH.get(d.get('health') or 'off', d.get('health'))}")
    if frozen:
        lines.append("*Frozen:* releases are frozen (RELEASE_FREEZE).")
    if held:
        lines.append("*Held:* " + ", ".join(sorted(held)))
    if d.get("mode") == "dry-run":
        lines.append("_Dry run: the gate changes nothing yet._")
    return "\n".join(lines)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("decision")
    p.add_argument("--frozen", default="false")
    p.add_argument("--held", default="")
    a = p.parse_args()
    d = json.loads(Path(a.decision).read_text()) if Path(a.decision).exists() else {}
    held = {h.strip() for h in a.held.split(",") if h.strip()}
    text = text_for(d, a.frozen.lower() == "true", held) if d else "🔴 *Needs you* · Daily · The gate couldn't read where the release stands; see the run."
    print(text)
    out("text", text)


if __name__ == "__main__":
    main()
