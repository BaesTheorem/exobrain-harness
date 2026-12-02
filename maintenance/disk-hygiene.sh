#!/bin/bash
# disk-hygiene.sh: weekly sweep of disk use that regrows on its own.
#
# Usage: maintenance/disk-hygiene.sh [--dry-run]
#   SIM_DAYS=0 ... erases every shut-down simulator with data (one-off runs)
#
# Run by rotate-logs.sh (Sundays 04:00 and at load) when the last success is
# more than 6 days old, so a Sunday the Mac spent asleep or off is caught up
# at the next load. Each step logs one line and keeps going when another step
# fails. Nothing here alerts on space freed; the alerts are in
# drive-cold-evict.sh (real cost only) and the free-space line at the end.
#
# Steps, with the 2026-12-01 measurement that put each one here:
#   tmp/        per-file sweep at TMP_DAYS. The old depth-1 sweep kept a whole
#               container dir alive as long as its newest child was fresh
#               (tmp/unmix held a 1.6 GB song dir from 11-01).
#   frames      claude-animation*/out/frames*: render intermediates (4.2 GB),
#               pure functions of time, nothing removed them after --encode.
#   simulators  shut-down iOS simulators with data, last booted over SIM_DAYS
#               ago (3.7 GB in two devices).
#   uv          uv cache prune, skipped while any uv process is resident (the
#               daemons now run from venvs, see bin/run-script-venv).
#   caches      npm and brew, as before.
#   Chrome      report only: a pending relaunch holds about 4.6 GB (old
#               framework version, code-sign clone, extension versions).
#   Drive       maintenance/drive-cold-evict.sh.
set -uo pipefail

HARNESS="$(cd "$(dirname "$0")/.." && pwd)"
STATE="$HOME/Library/Application Support/exobrain/disk-hygiene"
mkdir -p "$STATE"
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"
DRY=0; [ "${1:-}" = "--dry-run" ] && DRY=1
TMP_DIR="$HARNESS/tmp"; TMP_DAYS="${TMP_DAYS:-21}"
FRAMES_DAYS="${FRAMES_DAYS:-14}"
SIM_DAYS="${SIM_DAYS:-30}"; SIM_MIN_MB=100
now=$(date +%s)
say() { echo "disk-hygiene: $*"; }
gb() { awk -v k="$1" 'BEGIN {printf "%.2f", k/1048576}'; }   # KiB -> GB
dir_kb() { du -sk "$1" 2>/dev/null | cut -f1; }
free_gb() { df -k /System/Volumes/Data | awk 'NR==2 {printf "%d", $4/1048576}'; }

say "start $(date '+%Y-%m-%d %H:%M:%S'), $(free_gb)GB free$([ "$DRY" = 1 ] && echo ' (dry run)')"

# -- tmp: per file, then empty dirs --------------------------------------------
if [ -d "$TMP_DIR" ]; then
    n=$(find "$TMP_DIR" -type f -mtime +"$TMP_DAYS" ! -name .gitkeep ! -name 'README*' 2>/dev/null | wc -l | tr -d ' ')
    kb=$(find "$TMP_DIR" -type f -mtime +"$TMP_DAYS" ! -name .gitkeep ! -name 'README*' -print0 2>/dev/null | xargs -0 stat -f %z 2>/dev/null | awk '{s+=$1} END {printf "%d", s/1024}')
    if [ "$DRY" = 0 ]; then
        find "$TMP_DIR" -type f -mtime +"$TMP_DAYS" ! -name .gitkeep ! -name 'README*' -delete 2>/dev/null
        find "$TMP_DIR" -mindepth 1 -type d -empty -delete 2>/dev/null
    fi
    say "tmp: ${n} files older than ${TMP_DAYS}d, $(gb "${kb:-0}") GB"
fi

# -- animation frames ----------------------------------------------------------
swept=0; swept_kb=0
for d in "$HOME"/Documents/claude-animation*/out/frames*/; do
    [ -d "$d" ] || continue
    newest=$(find "$d" -type f -print0 2>/dev/null | xargs -0 stat -f %m 2>/dev/null | sort -n | tail -1)
    if [ -z "$newest" ]; then
        [ "$DRY" = 0 ] && rmdir "$d" 2>/dev/null; continue
    fi
    if [ $(( (now - newest) / 86400 )) -ge "$FRAMES_DAYS" ]; then
        kb=$(dir_kb "$d"); swept_kb=$(( swept_kb + kb )); swept=$(( swept + 1 ))
        say "frames: ${d#"$HOME"/Documents/} idle $(( (now - newest) / 86400 ))d, $(gb "$kb") GB"
        [ "$DRY" = 0 ] && rm -rf "$d"
    fi
done
say "frames: ${swept} dirs idle over ${FRAMES_DAYS}d, $(gb "$swept_kb") GB"

# -- iOS simulators ------------------------------------------------------------
if command -v xcrun >/dev/null 2>&1 && xcrun simctl list devices -j > "$STATE/simctl.json" 2>/dev/null; then
    erased=0; erased_kb=0
    while IFS=$'\t' read -r udid name booted path; do
        [ -d "$path" ] || continue
        kb=$(dir_kb "$path"); [ "${kb:-0}" -ge $(( SIM_MIN_MB * 1024 )) ] || continue
        age=9999; [ "$booted" != "never" ] && age=$(( (now - booted) / 86400 ))
        [ "$age" -ge "$SIM_DAYS" ] || continue
        say "simulator: $name last booted ${age}d ago, $(gb "$kb") GB"
        if [ "$DRY" = 0 ]; then xcrun simctl erase "$udid" >/dev/null 2>&1 || continue; fi
        erased=$(( erased + 1 )); erased_kb=$(( erased_kb + kb ))
    done < <(/usr/bin/python3 - "$STATE/simctl.json" <<'PY'
import json, sys, datetime
d = json.load(open(sys.argv[1]))
for rt, devs in d.get("devices", {}).items():
    for dev in devs:
        if dev.get("state") != "Shutdown" or not dev.get("isAvailable", True):
            continue
        lb = dev.get("lastBootedAt")
        epoch = "never"
        if lb:
            epoch = str(int(datetime.datetime.fromisoformat(lb.replace("Z", "+00:00")).timestamp()))
        print("\t".join([dev["udid"], dev["name"], epoch, dev.get("dataPath", "")]))
PY
)
    [ "$DRY" = 0 ] && xcrun simctl delete unavailable >/dev/null 2>&1
    say "simulators: ${erased} erased (last boot over ${SIM_DAYS}d, data over ${SIM_MIN_MB} MB), $(gb "$erased_kb") GB"
    rm -f "$STATE/simctl.json"
fi

# -- uv cache ------------------------------------------------------------------
if command -v uv >/dev/null 2>&1; then
    if pgrep -x uv >/dev/null 2>&1 || pgrep -x uvx >/dev/null 2>&1; then
        say "uv: a uv process is resident ($(pgrep -x uv -l 2>/dev/null | head -3 | tr '\n' ';')); prune skipped until next run"
    else
        before=$(dir_kb "$HOME/.cache/uv")
        if [ "$DRY" = 0 ]; then
            out=$(UV_LOCK_TIMEOUT=120 uv cache prune 2>&1 | tail -1)
            say "uv: $(gb "${before:-0}") -> $(gb "$(dir_kb "$HOME/.cache/uv")") GB by du ($out)"
        else
            say "uv: would prune, $(gb "${before:-0}") GB by du"
        fi
    fi
fi

# -- package caches ------------------------------------------------------------
if [ "$DRY" = 0 ]; then
    command -v npm >/dev/null && npm cache verify >/dev/null 2>&1
    command -v brew >/dev/null && brew cleanup -s --prune=all >/dev/null 2>&1
    say "caches: npm verified, brew cleaned"
fi

# -- Chrome: report only -------------------------------------------------------
FW="/Applications/Google Chrome.app/Contents/Frameworks/Google Chrome Framework.framework/Versions"
if [ -d "$FW" ]; then
    versions=$(find "$FW" -mindepth 1 -maxdepth 1 -type d ! -name Current | wc -l | tr -d ' ')
    clone_kb=$(du -sk /private/var/folders/*/*/X/com.google.Chrome.code_sign_clone 2>/dev/null | awk '{s+=$1} END {print s+0}')
    current=$(readlink "$FW/Current" 2>/dev/null | xargs basename 2>/dev/null)
    old_kb=$(find "$FW" -mindepth 1 -maxdepth 1 -type d ! -name Current ! -name "${current:-Current}" -print0 | xargs -0 du -sk 2>/dev/null | awk '{s+=$1} END {print s+0}')
    if [ "$versions" -gt 1 ]; then
        say "Chrome: ${versions} framework versions installed (update pending); a relaunch frees about $(gb $(( clone_kb + old_kb ))) GB"
    else
        say "Chrome: current, code-sign clone $(gb "$clone_kb") GB"
    fi
fi

# -- Drive ---------------------------------------------------------------------
if [ "$DRY" = 1 ]; then bash "$HARNESS/maintenance/drive-cold-evict.sh" --dry-run; else bash "$HARNESS/maintenance/drive-cold-evict.sh"; fi

free=$(free_gb)
say "done, ${free}GB free"
if [ "$free" -lt 60 ] && [ "$DRY" = 0 ]; then
    "$HARNESS/mist-voice/bin/mist-notify" \
        "Disk is down to ${free}GB free after the weekly cleanup. The backup needs 30." \
        "MIST" Basso --discord >/dev/null 2>&1 || true
fi
if [ "$DRY" = 0 ]; then
    printf '%s\n' "$now" > "$STATE/last-success.tmp" && mv -f "$STATE/last-success.tmp" "$STATE/last-success"
fi
exit 0
