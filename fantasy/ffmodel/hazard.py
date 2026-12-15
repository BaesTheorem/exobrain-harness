"""hazard: the chance that a player with no injury tag does not play, measured.

`ffmodel.injury` prices a player who is on the injury report. A forecast
made days before kickoff also needs the players who are not on it: some get
hurt in practice or are ruled out for an injury from the last game, and a
small number are scratched with no warning. nflverse keeps only the final
report of each week, so the tag a player had on Tuesday is in no archive.
This table uses what is there: who took snaps, the final reports, and the
kickoff projections.

`out` = no offensive snap that week (a kicker: no special-teams snap), for
any team. Two parts are measured, and neither counts a player who sat for a
reason that was known (injured reserve, a backup who went back to the
bench): the first part needs a line on the injury report, the second a
projection at kickoff.

    report     P(on the week's final injury report and out), for a
               player who came out of the team's last game as a regular: 40%
               of the offensive snaps in it (a kicker: a kick) and no less
               than half the player's usual share. 2016-2025.
    surprise   P(out) for a player whom Sleeper projected for 3 points or
               more at kickoff and who was not on the final report.
               2022-2025.

A player with no tag has hazard `report + surprise` before the final report
for that game is out, and `surprise` after it. The first number is an upper
limit for a Tuesday: ESPN tags part of the last game's injuries by then,
and those players take `ffmodel.injury`'s number in its place. The daily
status log (espncli/oddslog.py, forecasts/status-<season>.jsonl, written by
bin/lineup-watch) keeps each day's tags from 2026-12-14 on, so the real
number can be measured.

`classes` splits `report` by what the last game showed: H was not on that
week's report, HL was on it, E played less than half the usual share (an
early exit; P(out) whatever the report says), M missed it (P(out)). The
lineup model does not read them.

    build()                 write ffmodel/hazard_table.json
    load()                  read it
    lookup(table, pos, final)   P(out) for a player with no tag
    check()                 the earlier seasons' rates against the later ones

INVARIANTS
- Aggregate counts only; the table is tracked so a fresh clone reads the
  same numbers.
- A cell with fewer than MIN_N rows falls back to the all-position cell.
- A team defense has no hazard. Read-only against every source.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TABLE = HERE / "hazard_table.json"
SEASONS = tuple(range(2016, 2026))
PROJ_SEASONS = (2022, 2023, 2024, 2025)
POSITIONS = ("QB", "RB", "WR", "TE", "K")
MIN_N = 400
REGULAR_PCT, REGULAR_LOOKBACK = 0.40, 6      # ffmodel.injury's regular contributor
EXIT_SHARE = 0.5                             # below this share of the usual snaps the last game was an early exit
MIN_PROJ = 3.0                               # a projection at kickoff that says the player is expected to play


def _frame(seasons: tuple[int, ...] = SEASONS):
    """One row per regular contributor and week the team plays: season, week,
    pos, out, played_prev, exit_prev, listed_prev, listed_now."""
    import nflreadpy as nfl  # noqa: PLC0415 -- heavy, build path only
    import polars as pl  # noqa: PLC0415

    key = ["season", "team", "pid"]
    raw = nfl.load_snap_counts(seasons=list(seasons)).filter(pl.col("game_type") == "REG").with_columns(
        pl.col("position").replace({"FB": "RB", "HB": "RB"}).alias("pos"))
    raw = raw.filter(pl.col("pos").is_in(list(POSITIONS))).select(
        [pl.col("season").cast(pl.Int64), pl.col("week").cast(pl.Int64), "team", pl.col("pfr_player_id").alias("pid"),
         "pos", "offense_snaps", "offense_pct", "st_snaps"])
    snaps = raw.group_by(["season", "week", "team", "pid"]).agg(
        pl.col("pos").first(), pl.col("offense_snaps").sum(), pl.col("offense_pct").max(), pl.col("st_snaps").sum())
    snaps = snaps.with_columns(
        pl.when(pl.col("pos") == "K").then(pl.col("st_snaps") > 0).otherwise(pl.col("offense_snaps") > 0).alias("played"),
        pl.when(pl.col("pos") == "K").then(pl.col("st_snaps") > 0)
        .otherwise(pl.col("offense_pct") >= REGULAR_PCT).alias("regular"))
    # g: the team's game number in the season, so "the game before" skips a bye.
    games = snaps.select(["season", "team", "week"]).unique().sort(["season", "team", "week"]).with_columns(
        pl.col("week").rank("ordinal").over(["season", "team"]).cast(pl.Int64).alias("g"))
    snaps = snaps.join(games, on=["season", "team", "week"])
    cand = pl.concat([snaps.filter(pl.col("regular")).select([*key, "pos", (pl.col("g") + k).alias("g")])
                      for k in range(1, REGULAR_LOOKBACK + 1)]).unique([*key, "g"])
    cand = cand.join(games, on=["season", "team", "g"])          # only games the team played
    # The game before: played or not, and at what share of the usual snaps.
    prev = snaps.select([*key, (pl.col("g") + 1).alias("g"), pl.col("played").alias("played_prev"),
                         pl.col("offense_pct").alias("pct_prev"), pl.col("week").alias("week_prev")])
    usual = pl.concat([snaps.filter(pl.col("played")).select([*key, (pl.col("g") + k).alias("g"), "offense_pct"])
                       for k in range(2, REGULAR_LOOKBACK + 1)]).group_by([*key, "g"]).agg(
        pl.col("offense_pct").mean().alias("usual"))
    week_prev = games.select(["season", "team", (pl.col("g") + 1).alias("g"), pl.col("week").alias("team_week_prev")])
    out = snaps.filter(pl.col("played")).select(["season", "week", "pid"]).unique().with_columns(pl.lit(True).alias("plays"))
    df = cand.join(prev, on=[*key, "g"], how="left").join(usual, on=[*key, "g"], how="left").join(
        week_prev, on=["season", "team", "g"], how="left").join(out, on=["season", "week", "pid"], how="left")
    ids = nfl.load_ff_playerids().select(["gsis_id", "pfr_id"]).filter(
        pl.col("pfr_id").is_not_null() & pl.col("gsis_id").is_not_null()).unique("pfr_id")
    inj = nfl.load_injuries(seasons=list(seasons)).filter(pl.col("game_type") == "REG").select(
        [pl.col("season").cast(pl.Int64), pl.col("week").cast(pl.Int64), "gsis_id"]).unique().join(
        ids, on="gsis_id", how="inner").select(["season", "week", pl.col("pfr_id").alias("pid")]).unique()
    now = inj.with_columns(pl.lit(True).alias("listed_now"))
    before = inj.rename({"week": "team_week_prev"}).with_columns(pl.lit(True).alias("listed_prev"))
    df = df.join(now, on=["season", "week", "pid"], how="left").join(
        before, on=["season", "team_week_prev", "pid"], how="left")
    return df.with_columns(
        (~pl.col("plays").fill_null(False)).alias("out"),
        pl.col("played_prev").fill_null(False),
        pl.col("listed_now").fill_null(False), pl.col("listed_prev").fill_null(False),
        (pl.col("played_prev").fill_null(False) & pl.col("usual").is_not_null() & (pl.col("pos") != "K")
         & (pl.col("pct_prev") < EXIT_SHARE * pl.col("usual"))).alias("exit_prev"),
        (pl.when(pl.col("pos") == "K").then(pl.col("played_prev").fill_null(False))
         .otherwise(pl.col("pct_prev").fill_null(0.0) >= REGULAR_PCT)).alias("regular_prev"),
    ).filter(pl.col("g") > 1).select(["season", "week", "pid", "pos", "out", "played_prev", "regular_prev", "exit_prev",
                                      "listed_prev", "listed_now"])


def _projected(seasons: tuple[int, ...] = PROJ_SEASONS):
    """One row per player whom Sleeper projected for MIN_PROJ or more at
    kickoff: season, week, pos, out, listed_now."""
    import nflreadpy as nfl  # noqa: PLC0415
    import polars as pl  # noqa: PLC0415

    sys.path.insert(0, str(HERE.parent))
    from ffmodel import nflraw  # noqa: PLC0415

    proj = nflraw.sleeper_weeks(list(seasons)).filter(
        pl.col("gsis_id").is_not_null() & pl.col("pos").is_in(list(POSITIONS)) & (pl.col("proj") >= MIN_PROJ)).select(
        [pl.col("season").cast(pl.Int64), pl.col("week").cast(pl.Int64), "gsis_id", "pos"]).unique(["season", "week", "gsis_id"])
    ids = nfl.load_ff_playerids().select(["gsis_id", "pfr_id"]).filter(
        pl.col("pfr_id").is_not_null() & pl.col("gsis_id").is_not_null()).unique("gsis_id")
    snaps = nfl.load_snap_counts(seasons=list(seasons)).filter(pl.col("game_type") == "REG").select(
        [pl.col("season").cast(pl.Int64), pl.col("week").cast(pl.Int64), pl.col("pfr_player_id").alias("pfr_id"),
         "offense_snaps", "st_snaps"]).group_by(["season", "week", "pfr_id"]).agg(
        pl.col("offense_snaps").sum(), pl.col("st_snaps").sum())
    weeks = snaps.select(["season", "week"]).unique()            # weeks the snap file covers
    inj = nfl.load_injuries(seasons=list(seasons)).filter(pl.col("game_type") == "REG").select(
        [pl.col("season").cast(pl.Int64), pl.col("week").cast(pl.Int64), "gsis_id"]).unique().with_columns(
        pl.lit(True).alias("listed_now"))
    df = proj.join(weeks, on=["season", "week"]).join(ids, on="gsis_id").join(
        snaps, on=["season", "week", "pfr_id"], how="left").join(inj, on=["season", "week", "gsis_id"], how="left")
    return df.with_columns(
        pl.col("listed_now").fill_null(False),
        pl.when(pl.col("pos") == "K").then(pl.col("st_snaps").fill_null(0) == 0)
        .otherwise(pl.col("offense_snaps").fill_null(0) == 0).alias("out")).select(["season", "week", "pos", "out", "listed_now"])


def _cell(df, col: str = "out") -> dict:
    from .injury import wilson  # noqa: PLC0415

    n = df.height
    k = int(df[col].sum()) if n else 0
    return {"n": n, "p_out": round(k / n, 4) if n else None, "ci": wilson(k, n)}


def _cells(df, proj) -> dict:
    import polars as pl  # noqa: PLC0415

    df = df.with_columns((pl.col("out") & pl.col("listed_now")).alias("out_listed"))
    out: dict = {}
    for pos in (*POSITIONS, "ALL"):
        sub = df if pos == "ALL" else df.filter(pl.col("pos") == pos)
        pr = proj if pos == "ALL" else proj.filter(pl.col("pos") == pos)
        steady = sub.filter(pl.col("regular_prev") & ~pl.col("exit_prev"))
        report = _cell(steady, "out_listed")
        surprise = _cell(pr.filter(~pl.col("listed_now")))
        both = None if report["p_out"] is None or surprise["p_out"] is None else round(report["p_out"] + surprise["p_out"], 4)
        out[pos] = {
            "report": report, "surprise": surprise, "tuesday": both,
            "classes": {"H": _cell(steady.filter(~pl.col("listed_prev")), "out_listed"),
                        "HL": _cell(steady.filter(pl.col("listed_prev")), "out_listed"),
                        "E": _cell(sub.filter(pl.col("exit_prev"))), "M": _cell(sub.filter(~pl.col("played_prev")))},
            "projected_and_listed": _cell(pr.filter(pl.col("listed_now"))),
        }
    return out


def build(path: Path = TABLE) -> dict:
    import polars as pl  # noqa: PLC0415

    df, proj = _frame(), _projected()
    cut, cut_p = 2023, 2024
    train = _cells(df.filter(pl.col("season") < cut), proj.filter(pl.col("season") < cut_p))
    test = _cells(df.filter(pl.col("season") >= cut), proj.filter(pl.col("season") >= cut_p))
    rows = []
    for pos in (*POSITIONS, "ALL"):
        for part in ("report", "surprise"):
            a, b = train[pos][part], test[pos][part]
            rows.append({"pos": pos, "part": part, "p_train": a["p_out"], "n_train": a["n"], "p_test": b["p_out"],
                         "n_test": b["n"], "ci_test": b["ci"],
                         "inside": bool(a["p_out"] is not None and b["ci"][0] <= a["p_out"] <= b["ci"][1])})
    out = {"built_from": f"nflverse snap counts and injury reports {SEASONS[0]}-{SEASONS[-1]}; Sleeper kickoff "
                         f"projections {PROJ_SEASONS[0]}-{PROJ_SEASONS[-1]}",
           "pos": _cells(df, proj),
           "holdout": {"report": f"{SEASONS[0]}-{cut - 1} against {cut}-{SEASONS[-1]}",
                       "surprise": f"{PROJ_SEASONS[0]}-{cut_p - 1} against {cut_p}-{PROJ_SEASONS[-1]}", "cells": rows}}
    path.write_text(json.dumps(out, indent=1) + "\n")
    return out


def load(path: Path = TABLE) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def lookup(table: dict, pos: str, final: bool) -> float:
    """P(out) for a player with no injury tag: `surprise` once the final
    report for that game is out, `report + surprise` before it. 0 for a team
    defense and when the table is missing."""
    if pos == "D/ST":
        return 0.0
    cells = table.get("pos") or {}
    total = 0.0
    for part in (("surprise",) if final else ("report", "surprise")):
        for key in (pos, "ALL"):
            c = (cells.get(key) or {}).get(part)
            if c and c["n"] >= MIN_N and c.get("p_out") is not None:
                total += float(c["p_out"])
                break
    return round(total, 4)


def check() -> list[dict]:
    return (load().get("holdout") or {}).get("cells") or []


if __name__ == "__main__":
    sys.path.insert(0, str(HERE.parent))
    t = build()
    for pos, c in t["pos"].items():
        cl = "  ".join(f"{k} {v['p_out']} (n {v['n']})" for k, v in c["classes"].items())
        print(f"{pos:4} report {c['report']['p_out']} (n {c['report']['n']})  surprise {c['surprise']['p_out']} "
              f"(n {c['surprise']['n']})  tuesday {c['tuesday']}  | {cl} | projected and listed {c['projected_and_listed']['p_out']}")
    for r in t["holdout"]["cells"]:
        print(f"  holdout {r['pos']:4} {r['part']:8} train {r['p_train']} (n {r['n_train']})  test {r['p_test']} "
              f"(n {r['n_test']}, 95% CI {r['ci_test']}) {'inside' if r['inside'] else 'OUTSIDE'}")
