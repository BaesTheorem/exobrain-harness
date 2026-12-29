"""espn -- read-only ESPN fantasy + NFL CLI for "Roll for First Down" (LMAO).

Sibling of `ff`. `ff` answers "where do I sit / what is my roster / when is
the draft"; this tool covers the in-season week: the matchup and its
projected margin (the variance rule), the pre-kickoff lineup check, the
waiver wire, player cards and news, the league activity feed, the draft
recap, a team's schedule, the scoring table, the NFL slate with odds and
weather, the injury report, D/ST and K streamers, and ESPN's stat
corrections in league points.

Every subcommand takes --json for other scripts and --fresh to bypass the
day-old caches. Strategy lives in the skill and the playbook note, not here:
  ~/.claude/skills/fantasy-football/SKILL.md
  ~/Exobrain/Areas/Adventure & Creativity/Fantasy Football/Fantasy Football Playbook.md

INVARIANTS:
- Read-only. See client.py. This tool surfaces numbers; Alex decides.
- No league member's name is ever printed. Owners render as initials.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import threading
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from espncli import chat, corrections, dynamics, oddslog
from espncli.value import (
    best_fill,
    best_swaps,
    clock_remaining,
    espn_rank,
    fix_rate,
    flex_order,
    kickoff_view,
    load_corr,
    load_points_per_win_pct,
    mean_rank,
    ros_rate,
    win_prob,
)
from espncli.client import (
    BENCH,
    IR,
    POS,
    SLOT,
    STARTER_SLOTS,
    TZ,
    Espn,
    EspnError,
    initials,
    local,
    norm,
    pending_banner,
    season_actual,
    season_proj,
    team_name,
    warn,
    week_actual,
    week_proj,
    week_stats,
)
from espncli.statmap import stat_name

MARGIN_COINFLIP = 3.0  # inside this many projected points the matchup is a toss-up


# ---- formatting ---------------------------------------------------------

def pts(x: float | None, nd: int = 1) -> str:
    return "-" if x is None else f"{x:.{nd}f}"


def when(dt: datetime | None) -> str:
    return "-" if dt is None else dt.strftime("%a %-I:%M%p").replace("AM", "a").replace("PM", "p")


def now() -> datetime:
    return datetime.now(TZ)


def table(rows: list[dict], cols: list[tuple[str, str, int, str]], indent: str = "  ") -> None:
    """cols: (header, key, width, align) with align 'l' or 'r'. Values are
    rendered with str(); None shows as '-'."""
    def cell(v: Any, w: int, a: str) -> str:
        s = "-" if v is None else str(v)
        if len(s) > w:
            s = s[: max(w - 1, 1)] + "…"
        return s.rjust(w) if a == "r" else s.ljust(w)
    print(indent + " ".join(cell(h, w, a) for h, _, w, a in cols))
    for r in rows:
        print(indent + " ".join(cell(r.get(k), w, a) for _, k, w, a in cols))


def emit(args: argparse.Namespace, data: Any, render) -> None:
    if getattr(args, "json", False):
        print(json.dumps(data, indent=2, default=str))
    else:
        render(data)


STATUS_ABBR = {"ACTIVE": "", "QUESTIONABLE": "Q", "DOUBTFUL": "D", "OUT": "OUT",
               "INJURY_RESERVE": "IR", "DAY_TO_DAY": "DTD", "SUSPENSION": "SUSP"}


def short_status(status: str | None) -> str:
    return STATUS_ABBR.get(status or "", status or "")


def signed(x: float | None) -> str:
    return "-" if x is None else f"{x + 0.0:+.1f}".replace("+-", "-")


def strip_html(s: str | None) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()


# ---- shared builders ----------------------------------------------------

def week_for(api: Espn, args: argparse.Namespace, data: dict | None = None) -> int:
    if getattr(args, "week", None):
        return int(args.week)
    return api.current_week(data or api.league("mStatus"))


GAME_OVER = timedelta(hours=6)   # from the kickoff; ESPN's `statsOfficial` says so sooner, when the schedule cache is new


def game_code(api: Espn, tid: int | None, week: int) -> str | None:
    """"TEN@DET", away club first, in ESPN's club codes: the pro team's game
    in a scoring period, or None on a bye. A line of the injury report
    counts for a week only when its matchup is this (injury.same_game)."""
    g = api.game(tid, week)
    if not g:
        return None
    return f"{api.pro(g.get('awayProTeamId'))['abbrev']}@{api.pro(g.get('homeProTeamId'))['abbrev']}"


def last_game(api: Espn, p: dict, week: int) -> dict | None:
    """The pro team's last game before `week` for one player record:
    {"week", "game", "over", "missed"}, or None when the team has none.
    `missed` is True when that game is over and ESPN's stat entry for it is
    empty, False when the entry holds a stat, and None when that is not
    known: the game is not over, or the record does not carry that week. A
    roster call holds the week asked for and the one before, so the week
    before a bye is not in it; missed_last() then reads that week.

    An empty entry is ESPN's mark for a player who was not in the game.
    Against nflverse snap counts for every player rostered in the league,
    2026 weeks 1-14: 0 of 2,337 player-weeks with a snap had an empty entry,
    and all 303 empty entries were weeks with no snap. Nine player-weeks held
    a stat with no offensive snap (special teams, a backup who dressed).
    Before the game ends an active player with no touch has an empty entry
    too, so the entry is read only when the game is over."""
    tid = p.get("proTeamId")
    last = next((w for w in range(week - 1, 0, -1) if api.game(tid, w)), None)
    if last is None:
        return None
    g = api.game(tid, last) or {}
    kick = local(g.get("date"))
    over = bool(g.get("statsOfficial")) or bool(kick and now() >= kick + GAME_OVER)
    stats = week_stats(p, api.season, last) if over else None
    return {"week": last, "game": game_code(api, tid, last), "over": over,
            "missed": None if stats is None else not stats}


def entry_row(api: Espn, e: dict, week: int) -> dict:
    """One roster entry as a flat row: slot, player, NFL context, points."""
    ppe = e.get("playerPoolEntry") or {}
    p = ppe.get("player") or {}
    tid = p.get("proTeamId")
    kick = api.kickoff(tid, week)
    started = bool(kick and kick <= now())
    # `tid` is the club of today. A player who changed clubs or was released
    # after he played has no game in that week on today's club, or a later
    # one, but ESPN's entry for the week holds his stats. Without this read,
    # a week he started showed no points: 27 roster rows in 2026, which made
    # 11 team-weeks up to 16 points short and gave one team four zeros for a
    # kicker who scored each time (found 2026-12-29).
    elsewhere = not started and bool(week_stats(p, api.season, week))
    started = started or elsewhere
    actual = week_actual(p, api.season, week) if started else None
    slot_id = int(e.get("lineupSlotId", -1))
    return {
        "slot": SLOT.get(slot_id, "?"),
        "slotId": slot_id,
        "id": p.get("id"),
        "name": p.get("fullName") or "?",
        "pos": POS.get(p.get("defaultPositionId") or 0, "?"),
        "team": api.pro(tid)["abbrev"],
        "bye": api.pro(tid).get("bye") or 0,
        # "?" and not "BYE": he played that week, for a club that the record does not name.
        "opp": "?" if elsewhere else api.opponent(tid, week),
        "kickoff": kick,
        "kick": when(kick) + (" (locked)" if started else ""),
        "locked": started,
        "status": short_status(p.get("injuryStatus")),
        "proj": week_proj(p, api.season, week),
        "actual": actual,
        "season_proj": season_proj(p, api.season),
        # The live half of ros_rate. Missing until 2026-10-14, so swap-scan rated
        # every one of our players on the prior alone while it rated the wire on
        # the blend: the one-currency rule held for free agents only.
        "season_actual": season_actual(p, api.season),
        "owned": (p.get("ownership") or {}).get("percentOwned"),
        "eligible": p.get("eligibleSlots") or [],
        # Which game an injury line must be for, and whether the player was in the team's last one.
        "game": game_code(api, tid, week),
        "last": last_game(api, p, week),
    }


def slot_order(r: dict) -> tuple:
    s = r["slotId"]
    return (0, STARTER_SLOTS.index(s)) if s in STARTER_SLOTS else (1 if s == BENCH else 2, 0)


def roster_rows(api: Espn, entries: list[dict], week: int) -> list[dict]:
    return sorted((entry_row(api, e, week) for e in entries), key=slot_order)


def side_entries(api: Espn, data: dict, side: dict) -> tuple[list[dict], str]:
    """A matchup side's lineup for the requested period, with its provenance.
    ESPN keys the 'current' roster to the scoringPeriodId in the request, so
    this is the real lineup for past and present weeks; only a future week
    falls back to the roster as it stands today."""
    for key, label in (("rosterForCurrentScoringPeriod", "lineup"),
                       ("rosterForMatchupPeriod", "lineup")):
        r = side.get(key) or {}
        if r.get("entries"):
            return r["entries"], label
    return api.roster_entries(data, side["teamId"]), "current roster"


def starters_proj(rows: list[dict]) -> float:
    return round(sum(r["proj"] or 0.0 for r in rows if r["slotId"] not in (BENCH, IR)), 1)


def starters_actual(rows: list[dict]) -> float | None:
    vals = [r["actual"] for r in rows if r["slotId"] not in (BENCH, IR) and r["actual"] is not None]
    return round(sum(vals), 1) if vals else None


def print_lineup(rows: list[dict], show_bench: bool = True) -> None:
    cols = [("SLOT", "slot", 5, "l"), ("PLAYER", "name", 24, "l"), ("POS", "pos", 4, "l"),
            ("TEAM", "team", 4, "l"), ("OPP", "opp", 5, "l"), ("KICKOFF", "kick", 19, "l"),
            ("ST", "status_s", 4, "l"), ("PROJ", "proj_s", 6, "r"), ("MKT", "market_s", 6, "r"),
            ("ACT", "actual_s", 6, "r")]
    for r in rows:
        r["proj_s"], r["actual_s"], r["market_s"] = pts(r["proj"]), pts(r["actual"]), pts(r.get("market"))
        r["status_s"] = f"{r.get('tag') or r['status']}*" if r.get("carry") else r["status"]     # ESPN's word, marked
    starters = [r for r in rows if r["slotId"] not in (BENCH, IR)]
    table(starters, cols)
    if show_bench:
        bench = [r for r in rows if r["slotId"] == BENCH]
        ir = [r for r in rows if r["slotId"] == IR]
        if bench:
            print("  --- bench ---")
            table(bench, cols)
        if ir:
            print("  --- IR ---")
            table(ir, cols)
    for r in rows:
        if r.get("carry") and (show_bench or r["slotId"] not in (BENCH, IR)):
            print(f"  * {r['name']}: {carry_note(r)}")


def find_matchup(data: dict, week: int, team_id: int) -> dict | None:
    for m in data.get("schedule", []):
        if m.get("matchupPeriodId") != week:
            continue
        sides = [m.get("home"), m.get("away")]
        if any(s and s.get("teamId") == team_id for s in sides):
            return m
    return None


def variance_line(margin: float, p: float | None = None) -> str:
    """The variance rule in words, read off the win probability when there is
    one (2026-10-15: the 3-point margin band was the hand version of what
    `win` and the `d_net` swap list now compute; rule inventory R98)."""
    if p is not None:
        side = "favorite" if p >= 0.6 else "underdog" if p <= 0.4 else "close"
        lean = {"favorite": "floor counts more than ceiling", "underdog": "ceiling counts more than floor",
                "close": "the mean decides more than the spread"}[side]
        return f"{side} at {p:.0%}: {lean}; apply a swap from `swaps` at d_net >= +1"
    if margin >= MARGIN_COINFLIP:
        return "favorite: start the floor, not the ceiling"
    if margin <= -MARGIN_COINFLIP:
        return "underdog: start the boom/bust player, ceiling wins this"
    return "coin flip: pick on projection and matchup, not variance"


# ---- subcommands --------------------------------------------------------

def cmd_teams(api: Espn, args: argparse.Namespace) -> None:
    data = api.league("mTeam", "mSettings")
    members = {m["id"]: m for m in data.get("members", [])}
    mine = api.my_team_id(data)
    rows = []
    for t in data["teams"]:
        r = t.get("record", {}).get("overall", {})
        tc = t.get("transactionCounter") or {}
        rows.append({
            "id": t["id"], "team": team_name(t), "abbrev": t.get("abbrev"),
            "owner": initials(members.get((t.get("primaryOwner") or (t.get("owners") or [None])[0]))),
            "wins": r.get("wins", 0), "losses": r.get("losses", 0), "ties": r.get("ties", 0),
            "pf": r.get("pointsFor", 0.0), "pa": r.get("pointsAgainst", 0.0),
            "waiver": t.get("waiverRank"), "acq": tc.get("acquisitions", 0),
            "trades": tc.get("trades", 0), "proj_rank": t.get("currentProjectedRank"),
            "mine": t["id"] == mine,
        })
    # ESPN seeds on win percentage, then points for. Raw wins misorders the
    # table mid-season, when idle weeks leave teams on unequal games.
    rows.sort(key=lambda r: (-(r["wins"] + r["ties"] / 2) / max(r["wins"] + r["losses"] + r["ties"], 1), -r["pf"]))
    for i, r in enumerate(rows, 1):
        r["rank"] = i
        r["rec"] = f"{r['wins']}-{r['losses']}" + (f"-{r['ties']}" if r["ties"] else "")
        r["pf_s"], r["pa_s"] = pts(r["pf"]), pts(r["pa"])
        r["mark"] = "<- LMAO" if r["mine"] else ""

    def render(rows):
        print(f"{data['settings']['name']} -- {len(rows)} teams\n")
        table(rows, [("#", "rank", 2, "r"), ("ID", "id", 2, "r"), ("TEAM", "team", 26, "l"),
                     ("ABBR", "abbrev", 5, "l"), ("OWN", "owner", 4, "l"), ("W-L", "rec", 6, "l"),
                     ("PF", "pf_s", 7, "r"), ("PA", "pa_s", 7, "r"), ("WVR", "waiver", 3, "r"),
                     ("ACQ", "acq", 3, "r"), ("TRD", "trades", 3, "r"), ("PRJ", "proj_rank", 3, "r"),
                     ("", "mark", 7, "l")])
        print("\nWVR = waiver priority (1 claims first; resets weekly to inverse standings). "
              "PRJ = ESPN's projected finish.")
    emit(args, rows, render)


def cmd_team(api: Espn, args: argparse.Namespace) -> None:
    week = week_for(api, args)
    data = api.league("mTeam", "mRoster", "mSettings", period=week)
    t = api.resolve_team(data, args.team)
    rows = roster_rows(api, api.roster_entries(data, t["id"]), week)
    out = {"team": team_name(t), "team_id": t["id"], "week": week,
           "projected": starters_proj(rows), "actual": starters_actual(rows), "roster": rows}

    def render(out):
        print(f"{out['team']} -- week {week}\n")
        if not rows:
            print("  (empty roster: the draft has not happened yet)")
            return
        print_lineup(rows)
        line = f"\n  starters projected {pts(out['projected'])}"
        if out["actual"] is not None:
            line += f", scored so far {pts(out['actual'])}"
        print(line)
    emit(args, out, render)


def matchup_view(api: Espn, week: int, data: dict, team_id: int) -> dict | None:
    m = find_matchup(data, week, team_id)
    if m is None:
        return None
    names = {t["id"]: team_name(t) for t in data["teams"]}
    sides = {}
    for key in ("home", "away"):
        s = m.get(key)
        if not s:
            continue
        entries, prov = side_entries(api, data, s)
        rows = roster_rows(api, entries, week)
        # The matchup's own entries carry the week's stats only. The season
        # rows come from mRoster, and playing_proj needs them when ESPN zeroes
        # a questionable player's week (Walker, week 11 2026).
        season = {}
        lasts = {}
        for e in api.roster_entries(data, s["teamId"]):
            p = (e.get("playerPoolEntry") or {}).get("player") or {}
            season[p.get("id")] = (season_proj(p, api.season), season_actual(p, api.season))
            lasts[p.get("id")] = last_game(api, p, week)
        for r in rows:
            if r.get("season_proj") is None and r.get("id") in season:
                r["season_proj"], r["season_actual"] = season[r["id"]]
            if (r.get("last") or {}).get("missed") is None and lasts.get(r.get("id")):
                r["last"] = lasts[r["id"]]      # the last game's entry is on the mRoster record too
        sides[key] = {
            "team_id": s["teamId"], "team": names.get(s["teamId"], f"Team {s['teamId']}"),
            "projected": starters_proj(rows), "actual": starters_actual(rows),
            "espn_total": s.get("totalPoints"), "espn_live_proj": s.get("totalProjectedPointsLive"),
            "source": prov, "rows": rows,
        }
    me_key = "home" if sides.get("home", {}).get("team_id") == team_id else "away"
    opp_key = "away" if me_key == "home" else "home"
    out = {"week": week, "matchup_id": m.get("id"), "winner": m.get("winner"),
           "playoff": m.get("playoffTierType"), "me_is_home": me_key == "home",
           "me": sides.get(me_key), "opp": sides.get(opp_key)}
    if out["opp"]:
        me, opp = out["me"], out["opp"]
        # Pre-game: the sum of the starters' weekly projections. Once any
        # player on either side has locked, his points are banked and his
        # projection is stale, so the margin that decides the variance rule
        # is ESPN's live projection (actuals for locked players, projections
        # for the rest). Found 2026-09-19: a Thursday 40.8 from the opponent's
        # QB left this reading "favorite by 13" while the live read was
        # "underdog by 3.5".
        out["pregame_margin"] = round(me["projected"] - opp["projected"], 1)
        banked = me["actual"] is not None or opp["actual"] is not None
        live = None
        if banked and me["espn_live_proj"] is not None and opp["espn_live_proj"] is not None:
            live = round(me["espn_live_proj"] - opp["espn_live_proj"], 1)
        out["live_margin"] = live
        out["margin_source"] = "live" if live is not None else "pregame"
        out["margin"] = live if live is not None else out["pregame_margin"]
        out["rule"] = variance_line(out["margin"])
        # The variance rule as a number (2026-09-20): each unlocked starter is
        # a normal around his projection with a position- and player-specific
        # spread, a locked one is his banked actual, and the matchup is the
        # difference of the two sums. The rival's holes (bye, OUT) and
        # questionable starters are covered at that manager's measured fix
        # rate (2026-10-15); `win_if_opp_fixed` and `win_if_opp_unfixed` are
        # the two ends, and `opp_problems` names the holes.
        mults: dict[str, float] = {}   # per-player spread multipliers removed 2026-10-15: not a stable trait
        corr = load_corr()
        out["market_rows"] = attach_market(api, week, me["rows"] + opp["rows"])
        out["injury_rows"] = attach_injury(api, week, me["rows"] + opp["rows"])
        # The gate is a player with points, not a team total: ESPN leaves the
        # team-level actual empty until the week closes.
        scored = any(r.get("actual") is not None for r in me["rows"] + opp["rows"])
        rem = games_remaining(api, week) if scored else {}
        counts = slot_counts(data)
        me_rows = me["rows"] + empty_slot_rows(me["rows"], counts)
        opp_rows = opp["rows"] + empty_slot_rows(opp["rows"], counts)
        attach_wire(api, week, opp_rows)
        fixed_n, faced_n = bye_hole_counts_cached(api, week).get(opp["team_id"], (0, 0))
        rate = fix_rate(fixed_n, faced_n)
        out["opp_fix"] = {"fixed": fixed_n, "faced": faced_n, "rate": round(rate, 3)}
        out["win"] = win_prob(me_rows, opp_rows, mults, rem, corr, rate)
        mine = api.my_team_id(data)
        # Our pending claims (2026-12-08). The rival's holes were covered at
        # his fix rate, ours stayed zero even with the fix already filed: in
        # week 14 Barner (TE) and Sanders (K) sat in the waiver queue for
        # McBride's and Aubrey's byes, and the model read 37% where the
        # claims put it near 61%, flipping the variance rule to "underdog".
        # The headline now prices the roster as if each claim that processes
        # before its player's kickoff lands, with our holes covered at rate 1
        # from that roster. `win_now` keeps the roster as ESPN shows it, and
        # best_swaps stays on it, because a pending player cannot be moved in.
        model_me = me_rows
        claims = pending_claims(api, week) if team_id == mine else None
        if claims and claims["adds"]:
            model_me = [r for r in me_rows if r.get("id") not in claims["drops"]] + claims["adds"]
            out["win_now"] = out["win"]
            out["pending_claims"] = [r["name"] for r in claims["adds"]]
            out["win"] = win_prob(model_me, opp_rows, mults, rem, corr, rate, me_fix_rate=1.0)
        out["in_progress"] = {k: round(v, 3) for k, v in sorted(rem.items())}
        # status.latestScoringPeriod is the week ESPN is on, also in a read of a later week.
        current = (data.get("status") or {}).get("latestScoringPeriod")
        out["opp_problems"] = lineup_problems(opp_rows, zero=not current or week <= int(current))
        mfr = 1.0 if model_me is not me_rows else None
        out["win_if_opp_fixed"] = win_prob(model_me, opp_rows, mults, rem, corr, 1.0, mfr)["p"]
        out["win_if_opp_unfixed"] = win_prob(model_me, opp_rows, mults, rem, corr, 0.0, mfr)["p"]
        # The headline is the kickoff view (2026-12-14): the lineups that
        # will play, not the lineups as set. `win_set` keeps the number
        # above, which is what the two become at the last lock; best_swaps
        # and the scorebug stay on it. Without a capture table (first run
        # with ESPN down and no tracked prior) the headline is `win_set`.
        # It is also `win_set` when the kickoff view raises, and then
        # `horizon_error` names the fault (kickoff_or_error).
        out["win_set"] = out["win"]
        out.update(kickoff_or_error(api, week, slot_counts(data), team_id, mine, model_me, opp["team_id"],
                                    opp_rows, rem, corr))
        out["rule"] = variance_line(out["margin"], out["win"]["p"])
        out["points_per_win_pct"] = load_points_per_win_pct(week)
        out["swaps"] = best_swaps(me_rows, opp_rows, mults, remaining=rem, corr=corr,
                                  points_per_win_pct=out["points_per_win_pct"], opp_fix_rate=rate)
    return out


def pending_claims(api: Espn, week: int) -> dict | None:
    """Our pending waiver and free-agent claims as model rows: `adds` are
    bench rows (marked `pending`) for each player a claim brings in, `drops`
    the ids those claims give up. A claim counts only when it processes before
    its player's kickoff, so a Sunday claim does not cover a Sunday hole.
    Trades are left out: the other manager decides those. None when the queue
    cannot be read, so the caller prices the roster as ESPN shows it."""
    try:
        txs = [t for t in api.pending_transactions()
               if t.get("direction") == "out" and t.get("type") in ("WAIVER", "FREEAGENT")]
    # EspnError is a SystemExit, so `except Exception` alone lets it through.
    except (EspnError, Exception):  # noqa: BLE001 - an unreadable queue means "no claims counted", not a crash
        return None
    me = int(api.creds["team_id"])
    add_at: dict[int, float] = {}
    drops: set[int] = set()
    for t in txs:
        for i in t.get("items") or []:
            pid = i.get("playerId")
            if pid is None:
                continue
            if i.get("type") == "DROP":
                drops.add(int(pid))
            elif i.get("type") == "ADD" and i.get("toTeamId") == me:
                add_at[int(pid)] = float(t.get("processDate") or 0) / 1000.0
    adds = []
    try:
        cards = api.player_cards(sorted(add_at), period=week) if add_at else []
    except EspnError:
        return None
    for c in cards:
        p = c.get("player") or {}
        row = entry_row(api, {"lineupSlotId": BENCH, "playerPoolEntry": {"player": p}}, week)
        kick = row.get("kickoff")
        if kick is not None and add_at.get(row["id"], 0.0) >= kick.timestamp():
            continue
        row["pending"] = True
        adds.append(row)
    return {"adds": adds, "drops": drops}


SLOT_POS = {0: "QB", 2: "RB", 4: "WR", 6: "TE", 16: "D/ST", 17: "K", 23: "WR"}
WIRE_LIMIT = 40   # free agents read per position for a hole's cover


def slot_counts(data: dict) -> dict[int, int]:
    return {int(k): v for k, v in data["settings"]["rosterSettings"]["lineupSlotCounts"].items() if v}


def empty_slot_rows(rows: list[dict], counts: dict[int, int]) -> list[dict]:
    """A phantom row, status EMPTY, for each starter slot nobody fills. The
    model reads only rows that exist, so until 2026-10-20 an empty slot was
    invisible: Njigba Please! left TE empty in week 7 and `opp_problems` came
    back clean. The phantoms go to the model only (win_prob, best_swaps,
    lineup_problems), never into the side's `rows`, which the lineup tables,
    the forecast and the scorebug read as real players."""
    out = []
    for slot_id, n in counts.items():
        if slot_id in (BENCH, IR):
            continue
        have = sum(1 for r in rows if r["slotId"] == slot_id)
        for _ in range(n - have):
            out.append({"slot": SLOT.get(slot_id, "?"), "slotId": slot_id, "id": None, "name": "(empty)",
                        "pos": SLOT_POS.get(slot_id, "?"), "team": "", "bye": 0, "opp": "", "kickoff": None,
                        "kick": "", "locked": False, "status": "EMPTY", "proj": None, "actual": None,
                        "season_proj": None, "season_actual": None, "owned": None, "eligible": [slot_id],
                        "phantom": True})
    return out


WIRE_TTL = 1800.0   # seconds; the free-agent pool by slot is read at most this often


def wire_cached(api: Espn, week: int) -> dict[int, float]:
    """slot id -> the best ESPN projection among the WIRE_LIMIT most-owned
    free agents and waiver players for that slot who can play and whose game
    has not started. The pool is read at most every 30 minutes
    (.cache/wire-<season>-wNN.json) and the kickoffs are checked on every
    call. ESPN's projection, not the market blend: the wire is not in the
    props table. A slot whose read fails is left out."""
    import time  # noqa: PLC0415

    path = CACHE_DIR / f"wire-{api.season}-w{week:02d}.json"
    raw: dict[str, list] = {}
    try:
        if time.time() - path.stat().st_mtime < WIRE_TTL:
            raw = json.loads(path.read_text())
    except (OSError, ValueError):
        raw = {}
    if not raw:
        for sid in STARTER_SLOTS:
            try:
                pool = pool_rows(api, week, {16: "DST"}.get(sid, SLOT.get(sid, "")), WIRE_LIMIT, ["FREEAGENT", "WAIVERS"])
            except EspnError:
                continue
            raw[str(sid)] = [[float(p["proj"]), int(k.timestamp()) if (k := api.kickoff(p.get("team_id"), week)) else None]
                             for p in pool if p["opp"] != "BYE" and p["status"] not in ("OUT", "IR", "SUSP", "D")
                             and (p["proj"] or 0) > 0]
        if raw:
            try:        # the snapshot runs six of these at once: a temp name of its own for each, and a lost write is only a cache miss
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
                tmp.write_text(json.dumps(raw))
                tmp.replace(path)
            except OSError:
                pass
    t = now().timestamp()
    return {int(s): max((v for v, k in rows if not (k and k <= t)), default=0.0) for s, rows in raw.items()}


def attach_wire(api: Espn, week: int, rows: list[dict]) -> None:
    """Set `wire_mean` on each open hole among `rows` (an empty, bye, OUT,
    IR, suspended or doubtful starter whose slot is not locked): the best
    free agent for the slot (wire_cached). value.with_fallbacks covers a
    rival's hole with the better of this and the rival's bench, at that manager's fix rate."""
    holes = [r for r in rows if r["slotId"] not in (BENCH, IR) and r.get("actual") is None
             and not r.get("locked") and (r["opp"] == "BYE" or r["status"] in ("OUT", "IR", "SUSP", "D", "EMPTY"))]
    if not holes:
        return
    wire = wire_cached(api, week)
    for r in holes:
        r["wire_mean"] = wire.get(r["slotId"], 0.0)


REPORT_LEAD_DAYS = {2: 1, 3: 1, 4: 1}   # game weekday (Monday 0) -> days before it; every other day is 2


def final_report_at(kick: datetime) -> datetime:
    """When the final injury report for a game is out. Measured on the
    nflverse injury files of 2019-2024 (the day that most of a team's
    game-status rows carry, 3,119 team-games): two days before a Saturday,
    Sunday or Monday game (2,867 of 2,896), and one day before a Thursday,
    Friday or Wednesday game (216 of 219). For nine in ten the rows were
    last changed before 4:00 PM Central, so at 5:00 PM the report is on the
    NFL's page."""
    lead = REPORT_LEAD_DAYS.get(kick.weekday(), 2)
    return (kick - timedelta(days=lead)).replace(hour=17, minute=0, second=0, microsecond=0)


_PLAYED: dict[tuple[int, int], dict[Any, bool]] = {}


def played_week(api: Espn, week: int) -> dict[Any, bool]:
    """Player id -> ESPN's entry for `week` holds a stat, for every rostered
    player, from one roster call for that week, kept for the process. {}
    when the call fails, and the caller then does not know."""
    key = (api.season, week)
    if key not in _PLAYED:
        try:
            data = api.league("mRoster", period=week)
        except EspnError as e:
            warn(f"(the roster of week {week} is unavailable, a last game stays unknown: {e})")
            return {}
        out: dict[Any, bool] = {}
        for t in data.get("teams") or []:
            for e in (t.get("roster") or {}).get("entries") or []:
                p = (e.get("playerPoolEntry") or {}).get("player") or {}
                stats = week_stats(p, api.season, week)
                if stats is not None:
                    out[p.get("id")] = bool(stats)
        _PLAYED[key] = out
    return _PLAYED[key]


def missed_last(api: Espn, r: dict) -> bool | None:
    """True when the row's player did not play the team's last game, False
    when the player did, None when it is not known (last_game). When the row
    does not carry that week and the game is over, one roster call for that
    week answers (played_week): the week before a bye, and a row built from
    a matchup entry, which holds the current week's stats only."""
    last = r.get("last") or {}
    if last.get("missed") is not None or not last.get("over") or r.get("id") is None:
        return last.get("missed")
    got = played_week(api, int(last["week"])).get(r["id"])
    return None if got is None else not got


def carried_tag(r: dict, t: datetime, missed: bool | None) -> str | None:
    """How the row's tag can be the tag of the team's last game: "missed",
    "played", or None when it is the coming game's. The NFL issues a game
    status for one game, on that game's final report, and ESPN shows the
    last tag until its desk has news. So before the final report for the
    coming game is out at `t` (final_report_at), a tag says nothing certain
    of that game in two cases:

    "missed"  an OUT or D tag on a player who did not play the last game
              (`missed`). An OUT or D tag on a player who played it came
              after it, is news of the coming game, and stands.
    "played"  a Q tag on a player who played the last game. The caller also
              needs a Questionable line for the player on that game's final
              report: with none, the tag came after the game.

    Both need a projection above zero from ESPN, which projects no points
    for a player whom its desk rules out: with a projection of zero the tag
    and the projection agree, and the tag stands."""
    k = r.get("kickoff")
    if (missed is None or r.get("locked") or r.get("actual") is not None or k is None or t >= final_report_at(k)
            or float(r.get("proj") or 0.0) <= 0):
        return None
    status = r.get("status") or ""
    if status in ("OUT", "D") and missed:
        return "missed"
    if status == "Q" and not missed:
        return "played"
    return None


def carry_note(r: dict) -> str | None:
    """One line for a row whose tag is the last game's (attach_injury)."""
    c = r.get("carry")
    if not c:
        return None
    line = ", ".join(x for x in (c.get("status") or "no status", c.get("practice")) if x)
    did = ", and played" if c.get("kind") == "played" else ""
    return (f"ESPN's {r.get('tag') or r.get('status')} tag is from week {c['week']} ({line} on that report{did}): "
            f"{float(r.get('p_play') or 0.0):.0%} to play the next game (n {c['n']})")


def attach_hazard(rows: list[dict]) -> int:
    """`hazard` on every row that can still play and carries no injury
    number: the measured chance that a player with no tag does not play
    (ffmodel.hazard), at the level after the final report once that report
    for that game is out. value.p_active reads it. ESPN_NO_MARKET=1 turns it
    off (tests). Returns how many rows got one."""
    if os.environ.get("ESPN_NO_MARKET") == "1":
        return 0
    from ffmodel import hazard  # noqa: PLC0415

    table = hazard.load()
    if not table:
        return 0
    t = now()
    n = 0
    for r in rows:
        if (r.get("phantom") or r.get("actual") is not None or r.get("locked") or r.get("p_play") is not None
                or r.get("opp") == "BYE" or (r.get("status") or "") in ("OUT", "IR", "SUSP", "D", "EMPTY")):
            continue
        k = r.get("kickoff")
        r["hazard"] = hazard.lookup(table, r.get("pos") or "", bool(k and t >= final_report_at(k)))
        n += 1
    return n


def horizon(api: Espn, week: int) -> dict | None:
    """What the kickoff view needs besides the rows: `rates`, the league's
    (k_hole, k_up) at this hour of the week (espncli.dynamics); `wire`, the
    best free agent by slot; `hour`; and `team_weeks` behind the rates. None
    when there is no table, and with ESPN_NO_MARKET=1 (tests)."""
    if os.environ.get("ESPN_NO_MARKET") == "1":
        return None
    from espncli.league_log import week_starts  # noqa: PLC0415

    tab = dynamics.load(api, week)
    starts = week_starts(api)
    if not tab or len(starts) < week:
        return None
    hour = (now().timestamp() * 1000 - starts[week - 1]) / dynamics.HOUR_MS
    r = dynamics.rates(tab, hour)
    if r is None:
        return None
    return {"rates": r, "hour": round(hour, 1), "wire": wire_cached(api, week), "team_weeks": tab.get("team_weeks", 0)}


def kickoff_keys(api: Espn, week: int, counts: dict[int, int], team_id: int, mine: int | None,
                 me_rows: list[dict], opp_id: int, opp_rows: list[dict], rem: dict, corr: dict) -> dict:
    """What the kickoff view sets on a matchup: `win` (the headline),
    `horizon` (the rates and the hour behind it) and, when the other side is
    a rival, the two ends for that rival. Empty without a capture table. Our
    own side is priced at (1, 1) and ranked by the blended mean."""
    hz = horizon(api, week)
    if not hz:
        return {}
    ours, theirs = team_id == mine, opp_id == mine
    sides = (me_rows, opp_rows, counts, (1.0, 1.0) if ours else hz["rates"], (1.0, 1.0) if theirs else hz["rates"])
    attach_hazard(me_rows + opp_rows)
    kw: dict[str, Any] = {"wire_me": hz["wire"], "wire_opp": hz["wire"], "remaining": rem, "corr": corr,
                          "seed": f"{api.season}-{week}-{team_id}", "me_key": mean_rank if ours else espn_rank,
                          "opp_key": mean_rank if theirs else espn_rank}
    out: dict[str, Any] = {"win": kickoff_view(*sides, **kw),
                           "horizon": {"hour": hz["hour"], "k_hole": round(hz["rates"][0], 3),
                                       "k_up": round(hz["rates"][1], 3), "team_weeks": hz["team_weeks"]}}
    if not theirs:
        out["win_if_opp_fixed"] = kickoff_view(*sides[:4], (1.0, 1.0), **kw)["p"]
        out["win_if_opp_unfixed"] = kickoff_view(*sides[:4], (0.0, 0.0), **kw)["p"]
    return out


def kickoff_or_error(api: Espn, week: int, counts: dict[int, int], team_id: int, mine: int | None,
                     me_rows: list[dict], opp_id: int, opp_rows: list[dict], rem: dict, corr: dict) -> dict:
    """kickoff_keys(), or only `horizon_error` when it raises. bin/lineup-watch
    fills a hole at the inactives from the same check that carries the win
    probability, so a fault in the kickoff view must cost the headline (it
    stays the lineups as set) and not the fill. The watch pings on the key,
    forecast.py labels the number and the odds log marks the line. An ESPN
    failure is a SystemExit and passes through, as at every other call."""
    try:
        return kickoff_keys(api, week, counts, team_id, mine, me_rows, opp_id, opp_rows, rem, corr)
    except Exception as e:  # noqa: BLE001 -- any fault here must leave the check, and the fill that reads it, alive
        err = f"{type(e).__name__}: {e}"[:200]
        print(f"kickoff view failed, the lineups as set stand: {err}", file=sys.stderr)
        return {"horizon_error": err}


def zero_proj(r: dict) -> bool:
    """ESPN projects exactly zero for this row (None is no projection)."""
    return r.get("proj") is not None and float(r["proj"]) == 0.0


def lineup_problems(rows: list[dict], zero: bool = True) -> list[dict]:
    """Starters who will score zero unless someone acts: OUT, IR, suspended,
    doubtful, on bye, an empty slot, or ZERO: ESPN projects exactly 0.0
    (its desk rules him out, or his club benched him with no injury tag).
    A projection of None is no projection, not a zero. Used for both sides
    of a matchup; pass the side's rows plus empty_slot_rows().

    Until 2026-12-17 a starter without a tag never read as a hole: week 15
    a rival's K, replaced by his club, projected 0.0 and rival-scan said
    "no holes" (repair ticket 20261217-173342-d845e7).

    `zero=False` for a later week: ESPN's projection two weeks out can be an
    early guess. The same evening it put Rattler at 0.0 for week 17 on a
    Shough return that his own news called uncertain."""
    out = []
    for r in rows:
        if r["slotId"] in (BENCH, IR) or r.get("actual") is not None:
            continue
        kind = None
        if r["status"] == "EMPTY":
            kind = "EMPTY"
        elif r["opp"] == "BYE":
            kind = "BYE"
        elif r["status"] in ("OUT", "IR", "SUSP", "D"):
            kind = {"D": "DOUBTFUL", "SUSP": "SUSPENDED"}.get(r["status"], r["status"])
        elif zero and zero_proj(r):
            kind = "ZERO"
        if kind:
            out.append({"kind": kind, "slot": r["slot"], "player": r["name"], "proj": r["proj"],
                        "cover": r.get("wire_mean")})
    return out



CACHE_DIR = Path(__file__).resolve().parent.parent / ".cache"


def week_rows(api: Espn, week: int) -> tuple[dict, dict[int, list[dict]]]:
    """Every team's roster rows for one week, by team id."""
    data = api.league("mTeam", "mRoster", "mMatchup", "mMatchupScore", "mSettings", period=week)
    out: dict[int, list[dict]] = {}
    for m in data.get("schedule", []):
        if m.get("matchupPeriodId") != week:
            continue
        for key in ("home", "away"):
            s = m.get(key)
            if s:
                entries, _ = side_entries(api, data, s)
                out[s["teamId"]] = roster_rows(api, entries, week)
    return data, out


def week_closed(rows: dict[int, list[dict]]) -> bool:
    """ESPN has scored this week for every team."""
    return bool(rows) and all(sum(r["actual"] or 0 for r in rs if r["slotId"] not in (BENCH, IR)) > 0
                              for rs in rows.values())


def bye_holes(prev_starters: set, rows: list[dict]) -> tuple[int, int]:
    """(faced, fixed) for one team-week. A bye hole is last week's starter
    whose NFL team is off this week, fixed when he sits on the bench or IR.
    It is known days ahead, so fixing it is the cleanest read of a manager's
    attention (rule inventory R5)."""
    holes = [r for r in rows if r.get("id") in prev_starters and r["opp"] == "BYE"]
    return len(holes), sum(1 for r in holes if r["slotId"] in (BENCH, IR))


def bye_hole_counts(api: Espn, last: int) -> tuple[dict[int, tuple[int, int]], int]:
    """({team id: (fixed, faced)}, the last week counted) over the closed
    weeks 1..last. bin/league-scan reports the same counts.

    A team-week without a game is not counted (dynamics.playing, 2026-12-14).
    The league has 13 teams, so each manager is idle one week in 13, and an
    idle manager sets no lineup: until that date an idle week read as bye
    holes that the manager faced and did not fix, which put every rival's fix rate
    too low."""
    counts: dict[int, tuple[int, int]] = {}
    prev: dict[int, set] = {}
    done = 0
    for w in range(1, last + 1):
        data, rows = week_rows(api, w)
        if not week_closed(rows):
            break
        done = w
        play = set(dynamics.playing(data).get(str(w), ()))
        for tid, rs in rows.items():
            if tid in play:
                faced, fixed = bye_holes(prev.get(tid, set()), rs)
                f0, n0 = counts.get(tid, (0, 0))
                counts[tid] = (f0 + fixed, n0 + faced)
            prev[tid] = {r.get("id") for r in rs if r["slotId"] not in (BENCH, IR)}
    return counts, done


def bye_hole_counts_cached(api: Espn, week: int) -> dict[int, tuple[int, int]]:
    """bye_hole_counts through the week before `week`, kept in
    .cache/byeholes2-<season>-wNN.json once every one of those weeks has
    closed (a closed week does not change). The 2 in the name is the rule
    that an idle team-week is not counted."""
    path = CACHE_DIR / f"byeholes2-{api.season}-w{week:02d}.json"
    try:
        return {int(k): (v[0], v[1]) for k, v in json.loads(path.read_text()).items()}
    except (OSError, ValueError):
        pass
    counts, done = bye_hole_counts(api, week - 1)
    if done and done == week - 1:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({str(k): list(v) for k, v in counts.items()}))
    return counts

def print_win(out: dict, indent: str = "") -> None:
    w = out.get("win")
    if not w:
        return
    print(f"{indent}Win probability {w['p']:.0%}  (us {w['mu_me']} sd {w['sd_me']}, them {w['mu_opp']} sd {w['sd_opp']})")
    if out.get("horizon_error"):
        print(f"{indent}  the lineups as set: the kickoff view failed ({out['horizon_error']})")
    hz, ws = out.get("horizon"), out.get("win_set")
    if hz and ws and w.get("view") == "kickoff" and (ws["p"], ws["mu_me"], ws["mu_opp"]) != (w["p"], w["mu_me"], w["mu_opp"]):
        print(f"{indent}  the lineups that will play at kickoff; as set now {ws['p']:.0%} "
              f"(us {ws['mu_me']}, them {ws['mu_opp']})")
    if out.get("pending_claims") and out.get("win_now"):
        print(f"{indent}  counts pending claims {', '.join(out['pending_claims'])}; "
              f"{out['win_now']['p']:.0%} as set if none of them lands")
    fx = out.get("opp_fix")
    hi, lo = out.get("win_if_opp_fixed"), out.get("win_if_opp_unfixed")
    if hz and hi is not None and lo is not None and hi != lo:
        print(f"{indent}  rivals at this hour gain {hz['k_hole']:.0%} of the points open in holes and "
              f"{hz['k_up']:.0%} of those in upgrades ({hz['team_weeks']} team-weeks): {hi:.0%} if this rival "
              f"sets the best lineup, {lo:.0%} if this rival does nothing")
    elif fx and hi is not None and lo is not None and hi != lo:
        print(f"{indent}  their holes and questionable starters at their fix rate {fx['rate']:.2f} "
              f"({fx['fixed']} of {fx['faced']} bye holes fixed): {hi:.0%} if they fix everything, "
              f"{lo:.0%} if they fix nothing")
    for pr in out.get("opp_problems") or []:
        cover = f", best free agent {pts(pr['cover'])}" if pr.get("cover") else ""
        print(f"{indent}  opponent problem: {pr['kind']} {pr['slot']} {pr['player']} (proj {pts(pr['proj'])}{cover})")
    for sw in out.get("swaps") or []:
        why = "variance" if sw["d_proj"] <= 0 else "projection"
        route = f" ({sw['via']} to {sw['via_slot']})" if sw.get("via") else ""
        print(f"{indent}  swap {sw['bench']} in for {sw['starter']} at {sw['slot']}{route}: "
              f"{sw['p_before']:.0%} -> {sw['p_after']:.0%} ({sw['d_p']:+.1%}, proj {sw['d_proj']:+}, {why}; "
              f"net {sw['d_net']:+.1f}{', apply' if sw['d_net'] >= 1 else ''})")


def cmd_matchup(api: Espn, args: argparse.Namespace) -> None:
    week = week_for(api, args)
    data = api.league("mTeam", "mRoster", "mMatchup", "mMatchupScore", "mSettings", period=week)
    t = api.resolve_team(data, args.team)
    out = matchup_view(api, week, data, t["id"])
    if out is None:
        raise EspnError(f"No week {week} matchup found for {team_name(t)}.")

    def render(out):
        me, opp = out["me"], out["opp"]
        if opp is None:
            print(f"Week {week}: {me['team']} is idle (the odd team out). No opponent.")
            return
        for label, s in (("YOU" if s_is_me else "OPPONENT", s) for s_is_me, s in ((True, me), (False, opp))):
            print(f"{label}: {s['team']} -- week {week} ({s['source']})")
            if s["rows"]:
                print_lineup(s["rows"], show_bench=False)
            else:
                print("  (no lineup yet)")
            tail = f"  projected {pts(s['projected'])}"
            if s["actual"] is not None:
                tail += f"   scored {pts(s['actual'])}"
            if s["espn_live_proj"] is not None:
                tail += f"   ESPN live projection {pts(s['espn_live_proj'])}"
            print(tail + "\n")
        if me["projected"] == 0 and opp["projected"] == 0:
            print("No projections yet: both lineups are empty or ESPN has not published the week.")
        else:
            label = "Live margin" if out.get("margin_source") == "live" else "Projected margin"
            print(f"{label}: {out['margin']:+.1f}  ->  {out['rule']}")
            print_win(out)
        if out["winner"] in ("HOME", "AWAY"):
            won = (out["winner"] == "HOME") == out["me_is_home"]
            print(f"Final: {'WIN' if won else 'LOSS'} {pts(me['espn_total'])} to {pts(opp['espn_total'])}")
        elif out["winner"] == "TIE":
            print(f"Final: TIE {pts(me['espn_total'])} to {pts(opp['espn_total'])}")
    emit(args, out, render)


def cmd_scoreboard(api: Espn, args: argparse.Namespace) -> None:
    week = week_for(api, args)
    data = api.league("mTeam", "mRoster", "mMatchup", "mMatchupScore", "mSettings", period=week)
    names = {t["id"]: team_name(t) for t in data["teams"]}
    mine = api.my_team_id(data)
    games, idle = [], []
    for m in sorted(data.get("schedule", []), key=lambda m: m.get("id", 0)):
        if m.get("matchupPeriodId") != week:
            continue
        if not (m.get("home") and m.get("away")):
            s = m.get("home") or m.get("away")
            idle.append(names.get(s["teamId"], "?"))
            continue
        g = {"id": m.get("id"), "winner": m.get("winner"), "playoff": m.get("playoffTierType")}
        side_rows = {}
        for key in ("home", "away"):
            s = m[key]
            entries, _ = side_entries(api, data, s)
            rows = roster_rows(api, entries, week)
            side_rows[key] = rows
            g[key] = {"team_id": s["teamId"], "team": names.get(s["teamId"], "?"),
                      "projected": starters_proj(rows), "actual": starters_actual(rows),
                      "espn_total": s.get("totalPoints"),
                      "live_proj": s.get("totalProjectedPointsLive"), "mine": s["teamId"] == mine}
        g["_rows"] = side_rows
        games.append(g)
    model = game_models(api, week, [(g["home"]["team_id"], g["away"]["team_id"], g.pop("_rows")) for g in games],
                        mine)
    for g, md in zip(games, model, strict=True):
        g["model"] = md
    out = {"week": week, "matchups": games, "idle": idle}

    def render(out):
        print(f"{data['settings']['name']} -- week {week} scoreboard\n")
        for g in games:
            a, h = g["away"], g["home"]
            def side(s):
                mark = "*" if s["mine"] else " "
                live = s["espn_total"] if (s["espn_total"] or 0) > 0 else s["actual"]
                score = pts(live) if live else "  -  "
                lp = pts(s["live_proj"]) if s["live_proj"] else "  -  "
                return (f"{mark}{s['team']:<24} proj {pts(s['projected']):>6}"
                        f"  pts {score:>6}  live proj {lp:>6}")
            res = ""
            if g["winner"] == "HOME":
                res = "  <- home won"
            elif g["winner"] == "AWAY":
                res = "  <- away won"
            md = g.get("model") or {}
            print(f"  {side(a)}  model {md.get('mu_away', 0):6.1f}  win {1 - md.get('p_home', 0.5):4.0%}")
            print(f"  {side(h)}  model {md.get('mu_home', 0):6.1f}  win {md.get('p_home', 0.5):4.0%}{res}\n")
        if idle:
            print(f"  idle this week: {', '.join(idle)}")
        print("  * = Chaos Legion. proj = sum of starters' ESPN weekly projections; "
              "pts = scored so far (ESPN's own total until the week closes is 0, so this "
              "sums the starters); live proj = ESPN's projected finish; model = the lineup "
              "check's expected points (0.75 market, 0.25 ESPN, injuries priced) and win odds.")
    emit(args, out, render)



def game_models(api: Espn, week: int, games: list[tuple[int, int, dict]], mine: int | None) -> list[dict]:
    """The lineup model `espn check` uses, for every game of a week (2026-10-15):
    market blend, injury pricing with each side's own bench cover, measured
    spreads and same-game correlations. Every side but ours is a rival,
    covered at its manager's measured fix rate. `games` is (home id, away id,
    {"home": rows, "away": rows}); season_sim.py --this-week reads the means
    and spreads."""
    corr = load_corr()
    rem = games_remaining(api, week)
    holes = bye_hole_counts_cached(api, week)
    counts = slot_counts(api.league("mSettings"))
    hz = horizon(api, week)
    out = []
    for home, away, rows in games:
        attach_market(api, week, rows["home"] + rows["away"])
        attach_injury(api, week, rows["home"] + rows["away"])
        rows = {k: v + empty_slot_rows(v, counts) for k, v in rows.items()}
        for k, tid_k in (("home", home), ("away", away)):
            if tid_k != mine:
                attach_wire(api, week, rows[k])
        tid = {"home": home, "away": away}
        rate = {k: fix_rate(*holes.get(tid[k], (0, 0))) for k in ("home", "away")}
        a, b = ("away", "home") if away == mine else ("home", "away")
        w = win_prob(rows[a], rows[b], {}, rem, corr, rate[b], None if tid[a] == mine else rate[a])
        if hz:
            # The kickoff view (2026-12-14): every side but ours at the league's rates.
            attach_hazard(rows[a] + rows[b])
            ours = tid[a] == mine
            w = kickoff_view(rows[a], rows[b], counts, (1.0, 1.0) if ours else hz["rates"], hz["rates"],
                             wire_me=hz["wire"], wire_opp=hz["wire"], remaining=rem, corr=corr,
                             seed=f"{api.season}-{week}-{tid[a]}", me_key=mean_rank if ours else espn_rank)
        mu = {a: w["mu_me"], b: w["mu_opp"]}
        sd = {a: w["sd_me"], b: w["sd_opp"]}
        out.append({"p_home": round(w["p"] if a == "home" else 1 - w["p"], 3),
                    "mu_home": mu["home"], "mu_away": mu["away"], "sd_home": sd["home"], "sd_away": sd["away"],
                    "sd_diff": w["sd_diff"], "fix_rate": {k: round(v, 3) for k, v in rate.items()}})
    return out

def cmd_check(api: Espn, args: argparse.Namespace) -> None:
    """The pre-kickoff checklist the playbook asks for every week."""
    week = week_for(api, args)
    data = api.league("mTeam", "mRoster", "mMatchup", "mMatchupScore", "mSettings", period=week)
    t = api.resolve_team(data, args.team)
    rows = roster_rows(api, api.roster_entries(data, t["id"]), week)
    counts = {int(k): v for k, v in data["settings"]["rosterSettings"]["lineupSlotCounts"].items() if v}
    starters = [r for r in rows if r["slotId"] not in (BENCH, IR)]
    bench = [r for r in rows if r["slotId"] == BENCH]
    problems, nudges = [], []

    def usable(r: dict) -> bool:
        return r["opp"] != "BYE" and r["status"] not in ("OUT", "IR", "SUSP", "D")

    mv = matchup_view(api, week, data, t["id"])
    opp_rows = (mv.get("opp") or {}).get("rows") if mv else None
    mults: dict[str, float] = {}   # per-player spread multipliers removed 2026-10-15: not a stable trait
    corr = load_corr()
    attach_market(api, week, rows)
    attach_injury(api, week, rows)
    rem = (mv or {}).get("in_progress") or {}

    def best_bench_for(slot_id: int, exclude: int | None) -> dict | None:
        """By win probability against this week's opponent when there is one
        (favorite wants the floor, underdog the ceiling), by projection otherwise."""
        return best_fill(rows, opp_rows, slot_id, exclude, mults, rem, corr,
                         ((mv or {}).get("opp_fix") or {}).get("rate", 1.0))

    def fix_text(b: dict) -> str:
        extra = f", win {b['p_after']:.0%}" if b.get("p_after") is not None else ""
        # A fill through FLEX: the FLEX player takes the open slot (value.flex_route).
        route = f", at FLEX, {b['via']} to {SLOT.get(int(b['via_slotId']), '?')}" if b.get("via") else ""
        return f"{b['pos']}, proj {pts(b['proj'])}{extra}{route}"

    # empty slots
    for slot_id, n in counts.items():
        if slot_id in (BENCH, IR):
            continue
        have = [r for r in starters if r["slotId"] == slot_id]
        for _ in range(n - len(have)):
            b = best_bench_for(slot_id, None)
            problems.append({"kind": "EMPTY", "slot": SLOT.get(slot_id, "?"), "player": None,
                             "fix": f"move {b['name']} in ({fix_text(b)})" if b else "nobody eligible on the bench"})
    # inactive / bye / questionable starters
    for r in starters:
        st = r["status"]
        kind = None
        if r["opp"] == "BYE":
            kind = "BYE"
        elif st in ("OUT", "IR", "SUSP", "D"):
            kind = {"D": "DOUBTFUL", "SUSP": "SUSPENDED"}.get(st, st)
        elif st == "Q":
            kind = "QUESTIONABLE"
        elif zero_proj(r) and r.get("actual") is None:
            # No tag, but ESPN projects nothing (club benched him). Not in
            # lineup-watch's DEFINITE or FIX sets: a ping in the window, no auto-swap.
            kind = "ZERO"
        if kind and r["locked"]:
            # ESPN locks a starter at his kickoff, so an in-game injury tag has no fix.
            problems.append({"kind": kind, "slot": r["slot"], "player": r["name"],
                             "kick": r["kick"], "fix": "locked at kickoff, no move possible"})
        elif kind:
            b = best_bench_for(r["slotId"], r["id"])
            problems.append({"kind": kind, "slot": r["slot"], "player": r["name"],
                             "kick": r["kick"],
                             "fix": (f"swap in {b['name']} ({fix_text(b)})" if b
                                     else "no usable bench option for this slot"),
                             "practice": r.get("practice"), "practice_source": r.get("practice_source"),
                             "p_play": r.get("p_play"), "tag": r.get("tag"), "carry": r.get("carry"),
                             "carry_note": carry_note(r)})
    # bench players out-projecting a starter they could replace
    for b in bench:
        if not usable(b) or b["proj"] is None:
            continue
        for r in starters:
            if r["slotId"] in b["eligible"] and r["proj"] is not None and b["proj"] > r["proj"] + 1.0:
                nudges.append({"bench": b["name"], "bench_proj": b["proj"], "starter": r["name"],
                               "slot": r["slot"], "starter_proj": r["proj"],
                               "gain": round(b["proj"] - r["proj"], 1)})
    nudges.sort(key=lambda n: -n["gain"])
    # lock order
    locks = sorted((r for r in starters if r["kickoff"]), key=lambda r: r["kickoff"])
    first_game = None
    for pt in api.pro_teams().values():
        for g in pt["games"].get(str(week), []):
            d = local(g.get("date"))
            if d and (first_game is None or d < first_game[0]):
                first_game = (d, f"{api.pro(g.get('awayProTeamId'))['abbrev']} @ {api.pro(g.get('homeProTeamId'))['abbrev']}")
    # FLEX holds the starter who locks last (value.flex_order): a free exchange of two slots.
    order = flex_order(rows)
    if order:
        order = {**order, "flex_kick": when(order["flex_kickoff"]), "late_kick": when(order["late_kickoff"])}
    out = {"week": week, "season": api.season, "team": team_name(t), "problems": problems, "nudges": nudges[:5],
           "slot_order": order,
           "win": mv.get("win") if mv else None, "win_set": mv.get("win_set") if mv else None,
           "horizon": mv.get("horizon") if mv else None, "swaps": mv.get("swaps") if mv else None,
           "horizon_error": mv.get("horizon_error") if mv else None,
           "opp_problems": mv.get("opp_problems") if mv else None,
           "win_if_opp_unfixed": mv.get("win_if_opp_unfixed") if mv else None,
           "win_if_opp_fixed": mv.get("win_if_opp_fixed") if mv else None,
           "opp_fix": mv.get("opp_fix") if mv else None,
           "first_kickoff": {"when": first_game[0], "game": first_game[1]} if first_game else None,
           "lock_order": [{"player": r["name"], "slot": r["slot"], "kickoff": r["kickoff"]} for r in locks],
           "margin": mv.get("margin") if mv else None, "rule": mv.get("rule") if mv else None,
           "opponent": (mv.get("opp") or {}).get("team") if mv else None,
           # What bin/lineup-watch logs each run (espncli/oddslog.py): the starters behind `win`.
           "odds": ({"season": api.season, "opp": mv["opp"]["team_id"], "me": oddslog.starters(mv["me"]["rows"]),
                     "them": oddslog.starters(mv["opp"]["rows"])} if mv and mv.get("opp") and mv.get("win") else None)}

    def render(out):
        print(f"{out['team']} -- week {week} lineup check\n")
        if not rows:
            print("  (empty roster: the draft has not happened yet)")
            return
        if first_game:
            print(f"  first kickoff of the week: {when(first_game[0])} CT ({first_game[1]})")
        if problems:
            print(f"\n  !! {len(problems)} problem(s):")
            for p in problems:
                who = p["player"] or "(empty)"
                print(f"     {p['kind']:<12} {p['slot']:<5} {who:<24} -> {p['fix']}")
                if p.get("carry_note"):
                    print(f"     {'':<18} {p['carry_note']}")
                elif p.get("p_play") is not None:
                    read = f"practice {p['practice']} from {p['practice_source']}" if p.get("practice") else "no practice line"
                    print(f"     {'':<18} {read}; {p['p_play']:.0%} to play by the injury table")
        else:
            print("\n  OK  every starter is active, has a game, and every slot is filled")
        if nudges:
            print("\n  bench out-projects a starter (projection only; check the variance rule):")
            for n in nudges[:5]:
                print(f"     {n['bench']} ({pts(n['bench_proj'])}) over {n['starter']} at {n['slot']} "
                      f"({pts(n['starter_proj'])}), +{n['gain']}")
        if mv and mv.get("opp"):
            # Once a player locks, the pregame sums are stale (they ignore
            # banked points), so the headline shows ESPN's live projection
            # and the pregame pair only as a labeled aside. 2026-10-24: a
            # routine reported "124.6 to 123.3" as the matchup when the live
            # read was +12.2.
            if mv.get("margin_source") == "live":
                print(f"\n  matchup vs {mv['opp']['team']}: live projection "
                      f"{pts(mv['me']['espn_live_proj'])} to {pts(mv['opp']['espn_live_proj'])}, "
                      f"live margin {mv['margin']:+.1f} -> {mv['rule']}"
                      f"\n    (pregame projection {pts(mv['me']['projected'])} to "
                      f"{pts(mv['opp']['projected'])}: stale, ignores banked points)")
            else:
                print(f"\n  matchup vs {mv['opp']['team']}: projected {pts(mv['me']['projected'])} to "
                      f"{pts(mv['opp']['projected'])}, pregame margin {mv['margin']:+.1f} -> {mv['rule']}")
            print_win(mv, indent="  ")
        elif mv:
            print("\n  idle week: no opponent, nothing to set")
        print("\n  starters lock in this order:")
        for r in locks:
            print(f"     {when(r['kickoff']):<12} {r['slot']:<5} {r['name']}")
        if order:
            print(f"\n  slot order: {order['to_flex']} ({order['late_kick']}) locks after {order['from_flex']} "
                  f"({order['flex_kick']}); trade their slots so FLEX locks last (no points move)")
        print("\n  Lineup Protection is OFF in this league. Fix problems before the slot's kickoff.")
    emit(args, out, render)


POOL_SLOT = {"QB": [0], "RB": [2], "WR": [4], "TE": [6], "K": [17], "DST": [16], "D/ST": [16],
             "FLEX": [23], "ALL": None}


def pool_rows(api: Espn, week: int, pos: str, limit: int, statuses: list[str]) -> list[dict]:
    slots = POOL_SLOT.get(pos.upper())
    if pos.upper() not in POOL_SLOT:
        raise EspnError(f"Unknown position '{pos}'. Use QB, RB, WR, TE, K, DST, FLEX, or ALL.")
    filt: dict[str, Any] = {
        "filterStatus": {"value": statuses},
        "limit": limit,
        "sortPercOwned": {"sortAsc": False, "sortPriority": 1},
        "filterStatsForTopScoringPeriodIds": {
            "value": 2,
            "additionalValue": [f"00{api.season}", f"10{api.season}", f"00{api.season - 1}",
                                f"11{api.season}{week}", f"01{api.season}{week}"]},
    }
    if slots:
        filt["filterSlotIds"] = {"value": slots}
    rows = []
    for e in api.pool(filt, period=week):
        p = e.get("player") or {}
        own = p.get("ownership") or {}
        tid = p.get("proTeamId")
        rows.append({
            "id": p.get("id"), "name": p.get("fullName"), "pos": POS.get(p.get("defaultPositionId") or 0, "?"),
            "team": api.pro(tid)["abbrev"], "team_id": tid, "opp": api.opponent(tid, week),
            "avail": "WVR" if e.get("status") == "WAIVERS" else "FA",
            # When a waiver player's window closes (the run that decides it).
            "clears": local(e.get("waiverProcessDate")) if e.get("status") == "WAIVERS" else None,
            "status": short_status(p.get("injuryStatus")),
            "proj": week_proj(p, api.season, week), "season_proj": season_proj(p, api.season),
            "season_actual": season_actual(p, api.season),
            "last_season": season_actual(p, api.season - 1),
            "owned": own.get("percentOwned"), "trend": own.get("percentChange"),
            "started": own.get("percentStarted"), "adp": own.get("averageDraftPosition"),
        })
    return rows


def cmd_fa(api: Espn, args: argparse.Namespace) -> None:
    week = week_for(api, args)
    pos = args.pos.upper()
    limit = 40 if pos in ("K", "DST", "D/ST") else (400 if pos == "ALL" else 150)
    statuses = ["WAIVERS"] if args.waivers else ["FREEAGENT", "WAIVERS"]
    rows = pool_rows(api, week, pos, limit, statuses)
    key = {"proj": lambda r: r["proj"] or -1, "season": lambda r: r["season_proj"] or -1,
           "owned": lambda r: r["owned"] or -1, "trend": lambda r: r["trend"] or -999,
           "points": lambda r: r["season_actual"] or -1}[args.sort]
    rows.sort(key=key, reverse=True)
    rows = rows[: args.n]

    def render(rows):
        print(f"Available {pos} -- week {week}, sorted by {args.sort}\n")
        for r in rows:
            r["proj_s"], r["sp_s"] = pts(r["proj"]), pts(r["season_proj"], 0)
            r["own_s"] = pts(r["owned"]); r["tr_s"] = signed(r["trend"])
            r["pts_s"] = pts(r["season_actual"]); r["adp_s"] = pts(r["adp"], 0)
        table(rows, [("PLAYER", "name", 24, "l"), ("POS", "pos", 4, "l"), ("TEAM", "team", 4, "l"),
                     ("OPP", "opp", 5, "l"), ("AV", "avail", 3, "l"), ("ST", "status", 4, "l"),
                     ("PROJ", "proj_s", 6, "r"), ("SEAS", "sp_s", 5, "r"), ("PTS", "pts_s", 6, "r"),
                     ("%OWN", "own_s", 6, "r"), ("7D%", "tr_s", 6, "r"), ("ADP", "adp_s", 5, "r")])
        print("\nAV: FA = add now, WVR = on waivers (1-day period, reverse-standings priority). "
              "PROJ = this week, SEAS = season projection, PTS = season to date, 7D% = ownership change.")
    emit(args, rows, render)


def player_card(api: Espn, pid: int, week: int) -> dict:
    cards = api.player_cards([pid], period=week)
    if not cards:
        raise EspnError(f"ESPN returned no card for player {pid}.")
    e = cards[0]
    p = e["player"]
    tid = p.get("proTeamId")
    own = p.get("ownership") or {}
    weekly = []
    for wk in range(1, 19):
        pr, ac = week_proj(p, api.season, wk), week_actual(p, api.season, wk)
        if pr is None and ac is None:
            continue
        kick = api.kickoff(tid, wk)
        weekly.append({"week": wk, "opp": api.opponent(tid, wk), "proj": pr,
                       "actual": ac if (kick and kick <= now()) else None})
    return {
        "id": p.get("id"), "name": p.get("fullName"), "pos": POS.get(p.get("defaultPositionId") or 0, "?"),
        "team": api.pro(tid)["abbrev"], "team_name": api.pro(tid)["name"], "bye": api.pro(tid)["bye"],
        "jersey": p.get("jersey"), "status": p.get("injuryStatus"), "injured": p.get("injured"),
        "injury": p.get("injuryDetails"),
        "on_team_id": e.get("onTeamId"), "avail": e.get("status"),
        "owned": own.get("percentOwned"), "started": own.get("percentStarted"),
        "trend": own.get("percentChange"), "adp": own.get("averageDraftPosition"),
        "week": week, "opp": api.opponent(tid, week), "proj": week_proj(p, api.season, week),
        "season_proj": season_proj(p, api.season), "season_actual": season_actual(p, api.season),
        "last_season": season_actual(p, api.season - 1),
        "weekly": weekly,
    }


def player_news(api: Espn, pid: int, n: int, timeout: int | None = None) -> list[dict]:
    if n <= 0:
        return []
    try:
        d = api.public("fantasy/v2/games/ffl/news/players", timeout=timeout, playerId=pid, limit=n)
    except EspnError as e:
        warn(f"(news unavailable: {e})")
        return []
    return [{"published": f.get("published"), "headline": strip_html(f.get("headline")),
             "story": strip_html(f.get("story")), "type": f.get("type")} for f in d.get("feed", [])]


def cmd_player(api: Espn, args: argparse.Namespace) -> None:
    q = " ".join(args.name)
    week = week_for(api, args)
    hit = api.resolve_one(q)
    card = player_card(api, hit["id"], week)
    data = api.league("mTeam")
    names = {t["id"]: team_name(t) for t in data["teams"]}
    card["rostered_by"] = names.get(card["on_team_id"]) if card["on_team_id"] else None
    card["news"] = player_news(api, hit["id"], args.news)

    def render(c):
        where = c["rostered_by"] or {"FREEAGENT": "free agent", "WAIVERS": "on waivers"}.get(c["avail"], c["avail"])
        print(f"{c['name']}  {c['pos']}  {c['team']} ({c['team_name']}, bye {c['bye']})  #{c['jersey'] or '-'}")
        st = c["status"] or "ACTIVE"
        inj = c.get("injury") or {}
        if isinstance(inj, dict) and inj:
            st += f" ({inj.get('injury') or inj.get('type') or ''}".rstrip() + ")" if inj else ""
        print(f"  status      {st}")
        print(f"  in league   {where}")
        print(f"  ownership   {pts(c['owned'])}% rostered, {pts(c['started'])}% started, "
              f"7-day {signed(c['trend'])}, ADP {pts(c['adp'])}")
        print(f"  week {c['week']:<2}     {c['opp']:<5} projected {pts(c['proj'])}")
        print(f"  season      projected {pts(c['season_proj'])}, scored {pts(c['season_actual'])}, "
              f"last season {pts(c['last_season'])}")
        if c["weekly"]:
            print("\n  week  opp    proj   actual")
            for w in c["weekly"]:
                print(f"  {w['week']:>4}  {w['opp']:<5} {pts(w['proj']):>6} {pts(w['actual']):>8}")
        for item in c["news"]:
            d = (item["published"] or "")[:10]
            print(f"\n  [{d}] {item['headline']}")
            if args.long and item["story"] and item["story"] != item["headline"]:
                print("    " + item["story"])
    emit(args, card, render)


def cmd_news(api: Espn, args: argparse.Namespace) -> None:
    hit = api.resolve_one(" ".join(args.name))
    items = player_news(api, hit["id"], args.n)
    out = {"player": hit["name"], "id": hit["id"], "news": items}

    def render(out):
        print(f"{hit['name']} -- latest news\n")
        if not items:
            print("  (no news items)")
        for item in items:
            print(f"  [{(item['published'] or '')[:10]}] {item['headline']}")
            story = item["story"] or ""
            if story and story != item["headline"]:
                if not args.long and len(story) > 500:
                    story = story[:500].rsplit(" ", 1)[0] + " … (--long for the rest)"
                print("    " + story + "\n")
    emit(args, out, render)


# 181 was labelled "TRADE accepted" on the espn-api package's say-so and is
# actually the drop half of a waiver claim (2026-09-16, first waivers to
# process with drops attached). Both 181 rows that morning, Mike Washington Jr.
# off team 4 and the Lions D/ST off team 14, appear in mTransactions2 as DROP
# items inside EXECUTED WAIVER rows, and no trade had been accepted all season.
# It carries the team in "to" and leaves "from" and "for" null, which is why
# the team name rendered correctly while the action did not.
ACTIVITY = {178: "ADD (free agent)", 180: "ADD (waiver)", 179: "DROP", 239: "DROP",
            181: "DROP (waiver)", 244: "TRADE"}


def cmd_activity(api: Espn, args: argparse.Namespace) -> None:
    """League activity feed. Verified against the API shape only up to an
    empty feed (2026-09-07, pre-draft); the message field semantics follow
    the espn-api package. Re-check the first time real moves appear."""
    data = api.league("mTeam")
    names = {t["id"]: team_name(t) for t in data["teams"]}
    if args.pending:
        d = api.league("mPendingTransactions")
        txs = d.get("pendingTransactions") or d.get("transactions") or []
        ids = [it.get("playerId") for tx in txs for it in tx.get("items", [])]
        pnames = api.names_for([i for i in ids if i])
        out = [{"type": tx.get("type"), "status": tx.get("status"), "team": names.get(tx.get("teamId")),
                "week": tx.get("scoringPeriodId"), "process": local(tx.get("processDate")),
                "items": [{"action": it.get("type"), "player": pnames.get(it.get("playerId"), it.get("playerId")),
                           "from": names.get(it.get("fromTeamId")), "to": names.get(it.get("toTeamId"))}
                          for it in tx.get("items", [])]} for tx in txs]

        def render(out):
            print("Pending transactions\n")
            if not out:
                print("  (none)")
            for tx in out:
                print(f"  {tx['type']:<10} {tx['status'] or '':<10} {tx['team'] or '':<24} "
                      f"week {tx['week']}  processes {when(tx['process'])}")
                for it in tx["items"]:
                    print(f"      {it['action']:<5} {it['player']}")
        emit(args, out, render)
        return
    filt = {"topics": {"filterType": {"value": ["ACTIVITY_TRANSACTIONS"]}, "limit": args.n,
                       "limitPerMessageSet": {"value": 25}, "offset": 0,
                       "sortMessageDate": {"sortPriority": 1, "sortAsc": False},
                       "sortFor": {"sortPriority": 2, "sortAsc": False},
                       "filterIncludeMessageTypeIds": {"value": list(ACTIVITY)}}}
    d = api.league("kona_league_communication", path="/communication/", filt=filt)
    topics = d.get("topics", [])
    ids = [m.get("targetId") for t in topics for m in t.get("messages", [])]
    pnames = api.names_for([i for i in ids if i])
    out = []
    for t in topics:
        for m in t.get("messages", []):
            mt = m.get("messageTypeId")
            # Which field carries the team depends on the message type, and the
            # wrong one silently renders a lineup slot id as a team name. Adds
            # (178/180) put the team in "to"; a drop (239) puts it in "for" and
            # uses "from" for the slot the player vacated, so reading "from"
            # there turned bench slot 20 into the team "20" (2026-09-15, first
            # real moves in the feed; cross-checked against mTransactions2).
            # Slot ids and team ids overlap, so take the first candidate that
            # resolves to a team we know rather than trusting position.
            order = ("to", "for", "from") if mt in (178, 180) else ("for", "from", "to")
            team = next((m.get(k) for k in order if m.get(k) in names), m.get("from"))
            out.append({"date": local(m.get("date") or t.get("date")), "type": mt,
                        "action": ACTIVITY.get(mt, f"type {mt}"),
                        "team": names.get(team, str(team)),
                        "player": pnames.get(m.get("targetId"), str(m.get("targetId"))),
                        "from": names.get(m.get("from")), "to": names.get(m.get("to"))})
    out.sort(key=lambda r: r["date"] or datetime.min.replace(tzinfo=TZ), reverse=True)

    def render(out):
        print("League activity\n")
        if not out:
            print("  (no transactions yet)")
        for r in out:
            d = r["date"].strftime("%m-%d %-I:%M%p") if r["date"] else "-"
            print(f"  {d:<13} {r['team']:<24} {r['action']:<18} {r['player']}")
    emit(args, out, render)


def cmd_draft(api: Espn, args: argparse.Namespace) -> None:
    data = api.league("mDraftDetail", "mTeam", "mSettings")
    ds = data["settings"].get("draftSettings", {})
    dd = data.get("draftDetail", {})
    names = {t["id"]: team_name(t) for t in data["teams"]}
    abbr = {t["id"]: t.get("abbrev") or "?" for t in data["teams"]}
    mine = api.my_team_id(data)
    picks = dd.get("picks", [])
    size = data["settings"].get("size", 0) or len(names)
    order = [p["teamId"] for p in picks[:size]] if picks else ds.get("pickOrder", [])
    # ESPN marks an unmade pick with playerId -1. D/STs have negative ids too
    # (-16001 and down), so "made" cannot mean "positive" (2026-09-07: that
    # filter hid every round-11 D/ST pick and reported 195/208).
    made = [p for p in picks if p.get("playerId") not in (None, 0, -1)]
    out: dict[str, Any] = {
        "date": local(ds.get("date")), "type": ds.get("type"), "clock": ds.get("timePerSelection"),
        "order_type": ds.get("orderType"),
        "status": "DONE" if dd.get("drafted") else ("IN PROGRESS" if dd.get("inProgress") else "not started"),
        "picks_made": len(made), "picks_total": len(picks),
        "order": [{"slot": i, "team_id": tid, "team": names.get(tid), "mine": tid == mine}
                  for i, tid in enumerate(order, 1)],
        "my_slot": next((i for i, tid in enumerate(order, 1) if tid == mine), None),
    }
    show_picks = args.picks or args.mine or args.team or bool(made)
    if show_picks and made:
        pnames = api.names_for([p["playerId"] for p in made])
        idx = {p["id"]: p for p in api.players_index()}
        rows = []
        for p in made:
            meta = idx.get(p["playerId"], {})
            tid = int(p.get("teamId") or 0)
            rows.append({"round": p.get("roundId"), "pick": p.get("roundPickNumber"),
                         "overall": p.get("overallPickNumber"), "team_id": tid,
                         "abbrev": abbr.get(tid), "team": names.get(tid),
                         "player": pnames.get(p["playerId"], str(p["playerId"])),
                         "pos": meta.get("pos") or ("D/ST" if p["playerId"] < 0 else "?"),
                         "nfl": api.pro(meta.get("team"))["abbrev"] if meta else "",
                         "auto": bool(p.get("autoDraftTypeId")), "keeper": p.get("keeper")})
        if args.mine:
            rows = [r for r in rows if r["team_id"] == mine]
        elif args.team:
            t = api.resolve_team(data, args.team)
            rows = [r for r in rows if r["team_id"] == t["id"]]
        out["picks"] = rows

    def render(out):
        print(f"{data['settings']['name']} -- draft\n")
        print(f"  date     {out['date'].strftime('%A %B %-d, %Y %-I:%M %p %Z') if out['date'] else 'NOT SCHEDULED'}")
        print(f"  type     {out['type']}, {out['clock']}s per pick, order {out['order_type']}")
        print(f"  status   {out['status']} ({out['picks_made']}/{out['picks_total']} picks made)")
        print("\n  order:")
        for o in out["order"]:
            print(f"    {o['slot']:>2}  {o['team']}{'  <- LMAO' if o['mine'] else ''}")
        if out["order_type"] == "DRAFT_START" and out["status"] == "not started":
            print("\n  DRAFT_START order: ESPN randomizes when the room opens, so the list above "
                  "is the placeholder, not the slot.")
        if out.get("picks"):
            print("\n  picks:")
            for r in out["picks"]:
                mark = " <-" if r["team_id"] == mine else ""
                auto = " (auto)" if r["auto"] else ""
                print(f"    {r['round']:>2}.{r['pick']:<2} #{r['overall']:<3} {r['abbrev']:<5} "
                      f"{r['player']:<24} {r['pos']:<4} {r['nfl']}{auto}{mark}")
    emit(args, out, render)


def cmd_schedule(api: Espn, args: argparse.Namespace) -> None:
    data = api.league("mTeam", "mMatchup", "mSettings")
    t = api.resolve_team(data, args.team)
    names = {x["id"]: team_name(x) for x in data["teams"]}
    cur = api.current_week(data)
    reg = data["settings"]["scheduleSettings"].get("matchupPeriodCount", 14)
    rows = []
    for m in sorted(data.get("schedule", []), key=lambda m: (m.get("matchupPeriodId", 0), m.get("id", 0))):
        home, away = m.get("home"), m.get("away")
        sides = [s for s in (home, away) if s]
        if not any(s["teamId"] == t["id"] for s in sides):
            continue
        wk = m.get("matchupPeriodId")
        if len(sides) == 1:
            rows.append({"week": wk, "opp": "idle", "result": "", "score": "", "playoff": m.get("playoffTierType")})
            continue
        me = home if home["teamId"] == t["id"] else away
        opp = away if me is home else home
        res = ""
        if m.get("winner") == "HOME":
            res = "W" if me is home else "L"
        elif m.get("winner") == "AWAY":
            res = "W" if me is away else "L"
        elif m.get("winner") == "TIE":
            res = "T"
        score = f"{pts(me.get('totalPoints'))} - {pts(opp.get('totalPoints'))}" if res else ""
        rows.append({"week": wk, "opp": names.get(opp["teamId"], "?"), "home": me is home,
                     "result": res, "score": score, "playoff": m.get("playoffTierType")})

    def render(rows):
        print(f"{team_name(t)} -- {api.season} schedule\n")
        for r in rows:
            tag = ""
            if r["week"] == cur:
                tag = "  <- this week"
            elif r["week"] and r["week"] > reg and r["playoff"] not in (None, "NONE"):
                tag = f"  [{r['playoff'].lower()}]"
            vs = "" if r["opp"] == "idle" else ("vs " if r.get("home") else "at ")
            print(f"  week {r['week']:>2}  {vs}{r['opp']:<26} {r['result']:<2} {r['score']}{tag}")
        print(f"\n  regular season {reg} weeks, playoffs after. `ff schedule` shows every team's idle week.")
    emit(args, rows, render)


def cmd_settings(api: Espn, args: argparse.Namespace) -> None:
    data = api.league("mSettings")
    s = data["settings"]
    sc, rs, aq, ss, ts, ds = (s["scoringSettings"], s["rosterSettings"], s["acquisitionSettings"],
                              s["scheduleSettings"], s.get("tradeSettings", {}), s.get("draftSettings", {}))
    scoring = []
    for it in sorted(sc.get("scoringItems", []), key=lambda x: x["statId"]):
        over = {POS.get(int(k), k): v for k, v in (it.get("pointsOverrides") or {}).items()}
        scoring.append({"stat_id": it["statId"], "stat": stat_name(it["statId"]),
                        "points": it["points"], "overrides": over})
    slots = {SLOT.get(int(k), f"slot {k}"): v for k, v in rs["lineupSlotCounts"].items() if v}
    limits = {POS.get(int(k), f"pos {k}"): v for k, v in rs.get("positionLimits", {}).items()
              if int(k) in POS and v not in (-1, None)}
    out = {
        "name": s["name"], "size": s["size"], "public": s.get("isPublic"),
        "scoring_type": sc.get("scoringType"), "scoring": scoring,
        "lineup": slots, "position_max": limits, "lock": rs.get("lineupLocktimeType"),
        "waivers": {"type": aq.get("acquisitionType"), "faab": aq.get("isUsingAcquisitionBudget"),
                    "hours": aq.get("waiverHours"), "order_resets": aq.get("waiverOrderReset"),
                    "process_days": aq.get("waiverProcessDays"), "process_hour": aq.get("waiverProcessHour"),
                    "acquisition_limit": aq.get("acquisitionLimit")},
        "schedule": {"regular_weeks": ss.get("matchupPeriodCount"), "playoff_teams": ss.get("playoffTeamCount"),
                     "seeding": ss.get("playoffSeedingRule"), "reseed": ss.get("playoffReseed"),
                     "playoff_round_weeks": ss.get("playoffMatchupPeriodLength")},
        "trades": {"deadline": local(ts.get("deadlineDate")), "veto_votes": ts.get("vetoVotesRequired"),
                   "review_hours": ts.get("revisionHours"), "max": ts.get("max")},
        "draft": {"date": local(ds.get("date")), "type": ds.get("type"), "clock": ds.get("timePerSelection"),
                  "order": ds.get("orderType"), "keepers": ds.get("keeperCount")},
    }

    def render(o):
        print(f"{o['name']} -- {o['size']} teams, {o['scoring_type']}\n")
        print("  lineup     " + ", ".join(f"{k} x{v}" for k, v in o["lineup"].items()))
        print("  max        " + ", ".join(f"{k} {v}" for k, v in o["position_max"].items()))
        print(f"  locks      {o['lock']}")
        w = o["waivers"]
        print(f"  waivers    {w['type']}, FAAB={w['faab']}, {w['hours']}h period, order resets={w['order_resets']}, "
              f"runs {w['process_hour']}:00 on {', '.join(d[:3].title() for d in (w['process_days'] or []))}")
        sch = o["schedule"]
        print(f"  season     {sch['regular_weeks']} regular weeks; {sch['playoff_teams']} playoff teams, "
              f"{sch['playoff_round_weeks']} week/round, seeding {sch['seeding']}, reseed={sch['reseed']}")
        tr = o["trades"]
        print(f"  trades     deadline {tr['deadline'].strftime('%b %-d %Y') if tr['deadline'] else '-'}, "
              f"{tr['veto_votes']} votes to veto, {tr['review_hours']}h review")
        d = o["draft"]
        print(f"  draft      {d['type']} {d['clock']}s, order {d['order']}, keepers {d['keepers']}, "
              f"{d['date'].strftime('%b %-d %Y %-I:%M %p') if d['date'] else 'unscheduled'}")
        print("\n  scoring:")
        for it in o["scoring"]:
            points, over = it["points"], dict(it["overrides"])
            if points == 0 and len(over) == 1:
                points = next(iter(over.values()))
                over = {}
            tail = ("  [" + ", ".join(f"{k}: {v:+g}" for k, v in over.items()) + "]") if over else ""
            print(f"    {points:>+6g}  {it['stat']}{tail}")
    emit(args, out, render)


def nfl_events(api: Espn, week: int) -> list[dict]:
    d = api.public("site/v2/sports/football/nfl/scoreboard", seasontype=2, week=week, dates=api.season)
    out = []
    for e in d.get("events", []):
        comp = (e.get("competitions") or [{}])[0]
        home = away = None
        for c in comp.get("competitors", []):
            side = {"abbrev": (c.get("team") or {}).get("abbreviation"), "id": (c.get("team") or {}).get("id"),
                    "score": c.get("score"), "winner": c.get("winner"),
                    "record": next((r.get("summary") for r in c.get("records", []) if r.get("type") == "total"), None)}
            if c.get("homeAway") == "home":
                home = side
            else:
                away = side
        odds = (comp.get("odds") or [{}])[0]
        ou, spread = odds.get("overUnder"), odds.get("spread")
        implied_home = implied_away = None
        if ou is not None and spread is not None:
            implied_home = round((ou - spread) / 2, 1)   # spread is from the home side: negative = home favored
            implied_away = round((ou + spread) / 2, 1)
        w = e.get("weather") or {}
        venue = comp.get("venue") or {}
        st = (e.get("status") or {}).get("type") or {}
        out.append({"id": e.get("id"), "name": e.get("shortName"), "kickoff": local_iso(e.get("date")),
                    "home": home, "away": away, "state": st.get("state"), "status": st.get("shortDetail"),
                    "period": (e.get("status") or {}).get("period"),
                    "clock": (e.get("status") or {}).get("displayClock"),
                    "ou": ou, "spread": spread, "line": odds.get("details"),
                    "implied_home": implied_home, "implied_away": implied_away,
                    "indoor": venue.get("indoor"), "venue": venue.get("fullName"),
                    "weather": w.get("displayValue"), "temp": w.get("temperature"),
                    "tv": (comp.get("broadcast") or ""), })
    out.sort(key=lambda g: g["kickoff"] or datetime.max.replace(tzinfo=TZ))
    return out


def games_remaining(api: Espn, week: int) -> dict[str, float]:
    """Pro team -> share of its game still to play, for teams playing right now.

    Empty when nothing is in progress, which is every call outside a game
    window, so the banked-actual path stays the normal one."""
    out = {}
    try:
        games = nfl_events(api, week)
    except Exception:
        # The public scoreboard is a separate host from the league API. If it
        # is down, every game reads as not-in-progress, which is the old
        # banked behaviour rather than a crash. `in_progress` in the JSON is
        # what tells a reader which of the two happened.
        return out
    for g in games:
        left = clock_remaining(g["state"], g.get("period"), g.get("clock"))
        if left <= 0:
            continue
        for side in (g["home"], g["away"]):
            if side and side.get("abbrev"):
                out[side["abbrev"]] = left
    return out


# Weight on the market in a lineup mean (rule inventory R95, 2026-10-15). On
# 842 rostered player-weeks of 2026 the error fell as the market's weight
# rose, from 5.885 (ESPN alone) to 5.777 (even) to 5.721 (market alone), and
# leaving out each week in turn chose 1.0 every time; 1.0 against 0.5 was
# -0.055 (95% CI -0.106 to -0.005). One season of five weeks, one book: the
# weight goes halfway from the even blend to that optimum.
MARKET_WEIGHT = 0.75


def blend(espn: float, market: float) -> float:
    return round(MARKET_WEIGHT * market + (1 - MARKET_WEIGHT) * espn, 1)


def attach_market(api: Espn, week: int, rows: list[dict]) -> int:
    """Blend ESPN's projection with the betting market's for every unlocked
    row the books have a line on: `market` is the prop-implied points
    (ffmodel.market, cached 30 minutes), `mean` the MARKET_WEIGHT blend the variance
    rule uses (value.row_mean). Rows without a line keep ESPN's number alone.
    ESPN_NO_MARKET=1 turns it off. Returns how many rows got a market."""
    if os.environ.get("ESPN_NO_MARKET") == "1":
        return 0
    try:
        from ffmodel.market import week_cached  # noqa: PLC0415 -- the props pull is slow; only lineup reads need it

        mk = week_cached(api.season, week)
    except Exception:  # noqa: BLE001 - a missing model or feed falls back to ESPN alone
        return 0
    n = 0
    for r in rows:
        m = mk.get(str(r.get("id")))
        if not m or r.get("actual") is not None:
            continue
        r["market"] = m["market"]
        r["mean"] = blend(float(r["proj"]), m["market"]) if r.get("proj") is not None else m["market"]
        n += 1
    if mk:
        attach_standin(api, week, rows)
    return n


# Positions where Sleeper's full-PPR number is on this league's scale (the
# forecast's unit anchors). K and D/ST score differently there, so they keep
# ESPN alone, as every K and D/ST does (the books post no D/ST line).
STANDIN_POS = ("QB", "RB", "WR", "TE")


def attach_standin(api: Espn, week: int, rows: list[dict]) -> int:
    """A row with no betting line takes Sleeper's projection in the market's
    half of the blend. Without it, that row kept ESPN alone while its rival
    was blended, and the two numbers were not comparable: lineup-watch
    started Bo Nix (ESPN 20.8, no line yet) over Jayden Daniels (blend 19.7)
    in week 11 2026, though Sleeper, CBS and the later line all had Daniels
    ahead. Sleeper ties the market out of sample (ffmodel/README.md), so it
    is the measured stand-in; a positional ESPN-to-market ratio is not (QB
    0.98 on the week 11 lines, so it would not have moved Nix). A Sleeper
    zero is a status signal, not a points estimate, and is skipped. Returns
    how many rows took a stand-in."""
    todo = [r for r in rows if r.get("market") is None and r.get("actual") is None
            and r.get("proj") is not None and r.get("pos") in STANDIN_POS]
    if not todo:
        return 0
    table = sleeper_cached(api.season, week)
    if not table:
        return 0
    from forecast import key_for  # noqa: PLC0415 -- forecast imports this module at load

    n = 0
    for r in todo:
        v = table.get(key_for(r.get("name") or "", r["pos"]))
        if v is None or v < 1.0:
            continue
        r["standin"] = round(v, 1)
        r["mean"] = blend(float(r["proj"]), v)
        n += 1
    return n


def sleeper_cached(season: int, week: int, ttl: float = 1800.0) -> dict[str, float]:
    """forecast.sleeper_proj, kept 30 minutes in .cache/ like the market
    pull. Any failure returns {} and the rows keep ESPN alone."""
    import time  # noqa: PLC0415

    path = Path(__file__).resolve().parent.parent / ".cache" / f"sleeper-{season}-w{week:02d}.json"
    try:
        if path.exists() and time.time() - path.stat().st_mtime < ttl:
            return json.loads(path.read_text())
        from forecast import sleeper_proj  # noqa: PLC0415 -- forecast imports this module at load

        out = sleeper_proj(season, week)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(out))
        return out
    except Exception as e:  # noqa: BLE001 - the lineup check must run without the stand-in
        print(f"sleeper stand-in: unavailable ({e})", file=sys.stderr)
        return {}


def attach_injury(api: Espn, week: int, rows: list[dict]) -> int:
    """For every unlocked row on the injury report (ESPN status Q or D, or a
    practice line in the report): `practice` (DNP, LP, FP), `p_play` (the
    measured share of regular contributors with that status and practice who
    played, 2016-2025) and `injury_ratio` (points over projection when they
    did play, against players not on the report). The ratio scales ESPN's
    half of `mean`; the market's half already prices the injury, because the
    books post the line knowing the report. ESPN_NO_MARKET=1 also turns this
    off (tests). Returns how many rows were annotated.

    The practice line is the newest word of three sources, and
    `practice_source` names the one used (injury.pick_practice): the NFL's
    report page ("nfl.com"), nflverse's once-a-day copy of it when the page
    cannot be read ("nflverse"), and a news line about today's practice
    while the club's report has not changed since ("news").

    Each input must be for the coming game (2026-12-14). A line of the
    report page counts only when its matchup is the row's `game`
    (injury.same_game). A tag that is the last game's (carried_tag) is not a
    status of the coming game, and ffmodel.carry reads it from the line that
    the player had on that game's final report. The line is the page's while
    the page still holds the last report, and nflverse's copy after that.
    With no line for that game, the tag keeps its reading.

    - An OUT or D tag on a player who missed the last game: the row becomes
      a questionable one (`status` "Q", with ESPN's word in `tag`), and
      `p_play` is the measured chance that such a player plays the next
      game (`before`).
    - A Q tag on a player who played the last game with a Questionable line
      on its report, while no practice line of the coming game exists:
      `p_play` is the measured chance for such a player (`played`). With no
      such line the tag came after the game, and ffmodel.injury's cell
      reads it as before.

    `carry` names the line and the cell, and the block's one `ratio` scales
    ESPN's half of `mean`. Any other tagged player who missed the last game
    reads ffmodel.carry's `final` cell where one has the rows, with the
    ratio of ffmodel.injury's cell.

    Known limit: a row whose tag is the last game's is priced as a
    questionable one, so its cover counts only from players who kick off no
    earlier (the inactives), though for many the news comes with the final
    report."""
    if os.environ.get("ESPN_NO_MARKET") == "1":
        return 0
    try:
        from ffmodel import carry, injury  # noqa: PLC0415 -- the report pull is slow; only lineup reads need it

        table = injury.load()
        ctable = carry.load()
        practice = injury.current_cached(api.season, week)
    except Exception:  # noqa: BLE001 - a missing table or report leaves the rows as they were
        return 0
    report: dict = {}
    news: dict[str, tuple[str, str, str]] = {}
    try:
        report = injury.official_cached(api.season, week)
        news = news_practice_overlay(api, week, rows)
    except Exception as e:  # noqa: BLE001 - the same-day sources are an addition; the check runs without them
        warn(f"(same-day practice sources unavailable: {e})")
    wall = datetime.now(TZ)
    today, yesterday = wall.date().isoformat(), (wall.date() - timedelta(days=1)).isoformat()
    fresh = bool(report) and wall.timestamp() - float(report.get("at") or 0) < 86400
    lines = (report.get("rows") or {}) if fresh else {}
    changed = report.get("changed") or {}
    t = now()
    last_lines: dict[int, dict[str, dict]] = {}   # week -> nflverse's lines of that report, read when a row needs them
    n = 0
    for r in rows:
        r.pop("carry", None)
        if r.get("tag"):
            # A second pass over a row reads ESPN's word again.
            r["status"] = r.pop("tag")
        if r.get("actual") is not None or r.get("pos") == "D/ST":
            continue
        pid = str(r.get("id"))
        last = r.get("last") or {}
        line = injury.official_line(lines, r.get("name"), r.get("pos")) if lines else None
        old_line = None
        if line and not injury.same_game(line.get("game"), r.get("game")):
            # The page holds the last report until the clubs file the new one.
            old_line = line if injury.same_game(line.get("game"), last.get("game")) else None
            line = None
        if line and line.get("practice"):
            # The page is read live, so only a line about today's practice can be newer.
            pr, src = injury.pick_practice(line["practice"], changed.get(line.get("game") or ""), news.get(pid), today)
            src = "nfl.com" if src == "report" else src
        else:
            # nflverse is built once a day from the day before, so a line about yesterday ties it.
            pr, src = injury.pick_practice(practice.get(pid), None, news.get(pid), yesterday)
            src = "nflverse" if src == "report" else src
        if not injury.ESPN_STATUS.get((r.get("status") or "").upper()) and pr is None:
            continue                            # not on the report: no cell reads this row
        missed = missed_last(api, r)
        kind = carried_tag(r, t, missed)
        cell = None
        if kind == "missed" or (kind == "played" and pr is None):
            if old_line is None:
                wk = int(last["week"])
                if wk not in last_lines:
                    last_lines[wk] = injury.report_lines_cached(api.season, wk)
                old_line = last_lines[wk].get(pid)
            if old_line:
                read = carry.lookup_before if kind == "missed" else carry.lookup_played
                cell = read(ctable, r.get("pos") or "", old_line.get("status"), old_line.get("practice"))
            if cell and old_line:
                if kind == "missed":
                    r["tag"], r["status"] = r["status"], "Q"
                r["carry"] = {"kind": kind, "week": last.get("week"), "status": old_line.get("status"),
                              "practice": old_line.get("practice"), "cell": cell["cell"], "n": cell["n"]}
        if not cell:
            cell = injury.lookup(table, r.get("pos") or "", r.get("status"), pr)
            own = carry.lookup_final(ctable, r.get("pos") or "", r.get("status"), pr) if missed else None
            if own:
                cell = {**(cell or {}), **own}      # the chance from the players who missed a game, the ratio as it was
        if not cell:
            continue
        r["practice"] = pr
        r["practice_source"] = src if pr else None
        r["p_play"] = cell["p_play"]
        ratio = cell.get("ratio")
        if ratio is None and r.get("proj") is not None and float(r["proj"]) <= 0:
            # A thin cell (RB, Q, DNP) carries no ratio; without one the zeroed
            # week survived as the playing half (Walker, week 11 2026).
            ratio = Q_PLAYED_RATIO
        if ratio is not None and r.get("proj") is not None and ESPN_STATUS_Q.get(r.get("status") or "") == "Q":
            r["injury_ratio"] = ratio
            espn = playing_proj(r, week) * ratio
            half = r["market"] if r.get("market") is not None else r.get("standin")
            r["mean"] = blend(espn, half) if half is not None else round(espn, 1)
        n += 1
    return n


def week_open_ms(api: Espn, week: int) -> int:
    """Epoch ms of the Tuesday 00:00 Central that opens the NFL week `week`
    (league_log.week_starts). Until 2026-12-14 the news window opened on the
    last Tuesday before the clock, so a Monday read of the coming week
    counted the practice lines of the week that was ending. That Tuesday is
    the fallback when the schedule does not hold the week."""
    from espncli.league_log import week_starts  # noqa: PLC0415

    starts = week_starts(api)
    if 1 <= week <= len(starts):
        return int(starts[week - 1])
    t = datetime.now(TZ)
    tuesday = (t - timedelta(days=(t.weekday() - 1) % 7)).replace(hour=0, minute=0, second=0, microsecond=0)
    return int(tuesday.timestamp() * 1000)


NEWS_PRACTICE_TTL = 900.0   # seconds; lineup-watch runs every 15 minutes
NEWS_PRACTICE_BUDGET = 25.0   # seconds of news reads in one check; the rest keep their last read


def news_practice_overlay(api: Espn, week: int, rows: list[dict]) -> dict[str, tuple[str, str, str]]:
    """ESPN id -> (code, practice day, published) read from the news feed
    (injury.news_practice), for unlocked Q and D rows only. The beat line
    often posts before the club files its report, so it can be the newest
    word on the day itself; injury.pick_practice() says when it is.
    Items count from the Tuesday that opens the NFL week `week`
    (week_open_ms). Each player's read
    is kept NEWS_PRACTICE_TTL in .cache/news-practice-<season>-wNN.json, and
    when the feed is slow, a check stops reading after NEWS_PRACTICE_BUDGET
    and uses the reads it has."""
    import time  # noqa: PLC0415

    from ffmodel import injury  # noqa: PLC0415

    path = Path(__file__).resolve().parent.parent / ".cache" / f"news-practice-{api.season}-w{week:02d}.json"
    try:
        cache = json.loads(path.read_text()) if path.exists() else {}
    except ValueError:
        cache = {}
    since_ms = week_open_ms(api, week)
    out: dict[str, tuple[str, str, str]] = {}
    dirty = False
    started = time.monotonic()
    for r in rows:
        if (r.get("actual") is not None or r.get("locked") or r.get("pos") == "D/ST"
                or (r.get("status") or "").upper() not in {"Q", "D", "QUESTIONABLE", "DOUBTFUL"}):
            continue
        pid = str(r.get("id"))
        hit = cache.get(pid)
        stale = not hit or "day" not in hit or time.time() - float(hit.get("at") or 0) > NEWS_PRACTICE_TTL
        if stale and time.monotonic() - started < NEWS_PRACTICE_BUDGET:
            items = player_news(api, int(pid), 10, timeout=10)
            last = injury.name_key(r.get("name")).split(" ")[-1]
            got = injury.news_practice(items, since_ms, last_name=last) if items else None
            if items or not hit:
                hit = {"at": time.time(), "code": got[0] if got else None, "day": got[1] if got else None,
                       "published": got[2] if got else None}
                cache[pid] = hit
                dirty = True
        if hit and hit.get("code") and hit.get("day"):
            out[pid] = (hit["code"], hit["day"], hit.get("published") or "")
    if dirty:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(cache))
            tmp.replace(path)
        except OSError:
            pass
    return out


ESPN_STATUS_Q = {"Q": "Q", "QUESTIONABLE": "Q"}
# Points over projection for a questionable player who played, all positions
# and practice lines pooled (ffmodel/injury.py, nflverse 2016-2025).
Q_PLAYED_RATIO = 0.91


def playing_proj(r: dict, week: int) -> float:
    """Points for a questionable player if he plays. ESPN's weekly number,
    except when ESPN projects 0.0 for the week while his rest-of-season
    projection is still alive: then his ros_rate. ESPN zeroes a questionable
    starter's week before the team decides (Kenneth Walker III, week 11 2026:
    DNP Wednesday, 0.0 for the week, 164.2 for the rest of the season), and
    with no prop line the mixture then read his playing half as 0 points, so
    the watcher benched him for a 3.7-point cover. p_play already prices the
    chance that he sits; the zero counted it twice."""
    proj = float(r.get("proj") or 0.0)
    if proj > 0 or not r.get("season_proj"):
        return proj
    bye = int(r.get("bye") or 0)
    games = max(0, week - 1 - (1 if 0 < bye < week else 0))
    return ros_rate(week, None, r.get("season_proj"), r.get("season_actual"), games=games)


def local_iso(s: str | None) -> datetime | None:
    if not s:
        return None
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(TZ)


def cmd_nfl(api: Espn, args: argparse.Namespace) -> None:
    week = week_for(api, args)
    games = nfl_events(api, week)

    def render(games):
        print(f"NFL week {week} -- kickoffs in Central time\n")
        for g in games:
            a, h = g["away"] or {}, g["home"] or {}
            score = ""
            if g["state"] in ("in", "post"):
                score = f"{a.get('abbrev')} {a.get('score')} - {h.get('abbrev')} {h.get('score')}  {g['status']}"
            line = f"{g['line'] or '-':<9} O/U {pts(g['ou']):>5}"
            imp = f"imp {a.get('abbrev')} {pts(g['implied_away'])} / {h.get('abbrev')} {pts(g['implied_home'])}" if g["ou"] is not None else ""
            wx = "dome" if g["indoor"] else (f"{g['temp']}°F {g['weather']}" if g["weather"] else "")
            print(f"  {when(g['kickoff']):<11} {g['name']:<11} {line}  {imp:<24} {wx:<22} {g['tv']:<6} {score}")
        print("\n  imp = implied team total from the spread and total (DraftKings via ESPN). "
              "D/ST: stream against low implied totals. K: favor high own-team totals and domes.")
    emit(args, games, render)


def injury_rows(api: Espn) -> list[dict]:
    d = api.injuries()
    rows = []
    for t in d.get("injuries", []):
        try:
            tid = int(t.get("id"))
        except (TypeError, ValueError):
            tid = None
        for i in t.get("injuries", []):
            a = i.get("athlete") or {}
            det = i.get("details") or {}
            rows.append({"team_id": tid, "team": api.pro(tid)["abbrev"] if tid else t.get("displayName"),
                         "player": a.get("displayName"), "pos": (a.get("position") or {}).get("abbreviation"),
                         "status": i.get("status"), "type": det.get("type"),
                         "fantasy_status": (det.get("fantasyStatus") or {}).get("abbreviation"),
                         "return": det.get("returnDate"), "date": (i.get("date") or "")[:10],
                         "comment": i.get("shortComment")})
    return rows


def cmd_injuries(api: Espn, args: argparse.Namespace) -> None:
    rows = injury_rows(api)
    scope = "all"
    if args.team:
        rows = [r for r in rows if (r["team"] or "").upper() == args.team.upper()]
        scope = args.team.upper()
    elif not args.all:
        data = api.league("mTeam", "mRoster")
        t = api.resolve_team(data, args.mine_team)
        mine = {norm((e.get("playerPoolEntry") or {}).get("player", {}).get("fullName", ""))
                for e in api.roster_entries(data, t["id"])}
        rows = [r for r in rows if norm(r["player"] or "") in mine]
        scope = team_name(t)
    if args.pos:
        rows = [r for r in rows if (r["pos"] or "").upper() == args.pos.upper()]
    elif args.all or args.team:
        rows = [r for r in rows if (r["pos"] or "") in ("QB", "RB", "WR", "TE", "K", "PK")]
    if args.all or args.team:
        # "Active" rows are cleared players with a dated note; only a roster
        # scope wants them (it is worth knowing your RB was listed at all).
        rows = [r for r in rows if (r["status"] or "").lower() != "active"]
    rows.sort(key=lambda r: (r["team"] or "", r["status"] or "", r["player"] or ""))

    def render(rows):
        print(f"NFL injury report -- {scope}\n")
        if not rows:
            print("  (no injuries listed)")
        for r in rows:
            print(f"  {r['team']:<4} {r['player']:<24} {r['pos'] or '':<3} {r['status'] or '':<13} "
                  f"{r['type'] or '':<12} {r['date']}")
            if args.long and r["comment"]:
                print(f"       {r['comment']}")
    emit(args, rows, render)


def cmd_stream(api: Espn, args: argparse.Namespace) -> None:
    week = week_for(api, args)
    pos = "DST" if args.pos.upper() in ("DST", "D/ST") else "K"
    rows = pool_rows(api, week, pos, 40, ["FREEAGENT", "WAIVERS"])
    games = nfl_events(api, week)
    by_pair = {}
    for g in games:
        a, h = (g["away"] or {}).get("abbrev"), (g["home"] or {}).get("abbrev")
        if a and h:
            by_pair[frozenset((a.upper(), h.upper()))] = g
    unmatched = []
    for r in rows:
        r["ou"] = r["implied_own"] = r["implied_opp"] = None
        r["weather"] = ""
        if r["opp"] == "BYE":
            continue
        opp = r["opp"].lstrip("@").upper()
        g = by_pair.get(frozenset((r["team"].upper(), opp)))
        if not g:
            unmatched.append(f"{r['team']} vs {opp}")
            continue
        home = (g["home"] or {}).get("abbrev", "").upper() == r["team"].upper()
        r["ou"] = g["ou"]
        r["implied_own"] = g["implied_home"] if home else g["implied_away"]
        r["implied_opp"] = g["implied_away"] if home else g["implied_home"]
        r["weather"] = "dome" if g["indoor"] else (f"{g['temp']}°F {g['weather']}" if g["weather"] else "")
        r["kickoff"] = g["kickoff"]
    rows = [r for r in rows if r["opp"] != "BYE"]
    rows.sort(key=lambda r: -(r["proj"] or 0))
    rows = rows[: args.n]
    if unmatched:
        warn(f"(no odds matched for: {', '.join(unmatched)})")

    def render(rows):
        label = "D/ST" if pos == "DST" else "K"
        print(f"Streamable {label} -- week {week}, free agents and waivers, by ESPN projection\n")
        for r in rows:
            r["proj_s"] = pts(r["proj"]); r["own_s"] = pts(r["owned"])
            r["ou_s"] = pts(r["ou"]); r["own_imp"] = pts(r["implied_own"]); r["opp_imp"] = pts(r["implied_opp"])
            r["kick"] = when(r.get("kickoff"))
        key_col = ("OPP IMP", "opp_imp", 7, "r") if pos == "DST" else ("OWN IMP", "own_imp", 7, "r")
        table(rows, [("PLAYER", "name", 22, "l"), ("TEAM", "team", 4, "l"), ("OPP", "opp", 5, "l"),
                     ("KICKOFF", "kick", 11, "l"), ("PROJ", "proj_s", 5, "r"), ("O/U", "ou_s", 5, "r"),
                     key_col, ("WEATHER", "weather", 20, "l"), ("%OWN", "own_s", 5, "r"), ("AV", "avail", 3, "l")])
        if pos == "DST":
            print("\n  OPP IMP = the offense they face, implied points. Lower is the streaming target; "
                  "the playbook says avoid high-total games regardless of reputation.")
        else:
            print("\n  OWN IMP = the kicker's own offense, implied points. Higher plus a dome or good "
                  "weather is the target.")
    emit(args, rows, render)


def cmd_chat(api: Espn, args: argparse.Namespace) -> None:
    threads = chat.fetch(api)
    if args.unanswered:
        threads = chat.unanswered(threads)
    if args.json:
        print(json.dumps(threads, indent=2))
        return
    if not threads:
        print("No chat threads." if not args.unanswered else "Nothing waiting on a reply.")
        return
    for t in threads:
        who = ", ".join(t["with"]) or "league"
        print(f"\n{t['type']} with {who}  [{t['id']}]")
        for m in t["messages"][-args.n:]:
            print(f"  {m['at']}  {m['who']:<24} {m['content']}")
    if args.unanswered:
        print("\nThey spoke last in every thread above. Reply with:"
              "\n  espn-tx chat <topic id> \"your message\"")


def cmd_corrections(api: Espn, args: argparse.Namespace) -> None:
    """ESPN's stat corrections in league points (corrections.py). The default
    span is the current week and the two before it, because a correction can
    arrive more than a week after its game."""
    if args.week:
        weeks = [int(args.week)]
    else:
        cur = api.current_week(api.league("mStatus"))
        weeks = list(range(max(1, cur - corrections.LOOKBACK), cur + 1))
    rep = corrections.report(api, weeks, new_only=args.new)
    emit(args, rep, corrections.render)
    if args.new:
        n = corrections.record(api.season, corrections.rows_of(rep))
        if n and not getattr(args, "json", False):
            print(f"  recorded {n} in {corrections.log_path(api.season).name}; `--new` does not show them again.")


def cmd_raw(api: Espn, args: argparse.Namespace) -> None:
    if args.url:
        headers = api._auth() if "lm-api-reads.fantasy.espn.com" in args.url else None  # noqa: SLF001 -- same package, debugging escape hatch
        if args.filter:
            headers = dict(headers or {}, **{"X-Fantasy-Filter": args.filter})
        data = api._get(args.url, headers)  # noqa: SLF001
    else:
        views = tuple(v for v in args.views.split(",") if v)
        filt = json.loads(args.filter) if args.filter else None
        data = api.league(*views, period=args.period, filt=filt, path=args.path)
    out = json.dumps(data, indent=2)
    if getattr(args, "json", False):
        print(out)   # --json means a machine reads it: never truncate into invalid JSON
        return
    if args.limit and len(out) > args.limit:
        print(out[: args.limit])
        warn(f"\n[espn raw: truncated at {args.limit} of {len(out)} chars, so this is not valid JSON. "
             "Pass --limit 0 for all of it.]")
    else:
        print(out)


# ---- entry ---------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="machine-readable output")
    common.add_argument("--fresh", action="store_true", help="bypass the day-old caches")
    common.add_argument("--no-pending", action="store_true",
                        help="skip the pending-transactions banner")
    wk = argparse.ArgumentParser(add_help=False)
    wk.add_argument("--week", type=int, help="scoring period (default: the current one)")
    team = argparse.ArgumentParser(add_help=False)
    team.add_argument("--team", help="team id, abbrev, or name fragment (default: Chaos Legion)")

    ap = argparse.ArgumentParser(prog="espn", description=(__doc__ or "").split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("teams", parents=[common], help="every team: record, owner initials, waiver priority, moves")
    sub.add_parser("team", parents=[common, wk, team], help="a team's roster with weekly projections")
    sub.add_parser("matchup", parents=[common, wk, team], help="this week's matchup, projected margin, variance rule")
    sub.add_parser("scoreboard", parents=[common, wk], help="every matchup this week")
    sub.add_parser("check", parents=[common, wk, team], help="pre-kickoff lineup checklist (inactive, bye, empty, locks)")
    p = sub.add_parser("fa", parents=[common, wk], help="free agents and waivers with projections and ownership")
    p.add_argument("--pos", default="ALL", help="QB RB WR TE K DST FLEX ALL (default ALL)")
    p.add_argument("--sort", default="proj", choices=["proj", "season", "owned", "trend", "points"])
    p.add_argument("-n", type=int, default=25, help="rows to show")
    p.add_argument("--waivers", action="store_true", help="only players still on waivers")
    p = sub.add_parser("player", parents=[common, wk], help="a player's card: status, ownership, projections, log, news")
    p.add_argument("name", nargs="+", help="player name (or ESPN id)")
    p.add_argument("--news", type=int, default=3, help="news items to include (0 = none)")
    p.add_argument("--long", action="store_true", help="print full news stories")
    p = sub.add_parser("news", parents=[common], help="a player's news feed")
    p.add_argument("name", nargs="+")
    p.add_argument("-n", type=int, default=5)
    p.add_argument("--long", action="store_true", help="print full stories")
    p = sub.add_parser("activity", parents=[common], help="league adds, drops, waivers, trades")
    p.add_argument("-n", type=int, default=25)
    p.add_argument("--pending", action="store_true", help="pending waiver claims and trades instead")
    p = sub.add_parser("draft", parents=[common, team], help="draft status, order, and picks")
    p.add_argument("--picks", action="store_true", help="list every pick")
    p.add_argument("--mine", action="store_true", help="only Chaos Legion's picks")
    sub.add_parser("schedule", parents=[common, team], help="a team's head-to-head schedule and results")
    sub.add_parser("settings", parents=[common], help="scoring table, lineup, waivers, playoffs, trades")
    sub.add_parser("nfl", parents=[common, wk], help="NFL slate: kickoffs, lines, implied totals, weather")
    p = sub.add_parser("injuries", parents=[common], help="NFL injury report (default: your roster)")
    p.add_argument("--all", action="store_true", help="every fantasy-relevant player in the league")
    p.add_argument("--team", help="one NFL team by abbreviation")
    p.add_argument("--mine-team", help="fantasy team to scope to (default: Chaos Legion)")
    p.add_argument("--pos", help="filter by position")
    p.add_argument("--long", action="store_true", help="include the report comment")
    p = sub.add_parser("stream", parents=[common, wk], help="D/ST or K streamers with implied totals and weather")
    p.add_argument("--pos", default="DST", help="DST (default) or K")
    p.add_argument("-n", type=int, default=12)
    p = sub.add_parser("chat", parents=[common], help="Fantasy Chat: league chat and direct messages")
    p.add_argument("-n", type=int, default=12, help="messages to show per thread")
    p.add_argument("--unanswered", action="store_true",
                   help="only threads where somebody else spoke last")
    p = sub.add_parser("corrections", parents=[common, wk],
                       help="ESPN's stat corrections in league points, and the results they change")
    p.add_argument("--new", action="store_true",
                   help="only corrections that no earlier --new run recorded; records them after the report")
    p = sub.add_parser("raw", parents=[common], help="raw API JSON for building new features")
    p.add_argument("--views", default="mSettings", help="comma-separated ESPN views")
    p.add_argument("--period", type=int, help="scoringPeriodId")
    p.add_argument("--filter", help="X-Fantasy-Filter JSON")
    p.add_argument("--path", default="", help="path under the league, e.g. /players or /communication/")
    p.add_argument("--url", help="any full URL instead (cookies only sent to lm-api-reads)")
    p.add_argument("--limit", type=int, default=4000, help="chars to print; 0 = all")
    return ap


COMMANDS = {
    "teams": cmd_teams, "team": cmd_team, "matchup": cmd_matchup, "scoreboard": cmd_scoreboard,
    "check": cmd_check, "fa": cmd_fa, "player": cmd_player, "news": cmd_news,
    "activity": cmd_activity, "draft": cmd_draft, "schedule": cmd_schedule, "settings": cmd_settings,
    "nfl": cmd_nfl, "injuries": cmd_injuries, "stream": cmd_stream, "chat": cmd_chat,
    "corrections": cmd_corrections, "raw": cmd_raw,
}


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        api = Espn(fresh=getattr(args, "fresh", False))
        if not getattr(args, "no_pending", False):
            for line in pending_banner(api):
                print(line, file=sys.stderr)
        COMMANDS[args.cmd](api, args)
    except EspnError as e:
        print(f"espn: {e}", file=sys.stderr)
        return 1
    except BrokenPipeError:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
