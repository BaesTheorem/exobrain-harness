#!/bin/bash
# Keeps the Claude Code CLI current so the MIST Console's model picker (which
# discovers models by grepping the claude binary) surfaces new releases on its
# own. The Console never hardcodes model cards; a stale CLI is the only reason a
# new model would fail to appear. See project_mist_console_model_discovery memory.
#
# Uses the native `claude update`, whichever install method is in play.
# Notifies Alex only when the version actually changes (a new model may now be
# selectable after a Console reload). Runs daily via com.exobrain.claude-cli-update.

set -uo pipefail

# launchd hands us a minimal PATH, so `claude update` cannot find node/npm and
# aborts with "npm global folder isn't writable". Pin the real locations:
# node/npm live in Homebrew, claude in either ~/.local/bin (native installer)
# or the npm-global prefix (global npm install).
export PATH="/opt/homebrew/bin:$HOME/.local/bin:$HOME/.npm-global/bin:/usr/bin:/bin:/usr/sbin:/sbin"

# Resolve rather than pin. On 2026-08-15 the 2.1.233 update migrated the install
# from the npm prefix to the native ~/.local/bin location and deleted the old
# binary, which broke every caller that had the npm path baked in.
# Run the update through the INSTALLER'S OWN binary, not through whatever
# `claude` resolves to. Since 2026-08-31 `claude` points at the stable copy at
# ~/.local/share/claude/stable/claude (see maintenance/claude-stable-path.sh --
# it is what keeps Full Disk Access from dying every release), and the native
# updater reasons about its own install location. Handing it a copy outside the
# versions tree is asking for a refusal, so aim it at the real thing and let the
# WatchPaths job refresh the stable copy afterward.
newest_versioned() {
  local dir="$HOME/.local/share/claude/versions" newest
  newest=$(ls "$dir" 2>/dev/null | sort -t. -k1,1n -k2,2n -k3,3n | tail -1)
  [ -n "$newest" ] && [ -x "$dir/$newest" ] && echo "$dir/$newest"
}

CLAUDE_BIN="$(newest_versioned)"
if [ -z "$CLAUDE_BIN" ]; then
  CLAUDE_BIN="$(command -v claude)"
  CLAUDE_BIN="${CLAUDE_BIN:-$HOME/.local/bin/claude}"
fi
# The harness root is wherever this script lives (it sits at the repo root).
HARNESS="$(cd "$(dirname "$0")" && pwd)"
NOTIFY="$HARNESS/mist-voice/bin/mist-notify"
LOG_DIR="$HOME/Library/Logs/exobrain"
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/claude-cli-update.log"

ts() { date '+%Y-%m-%d %H:%M:%S'; }

if [ ! -x "$CLAUDE_BIN" ]; then
  echo "$(ts) FAIL claude binary not found at $CLAUDE_BIN" >>"$LOG"
  exit 1
fi

before="$("$CLAUDE_BIN" --version 2>/dev/null | awk '{print $1}')"
echo "$(ts) checking (current $before)" >>"$LOG"

# Native updater. Falls back to npm if the native path errors out.
if ! "$CLAUDE_BIN" update >>"$LOG" 2>&1; then
  echo "$(ts) native update failed, trying npm" >>"$LOG"
  npm update -g @anthropic-ai/claude-code >>"$LOG" 2>&1
fi

# Refresh the stable path before re-resolving. The WatchPaths job
# (com.exobrain.claude-stable-path) normally beats us to it, but it sleeps 5s to
# let the installer finish, and running it here directly closes the race so the
# version we report is the version `claude` actually runs.
"$HARNESS/maintenance/claude-stable-path.sh" --now >>"$LOG" 2>&1 || true

# The native updater leaves every previous version behind in the versions tree
# (ten of them, 2.2GB, by 2026-10-08). Keep the newest two: the current one and
# one to fall back to.
VERSIONS_DIR="$HOME/.local/share/claude/versions"
if [ -d "$VERSIONS_DIR" ]; then
  ls "$VERSIONS_DIR" | grep -E '^[0-9]+\.[0-9]+\.[0-9]+$' | sort -t. -k1,1n -k2,2n -k3,3n | sed '$d' | sed '$d' | while read -r old; do
    rm -f "$VERSIONS_DIR/$old" && echo "$(ts) pruned version $old" >>"$LOG"
  done
  # Since 2.1.349 each version entry is a symlink into bundles/<ver>@<hash>/,
  # and removing the symlink leaves the ~320MB bundle behind. Drop every bundle
  # that no remaining version entry points into.
  if [ -d "$VERSIONS_DIR/bundles" ]; then
    keep=$(for v in "$VERSIONS_DIR"/*; do [ -L "$v" ] && readlink "$v"; done | sed -n 's#^bundles/\([^/]*\)/.*#\1#p')
    for b in "$VERSIONS_DIR"/bundles/*/; do
      b=$(basename "$b")
      echo "$keep" | grep -qxF "$b" && continue
      rm -rf "$VERSIONS_DIR/bundles/$b" && echo "$(ts) pruned bundle $b" >>"$LOG"
    done
  fi
fi

# Re-resolve: an update that migrates install methods moves the binary out from
# under us, so the pre-update path may no longer exist.
CLAUDE_BIN="$(command -v claude)"
CLAUDE_BIN="${CLAUDE_BIN:-$HOME/.local/bin/claude}"
after="$("$CLAUDE_BIN" --version 2>/dev/null | awk '{print $1}')"

if [ -z "$after" ]; then
  # An empty version means the CLI is gone, not that it is current. This used to
  # fall through to the "up to date ()" branch and say nothing, which is how a
  # vanished binary sat unnoticed until the Console failed on every send.
  echo "$(ts) FAIL claude unusable after update (was $before) — binary missing or moved" >>"$LOG"
  "$NOTIFY" "Claude CLI is missing after the update. The Console cannot start sessions until it is reinstalled." \
    "MIST URGENT" Basso console --urgency timeSensitive 2>/dev/null || true
  exit 1
fi

newest_ver="$(basename "$(newest_versioned)" 2>/dev/null)"
if [ -n "$newest_ver" ] && [ "$after" != "$newest_ver" ]; then
  # `claude` runs an older release than the newest one on disk: the stable-path
  # job is stuck. From 2026-12-16 to 2026-12-17 this branch did not exist, and
  # the mismatch sent "updated to 2.1.348" (a downgrade) every hour.
  # Alert once per stuck version, not once per run.
  STUCK_STATE="$LOG_DIR/claude-cli-stuck.state"
  echo "$(ts) FAIL claude runs $after but $newest_ver is installed -- see claude-stable-path.log" >>"$LOG"
  if [ "$(cat "$STUCK_STATE" 2>/dev/null)" != "$newest_ver" ]; then
    "$NOTIFY" "Claude CLI $newest_ver is installed, but claude still runs $after. The stable-path job is stuck; read claude-stable-path.log." \
      "MIST" Basso console --discord 2>/dev/null || true
    echo "$newest_ver" >"$STUCK_STATE.tmp" && mv "$STUCK_STATE.tmp" "$STUCK_STATE"
  fi
elif [ "$after" != "$before" ]; then
  echo "$(ts) UPDATED $before -> $after" >>"$LOG"
  # New models may now be discoverable. Ping Alex, clickable to the Console.
  "$NOTIFY" "Claude CLI updated to $after. Reload the Console to see any new model cards." \
    "MIST" Purr "http://localhost:5014" 2>/dev/null || true
else
  echo "$(ts) up to date ($after)" >>"$LOG"
fi
