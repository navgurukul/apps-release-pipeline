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

alive() { ps -U $1 -o comm= | grep -c "^sleep\|slow" ; }
cat > /tmp/job.sh <<'J'
# A job's leftover, still alive when the clean-up starts, under the same parent as the clean-up.
case $1 in
  none) ;;
  ends-at-once) nohup sleep 300 > /dev/null 2>&1 & ;;
  ends-slowly) nohup /bin/bash -c 'trap : TERM; while :; do sleep .2; done' > /dev/null 2>&1 & ;;
esac
p=$!; sleep .2
[ -z "$p" ] || kill -0 $p || echo "NOT ALIVE BEFORE"
/bin/bash --noprofile --norc -e -o pipefail /usr/local/ng-runners/bin/after-shared-job.sh; r=$?
[ -z "$p" ] || { sleep .1; kill -0 $p 2>/dev/null && echo "STILL ALIVE AFTER"; }
exit $r
J
chmod 644 /tmp/job.sh
for v in 8bba01d HEAD; do
  cd "$GITHUB_WORKSPACE"; hooks $v; cd /
  for u in ghr-quick-1 ghr-heavy-1 ghr-heavy-2; do for what in none ends-at-once ends-slowly; do
    ok=0; bad=0; alive=""
    for i in $(seq 1 10); do
      out="$(as $u /bin/bash /tmp/job.sh $what 2>/tmp/err)"; r=$?; [ $r = 0 ] && ok=$((ok+1)) || bad=$((bad+1)); alive="$alive$out"
      sudo pkill -9 -U $u
    done
    echo "=== $v $u $what: passed $ok, failed $bad $alive"
  done; done
done
