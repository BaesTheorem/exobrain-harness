#!/bin/bash
# Daily COLLECTIVE backup of everything GitHub doesn't hold, into Google Drive.
#
# One archive per run -- exobrain-collective-<timestamp>.tar.gz -- bundling three
# top-level trees:
#   1. Exobrain harness/      the whole harness folder (incl. its own gitignored
#                             data: .env, .mcp.json, processing-log.json, etc.)
#   2. Exobrain/              the full Obsidian vault (not a git repo; this is
#                             its ONLY automated backup)
#   3. repos-gitignored/<repo>/...  the gitignored files of every sibling repo
#                             under REPO_SCAN_ROOT -- the data GitHub never sees
#                             (secrets, SQLite DBs, tokens, local state). Code
#                             itself already lives on GitHub, so it's skipped.
#
# Why "collective": one tarball is one atomic restore point. Pull it down, untar,
# and the harness + vault + every repo's private data come back together.
#
# Retention: grandfather-father-son (config.sh KEEP_DAILY/WEEKLY/MONTHLY),
# applied CLOUD-SIDE via the Drive API (backup/drive-upload.py prune). A single
# archive can count toward several tiers at once, so there is exactly one
# physical copy of each kept archive. Locally, the newest uploaded archive is
# kept in the staging dir as off-cloud redundancy (BACKUP_LOCAL_KEEP).
#
# Schedule: daily at 2:00 AM via com.exobrain.backup.plist (+ RunAtLoad
# catch-up), plus com.exobrain.backup-resume.plist every 30 min to finish any
# interrupted upload as soon as the Mac is really awake.
#
# UPLOAD PATH (rewritten 2026-08-28): the archive is staged in a LOCAL dir and
# pushed through the Drive API's resumable-upload protocol by
# backup/drive-upload.py. It never touches the DriveFS mount. History: five
# separate data-loss incidents (2026-07-20 .. 2026-08-28) all traced to DriveFS
# background sync on a battery Mac that sleeps -- Drive retries a queued upload
# a few times, every retry lands in a 45s darkwake sliver with no network, and
# it then reverts the cloud file to 0 bytes and dumps the local content in
# "Lost and Found". The xattr-polling babysitter that used to live here could
# detect that but not prevent it, and a reboot killed the babysitter itself.
# A resumable API session survives all of it: the session URI is valid for
# ~a week, each chunk resumes from the last server-acked byte, and sleep,
# process death, or reboot merely pauses progress. Confirmation is the API's
# md5Checksum matching the local file, not xattr divination.
#
# Notes / constraints:
#   - Runs under /bin/bash (macOS bash 3.2): no associative arrays, no mapfile.
#   - bsdtar (libarchive) is the system tar: supports @archive (copy the entries
#     of another archive in), -T (files-from), and -s (name substitution).
#   - The archive streams straight into gzip: each section is its own tar
#     writing into a FIFO, and one `tar -czf out @fifo1 @fifo2 ...` merges them.
#     No uncompressed copy ever touches disk, so the build needs room for the
#     .tar.gz only. The gzip is verified, then moved to the staging dir.
#   - The uploader is fed to python3 via stdin (never `python3 script.py`):
#     under launchd, bash in this job provably has TCC access to ~/Documents
#     (tar has read it nightly for months) but a python child may not, and the
#     stdin trick means python never opens a file under ~/Documents itself.
#     Everything python touches (staging dir, token, ledger) lives in $HOME
#     outside ~/Documents.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
source "$SCRIPT_DIR/config.sh"

# Keep the Mac awake for the whole run: backups take hours, and system sleep
# mid-tar stalls or corrupts them ("Interrupted system call", 2026-07). Re-exec
# once under caffeinate; the guard env var prevents a loop. (On battery this is
# best-effort only -- caffeinate -s holds wake on AC power alone -- but the
# resumable upload no longer depends on staying awake.)
if [ -z "${EXOBRAIN_CAFFEINATED:-}" ] && command -v caffeinate >/dev/null 2>&1; then
    export EXOBRAIN_CAFFEINATED=1
    exec caffeinate -is "$0" "$@"
fi

# --- Settings (with safe fallbacks if config.sh predates these vars) ----------
KEEP_DAILY="${KEEP_DAILY:-7}"
KEEP_WEEKLY="${KEEP_WEEKLY:-4}"
KEEP_MONTHLY="${KEEP_MONTHLY:-6}"
REPO_SCAN_ROOT="${REPO_SCAN_ROOT:-$HOME/Documents}"
LOCAL_BACKUP_DIR="${LOCAL_BACKUP_DIR:-}"
LOCAL_BACKUP_KEEP="${LOCAL_BACKUP_KEEP:-3}"
if ! declare -p EXTRA_INCLUDES >/dev/null 2>&1; then EXTRA_INCLUDES=(); fi
if ! declare -p BACKUP_EXCLUDE_REPOS >/dev/null 2>&1; then BACKUP_EXCLUDE_REPOS=(); fi
if ! declare -p BACKUP_REPO_CAPS >/dev/null 2>&1; then BACKUP_REPO_CAPS=(); fi
if ! declare -p BACKUP_EXCLUDE_PATHS >/dev/null 2>&1; then BACKUP_EXCLUDE_PATHS=(); fi
BACKUP_REPO_MAX_MB="${BACKUP_REPO_MAX_MB:-2048}"
BACKUP_MIN_FREE_GB="${BACKUP_MIN_FREE_GB:-20}"
BACKUP_SYNC_TIMEOUT_MIN="${BACKUP_SYNC_TIMEOUT_MIN:-960}"
BACKUP_STAGING_DIR="${BACKUP_STAGING_DIR:-$HOME/Exobrain backup staging}"
BACKUP_LOCAL_KEEP="${BACKUP_LOCAL_KEEP:-1}"
BACKUP_DRIVE_FOLDER_NAME="${BACKUP_DRIVE_FOLDER_NAME:-Exobrain backups}"
LEDGER="$BACKUP_STAGING_DIR/uploaded.log"

TIMESTAMP=$(date +%Y%m%d_%H%M%S)
ARCHIVE_NAME="exobrain-collective-$TIMESTAMP.tar.gz"

# Regenerable junk to keep OUT of the per-repo gitignored capture. These are
# caches/builds, never irreplaceable data, and (in node_modules' case) huge.
# build, .build, target and DerivedData (Xcode, SwiftPM, Rust, Gradle output)
# joined 2026-10-01: they had pushed four repos past BACKUP_REPO_MAX_MB.
CACHE_RE='(^|/)(\.venv|venv|node_modules|__pycache__|\.next|\.nuxt|\.parcel-cache|\.pytest_cache|\.mypy_cache|\.ruff_cache|\.gradle|\.terraform|build|\.build|target|DerivedData)(/|$)|\.pyc$|(^|/)\.DS_Store$'

fail() {
    echo "[$(date)] ERROR: $1" >&2
    # Clickable banner (opens the folder the failure is about) when mist-notify is
    # available; bare osascript can't carry a click target, so it's the fallback.
    if [ -x "$SCRIPT_DIR/mist-voice/bin/mist-notify" ]; then
        "$SCRIPT_DIR/mist-voice/bin/mist-notify" "$1" "Exobrain URGENT" Basso "${2:-$BACKUP_STAGING_DIR}" 2>/dev/null || true
    else
        osascript -e "display notification \"$1\" with title \"Exobrain URGENT\" sound name \"Basso\"" 2>/dev/null || true
    fi
    exit 1
}

# The uploader (see header for why stdin). Exit 75 = deadline hit with state
# kept, i.e. "made progress, resume later" -- not a data-loss failure.
run_uploader() {
    EXOBRAIN_HARNESS_DIR="$SCRIPT_DIR" \
    BACKUP_STAGING_DIR="$BACKUP_STAGING_DIR" \
    BACKUP_DRIVE_FOLDER_NAME="$BACKUP_DRIVE_FOLDER_NAME" \
    BACKUP_SYNC_TIMEOUT_MIN="$BACKUP_SYNC_TIMEOUT_MIN" \
    KEEP_DAILY="$KEEP_DAILY" KEEP_WEEKLY="$KEEP_WEEKLY" KEEP_MONTHLY="$KEEP_MONTHLY" \
    /usr/bin/python3 - "$@" < "$SCRIPT_DIR/backup/drive-upload.py"
}

mkdir -p "$BACKUP_STAGING_DIR"

# --- Single-instance lock -------------------------------------------------------
# The 2 AM job, the RunAtLoad catch-up, and the 30-min resume agent all run this
# script; only one may work at a time (two concurrent uploads of the same file
# would fight over the session state). /tmp clears on reboot, so a lock orphaned
# by a crash-without-reboot is detected by pid liveness.
LOCK_DIR="/tmp/exobrain-backup.lock"
if ! mkdir "$LOCK_DIR" 2>/dev/null; then
    OTHER_PID="$(cat "$LOCK_DIR/pid" 2>/dev/null || true)"
    if [ -n "$OTHER_PID" ] && kill -0 "$OTHER_PID" 2>/dev/null; then
        exit 0   # another instance is live; it owns the work
    fi
    rm -rf "$LOCK_DIR"
    mkdir "$LOCK_DIR" 2>/dev/null || exit 0
fi
echo $$ > "$LOCK_DIR/pid"
trap 'rm -rf "$LOCK_DIR"' EXIT

# --- Optional secondary copy to an off-Google destination ---------------------
# Google Drive is both the backup target AND a primary data source, so a single
# account lockout takes both at once. A copy on an external disk / other cloud
# mount breaks that single point of failure. Disabled unless LOCAL_BACKUP_DIR is
# set (config.sh). Copy via a .tmp then atomic mv so a partial is never mistaken
# for a complete archive, and md5-verify what landed: a USB disk can short-write
# where the boot volume would not, and an unverified second copy is worse than
# none, because it reads as redundancy that isn't there.
#
# Retention here is keep-newest-N (LOCAL_BACKUP_KEEP), deliberately NOT the
# cloud's GFS. The full GFS set runs to KEEP_DAILY+KEEP_WEEKLY+KEEP_MONTHLY
# archives, ~9GB each, which would fill a shared external disk in a fortnight
# and take whatever else lives on it down too. Drive holds the deep history;
# this destination exists to survive a Google lockout, so a few recent restore
# points is the whole job. The prune runs BEFORE the copy, so the delete that
# makes room can't be skipped by the copy failing first.
#
# Nothing in this section may abort the run. The Drive upload is confirmed by
# the time it runs, so a full or flaky external disk degrades to a warning.
#
# It runs at two points: right after each upload, and at the top of every run
# (catch-up, below). The catch-up exists because the disk is often absent at
# upload time: 7 of the 14 runs from 2026-10-03 to 10-14 found no disk, and
# nothing retried when it was plugged in later.

# md5 of staged archive $1: the ledger's confirmed value, else computed.
staged_md5() {
    local m="" name
    name="$(basename "$1")"
    if [ -f "$LEDGER" ]; then
        m="$(awk -F'\t' -v n="$name" '$2 == n {print $4}' "$LEDGER" | tail -1)"
    fi
    [ -n "$m" ] || m="$(md5 -q "$1" 2>/dev/null || true)"
    echo "$m"
}

# Keep the newest $1 archives in LOCAL_BACKUP_DIR, delete the rest. Only touches
# files this script's own naming produces.
prune_local_backups() {
    local keep="$1" kept=0 f
    while IFS= read -r f; do
        [ -n "$f" ] || continue
        kept=$((kept + 1))
        if [ "$kept" -gt "$keep" ]; then
            echo "[$(date)] Pruning older secondary copy: ${f##*/}"
            rm -f "$f" || true
        fi
    done < <(ls -t "$LOCAL_BACKUP_DIR"/exobrain-collective-*.tar.gz 2>/dev/null)
}

# Copy staged archive $1 to LOCAL_BACKUP_DIR, md5-verified.
secondary_copy() {
    local src="$1" dest="$LOCAL_BACKUP_DIR/$(basename "$1")" keep need avail want got
    keep="$LOCAL_BACKUP_KEEP"
    [ "$keep" -ge 1 ] 2>/dev/null || keep=1
    # Prune to keep-1 so that this run's copy lands at exactly $keep.
    prune_local_backups $(( keep - 1 ))
    rm -f "$LOCAL_BACKUP_DIR"/exobrain-collective-*.tar.gz.tmp 2>/dev/null || true

    need=$(stat -f %z "$src")
    avail=$(( $(df -k "$LOCAL_BACKUP_DIR" | awk 'NR==2 {print $4}') * 1024 ))
    if [ "$avail" -lt $(( need + 1073741824 )) ]; then
        echo "[$(date)] WARN: secondary copy skipped: $(( avail / 1073741824 ))GB free at $LOCAL_BACKUP_DIR, need $(( need / 1073741824 + 1 ))GB" >&2
        return 0
    fi

    echo "[$(date)] Secondary copy -> $LOCAL_BACKUP_DIR ..."
    if ! cp "$src" "$dest.tmp"; then
        echo "[$(date)] WARN: secondary copy to $LOCAL_BACKUP_DIR failed (write error)" >&2
        rm -f "$dest.tmp" 2>/dev/null || true
        return 0
    fi

    want="$(staged_md5 "$src")"
    got="$(md5 -q "$dest.tmp" 2>/dev/null || true)"
    if [ -z "$want" ] || [ "$want" != "$got" ]; then
        echo "[$(date)] WARN: secondary copy md5 mismatch (want '$want', got '$got'); discarding partial" >&2
        rm -f "$dest.tmp" 2>/dev/null || true
        return 0
    fi

    if ! mv -f "$dest.tmp" "$dest"; then
        echo "[$(date)] WARN: could not finalize secondary copy at $dest" >&2
        rm -f "$dest.tmp" 2>/dev/null || true
        return 0
    fi
    echo "[$(date)] Secondary copy verified: $dest (md5 $got)"
    # Drive and this disk now both hold it, so the staged copy can go
    # (config.sh BACKUP_DROP_STAGED_AFTER_SECONDARY). Only an archive the
    # ledger confirms on Drive qualifies.
    if [ "${BACKUP_DROP_STAGED_AFTER_SECONDARY:-1}" = "1" ] && grep -qF "$(basename "$src")" "$LEDGER" 2>/dev/null; then
        echo "[$(date)] Dropping staged copy (confirmed on Drive and on $LOCAL_BACKUP_DIR): $(basename "$src")"
        rm -f "$src" "$src.driveupload.json"
    fi
}

# --- Finish any interrupted upload BEFORE anything else -------------------------
# A staged archive absent from the ledger is an upload a prior run didn't finish
# (deadline, reboot). The resumable session picks up at the server-acked offset;
# if the session aged out (~1 week) the uploader starts it over. This runs before
# the freshness guard so a kickstart heals state instead of "skipping" past it,
# which is exactly how the 2026-08-28 reverted archive stayed unnoticed all day.
for f in "$BACKUP_STAGING_DIR"/exobrain-collective-*.tar.gz; do
    [ -e "$f" ] || continue
    if ! grep -qF "$(basename "$f")" "$LEDGER" 2>/dev/null; then
        echo "[$(date)] Unfinished upload from a prior run: $(basename "$f"); resuming"
        rc=0; run_uploader upload "$f" || rc=$?
        if [ "$rc" -eq 75 ]; then
            echo "[$(date)] Upload deadline hit; progress saved, a later run resumes" >&2
            exit 0
        elif [ "$rc" -ne 0 ]; then
            fail "resuming upload of $(basename "$f") failed (exit $rc); bytes safe in staging"
        fi
    fi
done

# --- Secondary copy catch-up -----------------------------------------------------
# The newest confirmed upload stays in staging (BACKUP_LOCAL_KEEP), so a run that
# finds the disk present and that archive missing from it copies it now. The
# resume agent fires every 30 min and on every mount, so a plugged-in disk gets
# the copy within minutes.
if [ -n "$LOCAL_BACKUP_DIR" ] && [ -d "$LOCAL_BACKUP_DIR" ] && [ -f "$LEDGER" ]; then
    newest_name="$(awk -F'\t' '{print $2}' "$LEDGER" | sort | tail -1)"
    if [ -n "$newest_name" ] && [ -f "$BACKUP_STAGING_DIR/$newest_name" ] \
       && [ ! -f "$LOCAL_BACKUP_DIR/$newest_name" ]; then
        echo "[$(date)] Secondary copy catch-up: $newest_name is not on $LOCAL_BACKUP_DIR yet"
        secondary_copy "$BACKUP_STAGING_DIR/$newest_name" \
            || echo "[$(date)] WARN: secondary copy catch-up errored; Drive copy is confirmed" >&2
    fi
fi

# --- Freshness guard ----------------------------------------------------------
# RunAtLoad + the resume agent fire this often; skip building a new archive if a
# CONFIRMED upload newer than 20h exists (20h < 24h so the 2 AM run is never
# suppressed). Freshness comes from the ledger of md5-verified uploads -- never
# from files sitting in a folder. The old mount-glob check counted a reverted
# husk as a fresh backup (2026-08-28) and skipped the whole day.
newest_upload_age_secs() {
    local newest="" name stamp ep now
    now=$(date +%s)
    [ -f "$LEDGER" ] || { echo ""; return; }
    while IFS=$'\t' read -r _ name _ _; do
        stamp="${name#exobrain-collective-}"
        stamp="${stamp%.tar.gz}"           # YYYYMMDD_HHMMSS
        ep=$(date -j -f "%Y%m%d_%H%M%S" "$stamp" +%s 2>/dev/null) || continue
        if [ -z "$newest" ] || [ "$ep" -gt "$newest" ]; then newest="$ep"; fi
    done < "$LEDGER"
    [ -n "$newest" ] || { echo ""; return; }
    echo $(( now - newest ))
}
AGE_SECS="$(newest_upload_age_secs)"
if [ -n "$AGE_SECS" ] && [ "$AGE_SECS" -lt 72000 ]; then
    [ -n "${BACKUP_QUIET:-}" ] || echo "[$(date)] Recent confirmed backup exists ($((AGE_SECS / 3600))h old); skipping."
    exit 0
fi

# --- Free-space preflight ------------------------------------------------------
# The .tar.gz is built locally and sits next to the previous staged one until the
# upload confirms, so a full disk kills the run mid-write (observed 2026-07:
# ENOSPC at 21.6GB). Fail fast and loud instead. Until 2026-10-01 the build also
# held a 30GB uncompressed tar, which the internal disk could no longer fit;
# the streamed build removed that, so the need is about the archive size (~13GB).
AVAIL_GB=$(( $(df -k "${TMPDIR:-/tmp}" | awk 'NR==2 {print $4}') / 1048576 ))
if [ "$AVAIL_GB" -lt "$BACKUP_MIN_FREE_GB" ]; then
    fail "backup aborted: ${AVAIL_GB}GB free on staging volume, need ${BACKUP_MIN_FREE_GB}GB"
fi

# --- Build the archive in a local temp dir ------------------------------------
WORK="$(mktemp -d "${TMPDIR:-/tmp}/exobrain-backup.XXXXXX")"
# Section producers block on their FIFO until the merge reaches them; if the run
# dies first, nothing else would ever unblock them.
PRODUCER_PIDS=()
kill_producers() {
    local p
    for p in ${PRODUCER_PIDS[@]+"${PRODUCER_PIDS[@]}"}; do kill "$p" 2>/dev/null || true; done
}
trap 'kill_producers; rm -rf "$WORK"; rm -rf "$LOCK_DIR"' EXIT

# Every deliberate failure path here calls fail(), which logs and raises a banner.
# An *undeliberate* one (a `set -e` trip on a command nobody expected to return
# non-zero) used to exit 1 with a completely empty log, which is how a dead backup
# went unnoticed for four days. Report those with the same volume, naming the line
# so the next one takes minutes instead of an evening.
trap 'rc=$?; [ $rc -ne 0 ] && fail "backup died unexpectedly at line $LINENO (exit $rc); see backup.log"' ERR
# The backup reads a live filesystem, so a file can disappear between the moment
# it lands in the file list and the moment tar reads it -- a running app doing an
# atomic write through a .tmp file is enough (mist-console's
# data/sessions.json.tmp.<pid> killed the 2026-08-11 run). bsdtar 3.5.3 has no
# --ignore-failed-read, and it exits 1 for the whole archive over that one file.
# Those files are transient partial writes; nothing is lost by skipping them.
# Tolerate exactly that error, log every skip, and still fail on anything else.
#
# Each section is a background tar writing into its own FIFO. The open of the
# FIFO blocks until the merge (below) reaches that section, so the sections are
# read one at a time, in order, exactly like the old append chain. The shell
# opens the FIFO before tar starts, so a tar that dies early still hands the
# merge an EOF (and a truncated-archive error) instead of a hang.
# --no-read-sparse: bsdtar 3.5.3 garbles sparse entries when @archive copies
# them, and the whole .tar.gz then fails to list ("Line too long"; a Chrome
# BrowserMetrics-spare.pma did it on 2026-10-01). Stored dense, they gzip to ~0.
SECTION_LABELS=()
MERGE_INPUTS=()
add_section() {
    local label="$1" n="${#MERGE_INPUTS[@]}"
    shift
    local fifo="$WORK/section$n.fifo"
    mkfifo "$fifo"
    (
        rc=0
        exec 4>"$fifo"
        echo "[$(date)]   reading $label"
        tar -cf - --no-read-sparse "$@" >&4 2>"$WORK/section$n.err" || rc=$?
        echo "$rc" > "$WORK/section$n.rc"
    ) &
    PRODUCER_PIDS+=("$!")
    SECTION_LABELS+=("$label")
    MERGE_INPUTS+=("@$fifo")
}

# Section exit status, with the vanished-file tolerance above.
check_section() {
    local n="$1" label="$2" rc err="$WORK/section$1.err"
    rc="$(cat "$WORK/section$n.rc" 2>/dev/null || echo missing)"
    [ "$rc" = 0 ] && return 0
    if [ "$rc" != missing ] && [ -s "$err" ] \
       && ! grep -qEv 'Cannot stat: No such file or directory|Error exit delayed from previous errors\.' "$err"; then
        sed 's/^/[vanished mid-backup, skipped] /' "$err" >&2
        return 0
    fi
    [ -s "$err" ] && cat "$err" >&2
    fail "section $label failed (tar exit $rc)"
}

HARNESS_PARENT="$(dirname "$HARNESS_DIR")"
HARNESS_BASENAME="$(basename "$HARNESS_DIR")"
VAULT_PARENT="$(dirname "$VAULT_DIR")"
VAULT_BASENAME="$(basename "$VAULT_DIR")"

# 1. Harness -- whole folder, minus runtime caches. Captures the harness's own
#    gitignored data automatically (tar doesn't honor .gitignore).
#    The harness tmp/ is left out whole (2026-11-06): scratch by convention,
#    swept by maintenance/rotate-logs.sh after 21 days, and it carried 53,000
#    small files into every archive. Anything worth keeping moves out of tmp/.
#    The headless tools' Chrome profiles (instagram, facebook, the draft bot)
#    keep their cookies but not their HTTP caches: 2.9GB that refills itself.
#    mist-voice/models is the public XTTS download (README: auto-redownload).
echo "[$(date)] Adding harness: $HARNESS_BASENAME"
#    Virtualenvs are left out like in the repo sweep (CACHE_RE): they were ~7GB
#    of the 2026-10-16 archive, and a venv does not work on a new machine anyway
#    (restore rebuilds each one from its requirements file).
add_section "harness" \
    --exclude="$HARNESS_BASENAME/tmp" \
    --exclude="$HARNESS_BASENAME/mist-voice/models" \
    --exclude="$HARNESS_BASENAME/claude-bot/.ace-venv" \
    --exclude="$HARNESS_BASENAME/claude-bot/.ace-cache" \
    --exclude="$HARNESS_BASENAME/traces/data/traces.duckdb" \
    --exclude='Default/Cache' \
    --exclude='Default/Code Cache' \
    --exclude='Default/GPUCache' \
    --exclude='Default/Service Worker/CacheStorage' \
    --exclude='__pycache__' \
    --exclude='*.pyc' \
    --exclude='.DS_Store' \
    --exclude='node_modules' \
    --exclude='.venv' \
    --exclude='.venv-*' \
    --exclude='venv' \
    --exclude="$HARNESS_BASENAME/.claude/projects" \
    --exclude="$HARNESS_BASENAME/.claude/channels" \
    --exclude="$HARNESS_BASENAME/.claude/worktrees" \
    --exclude="$HARNESS_BASENAME/.claude/session-memories" \
    --exclude="$HARNESS_BASENAME/.claude/plugins" \
    -C "$HARNESS_PARENT" \
    "$HARNESS_BASENAME"

# 2. Vault -- full (it's small and lives in no git repo, so this is its only net).
echo "[$(date)] Adding vault: $VAULT_BASENAME"
add_section "vault" \
    --exclude='.DS_Store' \
    -C "$VAULT_PARENT" \
    "$VAULT_BASENAME"

# 2b. Out-of-tree extras -- secrets/state that live OUTSIDE the harness, the vault,
#     and the git-repo sweep, so nothing else would catch them: the Plaud token,
#     global ~/.claude settings + the Discord bot token, and a couple of non-git
#     app auth files. Namespaced under home-extras/ so restore is unambiguous. The
#     Home Assistant history DB and junk are filtered out (huge + regenerable).
echo "[$(date)] Adding out-of-tree extras"
EXTRA_LIST="$WORK/extras.list"
(
    cd "$HOME" || exit 0
    for rel in ${EXTRA_INCLUDES[@]+"${EXTRA_INCLUDES[@]}"}; do
        [ -e "$rel" ] || continue
        if [ -d "$rel" ]; then
            find "$rel" -type f
        else
            printf '%s\n' "$rel"
        fi
    done | grep -Ev 'home-assistant_v2\.db|\.log(\.|$)|(^|/)(deps|tts|node_modules|\.venv|\.git)/|(^|/)\.DS_Store$|(^|/)__pycache__/|\.pyc$' \
      | while IFS= read -r f; do
            # Skip Drive stream placeholders (size > 0, zero blocks on disk): a read
            # would trigger a download, which can EDEADLK and kill the whole tar.
            # Symlinks pass: lstat reports their own size with zero blocks.
            if [ -L "$f" ]; then printf '%s\n' "$f"; continue; fi
            set -- $(stat -f '%z %b' "$f" 2>/dev/null || echo "0 0")
            if [ "$1" -gt 0 ] && [ "$2" -eq 0 ]; then echo "[$(date)]   ! dataless, skipped: $f" >&2; continue; fi
            printf '%s\n' "$f"
        done
) > "$EXTRA_LIST" || true
if [ -s "$EXTRA_LIST" ]; then
    extra_count=$(wc -l < "$EXTRA_LIST" | tr -d ' ')
    echo "[$(date)]   + home-extras ($extra_count files)"
    add_section "home-extras" -s "|^|home-extras/|" -C "$HOME" -T "$EXTRA_LIST"
fi

# 3. Every sibling repo's gitignored data, namespaced under repos-gitignored/.
#    Auto-discovers repos so new ones are covered without editing this script.
#
#    Building the per-repo file list robustly takes a little care:
#      - core.quotePath=false so non-ASCII names come out as raw UTF-8 (git
#        otherwise wraps them in quotes + octal escapes, which slip past the
#        cache filter and tar -T can't read).
#      - Drop cache entries up front, then expand any kept directory to its
#        real files with `find -type f`. That structurally skips dangling
#        symlinks (e.g. a broken venv python link) that would abort tar, and
#        prunes caches nested inside an otherwise-wanted directory.
#      - List is newline-delimited (no data file here contains a newline).
echo "[$(date)] Scanning repos under: $REPO_SCAN_ROOT"
# A .git FILE marks a git worktree (the claude-animation-<film> dirs); the scan
# skipped those for a month because it looked for directories only (2026-12-01).
while IFS= read -r gitdir; do
    repo="$(dirname "$gitdir")"
    name="$(basename "$repo")"
    # Skip the harness (already captured whole above).
    [ "$repo" = "$HARNESS_DIR" ] && continue

    # Explicitly excluded repos (huge regenerable assets; see config.sh).
    for skip in ${BACKUP_EXCLUDE_REPOS[@]+"${BACKUP_EXCLUDE_REPOS[@]}"}; do
        if [ "$name" = "$skip" ]; then
            echo "[$(date)]   - $name SKIPPED (listed in BACKUP_EXCLUDE_REPOS)"
            continue 2
        fi
    done

    list="$WORK/$name.list"
    (
        cd "$repo" || exit 0
        git -c core.quotePath=false ls-files --others --ignored --exclude-standard 2>/dev/null \
            | grep -Ev "$CACHE_RE" \
            | while IFS= read -r e; do
                if [ -d "$e" ]; then
                    find "$e" -type d \( -name node_modules -o -name .venv -o -name venv \
                        -o -name __pycache__ -o -name '.*_cache' \) -prune \
                        -o -type f -print
                elif [ -f "$e" ]; then
                    printf '%s\n' "$e"
                fi
            done \
            | grep -Ev "$CACHE_RE"
    ) > "$list" 2>/dev/null || true
    # Regenerable paths inside this repo (config.sh BACKUP_EXCLUDE_PATHS).
    for rule in ${BACKUP_EXCLUDE_PATHS[@]+"${BACKUP_EXCLUDE_PATHS[@]}"}; do
        # The repo part is a shell pattern, so one rule covers a repo's worktrees too.
        case "$name" in ${rule%%:*}) ;; *) continue ;; esac
        grep -Ev -- "${rule#*:}" "$list" > "$list.kept" || true
        mv -f "$list.kept" "$list"
    done
    [ -s "$list" ] || { rm -f "$list"; continue; }

    # Per-repo size cap: one repo's gitignored data ballooning (e.g. 14GB of
    # game/VM assets) must not sink the whole backup. A skip loses data without
    # failing the run, so it is logged and also sent as one digest per run (below).
    cap_mb="$BACKUP_REPO_MAX_MB"
    for rule in ${BACKUP_REPO_CAPS[@]+"${BACKUP_REPO_CAPS[@]}"}; do
        [ "${rule%%:*}" = "$name" ] && cap_mb="${rule#*:}"
    done
    size_bytes=$(tr '\n' '\0' < "$list" | (cd "$repo" && xargs -0 stat -f %z 2>/dev/null) | awk '{s+=$1} END {print s+0}')
    size_mb=$(( size_bytes / 1048576 ))
    if [ "$size_mb" -gt "$cap_mb" ]; then
        echo "[$(date)]   - $name SKIPPED (${size_mb}MB gitignored data over the ${cap_mb}MB cap; see config.sh BACKUP_REPO_CAPS / BACKUP_EXCLUDE_PATHS)"
        CAP_SKIPS="${CAP_SKIPS:+$CAP_SKIPS, }$name (${size_mb}MB > ${cap_mb}MB)"
        rm -f "$list"
        continue
    fi

    count=$(wc -l < "$list" | tr -d ' ')
    echo "[$(date)]   + $name ($count files)"
    # -s prepends the namespace so repos can't collide on a shared relative path.
    # The list stays on disk: the section reads it later, when the merge gets there.
    add_section "$name" -s "|^|repos-gitignored/$name/|" -C "$repo" -T "$list"
done < <(find "$REPO_SCAN_ROOT" -maxdepth 2 \( -type d -o -type f \) -name .git 2>/dev/null)

# A cap skip went unseen for 23 days once (mist-console chats, 2026-09-21), because
# only the log recorded it. One banner + Discord DM per run, never per repo.
if [ -n "${CAP_SKIPS:-}" ] && [ -x "$SCRIPT_DIR/mist-voice/bin/mist-notify" ]; then
    "$SCRIPT_DIR/mist-voice/bin/mist-notify" \
        "Not in tonight's backup, over the size cap: $CAP_SKIPS. Exclude the regenerable paths or raise the cap in config.sh." \
        "Exobrain backup: repos skipped" none "$SCRIPT_DIR/config.sh" --discord \
        --context "backup-exobrain.sh run $TIMESTAMP; see ~/Library/Logs/exobrain/backup.log" 2>/dev/null || true
fi

# --- Merge the sections into one gzip, verify, then stage locally ---------------
# The merge copies each section's entries into one .tar.gz as it reads the FIFOs.
# A section that fails mid-stream truncates its input, so the merge fails too.
echo "[$(date)] Merging ${#MERGE_INPUTS[@]} sections into $ARCHIVE_NAME..."
rc=0
tar -czf "$WORK/$ARCHIVE_NAME" "${MERGE_INPUTS[@]}" 2>"$WORK/merge.err" || rc=$?
if [ "$rc" -ne 0 ]; then
    kill_producers
    cat "$WORK/merge.err" >&2
    fail "streamed merge failed (tar exit $rc); see backup.err"
fi
for p in "${PRODUCER_PIDS[@]}"; do wait "$p" || true; done
PRODUCER_PIDS=()
for i in "${!SECTION_LABELS[@]}"; do check_section "$i" "${SECTION_LABELS[$i]}"; done

[ -s "$WORK/$ARCHIVE_NAME" ] || fail "collective archive missing or empty"
tar -tzf "$WORK/$ARCHIVE_NAME" >/dev/null 2>&1 || fail "collective archive is corrupted"

STAGED="$BACKUP_STAGING_DIR/$ARCHIVE_NAME"
mv -f "$WORK/$ARCHIVE_NAME" "$STAGED"
BACKUP_SIZE=$(du -h "$STAGED" | cut -f1)
echo "[$(date)] Archive staged locally: $STAGED ($BACKUP_SIZE)"

# --- Upload via the Drive API ---------------------------------------------------
# Chunked resumable upload; confirmation is the API returning an md5Checksum that
# matches the local file. Exit 75 means the per-run deadline passed with the
# session state saved -- the resume agent (or the next 2 AM run) continues from
# the last acked byte, so this is a pause, not a failure. The staged local file
# IS the rescue copy; nothing is deleted until the cloud md5 matches.
echo "[$(date)] Uploading to Drive folder '$BACKUP_DRIVE_FOLDER_NAME' (deadline ${BACKUP_SYNC_TIMEOUT_MIN}m)..."
rc=0; run_uploader upload "$STAGED" || rc=$?
if [ "$rc" -eq 75 ]; then
    echo "[$(date)] Upload deadline hit; progress saved, a later run resumes" >&2
    exit 0
elif [ "$rc" -ne 0 ]; then
    fail "upload of $ARCHIVE_NAME failed (exit $rc); bytes safe in $BACKUP_STAGING_DIR"
fi

# --- Secondary copy (functions and rationale near the top) -----------------------
if [ -n "$LOCAL_BACKUP_DIR" ]; then
    if [ -d "$LOCAL_BACKUP_DIR" ]; then
        secondary_copy "$STAGED" || echo "[$(date)] WARN: secondary copy step errored; Drive copy is confirmed" >&2
    else
        echo "[$(date)] WARN: LOCAL_BACKUP_DIR not present: $LOCAL_BACKUP_DIR (the catch-up copies it when the disk is next seen)" >&2
    fi
fi

# --- Retention ------------------------------------------------------------------
# Cloud: grandfather-father-son via the API (covers archives from the old DriveFS
# path too -- same folder, and the uploader uses the full drive scope so it sees
# them). Local: keep the newest BACKUP_LOCAL_KEEP uploaded archives in staging as
# off-cloud redundancy until the external disk holds a verified copy (see
# secondary_copy); never delete a staged archive absent from the ledger.
run_uploader prune --daily "$KEEP_DAILY" --weekly "$KEEP_WEEKLY" --monthly "$KEEP_MONTHLY"

kept=0
while IFS= read -r f; do
    if ! grep -qF "$(basename "$f")" "$LEDGER" 2>/dev/null; then
        continue   # not confirmed uploaded; keep unconditionally
    fi
    kept=$((kept + 1))
    if [ "$kept" -gt "$BACKUP_LOCAL_KEEP" ]; then
        echo "[$(date)] Dropping older local staged copy (confirmed on Drive): ${f##*/}"
        rm -f "$f" "$f.driveupload.json"
    fi
done < <(ls -t "$BACKUP_STAGING_DIR"/exobrain-collective-*.tar.gz 2>/dev/null)

echo "[$(date)] Backup complete."
