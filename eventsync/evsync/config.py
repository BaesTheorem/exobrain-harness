"""Paths and settings.

Group ids, hosts and pace are in config.json, and the public venues are in venues.json. Both
files are tracked. Login tokens, the browser profile, the ledger and the traces are under
secrets/ and data/, which are gitignored (each has a README).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent.parent  # eventsync/
HARNESS = HERE.parent
CONFIG_PATH = HERE / "config.json"
VENUES_PATH = HERE / "venues.json"
SECRETS = HERE / "secrets"
UA = "exobrain-harness/1.0 (+https://github.com/BaesTheorem/exobrain-harness)"


def data_dir() -> Path:
    return Path(os.environ.get("EVENTSYNC_DATA") or HERE / "data")


def load(path: Path = CONFIG_PATH) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def venues(path: Path = VENUES_PATH) -> dict[str, dict[str, Any]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {k: v for k, v in raw.items() if not k.startswith("_")}
