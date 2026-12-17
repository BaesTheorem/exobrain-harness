"""Read Luma's public side. No login cookie is used anywhere in this module.

INVARIANTS:
- The calendar feed is paged (``has_more``, ``next_cursor``). A reader that stops at the first
  page makes every later event look cancelled, so this one follows the cursor to the end and
  raises when it cannot get there. A raise stops the whole run before any write.
- ``event/get`` by api_id is the cancel evidence. A cancelled event answers HTTP 400 with code
  ``event-deleted``. An id that never existed answers HTTP 404. A live event answers HTTP 200
  with the same data as the event page (checked 2026-11-29 on a private test event).
- The feed has no "changed at" field, so a change to an event's text shows only in
  ``event/get``. The text is read at most once in ``DOC_TTL`` for each event.
- Luma's edge accepts this tool's own User-Agent (checked 2026-11-29).
- A text that cannot be read is not an empty text. ``doc`` raises then, unless it holds an
  older copy. If it gave back nothing, the engine would take that for a change on Luma and
  write a mirror's text away.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from evsync.canon import Event, from_entry
from evsync.config import UA

API = "https://api.luma.com"
DOC_TTL = 20 * 3600
Fetch = Callable[[str], "tuple[int, bytes]"]

LIVE, CANCELLED, MISSING, UNKNOWN = "live", "cancelled", "missing", "unknown"


class FeedError(Exception):
    """Luma could not be read in full. Nothing downstream may run on a partial read."""

    def __init__(self, message: str, *, offline: bool = False):
        super().__init__(message)
        self.offline = offline  # the request did not reach Luma (no network, DNS, timeout)


def http_get(url: str, timeout: float = 30.0) -> tuple[int, bytes]:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise FeedError(f"GET {url.split('?')[0]}: {e}", offline=True) from e


class Luma:
    def __init__(self, calendar: str, *, fetch: Fetch = http_get, cache_path: Path | None = None,
                 now: int = 0, max_pages: int = 10, gap: float = 0.0):
        self.gap = gap
        self.calendar = calendar
        self.fetch = fetch
        self.cache_path = cache_path
        self.now = now
        self.max_pages = max_pages
        self._docs: dict[str, dict[str, Any]] = {}
        if cache_path and cache_path.exists():
            try:
                self._docs = json.loads(cache_path.read_text(encoding="utf-8"))
            except ValueError:
                self._docs = {}

    def _json(self, url: str) -> tuple[int, dict[str, Any]]:
        status, raw = self.fetch(url)
        try:
            payload = json.loads(raw)
        except ValueError:
            payload = {}
        return status, payload if isinstance(payload, dict) else {}

    def future(self) -> list[Event]:
        """Every event on the calendar that has not ended, soonest first."""
        seen: dict[str, Event] = {}
        cursor = None
        for _ in range(self.max_pages):
            url = (f"{API}/calendar/get-items?calendar_api_id={urllib.parse.quote(self.calendar)}"
                   "&period=future&pagination_limit=100")
            if cursor:
                url += "&pagination_cursor=" + urllib.parse.quote(cursor)
            status, payload = self._json(url)
            entries = payload.get("entries")
            if status != 200 or not isinstance(entries, list):
                raise FeedError(f"the Luma calendar feed answered HTTP {status} without an entries list")
            for entry in entries:
                try:
                    ev = from_entry(entry)
                except (KeyError, TypeError, ValueError) as e:
                    raise FeedError(f"the Luma calendar feed has an entry this reader cannot parse: {e!r}") from e
                seen[ev.api_id] = ev
            if not payload.get("has_more"):
                return sorted(seen.values(), key=lambda e: (e.start, e.api_id))
            cursor = payload.get("next_cursor")
            if not cursor:
                raise FeedError("the Luma calendar feed says has_more and gives no cursor")
        raise FeedError(f"the Luma calendar feed did not end after {self.max_pages} pages")

    def state(self, api_id: str) -> tuple[str, dict[str, Any]]:
        """(LIVE, data), (CANCELLED, {}), (MISSING, {}) or (UNKNOWN, {}) for one api_id."""
        try:
            status, payload = self._json(f"{API}/event/get?event_api_id={urllib.parse.quote(api_id)}")
        except FeedError:
            return UNKNOWN, {}
        if status == 200 and (payload.get("event") or {}).get("api_id") == api_id:
            return LIVE, payload
        if status == 400 and payload.get("code") == "event-deleted":
            return CANCELLED, {}
        if status == 404:
            return MISSING, {}
        return UNKNOWN, {}

    def doc(self, ev: Event) -> dict[str, Any] | None:
        """The event's rich text (a ProseMirror document), or None when it cannot be read."""
        key = ev.doc_id or ev.api_id
        cached = self._docs.get(key)
        if cached and self.now - int(cached.get("at") or 0) < DOC_TTL:
            return cached.get("doc")
        if self._docs and self.gap:
            time.sleep(self.gap)  # a calendar can hold a year of events; do not ask in one burst
        state, payload = self.state(key)
        if state != LIVE:
            if cached:
                return cached.get("doc")
            raise FeedError(f"the text of {ev.title} ({key}) could not be read from Luma ({state})")
        doc = payload.get("description_mirror")
        self._docs[key] = {"at": self.now, "doc": doc if isinstance(doc, dict) else None}
        return self._docs[key]["doc"]

    def save_cache(self, keep: set[str]) -> None:
        """Write the text cache, dropping events that left the calendar."""
        if not self.cache_path:
            return
        self._docs = {k: v for k, v in self._docs.items() if k in keep}
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.cache_path.parent, prefix=".docs-", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(self._docs, fh)
        os.replace(tmp, self.cache_path)
