#!/usr/bin/env python3
"""Gate 4 (strong fit) as arithmetic, not as a feeling. Also checks gate 1.

Every listing note that survives gates 1-3 carries a `## Fit scorecard` table,
one row per JD line, each scored against the verb-level Capability Boundaries
table in the gitignored Claude Reference. This script reads those tables and
decides gate 4, so a fluent "why this fits" paragraph can no longer pass a role
the rows do not support.

Table format (columns in this order, extra columns ignored):

    | # | JD line | Kind | Asks | Alex | Verdict | Evidence |
    |---|---|---|---|---|---|---|
    | 1 | "Deploy and maintain AVD environments" | core | Own/Build | Support | Unmet | Boundaries: AVD deployment |

    Kind     knockout (a hard bar: degree with no equivalent clause, citizenship,
                       clearance, license) | required (a stated qualification) |
             core (a primary duty) | preferred (not scored)
    Asks / Alex  Own/Build | Administer | Operate | Support | Exposure | None | n/a
    Verdict  Met | Partial | Unmet

Gate 1 (location) runs first, from the `location_evidence` frontmatter field:
    remote-jd       the JD text itself says the seat is remote
    remote-ats      the employer ATS location or remote-type field says remote
    kc-local        on-site or hybrid, confirmed inside the KC metro (on-site floor)
    warm-exception  a documented per-firm exception in the Claude Reference
    fellowship      fellowship lane, location-agnostic (also implied by role_type)
    label           only an aggregator label (LinkedIn "Remote") says remote
    relocation      the seat is on-site or hybrid outside the KC metro

    NOLOC       the field is missing or `label`. An aggregator label is not
                evidence (RGA EAM Analyst, 2026-09-24: LinkedIn said Remote, the
                ATS said Hybrid in St. Louis, and the note sat as a candidate
                for 17 days). Treated as a FAIL until the evidence is recorded
    RELOC       `relocation`. A FAIL
    CONFLICT    a lane script (workday.py) declined the same req and wrote
                `lane_decline` on the note. Reported, never enforced, because a
                lane reads coarse location buckets and can be wrong (one employer files a fully
                remote seat under its home-office city). Resolve it
                by correcting `location_evidence` and deleting `lane_decline`

Intermediary reposts (Alex, 2026-10-19), checked before every gate:
    REPOST      the note's company, source, or apply_url names an intermediary
                that reposts other employers' jobs and applies on their behalf
                (Jobgether and similar, see INTERMEDIARY), and the note has no
                `original_listing: "<employer ATS URL>"`. Alex applied through
                Jobgether to a role whose employer had its own
                Greenhouse posting and a hiring manager asking for direct
                contact. Find the original first. If a real search fails, record
                `original_unfound: "<what was searched>"`. Reported, never
                enforced: the role can still be a fit

Gate 3 (comp), the unlisted case only (Alex, 2026-10-11): no listed pay is a
DQ by default.
    NOCOMP      `comp_listed: false` (or no comp_max) and no `comp_inference`.
                `comp_inference: "<evidence>"` records a confident case that the
                band reaches the floor (same-employer postings, role level, firm
                size). "Probably fine" is not evidence. A FAIL

Decision (gate 4):
    INVALID     a numbered row does not parse, or a verdict contradicts its own
                levels (Met while Alex is below what the JD asks, or Unmet while
                he reaches it). Fix the table; an INVALID note is never enforced.
    FAIL        an Unmet `knockout` row, or
                score < THRESHOLD (0.65), where score = (Met + 0.5 * Partial) / scored rows
    INCOMPLETE  fewer than MIN_ROWS scored rows (the scorer skimmed)
    UNSCORED    no scorecard section
    BADYAML     the frontmatter is not valid YAML (usually a quoted value that
                holds more double quotes). Obsidian then shows the note with NO
                properties, so it drops out of every Bases view. Reported first,
                never enforced; fix the line it names.
    NOJD        no archived JD on the note (under MIN_JD_CHARS of posting text). Treated as a FAIL: --enforce declines it,
                and --restore brings it back once a JD and a passing table exist
    OVERRIDE    the frontmatter has `fit_override: "<reason>"`. Alex's deliberate
                exception, for gate 1 or gate 4; reported with the reason, never enforced
    PASS        otherwise

Usage:
    fit-gate.py                     report on active candidate notes
    fit-gate.py --note <path> ...   report on specific notes (use this in a scan)
    fit-gate.py --all               include declined / skipped / closed notes
    fit-gate.py --write             stamp fit_score + fit_gate into frontmatter
    fit-gate.py --enforce           --write, and decline FAIL notes: status skipped,
                                    declined true, and a `## Why skipped` section
                                    that quotes the failing rows; the note is then
                                    retired to the near-miss ledger (listings.py)
                                    unless its folder holds an artifact
    fit-gate.py --restore           --write, and undo this script's own decline on
                                    notes that now PASS (after a rule or threshold
                                    change). A decline it did not write is left alone.

Built 2026-10-09 after a sysadmin seat passed as "his day job restated" at
roughly 50% real overlap.

INVARIANTS
- The threshold and weights live here and nowhere else; the skill cites this file.
- --enforce never touches a note that is applied, interviewing, or offer.
- A note without a scorecard is never declined by --enforce, only reported.
- Gate 1 reads only `location_evidence` (and role_type), never the `remote`
  boolean: that boolean is what an aggregator label filled in.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

import listings

ROOT = "/Users/alexhedtke/Exobrain/Projects/Get new job/Job Listings"
# Calibrated 2026-10-09 against 30 past applications scored blind (vault note
# "Fit Gate Calibration 2026-10-09"): every one that got a screen scored 0.66+,
# none of 12 under 0.65 did, and 0.80 would have blocked 3 of the 5 screens.
# Re-run the calibration when about ten more outcomes exist.
THRESHOLD = 0.65
MIN_ROWS = 5
WEIGHT = {"met": 1.0, "partial": 0.5, "unmet": 0.0}
KINDS = ("knockout", "required", "core", "preferred")
SCORED = ("knockout", "required", "core")
# Which kinds veto on an Unmet row. Narrowed to `knockout` by Alex on
# 2026-10-09: an unmet `required` skill or tool line is scored, not a veto.
# Blind controls showed employers interviewing him past such lines (Nerdio's
# "deploying AVD", Horizon3's "familiarity with Jira").
KNOCKOUT_KINDS = ("knockout",)
LEVEL = {"own/build": 5, "own": 5, "build": 5, "administer": 4, "operate": 3,
         "support": 2, "exposure": 1, "none": 0, "n/a": None}
PROTECTED = {"applied", "interviewing", "offer"}
# Sites that repost another employer's job and put their own apply flow (often
# an AI shortlist) in front of it. Matched against company, source, apply_url.
INTERMEDIARY = re.compile(
    r"jobgether|talenthop|swooped|theladders|\bladders\b|remotehunter|jobright|lensa|hirify"
    r"|\(client|unnamed|confidential company",
    re.I,
)


def yaml_error(fm: str) -> str:
    """'' when the frontmatter parses as YAML, else the parser's short message.

    Matrix Medical (2026-10-29) had verification_signals: "JD: "Location: ..."";
    Obsidian read no properties, so the note vanished from the Active view."""
    try:
        import yaml
    except ImportError:
        return ""
    try:
        yaml.safe_load(fm)
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        line = fm.split("\n")[mark.line] if mark is not None and mark.line < len(fm.split("\n")) else ""
        return f"frontmatter is not valid YAML at line {mark.line + 1 if mark else '?'}: {line[:90]}"
    return ""


def frontmatter(txt: str) -> tuple[str, int]:
    m = re.match(r"---\n(.*?)\n---\n", txt, re.S)
    return (m.group(1), m.end()) if m else ("", 0)


def field(fm: str, key: str) -> str:
    m = re.search(r"^%s:[ \t]*(.*)$" % key, fm, re.M)
    if not m:
        return ""
    v = m.group(1).strip()
    if len(v) >= 2 and v[0] == v[-1] == "'":
        return v[1:-1].replace("''", "'")  # YAML single-quoted scalar
    return v.strip('"')


def set_field(fm: str, key: str, value: str) -> str:
    line = f"{key}: {value}"
    if re.search(r"^%s:" % key, fm, re.M):
        return re.sub(r"^%s:.*$" % key, line, fm, count=1, flags=re.M)
    return fm + "\n" + line


def level(cell: str) -> int | None:
    key = cell.lower().replace(" ", "")
    return LEVEL.get(key)


def scorecard_rows(txt: str) -> list[dict] | None:
    """Parse the table. A numbered row that cannot be parsed comes back with an
    `error` key instead of being dropped, so a malformed table cannot pass."""
    m = re.search(r"^## Fit scorecard[^\n]*\n(.*?)(?=^#{1,2} |^> \[!|\Z)", txt, re.S | re.M)
    if not m:
        return None
    rows = []
    for line in m.group(1).splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if not re.match(r"\|\s*\d+\s*\|", line.strip()):
            continue
        if len(cells) < 6:
            rows.append({"error": f"row {cells[0]}: {len(cells)} cells (a pipe inside a quote?)"})
            continue
        kind, verdict = cells[2].lower(), cells[5].lower().strip("* ")
        if kind not in KINDS or verdict not in WEIGHT:
            rows.append({"error": f"row {cells[0]}: kind {cells[2]!r} / verdict {cells[5]!r} not recognized"})
            continue
        row = {"line": cells[1], "kind": kind, "verdict": verdict,
               "asks": level(cells[3]), "alex": level(cells[4]),
               "evidence": cells[6] if len(cells) > 6 else ""}
        a, b = row["asks"], row["alex"]
        if a is not None and b is not None:
            if verdict == "met" and b < a:
                row["error"] = f"row {cells[0]}: Met, but Alex {cells[4]} is below the {cells[3]} the JD asks"
            elif verdict == "unmet" and a > 0 and b >= a:
                row["error"] = f"row {cells[0]}: Unmet, but Alex {cells[4]} reaches the {cells[3]} the JD asks"
        rows.append(row)
    return rows


JD_CALLOUT = re.compile(r"^> \[!\w+\]-? Raw JD[^\n]*\n((?:>[^\n]*\n?)*)", re.M)
JD_SECTION = re.compile(r"^#{1,3} (?:Raw Job Description|Full job description|Raw JD)[^\n]*\n(.*?)(?=^#{1,2} |\Z)",
                        re.M | re.S | re.I)
# A real posting runs 2,000+ characters; under 1,000 is a search-result row or a
# placeholder. Measured 2026-10-09: 409 of 530 archived JDs are 2,000+, and every
# sub-1,000 block on a candidate note was a stub.
MIN_JD_CHARS = 1000


def has_jd(txt: str) -> bool:
    m = JD_CALLOUT.search(txt) or JD_SECTION.search(txt)
    return bool(m) and len(m.group(1)) >= MIN_JD_CHARS


LOC_OK = {"remote-jd", "remote-ats", "kc-local", "warm-exception", "fellowship"}


def gate1(fm: str) -> tuple[str, list[str]] | None:
    """None when gate 1 is satisfied, else (verdict, reasons)."""
    if field(fm, "lane_decline"):
        return "CONFLICT", [f"lane decline: {field(fm, 'lane_decline')}"]
    if field(fm, "role_type") == "fellowship":
        return None
    ev = field(fm, "location_evidence").lower()
    if ev in LOC_OK:
        return None
    if ev == "relocation":
        return "RELOC", [f"gate 1: on-site or hybrid outside the KC metro ({field(fm, 'location')})"]
    return "NOLOC", [f"gate 1 unverified: location_evidence is {ev or 'missing'}; record what the JD or ATS says"]


def gate0(fm: str) -> tuple[str, list[str]] | None:
    """None unless an intermediary repost has no original listing recorded."""
    seen = " ".join(field(fm, k) for k in ("company", "source", "apply_url"))
    m = INTERMEDIARY.search(seen)
    if not m or field(fm, "original_listing") or field(fm, "original_unfound"):
        return None
    return "REPOST", [f"intermediary repost ({m.group(0)}): find the employer's own posting and record original_listing (or original_unfound)"]


def gate3(fm: str) -> tuple[str, list[str]] | None:
    """None when pay is listed or a confident inference is recorded."""
    listed = field(fm, "comp_listed").lower() != "false" and field(fm, "comp_max") not in ("", "null")
    if listed or field(fm, "comp_inference"):
        return None
    return "NOCOMP", ["gate 3: comp unlisted and no comp_inference recorded (run job-search/comp-infer.py --note <path> --write)"]


def judge(rows: list[dict] | None) -> tuple[str, float | None, list[str]]:
    if rows is None:
        return "UNSCORED", None, []
    errors = [r["error"] for r in rows if "error" in r]
    good = [r for r in rows if "line" in r]
    scored = [r for r in good if r["kind"] in SCORED]
    if errors:
        partial = sum(WEIGHT[r["verdict"]] for r in scored) / len(scored) if scored else None
        return "INVALID", partial, errors
    if len(scored) < MIN_ROWS:
        return "INCOMPLETE", None, [f"only {len(scored)} scored rows (minimum {MIN_ROWS})"]
    score = sum(WEIGHT[r["verdict"]] for r in scored) / len(scored)
    reasons = [f"knockout: {r['line']}" for r in scored
               if r["kind"] in KNOCKOUT_KINDS and r["verdict"] == "unmet"]
    if score < THRESHOLD:
        reasons.append(f"score {score:.2f} < {THRESHOLD:.2f}")
    return ("FAIL" if reasons else "PASS"), score, reasons


def why_skipped(score: float | None, reasons: list[str], rows: list[dict]) -> str:
    if any(r.startswith("gate 3") for r in reasons):
        return "## Why skipped\nGate 3 failed in `job-search/fit-gate.py`.\n\n" + "".join(f"- {r}\n" for r in reasons) + "\n"
    if any(r.startswith("gate 1") for r in reasons):
        return "## Why skipped\nGate 1 failed in `job-search/fit-gate.py`.\n\n" + "".join(f"- {r}\n" for r in reasons) + "\n"
    unmet = [r for r in rows if r.get("kind") in SCORED and r.get("verdict") == "unmet"]
    out = ["## Why skipped",
           f"Gate 4 failed in `job-search/fit-gate.py` (score {score:.2f}, threshold {THRESHOLD:.2f}).", ""]
    out += [f"- {r}" for r in reasons if not r.startswith("knockout")]
    out += [f"- Unmet {r['kind']}: {r['line']}" for r in unmet]
    return "\n".join(out) + "\n\n"


def enforce(path: str, txt: str, score: float | None, reasons: list[str], rows: list[dict]) -> str:
    fm, end = frontmatter(txt)
    fm = set_field(fm, "status", "skipped")
    fm = set_field(fm, "declined", "true")
    body = txt[end:]
    if "## Why skipped" not in body:
        block = why_skipped(score, reasons, rows)
        anchor = body.find("## Fit scorecard")
        body = body[:anchor] + block + body[anchor:] if anchor >= 0 else body + "\n" + block
    return f"---\n{fm}\n---\n" + body


GENERATED = re.compile(r"## Why skipped\nGate [134] failed in `job-search/fit-gate.py`.*?(?=^## |\Z)", re.S | re.M)


def restore(txt: str) -> str | None:
    """Reverse enforce(): only when the Why skipped block is the one it wrote."""
    fm, end = frontmatter(txt)
    body = txt[end:]
    if field(fm, "declined") != "true" or not GENERATED.search(body):
        return None
    fm = set_field(set_field(fm, "status", "candidate"), "declined", "false")
    return f"---\n{fm}\n---\n" + GENERATED.sub("", body, count=1)


def notes(paths: list[str], include_all: bool) -> list[str]:
    if paths:
        return paths
    out = []
    for dirpath, _, files in os.walk(ROOT):
        for fn in files:
            if not fn.endswith(".md"):
                continue
            p = os.path.join(dirpath, fn)
            fm, _ = frontmatter(open(p, encoding="utf-8").read())
            if field(fm, "type") != "job-listing":
                continue
            active = (field(fm, "status") == "candidate" and field(fm, "applied") != "true"
                      and field(fm, "declined") != "true")
            if include_all or active:
                out.append(p)
    return sorted(out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--note", nargs="+", action="extend", default=[])
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--enforce", action="store_true")
    ap.add_argument("--restore", action="store_true")
    a = ap.parse_args()

    tally: dict[str, int] = {}
    retired: list[str] = []
    for p in notes(a.note, a.all):
        txt = open(p, encoding="utf-8").read()
        rows = scorecard_rows(txt)
        verdict, score, reasons = judge(rows)
        if not has_jd(txt):
            # Gate 4 is unscorable without the posting text. A note built from a
            # search-result row (Blue Rose, 2026-09-19) sat as a candidate for three weeks.
            verdict, score, reasons = "NOJD", 0.0, [f"no JD archived on the note (under {MIN_JD_CHARS} characters of posting text); gate 4 cannot be scored"]
        fm0 = frontmatter(txt)[0]
        loc = gate0(fm0) or gate1(fm0) or gate3(fm0)
        if loc and verdict != "INVALID":
            # Gate 1 outranks gate 4: a perfect fit in the wrong city is still a no.
            verdict, reasons = loc[0], loc[1]
        bad = yaml_error(fm0)
        if bad:
            verdict, reasons = "BADYAML", [bad] + reasons
        override = field(frontmatter(txt)[0], "fit_override")
        if override and verdict in ("FAIL", "INVALID", "INCOMPLETE", "UNSCORED", "NOLOC", "RELOC", "CONFLICT", "NOCOMP", "REPOST"):
            reasons = [f"overridden ({verdict}): {override}"] + reasons
            verdict = "OVERRIDE"
        tally[verdict] = tally.get(verdict, 0) + 1
        shown = f"{score:.2f}" if score is not None else "  - "
        print(f"{verdict:<10} {shown}  {os.path.basename(p)[:-3]}")
        for r in reasons:
            print(f"{'':16}{r[:150]}")
        if not (a.write or a.enforce or a.restore) or verdict in ("OVERRIDE", "BADYAML"):
            continue
        if score is None and verdict not in ("NOLOC", "RELOC", "CONFLICT", "NOCOMP", "REPOST"):
            continue
        fm, end = frontmatter(txt)
        if score is not None:
            fm = set_field(fm, "fit_score", f"{score:.2f}")
        fm = set_field(fm, "fit_gate", verdict.lower())
        txt = f"---\n{fm}\n---\n" + txt[end:]
        if a.enforce and verdict in ("FAIL", "NOJD", "NOLOC", "RELOC", "NOCOMP") and field(fm, "status") not in PROTECTED:
            txt = enforce(p, txt, score, reasons, rows or [])
            retired.append(p)
        if a.restore and verdict == "PASS":
            back = restore(txt)
            if back is not None:
                txt = back
                print(f"{'':16}-> restored (status candidate)")
        with open(p, "w", encoding="utf-8") as f:
            f.write(txt)
        if retired and retired[-1] == p:
            # Alex 2026-10-28: near-misses keep no note. The ledger holds the full
            # text for dedup; `listings.py restore "<name>"` brings it back.
            root = listings.P.listings_dir()
            if listings.has_artifacts(Path(p), root):
                print(f"{'':16}-> declined (status skipped); kept, its folder holds artifacts")
            else:
                listings.retire(Path(p), root)
                print(f"{'':16}-> declined, note retired to the near-miss ledger")
    print("\n" + "  ".join(f"{k} {v}" for k, v in sorted(tally.items())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
