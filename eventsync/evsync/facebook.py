"""The Facebook Page lane. Meta has no API that creates an event, so this drives the site in
a real browser, as the Page, at a human pace.

INVARIANTS (Facebook flagged this account for automated activity on 2026-10-24, after a
different tool read Marketplace in bulk through its cookies):
- One browser profile, kept for this lane alone (data/profiles/facebook). The owner signs in
  to it by hand one time. No cookie is copied in from another browser after that.
- Real Chrome through patchright, headless, with a plain Chrome identity: the user agent and
  the client hints change together. No window opens during a run.
- The lane runs only on a known network (the home router or Alex's iPhone hotspot, each
  named by `eventsync fb here`) with the VPN off, inside the daytime hours in config.json.
  A login from a new address is itself a signal.
- Pace: one new event a day. A weekly series
  is ONE repeating Facebook event (the form's "Repeat event", Weekly, with an end date), as
  the owner decided on 2026-11-29. A single event goes up ``oneoff_lead_days`` before it. A
  time correction or a cancel has its own count (one of those a day).
- A run that is away from home, on the VPN or outside the hours writes nothing and is not a
  fault: the lane waits for a run that is none of those.
- A submit whose result is not known (no event page came up) holds that link and stops the
  lane. It is never tried a second time without a person, because the event can be there.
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
- Edit and cancel (Alex, 2026-12-07) open the event's own page from the ledger's URL and use
  the host's controls there: "Edit", and the options menu's "Cancel event". A label that is
  not in the lists ends the step before any submit as ByHand, with the controls recorded, and
  the lane keeps running. A cancel keeps the event page and marks it cancelled; it does not
  take "Delete". A confirmed cancel or a saved edit is checked by a second read of the page,
  and a check that fails is Unsure (the lane stops until a person looks).
- The network check comes before the browser opens, for every write.

THE EVENT FORM, as the Page (seen in a supervised session on 2026-11-29; it will drift):
- https://www.facebook.com/events/create/ opens the dialog "Create event". The host button
  reads "<Page name>, Host - Your profile, select event host".
- "Event name" answers to that label only while it is empty. After the click, keys go to the
  focused field.
- "Start time" and "End time" are comboboxes with one option for each quarter hour, named as
  "11:00 AM".
- The date fields do not answer to their labels. From the time field, Shift+Tab reaches the
  date field. Set the date before the time: on today's date the time list leaves out the
  hours that are past. Select all, type "Dec 6, 2026", press Tab. The picker button then reads
  "Start date, Selected: Dec 6, 2026", which is the check.
- "Repeat event" opens "Frequency" (Never, Daily, Weekly, Custom). Weekly shows "End date"
  (the last date of the series) and "End time" (when each date ends). The end date must fall
  on the series weekday and at most 51 weeks after the start, or the form keeps its default. Custom is a calendar of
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
from evsync.reconcile import Adapter, ByHand, LaneError, Remote, Unsure

HOME = "https://www.facebook.com/"
WALL_URL = ("/checkpoint", "/login", "/recover", "/two_step_verification", "/captcha", "/privacy/consent")
WALL_TEXT = (
    "temporarily blocked", "you can't use this feature right now", "we limit how often",
    "confirm your identity", "unusual activity", "security check", "enter the characters you see",
    "your account has been locked", "suspect automated", "to prevent any misuse", "log in to continue",
)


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


def known_macs() -> list[str]:
    """Gateway MACs of the networks the lane may run on. Reads the older one-MAC form too."""
    path = home_path()
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    macs = list(data.get("gateway_macs", []))
    if data.get("gateway_mac") and data["gateway_mac"] not in macs:
        macs.append(data["gateway_mac"])
    return macs


def at_home() -> bool:
    mac = gateway_mac()
    return bool(mac) and mac in known_macs()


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
    macs = known_macs()
    if mac in macs:
        print(f"this network is already known to the Facebook lane ({home_path().name})")
        return 0
    config.SECRETS.mkdir(parents=True, exist_ok=True)
    home_path().write_text(json.dumps({"gateway_macs": [*macs, mac]}) + "\n", encoding="utf-8")
    home_path().chmod(0o600)
    print(f"this network is now a known network for the Facebook lane ({home_path().name}, {len(macs) + 1} in all)")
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
        print("eventsync: not on a known network with the VPN off, so the browser stays closed")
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
        print("eventsync: not on a known network with the VPN off, so the browser stays closed")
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
        print("eventsync: not on a known network with the VPN off, so the browser stays closed")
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


# -- the form, by script ----------------------------------------------------------------------

DATE_FIELD = re.compile(r"^[A-Z][a-z]{2} \d{1,2}, \d{4}$")

READ_JS = """(submitName) => {
    const dialogs = [...document.querySelectorAll('[role=dialog]')].filter(d => d.getClientRects().length);
    const form = dialogs[dialogs.length - 1];
    if (!form) return null;
    const out = {labels: [...form.querySelectorAll('[aria-label]')].map(e => e.getAttribute('aria-label'))};
    for (const label of form.querySelectorAll('label')) {
        const field = label.querySelector('input, textarea');
        const name = (label.getAttribute('aria-label') || (label.innerText || '').trim().split('\\n')[0]).trim();
        if (field && name) out[name] = field.value;
    }
    for (const field of form.querySelectorAll('input[aria-label], textarea[aria-label]')) out[field.getAttribute('aria-label')] = field.value;
    const submit = [...form.querySelectorAll('[role=button]')].find(b => (b.getAttribute('aria-label') || b.innerText || '').trim() === submitName);
    out.submit_ready = !!submit && submit.getAttribute('aria-disabled') !== 'true';
    return out;
}"""


REPEAT_MAX_DAYS = 357  # 51 weeks: the longest weekly repeat the form takes


def clock(ts: int, tz: str) -> str:
    """A time as the form's options name it: "11:00 AM"."""
    dt = datetime.fromtimestamp(ts, ZoneInfo(tz))
    return f"{dt.hour % 12 or 12}:{dt.minute:02d} {'AM' if dt.hour < 12 else 'PM'}"


def day(ts: int, tz: str) -> str:
    """A date as the form's date field shows it: "Dec 6, 2026"."""
    dt = datetime.fromtimestamp(ts, ZoneInfo(tz))
    return f"{dt:%b} {dt.day}, {dt.year}"


def weekly(dates: list[tuple[int, int]], tz: str) -> bool:
    """True when the dates are one unbroken weekly chain at one local time and one length."""
    local = [datetime.fromtimestamp(a, ZoneInfo(tz)) for a, _ in dates]
    steps = {(b.date() - a.date()).days for a, b in zip(local, local[1:], strict=False)}
    return (len(dates) > 1 and steps == {7} and len({d.strftime("%H:%M") for d in local}) == 1
            and len({b - a for a, b in dates}) == 1)


def _option(page: Any, name: str) -> Any:
    """The visible option with this exact name. The form shows each option two times with the
    same name (one inside the other), so the first of them stands for both."""
    found = page.get_by_role("option", name=name, exact=True)
    seen = [found.nth(i) for i in range(found.count()) if found.nth(i).is_visible()]
    if not seen:
        raise ValueError(f"no visible option named {name!r}")
    return seen[0]


def _date_field(page: Any, text: str, label: str) -> None:
    """Type a date into the date field that sits before the focused time field (Shift+Tab),
    and check that the form took it."""
    page.keyboard.press("Shift+Tab")
    pause(page, 0.4, 0.9)
    held = page.evaluate("() => (document.activeElement && document.activeElement.value) || ''")
    if not DATE_FIELD.match(held):
        raise ValueError(f"the field before the time field holds {held!r}, not a date")
    page.keyboard.press("ControlOrMeta+a")
    page.keyboard.type(text, delay=random.randint(70, 130))
    pause(page, 0.4, 0.9)
    page.keyboard.press("Tab")
    pause(page, 0.8, 1.6)
    if page.get_by_role("button", name=f"{label}, Selected: {text}", exact=True).count() != 1:
        raise ValueError(f"the form did not take {text!r} as the {label.lower()}")


def _set_text(page: Any, label: str, text: str, *, clear: bool, paste: bool = False) -> None:
    _one(page, "textbox", label).click()
    pause(page, 0.3, 0.9)
    if clear:
        page.keyboard.press("ControlOrMeta+a")
    if paste:
        page.keyboard.insert_text(text)
    else:
        page.keyboard.type(text, delay=random.randint(70, 130))
    pause(page)


def _set_when(page: Any, f: dict[str, Any], *, repeat_on: bool) -> None:
    """Start date and time, then the repeat and the end. The date goes in first: on today's
    date the form offers no time that is already past (2026-12-01, a 6 PM run found no
    "11:00 AM"). The date field is reached from the time field."""
    _one(page, "combobox", "Start time").click()
    pause(page, 0.8, 1.6)
    _date_field(page, f["start_date"], "Start date")
    _one(page, "combobox", "Start time").click()
    pause(page, 0.8, 1.6)
    _option(page, f["start_time"]).click()
    pause(page)
    if f.get("until_date") and not repeat_on:
        _one(page, "button", "Repeat event").click()
        pause(page)
        _one(page, "combobox", "Frequency").click()
        pause(page, 0.8, 1.6)
        _option(page, "Weekly").click()
        pause(page)
    elif f.get("end_time") and not f.get("until_date") and page.get_by_role("combobox", name="End time", exact=True).count() == 0:
        _one(page, "button", "Add end date and time").click()
        pause(page)
    if f.get("end_time"):
        _one(page, "combobox", "End time").click()
        pause(page, 0.8, 1.6)
        _option(page, f["end_time"]).click()
        pause(page)
        _date_field(page, f.get("until_date") or f["end_date"], "End date")


def _set_place(page: Any, f: dict[str, Any], submit_name: str) -> None:
    """Type the place and take Facebook's first offer, after a check that it is that place.
    While the submit button is inactive the offer is taken with ArrowDown and Enter, as in the
    supervised session. When it is active (an edit form is valid from the start), Enter could
    submit, so the offer is clicked by its own name."""
    if page.get_by_role("combobox", name="Is it in person or virtual?", exact=True).count():
        _one(page, "combobox", "Is it in person or virtual?").click()
        pause(page, 0.8, 1.6)
        _option(page, "In person").click()
        pause(page)
    _one(page, "combobox", "Add location").click()
    pause(page, 0.3, 0.9)
    page.keyboard.press("ControlOrMeta+a")
    page.keyboard.type(f["place"], delay=random.randint(70, 130))
    first, raw = None, None
    for _ in range(16):
        page.wait_for_timeout(500)
        shown = page.get_by_role("option")
        names = [shown.nth(i).get_attribute("aria-label") or shown.nth(i).inner_text() for i in range(min(shown.count(), 4))]
        if names:
            raw, first = names[0], " ".join(names[0].split())
            break
    if not first or not first.startswith(f["place"]) or f["street"] not in first:
        raise ValueError(f"the first place that Facebook offers is {first!r}, not {f['place']!r} at {f['street']!r}")
    if (page.evaluate(READ_JS, submit_name) or {}).get("submit_ready"):
        _option(page, str(raw)).click()
    else:
        page.keyboard.press("ArrowDown")
        pause(page, 0.4, 0.9)
        page.keyboard.press("Enter")
    pause(page)


def fill_form(page: Any, f: dict[str, Any]) -> None:
    """Fill the open "Create event" dialog. Each control is found by its role and label, in
    the order that worked in the supervised session. Nothing here presses "Create event"."""
    host = f"{f['page_name']}, Host - Your profile, select event host"
    if page.get_by_role("button", name=host, exact=True).count() != 1:
        raise ValueError(f"the form's host is not the Page {f['page_name']!r}")
    _set_text(page, "Event name", f["title"], clear=False)
    _set_when(page, f, repeat_on=False)
    _set_place(page, f, "Create event")
    _set_text(page, "What are the details?", f["details"], clear=False, paste=True)
    page.keyboard.press("Tab")
    pause(page)


def form_problems(page: Any, f: dict[str, Any], submit: str = "Create event", only: set[str] | None = None) -> list[str]:
    """What the filled form shows against what was asked. An empty list is the go-ahead.
    ``only`` limits the check to the parts an edit changed: "title", "when", "venue", "description"."""
    got = page.evaluate(READ_JS, submit)
    if not got:
        return ["the event form is not open"]
    labels = set(got.get("labels") or [])
    parts = only if only is not None else {"title", "when", "venue", "description"}
    want: dict[str, str] = {}
    checks = [f"{f['page_name']}, Host - Your profile, select event host"]
    if "title" in parts:
        want["Event name"] = f["title"]
    if "when" in parts:
        want.update({"Start date": f["start_date"], "Start time": f["start_time"]})
        checks.append(f"Start date, Selected: {f['start_date']}")
        if f.get("end_time"):
            want["End time"] = f["end_time"]
            want["End date"] = f.get("until_date") or f["end_date"]
    if "venue" in parts:
        want["Add location"] = f["place"]
    bad = [f"{k} is {got.get(k)!r}, not {v!r}" for k, v in want.items() if got.get(k) != v]
    if "description" in parts and " ".join(str(got.get("What are the details?") or "").split()) != " ".join(f["details"].split()):
        bad.append("the details text is not what was sent")
    for check in checks:
        if check not in labels:
            bad.append(f"no control reads {check!r}")
    if "when" in parts and f.get("until_date") and f"End date, Selected: {f['until_date']}" not in labels:
        bad.append(f"the repeat does not end on {f['until_date']}")
    if not got.get("submit_ready"):
        bad.append(f'"{submit}" is not active')
    return bad


# -- the host's controls on an event page ------------------------------------------------------
# Expected labels, each tried by its exact name. None of these was seen in a supervised session
# before 2026-12-07: the first runs are the dry runs of `eventsync fb cancel|edit EVENT`.

MORE = ("More", "See options", "More options", "Event options", "Actions for this event")
CANCEL_ITEM = ("Cancel event", "Cancel Event", "Cancel events")
CANCEL_KEEP = ("Cancel event", "Cancel all events", "All events", "Cancel series")
CANCEL_CHOICES = (*CANCEL_KEEP, "Delete event", "Delete all events", "This event", "This event only")
CONFIRM = ("Confirm", "Cancel event", "Cancel events", "Yes, cancel event", "Yes, cancel")
EDIT = ("Edit", "Edit event")
SAVE = ("Update event", "Update", "Save", "Save changes")
GONE_TEXT = ("canceled", "cancelled", "this content isn't available", "this event has been deleted")


def _pick(scope: Any, role: str, names: tuple[str, ...]) -> Any | None:
    """The one visible control with one of these exact names, in the order given. None when
    no name has exactly one visible match: nothing is clicked by position or by a guess."""
    for name in names:
        found = scope.get_by_role(role, name=name, exact=True)
        seen = [found.nth(i) for i in range(found.count()) if found.nth(i).is_visible()]
        if len(seen) == 1:
            return seen[0]
    return None


def _names(scope: Any, role: str) -> list[str]:
    found = scope.get_by_role(role)
    return [" ".join((found.nth(i).get_attribute("aria-label") or found.nth(i).inner_text() or "").split())
            for i in range(found.count()) if found.nth(i).is_visible()]


# -- the adapter -------------------------------------------------------------------------------


class Facebook(Adapter):
    name = "facebook"
    label = "Facebook"
    loud = ("when", "venue")
    quiet = ("title", "description")
    drafts = False

    def __init__(self, cfg: dict[str, Any], venues: dict[str, dict[str, Any]]):
        super().__init__(cfg, venues)
        self.tz = str(cfg.get("timezone") or "America/Chicago")
        self.clock = time.time

    # -- which events, and when ----------------------------------------------------------------

    def shape(self, events: list[Event], now: int) -> list[Event]:
        """A title with two or more dates ahead is one series event. So is a title whose series
        event is already in the ledger, down to its last date."""
        groups: dict[str, list[Event]] = {}
        for ev in sorted(events, key=lambda e: e.start):
            if ev.start > now and ev.public and not ev.online:
                groups.setdefault(series_key(ev.title), []).append(ev)
        out: list[Event] = []
        for key, group in groups.items():
            api_id = f"series:{key}"
            kept = self.ledger is not None and (self.ledger.link(api_id, self.name) or {}).get("state") in LIVE_STATES
            if len(group) < 2 and not kept:
                out.extend(group)
                continue
            first = group[0]
            one_venue = len({e.place_id for e in group}) == 1
            out.append(Event(
                api_id=api_id, slug=str(self.cfg.get("calendar_slug") or first.slug), title=first.title,
                start=first.start, end=first.end, timezone=first.timezone, online=False, public=True,
                place_id=first.place_id if one_venue else None,
                venue_label=first.venue_label if one_venue else "more than one venue", address=first.address,
                venue_note=first.venue_note, address_shown=all(e.address_shown for e in group),
                cover_url=first.cover_url, guests=sum(e.guests for e in group),
                dates=tuple((e.start, e.end) for e in group), doc_id=first.api_id,
            ))
        return sorted(out, key=lambda e: (e.start, e.api_id))

    def due(self, events: list[Event], now: int) -> set[str]:
        lead = int(self.cfg.get("oneoff_lead_days", 60)) * 86400
        return {e.api_id for e in events if e.dates or e.start - now <= lead}

    def hold_reason(self, ev: Event) -> str | None:
        venue = self.venues.get(ev.place_id or "") or {}
        if not venue.get("facebook_place"):
            return f"its venue ({ev.venue_label}) has no facebook_place in venues.json"
        if ev.timezone != self.tz:
            return f"its time zone is {ev.timezone}, and the form of this lane is in {self.tz}"
        spans = list(ev.dates) or [(ev.start, ev.end)]
        if any(datetime.fromtimestamp(t, ZoneInfo(self.tz)).minute % 15 for span in spans for t in span):
            return "its time is not on a quarter hour, which is all that the form offers"
        if ev.dates and not weekly(list(ev.dates), self.tz):
            return ("its dates on Luma are not one unbroken weekly chain. Make the event on the Page by hand "
                    "(Repeat event, Custom), then tie it with `eventsync link`")
        return None

    def want(self, ev: Event, doc: dict[str, Any] | None) -> dict[str, Any]:
        spans = list(ev.dates) or [(ev.start, ev.end)]
        return {
            "title": ev.title,
            "when": [[a, b] for a, b in spans],
            "venue": ev.place_id,
            "description": body(ev, doc, markdown=False, venue_note=True),
        }

    def show(self, field: str, value: Any, ev: Event) -> str:
        if field == "when" and value:
            first, last = value[0][0], value[-1][0]
            return day(first, self.tz) if len(value) == 1 else f"{len(value)} dates, {day(first, self.tz)} to {day(last, self.tz)}"
        return super().show(field, value, ev)

    def pace(self, ledger: Ledger, now: int) -> dict[str, int]:
        """How many writes this run may make: {"create": n, "urgent": n}. None at all away from
        home, with the VPN on, or outside the hours. That is a wait, not a fault of the lane."""
        state = ledger.data["pace"].setdefault("facebook", {"days": {}})
        used = state["days"].get(day_of(now, self.tz)) or {}
        hour = datetime.fromtimestamp(now, ZoneInfo(self.tz)).hour
        low, high = self.cfg.get("hours", [10, 19])
        if not low <= hour < high or not self.ready():
            if "blocked_since" not in state:
                state["blocked_since"] = now
            return {"create": 0, "urgent": 0}
        state.pop("blocked_since", None)
        return {"create": max(int(self.cfg.get("writes_per_day", 1)) - int(used.get("create", 0)), 0),
                "urgent": max(1 - int(used.get("urgent", 0)), 0)}

    def spent(self, ledger: Ledger, now: int, kind: str = "create") -> None:
        state = ledger.data["pace"].setdefault("facebook", {"days": {}})
        today = day_of(now, self.tz)
        used = state["days"].setdefault(today, {})
        used[kind] = int(used.get(kind, 0)) + 1
        state["days"] = {d: v for d, v in state["days"].items() if d >= day_of(now - 14 * 86400, self.tz)}

    def ready(self) -> bool:
        return at_home() and vpn_off()

    # -- what is there: the ledger is the only memory --------------------------------------------

    def list_remote(self) -> list[Remote]:
        """From the ledger: this lane never reads the Page to learn what is there. Dates that
        have passed drop out, so a series that only got older does not read as changed."""
        if self.ledger is None:
            return []
        now = int(self.clock())
        out = []
        for _, _, _, link in self.ledger.links(self.name):
            if link.get("state") in LIVE_STATES and link.get("remote_id"):
                fields = dict(link.get("seen") or {})
                ahead = [span for span in fields.get("when") or [] if span[0] > now]
                fields["when"] = ahead or fields.get("when")
                out.append(Remote(id=str(link["remote_id"]), status="published", fields=fields, url=link.get("url")))
        return out

    def fetch(self, remote_id: str) -> Remote | None:
        return next((r for r in self.list_remote() if r.id == remote_id), None)

    def public_view(self, remote_id: str) -> dict[str, Any] | None:
        """Not read: a logged-out fetch of facebook.com from this address meets a hard wall, and
        this lane sends nothing outside its browser. The check is the screenshot after submit."""
        found = self.fetch(remote_id)
        return {"start": (found.fields.get("when") or [[None]])[0][0]} if found else None

    # -- the writes ----------------------------------------------------------------------------

    def fields(self, ev: Event, want: dict[str, Any]) -> dict[str, Any]:
        """What goes into the form, as the form writes it."""
        venue = self.venues[want["venue"]]
        spans = want["when"]
        start, end = spans[0]
        f: dict[str, Any] = {
            "page_name": str(self.cfg["page_name"]), "title": want["title"], "details": want["description"],
            "start_date": day(start, self.tz), "start_time": clock(start, self.tz), "end_time": clock(end, self.tz),
            "place": str(venue["facebook_place"]), "street": str(venue["address"]).split(",")[0],
        }
        if len(spans) > 1:
            # The form takes a weekly end date at most 51 weeks after the first date (probed
            # 2026-12-01: Nov 29, 2027 went in for a Dec 7, 2026 start, Dec 6, 2027 did not).
            # Later dates stay off Facebook until a person moves the end date.
            last = max(a for a, _ in spans if a - start <= REPEAT_MAX_DAYS * 86400)
            f["until_date"] = day(last, self.tz)
        else:
            f["end_date"] = day(end, self.tz)
        return f

    def _switch_to_page(self, context: Any, page: Any) -> None:
        _one(page, "button", "Account, your profile").click()
        pause(page)
        _one(page, "button", f"Switch to {self.cfg['page_name']}").click()
        pause(page, 5, 8)
        guard(page, "profile-switch")
        if not acting_as_page(context):
            raise LaneError("the session did not change to the Page", stop=True)

    def post(self, ev: Event, want: dict[str, Any], *, submit: bool) -> Remote | None:
        """Open the form, fill it, check it, and (with ``submit``) press "Create event".
        Without ``submit`` this is the dry run: it ends at the checked form and a screenshot."""
        if not self.ready():
            raise LaneError("the Facebook lane runs on a known network (home or the iPhone hotspot) with the VPN off only", offline=True)
        f = self.fields(ev, want)
        with browser() as (context, page):
            open_home(context, page)
            if not acting_as_page(context):
                self._switch_to_page(context, page)
            page.goto(f"{HOME}events/create/", wait_until="domcontentloaded", timeout=60000)
            pause(page, 4, 7)
            guard(page, "event-form")
            if page.get_by_role("dialog", name="Instructions for enabling browser notifications").count():
                page.keyboard.press("Escape")
                pause(page)
            try:
                fill_form(page, f)
                problems = form_problems(page, f)
            except Exception as exc:  # noqa: BLE001  (any surprise in the form ends the run before a submit)
                problems = [f"{type(exc).__name__}: {str(exc)[:200]}"]
            why = trip(page)
            where = shot(page, "form-filled")
            if why or problems:
                raise LaneError(f"Facebook: nothing was submitted for {ev.title}: {why or '; '.join(problems)}. "
                                f"Screenshot: {where}", stop=True)
            if not submit:
                print(f"dry run: the form for {ev.title} is filled and checked. Screenshot: {where}")
                return None
            _one(page, "button", "Create event").click()
            try:
                page.wait_for_url(re.compile(r"facebook\.com/events/\d+"), timeout=60000)
            except Exception:  # noqa: BLE001
                after = shot(page, "after-submit-unknown")
                raise Unsure(f'Facebook: "Create event" was pressed for {ev.title} and no event page came up. '
                             f"Look at the Page before any other run. Screenshot: {after}") from None
            pause(page, 3, 6)
            found = re.search(r"/events/(\d+)", page.url)
            after = shot(page, "after-submit")
            if trip(page) or not found:
                raise Unsure(f"Facebook: the page after the submit for {ev.title} is not an event page. "
                             f"Look at the Page before any other run. Screenshot: {after}")
            return Remote(id=found.group(1), status="published", fields=dict(want),
                          url=f"https://www.facebook.com/events/{found.group(1)}/")

    def create(self, ev: Event, want: dict[str, Any]) -> Remote:
        made = self.post(ev, want, submit=True)
        if made is None:
            raise LaneError("Facebook: the submit did not give an event")
        return made

    # -- the host's own controls on the event page: edit and cancel ------------------------------
    # The labels below are what the host's event page is expected to show. A label that is not
    # there ends the step before any submit as a step for a person (ByHand), with a screenshot
    # and a record of the controls, so the lane keeps running and the record shows the real one.

    def _require_ready(self) -> None:
        """Before any browser opens: a known network with the VPN off, or a wait."""
        if not self.ready():
            raise LaneError("the Facebook lane runs on a known network (home or the iPhone hotspot) with the VPN off only", offline=True)

    def _open_event(self, context: Any, page: Any, remote: Remote) -> None:
        open_home(context, page)
        if not acting_as_page(context):
            self._switch_to_page(context, page)
        page.goto(remote.url or f"{HOME}events/{remote.id}/", wait_until="domcontentloaded", timeout=60000)
        pause(page, 4, 7)
        guard(page, "event-page")
        if page.get_by_role("dialog", name="Instructions for enabling browser notifications").count():
            page.keyboard.press("Escape")
            pause(page)

    def _no_control(self, page: Any, context: Any, what: str, names: tuple[str, ...], remote: Remote) -> ByHand:
        where = record(page, context, "host-step")
        return ByHand(f"Facebook: no {what} ({' / '.join(names)}) on {remote.url}. Nothing was submitted. Controls: {where}")

    def remove(self, remote: Remote, title: str, *, submit: bool) -> str:
        """Cancel the event on the Page: the "..." menu, "Cancel event", then the dialog's
        confirm. Without ``submit`` it stops at the open dialog, records it, and closes it."""
        self._require_ready()
        with browser() as (context, page):
            self._open_event(context, page, remote)
            more = _pick(page, "button", MORE)
            if more is None:
                raise self._no_control(page, context, "options button", MORE, remote)
            more.click()
            pause(page)
            item = _pick(page, "menuitem", CANCEL_ITEM)
            if item is None:
                page.keyboard.press("Escape")
                raise self._no_control(page, context, "cancel item in the options menu", CANCEL_ITEM, remote)
            item.click()
            pause(page, 2, 4)
            guard(page, "cancel-dialog")
            box = page.get_by_role("dialog").last
            choices = [c for c in _names(box, "radio") if c]
            unknown = [c for c in choices if c not in CANCEL_CHOICES]
            for c in choices:
                if c in CANCEL_KEEP:  # "cancel" over "delete": the page stays, marked cancelled
                    _pick(box, "radio", (c,)).click()  # type: ignore[union-attr]
                    pause(page)
            confirm = _pick(box, "button", CONFIRM)
            where = record(page, context, "cancel-dialog")
            if unknown or confirm is None:
                page.keyboard.press("Escape")
                raise ByHand(f"Facebook: the cancel dialog for {title} has "
                             f"{'the unknown choice(s) ' + ', '.join(map(repr, unknown)) if unknown else 'no confirm button'}. "
                             f"Nothing was submitted. Controls: {where}")
            if not submit:
                page.keyboard.press("Escape")
                return f"dry run: the cancel dialog is open and checked, nothing submitted. Controls: {where}"
            confirm.click()
            pause(page, 4, 7)
            guard(page, "after-cancel")
            page.goto(remote.url or f"{HOME}events/{remote.id}/", wait_until="domcontentloaded", timeout=60000)
            pause(page, 4, 7)
            text = page.evaluate("() => (document.body ? document.body.innerText : '').slice(0, 20000)").lower()
            after = shot(page, "after-cancel")
            if not any(word in text for word in GONE_TEXT):
                raise Unsure(f"Facebook: the cancel of {title} was confirmed, but the event page does not read as "
                             f"cancelled. Look at it before any other run. Screenshot: {after}")
            return f"cancelled on the Page (screenshot {after.name})"

    def cancel(self, remote: Remote, title: str) -> str:
        return self.remove(remote, title, submit=True)

    def edit(self, remote: Remote, changes: dict[str, Any], want: dict[str, Any], ev: Event, *, submit: bool) -> str:
        """Open the host's Edit form, change only the parts in ``changes``, check them, and
        (with ``submit``) save. The check after the save is a second open of the form."""
        f = self.fields(ev, want)
        parts = set(changes)
        self._require_ready()
        with browser() as (context, page):
            self._open_event(context, page, remote)
            if not self._open_edit(page):
                raise self._no_control(page, context, "edit button", EDIT, remote)
            submit_name = self._edit_submit(page)
            if submit_name is None:
                where = record(page, context, "edit-form")
                page.keyboard.press("Escape")
                raise ByHand(f"Facebook: the edit form of {ev.title} has no save button ({' / '.join(SAVE)}). Controls: {where}")
            try:
                if "title" in parts:
                    _set_text(page, "Event name", f["title"], clear=True)
                if "when" in parts:
                    repeat_on = page.get_by_role("combobox", name="Frequency", exact=True).count() > 0
                    _set_when(page, f, repeat_on=repeat_on)
                if "venue" in parts:
                    _set_place(page, f, submit_name)
                if "description" in parts:
                    _set_text(page, "What are the details?", f["details"], clear=True, paste=True)
                    page.keyboard.press("Tab")
                    pause(page)
                problems = form_problems(page, f, submit_name, only=parts)
            except Exception as exc:  # noqa: BLE001  (any surprise in the form ends the run before a submit)
                problems = [f"{type(exc).__name__}: {str(exc)[:200]}"]
            why = trip(page)
            where = record(page, context, "edit-filled")
            if why:
                raise LaneError(f"Facebook lane stopped in the edit form of {ev.title}: {why}. Screenshot: {where}", stop=True)
            if problems:
                page.keyboard.press("Escape")
                raise ByHand(f"Facebook: nothing was saved for {ev.title}: {'; '.join(problems)}. Controls: {where}")
            if not submit:
                page.keyboard.press("Escape")
                return f"dry run: the edit form of {ev.title} is filled and checked, nothing saved. Controls: {where}"
            _one(page, "button", submit_name).click()
            pause(page, 4, 7)
            guard(page, "after-edit")
            # The check: open the form again and read what it now holds.
            page.goto(remote.url or f"{HOME}events/{remote.id}/", wait_until="domcontentloaded", timeout=60000)
            pause(page, 4, 7)
            guard(page, "event-page")
            again = self._open_edit(page) and self._edit_submit(page)
            left = form_problems(page, f, str(again), only=parts) if again else ["the edit form did not open again"]
            left = [x for x in left if "is not active" not in x]  # an unchanged form may keep its save button off
            after = shot(page, "after-edit")
            page.keyboard.press("Escape")
            if left:
                raise Unsure(f"Facebook: the edit of {ev.title} was saved, but the form now shows: {'; '.join(left)}. "
                             f"Look at it before any other run. Screenshot: {after}")
        if self.ledger is not None:
            for _, _, _, link in self.ledger.links(self.name):
                if str(link.get("remote_id")) == remote.id:
                    link.setdefault("seen", {}).update({k: want[k] for k in parts})
        return f"saved on the Page (screenshot {after.name})"

    def look_edit(self, remote: Remote) -> str:
        """Open the edit form, record its controls, and close it. Types and saves nothing."""
        self._require_ready()
        with browser() as (context, page):
            self._open_event(context, page, remote)
            if not self._open_edit(page):
                raise self._no_control(page, context, "edit button", EDIT, remote)
            out = f"edit form: {record(page, context, 'edit-form')} | save button: {self._edit_submit(page)}"
            page.keyboard.press("Escape")
            return out

    def _open_edit(self, page: Any) -> bool:
        button = _pick(page, "button", EDIT)
        if button is None:
            return False
        button.click()
        pause(page, 3, 5)
        guard(page, "edit-form")
        return True

    def _edit_submit(self, page: Any) -> str | None:
        box = page.get_by_role("dialog").last
        return next((n for n in SAVE if box.get_by_role("button", name=n, exact=True).count() == 1), None)

    def update(self, remote: Remote, changes: dict[str, Any], want: dict[str, Any], ev: Event) -> None:
        self.edit(remote, changes, want, ev, submit=True)


def cmd_create(key: str, submit: bool) -> int:
    """Run the scripted steps for one event with a person present: a dry run, or the submit."""
    from evsync.luma import Luma

    cfg, venues = config.load(), config.venues()
    now = int(time.time())
    ledger = Ledger.load(config.data_dir() / "ledger.json")
    lane = Facebook(cfg["targets"]["facebook"], venues)
    lane.ledger = ledger
    source = Luma(cfg["luma"]["calendar"], now=now)
    wanted = series_key(key)
    ev = next((e for e in lane.shape(source.future(), now)
               if wanted in (series_key(e.title), e.api_id, e.slug, e.api_id.removeprefix("series:"))), None)
    if ev is None:
        print(f"eventsync: no event or series {key!r} on the Luma calendar")
        return 2
    if ledger.link(ev.api_id, lane.name):
        print(f"eventsync: {ev.title} has a Facebook link in the ledger already (see `eventsync status --all`)")
        return 2
    held = lane.hold_reason(ev)
    if held:
        print(f"eventsync: {ev.title} is held: {held}")
        return 2
    want = lane.want(ev, source.doc(ev))
    print(f"{ev.title}: {lane.show('when', want['when'], ev)} at {venues[want['venue']]['facebook_place']}")
    made = lane.post(ev, want, submit=submit)
    if made is not None:
        ledger.put(ev, lane.name, state="published", remote_id=made.id, url=made.url, sent=dict(want), seen=dict(made.fields),
                   created=iso_now(now))
        lane.spent(ledger, now, "create")
        ledger.log(at=iso_now(now), kind="create", target=lane.name, title=ev.title, when=ev.when, remote_id=made.id, url=made.url)
        ledger.save()
        print(f"created: {made.url}")
    return 0


def iso_now(now: int) -> str:
    return datetime.fromtimestamp(now, ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def cmd_host(key: str, action: str, submit: bool) -> int:
    """`eventsync fb cancel|edit EVENT`: the host's controls for one mirror in the ledger.
    cancel: open the cancel dialog and check it; with ``submit``, confirm it.
    edit: open the edit form, record it, and close it (a look only: changes go through runs)."""
    cfg, venues = config.load(), config.venues()
    now = int(time.time())
    ledger = Ledger.load(config.data_dir() / "ledger.json")
    lane = Facebook(cfg["targets"]["facebook"], venues)
    lane.ledger = ledger
    wanted = series_key(key)
    hit = next(((api_id, rec, link) for api_id, rec, _, link in ledger.links(lane.name)
                if link.get("state") in LIVE_STATES and wanted in (api_id, rec.get("slug"), series_key(str(rec.get("title"))),
                                                                   api_id.removeprefix("series:"), str(link.get("remote_id")))), None)
    if hit is None:
        print(f"eventsync: no live Facebook mirror {key!r} in the ledger (see `eventsync status --all`)")
        return 2
    api_id, rec, link = hit
    remote = Remote(id=str(link["remote_id"]), status="published", fields=dict(link.get("seen") or {}), url=link.get("url"))
    if action == "edit":
        print(lane.look_edit(remote))
        return 0
    done = lane.remove(remote, str(rec.get("title")), submit=submit)
    print(done)
    if submit:
        link.update(state="cancelled", cancelled=iso_now(now))
        lane.spent(ledger, now, "urgent")
        ledger.log(at=iso_now(now), kind="cancel", target=lane.name, title=rec.get("title"), remote_id=remote.id, url=remote.url)
        ledger.save()
    return 0
