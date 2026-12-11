"""HTTP for the news tools.

Two clients, for two kinds of host:

- fetch(): news sites. Many of them answer 403 to a script with a default TLS
  fingerprint (the audit of 2026-12-11 found 709 of 4,417 cited URLs behind
  such a wall, and 677 of those answered 200 to a browser fingerprint). So
  fetch() uses curl_cffi with a browser fingerprint when it is installed, and
  urllib otherwise. A wall can also depend on which browser profile calls
  (senate.gov gave a script challenge to the newest Chrome profile and the
  full page to an older one), so fetch() tries the profiles in PROFILES in
  order and keeps the first answer that is not a wall. A page that no
  profile can read comes back with `walled` set: the caller reports it as
  "not checkable", never as dead.
- api_json(): documented public APIs (Polymarket, Manifold, Metaculus, the
  Federal Register). They get the project User-Agent.

Neither call raises. A failure is a Resp with status 0 and the reason in
`error`, so a caller treats "offline" as a deferral and not as a crash.

NEWS_OFFLINE=1 makes every call fail at once. The test suite sets it, so a
test that reaches for the network gets status 0 instead of a real request.
"""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable
from urllib.parse import urlparse

from news_paths import API_UA

BROWSER_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
DEAD = {404, 410}
WALLED = {401, 402, 403, 406, 429, 451, 202}
PROFILES = ("chrome", "chrome131", "safari")
# Text that a bot wall sends with status 200 in place of the page.
CHALLENGE = ("sec-if-cpt-container", "captcha-delivery.com", "cf-challenge", "challenge-platform", "px-captcha",
             "Pardon Our Interruption", "Access to this page has been denied")


@dataclass
class Resp:
    url: str
    status: int = 0
    text: str = ""
    final_url: str = ""
    error: str = ""
    headers: dict = field(default_factory=dict)
    walled: bool = False

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 400 and not self.walled

    @property
    def kind(self) -> str:
        """ok | dead | walled | no-answer | other."""
        return "walled" if self.walled else classify(self.status)

    def json(self) -> Any:
        try:
            return json.loads(self.text)
        except ValueError:
            return None


def offline() -> bool:
    return os.environ.get("NEWS_OFFLINE") == "1"


def host_of(url: str) -> str:
    h = urlparse(url).netloc.lower()
    return h[4:] if h.startswith("www.") else h


def classify(status: int) -> str:
    """ok | dead | walled | no-answer | other, from an HTTP status."""
    if 200 <= status < 400:
        return "ok"
    if status in DEAD:
        return "dead"
    if status in WALLED:
        return "walled"
    if status == 0:
        return "no-answer"
    return "other"


def _urllib_get(url: str, timeout: float, ua: str) -> Resp:
    req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept": "*/*", "Accept-Language": "en-US,en;q=0.8"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read(4_000_000)
            charset = r.headers.get_content_charset() or "utf-8"
            return Resp(url, r.status, raw.decode(charset, "replace"), r.geturl(), headers=dict(r.headers))
    except urllib.error.HTTPError as e:
        return Resp(url, e.code, "", url, error=str(e.reason))
    except Exception as e:  # noqa: BLE001 - every network failure is one outcome here
        return Resp(url, 0, "", url, error=f"{type(e).__name__}: {e}"[:200])


def is_challenge(status: int, text: str) -> bool:
    """True when the answer is a bot wall and not the page."""
    if status in WALLED:
        return True
    if 200 <= status < 300 and len(text) < 20_000:
        return any(mark in text for mark in CHALLENGE)
    return False


def fetch(url: str, timeout: float = 15.0) -> Resp:
    """GET a web page with a browser TLS fingerprint. Never raises."""
    if offline():
        return Resp(url, 0, error="NEWS_OFFLINE=1")
    try:
        from curl_cffi import requests as cr  # type: ignore[import-not-found]
    except ImportError:
        r = _urllib_get(url, timeout, BROWSER_UA)
        r.walled = is_challenge(r.status, r.text)
        return r
    last = Resp(url, 0, "", url, error="no profile ran")
    for profile in PROFILES:
        try:
            r = cr.get(url, impersonate=profile, timeout=timeout, allow_redirects=True)  # type: ignore[arg-type]
        except Exception as e:  # noqa: BLE001 - every network failure is one outcome here
            last = Resp(url, 0, "", url, error=f"{type(e).__name__}: {e}"[:200])
            if "impersonat" in str(e).lower():
                continue                    # this curl_cffi build does not know the profile
            return last                     # DNS, timeout, refused: another profile cannot help
        text = r.text if r.status_code < 400 else ""
        last = Resp(url, r.status_code, text, str(r.url), headers=dict(r.headers))
        last.walled = is_challenge(r.status_code, text)
        if not last.walled:
            return last
    if last.walled:
        # One more client: some hosts wall browser fingerprints and answer a plain request.
        plain = _urllib_get(url, timeout, BROWSER_UA)
        if plain.ok and not is_challenge(plain.status, plain.text):
            return plain
        last.text = ""
    return last


def api_json(url: str, timeout: float = 15.0, tries: int = 2) -> Any:
    """GET a public JSON API. Returns the parsed body, or None on any failure."""
    if offline():
        return None
    for attempt in range(tries):
        r = _urllib_get(url, timeout, API_UA)
        if r.ok:
            return r.json()
        if r.status in DEAD or r.status == 400:
            return None
        if attempt + 1 < tries:
            time.sleep(1.5)
    return None


def fetch_many(urls: Iterable[str], workers: int = 6, per_host: int = 2, timeout: float = 15.0,
               fn: Callable[[str, float], Resp] | None = None) -> dict[str, Resp]:
    """Fetch many URLs with a cap for each host. Returns url -> Resp."""
    todo = list(dict.fromkeys(urls))
    gates: dict[str, threading.Semaphore] = {}
    lock = threading.Lock()
    call = fn or fetch

    def one(u: str) -> tuple[str, Resp]:
        h = host_of(u)
        with lock:
            gate = gates.setdefault(h, threading.Semaphore(per_host))
        with gate:
            return u, call(u, timeout)

    if not todo:
        return {}
    with ThreadPoolExecutor(max_workers=workers) as ex:
        return dict(ex.map(one, todo))
