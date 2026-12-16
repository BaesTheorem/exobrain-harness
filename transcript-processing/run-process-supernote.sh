#!/bin/bash
# Wrapper script for launchd to trigger Supernote processing
# Finds the latest Claude Code CLI and runs /process-supernote

SCRIPT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
source "$SCRIPT_DIR/config.sh"

# Unattended: the guard hook (.claude/hooks/guard-unattended.py) applies.
export MIST_UNATTENDED=1
# The calls of one run come back to back (98% of the gaps are under 5 min), so a
# 5-minute cache write (1.25x the input price) costs less than a 1-hour one (2x).
export FORCE_PROMPT_CACHING_5M=1

LOG_DIR="$EXOBRAIN_LOG_DIR"
TIMESTAMP=$(date +%Y%m%d_%H%M%S)
FAIL_LOG="$LOG_DIR/supernote-failures.log"

# Failure banners go through mist-notify (history, Console bell, click target).
# The click opens the failure log, which holds the detail the banner truncates.
notify_fail() {
    local NOTIFY="$SCRIPT_DIR/mist-voice/bin/mist-notify"
    [ -x "$NOTIFY" ] && "$NOTIFY" "$1" "Exobrain ERROR" Basso "$FAIL_LOG" --group supernote --discord || true
}

# Headless-run environment: nobody answers a permission prompt (anything that
# would prompt is denied), and a stalled MCP server can hold up the first turn
# for at most 20s instead of indefinitely.
export CLAUDE_CODE_MCP_STARTUP_WAIT_MS=20000

# Serialize plaud/supernote processing: both append to processing-log.json.
# macOS ships no flock(1), so python takes flock(2) on the inherited FD; the
# lock lives on the open file description and holds for this script's lifetime.
exec 200>"/tmp/exobrain-processing.lock"
/usr/bin/python3 -c '
import fcntl, sys, time
deadline = time.time() + 1800
while True:
    try:
        fcntl.flock(200, fcntl.LOCK_EX | fcntl.LOCK_NB)
        sys.exit(0)
    except OSError:
        if time.time() >= deadline:
            sys.exit(1)
        time.sleep(5)
' || { echo "[$(date +%Y%m%d_%H%M%S)] SKIPPED: could not acquire processing lock in 30m" >> "$FAIL_LOG"; exit 0; }

if ! command -v claude &>/dev/null; then
    echo "[$TIMESTAMP] Claude CLI not found -- cannot process Supernote files" >> "$FAIL_LOG"
    notify_fail "Claude CLI not found -- cannot process Supernote files"
    # Touch the watched directory so launchd re-triggers when it next checks,
    # rather than silently consuming the WatchPaths event
    touch "$GDRIVE_SUPERNOTE" 2>/dev/null
    exit 1
fi

# Check if there are actually .note files
SUPERNOTE_DIR="$GDRIVE_SUPERNOTE"
LOG_FILE="$PROCESSING_LOG"

if [ ! -d "$SUPERNOTE_DIR" ]; then
    exit 0
fi

# Bail out if every .note file is already in the processing log with mtime >= file's mtime.
# Single Python pass -- fast even with hundreds of files.
/usr/bin/python3 - "$SUPERNOTE_DIR" "$LOG_FILE" <<'PY'
import json, os, sys
from datetime import datetime, timezone

supernote_dir, log_file = sys.argv[1], sys.argv[2]
parent = os.path.dirname(supernote_dir)

files = []
for root, _, names in os.walk(supernote_dir):
    for n in names:
        if n.endswith(".note"):
            files.append(os.path.join(root, n))
if not files:
    sys.exit(0)  # nothing to process

try:
    log = json.load(open(log_file))
except (FileNotFoundError, json.JSONDecodeError):
    sys.exit(1)  # no/broken log → process

# processedAt comes in two shapes in the log: "...Z" (UTC) and "...-05:00"
# (local, written by a different code path). Parse the offset instead of
# assuming UTC -- reading a -05:00 stamp as UTC backdates it 5 hours, which
# made every already-processed file look newer than its own log entry and
# relaunched a full Claude run on every launchd tick.
def to_epoch(ts):
    ts = ts.strip()
    if ts.endswith("Z"):
        ts = ts[:-1] + "+00:00"
    dt = datetime.fromisoformat(ts)  # raises ValueError on junk
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()

# Latest processedAt per id, compared as instants (the two shapes above do not
# sort correctly as plain strings).
latest = {}
for e in log:
    eid = e.get("id"); ts = e.get("processedAt")
    if not eid or not ts:
        continue
    try:
        epoch = to_epoch(ts)
    except ValueError:
        continue
    if epoch > latest.get(eid, float("-inf")):
        latest[eid] = epoch

for f in files:
    rel = os.path.relpath(f, parent)
    logged_epoch = latest.get(rel)
    if logged_epoch is None:
        sys.exit(1)  # never processed, or every stamp for it was unparseable
    if os.path.getmtime(f) > logged_epoch:
        sys.exit(1)  # file modified since last process
sys.exit(0)  # all clean
PY
PY_EXIT=$?
if [ $PY_EXIT -eq 0 ]; then
    exit 0
fi

# Run Claude with the process-supernote prompt (cd to harness dir for project context)
cd "$HARNESS_DIR"
# --dangerously-skip-permissions is required because launchd runs non-interactively
# and cannot present permission prompts to the user
TIMEOUT_SEC=900
claude \
    --print \
    --dangerously-skip-permissions \
    --permission-prompts none \
    -p "Run /process-supernote to check for and process any new or modified Supernote files." \
    >"$LOG_DIR/supernote-$TIMESTAMP.out" \
    2>"$LOG_DIR/supernote-$TIMESTAMP.err" &
CLAUDE_PID=$!
(
    sleep $TIMEOUT_SEC
    if kill -0 $CLAUDE_PID 2>/dev/null; then
        kill -TERM $CLAUDE_PID 2>/dev/null
        sleep 5
        kill -KILL $CLAUDE_PID 2>/dev/null
        echo "[$TIMESTAMP] TIMEOUT after ${TIMEOUT_SEC}s -- claude --print killed" >> "$FAIL_LOG"
        notify_fail "Supernote processor hung -- killed after ${TIMEOUT_SEC}s"
    fi
) &
KILLER_PID=$!
wait $CLAUDE_PID 2>/dev/null
EXIT_CODE=$?
kill $KILLER_PID 2>/dev/null
wait $KILLER_PID 2>/dev/null

# claude's stdout was captured to a per-run file; replay it to launchd's
# StandardOutPath so the running processing history is preserved as before.
cat "$LOG_DIR/supernote-$TIMESTAMP.out" 2>/dev/null

if [ $EXIT_CODE -ne 0 ]; then
    ERROR_MSG=$(tail -1 "$LOG_DIR/supernote-$TIMESTAMP.err" 2>/dev/null | head -c 100)
    # claude --print prints API errors (e.g. "Connection closed mid-response") to
    # stdout, not stderr. When stderr is empty, fall back to the stdout tail so the
    # failure log is never blank (that blank is exactly what made 2026-07-15 hard to diagnose).
    [ -z "$ERROR_MSG" ] && ERROR_MSG=$(tail -3 "$LOG_DIR/supernote-$TIMESTAMP.out" 2>/dev/null | tr '\n' ' ' | head -c 200)
    notify_fail "Supernote processing failed (exit $EXIT_CODE): $ERROR_MSG"
    echo "[$TIMESTAMP] FAILED (exit $EXIT_CODE)" >> "$FAIL_LOG"
    echo "  detail: $ERROR_MSG" >> "$FAIL_LOG"
fi

# Clean up error file if empty
[ ! -s "$LOG_DIR/supernote-$TIMESTAMP.err" ] && rm -f "$LOG_DIR/supernote-$TIMESTAMP.err"
# Drop the per-run stdout copy on success (already replayed above); keep it on
# failure for post-mortem.
[ $EXIT_CODE -eq 0 ] && rm -f "$LOG_DIR/supernote-$TIMESTAMP.out"
