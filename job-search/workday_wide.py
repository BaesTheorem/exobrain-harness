#!/usr/bin/env python3
"""Wide Workday lane: two searches on each board of a public board list.

workday.py reads about 100 boards, all of employers that the tracker already
holds. An employer outside that set is found only when a keyword lane shows one
of its postings: in 2026-12 a remote in-lane posting on a board of 480 jobs was
open for 25 days before any lane showed it. This lane reads boards that no lane
picked. The list is the Workday board list of
github.com/Feashliaa/job-board-aggregator (a Common Crawl harvest, 6,785 boards
on 2026-12-30). That project cannot read most of the boards itself, because
Workday challenges requests from cloud addresses.

Two commands, because the poll is long and the daily scan is short:

    poll    launchd, one time each day. Reads a slice of the list, oldest read
            first, so the list turns over in CYCLE_DAYS runs. For each board:
            one search per entry in TERMS, the title filter from moreboards, a
            location test on the row, then the detail request and
            workday.gate() for each row that is left. Rows that pass go into a
            queue in the state file.
    show    the daily scan. Prints the newest SHOW_MAX queued rows that the
            tracker does not hold. It does not change the state: a row leaves
            the list when a note or a ledger row exists for it, or after
            QUEUE_DAYS.

TERMS AND CYCLE. `searchText` matches a posting that has every word of the
entry, in the title or in the description. On 2026-12-30 the tracker held 111
postings with a saved description that were applications or open candidates.
"analyst" matched 52% of them, "technical support" 77%, and one or the other
88%. An entry costs about 1.3 requests per board (the first poll: 1,255
requests for 479 boards, 36 minutes, no challenge page), so two entries on a
14-day cycle cost the same per day as one entry on a 7-day cycle. Two entries were
the better use of the requests, because the same record showed no gain from an
application to a posting that was less than a week old.

TITLE FILTER. CORE is stricter than the keep list of the keyword lanes. On a
board that no person picked, "analyst" or "administrator" alone is not enough:
the title must have an IT, security, identity or support word. On 2026-12-30
CORE kept 135 of the 153 titles that the tracker held as applications or open
candidates (88%), against 119 for the shared keep list. The first poll (479
boards) ran with the shared list: 83 rows got a detail request, and CORE takes
32 of them. Of the 51 that it leaves out, 6 passed gates 1 to 3, and none was
an IT seat (equipment and clinical application specialists, an analytics
seat, two finance and insurance compliance seats).

RECALL CHECK. A posting that this lane sees for the first time, and that is
older than runlog.LATE_DAYS, was open to every keyword lane for that long. The
poll writes one line per such posting to state/recall.jsonl, with `tracked`
true or false, and `runlog.py yield` prints the share. Only postings that pass
the title filter and gates 1 to 3 are counted. A posting counts as tracked
when the tracker holds its req id on the tenant's URL, or the same title at a
company whose name holds the tenant name or the employer name of the detail
page. A tracked posting under a different company spelling is counted as
missed, and so is a posting that a lane showed and the scan dropped with no
note and no ledger row.

EMPLOYER BLOCKLIST. A row from an employer on the blocklist (employer_block.py)
does not go into the queue and is no recall sample. The test uses the employer
name of the detail page, the tenant name and the host. show runs the test
again, for an employer that went on the list after the poll.

CHALLENGE PAGES are never worked around. CHALLENGE_STOP of them in a row, or
CHALLENGE_MAX in one run, stop the run and start a hold: no poll for HOLD_DAYS
days, and two times that after each further stop. The daily workday.py lane
and a person's own applications go out from the same address, so this lane is
the one that stops.

MISSED RUNS. The rotation is by last read date, so a day with no poll makes
the cycle one day longer and loses no board. The lane does not read two slices
to catch up: the request rate to one service is the limit that it keeps. The
launchd job has several slots each day. A poll that dies (the laptop sleeps),
or that stops because the network went away, leaves its last checkpoint, and
the next slot on that day reads the rest of the slice. After the slice is
complete, the later slots of the day exit at once.

Usage:
    python3 workday_wide.py poll [--boards N] [--budget SECONDS] [--no-save]
    python3 workday_wide.py show [--max N]
    python3 workday_wide.py status

INVARIANTS
- The state goes to a temporary file that is then renamed, at each checkpoint
  and at the end. A run that dies leaves the last checkpoint.
- A board that gave no usable answer (timeout, 5xx, data of an unknown shape)
  keeps its old `last` date one time, so the next run reads it first. After a
  second failure in a row, one challenge page, or Workday's own 403 answer
  (a board that is not public: 23 of the 479 in the first poll), it goes to
  the back of the rotation. No board can stop a run each day.
- No network: exit 0, and no state change.
- A slug from the upstream list becomes a host name only when it matches SLUG.
- show does not write the state.
- --no-save writes nothing.
"""

from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import http.client
import io
import json
import math
import os
import re
import sys
import tempfile
import time
import urllib.error
from pathlib import Path

import employer_block
import jobprofile as P
import moreboards as M
import runlog
import workday as W
from aggregator import GUARD, WORKDAY_LIST, fetch
from note_link import norm

TERMS = ("analyst", "technical support")
PAGES = 3            # pages of 20 per entry per board
DETAILS = 12         # detail requests per board per read; the other new rows wait for the next cycle
PAUSE = 1.0          # seconds between two requests
TIMEOUT = 15
BUDGET = 2700        # seconds of wall clock for one poll
CYCLE_DAYS = 14      # runs for one pass through the list
CHECKPOINT = 25      # boards between two saves of the state
CHALLENGE_STOP = 5   # challenge pages in a row that stop the run
CHALLENGE_MAX = 10   # challenge pages in one run that stop it
HOLD_DAYS = 3        # days with no poll after a challenge stop; two times that after the next
HOLD_MAX = 24
NET_STOP = 5         # transport failures in a row: the network is gone
LIST_MAX_AGE = 7     # days before the board list is read again
QUEUE_DAYS = 7       # days a row waits for the scan
SHOW_MAX = 6         # rows that one `show` prints
GONE = (404, 410, 422)  # Workday's own "no such site" and "no such tenant"
GONE_RECHECK = 28    # days before a board that Workday does not know is asked again
SLUG = re.compile(r"[a-z0-9-]+\|wd\d+\|[A-Za-z0-9_-]+")
MANY = re.compile(r"\d+ locations?", re.I)
# See TITLE FILTER in the module text. "IT" matches as a capital word only.
CORE = re.compile(
    r"(?-i:\bIT\b)|\b(information technology|information security|infosec|cyber\w*|security|soc|csirt|grc|"
    r"governance,? risk|vulnerability|incident response|threat|iam|iga|identity|access management|provisioning|"
    r"help ?desk|service desk|support desk|desktop|desk-?side|end[- ]user|endpoint|workplace tech\w*|digital workplace|"
    r"(?:technical|product|software|cloud|applications?|systems?|technology|operational)(?: customer)? support|"
    r"support(?: solutions)? (?:engineer|analyst|specialist|technician|administrator)|"
    r"systems? (?:administrator|admin|analyst)|sys ?admin|m365|microsoft 365|office 365|o365|intune|entra|"
    r"active directory|servicenow|technology (?:analyst|operations|specialist|associate|coordinator|technician))\b",
    re.I)
NOT_IT = re.compile(r"\bdecision support\b", re.I)  # an analytics seat that CORE takes for a support seat
# What a request with no usable answer can raise: a transport failure, a broken
# HTTP exchange, or data of a shape that this code does not know.
BAD = (OSError, http.client.HTTPException, ValueError, TypeError, AttributeError, LookupError)


class Challenge(Exception):
    """Workday's edge sent a challenge page where data was expected."""


class Stop(Exception):
    """The run must end now. `hold` is True when challenge pages are the cause."""

    def __init__(self, why: str, hold: bool = False):
        super().__init__(why)
        self.hold = hold


def guarded(fn, *args):
    """Call a workday.py request. A challenge page becomes Challenge. A JSON
    error answer from Workday (404, 422, 5xx) stays an HTTPError."""
    try:
        return fn(*args)
    except urllib.error.HTTPError as e:
        kind = (e.headers.get("Content-Type") or "").lower()
        if e.headers.get("cf-mitigated") or (e.code in (403, 429, 503) and "json" not in kind):
            raise Challenge(f"HTTP {e.code}") from e
        raise
    except json.JSONDecodeError as e:
        raise Challenge("an answer that is not JSON") from e


def state_file() -> Path:
    return P.state_dir() / "workday-wide.json"


def load_state() -> dict:
    f = state_file()
    state = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    for key in ("list", "boards", "queue", "fails"):
        state.setdefault(key, {})
    return state


def save_state(state: dict) -> None:
    f = state_file()
    fd, tmp = tempfile.mkstemp(dir=f.parent, prefix=f.name + ".")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=0, sort_keys=True)
    os.replace(tmp, f)


def board_list(state: dict, today: dt.date) -> list[str]:
    """Slugs of the upstream list. The copy in the state is used for
    LIST_MAX_AGE days, and after that when the list is not reachable."""
    have = state["list"]
    fresh = have.get("fetched") and (today - dt.date.fromisoformat(have["fetched"])).days < LIST_MAX_AGE
    if not fresh:
        try:
            raw = json.loads(fetch(WORKDAY_LIST))
        except (OSError, ValueError):
            if not have.get("slugs"):
                raise
        else:
            slugs = sorted({s for s in raw if isinstance(s, str) and SLUG.fullmatch(s)})
            # A list that lost half its boards is a damaged file, not news.
            if len(slugs) * 2 >= len(have.get("slugs") or []):
                state["list"] = {"fetched": today.isoformat(), "slugs": slugs, "rejected": len(raw) - len(slugs)}
    return state["list"]["slugs"]


def board_of(slug: str) -> dict:
    tenant, wd, site = slug.split("|")
    return {"host": f"{tenant}.{wd}.myworkdayjobs.com", "tenant": tenant, "site": site, "facets": {}, "search": ""}


def curated() -> set[tuple[str, str]]:
    """(tenant, site) of each board that workday.py reads each day."""
    boards = W.load(W.BOARDS)
    for key, b in W.discover_vault().items():
        boards.setdefault(key, b)
    return {(b["tenant"].lower(), b["site"].lower()) for b in boards.values() if b.get("tenant") and b.get("site")}


def eligible(slugs: list[str], skip: set[tuple[str, str]]) -> list[str]:
    return [s for s in slugs if (s.split("|")[0], s.split("|")[2].lower()) not in skip]


def due(slugs: list[str], boards: dict, today: dt.date) -> list[str]:
    """The slugs in the rotation. A board that Workday did not know waits GONE_RECHECK days."""
    limit = (today - dt.timedelta(days=GONE_RECHECK)).isoformat()
    return [s for s in slugs if not (boards.get(s, {}).get("gone") and boards[s].get("last", "") > limit)]


def pick(slugs: list[str], boards: dict, n: int) -> list[str]:
    """The n boards whose last read is oldest. A board never read sorts first."""
    return sorted(slugs, key=lambda s: boards.get(s, {}).get("last", ""))[:n]


def search(board: dict, ask) -> tuple[dict[str, dict], int, bool]:
    """({req id: row}, rows that matched, True when PAGES cut the list short)."""
    rows: dict[str, dict] = {}
    matched, cut = 0, False
    for term in TERMS:
        offset = total = 0
        for page_no in range(PAGES):
            d = ask(W.cxs(board, "/jobs"), {"appliedFacets": {}, "limit": W.PAGE, "offset": offset, "searchText": term})
            if page_no == 0:  # wd5 tenants send total=0 on each later page
                total = d.get("total") or 0
                matched += total
            page = d.get("jobPostings") or []
            for j in page:
                bullets = j.get("bulletFields") or []
                path = str(j.get("externalPath") or "")
                rows[str(bullets[0]) if bullets else path] = {
                    "title": str(j.get("title") or ""), "loc": str(j.get("locationsText") or ""),
                    "posted_label": str(j.get("postedOn") or ""), "path": path,
                    "url": "https://%s/%s%s" % (board["host"], board["site"], path)}
            offset += len(page)
            if len(page) < W.PAGE or offset >= total:
                break
        else:
            cut = cut or offset < total
    return rows, matched, cut


def in_lane(title: str) -> bool:
    """A title with a CORE word that none of the drop lists removes."""
    return bool(CORE.search(title)) and not (M.DROP.search(title) or M.OFF_LANE.search(title)
                                             or GUARD.search(title) or NOT_IT.search(title))


def wanted(title: str, loc: str) -> bool:
    """A title in the lane, at a place that can be remote, local or not yet known."""
    if not in_lane(title):
        return False
    if W.NON_US.search(title) or W.NON_US.search(loc):
        return False
    return bool(W.REMOTE.search(loc) or W.REMOTE.search(title) or W.KC_METRO.search(loc)
                or MANY.fullmatch(loc.strip()) or not loc.strip())


def tracker_index() -> list[tuple[str, str, str]]:
    """(URLs, company with letters and digits only, role) for each tracked posting."""
    out = []
    for f in runlog.tracker_rows():
        urls = " ".join(f.get(k, "") for k in ("apply_url", "listing_url", "original_listing")).lower()
        out.append((urls, re.sub(r"[^a-z0-9]", "", f.get("company", "").lower()), norm(f.get("role", ""))))
    return out


def tracked(index: list[tuple[str, str, str]], tenant: str, title: str, req: str, employer: str = "") -> bool:
    """True when the tracker holds this posting (see RECALL CHECK in the module text)."""
    t, want = tenant.lower(), norm(title)
    names = [n for n in (t, re.sub(r"[^a-z0-9]", "", employer.lower())) if len(n) >= 4]
    for urls, company, role in index:
        if f"//{t}." in urls:
            if role == want or (req and req.lower() in urls):
                return True
        elif role == want and company and any(n in company or company in n for n in names):
            return True
    return False


def blocked(rules: dict, tenant: str, employer: str, url: str) -> bool:
    """True when the employer blocklist holds this employer, by name, by tenant or by host."""
    return bool(employer_block.blocked(employer, url, rules) or employer_block.blocked(tenant, rules=rules))


def age_days(start: str, label: str, today: dt.date) -> int | None:
    """Days since the posting date: the detail page's startDate, else the row's "Posted N Days Ago"."""
    try:
        return (today - dt.date.fromisoformat(str(start or "")[:10])).days
    except ValueError:
        pass
    m = re.search(r"posted (today|yesterday|(\d+)\+? days? ago)", str(label or ""), re.I)
    if not m:
        return None
    return int(m.group(2)) if m.group(2) else (0 if m.group(1).lower() == "today" else 1)


class Poll:
    """One run: the counters, the request discipline and the work on one board."""

    def __init__(self, state: dict, today: dt.date, pause: float, index: list[tuple[str, str, str]]):
        self.state, self.today, self.stamp = state, today, today.isoformat()
        self.pause, self.index = pause, index
        self.c = dict.fromkeys(("ok", "gone", "closed", "failed", "challenged", "requests", "rows", "lane", "tracked",
                                "cut", "capped", "old", "old_tracked"), 0)
        self.verdicts = {"pass": 0, "lead": 0, "decline": 0}
        self.recall: list[dict] = []
        self.streak = self.net = 0
        self.rules = employer_block.load()

    def ask(self, fn, *args):
        """One request, then the pause. Stop when challenge pages or a dead network end the run."""
        self.c["requests"] += 1
        try:
            out = guarded(fn, *args)
        except Challenge:
            self.c["challenged"] += 1
            self.streak += 1
            if self.streak >= CHALLENGE_STOP or self.c["challenged"] >= CHALLENGE_MAX:
                raise Stop(f"{self.c['challenged']} challenge pages", hold=True) from None
            raise
        except urllib.error.HTTPError:
            self.streak = self.net = 0  # Workday answered, with its own error
            raise
        except OSError:
            self.net += 1
            if self.net >= NET_STOP:
                raise Stop(f"{self.net} network failures in a row") from None
            raise
        except BAD:
            self.streak = self.net = 0  # an answer came, of a shape that this code does not know
            raise
        else:
            self.streak = self.net = 0
            return out
        finally:
            time.sleep(self.pause)

    def board(self, slug: str) -> None:
        """Read one board. A board with no usable answer is counted, and the run goes on."""
        boards = self.state["boards"]
        try:
            self.read(slug, board_of(slug))
        except Challenge:
            self.missed(slug, rotate=True)  # ask() counted it
        except urllib.error.HTTPError as e:
            if e.code in GONE:
                self.c["gone"] += 1
                boards[slug] = {"last": self.stamp, "gone": e.code}
                self.state["fails"].pop(slug, None)
            elif e.code == 403:  # Workday's own JSON refusal, "permission denied": the board is not public
                self.c["closed"] += 1
                self.missed(slug, rotate=True)
            else:
                self.c["failed"] += 1
                self.missed(slug)
        except BAD:
            self.c["failed"] += 1
            self.missed(slug)

    def missed(self, slug: str, rotate: bool = False) -> None:
        """Record a read that gave no usable answer. The first time, the board
        keeps its old `last` date, so the next run reads it first. After a
        challenge page, a refusal from Workday, or a second failure in a row,
        the board goes to the back of the rotation. Boards that never answer
        must not collect at the front, where a row of them stops each run."""
        fails = self.state["fails"]
        fails[slug] = fails.get(slug, 0) + 1
        if rotate or fails[slug] >= 2:
            self.state["boards"][slug] = {**self.state["boards"].get(slug, {}), "last": self.stamp}

    def read(self, slug: str, board: dict) -> None:
        boards = self.state["boards"]
        known = set((boards.get(slug) or {}).get("reqs") or [])
        rows, matched, cut = search(board, lambda url, body: self.ask(W._req, url, body, TIMEOUT))  # noqa: SLF001  (the daily lane's own request helper)
        reqs: list[str] = []
        asked, waits = 0, False
        for req, j in rows.items():
            if not wanted(j["title"], j["loc"]):
                continue
            self.c["lane"] += 1
            if req not in known:
                if asked >= DETAILS:
                    waits = True  # a board with no location on its rows can hold hundreds of these
                    continue
                asked += 1
                try:
                    d = self.ask(W.detail, board, j["path"])
                except (Challenge, *BAD):
                    continue  # not recorded as read: the next cycle asks again
                self.gate(slug, board, req, j, d)
            reqs.append(req)
        self.c["ok"] += 1
        self.c["rows"] += len(rows)
        self.c["cut"] += cut
        self.c["capped"] += waits
        boards[slug] = {"last": self.stamp, "matched": matched, "reqs": reqs}
        self.state["fails"].pop(slug, None)

    def gate(self, slug: str, board: dict, req: str, j: dict, d: dict) -> None:
        verdict, why = W.gate(j, d)
        title = d["title"] or j["title"]
        url = d["url"] or j["url"]
        employer = d.get("company") or ""
        if verdict != "decline" and blocked(self.rules, board["tenant"], employer, url):
            verdict, why = "decline", "blocked employer"
        self.verdicts[verdict] += 1
        if verdict == "decline":
            print(f"   - [{slug}] {title[:56]:56} {why}")
            return
        req = d["req"] or req
        have = tracked(self.index, board["tenant"], title, req, employer)
        self.c["tracked"] += have
        age = age_days(d["start"], j["posted_label"], self.today)
        if age is not None and age > runlog.LATE_DAYS:
            self.c["old"] += 1
            self.c["old_tracked"] += have
            self.recall.append({"ts": self.stamp, "lane": "workday-wide", "board": slug, "req": req,
                                "title": title, "age": age, "tracked": have})
        self.state["queue"][url] = {
            "found": self.stamp, "board": slug, "verdict": verdict, "why": why, "title": title, "employer": employer,
            "loc": d["loc"] or j["loc"], "time_type": d["time_type"], "req": req,
            "start": d["start"], "age": age, "lo": d["lo"], "hi": d["hi"], "basis": d["basis"],
            "can_apply": d["can_apply"], "url": url}
        print(f"   + [{slug}] {title[:56]:56} {verdict}: {why}{' (tracked)' if have else ''}")

    def checkpoint(self) -> None:
        """Recall lines first, then the state. A run that dies between the two
        writes its lines again on the next read, and the report counts a
        posting one time."""
        if self.recall:
            with runlog.recall_file().open("a", encoding="utf-8") as fh:
                fh.writelines(json.dumps(r) + "\n" for r in self.recall)
            self.recall = []
        save_state(self.state)


def poll(args) -> int:
    """Hold the lock, then read the slice. A second poll at the same time exits."""
    if args.no_save:
        return read_slice(args)
    with (P.state_dir() / "workday-wide.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("workday-wide: a poll is in progress; no request sent")
            return 0
        return read_slice(args)


def read_slice(args) -> int:
    today = dt.date.today()
    stamp = today.isoformat()
    state = load_state()
    if not (args.force or args.no_save):
        if state.get("slice_done") == stamp:
            print("workday-wide: today's slice is read already (--force runs one more)")
            return 0
        until = (state.get("hold") or {}).get("until", "")
        if stamp < until:
            print(f"workday-wide: on hold until {until} after challenge pages; no request sent")
            return 0
    try:
        slugs = due(eligible(board_list(state, today), curated()), state["boards"], today)
    except (OSError, ValueError) as e:
        print(f"workday-wide: the board list is not reachable ({type(e).__name__}); no run, no state change")
        return 0
    # A poll that died today left a checkpoint: read only the rest of the slice.
    read_today = 0 if args.force else sum(1 for b in state["boards"].values() if b.get("last") == stamp)
    todo = pick(slugs, state["boards"], args.boards or max(math.ceil(len(slugs) / CYCLE_DAYS) - read_today, 0))
    if not todo:
        print("workday-wide: no board is due")
        return 0
    run = Poll(state, today, args.pause, tracker_index())
    stop: Stop | None = None
    started = time.monotonic()
    print(f"WORKDAY WIDE poll {stamp} -- {len(todo)} of {len(slugs)} boards, searches {TERMS}")
    for n, slug in enumerate(todo, 1):
        if time.monotonic() - started > args.budget:
            stop = Stop(f"time budget of {args.budget} s")
            break
        try:
            run.board(slug)
        except Stop as e:
            stop = e
            break
        if n % CHECKPOINT == 0 and not args.no_save and (run.c["ok"] or run.c["gone"]):
            run.checkpoint()
    return finish(run, stop, (time.monotonic() - started) / 60, args.no_save, whole=not args.boards)


def finish(run: Poll, stop: Stop | None, mins: float, no_save: bool, whole: bool = True) -> int:
    """Print the summary, then write the state, the recall lines and the run
    record. `whole` is False for a run with --boards: it is not the day's slice."""
    c, v, state = run.c, run.verdicts, run.state
    summary = (f"read {c['ok']} ok | {c['gone']} gone | {c['closed']} not public | {c['failed']} failed | "
               f"{c['challenged']} challenged | "
               f"{c['requests']} requests | {mins:.1f} min | {c['rows']} rows | {c['lane']} in lane | "
               f"{v['pass']} survivors | {v['lead']} leads | {v['decline']} declined | "
               f"{c['tracked']} already tracked")
    # The scan reads this line through `show`, so the two read limits go into it.
    summary += f" | {c['cut']} boards over the page limit" if c["cut"] else ""
    summary += f" | {c['capped']} boards over the detail limit" if c["capped"] else ""
    print(summary)
    if c["cut"]:
        print(f"~ TRUNCATED: {c['cut']} boards hold more rows than {PAGES} pages for one search")
    if c["capped"]:
        print(f"~ DETAIL CAP: {c['capped']} boards had more than {DETAILS} new in-lane rows; the rows after that wait")
    if stop:
        print(f"~ WORKDAY WIDE stopped early: {stop}")
    if c["old"]:
        print(f"RECALL CHECK: {c['old']} in-lane postings older than {runlog.LATE_DAYS} days at the first "
              f"sighting; {c['old_tracked']} were in the tracker")
    if no_save:
        print("(--no-save: no state, no recall lines, no run record)")
        return 0
    hold = bool(stop and stop.hold)
    if not (c["ok"] or c["gone"] or hold):
        print("workday-wide: no board answered; no state change")
        return 0
    if hold:
        days = min(2 * (state.get("hold") or {}).get("days", 0) or HOLD_DAYS, HOLD_MAX)
        state["hold"] = {"days": days, "until": (run.today + dt.timedelta(days=days)).isoformat()}
        print(f"~ WORKDAY WIDE: no poll until {state['hold']['until']}")
    elif c["ok"]:
        state.pop("hold", None)
    keep, unread = {}, 0
    for url, q in state["queue"].items():
        if (run.today - dt.date.fromisoformat(q["found"])).days <= QUEUE_DAYS:
            keep[url] = q
        elif not tracked(run.index, q["board"].split("|")[0], q["title"], q["req"], q.get("employer", "")):
            unread += 1
    state["queue"] = keep
    if unread:
        state["unread"] = state.get("unread", 0) + unread
        summary += f" | {unread} rows left the queue unread"
    state["last_run"] = run.stamp
    state["last_summary"] = summary + (f" | stopped early: {stop}" if stop else "")
    if hold or (whole and not stop):
        state["slice_done"] = run.stamp  # a run that stopped for another reason leaves the rest to the next slot
    run.checkpoint()
    rec = runlog.Run("workday-wide-poll")
    rec.t0 -= mins * 60
    rec.count(rows=c["rows"], survivor=v["pass"], lead=v["lead"])
    if stop:
        rec.note(f"stopped early: {stop}")
    rec.save()
    return 0


def band(q: dict) -> str:
    if q["lo"] is None:
        return "unlisted"
    if q["lo"] == q["hi"]:
        return "$%s (%s)" % (f"{int(q['lo']):,}", q["basis"])
    return "$%s - $%s (%s)" % (f"{int(q['lo']):,}", f"{int(q['hi']):,}", q["basis"])


def show(args) -> int:
    state = load_state()
    today = dt.date.today()
    index = tracker_index()
    # The title test runs again here, so a row that an older, wider filter put in the queue stays out.
    rules = employer_block.load()
    fresh = [q for q in state["queue"].values()
             if (today - dt.date.fromisoformat(q["found"])).days <= QUEUE_DAYS and in_lane(q["title"])
             and not blocked(rules, q["board"].split("|")[0], q.get("employer", ""), q.get("url", ""))]
    rows = [q for q in fresh
            if not tracked(index, q["board"].split("|")[0], q["title"], q["req"], q.get("employer", ""))]
    # Survivors first, then the newest find, then the newest posting.
    rows.sort(key=lambda q: q["start"] or "", reverse=True)
    rows.sort(key=lambda q: q["found"], reverse=True)
    rows.sort(key=lambda q: q["verdict"] != "pass")
    shown = rows[:getattr(args, "max", 0) or SHOW_MAX]
    last = state.get("last_run")
    print("WORKDAY WIDE -- queued rows that the tracker does not hold (on a note: `source: workday`, `lane: workday-wide`)")
    until = (state.get("hold") or {}).get("until", "")
    idle = (today - dt.date.fromisoformat(last)).days if last else 0
    if today.isoformat() < until:
        print(f"~ WORKDAY WIDE: polls are on hold until {until}, because Workday sent challenge pages")
    elif not last:
        print("~ WORKDAY WIDE: no poll on record (launchd job com.exobrain.workday-wide)")
    elif idle > 2:
        print(f"~ WORKDAY WIDE: the last poll finished {last}, {idle} days ago")
    if last:
        print(f"last poll {last}: {state.get('last_summary', '')}")
    if len(rows) > len(shown):
        print(f"~ WORKDAY WIDE: {len(rows) - len(shown)} more rows wait in the queue (each waits {QUEUE_DAYS} days)")
    for verdict, header in (("pass", "SURVIVORS -- gates 1 to 3 pass mechanically"),
                            ("lead", "LEADS -- comp not stated, JD read decides")):
        part = [q for q in shown if q["verdict"] == verdict]
        print("=" * 72 + f"\n{header} ({len(part)})\n" + "=" * 72)
        for q in part:
            print("-" * 72)
            print(f"[{q['board']}] {q['title']}")
            if q.get("employer"):
                print(f"  employer: {q['employer']}")
            print(f"  {q['loc']} | {q['time_type']} | req {q['req']} | started {q['start']} | found {q['found']}")
            print(f"  comp: {band(q)} -- {q['why']}")
            print(f"  {q['url']}")
    survivors = sum(q["verdict"] == "pass" for q in shown)
    print(f"\n{survivors} survivors | {len(shown) - survivors} leads | {len(fresh) - len(rows)} already tracked")
    run = runlog.Run("workday-wide")
    run.count(rows=len(fresh), survivor=survivors, lead=len(shown) - survivors)
    run.save()
    return 0


def status(_args) -> int:
    state = load_state()
    today = dt.date.today()
    slugs = state["list"].get("slugs") or []
    read = [b["last"] for b in state["boards"].values() if "reqs" in b]
    print(f"board list: {len(slugs)} slugs, read {state['list'].get('fetched', 'never')} "
          f"({state['list'].get('rejected', 0)} entries rejected by the slug pattern)")
    print(f"boards read: {len(read)} | oldest read {min(read, default='-')} | "
          f"gone {sum(1 for b in state['boards'].values() if b.get('gone'))} | "
          f"in the rotation {len(due(eligible(slugs, curated()), state['boards'], today))}")
    print(f"queue: {len(state['queue'])} rows | rows that left it unread: {state.get('unread', 0)} | "
          f"boards with no answer at the last read: {len(state['fails'])} | last poll {state.get('last_run', 'never')}")
    until = (state.get("hold") or {}).get("until", "")
    if today.isoformat() < until:
        print(f"on hold until {until} after challenge pages")
    print(state.get("last_summary", ""))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="wide Workday lane: poll a slice of a public board list, show the rows")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("poll", help="read the next slice of boards (launchd)")
    p.add_argument("--boards", type=int, default=0,
                   help="boards this run, apart from the day's slice (default: the slice, the list / %d)" % CYCLE_DAYS)
    p.add_argument("--budget", type=int, default=BUDGET, help="seconds of wall clock")
    p.add_argument("--pause", type=float, default=PAUSE, help="seconds between two requests")
    p.add_argument("--no-save", action="store_true", help="a test run: write nothing")
    p.add_argument("--force", action="store_true", help="run again on the same day")
    p.set_defaults(fn=poll)
    p = sub.add_parser("show", help="print the queued rows (daily scan)")
    p.add_argument("--max", type=int, default=SHOW_MAX, help="rows to print")
    p.set_defaults(fn=show)
    sub.add_parser("status", help="rotation state").set_defaults(fn=status)
    args = ap.parse_args()
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(line_buffering=True)  # a killed poll leaves its lines in the log
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
