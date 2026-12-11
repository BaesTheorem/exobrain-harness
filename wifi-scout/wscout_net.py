"""HTTP for wifi-scout: the standard library only, a timeout on every call, and no exceptions.

A failed call is a Resp with status 0 and the reason in `error`. A caller
treats that as "no answer this run", never as a crash, because the laptop is
frequently on a network that drops (a cafe, a phone hotspot).
"""

from __future__ import annotations

import gzip
import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

from wscout_paths import API_UA, offline


@dataclass
class Resp:
    url: str
    status: int = 0
    body: bytes = b""
    error: str = ""

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")

    def json(self) -> Any:
        try:
            return json.loads(self.body)
        except ValueError:
            return None


def http(url: str, *, params: dict | None = None, data: bytes | dict | None = None, headers: dict | None = None,
         timeout: float = 30.0, ua: str = API_UA) -> Resp:
    """GET, or POST when `data` is given. A dict in `data` is sent as a form."""
    if params:
        url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    if offline():
        return Resp(url, error="offline (WIFI_SCOUT_OFFLINE=1)")
    if isinstance(data, dict):
        data = urllib.parse.urlencode(data).encode()
    h = {"User-Agent": ua, "Accept": "*/*"}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read()
            # Some servers send gzip to a client that did not ask for it.
            if body[:2] == b"\x1f\x8b":
                try:
                    body = gzip.decompress(body)
                except (OSError, EOFError):
                    pass
            return Resp(url, r.status, body)
    except urllib.error.HTTPError as e:
        try:
            body = e.read()
        except OSError:
            body = b""
        return Resp(url, e.code, body, f"HTTP {e.code}")
    except (urllib.error.URLError, OSError, ValueError) as e:
        return Resp(url, error=f"{type(e).__name__}: {e}"[:200])


def get_json(url: str, **kw: Any) -> Any:
    """The decoded JSON body, or None for every kind of failure."""
    r = http(url, **kw)
    return r.json() if r.ok else None
