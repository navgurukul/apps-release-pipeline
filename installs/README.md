# The install counter

How many installs each shared Google Play link brings, for every NavGurukul app, in one place. Each install is one row, so
the number is a count and not an estimate. Play Console puts small numbers under "Other", and Google Analytics
keeps each app apart and estimates its user counts.

## A link

Every link that a person hands out has one format, for every app:

    https://play.google.com/store/apps/details?id=<package>&referrer=utm_source%3D<who>%26utm_medium%3Dreferral%26utm_campaign%3D<app>_<purpose>

    https://play.google.com/store/apps/details?id=org.navgurukul.ccc&referrer=utm_source%3Dkiran%26utm_medium%3Dreferral%26utm_campaign%3Dccc_growth

| Part | What it is |
|---|---|
| `<who>` | Who hands it out: a person, a team or a partner, always written the same way (`kiran`) |
| `referral` | The same in every link |
| `<app>` | The app's key in `registry/apps.toml`, with `_` for `-` (`ccc`, `grammar_power`) |
| `<purpose>` | What it is for, in a word or two (`growth`, `pilot`) |

Small English letters, digits and `_`, at most 80 in a tag. No email address or phone number, because anyone who gets
the link can read it.

**Make one on the link maker:** <https://navgurukul.github.io/apps-release-pipeline/installs/links.html>. Pick the app, type
who and what for, copy the link. It is `links.html` here, one page with nothing to install; GitHub Pages serves it from
main.

**Links that are already out** keep working, and are counted under the names they have. Don't rename them: a new name
starts a new line in the numbers.

**An app's own Share button** isn't a person: it says `utm_source=<app>` and `utm_medium=share`, so its installs have a
line of their own.

**Referral codes** fit in the same link: a code takes the place of `<who>`. The counter then has a line for each code
as it is, and the app can read the code when it first opens and send it along at sign-up. Codes can't differ only in
capitals, because the numbers don't tell those apart, and `utm_content` stays free for anything else.

## How an install is counted

1. The app asks the Play Store on the phone which link it was installed from (Google's Play Install Referrer library). Play
   remembers for 90 days, so a copy installed before the app could count is counted after its update.
2. When the phone is online, the app sends one count to the function `installs`: its package and version, the day it was
   installed, the link's `utm_` tags, and a random number made for this count.
3. The function checks it and keeps it. It answers 204; to anything else the app tries again later with the same number,
   and a number that is already there isn't kept twice.

`schema.sql` is the table and the view, `function/` the Supabase Edge Function, `links.html` the link maker, `tests/` their
tests.

A GET to the same address answers 200 while the counter works.

## Reading the numbers

    select * from installs.by_link order by app, installs desc;

## What it can't see

- A copy that is never opened, or whose phone never comes online after that.
- Which link it was, when the tags got lost on the way: someone who hears of the app and searches for it in Play counts as
  `(no link)`, and so can an install started from a computer.
- That it is the same person: a copy deleted and installed again counts again, and so does a second phone.
- That a count is genuine. The address is in the app, so someone could send made-up counts. A sudden jump under one link is
  worth a look at `counted_at`.

## Adding an app

1. In the app: read the referrer once, send the count, try again until it has arrived. `InstallCounter.kt` and
   `core/InstallCount.kt` in `navgurukul/ccc-exam-prep` are the ones to copy. An app that already uses WorkManager copies
   the package `org.navgurukul.installs` from `navgurukul/grammar-power-android` instead. Expo apps have
   `Application.getInstallReferrerAsync()`.
2. Its package name in `APPS` (`function/handler.ts`), and deploy the function.
3. `installs = true` in its row in `registry/apps.toml` and `"counts": true` in `links.html`, once the app's main branch
   counts. The registry check compares the row with `APPS`, and the tests compare it with `links.html`.
4. Its privacy policy, its own privacy page and Play's Data safety form (Device or other IDs, collected, for Analytics).
   In an app for children, check Play's Families policy first, and send less: `src/lib/install-count.ts` in `navgurukul/noodle-expo`
   counts only installs from a shared link, so it has no `(no link)` line.

## Where it runs

In the Supabase project "Ella Mobile", in a schema of its own (`installs`) that Supabase's API can't reach, and as a function
of its own that Ella's deploys don't touch. It needs no key: the function uses the database address Supabase gives it. Deploy it
without Supabase's token check (`verify_jwt` off), because a phone that has just installed an app has no token.
