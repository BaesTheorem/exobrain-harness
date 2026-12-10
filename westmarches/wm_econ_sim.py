#!/usr/bin/env python3
"""wm-econ-sim: compare leveling and reward schemes for a multi-GM West Marches.

Simulates one year of open-table play. A pool of players with different
attendance habits signs up for the sessions that a few GMs run each week.
Seats go first to whoever played least recently, a party must fit inside a
level band, characters can die (raise if they can pay, else a replacement),
and players leave and join. For each leveling scheme the run reports the
level spread of active characters, how often a player who wanted a seat got
none, and how much gold a character had earned when it reached a level.

Sources for the fixed numbers:
- PHB_XP: PHB p.15 "Character Advancement" (5etools 2014 gendata-tables.json).
- DMG_DAY_XP: DMG p.84 "Adventuring Day XP" (same file).
- WMG_*: the 5e reward table on westmarches.games/guide/dnd-5e-west-marches
  ("For every 30 minutes played, everyone on the adventure earns the XP and
  gold for its tier").
- RAISE_COST: Adventurers League DM's Guide v14.0 NPC service price for
  raise dead (1,000 gp).
Everything else is an assumption with a flag.

INVARIANTS
- PHB_XP and DMG_DAY_XP match the 2014 tables above.
- A run is deterministic for a given --seed.
- A character's level never exceeds 20 and never drops except by replacement.
"""

from __future__ import annotations

import argparse
import random
import statistics
from dataclasses import dataclass, field

PHB_XP = [0, 300, 900, 2700, 6500, 14000, 23000, 34000, 48000, 64000,
          85000, 100000, 120000, 140000, 165000, 195000, 225000, 265000,
          305000, 355000]
DMG_DAY_XP = [300, 600, 1200, 1700, 3500, 4000, 5000, 6000, 7500, 9000,
              10500, 11500, 13500, 15000, 18000, 20000, 25000, 27000,
              30000, 40000]
# westmarches.games tiers: (min level, max level, XP per 30 min, gp per 30 min)
WMG_TIERS = [(1, 3, 100, 20), (2, 5, 200, 50), (4, 7, 400, 90),
             (6, 9, 500, 150), (8, 11, 600, 220), (9, 14, 800, 350),
             (11, 16, 1000, 440), (13, 18, 1200, 700), (15, 20, 1400, 790),
             (17, 20, 1600, 1000)]
RAISE_COST = 1000
# Sessions needed to gain each level, from level 1 to 2 onward. It totals
# 41 sessions to level 13, the same total as the Taverna player guide.
EXPEDITION_COST = [1, 2, 2, 3, 3, 3, 4, 4, 4, 5, 5, 5, 5, 5, 5, 5, 5, 5, 5]

SCHEMES = ("per-session", "time-xp", "expeditions", "gm-xp",
           "time-xp+catchup", "expeditions+catchup", "keystone-hybrid")
CLASSES = {  # name: (share of pool, chance to want a session, chance of a 2nd)
    "regular": (0.30, 0.95, 0.25),
    "semi": (0.40, 0.50, 0.0),
    "occasional": (0.30, 0.25, 0.0),
}


def level_for_xp(xp: float) -> int:
    level = 1
    for i, need in enumerate(PHB_XP):
        if xp >= need:
            level = i + 1
    return min(level, 20)


def tier_for(median_level: float) -> tuple[int, int, int, int]:
    fits = [t for t in WMG_TIERS if t[0] <= median_level <= t[1]]
    return min(fits, key=lambda t: abs((t[0] + t[1]) / 2 - median_level))


@dataclass
class PC:
    level: int = 1
    xp: float = 0.0
    sessions_at_level: float = 0.0
    gold: float = 0.0
    gold_earned: float = 0.0


@dataclass
class Player:
    pid: int
    klass: str
    joined: int
    pc: PC = field(default_factory=PC)
    last_played: int = -99
    sessions: int = 0
    wanted: int = 0
    got: int = 0
    gold_at: dict[int, float] = field(default_factory=dict)


@dataclass
class Config:
    scheme: str
    band: int
    players: int = 24
    gms: int = 4
    gm_rate: float = 0.75
    seats: int = 6
    quorum: int = 3
    hours: float = 3.5
    p_death: float = 0.04
    weekly_churn: float = 1 / 78
    replace_rule: str = "half"
    gm_spread: float = 0.35
    weeks: int = 52
    caps: tuple[tuple[int, int], ...] = ((0, 20),)
    newcomer_start: str = "one"
    p_recover: float = 1.0


def cap_at(cfg: Config, week: int) -> int:
    """Season level cap in force at a week: the last (start week, cap) pair reached."""
    cap = 20
    for start, value in cfg.caps:
        if week >= start:
            cap = value
    return cap


def new_player(pid: int, week: int, rng: random.Random) -> Player:
    r = rng.random()
    acc = 0.0
    for name, (share, _, _) in CLASSES.items():
        acc += share
        if r <= acc:
            return Player(pid, name, week)
    return Player(pid, "occasional", week)


def award(cfg: Config, p: Player, party_median: float, gm_mult: float,
          active_median: float, rng: random.Random, cap: int = 20) -> None:
    pc = p.pc
    start_level = pc.level
    units = cfg.hours * 2
    _, _, t_xp, t_gp = tier_for(party_median)
    behind = pc.level <= active_median - 2
    base = cfg.scheme.split("+")[0]
    gold = t_gp * units
    if base == "per-session":
        pc.level = min(20, pc.level + 1)
    elif base == "time-xp":
        mult = 2.0 if ("catchup" in cfg.scheme and behind) else 1.0
        pc.xp += t_xp * units * mult
        pc.level = max(pc.level, level_for_xp(pc.xp))
    elif base in ("expeditions", "keystone-hybrid"):
        step = 2.0 if (("catchup" in cfg.scheme or base == "keystone-hybrid") and behind) else 1.0
        if base == "keystone-hybrid" and rng.random() < 0.35:
            step += 0.5  # a cleared site or first discovery adds half a session's credit
        pc.sessions_at_level += step
        while pc.level < 20 and pc.sessions_at_level >= EXPEDITION_COST[pc.level - 1]:
            pc.sessions_at_level -= EXPEDITION_COST[pc.level - 1]
            pc.level += 1
    elif base == "gm-xp":
        noise = max(0.2, rng.gauss(1.0, 0.3))
        pc.xp += DMG_DAY_XP[pc.level - 1] * 0.5 * gm_mult * noise
        pc.level = max(pc.level, level_for_xp(pc.xp))
        gold *= gm_mult * noise
    if pc.level > max(cap, start_level):
        # At the season cap: progress past it is not banked.
        pc.level = max(cap, start_level)
        pc.xp = PHB_XP[pc.level - 1]
        pc.sessions_at_level = 0.0
    if base != "time-xp" and base != "gm-xp":
        pc.xp = max(pc.xp, PHB_XP[pc.level - 1])
    pc.gold += gold
    pc.gold_earned += gold
    for mark in (5, 11):
        if pc.level >= mark and mark not in p.gold_at:
            p.gold_at[mark] = pc.gold_earned


def season_floor(cap: int) -> int:
    """Start level for a new character in a capped season: four below the cap."""
    return max(1, cap - 4) if cap < 20 else 1


def replace_pc(cfg: Config, pc: PC, cap: int = 20) -> PC:
    if cfg.replace_rule == "half":
        level = max(1, pc.level // 2)
    elif cfg.replace_rule == "minus2":
        level = max(1, pc.level - 2)
    elif cfg.replace_rule == "floor":
        level = min(pc.level, season_floor(cap))
    else:
        level = 1
    return PC(level=level, xp=PHB_XP[level - 1])


def run(cfg: Config, seed: int) -> dict[str, float]:
    rng = random.Random(seed)
    gm_mult = [max(0.3, rng.lognormvariate(0, cfg.gm_spread)) for _ in range(cfg.gms)]
    players = [new_player(i, 0, rng) for i in range(cfg.players)]
    next_id = cfg.players
    retired: list[Player] = []
    held = cancelled = deaths = raises = 0
    snapshots: dict[int, list[int]] = {}

    for week in range(cfg.weeks):
        # Churn: a leaver is replaced by a newcomer at level 1.
        for i, p in enumerate(players):
            if rng.random() < cfg.weekly_churn:
                retired.append(p)
                players[i] = new_player(next_id, week, rng)
                if cfg.newcomer_start == "floor":
                    start = season_floor(cap_at(cfg, week))
                    players[i].pc = PC(level=start, xp=PHB_XP[start - 1])
                next_id += 1
        active_levels = [p.pc.level for p in players]
        active_median = statistics.median(active_levels)

        tokens: list[tuple[int, float, Player]] = []
        for p in players:
            _, p_want, p_second = CLASSES[p.klass]
            if rng.random() < p_want:
                tokens.append((0, -(week - p.last_played) + rng.random(), p))
                if rng.random() < p_second:
                    tokens.append((1, -(week - p.last_played) + rng.random(), p))
        tokens.sort(key=lambda t: (t[0], t[1]))
        n_sessions = sum(1 for _ in range(cfg.gms) if rng.random() < cfg.gm_rate)
        tables: list[list[Player]] = [[] for _ in range(n_sessions)]
        gm_of = rng.sample(range(cfg.gms), n_sessions) if n_sessions else []
        bounced: list[Player] = []
        for _, _, p in tokens:
            p.wanted += 1
            lvl = p.pc.level
            best = None
            for t in tables:
                if len(t) >= cfg.seats or p in t:
                    continue
                levels = [q.pc.level for q in t] + [lvl]
                if max(levels) - min(levels) > cfg.band:
                    continue
                if best is None or len(t) > len(best):
                    best = t
            if best is None:
                bounced.append(p)
            else:
                best.append(p)
        for t, g in zip(tables, gm_of, strict=True):
            if len(t) < cfg.quorum:
                if t:
                    cancelled += 1
                continue
            held += 1
            party_median = statistics.median(q.pc.level for q in t)
            for q in t:
                q.got += 1
                q.sessions += 1
                q.last_played = week
                if rng.random() < cfg.p_death:
                    deaths += 1
                    # No draw at p_recover 1.0, so older seeds reproduce exactly.
                    recovered = cfg.p_recover >= 1.0 or rng.random() < cfg.p_recover
                    if recovered and q.pc.gold >= RAISE_COST:
                        q.pc.gold -= RAISE_COST
                        raises += 1
                    else:
                        q.pc = replace_pc(cfg, q.pc, cap_at(cfg, week))
                        continue
                award(cfg, q, party_median, gm_mult[g], active_median, rng,
                      cap_at(cfg, week))
        if week + 1 in (13, 26, 52):
            snapshots[week + 1] = sorted(p.pc.level for p in players)

    everyone = players + retired
    out: dict[str, float] = {"held": held, "cancelled": cancelled,
                             "deaths": deaths, "raises": raises}
    for wk, levels in snapshots.items():
        q = statistics.quantiles(levels, n=10)
        out[f"p10_w{wk}"] = q[0]
        out[f"p50_w{wk}"] = statistics.median(levels)
        out[f"p90_w{wk}"] = q[-1]
    for klass in CLASSES:
        grp = [p for p in players if p.klass == klass and p.joined == 0]
        if grp:
            out[f"lvl_{klass}"] = statistics.median(p.pc.level for p in grp)
            want = sum(p.wanted for p in grp)
            out[f"miss_{klass}"] = 1 - sum(p.got for p in grp) / want if want else 0.0
    new = [p for p in everyone if p.joined > 0]
    want = sum(p.wanted for p in new)
    out["miss_newcomer"] = 1 - sum(p.got for p in new) / want if want else 0.0
    for mark in (5, 11):
        vals = [p.gold_at[mark] for p in everyone if mark in p.gold_at]
        out[f"gold_at_L{mark}"] = statistics.median(vals) if vals else float("nan")
    return out


def summarize(cfg: Config, reps: int, seed: int) -> dict[str, float]:
    rows = [run(cfg, seed + r) for r in range(reps)]
    keys = dict.fromkeys(k for r in rows for k in r)  # union, first-seen order
    out: dict[str, float] = {}
    for k in keys:
        vals = [r[k] for r in rows if k in r and r[k] == r[k]]  # r[k] == r[k] drops NaN
        out[k] = statistics.fmean(vals) if vals else float("nan")
    return out


def trio(s: dict[str, float], w: int) -> str:
    return f"{s[f'p10_w{w}']:.1f}/{s[f'p50_w{w}']:.1f}/{s[f'p90_w{w}']:.1f}"


def main() -> None:
    ap = argparse.ArgumentParser(
        description="Compare leveling and reward schemes for a multi-GM West Marches.")
    ap.add_argument("--reps", type=int, default=200)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--players", type=int, default=24)
    ap.add_argument("--gms", type=int, default=4)
    ap.add_argument("--p-death", type=float, default=0.04)
    ap.add_argument("--replace", choices=("half", "minus2", "floor", "one"), default="half",
                    help="level of a replacement PC: half the old level, old level - 2, "
                         "the season floor (cap - 4), or level 1")
    ap.add_argument("--p-recover", type=float, default=1.0,
                    help="chance the party brings the body back, so a raise is possible")
    ap.add_argument("--schemes", default=",".join(SCHEMES))
    ap.add_argument("--bands", default="3,4,99")
    ap.add_argument("--caps", default="0:20",
                    help="season level caps as week:cap pairs, e.g. 0:5,13:7,26:9,39:11")
    ap.add_argument("--newcomer-start", choices=("one", "floor"), default="one")
    args = ap.parse_args()

    head = ("scheme", "band", "L p10/p50/p90 wk13", "wk26", "wk52",
            "reg/semi/occ lvl", "miss reg/semi/occ/new", "gp@L5", "gp@L11",
            "held", "cancel", "deaths (raised)")
    caps = tuple((int(w), int(c)) for w, c in
                 (pair.split(":") for pair in args.caps.split(",")))
    print(" | ".join(head))
    print(" | ".join("---" for _ in head))
    for scheme in args.schemes.split(","):
        for band in (int(b) for b in args.bands.split(",")):
            cfg = Config(scheme=scheme, band=band, players=args.players,
                         gms=args.gms, p_death=args.p_death,
                         replace_rule=args.replace, caps=caps,
                         newcomer_start=args.newcomer_start,
                         p_recover=args.p_recover)
            s = summarize(cfg, args.reps, args.seed)
            print(" | ".join([
                scheme, "none" if band >= 99 else str(band),
                trio(s, 13), trio(s, 26), trio(s, 52),
                f"{s.get('lvl_regular', 0):.1f}/{s.get('lvl_semi', 0):.1f}/{s.get('lvl_occasional', 0):.1f}",
                "/".join(f"{100 * s.get(k, 0):.0f}%" for k in
                         ("miss_regular", "miss_semi", "miss_occasional", "miss_newcomer")),
                f"{s['gold_at_L5']:.0f}", f"{s['gold_at_L11']:.0f}",
                f"{s['held']:.0f}", f"{s['cancelled']:.0f}",
                f"{s['deaths']:.1f} ({s['raises']:.1f})",
            ]))


if __name__ == "__main__":
    main()
