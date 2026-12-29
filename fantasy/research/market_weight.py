#!/usr/bin/env python3
"""market_weight: does the lineup model's market weight hold out of sample?

The lineup model prices a starter at 0.75 of the market's prop-implied points
and 0.25 of ESPN's projection (`espncli.value`, set 2026-10-15 on weeks 1 to
5). This script scores the two sources and a grid of blends on one season,
with a model fitted on the two seasons before it. It splits the season at a
cut week and by position, puts a bootstrap interval on the differences, and
shows the player-weeks where the two sources disagree by 3 points or more.
Built 2026-12-29 for the season retrospective (its tests R5 and R6 start
here).

    python3 research/market_weight.py [--season 2026] [--after 5] [--weight 0.75]

A row is a player-week with a market value, an ESPN projection and a result.
ESPN keeps a past week's projection only for a player on a roster of this
league in that week, so the rows are the league's rostered players.

INVARIANTS
- Read-only: the props store, nflverse box scores, ESPN's stored projections.
- The season that is scored is never in the fit.
- Control, checked on every table: the blend at weight 1 must equal the
  market's error and the blend at weight 0 must equal ESPN's.
- `out/market_weight.json` holds aggregates only.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl

HERE = Path(__file__).resolve().parent
FANTASY = HERE.parent
sys.path.insert(0, str(FANTASY))

from ffmodel import market  # noqa: E402

OUT = HERE / "out" / "market_weight.json"
GRID = (0.0, 0.25, 0.5, 0.75, 1.0)            # share of the market in the blend
POSITIONS = ("QB", "RB", "WR", "TE", "K")
GAP = 3.0                                     # points between the sources that count as a disagreement
DRAWS = 4000
CHUNK = 500                                   # bootstrap draws held in memory at one time


def rows(season: int) -> list[dict[str, Any]]:
    """Each player-week of `season` with a market value from a model fitted
    on the two seasons before it, ESPN's projection and the result."""
    train = (season - 2, season - 1)
    frames = {s: market.frame([s], "close") for s in (*train, season)}
    model = market.fit(pl.concat([frames[s] for s in train], how="diagonal_relaxed"))
    recs = frames[season].to_dicts()
    preds = market.predict_rows(recs, model)
    espn = market._espn_projections(season, sorted({r["week"] for r in recs}))  # noqa: SLF001 -- the one reader of stored projections
    out = []
    for r, m in zip(recs, preds, strict=True):
        e = espn.get((r["week"], str(r["athlete"])))
        if m is not None and e is not None:
            out.append({"week": int(r["week"]), "pos": r["pos"], "pts": float(r["pts"]), "market": float(m), "espn": float(e)})
    return out


def matrix(sel: list[dict[str, Any]]) -> np.ndarray:
    return np.array([[r["market"], r["espn"], r["pts"]] for r in sel], dtype=float).reshape(-1, 3)


def score(sel: list[dict[str, Any]]) -> dict[str, Any]:
    """MAE and bias of each source, and the MAE of each blend in GRID."""
    a = matrix(sel)
    if not len(a):
        return {"n": 0}
    mae = lambda col: round(float(np.mean(np.abs(col - a[:, 2]))), 3)  # noqa: E731
    grid = {f"{w:.2f}": mae(w * a[:, 0] + (1 - w) * a[:, 1]) for w in GRID}
    res = {"n": len(a), "market": mae(a[:, 0]), "espn": mae(a[:, 1]),
           "bias_market": round(float(np.mean(a[:, 0] - a[:, 2])), 2),
           "bias_espn": round(float(np.mean(a[:, 1] - a[:, 2])), 2),
           "grid": grid, "best_weight": min(grid, key=lambda k: grid[k])}
    if grid["1.00"] != res["market"] or grid["0.00"] != res["espn"]:
        raise SystemExit("control failed: the ends of the weight grid do not equal the two sources")
    return res


def interval(sel: list[dict[str, Any]], weight: float, seed: int = 7) -> dict[str, Any]:
    """Differences in MAE against ESPN, with 95% intervals from a bootstrap
    over player-weeks."""
    a = matrix(sel)
    if len(a) < 2:
        return {"n": len(a)}
    err = np.abs(np.column_stack([a[:, 0], a[:, 1], weight * a[:, 0] + (1 - weight) * a[:, 1]]) - a[:, 2:3])
    rng = np.random.default_rng(seed)
    d_market: list[float] = []
    d_blend: list[float] = []
    for _ in range(DRAWS // CHUNK):
        idx = rng.integers(0, len(err), size=(CHUNK, len(err)))
        d_market += (err[idx, 0] - err[idx, 1]).mean(axis=1).tolist()
        d_blend += (err[idx, 2] - err[idx, 1]).mean(axis=1).tolist()
    ends = lambda d: [round(float(np.percentile(d, 2.5)), 3), round(float(np.percentile(d, 97.5)), 3)]  # noqa: E731
    return {"n": len(err), "weight": weight,
            "market_less_espn": round(float(np.mean(err[:, 0] - err[:, 1])), 3), "market_ci95": ends(d_market),
            "blend_less_espn": round(float(np.mean(err[:, 2] - err[:, 1])), 3), "blend_ci95": ends(d_blend)}


def disagreements(sel: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The player-weeks where one source is GAP or more above the other:
    what each source said, what occurred, and how often ESPN was nearer."""
    out = []
    for pos in POSITIONS:
        for side, keep in (("espn_higher", lambda d: d >= GAP), ("market_higher", lambda d: d <= -GAP)):
            a = matrix([r for r in sel if r["pos"] == pos and keep(r["espn"] - r["market"])])
            if not len(a):
                continue
            out.append({"pos": pos, "side": side, "n": len(a), "market": round(float(a[:, 0].mean()), 1),
                        "espn": round(float(a[:, 1].mean()), 1), "actual": round(float(a[:, 2].mean()), 1),
                        "mae_market": round(float(np.mean(np.abs(a[:, 0] - a[:, 2]))), 2),
                        "mae_espn": round(float(np.mean(np.abs(a[:, 1] - a[:, 2]))), 2),
                        "espn_nearer": round(float(np.mean(np.abs(a[:, 1] - a[:, 2]) < np.abs(a[:, 0] - a[:, 2]))), 2)})
    return out


def line(label: str, s: dict[str, Any]) -> str:
    if not s["n"]:
        return f"  {label:28} n    0"
    grid = "  ".join(f"w{k} {v:.3f}" for k, v in s["grid"].items())
    return (f"  {label:28} n {s['n']:4}  market {s['market']:.3f}  espn {s['espn']:.3f}  {grid}"
            f"  bias market {s['bias_market']:+.2f} espn {s['bias_espn']:+.2f}  best w{s['best_weight']}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--season", type=int, default=2026)
    ap.add_argument("--after", type=int, default=5, help="the last week that set the weight (default 5)")
    ap.add_argument("--weight", type=float, default=0.75, help="the market's share in the lineup model")
    args = ap.parse_args()
    data = rows(args.season)
    weeks = sorted({r["week"] for r in data})
    late = [r for r in data if r["week"] > args.after]
    res: dict[str, Any] = {"season": args.season, "fit_on": [args.season - 2, args.season - 1], "weeks": weeks,
                           "cut_after_week": args.after, "weight": args.weight,
                           "all": score(data), "before_cut": score([r for r in data if r["week"] <= args.after]),
                           "after_cut": score(late), "after_cut_interval": interval(late, args.weight),
                           "after_cut_by_pos": {p: score([r for r in late if r["pos"] == p]) for p in POSITIONS},
                           "disagreements": disagreements(data)}
    print(f"season {args.season}, model fitted on {args.season - 2} and {args.season - 1}; weeks with rows: {weeks}")
    print("MAE on player-weeks with a market value, an ESPN projection and a result (wX = the market's share):")
    print(line("all weeks", res["all"]))
    print(line(f"weeks 1-{args.after}", res["before_cut"]))
    print(line(f"weeks {args.after + 1} on", res["after_cut"]))
    for p in POSITIONS:
        print(line(f"  {p}, weeks {args.after + 1} on", res["after_cut_by_pos"][p]))
    i = res["after_cut_interval"]
    if i.get("n", 0) >= 2:
        print(f"\n  weeks {args.after + 1} on: market less ESPN {i['market_less_espn']:+.3f} "
              f"(95% {i['market_ci95'][0]:+.3f} to {i['market_ci95'][1]:+.3f}); blend at {args.weight} less ESPN "
              f"{i['blend_less_espn']:+.3f} (95% {i['blend_ci95'][0]:+.3f} to {i['blend_ci95'][1]:+.3f})")
    print(f"\n  disagreements of {GAP:.0f} points or more, all weeks:")
    for d in res["disagreements"]:
        print(f"  {d['pos']:3}{d['side']:15} n {d['n']:3}  market {d['market']:5.1f}  espn {d['espn']:5.1f}  actual {d['actual']:5.1f}"
              f"  MAE market {d['mae_market']:.2f} espn {d['mae_espn']:.2f}  ESPN nearer {d['espn_nearer']:.0%}")
    OUT.parent.mkdir(exist_ok=True)
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps(res, indent=1) + "\n")
    tmp.replace(OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
