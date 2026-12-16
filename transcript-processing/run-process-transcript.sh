#!/bin/bash
# Wrapper script for launchd to trigger transcript processing
# Finds the latest Claude Code CLI and runs /process-transcript

SCRIPT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
source "$SCRIPT_DIR/config.sh"

# Unattended: the guard hook (.claude/hooks/guard-unattended.py) refuses
# instruction-file writes and persistence shells for this session. Transcripts
# are other people's speech, so a fooled model here is the case it exists for.
export MIST_UNATTENDED=1
# The calls of one run come back to back (98% of the gaps are under 5 min), so a
# 5-minute cache write (1.25x the input price) costs less than a 1-hour one (2x).
export FORCE_PROMPT_CACHING_5M=1

LOG_DIR="$EXOBRAIN_LOG_DIR"
TIMESTAMP=$(date +%Y%m%d_%H%M%S)
FAIL_LOG="$LOG_DIR/plaud-failures.log"

# Failure banners go through mist-notify (history, Console bell, click target).
# The click opens the failure log, which holds the detail the banner truncates.
notify_fail() {
    local NOTIFY="$SCRIPT_DIR/mist-voice/bin/mist-notify"
    [ -x "$NOTIFY" ] && "$NOTIFY" "$1" "Exobrain ERROR" Basso "$FAIL_LOG" --group plaud --discord || true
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
    echo "[$TIMESTAMP] Claude CLI not found -- cannot process transcripts" >> "$FAIL_LOG"
    notify_fail "Claude CLI not found -- cannot process transcripts"
    # Touch the watched directory so launchd re-triggers when it next checks,
    # rather than silently consuming the WatchPaths event
    touch "$GDRIVE_PLAUD" 2>/dev/null
    exit 1
fi

# Plaud transcripts stay in Google Drive -- processed and renamed in-place
if [ ! -d "$GDRIVE_PLAUD" ]; then
    exit 0
fi

# Bail out if every transcript already has a matching entry in the processing log.
# Otherwise this watcher fires Claude every 30 min just to be told "nothing new".
#
# Dedup is by filename + create_time. Plaud reuses the placeholder filename
# `create_tim ... .txt` (and `... (N).txt` variants) for any unrenamed recording,
# so filename-only matching has caused new recordings to be silently swallowed
# whenever a previously-processed file had the same placeholder name. Any file
# whose name starts with "create_tim" is therefore always treated as
# unprocessed here -- the skill's step 1 does the real dedup using create_time.
/usr/bin/python3 - "$GDRIVE_PLAUD" "$PROCESSING_LOG" <<'PY'
import json, os, sys
plaud_dir, log_file = sys.argv[1], sys.argv[2]
files = [n for n in os.listdir(plaud_dir) if n.endswith((".md", ".txt"))]
if not files:
    sys.exit(0)
try:
    log = json.load(open(log_file))
except (FileNotFoundError, json.JSONDecodeError):
    sys.exit(1)
processed = {e.get("id") for e in log if e.get("source") == "plaud"}
def is_unprocessed(fname):
    if fname.startswith("create_tim"):
        return True
    return fname not in processed
sys.exit(1 if any(is_unprocessed(f) for f in files) else 0)
PY
if [ $? -eq 0 ]; then
    exit 0
fi

# Run Claude with the process-transcript prompt (cd to harness dir for project context)
cd "$HARNESS_DIR"
# --dangerously-skip-permissions is required because launchd runs non-interactively
# and cannot present permission prompts to the user
TIMEOUT_SEC=900
claude \
    --print \
    --dangerously-skip-permissions \
    --permission-prompts none \
    -p "Run /process-transcript to check for and process any new Plaud transcripts." \
    >"$LOG_DIR/process-$TIMESTAMP.out" \
    2>"$LOG_DIR/process-$TIMESTAMP.err" &
CLAUDE_PID=$!
(
    sleep $TIMEOUT_SEC
    if kill -0 $CLAUDE_PID 2>/dev/null; then
        kill -TERM $CLAUDE_PID 2>/dev/null
        sleep 5
        kill -KILL $CLAUDE_PID 2>/dev/null
        echo "[$TIMESTAMP] TIMEOUT after ${TIMEOUT_SEC}s -- claude --print killed" >> "$FAIL_LOG"
        notify_fail "Plaud processor hung -- killed after ${TIMEOUT_SEC}s"
    fi
) &
KILLER_PID=$!
wait $CLAUDE_PID 2>/dev/null
EXIT_CODE=$?
kill $KILLER_PID 2>/dev/null
wait $KILLER_PID 2>/dev/null

# claude's stdout was captured to a per-run file; replay it to launchd's
# StandardOutPath so the running processing history is preserved as before.
cat "$LOG_DIR/process-$TIMESTAMP.out" 2>/dev/null

if [ $EXIT_CODE -ne 0 ]; then
    ERROR_MSG=$(tail -1 "$LOG_DIR/process-$TIMESTAMP.err" 2>/dev/null | head -c 100)
    # claude --print prints API errors (e.g. "Connection closed mid-response") to
    # stdout, not stderr. When stderr is empty, fall back to the stdout tail so the
    # failure log is never blank (that blank is exactly what made 2026-07-15 hard to diagnose).
    [ -z "$ERROR_MSG" ] && ERROR_MSG=$(tail -3 "$LOG_DIR/process-$TIMESTAMP.out" 2>/dev/null | tr '\n' ' ' | head -c 200)
    notify_fail "Transcript processing failed (exit $EXIT_CODE): $ERROR_MSG"

    # Log the failure for debugging
    echo "[$TIMESTAMP] FAILED (exit $EXIT_CODE)" >> "$FAIL_LOG"
    echo "  detail: $ERROR_MSG" >> "$FAIL_LOG"
fi

# Clean up error file if empty
[ ! -s "$LOG_DIR/process-$TIMESTAMP.err" ] && rm -f "$LOG_DIR/process-$TIMESTAMP.err"
# Drop the per-run stdout copy on success (already replayed above); keep it on
# failure for post-mortem.
[ $EXIT_CODE -eq 0 ] && rm -f "$LOG_DIR/process-$TIMESTAMP.out"
