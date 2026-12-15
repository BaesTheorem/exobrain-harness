"""dynamics: how far a lineup moves between now and its locks, measured on this league.

A lineup on Tuesday is not the lineup that plays. Managers fill bye weeks,
replace players who are ruled out, and start the better bench player.
`value.kickoff_view` prices the lineup that will play, and the two rates it
needs come from here: at a given hour of the week,

    k_hole   the share of the points available from filling holes (starters
             who will score nothing: a bye, a player ruled out, an empty
             slot) that a rival gains by kickoff
    k_up     the same share for upgrades (a bench player whom ESPN projects
             above a starter who plays)

Method. ESPN's activity feed has every lineup move, add, drop and trade with
its time (league_log). Replayed on the lineup a team carried from the week
before, it gives the lineup at any moment; the positive control is that the
replay to the end of each week gives the lineup that played (156 of 156
team-weeks, weeks 2-13 of 2026). For each rival team-week and each hour of
HOURS the lineup at that hour is valued three ways on the week's final
projections (value.branch_points): as set, with holes filled, and as the
best lineup. Final projections are hindsight, so a starter who was ruled out
on Saturday is a hole at every hour before it too: the rates therefore
include how managers answer news that had not arrived yet, which is what the
kickoff view applies them to. The rates at an hour are the least-squares fit
of the points really gained by kickoff on the two amounts available, pooled
over rivals, then made non-increasing in time.

Only a team-week with a game is in the rates (playing()). The league has 13
teams, so one manager is idle each week, and an idle manager sets no lineup:
in weeks 2-13 of 2026 the 11 idle rival team-weeks gained 0.04 of the points
open on Tuesday, the 133 with a game gained 0.92. The first table counted
all 144 and read 0.54 for holes at Thursday 6 PM where the teams with a game
show 0.75. The kickoff view prices a rival who has a game.

Measured 2026 weeks 2-13 (133 rival team-weeks with a game): at Tuesday 6 PM
11.0 points of holes and 2.0 of upgrades were open and the rates were 0.95
and 0.67; Wednesday 6 PM 0.89 and 0.45; Thursday 6 PM 0.75 and 0.32; Friday
6 PM 0.70 and 0.32; Saturday 6 PM 0.57 and 0.12; Sunday 11 AM 0.34 and 0.08;
zero after Sunday 3 PM, when the rivals' changes summed to -0.04 points. The
public Sleeper leagues of 2024 and 2025 (no idle teams) gave 0.92 and 0.96
for holes from the lineup carried into the week, which agrees. Walk-forward
(each week predicted from the weeks before it, 100 team-weeks an hour), the
lineup a rival played was 13.9 points above the Tuesday 6 PM lineup as set
(RMSE 19.8). The bye fix rate that the model used before left +5.7 (9.7),
these rates +0.6 (5.9).

The rates are the league's, not one per manager. Of 12 rivals, 10 never left
a lineup with a hole unchanged in a week with a game, and each team that can
be in the 2026 playoffs with us is one of the 10. One manager (last place)
left 4 of 7 such lineups unchanged, and there the league's rate is too
high. A rate per manager, pulled toward the league's with a prior strength
of 4 team-weeks, had the same squared error on Tuesday, when the forecast is
filed (ratio 0.99 at 6 PM), and less from Wednesday on: 0.75, with a 95%
interval of 0.53 to 1.07 when the 12 managers are drawn again. 63% of that
gain is the one absent manager, and the ratio is 0.87 for the other 11. Nine
managers were predicted better and three worse. On Sleeper, where only the
start of a week can be tested, the whole gain of a manager rate came from
the 3.8% of managers who left two or more such lineups unchanged (RMSE 10.95
against 18.13). For the rest the league's rate was as good or better. Twelve
managers and one season do not show that a manager rate is better: open
until the 2027 season starts (research/horizon_backtest.py, `manager_rate`).

    history(api)       closed weeks, the log, the schedule and departed players, cached
    playing(data)      the teams with a game in each week
    lineup_at(...)     a team's lineup at a moment
    measure(hist)      the three values per team-week and hour
    rivals(hist)       the team-weeks that measure the rates
    table(rows, ...)   the rates by hour from measured team-weeks
    rates(table, h)    (k_hole, k_up) at hour h of the week
    load(api, week)    the table for `week` from the weeks before it, cached

    python3 -m espncli.dynamics            print this week's table
    python3 -m espncli.dynamics prior      write capture_prior.json

INVARIANTS
- Read-only against ESPN.
- A week's table uses only weeks before it.
- The rates count a rival's team-week only when the team had a game in it. A
  cached table from an older rule (TABLE_VERSION) is not read.
- Team ids stay in .cache/. capture_prior.json holds sums over all rivals
  and no id, so it is tracked and a fresh clone has rates in week 1.
"""

from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path
from typing import Any

from . import value
from .client import BENCH, IR, POS, SLOT_BY_NAME

CACHE_DIR = Path(__file__).resolve().parent.parent / ".cache"
PRIOR = Path(__file__).resolve().parent / "capture_prior.json"
HOUR_MS = 3_600_000
# Hours after the week's start (Tuesday 00:00 Central). 3 is after ESPN's
# Tuesday rollover, 131 is Sunday 11 AM, an hour before the first Sunday lock.
HOURS = (3, 6, 12, 18, 24, 30, 36, 42, 48, 54, 60, 66, 72, 78, 84, 90, 96, 102, 108, 114, 120, 126, 131, 135, 141, 150, 165)
SLOT_ID = {**SLOT_BY_NAME, "BE": BENCH, "IR": IR}
START_ORDER = (0, 2, 4, 6, 16, 17, 23)
MIN_COVERS = 5            # in-week adds who started in a slot, before the slot has its own cover value
TABLE_VERSION = 2         # 2: only team-weeks with a game are in the rates (2026-12-14)
COUNTED_TIERS = ("NONE", "WINNERS_BRACKET")


# ---- raw history -----------------------------------------------------------

def playing(data: dict) -> dict[str, list[int]]:
    """week -> the teams that have a game that counts in it: an opponent,
    and in a playoff week the winners' bracket.

    A manager with no game has no reason to set a lineup, and sets none.
    This league has 13 teams, so one is idle each week: in weeks 2-13 of 2026
    the 11 idle rival team-weeks gained 0.04 of the points that were open on
    Tuesday, and the 133 with a game gained 0.92. The kickoff view prices a
    rival who has a game, so only those team-weeks measure the rates."""
    periods = ((data.get("settings") or {}).get("scheduleSettings") or {}).get("matchupPeriods") or {}
    out: dict[str, set[int]] = {}
    for m in data.get("schedule") or []:
        h, a = (m.get("home") or {}).get("teamId"), (m.get("away") or {}).get("teamId")
        if h is None or a is None or (m.get("playoffTierType") or "NONE") not in COUNTED_TIERS:
            continue
        for w in periods.get(str(m.get("matchupPeriodId"))) or [m.get("matchupPeriodId")]:
            out.setdefault(str(w), set()).update((int(h), int(a)))
    return {w: sorted(ts) for w, ts in out.items()}


def history(api: Any, upto: int | None = None, path: Path | None = None) -> dict:
    """Every closed week through `upto` (default: the week before the one in
    play): each team's final rows with kickoffs, the league log, the
    projection of each player who left a roster during a week, and
    `playing`, the teams with a game in each week. Kept in
    .cache/dynamics-<season>.json; a closed week is fetched once."""
    from . import league_log  # noqa: PLC0415
    from .cli import slot_counts, week_rows  # noqa: PLC0415 -- cli imports this module
    from .client import week_proj  # noqa: PLC0415

    path = path or CACHE_DIR / f"dynamics-{api.season}.json"
    try:
        hist = json.loads(path.read_text())
    except (OSError, ValueError):
        hist = {"season": api.season, "weeks": {}, "events": [], "gone": {}, "meta": {}, "kick": {}}
    last = int(upto) if upto is not None else int(api.current_week(api.league("mStatus"))) - 1
    todo = [w for w in range(1, last + 1) if str(w) not in hist["weeks"]]
    if not todo and all(w in (hist.get("playing") or {}) for w in hist["weeks"]):
        return hist
    for w in todo:
        data, rows = week_rows(api, w)
        hist["counts"] = {str(k): v for k, v in slot_counts(data).items()}
        for rs in rows.values():
            for r in rs:
                k = r.pop("kickoff", None)
                r["kickoff_ms"] = int(k.timestamp() * 1000) if k else None
        hist["weeks"][str(w)] = {str(tid): rs for tid, rs in rows.items()}
    sched = playing(api.league("mMatchup", "mSettings"))
    hist["playing"] = {w: sched.get(w, []) for w in hist["weeks"]}
    log = league_log.load(api)
    hist["me"] = int(api.creds["team_id"])
    hist["week_starts"] = log["week_starts"]
    keep = ("at", "week", "team_id", "other_team_id", "kind", "player_id", "detail", "auto")
    hist["events"] = [{k: e.get(k) for k in keep} for e in log["events"]
                      if e["kind"] in ("lineup", "add", "drop", "trade") and e.get("at") and (e.get("week") or 0) <= last]
    for w in todo:
        have = {r["id"] for rs in hist["weeks"][str(w)].values() for r in rs}
        prev = hist["weeks"].get(str(w - 1)) or {}
        want = {r["id"] for rs in prev.values() for r in rs if r.get("id") is not None}
        want |= {e["player_id"] for e in hist["events"] if e["week"] == w and e.get("player_id") is not None}
        ids = sorted(want - have)
        for c in api.player_cards(ids, period=w) if ids else []:
            p = c.get("player") or c
            hist["gone"][f"{w}:{p.get('id')}"] = week_proj(p, api.season, w)
            hist["meta"][str(p.get("id"))] = {"pos": POS.get(p.get("defaultPositionId") or 0, "?"),
                                              "pro": p.get("proTeamId"), "eligible": p.get("eligibleSlots") or []}
        for tid in api.pro_teams():
            k = api.kickoff(tid, w)
            hist["kick"][f"{w}:{tid}"] = int(k.timestamp() * 1000) if k else None
    hist.pop("measured", None)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(hist))
        tmp.replace(path)
    except OSError:
        pass
    return hist


# ---- a lineup at a moment --------------------------------------------------

def week_state(hist: dict, w: int, tid: str) -> dict | None:
    """What the replay of one team-week needs, or None without both weeks."""
    cur = (hist["weeks"].get(str(w)) or {}).get(str(tid))
    prev = (hist["weeks"].get(str(w - 1)) or {}).get(str(tid))
    if cur is None or prev is None:
        return None
    team = int(tid)
    ev = sorted((e for e in hist["events"] if e["week"] == w and (
        (e["team_id"] == team and e["kind"] in ("lineup", "add", "drop", "trade"))
        or (e.get("other_team_id") == team and e["kind"] == "trade"))), key=lambda e: e["at"])
    return {"cur": {r["id"]: r for r in cur}, "prev": {r["id"]: r for r in prev}, "events": ev,
            "start": hist["week_starts"][w - 1], "tid": team, "week": w}


def row_at(hist: dict, state: dict, pid: Any) -> dict | None:
    """A player's row for the week (position, eligible slots, final
    projection, kickoff): from this team's final roster, or from the
    departed-player pull when the player left it during the week."""
    r = state["cur"].get(pid)
    if r is not None:
        return r
    w = state["week"]
    p = state["prev"].get(pid)
    meta = hist["meta"].get(str(pid)) or {}
    if p is None and not meta:
        return None
    pro = meta.get("pro")
    return {"id": pid, "pos": p["pos"] if p else meta.get("pos", "?"),
            "eligible": (p or {}).get("eligible") or meta.get("eligible") or [],
            "proj": hist["gone"].get(f"{w}:{pid}"), "kickoff_ms": hist["kick"].get(f"{w}:{pro}") if pro is not None else None}


def lineup_at(hist: dict, state: dict, t_ms: int | None) -> dict:
    """player id -> slot id at `t_ms` (None: the end of the week), by
    replaying the log on the carried lineup.

    ESPN writes no lineup row when an acquired player goes straight into a
    slot. So the moves of one moment are read together: a player who arrives
    takes a starter slot that a player who leaves in the same moment held,
    when the new player is eligible for it, then an empty starter slot (a position slot
    before FLEX), and the bench otherwise. With that rule the replay gives
    the final lineup of all 156 team-weeks; without it, 115."""
    slots = {pid: r["slotId"] for pid, r in state["prev"].items()}
    events = [e for e in state["events"] if t_ms is None or e["at"] <= t_ms]
    counts = hist["counts"]
    i = 0
    while i < len(events):
        j = i
        while j < len(events) and events[j]["at"] == events[i]["at"]:
            j += 1
        freed: list[int] = []
        arrive: list = []
        for e in events[i:j]:
            if e["kind"] == "drop" or (e["kind"] == "trade" and e.get("other_team_id") != state["tid"]):
                s = slots.pop(e.get("player_id"), None)
                if s is not None and s not in (BENCH, IR):
                    freed.append(s)
            elif e["kind"] in ("add", "trade"):
                arrive.append(e.get("player_id"))
        for pid in arrive:
            if pid in slots:
                continue
            elig = (row_at(hist, state, pid) or {}).get("eligible") or []
            s = next((x for x in freed if x in elig), None)
            if s is not None:
                freed.remove(s)
            else:
                held = list(slots.values())
                s = next((x for x in START_ORDER if x in elig and held.count(x) < int(counts.get(str(x), 0))), None)
            slots[pid] = s if s is not None else BENCH
        for e in events[i:j]:
            if e["kind"] == "lineup" and e.get("detail") and e.get("player_id") in slots:
                to = SLOT_ID.get(e["detail"].split(">")[-1])
                if to is not None:
                    slots[e["player_id"]] = to
        i = j
    return slots


def model_rows(hist: dict, state: dict, slots: dict, t_ms: int | None) -> list[dict]:
    """The roster at a moment as value.py rows, on the week's final
    projection: a player who has kicked off by `t_ms` is locked, and a
    player with no points to come (bye, ruled out) is a hole."""
    out = []
    for pid, s in slots.items():
        r = row_at(hist, state, pid)
        if r is None:
            continue
        k = r.get("kickoff_ms")
        proj = float(r.get("proj") or 0.0)
        out.append({"id": pid, "pos": r["pos"], "slotId": s, "eligible": r.get("eligible") or [], "proj": proj,
                    "mean": proj, "kickoff": k, "locked": bool(t_ms is not None and k is not None and k <= t_ms),
                    "actual": None, "status": "" if proj > 0 else "OUT", "opp": ""})
    return out


def started(rows: list[dict]) -> float:
    return sum(float(r.get("proj") or 0.0) for r in rows if r["slotId"] not in (BENCH, IR))


# ---- measurement -----------------------------------------------------------

def covers(hist: dict) -> dict[int, float]:
    """slot id -> the mean final projection of the players whom managers
    added during a week and started in that slot: what the wire has given
    for a hole. A slot with fewer than MIN_COVERS takes the mean of all."""
    by: dict[int, list[float]] = {}
    for w_s, teams in hist["weeks"].items():
        w = int(w_s)
        added = {(e["team_id"], e["player_id"]) for e in hist["events"] if e["week"] == w and e["kind"] == "add"}
        for tid, rs in teams.items():
            for r in rs:
                if r["slotId"] not in (BENCH, IR) and (int(tid), r["id"]) in added and (r.get("proj") or 0) > 0:
                    by.setdefault(r["slotId"], []).append(float(r["proj"]))
    every = [v for vs in by.values() for v in vs]
    pooled = sum(every) / len(every) if every else 0.0
    return {s: (sum(by[s]) / len(by[s]) if len(by.get(s, [])) >= MIN_COVERS else pooled) for s in START_ORDER}


def measure(hist: dict, hours: tuple[int, ...] = HOURS) -> list[dict]:
    """One row per team-week from week 2: `v_f` (the lineup that played) and,
    per hour, `v` (as set), `H` (holes) and `U` (upgrades) in points of the
    week's final projection, and `same` (the starters at that hour are the
    starters who played: the manager changed nothing after it). `plays` is
    whether the team had a game that week (playing()); the rates count only
    the rows where it is true."""
    counts = {int(k): v for k, v in hist["counts"].items()}
    wire = covers(hist)
    out = []
    for w in sorted(int(x) for x in hist["weeks"]):
        for tid in hist["weeks"][str(w)]:
            state = week_state(hist, w, tid)
            if state is None:
                continue
            final = {pid: r["slotId"] for pid, r in state["cur"].items()}
            replay = lineup_at(hist, state, None)
            same = ({p for p, s in final.items() if s not in (BENCH, IR)}
                    == {p for p, s in replay.items() if s not in (BENCH, IR)})
            row: dict = {"week": w, "team": int(tid), "ok": same, "plays": int(tid) in hist["playing"].get(str(w), ()),
                         "v_f": started(model_rows(hist, state, final, None)), "at": {}}
            played = {p for p, s in final.items() if s not in (BENCH, IR)}
            for h in hours:
                t = state["start"] + h * HOUR_MS
                at = lineup_at(hist, state, t)
                rows = model_rows(hist, state, at, t)
                v, filled, best = value.branch_points(rows, counts, wire, value.espn_rank)
                row["at"][str(h)] = {"v": round(v, 2), "H": round(filled - v, 2), "U": round(best - filled, 2),
                                     "same": {p for p, s in at.items() if s not in (BENCH, IR)} == played}
            out.append(row)
    return out


def sums(rows: list[dict], hours: tuple[int, ...] = HOURS) -> dict[str, dict[str, float]]:
    """The least-squares sums per hour over team-weeks: n, HH, UU, HU, Hg, Ug
    (g = points gained from that hour to kickoff), and the plain sums H, U, g."""
    out: dict[str, dict[str, float]] = {}
    for h in hours:
        acc = {"n": 0.0, "HH": 0.0, "UU": 0.0, "HU": 0.0, "Hg": 0.0, "Ug": 0.0, "H": 0.0, "U": 0.0, "g": 0.0}
        for r in rows:
            a = r["at"].get(str(h))
            if a is None:
                continue
            g = r["v_f"] - a["v"]
            hh, uu = a["H"], a["U"]
            for k, x in (("n", 1.0), ("HH", hh * hh), ("UU", uu * uu), ("HU", hh * uu), ("Hg", hh * g), ("Ug", uu * g),
                         ("H", hh), ("U", uu), ("g", g)):
                acc[k] += x
        out[str(h)] = {k: round(v, 3) for k, v in acc.items()}
    return out


def _non_increasing(ys: list[float], ws: list[float]) -> list[float]:
    """The weighted least-squares fit of `ys` that never rises (pool adjacent
    violators): a rate later in the week is never above an earlier one."""
    blocks: list[list[float]] = []      # [value, weight, count]
    for y, w in zip(ys, ws, strict=True):
        blocks.append([y, max(w, 1e-9), 1])
        while len(blocks) > 1 and blocks[-2][0] < blocks[-1][0]:
            y2, w2, n2 = blocks.pop()
            y1, w1, n1 = blocks.pop()
            blocks.append([(y1 * w1 + y2 * w2) / (w1 + w2), w1 + w2, n1 + n2])
    out: list[float] = []
    for y, _, n in blocks:
        out += [y] * int(n)
    return out


def table(parts: list[dict[str, dict[str, float]]], hours: tuple[int, ...] = HOURS) -> dict:
    """The rates by hour from one or more sums() (this season's weeks, and
    the tracked sums of an earlier season): the two-variable least-squares
    fit with no intercept, each rate held in [0, 1], k_up at most k_hole,
    and both made non-increasing over the week."""
    kh, ku, wh, wu, ns = [], [], [], [], []
    for h in hours:
        acc = {k: sum(float((p.get(str(h)) or {}).get(k, 0.0)) for p in parts)
               for k in ("n", "HH", "UU", "HU", "Hg", "Ug", "H", "U", "g")}
        det = acc["HH"] * acc["UU"] - acc["HU"] ** 2
        if det > 1e-6:
            a = (acc["Hg"] * acc["UU"] - acc["Ug"] * acc["HU"]) / det
            b = (acc["Ug"] * acc["HH"] - acc["Hg"] * acc["HU"]) / det
        else:       # one of the two amounts is absent at this hour: one rate for the points that are there
            a = b = acc["g"] / (acc["H"] + acc["U"]) if acc["H"] + acc["U"] > 0 else 0.0
        kh.append(min(1.0, max(0.0, a)))
        ku.append(min(1.0, max(0.0, b)))
        wh.append(acc["HH"])
        wu.append(acc["UU"])
        ns.append(acc["n"])
    kh = _non_increasing(kh, wh)
    ku = [min(a, b) for a, b in zip(_non_increasing(ku, wu), kh, strict=True)]
    return {"hours": list(hours), "k_hole": [round(x, 3) for x in kh], "k_up": [round(x, 3) for x in ku],
            "team_weeks": int(max(ns, default=0))}


def rates(tab: dict | None, hour: float) -> tuple[float, float] | None:
    """(k_hole, k_up) at `hour` of the week, on a straight line between the
    measured hours; the first measured hour before it, and zero after the
    last. None without a table."""
    if not tab or not tab.get("hours"):
        return None
    hs, kh, ku = tab["hours"], tab["k_hole"], tab["k_up"]
    if hour <= hs[0]:
        return kh[0], ku[0]
    if hour >= hs[-1]:
        return 0.0, 0.0
    for i in range(1, len(hs)):
        if hour <= hs[i]:
            f = (hour - hs[i - 1]) / (hs[i] - hs[i - 1])
            return kh[i - 1] + f * (kh[i] - kh[i - 1]), ku[i - 1] + f * (ku[i] - ku[i - 1])
    return 0.0, 0.0


def prior() -> dict | None:
    try:
        return json.loads(PRIOR.read_text())
    except (OSError, ValueError):
        return None


def rivals(hist: dict, through: int | None = None) -> list[dict]:
    """The team-weeks that measure the rates: another manager's, in a week
    with a game, through week `through`."""
    return [r for r in measure(hist) if r["team"] != hist.get("me") and r["plays"]
            and (through is None or r["week"] <= through)]


def load(api: Any, week: int) -> dict | None:
    """The table for `week`: rival team-weeks of this season in the closed
    weeks before it, pooled with the tracked sums of an earlier season. Kept
    in .cache/capture-<season>-tNN.json, NN the last week it counts. When
    ESPN cannot be read, the last table of this season, else the tracked
    prior alone, else None (the caller then prices the lineups as set). A
    cloud run (FANTASY_CLOUD, or SCOREBUG_SOURCE=cloud) reads the tracked
    prior only, which the Tuesday routine writes again each week."""
    def read(through: int) -> dict | None:
        try:
            tab = json.loads((CACHE_DIR / f"capture-{api.season}-t{through:02d}.json").read_text())
        except (OSError, ValueError):
            return None
        return tab if tab.get("v") == TABLE_VERSION else None     # a table from an older rule is measured again

    pr = prior()
    if os.environ.get("FANTASY_CLOUD") or os.environ.get("SCOREBUG_SOURCE") == "cloud":
        # A cloud runner has no cache, and the history is about 30 league
        # reads on each run: the tracked sums are the table there.
        return table([pr["sums"]]) if pr else None
    tab = read(week - 1)
    if tab:
        return tab
    old = [pr["sums"]] if pr and pr.get("season") != api.season else []
    try:
        through = min(week, int(api.current_week(api.league("mStatus")))) - 1      # a week still in play is not history
        tab = read(through)
        if tab:
            return tab
        hist = history(api, through)
        rows = rivals(hist, through)
        tab = table([sums(rows), *old])
        tab.update({"v": TABLE_VERSION, "season": api.season, "through": through,
                    "wire": {str(k): round(v, 2) for k, v in covers(hist).items()},
                    "replayed": f"{sum(1 for r in rows if r['ok'])} of {len(rows)}"})
    except BaseException as e:  # noqa: BLE001 - EspnError is a SystemExit; an unreadable history means the last table, not a crash
        if isinstance(e, KeyboardInterrupt):
            raise
        print(f"dynamics: history unavailable ({e})", file=sys.stderr)
        for through in range(week - 1, 0, -1):                    # this season's last table under the current rule
            tab = read(through)
            if tab:
                return tab
        return table([pr["sums"]]) if pr else None
    if not tab["team_weeks"]:
        return table([pr["sums"]]) if pr else None
    try:        # several readers can build the week's first table at once: a temp name for each
        path = CACHE_DIR / f"capture-{api.season}-t{through:02d}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(tab))
        tmp.replace(path)
    except OSError:
        pass
    return tab


def main(argv: list[str] | None = None) -> int:
    from .client import Espn  # noqa: PLC0415

    args = sys.argv[1:] if argv is None else argv
    api = Espn()
    week = api.current_week(api.league("mStatus"))
    if args[:1] == ["prior"]:
        hist = history(api, week - 1)
        rows = rivals(hist)
        weeks = sorted({r["week"] for r in rows})
        out = {"season": api.season, "weeks": f"{weeks[0]}-{weeks[-1]}", "team_weeks": len(rows),
               "population": "rival team-weeks with a game", "replayed": f"{sum(1 for r in rows if r['ok'])} of {len(rows)}",
               "sums": sums(rows)}
        PRIOR.write_text(json.dumps(out, indent=1) + "\n")
        print(f"wrote {PRIOR.name}: {len(rows)} rival team-weeks, weeks {out['weeks']}")
        return 0
    tab = load(api, week)
    if not tab:
        print("no table")
        return 1
    print(f"week {week}: {tab['team_weeks']} rival team-weeks through week {tab.get('through')}, replay {tab.get('replayed')}")
    for h, a, b in zip(tab["hours"], tab["k_hole"], tab["k_up"], strict=True):
        day = ("Tue", "Wed", "Thu", "Fri", "Sat", "Sun", "Mon")[int(h // 24)]
        print(f"  {day} {int(h % 24):02d}:00  holes {a:.2f}  upgrades {b:.2f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
