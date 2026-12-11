"""Paths, the clock and the disk cache for wifi-scout.

Every path that a test must be able to move is read from the environment at
call time, never at import. WIFI_SCOUT_STATE_DIR moves the state folder.
WIFI_SCOUT_OFFLINE=1 stops every network call (the test suite sets it).

State layout (all of it is outside the repo, none of it is committed):

    venues.json          the venue list (OpenStreetMap + venues added by hand)
    evidence/<id>.json   one evidence file for each venue, written by `scan`
    measurements.jsonl   on-site ground truth, written by `measure`
    cache/               raw answers from each source, with the fetch time
    ookla.sqlite         speed tiles for the regions that were pulled
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent
HARNESS = ROOT.parent

# Sent to APIs that ask a client to name itself. It names the project, never the user.
API_UA = "exobrain-harness/1.0 (+https://github.com/BaesTheorem/exobrain-harness)"

DAY = 86400.0


def state_dir() -> Path:
    d = Path(os.environ.get("WIFI_SCOUT_STATE_DIR") or Path.home() / "Library/Application Support/exobrain/wifi-scout")
    d.mkdir(parents=True, exist_ok=True)
    return d


def cache_dir() -> Path:
    d = state_dir() / "cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def offline() -> bool:
    return os.environ.get("WIFI_SCOUT_OFFLINE") == "1"


def now() -> float:
    return time.time()


def iso(ts: float | None = None) -> str:
    return datetime.fromtimestamp(now() if ts is None else ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(text: str) -> float | None:
    """Epoch seconds from an ISO date or date-time. None when the text is not a date."""
    if not text:
        return None
    t = text.strip().replace("Z", "+00:00")
    for candidate in (t, t + "T00:00:00+00:00"):
        try:
            d = datetime.fromisoformat(candidate)
        except ValueError:
            continue
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.timestamp()
    return None


def write_atomic(path: Path, text: str) -> None:
    """Write through a temporary file in the same folder, then rename.

    A run that stops at sleep or power loss leaves the previous good file.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write_json(path: Path, obj: Any) -> None:
    write_atomic(path, json.dumps(obj, indent=1, ensure_ascii=False, sort_keys=True))


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:80] or "x"


class Cached:
    """One cached answer: the data, when it was fetched, and whether it is past its age limit."""

    def __init__(self, data: Any, at: float, stale: bool):
        self.data, self.at, self.stale = data, at, stale

    @property
    def ok(self) -> bool:
        return self.data is not None

    @property
    def age_days(self) -> float:
        return (now() - self.at) / DAY if self.at else 0.0


def cached(key: str, max_age_days: float, fetch: Callable[[], Any], refresh: bool = False) -> Cached:
    """The cached answer for `key`, or a new one from `fetch()`.

    `fetch` returns None for "no answer" (offline, timeout, bad reply). In that
    case an old answer is returned with `stale` set, so one missed fetch does
    not erase evidence. A None answer is never written to the cache.
    """
    path = cache_dir() / (slug(key) + ".json")
    old = read_json(path)
    if old and not refresh and (now() - old.get("at", 0)) < max_age_days * DAY:
        return Cached(old.get("data"), old.get("at", 0), False)
    data = None if offline() else fetch()
    if data is not None:
        write_atomic(path, json.dumps({"at": now(), "key": key, "data": data}, ensure_ascii=False))
        return Cached(data, now(), False)
    if old:
        return Cached(old.get("data"), old.get("at", 0), True)
    return Cached(None, 0.0, True)
