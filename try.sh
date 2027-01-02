# The old and the new scripts, as users named like ours, started the way GitHub starts them.
exec 2>&1
R=/usr/local/ng-runners
hooks() { # writes what setup-mac.sh at commit $1 would write
  git show "$1:machines/setup-mac.sh" > /tmp/setup.sh
  { echo "SHARED_BEFORE=$R/bin/before-shared-job.sh; SHARED_AFTER=$R/bin/after-shared-job.sh"
    sed -n '/^shared_hooks() {/,/^}/p' /tmp/setup.sh; echo shared_hooks; } > /tmp/hooks.sh
  sudo mkdir -p $R/bin && sudo /bin/bash /tmp/hooks.sh
}
n=480
for u in ghr-quick-1 ghr-heavy-1 ghr-heavy-2; do
  n=$((n+1))
  sudo dseditgroup -o create -i $n $u
  for kv in "UniqueID $n" "PrimaryGroupID $n" "UserShell /bin/bash" "NFSHomeDirectory /Users/$u"; do sudo dscl . -create /Users/$u $kv; done
  sudo install -d -m 700 -o $u -g $u /Users/$u
  sudo -u $u mkdir -p /Users/$u/lane/runner/_work/app/app /Users/$u/lane/runner/_diag /Users/$u/lane/tmp /Users/$u/lane/kept/none
  sudo -u $u ln -sfn /Users/$u/lane/kept/none /Users/$u/lane/home
done
sudo cp "$(command -v jq)" $R/jq 2>/dev/null || true
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
cd /
GH="/bin/bash --noprofile --norc -e -o pipefail"
as() { u=$1; shift; sudo -H -u $u env PATH=$PATH "$@"; }
count() { # label user setup-command
  ok=0; bad=0
  for i in $(seq 1 25); do
    [ -n "$3" ] && as $2 /bin/bash -c "$3"
    if as $2 $GH $R/bin/after-shared-job.sh > /dev/null; then ok=$((ok+1)); else bad=$((bad+1)); fi
  done
  echo "$1 | $2 | passed $ok, failed $bad"
}
round() {
  for u in ghr-quick-1 ghr-heavy-1 ghr-heavy-2; do
    count "$1, nothing left running" $u ""
  done
  count "$1, a program still running" ghr-heavy-1 "nohup sleep 300 >/dev/null 2>&1 &"
  count "$1, programs just ending" ghr-quick-1 "for t in .01 .02 .03 .04 .05 .06 .08 .1; do nohup sleep \$t >/dev/null 2>&1 & done"
  count "$1, one that ignores TERM" ghr-heavy-1 "nohup /bin/bash -c 'trap \"\" TERM; for i in 1 2 3 4 5 6 7 8 9; do sleep 1; done' >/dev/null 2>&1 &"
  echo "left running: $(ps -U ghr-heavy-1 -o pid=,comm= | wc -l)"
}

alive() { ps -U $1 -o pid=,ppid=,comm= | tr "\n" ";"; echo; }
for v in 8bba01d HEAD; do
  cd "$GITHUB_WORKSPACE"; hooks $v; cd /
  echo "=== $v"
  echo "- kill with one live and one ended program: "; sleep 30 & /bin/bash -c "kill -TERM $! 99990; echo ended with \$?"
  for what in "sleep 300" "/bin/bash -c 'trap : TERM; while :; do sleep .2; done'"; do
    as ghr-heavy-1 /bin/bash -c "nohup $what >/dev/null 2>&1 & sleep .3"
    echo "- $what | before: $(alive ghr-heavy-1)"
    as ghr-heavy-1 $GH -x $R/bin/after-shared-job.sh 2>&1 | grep -E "^\++ (kill|sleep|find|exit|df)|left\+="; echo "ended with ${PIPESTATUS[0]} | after: $(alive ghr-heavy-1)"
    sudo pkill -9 -U ghr-heavy-1; sleep .2
  done
done
