"""What the release gate tells Slack, from its decision (tools/gate.py --decision).

  python -I tools/tell.py decision.json JOB_STATUS HAS_WEBHOOK

Writes the outputs `send` and `text`. Slack hears of every step the gate took and of every failed run. A
dry run says nothing there (its page in Actions has the report), so a week of trial runs doesn't fill the
channel with the same "would". Without a webhook nothing is sent and the run says so.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gate import stage_name  # noqa: E402
from kit import out  # noqa: E402


def text_for(d, status):
    app = d.get("app", "the app")
    if status != "success" or not d:
        return f"🔴 *Needs you* · Release gate · {app}\n*The release gate failed, so no step was taken.*\n*To do:* see why in the run (link below)."
    if not d.get("done"):
        return ""
    why = "; ".join(d.get("reasons", []))
    act = d["action"]
    if act == "halt":
        what = (f"halted build {d['code']}" if "code" in d else
                f"put {d['tag']} back to a prerelease and made {d['back_to']} latest again")
        return f"🔴 *Needs you* · Release gate · {app}\n*It {what}.*\n*Why:* {why}\n*To do:* fix it and ship a new build."
    if act == "start":
        what = f"sent build {d['code']} to production at {stage_name(d['to'])}"
    elif act == "widen":
        what = f"widened build {d['code']} to {stage_name(d['to'])}"
    else:
        what = f"made {d['tag']} the latest release, so every installed copy updates"
    return f"🟢 *Shipped* · Release gate · {app}\n*It {what}.*\n*Why:* {why}"


def main():
    path, status, has_webhook = sys.argv[1], sys.argv[2], sys.argv[3] == "true"
    d = json.loads(Path(path).read_text()) if Path(path).exists() else {}
    text = text_for(d, status)
    if text and not has_webhook:
        print("::warning::SLACK_ALERTS_WEBHOOK is not set, so Slack wasn't told: " + text.replace("\n", " "))
    out("send", str(bool(text and has_webhook)).lower())
    out("text", text or "-")


if __name__ == "__main__":
    main()
