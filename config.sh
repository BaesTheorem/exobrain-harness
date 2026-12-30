#!/bin/bash
# Central path configuration for the Exobrain harness.
# All shell scripts source this file instead of hardcoding paths.
#
# To adapt this system for your own use, update these paths once here.
# Note: launchd plists and JSON configs cannot source shell variables --
# those must be updated separately (see README "Adapting This System").

# Core directories
HARNESS_DIR="$HOME/Documents/Exobrain harness"
VAULT_DIR="$HOME/Exobrain"
# Claude Code names a project's state dir under ~/.claude/projects/ after its
# absolute path with every "/" and " " turned into "-". Derive it here so no
# script hardcodes the owner's slug.
CLAUDE_PROJECT_SLUG="$(printf '%s' "$HARNESS_DIR" | tr '/ ' '--')"
CLAUDE_MEMORY_DIR="$HOME/.claude/projects/$CLAUDE_PROJECT_SLUG/memory"

# Google Drive sources (require Google Drive for Desktop)
# Raw data stays in GDrive -- backed up, persistent, and replayable
GDRIVE_PLAUD="$HOME/My Drive/Plaud"
GDRIVE_SUPERNOTE="$HOME/My Drive/Supernote/Note"
GDRIVE_DISCORD="$HOME/My Drive/Discord"
GDRIVE_IMESSAGE="$HOME/My Drive/iMessage"
# Drive folders maintenance/drive-cold-evict.sh must never evict, by top-level
# name under "My Drive". Pinned ("Available offline") folders are skipped on
# their own; add here any unpinned folder that still has to stay local.
DRIVE_COLD_SKIP=()
# Days a file must go unread (mtime and Finder last-open) before its
# local copy is dropped, and the smallest file worth evicting.
DRIVE_COLD_DAYS=14
DRIVE_COLD_MIN_MB=1

# Vault subdirectories
DAILY_NOTES_DIR="$VAULT_DIR/Daily notes"
PEOPLE_DIR="$VAULT_DIR/Areas/Relationships & Community/People"
HEALTH_LOG_DIR="$VAULT_DIR/Areas/Health & Fitness/Health Log"
AUDITS_DIR="$VAULT_DIR/Areas/Exobrain/Audits"

# Harness runtime files
PROCESSING_LOG="$HARNESS_DIR/processing-log.json"
DISCORD_DIGEST="$HARNESS_DIR/discord/discord-digest.json"
SESSION_MEMORY_DIR="$VAULT_DIR/Claude"
# Zettelkasten layout under it (scripts/session_memory.py owns the schema):
# Sessions/ per-session notes (kept), Zettel/ permanent one-idea notes, Maps/
# generated per-tag lists, Index.md entry point.
SESSION_NOTES_DIR="$SESSION_MEMORY_DIR/Sessions"
SESSION_ZETTEL_DIR="$SESSION_MEMORY_DIR/Zettel"

# Scheduled-job logs. NOT /tmp: macOS reaps files there that go untouched for a
# few days, so a failure erased its own evidence before anyone read it (found
# 2026-07-28 chasing exit -9 kills -- the one log that would have explained them
# was already gone). ~/Library/Logs is the macOS-canonical spot, survives
# reboots, and shows up in Console.app. Rotated weekly by maintenance/rotate-logs.sh.
# Locks and scratch files deliberately STAY in /tmp -- reboot-clearing is correct
# for those. Plists can't source this, so they carry the literal path.
EXOBRAIN_LOG_DIR="$HOME/Library/Logs/exobrain"
mkdir -p "$EXOBRAIN_LOG_DIR" 2>/dev/null

# Backup (see backup-exobrain.sh). One collective archive per run bundles the
# harness, the vault, and every sibling repo's gitignored data into Google
# Drive. Retention is grandfather-father-son: a single archive can satisfy more
# than one tier, so nothing is stored twice. Tune the counts here.
#
# Upload path (2026-08-28): the archive is staged in BACKUP_STAGING_DIR (local,
# outside both ~/Documents and the DriveFS mount) and pushed by
# backup/drive-upload.py through the Drive API's resumable-upload protocol into
# the Drive folder named BACKUP_DRIVE_FOLDER_NAME. DriveFS is no longer part of
# the pipeline: its background sync reverts a queued multi-GB upload when the
# Mac sleeps through its retries (five incidents 2026-07-20 .. 2026-08-28).
# OAuth: client id/secret in the harness .env (GOOGLE_OAUTH_CLIENT_ID/SECRET,
# reused from the claude-nest GCP project); refresh token gitignored at
# "$BACKUP_STAGING_DIR/.drive-token.json" (mint: backup/drive-upload.py auth).
BACKUP_STAGING_DIR="$HOME/Exobrain backup staging"
BACKUP_DRIVE_FOLDER_NAME="Exobrain backups"
# How many uploaded archives to keep locally in the staging dir as off-cloud
# redundancy (newest first). Un-uploaded archives are never deleted.
BACKUP_LOCAL_KEEP=1
# Once LOCAL_BACKUP_DIR holds an md5-verified copy of an uploaded archive, the
# staged copy goes: Drive and the external disk are then the two copies, and a
# 19GB archive sits on the internal disk only while the disk is away. 0 keeps
# the staged copy regardless, which was the rule until 2026-11-06.
BACKUP_DROP_STAGED_AFTER_SECONDARY=1
KEEP_DAILY=3      # last N daily archives
KEEP_WEEKLY=4     # newest archive of each of the last N ISO weeks
KEEP_MONTHLY=6    # newest archive of each of the last N calendar months
# Where to discover sibling git repos whose gitignored data should be backed up
# (the harness and vault are captured in full separately, so they're skipped).
REPO_SCAN_ROOT="$HOME/Documents"
# Repos whose gitignored data should NOT be swept into the archive (huge
# regenerable assets, VM images). Skips are logged loudly in the backup log.
BACKUP_EXCLUDE_REPOS=(
    "Cannonballs-Resurrection"   # 14GB of game/VM assets; tripled the archive and ENOSPC'd the run (2026-07)
    "table-conductor"            # GitHub is its backup: data/ and library JSON pushed nightly by its bin/data-commit; audio is re-downloadable (2026-10-28)
)
# Per-repo cap on gitignored-data size (MB). Repos over the cap are skipped with
# a loud log line instead of silently sinking the backup (disk, Drive quota).
# A cap skip also raises a banner and a Discord DM on every run, so an expected
# skip belongs in BACKUP_EXCLUDE_REPOS or BACKUP_EXCLUDE_PATHS, never left to the cap.
BACKUP_REPO_MAX_MB=2048
# Per-repo cap overrides, "repo:MB" (bash 3.2 has no associative arrays).
BACKUP_REPO_CAPS=(
    "mist-console:8192"          # data/ holds every Console chat (JSONL), irreplaceable; 5.6GB on 2026-10-14
)
# Regenerable paths inside a repo's gitignored data, "repo:ERE" matched against
# the repo-relative path. Use this instead of excluding the whole repo when the
# repo also holds data that exists nowhere else. The repo part is a shell
# pattern, so "claude-animation*" also covers that repo's film worktrees.
BACKUP_EXCLUDE_PATHS=(
    "mist-console:^models/"                     # Whisper weights, downloaded again on demand (2GB)
    "turn-to:^books/[^/]+/candidates/"          # source PDFs, fetched again with aa-get (3.8GB); OCR, notes and book.json stay
    "turn-to:^books/[^/]+/app/pages/"           # page images, rendered again from the scans (3GB)
    "claude-animation*:^out/"                   # rendered frames and videos, made again from the scene code (3.6GB); the worktrees too
    "kc-hustle-frontier:^raw/census-sbo-2007-pums/"  # Census PUMS download (0.7GB), fetched again by the repo's pull script
    "yt-sideload:^work/"                        # IPA patch work dir, made again from upstream/ (0.45GB)
    "hp1-sorcerers-stone-macos:^native/game/"   # game files staged from the ISO on Drive (0.5GB); the engine clone and its patch stay
    "ig-sideload:^(packages|SCInsta/packages|resign-work)/"  # fetched and intermediate IPAs (1.2GB); the signed IPA at the top level stays
    "common-lot:^data/raw/"                     # county ArcGIS pulls, fetched again by the site's build (0.75GB)
    "presnap:^data/raw/"                        # public NFL data (7.9GB), fetched again by bin/fetch-data and bin/fetch-tracking; the converted tracking and live logs stay
)
# The harness tmp/ is left out of the backup whole: it is scratch by convention,
# maintenance/rotate-logs.sh sweeps it after 21 days, and the small files it
# used to carry came to 53,000 entries a day (2026-11-06).
# Abort a run early if the local staging volume has less than this much free.
BACKUP_MIN_FREE_GB=20

# Per-run deadline for the resumable upload, in minutes. Hitting it is a pause,
# not a failure: the session state is saved and the resume agent (every 30 min)
# or the next 2 AM run continues from the last server-acked byte. The deadline
# exists only so a run can't straddle its own next fire; the uplink has measured
# as low as ~1 Mbps, which puts a 5.5GB upload past 12h, so it stays generous.
BACKUP_SYNC_TIMEOUT_MIN=960

# Out-of-tree files/dirs captured verbatim under a home-extras/ namespace in the
# archive. These are secrets + local state that live OUTSIDE the harness, the
# vault, and the git-repo sweep (either above $HOME/Documents, or not git repos),
# so nothing else would catch them. Paths are relative to $HOME; missing entries
# are silently skipped. node_modules/.venv/caches/history-DB/logs are filtered in
# backup-exobrain.sh, so listing a whole app dir stays lean. The large/ephemeral
# Claude dirs (projects/, channels/ except the Discord token, plugins/) are
# deliberately NOT listed -- only the irreplaceable settings + the bot token.
EXTRA_INCLUDES=(
    ".plaud"                                    # Plaud MCP OAuth token + device IDs
    ".claude/settings.json"                     # global Claude Code settings (bypassPermissions etc.)
    ".claude/settings.local.json"
    ".claude/CLAUDE.md"                         # global persona / user instructions
    ".claude/mist-global.md"                    # symlink hop for the @import (paths with spaces break)
    ".claude/projects/$CLAUDE_PROJECT_SLUG/memory"  # MIST's single persistent memory store (projects/ is otherwise excluded)
    ".claude.json"                              # user-scope MCP servers (fitbit/withings creds) + Claude CLI state
    ".claude/.mcp.json"                         # global things3 MCP definition
    ".claude/statusline-command.sh"
    ".claude/channels/discord/.env"             # Discord bot token (channels/ is otherwise excluded)
    ".claude/channels/discord/access.json"
    "Exobrain backup staging/.drive-token.json" # Drive-API uploader refresh token (circular but harmless; makes a restored machine's uploader work immediately)
    "Documents/ytmusic-manager/browser.json"    # YT Music auth (not a git repo)
    "Documents/osrs-companion/credentials.json" # OSRS agent auth (not a git repo)
    "Documents/home-assistant/config"           # HA hand-built config (history DB excluded below)
    "My Drive/Supernote"                        # handwritten notes; Drive is the only other copy (account-lockout hedge)
    "My Drive/Plaud"                            # raw transcripts; same reason
    "Library/Application Support/exobrain/wifi-scout/measurements.jsonl"  # every wifi-scout speed test; no other copy
    "Library/Application Support/exobrain/wifi-scout/auto.json"           # network -> venue answers
    "Library/Application Support/exobrain/wifi-scout/venues.json"         # venue list with hand-added venues and closed records
    "Library/Application Support/exobrain/wifi-scout/crowd.json"          # visitors' speed tests pulled from the Worker
)

# Optional second backup destination OFF Google Drive (external disk or another
# cloud mount). Empty = disabled. Google Drive is both the backup target AND a
# primary data source, so a single account lockout takes both at once; a copy
# here breaks that single point of failure. Each verified archive is copied here,
# and if the disk is absent then, the resume agent copies the newest one when it
# next finds the disk (it also fires on every mount).
LOCAL_BACKUP_DIR="/Volumes/Extreme SSD/Exobrain backups"
# How many archives to keep at LOCAL_BACKUP_DIR (newest first). Keep-newest-N,
# not the cloud's GFS: the full GFS set is ~13 archives at ~19GB each, which
# would fill a shared external disk and take the rest of its contents with it.
# Drive holds the deep history; this target exists to survive a Google lockout.
LOCAL_BACKUP_KEEP=2

# External dependencies (outside the harness)
FITBIT_TOKEN="$HARNESS_DIR/fitbit-mcp/.google-health-token.json"  # Google Health API v4 since 2026-10-30

# Optional session-start checks for things that live outside this repo. Each
# defaults on only when its target exists on this machine, so a fresh clone does
# not WARN forever about the owner's sibling repos or devices. Export 0/1 to force.
CLAUDE_HOME_DIR="$HOME/Documents/claude-home"   # private sibling repo: Nest/Evergy pollers
if [ -z "${CHECK_CLAUDE_HOME:-}" ]; then
    [ -d "$CLAUDE_HOME_DIR" ] && CHECK_CLAUDE_HOME=1 || CHECK_CLAUDE_HOME=0
fi
# mount-reminders fires when the Plex SSD mounts; only check it where it was installed.
if [ -z "${CHECK_MOUNT_REMINDERS:-}" ]; then
    [ -f "$HOME/Library/LaunchAgents/com.exobrain.mount-reminders.plist" ] && CHECK_MOUNT_REMINDERS=1 || CHECK_MOUNT_REMINDERS=0
fi
# Energy Log note written by claude-home's energy-pull (see /electricity skill).
ENERGY_LOG="$VAULT_DIR/Areas/Money & Finances/Energy Log.md"
ENERGY_STALE_DAYS=2

# Ensure HOME is set (launchd doesn't set it)
export HOME="${HOME:-$(dscl . -read /Users/$(whoami) NFSHomeDirectory | awk '{print $2}')}"

# Claude CLI (npm global or local bin -- whichever is found)
export PATH="/usr/local/bin:/opt/homebrew/bin:$HOME/.npm-global/bin:$HOME/.local/bin:$PATH"
