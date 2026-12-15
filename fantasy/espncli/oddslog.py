"""oddslog: the week's win probability at each time point, kept.

The Tuesday forecast files one number. Whether that number was right on
Tuesday, or only became right by Sunday, needs the number at each time
between, and nothing kept it: the week 14 forecast of 2026 said 62%, and how
it fell before kickoff is on record only in a chat. Two logs, both in
fantasy/forecasts/ and both tracked (player ids and team ids, no owner):

    odds-<season>.jsonl     the matchup's odds, one line when they move
    status-<season>.jsonl   every rostered player's injury tag, once a day

bin/lineup-watch runs every 15 minutes and hands each `espn check` result
to record(). A line holds the kickoff view (`p`), the lineups as set
(`p_set`), both expected totals, the league's capture rates at that hour
and how many starters have locked. `me` and `them` hold one entry for each
starter ([player id, slot id, mean, ESPN projection, chance to play, tag,
betting line 0/1, locked 0/1]); they are written when a starter, a tag or a
slot changed and at least every HEARTBEAT hours, so a reader carries the
last ones forward. When the kickoff view did not run (no capture table, or a
fault that `espn check` reports as `horizon_error`), `p` is the lineups as
set and the line says `"view": "as set"`. time_points() leaves such a line
out, because the drift test is a test of the kickoff view.

What the two logs are for:
- forecast.py history scores each time point (Brier by day of the week) and
  the drift: for a forecaster that is right about what is to come, the mean
  change from the filed number to the last number before the first lock is
  zero. The 2024-2025 Sleeper test of the kickoff view gave -0.000 on 8,735
  matchups (research/horizon_backtest.py); this log is the same test on our
  league, in real time, with the injury news included.
- status-<season>.jsonl is the archive that did not exist: which players
  with no tag on a Tuesday did not play on Sunday. ffmodel/hazard.py had to
  take that chance from the final report and the game logs, which gives an
  upper limit for the days before the report.

INVARIANTS
- Append-only. One write per line; a reader skips a line that a power loss
  cut (lines()).
- record() is idempotent: the same state twice gives one line.
- No network call in record(). snapshot() makes one league call, and a
  failure there writes nothing, so the next run does it.
- The cloud copy of lineup-watch (FANTASY_CLOUD=1) does not write: the logs
  are the Mac's, and an append from a clone is a merge conflict for no gain.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from .client import BENCH, IR, TZ

LOG = Path(__file__).resolve().parent.parent / "forecasts"
STEP = 0.02               # a change of the odds that is written at once
MIN_GAP = 1.0             # hours between lines for a change below STEP
HEARTBEAT = 6.0           # hours without a line, and between starter details, while a starter is unlocked
SNAP_HOUR = 18            # Central; the day's practice and final reports are out by then
DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def path(season: int, kind: str = "odds") -> Path:
    return LOG / f"{kind}-{season}.jsonl"


def lines(p: Path) -> list[dict]:
    """The log's lines in order; a line that does not parse (a write that
    the Mac's sleep or a power loss cut) is left out."""
    out = []
    try:
        text = p.read_text()
    except OSError:
        return out
    for ln in text.splitlines():
        try:
            row = json.loads(ln)
        except ValueError:
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


def _append(p: Path, row: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a") as f:
        f.write(json.dumps(row, separators=(",", ":")) + "\n")


def _hours(a: str, b: datetime) -> float:
    return (b - datetime.fromisoformat(a)).total_seconds() / 3600.0


def _shape(side: list[list]) -> list[tuple]:
    """What makes a starter entry new: who, where, the tag, a line, a lock.
    The means move by a tenth all day and are not a change."""
    return sorted((e[0], e[1], e[5], e[6], e[7]) for e in side)


def record(check: dict, now: datetime | None = None, log: Path | None = None) -> bool:
    """Append the odds in an `espn check` result when they are news. True
    when a line was written."""
    odds, win = check.get("odds") or {}, check.get("win") or {}
    if not odds or win.get("p") is None or check.get("week") is None:
        return False            # an idle week, or the draft has not happened
    now = now or datetime.now(TZ)
    log = log or path(int(odds["season"]))
    week = int(check["week"])
    me, them = odds.get("me") or [], odds.get("them") or []
    hz = check.get("horizon") or {}
    row: dict[str, Any] = {
        "at": now.isoformat(timespec="minutes"), "week": week, "opp": odds.get("opp"),
        "p": win["p"], "p_set": (check.get("win_set") or {}).get("p"),
        "mu": [win.get("mu_me"), win.get("mu_opp")], "sd": win.get("sd_diff"),
        "hour": hz.get("hour"), "k": [hz.get("k_hole"), hz.get("k_up")],
        "ends": [check.get("win_if_opp_unfixed"), check.get("win_if_opp_fixed")],
        "locked": sum(e[7] for e in me + them), "starters": len(me) + len(them),
    }
    if win.get("view") != "kickoff":
        row["view"] = "as set"
    past = [r for r in lines(log) if r.get("week") == week and r.get("opp") == row["opp"]]
    last = past[-1] if past else None
    detail = next((r for r in reversed(past) if "me" in r), None)
    new_shape = detail is None or _shape(detail["me"]) != _shape(me) or _shape(detail["them"]) != _shape(them)
    live = row["locked"] < row["starters"]
    if last is not None:
        gap = _hours(last["at"], now)
        moved = abs(float(row["p"]) - float(last["p"]))
        small = moved > 0 or row["p_set"] != last.get("p_set")
        flipped = row.get("view") != last.get("view")      # `p` became the other number: write the line now
        if not (new_shape or flipped or moved >= STEP or (gap >= MIN_GAP and small) or (gap >= HEARTBEAT and live)):
            return False
    if new_shape or (detail is not None and live and _hours(detail["at"], now) >= HEARTBEAT):
        row["me"], row["them"] = me, them
    _append(log, row)
    return True


def starters(rows: list[dict]) -> list[list]:
    """The `me` or `them` entries of a line from value.py rows."""
    from . import value  # noqa: PLC0415 -- cli imports this module

    out = []
    for r in rows:
        if r.get("slotId") in (BENCH, IR) or r.get("id") is None or r.get("phantom"):
            continue
        mean = value.row_mean(r)
        proj = r.get("proj")
        out.append([r["id"], r["slotId"], round(float(mean), 1) if mean is not None else None,
                    round(float(proj), 1) if proj is not None else None,
                    round(value.p_active(r), 3), r.get("tag") or r.get("status") or "", int(r.get("market") is not None),
                    int(not value.unlocked(r))])
    return out


def snapshot_due(season: int, now: datetime | None = None, log: Path | None = None) -> bool:
    """No status line for this Central day yet, and the reports are out."""
    now = now or datetime.now(TZ)
    if now.hour < SNAP_HOUR:
        return False
    rows = lines(log or path(season, "status"))
    return not rows or rows[-1].get("day") != now.date().isoformat()


def snapshot(api: Any, week: int, now: datetime | None = None, log: Path | None = None) -> bool:
    """Append today's league-wide status line when it is due: for every
    rostered player [team id, slot id, tag, ESPN projection]. True when a
    line was written."""
    from .cli import roster_rows  # noqa: PLC0415 -- cli imports this module

    now = now or datetime.now(TZ)
    log = log or path(api.season, "status")
    if not snapshot_due(api.season, now, log):
        return False
    data = api.league("mTeam", "mRoster", period=week)
    players = {}
    for t in data.get("teams") or []:
        for r in roster_rows(api, api.roster_entries(data, t["id"]), week):
            if r.get("id") is not None:
                proj = r.get("proj")
                players[str(r["id"])] = [t["id"], r["slotId"], r.get("status") or "",
                                         round(float(proj), 1) if proj is not None else None]
    if not players:
        return False
    _append(log, {"day": now.date().isoformat(), "at": now.isoformat(timespec="minutes"), "week": week, "players": players})
    return True


def run(check: dict) -> str:
    """What lineup-watch calls after its last check: the odds line, and the
    day's status line when it is due. Returns a word for the watch's log
    line; never raises."""
    if os.environ.get("FANTASY_CLOUD"):
        return ""
    said = []
    try:
        if record(check):
            said.append("odds logged")
        # `season` is on every check. `odds` is absent in a week with no matchup (our
        # playoff bye), and the league's tags are wanted for that week too.
        season = check.get("season") or (check.get("odds") or {}).get("season")
        if season and check.get("week") and snapshot_due(int(season)):
            from .client import Espn  # noqa: PLC0415

            if snapshot(Espn(), int(check["week"])):
                said.append("status logged")
    except BaseException as e:  # noqa: BLE001 - EspnError is a SystemExit; a log must never stop the watch
        if isinstance(e, KeyboardInterrupt):
            raise
        said.append(f"odds log failed: {e}")
    return "; ".join(said)


# ---- reading ---------------------------------------------------------------

def time_points(rows: list[dict], week: int, opp: int | None = None) -> dict:
    """What the log says about one week before its first lock: `first` and
    `last` (the earliest and latest lines with no starter locked), and
    `days`, the last such line of each day of the week by name. A line
    whose `p` is the lineups as set is not a time point of the kickoff view."""
    pre = [r for r in rows if r.get("week") == week and (opp is None or r.get("opp") == opp) and not r.get("locked")
           and r.get("view") != "as set"]
    days: dict[str, dict] = {}
    for r in pre:
        days[DAYS[datetime.fromisoformat(r["at"]).weekday()]] = r
    return {"first": pre[0] if pre else None, "last": pre[-1] if pre else None, "days": days}


def main(argv: list[str] | None = None) -> int:
    from .client import Espn  # noqa: PLC0415

    args = sys.argv[1:] if argv is None else argv
    api = Espn()
    rows = lines(path(api.season))
    weeks = [int(args[0])] if args else sorted({r["week"] for r in rows})[-2:]
    for w in weeks:
        print(f"week {w}")
        for r in rows:
            if r.get("week") == w:
                what = "no kickoff view, as set" if r.get("view") == "as set" else "kickoff view"
                print(f"  {r['at'][:16]}  {what} {r['p']:.3f}  as set {r['p_set'] if r['p_set'] is not None else float('nan'):.3f}  "
                      f"totals {r['mu'][0]} to {r['mu'][1]}  locked {r['locked']}/{r['starters']}" + ("  *" if "me" in r else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
