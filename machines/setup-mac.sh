#!/bin/bash
# Turns a spare Mac with Apple silicon into a machine that runs GitHub checks for chosen PRIVATE repositories.
#
#   sudo bash setup-mac.sh join                           makes it one of the shared machines for all our private repositories
#   sudo bash setup-mac.sh join 1                         the same, with one long job at a time instead of what its memory allows
#   sudo bash setup-mac.sh join one-for-now               the same, but only one long job until an owner switches the rest on in GitHub
#   sudo bash setup-mac.sh leave                          takes it out of the shared machines again
#   sudo bash setup-mac.sh android                        lets it build Android apps (you read and accept Google's licence)
#   sudo bash setup-mac.sh base                           the preparation alone. join does it by itself on a new Mac
#   sudo bash setup-mac.sh add navgurukul/ella_mobile     registers it for one repository (asks for the token)
#   sudo bash setup-mac.sh add navgurukul/ella_mobile 2   the same, with two jobs at a time
#   sudo bash setup-mac.sh add-releases navgurukul/ella_mobile   a separate, locked user for its hourly checks and deploys
#   sudo bash setup-mac.sh status                         what is running, and what would stop it
#   sudo bash setup-mac.sh remove navgurukul/ella_mobile  takes it off again (asks for the token)
#   sudo bash setup-mac.sh sleep-again                    lets the Mac sleep as before
#
# Shared machines: each place for a job is a hidden user of its own without admin rights, and the number of places
# depends on the Mac, not on how many repositories use it. "add" gives one repository a user to itself.
# The jobs start with the Mac, before anyone signs in.
# The token is typed at a prompt that doesn't show it, and is never written to a file.
# Written for the bash that comes with macOS (3.2).
set -euo pipefail

ROOT=/usr/local/ng-runners
LABEL=ng-desktop
HOOK=$ROOT/bin/after-job.sh
GATE=$ROOT/bin/before-release-job.sh
SHARED_BEFORE=$ROOT/bin/before-shared-job.sh
SHARED_AFTER=$ROOT/bin/after-shared-job.sh
SHARED_GROUP=ng-shared        # the organization's runner group for checks of private repositories
ORG_URL=https://github.com/navgurukul
LICENCES=$ROOT/android-licences
RELEASE_GROUP=ella-releases   # the organization's runner group that only main's release workflows may use
GROUP_ARGS=(--labels "$LABEL")
GATE_LINES=""
FIRST_PATH=""   # release jobs find Python 3.12 before the older one that comes with Apple's tools
DAEMONS=/Library/LaunchDaemons

say() { printf '\n== %s\n' "$*"; }
die() { printf 'Stopped: %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || die "start it with sudo"
[ "$(uname -s)-$(uname -m)" = Darwin-arm64 ] || die "this is for Macs with Apple silicon only"

# navgurukul/ella_mobile -> SLUG=ella-mobile, ACCOUNT=ghr-ella-mobile, HOME_DIR=/Users/ghr-ella-mobile
names() {
  REPO="${1:-}"
  [[ "$REPO" =~ ^navgurukul/[A-Za-z0-9._-]+$ ]] || die "name the repository like navgurukul/ella_mobile"
  SLUG="$(printf '%s' "${REPO#navgurukul/}" | tr '[:upper:]' '[:lower:]' | tr -c 'a-z0-9' '-')"
  ACCOUNT="ghr-$SLUG"; ACCOUNT="${ACCOUNT:0:31}"
  HOME_DIR="/Users/$ACCOUNT"
}

# The release runner's own user: ghr-ella-mobile-rel. Its files can't be read by the user that runs pull requests.
release_names() {
  names "$1"
  SLUG="$SLUG-rel"; ACCOUNT="ghr-$SLUG"; ACCOUNT="${ACCOUNT:0:31}"; HOME_DIR="/Users/$ACCOUNT"; LABEL=ng-release
}

# A public repository would let a stranger's pull request run code here. GitHub answers 200 without a sign-in only for those.
refuse_public() {
  local code
  code="$(curl -sS -o /dev/null -w '%{http_code}' --proto '=https' "https://api.github.com/repos/$REPO")" || die "can't reach GitHub"
  case "$code" in
    404) ;;
    200) die "$REPO is public. This machine is for private repositories only." ;;
    *) die "GitHub answered $code, so I couldn't check that $REPO is private. Try again later." ;;
  esac
}

ask_token() {
  printf 'Paste the token from GitHub'\''s Settings > Actions > Runners page (it stays hidden): '
  IFS= read -rs TOKEN; echo
  [ -n "$TOKEN" ] || die "no token given"
}

# Everything inside a runner's own folders is done as that user, never as the administrator: code from a pull request
# has run there, so a file in them may not be what it was.
as_user() { sudo -H -u "$ACCOUNT" "$@"; }

# Two Macs can have the same name, and GitHub would replace one's runners with the other's. The serial number tells them apart.
machine_name() {
  local serial
  serial="$(ioreg -rd1 -c IOPlatformExpertDevice | awk -F'"' '/IOPlatformSerialNumber/ { print $4 }')"
  [ -n "$serial" ] || die "couldn't read this Mac's serial number"
  printf '%s-%s' "$(hostname -s | cut -c 1-30)" "$(printf '%s' "$serial" | shasum -a 256 | cut -c 1-4)"
}

shared_daemons() { find "$DAEMONS" -maxdepth 1 -name "org.navgurukul.shared.*.plist" | sort; }

daemons() { find "$DAEMONS" -maxdepth 1 -name "org.navgurukul.runner.$SLUG.[0-9].plist" | sort; }

free_gb() { df -g /Users | tail -1 | awk '{ print $4 }'; }

# Downloads a project's newest release file, checked against the SHA-256 that GitHub publishes for it, into ARCHIVE.
download_release() {
  local project="$1" pattern="$2" line url digest
  curl -fsS --proto '=https' -o "$WORK/release.json" "https://api.github.com/repos/$project/releases/latest"
  line="$(/usr/bin/python3 -I -c '
import json, re, sys
for a in json.load(open(sys.argv[1]))["assets"]:
    if re.fullmatch(sys.argv[2], a["name"]):
        print(a["browser_download_url"], a.get("digest") or "none")
' "$WORK/release.json" "$pattern")"
  url="${line%% *}"; digest="${line##* }"
  [[ "$url" == "https://github.com/$project/releases/download/"* ]] || die "GitHub's list for $project has no file for this Mac"
  [[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]] || die "GitHub's list for $project has no checksum"
  ARCHIVE="$WORK/$(basename "$url")"
  curl -fsSL --proto '=https' --retry 3 -o "$ARCHIVE" "$url"
  [ "$(shasum -a 256 "$ARCHIVE" | cut -d ' ' -f 1)" = "${digest#sha256:}" ] || die "the checksum of $(basename "$url") doesn't match"
  chmod 644 "$ARCHIVE"
}

work_folder() { WORK="$(mktemp -d /tmp/ng-setup.XXXXXX)"; chmod 755 "$WORK"; trap 'rm -rf "$WORK"' EXIT; }

no_sleep() {
  pmset -a disablesleep 1   # also with the lid closed
  pmset -a sleep 0 disksleep 0 powernap 0
}

base() {
  local free
  [ "$(sw_vers -productVersion | cut -d . -f 1)" -ge 15 ] || die "update macOS to 15 or newer first (System Settings > General > Software Update)"
  if ! xcode-select -p > /dev/null 2>&1; then
    xcode-select --install > /dev/null 2>&1 || true
    die "a window should have opened to install Apple's Command Line Tools. Read its licence, install them, then run this again."
  fi
  git --version > /dev/null 2>&1 || die "git doesn't run yet. Run 'sudo xcodebuild -license' to read and accept Xcode's licence, then run this again."
  free="$(free_gb)"
  [ "$free" -ge 40 ] || die "only $free GB free. Ella's tests need about 40 GB."

  say "Never sleep, also with the lid closed"
  no_sleep

  say "The clean-up that runs after every job"
  install -d -m 755 "$ROOT" "$ROOT/bin"
  cat > "$HOOK" <<'CLEAN'
#!/bin/bash
# Runs as the runner's own user after every job: removes the job's files and keeps the downloads.
# Below 20 GB free it removes those too, and the next job downloads what it needs. Never fails a job.
# GitHub starts this with "bash -e -o pipefail", where one file that can't be removed would end it and fail the job.
set +e +o pipefail -u
case "${GITHUB_WORKSPACE:-}" in
  /Users/ghr-*/runner-[0-9]/_work/*) find "$GITHUB_WORKSPACE" -mindepth 1 -delete 2>/dev/null ;;
esac
here="$(cd "$(dirname "$(dirname "${RUNNER_TEMP:-/nonexistent/x}")")" 2>/dev/null && pwd)"
case "$here" in
  /Users/ghr-*/runner-[0-9])
    find "$here/tmp" -mindepth 1 -delete 2>/dev/null
    find "$here/_diag" -name '*.log' -mtime +14 -delete 2>/dev/null
    if [ "$(df -g "$here" | tail -1 | awk '{ print $4 }')" -lt 20 ]; then
      echo "Less than 20 GB free: removing kept downloads."
      rm -rf "$here/_work/_tool" "$here/pub-cache"
    fi ;;
esac
exit 0
CLEAN
  chmod 755 "$HOOK"

  say "Two small tools: GitHub's command line and jq"
  work_folder
  download_release jqlang/jq 'jq-macos-arm64'
  install -m 755 "$ARCHIVE" "$ROOT/bin/jq"
  download_release cli/cli 'gh_[0-9.]+_macOS_arm64\.zip'
  unzip -q "$ARCHIVE" -d "$WORK/gh"
  install -m 755 "$WORK"/gh/*/bin/gh "$ROOT/bin/gh"

  say "Python 3.12, for the hourly checks and deploys"
  download_release astral-sh/python-build-standalone 'cpython-3\.12\.[0-9]+\+[0-9]+-aarch64-apple-darwin-install_only\.tar\.gz'
  rm -rf "$ROOT/python.new"; install -d -m 755 "$ROOT/python.new"
  tar -xzf "$ARCHIVE" -C "$ROOT/python.new" --strip-components 1
  chown -R root:wheel "$ROOT/python.new"
  rm -rf "$ROOT/python"; mv "$ROOT/python.new" "$ROOT/python"

  # A second lock behind GitHub's runner group: the release user takes a job only from main of its own repository.
  cat > "$GATE" <<'LOCK'
#!/bin/bash
set -u
ok=no
if [ "${GITHUB_REF:-}" = refs/heads/main ] && [ "${GITHUB_REPOSITORY:-}" = "${NG_RELEASE_REPO:-none}" ]; then
  case "${GITHUB_EVENT_NAME:-} ${GITHUB_WORKFLOW_REF:-}" in
    "schedule $NG_RELEASE_REPO/.github/workflows/"*"@refs/heads/main") ok=yes ;;
    "push $NG_RELEASE_REPO/.github/workflows/"*"@refs/heads/main") ok=yes ;;
    "workflow_dispatch $NG_RELEASE_REPO/.github/workflows/"*"@refs/heads/main") ok=yes ;;
  esac
fi
[ "$ok" = yes ] && exit 0
echo "::error::This machine's release user takes jobs only from main of ${NG_RELEASE_REPO:-its repository}."
exit 1
LOCK
  chmod 755 "$GATE"

  echo
  filevault_note
  echo "The Mac is prepared. Go on with the next step on your list."
}

shared_hooks() {
  cat > "$SHARED_BEFORE" <<'BEFORE'
#!/bin/bash
# Runs before every job on a shared machine, as that place's own user (ghr-heavy-1, ghr-quick-1, ...).
# Each repository has a home folder of its own, lane/kept/<repository>, with its downloads and settings, so one
# repository's leftovers don't get in another's way. lane/home is a link to the one in use.
set -u
refuse() { echo "::error::$1"; exit 1; }
me="$(id -un)"
[[ "$me" =~ ^ghr-(heavy|quick)-[0-9]$ ]] || refuse "This machine isn't set up right: jobs run as $me."
[[ "${GITHUB_REPOSITORY:-}" =~ ^navgurukul/([A-Za-z0-9._-]+)$ ]] || refuse "This machine is for NavGurukul's repositories only."
name="r-${BASH_REMATCH[1]}"
[ "$(jq -r '.repository.private' "${GITHUB_EVENT_PATH:-/dev/null}" 2>/dev/null)" = true ] ||
  refuse "This machine takes jobs from private repositories only."
/usr/local/ng-runners/bin/after-shared-job.sh leftovers  # a job that was cut off may not have cleaned up
lane="/Users/$me/lane"
mkdir -p "$lane/kept/$name/tools" && touch "$lane/kept/$name/.used" || refuse "This machine couldn't make a folder for $name."
[ -L "$lane/home" ] && ln -sfn "$lane/kept/$name" "$lane/home" || refuse "This machine couldn't open $name's folder."
if [ -d /usr/local/ng-runners/android-licences ]; then
  mkdir -p "$lane/home/android-sdk/licenses" && cp /usr/local/ng-runners/android-licences/* "$lane/home/android-sdk/licenses/"
fi
exit 0
BEFORE
  cat > "$SHARED_AFTER" <<'AFTER'
#!/bin/bash
# Runs after every job on a shared machine, as that place's own user, and never fails a job. Stops what the job left
# running, removes its files, and keeps downloads while there is room.
# GitHub starts this with "bash -e -o pipefail". The list of what is left running also has the ps that made it, which has
# ended by then. So kill reports an error when nothing else is left, and -e would end this script there and fail the job.
set +e +o pipefail -u
me="$(id -un)"
[[ "$me" =~ ^ghr-(heavy|quick)-[0-9]$ ]] || exit 0

# This script's own line of parents is the runner itself. Everything else of this user belongs to the job.
keep=" $$ "; p=$$
while p="$(ps -o ppid= -p "$p" 2>/dev/null | tr -d ' ')" && [ -n "$p" ] && [ "$p" -gt 1 ]; do keep="$keep$p "; done
for signal in TERM KILL; do
  left=()
  while read -r pid parent; do
    [ "$parent" = $$ ] && continue
    case "$keep" in *" $pid "*) ;; *) left+=("$pid") ;; esac
  done < <(ps -U "$(id -u)" -o pid=,ppid=)
  [ "${#left[@]}" -gt 0 ] || break
  kill -"$signal" "${left[@]}" 2>/dev/null
  [ "$signal" = KILL ] || sleep 1
done

# The job's own checkout (the folder itself stays, since a job that is starting needs it), and its temporary files.
for used in /Users/"$me"/lane/runner/_work/*/; do
  case "$(basename "$used")" in _* | '*') ;; *) find "$used" -mindepth 2 -delete 2>/dev/null ;; esac
done
find /Users/"$me"/lane/tmp -mindepth 1 -delete 2>/dev/null
find /Users/"$me"/lane/runner/_diag -name '*.log' -mtime +14 -delete 2>/dev/null
[ "${1:-}" = leftovers ] && exit 0

# Below 25 GB free, the repository that has been away longest gives up its downloads first.
free() { df -g /Users | tail -1 | awk '{ print $4 }'; }
while [ "$(free)" -lt 25 ]; do
  oldest="$(ls -1tr /Users/"$me"/lane/kept/r-*/.used 2>/dev/null | head -1)"
  name="$(basename "$(dirname "$oldest")")"
  [[ "$name" =~ ^r-[A-Za-z0-9._-]+$ ]] || break
  echo "Little room left: removing kept downloads of ${name#r-}."
  chmod -R u+w /Users/"$me"/lane/kept/"$name" 2>/dev/null
  find /Users/"$me"/lane/kept/"$name" -delete || break
done
exit 0
AFTER
  chmod 755 "$SHARED_BEFORE" "$SHARED_AFTER"
}

# One place for a job: its user, its runner in the shared group, and its service.
place() {
  local kind="$1" i="$2" gets="$3" lane dir name label
  SLUG="$kind-$i"; ACCOUNT="ghr-$SLUG"; HOME_DIR="/Users/$ACCOUNT"
  lane="$HOME_DIR/lane"; dir="$lane/runner"; name="$MACHINE-$SLUG"; label="org.navgurukul.shared.$SLUG"
  make_user
  if [[ " $(id -Gn "$ACCOUNT") " == *" admin "* ]]; then die "$ACCOUNT has admin rights, so I stopped"; fi
  install -d -m 700 -o "$ACCOUNT" -g "$ACCOUNT" "$HOME_DIR"
  if [ -f "$dir/.runner" ]; then
    echo "$name is already registered."
  else
    say "Registering $name"
    as_user mkdir -p "$dir" "$dir/_diag" "$lane/tmp" "$lane/kept/none"
    as_user ln -sfn "$lane/kept/none" "$lane/home"
    as_user tar -xzf "$ARCHIVE" -C "$dir"
    ( cd "$dir" && export ACTIONS_RUNNER_INPUT_TOKEN="$TOKEN" && sudo -H --preserve-env=ACTIONS_RUNNER_INPUT_TOKEN -u "$ACCOUNT" \
        ./config.sh --unattended --url "$ORG_URL" --name "$name" --labels "$gets" --runnergroup "$SHARED_GROUP" --replace ) ||
      die "GitHub didn't take $name. The token may be older than an hour, or the group $SHARED_GROUP may not exist yet. Nothing else on this Mac has changed, and you can run this again."
    printf '%s\n' "LANG=en_US.UTF-8" "RUNNER_TOOL_CACHE=$lane/home/tools" "PUB_CACHE=$lane/home/pub-cache" \
      "ANDROID_HOME=$lane/home/android-sdk" "ACTIONS_RUNNER_HOOK_JOB_STARTED=$SHARED_BEFORE" \
      "ACTIONS_RUNNER_HOOK_JOB_COMPLETED=$SHARED_AFTER" | as_user tee -a "$dir/.env" > /dev/null
    echo "$ROOT/python/bin:$ROOT/bin:/usr/bin:/bin:/usr/sbin:/sbin" | as_user tee "$dir/.path" > /dev/null
    as_user cp "$dir/bin/runsvc.sh" "$dir/runsvc.sh"
  fi
  JOB_HOME="$lane/home"; JOB_TMP="$lane/tmp"
  write_daemon "$label" "$dir"
  launchctl print "system/$label" > /dev/null 2>&1 || launchctl bootstrap system "$DAEMONS/$label.plist"
}

join() {
  local cores mem fits heavy i rest=ng-heavy
  cores="$(sysctl -n hw.ncpu)"; mem=$(( $(sysctl -n hw.memsize) / 1073741824 ))
  fits=$(( mem / 8 )); [ $(( cores / 4 )) -ge "$fits" ] || fits=$(( cores / 4 ))
  [ "$fits" -le 9 ] || fits=9
  [ "$fits" -ge 1 ] || die "this Mac is too small: a long job needs 4 processor cores and 8 GB of memory."
  if [ "${1:-}" = one-for-now ]; then heavy="$fits"; rest=ng-spare; else heavy="${1:-$fits}"; fi
  if ! [[ "$heavy" =~ ^[1-9]$ ]] || [ "$heavy" -gt "$fits" ]; then die "this Mac has room for 1 to $fits long jobs at a time"; fi
  i="$(shared_daemons | grep -c 'heavy-' || true)"
  [ "$i" -le "$heavy" ] || die "this Mac already has $i places for long jobs. Run leave first to give it fewer."
  cd /  # the runners' users can't read your home folder
  if ! [ -x "$ROOT/python/bin/python3.12" ] || ! [ -x "$ROOT/bin/jq" ]; then base; fi
  shared_hooks
  MACHINE="$(machine_name)"
  echo
  echo "$MACHINE: $heavy long jobs at a time, and one place for quick ones."
  if [ "$rest" = ng-spare ]; then echo "Only one of the long places takes jobs for now. The others wait until their label is changed to ng-heavy on GitHub."; fi
  ask_token
  say "Downloading GitHub's runner"
  work_folder
  download_release actions/runner 'actions-runner-osx-arm64-[0-9.]+\.tar\.gz'
  place heavy 1 ng-heavy
  for ((i = 2; i <= heavy; i++)); do place heavy "$i" "$rest"; done
  place quick 1 ng-quick
  unset TOKEN
  say "Done. The organization's Settings > Actions > Runner groups > $SHARED_GROUP should now show $((heavy + 1)) Idle runners from $MACHINE."
}

leave() {
  local plist label
  [ -n "$(shared_daemons)" ] || die "this Mac isn't one of the shared machines"
  echo "A job that is running now is cut off. On the Runners page, open one of this Mac's runners and choose Remove: it shows a token."
  ask_token
  cd /
  for plist in $(shared_daemons); do
    label="$(basename "$plist" .plist)"; SLUG="${label#org.navgurukul.shared.}"; ACCOUNT="ghr-$SLUG"; HOME_DIR="/Users/$ACCOUNT"
    launchctl bootout "system/$label" || true
    rm -f "$plist"
    ( cd "$HOME_DIR/lane/runner" && export ACTIONS_RUNNER_INPUT_TOKEN="$TOKEN" && \
        sudo -H --preserve-env=ACTIONS_RUNNER_INPUT_TOKEN -u "$ACCOUNT" ./config.sh remove ) || echo "Remove $SLUG on GitHub by hand."
  done
  unset TOKEN
  echo "This Mac no longer takes shared jobs. Its files are still in /Users/ghr-heavy-1 and the folders beside it."
}

# Android builds need Google's licence. The person at the Mac reads and accepts it here, and each repository's builds then
# download the Android files they name. Nothing is accepted on their behalf.
android() {
  local java line
  [ -x "$ROOT/python/bin/python3.12" ] || die "run 'join' first"
  work_folder
  say "Java, for Google's licence tool"
  download_release adoptium/temurin17-binaries 'OpenJDK17U-jre_aarch64_mac_hotspot_[0-9._]+\.tar\.gz'
  mkdir "$WORK/java"; tar -xzf "$ARCHIVE" -C "$WORK/java"
  java="$(find "$WORK/java" -maxdepth 4 -type d -path '*/Contents/Home' | head -1)"
  [ -x "$java/bin/java" ] || die "couldn't unpack Java"
  say "Google's Android command line tools"
  curl -fsS --proto '=https' --retry 3 -o "$WORK/list.xml" "https://dl.google.com/android/repository/repository2-3.xml"
  line="$(/usr/bin/python3 -I -c '
import re, sys, xml.etree.ElementTree as tree
for package in tree.parse(sys.argv[1]).getroot().iter("remotePackage"):
    if package.get("path") == "cmdline-tools;latest":
        for file in package.iter("complete"):
            name, sum = file.findtext("url"), file.findtext("checksum")
            if re.fullmatch(r"commandlinetools-mac-[0-9]+_latest\.zip", name) and re.fullmatch("[0-9a-f]{40}", sum):
                print(name, sum)
' "$WORK/list.xml" | head -1)"
  [ -n "$line" ] || die "Google's list has no command line tools for Macs"
  curl -fsSL --proto '=https' --retry 3 -o "$WORK/tools.zip" "https://dl.google.com/android/repository/${line% *}"
  [ "$(shasum -a 1 "$WORK/tools.zip" | cut -d ' ' -f 1)" = "${line#* }" ] || die "the checksum of Google's tools doesn't match"
  mkdir "$WORK/sdk"; unzip -q "$WORK/tools.zip" -d "$WORK/sdk"
  JAVA_HOME="$java" "$WORK/sdk/cmdline-tools/bin/sdkmanager" --sdk_root="$WORK/sdk" --licenses
  [ -f "$WORK/sdk/licenses/android-sdk-license" ] || die "the licence wasn't accepted, so this Mac can't build Android apps"
  install -d -m 755 "$LICENCES"
  install -m 644 "$WORK"/sdk/licenses/* "$LICENCES/"
  echo "Done. Android builds can run here."
}

filevault_note() {
  if [[ "$(fdesetup status)" == *"FileVault is On"* ]]; then
    echo "FileVault is on: after every restart, someone has to sign in once before the jobs start."
  else
    echo "FileVault is off: the jobs start by themselves after a restart."
  fi
}

# A hidden user that can't sign in and has no admin rights, with a group of its own.
make_user() {
  local n taken
  if id "$ACCOUNT" > /dev/null 2>&1; then return; fi
  n=450
  taken=" $( (dscl . -list /Users UniqueID; dscl . -list /Groups PrimaryGroupID) | awk '{ print $2 }' | tr '\n' ' ')"
  while [[ "$taken" == *" $n "* ]]; do
    n=$((n + 1)); [ "$n" -lt 500 ] || die "no free user number"
  done
  dseditgroup -o create -r "GitHub checks" -i "$n" "$ACCOUNT"
  dscl . -create "/Users/$ACCOUNT"
  dscl . -create "/Users/$ACCOUNT" UniqueID "$n"
  dscl . -create "/Users/$ACCOUNT" PrimaryGroupID "$n"
  dscl . -create "/Users/$ACCOUNT" RealName "GitHub checks: $SLUG"
  dscl . -create "/Users/$ACCOUNT" UserShell /bin/bash
  dscl . -create "/Users/$ACCOUNT" Password '*'
  dscl . -create "/Users/$ACCOUNT" IsHidden 1
  dscl . -create "/Users/$ACCOUNT" NFSHomeDirectory "$HOME_DIR"
  id "$ACCOUNT" > /dev/null 2>&1 || die "macOS didn't create the user. If it asked whether Terminal may administer this computer, allow it and run this again."
}

write_daemon() {
  local name="$1" dir="$2" plist="$DAEMONS/$1.plist"
  cat > "$plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$name</string>
  <key>UserName</key><string>$ACCOUNT</string>
  <key>GroupName</key><string>$ACCOUNT</string>
  <key>WorkingDirectory</key><string>$dir</string>
  <key>ProgramArguments</key><array><string>/bin/bash</string><string>$dir/runsvc.sh</string></array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>ACTIONS_RUNNER_SVC</key><string>1</string>
    <key>HOME</key><string>${JOB_HOME:-$HOME_DIR}</string>
    <key>USER</key><string>$ACCOUNT</string>
    <key>LOGNAME</key><string>$ACCOUNT</string>
    <key>TMPDIR</key><string>${JOB_TMP:-$dir/tmp}</string>$GATE_LINES
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>15</integer>
  <key>ProcessType</key><string>Interactive</string>
  <key>SessionCreate</key><true/>
  <key>SoftResourceLimits</key><dict><key>NumberOfFiles</key><integer>65536</integer></dict>
  <key>HardResourceLimits</key><dict><key>NumberOfFiles</key><integer>65536</integer></dict>
  <key>StandardOutPath</key><string>$dir/_diag/service-out.txt</string>
  <key>StandardErrorPath</key><string>$dir/_diag/service-err.txt</string>
</dict>
</plist>
PLIST
  chown root:wheel "$plist"; chmod 644 "$plist"
  plutil -lint -s "$plist"
}

register() {
  local dir="$1" name="$2"
  say "Registering $name"
  as_user mkdir -p "$dir" "$dir/tmp" "$dir/_diag"
  as_user tar -xzf "$ARCHIVE" -C "$dir"
  ( cd "$dir" && export ACTIONS_RUNNER_INPUT_TOKEN="$TOKEN" && sudo -H --preserve-env=ACTIONS_RUNNER_INPUT_TOKEN -u "$ACCOUNT" \
      ./config.sh --unattended --url "$REGISTER_URL" --name "$name" "${GROUP_ARGS[@]}" --replace )
  printf '%s\n' "LANG=en_US.UTF-8" "ACTIONS_RUNNER_HOOK_JOB_COMPLETED=$HOOK" "PUB_CACHE=$dir/pub-cache" | as_user tee -a "$dir/.env" > /dev/null
  echo "$FIRST_PATH$ROOT/bin:/usr/bin:/bin:/usr/sbin:/sbin" | as_user tee "$dir/.path" > /dev/null
  as_user cp "$dir/bin/runsvc.sh" "$dir/runsvc.sh"
}

add() {
  if [ "${RELEASES:-no}" = yes ]; then release_names "${1:-}"; else names "${1:-}"; fi
  [ -x "$HOOK" ] && [ -x "$GATE" ] || die "run 'base' first"
  REGISTER_URL="https://github.com/$REPO"
  if [ "${RELEASES:-no}" = yes ]; then
    # Registered with the organization, straight into the group, so that GitHub itself keeps pull requests off it.
    REGISTER_URL="https://github.com/${REPO%%/*}"
    GROUP_ARGS=(--labels "$LABEL" --runnergroup "$RELEASE_GROUP")
    FIRST_PATH="$ROOT/python/bin:"
    GATE_LINES="
    <key>ACTIONS_RUNNER_HOOK_JOB_STARTED</key><string>$GATE</string>
    <key>NG_RELEASE_REPO</key><string>$REPO</string>"
  fi
  local cores mem lanes i dir name label
  cores="$(sysctl -n hw.ncpu)"; mem=$(( $(sysctl -n hw.memsize) / 1073741824 ))
  lanes="${2:-1}"
  [[ "$lanes" =~ ^[1-4]$ ]] || die "jobs at a time must be 1 to 4"
  if [ "$cores" -lt $((lanes * 4)) ] || [ "$mem" -lt $((lanes * 7)) ]; then
    die "$lanes at a time needs $((lanes * 4)) processor cores and about $((lanes * 8)) GB of memory. This Mac has $cores and $mem."
  fi
  cd /  # the runner's user can't read your home folder
  refuse_public
  ask_token

  say "A hidden user without admin rights: $ACCOUNT"
  make_user
  if [[ " $(id -Gn "$ACCOUNT") " == *" admin "* ]]; then die "$ACCOUNT has admin rights, so I stopped"; fi
  install -d -m 700 -o "$ACCOUNT" -g "$ACCOUNT" "$HOME_DIR"

  say "Downloading GitHub's runner"
  work_folder
  download_release actions/runner 'actions-runner-osx-arm64-[0-9.]+\.tar\.gz'

  for i in $(seq 1 "$lanes"); do
    dir="$HOME_DIR/runner-$i"; name="$(hostname -s | cut -c 1-30)-$SLUG-$i"; label="org.navgurukul.runner.$SLUG.$i"
    if [ -f "$dir/.runner" ]; then
      echo "$name is already registered."
    else
      register "$dir" "$name"
    fi
    write_daemon "$label" "$dir"
    launchctl print "system/$label" > /dev/null 2>&1 || launchctl bootstrap system "$DAEMONS/$label.plist"
  done
  unset TOKEN
  if [ "${RELEASES:-no}" = yes ]; then
    say "Done. The organization's Settings > Actions > Runner groups > $RELEASE_GROUP should now show it as Idle."
  else
    say "Done. The repository's Settings > Actions > Runners page should now show it as Idle."
  fi
}

status() {
  local plist label state
  echo "Processor cores: $(sysctl -n hw.ncpu). Memory: $(( $(sysctl -n hw.memsize) / 1073741824 )) GB. Free disk: $(free_gb) GB."
  if [ "$(pmset -g | awk '$1 == "SleepDisabled" { print $2 }')" = 1 ]; then echo "Sleep: off."; else echo "Sleep: ON. The jobs stop when it sleeps. Run 'base' again."; fi
  filevault_note
  for plist in "$DAEMONS"/org.navgurukul.*.plist; do
    [ -f "$plist" ] || { echo "Nothing is connected yet."; break; }
    label="$(basename "$plist" .plist)"
    state="$(launchctl print "system/$label" 2>/dev/null | awk '$1 == "state" && !s { s = $3 } END { print s }' || true)"
    echo "$label: ${state:-stopped}"
  done
}

remove() {
  names "${1:-}"
  [ -n "$(daemons)" ] || die "$REPO isn't set up here"
  echo "On the Runners page, open the runner and choose Remove: it shows a token."
  ask_token
  local plist label i
  cd /
  for plist in $(daemons); do
    label="$(basename "$plist" .plist)"; i="${label##*.}"
    launchctl bootout "system/$label" || true
    rm -f "$plist"
    ( cd "$HOME_DIR/runner-$i" && export ACTIONS_RUNNER_INPUT_TOKEN="$TOKEN" && \
        sudo -H --preserve-env=ACTIONS_RUNNER_INPUT_TOKEN -u "$ACCOUNT" ./config.sh remove )
  done
  unset TOKEN
  echo "Taken off GitHub. Its files are still in $HOME_DIR."
}

case "${1:-}" in
  join) join "${2:-}" ;;
  leave) leave ;;
  android) android ;;
  base) base ;;
  add) add "${2:-}" "${3:-1}" ;;
  add-releases) RELEASES=yes; add "${2:-}" 1 ;;
  status) status ;;
  remove) remove "${2:-}" ;;
  sleep-again) pmset -a disablesleep 0; pmset -a sleep 10 disksleep 10; echo "The Mac can sleep again." ;;
  *) sed -n '2,16p' "$0"; exit 1 ;;
esac
