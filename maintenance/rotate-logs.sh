#!/bin/bash
# Rotates the scheduled-job logs in ~/Library/Logs/exobrain.
#
# Why this exists: those logs used to live in /tmp, where macOS reaped them on
# its own. That reaping is also what destroyed the evidence of a failure before
# anyone could read it (2026-07-28), so the logs moved somewhere durable. The
# tradeoff is that nothing prunes them now -- launchd appends to
# StandardOutPath forever. This puts a ceiling back on without giving up the
# history that matters.
#
# Two rules:
#   1. Any log over MAX_KB is rotated to .1 (single generation; the previous .1
#      is discarded). Rotation is a COPY-then-truncate, not a move: launchd
#      holds an open file descriptor on StandardOutPath, and renaming the file
#      would leave the job writing into an unlinked inode nobody can read.
#   2. Timestamped per-run artifacts (job-scan-*.out/.err, bodyguard-weekly-*.json)
#      are deleted after KEEP_DAYS.
#
# Scheduled weekly by com.exobrain.rotate-logs.plist.

set -uo pipefail

LOG_DIR="$HOME/Library/Logs/exobrain"
MAX_KB=512
KEEP_DAYS=30

[ -d "$LOG_DIR" ] || exit 0

rotated=0
for f in "$LOG_DIR"/*.log "$LOG_DIR"/*.err "$LOG_DIR"/*.out; do
    [ -f "$f" ] || continue
    case "$f" in *.1) continue ;; esac
    size_kb=$(( $(stat -f %z "$f") / 1024 ))
    if [ "$size_kb" -gt "$MAX_KB" ]; then
        cp "$f" "$f.1" && : > "$f"
        echo "rotated $(basename "$f") (${size_kb}KB)"
        rotated=$((rotated + 1))
    fi
done

pruned=$(find "$LOG_DIR" \( -name 'job-scan-2*' -o -name 'bodyguard-weekly-2*.json' \) \
    -mtime +${KEEP_DAYS} -print -delete 2>/dev/null | wc -l | tr -d ' ')

echo "$(date '+%Y-%m-%d %H:%M:%S') rotate-logs: ${rotated} rotated, ${pruned} pruned"

# Disk hygiene (maintenance/disk-hygiene.sh): tmp, render frames, simulators,
# the uv cache, package caches and cold Drive files. It runs when its last
# success is over 6 days old, so a Sunday the Mac spent asleep or powered off
# is caught up at the next load (the plist has RunAtLoad) instead of waiting a
# week. The stamp is written by disk-hygiene.sh after a completed pass.
STAMP="$HOME/Library/Application Support/exobrain/disk-hygiene/last-success"
last=$(cat "$STAMP" 2>/dev/null || echo 0)
age_days=$(( ( $(date +%s) - last ) / 86400 ))
if [ "$age_days" -ge 6 ]; then
    bash "$(dirname "$0")/disk-hygiene.sh"
else
    echo "disk-hygiene: last success ${age_days}d ago, skipped"
fi

# Weekly disk report (disk-report.py): where the space is, week over week, and
# whether the fixed buckets stay flat. The session-start hook reads its output.
# After the hygiene pass, so it measures the result.
"$(dirname "$0")/disk-report.py" --quiet || echo "disk-report failed (exit $?)"
exit 0
