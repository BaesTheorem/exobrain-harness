#!/usr/bin/env python3
"""season_retro: a closed season rebuilt from ESPN's own record.

The Season log tells what was decided and why. This script measures what the
decisions were worth, for every team, from the lineups that played. Built
2026-12-29 for the 2026 retrospective; run it again at the end of a season.

  luck    All-play record through the regular season: each week a team
          plays every other team that had a game. Wins less the all-play
          expectation is schedule luck.
  split   Points For in three parts that add up to the real total.
          draft: the 16 players a team drafted, never changed, with the
                 lineup that ESPN's projection sets each week.
          moves: the real roster with that same default lineup, less draft.
          calls: the lineup that played, less the default lineup.
          `left` is the hindsight best lineup less the lineup that played.
          The three records (draft, default, real) hold each opponent's real
          score fixed, so they count wins that the management bought.
  by pos  `moves` again, by the position of the player, with the number of
          dead slots in the draft-only lineup (a starter that ESPN projected
          for nothing: cut, hurt, or on a bye with no drafted cover). A team
          with many dead slots gets a large `moves` from plain repair, so
          read `moves` next to DEAD before you compare two managers.
  picks   Every pick against the picks next to it: season points less the
          median of the six nearest picks at the same position. Summed by
          team, it is a draft grade that reality sets.
  adds    Each add of ours with its own drop: both players' points from the
          add to the end of the record, and the weeks and started points of
          that stay on our roster. The drop is the one ESPN's transaction
          row names. The activity feed has the add and the drop as separate
          rows, so a waiver run with three claims does not say there which
          drop belongs to which add. A summary line counts the adds by kind
          and position and how often the add outscored its drop.
  lost    Each waiver claim of ours that failed, and what the player scored
          afterwards.
  calls   Each week of ours: the starters that differ from the default
          lineup, with the points on each side.

    python3 research/season_retro.py [--fresh] [--json] [--team NAME]

The raw pull is cached in `.cache/retro-<season>-raw.json` and the result in
`.cache/retro-<season>.json`. Both name the league's teams, so they stay in
the gitignored cache and never enter `out/`.

INVARIANTS
- Read-only: GETs through `Espn.league` only.
- A team-week counts only when the team had a game that counts
  (`espncli.dynamics.playing`): an idle week and a consolation game say
  nothing about a lineup.
- The default lineup is chosen on ESPN's stored weekly projection. That
  value is the pre-game projection (its correlation with the result was 0.46
  to 0.58 in weeks 3, 9 and 16 of 2026; a live value would be near 1).
- Control, printed with every run: the starters' points must equal ESPN's
  official score for every team-week, draft + moves + calls must equal the
  real Points For, and every add of ours must have a transaction row.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
FANTASY = HERE.parent
sys.path.insert(0, str(FANTASY))

from espncli import league_log  # noqa: E402
from espncli.cli import week_closed, week_rows  # noqa: E402
from espncli.client import BENCH, IR, POS, TZ, Espn, season_actual, team_name, week_actual, week_proj  # noqa: E402
from espncli.dynamics import playing  # noqa: E402

CACHE = FANTASY / ".cache"
SLOT_POS = {0: ("QB",), 2: ("RB",), 4: ("WR",), 6: ("TE",), 16: ("D/ST",), 17: ("K",), 23: ("RB", "WR", "TE")}
FILL_ORDER = (0, 2, 4, 6, 16, 17, 23)        # fixed slots first, the flex last
NEIGHBORS = 3                                 # picks at the position on each side of a pick
POSITIONS = ("QB", "RB", "WR", "TE", "K", "D/ST")
ROW_KEYS = ("slotId", "id", "name", "pos", "proj", "actual", "opp")
PAIR_WINDOW_MS = 60_000                       # a feed row and its transaction row differ by a second or two
GROUPS = {"RB": "RB/WR/TE", "WR": "RB/WR/TE", "TE": "RB/WR/TE", "QB": "QB", "K": "K and D/ST", "D/ST": "K and D/ST"}


# ---- the pull ---------------------------------------------------------------

def chunks(ids: list[int], n: int = 50) -> list[list[int]]:
    return [ids[i:i + n] for i in range(0, len(ids), n)]


def swaps(txs: list[dict]) -> list[dict]:
    """Each executed claim and free-agent add as ESPN stored it: the add with
    the drop that the same row names, for every team."""
    out: list[dict] = []
    seen: set[str] = set()
    for x in txs:
        if x.get("status") != "EXECUTED" or x.get("type") not in ("WAIVER", "FREEAGENT") or x.get("id") in seen:
            continue
        seen.add(x["id"])
        items = x.get("items") or []
        add = next((i.get("playerId") for i in items if i.get("type") == "ADD"), None)
        if add is None:
            continue
        out.append({"team": x.get("teamId"), "at": x.get("processDate") or x.get("proposedDate"), "add": add,
                    "drop": next((i.get("playerId") for i in items if i.get("type") == "DROP"), None)})
    return out


def pull(api: Espn) -> dict[str, Any]:
    """Everything the analysis reads, as plain JSON."""
    base = api.league("mTeam", "mSettings", "mStatus")
    current = api.current_week(base)
    settings = base["settings"]
    counts = {str(k): v for k, v in settings["rosterSettings"]["lineupSlotCounts"].items() if v}
    teams = {str(t["id"]): team_name(t) for t in base["teams"]}
    weeks: dict[str, dict[str, list[dict]]] = {}
    plays: dict[str, list[int]] = {}
    schedule: list[dict] = []
    for w in range(1, current + 1):
        data, rows = week_rows(api, w)
        if not week_closed(rows):
            break
        weeks[str(w)] = {str(tid): [{k: r.get(k) for k in ROW_KEYS} for r in rs] for tid, rs in rows.items()}
        plays = playing(data)
        schedule = [{"week": m.get("matchupPeriodId"), "tier": m.get("playoffTierType") or "NONE",
                     "winner": m.get("winner"),
                     "home": (m.get("home") or {}).get("teamId"), "away": (m.get("away") or {}).get("teamId"),
                     "home_pts": (m.get("home") or {}).get("totalPoints"),
                     "away_pts": (m.get("away") or {}).get("totalPoints")} for m in data.get("schedule") or []]
    last = max(int(w) for w in weeks)
    picks = [{"pick": p["overallPickNumber"], "round": p["roundId"], "team": p["teamId"], "id": p["playerId"],
              "auto": bool(p.get("autoDraftTypeId"))}
             for p in api.league("mDraftDetail")["draftDetail"]["picks"]]
    feed = league_log.fetch_raw(api, last)
    starts = league_log.week_starts(api)
    me = int(api.creds["team_id"])
    log = league_log.normalize(feed, [int(t) for t in teams], me, starts)
    events = [e for e in log["events"] if e["kind"] in ("add", "drop", "claim_failed", "claim_canceled", "trade")]
    ids = {p["id"] for p in picks} | {r["id"] for ts in weeks.values() for rs in ts.values() for r in rs}
    ids |= {e["player_id"] for e in events if e.get("player_id")} | {e["drop_id"] for e in events if e.get("drop_id")}
    cards: dict[str, dict] = {}
    for part in chunks(sorted(i for i in ids if i is not None)):
        for c in api.player_cards(part):
            p = c.get("player") or c
            cards[str(p["id"])] = {"name": p.get("fullName") or "?", "pos": POS.get(p.get("defaultPositionId") or 0, "?"),
                                   "season": season_actual(p, api.season) or 0.0,
                                   "weeks": {str(w): week_actual(p, api.season, w) for w in range(1, last + 1)}}
    # The drafted players need each week's projection too: the draft-only
    # team sets its lineup on it. A card carries one week's projection only.
    drafted = sorted({p["id"] for p in picks})
    proj: dict[str, dict[str, float | None]] = {str(i): {} for i in drafted}
    for w in range(1, last + 1):
        for part in chunks(drafted):
            for c in api.pool({"filterIds": {"value": part}}, period=w):
                p = c.get("player") or c
                proj[str(p["id"])][str(w)] = week_proj(p, api.season, w)
    return {"season": api.season, "me": me, "teams": teams, "counts": counts,
            "reg_weeks": settings["scheduleSettings"]["matchupPeriodCount"], "last": last, "weeks": weeks,
            "playing": plays, "schedule": schedule, "picks": picks, "events": events,
            "swaps": swaps(feed["transactions"]), "cards": cards, "proj": proj,
            "week_starts": starts, "pulled": datetime.now(TZ).isoformat(timespec="minutes")}


def load(fresh: bool) -> dict[str, Any]:
    api = Espn()
    path = CACHE / f"retro-{api.season}-raw.json"
    if path.exists() and not fresh:
        raw = json.loads(path.read_text())
        if "swaps" in raw:              # a cache from before 2026-12-29 has no transaction rows
            return raw
    raw = pull(api)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(raw))
    tmp.replace(path)
    return raw


# ---- lineups ----------------------------------------------------------------

def best(rows: list[dict], counts: dict[str, int], key: str) -> list[dict]:
    """The legal lineup that maximizes `key` ("proj" for the default lineup,
    "actual" for the hindsight best). IR rows are not eligible."""
    pool = sorted((r for r in rows if r.get("slotId") != IR), key=lambda r: -(r.get(key) or 0.0))
    used: set[int] = set()
    out: list[dict] = []
    for slot in FILL_ORDER:
        for _ in range(counts.get(str(slot), 0)):
            pick = next((r for r in pool if id(r) not in used and r["pos"] in SLOT_POS[slot]), None)
            if pick:
                used.add(id(pick))
                out.append(pick)
    return out


def pts(rows: list[dict]) -> float:
    return sum(r.get("actual") or 0.0 for r in rows)


def started(rows: list[dict]) -> list[dict]:
    return [r for r in rows if r["slotId"] not in (BENCH, IR)]


def draft_rows(raw: dict, team: int, week: int) -> list[dict]:
    """The team's 16 picks as roster rows for one week."""
    out = []
    for p in raw["picks"]:
        if p["team"] != team:
            continue
        card = raw["cards"].get(str(p["id"])) or {}
        out.append({"slotId": BENCH, "id": p["id"], "name": card.get("name", "?"), "pos": card.get("pos", "?"),
                    "proj": (raw["proj"].get(str(p["id"])) or {}).get(str(week)),
                    "actual": (card.get("weeks") or {}).get(str(week))})
    return out


# ---- the analysis -----------------------------------------------------------

def games(raw: dict) -> list[dict]:
    """One row per team per game that counts: week, team, opponent, both scores."""
    out = []
    for m in raw["schedule"]:
        if m["home"] is None or m["away"] is None or str(m["week"]) not in raw["weeks"]:
            continue
        if m["tier"] not in ("NONE", "WINNERS_BRACKET"):
            continue
        for a, b in (("home", "away"), ("away", "home")):
            out.append({"week": m["week"], "team": m[a], "opp": m[b], "pf": m[f"{a}_pts"], "pa": m[f"{b}_pts"],
                        "playoff": m["tier"] != "NONE"})
    return out


def record(rows: list[tuple[float, float]]) -> str:
    w = sum(1 for a, b in rows if a > b)
    t = sum(1 for a, b in rows if a == b)
    return f"{w}-{len(rows) - w - t}" + (f"-{t}" if t else "")


def true_actuals(raw: dict) -> int:
    """Give each roster row the points on the player's own card, and return
    the number of rows that changed.

    Until 2026-12-29 `espncli.cli.entry_row` read a week's points only when
    the player's NFL team of today had a game in that week. A player who
    changed clubs or was released after he played then showed no points for
    a week he started: 27 rows in 2026, which made 11 of 176 team-games
    short by up to 16 points. `entry_row` now reads those weeks, so this
    function is a guard: on a fresh pull it must return 0. The card's weekly
    entry does not depend on the club. A row with no points against a card
    with 0.0 is not a difference: the card gives 0.0 to a player who was not
    in the game."""
    fixed = 0
    for w, by_team in raw["weeks"].items():
        for rows in by_team.values():
            for r in rows:
                v = ((raw["cards"].get(str(r["id"])) or {}).get("weeks") or {}).get(w)
                if v is not None and v != (r.get("actual") or 0.0):
                    r["actual"] = v
                    fixed += 1
    return fixed


def analyse(raw: dict) -> dict[str, Any]:
    fixed = true_actuals(raw)
    counts = raw["counts"]
    reg = raw["reg_weeks"]
    gs = games(raw)
    teams = {int(k): v for k, v in raw["teams"].items()}
    drafted = {t: {p["id"] for p in raw["picks"] if p["team"] == t} for t in teams}
    res: dict[int, dict[str, Any]] = {t: {"team": n, "w": 0, "l": 0, "t": 0, "pf": 0.0, "pa": 0.0, "ap_w": 0.0,
                                          "ap_n": 0, "xw": 0.0, "draft": 0.0, "default": 0.0, "best": 0.0,
                                          "acq_started": 0.0, "weekly": [], "close": [0, 0], "dead": 0,
                                          "pos": {p: {"draft": 0.0, "default": 0.0, "real": 0.0} for p in POSITIONS},
                                          "rec_draft": [], "rec_default": []} for t, n in teams.items()}
    slots = sum(counts.get(str(s), 0) for s in FILL_ORDER)
    worst_gap = 0.0
    for g in gs:
        t, w = g["team"], g["week"]
        rows = raw["weeks"][str(w)][str(t)]
        st = started(rows)
        worst_gap = max(worst_gap, abs(pts(st) - (g["pf"] or 0.0)))
        draft_lineup, default_lineup = best(draft_rows(raw, t, w), counts, "proj"), best(rows, counts, "proj")
        d = pts(draft_lineup)
        r = pts(default_lineup)
        o = pts(best(rows, counts, "actual"))
        if w <= reg:
            for key, lineup in (("draft", draft_lineup), ("default", default_lineup), ("real", st)):
                for q in lineup:
                    if q["pos"] in res[t]["pos"]:
                        res[t]["pos"][q["pos"]][key] += q.get("actual") or 0.0
            res[t]["dead"] += slots - len(draft_lineup) + sum(1 for q in draft_lineup if not q.get("proj"))
        week = {"week": w, "opp": teams[g["opp"]], "pf": g["pf"], "pa": g["pa"], "draft": round(d, 1),
                "default": round(r, 1), "best": round(o, 1), "playoff": g["playoff"]}
        if w <= reg:
            x = res[t]
            x["pf"] += g["pf"]
            x["pa"] += g["pa"]
            x["w"] += g["pf"] > g["pa"]
            x["l"] += g["pf"] < g["pa"]
            x["t"] += g["pf"] == g["pa"]
            x["draft"] += d
            x["default"] += r
            x["best"] += o
            x["acq_started"] += sum(q.get("actual") or 0.0 for q in st if q["id"] not in drafted[t])
            x["rec_draft"].append((d, g["pa"]))
            x["rec_default"].append((r, g["pa"]))
            if abs(g["pf"] - g["pa"]) < 10:
                x["close"][0 if g["pf"] > g["pa"] else 1] += 1
            others = [q["pf"] for q in gs if q["week"] == w and q["team"] != t]
            wins = sum(1.0 for s in others if s < g["pf"]) + sum(0.5 for s in others if s == g["pf"])
            x["ap_w"] += wins
            x["ap_n"] += len(others)
            x["xw"] += wins / len(others)
            week["rank"] = 1 + sum(1 for s in others if s > g["pf"])
            week["of"] = len(others) + 1
        res[t]["weekly"].append(week)
    table = []
    for t, x in res.items():
        n = x["w"] + x["l"] + x["t"]
        table.append({"team_id": t, "team": x["team"], "record": f"{x['w']}-{x['l']}" + (f"-{x['t']}" if x["t"] else ""),
                      "games": n, "pf": round(x["pf"], 1), "pa": round(x["pa"], 1),
                      "all_play": f"{x['ap_w']:.0f}-{x['ap_n'] - x['ap_w']:.0f}",
                      "all_play_pct": round(x["ap_w"] / x["ap_n"], 3), "xw": round(x["xw"], 2),
                      "luck": round(x["w"] + 0.5 * x["t"] - x["xw"], 2), "close": f"{x['close'][0]}-{x['close'][1]}",
                      "draft": round(x["draft"], 1), "moves": round(x["default"] - x["draft"], 1),
                      "calls": round(x["pf"] - x["default"], 1), "left": round(x["best"] - x["pf"], 1),
                      "acq_started": round(x["acq_started"], 1),
                      "acq_share": round(x["acq_started"] / x["pf"], 3) if x["pf"] else None,
                      "dead_draft_slots": x["dead"],
                      "by_pos": {p: {"draft": round(v["draft"], 1), "moves": round(v["default"] - v["draft"], 1),
                                     "calls": round(v["real"] - v["default"], 1), "real": round(v["real"], 1)}
                                 for p, v in x["pos"].items()},
                      "rec_draft": record(x["rec_draft"]), "rec_default": record(x["rec_default"]),
                      "weekly": sorted(x["weekly"], key=lambda q: q["week"])})
    for q in table:
        m = {p: q["by_pos"][p]["moves"] for p in POSITIONS}
        q["moves_skill"] = round(sum(m[p] for p in POSITIONS[:4]), 1)
        q["moves_kdst"] = round(m["K"] + m["D/ST"], 1)
    for p in POSITIONS:
        # Points per game, because a 13-team schedule gives one team fewer games.
        per = {q["team_id"]: q["by_pos"][p]["real"] / q["games"] for q in table}
        mean = statistics.mean(per.values())
        order = sorted(per, key=lambda t: -per[t])
        for q in table:
            q["by_pos"][p].update({"per_game": round(per[q["team_id"]], 1), "rank": order.index(q["team_id"]) + 1,
                                   "vs_mean": round(per[q["team_id"]] - mean, 1)})
    for key in ("pf", "draft", "moves", "calls", "xw", "moves_skill", "moves_kdst"):
        for i, row in enumerate(sorted(table, key=lambda q: -q[key]), 1):
            row[f"{key}_rank"] = i
    table.sort(key=lambda q: (-(int(q["record"].split("-")[0])), -q["pf"]))
    split_gap = max(abs(q["draft"] + q["moves"] + q["calls"] - q["pf"]) for q in table)
    return {"season": raw["season"], "pulled": raw["pulled"], "me": raw["me"], "reg_weeks": reg, "last": raw["last"],
            "teams": table, "picks": picks(raw, teams), "bracket": bracket(raw, teams),
            "control": {"score_gap_max": round(worst_gap, 2), "split_gap_max": round(split_gap, 2),
                        "rows_repaired": fixed},
            **mine(raw, teams, drafted)}


def bracket(raw: dict, teams: dict[int, str]) -> list[dict]:
    out = []
    for m in raw["schedule"]:
        if m["tier"] == "WINNERS_BRACKET" and m["home"] is not None and m["away"] is not None:
            out.append({"week": m["week"], "home": teams[m["home"]], "away": teams[m["away"]],
                        "home_pts": m["home_pts"], "away_pts": m["away_pts"], "winner": m["winner"]})
    return sorted(out, key=lambda q: q["week"])


def picks(raw: dict, teams: dict[int, str]) -> dict[str, Any]:
    """Every pick against its neighbors at the position, and the sum by team."""
    cards = raw["cards"]
    rows = []
    for p in sorted(raw["picks"], key=lambda q: q["pick"]):
        c = cards.get(str(p["id"])) or {}
        rows.append({"pick": p["pick"], "round": p["round"], "team_id": p["team"], "team": teams[p["team"]],
                     "id": p["id"], "name": c.get("name", "?"), "pos": c.get("pos", "?"), "auto": p["auto"],
                     "season": round(c.get("season") or 0.0, 1)})
    by_pos: dict[str, list[dict]] = {}
    for r in rows:
        by_pos.setdefault(r["pos"], []).append(r)
    ranked: dict[str, list[tuple[float, str]]] = {}
    for pid, c in cards.items():
        ranked.setdefault(c["pos"], []).append((c.get("season") or 0.0, pid))
    rank = {pid: i for ps in ranked.values() for i, (_, pid) in enumerate(sorted(ps, reverse=True), 1)}
    for ps in by_pos.values():
        for i, r in enumerate(ps):
            near = ps[max(0, i - NEIGHBORS):i] + ps[i + 1:i + 1 + NEIGHBORS]
            r["near"] = round(statistics.median(q["season"] for q in near), 1) if near else None
            r["over"] = round(r["season"] - r["near"], 1) if r["near"] is not None else None
            r["pos_rank"] = rank.get(str(r["id"]))
            r["draft_pos_rank"] = i + 1
    by_team: dict[str, float] = {}
    for r in rows:
        by_team[r["team"]] = round(by_team.get(r["team"], 0.0) + (r["over"] or 0.0), 1)
    return {"rows": rows, "by_team": dict(sorted(by_team.items(), key=lambda kv: -kv[1]))}


def when(ms: int | None) -> str:
    return datetime.fromtimestamp((ms or 0) / 1000, TZ).strftime("%m-%d %a %H:%M")


def from_week(ev: dict) -> int:
    """The first week an add can score for us: its own week when it lands
    before the Sunday noon kickoffs, the next week otherwise (an
    approximation: a Thursday game before a Friday add still counts, and a
    Monday-night player added on Sunday evening does not)."""
    at = datetime.fromtimestamp((ev["at"] or 0) / 1000, TZ)
    late = at.weekday() == 0 or (at.weekday() == 6 and at.hour >= 12)       # Monday is 0
    return int(ev["week"] or 1) + (1 if late else 0)


def after(cards: dict, pid: int | None, first: int, last: int) -> float:
    c = cards.get(str(pid)) or {}
    return round(sum((c.get("weeks") or {}).get(str(w)) or 0.0 for w in range(first, last + 1)), 1)


def mine(raw: dict, teams: dict[int, str], drafted: dict[int, set]) -> dict[str, Any]:
    me, cards, last = raw["me"], raw["cards"], raw["last"]
    name = lambda pid: (cards.get(str(pid)) or {}).get("name", str(pid))  # noqa: E731
    pos = lambda pid: (cards.get(str(pid)) or {}).get("pos", "?")  # noqa: E731
    my_weeks = {int(w): ts[str(me)] for w, ts in raw["weeks"].items() if str(me) in ts}
    counted = {g["week"] for g in games(raw) if g["team"] == me}
    start_pts: dict[int, float] = {}
    held: dict[int, int] = {}
    for w, rows in my_weeks.items():
        for r in rows:
            held[r["id"]] = held.get(r["id"], 0) + 1
            if w in counted and r["slotId"] not in (BENCH, IR):
                start_pts[r["id"]] = start_pts.get(r["id"], 0.0) + (r.get("actual") or 0.0)
    evs = sorted((e for e in raw["events"] if e["team_id"] == me), key=lambda e: e["at"] or 0)
    drops = [e for e in evs if e["kind"] == "drop"]
    on = {w: {r["id"]: r for r in rows} for w, rows in my_weeks.items()}
    ours = [s for s in raw["swaps"] if s["team"] == me]
    used: set[int] = set()
    adds = []
    unpaired = 0
    for e in evs:
        if e["kind"] != "add":
            continue
        pid, at = e["player_id"], e["at"] or 0
        # The transaction row of this add: same player, nearest in time, and no row serves two adds.
        gap, i = min(((abs((s["at"] or 0) - at), i) for i, s in enumerate(ours) if s["add"] == pid and i not in used),
                     default=(PAIR_WINDOW_MS + 1, -1))
        drop_id = None
        if gap <= PAIR_WINDOW_MS:
            used.add(i)
            drop_id = ours[i]["drop"]
        else:
            unpaired += 1
        # This stay on our roster: from the add to our next drop of the player.
        gone = next((q for q in drops if q["player_id"] == pid and (q["at"] or 0) > at), None)
        stay = [w for w in range(int(e["week"] or 1), int(gone["week"] or 1) if gone else last + 1) if pid in on.get(w, {})]
        first = from_week(e)
        adds.append({"at": when(e["at"]), "week": e["week"], "how": e["how"], "id": pid, "add": name(pid), "pos": pos(pid),
                     "drop": name(drop_id) if drop_id is not None else None,
                     "add_after": after(cards, pid, first, last),
                     "drop_after": after(cards, drop_id, first, last) if drop_id is not None else None,
                     "started": round(sum(on[w][pid].get("actual") or 0.0 for w in stay
                                          if w in counted and on[w][pid]["slotId"] not in (BENCH, IR)), 1),
                     "weeks": len(stay)})
    lost = []
    for e in evs:
        if e["kind"] != "claim_failed":
            continue
        first = int(e["week"] or 1)
        lost.append({"at": when(e["at"]), "week": e["week"], "player": name(e["player_id"]), "pos": pos(e["player_id"]),
                     "why": e.get("detail"), "drop": name(e["drop_id"]) if e.get("drop_id") else None,
                     "after": after(cards, e["player_id"], first, last),
                     "drop_after": after(cards, e.get("drop_id"), first, last) if e.get("drop_id") else None})
    calls = []
    for w in sorted(my_weeks):
        rows = my_weeks[w]
        real, default = started(rows), best(rows, raw["counts"], "proj")
        rid, did = {r["id"] for r in real}, {r["id"] for r in default}
        ins = [r for r in real if r["id"] not in did]
        outs = [r for r in default if r["id"] not in rid]
        calls.append({"week": w, "counted": w in counted, "real": round(pts(real), 1), "default": round(pts(default), 1),
                      "in": [f"{r['name']} {r.get('actual') or 0:.1f} (proj {r.get('proj') or 0:.1f})" for r in ins],
                      "out": [f"{r['name']} {r.get('actual') or 0:.1f} (proj {r.get('proj') or 0:.1f})" for r in outs],
                      "net": round(pts(ins) - pts(outs), 1)})
    my_picks = []
    for p in sorted((q for q in raw["picks"] if q["team"] == me), key=lambda q: q["pick"]):
        left = next((when(q["at"]) for q in drops if q["player_id"] == p["id"]), None)
        my_picks.append({"pick": p["pick"], "name": name(p["id"]), "pos": pos(p["id"]),
                         "started": round(start_pts.get(p["id"], 0.0), 1), "weeks_held": held.get(p["id"], 0),
                         "first_drop": left})
    by_player = sorted(((round(v, 1), name(k), pos(k), k in drafted[me]) for k, v in start_pts.items()), reverse=True)
    return {"adds": adds, "adds_unpaired": unpaired, "add_summary": add_summary(adds), "lost": lost, "calls": calls,
            "my_picks": my_picks,
            "started_by_player": [{"pts": a, "name": b, "pos": c, "drafted": d} for a, b, c, d in by_player]}


def add_summary(adds: list[dict]) -> dict[str, Any]:
    """Counts over our adds. `outscored` compares each add with its own drop
    on both players' points from the add to the end of the record, for all
    adds and by position group of the add: [the add scored more, a tie, adds
    that named a drop]."""
    vs: dict[str, list[int]] = {}
    by_pos: dict[str, int] = {}
    for a in adds:
        by_pos[a["pos"]] = by_pos.get(a["pos"], 0) + 1
        if a["drop_after"] is None:
            continue
        for key in ("all", GROUPS.get(a["pos"], "other")):
            row = vs.setdefault(key, [0, 0, 0])
            row[0] += a["add_after"] > a["drop_after"]
            row[1] += a["add_after"] == a["drop_after"]
            row[2] += 1
    return {"n": len(adds), "waiver": sum(a["how"] == "waiver" for a in adds), "fa": sum(a["how"] == "fa" for a in adds),
            "players": len({a["id"] for a in adds}), "by_pos": dict(sorted(by_pos.items(), key=lambda kv: -kv[1])),
            "short": sum(a["weeks"] <= 1 for a in adds), "outscored": vs}


# ---- output -----------------------------------------------------------------

def show(res: dict, team: str | None) -> None:
    c = res["control"]
    print(f"season {res['season']}, weeks 1-{res['last']} (regular season 1-{res['reg_weeks']}), pulled {res['pulled']}")
    print(f"control: starters against ESPN's score, largest gap {c['score_gap_max']}; "
          f"draft + moves + calls against Points For, largest gap {c['split_gap_max']}; "
          f"{c['rows_repaired']} roster rows took their points from the player card; "
          f"{res['adds_unpaired']} of our adds have no transaction row\n")
    print(f"  {'TEAM':26}{'REC':>7}{'PF':>8}{'PA':>8}{'ALL-PLAY':>10}{'xW':>6}{'LUCK':>6}{'<10':>5}"
          f"{'DRAFT':>8}{'MOVES':>7}{'CALLS':>7}{'LEFT':>7}{'ACQ%':>6}{'R:DRAFT':>8}{'R:DFLT':>7}")
    for q in res["teams"]:
        mark = " <-" if q["team_id"] == res["me"] else ""
        print(f"  {q['team'][:25]:26}{q['record']:>7}{q['pf']:>8.1f}{q['pa']:>8.1f}{q['all_play']:>10}{q['xw']:>6.1f}"
              f"{q['luck']:>+6.1f}{q['close']:>5}{q['draft']:>8.1f}{q['moves']:>+7.1f}{q['calls']:>+7.1f}"
              f"{q['left']:>7.1f}{(q['acq_share'] or 0) * 100:>5.0f}%{q['rec_draft']:>8}{q['rec_default']:>7}{mark}")
    print(f"\n  moves by position (the default lineup less the draft-only lineup), and the draft-only lineup's dead slots:"
          f"\n  {'TEAM':26}" + "".join(f"{p:>8}" for p in POSITIONS) + f"{'K+D/ST':>9}{'SKILL':>8}{'DEAD':>6}")
    for q in res["teams"]:
        m = {p: q["by_pos"][p]["moves"] for p in POSITIONS}
        print(f"  {q['team'][:25]:26}" + "".join(f"{m[p]:>+8.1f}" for p in POSITIONS)
              + f"{m['K'] + m['D/ST']:>+9.1f}{sum(m[p] for p in POSITIONS[:4]):>+8.1f}{q['dead_draft_slots']:>6}")
    print("\n  draft value over the neighbors at the position (season points), by team:")
    print("   " + ", ".join(f"{k} {v:+.0f}" for k, v in res["picks"]["by_team"].items()))
    who = next((q for q in res["teams"] if team and team.lower() in q["team"].lower()), None) or next(
        q for q in res["teams"] if q["team_id"] == res["me"])
    print(f"\n  {who['team']}, week by week:")
    for w in who["weekly"]:
        rank = f"#{w['rank']}/{w['of']}" if "rank" in w else "playoff"
        print(f"    w{w['week']:<3}{w['pf']:>7.1f} - {w['pa']:<7.1f}{'W' if w['pf'] > w['pa'] else 'L':2}{rank:>8}"
              f"  draft {w['draft']:>6.1f}  default {w['default']:>6.1f}  best {w['best']:>6.1f}  v {w['opp']}")
    n = len(res["teams"])
    print(f"\n  {who['team']}, points by position (regular season; the rank is points per game among {n} teams):")
    print(f"    {'POS':6}{'DRAFT':>8}{'MOVES':>8}{'CALLS':>8}{'REAL':>8}{'/GAME':>7}{'RANK':>6}{'V MEAN':>8}")
    for p in POSITIONS:
        v = who["by_pos"][p]
        print(f"    {p:6}{v['draft']:>8.1f}{v['moves']:>+8.1f}{v['calls']:>+8.1f}{v['real']:>8.1f}{v['per_game']:>7.1f}"
              f"{v['rank']:>6}{v['vs_mean']:>+8.1f}")
    print(f"    moves at QB, RB, WR and TE {who['moves_skill']:+.1f} (rank {who['moves_skill_rank']} of {n}); "
          f"at K and D/ST {who['moves_kdst']:+.1f} (rank {who['moves_kdst_rank']} of {n})")
    if who["team_id"] != res["me"]:
        return
    print("\n  our picks (season points, rank at the position, over the neighbors, points started for us):")
    mp = {p["pick"]: p for p in res["my_picks"]}
    for r in res["picks"]["rows"]:
        if r["team_id"] == res["me"]:
            m = mp[r["pick"]]
            print(f"    {r['pick']:>3} {r['name'][:22]:23}{r['pos']:5}{r['season']:>7.1f}  {r['pos']}{r['pos_rank']:<4}"
                  f"(drafted {r['pos']}{r['draft_pos_rank']}){r['over'] if r['over'] is not None else 0:>+8.1f}"
                  f"  started {m['started']:>6.1f} in {m['weeks_held']} wk  dropped {m['first_drop'] or '-'}")
    print("\n  our lineup against the default lineup (starters that differ):")
    for q in res["calls"]:
        if q["in"] or q["out"]:
            tag = "" if q["counted"] else " (no game)"
            print(f"    w{q['week']:<3}{q['net']:>+6.1f}{tag}  in: {'; '.join(q['in'])}  |  out: {'; '.join(q['out'])}")
    sm = res["add_summary"]
    print(f"\n  our adds ({sm['n']}): {sm['waiver']} waiver, {sm['fa']} free agent, {sm['players']} players; "
          + ", ".join(f"{v} {k}" for k, v in sm["by_pos"].items()) + f"; {sm['short']} stayed one week or less")
    print("    the add outscored its own drop from the add to the end of the record: "
          + "; ".join(f"{k} {w} of {m}" + (f" ({t} tied)" if t else "") for k, (w, t, m) in sm["outscored"].items()))
    print("    points after the add, for the add and its drop; weeks and started points of that stay")
    for a in res["adds"]:
        da = "-" if a["drop_after"] is None else f"{a['drop_after']:.1f}"
        print(f"    {a['at']} w{a['week']:<3}{a['how'] or '?':7}{a['add'][:22]:23}{a['pos']:5}{a['add_after']:>6.1f}"
              f"  for {str(a['drop'] or '-')[:22]:23}{da:>6}  started {a['started']:>6.1f}  stayed {a['weeks']} wk")
    print(f"\n  our failed claims ({len(res['lost'])}):")
    for a in res["lost"]:
        print(f"    {a['at']} w{a['week']:<3}{a['player'][:22]:23}{a['pos']:5}{a['why'] or '':28} after {a['after']:>6.1f}")
    print("\n  points started for us, by player (D = drafted):")
    print("   " + ", ".join(f"{p['name']} {p['pts']:.0f}{' D' if p['drafted'] else ''}" for p in res["started_by_player"]))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fresh", action="store_true", help="pull from ESPN again")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--team", help="the team for the week-by-week table (default: ours)")
    args = ap.parse_args()
    raw = load(args.fresh)
    res = analyse(raw)
    out = CACHE / f"retro-{raw['season']}.json"
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(res, indent=1))
    tmp.replace(out)
    if args.json:
        print(json.dumps(res))
    else:
        show(res, args.team)
    return 0


if __name__ == "__main__":
    sys.exit(main())
