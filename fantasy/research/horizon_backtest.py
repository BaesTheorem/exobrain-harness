#!/usr/bin/env python3
"""horizon_backtest: is a win probability stated on Tuesday still right on Sunday?

A forecast made days before kickoff must price the lineups that will play,
not the lineups that are set when it is made. `espncli.value.kickoff_view`
does that with two measured rates (espncli.dynamics) and a hazard table
(ffmodel.hazard). This script holds the measurements behind those and the
tests of the result.

    lineups   our league. The positive control: the log replayed to the end
              of each week must give the lineup that played. Then, per hour
              of the week, how far a rival's lineup is from the one that
              plays, and a walk-forward test (each week predicted from the
              weeks before it) of five ways to predict it.
    sleeper   public Sleeper leagues, 2024-2025 (research/sleeper_crawl.py).
              The lineup a team carries into a week against the lineup it
              plays: the same rates at more than 100 times the sample, how
              much of a manager's rate is personal (the weight a manager's
              history gets), and the calibration of five win probabilities
              stated from the carried lineups against who won.
    hazard    the hold-out cells of ffmodel/hazard_table.json

    horizon_backtest.py lineups|sleeper|hazard|all [--raw /tmp/ffvoi]

INVARIANTS
- Read-only against ESPN and Sleeper.
- Only aggregates enter research/out/horizon_backtest.json: no team ids, no
  league ids, no names. Per-team numbers stay in .cache/ (gitignored) and
  the crawl stays in /tmp.
- A rate that predicts a week is measured on other weeks: the weeks before
  it (walk-forward) or the other season.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import statistics as st
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
FANTASY = HERE.parent
sys.path.insert(0, str(FANTASY))
OUT = HERE / "out" / "horizon_backtest.json"
SHOW = (3, 18, 42, 66, 90, 114, 131)      # Tue 3 AM, Tue 6 PM, Wed, Thu, Fri, Sat 6 PM, Sun 11 AM
STRENGTHS = (0.5, 1, 2, 4, 8, 16, 32)     # weight of the league's rate, in team-weeks of holes


def stat(xs: list[float]) -> dict:
    if not xs:
        return {"n": 0}
    m = st.fmean(xs)
    return {"n": len(xs), "bias": round(m, 2), "rmse": round(math.sqrt(st.fmean(x * x for x in xs)), 2),
            "se": round(st.pstdev(xs) / math.sqrt(len(xs)), 2)}


def save(section: str, payload: dict) -> None:
    try:
        out = json.loads(OUT.read_text())
    except (OSError, ValueError):
        out = {}
    out[section] = payload
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(out, indent=1) + "\n")


def fit2(rows: list[tuple[float, float, float]]) -> tuple[float, float]:
    """(k_hole, k_up): gain on holes and upgrades, least squares, no
    intercept, each in [0, 1]. `rows` are (H, U, gain)."""
    hh = sum(h * h for h, _, _ in rows)
    uu = sum(u * u for _, u, _ in rows)
    hu = sum(h * u for h, u, _ in rows)
    hg = sum(h * g for h, _, g in rows)
    ug = sum(u * g for _, u, g in rows)
    det = hh * uu - hu * hu
    if det <= 1e-6:
        tot = sum(h + u for h, u, _ in rows)
        k = sum(g for _, _, g in rows) / tot if tot else 0.0
        return min(1.0, max(0.0, k)), min(1.0, max(0.0, k))
    return min(1.0, max(0.0, (hg * uu - ug * hu) / det)), min(1.0, max(0.0, (ug * hh - hg * hu) / det))


def own_rate(past: list[tuple[float, float, float]], k_hole: float, k_up: float, h_bar: float, strength: float) -> float:
    """A manager's own hole rate from past (H, U, gain) rows, pulled
    toward the league's by `strength` team-weeks of average holes."""
    got = sum(g - k_up * u for _, u, g in past)
    had = sum(h for h, _, _ in past)
    return min(0.995, max(0.0, (got + strength * k_hole * h_bar) / (had + strength * h_bar)))


def idle_record(trials: dict) -> dict:
    """What the weeks with a hole say about managers: `trials` is manager ->
    [lineup unchanged to kickoff?] in week order, one entry per week in which
    the lineup had a hole at the week's start."""
    seqs = [v for v in trials.values() if v]
    every = [x for v in seqs for x in v]
    after_idle = [b for v in seqs for a, b in zip(v, v[1:], strict=False) if a]
    after_act = [b for v in seqs for a, b in zip(v, v[1:], strict=False) if not a]
    return {"weeks_with_a_hole": len(every), "lineup_unchanged": sum(every),
            "share": round(sum(every) / len(every), 3) if every else None,
            "managers": len(seqs), "never_idle": sum(1 for v in seqs if not any(v)),
            "idle_two_or_more": sum(1 for v in seqs if sum(v) >= 2),
            "idle_after_an_idle_week": f"{sum(after_idle)} of {len(after_idle)}",
            "idle_after_an_active_week": f"{sum(after_act)} of {len(after_act)}"}


def drift_of(ps: list[tuple[float, float]]) -> dict:
    """The change from the early probability to the one from the lineups
    that played, read from the favorite's side. A forecast that is right
    about what comes has a mean change of zero at every level."""
    fav = [(max(p, 1 - p), q if p >= 0.5 else 1 - q) for p, q in ps]
    bands = {}
    for lo, hi in ((0.5, 0.6), (0.6, 0.7), (0.7, 0.8), (0.8, 0.9), (0.9, 1.01)):
        sel = [q - p for p, q in fav if lo <= p < hi]
        if sel:
            bands[f"{lo:.1f}-{min(hi, 1.0):.1f}"] = {"n": len(sel), "mean_change": round(st.fmean(sel), 3),
                                                    "se": round(st.pstdev(sel) / math.sqrt(len(sel)), 3)}
    strong = [(p, q) for p, q in fav if p >= 0.6]
    return {"mean_change_of_favorite": round(st.fmean(q - p for p, q in fav), 3),
            "mean_absolute_change": round(st.fmean(abs(q - p) for p, q in fav), 3),
            "favorites_of_60_or_more": len(strong),
            "of_those_at_55_or_less_by_kickoff": round(sum(q <= 0.55 for _, q in strong) / len(strong), 3) if strong else None,
            "by_level": bands}


def at_hour(c: float, k_base: float, k_now: float) -> float:
    """A manager with rate `c` at the week's start, at an hour when the
    league's rate fell from k_base to k_now: 1 - (1 - c) ** rho, with rho
    set so that the league's own rate maps to k_now."""
    if not 0 < k_base < 1 or not 0 < k_now < 1:
        return k_now
    return 1 - (1 - c) ** (math.log(1 - k_now) / math.log(1 - k_base))


# ---- our league ------------------------------------------------------------

def lineups() -> dict:
    from espncli import dynamics  # noqa: PLC0415
    from espncli.client import BENCH, IR, Espn  # noqa: PLC0415
    from espncli.value import fix_rate  # noqa: PLC0415

    api = Espn()
    hist = dynamics.history(api)
    rows = dynamics.measure(hist)
    me = hist.get("me")
    # A manager with no game that week (13 teams: one is idle each week) is
    # not in the rates: the kickoff view prices a rival who has a game.
    riv = [r for r in rows if r["team"] != me and r["plays"]]
    idle = [r for r in rows if r["team"] != me and not r["plays"]]
    weeks = sorted({r["week"] for r in riv})
    hours = [h for h in dynamics.HOURS]
    out: dict = {"weeks": f"{weeks[0]}-{weeks[-1]}", "team_weeks": len(rows), "rival_team_weeks": len(riv),
                 "rival_team_weeks_without_a_game": len(idle),
                 "control_final_lineup_reproduced": f"{sum(1 for r in rows if r['ok'])} of {len(rows)}"}
    tab = dynamics.table([dynamics.sums(riv)])
    mixed = dynamics.table([dynamics.sums(riv + idle)])

    def gained(rs: list[dict], h: int) -> float | None:
        had = sum(r["at"][str(h)]["H"] + r["at"][str(h)]["U"] for r in rs)
        return round(sum(r["v_f"] - r["at"][str(h)]["v"] for r in rs) / had, 3) if had else None

    out["idle_weeks"] = {str(h): {"share_gained_with_a_game": gained(riv, h), "share_gained_without": gained(idle, h),
                                  "rates_if_idle_weeks_counted": [mixed["k_hole"][mixed["hours"].index(h)],
                                                                  mixed["k_up"][mixed["hours"].index(h)]]}
                         for h in SHOW}
    by_hour = {}
    for h in SHOW:
        a = [r["at"][str(h)] for r in riv]
        i = tab["hours"].index(h)
        by_hour[str(h)] = {"final_minus_set": round(st.fmean(r["v_f"] - r["at"][str(h)]["v"] for r in riv), 2),
                           "holes_open": round(st.fmean(x["H"] for x in a), 2), "upgrades_open": round(st.fmean(x["U"] for x in a), 2),
                           "k_hole": tab["k_hole"][i], "k_up": tab["k_up"][i],
                           "share_with_3_points_open": round(sum(x["H"] + x["U"] >= 3 for x in a) / len(a), 3)}
    out["by_hour"] = by_hour
    mine = [r for r in rows if r["team"] == me and r["plays"]]
    # The kickoff view prices our side at rate 1. The replay can test that for
    # holes (`with_a_hole`: in our weeks with a hole at an hour, the points
    # gained by kickoff against the points that were open). It cannot test it
    # for upgrades, because it ranks by ESPN's projection and we rank by the
    # blended mean.
    ours: dict[str, dict] = {}
    for h in SHOW:
        holed = [r for r in mine if r["at"][str(h)]["H"] > 0]
        ours[str(h)] = {
            "final_minus_set": round(st.fmean(r["v_f"] - r["at"][str(h)]["v"] for r in mine), 2),
            "open": round(st.fmean(r["at"][str(h)]["H"] + r["at"][str(h)]["U"] for r in mine), 2),
            "with_a_hole": {"weeks": len(holed), "hole_points_open": round(sum(r["at"][str(h)]["H"] for r in holed), 1),
                            "upgrade_points_open": round(sum(r["at"][str(h)]["U"] for r in holed), 1),
                            "gained": round(sum(r["v_f"] - r["at"][str(h)]["v"] for r in holed), 1)}}
    out["ours"] = ours
    out["ours_team_weeks"] = len(mine)
    # Bye holes per team-week, for the rate the lineup model used until now.
    bye: dict[tuple[int, int], tuple[int, int]] = {}
    for w in weeks:
        for tid, cur in hist["weeks"][str(w)].items():
            prev = {r["id"] for r in (hist["weeks"].get(str(w - 1)) or {}).get(tid, []) if r["slotId"] not in (BENCH, IR)}
            holes = [r for r in cur if r["id"] in prev and r.get("opp") == "BYE"]
            bye[(w, int(tid))] = (sum(1 for r in holes if r["slotId"] in (BENCH, IR)), len(holes))
    err: dict[str, dict[int, list[float]]] = {}
    by_team: dict[int, dict[str, dict[int, list[float]]]] = {}
    for w in weeks:
        train = [r for r in riv if r["week"] < w]
        if len({r["week"] for r in train}) < 3:
            continue
        tw = dynamics.table([dynamics.sums(train)])
        base = [(r["at"][str(hours[0])]["H"], r["at"][str(hours[0])]["U"], r["v_f"] - r["at"][str(hours[0])]["v"]) for r in train]
        h_bar = st.fmean(b[0] for b in base)
        for r in riv:
            if r["week"] != w:
                continue
            fixed = sum(bye[(x, r["team"])][0] for x in weeks if x < w)
            faced = sum(bye[(x, r["team"])][1] for x in weeks if x < w)
            past = [(x["at"][str(hours[0])]["H"], x["at"][str(hours[0])]["U"], x["v_f"] - x["at"][str(hours[0])]["v"])
                    for x in train if x["team"] == r["team"]]
            for h in SHOW:
                i = tw["hours"].index(h)
                kh, ku = tw["k_hole"][i], tw["k_up"][i]
                a = r["at"][str(h)]
                gain = r["v_f"] - a["v"]
                preds = {"as_set": 0.0, "holes_at_bye_fix_rate": fix_rate(fixed, faced) * a["H"],
                         "league_rates": kh * a["H"] + ku * a["U"], "best_lineup": a["H"] + a["U"]}
                for k in (1, 4, 16):
                    c = at_hour(own_rate(past, tw["k_hole"][0], tw["k_up"][0], h_bar, k), tw["k_hole"][0], kh)
                    preds[f"manager_rate_strength_{k}"] = c * a["H"] + min(ku, c) * a["U"]
                for name, p in preds.items():
                    err.setdefault(name, {}).setdefault(h, []).append(gain - p)
                    by_team.setdefault(r["team"], {}).setdefault(name, {}).setdefault(h, []).append(gain - p)
    out["walk_forward"] = {name: {**{str(h): stat(v) for h, v in by.items()}, "all": stat([x for v in by.values() for x in v])}
                           for name, by in err.items()}
    out["win_probability"] = league_win_probability(api, hist, riv, bye, weeks)
    # Is a rival's rate personal? Twelve managers cannot say much: the test is
    # the ratio of squared error (the manager's rate against the league's), with
    # the managers drawn again 4,000 times.
    base = str(hours[0])
    trials: dict[int, list[bool]] = {}
    for r in sorted(riv, key=lambda r: r["week"]):
        if r["at"][base]["H"] > 0:
            trials.setdefault(r["team"], []).append(bool(r["at"][base]["same"]))
    out["manager_rate"] = idle_record(trials)
    ids = sorted(by_team)

    def squares(sample: list[int], name: str, at: tuple[int, ...]) -> float:
        return sum(e * e for t in sample for h in at for e in by_team[t][name].get(h, []))

    def ratio(k: int, at: tuple[int, ...], rng: random.Random) -> dict:
        def one(sample: list[int]) -> float:
            return squares(sample, f"manager_rate_strength_{k}", at) / squares(sample, "league_rates", at)

        draws = sorted(one([rng.choice(ids) for _ in ids]) for _ in range(4000))
        return {"ratio": round(one(ids), 3), "interval_95": [round(draws[100], 3), round(draws[3899], 3)]}

    rng = random.Random(7)
    for k in (4, 16):
        out["manager_rate"][f"squared_error_ratio_strength_{k}"] = ratio(k, (SHOW[0],), rng)
    # The same ratio later in the week. Tuesday is when the forecast is
    # filed; the numbers after it are the ones the odds log scores. `later`
    # is every hour after Tuesday, and the last line says how much of the
    # gain there is one manager's.
    rng = random.Random(8)
    later = tuple(h for h in SHOW if h >= 42)
    for k in (4, 16):
        out["manager_rate"][f"squared_error_ratio_by_hour_strength_{k}"] = {str(h): ratio(k, (h,), rng) for h in SHOW}
        out["manager_rate"][f"squared_error_ratio_from_wednesday_strength_{k}"] = ratio(k, later, rng)
    gain = [squares([t], "league_rates", later) - squares([t], "manager_rate_strength_4", later) for t in ids]
    out["manager_rate"]["from_wednesday_strength_4_gain"] = {
        "managers_better": sum(g > 0 for g in gain), "managers_worse": sum(g < 0 for g in gain),
        "largest_share_of_the_net_gain": round(max(gain) / sum(gain), 3) if sum(gain) > 0 else None,
        "ratio_without_that_manager": round(
            squares([t for t, g in zip(ids, gain, strict=True) if g < max(gain)], "manager_rate_strength_4", later)
            / squares([t for t, g in zip(ids, gain, strict=True) if g < max(gain)], "league_rates", later), 3)}
    save("lineups", out)
    return out


def league_win_probability(api, hist: dict, riv: list[dict], bye: dict, weeks: list[int]) -> dict:
    """Every 2026 matchup of the league from the fourth measured week on, at
    each hour of SHOW: P(home wins) four ways from the lineups at that hour,
    against who won and against the same number from the lineups that played.
    Rates come from the weeks before (walk-forward); our own team is a
    manager who does both (1, 1). Projections are the week's final ones, so
    this tests the lineup part only, as the Sleeper test does."""
    from espncli import dynamics, value  # noqa: PLC0415
    from espncli.client import BENCH, IR  # noqa: PLC0415
    from research.sleeper_validation import scores  # noqa: PLC0415

    counts = {int(k): v for k, v in hist["counts"].items()}
    wire = dynamics.covers(hist)
    me = hist.get("me")
    pairs: dict[int, list[tuple[int, int]]] = {}
    for m in api.league("mMatchup").get("schedule", []):
        if m.get("home") and m.get("away"):
            pairs.setdefault(int(m["matchupPeriodId"]), []).append((m["home"]["teamId"], m["away"]["teamId"]))
    probs: dict[int, dict[str, list[tuple[float, int]]]] = {}
    drift: dict[int, dict[str, list[tuple[float, float]]]] = {}
    for w in weeks:
        train = [r for r in riv if r["week"] < w]
        if len({r["week"] for r in train}) < 3:
            continue
        tw = dynamics.table([dynamics.sums(train)])
        for home, away in pairs.get(w, []):
            st_h, st_a = dynamics.week_state(hist, w, str(home)), dynamics.week_state(hist, w, str(away))
            if st_h is None or st_a is None:
                continue
            pts = []
            for st_ in (st_h, st_a):
                pts.append(sum(float(r.get("actual") or 0.0) for r in st_["cur"].values() if r["slotId"] not in (BENCH, IR)))
            if pts[0] == pts[1]:
                continue
            won = int(pts[0] > pts[1])
            final = [dynamics.model_rows(hist, st_, {pid: r["slotId"] for pid, r in st_["cur"].items()}, None)
                     for st_ in (st_h, st_a)]
            late = value.win_prob(final[0], final[1], opp_fix_rate=0.0, me_fix_rate=0.0)["p"]
            for h in SHOW:
                i = tw["hours"].index(h)
                k = (tw["k_hole"][i], tw["k_up"][i])
                sides, fr = [], []
                for st_, tid in ((st_h, home), (st_a, away)):
                    t = st_["start"] + h * dynamics.HOUR_MS
                    rows = dynamics.model_rows(hist, st_, dynamics.lineup_at(hist, st_, t), t)
                    for r in rows:
                        if r["slotId"] not in (BENCH, IR) and r["status"] == "OUT":
                            r["wire_mean"] = wire.get(r["slotId"])
                    sides.append(rows)
                    fixed = sum(bye[(x, tid)][0] for x in weeks if x < w and (x, tid) in bye)
                    faced = sum(bye[(x, tid)][1] for x in weeks if x < w and (x, tid) in bye)
                    fr.append(1.0 if tid == me else value.fix_rate(fixed, faced))
                rates = [(1.0, 1.0) if tid == me else k for tid in (home, away)]
                views = {
                    "as_set": value.win_prob(sides[0], sides[1], opp_fix_rate=0.0, me_fix_rate=0.0)["p"],
                    "holes_at_bye_fix_rate": value.win_prob(sides[0], sides[1], opp_fix_rate=fr[1], me_fix_rate=fr[0])["p"],
                    "kickoff_view": value.kickoff_view(sides[0], sides[1], counts, rates[0], rates[1], wire_me=wire, wire_opp=wire,
                                                       seed=f"{w}-{home}-{h}", draws=400, me_key=value.espn_rank)["p"],
                    "lineups_that_played": late,
                }
                for name, pv in views.items():
                    probs.setdefault(h, {}).setdefault(name, []).append((pv, won))
                    drift.setdefault(h, {}).setdefault(name, []).append((pv, late))
    out = {}
    for h, by in probs.items():
        out[str(h)] = {name: {**scores(ps), "mean_p_of_favorite": round(st.fmean(max(q, 1 - q) for q, _ in ps), 3),
                              "favorite_won": round(st.fmean(float((q >= 0.5) == bool(y)) for q, y in ps), 3),
                              "to_kickoff": {k2: v2 for k2, v2 in drift_of(drift[h][name]).items() if k2 != "by_level"}}
                       for name, ps in by.items()}
    return out


# ---- Sleeper ---------------------------------------------------------------

SLOT_IDS = {"QB": 0, "RB": 2, "WR": 4, "TE": 6, "FLEX": 23, "K": 17, "DEF": 16}
ELIGIBLE = {"QB": [0], "RB": [2, 23], "WR": [4, 23], "TE": [6, 23], "K": [17], "D/ST": [16]}
MIN_COVERS = 30           # started in-week adds in a slot, before the slot has its own cover value
OPEN = 5.0                # points open on a side, for the split of the win-probability test


def _rows(players: set[str], lineup: list[str], slots: list[str], proj: dict, sc: dict) -> list[dict]:
    """value.py rows of one roster with `lineup` in the starter slots, on the
    week's archived projection scored by the league's own rules."""
    where = {pid: SLOT_IDS[slots[i]] for i, pid in enumerate(lineup) if pid in players}
    out = []
    for pid in sorted(players):
        pr = proj.get(pid)
        if not pr or pr["pos"] not in ELIGIBLE:
            continue
        from research.sleeper_validation import score  # noqa: PLC0415

        pts = max(0.0, score(pr["stats"], sc))
        out.append({"id": pid, "name": pid, "pos": pr["pos"], "slotId": where.get(pid, 20), "eligible": ELIGIBLE[pr["pos"]],
                    "proj": pts, "mean": pts, "team": pr["team"] or "", "opp": pr["opp"] or "", "actual": None,
                    "locked": False, "kickoff": None, "status": "" if pts > 0 else "OUT"})
    return out


def league_weeks(raw: Path):
    """(league index, season, week, counts, [team]) for each regular-season
    week from the second on, in leagues scored like ours whose slots are our
    slot types. A team is {rid, carried, final, v_f, points, matchup, adds,
    faced, fixed}: `carried` is the roster at the week's start (the roster
    that ended the week before) with last week's starters in the slots,
    `final` the roster and lineup that played, `adds` the (slot id,
    projection) of each starter who joined during the week, and `faced` and
    `fixed` count the carried starters with no points to come and those
    whose slot scored in the lineup that played."""
    from research.sleeper_validation import leagues, like_ours, projections  # noqa: PLC0415

    cache: dict[tuple[int, int], dict] = {}
    n = -1
    for lg in leagues(raw):
        slots = [p for p in lg["league"]["roster_positions"] if p != "BN"]
        if any(p not in SLOT_IDS for p in slots) or not like_ours(lg):
            continue
        n += 1
        counts: dict[int, int] = {}
        for p in slots:
            counts[SLOT_IDS[p]] = counts.get(SLOT_IDS[p], 0) + 1
        season = int(lg["league"]["season"])
        sc = lg["league"]["scoring_settings"]
        reg = int(lg["league"]["settings"].get("playoff_week_start") or 15) - 1
        prev: dict[int, tuple[list[str], set[str]]] = {}
        for w in sorted(int(x) for x in (lg.get("matchups") or {})):
            if w > reg:
                break
            if (season, w) not in cache:
                cache[(season, w)] = projections(raw, season, w)
            proj = cache[(season, w)]
            teams = []
            for r in lg["matchups"][str(w)]:
                starters = [str(x) for x in (r.get("starters") or [])]
                players = {str(x) for x in (r.get("players") or [])}
                last = prev.get(r["roster_id"])
                if len(starters) == len(slots):
                    prev[r["roster_id"]] = (starters, players)
                else:
                    prev.pop(r["roster_id"], None)
                    continue
                if last is None:
                    continue
                final = _rows(players, starters, slots, proj, sc)
                pts = {x["id"]: x["proj"] for x in final}
                holes = [i for i, pid in enumerate(last[0]) if pts.get(pid, 0.0) <= 0 or pid not in last[1]]
                carried = _rows(last[1], last[0], slots, proj, sc)
                holes = [i for i in holes if not any(x["id"] == last[0][i] and x["proj"] > 0 for x in carried)]
                teams.append({"rid": r["roster_id"], "carried": carried, "final": final, "matchup": r.get("matchup_id"),
                              "v_f": sum(x["proj"] for x in final if x["slotId"] != 20),
                              "points": float(r.get("points") or 0.0),
                              "adds": [(SLOT_IDS[slots[i]], pts[pid]) for i, pid in enumerate(starters)
                                       if pid not in last[1] and pts.get(pid, 0.0) > 0],
                              "faced": len(holes), "fixed": sum(1 for i in holes if pts.get(starters[i], 0.0) > 0),
                              "same": {x for x in last[0] if x != "0"} == {x for x in starters if x != "0"}})
            if teams and w >= 2:
                yield n, season, w, counts, teams


def manager_rates(past: list[tuple[float, float, float]], k_hole: float, k_up: float, h_bar: float,
                  strength: float | None) -> tuple[float, float]:
    """(k_hole, k_up) for one manager from past (H, U, gain) rows; the
    league's with `strength` None."""
    if strength is None:
        return k_hole, k_up
    c = own_rate(past, k_hole, k_up, h_bar, strength)
    return c, min(k_up, c)


def sleeper(raw: Path, sample: int) -> dict:
    from espncli import value  # noqa: PLC0415
    from research.sleeper_validation import reliability, scores  # noqa: PLC0415

    # Pass 0: what the wire gave for a hole, by slot and season.
    adds: dict[int, dict[int, list[float]]] = {}
    n_leagues: dict[int, int] = {}
    seen = set()
    for n, season, _w, _counts, teams in league_weeks(raw):
        if n not in seen:
            seen.add(n)
            n_leagues[season] = n_leagues.get(season, 0) + 1
        for t in teams:
            for s, pts in t["adds"]:
                adds.setdefault(season, {}).setdefault(s, []).append(pts)
    seasons = sorted(adds)

    def other(season: int) -> int:
        return next((s for s in seasons if s != season), season)

    wire: dict[int, dict[int, float]] = {}
    for s in seasons:
        every = [x for xs in adds[s].values() for x in xs]
        wire[s] = {slot: (st.fmean(xs) if len(xs) >= MIN_COVERS else st.fmean(every)) for slot, xs in adds[s].items()}
    # Pass 1: the three values of every team-week, with the other season's wire.
    recs: list[dict] = []
    for n, season, w, counts, teams in league_weeks(raw):
        for t in teams:
            v, filled, best = value.branch_points(t["carried"], counts, wire[other(season)], value.espn_rank)
            recs.append({"lg": n, "season": season, "week": w, "rid": t["rid"], "H": filled - v, "U": best - filled,
                         "gain": t["v_f"] - v, "short": best - t["v_f"], "faced": t["faced"], "fixed": t["fixed"],
                         "same": t["same"]})
    out: dict = {"leagues": dict(sorted(n_leagues.items())), "team_weeks": len(recs),
                 "sample": "public Sleeper leagues, full PPR, 4-point passing touchdown, slots QB RB WR TE FLEX K DEF",
                 "wire_cover_by_slot": {str(s): {value.SLOT.get(k, str(k)): round(v, 1) for k, v in sorted(wire[s].items())}
                                        for s in seasons},
                 "carried_to_final": {
                     "final_minus_carried": round(st.fmean(r["gain"] for r in recs), 2),
                     "holes_open": round(st.fmean(r["H"] for r in recs), 2),
                     "upgrades_open": round(st.fmean(r["U"] for r in recs), 2),
                     "final_minus_best": round(-st.fmean(r["short"] for r in recs), 2),
                     "share_with_3_points_open": round(sum(r["H"] + r["U"] >= 3 for r in recs) / len(recs), 3),
                     "holes_fixed_of_faced": f"{sum(r['fixed'] for r in recs)} of {sum(r['faced'] for r in recs)}"}}
    rate = {s: fit2([(r["H"], r["U"], r["gain"]) for r in recs if r["season"] == s]) for s in seasons}
    h_bar = {s: st.fmean(r["H"] for r in recs if r["season"] == s) for s in seasons}
    out["rates_by_season"] = {str(s): {"k_hole": round(a, 3), "k_up": round(b, 3), "team_weeks": sum(r["season"] == s for r in recs)}
                              for s, (a, b) in rate.items()}
    # Is the rate a manager's own? Odd weeks against even weeks.
    by_m: dict[tuple[int, int], list[dict]] = {}
    for r in recs:
        by_m.setdefault((r["lg"], r["rid"]), []).append(r)
    pairs = []
    for rs in by_m.values():
        k_up = rate[other(rs[0]["season"])][1]
        halves = []
        for odd in (1, 0):
            sel = [r for r in rs if r["week"] % 2 == odd]
            had = sum(r["H"] for r in sel)
            halves.append((sum(r["gain"] - k_up * r["U"] for r in sel) / had) if had >= 20 else None)
        if None not in halves:
            pairs.append(halves)
    xs, ys = [min(1.5, max(-0.5, a)) for a, _ in pairs], [min(1.5, max(-0.5, b)) for _, b in pairs]
    qs = sorted((x + y) / 2 for x, y in zip(xs, ys, strict=True))
    out["manager_rate"] = {**idle_record({k: [bool(r["same"]) for r in sorted(rs, key=lambda r: r["week"]) if r["H"] > 0]
                                          for k, rs in by_m.items()}),
                           "split_half_managers": len(pairs), "split_half_r": round(st.correlation(xs, ys), 3),
                           "quantiles_5_25_50_75_95": [round(qs[int(q * (len(qs) - 1))], 2) for q in (0.05, 0.25, 0.5, 0.75, 0.95)]}
    # How much weight does a manager's own history get? Walk-forward within a
    # season, with the league's rates from the other season; and the same
    # errors apart for the managers who left a lineup with a hole unchanged
    # never, once, or more.
    err: dict[str, list[float]] = {}
    groups: dict[str, dict[str, list[float]]] = {}
    for rs in by_m.values():
        rs.sort(key=lambda r: r["week"])
        o = other(rs[0]["season"])
        kh, ku = rate[o]
        idle = sum(1 for r in rs if r["H"] > 0 and r["same"])
        group = groups.setdefault("never_idle" if idle == 0 else ("idle_once" if idle == 1 else "idle_two_or_more"), {})
        for i, r in enumerate(rs):
            if r["week"] < 5:
                continue
            past = [(x["H"], x["U"], x["gain"]) for x in rs[:i]]
            fr = value.fix_rate(sum(x["fixed"] for x in rs[:i]), sum(x["faced"] for x in rs[:i]))
            preds = {"as_set": 0.0, "holes_at_own_fix_rate": fr * r["H"], "league_rates": kh * r["H"] + ku * r["U"],
                     "best_lineup": r["H"] + r["U"]}
            for k in STRENGTHS:
                a, b = manager_rates(past, kh, ku, h_bar[o], k)
                preds[f"manager_rate_strength_{k}"] = a * r["H"] + b * r["U"]
            for name, p in preds.items():
                err.setdefault(name, []).append(r["gain"] - p)
                if name in ("league_rates", "manager_rate_strength_4"):
                    group.setdefault(name, []).append(r["gain"] - p)
    out["walk_forward"] = {k: stat(v) for k, v in err.items()}
    out["walk_forward_by_idle_record"] = {g: {k: stat(v) for k, v in by.items()} for g, by in sorted(groups.items())}
    best_k = min(STRENGTHS, key=lambda k: st.fmean(x * x for x in err[f"manager_rate_strength_{k}"]))
    pooled = st.fmean(x * x for x in err["league_rates"])
    own = st.fmean(x * x for x in err[f"manager_rate_strength_{best_k}"])
    use_k = best_k if own < pooled else None
    out["strength_with_lowest_rmse"] = best_k
    out["manager_rate_beats_league_rate"] = own < pooled
    # Pass 2: win probabilities stated from the carried lineups, against who
    # won and against the probability from the lineups that played.
    corr = value.load_corr()
    past_of: dict[tuple[int, int], list[tuple[float, float, float]]] = {}
    count_of: dict[tuple[int, int], list[int]] = {}
    probs: dict[str, list[tuple[float, int]]] = {}
    split: dict[str, dict[str, list[tuple[float, int]]]] = {}
    drift: dict[str, list[tuple[float, float]]] = {}
    totals: dict[str, list[float]] = {}
    worst = 0.0
    done = 0
    for n, season, w, counts, teams in league_weeks(raw):
        o = other(season)
        kh, ku = rate[o]
        games: dict[int, list[dict]] = {}
        for t in teams:
            key = (n, t["rid"])
            v, filled, best = value.branch_points(t["carried"], counts, wire[o], value.espn_rank)
            t["open"] = best - v
            t["past"] = list(past_of.get(key, []))
            t["count"] = list(count_of.get(key, [0, 0]))
            past_of.setdefault(key, []).append((filled - v, best - filled, t["v_f"] - v))
            c = count_of.setdefault(key, [0, 0])
            c[0] += t["fixed"]
            c[1] += t["faced"]
            if t["matchup"] is not None:
                games.setdefault(t["matchup"], []).append(t)
        if w < 5 or done >= sample:
            continue
        for pair in games.values():
            if len(pair) != 2 or pair[0]["points"] == pair[1]["points"]:
                continue
            ta, tb = pair
            won = int(ta["points"] > tb["points"])
            seed = f"{n}-{w}-{ta['rid']}"
            ra, rb = (manager_rates(t["past"], kh, ku, h_bar[o], use_k if use_k is not None else best_k) for t in pair)

            def view(r1: tuple[float, float], r2: tuple[float, float], ta: dict = ta, tb: dict = tb, counts: dict = counts,
                     cover: dict = wire[o], seed: str = seed) -> dict:
                return value.kickoff_view(ta["carried"], tb["carried"], counts, r1, r2, wire_me=cover, wire_opp=cover,
                                          corr=corr, seed=seed, draws=400, me_key=value.espn_rank)

            views = {
                "as_set": value.win_prob(ta["carried"], tb["carried"], corr=corr, opp_fix_rate=0.0, me_fix_rate=0.0),
                "holes_at_own_fix_rate": value.win_prob(ta["carried"], tb["carried"], corr=corr,
                                                        opp_fix_rate=value.fix_rate(*tb["count"]),
                                                        me_fix_rate=value.fix_rate(*ta["count"])),
                "kickoff_view": view((kh, ku), (kh, ku)),
                "kickoff_view_manager_rate": view(ra, rb),
                "lineups_that_played": value.win_prob(ta["final"], tb["final"], corr=corr, opp_fix_rate=0.0, me_fix_rate=0.0),
            }
            worst = max(worst, abs(view((0.0, 0.0), (0.0, 0.0))["p"] - views["as_set"]["p"]))
            late = views["lineups_that_played"]["p"]
            part = "open" if max(ta["open"], tb["open"]) >= OPEN else ("closed" if max(ta["open"], tb["open"]) < 1 else "between")
            for name, v in views.items():
                probs.setdefault(name, []).append((v["p"], won))
                split.setdefault(part, {}).setdefault(name, []).append((v["p"], won))
                drift.setdefault(name, []).append((v["p"], late))
                totals.setdefault(name, []).append(ta["v_f"] - v["mu_me"])
                totals[name].append(tb["v_f"] - v["mu_opp"])
            done += 1
    out["matchups"] = done

    out["win_probability"] = {name: {**scores(ps), "mean_p_of_favorite": round(st.fmean(max(p, 1 - p) for p, _ in ps), 3),
                                     "favorite_won": round(st.fmean(float((p >= 0.5) == bool(y)) for p, y in ps), 3),
                                     "total_played_minus_predicted": stat(totals[name]),
                                     "to_kickoff": drift_of(drift[name]),
                                     "reliability": reliability(ps)} for name, ps in probs.items()}
    out["by_points_open"] = {part: {name: scores(ps) for name, ps in by.items()} for part, by in split.items()}
    out["control_rates_zero_equals_as_set_max_difference"] = round(worst, 4)
    save("sleeper", out)
    return out


def hazard() -> dict:
    from ffmodel import hazard as hz  # noqa: PLC0415

    t = hz.load()
    cells = (t.get("holdout") or {}).get("cells") or []
    out = {"built_from": t.get("built_from"),
           "levels": {pos: {"report": c["report"]["p_out"], "surprise": c["surprise"]["p_out"], "before_final_report": c["tuesday"],
                            "class_H": c["classes"]["H"]["p_out"], "class_HL": c["classes"]["HL"]["p_out"],
                            "class_E": c["classes"]["E"]["p_out"], "class_M": c["classes"]["M"]["p_out"]}
                      for pos, c in (t.get("pos") or {}).items()},
           "holdout": {"cells": len(cells), "inside_the_test_interval": sum(1 for c in cells if c["inside"]),
                       "largest_miss": round(max((abs(c["p_train"] - c["p_test"]) for c in cells), default=0.0), 4)}}
    save("hazard", out)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("what", choices=["lineups", "sleeper", "hazard", "all"])
    ap.add_argument("--raw", default="/tmp/ffvoi")
    ap.add_argument("--sample", type=int, default=10**9, help="matchups to score in the Sleeper win-probability test")
    a = ap.parse_args()
    if a.what in ("lineups", "all"):
        print(json.dumps(lineups(), indent=1))
    if a.what in ("hazard", "all"):
        print(json.dumps(hazard(), indent=1))
    if a.what in ("sleeper", "all"):
        print(json.dumps(sleeper(Path(a.raw), a.sample), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
