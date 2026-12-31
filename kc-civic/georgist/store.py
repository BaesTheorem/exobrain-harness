"""Where georgist-watch keeps its data, and how it writes it.

Everything is JSON in kc-civic/data/georgist/ (gitignored):

    items.json   one object for each tracked item, by key
    seen.json    one short object for each record that was sorted, by key
    state.json   cursors, the last success times, the agenda cache, the reminders that went out
    runs.jsonl   one line for each run
    files/       text of the attachments and board papers that a run read

INVARIANTS:
- Each file is written to a temporary name and moved into place, so a run that
  stops at sleep or power loss leaves the last good copy.
- A cursor or a success time moves only after the work that it covers is on disk.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Chicago")
ROOT = Path(__file__).resolve().parent.parent
HARNESS = ROOT.parent
RUBRIC = ROOT / "georgist-rubric.md"
LENS = ROOT / "data" / "lens.md"


def data_dir() -> Path:
    """GEORGIST_DATA moves the whole store, so a test or a replay cannot touch the live one."""
    return Path(os.environ.get("GEORGIST_DATA") or ROOT / "data" / "georgist")


def now() -> datetime:
    """Local time. GEORGIST_NOW sets the clock for a test."""
    fixed = os.environ.get("GEORGIST_NOW")
    return datetime.fromisoformat(fixed).replace(tzinfo=TZ) if fixed else datetime.now(TZ)


def load(name: str, default: Any) -> Any:
    p = data_dir() / name
    if not p.exists():
        return default
    return json.loads(p.read_text(encoding="utf-8"))


def write_text(path: Path, text: str) -> bool:
    """Write only when the content changes. True when it wrote."""
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)
    return True


def save(name: str, value: Any) -> None:
    write_text(data_dir() / name, json.dumps(value, indent=1, ensure_ascii=False, sort_keys=True) + "\n")


def append_line(name: str, value: dict) -> None:
    p = data_dir() / name
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(value, ensure_ascii=False, sort_keys=True) + "\n")


def squeeze(text: str | None) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


DASHES = re.compile(r"\s*[\u2013\u2014]\s*")


def plain(text: str | None) -> str:
    """Model prose for the vault: one line, and no long dashes (house style)."""
    t = squeeze(text)
    t = re.sub(r"(?<=\d)[\u2013\u2014](?=\d)", " to ", t)
    return DASHES.sub(", ", t).replace(" ,", ",")
