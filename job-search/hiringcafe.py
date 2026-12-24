#!/usr/bin/env python3
"""Hiring.cafe discovery lane for /job-search.

The public site moved from hiring.cafe to hiringcafe.com. There is no documented
REST API; the working data path is the Next.js page-data route:

    https://hiringcafe.com/_next/data/<BUILD_ID>/classic.json?searchState=<url-encoded JSON>

Route change (2026-10-01): index.json now answers with only a __N_REDIRECT
stub and no ssrHits, which read as a silent "0 hits". The search moved to
classic.json. search() now exits loudly when ssrHits is absent, so the next
route change shows up as an error, not as an empty day.

BUILD_ID rotates on every deploy, so it is scraped from the homepage each run
rather than pinned. No auth. (An earlier attempt used
hiring.cafe/api/search-jobs, which 401s on GET and 405s on POST because that
host is not the app.)

Transport (2026-12-24): the home page still answers a curl_cffi session, but
since 2026-11-21 the search route answers HTTP 403 to it. Headless Chrome
(patchright, a normal UA, no visible window, same as indeed.py) gets the home
page, and a fetch() from inside that page gets the search JSON. The script
re-execs itself under uv with patchright.

Each hit carries structured fields that map onto the four hard gates, so the
filtering here is exact rather than inferred from prose.

Usage:
    python3 hiringcafe.py "IT analyst" "identity access management" --days 7
"""

import argparse
import json
import os
import re
import sys
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

from comp_floors import comp_floor

COMP_FLOOR = comp_floor()  # standard-lane floor, from the harness .env
UV = os.environ.get("UV", str(Path.home() / ".local/bin/uv"))
HOME = "https://hiringcafe.com/"
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36")
ATS_URL = {
    "ashby": "https://jobs.ashbyhq.com/%s/%s",
    "grnhse": "https://job-boards.greenhouse.io/%s/jobs/%s",
    "lever": "https://jobs.lever.co/%s/%s",
}
FETCH_JS = """async path => {
  const r = await fetch(path, {headers: {'x-nextjs-data': '1'},
                               signal: AbortSignal.timeout(45000)});
  return [r.status, await r.text()];
}"""


def _ensure_patchright():
    """Re-exec under uv with patchright when this interpreter lacks it.

    Only called from main(): doing this at import time replaced the pytest
    process that imports this module for the gate tests (2026-09-28).
    """
    try:
        import patchright  # noqa: F401  (import probe only)
    except ImportError:
        if os.environ.get("HIRINGCAFE_REEXEC"):
            sys.exit("== hiring.cafe NOT RUN: patchright is not available under uv")
        os.environ["HIRINGCAFE_REEXEC"] = "1"
        os.execv(UV, [UV, "run", "--no-project", "--quiet", "--python", "3.12",
                      "--with", "patchright", "python", __file__, *sys.argv[1:]])


class LaneError(Exception):
    """The site gave no usable data: a failed run, never a dry one."""


def open_home(pg):
    """Load the home page and return its build ID, with time for a challenge."""
    r = pg.goto(HOME, wait_until="domcontentloaded", timeout=45000)
    for _ in range(10):
        m = re.search(r'"buildId":"([^"]+)"', pg.content())
        if m:
            return m.group(1)
        pg.wait_for_timeout(2000)
    raise LaneError("no buildId on the home page (HTTP %s, title %r)"
                    % (r.status if r else None, pg.title()[:40]))


def parse_hits(status, body):
    """Return the hits in one search response, or raise LaneError."""
    if status != 200:
        why = "Cloudflare challenge" if "Just a moment" in body[:400] else "refused"
        raise LaneError("HTTP %d (%s) on the search route" % (status, why))
    try:
        props = json.loads(body).get("pageProps", {})
    except json.JSONDecodeError:
        raise LaneError("the search route did not return JSON") from None
    if "ssrHits" not in props:
        raise LaneError("page data has no ssrHits (keys: %s), route moved, re-probe"
                        % sorted(props)[:8])
    return props["ssrHits"]


def search(pg, bid, query):
    state = {"searchQuery": query, "defaultToUserLocation": False}
    path = ("/_next/data/%s/classic.json?searchState=%s"
            % (bid, urllib.parse.quote(json.dumps(state))))
    status, body = pg.evaluate(FETCH_JS, path)
    return parse_hits(status, body)


def posting_age(v):
    """Return the age in days, or None when the record has no usable date.

    The site dropped estimated_publish_date_millis (seen 2026-12-24) and kept
    the ISO string. The gate read only the millis field, so every stale posting
    passed in silence. Both are read here, and main() marks an unknown date.
    """
    ms = v.get("estimated_publish_date_millis")
    if not ms:
        try:
            when = datetime.fromisoformat(v.get("estimated_publish_date") or "")
        except ValueError:
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        ms = when.timestamp() * 1000
    return (time.time() * 1000 - ms) / 86_400_000


def posting_link(hit):
    """Return the employer's own posting when the ATS URL has a fixed form.

    The site's apply_url is now a relative click-tracking redirect. The cluster
    ID holds "<ats>___<board>___<job id>", which is enough for three ATSs. For
    the others, print the parts so that the reader can find the posting.
    """
    parts = (hit.get("strict_dedup_cluster_id") or "").split("___")
    if len(parts) == 3 and all(parts):
        if parts[0] in ATS_URL:
            return ATS_URL[parts[0]] % (parts[1], parts[2])
        return "ATS %s | board %s | job %s" % tuple(parts)
    return "ATS %s | %s" % (hit.get("source") or "unknown",
                            urllib.parse.urljoin(HOME, hit.get("apply_url") or ""))


def gate(hit, max_age_days):
    """Return (passed, reason). Mirrors the 4 hard gates in SKILL.md."""
    v = hit.get("v5_processed_job_data", {}) or {}

    if v.get("workplace_type") != "Remote":
        return False, "gate1 not remote (%s)" % v.get("workplace_type")
    if "US" not in (v.get("workplace_countries") or []):
        return False, "gate1 not US"

    commitment = v.get("commitment") or []
    if "Full Time" not in commitment:
        return False, "gate2 not full-time (%s)" % commitment

    hi = v.get("yearly_max_compensation")
    if not v.get("is_compensation_transparent") or hi is None:
        return False, "gate3 comp unlisted -> DQ by default"
    if hi < COMP_FLOOR:
        return False, "gate3 band tops out at $%s, under floor" % f"{int(hi):,}"

    # Gate 4: only the mechanically checkable parts. Degree and YoE are stated
    # bars Alex either clears or does not; responsibility match still needs eyes.
    if v.get("bachelors_degree_requirement") == "Required":
        return False, "gate4 bachelor's required"
    if (v.get("min_industry_and_role_yoe") or 0) > 8:
        return False, "gate4 wants %s+ yrs" % v.get("min_industry_and_role_yoe")
    if v.get("security_clearance") not in (None, "None"):
        return False, "gate4 clearance: %s" % v.get("security_clearance")

    age = posting_age(v)
    if max_age_days and age is not None and age > max_age_days:
        return False, "stale (%d days old)" % age

    # Band rule (Alex 2026-08-10): a range containing the floor passes; a bottom
    # under the floor is a pass-with-flag so the offer risk is visible downstream.
    lo = v.get("yearly_min_compensation")
    if lo is not None and lo < COMP_FLOOR:
        return True, "PASS (BAND-STRADDLE: bottom $%s under floor)" % f"{int(lo):,}"
    return True, "PASS"


def fetch_all(queries):
    """Run every query in one browser session.

    Returns ([(query, hits)], [(query, reason)]), so one refused query does not
    discard the results of the queries before it.
    """
    from patchright.sync_api import Error as BrowserError
    from patchright.sync_api import sync_playwright

    results, failed = [], []
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chrome", headless=True)
        try:
            pg = b.new_context(user_agent=UA, viewport={"width": 1400, "height": 900}).new_page()
            try:
                bid = open_home(pg)
            except (LaneError, BrowserError) as e:
                return [], [(q, str(e).splitlines()[0]) for q in queries]
            for i, q in enumerate(queries):
                if i:
                    pg.wait_for_timeout(3000)
                try:
                    results.append((q, search(pg, bid, q)))
                except (LaneError, BrowserError) as e:
                    failed.append((q, str(e).splitlines()[0]))
        finally:
            b.close()
    return results, failed


def main():
    _ensure_patchright()
    ap = argparse.ArgumentParser()
    ap.add_argument("queries", nargs="+")
    ap.add_argument("--days", type=int, default=14, help="max posting age")
    ap.add_argument("--show-declines", action="store_true")
    args = ap.parse_args()

    results, failed = fetch_all(args.queries)
    print("floor $%s | max age %sd\n" % (f"{COMP_FLOOR:,}", args.days))

    seen, survivors = set(), []
    for q, hits in results:
        print("== %-38s %d hits" % (q, len(hits)))
        for h in hits:
            key = h.get("id")
            if key in seen:
                continue
            seen.add(key)
            ok, why = gate(h, args.days)
            v = h.get("v5_processed_job_data", {}) or {}
            label = "%s @ %s" % (v.get("core_job_title") or
                                 h.get("job_information", {}).get("title"),
                                 v.get("company_name"))
            if ok:
                survivors.append((label, v, posting_link(h), why))
            elif args.show_declines:
                print("   x %-62s %s" % (label[:62], why))

    for q, why in failed:
        print("== %-38s FAILED: %s" % (q, why))
    if not results:
        sys.exit("== hiring.cafe NOT RUN: %s" % failed[0][1])

    print("\n%d survivor(s) of %d unique postings" % (len(survivors), len(seen)))
    for label, v, url, why in survivors:
        print("-" * 72)
        print(label if why == "PASS" else "%s  [%s]" % (label, why))
        print("  $%s - $%s | %s | %s yrs+ | posted %s"
              % (f"{int(v.get('yearly_min_compensation') or 0):,}",
                 f"{int(v.get('yearly_max_compensation') or 0):,}",
                 v.get("seniority_level"),
                 v.get("min_industry_and_role_yoe"),
                 (v.get("estimated_publish_date") or "")[:10] or "DATE UNKNOWN, check it"))
        print("  %s" % url)
    if failed:
        sys.exit("== hiring.cafe PARTIAL: %d of %d queries failed"
                 % (len(failed), len(args.queries)))


if __name__ == "__main__":
    main()
