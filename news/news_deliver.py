"""Bring the News block to the daily note when the morning briefing could not.

The morning briefing pastes the block at its news step when the news note is
ready. Two cases leave the daily note without it: the news run was still in
progress at that moment, and the morning briefing did not run. A launchd tick
calls deliver() for those two, with no model.

INVARIANTS
- The daily note is only appended to. No byte that is in it changes.
- One block for each day: a daily note that links today's news note gets nothing.
- No daily note, no action. Templater makes that note, a script does not.
- One banner for each day at most: when this module added the block, or when
  the last slot of the routine is over and the day has no verified news note.
- The state file records a success, so a run after sleep does the work once.
"""

from __future__ import annotations

import os
import re
import subprocess
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import news_gate as ng
from news_paths import HARNESS, read_json, state_dir, vault, write_json

EARLY = (9, 30)         # until this time the morning briefing gets the first chance to place the block
GIVE_UP = (16, 0)       # the last slot of the routine is 15:10, and a run takes approximately 10 minutes
BRIEFING = "morning-briefing"
NOTIFY = HARNESS / "mist-voice" / "bin" / "mist-notify"
ROUTINE_LOG = Path.home() / "Library" / "Logs" / "mist-routines.log"

Notify = Callable[[str, str, str, str], bool]


def daily_dir() -> Path:
    return Path(os.environ.get("NEWS_DAILY_DIR") or vault() / "Daily notes")


def marker_dir() -> Path:
    return Path(os.environ.get("ROUTINE_MARKER_DIR") or Path.home() / ".mist" / "routine-markers")


def ordinal(n: int) -> str:
    if 11 <= n % 100 <= 13:
        return f"{n}th"
    suffix = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def daily_note_path(now: datetime) -> Path:
    """`dddd, MMMM Do, YYYY`: Friday, December 11th, 2026."""
    return daily_dir() / f"{now.strftime('%A, %B')} {ordinal(now.day)}, {now.year}.md"


def state_path() -> Path:
    return state_dir() / "deliver.json"


def briefing_ran(day: str) -> bool:
    try:
        return (marker_dir() / f"{BRIEFING}.lastrun").read_text(encoding="utf-8").strip() == day
    except OSError:
        return False


def briefing_running() -> bool:
    lock = marker_dir() / f"{BRIEFING}.lock"
    try:
        return lock.exists() and (time.time() - lock.stat().st_mtime) < 3600
    except OSError:
        return False


def plain(line: str) -> str:
    """A summary line as banner text: no source link at its end, no wikilink, no bold marks."""
    t = re.sub(r"\[\[[^\]]*\]\]", "", line).rstrip()
    while True:
        cut = re.sub(r"\s*\[[^\]]*\]\([^)\s]*\)\s*$", "", t)
        if cut == t:
            break
        t = cut
    t = re.sub(r"\[([^\]]*)\]\([^)\s]*\)", r"\1", t)       # a linked phrase inside the sentence keeps its words
    return re.sub(r"\s+", " ", t.replace("**", "")).strip(" -")


def send_banner(message: str, title: str, link: str, context: str) -> bool:
    """One banner and one Discord DM. False when the notifier is absent or NEWS_OFFLINE is set (tests)."""
    if os.environ.get("NEWS_OFFLINE") == "1" or not NOTIFY.exists():
        return False
    try:
        r = subprocess.run([str(NOTIFY), message, title, "Purr", link, "--discord", "--group", "news",
                            "--context", context[:3800]], check=False, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0


def deliver(now: datetime | None = None, notify: Notify = send_banner) -> tuple[str, str]:
    """(result, detail). result: delivered | present | done | wait | no-daily | alerted."""
    now = now or datetime.now()
    day = now.strftime("%Y-%m-%d")
    clock = (now.hour, now.minute)
    st = read_json(state_path(), {}) or {}
    if st.get("day") == day and st.get("result") in ("delivered", "present"):
        return "done", f"the daily note of {day} has its News block ({st['result']} at {st.get('at', '?')})"

    state, detail = ng.status(day, now)
    if state != "FRESH":
        if clock >= GIVE_UP and state != "RUNNING" and st.get("alerted") != day:
            notify(f"No news briefing today. The routine left no verified note (state {state}), and its last slot is over.",
                   "News briefing missing", str(ROUTINE_LOG), f"news-gate status: {state}: {detail}")
            write_json(state_path(), {**st, "alerted": day})
            return "alerted", f"no verified news note at {now:%H:%M} ({state})"
        return "wait", f"the news note is {state}"
    block = ng.summary_block(day)
    if not block:
        return "wait", "the news note has no summary lines"

    daily = daily_note_path(now)
    try:
        text = daily.read_text(encoding="utf-8")
    except OSError:
        return "no-daily", f"{daily.name} does not exist yet"
    if f"[[News Briefings/{day}" in text:
        write_json(state_path(), {**st, "day": day, "result": "present", "at": f"{now:%H:%M}"})
        return "present", "the morning briefing placed the block"
    if briefing_running():
        return "wait", "the morning briefing is at work"
    if not briefing_ran(day) and clock < EARLY:
        return "wait", f"the morning briefing gets the first chance until {EARLY[0]:02d}:{EARLY[1]:02d}"

    # One write call in append mode: Obsidian can hold the note open, and an append changes no byte that it has.
    with daily.open("a", encoding="utf-8") as f:
        f.write(("" if text.endswith("\n") or not text else "\n") + block + "\n")
    write_json(state_path(), {**st, "day": day, "result": "delivered", "at": f"{now:%H:%M}"})
    lines = block.splitlines()
    first = plain(lines[2]) if len(lines) > 2 else ""
    link = f"obsidian://open?vault={quote(vault().name)}&file={quote(f'News Briefings/{day}')}"
    notify(f"News briefing ready. {first}", "News", link, block)
    return "delivered", f"the block was added to the end of {daily.name}"
