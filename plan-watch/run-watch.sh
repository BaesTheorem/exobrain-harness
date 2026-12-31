#!/bin/bash
# launchd entry for plan-watch. Exit 75 is a deferral (offline, a stopped local server, a usage
# limit): the next run does the work, so it stays quiet until 24 hours pass with no full run.
# Any other failure raises one banner and DM per day.
main() {
    export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
    export MIST_UNATTENDED=1
    HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    LOG="$HOME/Library/Logs/exobrain/plan-watch.log"
    STAMP="$HERE/data/last-alert"
    mkdir -p "$(dirname "$LOG")"
    "$HERE/bin/plan-watch" >> "$LOG" 2>&1
    code=$?
    [ "$code" -eq 0 ] && exit 0
    why="failed (exit $code)"
    if [ "$code" -eq 75 ]; then
        "$HERE/bin/plan-watch" --stale-hours 24 >> "$LOG" 2>&1 && exit 0
        why="has had no full run for 24 hours"
    fi
    if [ "$(cat "$STAMP" 2>/dev/null)" != "$(date +%F)" ]; then
        "$HERE/../mist-voice/bin/mist-notify" "(>_<) The plan watcher $why. New plans from your messages do not reach the calendar." \
            "Plans" "Basso" "$LOG" --group watchers --discord --context "$(tail -n 40 "$LOG")" && date +%F > "$STAMP"
    fi
    [ "$code" -eq 75 ] && exit 0
    exit "$code"
}
main "$@"
