#!/usr/bin/env python3
"""
Polls the Awair Element local API every run. It ALWAYS logs the reading to the
air-log time series (24/7, so the bedroom's overnight CO2/humidity is captured),
and fires a mist-notify banner AND a Discord DM only when levels exceed
configured thresholds DURING active hours (so no 3am banners).

Hysteresis prevents notification spam: after notifying, suppress same-tier
alerts for HYSTERESIS_MIN minutes. Persists state in awair/state.json.

Config:
  - harness .env (AWAIR_HOST, DISCORD_NOTIFY_CHAT_ID)
  - the DM goes out through bin/discord-dm (token, notify policy, send log)
Tunable constants below.

INVARIANTS (do not break these in an edit):
  - Log first, alert second: every successful poll appends to air-log.csv,
    including quiet-hours readings. Alerting logic must never gate logging.
  - air-log.csv is append-only with a stable column order; other tools chart
    it, so schema changes need a migration, not an in-place reorder.
  - No notifications outside ACTIVE_HOUR_START..END, and hysteresis state
    lives in state.json; both exist to stop 3am banner spam.
"""

import json
import socket
import subprocess
import sys
import urllib.request
from datetime import datetime
from pathlib import Path

HARNESS_DIR = Path(__file__).resolve().parent.parent
STATE_FILE = Path(__file__).resolve().parent / "state.json"
AIR_CSV = Path(__file__).resolve().parent / "air-log.csv"
LOG_FILE = Path.home() / ".claude" / "channels" / "awair" / "co2-watcher.log"

CO2_WARN = 1000
CO2_URGENT = 1500
HYSTERESIS_MIN = 30
ACTIVE_HOUR_START = 7
ACTIVE_HOUR_END = 23


def load_env():
    env_path = HARNESS_DIR / ".env"
    if not env_path.exists():
        return {}
    out = {}
    for line in env_path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        out[k.strip()] = v.strip()
    return out


def log(msg):
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().isoformat(timespec="seconds")
    with LOG_FILE.open("a") as f:
        f.write(f"[{ts}] {msg}\n")


def fetch_air_data(host):
    url = f"http://{host}/air-data/latest"
    with urllib.request.urlopen(url, timeout=5) as r:
        return json.loads(r.read())


def resolve_host(host):
    """Return an IP for host, or None. mDNS .local names often fail to
    resolve from a launchd context, so callers fall back to a cached IP."""
    try:
        return socket.gethostbyname(host)
    except OSError:
        return None


def fetch_with_fallback(host, state):
    """Try the configured host, then a cached last-known IP. Returns
    (data, ip_used) on success or (None, None). Self-heals the cache so the
    watcher never goes silently blind when mDNS resolution flakes out."""
    candidates = []
    ip = resolve_host(host)
    if ip:
        candidates.append(ip)
    elif host not in (state.get("last_ip"),):
        candidates.append(host)  # let urllib try in case it resolves differently
    cached = state.get("last_ip")
    if cached and cached not in candidates:
        candidates.append(cached)

    last_err = None
    for cand in candidates:
        try:
            data = fetch_air_data(cand)
            if cand[0].isdigit():
                state["last_ip"] = cand
            return data, cand
        except Exception as e:  # noqa: BLE001 -- try the next candidate
            last_err = e
    if last_err:
        log(f"fetch failed (tried {candidates}): {last_err}")
    return None, None


CSV_COLS = ["timestamp", "co2", "co2_est", "humid", "temp", "pm25", "voc", "score"]


def append_csv(now, data):
    """Append one reading to the air-log time series (source of truth for the
    daily rollup). Best-effort: a logging failure must never block alerting."""
    def fmt(key, ndigits=None):
        v = data.get(key)
        if v is None:
            return ""
        return round(v, ndigits) if ndigits is not None else v

    row = [
        now.isoformat(timespec="seconds"),
        fmt("co2"), fmt("co2_est"), fmt("humid", 1),
        fmt("temp", 1), fmt("pm25"), fmt("voc"), fmt("score"),
    ]
    try:
        new = not AIR_CSV.exists()
        with AIR_CSV.open("a") as f:
            if new:
                f.write(",".join(CSV_COLS) + "\n")
            f.write(",".join(str(c) for c in row) + "\n")
    except OSError as e:
        log(f"csv append failed: {e}")


def load_state():
    if not STATE_FILE.exists():
        return {}
    try:
        return json.loads(STATE_FILE.read_text())
    except json.JSONDecodeError:
        return {}


def save_state(state):
    STATE_FILE.write_text(json.dumps(state, indent=2))


NOTIFY_BIN = HARNESS_DIR / "mist-voice" / "bin" / "mist-notify"
FAIL_LOG = Path.home() / "Library" / "Logs" / "exobrain" / "awair-failures.log"
STALE_HOURS = 24  # no successful poll for this long -> one banner per day


def notify(message, title, sound, link, group="awair"):
    """Banner through mist-notify (history, Console bell, click target).
    Best-effort: a notification failure must never stop logging."""
    try:
        subprocess.run(
            [str(NOTIFY_BIN), message, title, sound, link, "--group", group],
            check=False, timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as e:
        log(f"notify failed: {e}")


def record_failure(msg):
    FAIL_LOG.parent.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().isoformat(timespec="seconds")
    with FAIL_LOG.open("a") as f:
        f.write(f"[{ts}] co2-watcher: {msg}\n")


def check_stale(now, state):
    """Called after a failed poll. The watcher used to return with no alert on every
    fetch failure, so a moved device IP or a dead Local API left the air log
    frozen for weeks with nothing saying so. Banner once per day when the last
    good reading is older than STALE_HOURS."""
    last_ok = state.get("last_ok")
    if last_ok:
        last = datetime.fromisoformat(last_ok)
    elif AIR_CSV.exists():
        last = datetime.fromtimestamp(AIR_CSV.stat().st_mtime)
    else:
        return
    hours = (now - last).total_seconds() / 3600
    if hours < STALE_HOURS or not in_active_hours(now):
        return
    today = now.date().isoformat()
    if state.get("stale_notified") == today:
        return
    msg = f"no Awair reading for {hours:.0f}h (last {last.isoformat(timespec='minutes')})"
    record_failure(msg)
    notify(f"Awair watcher: {msg}. Check the device IP in awair/state.json.",
           "Exobrain ERROR", "Basso", str(LOG_FILE))
    state["stale_notified"] = today
    save_state(state)


def notify_discord(channel_id, message):
    """Send a DM to Alex through bin/discord-dm. That one sender applies the
    notify policy (the switches, mutes and quiet hours of the MIST Console
    dashboard) and copies the message into the bot's conversation log.
    Shelled out, not imported: top-level dirs are islands.
    Best-effort: log and return on failure."""
    if not channel_id:
        log("discord skip: missing DISCORD_NOTIFY_CHAT_ID")
        return
    try:
        r = subprocess.run([str(HARNESS_DIR / "bin" / "discord-dm"), "-"], input=message, text=True,
                           capture_output=True, timeout=30)
    except Exception as e:  # noqa: BLE001 -- an alert must never stop the logger
        log(f"discord send failed: {e}")
        return
    note = (r.stderr or "").strip()[-200:]
    if r.returncode != 0:
        log(f"discord send failed: {note or r.returncode}")
    elif note:
        log(note)   # the policy dropped or held it, and says why


def in_active_hours(now):
    return ACTIVE_HOUR_START <= now.hour < ACTIVE_HOUR_END


def main():
    env = load_env()
    host = env.get("AWAIR_HOST")
    if not host:
        log("AWAIR_HOST not set in .env; exiting")
        sys.exit(0)

    now = datetime.now()

    state = load_state()
    prev_ip = state.get("last_ip")
    data, _ = fetch_with_fallback(host, state)
    if state.get("last_ip") != prev_ip:
        save_state(state)
    if data is None:
        # fetch_with_fallback already logged the failure
        check_stale(now, state)
        return
    state["last_ok"] = now.isoformat(timespec="seconds")
    state.pop("stale_notified", None)
    save_state(state)

    co2 = data.get("co2")
    if co2 is None:
        log(f"no co2 in response: {data}")
        return

    # Log every reading, around the clock -- overnight bedroom air is the data we
    # most want. Alerts, below, still respect active hours so we don't wake Alex.
    append_csv(now, data)

    if not in_active_hours(now):
        return

    tier = None
    if co2 >= CO2_URGENT:
        tier = "urgent"
    elif co2 >= CO2_WARN:
        tier = "warn"

    if tier is None:
        return

    last_iso = state.get(f"last_{tier}")
    if last_iso:
        last = datetime.fromisoformat(last_iso)
        if (now - last).total_seconds() < HYSTERESIS_MIN * 60:
            return

    score = data.get("score", "?")
    pm25 = data.get("pm25", "?")
    msg = f"CO2 {co2} ppm (score {score}, PM2.5 {pm25}) -- open a window"
    urgent = tier == "urgent"
    notify(msg, "Exobrain URGENT: Air quality" if urgent else "Exobrain: Air quality",
           "Basso" if urgent else "Purr", "console")

    emoji = "🚨" if tier == "urgent" else "🌬️"
    notify_discord(env.get("DISCORD_NOTIFY_CHAT_ID"), f"{emoji} **Air quality** -- {msg}")
    log(f"notified {tier}: co2={co2} score={score} pm25={pm25}")

    state[f"last_{tier}"] = now.isoformat(timespec="seconds")
    save_state(state)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001 -- log and banner any crash, then fail
        import traceback
        log(f"crashed: {exc!r}")
        record_failure(f"crashed: {exc!r}\n{traceback.format_exc()}")
        notify(f"Awair CO2 watcher crashed: {exc!r}", "Exobrain ERROR", "Basso", str(FAIL_LOG))
        sys.exit(1)
