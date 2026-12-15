"""One currency and one variance model for every in-season fantasy decision.

Two things every tool here used to re-derive on its own, each slightly
differently, now live in one place:

1. **Rest-of-season value per week** (`ros_rate`). ESPN's `season_proj` (stat
   id `10<season>`) is a REST-OF-SEASON total that ESPN moves in season, so
   the prior per game is that total over the games the player's team has
   left. Measured 2026-10-14, week 6: Josh Allen carried 281.1 against 370 in
   the draft room on 09-07 and 143 scored in five games, which only reads as
   12 games at 23.4. (The static preseason number is `12<season>`, 362.0 for
   Allen.) Until that date this divided by 17 and called the number static
   preseason, which shrank every prior by games-left/17 and, with the PPG
   below, let a scan rate Jayden Daniels under Jared Goff.
   Before week 5 the blend is half that prior and half ESPN's live weekly
   projection, which tracks role and matchup. From week 5 it is 0.45 weekly
   projection + 0.35 prior + 0.20 season points per game (ROS_WEIGHTS,
   2026-10-15). Until then week 5 dropped the weekly projection for PPG (the
   Harstad 50/50); the backtest on 2022-2025, each season held out, found
   that dropping the projection was the loss: rest-of-season error 2.49
   against 2.60 points a game (difference -0.104, 95% CI -0.139 to -0.071),
   better in all 12 held-out season-weeks. Expected points from play-by-play
   (nflverse xFP) added nothing once the projection was in. PPG divides by
   the games the player appeared in (`games_appeared`, from bin/volume's box
   scores) when they are known, so a week missed hurt is not a 0-point game;
   otherwise by his team's games. A weekly projection of zero (bye, OUT)
   falls back to half prior and half PPG, within 0.03 of the best two-input
   blend, so a bye week never halves a trade valuation. A missing input
   drops out and the weights of the rest are scaled up.

2. **Per-player weekly spread** (`player_sd`) and the win probability of a
   lineup against an opponent (`win_prob`, `best_swaps`). The playbook's
   variance rule (favorite wants floor, underdog wants ceiling) was applied by
   adjective until 2026-09-20; this turns it into a number. Each unlocked
   starter is a normal with mean = his expected points (row_mean) and sd =
   that mean x the position-and-tier coefficient of variation (CV_TABLE).
   A locked player is his banked actual with sd 0. The matchup is a normal
   difference of sums, so P(win) is one erf. Until 2026-10-15 the sd also
   carried a per-player multiplier from his own game logs; a player's spread
   is not a stable trait (split-half r 0.03, season to season 0.04), and the
   multiplier made next-season forecasts worse, so it is gone. `mults` stays
   as a parameter for planted tests and any future measured trait.

3. **The lineups that will play** (`kickoff_view`, 2026-12-14). `win_prob`
   prices the two lineups as they are set now, which is the answer one
   minute before the last lock. Days before it, both managers still change
   their lineups and some healthy players do not play, so a number from the
   lineups as set moves toward the rival in a direction that is known when
   it is stated: on this league's 2026 matchups the favorite's number from
   Tuesday 6 PM fell 0.150 by kickoff, and 45% of the favorites stated at
   60% or more were at 55% or less by then. `kickoff_view` draws who is
   active (`p_active`: the injury table, and for a player with no tag the
   measured hazard of ffmodel/hazard.py) and how far each manager acts
   before the locks (the two rates of espncli/dynamics.py, measured on this
   league by hour of the week), then prices each pair of lineups with the
   same spreads and correlations as `win_prob`. Tested on 8,735 matchups of
   148 public Sleeper leagues with rates from the other season
   (research/horizon_backtest.py): Brier 0.2285 against 0.2573 as set, the
   favorite stated at 0.627 won 0.622, mean change to kickoff -0.000, and
   3.6% of the 60% favorites fell to 55% or less (28.9% as set). The
   headline `win` of espncli.cli.matchup_view is this view; `win_set` is
   `win_prob`, which `best_swaps` and the live scorebug model still use,
   and which the two become at the last lock.

INVARIANTS
- Pure functions over dicts; nothing here touches the network or the write
  lane. Tests plant fixtures and check both directions of every rule.
- `kickoff_view` with nobody in doubt and nobody able to act is `win_prob`
  to the last digit, and one seed always gives the same worlds.
- The position priors are the same numbers `forecast.py` uses for a fresh
  clone (it imports them from here), so the forecast and the lineup check
  never disagree about how wide a wide receiver is.
- `best_swaps` never proposes moving a locked player, in or out, and never a
  player whose status makes him unusable.
- Slots do not score. A bench player may enter through FLEX when the FLEX
  occupant can take the outgoing starter's slot (`flex_route`), and
  `flex_order` only trades the slots of two starters. Neither ever moves a
  player who has kicked off.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

from espncli.client import SLOT, norm

NFL_WEEKS = 17
BLEND_SWITCH_WEEK = 5     # the playbook's "from week 5 on" for the production half
PRIOR_CV = {"QB": 0.40, "RB": 0.65, "WR": 0.85, "TE": 0.95, "K": 0.55, "D/ST": 1.0}   # forecast.py fresh-clone gamma prior
# The spread of actual around projection by position and projection tier,
# variance-matched on Sleeper 2022-2023 and checked on 2024-2025
# (fantasy/research/rule_backtests.py spread, 2026-10-15). The table before
# it was IQR/1.349, which is right for a median band and too narrow for a
# sum of starters: on 2024-2025 it covered 46% at 50% and 88.5% at 90%
# (RMS z 1.28). This one covers 50% and 90.5% and improves the held-out log
# likelihood by 0.040 a player-week (95% CI 0.031 to 0.051).
TIERS = ((0.0, 7.0), (7.0, 13.0), (13.0, 1e9))
CV_TABLE = {
    "QB": (0.60, 0.60, 0.44),
    "RB": (1.10, 0.66, 0.51),
    "WR": (1.17, 0.68, 0.55),
    "TE": (1.13, 0.69, 0.51),
    "K": (0.69, 0.58, 0.58),
    "D/ST": (1.14, 0.71, 0.71),
}
ROS_WEIGHTS = (0.45, 0.35, 0.20)   # weekly projection, prior, season PPG, from week 5
SD_FLOOR = 1.5            # points; even a 2-point projection can miss by more than its CV says
VOLUME_FILE = Path(__file__).resolve().parent.parent / ".cache" / "volume-{season}.json"
UNUSABLE = {"OUT", "IR", "SUSP", "D", "EMPTY"}   # EMPTY: a starter slot nobody fills (espncli.cli.empty_slot_rows)
BENCH_SLOT, IR_SLOT, FLEX_SLOT = 20, 21, 23
# The position whose spread prices an unnamed cover in a slot (FLEX: a receiver).
SLOT_POS = {0: "QB", 2: "RB", 4: "WR", 6: "TE", 16: "D/ST", 17: "K", 23: "WR"}


# ---- currency -------------------------------------------------------------

def ros_rate(week: int, proj: float | None, season_proj: float | None,
             season_actual: float | None = None, games: int | None = None,
             played: int | None = None) -> float:
    """Points per remaining week for a player, on the playbook's blend.

    `games` is how many games his NFL team played before `week`; `played` is
    how many of those he appeared in, when the box scores say."""
    prior = float(season_proj or 0.0) / max(1, NFL_WEEKS - (games or 0))
    weekly = float(proj or 0.0)
    if week >= BLEND_SWITCH_WEEK and (played or games):
        ppg = float(season_actual or 0.0) / (played or games or 1)
        wp, wr, wg = ROS_WEIGHTS
        if season_proj is not None and prior <= 0 and weekly <= 0:
            # ESPN projects no role at all (Jawhar Jordan, week 7 2026: a 12-point
            # game, then back to the practice squad). Renormalizing would hand
            # PPG from a one-game sample the whole weight and bannered a +62.4 swap.
            return wg * ppg
        parts = [(wp, weekly), (wr, prior), (wg, ppg)] if weekly > 0 else [(0.5, prior), (0.5, ppg)]
    else:
        parts = [(0.5, prior), (0.5, weekly)]
    parts = [(w, v) for w, v in parts if v > 0]
    total = sum(w for w, _ in parts)
    return sum(w * v for w, v in parts) / total if total else 0.0


def games_played(pro_games: dict, week: int) -> int:
    """How many weeks before `week` a pro team had a game (byes excluded).
    17 minus this is the games left that `season_proj` covers. As a PPG
    denominator it counts a week a player missed hurt as a 0-point game, so
    it is only the fallback when `games_appeared` has no row for him."""
    return sum(1 for w in range(1, week) if pro_games.get(str(w)))


def games_appeared(rows: dict[str, dict], week: int) -> dict[str, int]:
    """`norm(name)|POS` -> games the player appeared in, from bin/volume's rows
    (.cache/volume-<season>.json "players"). Empty unless the rows reach the
    week before `week`: a count that stops at week 4 against a points total
    through week 5 would inflate his PPG. K and D/ST have no rows."""
    covered = max((w.get("week", 0) for r in rows.values() for w in r.get("weeks") or []), default=0)
    if covered < week - 1:
        return {}
    return {k: int(r["games"]) for k, r in rows.items() if r.get("games")}


def load_volume_rows(season: int, path: Path | None = None) -> dict[str, dict]:
    """bin/volume's per-player rows, or {} when the feed has not been built."""
    try:
        return json.loads((path or Path(str(VOLUME_FILE).format(season=season))).read_text())["players"]
    except (OSError, ValueError, KeyError):
        return {}


# ---- variance ---------------------------------------------------------------

def position_cv(pos: str, proj: float) -> float:
    row = CV_TABLE.get(pos)
    if row is None:
        return PRIOR_CV.get(pos, 0.8)
    for (lo, hi), cv in zip(TIERS, row, strict=True):
        if lo <= proj < hi:
            return cv
    return row[-1]


def player_sd(pos: str, proj: float | None, mult: float = 1.0) -> float:
    p = float(proj or 0.0)
    if p <= 0:
        return 0.0
    return max(SD_FLOOR, p * position_cv(pos, p) * mult)


def phi(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


GAME_SECONDS = 3600.0     # regulation, for the share of a game still to play
OT_SHARE = 0.05           # overtime is a floor, not a fifth quarter


def clock_remaining(state: str | None, period: int | None, clock: str | None) -> float:
    """Share of one NFL game still to play, from ESPN's scoreboard status.

    0.0 covers both "has not kicked off" and "final", because neither has
    points still coming that an actual has not already counted."""
    if state != "in" or not period:
        return 0.0
    if period > 4:
        return OT_SHARE
    mins, _, secs = (clock or "0:00").partition(":")
    try:
        left = int(mins) * 60 + int(secs)
    except ValueError:
        left = 0
    return max(0.0, min(1.0, ((4 - period) * 900 + left) / GAME_SECONDS))


def row_moments(r: dict, mults: dict[str, float],
                remaining: dict[str, float] | None = None) -> tuple[float, float]:
    """(mean, sd) for one lineup row: banked actual if the game is over,
    projection if it has not started, and the two blended while it is on.

    Found 2026-09-20 during SNF: a starter in the first quarter with 2.3
    points was banked at 2.3 with sd 0, which read the matchup as 1% when
    55 minutes of his game were still to play. A player mid-game is his
    banked points plus the share of his projection the clock still has
    left, with the spread on sqrt of that share (independent increments;
    a touchdown-lumpy scorer is probably wider than this says)."""
    key = f"{norm(r.get('name') or '')}|{r.get('pos')}"
    mean = row_mean(r)
    sd = player_sd(r.get("pos", "?"), mean, mults.get(key, 1.0))
    if r.get("actual") is None:
        p, f = r.get("p_play"), r.get("fallback_mean")
        if p is not None and f is not None and p < 1:
            # Plays with probability p. Else the manager swaps in the fallback
            # when the inactives post (probability `fallback_rate`: 1 for us,
            # the measured fix rate for a rival) or the slot scores zero.
            q = float(r.get("fallback_rate", 1.0))
            m, sf = float(mean or 0.0), player_sd(r.get("pos", "?"), f)
            e = p * m + (1 - p) * q * f
            v = p * (sd * sd + m * m) + (1 - p) * q * (sf * sf + f * f) - e * e
            return e, math.sqrt(max(v, 0.0))
        return float(mean or 0.0), sd
    left = (remaining or {}).get(r.get("team") or "", 0.0)
    if left <= 0:
        return float(r["actual"]), 0.0
    return float(r["actual"]) + left * float(mean or 0.0), sd * math.sqrt(left)


def row_mean(r: dict) -> float | None:
    """The expected points the variance rule uses: `mean` when the caller set
    one (ESPN blended with the betting market, espncli.cli.attach_market),
    else ESPN's projection. Measured 2026-10-15 on 833 rostered player-weeks:
    the market alone beat ESPN by 0.162 points of absolute error a player
    (95% CI 0.065 to 0.261) and the even blend by 0.108 (0.058 to 0.159); the
    blend now weights the market 0.75 (espncli.cli.MARKET_WEIGHT)."""
    m = r.get("mean")
    return float(m) if m is not None else (float(r["proj"]) if r.get("proj") is not None else None)


def is_starter(r: dict) -> bool:
    return r.get("slotId") not in (BENCH_SLOT, IR_SLOT)


def load_corr() -> dict[str, float]:
    """The measured teammate and opponent correlations (ffmodel/corr_table.json),
    or {} (independence) when the table is missing."""
    from ffmodel.corr import load  # noqa: PLC0415 -- keeps value importable on its own

    return load()


def _rho(a: dict, b: dict, corr: dict[str, float]) -> float:
    if not corr:
        return 0.0
    from ffmodel.corr import rho  # noqa: PLC0415

    return rho(a, b, corr)


def _cov(rows: list[tuple[dict, float]], other: list[tuple[dict, float]] | None,
         corr: dict[str, float]) -> float:
    """Sum of rho x sd x sd over distinct pairs within `rows` (other is None)
    or across `rows` and `other`."""
    total = 0.0
    if other is None:
        for i in range(len(rows)):
            for j in range(i + 1, len(rows)):
                (a, sa), (b, sb) = rows[i], rows[j]
                if sa and sb:
                    total += _rho(a, b, corr) * sa * sb
        return total
    for a, sa in rows:
        for b, sb in other:
            if sa and sb:
                total += _rho(a, b, corr) * sa * sb
    return total


def lineup_moments(rows: list[dict], mults: dict[str, float],
                   remaining: dict[str, float] | None = None,
                   corr: dict[str, float] | None = None) -> tuple[float, float]:
    mu, var = 0.0, 0.0
    parts = []
    for r in rows:
        if not is_starter(r):
            continue
        m, s = row_moments(r, mults, remaining)
        mu += m
        var += s * s
        parts.append((r, s))
    var += 2.0 * _cov(parts, None, corr or {})
    return mu, math.sqrt(max(var, 0.0))


def fix_rate(fixed: int, faced: int) -> float:
    """A manager's chance of fixing a hole before it locks: bye holes fixed
    over bye holes faced (espncli.cli.bye_hole_counts), shrunk toward one half
    as (fixed + 1) / (faced + 2). The lineup routine applied it by hand to
    win probabilities until 2026-10-15 (rule inventory R5)."""
    return (fixed + 1) / (faced + 2)


def with_fallbacks(rows: list[dict], rate: float = 1.0, holes: bool = False) -> list[dict]:
    """Copies of `rows` where each unlocked starter with a measured `p_play`
    below 1 (espncli.cli.attach_injury) carries `fallback_mean`: the best
    usable, unlocked bench player eligible for his slot whose game starts no
    earlier than his. That is who `lineup-watch --fix` swaps in when the
    inactives post 90 minutes before his kickoff; a bench player whose game
    has already started by then is locked and cannot cover. Rows without
    `p_play` pass through unchanged (2026-10-15).

    `rate` (`fallback_rate` on the row) is the chance the manager makes that
    swap: 1 for us, the measured fix_rate() for a rival. With `holes`, a
    starter who scores zero as things stand (bye, OUT, IR, suspended) is a
    row that plays with probability 0, covered at the same rate by any
    unlocked bench player, because that hole is known before any kickoff.
    Our own holes stay as they stand, so that best_swaps shows the fix.

    A hole's cover is the better of the bench and the row's `wire_mean`, the
    best free agent for the slot (espncli.cli.attach_wire). Until 2026-10-20
    only the bench counted, so a rival with an empty TE slot and no healthy
    TE on his bench read as a certain zero whatever his fix rate was."""
    out = [dict(r) for r in rows]
    bench = [r for r in out if r.get("slotId") == BENCH_SLOT and usable(r) and r.get("actual") is None]
    for r in out:
        if not is_starter(r) or r.get("actual") is not None:
            continue
        hole = holes and not usable(r)
        if hole and r.get("p_play") is None:
            r["p_play"] = 0.0
        p = r.get("p_play")
        if p is None or p >= 1:
            continue
        k = None if hole else r.get("kickoff")
        cands = [b for b in bench if b.get("id") != r.get("id") and r.get("slotId") in (b.get("eligible") or [])
                 and (k is None or b.get("kickoff") is None or b["kickoff"] >= k)]
        r["fallback_mean"] = max((float(row_mean(b) or 0.0) for b in cands), default=0.0)
        if hole:
            r["fallback_mean"] = max(r["fallback_mean"], float(r.get("wire_mean") or 0.0))
        r["fallback_rate"] = rate
    return out


AT_RISK = {"Q", "D", "QUESTIONABLE", "DOUBTFUL"}


def priced_covers(rows: list[dict]) -> set:
    """Ids of the bench players that with_fallbacks() prices as the cover of an
    unlocked starter who may not play (`p_play` below 1, or a Q/D status when
    the injury table is not attached). Dropping one changes the starter's
    mixture after `d_net` chose him, so roster-watch keeps these off its drop
    list until the starter locks (2026-11-15: lineup-watch put Rhamondre
    Stevenson in over Chris Rodriguez Jr. at +1.86 at 7:08 PM, and roster-watch
    dropped Rodriguez for Xavier Hutchinson at 7:29 PM)."""
    bench = [r for r in rows if r.get("slotId") == BENCH_SLOT and usable(r) and not r.get("locked")
             and r.get("actual") is None]
    out: set = set()
    for r in rows:
        if not is_starter(r) or r.get("locked") or r.get("actual") is not None:
            continue
        p = r.get("p_play")
        if not ((p is not None and p < 1) or (p is None and (r.get("status") or "") in AT_RISK)):
            continue
        k = r.get("kickoff")
        cands = [b for b in bench if b.get("id") != r.get("id") and r.get("slotId") in (b.get("eligible") or [])
                 and (k is None or b.get("kickoff") is None or b["kickoff"] >= k)]
        if cands:
            out.add(max(cands, key=lambda b: float(row_mean(b) or 0.0))["id"])
    return out


def win_prob(me: list[dict], opp: list[dict], mults: dict[str, float] | None = None,
             remaining: dict[str, float] | None = None, corr: dict[str, float] | None = None,
             opp_fix_rate: float = 1.0, me_fix_rate: float | None = None) -> dict:
    """P(our starters outscore theirs), with both sides' means and spreads.

    With `corr` (load_corr()), starters in the same NFL game are correlated
    as measured (2026-10-15, ffmodel/corr.py): a quarterback and his own
    receiver move together (+0.39 for a WR1), so a stack widens our spread;
    a defense and the quarterback it faces move apart (-0.48), so starting a
    D/ST against the opponent's quarterback ties the two totals together and
    widens the margin's spread too. Var(us - them) = Var(us) + Var(them)
    - 2 Cov(us, them). Without `corr` every starter is independent, which is
    what this computed before that date.

    `opp_fix_rate` is the rival's measured fix_rate(); `me_fix_rate`, when
    given, prices our side as a rival too (a scoreboard of two other teams)."""
    mults = mults or {}
    corr = corr or {}
    # Questionable starters on both sides are mixtures with their bench cover:
    # ours at rate 1 (lineup-watch --fix swaps at the inactives), a rival's at
    # his measured fix rate, and his holes (bye, OUT) on the same terms. Until
    # 2026-10-15 a rival's questionable starter counted as certain to play,
    # which is above both real outcomes (covered, or a zero): it put the week 6
    # opponent, three questionable starters and 0 of 4 bye holes fixed, 12.1
    # points too high (121.6 against 109.5; 54% against 67% to win).
    me = with_fallbacks(me) if me_fix_rate is None else with_fallbacks(me, me_fix_rate, holes=True)
    opp = with_fallbacks(opp, opp_fix_rate, holes=True)
    mu_me, sd_me = lineup_moments(me, mults, remaining, corr)
    mu_opp, sd_opp = lineup_moments(opp, mults, remaining, corr)
    cross = 0.0
    if corr:
        mine = [(r, row_moments(r, mults, remaining)[1]) for r in me if is_starter(r)]
        theirs = [(r, row_moments(r, mults, remaining)[1]) for r in opp if is_starter(r)]
        cross = _cov(mine, theirs, corr)
    sd = math.sqrt(max(sd_me * sd_me + sd_opp * sd_opp - 2.0 * cross, 0.0))
    p = 0.5 if sd == 0 and mu_me == mu_opp else (1.0 if sd == 0 and mu_me > mu_opp else 0.0 if sd == 0 else phi((mu_me - mu_opp) / sd))
    return {"p": round(p, 3), "mu_me": round(mu_me, 1), "sd_me": round(sd_me, 1),
            "mu_opp": round(mu_opp, 1), "sd_opp": round(sd_opp, 1), "margin": round(mu_me - mu_opp, 1),
            "sd_diff": round(sd, 1)}


def usable(r: dict) -> bool:
    return r.get("opp") != "BYE" and (r.get("status") or "") not in UNUSABLE


# Projected points worth one point of this week's win probability, through
# the Points For tiebreak. `season_sim.py --leverage` measures it per week
# and the Tuesday routine writes it to .cache/leverage.json; this is the
# fallback when that file is missing or older than a Tuesday cycle. It read
# 4.6 to 5.2 on 2026-10-14 and 5.8 to 6.7 after the sigma moved to 29.3.
POINTS_PER_WIN_PCT = 5.0
LEVERAGE_FILE = Path(__file__).resolve().parent.parent / ".cache" / "leverage.json"
LEVERAGE_MAX_AGE = 8 * 86400


def load_points_per_win_pct(week: int, path: Path = LEVERAGE_FILE, now: float | None = None) -> float:
    """The measured exchange rate for `week`, or POINTS_PER_WIN_PCT."""
    import time  # noqa: PLC0415

    try:
        if (now or time.time()) - path.stat().st_mtime > LEVERAGE_MAX_AGE:
            return POINTS_PER_WIN_PCT
        v = (json.loads(path.read_text()).get("weeks") or {}).get(str(week), {}).get("points_per_win_pct")
        return float(v) if v and v > 0 else POINTS_PER_WIN_PCT
    except (OSError, ValueError, TypeError, AttributeError):
        return POINTS_PER_WIN_PCT


def unlocked(r: dict) -> bool:
    """Has not kicked off: no banked points and no lock flag."""
    return r.get("actual") is None and not r.get("locked")


def flex_route(me: list[dict], bench: dict, slot_id: int | None, out_id: int | None = None) -> dict | None:
    """The FLEX occupant who can take `slot_id`, so that `bench` can take FLEX.

    A bench player who cannot play the slot of the starter he replaces can
    still enter the lineup when the player in FLEX moves to that slot. Found
    2026-11-11: with a running back in FLEX and a running back OUT, the
    engine offered only the bench running back (7.5) for the RB slot, never
    the FLEX back to RB and the bench receiver (10.6) to FLEX. On 11-07 the
    same limit left a 14-point back on the bench behind a 10-point receiver.
    None when the bench player can take the slot himself, when the slot is
    FLEX, or when the FLEX occupant is the outgoing player, has kicked off,
    is unusable, or cannot play that slot."""
    elig = bench.get("eligible") or []
    if slot_id is None or slot_id == FLEX_SLOT or slot_id in elig or FLEX_SLOT not in elig:
        return None
    for f in me:
        if (f.get("slotId") == FLEX_SLOT and not f.get("phantom") and f.get("id") is not None
                and f.get("id") != out_id and unlocked(f) and usable(f)
                and slot_id in (f.get("eligible") or [])):
            return f
    return None


def best_swaps(me: list[dict], opp: list[dict], mults: dict[str, float] | None = None,
               min_gain: float | None = None, top: int = 5,
               remaining: dict[str, float] | None = None,
               points_per_win_pct: float = POINTS_PER_WIN_PCT,
               corr: dict[str, float] | None = None, min_net: float = 0.0,
               opp_fix_rate: float = 1.0) -> list[dict]:
    """Every single bench-for-starter swap worth making, best first by `d_net`.

    Until 2026-10-15 this kept only swaps that raised win probability by half
    a point and sorted on that, while the rule applies a swap at d_net >= +1:
    a favorite's swap that gains projection (Points For) at a small cost in
    win probability passed the rule and never showed. Now every legal swap
    with d_net above `min_net` is kept, sorted on d_net; `min_gain`, when
    given, still filters on the win-probability change alone.

    Only unlocked, usable bench players into unlocked starter slots they are
    eligible for, or into FLEX when the FLEX occupant can take the outgoing
    starter's slot (`via`, `via_slot`: one transaction of three moves, see
    `flex_route`). `d_proj` is what the projection-only view would have said,
    so a reader can see when variance, not the mean, made the call. `d_net`
    is the swap in points of win probability with the projection it costs or
    gains priced at `points_per_win_pct` (the Points For tiebreak): the
    variance rule applies a swap at d_net >= +1."""
    mults = mults or {}
    w0 = win_prob(me, opp, mults, remaining, corr, opp_fix_rate)
    base = w0["p"]
    out = []
    starters = [r for r in me if is_starter(r)]
    bench = [r for r in me if r.get("slotId") == BENCH_SLOT]
    for b in bench:
        if b.get("actual") is not None or not usable(b) or row_mean(b) is None:
            continue
        for s in starters:
            if s.get("actual") is not None:
                continue
            via = None
            if s.get("slotId") not in (b.get("eligible") or []):
                via = flex_route(me, b, s.get("slotId"), s.get("id"))
                if via is None:
                    continue
            trial = [dict(r) for r in me]
            for r, src in zip(trial, me, strict=True):
                if src is s:
                    r["slotId"] = BENCH_SLOT
                elif src is b:
                    r["slotId"] = FLEX_SLOT if via is not None else s["slotId"]
                elif src is via:
                    r["slotId"] = s["slotId"]
            w1 = win_prob(trial, opp, mults, remaining, corr, opp_fix_rate)
            p = w1["p"]
            # The expected-points change of the whole lineup, so a questionable
            # player counts at his mixture with the cover, not at his healthy mean.
            d_proj = w1["mu_me"] - w0["mu_me"]
            d_net = 100 * (p - base) + d_proj / points_per_win_pct
            if d_net <= min_net or (min_gain is not None and p - base < min_gain):
                continue
            # `slot` is where the bench player lands. On a FLEX route that is
            # FLEX, and `via` moves to `via_slot`, the slot the starter leaves.
            out.append({"bench": b["name"], "bench_pos": b.get("pos"), "starter": s["name"],
                        "slot": "FLEX" if via is not None else s.get("slot"),
                        "slotId": FLEX_SLOT if via is not None else s.get("slotId"),
                        "via": via["name"] if via is not None else None,
                        "via_slot": s.get("slot") if via is not None else None,
                        "via_slotId": s.get("slotId") if via is not None else None,
                        "p_before": base, "p_after": round(p, 3), "d_p": round(p - base, 3),
                        "d_proj": round(d_proj, 1), "d_net": round(d_net, 2)})
    out.sort(key=lambda x: -x["d_net"])
    return out[:top]


def best_fill(me: list[dict], opp: list[dict] | None, slot_id: int, exclude: int | None,
              mults: dict[str, float] | None = None,
              remaining: dict[str, float] | None = None,
              corr: dict[str, float] | None = None, opp_fix_rate: float = 1.0) -> dict | None:
    """The bench player to put in for the starter in `slot_id`: by win
    probability when there is an opponent to beat, by projection otherwise
    (idle week, or no matchup).

    A bench player who cannot play `slot_id` is a candidate too when the FLEX
    occupant can take that slot (`flex_route`). The row then carries `via`,
    the player who moves, and the bench player lands in FLEX. On a tie the
    direct fill wins, because it is one move less."""
    mults = mults or {}
    cands: list[tuple[dict, dict | None]] = []
    for b in me:
        if b.get("slotId") != BENCH_SLOT or not usable(b) or b.get("id") == exclude or b.get("actual") is not None:
            continue
        if slot_id in (b.get("eligible") or []):
            cands.append((b, None))
        else:
            via = flex_route(me, b, slot_id, exclude)
            if via is not None:
                cands.append((b, via))
    if not cands:
        return None

    def placed(b: dict, via: dict | None, p: float | None = None) -> dict:
        best = dict(b)
        if via is not None:
            best["via"], best["via_slotId"] = via["name"], slot_id
        if p is not None:
            best["p_after"] = round(p, 3)
        return best

    if not opp:
        b, via = max(cands, key=lambda c: (float(row_mean(c[0]) or 0.0), c[1] is None))
        return placed(b, via)
    scored = []
    for b, via in cands:
        trial = [dict(r) for r in me]
        for r, src in zip(trial, me, strict=True):
            if exclude is not None and src.get("id") == exclude:
                r["slotId"] = BENCH_SLOT
            elif src is b:
                r["slotId"] = FLEX_SLOT if via is not None else slot_id
            elif src is via:
                r["slotId"] = slot_id
        p = win_prob(trial, opp, mults, remaining, corr, opp_fix_rate)["p"]
        scored.append((p, float(row_mean(b) or 0.0), via is None, b, via))
    scored.sort(key=lambda t: (-t[0], -t[1], not t[2]))
    return placed(scored[0][3], scored[0][4], scored[0][0])


def flex_order(me: list[dict]) -> dict | None:
    """The exchange of two starters' slots that puts the latest kickoff in FLEX, or None.

    Slots do not score, so the arrangement is free, and it decides who can
    cover a late scratch. FLEX takes any RB, WR or TE. A starter who is ruled
    out while he sits in FLEX can be replaced by any of them still unlocked,
    and while the FLEX player is unlocked `flex_route` can cover an earlier
    scratch through him. So FLEX holds the starter who locks last, among the
    starters whose slot the present FLEX player can take (the same position).
    Twice in 2026 an early game locked FLEX and narrowed the fills that were
    left (playbook Season log, weeks 1 and 2). Never moves a player who has
    kicked off, and returns None when FLEX already locks last."""
    flex = next((r for r in me if r.get("slotId") == FLEX_SLOT and not r.get("phantom") and r.get("id") is not None), None)
    if flex is None or not unlocked(flex) or not flex.get("kickoff"):
        return None
    cands = [r for r in me if is_starter(r) and r is not flex and not r.get("phantom") and r.get("id") is not None
             and unlocked(r) and r.get("kickoff") and r.get("slotId") in (flex.get("eligible") or [])
             and FLEX_SLOT in (r.get("eligible") or [])]
    if not cands:
        return None
    late = max(cands, key=lambda r: r["kickoff"])
    if late["kickoff"] <= flex["kickoff"]:
        return None
    return {"to_flex": late["name"], "to_flex_id": late["id"], "from_flex": flex["name"], "from_flex_id": flex["id"],
            "slot": late.get("slot"), "slotId": late.get("slotId"),
            "flex_kickoff": flex["kickoff"], "late_kickoff": late["kickoff"]}


# ---- the lineup that will play ----------------------------------------------

def empty_row(slot_id: int) -> dict:
    """A phantom row, status EMPTY, for a starter slot nobody fills."""
    return {"slot": SLOT.get(slot_id, "?"), "slotId": slot_id, "id": None, "name": "(empty)",
            "pos": SLOT_POS.get(slot_id, "?"), "team": "", "bye": 0, "opp": "", "kickoff": None, "kick": "",
            "locked": False, "status": "EMPTY", "proj": None, "actual": None, "season_proj": None,
            "season_actual": None, "owned": None, "eligible": [slot_id], "phantom": True}


def mean_rank(r: dict) -> float:
    """How we rank our own players: the blended mean (row_mean)."""
    return float(row_mean(r) or 0.0)


def espn_rank(r: dict) -> float:
    """How a rival ranks players: the projection that the ESPN app shows,
    or our mean when ESPN shows zero for a player who can still play (ESPN
    zeroes a questionable starter's week before the team decides)."""
    p = float(r.get("proj") or 0.0)
    return p if p > 0 else mean_rank(r)


def best_lineup(rows: list[dict], counts: dict[int, int], key=mean_rank) -> list[dict]:
    """Copies of `rows` set as the lineup with the most points by `key`
    (mean_rank, or espn_rank for a rival), which is the lineup a manager who
    sets a lineup from those numbers plays.

    A player who has kicked off stays in place, in a slot or on the bench,
    and an IR row stays on IR. Every other starter slot goes to the best
    usable player eligible for it who has points to score. The slots that the
    fewest rostered players can fill are filled first and FLEX last, which is
    the optimum when no player is eligible for two position slots. On equal
    points the player who holds the slot now keeps it. A slot that no usable
    player can fill becomes a phantom row (empty_row), so the caller can
    cover it from the wire. `counts` is the league's slot id -> slots."""
    out = [dict(r) for r in rows if not r.get("phantom")]
    open_slots = {int(s): int(n) for s, n in counts.items() if int(s) not in (BENCH_SLOT, IR_SLOT) and n}
    pool = []
    for r in out:
        s = r.get("slotId")
        if s == IR_SLOT:
            continue
        if not unlocked(r):
            if s in open_slots:
                open_slots[s] -= 1
            continue
        r["_was"] = s
        r["slotId"] = BENCH_SLOT
        if usable(r) and key(r) > 0:
            pool.append(r)
    order = sorted((s for s, n in open_slots.items() if n > 0),
                   key=lambda s: (sum(1 for r in pool if s in (r.get("eligible") or [])), s))
    for s in order:
        for _ in range(open_slots[s]):
            cands = [r for r in pool if r["slotId"] == BENCH_SLOT and s in (r.get("eligible") or [])]
            if not cands:
                out.append(empty_row(s))
                continue
            best = max(cands, key=lambda r: (key(r), r["_was"] == s, r["_was"] != BENCH_SLOT))
            best["slotId"] = s
    for r in out:
        r.pop("_was", None)
        if not r.get("phantom") and r.get("slotId") is not None:
            r["slot"] = SLOT.get(int(r["slotId"]), r.get("slot"))
    return out


# ---- the kickoff view --------------------------------------------------------
#
# win_prob() prices the two lineups as they are set now. That is the right
# question one minute before the last lock, and the wrong one on a Tuesday:
# between now and kickoff both managers change their lineups, and players
# who look healthy now do not all play. Measured on this league's weeks 2-13
# of 2026 (research/horizon_backtest.py lineups, 133 rival team-weeks with a
# game, final projections): a rival's lineup at Tuesday 6 PM was worth 11.5
# points less than the lineup that played, 6.8 less at Wednesday 6 PM, 2.4 at
# Friday 6 PM and 0.6 at Sunday 11 AM. A probability stated from the lineups
# as set thus moves toward the rival as the week goes on, in a direction that
# is known on Tuesday. kickoff_view() prices the lineups that will play.

KICKOFF_DRAWS = 2000      # worlds per matchup; one seed always gives the same worlds
_MIXTURE_KEYS = ("p_play", "fallback_mean", "fallback_rate")


def p_active(r: dict) -> float:
    """The chance that a player takes the field, as known now: 1 with points
    on the board; 0 on a bye, for an OUT, IR or suspended player and for an
    empty slot, before the kickoff and after it; 1 once the game has started
    for a player whom no tag rules out; the measured `p_play` for a player
    on the injury report (espncli.cli.attach_injury, which also turns an OUT
    or D tag of the last game into a questionable row); 0 for a doubtful
    player with no measured cell, as with_fallbacks() reads that row; and 1
    minus `hazard` (espncli.cli.attach_hazard) for a player with no tag.

    Until 2026-12-14 the lock was read before the tag. ESPN gives an
    inactive player 0 points when his game is in progress, but between the
    scheduled kickoff and that first 0 the row is locked with no points, and
    it counted at its full projection. On week 15 rosters with the clock
    moved to Monday 10 PM, a rival's OUT receiver (projection 15.06) put the
    headline at 0.512 where the lineups as set gave 0.681."""
    if r.get("actual") is not None:
        return 1.0
    status = r.get("status") or ""
    if r.get("opp") == "BYE" or status in ("OUT", "IR", "SUSP", "EMPTY"):
        return 0.0
    if r.get("locked"):
        return 1.0
    if r.get("p_play") is not None:
        return min(1.0, max(0.0, float(r["p_play"])))
    if status == "D":
        return 0.0
    return min(1.0, max(0.0, 1.0 - float(r.get("hazard") or 0.0)))


def _strata(seed: str, n: int) -> list[float]:
    """`n` numbers that cover (0, 1) evenly, one in each of `n` equal cells,
    in an order that the seed fixes. A share of draws below any level is thus
    that level within 1/n. Plain random draws have a standard error of
    sqrt(p(1-p)/n): 0.011 for a rate of 0.50 from 2,000 draws."""
    import random  # noqa: PLC0415

    rng = random.Random(seed)
    u = [(i + rng.random()) / n for i in range(n)]
    rng.shuffle(u)
    return u


def _kick_order(r: dict) -> tuple:
    k = r.get("kickoff")
    return (0, 0) if k is None else (1, k)


def _fill(rows: list[dict], hole: dict, timed: bool, absent: frozenset, wire: dict[int, float], key) -> None:
    """Replace `hole`, a starter who will score nothing, in place: the best
    bench player by `key` who is eligible for the slot, or for FLEX when the
    FLEX occupant can take the slot (flex_route's rule); else the best free
    agent for the slot (`wire`); else the hole stays. With `timed` the news
    comes at the hole's kickoff (the inactives), so the cover and a FLEX
    occupant who moves must not have kicked off before it, which is the rule
    with_fallbacks() applies."""
    s = hole["slotId"]
    k = hole.get("kickoff") if timed else None

    def later(b: dict) -> bool:
        return k is None or b.get("kickoff") is None or b["kickoff"] >= k

    def live(b: dict) -> bool:
        return (not b.get("phantom") and not b.get("_gone") and unlocked(b) and usable(b)
                and b.get("id") not in absent and later(b))

    flex = None
    if s != FLEX_SLOT:
        flex = next((f for f in rows if f.get("slotId") == FLEX_SLOT and f is not hole and live(f)
                     and s in (f.get("eligible") or [])), None)
    best, via, top = None, None, 0.0
    for b in rows:
        if b.get("slotId") != BENCH_SLOT or not live(b):
            continue
        elig = b.get("eligible") or []
        if s in elig:
            route = None
        elif flex is not None and FLEX_SLOT in elig:
            route = flex
        else:
            continue
        v = key(b)
        if v > 0 and (best is None or v > top or (v == top and route is None and via is not None)):
            best, via, top = b, route, v
    if best is None:
        w = float(wire.get(s) or 0.0)
        if w > 0:
            cover = empty_row(s)
            cover.update({"name": "(free agent)", "status": "", "mean": w, "wire": True})
            rows.append(cover)
            hole["slotId"], hole["_gone"] = BENCH_SLOT, True
        return
    hole["slotId"], hole["_gone"] = BENCH_SLOT, True
    if via is None:
        best["slotId"] = s
    else:
        via["slotId"], best["slotId"] = s, FLEX_SLOT


def _world(base: list[dict], full: list[dict], branch: int, absent: frozenset, active: dict,
           wire: dict[int, float], key) -> list[dict]:
    """The rows of one side in one world. `branch` 0: the manager does not
    act, and the lineup stays as set. 1: the manager fills the holes (starters who
    will score nothing) and changes nothing else. 2: the manager first sets the best
    lineup by `key`, then fills the holes that the news makes."""
    rows = [dict(r) for r in (full if branch == 2 else base)]
    if branch == 0:
        return rows
    known, news = [], []
    for r in rows:
        if not is_starter(r) or not unlocked(r):
            continue
        if r.get("phantom") or active.get(r.get("id"), 1.0) <= 0:
            known.append(r)
        elif r.get("id") in absent:
            news.append(r)
    known.sort(key=lambda r: r["slotId"] == FLEX_SLOT)
    news.sort(key=_kick_order)
    for r in known:
        _fill(rows, r, False, absent, wire, key)
    for r in news:
        _fill(rows, r, True, absent, wire, key)
    return rows


def _side(rows: list[dict], counts: dict[int, int], rates: tuple[float, float], wire: dict[int, float], key,
          mults: dict[str, float], remaining: dict[str, float] | None, corr: dict[str, float],
          seed: str, draws: int) -> dict:
    """One side's worlds: `worlds` are the distinct lineups that take the
    field ({"mu", "var", "sd": {player id: sd}}), and `index` names the world
    of each draw."""
    real = [r for r in rows if not r.get("phantom") and r.get("slotId") != IR_SLOT and r.get("id") is not None]
    k_hole = min(1.0, max(0.0, float(rates[0])))
    k_up = min(k_hole, max(0.0, float(rates[1])))
    base = [dict(r) for r in real]
    for s, n in counts.items():
        if int(s) in (BENCH_SLOT, IR_SLOT):
            continue
        base += [empty_row(int(s)) for _ in range(int(n) - sum(1 for r in real if r.get("slotId") == int(s)))]
    full = best_lineup(real, counts, key) if k_up > 0 else base
    active = {r["id"]: p_active(r) for r in real}
    plain = {r["id"]: {k: v for k, v in r.items() if k not in _MIXTURE_KEYS} for r in real}
    mom = {i: row_moments(r, mults, remaining) for i, r in plain.items()}
    pairs: dict[tuple, float] = {}
    if corr:
        ids = list(plain)
        for a in range(len(ids)):
            for b in range(a + 1, len(ids)):
                rho = _rho(plain[ids[a]], plain[ids[b]], corr)
                if rho:
                    pairs[(ids[a], ids[b])] = rho
    unsure = sorted((i for i, p in active.items() if 0 < p < 1), key=str)
    us = {i: _strata(f"{seed}|{i}", draws) for i in unsure}
    flag = _strata(f"{seed}|branch", draws)
    seen: dict[tuple, int] = {}
    by_sig: dict[tuple, int] = {}
    worlds: list[dict] = []
    index: list[int] = []
    for d in range(draws):
        absent = frozenset(i for i in unsure if us[i][d] >= active[i])
        branch = 2 if flag[d] < k_up else (1 if flag[d] < k_hole else 0)
        wk = (branch, absent)
        if wk not in seen:
            sd: dict = {}
            mu = var = 0.0
            sig = []
            for r in _world(base, full, branch, absent, active, wire, key):
                if not is_starter(r):
                    continue
                i = r.get("id")
                if r.get("wire"):
                    m = float(r["mean"])
                    s = player_sd(r.get("pos", "?"), m)
                elif r.get("phantom") or active.get(i, 1.0) <= 0 or (unlocked(r) and i in absent):
                    m = s = 0.0
                else:
                    m, s = mom[i]
                    sd[i] = s
                mu += m
                var += s * s
                sig.append((r["slotId"], str(i), round(m, 4)))
            for (a, b), rho in pairs.items():
                if a in sd and b in sd:
                    var += 2.0 * rho * sd[a] * sd[b]
            st = tuple(sorted(sig))
            if st not in by_sig:
                by_sig[st] = len(worlds)
                worlds.append({"mu": mu, "var": max(var, 0.0), "sd": sd})
            seen[wk] = by_sig[st]
        index.append(seen[wk])
    return {"worlds": worlds, "index": index, "plain": plain}


def kickoff_view(me: list[dict], opp: list[dict], counts: dict[int, int],
                 me_rates: tuple[float, float] = (1.0, 1.0), opp_rates: tuple[float, float] = (1.0, 1.0),
                 wire_me: dict[int, float] | None = None, wire_opp: dict[int, float] | None = None,
                 mults: dict[str, float] | None = None, remaining: dict[str, float] | None = None,
                 corr: dict[str, float] | None = None, seed: str = "", draws: int = KICKOFF_DRAWS,
                 me_key=mean_rank, opp_key=espn_rank) -> dict:
    """P(we outscore them) with the lineups that will play at kickoff, in
    win_prob()'s keys (2026-12-14).

    Each of `draws` worlds decides who is active on both rosters (p_active)
    and how far each manager acts before the locks. `rates` is (k_hole,
    k_up), measured for this league and this hour of the week
    (espncli.dynamics.rates): with probability k_up the manager sets the best
    lineup and fills every hole the news makes; with k_hole - k_up the manager only
    fills holes; else the lineup stays as it is set now. We are (1, 1):
    lineup-watch --fix fills a hole on sight and applies a swap whose `d_net`
    is +1 or more, and the lineup routine sets the best lineup by this
    model's mean. For holes that is measured: in
    the 6 weeks of 2026 with a hole in our lineup at Tuesday 6 PM we gained
    74.9 points against 74.6 open (research/horizon_backtest.py, `ours`). For
    upgrades it has no test yet, because the replay ranks by ESPN's
    projection and we rank by the blended mean. `wire` is the best
    free agent by slot, the cover for a hole that the roster cannot fill. A
    world is a pair of lineups of players who play or score nothing, so in a
    world the margin is normal and P(win) is one erf, with the same spreads
    and same-game correlations as win_prob(). The answer is the mean over
    the worlds; `sd_me`, `sd_opp` and `sd_diff` include the spread between
    worlds.

    After the last lock every rate is 0 by measurement and no player is left
    to draw, so with points on the board for each starter this is win_prob()
    of the lineups as set. Between a kickoff and ESPN's first points for a
    player the two can differ: win_prob() still holds a locked starter with a
    `p_play` as a mixture with his cover, and here a locked player with no
    ruling tag is active (p_active). On the week 15 rosters of 2026-12-14
    with every starter locked and no points that was 0.010 on average and
    0.023 at most (research/kickoff_clock.py)."""
    mults = mults or {}
    corr = corr or {}
    a = _side(me, counts, me_rates, wire_me or {}, me_key, mults, remaining, corr, f"{seed}|me", draws)
    b = _side(opp, counts, opp_rates, wire_opp or {}, opp_key, mults, remaining, corr, f"{seed}|opp", draws)
    cross: dict[tuple, float] = {}
    if corr:
        for i, ra in a["plain"].items():
            for j, rb in b["plain"].items():
                rho = _rho(ra, rb, corr)
                if rho:
                    cross[(i, j)] = rho
    tally: dict[tuple[int, int], int] = {}
    for i, j in zip(a["index"], b["index"], strict=True):
        tally[(i, j)] = tally.get((i, j), 0) + 1
    p = m1 = m2 = 0.0
    for (i, j), n in tally.items():
        wa, wb = a["worlds"][i], b["worlds"][j]
        cov = sum(rho * wa["sd"][x] * wb["sd"][y] for (x, y), rho in cross.items() if x in wa["sd"] and y in wb["sd"])
        var = max(wa["var"] + wb["var"] - 2.0 * cov, 0.0)
        d = wa["mu"] - wb["mu"]
        w = n / draws
        p += w * (phi(d / math.sqrt(var)) if var > 0 else (0.5 if d == 0 else float(d > 0)))
        m1 += w * d
        m2 += w * (var + d * d)

    def total(side: dict) -> tuple[float, float]:
        mu = sum(side["worlds"][i]["mu"] for i in side["index"]) / draws
        sq = sum(side["worlds"][i]["var"] + side["worlds"][i]["mu"] ** 2 for i in side["index"]) / draws
        return mu, math.sqrt(max(sq - mu * mu, 0.0))

    (mu_me, sd_me), (mu_opp, sd_opp) = total(a), total(b)
    return {"p": round(p, 3), "mu_me": round(mu_me, 1), "sd_me": round(sd_me, 1), "mu_opp": round(mu_opp, 1),
            "sd_opp": round(sd_opp, 1), "margin": round(m1, 1), "sd_diff": round(math.sqrt(max(m2 - m1 * m1, 0.0)), 1),
            "view": "kickoff", "worlds": [len(a["worlds"]), len(b["worlds"])]}


def branch_points(rows: list[dict], counts: dict[int, int], wire: dict[int, float] | None = None,
                  key=mean_rank) -> tuple[float, float, float]:
    """(as set, holes filled, best lineup): the points by `key` of the three
    lineups that kickoff_view() mixes, with nobody absent but the players who
    cannot play (p_active 0). espncli.dynamics measures the rates on these:
    the second minus the first is what filling holes is worth, the third
    minus the second what the upgrades are worth."""
    real = [r for r in rows if not r.get("phantom") and r.get("slotId") != IR_SLOT and r.get("id") is not None]
    base = [dict(r) for r in real]
    for s, n in counts.items():
        if int(s) in (BENCH_SLOT, IR_SLOT):
            continue
        base += [empty_row(int(s)) for _ in range(int(n) - sum(1 for r in real if r.get("slotId") == int(s)))]
    full = best_lineup(real, counts, key)
    active = {r["id"]: p_active(r) for r in real}
    out = []
    for branch in (0, 1, 2):
        total = 0.0
        for r in _world(base, full, branch, frozenset(), active, wire or {}, key):
            if not is_starter(r):
                continue
            if r.get("wire"):
                total += float(r["mean"])
            elif not r.get("phantom") and active.get(r.get("id"), 1.0) > 0:
                total += key(r)
        out.append(total)
    return out[0], out[1], max(out[2], out[1])
