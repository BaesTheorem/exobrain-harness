#!/bin/bash
# The background tick of the MIST Console launchd dashboard. Two steps:
#
#   1. bin/launchd-history ingest   copy new job runs out of launchd's log
#                                   before the log rotates them away (the log
#                                   holds approximately 9 hours of activity)
#   2. bin/discord-dm --flush       send the DMs that quiet hours held, as one
#                                   digest, when quiet hours are over
#
# A missed run costs nothing: each step picks up from its own state (the
# high-water mark in the run store, the held queue on disk), and each step is
# safe to repeat. A step that cannot finish (no network for the digest) logs
# one line and the next tick does it. The script always exits 0.
#
# The body sits in braces so that bash reads all of it before it runs any of
# it. An edit to this file while a tick runs then cannot change that tick.
{
set -u
HARNESS="$(cd "$(dirname "$0")/.." && pwd)"
PY=/usr/bin/python3
stamp() { date '+%Y-%m-%d %H:%M:%S'; }

"$PY" "$HARNESS/bin/launchd-history" ingest --quiet || echo "$(stamp) launchd-history ingest failed (exit $?)"
"$PY" "$HARNESS/bin/discord-dm" --flush || echo "$(stamp) held Discord digest not sent, the queue is kept for the next tick"
exit 0
}
