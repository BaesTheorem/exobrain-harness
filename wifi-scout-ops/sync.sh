#!/bin/bash
# Daily sync of the public Wi-Fi Scout page (becomingstronger.github.io/wifi-scout/).
#
# launchd runs this each hour. It does the work one time a day: when the last
# success is from an earlier day (local time). Steps:
#   1. copy new crowd submissions from the Worker (offline = skip, not a failure),
#   2. build the page and its data into the site repo,
#   3. commit only the wifi-scout/ folder of the site repo, and push,
#   4. one digest banner + Discord DM when there are new submissions or venues to review.
# The state file holds the date of the last success; it is written only after a push.
# An offline push leaves the commit local; the next hourly run pushes it.
set -uo pipefail
TOOL="$HOME/Documents/wifi-scout/bin/wifi-scout"
SITE="$HOME/Documents/becomingstronger.github.io"
HARNESS="$HOME/Documents/Exobrain harness"
STATE="$HOME/Library/Application Support/exobrain/wifi-scout/site-sync.json"
today=$(date +%Y-%m-%d)
log(){ echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*"; }

last=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1])).get("date",""))' "$STATE" 2>/dev/null || true)
if [ "$last" = "$today" ] && [ "${1:-}" != "--force" ]; then exit 0; fi

pull_out=$("$TOOL" crowd pull 2>&1); log "crowd: $pull_out"
"$TOOL" publish "$SITE/wifi-scout" >/dev/null || { log "publish failed"; exit 1; }

cd "$SITE" || exit 1
git add wifi-scout
if ! git diff --cached --quiet -- wifi-scout; then
  git commit -q -m "Wi-Fi Scout: daily data update" -- wifi-scout || { log "commit failed"; exit 1; }
  log "committed"
fi
if [ -n "$(git log --oneline @{u}..HEAD 2>/dev/null)" ]; then
  if ! git pull -q --rebase --autostash 2>/dev/null; then git rebase --abort 2>/dev/null; log "rebase failed, will retry"; exit 0; fi
  if ! git -c http.lowSpeedLimit=1000 -c http.lowSpeedTime=30 push -q 2>/dev/null; then log "push failed (offline?), will retry"; exit 0; fi
  log "pushed"
fi

new=$(printf '%s' "$pull_out" | sed -nE 's/^([0-9]+) new submissions.*/\1/p')
waiting=$(printf '%s' "$pull_out" | sed -nE 's/^([0-9]+) submissions with a new venue.*/\1/p')
if [ "${new:-0}" -gt 0 ] || [ "${waiting:-0}" -gt 0 ]; then
  msg="Wi-Fi Scout: ${new:-0} new speed tests from visitors"; [ "${waiting:-0}" -gt 0 ] && msg="$msg, ${waiting} new venues wait for review (wifi-scout crowd review)"
  "$HARNESS/mist-voice/bin/mist-notify" "$msg." "Wi-Fi Scout" "Purr" "https://becomingstronger.github.io/wifi-scout/" --discord --group wifi-scout-sync \
    --context "wifi-scout-ops/sync.sh $today. crowd pull said: $pull_out" >/dev/null 2>&1 || true
fi
tmp="$STATE.tmp"; printf '{"date": "%s"}\n' "$today" > "$tmp" && mv "$tmp" "$STATE"
log "done"
