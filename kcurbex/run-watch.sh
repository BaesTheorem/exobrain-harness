#!/bin/bash
# Unattended KC Urbex pass, driven by com.exobrain.kcurbex-watch.
#
# /bin/bash rather than /bin/sh: under launchd, /bin/sh cannot read scripts out of
# ~/Documents and exits 126.
#
# The board is a small volunteer forum on shared hosting. This runs twice a day and the
# client paces itself between requests; do not raise either rate.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HARNESS="$(cd "$HERE/.." && pwd)"
LOG_DIR="$HOME/.claude/channels/kcurbex"
mkdir -p "$LOG_DIR"
STAMP="$(date '+%Y-%m-%d %H:%M:%S')"

# A launchd job that fires on wake routinely beats DNS to the punch.
if [ -x "$HARNESS/scripts/wait-for-network.sh" ]; then
    "$HARNESS/scripts/wait-for-network.sh" || {
        echo "[$STAMP] no network; skipping this pass" >> "$LOG_DIR/watch.log"
        exit 0
    }
fi

echo "[$STAMP] starting watch pass" >> "$LOG_DIR/watch.log"

# Last good pass, written only on success (temp file + rename).
LAST_OK="$LOG_DIR/last-success"
# The board times out a few times a season and answers again by the next pass.
# Alert only when four passes in a row (two days) have not reached it.
STALE_SECS=$((48 * 3600))

alert() {
    "$HARNESS/mist-voice/bin/mist-notify" "$1" "KC Urbex" "Silent" "console" \
        --context "$(tail -15 "$LOG_DIR/watch.log")" --discord 2>/dev/null || true
}

"$HERE/bin/kcurbex" watch >> "$LOG_DIR/watch.log" 2>&1
code=$?
case "$code" in
0)
    echo "[$STAMP] pass complete" >> "$LOG_DIR/watch.log"
    date +%s > "$LAST_OK.tmp" && mv "$LAST_OK.tmp" "$LAST_OK"
    ;;
75)
    last=$(cat "$LAST_OK" 2>/dev/null || echo 0)
    age=$(( $(date +%s) - last ))
    echo "[$STAMP] board unreachable; deferred (last success $((age / 3600))h ago)" >> "$LOG_DIR/watch.log"
    if [ "$age" -gt "$STALE_SECS" ]; then
        alert "KC Urbex board unreachable for $((age / 3600))h -- watcher has no fresh data"
    fi
    exit 0
    ;;
*)
    echo "[$STAMP] pass FAILED (exit $code)" >> "$LOG_DIR/watch.log"
    # A silent failure here is the thing worth knowing about: the watcher going quiet
    # looks identical to "no new sites" from the outside.
    alert "KC Urbex watcher failed (exit $code) -- check ~/.claude/channels/kcurbex/watch.log"
    exit "$code"
    ;;
esac
