#!/bin/bash
# Pin the Claude Code CLI to ONE path that never changes, so its TCC grants stop
# evaporating every time it auto-updates.
#
# THE PROBLEM. The `claude` binary is a bare Mach-O with no bundle, so TCC keys
# every permission it holds by PATH (identifier_type=Path in tccd's log). The
# native installer drops each release at its own versioned path:
#
#     ~/.local/share/claude/versions/2.1.250
#     ~/.local/share/claude/versions/2.1.251   <- new path = new TCC identity
#
# The CLI updates roughly daily, so roughly daily every grant it holds is
# addressed to a path nothing runs from any more. Full Disk Access is the one
# that hurts: it lives in the SYSTEM database, which is SIP-protected, so no
# script can carry it -- only Alex, by hand, in System Settings, every release.
# Miss a day and the "would like to access data from other apps" dialog starts
# firing, once per app-data directory any routine touches. (2026-08-31: eleven
# prompts before lunch.)
#
# THE FIX. Keep a real copy of the newest release at a path that never moves:
#
#     ~/.local/share/claude/stable/claude
#
# and point ~/.local/bin/claude (what `command -v claude` resolves, and what the
# Console, the routines, and the autoupdater all follow) at that copy. Grant Full
# Disk Access to the stable path ONCE and it holds forever, because TCC
# re-evaluates the grant's stored code requirement against whatever binary is at
# the path, and the requirement macOS writes for this binary is
# version-independent:
#
#     identifier "com.anthropic.claude-code" and anchor apple generic
#       and certificate leaf[subject.OU] = Q6L2SF6YDW
#
# Any Anthropic-signed release satisfies it. Same argument tcc_carry_forward.py
# makes for the user-database grants; this just extends it to the one grant that
# script cannot write.
#
# A symlink would NOT work. tccd records the resolved target, so a symlink at a
# stable path still presents the versioned identity. It has to be a real file.
#
# INVARIANTS
#   - NEVER install a binary that fails `codesign --verify --strict -R` against
#     the canonical Anthropic requirement. An unverified copy inheriting Full
#     Disk Access is the whole thing this must not do.
#   - Replace by rename, never by writing in place. `mv` swaps the directory
#     entry; processes already running the old inode keep running.
#   - NEVER pin the versions directory contents by name. The filename IS the
#     version and changes every release.

set -uo pipefail

VERSIONS="$HOME/.local/share/claude/versions"
STABLE_DIR="$HOME/.local/share/claude/stable"
STABLE="$STABLE_DIR/claude"
LINK="$HOME/.local/bin/claude"
REQ='identifier "com.anthropic.claude-code" and anchor apple generic and certificate leaf[subject.OU] = Q6L2SF6YDW'
LOG="$HOME/Library/Logs/exobrain/claude-stable-path.log"

mkdir -p "$STABLE_DIR" "$(dirname "$LOG")"
ts() { date '+%Y-%m-%d %H:%M:%S'; }
say() { echo "$(ts) $*" >>"$LOG"; }

# The updater rewrites the ~/.local/bin symlink a beat after it lands the new
# binary, and WatchPaths fires on the binary. Let it finish before we repoint,
# or it clobbers us and the next run has to undo it.
[ "${1:-}" = "--now" ] || sleep 5

# Newest release on disk, by version order rather than mtime: a rollback rewrites
# mtimes but never makes an older release the current one. An empty or
# non-executable entry is an update that never finished downloading (2026-09-29:
# a 0-byte 2.1.285 failed every run), so skip it and take the next release down.
NEWEST=""
for v in $(ls "$VERSIONS" 2>/dev/null | sort -t. -k1,1nr -k2,2nr -k3,3nr); do
  if [ -s "$VERSIONS/$v" ] && [ -x "$VERSIONS/$v" ]; then
    NEWEST=$v
    break
  fi
  say "WARN skipped $v: empty or not executable (unfinished update?)"
done
if [ -z "$NEWEST" ]; then
  say "FAIL no installed version found under $VERSIONS"
  exit 1
fi
SRC="$VERSIONS/$NEWEST"
RES=$(readlink -f "$SRC")

# Since 2.1.349 (2026-12-16) each release is an app bundle:
#   versions/2.1.352 -> bundles/2.1.352@<hash>/claude.app/Contents/MacOS/claude
# The Mach-O's signature seals the bundle's Info.plist, so a bare copy of the
# executable fails `codesign --verify` ("invalid Info.plist") and every run
# refused it for 30 hours. Copy the whole bundle instead. A binary that runs
# from inside a bundle also gets its TCC identity from the bundle id
# (com.anthropic.claude-code), which already holds Full Disk Access, so the
# stable path is a belt, and the bundle id is the braces.
case "$RES" in
  */*.app/Contents/MacOS/*)
    APP="${RES%/Contents/MacOS/*}"
    STABLE_APP="$STABLE_DIR/claude.app"
    TARGET="$STABLE_APP/Contents/MacOS/${RES##*/}"
    if [ -f "$TARGET" ] && cmp -s "$RES" "$TARGET" \
       && cmp -s "$APP/Contents/Info.plist" "$STABLE_APP/Contents/Info.plist"; then
      COPIED=no
    else
      if ! codesign --verify --strict --deep -R="$REQ" "$APP" 2>>"$LOG"; then
        say "REFUSED $NEWEST bundle does not satisfy the Anthropic code requirement -- stable path left alone"
        exit 1
      fi
      TMPAPP="$STABLE_DIR/.claude.app.incoming.$$"
      rm -rf "$TMPAPP"
      ditto "$APP" "$TMPAPP" || { say "FAIL copy of $NEWEST bundle"; rm -rf "$TMPAPP"; exit 1; }
      if ! codesign --verify --strict --deep -R="$REQ" "$TMPAPP" 2>>"$LOG"; then
        say "REFUSED copy of $NEWEST bundle failed verification after write"
        rm -rf "$TMPAPP"
        exit 1
      fi
      # A directory cannot be renamed over a non-empty one, so move the old
      # bundle aside first. The gap is two renames long; running processes keep
      # their mapped inodes.
      OLDAPP="$STABLE_DIR/.claude.app.old.$$"
      [ -e "$STABLE_APP" ] && mv "$STABLE_APP" "$OLDAPP"
      mv "$TMPAPP" "$STABLE_APP"
      rm -rf "$OLDAPP"
      COPIED=yes
      say "installed $NEWEST bundle at the stable path"
    fi
    ;;
  *) TARGET="$STABLE" ;;
esac

# Bare-executable releases (before 2.1.349). Only copy when the content
# actually differs, so a no-op run does not churn a file a running CLI maps.
if [ "$TARGET" != "$STABLE" ]; then
  :
elif [ -f "$STABLE" ] && cmp -s "$SRC" "$STABLE"; then
  COPIED=no
else
  if ! codesign --verify --strict -R="$REQ" "$SRC" 2>>"$LOG"; then
    say "REFUSED $NEWEST does not satisfy the Anthropic code requirement -- stable path left alone"
    exit 1
  fi
  TMP="$STABLE_DIR/.claude.incoming.$$"
  cp "$SRC" "$TMP" || { say "FAIL copy of $NEWEST"; rm -f "$TMP"; exit 1; }
  # Verify the COPY, not just the source: a truncated write would otherwise
  # inherit the grant.
  if ! codesign --verify --strict -R="$REQ" "$TMP" 2>>"$LOG"; then
    say "REFUSED copy of $NEWEST failed verification after write"
    rm -f "$TMP"
    exit 1
  fi
  chmod 755 "$TMP"
  mv -f "$TMP" "$STABLE"
  COPIED=yes
  say "installed $NEWEST at the stable path"
fi

# Repoint whatever `claude` resolves to. Idempotent.
CURRENT_TARGET=$(readlink "$LINK" 2>/dev/null || true)
if [ "$CURRENT_TARGET" != "$TARGET" ]; then
  mkdir -p "$(dirname "$LINK")"
  ln -sfn "$TARGET" "$LINK"
  say "repointed $LINK -> $TARGET (was ${CURRENT_TARGET:-not a symlink})"
  RELINKED=yes
else
  RELINKED=no
fi

# The bare copy is dead weight (~320MB) once `claude` runs from the bundle.
if [ "$TARGET" != "$STABLE" ] && [ -f "$STABLE" ]; then
  rm -f "$STABLE" && say "removed the old bare copy at $STABLE"
fi

[ "$COPIED" = no ] && [ "$RELINKED" = no ] && say "OK stable path already current ($NEWEST)"

# Re-point the user-database grants at the stable path too, now that it is the
# live identity. Runs under its own FDA-holding interpreter, so this read is
# silent; see tcc_carry_forward.py.
# maintenance/ is wherever this script lives.
MAINT_DIR="$(cd "$(dirname "$0")" && pwd)"
CARRY="$MAINT_DIR/venv/bin/mist-tcc-python3"
[ -x "$CARRY" ] && "$CARRY" "$MAINT_DIR/tcc_carry_forward.py" --prune >>"$LOG" 2>&1

exit 0
