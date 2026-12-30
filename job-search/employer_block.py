"""Employers Alex does not want to see, from any lane.

The list is the gitignored state/employer-blocklist.json, because it shows where
Alex does not apply and why. Shape (state/employer-blocklist.example.json):

    {"<employer name>": {"why": "reason", "added": "YYYY-MM-DD", "hosts": ["careers.example.com"]}}

A name matches whole words at the start of the company field, so "acme" blocks
"Acme Health" and "Acme Corp" but not "Acmeworks" or "Data for Acme". `hosts` blocks
an apply URL on that host. Job titles and JD text are never read, because a
blocked employer can also be the name of a product. A missing file blocks nothing.
"""
from __future__ import annotations

import json
import re
import urllib.parse
from pathlib import Path
from typing import Any

# Standard library only: the lanes run under interpreters without PyYAML (jobprofile needs it).
BLOCKLIST = Path(__file__).resolve().parent / "state" / "employer-blocklist.json"


def load() -> dict[str, dict[str, Any]]:
    return json.loads(BLOCKLIST.read_text(encoding="utf-8")) if BLOCKLIST.exists() else {}


def blocked(company: str = "", url: str = "", rules: dict[str, dict[str, Any]] | None = None) -> str | None:
    """The name of the rule that blocks this employer or apply URL, or None."""
    rules = load() if rules is None else rules
    name = " ".join(re.sub(r"[^a-z0-9&]+", " ", company.lower()).split())
    host = (urllib.parse.urlsplit(url.strip().lower()).hostname or "") if url else ""
    for key, rule in rules.items():
        if name and re.match(rf"(the )?{re.escape(key.lower())}\b", name):
            return key
        if host and host in rule.get("hosts", []):
            return key
    return None
