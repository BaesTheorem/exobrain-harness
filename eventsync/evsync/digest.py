"""One notification for a run that did something.

INVARIANTS:
- One banner and one Discord message for each run, never one for each event.
- The lines name an event by its title and time. No text that a platform returned goes in
  unread, because a platform's text is written by other people.
"""

from __future__ import annotations

import subprocess

from evsync.config import HARNESS

NOTIFY = HARNESS / "mist-voice" / "bin" / "mist-notify"
CALENDAR_PAGE = "https://luma.com/kansascityeffectivealtruism"
SHOWN = 8


def compose(lines: list[str]) -> str:
    shown = lines[:SHOWN]
    if len(lines) > SHOWN:
        shown.append(f"and {len(lines) - SHOWN} more (see `eventsync status`)")
    return "\n".join(shown)


def send(lines: list[str], dry_run: bool = False) -> int:
    cmd = [str(NOTIFY), compose(lines), "Event sync", "Purr", CALENDAR_PAGE, "--discord",
           "--group", "eventsync", "--context", "\n".join(lines)[-3800:]]
    if dry_run:
        cmd.append("--dry-run")
    return subprocess.run(cmd, check=False).returncode
