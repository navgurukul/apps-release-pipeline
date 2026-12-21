# NavGurukul Technical OS

The shared way NavGurukul builds and ships its apps: the same CI, checks and release rules for every app
repo, run at the org level and not copied app by app. It holds only the common parts. Each app's
repository keeps its own build, its secrets, its limits and its row in the registry.

| Part | Status |
|---|---|
| **Releases**: secret scans, upload, the release gate, the app registry | First part, in this repo |
| Agents: review, QA on emulators, triage, release notes, growth, run headless in Actions | Later |

Claude's skill for this lives in `navgurukul/claude-plugins` (`navgurukul:technical-os`) and points here.

This repo is public because a public app repo (Ella Desktop) can only call reusable workflows from a
public repo. It holds workflows, rules and the registry, never secrets or app data; anything private
(usage data, agent reports) goes in a private repo of its own.

## Releases

One way to ship every app: built in CI, scanned for secrets, sent to testers, and taken to everyone by a
release gate that runs on plain rules, with no AI in the go/no-go. Started from Ella's release setup
(`navgurukul/ella_mobile`).

| Piece | What it does |
|---|---|
| `.github/workflows/secret-scan.yml` | gitleaks on every pull request and push. Make it a required check. |
| `.github/workflows/play-upload.yml` | Scans a built Android bundle, uploads it to a Play testing track, records the upload. |
| `.github/workflows/play-gate.yml` | Hourly: internal → production at 20% → 50% → everyone, or a halt. |
| `.github/workflows/desktop-draft.yml` | Opens the draft release a Tauri app's builds upload into. |
| `.github/workflows/desktop-publish.yml` | Scans every file of the draft, then publishes it as a prerelease. |
| `.github/workflows/desktop-gate.yml` | Hourly: prerelease → latest release, or back on a blocker. |
| `actions/changes` | Whether the app changed since its last upload, and testers' notes. |
| `actions/scan-build` | Opens bundles, installers and web builds and scans what ships. |
| `registry/apps.toml` | Every app: repo, owners, platform, package, proxy, mode, limits. |

## Onboarding an app

What this repo's maintainers do: nothing per app. What the app's owner does:

1. **Registry row.** Open a pull request here adding the app to `registry/apps.toml`: repo, owners,
   platform, package (Play), proxy, `mode = "dry-run"`, and any limit that differs from the defaults.
2. **Caller workflows** in the app's repo, copied from an app that has them (Tidbit and Crumbs for Play,
   Ella Desktop for Tauri):
   - `secret-scan.yml`, calling the secret scan here;
   - a release workflow that builds the app and calls `play-upload.yml` (Play) or `desktop-draft.yml` and
     `desktop-publish.yml` around the builds (Tauri);
   - `release-gate.yml`, calling the gate every hour.
3. **Secrets.** Play apps: an environment named `play` with deployment branches limited to the default
   branch, holding `PLAY_SERVICE_ACCOUNT` and whatever the build needs (signing keys). Optional:
   `SLACK_ALERTS_WEBHOOK` for alerts.
4. **A `blocker` label** in the repo. People and the QA agent open issues with it to stop a release.
5. **Required check.** In the repo's rules for the default branch, require `secret-scan / gitleaks`.
6. **Dry run first.** Watch the gate's hourly reports in Actions for a few days, then set `mode = "auto"`
   in the app's row.

The `navgurukul:technical-os` skill in `navgurukul/claude-plugins` walks an owner (or Claude) through this.

## The release gate

`tools/gate.py` has the rules; `registry/apps.toml` has the limits.

**Play.** A build on internal testing goes to production at the first stage after `tester_hours`. Each
stage widens after its `stage_hours`. Steps forward happen only inside the release window (weekdays,
10:00 to 17:00 IST by default), with no open blocker issue, releases not frozen, and the app's optional
health command passing. A rollout, or a build that reached everyone in the last `watch_days`, is halted
at any hour when a blocker issue was opened after it reached production, or when Play's user-perceived
crash or ANR rate for it is over the limit with at least `min_users` user-days of data. Fewer user-days
never halt: one crash among twenty people is 5%.

**Tauri desktop.** Installed copies update from `releases/latest/download/latest.json`, and a draft or a
prerelease is never "latest". So a build goes draft → prerelease (after the secret scan) → latest (after
`tester_hours` with no blocker). A latest release with a blocker opened in its `watch_days` goes back to a
prerelease and the stable release before it becomes latest again. Copies that already updated keep it:
ship a fix. With `tester-feed`, a rolling `testers` release carries each new prerelease's `latest.json`,
for tester builds whose updater points there.

**Freeze** an app's releases by setting its repository variable `RELEASE_FREEZE` to `true`. Halts still go.

**Dry run.** With `mode = "dry-run"` the gate says what it would do in the run's summary and changes
nothing. For Play it also asks Play whether the step would go through (an edit validated, not committed).
Slack hears only of steps taken and of failed runs.

The gate keeps what it has done and seen (uploads, stages, promotions) as deployments to a `release-gate`
environment in the app's repo, so it needs no database and its history shows in the repo.

## Play access

The app's service account needs, in Play Console → Users and permissions, for that app only: "Release
apps to testing tracks", "Release to production, exclude devices, and use Play App Signing" and "View app
information". Its Google Cloud project needs the Google Play Android Developer API and the Google Play
Developer Reporting API turned on. A Play admin grants these; the key goes in the app repo's `play`
environment as `PLAY_SERVICE_ACCOUNT`.

## Secret scanning

Three layers, all with the rules in `gitleaks.toml` (gitleaks defaults plus DeepSeek and Supabase secret
keys):

1. **Commits.** `secret-scan.yml` on every pull request and push. A finding fails the check; key values
   are redacted in the log.
2. **Builds.** `actions/scan-build` opens what ships (bundles, APKs, installers, disk images, web builds),
   reads binaries as strings, and fails before anything is uploaded or published.
3. **No keys in apps.** AI and other paid calls go through a server the app's team runs (a Supabase
   function, an API route); the registry records where. A key in an app is public, whatever the build
   does to hide it.

A value that is meant to be public (a Firebase Android key restricted to the app, say) is allowed in the
app repo's `.gitleaks-extra.toml`, which holds only `[[rules]]` and `[[allowlists]]` and is appended to
the rules here.

Recommended at the org level (an org owner sets these): secret scanning with push protection on every
repository (private and internal repos need GitHub Secret Protection), and an org ruleset that requires
`secret-scan / gitleaks` on the default branch of every app repo.

## Alerts

Set `SLACK_ALERTS_WEBHOOK` (an incoming webhook to the app's channel) as a repository secret. Without it,
the runs say so in a warning and send nothing.

## Changing this repo

Apps call it at `@v1`. Change it by pull request; `test.yml` runs the tests, checks every registry
row and checks that the build scan catches a planted key. Then move the `v1` tag to the new commit. A
change that would break callers gets `v2`.

    python -I -m unittest discover -s tests
    python -I tools/registry.py check
