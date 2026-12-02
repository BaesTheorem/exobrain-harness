#!/bin/bash
# drive-cold-evict.sh: drop the local bytes of Google Drive files that nothing
# has read for a while, so they go back to cloud-only placeholders.
#
# Usage: maintenance/drive-cold-evict.sh [--dry-run]
#
# Why: Drive for desktop keeps every file it ever uploaded or downloaded on the
# disk (its cache cap does not apply on macOS 12.1 and later). On 2026-12-01
# the Videos folder held 12.3 GB of local bytes that no app had opened, and the
# Exobrain backups folder once held 77 GB the same way. Finder's "Remove
# Download" is the only way back, and this script is that action, decided by
# rule, once a week.
#
# Decision, per top-level folder under My Drive:
#   - a folder in DRIVE_COLD_SKIP (config.sh) is left alone
#   - a folder that is pinned "Available offline" is left alone (fileproviderctl
#     reports ACTION_UNPIN - YES or a pinned-decoration); the pin is Alex's call
#   - a file is a candidate when it has local blocks, is at least
#     DRIVE_COLD_MIN_MB, and both its mtime and Finder's last-open date
#     (com.apple.lastuseddate#PS) are older than DRIVE_COLD_DAYS. atime is not
#     a signal: on 2026-11-23 23:06 an indexer read 25 Videos files in one
#     minute (no transfer in the DriveFS log), which would have kept 12 GB of
#     unwatched video local for two more weeks.
# Eviction goes through bin/drive-evict, which refuses pinned items (-2008) and
# items Drive never uploaded; those refusals are counted, never retried blindly.
#
# Survives a missed run: the state file is written only after a completed pass,
# an absent mount or a failing fileproviderctl is a deferral (exit 0, no state
# change), and an evicted file has no blocks next week, so a repeat run is a
# no-op. Alerts (one banner + Discord digest) only for a real cost: a file Drive
# has not uploaded in 7 days, eviction failing for over 10% of candidates two
# runs in a row, or the mount missing for 14 days.
set -uo pipefail

HARNESS="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck disable=SC1091
[ -f "$HARNESS/config.sh" ] && source "$HARNESS/config.sh"
DAYS="${DRIVE_COLD_DAYS:-14}"
MIN_MB="${DRIVE_COLD_MIN_MB:-1}"
STUCK_DAYS=7
STATE="$HOME/Library/Application Support/exobrain/disk-hygiene"
STATE_JSON="$STATE/drive-evict.json"
LOG="$STATE/drive-evict.log"
NOTIFY="$HARNESS/mist-voice/bin/mist-notify"
EVICT="$HARNESS/bin/drive-evict"
DRY=0; [ "${1:-}" = "--dry-run" ] && DRY=1
mkdir -p "$STATE"

say() { echo "drive-evict: $*"; }
now=$(date +%s)

ROOT="$(cd "$HOME/My Drive" 2>/dev/null && pwd -P)"
if [ -z "$ROOT" ] || [ ! -d "$ROOT" ]; then
    last=$(/usr/bin/python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("last_success",0))' "$STATE_JSON" 2>/dev/null || echo 0)
    say "Drive mount absent; deferred"
    if [ "$last" -gt 0 ] && [ $(( (now - last) / 86400 )) -ge 14 ] && [ -x "$NOTIFY" ]; then
        "$NOTIFY" "Google Drive has not been mounted for $(( (now - last) / 86400 )) days; nothing local has been evicted since." "MIST" Basso --discord >/dev/null 2>&1 || true
    fi
    exit 0
fi
if ! fileproviderctl evaluate "$ROOT" >/dev/null 2>&1; then
    say "fileproviderctl cannot evaluate the mount; deferred"
    exit 0
fi

WORK="$(mktemp -d "${TMPDIR:-/tmp}/drive-cold.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
: > "$WORK/candidates"
: > "$WORK/report"
cutoff=$(( now - DAYS * 86400 ))
min_bytes=$(( MIN_MB * 1024 * 1024 ))

pinned() {  # folder or file -> 0 when Drive keeps it offline
    local out
    out="$(fileproviderctl evaluate "$1" 2>/dev/null)" || return 1
    printf '%s' "$out" | grep -q 'pinned-decoration' && return 0
    printf '%s' "$out" | grep -q 'ACTION_UNPIN:.* - YES' && return 0
    return 1
}
in_skip() {
    local n; for n in "${DRIVE_COLD_SKIP[@]-}"; do [ "$n" = "$1" ] && return 0; done; return 1
}
# Finder's last-open date: 16 bytes, little-endian seconds then nanoseconds.
last_opened() {
    local hex
    hex="$(xattr -px 'com.apple.lastuseddate#PS' "$1" 2>/dev/null | tr -d ' \n')" || { echo 0; return; }
    [ ${#hex} -ge 16 ] || { echo 0; return; }
    /usr/bin/python3 -c 'import sys; b=bytes.fromhex(sys.argv[1][:16]); print(int.from_bytes(b,"little"))' "$hex" 2>/dev/null || echo 0
}

skipped_pinned=""
for entry in "$ROOT"/*; do
    name="$(basename "$entry")"
    if in_skip "$name"; then say "skip (DRIVE_COLD_SKIP): $name"; continue; fi
    if pinned "$entry"; then skipped_pinned="$skipped_pinned${skipped_pinned:+, }$name"; continue; fi
    # One stat pass; stat never hydrates a dataless file.
    find "$entry" -type f -print0 2>/dev/null | xargs -0 stat -f '%b %z %a %m %N' 2>/dev/null \
      | awk -v cut="$cutoff" -v min="$min_bytes" '$1 > 0 && $2 >= min && $4 < cut {print}' \
      > "$WORK/stat.$$"
    [ -s "$WORK/stat.$$" ] || continue
    folder_bytes=0; folder_n=0
    while IFS= read -r line; do
        blocks="${line%% *}"; rest="${line#* }"; rest="${rest#* }"; rest="${rest#* }"; mtime_and_path="${rest}"
        mtime="${mtime_and_path%% *}"; path="${mtime_and_path#* }"
        [ -f "$path" ] || continue
        opened="$(last_opened "$path")"
        [ "$opened" -ge "$cutoff" ] && continue
        printf '%s\t%s\t%s\n' "$blocks" "$mtime" "$path" >> "$WORK/candidates"
        folder_bytes=$(( folder_bytes + blocks * 512 )); folder_n=$(( folder_n + 1 ))
    done < "$WORK/stat.$$"
    [ "$folder_n" -gt 0 ] && printf '%s\t%s\t%s\n' "$name" "$folder_bytes" "$folder_n" >> "$WORK/report"
done
[ -n "$skipped_pinned" ] && say "skipped pinned: $skipped_pinned"

total_n=$(wc -l < "$WORK/candidates" | tr -d ' ')
total_before=$(awk -F'\t' '{s+=$1*512} END {print s+0}' "$WORK/candidates")
if [ "$DRY" = 1 ]; then
    awk -F'\t' '$2 >= 5e7 {printf "drive-evict: would evict %s: %.2f GB in %d files\n", $1, $2/1e9, $3; next}
                 {ob+=$2; on+=$3; oc++}
                 END {if (oc) printf "drive-evict: would evict %d smaller items: %.2f GB in %d files\n", oc, ob/1e9, on}' "$WORK/report"
    say "dry run: $total_n candidates, $(echo "$total_before/1e9" | bc -l | xargs printf '%.2f') GB (rule: unread ${DAYS}d, >= ${MIN_MB} MB, unpinned)"
    exit 0
fi

ok=0; err_pinned=0; err_other=0; stuck=""
if [ "$total_n" -gt 0 ]; then
    run_id="$(date '+%Y-%m-%d %H:%M:%S')"
    echo "=== $run_id evicting $total_n files" >> "$LOG"
    cut -f3 "$WORK/candidates" | tr '\n' '\0' | xargs -0 -n 300 "$EVICT" >> "$LOG" 2>&1 || true
    # Only this run's section of the log (the marker was written before the
    # eviction, which can cross a minute boundary).
    awk -v m="=== $run_id " 'index($0, m) == 1 {f=1} f' "$LOG" > "$WORK/thisrun"
    ok=$(grep -c '^ok ' "$WORK/thisrun" || true)
    err_pinned=$(grep -c '^ERR .*\(2008\|cannot be evicted\)' "$WORK/thisrun" || true)
    err_other=$(grep '^ERR ' "$WORK/thisrun" | grep -vc '2008\|cannot be evicted' || true)
    # A refusal on a file older than STUCK_DAYS means Drive never uploaded it.
    stuck_cut=$(( now - STUCK_DAYS * 86400 ))
    while IFS=$'\t' read -r blocks mtime path; do
        if grep -qF "ERR $path:" "$WORK/thisrun" && ! grep -F "ERR $path:" "$WORK/thisrun" | grep -q '2008\|cannot be evicted'; then
            [ "$mtime" -lt "$stuck_cut" ] && stuck="$stuck${stuck:+, }$(basename "$path")"
        fi
    done < "$WORK/candidates"
fi

total_after=$(cut -f3 "$WORK/candidates" | tr '\n' '\0' | xargs -0 stat -f '%b' 2>/dev/null | awk '{s+=$1*512} END {print s+0}')
freed=$(( total_before - total_after ))
small_b=0; small_n=0; small_c=0
while IFS=$'\t' read -r name bytes n; do
    if [ "$bytes" -lt 50000000 ]; then small_b=$(( small_b + bytes )); small_n=$(( small_n + n )); small_c=$(( small_c + 1 )); continue; fi
    after=$(grep -F "$ROOT/$name" "$WORK/candidates" | cut -f3 | tr '\n' '\0' | xargs -0 stat -f '%b' 2>/dev/null | awk '{s+=$1*512} END {print s+0}')
    printf 'drive-evict: %s %.2f -> %.2f GB (%s files)\n' "$name" "$(echo "$bytes/1e9" | bc -l)" "$(echo "${after:-0}/1e9" | bc -l)" "$n"
done < "$WORK/report"
[ "$small_c" -gt 0 ] && printf 'drive-evict: %s smaller items: %.2f GB in %s files\n' "$small_c" "$(echo "$small_b/1e9" | bc -l)" "$small_n"
say "$total_n candidates, $ok evicted, $(echo "$freed/1e9" | bc -l | xargs printf '%.2f') GB freed, $err_pinned refused pinned, $err_other not uploaded${stuck:+ (stuck: $stuck)}"

fail_ratio=0
[ "$total_n" -gt 0 ] && fail_ratio=$(echo "($err_pinned + $err_other) / $total_n" | bc -l)
prev_ratio=$(/usr/bin/python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("fail_ratio",0))' "$STATE_JSON" 2>/dev/null || echo 0)

# State: written only after a completed pass, via tmp + rename.
REPORT_TSV="$WORK/report" CANDS="$total_n" OK="$ok" ERR_P="$err_pinned" ERR_O="$err_other" FREED="$freed" \
STUCK="$stuck" PINNED="$skipped_pinned" RATIO="$fail_ratio" NOW="$now" OUT="$STATE_JSON" \
/usr/bin/python3 - <<'PY'
import json, os
folders = []
for line in open(os.environ["REPORT_TSV"]):
    name, b, n = line.rstrip("\n").split("\t")
    folders.append({"folder": name, "before_gb": round(int(b)/1e9, 2), "files": int(n)})
state = {
    "last_success": int(os.environ["NOW"]), "candidates": int(os.environ["CANDS"]),
    "evicted": int(os.environ["OK"]), "refused_pinned": int(os.environ["ERR_P"]),
    "not_uploaded": int(os.environ["ERR_O"]), "freed_gb": round(int(os.environ["FREED"])/1e9, 2),
    "fail_ratio": round(float(os.environ["RATIO"]), 3), "stuck": os.environ["STUCK"],
    "skipped_pinned": os.environ["PINNED"], "folders": folders,
}
out = os.environ["OUT"]
with open(out + ".tmp", "w") as f: json.dump(state, f, indent=1)
os.replace(out + ".tmp", out)
PY

alert=""
[ -n "$stuck" ] && alert="Drive has not uploaded these for over ${STUCK_DAYS} days: $stuck."
if [ "$(echo "$fail_ratio > 0.1 && $prev_ratio > 0.1" | bc -l)" = 1 ]; then
    alert="$alert${alert:+ }Drive eviction failed for over 10% of candidates two weeks running ($err_pinned pinned, $err_other not uploaded of $total_n)."
fi
if [ -n "$alert" ] && [ -x "$NOTIFY" ]; then
    "$NOTIFY" "$alert" "MIST" Basso --discord --context "drive-cold-evict $(date '+%Y-%m-%d'); log $LOG" >/dev/null 2>&1 || true
fi
exit 0
