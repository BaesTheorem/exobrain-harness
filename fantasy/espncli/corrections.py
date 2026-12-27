"""corrections: ESPN's stat corrections for a week, priced in this league's points.

After a game the NFL changes official statistics: a sack goes to a different
player, a run becomes a reception, a yard total moves. ESPN lists each change
on its Stat Corrections page, and the fantasy scores follow. The request is
the one that page makes (read from the web app's scripts on 2026-12-26):
`GET /seasons/<season>/players?view=mStatCorrections` with a flat
X-Fantasy-Filter. A row holds a player id, the stat line of one game as it
is now (`stats`) and the earlier value of each stat that changed
(`updatedStatOriginalValues`). It holds no name, no position and no points,
so this module adds them:

  price()    each changed stat in league points. A stat line scores as the
             sum of value x points over its stat ids, and a D/ST override is
             keyed by the player's position id. On week 14 of 2026 that sum
             gave ESPN's own `appliedTotal` for 198 of 198 rostered player
             lines. Keyed by lineup slot it missed one. A line of a position
             that this league does not roster has no points here: most rows
             are defensive players, and ESPN also lists its "team
             quarterback" and coach entries (negative ids, like a D/ST).
  place()    the fantasy team and slot that held the player in that week,
             and whether the league's own stat line holds the new values.
  results()  for each decided matchup with a corrected starter: the two
             totals with the corrections and without them, and whether the
             winner is different.

`espn corrections` prints them. With `--new` it prints only the corrections
that no earlier run recorded, and then records them in
forecasts/corrections-<season>.jsonl (tracked: player ids and team ids, no
owner). The Tuesday routine thus reports each correction one time.

INVARIANTS
- Read-only against ESPN (client.py).
- The log is append-only, one write for each line, and record() runs after
  the report is complete. A run that fails records nothing, and the next run
  reports the same corrections.
- A correction that ESPN changes again has a different key, so it is new.
- The league read for a week (every lineup, 1.0 MB gzipped) is made only
  when that week has a correction with points in this league. A run with no
  such correction is 6 small requests, 5 kB in total (measured 2026-12-27).
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from espncli.client import (
    BENCH,
    FANTASY_DIR,
    IR,
    POS,
    SLOT,
    TZ,
    Espn,
    team_name,
    week_actual,
    week_stats,
)
from espncli.statmap import stat_name

LOG_DIR = FANTASY_DIR / "forecasts"
LOOKBACK = 2                   # weeks before the current one that a default read covers
DECIDED = {"HOME", "AWAY", "TIE"}
POS_ID = {name: pid for pid, name in POS.items()}

Scoring = dict[int, tuple[float, dict[int, float]]]


def scoring_table(settings_data: dict) -> Scoring:
    """stat id -> (points, {position id: points}) from the league's mSettings."""
    items = settings_data["settings"]["scoringSettings"].get("scoringItems") or []
    return {int(it["statId"]): (float(it.get("points") or 0.0),
                                {int(k): float(v) for k, v in (it.get("pointsOverrides") or {}).items()})
            for it in items}


def stat_points(stat_id: int, table: Scoring, pos_id: int | None) -> float:
    """What one unit of a stat is worth to a player of this position."""
    base, over = table.get(stat_id, (0.0, {}))
    return over.get(pos_id, base) if pos_id is not None else base


def points(line: dict, table: Scoring, pos_id: int | None) -> float:
    """A stat line in league points."""
    return sum(float(v) * stat_points(int(sid), table, pos_id) for sid, v in line.items())


def parse(rows: list[dict]) -> list[dict]:
    """ESPN's rows as one item for each corrected game line:
    {player_id, event, new, old}. `new` is the line as it is now and `old`
    is the same line with the earlier values put back."""
    out = []
    for r in rows or []:
        for s in r.get("stats") or []:
            orig = s.get("updatedStatOriginalValues")
            if not orig:
                continue
            new = {int(k): float(v) for k, v in (s.get("stats") or {}).items()}
            was = {int(k): float(v) for k, v in orig.items()}
            out.append({"player_id": int(r["id"]), "event": str(s.get("id") or "")[2:],
                        "new": new, "old": {**new, **was}, "changed": sorted(was)})
    return out


def key_of(week: int, item: dict) -> str:
    """The identity of one correction in the log: a later change to the same
    line gives a different key."""
    vals = ",".join(f"{sid}={item['new'].get(sid, 0.0):g}" for sid in item["changed"])
    return f"{week}:{item['player_id']}:{item['event']}:{vals}"


def price(items: list[dict], table: Scoring, index: dict[int, dict]) -> list[dict]:
    """Attach the player and the league points of each changed stat.
    `index` is {player id: {name, pos, team}} (Espn.players_index plus a card
    for each id that the index lacks). A player whose position this league
    does not roster gets no points: his line is on no team here."""
    out = []
    for it in items:
        known = index.get(it["player_id"]) or {}
        pos_id = POS_ID.get(known.get("pos") or "")
        stats = []
        for sid in it["changed"]:
            old, new = it["old"].get(sid, 0.0), it["new"].get(sid, 0.0)
            worth = stat_points(sid, table, pos_id) if pos_id else 0.0
            stats.append({"id": sid, "stat": stat_name(sid), "old": old, "new": new,
                          "pts": round((new - old) * worth, 2)})
        delta = points(it["new"], table, pos_id) - points(it["old"], table, pos_id) if pos_id else 0.0
        out.append({**it, "name": known.get("name") or "", "pos": POS.get(pos_id or 0, ""),
                    "pro": known.get("team") or 0, "pos_id": pos_id, "stats": stats, "pts": round(delta, 2)})
    return out


def cards_index(api: Espn, ids: list[int]) -> dict[int, dict]:
    """Index entries for players that the active index lacks, from their cards."""
    out = {}
    for c in api.player_cards(sorted(set(ids))) if ids else []:
        p = c.get("player") or c
        if p.get("id") is not None:
            out[int(p["id"])] = {"id": int(p["id"]), "name": p.get("fullName") or "",
                                 "pos": POS.get(p.get("defaultPositionId") or 0, ""), "team": p.get("proTeamId") or 0}
    return out


def lineups(data: dict, week: int, season: int) -> tuple[dict[int, dict], list[dict]]:
    """Who held whom in a week: {player id: {team_id, slot_id, line, actual,
    name, pos_id, pro}} from each matchup side's lineup for that scoring
    period, and the matchups themselves."""
    held: dict[int, dict] = {}
    games = [m for m in data.get("schedule") or [] if m.get("matchupPeriodId") == week]
    for m in games:
        for side in ("home", "away"):
            s = m.get(side) or {}
            for e in (s.get("rosterForCurrentScoringPeriod") or {}).get("entries") or []:
                p = (e.get("playerPoolEntry") or {}).get("player") or {}
                if p.get("id") is None:
                    continue
                held[int(p["id"])] = {
                    "team_id": s.get("teamId"), "slot_id": int(e.get("lineupSlotId", -1)),
                    "line": week_stats(p, season, week), "actual": week_actual(p, season, week),
                    "name": p.get("fullName") or "", "pos_id": p.get("defaultPositionId"),
                    "pro": p.get("proTeamId") or 0}
    return held, games


def in_score(item: dict, line: dict | None) -> bool | None:
    """True when the league's stat line holds the corrected values, False
    when it holds the earlier ones, None when it holds neither or the player
    was on no roster."""
    if line is None:
        return None
    now = [float(line.get(str(sid), line.get(sid, 0.0))) for sid in item["changed"]]
    if all(abs(v - item["new"].get(sid, 0.0)) < 1e-6 for v, sid in zip(now, item["changed"], strict=True)):
        return True
    if all(abs(v - item["old"].get(sid, 0.0)) < 1e-6 for v, sid in zip(now, item["changed"], strict=True)):
        return False
    return None


def place(items: list[dict], held: dict[int, dict], names: dict[int, str]) -> list[dict]:
    """Attach the fantasy team, the slot and the state of each correction."""
    out = []
    for it in items:
        h = held.get(it["player_id"])
        slot_id = h["slot_id"] if h else None
        out.append({**it,
                    "name": (h or {}).get("name") or it["name"],
                    "team_id": h["team_id"] if h else None,
                    "team": names.get(h["team_id"], "?") if h else None,
                    "slot_id": slot_id, "slot": SLOT.get(slot_id, "?") if slot_id is not None else None,
                    "starter": bool(h) and slot_id not in (BENCH, IR),
                    "in_score": in_score(it, h["line"]) if h else None})
    return out


def _winner(home: float, away: float) -> str:
    return "HOME" if home > away else "AWAY" if away > home else "TIE"


def results(placed: list[dict], games: list[dict], names: dict[int, str],
            held: dict[int, dict]) -> list[dict]:
    """Each decided matchup that has a corrected starter, with both totals
    with the corrections and without them. ESPN's total is the sum of its
    starter lines (39 of 39 sides in weeks 5, 13 and 15 of 2026, one of them
    with a corrected starter), so a correction that is in the line comes off
    for `without`, and one that is not yet in it goes on for `with`. A
    correction whose state is not known moves neither total, and the row
    says so. `total_off` is ESPN's total minus its own starter lines: not
    zero means that the total and the lines disagree, and then `without`
    and `with` are not safe."""
    out = []
    for m in games:
        if m.get("winner") not in DECIDED or not (m.get("home") and m.get("away")):
            continue
        sides: dict[str, dict[str, Any]] = {}
        touched = False
        for side in ("home", "away"):
            s = m[side]
            mine = [p for p in placed if p["team_id"] == s.get("teamId") and p["starter"] and p["pts"]]
            touched = touched or bool(mine)
            now = float(s.get("totalPoints") or 0.0)
            lines = sum(h["actual"] or 0.0 for h in held.values()
                        if h["team_id"] == s.get("teamId") and h["slot_id"] not in (BENCH, IR))
            sides[side] = {"team_id": s.get("teamId"), "team": names.get(s.get("teamId"), "?"),
                           "now": round(now, 2), "total_off": round(now - lines, 2),
                           "without": round(now - sum(p["pts"] for p in mine if p["in_score"] is True), 2),
                           "with": round(now + sum(p["pts"] for p in mine if p["in_score"] is False), 2),
                           "unknown": [p["name"] for p in mine if p["in_score"] is None]}
        if not touched:
            continue
        before = _winner(sides["home"]["without"], sides["away"]["without"])
        after = _winner(sides["home"]["with"], sides["away"]["with"])
        out.append({"home": sides["home"], "away": sides["away"], "espn_winner": m.get("winner"),
                    "winner_without": before, "winner_with": after, "changed": before != after})
    return out


# ---- the log --------------------------------------------------------------

def log_path(season: int) -> Path:
    return LOG_DIR / f"corrections-{season}.jsonl"


def recorded(season: int) -> set[str]:
    """The key of each correction that an earlier run recorded. A line that a
    power loss cut is not a record."""
    out: set[str] = set()
    f = log_path(season)
    if not f.exists():
        return out
    for line in f.read_text().splitlines():
        try:
            out.add(json.loads(line)["key"])
        except (ValueError, KeyError, TypeError):
            continue
    return out


def record(season: int, rows: list[dict], at: datetime | None = None) -> int:
    """Append one line for each row. Returns the number of lines written."""
    if not rows:
        return 0
    stamp = (at or datetime.now(TZ)).isoformat(timespec="minutes")
    f = log_path(season)
    f.parent.mkdir(parents=True, exist_ok=True)
    with f.open("a") as fh:
        for r in rows:
            fh.write(json.dumps({
                "at": stamp, "week": r["week"], "key": r["key"], "player_id": r["player_id"],
                "event": r["event"], "pos": r["pos"],
                "stats": {str(s["id"]): [s["old"], s["new"]] for s in r["stats"]},
                "pts": r["pts"], "team_id": r["team_id"], "slot_id": r["slot_id"],
                "in_score": r["in_score"]}, separators=(",", ":")) + "\n")
    return len(rows)


# ---- the report -----------------------------------------------------------

def report(api: Espn, weeks: list[int], new_only: bool = False) -> dict:
    """The corrections of each week, priced and placed. With `new_only` a
    correction that the log holds is left out. Nothing is recorded here: the
    caller calls record() after it printed the report."""
    table = scoring_table(api.league("mSettings"))
    index = {p["id"]: p for p in api.players_index()}
    seen = recorded(api.season) if new_only else set()
    out = []
    for week in weeks:
        items = parse(api.stat_corrections(week))
        index.update(cards_index(api, [i["player_id"] for i in items if i["player_id"] not in index]))
        priced = price(items, table, index)
        for p in priced:
            p["week"], p["key"] = week, key_of(week, p)
        scoring = [p for p in priced if p["pts"] and p["key"] not in seen]
        entry: dict[str, Any] = {"week": week, "listed": len(priced),
                                 "no_points": sum(1 for p in priced if not p["pts"]),
                                 "rows": [], "results": []}
        if scoring:
            data = api.league("mTeam", "mMatchup", "mMatchupScore", period=week)
            names = {t["id"]: team_name(t) for t in data.get("teams") or []}
            held, games = lineups(data, week, api.season)
            placed = place(scoring, held, names)
            for p in placed:
                p["name"] = p["name"] or f"player {p['player_id']}"
                p["nfl"] = api.pro((held.get(p["player_id"]) or {}).get("pro") or p["pro"])["abbrev"]
            entry["rows"] = sorted(placed, key=lambda p: (not p["starter"], p["team_id"] is None, -abs(p["pts"])))
            entry["results"] = results(placed, games, names, held)
            entry["mine"] = api.my_team_id(data)
        out.append(entry)
    return {"season": api.season, "new_only": new_only, "weeks": out}


def rows_of(rep: dict) -> list[dict]:
    return [r for w in rep["weeks"] for r in w["rows"]]


def change_text(row: dict) -> str:
    """'Receiving yards 54 -> 49, Reception 5 -> 4' for the stats that score."""
    parts = [f"{s['stat'].replace(' (per yard)', '')} {s['old']:g} -> {s['new']:g}" for s in row["stats"] if s["pts"]]
    return ", ".join(parts) or ", ".join(f"{s['stat']} {s['old']:g} -> {s['new']:g}" for s in row["stats"])


def render(rep: dict) -> None:
    weeks = rep["weeks"]
    span = f"week {weeks[0]['week']}" if len(weeks) == 1 else f"weeks {weeks[0]['week']}-{weeks[-1]['week']}"
    listed = sum(w["listed"] for w in weeks)
    rows = rows_of(rep)
    what = "new corrections with points in this league" if rep["new_only"] else "with points in this league"
    print(f"Stat corrections, {span}: ESPN lists {listed} player lines, {len(rows)} {what}")
    for w in weeks:
        if not w["rows"]:
            continue
        print(f"\n  week {w['week']}")
        for r in w["rows"]:
            where = f"{r['team']} ({r['slot']})" if r["team"] else "on no roster"
            state = {True: "in the score", False: "NOT in the score yet", None: ""}[r["in_score"]] if r["team"] else ""
            mark = "*" if r["team_id"] is not None and r["team_id"] == w.get("mine") else " "
            print(f"  {mark}{r['name'][:24]:24} {r['pos']:4} {r['nfl']:4} {r['pts']:+6.2f}  {where[:32]:32} {state}")
            print(f"      {change_text(r)}")
        for g in w["results"]:
            h, a = g["home"], g["away"]
            verdict = "THE WINNER CHANGED" if g["changed"] else "the result holds"
            print(f"    {a['team']} {a['with']:.2f} at {h['team']} {h['with']:.2f} "
                  f"(without the corrections {a['without']:.2f} at {h['without']:.2f}): {verdict}")
            unknown = h["unknown"] + a["unknown"]
            if unknown:
                print(f"      not counted, state not known: {', '.join(unknown)}")
            for side in (a, h):
                if abs(side["total_off"]) > 0.011:
                    print(f"      ESPN's total for {side['team']} is {side['total_off']:+.2f} from its own starter lines: "
                          "do not trust the two totals above")
    quiet = sum(w["no_points"] for w in weeks)
    if quiet:
        print(f"\n  {quiet} more lines have no points in this league (defensive players, or a stat that the league does not score).")
    if rows:
        print("  * = Chaos Legion. Points are the change in this league's scoring. A bench or free-agent line changes no result.")
