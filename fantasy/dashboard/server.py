"""Scorebug publisher: posts the lineup model snapshot to the cloud.

The dashboard itself runs in the cloud (fantasy/scorebug/: the Worker serves
the page and does the live arithmetic). The Mac's part is the heavy model,
so while the Mac is up this posts fantasy/scorebug/snapshot.py every
GAME_GAP seconds on a game day and every IDLE_GAP seconds otherwise; the
Worker stores it only when it changed. When the Mac is away, the Worker
dispatches the same snapshot on GitHub Actions instead.

It also answers http://127.0.0.1:5023 with a redirect to the cloud app, so
old links keep working.

A run can exit 0 and still report a fault that it survived: the kickoff view
raised and the games show the lineups as set (espncli.cli.kickoff_or_error),
or the season table or the Wire analysis was skipped. Those lines are on the
run's stderr, where a clean run prints nothing (0 bytes, measured
2026-12-14). `note_faults` puts them in the error log when they change and
in `/status`, and a kickoff-view fault also sends one banner and one Discord
DM for each kind of fault in a fantasy week (`ping`). The lineup watch sends
its own ping when the fault is in our matchup, so a fault in both places can
arrive twice.

INVARIANTS
- Read-only against ESPN (snapshot.py uses the read-only `espn` client).
- Nothing that a run does or raises ends `loop`: the thread is the job, and
  launchd restarts a dead process, not a dead thread. Until 2026-12-14 a
  snapshot that passed its 600 s timeout raised in the thread; the error log
  holds two such deaths, and after each the process stayed up with no
  publisher.
"""

import json
import re
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
FANTASY = HERE.parent
SNAPSHOT = FANTASY / "scorebug" / "snapshot.py"
CONF = FANTASY / "scorebug" / "scorebug.json"
NOTIFY = FANTASY.parent / "mist-voice" / "bin" / "mist-notify"
ERROR_LOG = Path.home() / "Library" / "Logs" / "exobrain" / "ff-dash-error.log"
PORT = 5023
GAME_GAP, IDLE_GAP = 120, 1800
GAME_DAYS = {0, 3, 6}  # Monday, Thursday, Sunday (datetime.weekday)

KICKOFF_FAULT = re.compile(r"kickoff view failed[^:]*: ((\w+).*)")  # the error, and its exception type

status: dict = {"last": None, "result": None, "faults": []}
pinged: set[tuple[str, int, int]] = set()


def log(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def contained(stderr: str) -> list[str]:
    """The faults that a run reported and survived: its stderr lines, each one
    time, in order, cut at 300 characters."""
    return list(dict.fromkeys(ln.strip()[:300] for ln in stderr.splitlines() if ln.strip()))


def note_faults(stderr: str, at: str) -> list[str]:
    """Record the contained faults of a run that exited 0. The error log gets
    one line for each fault that the run before did not have, and one line
    when the faults clear, so a fault that stays costs one line and not one
    for each run. Returns the faults that are new."""
    faults, old = contained(stderr), status["faults"]
    status["faults"] = faults
    new = [f for f in faults if f not in old]
    for f in new:
        log(f"{at} snapshot contained a fault: {f}")
    if old and not faults:
        log(f"{at} snapshot runs clean again")
    return new


def send(msg: str, kind: str, context: str) -> None:
    subprocess.run([str(NOTIFY), msg, "MIST Scorebug", "default", str(ERROR_LOG), "--group", "lineup-watch",
                    "--id", f"scorebug-kickoff-view-{kind}", "--discord", "--urgency", "active",
                    "--context", context, "--action", "Ask MIST=console"],
                   check=False, capture_output=True, timeout=20)


def ping(faults: list[str], at: datetime) -> list[str]:
    """One banner and one Discord DM for each kind of kickoff-view fault (the
    exception type) in a fantasy week, Tuesday to Monday. The kind is marked
    before the send, so a send that fails is not sent again: the error log
    still holds the fault. The marks are in memory, so a restart of the job
    permits one more. Returns the kinds that went out."""
    week = (at - timedelta(days=1)).isocalendar()
    sent = []
    for f in faults:
        m = KICKOFF_FAULT.search(f)
        if not m:
            continue
        err, key = m.group(1)[:200], (m.group(2), week[0], week[1])
        if key in pinged:
            continue
        pinged.add(key)
        sent.append(key[0])
        try:
            send(f"Scorebug: the kickoff view failed ({err}). The games show the lineups as set until the fault is "
                 "repaired.", key[0],
                 f"The Scorebug snapshot (fantasy/scorebug/snapshot.py, run by fantasy/dashboard/server.py) exited 0 "
                 f"and printed this on stderr: {f}. The guard is espncli.cli.kickoff_or_error. Log: {ERROR_LOG}")
        except Exception as e:  # noqa: BLE001 -- an alert that cannot go out must not stop the publisher
            log(f"{at.isoformat(timespec='seconds')} kickoff fault ping failed: {type(e).__name__}: {e}"[:300])
    return sent


def once() -> None:
    """One snapshot run: send it, keep its result for `/status`, and log a
    failure or a contained fault."""
    r = subprocess.run([sys.executable, str(SNAPSHOT), "--post"], capture_output=True, text=True,
                       timeout=600, cwd=FANTASY)
    at = datetime.now().astimezone()
    status["last"] = at.isoformat(timespec="seconds")
    status["result"] = (r.stdout.strip() or r.stderr.strip()[-300:])
    if r.returncode:
        log(f"{status['last']} snapshot failed: {status['result']}")
        return
    ping(note_faults(r.stderr, status["last"]), at)


def loop() -> None:
    while True:
        try:
            once()
        except Exception as e:  # noqa: BLE001 -- see INVARIANTS: no run ends the loop
            log(f"{datetime.now().astimezone().isoformat(timespec='seconds')} snapshot run raised: {type(e).__name__}: {e}"[:400])
        time.sleep(GAME_GAP if datetime.now().weekday() in GAME_DAYS else IDLE_GAP)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 - stdlib name
        if self.path.startswith("/status"):
            body = json.dumps(status).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
            return
        conf = json.loads(CONF.read_text()) if CONF.exists() else {}
        self.send_response(302)
        self.send_header("Location", f"{conf.get('url', '')}/?k={conf.get('view_key', '')}")
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - stdlib signature
        pass


if __name__ == "__main__":
    threading.Thread(target=loop, daemon=True).start()
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
