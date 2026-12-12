#!/bin/bash
# launchd entry. Offline runs exit 0 inside calnotes.py. Any other failure (an
# expired token, a code error) raises one banner and DM per day, not per run.
HERE="$(cd "$(dirname "$0")" && pwd)"
STAMP="$HERE/data/last-alert"
if ! out=$(/usr/bin/env python3 "$HERE/calnotes.py" 2>&1); then
  echo "$out"
  if [ "$(cat "$STAMP" 2>/dev/null)" != "$(date +%F)" ]; then
    "$HERE/../mist-voice/bin/mist-notify" "Calendar notes sync failed: $(echo "$out" | tail -1)" "calnotes" "" \
      "$HERE/watch.log" --discord --context "$out" && date +%F > "$STAMP"
  fi
  exit 1
fi
echo "$out"
