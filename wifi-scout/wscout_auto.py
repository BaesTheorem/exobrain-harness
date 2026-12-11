"""Measure each new Wi-Fi network with no manual step.

A launchd job runs `wifi-scout auto` when the network changes and each 15
minutes. A run measures the current network one time in a week, when all of
these are true:

- the computer is on Wi-Fi, and the network is not the home network (the home
  network gets one measurement in 30 days, as the baseline for the venues),
- the network is not a phone hotspot and no VPN tunnel is up,
- no login page is in the way.

macOS does not show the network name to a program without the location
permission. Thus a network is known by the hardware address of its router,
kept as a hash. The tool cannot tell which venue a new network belongs to, so
it sends one notification that asks. `wifi-scout auto --assign KEY VENUE`
records the answer, and each later visit is measured with no question.

Before a network has a venue, a line from a mobile carrier gets no speed test:
that data can be a phone plan.

INVARIANTS
- A run that cannot measure (offline, tunnel, login page) changes no state,
  so the next run tries again.
- `speed_at` is written only after a speed test gave a result.
- One notification for one network, and none for a network with a venue.

State: `auto.json` in the state directory.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from collections.abc import Callable
from typing import Any

import wscout_measure
from wscout_paths import DAY, HARNESS, ROOT, iso, now, offline, parse_iso, read_json, state_dir, write_atomic, write_json

AGAIN_DAYS = 7.0
HOME_DAYS = 30.0        # the home network is the baseline for the venues: one measurement in this time
HOME = "home"           # the venue id of the home measurements
NOTIFY = HARNESS / "mist-voice" / "bin" / "mist-notify"


def path() -> Any:
    return state_dir() / "auto.json"


def load() -> dict[str, Any]:
    st = read_json(path(), {}) or {}
    st.setdefault("home", [])
    st.setdefault("nets", {})
    return st


def save(st: dict[str, Any]) -> None:
    write_json(path(), st)


def net_key(mac: str) -> str:
    """A stable name for a network: a hash of its router's hardware address."""
    octets = [f"{int(x, 16):02x}" for x in mac.strip().lower().split(":")]
    return hashlib.sha1(":".join(octets).encode()).hexdigest()[:10]


def step(st: dict[str, Any], gw: dict[str, Any], measure: Callable[..., dict], notify: Callable[[str, dict, dict], None],
         log: Callable[[str], None] = print) -> str:
    """One run for the current network. Changes `st`, and returns one word that says what occurred."""
    if not gw.get("ip") or not gw.get("mac"):
        return "no-network"
    key = net_key(gw["mac"])
    net = st["nets"].get(key) or {}
    if key in st["home"]:
        return _home(st, gw, measure, log)
    if net.get("ignore"):
        return "ignored"
    if gw.get("hotspot"):
        return "hotspot"
    if gw.get("tunnel"):
        return "tunnel"
    last = parse_iso(net.get("speed_at") or net.get("light_at") or "")
    if last and now() - last < AGAIN_DAYS * DAY:
        return "fresh"
    rec = measure(net.get("venue") or "", spare_cellular=not net.get("venue"))
    if not rec.get("link"):
        return "not-wifi"
    if rec.get("captive") or rec.get("skipped") in ("offline",):
        return "login-page" if rec.get("captive") else "offline"
    rec["net"] = key
    wscout_measure.append(rec)
    net.setdefault("first", rec["at"])
    net["router"] = (rec.get("router") or {}).get("vendor")
    net["line"] = (rec.get("line") or {}).get("provider")
    if rec.get("down_mbps") is not None:
        net["speed_at"] = rec["at"]
    else:
        net["light_at"] = rec["at"]
    st["nets"][key] = net
    log(f"{iso()} measured {key}: {rec.get('down_mbps', '-')} down / {rec.get('up_mbps', '-')} up Mbps"
        + (f" ({rec['skipped']})" if rec.get("skipped") else "") + (f" for {net['venue']}" if net.get("venue") else ""))
    if not net.get("venue") and not net.get("asked"):
        notify(key, rec, net)
        net["asked"] = rec["at"]
    return "measured"


def _home(st: dict[str, Any], gw: dict[str, Any], measure: Callable[..., dict], log: Callable[[str], None]) -> str:
    """The home network: one measurement in HOME_DAYS, as the baseline that the venues compare with. No question."""
    last = parse_iso(st.get("home_speed_at") or "")
    if (last and now() - last < HOME_DAYS * DAY) or gw.get("tunnel"):
        return "home"
    rec = measure(HOME)
    if not rec.get("link") or rec.get("down_mbps") is None:
        return "home"
    rec["net"] = net_key(gw["mac"])
    wscout_measure.append(rec)
    st["home_speed_at"] = rec["at"]
    log(f"{iso()} measured the home network: {rec['down_mbps']} down / {rec.get('up_mbps', '-')} up Mbps")
    return "measured"


def message(key: str, rec: dict) -> str:
    router, line, link = rec.get("router") or {}, rec.get("line") or {}, rec.get("link") or {}
    if rec.get("down_mbps") is not None:
        got = f"{rec['down_mbps']:g} Mbps down, {rec.get('up_mbps', '?')} up"
    else:
        got = f"no speed test ({rec.get('skipped', 'no result')})"
    return (f"wifi-scout measured a new Wi-Fi network: {got}. Router: {router.get('vendor', 'unknown')}. "
            f"Line: {(line.get('provider') or 'unknown').rstrip('.')}. Channel {link.get('channel', '?')}. Which venue is this? "
            f"Tell MIST the venue, or tap Not a venue. (network {key})")


def notify(key: str, rec: dict, net: dict) -> None:
    """One banner and one Discord message that ask which venue the network belongs to."""
    if offline() or not NOTIFY.exists():
        return
    tool = ROOT / "bin" / "wifi-scout"
    context = (f"wifi-scout auto measured a network that has no venue. Network key: {key}. Record: {json.dumps(rec, sort_keys=True)[:1500]}\n"
               f"When Alex names the venue, run: '{tool}' auto --assign {key} \"<venue name>\". "
               f"When it is not a venue, run: '{tool}' auto --ignore {key}. With a venue set, a mobile-carrier line gets a "
               f"speed test at the next visit, or run: '{tool}' measure \"<venue>\" --force.")
    try:
        subprocess.run([str(NOTIFY), message(key, rec), "wifi-scout", "Purr", "console", "--discord", "--group", "wifi-scout",
                        "--id", f"wifi-scout-{key}", "--context", context,
                        "--action", f"Not a venue=cmd:'{tool}' auto --ignore {key}"],
                       capture_output=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired):
        pass


def run(log: Callable[[str], None] = print) -> str:
    """What the launchd job calls. A run with nothing to do costs two short commands."""
    if offline():
        return "offline"
    st = load()
    result = step(st, wscout_measure.gateway(), wscout_measure.measure, notify, log)
    if result == "measured":
        save(st)
    return result


def set_home(mac: str) -> str:
    st = load()
    key = net_key(mac)
    if key not in st["home"]:
        st["home"].append(key)
    save(st)
    return key


def ignore(key: str) -> bool:
    st = load()
    st["nets"].setdefault(key, {})["ignore"] = True
    save(st)
    return True


def assign(key: str, venue_id: str) -> int:
    """Give a network its venue, and put the venue on the measurements of that network that have none.
    Returns the number of measurements that changed."""
    st = load()
    net = st["nets"].setdefault(key, {})
    net["venue"] = venue_id
    net.pop("ignore", None)
    # The first measurement had no speed test when the line is a mobile carrier. With a venue, the next run does it.
    if not net.get("speed_at"):
        net.pop("light_at", None)
    save(st)
    records = wscout_measure.load()
    changed = 0
    for r in records:
        if r.get("net") == key and not r.get("venue"):
            r["venue"] = venue_id
            changed += 1
    if changed:
        write_atomic(wscout_measure.path(), "".join(json.dumps(r, sort_keys=True) + "\n" for r in records))
    return changed
