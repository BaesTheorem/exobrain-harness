"""Cost of a used car over the rest of its life, for one owner's use.

The owner's rule: amortize the purchase (face) price over the car's expected remaining
life, then add what it costs to run each year. One simulated life goes year by year:

- The car ends when its odometer passes a lifetime mileage drawn for that model, when
  its age passes an age limit (rust, rubber, electronics: what ends a low-mileage car),
  when a crash or theft totals it, or when a major failure costs more to fix than the car
  is worth (the owner then scraps it instead).
- Each year adds energy (cold and short-trip penalties on local miles, highway factor on
  road-trip miles, fast-charging prices for EV road trips), maintenance and minor repairs
  (rising with age), the sampled major failures (less any transferable warranty),
  insurance (full coverage only while the car is worth more than the owner's threshold),
  Missouri personal property tax on the car's value, registration and any EV/PHEV fee,
  and rentals for road trips the car cannot do.

Results are expectations over many simulated lives: acquisition cost less what comes
back at the end, divided by the expected years (the owner's amortization), running cost
per year, total per year and per mile. The cost of money (cash not invested, or loan
interest) is a separate column, because the owner asked for the plain amortization.

INVARIANTS
- Every number the model uses comes from candidates.json or the owner file; nothing is
  hard-coded here except the simulation mechanics and the survival target's source curve.
- Market value each year comes from the local price curve (prices.py), never from a
  fixed depreciation rate, so the write-off and insurance decisions track the real market.
- A given seed gives the same result, so two configurations compare on the same draws.
"""

from __future__ import annotations

import json
import math
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from . import prices

HERE = Path(__file__).resolve().parent
CANDIDATES = HERE / "candidates.json"
OWNER_LOCAL = HERE / "owner.local.json"
OWNER_EXAMPLE = HERE / "owner.example.json"

# The generic by-mileage failure tables are written for a car whose iSeeCars predicted
# lifespan is the Corolla's; a longer-lived model reaches the same hazard at more miles.
REF_LIFETIME_MILES = 163_888
TODAY = 2026.92  # calendar date of the price data (Dec 2026), for warranties that end on a date

# Passenger-car survival to each age: the NHTSA 2006 curve (DOT HS 809 952) moved +4.8 years
# so its median is 17 years (Greene & Leard 2024, Transportation Research Part A 180).
# calibrate() raises it to the owner's usage hazard ratio and fits the age limit to it.
SURVIVAL_FLEET: dict[int, float] = {12: 0.86, 15: 0.71, 17: 0.52, 20: 0.27, 22: 0.17, 25: 0.07}


def load_owner() -> dict[str, Any]:
    path = OWNER_LOCAL if OWNER_LOCAL.exists() else OWNER_EXAMPLE
    return json.loads(path.read_text())


def load_candidates() -> list[dict[str, Any]]:
    """Candidates merged over their powertrain defaults.

    The default failures are generic (any car of that powertrain) and scale with the
    candidate's reliability_mult; the candidate's extra_failures are its own known faults.
    """
    data = json.loads(CANDIDATES.read_text())
    defaults = data.get("defaults", {})
    out = []
    for c in data["candidates"]:
        base = defaults.get(c["powertrain"], {})
        merged = {**base, **c}
        mult = c.get("reliability_mult", 1.0)
        generic = [{**f, "hazard": [[x, p * mult] for x, p in f["hazard"]], "scale_miles": True}
                   for f in base.get("failures", [])]
        merged["failures"] = generic + c.get("extra_failures", [])
        out.append(merged)
    return out


@dataclass
class Result:
    key: str
    label: str
    powertrain: str
    year: int
    miles0: float
    price: float
    acq: float
    years: float
    years_p10: float
    years_p90: float
    capital_per_year: float
    running_per_year: float
    total_per_year: float
    total_p10: float
    total_p90: float
    per_mile: float
    capital_with_interest: float
    total_with_interest: float
    detail: dict[str, float]
    end_causes: dict[str, float]
    price_fit: dict[str, Any]
    notes: list[str]
    break_even_price: float | None = None
    lives: np.ndarray = field(default_factory=lambda: np.zeros(0), repr=False)

    def as_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("lives", None)
        return d


def _hazard(table: list[list[float]], x: float) -> float:
    """Piecewise-linear annual probability from [[x, p], ...] pairs (flat beyond the ends)."""
    return float(np.interp(x, [p[0] for p in table], [p[1] for p in table]))


def _ins_factor(index: float | None, o: dict[str, Any], is_ev: bool) -> float:
    """HLDI loss index (100 = average vehicle) to a premium multiplier.

    Only part of the loss difference reaches the price (ins_passthrough). Quoted EV
    premiums run above what HLDI losses alone predict, so an EV factor never drops below
    ev_ins_floor.
    """
    if index is None:
        return 1.0
    f = 1 + o["ins_passthrough"] * (index / 100 - 1)
    return max(f, o["ev_ins_floor"]) if is_ev else f


def _plug_fee(c: dict[str, Any], o: dict[str, Any], year: int) -> float:
    if c["powertrain"] == "ev":
        return o["ev_fee"]
    if c["powertrain"] == "phev" and year >= o["phev_fee_min_year"]:
        return o["phev_fee"]
    return 0.0


def _by_model_year(v: Any, model_year: int) -> float:
    """A number, or {"first model year": number} where the newest key at or before wins."""
    if not isinstance(v, dict):
        return float(v)
    keys = sorted(int(k) for k in v if int(k) <= model_year)
    return float(v[str(keys[-1])]) if keys else 0.0


def _repair_cost(f: dict[str, Any], model_year: int, age: float, odo: float, t: int) -> float:
    """What the owner pays for one failure: the cost less any warranty still running."""
    w_age = _by_model_year(f.get("warranty_age", 0), model_year)
    w_mi = _by_model_year(f.get("warranty_miles", math.inf), model_year)
    covered = bool(w_age) and age < w_age and odo < w_mi
    if f.get("warranty_until") and TODAY + t < f["warranty_until"] and model_year in range(
            *f.get("warranty_years", [0, 9999])):
        covered = True
    # warranty_share < 1 is the chance that the car is in a program that covers only some VINs.
    share = _by_model_year(f.get("warranty_share", 1.0), model_year)
    return f["cost"] * (1 - share) if covered else f["cost"]


def energy_cost(c: dict[str, Any], o: dict[str, Any], own_miles: float,
                road_rental: bool) -> tuple[float, dict[str, float]]:
    """Yearly energy cost for the miles this car drives itself."""
    pt = c["powertrain"]
    cold = o["cold_fraction"]
    trip = 0.0 if road_rental else min(o["road_trip_miles"], own_miles)
    local = own_miles - trip
    short = min(local, o["short_trip_miles"])
    other = local - short
    rtf = c.get("road_trip_factor", 1.0)
    detail: dict[str, float] = {}
    if pt in ("gas", "hybrid"):
        mpg = c["mpg"] * c.get("real_world_factor", 1.0)
        ps, pc = c["cold_short_penalty"], c["cold_penalty"]
        gal = (short * (1 - cold) / mpg + short * cold / (mpg * (1 - ps))
               + other * (1 - cold) / mpg + other * cold / (mpg * (1 - pc))
               + trip / (c["mpg"] * rtf))
        cost = gal * o["gas_price"]
        detail["gallons"] = gal
    elif pt == "ev":
        kwh_mi = c["kwh_per_100mi"] / 100
        pen = c["cold_penalty"]
        kwh_home = local * ((1 - cold) + cold / (1 - pen)) * kwh_mi / o["charge_efficiency"]
        kwh_dc = trip * kwh_mi * rtf
        cost = kwh_home * o["elec_price"] + kwh_dc * o["dcfc_price"]
        detail["kwh"] = kwh_home + kwh_dc
    elif pt == "phev":
        # Local miles run on the battery, except the share of cold-season miles on which the
        # car starts its engine for cabin heat. Road trips use one charge, then gas.
        kwh_mi = c["kwh_per_100mi"] / 100
        pen = c["cold_penalty"]
        s = c.get("cold_engine_share", 0.0)
        kwh = local * ((1 - cold) + cold * (1 - s) / (1 - pen)) * kwh_mi / o["charge_efficiency"]
        gal = local * cold * s / (c["mpg"] * (1 - c["cold_short_penalty"]))
        trip_ev = min(trip, c.get("ev_range", 0) * o["road_trips_per_year"])
        kwh += trip_ev * kwh_mi / o["charge_efficiency"]
        gal += (trip - trip_ev) / (c["mpg"] * rtf)
        cost = kwh * o["elec_price"] + gal * o["gas_price"]
        detail["kwh"], detail["gallons"] = kwh, gal
    else:
        raise ValueError(f"unknown powertrain {pt}")
    return cost, detail


def _annuity(acq: float, rec: float, years: float, r: float) -> float:
    """Level yearly cost of capital that is spent now and partly returns after `years`."""
    if r <= 0:
        return (acq - rec) / years
    v = (1 + r) ** -years
    return (acq - rec * v) * r / (1 - v)


def simulate(c: dict[str, Any], o: dict[str, Any], fits: dict[str, Any], year: int, miles0: float,
             price: float | None = None, sims: int = 4000, seed: int = 7,
             age_limit: float | None = None, rate: float | None = None) -> Result:
    rng = np.random.default_rng(seed)
    fit = fits.get(c["model"])
    notes: list[str] = list(c.get("flags", []))
    if price is None:
        if not fit:
            raise SystemExit(f"car-tco: no price fit for {c['model']}; pass a price")
        price = prices.predict(fit, year, miles0)
    age0 = prices.NOW - year
    pt = c["powertrain"]
    road_rental = c.get("road_trips", "own") == "rental"
    annual = o["annual_miles"]
    own_miles = annual - (o["road_trip_miles"] if road_rental else 0.0)
    acq = price * (1 + o["sales_tax"]) + o["title_fees"]
    e_cost, e_detail = energy_cost(c, o, own_miles, road_rental)
    rental = (o["rental_week"] * o["road_trips_per_year"]
              + o["road_trip_miles"] / o["rental_mpg"] * o["gas_price"]) if road_rental else 0.0
    if road_rental:
        notes.append("road trips by rental")
    fees = o["registration"] + _plug_fee(c, o, year)
    liab_f = _ins_factor(c.get("hldi_liab"), o, pt == "ev")
    phys_f = _ins_factor(c.get("hldi_phys"), o, pt == "ev")
    total_loss = o["total_loss_rate"]
    theft = c.get("theft_extra", 0.0)
    money_rate = float(o.get("cost_of_money", 0.0) if rate is None else rate)

    # iSeeCars lifespans describe fleet cars that die of age and miles together. Mileage wear
    # works through the by-mileage failure hazards; the hard cap is only the far wear-out tail.
    life_mi_median = c["lifetime_miles"] * o.get("wearout_cap_factor", 1.5)
    mi_scale = REF_LIFETIME_MILES / c["lifetime_miles"]
    sigma_mi = c.get("lifetime_miles_sigma", 0.25)
    age_mean = (age_limit if age_limit is not None else o["age_limit_mean"]) + c.get("age_limit_offset", 0.0)
    age_sd = o["age_limit_sd"]

    totals = np.zeros(sims)
    years_out = np.zeros(sims)
    run_sum = np.zeros(sims)
    rec_sum = np.zeros(sims)
    cap_r = np.zeros(sims)
    causes = {"age": 0, "miles": 0, "failure": 0, "crash or theft": 0}
    parts = {"energy": 0.0, "maintenance": 0.0, "major_repairs": 0.0, "insurance": 0.0,
             "property_tax": 0.0, "fees": 0.0, "rental": 0.0}
    failures = c.get("failures", [])
    for s in range(sims):
        life_mi = life_mi_median * math.exp(rng.normal(0, sigma_mi))
        # Already-driven cars are survivors: redraw until the draw exceeds the current odometer.
        tries = 0
        while life_mi <= miles0 + 1000 and tries < 50:
            life_mi = life_mi_median * math.exp(rng.normal(0, sigma_mi))
            tries += 1
        a_lim = rng.normal(age_mean, age_sd)
        tries = 0
        while a_lim <= age0 + 0.5 and tries < 50:
            a_lim = rng.normal(age_mean, age_sd)
            tries += 1
        run = 0.0
        lived = 0.0
        recovered = o["scrap_value"]
        cause = ""
        t = 0
        fired: set[str] = set()
        while t < 60:
            age = age0 + t
            odo = miles0 + t * own_miles
            # The last year is partial when the age limit or the mileage limit falls inside it.
            by_age, by_mi = a_lim - age, (life_mi - odo) / own_miles
            frac = min(1.0, by_age, by_mi)
            if frac <= 0:
                cause = cause or ("age" if by_age <= by_mi else "miles")
                break
            # Market value t years on: the curve at age age0 + t (model year shifted back by t)
            # and the odometer then.
            value = prices.predict(fit, year - t, odo) if fit else price * 0.88 ** t
            m = c["maint_base"] + c["maint_per_mile"] * own_miles
            m *= 1 + c.get("maint_age_growth", 0.04) * max(0.0, age - 5)
            ins = o["insurance_liability"] * liab_f
            if value > o["full_coverage_above"]:
                ins += (o["collision_comp_base"] + o["collision_comp_rate"] * value) * phys_f
            ptax = value * o["property_tax_rate"]
            major = 0.0
            ended = False
            for f in failures:
                if f.get("once", True) and f["name"] in fired:
                    continue
                if f.get("by", "age") == "miles":
                    x = odo * mi_scale if f.get("scale_miles") else odo
                else:
                    x = age
                if rng.random() < _hazard(f["hazard"], x) * frac:
                    cost = _repair_cost(f, year, age, odo, t)
                    if cost > max(value, o["min_repair_ceiling"]):
                        ended, cause = True, "failure"  # scrap rather than fix
                        break
                    major += cost
                    fired.add(f["name"])
            if not ended and rng.random() < total_loss * frac:
                # The other driver's insurer pays market value when the owner is not at fault;
                # otherwise collision coverage (if carried) pays value less the deductible.
                if rng.random() < o["not_at_fault_share"]:
                    recovered = max(o["scrap_value"], value)
                elif value > o["full_coverage_above"]:
                    recovered = max(o["scrap_value"], value - o["deductible"])
                ended, cause = True, "crash or theft"
            elif not ended and theft and rng.random() < theft * frac:
                # A stolen car is paid only by comprehensive coverage; there is no other driver.
                if value > o["full_coverage_above"]:
                    recovered = max(o["scrap_value"], value - o["deductible"])
                ended, cause = True, "crash or theft"
            year_cost = (e_cost + m + ins + ptax + fees + rental) * frac + major
            run += year_cost
            lived += frac
            parts["energy"] += e_cost * frac
            parts["maintenance"] += m * frac
            parts["major_repairs"] += major
            parts["insurance"] += ins * frac
            parts["property_tax"] += ptax * frac
            parts["fees"] += fees * frac
            parts["rental"] += rental * frac
            t += 1
            if ended:
                break
            if frac < 1.0:
                cause = "age" if by_age <= by_mi else "miles"
                break
        causes[cause or "age"] += 1
        lived = max(lived, 0.25)
        totals[s] = acq - recovered + run
        years_out[s] = lived
        run_sum[s] = run
        rec_sum[s] = recovered
        cap_r[s] = _annuity(acq, recovered, lived, money_rate) * lived
    ey = float(years_out.mean())
    per_year_each = totals / years_out
    detail = {k: v / years_out.sum() for k, v in parts.items()}
    detail.update({k: float(v) for k, v in e_detail.items()})
    capital = float((acq * sims - rec_sum.sum()) / years_out.sum())
    running = float(run_sum.sum() / years_out.sum())
    cap_with = float(cap_r.sum() / years_out.sum())
    pf = {"n": fit["n"], "fit": fit["fit"], "cv_mdape": fit["cv_mdape"]} if fit else {"n": 0}
    if fit and fit["n"] < 8:
        notes.append(f"price from {fit['n']} listings")
    return Result(
        key=c["key"], label=c["label"], powertrain=pt, year=year, miles0=miles0, price=price, acq=acq,
        years=ey, years_p10=float(np.percentile(years_out, 10)), years_p90=float(np.percentile(years_out, 90)),
        capital_per_year=capital, running_per_year=running,
        total_per_year=capital + running,
        total_p10=float(np.percentile(per_year_each, 10)), total_p90=float(np.percentile(per_year_each, 90)),
        per_mile=(capital + running) / annual,
        capital_with_interest=cap_with, total_with_interest=cap_with + running,
        detail=detail, end_causes={k: v / sims for k, v in causes.items()},
        price_fit=pf, notes=notes, lives=years_out,
    )


def configs(c: dict[str, Any]) -> list[tuple[int, float]]:
    """Entry points to price: each listed (model year, odometer) pair."""
    return [(int(y), float(m)) for y, m in c["configs"]]


def scaled_owner(o: dict[str, Any], miles: float | None) -> dict[str, Any]:
    """The owner profile at a different annual mileage.

    Fewer miles shrink the road trips in proportion. More miles are local driving (a longer
    commute after a move, the likely cause) and the road trips stay the same: energy_cost
    counts local miles past short_trip_miles as ordinary local miles. Extra miles do not go
    on road trips, because that charges an EV's extra miles at fast-charger prices, which
    is a different question (more trips) from more driving.
    """
    o = dict(o)
    if miles:
        scale = miles / o["annual_miles"]
        o["annual_miles"] = miles
        o["short_trip_miles"] = min(o["short_trip_miles"], miles)
        if scale < 1:
            o["road_trip_miles"] = o["road_trip_miles"] * scale
    return o


def rank(miles: float | None = None, age_limit: float | None = None, sims: int = 4000,
         owner: dict[str, Any] | None = None, keys: list[str] | None = None,
         rate: float | None = None) -> list[Result]:
    o = scaled_owner(owner or load_owner(), miles)
    fits = prices.load_fits()
    out = []
    for c in load_candidates():
        if keys and c["key"] not in keys:
            continue
        if c["model"] not in fits:
            print(f"car-tco: skipped {c['label']} (no listings to price it)", file=sys.stderr)
            continue
        for y, mi in configs(c):
            out.append(simulate(c, o, fits, y, mi, sims=sims, age_limit=age_limit, rate=rate))
    out.sort(key=lambda r: r.total_per_year)
    best = out[0].total_per_year if out else 0.0
    for r in out:
        # The price at which this configuration would cost the same per year as the winner.
        r.break_even_price = r.price - (r.total_per_year - best) * r.years / (1 + o["sales_tax"])
    return out


def _print(results: list[Result], annual: float) -> None:
    print(f"{'#':>2} {'car':30} {'yr':>4} {'odo':>5} {'price':>7} {'life yrs':>11} {'capital':>7} "
          f"{'running':>7} {'TOTAL':>6} {'P10-P90':>11} {'¢/mi':>4} {'+int':>6} {'b/e price':>9}")
    for i, r in enumerate(results, 1):
        be = f"${r.break_even_price:>8,.0f}" if r.break_even_price is not None else ""
        print(f"{i:>2} {r.label[:30]:30} {r.year:>4} {r.miles0 / 1000:>4.0f}k ${r.price:>6,.0f} "
              f"{r.years:>4.1f} ({r.years_p10:>2.0f}-{r.years_p90:>2.0f}) ${r.capital_per_year:>6,.0f} "
              f"${r.running_per_year:>6,.0f} ${r.total_per_year:>5,.0f} "
              f"${r.total_p10:>4,.0f}-{r.total_p90:>5,.0f} {r.per_mile * 100:>4.0f} "
              f"${r.total_with_interest:>5,.0f} {be}"
              + (f"  [{'; '.join(r.notes)}]" if r.notes else ""))
    print(f"(annual miles {annual:,.0f}; TOTAL = capital + running per year; +int adds the cost of "
          f"money; b/e = price that ties #1)")


def cli_rank(miles: float | None, age_limit: float | None, sims: int, as_json: bool,
             keys: list[str] | None = None) -> int:
    res = rank(miles, age_limit, sims, keys=keys)
    if as_json:
        print(json.dumps([r.as_dict() for r in res], indent=1, default=float))
    else:
        _print(res, miles or load_owner()["annual_miles"])
    return 0


def cli_score(model_key: str, year: int, miles: float, price: float, sims: int) -> int:
    o = load_owner()
    fits = prices.load_fits()
    matches = [c for c in load_candidates() if c["key"] == model_key or c["model"] == model_key]
    if not matches:
        raise SystemExit(f"car-tco: no candidate {model_key!r}")
    c = next((x for x in matches if x["years"][0] <= year <= x["years"][1]), matches[0])
    r = simulate(c, o, fits, year, miles, price=price, sims=sims)
    _print([r], o["annual_miles"])
    for k, v in r.detail.items():
        print(f"  {k:14} {v:>9,.0f}")
    print("  life ends by: " + ", ".join(f"{k} {v:.0%}" for k, v in r.end_causes.items()))
    return 0


SCENARIOS: list[tuple[str, dict[str, Any], dict[str, Any]]] = [
    ("base", {}, {}),
    ("3,000 mi/yr", {"miles": 3000}, {}),
    ("10,000 mi/yr", {"miles": 10000}, {}),
    ("age limit -3 yr", {"age_shift": -3}, {}),
    ("age limit +3 yr", {"age_shift": 3}, {}),
    ("gas $4.00", {}, {"gas_price": 4.0}),
    ("power 18¢", {}, {"elec_price": 0.18}),
    ("cash earns 4%", {"rate": 0.04}, {}),
    ("loan at 8.8%", {"rate": 0.088}, {}),
    ("no EV road trips", {}, {"ev_rental_all": True}),
    ("cheap insurer", {}, {"insurance_liability": 750}),
    ("liability only", {}, {"full_coverage_above": 1e9}),
    ("no home charging", {}, {"elec_price": 0.40}),
]


def cli_sensitivity(models: list[str], sims: int = 1500, as_json: bool = False) -> int:
    base = load_owner()
    fits = prices.load_fits()
    cands = [c for c in load_candidates() if (not models or c["key"] in models) and c["model"] in fits]
    table: dict[str, list[dict[str, Any]]] = {}
    for name, how, over in SCENARIOS:
        o = scaled_owner({**base, **{k: v for k, v in over.items() if k != "ev_rental_all"}}, how.get("miles"))
        age = base["age_limit_mean"] + how["age_shift"] if "age_shift" in how else None
        res = []
        for c in cands:
            cc = {**c, "road_trips": "rental"} if over.get("ev_rental_all") and c["powertrain"] == "ev" else c
            for y, mi in configs(cc):
                res.append(simulate(cc, o, fits, y, mi, sims=sims, age_limit=age, rate=how.get("rate")))
        key = (lambda r: r.total_with_interest) if "rate" in how else (lambda r: r.total_per_year)
        res.sort(key=key)
        table[name] = [{"label": r.label, "year": r.year, "total": round(key(r))} for r in res]
        if not as_json:
            top = ", ".join(f"{r.label.split(' (')[0]} {r.year} ${key(r):,.0f}" for r in res[:4])
            print(f"{name:16} | {top}")
    if as_json:
        print(json.dumps(table, indent=1))
    return 0


def calibrate(ref_key: str, sims: int = 2000) -> dict[str, Any]:
    """Fit the age limit so a reference car bought new survives like the owner's target curve.

    Target: SURVIVAL_FLEET raised to the owner's usage_hazard_ratio. The simulated lives
    include crash, failure and mileage exits, so the age limit only covers what is left.
    """
    o = load_owner()
    fits = prices.load_fits()
    c = next(x for x in load_candidates() if x["key"] == ref_key)
    target = {a: s ** o["usage_hazard_ratio"] for a, s in SURVIVAL_FLEET.items()}
    best: dict[str, Any] = {}
    for mean in np.arange(16.0, 27.01, 0.5):
        for sd in (2.0, 3.0, 4.0, 5.0):
            oo = {**o, "age_limit_mean": float(mean), "age_limit_sd": sd}
            lives = simulate(c, oo, fits, int(prices.NOW), 1000, sims=sims).lives
            got = {a: float(np.mean(lives >= a)) for a in target}
            err = sum((got[a] - target[a]) ** 2 for a in target)
            if not best or err < best["err"]:
                best = {"err": err, "age_limit_mean": float(mean), "age_limit_sd": sd,
                        "simulated": got, "target": target, "median": float(np.median(lives))}
    return best


def cli_calibrate(ref_key: str) -> int:
    b = calibrate(ref_key)
    print(f"age_limit_mean {b['age_limit_mean']}  age_limit_sd {b['age_limit_sd']}  "
          f"(simulated median life {b['median']:.1f} yr, squared error {b['err']:.4f})")
    for a in sorted(b["target"]):
        print(f"  survive to {a:>2}: target {b['target'][a]:.2f}  simulated {b['simulated'][a]:.2f}")
    return 0
