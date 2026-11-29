"""The ledger: which mirror belongs to which Luma event, and what was last written there.

INVARIANTS:
- One JSON file, replaced atomically. The CLI holds data/lock, so there is one writer.
- A link's ``sent`` is what this tool last wrote there (for an adopted mirror, what Luma said
  at adoption). ``seen`` is what the platform showed right after. Later, platform != ``seen``
  is a hand edit on the mirror, and Luma != ``sent`` is a change on Luma. The two stay apart
  so that a hand edit to a title or a text survives.
- A ``creating`` row is saved before the platform is asked to create anything. If the run dies
  between the create and the next save, that row makes the next run look for the mirror
  before it creates one.
- actions.jsonl only grows. It is the record of every write this tool made.
"""

from __future__ import annotations

import copy
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Iterator

from evsync.canon import Event, iso_z

LIVE_STATES = ("draft", "published")
KEEP_DAYS = 120


class Ledger:
    def __init__(self, path: Path | None, data: dict[str, Any] | None = None):
        self.path = path
        self.data: dict[str, Any] = data or {}
        self.data.setdefault("version", 1)
        for key in ("events", "lanes", "reported", "pace"):
            self.data.setdefault(key, {})

    @classmethod
    def load(cls, path: Path) -> Ledger:
        if path.exists():
            return cls(path, json.loads(path.read_text(encoding="utf-8")))
        return cls(path)

    def clone(self) -> Ledger:
        """A copy in memory for ``plan``: every change stays in the copy."""
        return Ledger(None, copy.deepcopy(self.data))

    def save(self, now: int | None = None) -> None:
        if self.path is None:
            return
        if now is not None:
            cutoff = iso_z(now - KEEP_DAYS * 86400)
            self.data["events"] = {k: v for k, v in self.data["events"].items() if v.get("start", "9") >= cutoff}
            self.data["reported"] = {k: v for k, v in self.data["reported"].items() if v >= cutoff}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".ledger-", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(self.data, fh, indent=1, sort_keys=True)
            fh.write("\n")
        os.replace(tmp, self.path)

    def log(self, **record: Any) -> None:
        if self.path is None:
            return
        with (self.path.parent / "actions.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, sort_keys=True) + "\n")

    # -- events and links ----------------------------------------------------------------------

    def record(self, ev: Event) -> dict[str, Any]:
        rec = self.data["events"].setdefault(ev.api_id, {"targets": {}})
        rec.update(slug=ev.slug, title=ev.title, start=iso_z(ev.start), timezone=ev.timezone)
        return rec

    def link(self, api_id: str, target: str) -> dict[str, Any] | None:
        return ((self.data["events"].get(api_id) or {}).get("targets") or {}).get(target)

    def put(self, ev: Event, target: str, **fields: Any) -> dict[str, Any]:
        link = self.record(ev)["targets"].setdefault(target, {"sent": {}, "seen": {}})
        link.update(fields)
        return link

    def links(self, target: str | None = None) -> Iterator[tuple[str, dict[str, Any], str, dict[str, Any]]]:
        """(api_id, event record, target, link) for every link, or for one target."""
        for api_id, rec in self.data["events"].items():
            for name, link in (rec.get("targets") or {}).items():
                if target is None or name == target:
                    yield api_id, rec, name, link

    def lane(self, target: str) -> dict[str, Any]:
        return self.data["lanes"].setdefault(target, {"state": "ok", "fails": 0})

    def once(self, key: str, now: int) -> bool:
        """True the first time ``key`` comes up. A report then goes out one time only."""
        if key in self.data["reported"]:
            return False
        self.data["reported"][key] = iso_z(now)
        return True

    def forget(self, prefix: str) -> None:
        for key in [k for k in self.data["reported"] if k.startswith(prefix)]:
            del self.data["reported"][key]
