"""The Meetup mirror, through the meetup CLI of this repo.

INVARIANTS:
- The CLI runs as a subprocess under this interpreter. An import is not possible: the repo's
  boundary rule keeps each top-level tool on its own.
- Lists are read with the organizer cookie, because the group is private and a logged-out
  read gets no venue. ``public_view`` is the logged-out read. It can compare title and start.
- ``--start`` is a wall-clock time in the GROUP's timezone, whatever the event's own zone is.
- A venue goes over as the Meetup venue id from venues.json, never from Meetup's venue search
  (that search ranks by name, and its records go stale).
- On a published event, a new time or venue makes Meetup notify the members who RSVP'd
  (Meetup's help page "What notifications Meetup can send"). That page says the same of a
  cancelled event. A cancel here deletes the mirror. What Meetup sends for a delete was not
  measured, so the digest gives the RSVP count of each mirror that it removes.
- ``announce`` sends the group announcement (``meetup announce``). Meetup's help page
  "Announcing your events" asks for fifteen minutes between two announcements, and its
  Announce button leaves the event page seven days before the event. A GraphQL refusal comes
  back as ByHand, so the engine records it on the link and does not retry; an HTTP, login or
  network failure is a lane error as usual.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from typing import Any, Callable

from evsync.canon import Event, body, epoch, meetup_title, slug_in, wall
from evsync.config import HARNESS
from evsync.reconcile import Adapter, ByHand, LaneError, Remote

CLI = HARNESS / "meetup" / "bin" / "meetup"
Runner = Callable[[list[str], bool], "tuple[int, str, str]"]
OFFLINE_MARKS = ("urlopen error", "timed out", "gave no answer", "Connection reset", "Connection refused")


def run_cli(args: list[str], anon: bool = False) -> tuple[int, str, str]:
    cmd = [sys.executable, str(CLI), *(["--anon"] if anon else []), *args]
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
    except subprocess.TimeoutExpired:
        return 1, "", "the meetup CLI gave no answer in 120 s"
    return done.returncode, done.stdout, done.stderr


class Meetup(Adapter):
    name = "meetup"
    label = "Meetup"
    announces = True
    attends = True
    loud = ("start", "minutes", "venue")
    quiet = ("title", "description", "how_to_find_us")

    def __init__(self, cfg: dict[str, Any], venues: dict[str, dict[str, Any]], run: Runner = run_cli):
        super().__init__(cfg, venues)
        self.run = run
        self.group = str(cfg["group"])
        self.tz = str(cfg.get("timezone") or "America/Chicago")
        self._by_venue_id = {str(v["meetup_venue_id"]): place for place, v in venues.items() if v.get("meetup_venue_id")}

    def _call(self, args: list[str], anon: bool = False) -> tuple[int, Any, str]:
        code, out, err = self.run(args, anon)
        try:
            data = json.loads(out) if out.strip() else None
        except ValueError:
            data = None
        return code, data, (err or out).strip()

    def _error(self, what: str, code: int, err: str) -> LaneError:
        """3 = the login cookie is missing or refused. A 403 = the edge rule changed again.
        A transport error (the CLI prints the urllib reason) never reached Meetup."""
        offline = any(mark in err for mark in OFFLINE_MARKS)
        return LaneError(f"meetup {what}: {err[:200]}", stop=not offline and (code == 3 or "HTTP 403" in err),
                         offline=offline)

    def _json(self, args: list[str], anon: bool = False) -> Any:
        code, data, err = self._call(args, anon)
        if code != 0:
            raise self._error(args[0], code, err)
        return data

    def _remote(self, row: dict[str, Any]) -> Remote:
        venue_id = str((row.get("venue") or {}).get("id") or "")
        start = epoch(row["start"]) if row.get("start") else None
        end = epoch(row["end"]) if row.get("end") else None
        fields: dict[str, Any] = {
            "title": row.get("title"),
            "start": start,
            "minutes": (end - start) // 60 if start is not None and end is not None else None,
            "venue": self._by_venue_id.get(venue_id) or (f"meetup:{venue_id}" if venue_id else None),
        }
        complete = "description" in row
        if complete:
            fields["description"] = row.get("description") or ""
            fields["how_to_find_us"] = row.get("howToFindUs") or ""
        return Remote(
            id=str(row["id"]),
            status="draft" if row.get("status") == "DRAFT" else "published",
            fields=fields,
            url=row.get("url"),
            rsvps=row.get("going"),
            slug=slug_in(row.get("description")) if complete else None,
            complete=complete,
        )

    # -- what the engine asks ------------------------------------------------------------------

    def hold_reason(self, ev: Event) -> str | None:
        if not (self.venues.get(ev.place_id or "") or {}).get("meetup_venue_id"):
            return f"its venue ({ev.venue_label}) has no meetup_venue_id in venues.json"
        return None

    def want(self, ev: Event, doc: dict[str, Any] | None) -> dict[str, Any]:
        title = meetup_title(ev.title)
        return {
            "title": title,
            "start": ev.start,
            "minutes": ev.minutes,
            "venue": ev.place_id,
            "description": body(ev, doc, markdown=False, shown_title=title),
            "how_to_find_us": ev.venue_note,
        }

    def list_remote(self) -> list[Remote]:
        rows = self._json(["group-events", self.group, "--json", "--limit", "500"]) or []
        rows += self._json(["group-events", self.group, "--drafts", "--json", "--limit", "500"]) or []
        return [self._remote(r) for r in rows]

    def detail(self, remote: Remote) -> Remote:
        """The same event with its text. A draft's text cannot be read back, so a draft comes
        back as it is, marked complete so that nobody asks again."""
        code, data, err = self._call(["event", remote.id, "--json"])
        if code == 0 and isinstance(data, dict):
            full = self._remote(data)
            full.status = remote.status if data.get("status") not in ("DRAFT", "ACTIVE") else full.status
            return full
        if code == 1 and "no event with id" in err:
            return Remote(remote.id, remote.status, dict(remote.fields), remote.url, remote.rsvps, remote.slug, True)
        raise self._error(f"event {remote.id}", code, err)

    def fetch(self, remote_id: str) -> Remote | None:
        for r in self.list_remote():
            if r.id == remote_id:
                return r
        return None

    def create(self, ev: Event, want: dict[str, Any]) -> Remote:
        venue_id = str(self.venues[want["venue"]]["meetup_venue_id"])
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "description.txt")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(want["description"])
            args = ["create-event", self.group, "--title", want["title"], "--start", wall(want["start"], self.tz),
                    "--duration", f"PT{want['minutes']}M", "--venue", venue_id, "--desc-file", path, "--json"]
            if want.get("how_to_find_us"):
                args += ["--how-to-find-us", want["how_to_find_us"]]
            made = (self._json(args) or {}).get("event") or {}
        if not made.get("id"):
            raise LaneError("meetup create-event gave no event id")
        return self._written(made)

    def _written(self, node: dict[str, Any]) -> Remote:
        """The mutation's own answer (raw GraphQL names), as a Remote."""
        return self._remote({
            "id": node.get("id"), "title": node.get("title"), "start": node.get("dateTime"),
            "end": node.get("endTime"), "url": node.get("eventUrl"), "status": node.get("status"),
            "venue": node.get("venue"),
        })

    def update(self, remote: Remote, changes: dict[str, Any], want: dict[str, Any], ev: Event) -> None:
        args = ["edit-event", remote.id, "--json"]
        with tempfile.TemporaryDirectory() as td:
            if "title" in changes:
                args += ["--title", changes["title"]]
            if "start" in changes:
                args += ["--start", wall(changes["start"], self.tz)]
            if "minutes" in changes:
                args += ["--duration", f"PT{changes['minutes']}M"]
            if "venue" in changes:
                args += ["--venue", str(self.venues[changes["venue"]]["meetup_venue_id"])]
            if "how_to_find_us" in changes:
                args += ["--how-to-find-us", changes["how_to_find_us"]]
            if "description" in changes:
                path = os.path.join(td, "description.txt")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(changes["description"])
                args += ["--desc-file", path]
            self._json(args)

    def publish(self, remote: Remote) -> None:
        self._json(["publish", remote.id, "--yes", "--json"])

    def cancel(self, remote: Remote, title: str) -> str:
        done = self._json(["delete-event", remote.id, "--yes", "--json"]) or {}
        if not done.get("success"):
            raise LaneError(f"meetup delete-event {remote.id} did not report success")
        return "deleted the Meetup event"

    def announce(self, remote: Remote) -> None:
        code, _, err = self._call(["announce", remote.id, "--yes", "--json"])
        if code == 0:
            return
        failed = self._error(f"announce {remote.id}", code, err)
        if failed.stop or failed.offline or "HTTP " in err:
            raise failed
        raise ByHand(f"Meetup refused the announcement: {err[:200]}")

    def attend(self, remote: Remote) -> bool:
        code, _, err = self._call(["rsvp", remote.id, "yes", "--yes", "--json"])
        if code == 0:
            return True
        if "RSVP'd to a lot of events" in err or "try again later" in err.lower():
            return False
        raise self._error(f"rsvp {remote.id}", code, err)

    def public_view(self, remote_id: str) -> dict[str, Any] | None:
        rows = self._json(["group-events", self.group, "--json", "--limit", "500"], anon=True) or []
        for row in rows:
            if str(row.get("id")) == remote_id:
                return {"title": row.get("title"), "start": epoch(row["start"]) if row.get("start") else None}
        return None
