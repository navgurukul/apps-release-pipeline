# apps-release-pipeline

The shared way NavGurukul checks and ships its apps, the release part of NavGurukul's Technical OS: the same
CI, checks and release rules for every app repo, run at the org level and not copied app by app. Until
22 December 2026 this repo was `navgurukul/technical-os`. It holds only the common parts. Each app's
repository keeps its own build, its secrets, its limits and its row in the registry.

| Part | Status |
|---|---|
| **Releases**: Ella's release foundation for every app (checks, secret scans, upload, the release gate, health check, daily summary, the app registry) | First part, in this repo |
| Agents: review, QA on emulators, triage, release notes, growth, run headless in Actions | Later, in a repo of their own |

Claude's skill for this lives in `navgurukul/claude-plugins` (`navgurukul:technical-os`) and points here.

This repo is public because a public app repo (Ella Desktop) can only call reusable workflows from a
public repo. It holds workflows, rules and the registry, never secrets or app data; anything private
(usage data, agent reports) goes in a private repo of its own.

## Where things live

NavGurukul's learning apps are spread over a few repos. Each has one job:

| Repo | Visibility | What it holds | Go here to… |
|---|---|---|---|
| [`navgurukul/apps-planning`](https://github.com/navgurukul/apps-planning) | private | How the apps are run: the charter (`ORG.md`), role reports, cross-app tasks, and the plan and queue for the new education apps (`edu-apps/`, issues labelled `edu-apps`) | find out what to work on next |
| [`navgurukul/apps-release-pipeline`](https://github.com/navgurukul/apps-release-pipeline) | public | The shared release pipeline every app calls: PR checks, secret scans, upload to Play, the release gate, health checks, the app registry | change how apps are checked and released |
| [`navgurukul/apps-android-template`](https://github.com/navgurukul/apps-android-template) | private | Template code a new Android app is copied from: the Ella look, CSV content, share cards, children's-app checks | start a new app |
| [`navgurukul/claude-plugins`](https://github.com/navgurukul/claude-plugins) | private | The skills every teammate's Claude follows: planning, the app playbook, releases, Technical OS, videos | change how Claude works for everyone |
| One repo per app (`grammar-power-android`, `kahaniyan`, `tables`, …) | mostly private | The app's code, content, store text and its own `AGENTS.md` | work on one app |

Private repos open only for NavGurukul members.

## Before you start working

Every contributor does this once on each computer, before the first commit or pull request in any NavGurukul repo:

1. **Turn off AI attribution in Claude Code.** By default it adds "Generated with Claude Code" and
   "Co-Authored-By: Claude" to pull requests and commits, which our rule bans ([why and how it is
   checked](#no-ai-attribution)). Add this to `~/.claude/settings.json` (on Windows,
   `%USERPROFILE%\.claude\settings.json`), next to what is already there:

   ```json
   "attribution": { "commit": "", "pr": "", "sessionUrl": false }
   ```

   Or ask Claude Code: "Turn off attribution for commits, pull requests and session links in my user settings."
   Start a new session afterwards. In any other AI tool, turn off the same kind of line.
2. **Check it.** Your next commit and pull request must have no such line. If one does, take it out before you push.

## Releases

Every app gets the foundation Ella's Play app runs on (`navgurukul/ella_mobile`): built in CI, checked and
scanned before anything ships, sent to testers, and taken to everyone by a release gate that runs on plain
rules, with no AI in the go/no-go. The rules are Ella's own. What differs from app to app is its row in
`registry/apps.toml`: its limits, and which parts it has switched on.

| Piece | What it does |
|---|---|
| `.github/workflows/checks.yml` | The app's lint, type check and tests on every pull request, as one job, "All checks". |
| `.github/workflows/secret-scan.yml` | gitleaks on every pull request and push. Make it a required check. |
| `.github/workflows/play-upload.yml` | Checks a built Android bundle (16 KB pages, size, required files), scans it, uploads it to a Play testing track, records the upload. |
| `.github/workflows/play-gate.yml` | Hourly: internal → production at 20% → 50% → everyone, or a halt; then the minimum build. |
| `.github/workflows/desktop-draft.yml` | Opens the draft release a Tauri app's builds upload into. |
| `.github/workflows/desktop-publish.yml` | Scans every file of the draft, then publishes it as a prerelease. |
| `.github/workflows/desktop-gate.yml` | Hourly: prerelease → latest release, or back on a blocker or stuck learners. |
| `.github/workflows/health.yml` | Hourly: what the app needs to work still works. A red run holds every release step. |
| `.github/workflows/daily-summary.yml` | Each morning, one Slack message on where the release stands. |
| `actions/changes` | Whether the app changed since its last upload, and testers' notes. |
| `actions/scan-build` | Opens bundles, installers and web builds and scans what ships. |
| `registry/apps.toml` | Every app: repo, owners, platform, package, proxy, mode, limits, and the parts it has switched on. |
| `machines/setup-mac.sh` | Turns a Mac with Apple silicon into one of our own machines for checks. |
| `installs/` | Referral links: the one format for every app's Play links, a page that makes them, and the counter of the installs each one brings. |
| [`docs/web-and-windows.md`](docs/web-and-windows.md) | The steps and rules for putting a Kotlin app on the web and the Microsoft Store. |

### What each app switches on

The defaults in `registry/apps.toml` are Ella's limits. Each part below runs once the app's row has it:

| Switch | What it adds | What the app needs |
|---|---|---|
| `checks` | The commands a pull request must pass. `required = true` once they pass on main. `node` sets up Node (and runs `npm ci`), `java` sets up that JDK and Gradle for Android and Kotlin apps. | Commands that pass. |
| `bundle` | 16 KB pages (Play refuses updates without them from 1 Feb 2027), download size, required files. | A Play app. |
| `health` | Addresses that must answer, DeepSeek balance, secrets about to run out, learner activity. | `SECRET_EXPIRY`, `DEEPSEEK_BALANCE_KEY`, `usage` for activity. |
| `usage` | Testers counted before a start, learners counted at each stage, stuck learners against the build before, a stage that ends with no learners halts. | An https address answering the three requests below, and the secret `USAGE_TOKEN`. |
| `crashlytics` | New crashes, and clearly more phones crashing, halt a build, as on Ella. Without it Play's crash and ANR rates do. | The Crashlytics SDK in the app, and a key that can read Crashlytics. |
| `min_build` | After a build's watch, with enough learners on it, it becomes the lowest build the app asks for. | `usage`; the app reading a minimum build. |
| `limits.native_paths` | A build that changes these files stays longer at its first stage. | Nothing. |

## Learner data

The gate reads counts, never people. An app that wants Ella's learner rules answers three GET requests at
its `usage.url`, with `Authorization: Bearer <USAGE_TOKEN>` (`tools/usage.py` has the exact shapes):

- `/builds?builds=12,11&since=…&until=…`: for each build, learners, sessions, learners judged, learners
  stuck, and the last session's time.
- `/activity?hours=3&weeks=1,2,3`: sessions in the last hours, and in the same hours 1, 2 and 3 weeks ago.
- `/share?build=12&days=3`: active learners, and how many are on that build or newer.

A Supabase function over the app's own tables is enough. The app has to record each session's build.

## Onboarding an app

What this repo's maintainers do: nothing per app. What the app's owner does:

1. **Registry row.** Open a pull request here adding the app to `registry/apps.toml`: repo, owners,
   platform, package and `installs` (Play), proxy, `mode = "dry-run"`, the parts it switches on, and any limit
   that differs from the defaults.
2. **Caller workflows** in the app's repo, copied from an app that has them (Tidbit and Crumbs for Play,
   Ella Desktop for Tauri): `checks.yml`, `secret-scan.yml`, a release workflow that builds the app and
   calls `play-upload.yml` (Play) or `desktop-draft.yml` and `desktop-publish.yml` around the builds
   (Tauri), `release-gate.yml`, `health.yml` and `daily-summary.yml`.
3. **Secrets.** Play apps: an environment named `play` with deployment branches limited to the default
   branch, holding `PLAY_SERVICE_ACCOUNT` and whatever the build needs (signing keys), and
   `CRASHLYTICS_SERVICE_ACCOUNT` if another key reads Crashlytics. As the row needs: `USAGE_TOKEN`,
   `DEEPSEEK_BALANCE_KEY`, `SUPABASE_ACCESS_TOKEN` (min build as a Supabase secret),
   `SLACK_ALERTS_WEBHOOK`.
4. **A `blocker` label** in the repo. People and the QA agent open issues with it to stop a release.
5. **Required checks.** In the repo's rules for the default branch, require `secret-scan / gitleaks`, and
   `checks / All checks` once its commands pass.
6. **Referral links** (Play apps). Add the install counter to the app (`installs/README.md`, "Adding an app"), then set
   `installs = true` in its row. Until then the row says `installs = false`. Every Play link that anyone hands out comes
   from `installs/links.html`, so that all apps' links have one format.
7. **Dry run first.** Watch the gate's hourly reports and the daily summary for a few days, then set
   `mode = "auto"` in the app's row.

The `navgurukul:technical-os` skill in `navgurukul/claude-plugins` walks an owner (or Claude) through this.

**On the web or the Microsoft Store too?** Follow [docs/web-and-windows.md](docs/web-and-windows.md). The release gate covers Play and
Tauri apps only; a website or a Microsoft Store update is published by the app's owner.

## The release gate

`tools/gate.py` has the rules; `registry/apps.toml` has the limits.

**Play.** A build on internal testing starts in production at 20% after `tester_hours`, with learner data
once `tester_min_learners` and `tester_min_sessions` used it, and only on a train day (Ella: Monday and
Thursday). Each stage has its own rule: `min_hours` there (longer for a native change), the learners and
sessions it needs, and `cap_hours`, after which it widens anyway if learners still arrive, or halts if
none has used it in `silence_hours`. Steps forward happen only inside the release window, not on a
blackout day, with no open blocker, no freeze or hold, and the newest health check green.

A rollout, or a build that reached everyone in the last `watch_days`, is halted at any hour when:

- a blocker issue was opened after it reached production;
- its learners got stuck clearly more often than on the build before (Ella's test: enough of them, several
  times as often, and too many to be chance);
- Crashlytics shows a crash the build before never had, or clearly more phones crashing;
- Play's crash or ANR rate is over the limit with at least `min_users` user-days. With Crashlytics, as on
  Ella, Play's rates judge only once everyone has the build.

A build a person released in Play Console is watched too, from the first hourly run that sees it.

After its watch, with `min_build`, the build everyone has becomes the minimum once enough active learners
are on it.

**Tauri desktop.** Installed copies update from `releases/latest/download/latest.json`, and a draft or a
prerelease is never "latest". So a build goes draft → prerelease (after the secret scan) → latest, after
`tester_hours`, its testers with learner data, on a train day and under the same holds as Play. A latest
release with a blocker opened, or stuck learners, in its `watch_days` goes back to a prerelease and the
stable release before it becomes latest again. Copies that already updated keep it: ship a fix. With
`tester-feed`, a rolling `testers` release carries each new prerelease's `latest.json`.

**Dry run.** With `mode = "dry-run"` the gate says what it would do in the run's summary and changes
nothing. For Play it also asks Play whether the step would go through (an edit validated, not committed).

The gate keeps what it has done and seen (uploads, stages, promotions, minimum builds) as deployments to a
`release-gate` environment in the app's repo, so it needs no database and its history shows in the repo.

## Controls

| To | Do |
|---|---|
| Stop a release | Open an issue labelled `blocker`. |
| Hold one build | Add its version code (Play) or tag (desktop) to the repository variable `RELEASE_HOLD`, a comma list. |
| Freeze every release | Set the repository variable `RELEASE_FREEZE` to `true`. |
| Skip a day | Add it to `[calendar] blackout_dates` (every app) or the app's `limits.blackout_dates`. |

Halts still go through a freeze, a hold, a blackout day and outside the window.

## Health check and daily summary

`health.yml` runs hourly (the app's workflow must be named `health.yml`). It fails when an address the app
needs doesn't answer, learner activity drops well below the same hours on earlier weeks, DeepSeek's balance
is low, or a secret in `SECRET_EXPIRY` (one `NAME=YYYY-MM-DD` a line) has run out; it warns two weeks
before. While its newest run is red, or older than `health_fresh_hours`, the gate takes no step forward.

`daily-summary.yml` runs the gate without changing anything and tells Slack what it would do next and what
it waits for.

## Play access

The app's service account needs, in Play Console → Users and permissions, for that app only: "Release
apps to testing tracks", "Release to production, exclude devices, and use Play App Signing" and "View app
information". Its Google Cloud project needs the Google Play Android Developer API and the Google Play
Developer Reporting API turned on, and the Firebase Crashlytics API for `crashlytics`. A Play admin grants
these; the key goes in the app repo's `play` environment as `PLAY_SERVICE_ACCOUNT`.

## Release notes

`play-upload.yml` sends `notes` to Play as en-US. An app whose listing has other languages passes
`notes-by-language` in its place: a line for each language, with a text file of its own repo. Use the languages the
listing has in Play Console.

    notes-by-language: |
      en-IN: store/release-notes.txt
      hi-IN: store/release-notes-hi.txt

Each file holds at most 500 characters, Play's limit; lines starting with `#` are left out. A missing file or a
longer text stops the upload, and a file with no text leaves its language out. The gate takes the notes on to
production as they are.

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

## No AI attribution

An org rule since 1 January 2027, for every repo, person and agent: never add "Generated with Claude Code",
"Co-Authored-By: Claude" or a similar line for any AI tool to a pull request, commit message, issue, comment,
release note or file. It overrides the tool's own default.

- `secret-scan.yml` checks it on every pull request (`tools/attribution.py`): the title, the description and the
  commits the pull request adds. Take the line out and push again. To check again when only the description
  is edited, the app's calling workflow needs `types: [opened, synchronize, reopened, edited]` under `pull_request`.
- Each repo's `AGENTS.md` carries the rule, so agents read it before they write anything.
- In every repo we work in now, `.claude/settings.json` turns the lines off for everyone who uses Claude Code there.
  A cloud session reads it only when it was started with that one repo. With several repos, it skips this setting, so
  check the commits and the PR text for these lines yourself. **In a new repo, or an old one you pick up again, add it on the first day:**
  `{ "attribution": { "commit": "", "pr": "", "sessionUrl": false } }`.
- Every contributor turns the lines off at the source first: [Before you start working](#before-you-start-working).

## Alerts

Set `SLACK_ALERTS_WEBHOOK` (an incoming webhook to the app's channel) as a repository secret. Without it,
nothing reaches Slack: the release gate and the daily summary say so in a warning and pass, and a health
check with a problem to report fails, so a missed alert still shows red. Its "Back to normal" only warns.

## Our own machines

The checks and the secret scan can run on NavGurukul's own Macs, for private repositories only. Two
variables of the organization say where, and a repository that they don't reach uses GitHub's machines:

| Variable | Jobs |
|---|---|
| `TEST_RUNNER` | long ones: tests, lint, builds |
| `HELPER_RUNNER` | quick ones: the secret scan, small steps |

- **Add an app that uses this repo's checks:** give its repository access to both variables and to the secret
  `RUNNER_STATUS_TOKEN`, and pass the secret on in its `checks.yml` and `secret-scan.yml`, under `uses:`:

  ```yaml
      secrets:
        RUNNER_STATUS_TOKEN: ${{ secrets.RUNNER_STATUS_TOKEN }}
  ```

  Without the secret the app's checks still run, on GitHub's machines.
- **Add a workflow of an app's own:** in the job, replace `runs-on: ubuntu-latest` with
  `runs-on: ${{ fromJSON(vars.TEST_RUNNER || '"ubuntu-latest"') }}`. Such a job waits while our machines are
  offline, unless its workflow also has the `pick` job of `checks.yml`.
- **Add a machine:** on a Mac with Apple silicon and macOS 15 or newer, download `machines/setup-mac.sh` at
  a commit that you have read, and run `sudo bash setup-mac.sh join`. It asks for a runner token, which an
  owner of the organization finds under Settings → Actions → Runner groups → `ng-shared` → New runner.
  Nothing changes in any repository.
- **Keep one app on GitHub's machines:** give its repository a variable of the same name with the value
  `"ubuntu-latest"`, quotes included. A repository's own variable wins over the organization's.
- Jobs with keys (uploads, release gates, health checks) stay on GitHub's machines, since these Macs run
  pull requests' code. A job that needs Linux, Docker, Windows or an emulator stays there too.

### When our machines are offline

GitHub has no backup for an offline machine: a job sent to one waits, and fails after 24 hours. So where a variable
names our machines, the checks and the secret scan each start with a small job, "Pick a machine", on a GitHub machine.
It looks which of ours are online (`tools/pick_runner.py`), and the real job goes there:

| When | The job |
|---|---|
| One of our machines for it is online | runs on ours |
| They are online but all busy | waits its turn on ours; each job there ends within its time limit |
| They are all offline | runs on GitHub's |
| The key is missing or expired, or GitHub doesn't answer | runs on GitHub's, with a warning in the run |
| The small job starts, then hangs or breaks | runs on GitHub's, after two minutes at most |
| The run is cancelled during the small job | is cancelled too. GitHub doesn't count that as passed |
| GitHub refuses jobs (its allowance has run out) | goes to ours, because the small job is refused too; that one shows red, and it isn't a required check |
| GitHub refuses jobs and ours are offline | waits for ours |

- **Cost:** one minute for each run of the checks and one for the scan, on GitHub's smallest Linux machine
  (`ubuntu-slim`, a third of the usual price). An app that the variables don't reach skips it.
- **The key:** `RUNNER_STATUS_TOKEN`, a secret of the organization for the same repositories as the variables. It is a
  fine-grained personal access token of an owner of the organization, with `navgurukul` as its resource owner and one
  permission, organization → "Self-hosted runners": read-only. It can't change a machine or read any code. It runs out
  after the time its maker sets: put that day in an app's `SECRET_EXPIRY`.
- **A machine that goes offline after the pick** still leaves its job waiting. Cancel the run and re-run all its jobs.
- **A small job whose GitHub machine dies under it** may leave no answer, which looks the same as a refused one: the real
  job then goes to ours.
- It looks only at the organization's machines, not at one added for a single repository (`setup-mac.sh add`).
- The names of the required checks stay the same: `checks / All checks` and `secret-scan / gitleaks`.

## Changing this repo

Apps call it at `@v1`. Change it by pull request; `test.yml` runs the tests, checks every registry
row and checks that the build scan catches a planted key. Then move the `v1` tag to the new commit. A
change that would break callers gets `v2`.

    python -I -m unittest discover -s tests
    python -I tools/registry.py check
    node --test installs/tests/*.test.ts
