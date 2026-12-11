"""The lean labels of outlets.json, tested against the AllSides page that each label cites.

allsides.com answers 403 to a script. That wall stays. The Internet Archive has a copy of each rating
page, and this module reads the copy. `read_rating` finds the rating in one page. `check` compares each
label of outlets.json with its page. `remind` says when the last full check is too old.

The build of the table on 2026-12-11 met three errors, and each one is a verdict here: a page of a
different publication with almost the same name (`other-outlet`), the page of an opinion section
(`opinion-page`), and a rating that changed after the copy that the table cites (`changed`).

INVARIANTS
- A rating comes from the header of a rating page, from its badge, from its "AllSides Media Bias
  Rating" line, or from its confidence sentence ("AllSides has high confidence in our Lean Right rating
  for National Review (News)"). The page data is read only when those four places are empty. Text about
  the history of a rating never sets a rating.
- `check` changes no label. It writes one key, `meta.lean_checked`, and only after a full pass in which
  each label agrees with its page. A label changes by hand, after a look at the page.
- NEWS_OFFLINE=1 stops each network call and each banner.
"""

from __future__ import annotations

import gzip
import html
import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Callable

import news_net as net
from news_paths import API_UA, OUTLETS_FILE, read_json, state_dir, write_atomic, write_json

RATING = r"(Lean Left|Lean Right|Left|Right|Center|Mixed)"
HEADER = re.compile(r"\b" + RATING + r"\s+What does this mean\?")
BADGE = re.compile(r'alt="' + RATING + r' bias"[^>]*>\s*<a class="see-details"')
MARK = re.compile(r"AllSides Media Bias Rating(?:™)?:?\s*" + RATING + r"\b")
CONFIDENCE = re.compile(r"confidence in our " + RATING + r" rating for ([^.]{1,70})\.")
DATA = re.compile(r"AllSides Media Bias Rating: " + RATING + r'"')
TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.S)
TITLE_TAIL = re.compile(r"\s*Media Bias( Rating)?\s*\|\s*AllSides\s*$")

PAGE = "https://web.archive.org/web/{stamp}id_/https://www.allsides.com/news-source/{slug}"
AVAILABLE = "https://archive.org/wayback/available?url=allsides.com/news-source/{slug}&timestamp={stamp}"
TRIES = 3
CHECK_EVERY_DAYS = 180
REMIND_EVERY_DAYS = 30
GOOD = ("agree",)

Get = Callable[[str], tuple[int, str]]
Find = Callable[[str, str], str]
Notify = Callable[[str, str, str, str], bool]


@dataclass
class Reading:
    """What one rating page shows."""

    rating: str = ""                                        # "" = the page shows no rating
    name: str = ""                                          # the outlet that the page names
    places: dict[str, str] = field(default_factory=dict)    # header | badge | mark | confidence | data -> rating
    conflict: bool = False                                  # the places do not agree


@dataclass
class Row:
    """One label of the table and what its page shows."""

    outlet: str
    label: str
    slug: str
    stamp: str = ""        # the copy that was read
    rating: str = ""
    name: str = ""
    verdict: str = ""      # agree | differs | changed | no-rating | conflict | other-outlet | opinion-page | no-answer
    remark: str = ""


def page_text(raw: str) -> str:
    body = re.sub(r"<(script|style)\b.*?</\1>", " ", raw, flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", body))).strip()


def read_rating(raw: str) -> Reading:
    """The rating of one AllSides page. Three layouts are known (2024, 2025 and 2026)."""
    text = page_text(raw)
    r = Reading()
    for place, pattern, source in (("header", HEADER, text), ("badge", BADGE, raw), ("mark", MARK, text)):
        m = pattern.search(source)
        if m:
            r.places[place] = m.group(1)
    conf = CONFIDENCE.search(text)
    if conf:
        r.places["confidence"] = conf.group(1)
        r.name = conf.group(2).strip()
    if not r.places:
        # The 2025 layout drew the header in the browser. Its first HTML has a "Not Rated" image there,
        # and the rating is in the page data.
        m = DATA.search(html.unescape(raw))
        if m:
            r.places["data"] = m.group(1)
    if not r.name:
        t = TITLE.search(raw)
        r.name = TITLE_TAIL.sub("", html.unescape(t.group(1)).strip()) if t else ""
    seen = set(r.places.values())
    r.conflict = len(seen) > 1
    r.rating = seen.pop() if len(seen) == 1 else ""
    return r


def _words(name: str) -> frozenset[str]:
    plain = re.sub(r"\([^)]*\)", " ", name.lower())          # "(News)", "(Online)", "(UK)"
    return frozenset(w for w in re.findall(r"[a-z0-9]+", plain) if w not in ("the", "digital"))


def same_outlet(outlet: dict, page_name: str) -> bool:
    """True when the page names this outlet, by its name or by one of its aliases.

    The words must be equal. "The Register" is not "Clarksdale Press Register", and that page was in the
    first build of the table.
    """
    page = _words(page_name)
    return bool(page) and any(_words(n) == page for n in [outlet.get("name", ""), *outlet.get("aliases", [])])


def slug_of(source: str) -> str:
    return source.rstrip("/").rsplit("/", 1)[-1]


def get(url: str, timeout: float = 45.0) -> tuple[int, str]:
    """(status, text). Status 0 = no answer, and the text is the reason. The archive stores some copies as gzip."""
    if net.offline():
        return 0, "offline"
    reason = "no answer"
    for attempt in range(TRIES):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": API_UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read(8_000_000)
                if body[:2] == b"\x1f\x8b":
                    body = gzip.decompress(body)
                return r.status, body.decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code in (404, 410):
                return e.code, ""
            reason = f"HTTP {e.code}"
        except Exception as e:  # noqa: BLE001 - each network failure is one outcome here: no answer
            reason = f"{type(e).__name__}: {e}"[:120]
        if attempt < TRIES - 1:
            time.sleep(5 + 6 * attempt)
    return 0, reason


def newest_stamp(slug: str, day: str) -> str:
    """The time stamp of the newest archived copy of a rating page, or "".

    One call can say "no copy" for a page that has copies (the Forbes page did), so the answer "no copy"
    counts only after TRIES calls.
    """
    url = AVAILABLE.format(slug=slug, stamp=day.replace("-", ""))
    for attempt in range(TRIES):
        status, text = get(url, 40)
        if status == 0:
            return ""
        try:
            snap = (json.loads(text).get("archived_snapshots") or {}).get("closest") or {}
        except (ValueError, AttributeError):
            snap = {}
        if snap.get("status") == "200" and snap.get("timestamp"):
            return str(snap["timestamp"])
        if attempt < TRIES - 1:
            time.sleep(4)
    return ""


def check_one(outlet: dict, newest: bool = False, day: str | None = None, fetch: Get = get, find: Find = newest_stamp) -> Row:
    slug = slug_of(outlet["lean_source"])
    cited = re.sub(r"\D", "", str(outlet.get("lean_snapshot", "")))
    row = Row(outlet["name"], outlet["lean"], slug, stamp=cited)
    newer = False
    if newest:
        found = find(slug, day or date.today().isoformat())
        if found and found[:8] > cited[:8]:
            row.stamp, newer = found, True
    status, raw = fetch(PAGE.format(stamp=row.stamp, slug=slug))
    if status != 200:
        row.verdict, row.remark = "no-answer", (raw or f"HTTP {status}")[:120]
        return row
    reading = read_rating(raw)
    row.rating, row.name = reading.rating, reading.name
    if reading.conflict:
        row.verdict = "conflict"
        row.remark = ", ".join(f"{k}: {v}" for k, v in reading.places.items())
    elif not reading.rating:
        row.verdict, row.remark = "no-rating", "the page shows no rating in a known place"
    elif not same_outlet(outlet, reading.name):
        row.verdict, row.remark = "other-outlet", f'the page is for "{reading.name}". Add an alias when it is the same outlet.'
    elif "(opinion)" in reading.name.lower() and not outlet.get("lean_note"):
        row.verdict, row.remark = "opinion-page", "the page rates the opinion section, and the entry has no lean_note"
    elif reading.rating != outlet["lean"]:
        row.verdict = "changed" if newer else "differs"
        row.remark = f'the page says "{reading.rating}"' + (f" in the copy of {row.stamp[:8]}" if newer else "")
    else:
        row.verdict = "agree"
    return row


def check(newest: bool = False, only: str | None = None, day: str | None = None, fetch: Get = get,
          find: Find = newest_stamp, pause: float = 1.5, progress: Callable[[Row], None] | None = None) -> list[Row]:
    """One Row for each outlet that has a label with a source. Writes `meta.lean_checked` after a full clean pass."""
    data = read_json(OUTLETS_FILE, {"meta": {}, "outlets": []})
    day = day or date.today().isoformat()
    rows: list[Row] = []
    for outlet in data["outlets"]:
        if not outlet.get("lean_source") or (only and only.lower() not in outlet["name"].lower()):
            continue
        row = check_one(outlet, newest, day, fetch, find)
        rows.append(row)
        if progress:
            progress(row)
        if pause and not net.offline():
            time.sleep(pause)
    if rows and not only and all(r.verdict in GOOD for r in rows):
        data["meta"]["lean_checked"] = day
        write_atomic(OUTLETS_FILE, json.dumps(data, indent=1, ensure_ascii=False) + "\n")
    return rows


def render(rows: list[Row]) -> str:
    out = [f"{r.verdict.upper():<13} {r.outlet}: label \"{r.label}\". {r.remark} ({r.slug}, copy of {r.stamp[:8] or '?'})"
           for r in rows if r.verdict not in GOOD]
    good = sum(1 for r in rows if r.verdict in GOOD)
    unread = sum(1 for r in rows if r.verdict == "no-answer")
    out.append(f"{len(rows)} labels read: {good} agree with the page, {len(rows) - good - unread} to read by hand, {unread} with no answer.")
    return "\n".join(out)


def remind(now: datetime | None = None, notify: Notify | None = None) -> tuple[str, str]:
    """(result, detail). result: fresh | reminded | waiting | no-date. One banner when the last check is too old."""
    now = now or datetime.now()
    meta = (read_json(OUTLETS_FILE, {}) or {}).get("meta", {})
    try:
        checked = date.fromisoformat(str(meta.get("lean_checked", "")))
    except ValueError:
        return "no-date", "outlets.json has no lean_checked date: run `news-lean check`"
    age = (now.date() - checked).days
    if age <= CHECK_EVERY_DAYS:
        return "fresh", f"the lean labels were checked {age} days ago"
    state_file = state_dir() / "lean.json"
    st = read_json(state_file, {}) or {}
    try:
        last = date.fromisoformat(str(st.get("reminded", "")))
    except ValueError:
        last = None
    if last and (now.date() - last).days < REMIND_EVERY_DAYS:
        return "waiting", f"the lean labels are {age} days old, and a banner went out on {last}"
    message = (f"The lean labels of the news briefing were last checked {age} days ago ({checked}). "
               "Run news/bin/news-lean check --newest and correct each label that changed.")
    if notify and notify(message, "News lean table", str(OUTLETS_FILE), "news/README.md, section 'The lean table'"):
        write_json(state_file, {**st, "reminded": now.date().isoformat()})
        return "reminded", message
    return "waiting", f"the lean labels are {age} days old, and the banner did not go out"
