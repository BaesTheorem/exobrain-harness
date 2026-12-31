#!/bin/bash
# One unattended pass of georgist-watch, driven by com.exobrain.georgist-watch.
#
# launchd calls this three times a day. The CLI itself decides if a pass is due
# (georgist/cli.py `due`), so the later slots do a pass only when the Mac was asleep,
# off or offline at 5:45 PM. In each case they read the owner's edits, write the
# testimony drafts that wait, and send the reminders and the lines that did not go
# out. A pass that was missed for some days catches up, because the city's change
# date is the cursor.
#
# The pass gives third-party city records to a headless Claude with no tools, so
# MIST_UNATTENDED=1 is exported here and again in georgist/judge.py.
#
# Exit 75 from the CLI is a deferral: a source or the model did not answer, no
# state moved, and the next slot tries again. The heartbeat check reports a gap of
# more than three days.
set -uo pipefail
export MIST_UNATTENDED=1
# The calls of one run come back to back, so the 5-minute cache costs less.
export FORCE_PROMPT_CACHING_5M=1
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HARNESS="$(cd "$HERE/.." && pwd)"
LOG_DIR="$HOME/Library/Logs/exobrain"
LOG="$LOG_DIR/georgist-watch.log"
ALERTED="$HERE/data/georgist/alerted"
mkdir -p "$LOG_DIR" "$HERE/data/georgist"
stamp() { date '+%Y-%m-%d %H:%M:%S'; }

# A wake-fired run routinely beats DNS.
"$HARNESS/scripts/wait-for-network.sh" webapi.legistar.com 300 || {
    echo "[$(stamp)] no network, so the next slot tries again" >> "$LOG"; exit 0; }

"$HERE/bin/georgist-watch" run >> "$LOG" 2>&1
code=$?
if [ "$code" -eq 0 ]; then
    rm -f "$ALERTED"
elif [ "$code" -eq 75 ]; then
    echo "[$(stamp)] deferred to the next slot" >> "$LOG"
else
    echo "[$(stamp)] FAILED (exit $code)" >> "$LOG"
    # At most one alert in 20 hours: a fault that stays would otherwise send three a day.
    if [ -z "$(find "$ALERTED" -mmin -1200 2>/dev/null)" ]; then
        "$HARNESS/mist-voice/bin/mist-notify" \
            "(>_<) KC Georgist Watch failed (exit $code). Log: ~/Library/Logs/exobrain/georgist-watch.log" \
            "KC Georgist Watch" "Basso" "$LOG" --group watchers --discord \
            --context "$(tail -n 40 "$LOG")" 2>/dev/null || true
        touch "$ALERTED"
    fi
    exit "$code"
fi
