#!/usr/bin/env python3
"""kickoff_clock: the kickoff view at each stage of a week, before that week is played.

`espncli.value.kickoff_view` depends on the clock: the capture rates fall
with the hour of the week and each kickoff locks players. The unit tests
plant one state at a time, and the backtests score Tuesday. Neither runs
the live rosters through the states between, and those states arrive one
time a week, at a time when a fault costs a real number. On 2026-12-14 this
trial found one that both had missed: with every starter locked and no
points on the board, a rival's OUT receiver counted at his full projection
(0.512 where the lineups as set gave 0.681).

So this moves the clock. It reads a week's rosters from ESPN as they are
now, makes each rival a stand-in opponent for our team, and runs
`cli.matchup_view` at ten moments from Tuesday 6 PM to Monday 10 PM. A
player whose game has started at the simulated moment is locked, as on a
game day. For each moment it prints the capture rates, the share of
starters locked, the mean of the kickoff view and of the lineups as set,
and the distance between the two. Exit 1 when a matchup raised or reported
`horizon_error`.

    kickoff_clock.py --week 15

Run it after a change to the kickoff view, and before the first week on a
changed view. What to read: no error at any moment, the rates fall to 0 by
Sunday 6 PM, and the two numbers close on each other as the locks arrive.
At a moment with every starter locked the distance that stays is the
as-set model's own: it holds a locked starter with a `p_play` and no points
as a mixture, where the kickoff view takes a locked player with no ruling
tag as active (0.003 on average and 0.024 at most on the week 15 rosters of
2026-12-14).

The rosters do not change during the trial. The view expects us to fill our
holes and set our best lineup, and in the trial nobody does, so the kickoff
number stays above the lineups as set until our players lock and then falls
to it. That fall belongs to the trial. In a week the watch and the lineup
routine make those moves. A rival gives the opposite effect: the number
rises while that rival's rates fall with nothing done.

INVARIANTS
- Read-only against ESPN. Nothing is written: the output is the terminal.
- The clock (`cli.now`) and the pairings (`cli.find_matchup`) change in this
  process only.
- The output holds team ids in an error line and aggregates elsewhere.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

FANTASY = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(FANTASY))

from espncli import cli  # noqa: E402
from espncli.client import TZ, Espn  # noqa: E402
from espncli.league_log import week_starts  # noqa: E402

# Hours after the week's start (Tuesday 00:00 Central, league_log.week_starts).
MOMENTS = [("Tue 6 PM", 18), ("Wed 6 PM", 42), ("Thu 6 PM", 66), ("Thu 9 PM", 69), ("Fri 6 PM", 90),
           ("Sat 6 PM", 114), ("Sun 11 AM", 131), ("Sun 2 PM", 134), ("Sun 6 PM", 138), ("Mon 10 PM", 166)]
BENCH = (20, 21)


def trial(api: Espn, week: int) -> tuple[list[dict], list[tuple]]:
    data = api.league("mTeam", "mRoster", "mMatchup", "mMatchupScore", "mSettings", period=week)
    mine = api.resolve_team(data, None)["id"]
    rivals = [t["id"] for t in data["teams"] if t["id"] != mine]
    start = datetime.fromtimestamp(week_starts(api)[week - 1] / 1000, tz=TZ)
    real_now, real_find = cli.now, cli.find_matchup
    rows, errors = [], []
    try:
        for label, hours in MOMENTS:
            at = start + timedelta(hours=hours)
            cli.now = lambda at=at: at
            ps, sets, locked, total, hz = [], [], 0, 0, {}
            for r in rivals:
                cli.find_matchup = lambda d, w, tid, r=r: {"matchupPeriodId": week, "id": 0, "home": {"teamId": mine},
                                                           "away": {"teamId": r}}
                try:
                    m = cli.matchup_view(api, week, data, mine)
                except BaseException as e:  # noqa: BLE001 -- the trial counts each failure, an exit included
                    errors.append((label, r, f"raised {type(e).__name__}: {e}"[:200]))
                    continue
                if not m or not m.get("opp"):
                    errors.append((label, r, "no matchup view"))
                    continue
                if m.get("horizon_error"):
                    errors.append((label, r, m["horizon_error"]))
                ps.append(m["win"]["p"])
                sets.append(m["win_set"]["p"])
                hz = m.get("horizon") or hz
                starters = [x for x in m["me"]["rows"] + m["opp"]["rows"] if x["slotId"] not in BENCH]
                locked += sum(1 for x in starters if x["locked"])
                total += len(starters)
            gap = [abs(a - b) for a, b in zip(ps, sets, strict=True)]
            rows.append({"at": label, "k_hole": hz.get("k_hole"), "k_up": hz.get("k_up"), "locked": f"{locked}/{total}",
                         "pairings": len(ps), "kickoff": round(sum(ps) / len(ps), 3) if ps else None,
                         "as_set": round(sum(sets) / len(sets), 3) if sets else None,
                         "mean_gap": round(sum(gap) / len(gap), 3) if gap else None,
                         "max_gap": round(max(gap), 3) if gap else None})
            print(json.dumps(rows[-1]), flush=True)
    finally:
        cli.now, cli.find_matchup = real_now, real_find
    return rows, errors


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("--week", type=int, help="the fantasy week (default: ESPN's current week)")
    args = ap.parse_args()
    api = Espn()
    week = args.week or api.current_week(api.league("mStatus"))
    t0 = time.time()
    rows, errors = trial(api, week)
    n = sum(r["pairings"] for r in rows)
    print(f"week {week}: {len(rows)} moments, {n} matchups priced in {time.time() - t0:.0f} s, {len(errors)} errors")
    for e in errors[:20]:
        print("  ERROR", *e)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
