"""One pass of the watcher: collect, sort, read, refresh.

INVARIANTS:
- The sort result of a record is saved before the next step uses it, so a run that
  stops can start again and pays for no record twice.
- A record that the model left out goes in `unsorted` and out again on the next run.
  Nothing leaves the queue without an answer.
- `state["news"]` is saved before the items that it describes. A run that stops
  between the two repeats a line, and the digest removes the copy. It never loses one.
- The owner wins. A mechanism or an importance that the owner changed in a note, the
  owner's position, and an item that the owner dropped stay as they are.
"""

from __future__ import annotations

import difflib
import hashlib
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from typing import Any, Callable, Sequence

from . import addresses, boards, city, judge, papers, speak, store, testimony, vault

READ_FROM = 2        # weight from which an open Council file is read in full
READ_CLOSED = 5      # weight from which a file that was decided before we saw it is read (3 when the vote was divided)
TRIES = 3            # runs that try to open a paper that did not open
NOTE_OPEN = 2        # weight from which an open item gets a note
NOTE_CASE = 3        # the same for a planning case. The Council file that follows a small case gets its own look
NOTE_CLOSED = 4      # weight from which a decided item with no note gets one (3 when the vote was divided)
BOARDS = ("EDC board", "EDC paper", "Port KC", "board agenda")     # business that the Council can get later
DRAFTS = ("city engagement", "zoning code page")                   # drafts of the city staff that the Council can get later
EARLIER = {"plan case": "This was the planning case", "city engagement": "The city took comments on it on the page",
           "zoning code page": "This was the code draft"}
KEEP_ROW = ("MatterHistoryId", "MatterHistoryActionDate", "MatterHistoryActionBodyName", "MatterHistoryActionName",
            "MatterHistoryActionText", "MatterHistoryPassedFlagName")
MOVED = "moved to the Council"
HOLDS = re.compile(r"\b(?:hold|held|referred)\b", re.I)
LOST = {"off the docket": "The agenda of {} says that the committee will hold it off the docket.",
        "cancelled": "The city cancelled the meeting of {}, and this file has no new date yet.",
        "not listed": "It was due back on {}, but that agenda does not list it. It has no new date yet."}
CASE_ID = re.compile(r"\b(C[DL]D?-[A-Za-z]+)-(\d{4})-0*(\d{1,6})\b")


def case_ids(text: str) -> list[str]:
    """Planning case numbers in one form. The Council text and the map write a different number of zeros."""
    return [f"{m.group(1).upper()}-{m.group(2)}-{int(m.group(3))}" for m in CASE_ID.finditer(text)]


def council_record(m: dict) -> dict:
    sponsor, label, title = city.split_title(m.get("MatterTitle"))
    return {"key": m["MatterFile"], "source": "council", "kind": m.get("MatterTypeName") or "", "sponsor": sponsor,
            "version": label, "body": store.squeeze(m.get("MatterBodyName")), "title": title, "text": "",
            "status": m.get("MatterStatusName") or "", "date": (m.get("MatterIntroDate") or "")[:10],
            "url": city.web_url(m), "id": m["MatterId"]}


def mark(r: dict) -> str:
    """Changes when the words that the sort read change. A new status alone does not sort a record again."""
    return hashlib.sha256(f"{r['kind']}|{r['title']}|{r.get('text', '')}".encode()).hexdigest()[:16]


class Pass:
    """The data of one run. Every step reads and changes it, and `save` puts it on disk."""

    def __init__(self, *, caller: Callable[..., Any] = judge.ask, log: Callable[[str], None] = print,
                 workers: int = 1, quiet: bool = False) -> None:
        self.caller, self.log, self.workers, self.quiet = caller, log, workers, quiet
        self.items: dict[str, dict] = store.load("items.json", {})
        self.seen: dict[str, dict] = store.load("seen.json", {})
        self.state: dict[str, Any] = store.load("state.json", {})
        self.now = store.now()
        self.today = self.now.date()
        self.day = self.today.isoformat()
        self.lock = threading.Lock()
        self.cost = 0.0
        self.faults: list[str] = []
        self.known: dict[tuple[str, str], str] = {}
        self.agenda: list[dict] = []
        self.texts: dict[str, dict[str, str]] = {}      # the papers of each item that this run read, for the draft
        self.count = {"records": 0, "sorted": 0, "new": 0, "read": 0, "refreshed": 0, "drafts": 0}
        for k in ("agendas", "port_kc", "walled", "case_files", "reminded", "unsorted", "addresses"):
            self.state.setdefault(k, {})
        self.state.setdefault("news", [])

    def save(self) -> None:
        with self.lock:
            store.save("state.json", self.state)
            store.save("items.json", self.items)

    def tell(self, it: dict, kind: str, text: str, *, did: str = "", log: bool = True) -> None:
        """Add a line to the item's history and, when the run is not a backfill, to the digest.

        `did` is an action that the history has from the city's own record, so only the digest gets it. `log` is off when the line has nothing else.
        """
        if log:
            it.setdefault("log", []).append({"date": self.day, "text": text})
        it["changed"] = self.day
        if not self.quiet and not it.get("family"):
            self.state["news"].append({"key": it["key"], "kind": kind, "text": f"{did}{text}", "at": self.day})

    def each(self, fn: Callable[[Any], None], args: list[Any]) -> None:
        with ThreadPoolExecutor(max(1, self.workers)) as ex:
            for f in [ex.submit(fn, a) for a in args]:
                f.result()

    # ------------------------------------------------------------ sort

    def sort(self, records: list[dict], board: list[dict] | None = None) -> None:
        """Sort each record whose words are new."""
        self.count["records"] += len(records)
        todo = [r for r in records if self.seen.get(r["key"], {}).get("mark") != mark(r)]
        batches = [todo[i:i + judge.BATCH] for i in range(0, len(todo), judge.BATCH)]

        def one(batch: list[dict]) -> None:
            hits, out, lost, usd = judge.sort(batch, self.caller, board)
            by_key = {r["key"]: r for r in batch}
            with self.lock:
                self.cost += usd
                self.count["sorted"] += len(batch) - len(lost)
                for k, hit in hits.items():
                    self.seen[k] = {"mark": mark(by_key[k]), "at": self.day, "in": True, **({"same_as": hit["same_as"]} if hit.get("same_as") else {}),
                                    **{f: hit[f] for f in ("mechanism", "importance", "position", "short", "reason")}}
                for k in out:
                    self.seen[k] = {"mark": mark(by_key[k]), "at": self.day, "in": False}
                for k in (*hits, *out):
                    self.state["unsorted"].pop(k, None)
                for k in lost:
                    self.state["unsorted"][k] = self.state["unsorted"].get(k, 0) + 1
                store.save("seen.json", self.seen)
            self.log(f"sorted {len(batch)}: {len(hits)} in scope, {len(lost)} left out, ${usd:.2f}")

        self.each(one, batches)

    def track(self, r: dict) -> dict | None:
        """The item for an in-scope record. A new one is made from the sort result."""
        hit = self.seen.get(r["key"], {})
        it = self.items.get(r["key"])
        if it is None:
            if not hit.get("in"):
                return None
            it = {"key": r["key"], "first_seen": self.day, "track": True, "read": "title", "log": [],
                  **{f: hit[f] for f in ("mechanism", "importance", "position", "short", "reason")}}
            it["new"] = True
            self.items[r["key"]] = it
            self.count["new"] += 1
        it.update({k: r[k] for k in ("source", "kind", "sponsor", "title", "url", "status")})
        it["kind"] = it.get("own_kind") or r["kind"]
        it["introduced"] = r["date"]
        if r.get("id"):
            it["id"] = r["id"]
        return it

    # ------------------------------------------------------------ Council files

    def meetings(self) -> dict[str, list[dict]]:
        self.agenda = city.read_agendas(self.state["agendas"], self.today)
        self.known = city.settled_days(self.agenda)
        return city.agenda_index(self.agenda)

    def council(self, matters: list[dict], index: dict[str, list[dict]]) -> None:
        for m in matters:
            for c in case_ids(m.get("MatterTitle") or ""):
                self.state["case_files"][c] = m["MatterFile"]
        records = {m["MatterFile"]: council_record(m) for m in matters}
        self.sort(list(records.values()), [it for it in self.items.values() if it.get("source") in (*BOARDS, *DRAFTS) and self.alive(it)])
        todo: list[tuple[dict, dict]] = []
        for m in matters:
            if m["MatterFile"] not in self.items and self.minor(m):
                continue
            it = self.track(records[m["MatterFile"]])
            if it is not None and it.get("track", True):
                todo.append((it, m))
                self.hand_over(self.seen.get(m["MatterFile"], {}).get("same_as", ""), m["MatterFile"])
        self.each(lambda pair: self.refresh(pair[0], pair[1], index.get(pair[0]["key"], [])), todo)
        done = {pair[0]["key"] for pair in todo}
        for it in self.items.values():
            if it.get("source") == "council" and not it.get("closed") and it["key"] not in done and it.get("rows") is not None:
                self.reschedule(it, index.get(it["key"], []))

    def minor(self, m: dict) -> bool:
        """A file that ended before we saw it and that carries little weight. The sort result is enough."""
        over = (m.get("MatterStatusName") or "").lower() in ("passed", "filed", "failed", "withdrawn")
        return over and self.seen.get(m["MatterFile"], {}).get("importance", 0) < 3

    def refresh(self, it: dict, m: dict, agenda: list[dict]) -> None:
        """Bring one Council file up to date from its history, papers and text."""
        rows: list[dict[str, Any]] = [{k: h.get(k) for k in KEEP_ROW} for h in city.histories(m["MatterId"])]
        known = {h["MatterHistoryId"] for h in it.get("rows") or []}
        fresh = [h for h in rows if h["MatterHistoryId"] not in known]
        first = it.get("rows") is None
        it["rows"] = rows
        self.count["refreshed"] += 1
        with self.lock:
            for h in fresh[-10:] if first else fresh:
                it.setdefault("log", []).append({"date": h["MatterHistoryActionDate"][:10], "text": city.action_line(h)})
            if fresh and not first:
                it["changed"] = self.day
        self.reschedule(it, agenda, fresh=fresh, first=first)
        if it.get("closed"):
            divided = bool((it.get("votes") or {}).get("nay"))
            if first and (it["importance"] >= READ_CLOSED or divided and it["importance"] >= 3):
                links = [a for a in city.attachments(m["MatterId"]) if a["name"]]
                it["links"] = [a for a in links if a not in testimony.letters(links)]
                it["reread"] = "first"
            return
        links = [a for a in city.attachments(m["MatterId"]) if a["name"]]
        self.papers(it, links, first)
        version, text = city.text_of(m["MatterId"])
        words = hashlib.sha256(store.squeeze(text).encode()).hexdigest()[:16] if text else ""
        if words and words != it.get("words"):
            it["reread"] = "first" if first or not it.get("words") else "text"
            it["words"], it["version_key"] = words, version

    def papers(self, it: dict, links: list[dict], first: bool) -> None:
        """Record the papers on a file. Letters, speaker cards and petitions from the public are counted, not named."""
        letters = testimony.letters(links)
        rest = [a for a in links if a not in letters]
        old = {a["url"] for a in it.get("links") or []}
        new = [a for a in rest if a["url"] not in old]
        with self.lock:
            if new and not first:
                names = ", ".join(a["name"] for a in new[:4])
                self.tell(it, "paper", f"New paper on the file: {names}")
                it.setdefault("reread", "paper")
            sent, had, was = testimony.own(letters), it.get("sent"), it.get("letters", 0)
            mine = [a for a in sent if a["url"] not in {x["url"] for x in had or []}]
            if mine and not first and (had is not None or len(letters) > was):
                it["filed"] = self.day
                self.tell(it, "letters", "The city filed your testimony")
            if any(a["url"] in old for a in letters):              # a wider rule finds letters among the old papers. They are not news, and the reading must do without them
                it.setdefault("reread", "paper")
            others = sum(a["url"] not in old and a["url"] not in {x["url"] for x in sent} for a in letters) - (was - len(had or []))
            if others > 0 and not first:
                self.tell(it, "letters", f"{others} new public testimony paper{'s' if others > 1 else ''} on the file")
            it["sent"] = sent
            it["links"], it["letters"] = rest + [a for a in it.get("links") or [] if a.get("board")], len(letters)

    def reschedule(self, it: dict, agenda: list[dict], fresh: list[dict] | None = None, first: bool = False) -> None:
        """The stage and the next date, from the stored history and the agendas of today."""
        rows = it.get("rows") or []
        step = city.next_step({"MatterStatusName": it.get("status")}, rows, agenda, self.today, self.known)
        was, old = it.get("stage"), it.get("next") or {}
        new = step["next"] or {}
        with self.lock:
            it["stage"], it["next"] = step["stage"], step["next"]
            it["last_line"] = f"The last action was on {rows[-1]['MatterHistoryActionDate'][:10]}: {city.action_line(rows[-1])}." if rows else ""
            if step["lost"]:
                it["last_line"] = LOST[step["lost"]["why"]].format(vault.nice(step["lost"]["date"]))
            it["holds"] = city.holds(rows)
            it["last_action"] = rows[-1]["MatterHistoryActionDate"][:10] if rows else it.get("introduced", "")
        if step["stage"] in city.CLOSED:
            self.close(it, first)
            return
        with self.lock:
            if first:
                return
            acts = list(dict.fromkeys(city.action_line(h) for h in fresh or []))
            votes = [a for a in acts if not HOLDS.search(a)]            # the next date says what a hold or a referral did
            did = f"{'. '.join(votes[-3:])}. " if votes else ""
            moved = (new.get("date"), new.get("time"), new.get("source")) != (old.get("date"), old.get("time"), old.get("source"))
            dead = step["lost"]["date"] if step["lost"] else new.get("said")
            gone = "off" if dead and dead == old.get("date") and old["kind"] not in vault.NO_ACTION else "date"     # a message can have given that date
            if new and moved and new["source"] == "agenda":
                self.tell(it, "date" if new["kind"] in vault.NO_ACTION else "hearing", f"On the agenda: {vault.when(new)}", did=did)
            elif new and moved and new["source"] == "hold note":
                self.tell(it, gone, f"No hearing on {vault.nice(new['said'])}. That agenda says that the committee will hold it until {vault.nice(new['date'])}", did=did)
            elif new and new["date"] != old.get("date"):
                self.tell(it, "date", f"Next date: {vault.when(new)}", did=did)
            elif step["lost"] and (old or was != step["stage"]):
                self.tell(it, gone, it["last_line"], did=did)
            elif acts:
                self.tell(it, "stage", ". ".join(acts[-3:]), log=False)

    def close(self, it: dict, first: bool) -> None:
        if it.get("closed"):
            return
        rows = it.get("rows") or []
        end = city.final_vote(rows)
        tally = ""
        if end and it["stage"] in ("passed", "failed"):
            v = city.votes(end)
            if v["aye"] or v["nay"]:
                tally = f", {len(v['aye'])} to {len(v['nay'])}"
                it["votes"] = {**v, "line": f"{it['stage'].capitalize()} {len(v['aye'])} to {len(v['nay'])}."}
        day = (end or (rows[-1] if rows else {})).get("MatterHistoryActionDate", it.get("introduced", ""))[:10]
        word = {"released": "Released: the Council ended this old file without a vote", "filed": "Received and filed"}.get(
            it["stage"], it["stage"].capitalize())
        with self.lock:
            it.update(closed=True, decided=day, next=None, result=f"{word}{tally} ({vault.nice(day)})" if day else word)
            if not first:
                self.tell(it, "decided", it["result"])

    # ------------------------------------------------------------ planning cases

    def plan_cases(self) -> None:
        records = {r["key"]: r for r in boards.plan_cases(self.today)}
        waiting = {k: r for k, r in records.items() if not any(c in self.state["case_files"] for c in case_ids(k))}
        self.sort(list(waiting.values()))
        docket = self.state["walled"].get("cpc") or {}
        for k, r in records.items():
            if k not in waiting and k not in self.items:
                continue
            it = self.track(r)
            if it is None or it.get("closed"):
                continue
            first = it.get("stage") is None
            was, it["stage"] = it.get("stage"), r["status"].lower()
            it["last_action"] = it.get("last_action") or r["date"]
            if was and was != it["stage"]:
                it["last_action"] = self.day
                self.tell(it, "stage", f"The planning case moved from \"{was}\" to \"{it['stage']}\"")
            hear, old = docket.get("cases", {}).get(k), it.get("next") or {}
            day, source = "", ""
            if hear and docket["date"] >= self.day:
                day, source = docket["date"], "agenda"
            elif hear and hear.get("until", "") >= self.day:
                day, source = hear["until"], "continuance"
            if hear and day:
                it["next"] = {"date": day, "time": "09:00", "body": "City Plan Commission", "place": "", "kind": "plan commission",
                              "url": docket["url"] if source == "agenda" else "", "source": source}
                view, it["staff"], it["request"] = it.get("staff"), hear["staff"], hear["request"]
                if (old.get("date"), old.get("source"), view) != (day, source, hear["staff"]):
                    word = "On the agenda" if source == "agenda" else "Moved to"
                    line = f"{word}: {vault.nice(day, '09:00')}, City Plan Commission. Staff view: {hear['staff'] or 'none given'}"
                    if first:
                        it["log"].append({"date": self.day, "text": line})
                    else:
                        self.tell(it, "hearing" if source == "agenda" else "date", line)
            elif old and old["date"] < self.day:
                it["next"] = None
            it["last_line"] = f"The city's planning system says: {r['status']}."
        for it in self.items.values():
            if it.get("source") != "plan case" or it.get("closed"):
                continue
            file = next((self.state["case_files"][c] for c in case_ids(it["key"]) if c in self.state["case_files"]), "")
            if file:
                it.update(closed=True, decided=self.day, stage=MOVED, next=None,
                          result=f"The case went to the Council as [[{file}]]")
                self.carry(it, file)
            elif it["key"] not in records:
                it.update(closed=True, decided=self.day, stage="closed at the planning stage", next=None,
                          result="The case left the city's list of open cases. The list does not say why.")
                self.tell(it, "decided", it["result"])

    def alive(self, it: dict) -> bool:
        """A paper can still name this item: it is open, it ended by silence, it went to the Council in the
        last weeks, or its comment period ended in the last year (the Council gets the text some months later)."""
        def in_last(days: int) -> bool:
            return (it.get("decided") or "") >= (self.today - timedelta(days=days)).isoformat()

        recent = it.get("stage") == MOVED and in_last(60) or it.get("source") == "city engagement" and in_last(365)
        return it.get("track", True) and bool(not it.get("closed") or it.get("silent") or recent)

    def hand_over(self, key: str, file: str) -> None:
        """An early item that became a Council file ends, and the owner's position moves with it. One plan can become many files.

        A comment page does not end here, because people can still write on it.
        """
        it = self.items.get(key)
        if it is None or it.get("source") not in (*BOARDS, *DRAFTS) or not self.alive(it):
            return
        files = it.get("council") or re.findall(r"\[\[(\w+)\]\]", it.get("result") or "")
        if file in files:
            return
        it["council"] = [*files, file]
        links = ", ".join(f"[[{f}]]" for f in it["council"])
        if it["source"] == "city engagement":
            it["log"].append({"date": self.day, "text": f"The Council has it as [[{file}]]"})
        else:
            it.update(closed=True, silent=False, decided=self.day, stage=MOVED, next=None, result=f"The Council has it as {links}")
        self.carry(it, file)

    def carry(self, it: dict, file: str) -> None:
        """The owner's position moves with an item that becomes a Council file."""
        to = self.items.get(file)
        if to is None:
            return
        to.setdefault("log", []).append({"date": self.day, "text": f"{EARLIER.get(it.get('source', ''), 'This was the board item')} [[{it['key']}]]"})
        if it.get("my_position") and not to.get("my_position"):
            to["my_position"] = it["my_position"]

    # ------------------------------------------------------------ comment pages of the city

    def engagement(self) -> None:
        """The pages on SpeakEasy KCMO, where a plan or a code change is open for comment before the Council gets it."""
        pages = speak.pages(self.today)
        self.sort([p["record"] for p in pages])
        for page in pages:
            r = page["record"]
            over = page["stage"] == speak.OVER
            if r["key"] not in self.items and over and self.seen.get(r["key"], {}).get("importance", 0) < NOTE_CLOSED:
                continue
            it = self.track(r)
            if it is None or not it.get("track", True):
                continue
            first = it.get("stage") is None
            was, old = it.get("stage"), it.get("next") or {}
            it.update(stage=page["stage"], next=page["next"], comments=page["comments"], page=page["id"])
            until = f"The comments are {page['comments']}." if page["comments"] else ""
            it.update(page_mail=page["mail"], box=page["box"])
            met = {(m["date"], m["body"]) for m in it.get("meetings") or []}
            it["meetings"] = page["meetings"]
            it["last_line"] = f"The phase now is \"{page['phase']}\". {until}".strip() if page["phase"] else "The page has no active phase."
            self.page_files(it, page, first, over)
            if first:
                it["log"].append({"date": self.day, "text": f"Found on the city's comment site: {page['stage']}. {until}".strip()})
            elif was == speak.OVER and not over:
                self.tell(it, "stage", f"The city opened this page again: \"{page['phase']}\". {until}".strip())
            elif page["phase"] and page["phase"] != it.get("phase"):
                self.tell(it, "stage", f"New phase: \"{page['phase']}\". {until}".strip())
                it.setdefault("reread", "paper")
            elif page["next"] and page["next"]["date"] != old.get("date"):
                n = page["next"]
                self.tell(it, "hearing", f"Next date: {vault.nice(n['date'], n['time'])}, {n['body']}")
            elif was != page["stage"] and not over:
                self.tell(it, "stage", f"The page moved from \"{was}\" to \"{page['stage']}\". {until}".strip())
            for m in page["meetings"]:
                if not first and (m["date"], m["body"]) not in met and m != page["next"]:
                    self.tell(it, "date", f"New meeting: {vault.when(m)}, {m['place'] or 'no place given'}")
            it["phase"] = page["phase"]
            if over and not it.get("closed"):
                it.update(closed=True, decided=page["ended"], next=None, result=f"The comment period ended ({vault.nice(page['ended'])})")
                if not first:
                    self.tell(it, "decided", it["result"])
            elif not over and it.get("closed"):
                it.update(closed=False, decided=None, result="")
            it["last_action"] = self.day if not first and it.get("changed") == self.day else it.get("last_action") or page["ended"]

    def page_files(self, it: dict, page: dict, first: bool, over: bool) -> None:
        """Record the drafts on a page. A new draft gives a new reading."""
        if it["importance"] < READ_FROM or it.get("closed") or over and not first:
            return
        now = speak.files(page)
        old = {x["path"] for x in it.get("links") or [] if x.get("path")}
        new = [f for f in now if f["path"] not in old]
        it["links"] = [{"name": f["name"], "url": it["url"], "path": f["path"]} for f in now] + [a for a in it.get("links") or [] if a.get("board")]
        if first:
            it["reread"] = "first"
        elif new:
            self.tell(it, "paper", f"New paper on the page: {', '.join(f['name'] for f in new[:3])}")
            it["reread"] = "text"

    # ------------------------------------------------------------ board papers

    def board_papers(self) -> None:
        """Put each new board paper in the queue. The queue is on disk, so a run that stops loses no paper."""
        found: list[dict] = []
        try:
            new, links = boards.port_kc(self.state["port_kc"], self.today)
            found += new
            self.state["port_kc"] = {k: v for k, v in sorted(links.items())[-40:]}
            for paper in new:
                self.address("port_kc", addresses.in_agenda(" ".join(paper["sources"].values())))
        except Exception as e:  # noqa: BLE001 - one source must not stop the run; the fault is reported
            self.faults.append(f"Port KC: {store.squeeze(str(e))[:160]}")
        last = self.state.get("walled_at")
        if not last or self.now - datetime.fromisoformat(last) >= timedelta(hours=boards.WALLED_HOURS):
            try:
                new, faults = boards.walled_pass(self.state["walled"], self.today)
                found += new
                self.faults += faults
                self.state["walled_at"] = self.now.isoformat()
            except Exception as e:  # noqa: BLE001 - see above
                self.faults.append(f"EDC and kcmo.gov: {store.squeeze(str(e))[:160]}")
        for ev in self.agenda:
            lines = [i["title"] for i in ev["items"] if not i["file"] and len(i["title"]) > 40]
            if lines and not re.search(r"committee|^council$|business session", ev["body"], re.I):
                found.append({"id": f"AGENDA-{ev['event']}", "source": "board agenda", "body": ev["body"], "date": ev["date"],
                              "url": ev["url"], "sources": {f"{ev['body']} agenda {ev['date']}": "\n".join(lines)}})
        queue = self.state.setdefault("papers", [])
        waiting = {p["id"] for p in queue}
        queue += [p for p in found if p["id"] not in waiting and self.seen.get(p["id"], {}).get("mark") != self.paper_mark(p)]
        self.save()

    def split_all(self) -> None:
        queue = self.state.setdefault("papers", [])
        while queue:
            self.split(queue[0])
            queue.pop(0)
            self.save()

    @staticmethod
    def paper_mark(p: dict) -> str:
        return hashlib.sha256("|".join(p["sources"].values()).encode()).hexdigest()[:16]

    def split(self, paper: dict) -> None:
        """The items in one board paper. A project that is tracked gets the new paper, and does not become a second item.
        The model also sees the items that the owner stopped, because they must not come back under a new key."""
        known = [it for it in self.items.values() if (self.alive(it) or not it.get("track", True))
                 and not it.get("family") and not (it.get("closed") and it["source"] == "council")]
        hits, usd = judge.split(paper, known, self.caller)
        self.cost += usd
        ahead = paper["date"] >= self.day and paper["source"] != "zoning code page"
        clock = paper.get("time", "")
        line = (f"On the agenda: {vault.nice(paper['date'], clock)}, {paper['body']}" if ahead
                else f"In a paper of {paper['body']} from {vault.nice(paper['date'])}")
        named: set[str] = set()
        for hit in hits:
            it = self.items.get(hit["same_as"])
            if it is not None and not it.get("track", True):
                it.setdefault("log", []).append({"date": self.day, "text": f"{line}. The owner stopped this item, so it stays stopped"})
                continue
            if it is not None and it["source"] in ("council", "city engagement"):
                self.board_paper(it, paper, line, ahead)
                continue
            new = it is None
            if it is None:
                n = next(n for n in range(1, 1000) if f"{paper['id']}-{n}" not in self.items)
                it = {"key": f"{paper['id']}-{n}", "first_seen": self.day, "track": True, "read": "title", "log": [], "new": True, "sponsor": "",
                      "kind": "Board item", "source": paper["source"], "introduced": paper["date"], "url": paper["url"], "links": [],
                      **{f: hit[f] for f in ("mechanism", "importance", "position", "short", "reason", "title")}}
                self.items[it["key"]] = it
                self.count["new"] += 1
            if it.get("silent"):
                it.update(closed=False, silent=False, decided=None, result="", stage="")
            named.add(it["key"])
            it["last_action"] = paper["date"]
            it["sources"] = paper["sources"]
            it["links"] = [a for a in it.get("links") or [] if a["url"] != paper["url"]] + [
                {"name": f"{paper['body']}, {paper['date']}", "url": paper["url"], "board": True}]
            if ahead:
                it["stage"] = "on a board agenda"
                it["next"] = {"date": paper["date"], "time": clock, "body": paper["body"], "place": "", "url": paper["url"],
                              "kind": "board meeting", "source": "agenda"}
            else:                      # a later meeting of this item keeps its date, and `board_dates` closes one that passed
                it["stage"] = it.get("stage") or testimony.PAPER
                it.setdefault("next", None)
            it["last_line"] = f"{line}."
            if new:
                it["log"].append({"date": self.day, "text": line})
            else:
                self.tell(it, "hearing" if ahead else "paper", line)
            it["reread"] = "first" if new else "paper"
        if paper["source"] == "zoning code page":
            self.off_the_page(named)
        self.seen[paper["id"]] = {"mark": self.paper_mark(paper), "at": self.day, "in": bool(hits)}
        self.save()                    # the items first, because the mark says that they exist
        store.save("seen.json", self.seen)
        self.log(f"split {paper['id']}: {len(hits)} items, ${usd:.2f}")

    def off_the_page(self, named: set[str]) -> None:
        """End each code change that the city took off its list. A later list can name it again, and then it opens."""
        for it in self.items.values():
            if it.get("source") == "zoning code page" and not it.get("closed") and it["key"] not in named:
                it.update(closed=True, silent=True, decided=self.day, next=None, stage="off the city's list",
                          result="The city took it off its list of code changes in progress. The Council can have adopted it.")
                self.tell(it, "decided", it["result"])

    def board_paper(self, it: dict, paper: dict, line: str, ahead: bool) -> None:
        """A board has a paper on a plan that the Council or a comment page also has. That item keeps its own dates."""
        if any(a["url"] == paper["url"] for a in it.get("links") or []):
            return
        it.setdefault("links", []).append({"name": f"{paper['body']}, {paper['date']}", "url": paper["url"], "board": True})
        self.tell(it, "hearing" if ahead else "paper", line)
        if not it.get("closed"):
            it.setdefault("reread", "paper")

    def board_dates(self) -> None:
        """After a board meeting the item has no next date. The boards publish no result, so the note says that. The EDC calendar
        gives the next meeting of the board, and it can cancel one."""
        calendar = self.state["walled"].get("edc_meetings") or []
        for it in self.items.values():
            if it.get("source") not in BOARDS or it.get("closed") or not it.get("track", True):
                continue
            old, days = it.get("next") or {}, boards.meetings_of(it["key"], calendar)
            if old and old["date"] < self.day:
                it.update(next=None, stage=testimony.AFTER, last_line=f"It was on the agenda of {vault.nice(old['date'])}, {old['body']}. Look for the result in the minutes.")
                self.tell(it, "stage", it["last_line"])
            elif old and any(d["cancelled"] and d["date"] == old["date"] for d in days):
                it.update(next=None, stage=testimony.WAITS, last_line=f"The EDC calendar says that the meeting of {vault.nice(old['date'])} is cancelled.")
                self.tell(it, "off", it["last_line"])
            it["board_next"] = next((d for d in days if not d["cancelled"] and d["date"] >= self.day), None)

    # ------------------------------------------------------------ read in full

    def wants_reading(self, it: dict) -> bool:
        return bool(it.get("reread")) and (not it.get("closed") or it["reread"] == "first") and it.get("track", True) \
            and not it.get("family") and it.get("source") != "plan case" and int(str(vault.pick(it, "importance") or 0)) >= READ_FROM

    def sources(self, it: dict) -> dict[str, str]:
        if it.get("sources"):
            return dict(it["sources"])
        if it.get("page"):
            page = speak.sources(speak.page(it["page"], self.today))
            return page | {a["name"]: text for a in it.get("links") or [] if a.get("board") and (text := papers.read(a["url"])[0]).strip()}
        if it.get("source") in (*BOARDS, "zoning code page"):
            docs: dict[str, str] = {}
            for a in it.get("links") or []:              # Port KC has an agenda and a presentation for one meeting, and the link is one of the two
                day = next((d for d, urls in self.state["port_kc"].items() if a["url"] in urls.values()), "")
                docs.update({f"Port KC {name} {day}": url for name, url in self.state["port_kc"][day].items()} if day else {a["name"]: a["url"]})
            return {name: text for name, url in docs.items() if (text := papers.read(url)[0]).strip()}
        it["unopened"] = []
        _, text = city.text_of(it["id"])
        it["own_kind"] = city.own_kind(text)
        it["kind"] = it["own_kind"] or it["kind"]
        out = {"Ordinance text" if it["kind"] == "Ordinance" else f"{it['kind']} text": text}
        mail = testimony.letters(it.get("links") or [])
        links = sorted((a for a in it.get("links") or [] if a not in mail), key=lambda a: (not re.search(r"docket memo|fact sheet", a["name"], re.I), not a.get("board"), a["name"]))
        for a in links[:12]:
            body, how = papers.read(a["url"])
            if papers.mailed(body):
                papers.keep(a["url"], "")
                self.log(f"{it['key']}: \"{a['name']}\" is a letter to the city, so no model gets it")
            elif body.strip():
                out[a["name"]] = body
            else:
                self.log(f"{it['key']}: \"{a['name']}\" gave no text ({how})")
                if how.startswith("not available"):
                    it["unopened"].append(a["name"])
        return out

    def read(self, it: dict) -> None:
        """The full reading of one item. The owner's own words go with it."""
        why = it["reread"]
        before = it if it.get("read") == "full" else None
        texts = self.sources(it)
        got, usd = judge.read(it, texts, owner=it.get("owner", ""), before=before, caller=self.caller)
        with self.lock:
            self.cost += usd
            self.count["read"] += 1
            was = it.get("position")
            in_scope = got.pop("in_scope")
            change = got.pop("change")
            it.update(got)
            it.update(read="full", read_at=self.day)
            self.texts[it["key"]] = texts
            if before and (change or why == "text" or was != it["position"]):
                it["revision"] = it.get("revision", 0) + 1       # the draft of this item is then out of date
            it.pop("reread", None)
            it.pop("sources", None)
            if it.get("unopened") and it.get("tries", 0) < TRIES:
                it.update(reread="paper", tries=it.get("tries", 0) + 1)      # the next run opens it
            else:
                it.pop("tries", None)
            if not in_scope:
                it["importance"] = 1
                it["log"].append({"date": self.day, "text": "The full text has no effect on land value, land tax or land use"})
            if before:
                if why == "text":
                    self.tell(it, "text", f"The text changed. {change}".strip())
                elif change:
                    it["log"].append({"date": self.day, "text": change})
                if was != it["position"]:
                    self.tell(it, "view", f"MIST's view moved from {was} to {it['position']}. {change}".strip())
            self.log(f"read {it['key']} {it['short']}: weight {it['importance']}, {it['position']} ({it['confidence']}), ${usd:.2f}")

    def read_all(self, limit: int) -> None:
        todo = sorted((it for it in self.items.values() if self.wants_reading(it)),
                      key=lambda it: (-int(str(vault.pick(it, "importance") or 0)), (it.get("next") or {}).get("date") or "9"))

        def one(it: dict) -> None:
            self.read(it)
            self.save()

        self.each(one, todo[:limit])
        if len(todo) > limit:
            self.log(f"{len(todo) - limit} readings wait for the next run")

    # ------------------------------------------------------------ the testimony

    def draft(self, it: dict) -> None:
        """Write the testimony of one item. The papers come from the reading of this run, or from the cache."""
        old, letters = it.get("draft"), []
        if it.get("source") == "plan case":
            texts = {"The case record of the city": f"{it['title']}\nStatus: {it.get('status', '')}. Filed: {it.get('introduced', '')}.",
                     "The docket of the City Plan Commission": f"{it.get('request', '')} Staff view: {it.get('staff', '')}" if it.get("request") else ""}
        else:
            seen = dict(it)
            texts = self.texts.pop(it["key"], None) or self.sources(seen)
            it.update({k: seen[k] for k in ("kind", "own_kind") if k in seen})
            if it.get("source") == "council":
                letters = testimony.own(testimony.letters(city.attachments(it["id"])))
        noted, unsent = vault.own_words(it["key"])
        earlier = "\n\n".join(x for x in [*(papers.read(a["url"])[0] for a in letters), noted] if x)
        got, usd = testimony.write(it, texts, voice=vault.voice(), earlier=earlier, unsent=unsent, caller=self.caller)
        with self.lock:
            self.cost += usd
            self.count["drafts"] += 1
            if letters:
                it["sent"] = letters
            why = testimony.why_new(old or {}, it)
            it["draft"] = {**got, "wrote": (old or {}).get("wrote", ""), "at": self.day}
            words = len(got["text"].split())
            fault = " A check failed, so correct it first" if got["faults"] else ""
            self.tell(it, "draft", f"{f'New testimony draft, because {why}' if old else 'Testimony draft ready'} ({words} words).{fault}".rstrip("."))
            self.log(f"draft {it['key']} {it['short']}: {got['stance']}, {words} words, {len(got['faults'])} faults, ${usd:.2f}")

    def draft_all(self, limit: int, keys: Sequence[str] = ()) -> None:
        """Write each testimony that is wanted now, the nearest date first. `keys` leaves out all other items.

        A model that does not answer stops only the drafts: the updates of the city must still go out, and the next slot tries again.
        """
        for it in self.items.values():
            d = it.get("draft")
            if d and testimony.outdated(it):
                d["stale"], d["record"] = self.day, testimony.record(it)
                self.tell(it, "draft", f"The record changed after {'you sent' if testimony.sent(it) else 'you wrote'} your testimony, so read the text again")
        todo = sorted((it for it in self.items.values() if testimony.wanted(it) and (not keys or it["key"] in keys)),
                      key=lambda it: ((it.get("next") or {}).get("date") or "9", -int(str(vault.pick(it, "importance") or 0)), it["key"]))

        def one(it: dict) -> None:
            self.draft(it)
            self.save()

        try:
            self.each(one, todo[:limit])
        except judge.ModelDown as e:
            self.faults.append(f"testimony drafts: {e}")
        if len(todo) > limit:
            self.log(f"{len(todo) - limit} drafts wait for the next run")

    def address(self, body: str, mail: str) -> None:
        """Keep the testimony address that a paper of the body gives. A new one gets a line, because the links in a sent message are then wrong."""
        known = {"council": addresses.COUNCIL, "cpc": addresses.PLAN_COMMISSION, "port_kc": addresses.PORT_KC}[body]
        old = self.state["addresses"].get(body) or known
        if mail and mail != old:
            self.state["news"].append({"key": "", "kind": "lead", "at": self.day, "text": f"The testimony address changed from {old} to {mail}. The notes have the new one."})
        if mail:
            self.state["addresses"][body] = mail

    def find_addresses(self) -> None:
        """The address on the next committee agenda and on the docket of the City Plan Commission."""
        near = [e for e in sorted(self.agenda, key=lambda e: e["date"]) if "committee" in e["body"].lower() and e["url"].lower().endswith(".pdf") and not e["cancelled"]]
        if near:
            self.address("council", addresses.in_agenda(papers.read(near[0]["url"])[0]))
        self.address("cpc", (self.state["walled"].get("cpc") or {}).get("mail", ""))

    # ------------------------------------------------------------ after the readings

    def settle(self) -> None:
        """Decide which items get a note and where a testimony on each one goes, and announce the new ones."""
        found = {**(self.state["walled"].get("addresses") or {}), **self.state["addresses"]}
        for it in self.items.values():
            weight = int(str(vault.pick(it, "importance") or 0))
            fresh = it.pop("new", False)
            divided = weight >= 3 and bool((it.get("votes") or {}).get("nay"))
            floor = NOTE_CASE if it.get("source") == "plan case" else NOTE_OPEN
            if it.get("closed") and not it.get("note"):
                floor = 3 if divided else NOTE_CLOSED
            it["wants_note"] = bool(it.get("track", True) and not it.get("family") and (weight >= floor or it.get("my_position")))
            it["send"] = addresses.route(it, found) if it["wants_note"] and not it.get("closed") else {}
            old = old_file(it, self.today, self.state.get("dockets"))
            if old and not it.get("docket_note") and not it.get("family") and not self.quiet:
                self.state["news"].append({"key": it["key"], "kind": "old", "text": old, "at": self.day})
            it["docket_note"] = old
            if fresh:
                it["changed"] = self.day
                if not self.quiet and weight >= NOTE_OPEN and it.get("track", True) and not it.get("family"):
                    self.state["news"].append({"key": it["key"], "kind": "new", "text": it.get("reason", ""), "at": self.day})


# ---------------------------------------------------------------- one plan in many files

PART = re.compile(r"\b((?:Redevelopment )?Projects?(?: Areas?)?|Phases?)\s+(?:No\.?\s*)?(?:[A-Z]{1,2}\d{0,2}|\d{1,2}[A-Za-z]?|[IVX]+)(?:-\d)?(?=[\s,;.]|$)")


def skeleton(title: str) -> str:
    """The title without the letter or number of the project part."""
    return re.sub(r"\W+", " ", PART.sub(r"\1 #", title)).lower().strip()


def families(items: dict[str, dict]) -> None:
    """Files that are the parts of one plan get one lead. The lead has the note, and the others point at it."""
    groups: dict[str, list[dict]] = {}
    for it in items.values():
        it.pop("family", None)
        it.pop("parts", None)
        if it.get("source") == "council" and not it.get("closed") and PART.search(it["title"]):
            groups.setdefault(skeleton(it["title"]), []).append(it)
    for group in groups.values():
        if len(group) < 2:
            continue
        group.sort(key=lambda it: (not it.get("note"), it["key"]))
        for it in group[1:]:
            it["family"] = group[0]["key"]
        group[0]["parts"] = sorted(it["key"] for it in group[1:])


# ---------------------------------------------------------------- the semi-annual docket (Council Rule 7.07)

SAME_TITLE = 0.8
COMMITTEES = ("Finance", "Neighborhood", "Transportation", "Legal Review")


def committee(name: str) -> str:
    """The short committee name in a line. The scan of the docket reads some g as q."""
    line = name.lower().replace("q", "g")
    return next((c for c in COMMITTEES if c.lower() in line), "")


def boundary(today: date) -> date:
    """The nearest June 30 or December 31."""
    ends = [date(y, m, d) for y in (today.year - 1, today.year, today.year + 1) for m, d in ((6, 30), (12, 31))]
    return min(ends, key=lambda e: abs((e - today).days))


def old_file(it: dict, today: date, dockets: dict[str, dict] | None = None) -> str:
    """A sentence for an open Council file that the semi-annual docket can end, else an empty string."""
    end = boundary(today)
    old = date(end.year - 1, 12, 31) if end.month == 6 else date(end.year, 6, 30)
    if it.get("source") != "council" or it.get("closed") or it.get("stage") in city.CLOSED or not it.get("introduced"):
        return ""
    if abs((today - end).days) > 40 or date.fromisoformat(it["introduced"]) > old:
        return ""
    if (it.get("last_action") or "") > (end + timedelta(days=5)).isoformat():
        return ""
    rows = it.get("rows") or []
    names = [h.get("MatterHistoryActionBodyName") or "" for h in reversed(rows)]
    where = next((c for c in map(committee, names) if c), "")
    record = [f"{d['released'][where]} of {d['listed'][where]} ({d['month']})" for d in (dockets or {}).values() if d["listed"].get(where)]
    rate = f" The {where} committee released {' and '.join(record[-2:])}." if record else ""
    return (f"The file is more than six months old on {vault.nice(end.isoformat())}, so it goes on the semi-annual docket. "
            f"The committee keeps it for six more months or releases it, and a release ends it.{rate}")


DOCKET_ROW = re.compile(r"^\W*(\d{6})\b\s*(?:[-\u2013\u2014|]|Sponsor|$)")
HEADING = re.compile(r"committee|legal review", re.I)


def docket_rows(text: str) -> list[dict[str, str]]:
    """{file, committee, title} for each row of a list. A heading line names the committee of the rows below it."""
    out: list[dict[str, str]] = []
    here = ""
    for line in text.splitlines():
        row = DOCKET_ROW.match(line)
        if row:
            out.append({"file": row.group(1), "committee": here, "title": ""})
        elif HEADING.search(line) and len(line) < 90 and committee(line) and not re.search(r"substitute|sponsor|items recommended", line, re.I):
            here = committee(line)
        elif out and len(out[-1]["title"]) < 300 and not re.match(r"\W*(?:sponsor|(?:2nd |3rd )?committee substitute|as amended|\W*$)", line, re.I):
            out[-1]["title"] = store.squeeze(f"{out[-1]['title']} {line}")
    return out


def docket_files(rows: list[dict[str, str]]) -> dict[str, set[str]]:
    """Committee to file numbers."""
    out: dict[str, set[str]] = {}
    for r in rows:
        out.setdefault(r["committee"], set()).add(r["file"])
    return out


def semiannual(p: Pass, matters: list[dict]) -> None:
    """Read the clerk's Rule 7.07 notice when it arrives, and mark the tracked files that it can end."""
    done = p.state.setdefault("dockets", {})
    for m in sorted(matters, key=lambda m: m["MatterFile"]):
        if not re.search(r"semi-?annual docket", m.get("MatterTitle") or "", re.I) or m["MatterFile"] in done:
            continue
        listed: dict[str, set[str]] = {}
        released: dict[str, set[str]] = {}
        titles: dict[str, str] = {}
        for a in city.attachments(m["MatterId"]):
            text, _ = papers.read(a["url"])
            rows = docket_rows(text)
            goes = released if re.search(r"recommended for release", text[:600], re.I) else listed
            for c, files in docket_files(rows).items():
                goes.setdefault(c, set()).update(files)
            titles.update({r["file"]: r["title"][:200] for r in rows})
        if not listed and not released:
            p.faults.append(f"{m['MatterFile']}: the semi-annual docket gave no file numbers")
            continue
        day = m["MatterIntroDate"][:10]
        out = set().union(*released.values()) if released else set()
        kept = set().union(*listed.values()) - out if listed else set()
        done[m["MatterFile"]] = {
            "day": day, "month": f"{date.fromisoformat(day):%B %Y}", "files": sorted(kept | out), "titles": titles,
            "listed": {c: len(f | released.get(c, set())) for c, f in listed.items()},
            "released": {c: len(f) for c, f in released.items()} if not listed else {c: len(released.get(c, set())) for c in listed}}
        for k in sorted(out & set(p.items)):
            if not p.items[k].get("closed"):
                p.tell(p.items[k], "release", f"The committee recommends a release at the semi-annual docket (notice {m['MatterFile']}). That ends the file")
        for k in sorted(kept & set(p.items)):
            p.items[k].setdefault("log", []).append({"date": m["MatterIntroDate"][:10], "text": f"On the semi-annual docket, not released (notice {m['MatterFile']})"})


def on_docket(it: dict, files: set[str], titles: dict[str, str]) -> bool:
    """The file is on the clerk's list. A scan can misread one or two digits ("250714" as "200714"), so then the title decides.

    The title alone is not enough: the ordinances of all TIF plans have almost the same words.
    """
    if it["key"] in files:
        return True
    mine = it["title"].lower()[:200]
    for number, other in titles.items():
        if len(number) == len(it["key"]) and sum(a != b for a, b in zip(number, it["key"], strict=True)) <= 2:
            if difflib.SequenceMatcher(None, mine, other.lower(), autojunk=False).ratio() > SAME_TITLE:
                return True
    return False


def expire(p: Pass) -> int:
    """Forget the old files that are dead. The city leaves adopted and lost files of 2021 in "Agenda Ready".

    The clerk's docket lists each file that is more than six months old and not disposed of.
    A file of that age that is not on it, and that had no action since, is over.
    """
    lists = [d for d in p.state.get("dockets", {}).values() if d["listed"]]
    if not lists:
        return 0
    last = max(lists, key=lambda d: d["day"])
    end = boundary(date.fromisoformat(last["day"]))
    old = (date(end.year - 1, 12, 31) if end.month == 6 else date(end.year, 6, 30)).isoformat()
    dead = [k for k, it in p.items.items()
            if it.get("source") == "council" and not it.get("closed") and not it.get("note") and not it.get("my_position")
            and it.get("introduced", "9") <= old and (it.get("last_action") or "") < end.isoformat()
            and not on_docket(it, set(last["files"]), last.get("titles") or {})]
    for k in dead:
        del p.items[k]
    return len(dead)
