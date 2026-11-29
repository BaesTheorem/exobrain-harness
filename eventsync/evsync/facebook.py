"""The Facebook Page lane. Meta has no API that creates an event, so this drives the site in
a real browser, as the Page, at a human pace.

INVARIANTS (Facebook flagged this account for automated activity on 2026-10-24, after a
different tool read Marketplace in bulk through its cookies):
- One browser profile, kept for this lane alone (data/profiles/facebook). The owner signs in
  to it by hand one time. No cookie is copied in from another browser after that.
- Real Chrome through patchright, headless, with a plain Chrome identity: the user agent and
  the client hints change together. No window opens during a run.
- The lane runs only on the home network with the VPN off, inside the daytime hours in
  config.json. A login from a new address is itself a signal.
- Pace: one new event a day, in one of the day's runs, picked by the date. A weekly series
  stays ``series_ahead`` instances ahead, and a one-off goes up ``oneoff_lead_days`` before
  it. A time correction or a cancel does not wait for the day's pick (one of those a day).
- The only pages opened are the home page, the Page, and the event forms. No feed is read,
  no GraphQL call is replayed, and nothing is fetched outside the browser.
- What exists on Facebook is known from the ledger alone. This lane never lists the Page's
  events to find out.
- Circuit breaker: a login wall, a checkpoint, a captcha, or text about limits or unusual
  activity stops the lane at once and raises a stop error. No retry, and no answer to a
  challenge. The lane stays stopped until the owner looks and runs `eventsync probe facebook`.
- A control that is not found by its role and label stops the run before submit. Nothing is
  clicked by position.
"""

from __future__ import annotations

import hashlib
import json
import platform
import random
import re
import subprocess
import time
import urllib.request
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator
from zoneinfo import ZoneInfo

from evsync import config
from evsync.canon import Event, body, series_key
from evsync.ledger import LIVE_STATES, Ledger
from evsync.reconcile import Adapter, ByHand, LaneError, Remote

HOME = "https://www.facebook.com/"
WALL_URL = ("/checkpoint", "/login", "/recover", "/two_step_verification", "/captcha", "/privacy/consent")
WALL_TEXT = (
    "temporarily blocked", "you can't use this feature right now", "we limit how often",
    "confirm your identity", "unusual activity", "security check", "enter the characters you see",
    "your account has been locked", "suspect automated", "to prevent any misuse", "log in to continue",
)
RUN_HOURS = ((0, 12), (12, 16), (16, 24))  # which of the day's three scheduled runs this is


def profile_dir() -> Path:
    return config.data_dir() / "profiles" / "facebook"


def trace_dir() -> Path:
    return config.data_dir() / "fb-trace"


# -- where and when the lane may run -----------------------------------------------------------


def gateway_mac() -> str | None:
    """The MAC address of the default gateway, which names the network this Mac is on."""
    try:
        route = subprocess.run(["/sbin/route", "-n", "get", "default"], capture_output=True, text=True, timeout=10, check=False).stdout
        found = re.search(r"gateway:\s*(\S+)", route)
        if not found:
            return None
        arp = subprocess.run(["/usr/sbin/arp", "-n", found.group(1)], capture_output=True, text=True, timeout=10, check=False).stdout
        mac = re.search(r"at ([0-9a-f:]{11,17})", arp, re.I)
        return mac.group(1).lower() if mac else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def home_path() -> Path:
    return config.SECRETS / "home-network.json"


def at_home() -> bool:
    path = home_path()
    if not path.exists():
        return False
    known = json.loads(path.read_text(encoding="utf-8")).get("gateway_mac")
    return bool(known) and gateway_mac() == known


def vpn_off() -> bool:
    """True only on a positive answer that this address is not a Mullvad exit."""
    req = urllib.request.Request("https://am.i.mullvad.net/json", headers={"User-Agent": config.UA})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.load(resp).get("mullvad_exit_ip") is False
    except (OSError, ValueError):
        return False


def day_of(now: int, tz: str) -> str:
    return datetime.fromtimestamp(now, ZoneInfo(tz)).strftime("%Y-%m-%d")


def run_slot(now: int, tz: str) -> int:
    hour = datetime.fromtimestamp(now, ZoneInfo(tz)).hour
    return next(i for i, (a, b) in enumerate(RUN_HOURS) if a <= hour < b)


def slot_for(day: str, salt: str) -> int:
    """Which of the day's runs makes the new event. It changes from day to day."""
    return int(hashlib.sha256(f"{salt}:{day}".encode()).hexdigest(), 16) % len(RUN_HOURS)


# -- the browser -------------------------------------------------------------------------------


def plain_chrome(context: Any, page: Any) -> None:
    """Headless Chrome names itself HeadlessChrome in the user agent and in the client hints.
    Change both together (the method of bin/linkedin-mcp)."""
    cdp = context.new_cdp_session(page)
    agent = cdp.send("Browser.getVersion")["userAgent"]
    if "HeadlessChrome" not in agent:
        return
    found = re.search(r"HeadlessChrome/(\d+)", agent)
    major = found.group(1) if found else "140"
    brands = [("Chromium", major), ("Google Chrome", major), ("Not?A_Brand", "99")]
    cdp.send("Emulation.setUserAgentOverride", {
        "userAgent": agent.replace("HeadlessChrome", "Chrome"),
        "userAgentMetadata": {
            "brands": [{"brand": b, "version": v} for b, v in brands],
            "fullVersionList": [{"brand": b, "version": v + ".0.0.0"} for b, v in brands],
            "platform": "macOS",
            "platformVersion": platform.mac_ver()[0] or "15.0.0",
            "architecture": "arm" if platform.machine() == "arm64" else "x86",
            "bitness": "64", "model": "", "mobile": False,
        },
    })


@contextmanager
def browser(headless: bool = True) -> Iterator[tuple[Any, Any]]:
    from patchright.sync_api import sync_playwright  # only this lane needs a browser

    profile_dir().mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            str(profile_dir()), channel="chrome", headless=headless, locale="en-US",
            viewport={"width": 1280, "height": 900} if headless else None, no_viewport=not headless,
        )
        try:
            page = context.pages[0] if context.pages else context.new_page()
            if headless:
                plain_chrome(context, page)
                context.on("page", lambda new: plain_chrome(context, new))
            yield context, page
        finally:
            context.close()


def pause(page: Any, low: float = 1.2, high: float = 3.4) -> None:
    page.wait_for_timeout(int(random.uniform(low, high) * 1000))


def logged_in(context: Any) -> bool:
    return any(c["name"] == "c_user" for c in context.cookies("https://www.facebook.com"))


def acting_as_page(context: Any) -> bool:
    """Facebook sets i_user while the session acts as a Page."""
    return any(c["name"] == "i_user" for c in context.cookies("https://www.facebook.com"))


def trip(page: Any) -> str | None:
    """The reason to stop, if this page is a wall. Read after every navigation."""
    url = page.url
    if any(part in url for part in WALL_URL):
        return f"Facebook sent the browser to {url.split('?')[0]}"
    try:
        text = page.evaluate("() => (document.body ? document.body.innerText : '').slice(0, 20000)").lower()
    except Exception as exc:  # noqa: BLE001  (a page that cannot be read is a reason to stop)
        return f"the page could not be read: {exc}"
    for phrase in WALL_TEXT:
        if phrase in text:
            return f'the page says "{phrase}"'
    return None


def shot(page: Any, label: str) -> Path:
    trace_dir().mkdir(parents=True, exist_ok=True)
    path = trace_dir() / f"{time.strftime('%Y%m%d-%H%M%S')}-{label}.png"
    page.screenshot(path=str(path))
    return path


def guard(page: Any, label: str) -> None:
    why = trip(page)
    if why:
        where = shot(page, f"stopped-{label}")
        raise LaneError(f"Facebook lane stopped at {label}: {why}. Screenshot: {where}", stop=True)


def open_home(context: Any, page: Any) -> None:
    page.goto(HOME, wait_until="domcontentloaded", timeout=60000)
    pause(page, 2.5, 5.0)
    if not logged_in(context):
        raise LaneError("the Facebook profile is not signed in: run `eventsync fb login`", stop=True)
    guard(page, "home")


# -- commands for a person ---------------------------------------------------------------------


def cmd_here() -> int:
    mac = gateway_mac()
    if not mac:
        print("eventsync: could not read the gateway's MAC address")
        return 1
    config.SECRETS.mkdir(parents=True, exist_ok=True)
    home_path().write_text(json.dumps({"gateway_mac": mac}) + "\n", encoding="utf-8")
    home_path().chmod(0o600)
    print(f"this network is now the home network for the Facebook lane ({home_path().name})")
    return 0


def cmd_login() -> int:
    """Open a window on the lane's own profile, for the one manual sign-in."""
    print("A Chrome window opens on the lane's own profile. Sign in to Facebook there, switch to the Page,\n"
          "and close the window when you are done. This waits up to 15 minutes.")
    with browser(headless=False) as (context, page):
        page.goto(HOME, wait_until="domcontentloaded", timeout=60000)
        deadline = time.time() + 900
        while time.time() < deadline and context.pages:
            try:
                context.pages[0].wait_for_timeout(2000)
            except Exception:  # noqa: BLE001  (the window was closed, which is the signal)
                break
        try:
            ok, as_page = logged_in(context), acting_as_page(context)
        except Exception:  # noqa: BLE001
            ok, as_page = False, False
    print(f"signed in: {ok} | acting as a Page: {as_page}")
    return 0 if ok else 1


def cmd_check() -> int:
    """One page view, headless: is the profile signed in, as whom, and is there a wall?"""
    if not at_home() or not vpn_off():
        print("eventsync: not on the home network with the VPN off, so the browser stays closed")
        return 1
    with browser() as (context, page):
        open_home(context, page)
        print(f"signed in: True | acting as a Page: {acting_as_page(context)} | user agent: "
              f"{page.evaluate('() => navigator.userAgent')}")
        print(f"screenshot: {shot(page, 'check')}")
    return 0


def cmd_explore(page_slug: str) -> int:
    """Open the Page's create-event form and record its controls. Types nothing, submits nothing."""
    if not at_home() or not vpn_off():
        print("eventsync: not on the home network with the VPN off, so the browser stays closed")
        return 1
    with browser() as (context, page):
        open_home(context, page)
        page.goto(f"{HOME}{page_slug}/", wait_until="domcontentloaded", timeout=60000)
        pause(page, 3, 6)
        guard(page, "page")
        page.goto(f"{HOME}events/create/", wait_until="domcontentloaded", timeout=60000)
        pause(page, 4, 7)
        guard(page, "create-form")
        controls = page.evaluate("""() => [...document.querySelectorAll(
            'input, textarea, [role=button], [role=combobox], [role=textbox], [role=switch], [role=checkbox], [role=radio], [role=menuitem]')]
            .filter(e => e.offsetParent !== null).slice(0, 300).map(e => ({
                tag: e.tagName.toLowerCase(), role: e.getAttribute('role'), type: e.getAttribute('type'),
                label: e.getAttribute('aria-label'), placeholder: e.getAttribute('placeholder'),
                text: (e.innerText || '').trim().slice(0, 60)}))""")
        trace_dir().mkdir(parents=True, exist_ok=True)
        out = trace_dir() / f"{time.strftime('%Y%m%d-%H%M%S')}-create-form.json"
        out.write_text(json.dumps({"url": page.url, "as_page": acting_as_page(context), "controls": controls}, indent=1), encoding="utf-8")
        print(f"{len(controls)} control(s) recorded: {out}")
        print(f"screenshot: {shot(page, 'create-form')}")
    return 0


# -- the adapter -------------------------------------------------------------------------------


class Facebook(Adapter):
    name = "facebook"
    label = "Facebook"
    loud = ("start", "end", "venue")
    quiet = ("title", "description")
    drafts = False

    def __init__(self, cfg: dict[str, Any], venues: dict[str, dict[str, Any]]):
        super().__init__(cfg, venues)
        self.tz = str(cfg.get("timezone") or "America/Chicago")

    def due(self, events: list[Event], now: int) -> set[str]:
        """The next ``series_ahead`` instances of each series, and each one-off inside its lead."""
        ahead = int(self.cfg.get("series_ahead", 3))
        lead = int(self.cfg.get("oneoff_lead_days", 60)) * 86400
        by_title: dict[str, list[Event]] = {}
        for ev in sorted(events, key=lambda e: e.start):
            if ev.start > now:
                by_title.setdefault(series_key(ev.title), []).append(ev)
        due: set[str] = set()
        for group in by_title.values():
            if len(group) > 1:
                due.update(e.api_id for e in group[:ahead])
            elif group[0].start - now <= lead:
                due.add(group[0].api_id)
        return due

    def pace(self, ledger: Ledger, now: int) -> dict[str, int]:
        """How many writes this run may make: {"create": n, "urgent": n}."""
        state = ledger.data["pace"].setdefault("facebook", {"days": {}, "salt": hashlib.sha256(str(random.random()).encode()).hexdigest()[:16]})
        day = day_of(now, self.tz)
        used = state["days"].get(day) or {}
        hour = datetime.fromtimestamp(now, ZoneInfo(self.tz)).hour
        low, high = self.cfg.get("hours", [10, 19])
        if not low <= hour < high:
            return {"create": 0, "urgent": 0}
        create = int(self.cfg.get("writes_per_day", 1)) - int(used.get("create", 0))
        if run_slot(now, self.tz) != slot_for(day, state["salt"]):
            create = 0
        return {"create": max(create, 0), "urgent": max(1 - int(used.get("urgent", 0)), 0)}

    def spent(self, ledger: Ledger, now: int, kind: str = "create") -> None:
        state = ledger.data["pace"].setdefault("facebook", {"days": {}, "salt": "0"})
        day = day_of(now, self.tz)
        used = state["days"].setdefault(day, {})
        used[kind] = int(used.get(kind, 0)) + 1
        state["days"] = {d: v for d, v in state["days"].items() if d >= day_of(now - 14 * 86400, self.tz)}

    def want(self, ev: Event, doc: dict[str, Any] | None) -> dict[str, Any]:
        return {
            "title": ev.title,
            "start": ev.start,
            "end": ev.end,
            "venue": ev.place_id,
            "description": body(ev, doc, markdown=False, venue_note=True),
        }

    def list_remote(self) -> list[Remote]:
        """From the ledger: this lane never reads the Page to learn what is there."""
        if self.ledger is None:
            return []
        out = []
        for _, _, _, link in self.ledger.links(self.name):
            if link.get("state") in LIVE_STATES and link.get("remote_id"):
                out.append(Remote(id=str(link["remote_id"]), status="published", fields=dict(link.get("seen") or {}),
                                  url=link.get("url"), slug=None))
        return out

    def fetch(self, remote_id: str) -> Remote | None:
        return next((r for r in self.list_remote() if r.id == remote_id), None)

    def public_view(self, remote_id: str) -> dict[str, Any] | None:
        """Not read: a logged-out fetch of facebook.com from this address meets a hard wall, and
        this lane sends nothing outside its browser. The check is the screenshot after submit."""
        found = self.fetch(remote_id)
        return {"start": found.fields.get("start")} if found else None

    def _ready(self) -> None:
        if not at_home():
            raise LaneError("the Facebook lane runs on the home network only (see `eventsync fb here`)")
        if not vpn_off():
            raise LaneError("the Facebook lane runs with the VPN off only")

    def create(self, ev: Event, want: dict[str, Any]) -> Remote:
        self._ready()
        raise LaneError("the Facebook create steps are not built yet: they need one supervised look at the "
                        "Page's own form (`eventsync fb explore`)", stop=True)

    def update(self, remote: Remote, changes: dict[str, Any], want: dict[str, Any], ev: Event) -> None:
        new = ", ".join(f"{f}: {self.show(f, v, ev)}" for f, v in changes.items() if f in self.loud) or "the text"
        raise ByHand(f"change it on the Page ({new}): {remote.url}")

    def cancel(self, remote: Remote, title: str) -> str:
        raise ByHand(f"cancel it on the Page: {remote.url}")
