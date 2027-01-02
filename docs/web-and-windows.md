# Putting an app on the web and the Microsoft Store

For an app written in Kotlin and Compose (our Android starter). Word Power and Grammar Power went live this way: both
are websites and both are on the Microsoft Store. Copy from them, don't start from nothing. Their code is in
`navgurukul/word-power-android` and `navgurukul/grammar-power-android` (open to NavGurukul members).

An app written in Tauri (Ella Desktop) uses `desktop-draft.yml`, `desktop-publish.yml` and `desktop-gate.yml` instead;
see the [README](../README.md#the-release-gate).

**Let Claude do the work.** Open the app's repo in Claude Code with the `navgurukul` plugin on, and say: "Put this app on
the web and the Microsoft Store, following `docs/web-and-windows.md` in `navgurukul/apps-release-pipeline`." A person is
needed only for the steps marked **Person**.

## The rules

1. **One codebase.** Screens and learning logic live in one `shared/` module (Kotlin Multiplatform). Android, web and
   Windows are thin shells around it. Never write a screen twice.
2. **Android comes first.** Learners' saved progress must survive the move to `shared/`. Keep every saved key and
   content id. Install the old build, make progress, install the new build over it, and check the progress is there.
3. **A real layout for big screens.** Never a phone screen in the middle of a wide window. Copy `ui/Wide.kt` and
   `WideTest.kt` from Word Power, and look at every main screen at 390x844, 600x960, 768x1024, 1024x768, 1280x720 and
   1440x900 before anything ships (the `navgurukul:app-playbook` skill, section 4a).
4. **Content ships inside.** No download at first start. Windows works fully offline.
5. **CI builds and scans what people get**, never somebody's laptop. `actions/scan-build` in this repo opens a website folder
   or an `.msix` and fails if a key is inside.
6. **Counts are anonymous.** Never what a learner typed, no names, and a switch in Settings to turn them off. The
   privacy page names the web and Windows versions before they go live.
7. **No secrets in the repo**, and none in the website: everything a site serves is public.
8. **The owner says yes before a first public launch**, of the site or the Store app.

## 1. Move the code into `shared/`

- Make `shared/` with the Android target only. Move the logic and the screens there. Android must build, pass all its
  tests and pass the saved-progress check before you go on.
- Everything the app needs from the device goes through one `Host` interface: saved progress, files, voice, share, open a
  link, analytics, version. Each platform has its own: `AndroidHost`, `WebHost`, `DesktopHost`.
- Code in `commonMain` can't use `java.*` or `android.*`. Fonts and pictures move from `R` to Compose resources.
- Hide what a platform doesn't have (reminders, Play rating, phone-only steps). Don't leave a dead button.

## 2. The website

1. Add a `webApp/` module (Kotlin/Wasm), copied from Word Power: `index.html` is a plain HTML landing page, `app.html` is
   the app. Progress is kept in the browser's `localStorage`.
2. Add `.github/workflows/web.yml`. It builds the site and opens it as a cheap phone on slow 4G does; it fails if the page
   is ever empty while loading. It publishes nothing. Add `actions/scan-build` on the built folder, before it is kept as the
   `website` artifact.
3. A browser canvas has no fonts of its own. Ship the Devanagari (or other) font the app needs, cut down with
   `tools/web_fonts.py`. Use only fonts whose licence lets them be served from a public site.
4. Make a **public** repo `<app>-site` for the built site only, never the source. Copy `tools/publish_web.sh`; it puts a
   build there and GitHub Pages serves it. Download the `website` artifact of a green run on main and give the script that
   folder. Merging to main does not update the site; running this script does.
5. **Person:** in Route 53, add the CNAME `<name>` → `navgurukul.github.io`. In the site repo's Pages settings, set the
   custom domain and turn on "Enforce HTTPS".
6. Open the live address on a phone and on a laptop, in Chrome and Edge. Finish one lesson, reload, and check that the
   progress is still there.
7. To go back to an older version: `git revert` in the site repo, then push.

## 3. The Windows app

1. Add a desktop target to `shared/` and a `desktopApp/` module, copied from Word Power. It opens one landscape window and
   keeps progress in `%APPDATA%\<App name>`.
2. Copy `desktopApp/msix/make-msix.ps1` and the `msix` job from Word Power's `windows.yml`. The Store build is made with
   `-PstoreBuild=true`, which leaves out the app's own update check, because the Store updates it. Add a job after it on `ubuntu-latest` that downloads the `.msix` and runs
   `actions/scan-build` on it (`play-upload.yml` shows the setup it needs). Never submit a package whose scan hasn't passed.
3. You don't need a code-signing certificate. Upload the `.msix` unsigned; the Store signs it. An `.exe` or `.msi` shared
   outside the Store still shows the "unknown publisher" warning.
4. **The version can't start with 0, and its fourth part must be 0.** An app at 0.1.0 needs at least 1.0.0 for Windows
   (`make-msix.ps1` adds the last `.0`). Each new package needs a higher version than the last.
5. Try the package on a real Windows laptop before you submit: sign a copy with a test certificate (`-TestCertPfx`),
   install it, turn Wi-Fi off, finish a lesson, restart and check the progress. Then uninstall.

## 4. Feedback before the launch

1. **The team first**, on the website: a laptop each, one full lesson, and two questions: what confused you, and what
   would you change first?
2. **Then 5 to 10 learners**, on the computers they really use. Watch without helping. Note where they stop, not only what
   they say. Write no names or phone numbers in an issue.
3. Each problem becomes one issue in the app's repo. Fix what stopped someone from finishing a lesson before the Store
   submission; the rest can follow.

Until this is done, keep the site out of search (`<meta name="robots" content="noindex">` on both `index.html` and
`app.html`) and share its link only with the people trying it.

## 5. The Microsoft Store

1. **Person:** sign in to [Partner Center](https://partner.microsoft.com) with the NavGurukul Microsoft account (not the
   Google one). Reserve the app's name: New product → MSIX or PWA app. If you aren't allowed to, ask the account's owner.
   **A reserved name is lost if nothing is published in three months**, so reserve it when the build is nearly ready.
2. Copy the identity from Product management → Product identity into the app repo's variables, exactly as shown:
   `MSIX_IDENTITY_NAME`, `MSIX_PUBLISHER`, `MSIX_PUBLISHER_DISPLAY_NAME` and `MSIX_DISPLAY_NAME`. The Store refuses a
   package whose identity differs. Run the workflow again after setting them.
3. Write `store/msstore-listing.md` in the app's repo: short description, description, features, up to 7 search terms,
   category, privacy page. Leave out what only the phone app has. No claims we can't back up.
4. Screenshots: PNG, 1366x768 or larger, at least 4, from the wide layout. Never a phone picture.
5. In the submission: free, all markets, Windows Desktop only, the age-rating questions, the privacy page, then the
   `.msix` from the workflow's artifact.
6. Under Submission options, explain `runFullTrust`: "This is a desktop app built with Java (Compose Desktop) and packaged as
   MSIX. It needs full trust to run as a normal desktop program."
7. **Person:** answer the age-rating and policy questions truthfully, and press Submit once the feedback
   fixes are in and the owner has said yes.
   Certification takes up to three business days. If Microsoft rejects it, fix what the report says and submit again.
8. When it is live, put the Store link in the README, on the website and on the app's issue.

## Every release after that

- Update Windows and web in the same week as Android, so they don't fall behind.
- Web: give `tools/publish_web.sh` the `website` artifact of a green run on main. Windows: upload the new scanned `.msix` as an
  update in Partner Center.
- Write what is new for learners, in plain words.
