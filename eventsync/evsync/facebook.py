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
  is ONE repeating Facebook event (the form's "Repeat event", Weekly, with an end date), as
  the owner decided on 2026-11-29. A single event goes up ``oneoff_lead_days`` before it. A
  time correction or a cancel does not wait for the day's pick (one of those a day).
- The session must act as the Page. From the personal profile the form offers no other host.
  The switch is the account menu's own "Switch to <Page name>" control, and it stays in the
  lane's browser profile after that.
- The only pages opened are the home page, the Page, and the event forms. No feed is read,
  no GraphQL call is replayed, and nothing is fetched outside the browser.
- What exists on Facebook is known from the ledger alone. This lane never lists the Page's
  events to find out.
- Circuit breaker: a login wall, a checkpoint, a captcha, or text about limits or unusual
  activity stops the lane at once and raises a stop error. No retry, and no answer to a
  challenge. The lane stays stopped until the owner looks and runs `eventsync probe facebook`.
- A control that is not found by its role and label stops the run before submit. Nothing is
  clicked by position.

THE EVENT FORM, as the Page (seen in a supervised session on 2026-11-29; it will drift):
- https://www.facebook.com/events/create/ opens the dialog "Create event". The host button
  reads "<Page name>, Host - Your profile, select event host".
- "Event name" answers to that label only while it is empty. After the click, keys go to the
  focused field.
- "Start time" and "End time" are comboboxes with one option for each quarter hour, named as
  "11:00 AM".
- The date fields do not answer to their labels. From the time field, Shift+Tab reaches the
  date field. Select all, type "Dec 6, 2026", press Tab. The picker button then reads
  "Start date, Selected: Dec 6, 2026", which is the check.
- "Repeat event" opens "Frequency" (Never, Daily, Weekly, Custom). Weekly shows "End date"
  (the last date of the series) and "End time" (when each date ends). Custom is a calendar of
  exact dates, each with its own times.
- "Is it in person or virtual?" has "In person" and "Virtual". In person shows "Add location",
  a combobox whose options read "<place> <street> · <city> · <N> people checked in here".
  The first option was chosen with ArrowDown and Enter while "Create event" was still
  disabled. Never press Enter in this form once that button is active.
- "What are the details?" is a plain textarea. A public notice under it says that anyone can
  see the event once it is published.
- "Create event" becomes active when name, start, the in-person choice and a location are set.
- A single event's own end is behind "Add end date and time". That path was not tried.
- What the site shows after "Create event" is not known yet: no event was submitted.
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
          "and close the window when you are done. This waits up to 15 minutes.", flush=True)
    ok = as_page = False
    with browser(headless=False) as (context, page):
        page.goto(HOME, wait_until="domcontentloaded", timeout=60000)
        deadline = time.time() + 900
        while time.time() < deadline:
            # A wait on the page itself hangs when the person closes that page (seen 2026-11-29),
            # so ask the browser for the cookies: that call also brings in the close events.
            try:
                ok, as_page = logged_in(context), acting_as_page(context)
            except Exception:  # noqa: BLE001  (the browser is gone, which ends the wait too)
                break
            if not [p for p in context.pages if not p.is_closed()]:
                break
            time.sleep(1.5)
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


def controls_of(page: Any) -> list[dict[str, Any]]:
    """The visible controls of the page, by role and label. Nothing is typed or clicked."""
    return page.evaluate("""() => [...document.querySelectorAll(
        'input, textarea, select, [role=button], [role=combobox], [role=textbox], [role=switch], [role=checkbox], [role=radio], [role=menuitem], [role=option], [role=tab], [role=link][aria-label], [contenteditable=true], h1, h2, [role=heading], [role=dialog]')]
        .filter(e => e.offsetParent !== null || e.getAttribute('role') === 'dialog').slice(0, 400).map(e => {
            const r = e.getBoundingClientRect();
            const labelled = e.getAttribute('aria-labelledby');
            const by = labelled ? labelled.split(' ').map(i => (document.getElementById(i) || {}).innerText || '').join(' ').trim() : null;
            const wrap = e.closest('label');
            return {tag: e.tagName.toLowerCase(), role: e.getAttribute('role'), type: e.getAttribute('type'),
                label: e.getAttribute('aria-label'), labelledby: by, placeholder: e.getAttribute('placeholder'),
                in_label: wrap ? (wrap.innerText || '').trim().slice(0, 60) : null,
                value: (e.value || '').slice(0, 60), checked: e.getAttribute('aria-checked'), expanded: e.getAttribute('aria-expanded'),
                text: (e.innerText || '').trim().slice(0, 70), x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height)};
        })""")


def record(page: Any, context: Any, label: str) -> Path:
    trace_dir().mkdir(parents=True, exist_ok=True)
    out = trace_dir() / f"{time.strftime('%Y%m%d-%H%M%S')}-{label}.json"
    out.write_text(json.dumps({"url": page.url, "title": page.title(), "as_page": acting_as_page(context),
                               "controls": controls_of(page)}, indent=1), encoding="utf-8")
    shot(page, label)
    return out


def cmd_explore(page_slug: str) -> int:
    """Open the Page's event form and record its controls. Types nothing, submits nothing."""
    if not at_home() or not vpn_off():
        print("eventsync: not on the home network with the VPN off, so the browser stays closed")
        return 1
    with browser() as (context, page):
        open_home(context, page)
        # The home page is the feed, with other people's posts on it. It is not recorded.
        print(f"signed in: True | acting as a Page: {acting_as_page(context)}")
        page.goto(f"{HOME}{page_slug}/", wait_until="domcontentloaded", timeout=60000)
        pause(page, 4, 7)
        guard(page, "page")  # not recorded: the Page shows its followers' names
        page.goto(f"{HOME}events/create/", wait_until="domcontentloaded", timeout=60000)
        pause(page, 5, 8)
        guard(page, "event-form")
        print(f"event form: {record(page, context, 'event-form')}")
    return 0


# -- a supervised session: one browser, one small step at a time -------------------------------

SUBMIT = re.compile(r"^\s*(create event|publish|post|update event|save|cancel event|delete)", re.I)

FORM_JS = """() => {
    const dialogs = [...document.querySelectorAll('[role=dialog]')].filter(d => d.offsetParent !== null || d.getClientRects().length);
    const form = dialogs[dialogs.length - 1] || document.body;
    const name = e => {
        const by = e.getAttribute('aria-labelledby');
        const viaId = by ? by.split(' ').map(i => (document.getElementById(i) || {}).innerText || '').join(' ').trim() : '';
        const wrap = e.closest('label');
        const viaWrap = wrap ? (wrap.innerText || '').trim().split('\\n')[0] : '';
        return (e.getAttribute('aria-label') || viaId || e.getAttribute('placeholder') || viaWrap || (e.innerText || '').trim()).replace(/\\s+/g, ' ').slice(0, 90);
    };
    const pick = (root, sel) => [...root.querySelectorAll(sel)].filter(e => e.getClientRects().length).slice(0, 80).map(e => ({
        tag: e.tagName.toLowerCase(), role: e.getAttribute('role'), type: e.getAttribute('type'), name: name(e),
        value: (e.value || '').slice(0, 80), checked: e.getAttribute('aria-checked'), selected: e.getAttribute('aria-selected'),
        expanded: e.getAttribute('aria-expanded'), disabled: e.getAttribute('aria-disabled')}));
    return {
        dialog: form.getAttribute ? form.getAttribute('aria-label') : null,
        dialogs: dialogs.map(d => d.getAttribute('aria-label')),
        form: pick(form, 'input, textarea, [role=button], [role=combobox], [role=textbox], [role=switch], [role=checkbox], [role=radio], h2, h3, [role=heading]'),
        behind: dialogs.slice(0, -1).map(d => ({dialog: d.getAttribute('aria-label'), controls: pick(d, '[role=button], [role=link], a[aria-label]').slice(0, 30)})),
        choices: pick(document, '[role=option], [role=menuitem], [role=menuitemradio], [role=menuitemcheckbox], [role=gridcell], [role=listbox] [role=button]'),
    };
}"""


ACTIVE_JS = """() => { const e = document.activeElement; return e ? {tag: e.tagName.toLowerCase(), role: e.getAttribute('role'),
    label: e.getAttribute('aria-label'), value: (e.value || e.innerText || '').slice(0, 300)} : null; }"""


def drive_dir() -> Path:
    return config.data_dir() / "fb-drive"


def _one(page: Any, role: str, name: str) -> Any:
    """The one visible control with this role and exact name. Zero or several is an error:
    nothing is clicked by position or by a guess."""
    found = page.get_by_role(role, name=name, exact=True)  # type: ignore[arg-type]
    seen = [found.nth(i) for i in range(found.count()) if found.nth(i).is_visible()]
    if len(seen) != 1:
        raise ValueError(f"{len(seen)} visible {role} control(s) named {name!r}, need exactly one")
    return seen[0]


def step(page: Any, context: Any, cmd: dict[str, Any], *, submit_ok: bool) -> dict[str, Any]:
    do = cmd.get("do")
    if do == "record":
        return {"ok": True, "url": page.url, **page.evaluate(FORM_JS)}
    if do == "shot":
        return {"ok": True, "path": str(shot(page, str(cmd.get("label") or "drive")))}
    if do == "click":
        role, name = str(cmd["role"]), str(cmd["name"])
        if SUBMIT.match(name) and not (submit_ok and cmd.get("submit")):
            return {"ok": False, "refused": f"{name!r} is a submit control, and this session may not submit"}
        target = _one(page, role, name)
        target.hover()
        pause(page, 0.4, 1.1)
        target.click()
        pause(page, 1.0, 2.2)
        return {"ok": True}
    if do == "probe":
        found = page.get_by_role(str(cmd["role"]), name=str(cmd["name"]), exact=True)  # type: ignore[arg-type]
        return {"ok": True, "visible": sum(1 for i in range(found.count()) if found.nth(i).is_visible())}
    if do in ("fill", "type"):
        text = str(cmd["text"])
        if do == "fill":
            # The field is found by role and label one time, for the click. Facebook gives a
            # focused field another label, so the keys then go to whatever holds the focus.
            _one(page, str(cmd.get("role") or "textbox"), str(cmd["name"])).click()
            pause(page, 0.3, 0.9)
            page.keyboard.press("ControlOrMeta+a")
        if len(text) > 80:
            page.keyboard.insert_text(text)  # a long text arrives in one piece, as a paste does
        else:
            page.keyboard.type(text, delay=random.randint(70, 130))
        pause(page, 0.6, 1.4)
        return {"ok": True, "value": page.evaluate(ACTIVE_JS)}
    if do == "active":
        return {"ok": True, "value": page.evaluate(ACTIVE_JS)}
    if do == "press":
        page.keyboard.press(str(cmd["key"]))
        pause(page, 0.5, 1.2)
        return {"ok": True}
    if do == "pick":
        text = str(cmd["text"])
        for role in ("option", "menuitemradio", "menuitem", "menuitemcheckbox", "gridcell", "radio"):
            found = page.get_by_role(role, name=text, exact=bool(cmd.get("exact", True)))  # type: ignore[arg-type]
            seen = [found.nth(i) for i in range(found.count()) if found.nth(i).is_visible()]
            if len(seen) == 1:
                seen[0].hover()
                pause(page, 0.4, 1.0)
                seen[0].click()
                pause(page, 1.0, 2.0)
                return {"ok": True, "role": role}
            if len(seen) > 1:
                return {"ok": False, "error": f"{len(seen)} visible {role} choices named {text!r}"}
        return {"ok": False, "error": f"no visible choice named {text!r}"}
    return {"ok": False, "error": f"unknown step {do!r}"}


def cmd_drive(submit_ok: bool = False, idle: int = 420) -> int:
    """Keep one browser session open on the event form and take steps from data/fb-drive/.

    A step is a file cmd-NNN.json, and its answer is out-NNN.json. Steps name a control by its
    role and exact label. A wall ends the session and stops the lane. A submit control is
    refused unless the session was started with --submit and the step says so."""
    if not at_home() or not vpn_off():
        print("eventsync: not on the home network with the VPN off, so the browser stays closed")
        return 1
    box = drive_dir()
    box.mkdir(parents=True, exist_ok=True)
    for old in box.glob("*.json"):
        old.unlink()
    with browser() as (context, page):
        open_home(context, page)
        page.goto(f"{HOME}events/create/", wait_until="domcontentloaded", timeout=60000)
        pause(page, 4, 7)
        guard(page, "event-form")
        (box / "out-000.json").write_text(json.dumps({"ok": True, "ready": page.url, "submit_ok": submit_ok}), encoding="utf-8")
        n, last = 1, time.time()
        while time.time() - last < idle:
            path = box / f"cmd-{n:03d}.json"
            if not path.exists():
                time.sleep(0.4)
                continue
            cmd = json.loads(path.read_text(encoding="utf-8"))
            if cmd.get("do") == "quit":
                (box / f"out-{n:03d}.json").write_text(json.dumps({"ok": True, "bye": True}), encoding="utf-8")
                return 0
            try:
                answer = step(page, context, cmd, submit_ok=submit_ok)
            except Exception as exc:  # noqa: BLE001  (a step that fails is reported, and the session goes on)
                answer = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:300]}"}
            why = trip(page)
            if why:
                where = shot(page, "stopped-drive")
                (box / f"out-{n:03d}.json").write_text(json.dumps({"ok": False, "stopped": why, "shot": str(where)}), encoding="utf-8")
                raise LaneError(f"Facebook lane stopped during a supervised step: {why}. Screenshot: {where}", stop=True)
            (box / f"out-{n:03d}.json").write_text(json.dumps(answer), encoding="utf-8")
            n, last = n + 1, time.time()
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
        """One mirror for each series (its next date carries it), and each single event
        inside its lead.

        Not finished: the ledger still ties that mirror to the series' next date, so the link
        would not carry over to the date after it. The steps that make an event must first
        give a series its own ledger entry. The lane stays off in config.json until then."""
        lead = int(self.cfg.get("oneoff_lead_days", 60)) * 86400
        by_title: dict[str, list[Event]] = {}
        for ev in sorted(events, key=lambda e: e.start):
            if ev.start > now:
                by_title.setdefault(series_key(ev.title), []).append(ev)
        return {group[0].api_id for group in by_title.values() if len(group) > 1 or group[0].start - now <= lead}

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
