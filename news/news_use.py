"""The use counter: which parts of the news briefing does the reader open?

The audit of 2026-12-11 looked for any sign that the briefing was used and
found almost none: 0 of 86 briefings had a cited link opened in Chrome within
3 days (the control, links in daily notes, was 15 of 91). One audit is a
snapshot. This module makes the same measurement each night, for each section,
so the length of a section can follow use and not a guess.

The signal: a visit in Chrome's history (this Mac, and the phone through
Chrome sync) to a URL that a briefing cites, within 72 hours of that briefing.
Limits, stated so that nobody reads more into the number than it holds:

- A story that the reader reads in the note, with no click, leaves no trace.
- A visit to a cited URL can come from another path than the note.
- Safari and in-app browsers are not counted.

Standard library only: the nightly job runs on the system Python.

Privacy: the output holds browsing history. It lives in the state folder
(~/Library/Application Support/exobrain/news/), never in a repository, and the
report prints counts, not URLs.

INVARIANTS
- Chrome's History file is copied, and the copy is read. The live file is never opened for writing.
- A run recomputes the last WINDOW_DAYS in full and replaces those rows, so a second run, or a run after a gap, gives the same file.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

import news_note as nn
from news_paths import note_path, read_json, read_jsonl, state_dir, write_atomic, write_json

CHROME_HISTORY = Path.home() / "Library/Application Support/Google/Chrome/Default/History"
WINDOW_DAYS = 14
VISIT_HOURS = 72
CHROME_EPOCH = datetime(1601, 1, 1, tzinfo=timezone.utc)
SECTION_ORDER = ["summary", "top", "orbit", "washington", "kc", "blind", "markets", "epistemic", "head"]


def history_path() -> Path:
    return Path(os.environ.get("NEWS_CHROME_HISTORY") or CHROME_HISTORY)


def use_path() -> Path:
    return state_dir() / "use.jsonl"


def state_path() -> Path:
    return state_dir() / "use-state.json"


def norm(url: str) -> str:
    """host + path, with no scheme, no www, no query: the key that a visit and a citation share."""
    p = urlparse(url)
    h = re.sub(r"^(www|m|amp)\.", "", p.netloc.lower())
    return h + p.path.rstrip("/")


def deep(key: str) -> bool:
    """False for a home page: a visit to a home page says nothing about one story."""
    return "/" in key and len(key.split("/", 1)[1]) > 3


def read_visits(since: datetime) -> dict[str, list[tuple[datetime, bool]]] | None:
    """url key -> [(local time, synced from another device)]. None when the history cannot be read."""
    src = history_path()
    if not src.exists():
        return None
    tmp_dir = tempfile.mkdtemp(prefix="news-use-")
    copy = Path(tmp_dir) / "History"
    try:
        shutil.copy2(src, copy)
        db = sqlite3.connect(f"file:{copy}?mode=ro&immutable=1", uri=True)
        cols = [r[1] for r in db.execute("PRAGMA table_info(visits)")]
        synced_col = "coalesce(v.originator_cache_guid, '')" if "originator_cache_guid" in cols else "''"
        floor = int((since.astimezone(timezone.utc) - CHROME_EPOCH).total_seconds() * 1_000_000)
        rows = db.execute(f"SELECT u.url, v.visit_time, {synced_col} FROM visits v JOIN urls u ON u.id = v.url "  # noqa: S608 - fixed column name
                          "WHERE v.visit_time >= ?", (floor,)).fetchall()
        db.close()
    except (OSError, sqlite3.Error):
        return None
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    out: dict[str, list[tuple[datetime, bool]]] = {}
    for url, t, guid in rows:
        when = (CHROME_EPOCH + timedelta(microseconds=t)).astimezone()
        out.setdefault(norm(url), []).append((when.replace(tzinfo=None), bool(guid)))
    return out


def cited(day: str) -> tuple[dict[str, str], int, datetime | None]:
    """(url key -> section, words, time the note was written) for one briefing. Empty when there is no note."""
    path = note_path(day)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
        written = datetime.fromtimestamp(path.stat().st_mtime)
    except OSError:
        return {}, 0, None
    out: dict[str, str] = {}
    for _, text in nn.fm_list(lines, "summary"):
        for u in nn.all_urls(text):
            if deep(norm(u)):
                out[norm(u)] = "summary"
    secs = nn.sections(lines)
    _, fm_end = nn.split_frontmatter(lines)
    for i in range(fm_end, len(lines)):
        if lines[i].lstrip().lower().startswith("*verification:"):
            continue
        for u in nn.all_urls(lines[i]):
            key = norm(u)
            if deep(key):
                out.setdefault(key, nn.section_of(secs, i))
    return out, nn.body_words(lines), written


def measure(day: str, visits: dict[str, list[tuple[datetime, bool]]]) -> dict | None:
    links, words, written = cited(day)
    if not links or written is None:
        return None
    start = datetime.strptime(day, "%Y-%m-%d")
    end = start + timedelta(hours=24 + VISIT_HOURS)
    by: dict[str, dict[str, int]] = {}
    hits = []
    for key, sec in links.items():
        row = by.setdefault(sec, {"cited": 0, "visited": 0})
        row["cited"] += 1
        seen = [(t, synced) for t, synced in visits.get(key, []) if start <= t <= end]
        if seen:
            row["visited"] += 1
            first = min(seen)
            hits.append({"url": key, "section": sec, "when": first[0].isoformat(timespec="minutes"), "synced": first[1], "visits": len(seen)})
    return {"day": day, "collected": datetime.now().isoformat(timespec="seconds"), "words": words, "cited": len(links),
            "visited": len(hits), "by_section": by, "hits": hits, "complete": datetime.now() >= end}


def collect(days: int = WINDOW_DAYS, now: datetime | None = None) -> tuple[str, int]:
    """Measure the last `days` briefings and replace their rows. Returns (state, rows written)."""
    now = now or datetime.now()
    visits = read_visits(now - timedelta(days=days + 5))
    if visits is None:
        return "no-history", 0
    fresh: dict[str, dict] = {}
    for n in range(days + 1):
        day = (now - timedelta(days=n)).strftime("%Y-%m-%d")
        row = measure(day, visits)
        if row:
            fresh[day] = row
    keep = [r for r in read_jsonl(use_path()) if r.get("day") not in fresh]
    rows = sorted(keep + list(fresh.values()), key=lambda r: r["day"])
    write_atomic(use_path(), "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    st = read_json(state_path(), {})
    st["last_success"] = now.isoformat(timespec="seconds")
    write_json(state_path(), st)
    return "ok", len(fresh)


def report(days: int = 21, since: str | None = None) -> str:
    rows = [r for r in read_jsonl(use_path()) if r.get("day")]
    if since:
        rows = [r for r in rows if r["day"] >= since]
    rows = rows[-days:]
    if not rows:
        return "No use data yet. Run: news-use collect"
    total: dict[str, dict[str, int]] = {}
    days_hit: dict[str, int] = {}
    for r in rows:
        for sec, v in r["by_section"].items():
            t = total.setdefault(sec, {"cited": 0, "visited": 0})
            t["cited"] += v["cited"]
            t["visited"] += v["visited"]
            if v["visited"]:
                days_hit[sec] = days_hit.get(sec, 0) + 1
    n = len(rows)
    any_day = sum(1 for r in rows if r["visited"])
    synced = sum(1 for r in rows for h in r["hits"] if h.get("synced"))
    out = [f"News briefing use, {rows[0]['day']} to {rows[-1]['day']} ({n} briefings).",
           f"Briefings with 1 or more cited link opened in Chrome within {VISIT_HOURS} h: {any_day} of {n}.",
           f"Links opened: {sum(r['visited'] for r in rows)} of {sum(r['cited'] for r in rows)} cited ({synced} from another device through Chrome sync).",
           f"Median length: {sorted(r['words'] for r in rows)[n // 2]} words.", "",
           "section      links cited   opened   briefings with an open"]
    for sec in SECTION_ORDER + sorted(set(total) - set(SECTION_ORDER)):
        if sec in total:
            t = total[sec]
            out.append(f"{sec:<12} {t['cited']:>11}   {t['visited']:>6}   {days_hit.get(sec, 0):>3} of {n}")
    out += ["", "Limits: reading in the note with no click leaves no trace; Safari and in-app browsers are not counted."]
    return "\n".join(out)


def due_notice(min_days: int = 21, now: datetime | None = None) -> str | None:
    """The report text, once, when `min_days` complete briefings exist after the reshape date. None when not due."""
    now = now or datetime.now()
    st = read_json(state_path(), {})
    start = st.get("reshape_date")
    if not start or st.get("notified"):
        return None
    rows = [r for r in read_jsonl(use_path()) if r.get("day", "") >= start and r.get("complete")]
    if len(rows) < min_days:
        return None
    return report(days=len(rows), since=start)


def mark_notified() -> None:
    st = read_json(state_path(), {})
    st["notified"] = datetime.now().isoformat(timespec="seconds")
    write_json(state_path(), st)


def set_reshape(day: str) -> None:
    st = read_json(state_path(), {})
    st["reshape_date"] = day
    st.pop("notified", None)
    write_json(state_path(), st)
