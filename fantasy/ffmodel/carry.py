"""carry: what the last game says about the next one, measured.

The NFL issues a game status (Out, Doubtful, Questionable) for one game, on
that game's final injury report. ESPN shows the tag of the last game until
its desk has news. So between a team's game and the final report for its
next game, a tag can be the last game's tag, and the lineup model read it
as the status of the coming game. An OUT player counted as certain to sit:
no lineup could hold the player, and the team lost the points. On the week
15 rosters of 2026-12-14 two running backs carried OUT tags from week 14
with ESPN projections of 22.7 and 13.4 for week 15. The model gave their
team 0.236 in a game where it gives 0.352 with this table, both runs on
one minute. A wide receiver who had played through a Questionable tag read
as Questionable for the coming game (0.738), where 0.849 of them play it.

`ffmodel.injury` measures a status that exists. This table measures the
time before it exists, for a regular contributor (ffmodel.hazard's
definition), in three blocks:

    before     The player did not play the team's last game. P(plays the
               next game), by position and by the line that the player had
               on the final report of the game that was missed (status and
               practice). This is what is known on a Monday.
    played     The player was Questionable or Doubtful on the final report
               of the last game and played it. P(plays the next game), by
               position and by that line.
    final      The player did not play the last game. P(plays), by position
               and by the line on the final report of the coming game.
               `ffmodel.injury`'s cells pool these players with the ones who
               played the game before, and those are the larger part:
               Questionable after limited practice is 0.731 there and 0.604
               here.

`before` and `played` each carry one `ratio`: points over Sleeper's pre-game
projection for the rows who played (2022-2025, a projection of 3 or more),
against the same ratio for players on no report. That base is
ffmodel.injury's `clean_ratio`, read from its table, so build that table
first.

What the data showed (build() prints it, and the table keeps it):

- The last report line carries the signal. A player who was Questionable
  and did not play is in the next game 59% of the time, a Doubtful one 52%,
  one who was ruled Out 35%.
- Missed games in a row add little once that line is known (`streak` in
  the table), so the cells do not key on them. A first cut of this table
  planned to. The raw split by streak (0.36, 0.26, 0.22) came from players
  on injured reserve, who are on no report.
- The rate after an Out status stepped up in 2020 (`eras`: 0.267 for
  2016-2019 against 0.352 for 2020-2025). The cells use 2020-2025 only.
- A player who played through a Questionable tag plays the next game 87%
  of the time (n 1,320), and the two halves of 2020-2025 agree (0.866 and
  0.877).
- A player back from a missed game scores 0.916 of the projection (95%
  interval 0.854 to 0.979, n 449). Of the seven splits in `ratio_by`, one
  has an interval that does not hold 0.916 (Doubtful, 1.207 on 47 rows),
  so one ratio serves the block. A player who played through the tag
  scores the projection (0.997, n 634).

    build()                     write ffmodel/carry_table.json
    load()                      read it
    lookup_before(table, pos, status, practice)
    lookup_played(table, pos, status, practice)
    lookup_final(table, pos, status, practice)
                                the best-supported cell, or None
    check()                     the two halves of 2020-2025 against each other

Limits, as measured or as known:
- A player who missed the last game and has no line on its final report
  (injured reserve, a suspension, a healthy scratch) has no cell here, and
  the tag keeps its reading.
- A cell counts every player who had that line. Before the next game ESPN
  moves some of them to injured reserve and clears the tag of others, and a
  row that still shows the tag is what is left. The harness has no record
  of ESPN's tags by day before 2026-12-14, so that selection is not
  measured. The daily status log (espncli/oddslog.py) keeps each tag and
  projection from that date on.
- Between the first practice of the week and the final report, the new
  practice lines move the true chance and a `before` cell does not:
  nflverse keeps only the final report of each week, so the harness had
  no Wednesday line to fit. The cell is the average over that time. The
  `final` cells show the direction of the error: Questionable after no
  practice plays at 0.235 (n 34), and after limited practice at 0.604
  (n 361).
  .cache/official-lines.jsonl keeps each report change with its lines from
  2026-12-14 on (ffmodel.injury.official_cached).
- A Questionable tag on a player who played the last game with no game
  status on its report came after the game. No cell here reads it.
  ffmodel.injury's Questionable cell does, though that cell measures a
  status on a final report.
- The ratios stand on Sleeper's pre-game projection, as ffmodel.injury's
  do. ESPN's Monday projection is a different number.
- The `final` cells carry no ratio. The row keeps the ratio of
  ffmodel.injury's cell.
- ESPN's projection for the week is not an input. A player whom ESPN
  projects for zero scores zero here whatever the chance to play is.

INVARIANTS
- Aggregate counts only; the table is tracked so a fresh clone reads the
  same numbers.
- A cell with fewer than MIN_N rows is never used on its own; the lookup
  falls back to a pooled cell, and to None when no pooled cell has MIN_N.
- Read-only against every source.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TABLE = HERE / "carry_table.json"
ALL_SEASONS = tuple(range(2016, 2026))       # read for `eras`, which shows why the cells start later
SEASONS = tuple(range(2020, 2026))           # the cells
SPLIT = 2023                                 # check(): seasons before it against seasons from it on
POSITIONS = ("QB", "RB", "WR", "TE", "K")
MIN_N = 40                                   # ffmodel.injury's floor for a cell
REGULAR_PCT, REGULAR_LOOKBACK = 0.40, 6      # ffmodel.injury's regular contributor
PRACTICE = {"Did Not Participate In Practice": "DNP", "Limited Participation in Practice": "LP",
            "Full Participation in Practice": "FP"}
STATUS = {"Out": "O", "Doubtful": "D", "Questionable": "Q"}
ESPN_STATUS = {"OUT": "O", "O": "O", "D": "D", "DOUBTFUL": "D", "Q": "Q", "QUESTIONABLE": "Q"}
REPORT_STATUS = {**{k.upper(): v for k, v in STATUS.items()}, **ESPN_STATUS}


def _frame(seasons: tuple[int, ...] = ALL_SEASONS):
    """One row per regular contributor and week the team plays, from game 2
    on: season, week, gsis_id, pos, plays, played_prev, streak (games missed
    in a row before this one: 0, 1, 2, 3 for three or more), status_prev and
    practice_prev (the line on the final report of the team's game before,
    "absent" when the player was not on it), status_now and practice_now."""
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
    df = cand.join(games, on=["season", "team", "g"])            # only games the team played
    for k in (1, 2, 3):
        df = df.join(snaps.select([*key, (pl.col("g") + k).alias("g"), pl.col("played").alias(f"played_{k}")]),
                     on=[*key, "g"], how="left")
    plays = snaps.filter(pl.col("played")).select(["season", "week", "pid"]).unique().with_columns(
        pl.lit(True).alias("plays"))                             # for any team
    week_prev = games.select(["season", "team", (pl.col("g") + 1).alias("g"), pl.col("week").alias("week_prev")])
    df = df.join(plays, on=["season", "week", "pid"], how="left").join(week_prev, on=["season", "team", "g"], how="left")
    ids = nfl.load_ff_playerids().select(["gsis_id", "pfr_id"]).filter(
        pl.col("pfr_id").is_not_null() & pl.col("gsis_id").is_not_null()).unique("pfr_id")
    inj = nfl.load_injuries(seasons=list(seasons)).filter(pl.col("game_type") == "REG").with_columns(
        pl.col("report_status").replace_strict(STATUS, default="none").fill_null("none").alias("status"),
        pl.col("practice_status").replace_strict(PRACTICE, default="none").fill_null("none").alias("practice"),
    ).select([pl.col("season").cast(pl.Int64), pl.col("week").cast(pl.Int64), "gsis_id", "status", "practice"]).unique(
        ["season", "week", "gsis_id"]).join(ids, on="gsis_id", how="inner").select(
        ["season", "week", pl.col("pfr_id").alias("pid"), "status", "practice"]).unique(["season", "week", "pid"])
    df = df.join(inj.rename({"status": "status_now", "practice": "practice_now"}), on=["season", "week", "pid"],
                 how="left").join(
        inj.rename({"week": "week_prev", "status": "status_prev", "practice": "practice_prev"}),
        on=["season", "week_prev", "pid"], how="left")
    df = df.with_columns(
        pl.col("plays").fill_null(False),
        *[pl.col(f"played_{k}").fill_null(False) for k in (1, 2, 3)],
        *[pl.col(c).fill_null("absent") for c in ("status_now", "practice_now", "status_prev", "practice_prev")],
    ).filter(pl.col("g") > 1).join(ids, left_on="pid", right_on="pfr_id", how="left")
    return df.with_columns(
        pl.col("played_1").alias("played_prev"),
        pl.when(pl.col("played_1")).then(0)
        .when(pl.col("played_2") | (pl.col("g") <= 2)).then(1)
        .when(pl.col("played_3") | (pl.col("g") <= 3)).then(2)
        .otherwise(3).alias("streak"),
    ).select(["season", "week", "gsis_id", "pos", "plays", "played_prev", "streak", "status_prev", "practice_prev",
              "status_now", "practice_now"])


def _base():
    """Sleeper's pre-game projection and the points scored, one row per
    season, week and player: ffmodel.injury's `base`, for the same seasons."""
    import polars as pl  # noqa: PLC0415

    from . import nflraw  # noqa: PLC0415
    from .injury import PROJ_SEASONS  # noqa: PLC0415

    proj = nflraw.sleeper_weeks(list(PROJ_SEASONS)).filter(pl.col("gsis_id").is_not_null()).select(
        [pl.col("season").cast(pl.Int64), pl.col("week").cast(pl.Int64), "gsis_id", "proj"])
    pts = nflraw.player_weeks(list(PROJ_SEASONS)).select(
        [pl.col("season").cast(pl.Int64), pl.col("week").cast(pl.Int64), "player_id", "pts"])
    return proj.join(pts, left_on=["season", "week", "gsis_id"], right_on=["season", "week", "player_id"],
                     how="inner").unique(["season", "week", "gsis_id"])


def _ratio(df, clean: float) -> dict:
    """Points over projection for the rows who played with a projection of 3
    or more, against `clean` (the same ratio for players on no report), with
    a 95% interval from the rows' residuals. No ratio under MIN_N rows."""
    import polars as pl  # noqa: PLC0415

    p = df.filter(pl.col("plays") & pl.col("proj").is_not_null() & (pl.col("proj") >= 3))
    n = p.height
    total = float(p["proj"].sum()) if n else 0.0
    if n < MIN_N or total <= 0:
        return {"ratio_n": n}
    r = float(p["pts"].sum()) / total
    se = math.sqrt(float(((p["pts"] - r * p["proj"]) ** 2).sum())) / total
    return {"ratio": round(r / clean, 3), "ratio_n": n,
            "ratio_ci": [round((r - 1.96 * se) / clean, 3), round((r + 1.96 * se) / clean, 3)]}


def _cell(df) -> dict:
    from .injury import wilson  # noqa: PLC0415

    n = df.height
    k = int(df["plays"].sum()) if n else 0
    return {"n": n, "p_play": round(k / n, 3) if n else None, "ci": wilson(k, n)}


def _cells(df, status: str, practice: str) -> dict:
    """`pos|status|practice` -> cell, with "ALL" for every position and "*"
    for every status or practice, as in ffmodel/injury_table.json."""
    import polars as pl  # noqa: PLC0415

    out: dict = {}
    for pos in (*POSITIONS, "ALL"):
        sub = df if pos == "ALL" else df.filter(pl.col("pos") == pos)
        for st in ("O", "D", "Q", "none", "*"):
            s1 = sub if st == "*" else sub.filter(pl.col(status) == st)
            for pr in ("DNP", "LP", "FP", "none", "*"):
                s2 = s1 if pr == "*" else s1.filter(pl.col(practice) == pr)
                if s2.height:
                    out[f"{pos}|{st}|{pr}"] = _cell(s2)
    return out


def _z(a: dict, b: dict) -> float | None:
    """Two-sample z for the difference of two cells' rates, b minus a."""
    if not a["n"] or not b["n"]:
        return None
    p = (a["p_play"] * a["n"] + b["p_play"] * b["n"]) / (a["n"] + b["n"])
    se = math.sqrt(p * (1 - p) * (1 / a["n"] + 1 / b["n"]))
    return round((b["p_play"] - a["p_play"]) / se, 2) if se else None


def _pair(label: str, a, b) -> dict:
    ca, cb = _cell(a), _cell(b)
    z = _z(ca, cb)
    return {"cell": label, "p_a": ca["p_play"], "n_a": ca["n"], "p_b": cb["p_play"], "n_b": cb["n"], "ci_b": cb["ci"],
            "z": z, "differs": bool(z is not None and abs(z) >= 1.96)}


def build(path: Path = TABLE) -> dict:
    import polars as pl  # noqa: PLC0415

    from . import injury  # noqa: PLC0415

    df = _frame()
    rows = df.height
    df = df.join(_base(), on=["season", "week", "gsis_id"], how="left")
    if df.height != rows:
        raise RuntimeError(f"the projection join changed the row count: {rows} -> {df.height}")
    clean = float(injury.load()["clean_ratio"])
    missed = df.filter(~pl.col("played_prev"))
    listed = missed.filter(pl.col("status_prev") != "absent")       # on the final report of the game that was missed
    now = missed.filter(pl.col("status_now") != "absent")           # on the final report of the coming game
    through = df.filter(pl.col("played_prev") & pl.col("status_prev").is_in(["Q", "D"]))   # played with the tag
    cut = pl.col("season") >= SEASONS[0]
    use, use_now, use_played = listed.filter(cut), now.filter(cut), through.filter(cut)
    eras, streak, hold = [], [], []
    for st in ("O", "D", "Q", "none"):
        a = listed.filter(pl.col("status_prev") == st)
        eras.append(_pair(st, a.filter(~cut), a.filter(cut)))
        b = use.filter(pl.col("status_prev") == st)
        streak.append({"cell": st, "one": _cell(b.filter(pl.col("streak") == 1)), "more": _cell(b.filter(pl.col("streak") >= 2))})
        hold.append({"part": "before", **_pair(st, b.filter(pl.col("season") < SPLIT), b.filter(pl.col("season") >= SPLIT))})
    for st, pr in (("Q", "DNP"), ("Q", "LP"), ("Q", "FP"), ("none", "FP"), ("none", "LP")):
        c = use_now.filter((pl.col("status_now") == st) & (pl.col("practice_now") == pr))
        hold.append({"part": "final", **_pair(f"{st}|{pr}", c.filter(pl.col("season") < SPLIT),
                                               c.filter(pl.col("season") >= SPLIT))})
    q = use_played.filter(pl.col("status_prev") == "Q")
    hold.append({"part": "played", **_pair("Q", q.filter(pl.col("season") < SPLIT), q.filter(pl.col("season") >= SPLIT))})

    def by(frame, col: str, values) -> list[dict]:
        return [{"cell": v, **_ratio(frame.filter(pl.col(col) == v), clean)} for v in values]
    out = {
        "built_from": f"nflverse snap counts and final injury reports {SEASONS[0]}-{SEASONS[-1]}, regular contributors "
                      f"who did not play the team's game before (before, final) or played it with a game status "
                      f"(played); Sleeper projections {injury.PROJ_SEASONS[0]}-{injury.PROJ_SEASONS[-1]} for the ratios",
        "rows": {"missed": missed.filter(cut).height, "before": use.height, "played": use_played.height,
                 "final": use_now.height},
        "clean_ratio": clean,
        "before": {"cells": _cells(use, "status_prev", "practice_prev"), **_ratio(use, clean),
                   "ratio_by": by(use, "status_prev", ("O", "D", "Q")) + by(use, "pos", POSITIONS[:4])},
        "played": {"cells": _cells(use_played, "status_prev", "practice_prev"), **_ratio(use_played, clean),
                   "ratio_by": by(use_played, "pos", POSITIONS[:4])},
        "final": {"cells": _cells(use_now, "status_now", "practice_now")},
        "eras": {"a": f"{ALL_SEASONS[0]}-{SEASONS[0] - 1}", "b": f"{SEASONS[0]}-{SEASONS[-1]}", "cells": eras},
        "streak": {"one": "one game missed", "more": "two or more in a row", "cells": streak},
        "holdout": {"a": f"{SEASONS[0]}-{SPLIT - 1}", "b": f"{SPLIT}-{SEASONS[-1]}", "cells": hold},
    }
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(out, indent=1) + "\n")
    tmp.replace(path)
    return out


def load(path: Path = TABLE) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def _first(cells: dict, keys: tuple[str, ...]) -> dict | None:
    for key in keys:
        c = cells.get(key)
        if c and c["n"] >= MIN_N and c.get("p_play") is not None:
            return {"cell": key, **c}
    return None


def _block_cell(block: dict, pos: str, st: str, pr: str) -> dict | None:
    """The cell of the position, then of all positions, then the same two
    with every practice pooled, with the block's one `ratio`."""
    found = _first(block.get("cells") or {}, (f"{pos}|{st}|{pr}", f"ALL|{st}|{pr}", f"{pos}|{st}|*", f"ALL|{st}|*"))
    return {**found, "ratio": block.get("ratio")} if found else None


def lookup_before(table: dict, pos: str, status: str | None, practice: str | None) -> dict | None:
    """The `before` cell for a player who missed the last game: `status` is
    the game status on that game's final report (the report's word, ESPN's
    tag or a table code; None or "" for a line with no status), `practice`
    the practice code on it. The cell of the position, then of all
    positions, then the same two with every practice pooled, with the
    block's `ratio`. None for a status word that is not a game status, and
    when no cell has MIN_N rows."""
    word = (status or "").strip().upper()
    st = REPORT_STATUS.get(word) if word else "none"
    if st is None:
        return None
    pr = practice if practice in ("DNP", "LP", "FP") else "none"
    return _block_cell(table.get("before") or {}, pos, st, pr)


def lookup_played(table: dict, pos: str, status: str | None, practice: str | None) -> dict | None:
    """The `played` cell for a player who played the last game with a game
    status on its final report: `status` and `practice` are that line, as
    lookup_before() takes them. None unless the status is Questionable or
    Doubtful: a line with no status does not explain a tag, so a tag on
    that player came after the game. The fallbacks are lookup_before()'s."""
    st = REPORT_STATUS.get((status or "").strip().upper())
    if st not in ("Q", "D"):
        return None
    pr = practice if practice in ("DNP", "LP", "FP") else "none"
    return _block_cell(table.get("played") or {}, pos, st, pr)


def lookup_final(table: dict, pos: str, status: str | None, practice: str | None) -> dict | None:
    """The `final` cell for a player who missed the last game and is on the
    final report of the coming game: ESPN's tag and the practice code, as
    ffmodel.injury.lookup() takes them. With a practice code, only a cell
    for that code counts (the position's, then all positions'): the pooled
    cell of a status is far from its DNP cell, so a thin cell goes back to
    the caller, who reads ffmodel.injury's cell for that practice. With no
    practice code, the cell with every practice pooled. None when the
    player is not on the report (no tag and no practice line)."""
    st = ESPN_STATUS.get((status or "").upper())
    pr = practice if practice in ("DNP", "LP", "FP") else None
    if st is None and pr is None:
        return None
    st = st or "none"
    cells = (table.get("final") or {}).get("cells") or {}
    return _first(cells, (f"{pos}|{st}|{pr or '*'}", f"ALL|{st}|{pr or '*'}"))


def check() -> list[dict]:
    return (load().get("holdout") or {}).get("cells") or []


if __name__ == "__main__":
    sys.path.insert(0, str(HERE.parent))
    t = build()
    print(t["built_from"], t["rows"])
    for part in ("before", "played", "final"):
        cells = t[part]["cells"]
        if "ratio_n" in t[part]:
            print(f"{part:6} ratio {t[part].get('ratio')} (n {t[part]['ratio_n']}, 95% CI {t[part].get('ratio_ci')})  "
                  + "  ".join(f"{r['cell']} {r.get('ratio')} (n {r['ratio_n']}, {r.get('ratio_ci')})"
                              for r in t[part]["ratio_by"]))
        for st in ("O", "D", "Q", "none"):
            line = "  ".join(f"{pr} {cells[k]['p_play']} (n {cells[k]['n']})" for pr in ("*", "DNP", "LP", "FP")
                             if (k := f"ALL|{st}|{pr}") in cells)
            if line:
                print(f"{part:6} ALL {st:4} {line}")
        for pos in POSITIONS:
            line = "  ".join(f"{st} {cells[k]['p_play']} (n {cells[k]['n']})" for st in ("O", "D", "Q", "none")
                             if (k := f"{pos}|{st}|*") in cells)
            print(f"{part:6} {pos:3} {line}")
    for r in t["eras"]["cells"]:
        print(f"eras     {r['cell']:4} {t['eras']['a']} {r['p_a']} (n {r['n_a']})  {t['eras']['b']} {r['p_b']} "
              f"(n {r['n_b']})  z {r['z']}")
    for r in t["streak"]["cells"]:
        print(f"streak   {r['cell']:4} one {r['one']['p_play']} (n {r['one']['n']})  more {r['more']['p_play']} "
              f"(n {r['more']['n']})")
    for r in t["holdout"]["cells"]:
        print(f"holdout  {r['part']:6} {r['cell']:8} {t['holdout']['a']} {r['p_a']} (n {r['n_a']})  {t['holdout']['b']} "
              f"{r['p_b']} (n {r['n_b']}, 95% CI {r['ci_b']})  z {r['z']} {'DIFFERS' if r['differs'] else 'agrees'}")
