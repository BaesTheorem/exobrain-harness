"""Report outputs from saved runs: a self-contained chart page and markdown tables.

  car-tco rank --json > rank.json
  car-tco sensitivity --json > sensitivity.json
  car-tco report rank.json --sensitivity sensitivity.json --out DIR

DIR/cost-chart.html is the chart page with the data inlined, so it needs no network and
no server. Add #ranking, #price, #parts or #table to its URL to show one section only
(for a screenshot). DIR/tables.md holds the ranked table, the cost breakdown, the best
cars in each price band and the sensitivity ranks, ready to paste into a research note.

INVARIANTS
- Reads only the saved run files and chart.html. It never runs the model again, so the
  chart and the tables always show the same run.
- The five cost parts add up to total_per_year for every row; a new cost field in the
  model's detail stops the report (ValueError) until components() includes it.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
TEMPLATE = HERE / "chart.html"
GROUP = {"gas": "gas", "hybrid": "hybrid", "phev": "plugin", "ev": "plugin"}
TYPE_NAME = {"gas": "gas", "hybrid": "hybrid", "phev": "plug-in hybrid", "ev": "EV"}
BANDS: list[tuple[float, float, str]] = [
    (0, 7_500, "under $7,500"), (7_500, 10_000, "$7,500-10,000"), (10_000, 15_000, "$10,000-15,000"),
    (15_000, 20_000, "$15,000-20,000"), (20_000, math.inf, "over $20,000")]
PARTS = [("purchase", "Purchase"), ("insurance", "Insurance"), ("energy", "Energy"),
         ("upkeep", "Maintenance and repairs"), ("taxes", "Taxes and fees")]
NOT_COST = {"gallons", "kwh"}


def short(label: str) -> str:
    return label.split(" (")[0]


def components(r: dict[str, Any]) -> dict[str, float]:
    d = r["detail"]
    parts = {"purchase": r["capital_per_year"], "insurance": d["insurance"],
             "energy": d["energy"] + d.get("rental", 0.0),
             "upkeep": d["maintenance"] + d["major_repairs"],
             "taxes": d["property_tax"] + d["fees"]}
    known = {"insurance", "energy", "rental", "maintenance", "major_repairs", "property_tax", "fees"}
    extra = set(d) - known - NOT_COST
    if extra or abs(sum(parts.values()) - r["total_per_year"]) > 1:
        raise ValueError(f"{r['key']}: cost parts do not add up (new detail fields: {sorted(extra)})")
    return parts


def best_per_model(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    best: dict[str, dict[str, Any]] = {}
    for r in rows:
        if r["key"] not in best or r["total_per_year"] < best[r["key"]]["total_per_year"]:
            best[r["key"]] = r
    return sorted(best.values(), key=lambda r: r["total_per_year"])


def by_band(rows: list[dict[str, Any]], top: int = 3) -> list[tuple[str, list[dict[str, Any]]]]:
    """The cheapest-to-own configurations in each price band, one per model."""
    out = []
    for lo, hi, name in BANDS:
        picks: list[dict[str, Any]] = []
        for r in sorted((r for r in rows if lo <= r["price"] < hi), key=lambda r: r["total_per_year"]):
            if r["key"] not in {p["key"] for p in picks}:
                picks.append(r)
            if len(picks) == top:
                break
        out.append((name, picks))
    return out


def sensitivity_ranks(sens: dict[str, list[dict[str, Any]]]) -> dict[str, dict[str, tuple[int, int, int]]]:
    """(rank, total, model year) of each model's best configuration in each scenario."""
    out: dict[str, dict[str, tuple[int, int, int]]] = {}
    for scen, rows in sens.items():
        seen: list[str] = []
        for r in sorted(rows, key=lambda r: r["total"]):
            if r["label"] not in seen:
                seen.append(r["label"])
                out.setdefault(r["label"], {})[scen] = (len(seen), r["total"], r["year"])
    return out


def _money(x: float) -> str:
    return f"${x:,.0f}"


def _listing(r: dict[str, Any]) -> str:
    return f"{r['year']}, {r['miles0'] / 1000:.0f}k mi"


def md_ranked(best: list[dict[str, Any]]) -> str:
    lines = ["| # | Model | Type | Listing | Price | Years left (P10-P90) | Per year (P10-P90) | Per mile "
             "| Ties #1 at |",
             "| ---: | --- | --- | --- | ---: | --- | --- | ---: | ---: |"]
    for i, r in enumerate(best, 1):
        note = " *" if any("price from" in n for n in r.get("notes", [])) else ""
        tie = r.get("break_even_price")
        tie_s = _money(tie) if tie is not None and tie > 0 else "-"
        lines.append(
            f"| {i} | {r['label']}{note} | {TYPE_NAME[r['powertrain']]} | {_listing(r)} | {_money(r['price'])} | "
            f"{r['years']:.1f} ({r['years_p10']:.1f}-{r['years_p90']:.1f}) | "
            f"{_money(r['total_per_year'])} ({_money(r['total_p10'])}-{_money(r['total_p90'])}) | "
            f"{r['per_mile'] * 100:.0f}¢ | {tie_s} |")
    lines.append("\n\\* Priced from fewer than 8 local listings, so the price curve is less accurate. "
                 "\"Ties #1 at\" is the asking price that gives this listing the same cost per year "
                 "as the first row.")
    return "\n".join(lines)


def md_breakdown(best: list[dict[str, Any]]) -> str:
    head = " | ".join(name for _, name in PARTS)
    lines = [f"| Model | {head} | Total | Life ends by failure |",
             "| --- |" + " ---: |" * (len(PARTS) + 2)]
    for r in best:
        p = components(r)
        cells = " | ".join(_money(p[k]) for k, _ in PARTS)
        lines.append(f"| {short(r['label'])} {r['year']} | {cells} | {_money(r['total_per_year'])} | "
                     f"{r['end_causes'].get('failure', 0) * 100:.0f}% |")
    return "\n".join(lines)


def md_bands(rows: list[dict[str, Any]]) -> str:
    lines = ["| Price band | Lowest cost to own | Second | Third |", "| --- | --- | --- | --- |"]
    for name, picks in by_band(rows):
        cells = [f"{short(r['label'])} {_listing(r)}: {_money(r['total_per_year'])}/yr at {_money(r['price'])}"
                 for r in picks]
        cells += ["-"] * (3 - len(cells))
        lines.append(f"| {name} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def md_sensitivity(sens: dict[str, list[dict[str, Any]]], best: list[dict[str, Any]], top: int = 12) -> str:
    ranks = sensitivity_ranks(sens)
    scen = list(sens)
    lines = [f"| Model | Base rank | Range over {len(scen)} scenarios | Worst rank (scenario) |",
             "| --- | ---: | --- | --- |"]
    for r in best[:top]:
        rk = ranks.get(r["label"], {})
        if not rk:
            continue
        got = [rk[s][0] for s in scen if s in rk]
        worst = max((s for s in scen if s in rk), key=lambda s: rk[s][0])
        base = rk["base"][0] if "base" in rk else "-"
        lines.append(f"| {r['label']} | {base} | {min(got)}-{max(got)} | {rk[worst][0]} ({worst}) |")
    lines += ["", "| Scenario | First | Second | Third | Gap, first to tenth |", "| --- | --- | --- | --- | ---: |"]
    for s in scen:
        order = sorted((v[s][0], v[s][1], v[s][2], lab) for lab, v in ranks.items() if s in v)
        cells = [f"{short(lab)} {year} {_money(t)}" for _, t, year, lab in order[:3]]
        gap = order[9][1] - order[0][1] if len(order) >= 10 else 0
        lines.append(f"| {s} | " + " | ".join(cells) + f" | {_money(gap)} |")
    return "\n".join(lines)


def chart_data(rows: list[dict[str, Any]], best: list[dict[str, Any]], meta: dict[str, Any]) -> dict[str, Any]:
    def row(r: dict[str, Any]) -> dict[str, Any]:
        return {
            "key": r["key"], "name": short(r["label"]), "label": r["label"], "type": r["powertrain"],
            "group": GROUP[r["powertrain"]], "year": r["year"], "miles": round(r["miles0"]),
            "price": round(r["price"]), "years": round(r["years"], 1), "years_p10": round(r["years_p10"], 1),
            "years_p90": round(r["years_p90"], 1), "total": round(r["total_per_year"]),
            "p10": round(r["total_p10"]), "p90": round(r["total_p90"]), "per_mile": round(r["per_mile"], 3),
            "parts": {k: round(v) for k, v in components(r).items()},
            "rental": round(r["detail"].get("rental", 0.0)),
            "ends": {k: round(v, 3) for k, v in r["end_causes"].items()},
            "notes": r.get("notes", []), "listings": r["price_fit"]["n"],
        }
    bands = [[lo, None if math.isinf(hi) else hi, name] for lo, hi, name in BANDS]
    return {"meta": meta, "best": [row(r) for r in best], "all": [row(r) for r in rows], "bands": bands}


def write(rank_path: Path, out: Path, sens_path: Path | None = None, title_date: str = "") -> list[Path]:
    rows = json.loads(rank_path.read_text())
    best = best_per_model(rows)
    annual = round(rows[0]["total_per_year"] / rows[0]["per_mile"])
    meta = {"annual_miles": annual, "date": title_date, "configs": len(rows), "models": len(best)}
    out.mkdir(parents=True, exist_ok=True)
    blob = json.dumps(chart_data(rows, best, meta)).replace("</", "<\\/")
    html = TEMPLATE.read_text().replace("/*DATA*/null", blob)
    chart = out / "cost-chart.html"
    chart.write_text(html)
    parts = ["## Ranked, best listing of each model", md_ranked(best),
             "## Cost breakdown per year", md_breakdown(best),
             "## Best in each price band", md_bands(rows)]
    if sens_path:
        parts += ["## Sensitivity", md_sensitivity(json.loads(sens_path.read_text()), best)]
    tables = out / "tables.md"
    tables.write_text("\n\n".join(parts) + "\n")
    return [chart, tables]


def cli_report(rank_path: str, out: str, sens_path: str = "", date: str = "") -> int:
    for p in write(Path(rank_path), Path(out), Path(sens_path) if sens_path else None, date):
        print(p)
    return 0
