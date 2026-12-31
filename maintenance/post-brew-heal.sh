#!/bin/bash
# Post-Homebrew self-heal: runs automatically (WatchPaths on /opt/homebrew/Cellar)
# whenever brew installs, upgrades, or removes anything, plus a daily backstop.
#
# Why this exists (2026-08-25): an unattended 2:30 AM `brew upgrade` bumped
# python@3.12/3.14, node, ffmpeg and llvm, and took down six launchd jobs three
# different ways:
#   1. dyld: venv-copied python stubs hard-reference the *versioned* Cellar
#      framework path, which brew deletes on every patch bump (imessage-sync,
#      tcc-carry-forward).
#   2. launchd LWCR: jobs whose Program is a brew binary fail EX_CONFIG /
#      OS_REASON_CODESIGNING after the binary is replaced, until re-bootstrapped
#      (bounty-hunter, awair, asp-baton, comp-hunter, heilung, nest-nightlog).
#   3. plain crash during the swap (5etools under new node) -- self-recovers,
#      but we verify.
# Playwright's chromium cache also vanishes when its package bumps revisions.
#
# All output to the log; a notification fires only when something was healed or
# stays broken. Safe to run any time; every step is idempotent.
set -uo pipefail
LOG="$HOME/Library/Logs/exobrain/post-brew-heal.log"
HARNESS="$(cd "$(dirname "$0")/.." && pwd)"
NOTIFY="$HARNESS/mist-voice/bin/mist-notify"
exec >>"$LOG" 2>&1
echo "=== $(date '+%Y-%m-%d %H:%M:%S') post-brew-heal ==="

# Brew runs touch the Cellar many times; settle before acting.
sleep 60
healed=(); broken=()

# -- 1. TCC python stubs (dyld class) --------------------------------------
out=$("$HARNESS/maintenance/bin/heal-python-stubs.sh" 2>&1); rc=$?
echo "$out"
if echo "$out" | grep -q "^healed"; then healed+=("python stubs relinked"); fi
# rc=2 is not a dyld break. A rebuilt stub has a new ad-hoc cdhash, so its TCC
# row no longer matches and only a human can re-add it in System Settings.
# Keep it distinct so the notification can say what to actually do.
if [ "$rc" -eq 2 ] || echo "$out" | grep -q "TCC_REGRANT_NEEDED"; then
  tcc_regrant=$(echo "$out" | sed -n 's/^TCC_REGRANT_NEEDED: //p')
  broken+=("TCC grant stale for ${tcc_regrant:-the FDA stubs}")
elif [ "$rc" -ne 0 ] || echo "$out" | grep -q "STILL BROKEN"; then
  broken+=("python stub heal failed")
fi

# -- 2. launchd jobs stuck on a replaced binary (LWCR class) ---------------
UID_N=$(id -u)
for p in "$HOME"/Library/LaunchAgents/com.exobrain.*.plist "$HOME"/Library/LaunchAgents/com.mist.*.plist; do
  [ -f "$p" ] || continue
  label=$(basename "$p" .plist)
  info=$(launchctl print "gui/$UID_N/$label" 2>/dev/null) || continue   # not loaded = not ours to decide
  if echo "$info" | grep -qE "last exit code = 78|OS_REASON_CODESIGNING|OS_REASON_DYLD"; then
    # Record the line that matched. Without it there is no way to tell a brew
    # break from a job that failed for its own reason (a run at login after a
    # reboot looked like this for weeks, see nest-nightlog on 2026-10-09).
    why=$(echo "$info" | grep -E "last exit code = 78|OS_REASON_CODESIGNING|OS_REASON_DYLD" | head -1 | sed 's/^[[:space:]]*//')
    echo "re-bootstrapping $label ($why)"
    launchctl bootout "gui/$UID_N/$label" 2>/dev/null
    # bootout returns before launchd finishes tearing the service down; an
    # immediate bootstrap can race it and fail (took claude-bot down for 9h on
    # 2026-08-27). Retry with a settle delay before declaring it broken.
    ok=0
    for attempt in 1 2 3; do
      sleep $((attempt * 2))
      if launchctl bootstrap "gui/$UID_N" "$p" 2>/dev/null; then ok=1; break; fi
      echo "  bootstrap attempt $attempt failed for $label; retrying"
    done
    if [ "$ok" -eq 1 ]; then
      healed+=("$label re-bootstrapped")
    else
      broken+=("$label failed to bootstrap")
    fi
  fi
done

# -- 3. venv canary (report-only: rebuilding project venvs is a human call) -
while IFS= read -r py; do
  [ -x "$py" ] || continue
  if ! "$py" -c 'import sys' >/dev/null 2>&1; then
    echo "BROKEN venv: $py"
    broken+=("venv dead: ${py/#$HOME/~}")
  fi
done <<VENVS
$HOME/Documents/Exobrain harness/imessage/.venv/bin/mist-imessage-python3
$HOME/Documents/Exobrain harness/maintenance/venv/bin/mist-tcc-python3
$HOME/Documents/Exobrain harness/fantasy/venv/bin/mist-fantasy-python3
$HOME/Documents/Exobrain harness/mist-voice/.venv/bin/python
$HOME/Documents/Exobrain harness/claude-bot/.venv/bin/python
$HOME/Documents/claude-home/.venv/bin/python
$HOME/Documents/claude-home/integrations/nest/.venv/bin/python
$HOME/Documents/envelope-budget/.venv/bin/python
$HOME/Documents/petkit-loki/.venv/bin/python
$HOME/Documents/mist-console/.venv/bin/python
$HOME/Documents/inbox-by-gmail-clone/.venv-server/bin/python
$HOME/Documents/video-downloader/.venv/bin/python
VENVS

# -- 4. headline interpreters + playwright browser cache -------------------
# A new default python formula takes over the unversioned python3 link (3.15 via
# yt-dlp, 2026-10-23); put it back on the Python the harness packages live in.
if out=$("$HARNESS/maintenance/bin/pin-python3-default" 2>&1); then
  [ -n "$out" ] && echo "$out" && healed+=("$out")
else
  echo "$out"; broken+=("python3 default: $out")
fi
/opt/homebrew/bin/python3 -c 'import sys' 2>/dev/null || broken+=("brew python3 broken")
/opt/homebrew/bin/node -e 1 2>/dev/null || broken+=("brew node broken")

# -- 4a. running jobs on a deleted Cellar version --------------------------
# A job that was running during the upgrade keeps the old interpreter mapped
# after brew deletes it, and fails later (plex-reencode EPERM, 2026-12-09).
# Runs after the python3 pin so a restarted job starts on the pinned Python.
# A held job is a deferral: restart-stale-jobs restarts it on the first run
# that finds it idle. It alerts only after HELD_MAX_SECS on the deleted
# version (2026-12-10: the same "held" banner fired at each 10-minute run
# while a scene and a duel were live).
HELD_STATE="$HOME/.local/state/exobrain/brew-heal-held.tsv"
HELD_MAX_SECS=$((24 * 3600))
mkdir -p "$(dirname "$HELD_STATE")"
touch "$HELD_STATE"
now=$(date +%s); held_new=""
while IFS= read -r line; do
  [ -n "$line" ] || continue
  echo "$line"
  case "$line" in
    restarted\ *) healed+=("${line}") ;;
    held\ *)
      key="${line#held }"
      since=$(awk -F'\t' -v k="$key" '$2 == k {print $1; exit}' "$HELD_STATE")
      [ -n "$since" ] || since=$now
      held_new+="${since}"$'\t'"${key}"$'\n'
      if [ $((now - since)) -ge "$HELD_MAX_SECS" ]; then
        broken+=("$key has run on a deleted brew version for over 24 h; it never went idle, so restart it by hand")
      fi ;;
    FAILED\ *)    broken+=("restart ${line#FAILED }") ;;
  esac
done < <("$HARNESS/maintenance/bin/restart-stale-jobs")
# Keep only the jobs held in this run; a restarted job drops out.
printf '%s' "$held_new" >"$HELD_STATE.tmp" && mv "$HELD_STATE.tmp" "$HELD_STATE"
if /opt/homebrew/bin/python3 - <<'PY' 2>/dev/null | grep -q MISSING
try:
    from playwright.sync_api import sync_playwright  # noqa
    import pathlib, json, re
    import playwright, os
    d=pathlib.Path(playwright.__file__).parent/"driver"/"package"/"browsers.json"
    spec=json.load(open(d))
    rev=[b["revision"] for b in spec["browsers"] if b["name"]=="chromium_headless_shell"]
    cache=pathlib.Path.home()/"Library/Caches/ms-playwright"
    if rev and not (cache/f"chromium_headless_shell-{rev[0]}").exists():
        print("MISSING")
except ModuleNotFoundError:
    pass
PY
then
  echo "playwright browser cache stale; reinstalling"
  if /opt/homebrew/bin/python3 -m playwright install chromium >/dev/null 2>&1; then
    healed+=("playwright chromium reinstalled")
  else
    broken+=("playwright browser reinstall failed")
  fi
fi

# -- 4b. procname shims (daemon names in Activity Monitor) ----------------
# A shim loads its interpreter's libpython; after a minor Python bump it falls
# back to the plain interpreter (old "Python" name) or drifts from its target.
if ! "$HARNESS/bin/procname" verify >/dev/null 2>&1; then
  if out=$("$HARNESS/bin/procname" rebuild 2>&1); then
    healed+=("procname shims rebuilt")
  else
    echo "$out"
    names=$(printf '%s\n' "$out" | sed -n 's/^FAIL \([^:]*\):.*/\1/p' | sort -u | paste -sd, -)
    broken+=("procname shims (${names:-see log}): run bin/procname verify")
  fi
fi

# -- 5. summary ------------------------------------------------------------
echo "healed: ${healed[*]:-none} | broken: ${broken[*]:-none}"
# The banner click must land somewhere that explains itself. "console" only
# raised whatever chat happened to be open, which told Alex nothing about the
# brew problem, so the default target is the log. A stable --id means a repeat
# replaces the banner in place instead of stacking another identical one.
FDA_PANE="x-apple.systempreferences:com.apple.preference.security?Privacy_DocumentsFolder"
if [ ${#broken[@]} -gt 0 ]; then
  "$NOTIFY" "After a Homebrew change: ${broken[*]}. Healed: ${healed[*]:-nothing}." \
    "Brew update broke something" "" "$LOG" \
    --subtitle "Click to open post-brew-heal.log" \
    --action "Open log=$LOG" \
    --action "Privacy settings=$FDA_PANE" \
    --action "Ask MIST to fix=console" \
    --group brew-heal --id brew-heal --urgency active 2>/dev/null
elif [ ${#healed[@]} -gt 0 ]; then
  # The 07:40 backstop also lands here with no brew change at all, so the
  # banner must not claim one.
  "$NOTIFY" "Self-heal fixed: ${healed[*]}" \
    "Launchd jobs self-healed" "" "$LOG" \
    --subtitle "Click to open post-brew-heal.log" \
    --group brew-heal --id brew-heal 2>/dev/null
fi
exit 0
