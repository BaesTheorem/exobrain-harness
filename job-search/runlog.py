#!/usr/bin/env python3
"""Per-lane run record and yield report.

Without a structured record, the only trace of a daily scan is the model's
prose summary, and there is no way to answer "which lane finds the jobs I
apply to?". This module keeps one JSON line per lane run in
`state/runs.jsonl` and joins it with the tracker notes for the yield report.

Three ways in:
  - a lane imports it:      run = runlog.Run("freehire"); run.count(survivor=3); run.save()
  - any command, wrapped:   runlog.py wrap dice -- python3 job-search/dice.py "IT analyst"
                            (records exit code, duration, and the survivor / lead
                            counts parsed from the lane's own summary line)
  - the report:             runlog.py yield [--days 30]

The yield report counts, per lane: runs, failed runs, rows, survivors, leads
(from runs.jsonl), and then the tracker funnel by the notes' `source:` field
(the board or ATS that holds the posting) and by their `lane:` field (the
discovery lane that showed it first): notes, applied, invited, interviewed,
offer. A lane with many runs and no applied notes is a candidate to demote; a
lane that fails often is a tooling problem, not a dry source, and the report
keeps the two apart. Two more blocks measure the search itself: the discovery
delay (how long a posting was open before the tracker took it in) and the
recall on postings that the wide Workday lane sees for the first time.

INVARIANTS
- A wrapped command's output passes through unchanged, and its exit code is
  returned unchanged.
- One line per run, appended; the file is never rewritten.
"""

from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import math
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import jobprofile as P
import listings
from lawfirm import is_law_firm

# At most 7 digits, not after a digit or "/": a job id in a URL followed by
# the word "lead" once recorded 1,010,310,792,825 leads for jobspy.
COUNT_RE = re.compile(r"(?<![\d/])(\d{1,7})\s+(?:new\s+)?(?:verified\s+)?(survivors?|leads?|declined|title-dropped|unique|rows)\b", re.I)


def runs_file() -> Path:
    return P.state_dir() / "runs.jsonl"


class Run:
    def __init__(self, lane: str):
        self.lane = lane
        self.t0 = time.time()
        self.counts: dict[str, int] = {}
        self.notes: list[str] = []
        self.exit = 0

    def count(self, **kw: int) -> None:
        for k, v in kw.items():
            self.counts[k] = self.counts.get(k, 0) + int(v)

    def note(self, text: str) -> None:
        self.notes.append(text[:200])

    def save(self) -> None:
        if os.environ.get("RUNLOG_WRAPPED"):
            # Inside `runlog.py wrap`: hand the counts to the wrapper, which
            # writes the one record for this run.
            print("RUNLOG-COUNTS " + json.dumps({"counts": self.counts, "notes": self.notes}), flush=True)
            return
        rec = {"ts": dt.datetime.now().isoformat(timespec="seconds"), "lane": self.lane,
               "exit": self.exit, "secs": round(time.time() - self.t0, 1),
               "counts": self.counts, "notes": self.notes[:20]}
        with runs_file().open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")


def parse_counts(text: str) -> dict[str, int]:
    """Survivor / lead counts from a lane's summary line. The lanes print
    "N survivors | N leads | ..." in slightly different words."""
    out: dict[str, int] = {}
    # The summary line is the last line with two or more counts on it. Taking
    # the max over the whole output let a JD line ("571 leads ...") win.
    summary = [ln for ln in text.splitlines() if len(COUNT_RE.findall(ln)) >= 2]
    if summary:
        text = summary[-1]
    for n, word in COUNT_RE.findall(text):
        key = word.lower().rstrip("s")
        key = "rows" if key == "row" else key
        out[key] = max(out.get(key, 0), int(n))
    return out


def wrap(lane: str, cmd: list[str]) -> int:
    run = Run(lane)
    env = dict(os.environ, RUNLOG_WRAPPED=lane)
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1, env=env)
    buf = []
    own: dict | None = None
    assert proc.stdout is not None
    for line in proc.stdout:
        if line.startswith("RUNLOG-COUNTS "):
            own = json.loads(line.split(" ", 1)[1])
            continue
        sys.stdout.write(line)
        buf.append(line)
        if re.search(r"NOT RUN|DID NOT RUN|FAILED|BLOCKED|~ COVERAGE|TRUNCATED", line):
            run.note(line.strip())
    run.exit = proc.wait()
    if own:  # the lane counted itself; trust that over parsing its text
        run.count(**own["counts"])
        run.notes += own.get("notes", [])
    else:
        run.count(**parse_counts("".join(buf[-80:])))
    run.save()
    return run.exit


LATE_DAYS = 7  # the keyword lanes search this many days back (angles.WINDOW)
SMALL_SOURCE = 5  # the funnel table folds a source with fewer notes into one line
KEY_RE = re.compile(r"^([A-Za-z_]\w*):[ \t]*(.*)$", re.M)


def fields(text: str) -> dict[str, str]:
    """Frontmatter of a note, or of a ledger row's saved text, as plain strings."""
    if text.startswith("---"):
        text = text[3:]
    fm = text.split("\n---", 1)[0]
    return {k: v.strip().strip("'\"").strip() for k, v in KEY_RE.findall(fm)}


def tracker_rows() -> list[dict[str, str]]:
    """Every tracked posting: the job-listing notes, then the near-miss ledger."""
    rows = []
    for root, dirs, files in P.walk_roots():
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for name in files:
            if not name.endswith(".md"):
                continue
            try:
                f = fields((Path(root) / name).read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
            if f.get("type", "").startswith("job-listing"):
                rows.append(f)
    # retired near-miss notes still count in the funnel
    for r in listings.load_ledger():
        f = fields(r.get("text") or "")
        f.update(status="skipped", applied="false", source=r.get("source") or f.get("source", ""),
                 date_added=r.get("date_added") or f.get("date_added", ""))
        rows.append(f)
    return rows


def stage(f: dict[str, str]) -> set[str]:
    """How far one posting got: applied, invited, interviewed, offer.

    `invited` is the employer's answer to the application: it asked for a
    screen, an interview, a recorded video or a work test (`invite_date`). An
    invitation that Alex declined counts, because the application passed the
    resume filter. `interviewed` needs `interviewed: true`, and `interviewed:
    false` is not a screen: until 2026-12-30 a loose key match counted it as
    one, and the screen column was several times too high.
    """
    if f.get("applied", "").lower() != "true":
        return set()  # a closed or withdrawn note is not an application
    status = f.get("status", "").lower()
    talked = f.get("interviewed", "").lower() == "true"
    got = {"applied"}
    if f.get("invite_date") or talked or status in ("interviewing", "offer"):
        got.add("invited")
    if talked:
        got.add("interviewed")
    if status == "offer":
        got.add("offer")
    return got


def source_of(f: dict[str, str]) -> str:
    s = (f.get("source") or "unknown").lower()
    return "url" if s.startswith("http") else s


def employer_kind(f: dict[str, str]) -> str:
    """Law firm = `law_firm: true` in the frontmatter, else lawfirm.is_law_firm() on `company`."""
    flag = f.get("law_firm", "").lower()
    law = flag == "true" if flag in ("true", "false") else is_law_firm(f.get("company", ""))
    return "law firm" if law else "other"


def funnel(rows: list[dict[str, str]], key) -> dict[str, collections.Counter]:
    """{key(row): Counter(notes, skipped, applied, invited, interviewed, offer)}"""
    out: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for f in rows:
        c = out[key(f)]
        c["notes"] += 1
        c["skipped"] += f.get("status", "").lower() == "skipped"
        c.update(stage(f))
    return out


def wilson_upper(k: int, n: int, z: float = 1.96) -> float:
    """Upper end of the 95% Wilson interval for k of n."""
    if not n:
        return 1.0
    p = k / n
    return (p + z * z / (2 * n) + z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))) / (1 + z * z / n)


def low_yield(c: collections.Counter, total: collections.Counter) -> bool:
    """True when the applications per tracked posting of one source are below
    the rate of all other sources, with the 95% interval wholly under it. A
    source with a small number of postings cannot get this mark."""
    rest = total["notes"] - c["notes"]
    return rest > 0 and wilson_upper(c["applied"], c["notes"]) < (total["applied"] - c["applied"]) / rest


def delay(f: dict[str, str]) -> int | None:
    """Days from the employer's posting date to the day the tracker took the posting in."""
    try:
        days = (dt.date.fromisoformat(f["date_added"][:10]) - dt.date.fromisoformat(f["posted"][:10])).days
    except (KeyError, ValueError):
        return None
    return max(days, 0)


def delay_table(rows: list[dict[str, str]], since: str) -> tuple[dict[str, list[int]], int]:
    """({source: [delay, ...]} plus "ALL", count of rows with no usable dates) for rows added since `since`."""
    by: dict[str, list[int]] = collections.defaultdict(list)
    undated = 0
    for f in rows:
        if (f.get("date_added") or "") < since:
            continue
        d = delay(f)
        if d is None:
            undated += 1
            continue
        by[source_of(f)].append(d)
        by["ALL"].append(d)
    return by, undated


def recall_file() -> Path:
    return P.state_dir() / "recall.jsonl"


def recall_counts(since: str) -> dict[str, list[int]]:
    """{"window"|"all": [postings, already tracked]} from the first-sighting checks.

    workday_wide.py writes one line per in-lane posting that was older than
    LATE_DAYS when that lane saw it for the first time. The keyword lanes had
    that long to find it, so "already tracked" is their recall on a sample
    that no lane picked. A posting counts one time: a poll that died after it
    wrote its lines writes them again on the next read.
    """
    out = {"window": [0, 0], "all": [0, 0]}
    f = recall_file()
    seen = set()
    for line in f.read_text().splitlines() if f.exists() else []:
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue
        key = (r.get("board"), r.get("req"))
        if r.get("req") and key in seen:
            continue
        seen.add(key)
        for k in ("all", "window") if r.get("ts", "") >= since else ("all",):
            out[k][0] += 1
            out[k][1] += bool(r.get("tracked"))
    return out


def pct(n: int, d: int) -> str:
    return f"{n / d:.0%}" if d else "-"


def report(days: int) -> None:
    since = (dt.datetime.now() - dt.timedelta(days=days)).isoformat()
    lanes: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    f = runs_file()
    for line in f.read_text().splitlines() if f.exists() else []:
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue
        if r.get("ts", "") < since:
            continue
        c = lanes[r["lane"]]
        c["runs"] += 1
        c["failed"] += r.get("exit", 0) != 0
        c["secs"] += int(r.get("secs", 0))
        for k in ("rows", "survivor", "lead"):
            n = r.get("counts", {}).get(k, 0)
            c[k] += n if n < 10**7 else 0  # old records hold misparsed job ids

    print(f"LANE RUNS, last {days} days ({f})")
    print(f"  {'lane':18}{'runs':>6}{'failed':>8}{'rows':>8}{'surv':>7}{'leads':>7}{'min':>6}")
    for lane, c in sorted(lanes.items(), key=lambda kv: -kv[1]["survivor"]):
        print(f"  {lane:18}{c['runs']:>6}{c['failed']:>8}{c['rows']:>8}{c['survivor']:>7}"
              f"{c['lead']:>7}{c['secs'] // 60:>6}")
    if not lanes:
        print("  (no runs recorded yet: wrap the lanes with `runlog.py wrap <lane> -- <cmd>`)")

    rows = tracker_rows()
    cols = ("notes", "skipped", "applied", "invited", "interviewed", "offer")
    print("\nTRACKER FUNNEL by note `source:` (all time)")
    print(f"  {'source':22}" + "".join(f"{c:>12}" for c in cols) + f"{'per 100':>9}")
    by_source = funnel(rows, source_of)
    total: collections.Counter = collections.Counter()
    for c in by_source.values():
        total.update(c)
    small: collections.Counter = collections.Counter()
    folded = 0

    def cells(name: str, c: collections.Counter, mark: str = "") -> str:
        return (f"  {name[:21]:22}" + "".join(f"{c[k]:>12}" for k in cols)
                + f"{100 * c['applied'] / max(c['notes'], 1):>9.1f}{mark}")

    for src, c in sorted(by_source.items(), key=lambda kv: (-kv[1]["applied"], -kv[1]["notes"])):
        if c["notes"] < SMALL_SOURCE:
            small.update(c)
            folded += 1
            continue
        print(cells(src, c, "  LOW" if low_yield(c, total) else ""))
    if folded:
        print(cells(f"({folded} small sources)", small))
    print(cells("ALL", total))
    print("  invited = the employer asked for a screen, an interview or a work test (declined ones count).")
    print("  per 100 = applications per 100 tracked postings. LOW = the 95% interval of that rate is")
    print("  wholly below the rate of all other sources: the JD reads of this source give less.")

    # `source` names the board or the ATS, and several lanes feed one ATS. `lane` names what found the posting.
    by_lane = funnel([f for f in rows if f.get("lane")], lambda f: f["lane"].lower())
    if by_lane:
        lane_total: collections.Counter = collections.Counter()
        for c in by_lane.values():
            lane_total.update(c)
        print("\nTRACKER FUNNEL by discovery lane (`lane:` field, on notes from 2026-12-31)")
        print(f"  {'lane':22}" + "".join(f"{c:>12}" for c in cols) + f"{'per 100':>9}")
        for name, c in sorted(by_lane.items(), key=lambda kv: (-kv[1]["applied"], -kv[1]["notes"])):
            print(cells(name, c, "  LOW" if low_yield(c, lane_total) else ""))
        print(cells("ALL", lane_total))

    # Is law-firm IT really Alex's strongest lane? The invitation rate answers it.
    print("\nTRACKER FUNNEL by employer type (law_firm field, else name match)")
    print(f"  {'employer':22}{'notes':>8}{'applied':>10}{'invited':>10}{'rate':>7}")
    for kind, c in sorted(funnel(rows, employer_kind).items()):
        print(f"  {kind:22}{c['notes']:>8}{c['applied']:>10}{c['invited']:>10}{pct(c['invited'], c['applied']):>7}")

    day = since[:10]
    by, undated = delay_table(rows, day)
    late = f"{LATE_DAYS + 1}+ d"
    print(f"\nDISCOVERY DELAY, postings added in the last {days} days (date_added minus posted)")
    print(f"  {'source':22}{'n':>6}{'median':>8}{'0-1 d':>8}{'2-' + str(LATE_DAYS) + ' d':>8}{late:>8}")
    for src, ds in sorted(by.items(), key=lambda kv: (kv[0] == "ALL", -len(kv[1]))):
        if len(ds) < 5 and src != "ALL":
            continue
        ds.sort()
        n = len(ds)
        print(f"  {src[:21]:22}{n:>6}{ds[n // 2]:>8}{pct(sum(d <= 1 for d in ds), n):>8}"
              f"{pct(sum(1 < d <= LATE_DAYS for d in ds), n):>8}{pct(sum(d > LATE_DAYS for d in ds), n):>8}")
    print(f"  {undated} rows have no posted date and are left out. The {late} column is a floor for what the")
    print("  lanes miss in the first week: a posting that no lane found is not in any row.")

    rc = recall_counts(day)
    print(f"\nRECALL (in-lane postings older than {LATE_DAYS} days when the wide Workday lane first saw them)")
    if not rc["all"][0]:
        print(f"  (no checks recorded yet: workday_wide.py writes {recall_file().name})")
    else:
        print(f"  {'window':22}{'postings':>10}{'tracked':>10}{'recall':>8}")
        for label, k in ((f"last {days} days", "window"), ("all time", "all")):
            print(f"  {label:22}{rc[k][0]:>10}{rc[k][1]:>10}{pct(rc[k][1], rc[k][0]):>8}")
        print("  Two limits. The sample holds Workday employers only, and only postings that stayed")
        print("  open, which raises the figure. A posting that a lane showed and the scan dropped with")
        print("  no note and no ledger row counts as missed, which lowers it.")


def main() -> int:
    ap = argparse.ArgumentParser(description="per-lane run record and yield report")
    sub = ap.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("wrap", help="run a lane command and record it")
    w.add_argument("lane")
    w.add_argument("command", nargs=argparse.REMAINDER)
    y = sub.add_parser("yield", help="per-lane yield and tracker funnel")
    y.add_argument("--days", type=int, default=30)
    a = ap.parse_args()
    if a.cmd == "wrap":
        cmd = a.command[1:] if a.command[:1] == ["--"] else a.command
        if not cmd:
            ap.error("wrap needs a command after --")
        return wrap(a.lane, cmd)
    report(a.days)
    return 0


if __name__ == "__main__":
    sys.exit(main())
