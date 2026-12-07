#!/usr/bin/env python3
"""Oracle Recruiting Cloud (Oracle HCM Candidate Experience) board lane for /job-search.

The Workday lane's twin for employers whose careers site runs on Oracle HCM
(careers.oracle.com itself, and any `<pod>.fa.<dc>.oraclecloud.com/hcmUI/
CandidateExperience/...` site). Pin a board from the URL a person shares,
filters included, then poll it on every discovery pass and diff against the
last snapshot. Built 2026-12-07 for a warm-referral employer.

Two unauthenticated REST endpoints sit behind every Candidate Experience site
(verified live 2026-12-07):

    list    GET https://<host>/hcmRestApi/resources/latest/recruitingCEJobRequisitions
                ?onlyData=true&expand=requisitionList.secondaryLocations
                &finder=findReqs;siteNumber=<CX_n>,latitude=..,longitude=..,radius=25,
                        radiusUnit=MI,keyword=..,limit=..,offset=..,sortBy=POSTING_DATES_DESC
    detail  GET https://<host>/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails
                ?expand=all&onlyData=true&finder=ById;Id="<id>",siteNumber=<CX_n>

A vanity domain (careers.oracle.com) does not proxy the REST API, but its HTML
names the real pod host and site number, so `--add` reads them from the page.
The geolocation params in a shared URL are the location filter applied
server-side, the same way Workday facets are. The detail record carries the
full JD, and US postings state the pay range in it ("Hiring Range in USD from
$25.82 to $50.43 per hour; from: $53,700 to $104,900 per annum"), so gate 3 is
mechanical.

Board config (gitignored, it names where Alex applies): state/oraclehcm-boards.json.
Shape: state/oraclehcm-boards.example.json.

Usage:
    python3 oraclehcm.py --add "<careers URL>" [--why "..."] [--warm]
    python3 oraclehcm.py --list
    python3 oraclehcm.py              # poll, diff vs snapshot, gate, report
    python3 oraclehcm.py --full       # gate every posting, not just new ones

INVARIANTS:
  - A board's first poll is a baseline (nothing reported) unless --full.
  - A req whose detail fetch failed stays out of the snapshot, so the next run
    gates it as new.
  - At a warm board, no posting is dropped silently: off-lane titles print in
    their own list.
"""

import argparse
import concurrent.futures
import datetime as dt
import html
import io
import json
import os
import re
import sys
import urllib.parse
import urllib.request

from comp_floors import comp_floor, onsite_floor
from workday import DROP, HYBRID, KC_METRO, KEEP, NON_US, REMOTE, gate_comp, parse_comp

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
COMP_FLOOR = comp_floor()
ONSITE_FLOOR = onsite_floor()
STATE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "state")
BOARDS = os.path.join(STATE_DIR, "oraclehcm-boards.json")
SNAPSHOT = os.path.join(STATE_DIR, "oraclehcm-snapshot.json")
PAGE = 100
MAX_PAGES = 20
STALE_DAYS = 45
API = "/hcmRestApi/resources/latest/"

# On an Oracle-hosted board "Oracle" and "Cerner" name the employer and its
# product line, so the shared DROP list must not drop them here.
DROP_HERE = re.compile(DROP.pattern.replace("epic|cerner|workday|oracle|", "epic|workday|"), re.I)
# Oracle titles its L1/L2 application and infrastructure support seats "Support
# Engineer", which the shared KEEP list misses ("technical support" only). The
# first run (2026-12-07) put 10 of them in the off-lane list.
KEEP_HERE = re.compile(KEEP.pattern + r"|\bsupport engineer\b|\bsupport analyst\b", re.I)
ANNUM = re.compile(r"\$\s?([\d,]+)\s*to\s*\$\s?([\d,]+)\s*per annum", re.I)
# The geolocation and search params that a Candidate Experience URL can carry.
URL_PARAMS = {"latitude", "longitude", "radius", "radiusUnit", "keyword", "location",
              "locationId", "locationLevel", "workLocationCountryCode"}


def _get(url: str, timeout: int = 30) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def in_lane(title: str) -> bool:
    return bool(KEEP_HERE.search(title)) and not DROP_HERE.search(title)


def resolve(url: str) -> dict:
    """Board config from a careers URL: pod host, site number, server-side filters."""
    u = urllib.parse.urlparse(url)
    q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items() if k in URL_PARAMS}
    if q.get("location"):  # double-encoded in shared URLs ("%252C")
        q["location"] = urllib.parse.unquote(q["location"])
    host = u.netloc
    m = re.search(r"/sites/([^/]+)", u.path)
    site = m.group(1) if m else ""
    if ".oraclecloud.com" not in host or not site.startswith("CX"):
        page = _get(url)
        hm = re.search(r"([a-z0-9]+\.fa\.[a-z0-9]+\.oraclecloud\.com)", page)
        sm = re.search(r"siteNumber=(CX_?\d*)", page)
        if not hm or not sm:
            raise SystemExit("could not find the Oracle HCM host and site number in %s" % url)
        host, site = hm.group(1), sm.group(1)
    return {"host": host, "site": site, "filters": q, "url": url}


def finder(board: dict, offset: int) -> str:
    f = board["filters"]
    parts = ["siteNumber=%s" % board["site"]]
    for k in ("latitude", "longitude", "radius", "radiusUnit", "keyword", "locationId",
              "locationLevel", "workLocationCountryCode"):
        if f.get(k):
            parts.append("%s=%s" % (k, urllib.parse.quote(str(f[k]), safe="")))
    parts += ["limit=%d" % PAGE, "offset=%d" % offset, "sortBy=POSTING_DATES_DESC"]
    return ("https://%s%srecruitingCEJobRequisitions?onlyData=true"
            "&expand=requisitionList.secondaryLocations&finder=findReqs;%s"
            % (board["host"], API, ",".join(parts)))


def poll(board: dict) -> tuple[dict, int]:
    """All postings on the filtered board: {id: row}, plus the board's own total."""
    jobs: dict[str, dict] = {}
    total = 0
    for page in range(MAX_PAGES):
        d = json.loads(_get(finder(board, page * PAGE)))
        item = (d.get("items") or [{}])[0]
        total = item.get("TotalJobsCount") or total
        reqs = item.get("requisitionList") or []
        for j in reqs:
            locs = [j.get("PrimaryLocation") or ""] + [
                x.get("Name") or "" for x in j.get("secondaryLocations") or []]
            jobs[str(j["Id"])] = {
                "title": j.get("Title") or "", "loc": " / ".join(x for x in locs if x),
                "posted": (j.get("PostedDate") or "")[:10],
                "url": "https://%s/hcmUI/CandidateExperience/en/sites/%s/job/%s"
                       % (board["host"], board["site"], j["Id"])}
        if len(reqs) < PAGE or len(jobs) >= total:
            break
    return jobs, total


def detail(board: dict, jid: str) -> dict:
    url = ("https://%s%srecruitingCEJobRequisitionDetails?expand=all&onlyData=true"
           '&finder=ById;Id=%%22%s%%22,siteNumber=%s' % (board["host"], API, jid, board["site"]))
    d = json.loads(_get(url))["items"][0]
    text = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", d.get(k) or "")) for k in (
        "ExternalDescriptionStr", "ExternalResponsibilitiesStr", "ExternalQualificationsStr"))
    text = re.sub(r"\s+", " ", text)
    m = ANNUM.search(text)
    if m:
        lo, hi, basis = float(m.group(1).replace(",", "")), float(m.group(2).replace(",", "")), "annual"
    else:
        lo, hi, basis = parse_comp(text)
    locs = [d.get("PrimaryLocation") or ""] + [
        x.get("Name") or "" for x in d.get("secondaryLocations") or []]
    return {"title": d.get("Title") or "", "loc": " / ".join(x for x in locs if x),
            "workplace": d.get("WorkplaceType") or "", "schedule": d.get("JobSchedule") or "",
            "req": d.get("RequisitionId") or jid, "start": (d.get("ExternalPostedStartDate") or "")[:10],
            "end": (d.get("ExternalPostedEndDate") or "")[:10], "text": text,
            "lo": lo, "hi": hi, "basis": basis, "jd_chars": len(text)}


def gate(d: dict) -> tuple[str, str]:
    """Gates 1-3. Gate 4 (fit) is the JD read and the fit scorecard."""
    if d["end"] and d["end"] < dt.date.today().isoformat():
        return "decline", "posting end date %s has passed" % d["end"]
    if d["schedule"] and "full" not in d["schedule"].lower():
        return "decline", "gate 2: %s" % d["schedule"]
    where, title = d["loc"], d["title"]
    if NON_US.search(title) or (NON_US.search(where) and "United States" not in where):
        return "decline", 'gate 1: non-US seat in "%s | %s"' % (title, where)
    remote = bool(REMOTE.search(title + " " + d["workplace"])) or bool(
        re.search(r"\b(this|the) (role|position) (is|can be) (fully )?remote\b", d["text"], re.I))
    local = bool(KC_METRO.search(where))
    if not local and not remote:
        return "decline", "gate 1: %s" % where
    if not local and HYBRID.search(title + " " + d["workplace"]):
        return "decline", 'gate 1: hybrid/onsite outside KC in "%s"' % title
    verdict, why = gate_comp(d["lo"], d["hi"], ONSITE_FLOOR if local else COMP_FLOOR)
    tag = " [KC-LOCAL: $%s onsite floor]" % f"{ONSITE_FLOOR:,}" if local else " [REMOTE per JD]"
    return verdict, (("gate 3: %s" % why) if verdict == "decline" else why) + tag


def load(path: str) -> dict:
    try:
        with open(path) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save(path: str, obj: dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=1, sort_keys=True)
    os.replace(tmp, path)


def merge_snapshot(prev: dict, snap: dict) -> dict:
    """Union of the last snapshot and this run. A failed board keeps its old rows."""
    today = dt.date.today().isoformat()
    cutoff = (dt.date.today() - dt.timedelta(days=STALE_DAYS)).isoformat()
    out = {}
    for key in set(prev) | set(snap):
        rows = {jid: dict(r) for jid, r in prev.get(key, {}).items()
                if r.get("last_seen", today) >= cutoff}
        for jid, r in snap.get(key, {}).items():
            rows[jid] = {**r, "last_seen": today}
        out[key] = rows
    return out


def cmd_add(args) -> None:
    b = resolve(args.url)
    key = args.key or "%s/%s" % (b["host"].split(".")[0], b["site"])
    b.update(why=args.why or "", warm=bool(args.warm), added=dt.date.today().isoformat())
    jobs, total = poll(b)  # positive control: the filtered board answers with a count
    boards = load(BOARDS)
    boards[key] = b
    save(BOARDS, boards)
    print("pinned %s -> %s site %s, filters %s" % (key, b["host"], b["site"], sorted(b["filters"])))
    print("board answers: %d open postings (%d read)%s"
          % (total, len(jobs), "  ** WARM REFERRAL **" if b["warm"] else ""))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--add", dest="url", help="pin a careers-site URL (filters included)")
    ap.add_argument("--key", help="board key (default <pod>/<site>)")
    ap.add_argument("--why", help="why this board is on the watchlist")
    ap.add_argument("--warm", action="store_true", help="warm-referral employer")
    ap.add_argument("--list", action="store_true", help="show boards and exit")
    ap.add_argument("--full", action="store_true", help="gate every posting, not just new ones")
    ap.add_argument("--workers", type=int, default=6)
    args = ap.parse_args()
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(line_buffering=True)
    if args.url:
        return cmd_add(args)
    boards = load(BOARDS)
    if args.list or not boards:
        for k, b in boards.items():
            print("%-24s %s %s %s%s" % (k, b["host"], b["site"], b.get("why", ""),
                                        "  [warm]" if b.get("warm") else ""))
        if not boards:
            print('no Oracle HCM boards configured. Add one:\n'
                  '  python3 oraclehcm.py --add "<careers URL>" --why "..." [--warm]')
        return

    prev = load(SNAPSHOT)
    snap: dict[str, dict] = {}
    failures = []
    for key, b in boards.items():
        try:
            snap[key], total = poll(b)
            print("polled %-24s %d postings (board total %d)%s"
                  % (key, len(snap[key]), total, "" if len(snap[key]) >= total else "  PARTIAL"))
        except Exception as e:  # noqa: BLE001 -- offline or one dead tenant: defer, do not fail the scan
            failures.append(key)
            print("   ! %-24s NOT RUN: %s: %s" % (key, type(e).__name__, str(e)[:80]))

    targets, offlane, baselined = [], [], []
    for key, jobs in snap.items():
        if key not in prev and not args.full:
            baselined.append(key)
            continue
        for jid, j in jobs.items():
            if jid in prev.get(key, {}) and not args.full:
                continue
            if in_lane(j["title"]):
                targets.append((key, jid, j))
            elif boards[key].get("warm"):
                offlane.append((key, jid, j))
    if baselined:
        print("baselined (diff starts next run): %s" % ", ".join(baselined))
    print("new in-lane postings to gate: %d | new off-lane at warm boards: %d\n"
          % (len(targets), len(offlane)))

    rows, failed = [], []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(detail, boards[k], jid): (k, jid, j) for k, jid, j in targets}
        for fut in concurrent.futures.as_completed(futs):
            key, jid, j = futs[fut]
            try:
                d = fut.result()
            except Exception as e:  # noqa: BLE001 -- retried next run
                failed.append((key, jid))
                print("   ! detail failed %s %s: %s" % (key, jid, type(e).__name__))
                continue
            rows.append((key, jid, j, d, *gate(d)))

    def band(d):
        if d["lo"] is None:
            return "unlisted"
        return "$%s - $%s (%s)" % (f"{int(d['lo']):,}", f"{int(d['hi']):,}", d["basis"])

    for verdict, header in (("pass", "SURVIVORS -- gates 1-3 pass; JD read + fit-gate decide"),
                            ("lead", "LEADS -- comp not stated"), ("decline", "DECLINED")):
        sel = sorted((r for r in rows if r[4] == verdict), key=lambda r: r[2]["posted"], reverse=True)
        print("=" * 72 + "\n%s (%d)\n" % (header, len(sel)) + "=" * 72)
        for key, _jid, j, d, _v, why in sel:
            tag = "  ** WARM REFERRAL **" if boards[key].get("warm") else ""
            print("[%s] %s%s\n  %s | req %s | posted %s | comp %s -- %s\n  %s"
                  % (key, d["title"], tag, d["loc"], d["req"], j["posted"], band(d), why, j["url"]))

    if offlane:
        print("\nOFF-LANE TITLES AT WARM-REFERRAL BOARDS (%d) -- a referral outweighs a"
              " title match; Alex triages:" % len(offlane))
        for key, _jid, j in sorted(offlane, key=lambda r: r[2]["posted"], reverse=True):
            print("  [%s] %s | %s | posted %s\n      %s" % (key, j["title"], j["loc"], j["posted"], j["url"]))

    for key, jid in failed:
        snap.get(key, {}).pop(jid, None)
    save(SNAPSHOT, merge_snapshot(prev, snap))
    print("\nsnapshot written: %s" % SNAPSHOT)


if __name__ == "__main__":
    main()
