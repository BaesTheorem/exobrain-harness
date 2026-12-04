"""Local price curves: what a given model, year and odometer costs near home.

For each model the fit is log(price) = b0 + b1*age + b2*(miles/10k), solved with a
robust loss so that the down-payment-as-price posts and rebuilt-title bargains common
on Marketplace pull the curve less than honest listings do. Each model's fit carries a
5-fold held-out error (median absolute percent error on listings the fit never saw),
which is the check that the curve predicts and does not just describe.

INVARIANTS
- A model with fewer than MIN_ROWS usable rows, or less than 3 years of age spread, uses
  the pooled fit (shared slopes, its own level) and says so in the "fit" field.
- Rows flagged rebuilt, salvage, parts or "as is" never enter a fit, nor do cross-posted
  duplicates, rows outside the model's production years, or placeholder prices (over $100k).
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
from scipy.optimize import least_squares

from . import listings

NOW = 2027.0  # model-year age reference for December 2026 (a 2026 model is ~1 year old)
MIN_ROWS = 15
MIN_YEAR = 2008  # the candidates start at model year 2010
F_SCALE = 0.25  # log-price residual where the robust loss starts to flatten (~25%)


def usable(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for r in listings.dedup(rows):
        if r.get("flags") or not r.get("miles") or not r.get("price"):
            continue
        if r["miles"] < 1000 or r["miles"] > 400_000 or not 1500 <= r["price"] <= 100_000:
            continue
        if r["year"] < MIN_YEAR:
            continue  # very old cars sit on a price floor that a log-linear age term cannot follow
        if not listings.plausible(r):
            continue  # mislabel, or a different car that shares the name
        out.append(r)
    return out


def _design(rows: list[dict[str, Any]]) -> tuple[np.ndarray, np.ndarray]:
    x = np.array([[1.0, NOW - r["year"], r["miles"] / 1e4] for r in rows])
    y = np.log(np.array([r["price"] for r in rows]))
    return x, y


def _solve(x: np.ndarray, y: np.ndarray, fixed_slopes: np.ndarray | None = None) -> np.ndarray:
    if fixed_slopes is not None:
        resid0 = y - x[:, 1:] @ fixed_slopes
        b0 = least_squares(lambda b: resid0 - b[0], x0=[float(np.median(resid0))],
                           loss="soft_l1", f_scale=F_SCALE).x[0]
        return np.array([b0, *fixed_slopes])
    beta0 = np.linalg.lstsq(x, y, rcond=None)[0]
    return least_squares(lambda b: y - x @ b, x0=beta0, loss="soft_l1", f_scale=F_SCALE).x


def fit_all(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    rows = usable(rows)
    by: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by.setdefault(r["model"], []).append(r)
    # Pooled slopes: one age and one miles slope for every model, each model its own level.
    models = sorted(by)
    xs, ys = [], []
    for i, m in enumerate(models):
        x, y = _design(by[m])
        dummies = np.zeros((len(y), len(models)))
        dummies[:, i] = 1.0
        xs.append(np.hstack([dummies, x[:, 1:]]))
        ys.append(y)
    pooled_slopes = np.zeros(2)
    if xs:
        bx, by_ = np.vstack(xs), np.concatenate(ys)
        beta = least_squares(lambda b: by_ - bx @ b, x0=np.linalg.lstsq(bx, by_, rcond=None)[0],
                             loss="soft_l1", f_scale=F_SCALE).x
        pooled_slopes = beta[-2:]
    out: dict[str, dict[str, Any]] = {}
    for m in models:
        rs = by[m]
        x, y = _design(rs)
        spread = float(np.ptp(x[:, 1])) if len(rs) > 1 else 0.0
        own = len(rs) >= MIN_ROWS and spread >= 3
        beta = _solve(x, y) if own else _solve(x, y, pooled_slopes)
        if own and (beta[1] > 0.02 or beta[2] > 0.02):
            # A rising price with age or miles is a thin-data artifact; fall back.
            beta, own = _solve(x, y, pooled_slopes), False
        out[m] = {"beta": [float(b) for b in beta], "n": len(rs), "fit": "own" if own else "pooled",
                  "years": [int(min(r["year"] for r in rs)), int(max(r["year"] for r in rs))],
                  "cv_mdape": cv_error(rs, pooled_slopes if not own else None)}
    return out


def cv_error(rs: list[dict[str, Any]], fixed: np.ndarray | None, k: int = 5) -> float | None:
    """Median absolute % error on held-out listings (k-fold, deterministic folds)."""
    if len(rs) < 2 * k:
        return None
    x, y = _design(rs)
    idx = np.arange(len(rs))
    errs: list[float] = []
    for f in range(k):
        test = idx % k == f
        beta = _solve(x[~test], y[~test], fixed)
        pred = x[test] @ beta
        errs.extend(np.abs(np.exp(pred) / np.exp(y[test]) - 1).tolist())
    return round(float(np.median(errs)) * 100, 1)


def predict(fit: dict[str, Any], year: int, miles: float) -> float:
    b = fit["beta"]
    return float(math.exp(b[0] + b[1] * (NOW - year) + b[2] * miles / 1e4))


def save(fits: dict[str, Any]) -> Path:
    path = listings.DATA / "price-fits.json"
    path.write_text(json.dumps(fits, indent=1))
    return path


def load_fits() -> dict[str, Any]:
    path = listings.DATA / "price-fits.json"
    if not path.exists():
        return fit_and_save()
    return json.loads(path.read_text())


def fit_and_save(path: Path | None = None) -> dict[str, Any]:
    fits = fit_all(listings.load(path))
    save(fits)
    return fits


def cli_fit(path: Path | None, as_json: bool = False) -> int:
    fits = fit_and_save(path)
    if as_json:
        print(json.dumps(fits, indent=1))
        return 0
    print(f"{'model':16} {'n':>4} {'fit':6} {'years':11} {'age %/yr':>8} {'per 10k mi':>10} "
          f"{'CV err':>7}  price at 8 yr/90k   at 4 yr/45k")
    for m, f in sorted(fits.items(), key=lambda kv: -kv[1]["n"]):
        b = f["beta"]
        age_pct = (math.exp(b[1]) - 1) * 100
        mi_pct = (math.exp(b[2]) - 1) * 100
        cv = f"{f['cv_mdape']}%" if f["cv_mdape"] is not None else "-"
        p8 = predict(f, int(NOW - 8), 90_000)
        p4 = predict(f, int(NOW - 4), 45_000)
        print(f"{m:16} {f['n']:>4} {f['fit']:6} {f['years'][0]}-{f['years'][1]}  {age_pct:>7.1f}% "
              f"{mi_pct:>9.1f}% {cv:>7}  ${p8:>9,.0f}   ${p4:>9,.0f}")
    return 0
