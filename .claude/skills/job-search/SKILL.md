---
name: job-search
description: Job search assistant -- audit postings for fit, research companies/people, tailor ATS-compliant cover letters, and track weekly application volume via email confirmations. Use when the user shares a job posting, asks to write a cover letter, wants company research, asks "how many apps this week", "audit this role", "is this a good fit", "help me apply", "job search status", "application tracker", or mentions applying to jobs.
---

# Job Search

Alex is actively job hunting. This skill handles the full pipeline: evaluating fit, researching the company, tailoring cover letters, and tracking application volume.

**Weekly goal**: 10-20 applications submitted per week. **The week runs Sunday through Saturday** (Alex 2026-10-11), the same window as `/weekly-review`. Saturday is the last day of the week, and Sunday starts a new count at zero.
**Compensation floor**: the comp floor and the onsite floor live in the gitignored harness `.env` as `JOB_COMP_FLOOR` / `JOB_ONSITE_FLOOR` (the scan scripts read them there; the rationale is in the gitignored `Projects/Get new job/Claude Reference.md`). Never write either number into this repo. **Band rule (Alex 2026-08-10): a listed salary range passes gate 3 if the floor falls anywhere within it.** DQ only when the TOP of the band is below the floor. A band whose bottom is under the floor is a pass-with-flag: surface it and note the risk that the offer lands below the floor. A single listed number must meet the floor outright. **No listed pay is a DQ by default** (Alex 2026-10-11). The exception is a confident inference that the band reaches the floor, from specific evidence (same-employer postings, role level, firm size), recorded as `comp_inference: "<evidence>"` on the note. "Probably fine" is not evidence. `fit-gate.py` declines an unlisted note without that field (NOCOMP). Script LEADS (comp unlisted) are candidates for this inference, not survivors. **Make the inference with `job-search/comp-infer.py --note "<path>" --write`**, never by eye. Source 1 reads the same employer's posted bands for similar titles from its own ATS (Greenhouse `pay_transparency`, Lever `salaryRange`, Ashby `includeCompensation`, Workday JD text). When source 1 finds nothing, a Sonnet agent does brief research, and the script accepts its answer only if each cited page shows the figure the agent quoted. `--write` stamps `comp_inference` only on CONFIDENT. Exit 0 CONFIDENT, 1 NOT CONFIDENT, 2 NO DATA. Glassdoor, ZipRecruiter and Salary.com estimates are not evidence.

**Two lanes, two gate sets.** The standard lane (remote-only, full-time permanent) covers everything below unless stated otherwise. Paid **AI safety fellowships** run location-agnostic on a modified gate set with a higher floor when relocation is required -- see "AI Safety Fellowship Lane" before scanning or auditing one.

## Sources of Job Listings

Use multiple sources and triangulate -- no single source is authoritative for "open and accepting applications." **Don't lean on a single source** -- title-only LinkedIn search misses listings on firm-careers portals and ATS boards that don't crosspost, and misses responsibility-matching roles whose titles wouldn't make the title pre-filter.

1. **Gmail job alerts** (Indeed, LinkedIn, Dice, ZipRecruiter) -- see `/email` for query syntax. Read full email bodies; dedupe across sources.

   **This is a first-class discovery lane, not a formality** (proven 2026-07-25: a scan that ran LinkedIn + ATS X-ray found 1 candidate; the alert lane then produced **31 distinct roles that appeared in none of those searches**, including the day's best find, ABS Kids IT Security Analyst at $85-115K). LinkedIn's alert engine matches on saved-search criteria the MCP `search_jobs` call does not reproduce, so the two lanes surface genuinely different pools. Never treat one as covering the other.

   **Do not confuse this with the tracker Gmail search.** Application confirmations and rejections are tracker maintenance; the *alert* emails are discovery. Running one does not cover the other. Both are required.

   **Method** (alert emails are ~180-350KB of HTML each and will blow up context if read directly):
   1. `search_threads` with `(from:indeed.com OR from:linkedin.com OR from:dice.com OR from:ziprecruiter.com) (jobs OR "job alert" OR "new jobs" OR recommended) newer_than:4d`, `pageSize` 30.
   2. `get_thread` on each hit. It will exceed the token cap and auto-save to a file -- that is the intended path, and the error message is cheap. Do **not** try to read the body inline.
   3. Extract job IDs paired with titles from the saved files:
   ```python
   import json,re,glob,os,html
   for f in sorted(glob.glob('mcp-claude_ai_Gmail-get_thread-*.txt'),key=os.path.getmtime):
       d=json.load(open(f))
       for m in d.get('messages',[]):
           body=m.get('htmlBody') or m.get('plaintextBody') or ''
           for jid,txt in re.findall(r'/jobs/view/(\d{8,12})[^>]*>\s*([^<]{3,90})',body):
               print(jid, html.unescape(re.sub(r'\s+',' ',txt)).strip()[:70])
   ```
   4. **Each alert email contains ~6 roles, not just the one in the subject line.** Harvest all of them; the subject-line role is often the weakest. Dedupe job IDs across emails (heavy repost overlap) and against the Job Listings folder, apply the title pre-filter, then `get_job_details` on survivors in paced batches of 2-4.

   **Expect heavy decay.** Alerts lag: of 8 roles JD-read on 2026-07-25, three were already "No longer accepting applications" (Ascension, Blackpoint Cyber) or removed entirely (ePlus, invalid job ID). Read the freshest alerts first and don't invest in anything older than ~3 days without confirming it's still open. Also expect the staffing-firm glut here (nTech Workforce's ICAM role was a 12-month W2 contract) -- Gate 2 catches these.
2. **LinkedIn MCP** (`mcp__linkedin__search_jobs`, `get_job_details`) -- see `/linkedin` for read-only rules and pacing. Good for discovery by keyword + location, and for cross-checking listings found elsewhere. Also the source for hiring-contact lookup (`get_company_employees`) on Strong-Fit roles.
3. **Google search via WebSearch** (NEW -- added 2026-05-19 after Alex flagged LinkedIn-only blind spot):
   - **X-ray search ATS boards -- pass the domain as the tool's `allowed_domains` parameter, never as a `site:` operator** (fixed 2026-09-07). Call WebSearch with `allowed_domains: ["boards.greenhouse.io", "job-boards.greenhouse.io"]` (Greenhouse hosts on both) or `["jobs.lever.co"]`, and a plain query such as `"access provisioning" remote security analyst`. A `site:` operator inside the query string is a hint the engine drops under load, and when it drops it the results come back from builtin.com / themuse.com / itjobswatch.co.uk with no error at all -- that wrong-domain false negative is what kept logging this lane as dry. `allowed_domains` is a hard filter applied by the tool. Positive control from the day it was fixed: the same phrase returned 5-of-6 off-domain via `site:` and 10-of-10 on-domain via `allowed_domains`, including three in-lane analyst reqs (Vectra, AlertMedia, CompTech) the `site:` form never showed. These often surface listings not crossposted to LinkedIn.
   - **Niche remote job boards -- do NOT X-ray these anymore** (superseded 2026-08-14): Himalayas, BuiltIn, WeWorkRemotely, and Remotive are now queried through their own data paths by `Exobrain harness/job-search/nicheboards.py` (see Source #10 below). Google's index of these boards lags and its `site:` filters silently return other domains, which is what kept logging the lane as dry. Only RemoteRocketship still needs the browser (Cloudflare-walled); surface its URLs for Alex to spot-check.
   - **Firm careers portals**: search by responsibility keyword without site filter to surface direct-to-employer postings (`"phishing remediation" "remote" careers`)
   - **Search by JD responsibility keywords, NOT just titles** (the killer feature -- see "Responsibility-keyword search" below). Alex's title-only filter misses roles whose JDs match his daily work but whose titles he'd otherwise skip.
4. **Firm careers portals direct** -- the firm's own site is the most reliable signal that a role is still open. Cross-check aggregator hits against the firm portal.
5. **ATS Boards APIs** (Greenhouse, Lever) -- strongest positive verification path. See mode 1 step 3 below for direct API URLs.
6. **Alex-provided URLs and pasted postings** -- treat as a starting point, still run the audit + verification.
7. **80,000 Hours job board** (https://jobs.80000hours.org) -- ALWAYS include in every search (Alex standing instruction 2026-06-17). Aggregates high-impact roles at EA / AI-safety / AI-policy orgs that don't crosspost to LinkedIn or mainstream ATS. Surface ops / IT / security / compliance / analyst roles (US/remote), not just research. Connects to Alex's EA / AI-governance pivot track.

   **Query it via Algolia, not the page** (solved 2026-07-25; earlier scans wrongly logged this lane as "JS-rendered, unreadable" and skipped it). The board is a Nuxt SPA, so WebFetch returns only the shell, and a `site:jobs.80000hours.org` X-ray **silently returns Built In results instead of failing** -- that false negative is what made the lane look dry. Its search is Algolia, and the public front-end keys live in the homepage HTML under `window.__NUXT__.config.public` (re-extract if these rotate):

   ```bash
   curl -s -X POST "https://W6KM1UDIB3-dsn.algolia.net/1/indexes/jobs_prod/query" \
     -H "X-Algolia-API-Key: d1d7f2c8696e7b36837d5ed337c4a319" \
     -H "X-Algolia-Application-Id: W6KM1UDIB3" \
     -H "Content-Type: application/json" \
     -d '{"query":"information security","hitsPerPage":25,"attributesToRetrieve":["title","company_name","tags_location_80k","tags_location_type","tags_role_type","tags_exp_required","salary","url_external","closes_at"]}'
   ```

   **Search the IT/ops lane, not just AI safety** (Alex standing instruction 2026-07-25). Free-text queries like `"IT analyst"` are near-useless here -- they return alignment researchers and security *engineers* because that's what dominates the corpus. Use the **facets** instead, which is the structural filter:

   ```bash
   -d '{"query":"","hitsPerPage":60,
        "facetFilters":[["tags_skill:Information security","tags_skill:Operations"],
                        ["tags_role_type:Full-time"],
                        ["tags_location_type:Remote"]],
        "attributesToRetrieve":["title","company_name","tags_location_80k","tags_exp_required","salary","url_external"]}'
   ```

   Facet vocabulary (probe with `"facets":["tags_skill","tags_role_type","tags_location_type"]`): `tags_skill` = Research 344, Software engineering 205, Policy 168, **Operations 166**, **Information security 118**, Strategy, Outreach, Management, Finance, Legal. `tags_role_type` = **Full-time 587**, **Fellowship 66**, Internship 56, Funding 33, Part-time 30, Volunteering 30, Course 16. That combination returns ~59 hits vs the handful keyword search finds.

   **Run the `Fellowship` facet as its own second query** (Alex standing instruction 2026-07-25). Paid AI safety fellowships are now in the pipeline on their own gate set -- see "AI Safety Fellowship Lane" below. Do **not** filter this query to `tags_location_type:Remote`; the lane is location-agnostic and the remote filter drops the in-person and relocation programs that are most of it (only 234 of ~800 listings carry any location-type tag at all).

   **Measured expectation for this lane**: the board carries essentially **no corporate IT-analyst / helpdesk / sysadmin roles** -- 7 IT-lane keyword queries on 2026-07-25 surfaced zero. What it does carry that fits Alex is the **Operations Associate/Coordinator** band and occasional infosec-adjacent analyst roles. Still run it every pass (cheap, one call), but expect ops-track hits rather than IT-track hits, and don't read a dry result as the lane being broken.

   For the standard (non-fellowship) lane, filter on `tags_location_type` containing `Remote` and `tags_location_80k` containing `USA`/`Remote, USA`. **Still verify against the primary posting** -- `url_external` usually points at Greenhouse/Ashby, so hit the ATS API to confirm open + read the real JD. The index blurb is not evidence: on 2026-07-25 the Anthropic AI Security entry looked like a strong entry-level remote-US hit, and the Greenhouse API showed it was a 4-month fixed-term fellowship requiring Python fluency. Under the standard gates that was a gate-2 DQ; under the fellowship lane (added later the same day) it is a **candidate** -- fixed-term is expected there, Python is claimable, and the stipend annualizes well past the floor. Re-audit it on the next pass rather than trusting the old DQ.
8. **Dice, Indeed, and Hiring.cafe** (ADDED 2026-07-22, Alex standing instruction) -- scan all three directly on every discovery pass, in addition to (not instead of) the Gmail alerts from them. These carry a different employer mix than LinkedIn/ATS X-ray and each other; triangulate.
   - **Dice** (https://www.dice.com) -- tech-heavy board, good for IT/security/identity. Run `python3 "Exobrain harness/job-search/dice.py" "<angle1>" "<angle2>" --days 7` (ADDED 2026-09-28; before that the lane had no script and was logged SKIPPED on nearly every pass). The search page is server-rendered: each `data-testid="job-card"` carries title, company, location + age, employment-type tags and a salary label, so no API key or browser is needed, only a Chrome TLS fingerprint (curl_cffi, re-exec under the harness `.venv`). Two durable facts: **Dice ignores its own `location=Remote` filter** (most cards on the first run were onsite), so the script gates location itself and routes KC-metro onsite/hybrid seats to the onsite floor as `[KC-LOCAL]`; and **relevance is loose** ("identity access analyst" returned data engineers first), so the title pre-filter does real work. Employment-type tags `Contract` / `Third Party` are a gate-2 decline, which kills the C2C/body-shop glut (the AARATECH / RemoteHunter pattern) mechanically. Survivors still verify on the employer ATS: Dice cards often point at a Lever/Greenhouse board the employer's own careers page links.
   - **Indeed** (https://www.indeed.com) -- largest volume. WebFetch and plain curl 403. Run `python3 "Exobrain harness/job-search/indeed.py" "<angle1>" "<angle2>" "<angle3>" --days 7`. It drives real Chrome in new headless mode through patchright (re-execs under uv), with a normal UA, and never opens a window. Each query runs a REMOTE pass at the comp floor and a LOCAL pass (Kansas City, MO + 35 mi) at the onsite floor. Durable facts (re-measured 2026-10-13):
     - **Logged-out search shows page 1 only.** `start=10` and later redirect to "Sign In | Indeed Accounts" with zero cards. The old script read that as "page 2 403s, intermittent throttling" and retried in vain. Breadth comes from more query angles, `sort=date` and a short `--days` window, never from pages. Each query prints its row count next to Indeed's own total, plus a `~ COVERAGE: page 1 only` line when the total is larger. Carry those lines into the hub log.
     - **A cold first load can hit Cloudflare** ("Just a moment...", 403). The script waits on the page and reloads. A query that still has no cards prints `NOT RUN`, which means the lane did not run for that query, not that it is dry. `limit=50` triggers the challenge; do not add it.
     - **Never use `"captcha" in html` as a block signal.** The string is present on a clean load. The positive control is the card count (`job_seen_beacon`).
     - **The remote facet leaks.** Gate 1 reads each row's own location string. A KEEP title filter (mirrors `dice.py`) drops off-lane titles such as behavior analysts.
     Indeed is still a mirror, not a source of truth: verify every hit on the **employer's own careers page / ATS**. If a role only exists on Indeed and can't be confirmed on a primary source, mark "verification incomplete -- Alex must spot-check."
   - **Hiring.cafe** -- fast aggregator with genuinely structured job data, the cleanest lane in the pipeline to gate mechanically. Run `Exobrain harness/job-search/hiringcafe.py "<query>" [...] --days 7`. Durable facts (solved 2026-07-26):
     - **Transport (2026-12-24)**: headless Chrome (patchright through uv, same as `indeed.py`). The script loads the home page and does a `fetch()` from inside it. `curl_cffi` still gets the home page, but the search route answers 403 to it since 2026-11-21.
     - **Exit states**: `NOT RUN` (no query worked) and `PARTIAL` (some queries failed) exit non-zero. Neither is a dry day.
     - **Dates and links (2026-12-24)**: the site removed `estimated_publish_date_millis` and made `apply_url` a relative redirect. The age gate reads the ISO date, and `DATE UNKNOWN` marks a survivor with no date. Ashby, Greenhouse and Lever survivors print the employer's own posting URL. Other survivors print the ATS, plus the board and job ID when the record has them.
     - **The host is `hiringcafe.com`, NOT `hiring.cafe`.** The old domain redirects in a browser but is not the app; hitting `hiring.cafe/api/search-jobs` returns 401 on GET and 405 on POST, which is what made this lane look auth-walled. There is no such REST API.
     - The working data path is the **Next.js page-data route** `https://hiringcafe.com/_next/data/<BUILD_ID>/classic.json?searchState=<url-encoded JSON>` (it was `index.json` before 2026-10-01). No auth. `BUILD_ID` rotates on every deploy, so scrape it from `"buildId":"..."` on the homepage each run rather than pinning it.
     - Each hit's `v5_processed_job_data` carries **structured fields that map directly onto the four hard gates**: `workplace_type`, `workplace_countries`, `commitment`, `yearly_min/max_compensation`, `is_compensation_transparent`, `bachelors_degree_requirement`, `min_industry_and_role_yoe`, `security_clearance`, `estimated_publish_date`. Gate on those rather than parsing prose.
     - Expect a **low survivor rate and do not read that as breakage** -- 245 unique postings across 4 queries yielded 1 survivor on 2026-07-26. The volume is real; the gates are just strict.
     It's an aggregator, so it points to an underlying source -- **follow through to the primary posting (employer ATS/careers page) and verify there**, same as any aggregator mirror.
   - All three feed the **same 4-gate filter, dedup, and per-listing-note pipeline** as every other source. Rotate keyword angles across days like the other lanes.
9. **AI safety fellowship boards + program pages** (ADDED 2026-07-25, Alex standing instruction) -- see "AI Safety Fellowship Lane" below for the gate variant. Two sources, both verified live 2026-07-25:
   - **80,000 Hours Algolia, `tags_role_type:Fellowship` facet** (source #7 above, second query, no remote filter) -- 66 live entries. This is the highest-yield single call in the lane.
   - **AISafety.com/jobs** (https://aisafety.com/jobs, alias https://aisafety.careers) -- community-maintained board, 475 jobs + a separate 42-entry "Events & training" section that carries fellowships and residencies, timestamped "last updated" on the page. Server-rendered (~1.1MB HTML), so `curl` + a tag strip works; no JS needed.
   - **Hardcoded program sources -- check every pass** (Alex standing instruction 2026-07-25; all six verified HTTP 200 on that date). These are first-class sources alongside the 80k board, not a rotation. Do not substitute a board listing for the program's own page: the boards lag cohort openings, and these pages carry the real deadline.

     | Source | URL | Notes |
     |---|---|---|
     | GovAI | https://www.governance.ai/opportunities | Runs several distinct programs (DC Fellowship, Research Scholars, Research Fellows, Summer/Winter Fellowships) off one page -- read all of them, don't stop at the first. |
     | IAPS | https://www.iaps.ai/fellowship | AI Policy Fellowship. |
     | Horizon Institute | https://horizonpublicservice.org/programs/become-a-fellow | The one with an open fit-audit; wide posted band on a DC-metro relocation, so see the straddling-range rule below. |
     | Talos Network | https://www.talosnetwork.org/talos-fellowship | EU-focused AI policy fellowship -- check work authorization explicitly. (An earlier guessed `talosfellowship.eu` was dead; this is the live domain.) |
     | US policy fellowship database (Airtable, via BlueDot) | https://airtable.com/app3AlIYjrAVYhvIe/shr1dGfy6WQfJ5mei/tblD3ExDW2P8mtVlj | 35-row index of recurring US policy fellowships. Treat as a **directory of what to go check**, not a data source. |
     | RAND CAST | https://www.rand.org/global-and-emerging-risks/centers/ai-security-and-technology/fellows.html | Center on AI, Security, and Technology fellows. This is the canonical path -- do not guess a rand.org URL, an earlier guess 404'd. |

     **Reading the Airtable base** (it is JS-only and bot-hostile -- plain `curl` gets UA-sniffed to Airtable's marketing homepage, and the `readSharedViewData` API 401s without a session cookie). Playwright works; `networkidle` never fires because Airtable long-polls, so wait on `domcontentloaded` plus a fixed delay:

     ```python
     from playwright.sync_api import sync_playwright
     with sync_playwright() as p:
         b = p.chromium.launch()
         pg = b.new_page(viewport={"width": 1800, "height": 1200})
         pg.goto(URL, wait_until="domcontentloaded", timeout=60000)
         pg.wait_for_timeout(12000)
         rows = []
         for _ in range(35):                       # grid is virtualized -- scroll to see all 35
             rows += pg.inner_text("body").split("\n")
             pg.mouse.wheel(0, 1500); pg.wait_for_timeout(600)
         b.close()
     ```

     Only the Name column renders at that viewport; other fields need horizontal scroll or a row click. That's fine for its actual job -- it tells you which programs exist (Horizon, TechCongress x2, RAND CAST, GovAI x4, IAPS, LawAI, AAAS, Scoville, Mirzayan, PIF, White House Fellows, and ~20 more), and you then verify each on its own site.
   - **Secondary program pages**, worth a rotating 2-3 per pass rather than all every day (verified 200 on 2026-07-25): [MATS](https://www.matsprogram.org), [Anthropic Fellows](https://alignment.anthropic.com/fellows-program), [Constellation Astra](https://www.constellation.org/programs/astra-fellowship), [TechCongress](https://www.techcongress.io), [Pivotal](https://www.pivotal-research.org), [ERA](https://www.erafellowship.org), [LASR Labs](https://www.lasrlabs.org), [Apart Research](https://www.apartresearch.com), [Successif](https://successif.org).
   - **Never state a deadline, stipend, or cohort date from memory.** These change every cycle and are exactly the kind of claim that gets hallucinated. Read the program's own page and quote it, or mark the field unknown.

10. **Niche boards via direct data paths** (ADDED 2026-08-14, replacing the Google X-ray of these boards) -- run `python3 "Exobrain harness/job-search/nicheboards.py" "<angle1>" "<angle2>" "<angle3>" --days 7` every discovery pass. One script, four boards, no search engine in the loop. Verified data paths (2026-08-14):
   - **Himalayas** -- **off by default since 2026-12-30.** Its postings took 95 JD reads that gave 1 application, and `runlog.py yield` marks the source LOW. `--with-himalayas` runs it for a manual search. The data path, for that use: the documented public search API at `himalayas.app/jobs/api/search?q=&country=US&sort=recent&page=N`, 20 rows a page, newest first, full structured fields (salary + period, employmentType, locationRestrictions, pubDate, applicationLink). The script runs one search per query angle and pages back to the cutoff (cap 25 pages, printed as `TRUNCATED`). Do not go back to the browse feed (`/jobs/api?offset=`): on 2026-11-01 its newest 10,000 rows covered approximately 6 hours, so the old 10,000-row cap read a small part of each 2-day window and printed `TRUNCATED` on 4 of 9 days.
   - **Remotive** -- documented API at `remotive.com/api/remote-jobs?search=`, working search param. Salary is freeform text, parsed best-effort; expect thin, mixed-quality results.
   - **WeWorkRemotely** -- plain RSS per category. The "all other" slug is `all-other-remote-jobs` (NOT `remote-all-other-remote-jobs`, which 301s). RSS carries no salary, so WWR hits can never pass gate 3 mechanically -- they surface as **LEADS**.
   - **BuiltIn** -- server-rendered search page (`builtin.com/jobs/remote?search=`) with a browser UA; job cards carry `data-builtin-track-job-id`. Cards rarely show comp -- **LEADS**.

   The script pre-applies the gates on structured fields (band rule included) and the title pre-filter, then prints three buckets: **survivors** (gated pass -- verify on the employer ATS like any aggregator hit), **leads** (pass except comp unlisted -- a JD read decides, per the unlisted-comp rule), and declines. Himalayas sits behind **Cloudflare rate limiting** (measured 2026-09-07: ~100 requests in a 10s window returns 429 `Cf-Mitigated: challenge`, no `Retry-After`, clears in ~25s), so the script pauses 0.5s between pages and waits out a 429. Each request has a 45s wall-clock limit that includes DNS, because urllib's own timeout covers single socket reads only and the lane hung for minutes on 2026-11-01. A page that still fails prints as a `COVERAGE GAP` with its page number. Read that line as exactly that.

11. **ATS-direct watchlist** (ADDED 2026-08-14 -- the anti-search-engine lane) -- run `python3 "Exobrain harness/job-search/ats-watchlist.py"` every discovery pass. Polls the **full live posting list** of every employer we have ever tracked, straight from the ATS APIs (Greenhouse `boards-api.greenhouse.io/v1/boards/<board>/jobs`, Lever `api.lever.co/v0/postings/<board>`, Ashby `api.ashbyhq.com/posting-api/job-board/<org>`), and diffs against yesterday's snapshot. Zero index lag; a posting that never crossposts anywhere surfaces the morning it goes up.
   - The watchlist **builds itself** from every `type: job-listing` note (Job Listings folder AND `Archive/`), so it automatically covers the re-apply watchlist (`reapply: true` employers are in the tracker by construction). Pin extra boards in `job-search/state/watchlist-extra.json` (`{"<ats>:<board>": {"why": "..."}}`) -- e.g. a warm-connection employer with no note yet.
   - First poll of a board is a **baseline** (counts only); the new-posting diff starts on the second run. State lives in the gitignored `job-search/state/` (the employer list reveals where Alex applies -- keep it out of the public repo).
   - A **RE-APPLY EMPLOYERS** section prints first: every board that a `reapply: true` note points at, with live and new counts, a `cooldown: do NOT apply before <date>` tag from `reinterview_eligible`, and each new posting there whatever its title. A board that fails a poll keeps its old snapshot entry, so the next run still diffs it.
   - New postings are pre-filtered by title but NOT gated -- each still needs the JD read + 4 gates + dedup before a note is written. A board that 404s may mean the company left that ATS; check where its careers page points now before deleting the listing-note reference.

12. **USAJOBS** (ADDED 2026-08-14) -- run `python3 "Exobrain harness/job-search/usajobs.py" "<angle1>" "<angle2>" --days 7` every discovery pass. The official federal API (`data.usajobs.gov/api/search`), free but keyed: `USAJOBS_API_KEY` + `USAJOBS_EMAIL` in the harness `.env` (request at https://developer.usajobs.gov/apirequest/). Without a key the script prints instructions and exits 0 -- report the lane as skipped-with-reason, never as failed. Why this lane earns its slot: federal remote IT/security postings mostly never reach commercial boards, many accept experience in lieu of a degree, and Public Trust eligibility is a common bar. The script runs **two passes per query** (Alex standing instruction 2026-08-14): a nationwide REMOTE pass gated at the standard floor, and a LOCAL pass (Kansas City, MO + 30mi radius) gated at Alex's **onsite floor** -- his onsite floor is binary on any office requirement, one day a week or five, so the whole local pass gets the higher bar (both values come from `JOB_COMP_FLOOR` / `JOB_ONSITE_FLOOR` in the harness `.env`; the onsite rationale is in the `feedback_onsite_floor` memory). Local survivors are onsite/hybrid federal seats in his home metro, no relocation. Comp is gated mechanically after annualizing hourly bands. Two API quirks baked into the script: `PositionSchedule` Name carries tour-of-duty prose ("Monday-Friday 8:00am...") so full-time is gated on schedule **Code 1**, and keyword matching is loose enough to return transportation roles for "information technology", so an in-lane KEEP title filter applies. Federal postings close on **hard deadlines** and usually want the USAJOBS-profile resume format -- capture the close date on the note and flag anything closing inside 14 days. **Grade rule (2026-12-30):** the script leaves out a General Schedule posting whose lowest grade is above GS-12 and prints a `~ GRADE RULE` line with the count. One year at the next lower grade is a qualification that an agency cannot waive: 51 of the 92 postings from this lane that had a JD read started at GS-13 or higher, and all 51 failed. `MAX_LOW_GRADE` in the script holds the limit.

   **Expectation for this lane (measured 2026-08-14, key live):** the federal remote market has collapsed under the return-to-office mandate -- `RemoteIndicator=True` with NO other filters returned **32 postings across the entire federal government** (vs 10,000+ unfiltered), nearly all physicians/radiologists/immigration judges, zero IT-series. The param was instrument-checked (positive control: same query without it returned 146 for one keyword), so a 0-survivor day here is the market, not a bug. Keep the lane (one API call, and agency exceptions or a policy change would reopen it overnight); just never read its dryness as breakage, same as the 80k IT-lane expectation. **The LOCAL pass's measured expectation was reset on 2026-09-10 when the onsite floor was lowered, and the old conclusion no longer holds.** The 2026-08-14 read-through (4-for-4) found the squeeze was structural: postings clearing the old floor in KC were GS-13/14, whose Selective Placement Factors and conjunctive specialized-experience blocks are senior-specialist walls Alex fails outright, while the grades he could actually clear (GS-9/11/12 customer-support 2210s) topped out under the floor. **The lower floor moves that mid-grade 2210 band back into scope**, which is exactly the tier whose requirements he meets, so this lane should be expected to yield more now, not less. The new composition is **unmeasured** -- do not carry the old "thin local yield" expectation forward as if it still applied, and do not substitute remembered GS locality figures for the band the posting actually prints. Re-read the first few local survivors properly and record what the pool now looks like.

13. **Workday-direct boards** (ADDED 2026-08-26) -- run `python3 "Exobrain harness/job-search/workday.py"` every discovery pass. Sibling of lane 11 against the ATS that lane cannot see: `ats-watchlist.py` covers Greenhouse/Lever/Ashby, but a large share of mid-market and enterprise employers host on Workday, and those postings frequently never crosspost. Every Workday tenant exposes an unauthenticated JSON endpoint behind the SPA:

    ```
    list    POST https://<host>/wday/cxs/<tenant>/<site>/jobs
            {"appliedFacets": {...}, "limit": 20, "offset": N, "searchText": ""}
    detail  GET  https://<host>/wday/cxs/<tenant>/<site><externalPath>
    ```

    Like lane 11, the watchlist **builds itself** from every `type: job-listing` note (tracker AND `Archive/`), so Workday employers already in the tracker are polled free and their reposts surface -- this is the concrete fix for the gap lane 10 names ("check boards OUTSIDE the three polled ATSes (Workday, iCIMS, SuccessFactors...)"). Pin a specific board, with filters, using `--add`.

    Why this lane is unusually cheap per posting:
    - **A board URL's query params ARE gates 1 and 2, applied server-side.** A filtered URL (`?Location_Country=<US>&timeType=<Full time>&locations=<Remote, USA>`) returns an already-filtered set instead of the employer's whole req list. `--add "<url>"` parses those params straight out of the URL, so pinning a recruiter-shared or hand-filtered board takes one command.
    - **The detail endpoint carries the comp band in the JD**, so gate 3 is mechanical (band rule + hourly annualization) with no browser.
    - **`canApply` / `posted` are the ATS's own answer to "still open."** That is the apply-flow signal the verification section demands, not the "listing page renders" signal it warns about -- so a Workday survivor arrives already verified, and the detail call also returns the full JD for the note's archive callout.

    **Facet IDs are opaque per-tenant GUIDs and are NOT portable between employers.** Never hand-copy one board's GUID onto another tenant. `--add` resolves and prints each facet's human label plus its open count, which is the positive control that the filter means what the URL implied -- run it and read the labels before trusting a pinned board.

    Two gate bugs found and fixed on the first live run (2026-08-26), both worth knowing because they generalize to any ATS lane:
    - **The location field is a coarse bucket, not the truth.** Gating remote on the literal word "remote" silently killed an employer's entire remote inventory: Cigna posts every remote req as "United States Work at Home". The regex now covers work-at-home / work-from-home / telecommute / home-based / WFH / virtual / anywhere.
    - **Title and location contradict each other, and the title wins.** CrowdStrike's "Analyst I, Falcon Complete GovCloud (Hybrid, St Louis)" sits under location "USA - Remote". A hybrid/onsite marker in *either* field is now a gate-1 decline with the contradiction quoted.

    **KC-metro seats** (added 2026-10-13): a Workday seat whose location names a KC-metro city passes gate 1 onsite or hybrid and gates at the onsite floor, tagged `[KC-LOCAL]`. Before that, every non-remote seat was declined, so the KC boards pinned the same day (KUMC, UMB, the Federal Reserve System board, BCBS KC) would have printed nothing.

    **Warm-referral boards**: pin with `--add ... --warm` when the employer is in the warm-connection lane. Those rows print a `** WARM REFERRAL **` tag in every bucket (including declines, so Alex can overrule a gate he'd never overrule cold), and their **off-lane titles are listed rather than silently dropped** -- at an employer where Alex has an inside path, a referral outweighs a title match, so he triages those himself. Marking a board warm does NOT create a remote-gate exception; that still needs Alex's explicit per-firm opt-in, same as the documented one. Identities and referral context live in the gitignored vault reference, never here.

    Survivors still need status-aware dedup and a listing note; `--full` re-gates everything instead of only the diff, and first poll of a board is a baseline.

    **Crawl bounds and what the output lines mean** (added 2026-09-07 after an unfiltered auto-discovered board hung the lane). Auto-discovered boards carry no facets, so they are polled whole; CVS Health reports `total=19016` at ~0.75s a page, and a whole-tenant crawl of ~950 sequential requests hung the lane past the 40-minute scan timeout with zero bytes of output. Boards are newest-first (verified across pages on wd1 and wd5 tenants), so the diff only needs the front of the list: `poll()` caps at `MAX_PAGES` (100 = 2,000 postings), caps wall clock at `BOARD_DEADLINE` (120s), and on an incremental poll of an unfiltered board stops after two consecutive full pages of req ids the snapshot already holds. Faceted boards (R1 RCM) come back in mixed order and never early-stop. Every early exit prints as a `~ <board> ... TRUNCATED ...` or `... caught up ...` line: **carry TRUNCATED lines into the hub log verbatim**, they are the crawl's own coverage statement. The same probe found two latent bugs: `total` was re-read from every page and wd5 tenants return `total=0` after page one, which had silently truncated every unfiltered board to its newest 40 postings since the lane was built (so the first run after the fix flushed a one-time backlog of older reqs, which the printed `started` dates expose); and a board that failed one run was dropped from the snapshot, turning its next poll into a baseline that lost the postings in between. The snapshot is now a merge with `last_seen` stamps aged out after 45 days. A known req id back at the top of its board with a fresh "Posted Today" label after the snapshot last saw it at 30+ days prints with a `** REPOST **` tag and in a `REPOSTS` section: that is a **re-apply candidate**, not a duplicate. Gate 1 also now declines a remote seat in another country (`Canada - Remote AB`, `(Remote, GBR)`), which the first fixed run let through as 1 of 3 survivors and 9 of 24 leads. `--full` disables the early stop so "re-gates everything" means the whole crawl to the cap.

13a. **Workday wide lane** (ADDED 2026-12-30) -- run `python3 "Exobrain harness/job-search/workday_wide.py" show` every discovery pass. Lane 13 reads only the boards of employers that the tracker already holds, so an employer outside that set was found only when a keyword lane showed one of its postings: a remote in-lane posting stayed open for 25 days on a board of 480 jobs before any lane showed it. This lane reads the boards that no lane picked. A launchd job (`com.exobrain.workday-wide`, `workday_wide.py poll`) reads a slice of a public list of about 6,700 Workday boards each day, with two searches per board ("analyst", "technical support"), so the list turns over in 14 days. The poll applies a strict title filter, the location test, `workday.gate()` (gates 1 to 3) and the employer blocklist, and puts the rows that pass in a queue. `show` sends no request: it prints the 6 newest queued rows that the tracker does not hold, each with the employer name from the detail page.
    - **Survivors and leads go through the normal pipeline**: fetch the JD from the printed URL, then status-aware dedup, the Fit scorecard, `fit-gate.py` and liveness. Write `source: workday` and `lane: workday-wide` on every note from this lane, so the yield report keeps it apart from lane 13.
    - **A row prints again each day until the tracker holds it** (a note or a ledger row), and it leaves the queue after 7 days. A row that dies on a gate after a JD read gets its skipped note like any other read, and that note stops the repeat.
    - **Lines that start with `~` go into the hub log verbatim**: a hold after challenge pages, a poll that is more than 2 days old, rows that wait behind the limit of 6.
    - **Challenge pages stop the poll.** The poll never works around one. After 5 in a row it holds for 3 days, and for two times as long after each further stop (24 days at most). Lane 13 and Alex's own applications use the same address, so tell Alex when a hold line appears.
    - **It measures the keyword lanes.** An in-lane posting that is older than 7 days when this lane first sees it was open to every keyword lane for that long. The poll records whether the tracker already held it, and `runlog.py yield` prints that share as RECALL. `workday_wide.py status` shows the rotation. The module text gives the measurements behind the two search entries, the 14-day cycle and the title filter.

13b. **Oracle HCM boards** (ADDED 2026-12-07, **dormant since 2026-12-30: no board is pinned, so it is not a daily lane**). After a board is pinned with `--add`, put `python3 "Exobrain harness/job-search/oraclehcm.py"` back in the scan prompt. The Workday lane's twin for employers on Oracle Recruiting Cloud (Candidate Experience sites). `GET https://<pod>.fa.<dc>.oraclecloud.com/hcmRestApi/resources/latest/recruitingCEJobRequisitions?finder=findReqs;siteNumber=CX_n,latitude=..,longitude=..,radius=..` lists a board, and `recruitingCEJobRequisitionDetails?finder=ById;Id="<id>",siteNumber=CX_n` gives the full JD with the US pay range in it, so gate 3 is mechanical. A vanity domain does not proxy the API, but its HTML names the pod host and site number, and `--add` reads them from the page. The geolocation params in a shared URL are the location filter, applied server-side. Boards live in the gitignored `job-search/state/oraclehcm-boards.json` (shape: `oraclehcm-boards.example.json`). `--warm` boards list every new off-lane title, same rule as Workday warm boards, and grant no gate exception. The DROP title filter here leaves out "Oracle" and "Cerner", because on Oracle's own board those words name the employer.

14. **Missouri Talify** (ADDED 2026-08-26, Alex-provided URL) -- run `python3 "Exobrain harness/job-search/talify.py" --days 3` every discovery pass. Missouri's state talent board at https://missouri.talify.com/jobs (the jobs.mo.gov front-end; apply flows route through app.jobs.mo.gov). Rails/Turbo, server-rendered: the data path is `/jobs.json`, which returns `{"html": <20 job cards>, "next_page": N}` and accepts Ransack params (`q[work_mode_in][]`, `q[employment_type_in][]`, `q[posted_within_days]`, `q[compensation_min_gteq]` + `q[compensation_type_eq]`, `q[keyword_search_cont]`). Facts measured 2026-08-26, baked into the script:
    - **The comp threshold normalizes across pay types** -- one threshold expressed annually, hourly (annual / 2080) and monthly (annual / 12) returns the identical result set, so one annually-typed query covers hourly- and monthly-listed jobs. Comp is still re-verified client-side from each survivor's detail page (detail pages are HTML-only; `/jobs/<id>.json` answers 406).
    - **`compensation_max_gteq` is silently IGNORED** (not Ransack-whitelisted) and returns the unfiltered board -- the failure surfaced as "Food Service Worker" clearing a max-comp filter set well above its band, and the bogus count exactly matched the probe's own pagination cap. Only `min_gteq` works, so the band rule runs client-side: the script pre-filters at a reduced server-side min (set well under the onsite floor, and lowered alongside it on 2026-09-10) to catch straddling bands, then gates each detail page's band top at the real floor. Keep the pre-filter well under the floor: it only exists so a band whose *bottom* misses the floor but whose *top* clears it still surfaces, and raising it toward the floor silently discards exactly those. Known caps (printed in the output): comp-unlisted jobs and bands whose bottom is under the pre-filter are invisible to the local pass.
    - **The board is local-first; that is the lane's value.** At build time the entire board held exactly 1 remote job vs ~1,400 postings in 7 days, so the REMOTE pass (standard floor) is expected-dry -- never read that as breakage. The yield lane is the LOCAL pass: KC-metro seats (zip 640xx/641xx, MO side) gated at the onsite floor, same shape as `usajobs.py`'s local pass. The expectation there was measured at the old, higher floor, where the qualifying KC pool was mostly State of Missouri trades/corrections/social-services seats with thin IT yield. **The floor was lowered on 2026-09-10 and that pool has not been re-measured** -- it is materially larger now, so treat the composition as unknown rather than assuming the old thin-IT read still holds. Off-lane KC titles that cleared the comp pre-filter are listed in the output for Alex to overrule.

    Survivors and leads still need status-aware dedup + a listing note (`source: talify`); the Talify detail page is the apply entry point ("Apply Externally").

15. **City of Kansas City, MO** (ADDED 2026-10-06, after Alex heard about a city CISO opening) -- run `python3 "Exobrain harness/job-search/kcmo.py"` every discovery pass. The city's real board is a PeopleSoft Candidate Gateway at psweb.kcmo.org (kcmo.gov "Search Jobs"). **NEOGOV is dead for this employer**: `governmentjobs.com/careers/kcmo` says "No jobs at this time" while the PeopleSoft board held 117, and aggregator copies of city postings (careersingovernment.com) go dead without notice. Facts measured 2026-10-06, baked into the script:
    - The list needs a real browser ("View All Jobs" is a PeopleSoft postback), so the script re-runs itself under uv with patchright and drives an off-screen Chrome. One page holds every posting; the script checks the parsed count against the "N jobs found." header and prints a `~ COVERAGE` line on a mismatch.
    - Detail pages give a starting pay only ("Pay Starting at: $X per month"), so a start under the onsite floor is a LEAD (band top unknown), not a decline. Every seat is onsite in KC, so the onsite floor applies.
    - **WATCH** titles (CISO, information security, cybersecurity, CIO/CTO) skip the senior-title drop and always print, because Alex asked to track the CISO role and analyst seats under a new CISO. A NEW WATCH row is worth a mention to Alex even when it fails the gates.
    - The script also reads the kcmo.gov executive careers page (Cloudflare, same browser), where executive recruitments can appear outside PeopleSoft.
    - The snapshot (`state/kcmo-snapshot.json`) gives the NEW tag; the first run is a baseline.

    Survivors and leads need status-aware dedup + a listing note (`source: kcmo`); the printed psweb.kcmo.org detail URL is the apply entry point. Capture the close date: city postings run about two weeks.

16. **More boards via public JSON/RSS paths** (ADDED 2026-10-13, from a scouting pass that probed each path with curl) -- run `python3 "Exobrain harness/job-search/moreboards.py" "<angle1>" "<angle2>" "<angle3>" --days 7` every discovery pass. One script, fourteen boards (Adzuna until its free calls run out), one gate (title KEEP/DROP plus an off-lane analyst filter, remote US at the comp floor, KC metro at the onsite floor, contract/part-time declined, band rule). A seen-file (`state/moreboards-seen.json`) keeps each run to postings not shown before; `--all` re-shows them.
    - **SimplyHired** shows Indeed's listings server-rendered (`__NEXT_DATA__`), which reaches Indeed inventory past the page-1 login wall. Plain urllib 403s; curl_cffi does not. On an `l=Remote` search every row carries `remoteAttributes: ["Remote"]` while the location names the employer's city, so rows print as `City [SimplyHired: Remote]` and the JD read confirms the seat.
    - **SmartRecruiters** cross-company search: quote the phrase (unquoted matches any word, about 13,000 rows). Its location and remote params do nothing, so gate 1 runs in the script.
    - **Workable** cross-company API: `workplace=remote` and `location` work; no salary field, so rows are leads.
    - **ClearanceJobs** API: Secret/TS/polygraph rows decline; Public Trust and unlisted pass through.
    - **Working Nomads** (its own Elasticsearch index), **Jobicy** and **RemoteOK** APIs: remote-only, structured salary.
    - **KC employers**: Garmin, H&R Block and BJC / Saint Luke's on the Jibe platform (`/api/jobs`).
    - **Jooble** REST API (key in `.env` as `JOOBLE_API_KEY`, created 2026-10-13, default limit 500 requests, two calls per query). It aggregates many boards and was the best KC lane on its first run.
    - **Adzuna** API (keys `ADZUNA_APP_ID` / `ADZUNA_APP_KEY`, account created 2026-10-13, password in Keychain "Adzuna developer account"). **The free plan is 25 test calls in total**; full access is GBP 8 a month and needs Alex's card. Alex chose (2026-10-13) to run it daily until the calls run out, then archive it. The script counts calls in `state/adzuna-quota.json` and archives the source itself, at the limit or on an auth/quota refusal, and prints `ARCHIVED` from then on. That is a retired lane, not a failure. Delete the state file to re-enable it after a paid upgrade. Its salaries are mostly predicted (`salary_is_predicted`), and the script discards those.
    - **HigherEdJobs** category RSS (IT support, network/system admin) and the monthly **HN "Who is hiring"** thread (Algolia API, remote posts that match the query, all leads).
    - Each board prints one status line. `NOT RUN` or `PARTIAL` means that board did not run for some query; carry those lines into the hub log.

17. **ATS aggregator dataset** (ADDED 2026-10-13) -- run `python3 "Exobrain harness/job-search/aggregator.py" --days 3` every discovery pass. github.com/Feashliaa/job-board-aggregator (MIT) scrapes every public board it knows on Workday, iCIMS, Greenhouse, Paylocity, BambooHR, Ashby and Lever once a day (about 1.4M rows) and publishes gzip chunks on GitHub Pages. This reaches employers that lanes 11 and 13 never see, because those poll only boards already in the tracker. The script streams one chunk at a time (peak about 420 MB) and keeps remote-US and KC-metro rows first seen in the window. **Its `salary` field is a lookup-table estimate, not the posted band, so it never counts for gate 3: every row is a LEAD** until the posting itself is read. The URL is the employer's own ATS posting. A `~ STALE` line means the dataset did not update; a `~ COVERAGE GAP` line names a chunk that failed or a platform that the scraper no longer reaches. **The dataset polls a fixed company list**, so an employer that is not on it is invisible here (found 2026-12-30). iCIMS rows carry no location and Workday writes "3 Locations", so in-lane titles without a usable location print under LOCATION UNKNOWN: read the location on the posting first.

18. **Glassdoor and ZipRecruiter via JobSpy** (ADDED 2026-10-13) -- run `python3 "Exobrain harness/job-search/jobspy_lane.py" "<angle1>" "<angle2>" "<angle3>" --days 7`. Both sites put Cloudflare in front of curl; the open-source JobSpy library (run under uv, nothing installed) reads their backends and returns posted date, remote flag, pay with interval, and the apply URL. REMOTE and KC passes. On the first run Glassdoor returned rows and **ZipRecruiter returned 0** (a `0 rows: likely blocked` line): report that as skipped, not dry. JobSpy's Google Jobs scraper returned no data and is not used.

19. **Law-firm careers boards** (ADDED 2026-11-02, Alex: law-firm IT is where his resume is strongest) -- run `python3 "Exobrain harness/job-search/lawfirms.py"` every discovery pass. Before this lane, nothing in the pipeline looked for law firms: no angle was legal, the title filters dropped "Litigation Support" and "Technology Operations Specialist", and no lane polled a law firm's own board. Most law firms post staff roles on ATSes the other lanes never read:
   - **viRecruit** (viGlobal, the law-firm ATS): Spencer Fane, Kutak Rock, Armstrong Teasdale, BCLP, Jones Day, Steptoe, Jenner, and others. `RecDefault.aspx?FilterREID=<n>` is server-rendered with the full JD of every posting inline. Attorney and staff postings sit on different REIDs that are not contiguous (BCLP staff: 51, 56), and an unknown REID answers HTTP 500. `--discover <tenant> --firm "<Firm>"` probes 1-70 and prints the entries to pin.
   - **UltiPro**: Polsinelli, Husch Blackwell, Stinson, Fox Rothschild. `POST <board>/JobBoardView/LoadSearchResults` returns JSON; the detail page embeds the JD and pay fields. Husch files remote seats under "Virtual Office". Two hosts exist (`recruiting.ultipro.com`, `recruiting2.ultipro.com`); the wrong one 404s.
   - **iCIMS**: Lewis Brisbois (server-rendered cards).
   - **ADP** (Shook Hardy): the list API on my.adp.com wants the public `myJobsToken` from `myjobs.adp.com/public/staffing/v1/career-site/<site>` plus a `rolecode: manager` header. It answers `{"count": 0}` to curl_cffi, so the adapter uses urllib.
   - **Paycor** (Lewis Rice), **UKG Ready** (Gilmore & Bell, JSON with posted pay), **SuccessFactors** career site (Dentons, `kind: rmk`), **Paylocity** (Lathrop GPM staff, Constangy staff). Littler and Lathrop run self-hosted viRecruit; pass the host to `--discover`. Jackson Lewis and Norton Rose Fulbright are on Workday, so they are pinned in `workday.py`.
   - `kind: page` (Seigfreid Bingham, no job list) hashes the careers page and prints `PAGE CHANGED` when it differs. `manual` entries print as `NOT POLLED` every run, so a gap stays visible.
   - Law firms on Greenhouse, Ashby and Workday are pinned in those lanes instead (`state/watchlist-extra.json`, `workday.py --add`). iCIMS and Paylocity law firms in the aggregator dataset (Ropes & Gray, Squire, Foley, Constangy) come through `aggregator.py`, which sorts law-firm rows first with a `[LAW FIRM]` tag.
   - The board list is the gitignored `state/lawfirm-boards.json`. The lane prints only postings not shown before, plus a **LAW-FIRM IT WATCH** list: IT titles a gate removed (seniority, location). Put those in the hub log by name; at a law firm Alex may want a seat the gates reject.
   - `job-search/lawfirm.py` holds the law-firm title pattern that every lane appends to its KEEP filter, and the employer-name match behind the tag. The name match is a hint ("LLP" also covers accountancies), so the note field `law_firm: true` is the record.
   - First run (2026-11-02): 21 boards, 548 postings, 0 failures, 12 seconds. After the 2026-11-03 adapters: 28 boards plus 1 page, 619 postings, 0 failures, 0 NOT POLLED.

**Dead ends tested 2026-10-13 (do not re-try without a new data path):** Reddit and Bluesky APIs (auth now required), Climatebase, CareerBuilder, Monster, ZipRecruiter and Glassdoor direct (Cloudflare 403), ISACA (robot check), Remote.co and careers.isc2.org (timeout), YC Work at a Startup (406), Levels.fyi (encrypted payload), Wellfound (ignores filters), Arbeitnow (no US rows), Jobspresso (stale), CyberSecJobs (cleared only), NEOGOV agency RSS (empty), Common Crawl index (504). Adzuna and Jooble keys were created 2026-10-13 (see the bullets above).

### Specific employer boards to watch (warm-connection lane)

Some employers get scanned directly on every discovery pass because Alex has an inside referral path there -- a warm intro is worth more than cold volume, so these clear a lower bar than the open market. **The specific employers, their careers-portal URLs, the referral context, and any per-employer gate exceptions live in the gitignored `Projects/Get new job/Claude Reference.md` under "Warm-Connection Watch Lane" -- read it at the start of every scan and scan each firm listed there on top of the open-market search.** Employer identities and referral details are kept out of this file because the repo is public.

Generic handling for this lane:
- Scan each listed firm's careers portal every discovery pass, in addition to the open-market boards. Apply the per-firm filtering notes from the reference (which roles to target, which org areas / locations to skip).
- A firm in this lane may carry a **documented remote-gate exception**: if the reference marks it as a warm-referral hybrid opt-in (Alex in-metro, no relocation, comp confirmed), do NOT auto-DQ its roles for being hybrid/in-office -- still apply the other three gates (full-time permanent, comp at or above the floor in the gitignored Claude Reference.md or strong inference, gate-4 fit scorecard) normally. Exceptions are per-firm and per-connection; they don't generalize to other hybrid employers. Watch the actual reporting location -- an "onsite" role reporting to an out-of-state project site is relocation, not local-hybrid; flag those.

### Responsibility-keyword search (the title-blind-spot fix)

Don't limit search keywords to titles like "IT Analyst" / "Security Analyst" / "GRC Analyst". Use **responsibility phrases** from Alex's actual day-to-day work, because employers describe roles in JD bullets even when the title is unusual. From the Claude Reference, Alex's transferable responsibility keywords:

- **Identity & Access**: "Entra ID security groups", "Azure AD group management", "access provisioning", "access reviews", "SSO/MFA configuration", "IAM provisioning"
- **Phishing & Email Security**: "phishing email analysis", "phishing remediation", "Exchange message trace", "compromised account response", "phishing triage"
- **Endpoint & Device**: "Microsoft Intune", "endpoint security", "lost/stolen device triage", "device wipe", "device lifecycle"
- **Cloud & Virtual Desktop**: "Azure Virtual Desktop support", "AVD support", "Citrix Virtual Desktop support", "M365 administration", "Microsoft 365 admin"
- **Cross-timezone IT**: "global IT support", "cross-timezone IT", "SLA-driven IT support", "follow-the-sun support"
- **Law firms are Alex's strongest lane** (Alex 2026-11-02): the rotation in `angles.json` carries the legal angles below, and Source #19 polls law-firm boards directly. Whether the claim holds is measured, not assumed: `python3 job-search/runlog.py yield` prints a law firm vs other invitation-rate table. Read the rate with its count. The 40% that the table showed before 2026-12-30 came from a counting error (`interviewed: false` counted as a screen), and the corrected table did not support it.
- **Legal-tech (law firm angle)**: "iManage", "Elite 3E", "Intapp", "law firm IT"
- **Frameworks (GRC angle)**: "NIST CSF", "NIST AI RMF", "SOC 2 evidence", "vendor risk assessment", "phishing simulation"
- **Resume title fair game**: "IT Analyst" -- a title on his resume, common at law firms and mid-market enterprises

These responsibility searches surface listings titled things like "Information Security Engineer", "Identity Administrator", "Endpoint Specialist", "Risk Analyst", "IT Coordinator" -- where the JD responsibilities map 80%+ to Alex's work even though the title would normally be filtered.

**Title pre-filter caveat**: the LinkedIn-search-result title pre-filter (drop Senior/Sr/Lead etc.) applies only when reading LinkedIn search snippets *before* JD reads -- to save MCP budget. For Google/WebSearch results, each search result IS a JD page, so read it directly and evaluate by the 4-gate filter without pre-screening titles.

## Resume Reference

**Resume PDF**: `/Users/alexhedtke/Exobrain/Projects/Get new job/Alex_Hedtke_Resume.pdf`
Read the PDF at the start of any audit or cover letter to ensure you're working from the latest version.

**Key background**: Read the resume PDF at the path above at runtime to get current experience, skills, certifications, and leadership history. Do not hardcode resume details in this skill -- the PDF is the source of truth and may be updated independently.

## Resume + Cover Letter Generation (use the builder)

Do NOT hand-build resume/cover-letter HTML per JD anymore. Use the reusable builder at `Exobrain harness/resume-builder/` (see its README):

**Artifact output location (standing rule, Alex 2026-06-24, broadened 2026-07-15): stash every generated artifact -- resume, cover letter, interview prep doc, research -- in the listing's own folder, NOT in `~/Downloads/` or loose in the project root.** Each job we apply to or build ANY artifact for gets a dedicated folder at `Projects/Get new job/Job Listings/<Company> - <Role>/` that holds the listing note plus all its artifacts (PDFs, interview prep `.md`s, research `.md`s) (see "Per-Listing Notes" below for the folder-promotion mechanics). Pass the builder's `--out` flag to write straight into that folder. Keep the human filename (`Alex_Hedtke_Resume_<Tag>.pdf` / `Alex_Hedtke_Cover_Letter_<Tag>.pdf`) -- it's part of the ATS defense and is what Alex uploads. Do not also leave a copy in Downloads.

- **Tailored resume**: write a surgical `tailoring/<company>.json` (overrides: `summary`, `skills_append` per row, `experience_bullets` per `<job-id>` as defined in the gitignored resume config), then `python3 build.py resume --tailor tailoring/<company>.json --out "/Users/alexhedtke/Exobrain/Projects/Get new job/Job Listings/<Company> - <Role>/Alex_Hedtke_Resume_<Tag>.pdf"`.
- **Cover letter**: write the letter body (date line down) to a `.md`, run `/de-ai` on it, then `python3 build.py cover --md <file>.md --company "<Name>" --tag <Tag> --out "/Users/alexhedtke/Exobrain/Projects/Get new job/Job Listings/<Company> - <Role>/Alex_Hedtke_Cover_Letter_<Tag>.pdf"`.
- **Resumes are always 2 pages, cover letters 1** (Alex 2026-10-09). The builder enforces this and exits non-zero past the limit; trim the tailoring and rebuild, never hand Alex the over-length PDF. Additions to the summary and skill rows cost lines, so a tailoring usually has to give some back.
- The builder's `tailoring/*.json` and `*.md` inputs stay in the harness repo (gitignored); only the rendered PDF outputs go to the listing folder in the vault.
- Canonical resume content lives in `resume-builder/data/resume_data.json` (source of truth). Tailoring rules are still surgical-only per [[Claude Reference]]; the builder does not relax them.
- The builder bakes in the document-side ATS / AI-screening defenses (clean metadata, selectable single-column text, human filename, no Skia/Chrome fingerprint). The **prose** defense is still yours: run `/de-ai` on every tailored summary/bullet and cover letter. Full rationale: [[ATS & AI-Screening Playbook]] (`Projects/Get new job/`). Read it before tailoring.

## Liveness, freehire, run record, fact check (added 2026-10-23)

- **Is it open?** `python3 job-search/liveness.py --note "<path>"` before any artifact work. It asks the ATS API first and says `closed` only on a definite signal (404/410, Ashby id absent, Workday `canApply: false` or `403 S22`, a visible closed banner). `unknown` means load the apply form. `--sweep --write` closes dead candidate notes and never changes applied notes.
- **freehire lane**: `python3 job-search/freehire.py "<a1>" "<a2>" --days 7 --json tmp/freehire-today.json`. The JSON holds each row's required JD lines, a first draft for the Fit scorecard.
- **Run record**: wrap scripted lanes as `python3 job-search/runlog.py wrap <lane> -- <command>`; `runlog.py yield` shows rows, survivors and leads per lane, the tracker funnel by `source` (applied, invited, interviewed), the discovery delay per source (`date_added` minus `posted`), and the recall on postings that the wide Workday lane sees for the first time. The funnel marks a source LOW when its applications per tracked posting are below the rate of all other sources with the whole 95% interval: that mark, not a zero in a short column, is the evidence to reduce a lane. Write the full `python3 job-search/runlog.py wrap` on every line. Do not put it in a variable such as `W="python3 job-search/runlog.py wrap"` and call `$W lane -- ...`: the Bash tool runs zsh, zsh does not split `$W` into words, and every lane then fails with "command not found" (four scans in a row to 2026-10-28).
- **Scratch scripts in an unattended scan** go in `/tmp/<dir>/`, never the harness `tmp/`. The guard hook blocks any `.py` or `.sh` write inside the harness repo, `tmp/` included.
- **Fact check**: `resume-builder/build.py` now runs `factcheck.py` first. Pass `--jd <jd.txt> --role "<title>"`. A figure in neither `resume_data.json`, `data/facts.md` nor the JD stops the build; the CLAIMED list is JD acronyms the data never mentions, for review.

## Gate 1: Location Evidence (mandatory, mechanical)

Added 2026-10-11. RGA's Enterprise Access Management Analyst entered the tracker on 2026-09-24 because LinkedIn labeled it "Remote". The JD said nothing about location, and RGA's Workday site was down, so nothing confirmed the label. The note recorded the risk and stayed a candidate for 17 days. The Workday record says Hybrid in Creve Coeur, MO, which is relocation.

Every listing note carries `location_evidence` in its frontmatter. `fit-gate.py` reads it before it scores gate 4:

| Value | Definition | Gate 1 |
|---|---|---|
| `remote-jd` | The JD text says the seat is remote. Quote the line in `verification_signals`. | pass |
| `remote-ats` | The employer ATS location or remote-type field says remote. | pass |
| `kc-local` | On-site or hybrid, confirmed inside the KC metro. The on-site floor applies. | pass |
| `warm-exception` | A documented per-firm exception in the Claude Reference. | pass |
| `fellowship` | Fellowship lane (also implied by `role_type: fellowship`). | pass |
| `label` | Only an aggregator label (LinkedIn, Indeed, Himalayas) says remote. | NOLOC |
| `relocation` | On-site or hybrid outside the KC metro. | RELOC |

A missing field is NOLOC. `--enforce` declines NOLOC and RELOC notes like a gate-4 FAIL, and `--restore` brings a note back when the evidence is recorded. **An aggregator label is never evidence.** If the JD is silent and the ATS cannot be read, the role is a lead in the hub log, not a candidate. `fit_override` also covers gate 1, for a seat Alex chooses to take outside the rule.

**Lane declines go back onto the note.** When `workday.py` declines a req that matches an active candidate note (same board named in the note, and the same title or req id), `job-search/note_link.py` writes `lane_decline` into the frontmatter and adds a dated `## Lane decline` section. `fit-gate.py` then reports CONFLICT. It does not decline the note, because a lane reads coarse location buckets (one employer files a fully remote seat under its home-office city). To resolve a CONFLICT, read the ATS record, set `location_evidence`, and delete `lane_decline`.

## Intermediary Reposts: Find the Original First (mandatory)

Added 2026-10-19 (Alex standing instruction). Alex applied through Jobgether to an IT operations role. Its employer (`<Employer E>`) had its own Greenhouse posting, and its Head of IT had asked on LinkedIn for candidates to reach out. Jobgether puts an AI shortlist in front of the employer, so an application through it can reach the hiring team late or not at all.

**Rule: when a listing comes from an intermediary, find the employer's own posting before you show the role to Alex.** Intermediaries include Jobgether, TalentHop, Swooped, Ladders, RemoteHunter, Jobright, Lensa, Hirify, and any posting that says "on behalf of a partner company" or hides the employer's name. Put the employer's ATS URL in `apply_url`, keep the intermediary URL in the note body, and record `original_listing: "<employer ATS URL>"`. `fit-gate.py` reports REPOST for an intermediary note without that field (the `INTERMEDIARY` pattern in the script is the list). If a real search finds nothing, record `original_unfound: "<what was searched>"` and say so to Alex when you show him the role.

Method, cheapest first:
1. Copy two or three distinctive JD phrases (tool names in an odd form such as "Iru/Kandji", an unusual duty line) and run them through WebSearch with no domain filter. Then run them again with `allowed_domains` set to the ATS hosts (Greenhouse, Lever, Ashby). Mirrors such as Remotive and BuiltIn often name the employer when the intermediary does not.
2. Open a mirror that names an employer and take its outbound apply link (`curl` the page, grep `href` for an ATS host). In the 2026-10-19 case, a Remotive mirror named the employer and linked its Greenhouse posting.
3. Confirm on the ATS API that the body and the pay band match the intermediary copy. Then read the posting's `company_name` and `first_published`.
4. If Alex asks for contacts, run Contact Research against the real employer, not the intermediary. Hiring managers often post the role themselves, and that post is the best outreach opening.

Scan scripts and alert emails surface these reposts every day, so this step belongs to the JD read, before a candidate note is written.

## Gate 4: Fit Scorecard (mandatory, mechanical)

Added 2026-10-09. A sysadmin seat (server builds, AVD deployment, backup and DR) passed gate 4 as "his day job restated" at roughly 50% real overlap. The audit had matched topics, not verbs: "supported users on AVD" was read as "deploys AVD", and "uses Exchange" as "administers retention policy." A fluent "Why this fits" paragraph is not evidence. Gate 4 is now a table plus arithmetic, and a script makes the decision.

**Before any artifact work** (cover letter, tailored resume, apply pipeline, interview prep), run `fit-gate.py --note` on the listing. If the verdict is not PASS or OVERRIDE, stop and tell Alex the score and the failing rows. If he wants to go ahead anyway, record his reason as `fit_override: "<reason>"` in the frontmatter. The exception then shows in the tracker and the script reports it as OVERRIDE. On 2026-10-09 another session built a resume for a role that the gate had just failed, and nothing recorded why.

**Every listing note that passes gates 1-3 carries a `## Fit scorecard` section** placed before `## ATS keywords`. This applies to audits, scans, and applies, and to near-miss notes that die on gate 4.

1. Read the **Capability Boundaries (verb level)** table in the gitignored Claude Reference. It records Alex's real level per area: Own/Build > Administer > Operate > Support > Exposure > None.
2. Write one row per JD bullet. Merge only literal duplicates, because how rows are split changes the score. Split a bullet that names several areas ("shared mailboxes, guest users, SharePoint and Teams sites") into one row per area. Kinds:
   - `knockout`: a hard bar the employer cannot waive in practice. That is a degree with no "or equivalent" clause, citizenship, clearance, or a named license or certification.
   - `required`: any other stated qualification. A list under a Requirements, Qualifications or Minimum heading counts as required even without the word. A list under Competencies, Skills, or What we look for is `core`.
   - `core`: a primary duty. Do not score summary or intro sentences.
   - `preferred`: preferred, nice-to-have, plus, or "recommended". These rows are not scored.
3. Score each row against the Boundaries table. **The JD's verb sets the level it asks for, and a lower level than asked is never Met.** The script rejects a Met row whose Alex level is below its Asks level. Level rules:
   - "deploy, build, architect, engineer, design" ask Own/Build. "configure, manage, maintain, administer" ask Administer. "use, operate, run, apply, perform" ask Operate. "support users on, troubleshoot for users" asks Support. "familiarity, knowledge, understanding, exposure" asks Exposure, so an Exposure row meets it.
   - A softener ("assist, aid, participate in, help with, contribute to") lowers the ask by one level.
   - The object decides the area, not the verb alone. "Own frontline support operations" is ticket-queue work (the ITIL row). It is not Own/Build of a platform.
   - Credential rows (degree, years, citizenship) use `n/a` in both level columns.
   - Years lines count only time spent in that specialty at the level asked. Job titles do not count.
   - When no Boundaries row covers the line, use the closest row that shares the same mechanism. Score Unmet only for genuinely new territory, and record a question for Alex.
   - An area that the Boundaries table marks "not confirmed" is Partial at most.
4. Run `python3 job-search/fit-gate.py --note "<note path>" --enforce`. It fails the note when any `knockout` row is Unmet, or when (Met + 0.5 x Partial) / (knockout + required + core rows) is under 0.65. The 0.65 line comes from a blind calibration on 30 past applications (2026-10-09): every screen scored 0.66 or higher, and 0.80 would have blocked 3 of the 5. It is a floor that removes roles that do not convert, and a pass does not mean a likely screen. An unmet `required` skill or tool line costs score but does not veto (Alex, 2026-10-09: blind controls showed employers interviewing him past those lines). On a fail it sets `status: skipped` and `declined: true` and writes `## Why skipped` from the failing rows. It also stamps `fit_score` and `fit_gate` into the frontmatter. A note with fewer than 5 scored rows is INCOMPLETE, and you must finish the table.
5. **No JD, no candidate.** A note whose Raw JD callout holds under 1,000 characters of posting text gets the verdict NOJD, and `--enforce` declines it. A search-result row is not a JD. A role whose posting cannot be read goes in the hub log as a lead, not into the tracker. (A Blue Rose note built from an Indeed row on 2026-09-19 sat as a candidate for three weeks.)
6. **Frontmatter must be valid YAML.** A quoted value that holds more double quotes (`verification_signals: "JD: "Location: Remote""`) breaks the YAML, and Obsidian then shows the note with no properties, so it drops out of every Bases view. `fit-gate.py` reports BADYAML with the line. Quote such a value with single quotes, or remove the inner quotes.
7. **The script's verdict is the gate.** Do not override it in prose, do not label a role Strong Fit that the script failed, and do not count it as a survivor. If you think the table is wrong, fix the row and say why. If a Boundaries row is wrong, Alex corrects the Reference.

Format:

```
## Fit scorecard
| # | JD line | Kind | Asks | Alex | Verdict | Evidence |
|---|---|---|---|---|---|---|
| 1 | "Deploy, configure, and maintain AVD environments" | core | Own/Build | Support | Unmet | Boundaries: AVD deployment |
```

`python3 job-search/fit-gate.py` with no arguments audits every active candidate in the tracker. It reports UNSCORED notes, which predate the rule or skipped it.

## JD Scorecard Simulation (run before any tailoring)

Before writing a tailored resume or cover letter, have the model **predict the rubric the screener will score against**, then write to that rubric. This runs in mode 1 (audit) to sharpen the verdict and in mode 3 (cover letter) as a required input.

**The prompt** (feed it the full JD text plus the current resume PDF contents):

> Based on this resume and this job description, produce the scorecard a screener would most likely generate, across four attributes: **details** (logistics -- location, work authorization, availability, comp band, start date), **qualifications** (credentials, degree, certs, years of experience), **skills** (tools, platforms, technical and process competencies), and **traits** (working style and soft skills the JD names or implies). For each attribute, list what the JD asks for, how the resume currently answers it, and a gap severity. Then flag every JD attribute as either **required/knockout** or **nice-to-have**, quoting the JD line that makes it one or the other.

Then: rewrite only what the scorecard says is weak, within the surgical tailoring rules in [[Claude Reference]]. Do not invent experience to fill a gap; an honest gap goes in `## Gaps` on the listing note.

**What the output feeds:**
- **Knockouts drive the verdict.** A missing hard bar (the `knockout` kind in the Fit scorecard: degree with no equivalent clause, citizenship, clearance, named license or certification) is a predicted auto-reject. An unmet skill or tool line is a gap to address, not an auto-reject -- say so in the fit report and recommend skip or a targeted warm-intro path instead of a cold application. This is the cheapest possible filter and it runs before any package work.
- **Nice-to-haves drive tailoring priority.** They tell you which of Alex's real experience to surface first, and in what order.
- **The skills column populates `## ATS keywords`** on the listing note -- ordered by scorecard weight, not as a flat list.
- **The traits column is prose guidance, never resume content.** Alex's resume has no place to assert traits, and stuffing trait language produces exactly the generic prose that fails the human 20-second read. Demonstrate a trait through a concrete accomplishment bullet or don't address it.

**Provenance and limits -- state these if the method ever comes up:**
- The four categories are a **heuristic frame**, not a leaked artifact. They came from a 2026-08 social-media video (Beverly Dines) claiming to have obtained a real rubric from "one of the largest ATSs in the world." That claim is **unsourced and unverified** -- do not repeat it as fact anywhere, and do not let a downstream agent treat the categories as ground truth about any specific vendor. The frame earns its place because every JD really does separate required from optional, not because the provenance checks out.
- The same video also cited a "May 2026 study of 197,000 resumes" showing white-text keyword injection manipulates early-stage filtering. **Treat as zero evidence** -- no author, no venue, malformed statistic, and it contradicts the claim made 30 seconds earlier in the same video that no data supports injection working.
- **The video's fallback advice -- white-text keyword stuffing -- is explicitly rejected here.** PDF parsing strips color, so the screener sees hidden text in plain sight; it is detected, penalized, and prevalent enough (~1-10% per Greenhouse/ManpowerGroup) that recruiters look for it. Same verdict as prompt injection: own-goal. See [[ATS & AI-Screening Playbook]].
- This is a **content** lever only. It does nothing for document parseability, which is the #1 actual auto-fail cause. The builder owns that half and neither substitutes for the other.

## Contact Research (ON DEMAND ONLY)

**Run this only when Alex asks for it** (Alex 2026-11-23: "I just want to do that on-demand"). It does not run in the daily scan, in `/job-search scan`, in audits, or in the apply pipeline unless he asks. Superseded rule, kept for the record: "MANDATORY for every qualifying JD, at audit time, in scan mode, in the apply pipeline, and in the daily-briefing scan." When he does ask, research the people around the role and record them on the listing note. Read `/linkedin` first (READ-ONLY, human-paced; never send or connect). For each qualifying JD, identify and capture:

1. **Recruiter(s) / Talent Acquisition** -- esp. anyone covering IT/security/technical reqs. `get_company_employees` filtered by ("recruiter" OR "talent").
2. **Hiring manager (and the chain above)** -- IT/Security Manager, IT Director, Information Security Manager, CISO, or whoever the role reports into. At smaller orgs security often rolls up under IT Infrastructure/Operations -- note that.
3. **Same-role employees** -- current people holding the same/similar title (signals team size and whether the seat is net-new).
4. **Likely teammates** -- others on the IT/Security/Infrastructure team Alex would work alongside.

Method: `search_companies` to confirm the company URN (disambiguate look-alikes), then `search_people` with `current_company` set to the numeric URN across a few title-keyword passes (`get_company_employees` ignored its `keywords` filter on 2026-11-23: two different keyword passes gave the same list), then `get_person_profile` on **every person you record on the note**, not only the top few. Cross-reference every name against Alex's People/ notes (`Areas/Relationships & Community/People/`) and CRM for warm-intro paths. Record findings in the listing note: fill `contact` / `contact_url` frontmatter with the single highest-impact target, and list the rest under `## Highest-impact contact` (rename to "## People around this role" when there are several) with **Name | Title | LinkedIn | why-relevant**. For Strong-Fit roles (esp. high comp + remote), continue to mode 1 step 6 (draft outreach + `/crm potential` tasks). For weaker-but-qualifying roles, capturing the contacts on the note is enough -- no outreach task required unless Alex asks.

**Every recorded contact has a read title** (Alex 2026-10-09). Copy the Title cell from the current entry in the person's Experience section. An affiliation is not a title: "<Employer> employee", "<Former employer> alum", "1 company alum works here" and "role not read" all mean the profile was never opened. On 2026-10-07 the warmest contact on a candidate note went down as "<Employer> employee, <former employer> alum". Their profile named an in-house legal role in one click, and that changed what she could do for Alex. The warm-path contacts need the read most, because their role decides what kind of ask is possible. If the MCP cannot read a profile, write `not read (<reason>)` in the Title cell so the gap stays visible. Always use the table format, because the check below reads tables only. Before you finish the note, run `python3 job-search/contact-check.py --note "<note path>"`. It exits 1 on any blank or placeholder title, and `contact-check.py` with no arguments audits every active listing.

If the LinkedIn MCP is unavailable, note "contact research pending (LinkedIn MCP unavailable)" on the listing and fall back to the company careers page / company LinkedIn.

**Always surface the recruiter and the role's reporting line, whatever the connection degree** (Alex 2026-09-28). When Alex asks for connections, contacts, or people at an employer, the answer has two parts and both are required: (1) warm paths through his 1st/2nd-degree network, ranked first, and (2) the recruiter(s) and the direct line managers of the role, even when every one of them is 3rd+. Mark each person's degree so the ranking stays visible. A network-only answer that omits the recruiter and hiring manager is incomplete. Check the posting page itself for names: some ATSes (JobScore) list a "Hiring Manager" and "Recruiter" on the job page, and that beats any LinkedIn inference. When the JD names a manager title that LinkedIn can't find (e.g. "Director, Information Security"), say so explicitly.

## AI Safety Fellowship Lane (gate variant)

Alex's standing instruction (2026-07-25): **paid AI safety fellowships are in the pipeline regardless of location.** They run on a modified gate set because the standard four gates would kill essentially all of them -- fellowships are fixed-term by design (gate 2) and most are in-person in the Bay Area, DC, or London (gate 1). Dropping the lane on those grounds is the failure mode this section exists to prevent. Canonical gate text lives in the gitignored `Projects/Get new job/Claude Reference.md` § "Carve-out: paid AI safety fellowships"; read it at scan time.

**Scope**: paid fellowships, residencies, and visiting-researcher programs in AI safety, AI governance, or AI policy. Adjacent-but-in ("AI security", "emerging tech policy" with a real AI component) counts. Not in scope: unpaid programs, courses, grants/funding calls (80k tags those `Course` and `Funding` separately), and general-purpose policy fellowships with no AI angle.

**The four gates, fellowship variant:**

| # | Standard | Fellowship lane |
|---|---|---|
| 1 | Fully remote | **Any location, worldwide.** Remote, in-person, and relocation all qualify. The region/TZ-lock DQ does not apply here. |
| 2 | Full-time permanent | **Fixed-term is expected and fine** (3-24 months). Still must be full-time and a real cohort seat -- a staffing agency calling a 12-month W2 contract a "fellowship" is still a gate-2 fail. |
| 3 | At or above the standard floor | **Two floors: the standard floor if the fellowship is remote, the higher relocation floor if it requires moving.** Both values live in the gitignored Claude Reference.md -- read them there, don't inline them here. |
| 4 | ≥80% of responsibilities | Score against **stated eligibility and the selection bar**, not a responsibilities list. |

**Annualize before comparing.** Stipends are quoted every way imaginable; normalize to a yearly number first:
- weekly × 52 (Anthropic Fellows posts $3,850/wk → ~$200K/yr, clears both floors comfortably)
- hourly × 2,080 (10a Labs' Red Teaming Fellowship posts $25-32.50/hr → annualize, then gate against the standard floor)
- program-total ÷ program-months × 12 (AI Alignment Foundation's flat "$12,000 stipend" needs its duration read off the program page before it can be scored at all)

Show the arithmetic in the listing note's `verification_signals` so the number is auditable and not re-derived from scratch next pass.

**Cash only counts toward the floor.** Housing, travel, relocation reimbursement, visa support, and compute credits are genuine value but do not close a comp gap. List them under sweeteners.

**Ranges straddling the floor are a conditional pass, never a silent DQ.** Horizon Fellowship posts a wide band on a DC-metro relocation, and the applicable floor cuts through the middle of it -- the bottom misses, the top clears easily. Surface it, flag the band risk in the note, and confirm the actual placement level before building artifacts. (There is already an open Horizon fit-audit with an Aug 30 date -- check the existing listing note before creating a new one.)

**Gate 4 in practice.** A fellowship's purpose is to train people who don't yet do the work, so "80% of the responsibilities" is the wrong instrument -- it would DQ nearly every one of them, including ones Alex could win. Score the *eligibility criteria* instead, and DQ only on a stated bar he actually fails: PhD or postdoc required, published ML research required, JD/law degree required, current-federal-employee-only, citizenship or clearance he lacks. Read the resume PDF and the Claude Reference's AI-safety credential list at runtime for what he can claim rather than assuming. Directionally: governance, policy, ops, and AI-security fellowships fit; pure ML-alignment-research fellowships generally do not, and saying so is not pessimism.

**Work authorization.** International programs are in scope if they clear the relocation floor, but check sponsorship explicitly and flag it rather than assuming. 80k marks the ones that sponsor as `USA (Confirmed Visas)` / `UK (Confirmed Visas)` in `tags_location_80k`.

**Listing notes**: fellowships get the same per-listing note and Bases row as any other role, plus `role_type: fellowship`, `term_months`, and `relocation` in the frontmatter (see the schema below). They count toward the weekly application goal like any other application.

## Re-Apply on Repost (status-aware dedup)

Alex's standing instruction (2026-07-25): **a role he didn't get is not permanently dead.** Employers repost months later with a fresh req, a new hiring manager, or a changed candidate pool, and he wants those surfaced so he can re-apply. The old blanket rule ("skip any company+role already noted, regardless of status") silently buried exactly these, which is the worst kind of miss: a role already known to fit, thrown away without being shown.

**Blocked employers come first** (Alex 2026-12-30). `job-search/state/employer-blocklist.json` (gitignored) holds employers that Alex does not want to see from any lane. `dedup-lookup.py "<company>"` prints `BLOCKED EMPLOYER` for them: drop the row, with no JD read, note, re-apply or notification. `moreboards.py` and `jobspy_lane.py` drop those rows themselves. Alex adds or removes an employer, nobody else.

**Dedup decision table** -- when a discovered role matches an existing listing note:

| Existing note `status` | Action |
|---|---|
| `candidate`, `applied`, `interviewing` | **Skip.** True duplicate of live activity. |
| `rejected`, `closed`, `withdrawn` | **Do NOT skip.** Check whether the new posting is genuinely fresh (different LinkedIn job ID, or `posted` date materially newer than the note's `date_added`). If fresh → surface as a **re-apply candidate**. If it's the same stale posting still lingering, skip quietly. |
| `skipped` (near-miss, a ledger row since 2026-10-28) | **Skip unless materially changed.** Re-surface only if the fresh posting's stated requirements or comp differ from what the note's `## Why skipped` recorded (e.g. the years bar dropped, the band moved). Same req, same bar → skip without re-reading the JD; that's the note's whole job. |
| `reapply: true` on the note | **Always surface on any repost**, and check the employer's board directly each pass even absent a hit. Highest priority. |

**Marking a note for re-apply.** Add `reapply: true` to the frontmatter. Set it when the role cleared all 4 gates when found AND the loss was *not* due to a permanent disqualifier. Concretely:
- **Do mark**: lost to volume/competition ("300+ applicants"), went another direction, req closed or was pulled before decision, timing, or Alex reached interview stage and lost late. Interview-stage losses are the **strongest** re-apply case -- he's a known quantity there and got real traction.
- **Do NOT mark**: rejected against a bar that won't change (needs 5+ yrs GRC, needs a bachelor's, needs a clearance, named tool he lacks), or the role fails a gate today (comp under floor, hybrid, contract).

**Watchlist behavior.** Every discovery pass, in addition to passive dedup, actively check the careers boards of employers with `reapply: true` notes -- same as the warm-connection lane. A repost won't always reach LinkedIn or the alert emails.

**Respect stated re-interview cooldowns.** Some employers set one explicitly at rejection. Record it as `reinterview_cooldown_months` + `reinterview_eligible: YYYY-MM-DD` and do **not** re-apply before that date -- doing so burns a warm relationship. A warm final-round rejection from `<Employer A>` with a 6-month cooldown is the pattern this rule came from. Keep watching the board during the cooldown so the re-approach can be timed, but don't submit.

**Search `Archive/` too, not just the Job Listings folder.** Alex moves concluded roles to `Exobrain/Archive/<Company> - <Role>/`, which sits *outside* `Projects/Get new job/Job Listings/`. Any dedup or watchlist sweep that only looks in the Job Listings folder is blind to them -- that is exactly how two archived roles (`<Employer A>`, a warm final-round rejection, and `<Employer B>`, a well-paid IT associate seat) went missing from the first watchlist pass. Sweep by frontmatter, not by folder:
```bash
grep -rl "^type: job-listing" /Users/alexhedtke/Exobrain/ | grep -v "/Job Listings/"
```
The `.base` filter was corrected on 2026-07-25 to drop its `file.inFolder(...)` clause and match on `type == "job-listing"` alone, so archived listings now appear in the tracker's All and Re-apply views. The Active view still excludes them by status, so nothing pollutes the working list.

**When surfacing a re-apply candidate**, do not overwrite the old note's history. Keep the original note (it holds the archived JD and the rejection record) and add a dated `## Repost <YYYY-MM-DD>` section with the new apply URL and job ID, flipping `status` back to `candidate` and clearing `applied`. Preserve `rejection_date` -- the prior outcome is context worth carrying into the new cover letter, not something to erase.

## Source Coverage Checklist (run before claiming a scan is "full")

A scan is **not** a full scan until every lane below has either run or been explicitly recorded as skipped-with-reason. Failure mode this exists to stop (recurred 2026-07-25): running 4 LinkedIn angles plus a couple of ATS X-rays, then labeling it a "full scan." That pass missed Indeed, Dice, Hiring.cafe, 80,000 Hours, the niche boards, and the Gmail alerts. The Gmail lane alone then produced ~12 names that appeared in none of the searches, so the gap was not marginal.

| # | Lane | Ran? | Notes |
|---|---|---|---|
| 1 | Gmail job alerts (`from:` linkedin/indeed/dice/ziprecruiter, `newer_than:4d`) | | **Distinct from the tracker Gmail search.** Confirmations/rejections are tracker maintenance; the *alert* emails are discovery. Running one does not cover the other. |
| 2 | LinkedIn MCP, 3-4 rotating angles | | Serial only, human-paced. |
| 3 | Greenhouse / Lever X-ray | | One query per board, with the domain in `allowed_domains`, never in a `site:` operator (Source #3). Do **not** `OR` two boards into a single query -- the engine drops one half silently. |
| 4 | Dice via `dice.py` | | Server-rendered cards, gated mechanically (Contract/Third Party tags = gate 2). KC-local onsite seats gate at the onsite floor. |
| 5 | Indeed | | Bot-hostile; verify on the employer ATS. |
| 6 | Hiring.cafe | | Follow through to the primary posting. |
| 7 | 80,000 Hours | | Algolia endpoint, see Source #7. |
| 8 | Niche boards via `nicheboards.py` (Remotive API / WWR RSS / BuiltIn scrape; Himalayas off by default since 2026-12-30) | | Direct data paths, NOT Google X-ray (superseded 2026-08-14). Survivors verify on the employer ATS; LEADS need a JD read for comp. RemoteRocketship stays browser-only; surface the URL and mark "Alex must spot-check." |
| 9 | Warm-connection lane (Claude Reference) | | Per-firm careers portals. |
| 10 | Re-apply watchlist (`reapply: true` notes) | | Largely absorbed by lane 12's automatic employer coverage, but still check for reposts on boards OUTSIDE the three polled ATSes (Workday, iCIMS, SuccessFactors, company-native pages). |
| 11 | AI safety fellowships: 80k `Fellowship` facet + AISafety.com/jobs + the **six hardcoded program sources** (GovAI, IAPS, Horizon, Talos, Airtable policy-fellowship base, RAND CAST) | | Location-agnostic, modified gates. Do NOT apply the remote filter or the permanent-role gate here. All six hardcoded sources run every pass. See "AI Safety Fellowship Lane". |
| 12 | ATS-direct watchlist via `ats-watchlist.py` | | Polls every tracked employer's Greenhouse/Lever/Ashby board and diffs. First run per board is a baseline; new postings still need JD read + gates + dedup. |
| 13 | USAJOBS via `usajobs.py` (remote pass + LOCAL KC pass) | | Keyed lane; if the key is missing the script says so and exits 0 -- report skipped-with-reason. Remote pass gates at the standard floor, local pass at the onsite floor. Federal deadlines are hard; flag anything closing inside 14 days. Postings that start above GS-12 are left out; carry the `~ GRADE RULE` line. |
| 14 | Workday-direct via `workday.py` | | Polls every pinned + auto-discovered Workday tenant and diffs. Covers the ATS lane 11 can't see. Survivors arrive with comp gated and `canApply` verified, but still need dedup + a note. |
| 14a | Workday wide via `workday_wide.py show` | | The queue of the daily launchd poll of about 6,700 public Workday boards. At most 6 rows a day, `lane: workday-wide` on notes, carry every `~` line. |
| 15 | Missouri Talify via `talify.py` | | State board (jobs.mo.gov front-end). Remote pass is expected-dry; the yield is the KC-local pass at the onsite floor. Off-lane KC titles print for Alex to overrule. |
| 16 | City of KCMO via `kcmo.py` | | PeopleSoft board + kcmo.gov executive page, off-screen Chrome. Onsite floor; starting pay only, so sub-floor starts are leads. WATCH rows (CISO / security leadership) always reported. |
| 17 | More boards via `moreboards.py` | | Twelve boards (SimplyHired, SmartRecruiters, Workable, ClearanceJobs, Working Nomads, Jobicy, RemoteOK, Garmin, H&R Block, BJC, HigherEdJobs, HN). One status line per board; carry NOT RUN / PARTIAL lines. |
| 18 | ATS aggregator via `aggregator.py` | | About 1.4M postings across seven ATSes. Every row is a LEAD (salary field is an estimate). |
| 19 | Glassdoor / ZipRecruiter via `jobspy_lane.py` | | A 0-row site is blocked, not dry. |
| 20 | Law-firm boards via `lawfirms.py` | | viRecruit / UltiPro / iCIMS boards of law firms. Report NOT POLLED and FAILED lines, and LAW-FIRM IT WATCH rows by name. |

**Report the tally honestly**, including the skipped lanes. A scan that ran 4 of the lanes below is a partial scan; say so in the hub-note log and to Alex rather than labeling it full. Under-running is recoverable; a false "I checked everything" is not, because it silently retires leads.

**Two search-engine false negatives to distrust** (both cost a lane on 2026-07-25):
- A `site:` X-ray that returns results from a *different* domain than the one filtered means the filter failed. Treat as "lane did not run," not "lane is dry."
- WebSearch's prose summary is never evidence for a gate decision. Salary-aggregator pages (ZipRecruiter/Glassdoor medians) answering a specific-company query means the posting was not found. Open the real JD or leave the role unscored.

## Modes

### 1. Audit: `/job-search audit` (or paste a job posting)
When Alex shares a job posting URL or text, evaluate fit:

1. **Parse the posting** -- extract: title, company, location/remote, salary (if listed), required qualifications, preferred qualifications, key responsibilities, tech stack, and any red flags (unrealistic requirements, vague scope, etc.)

2. **Fit assessment** -- score against Alex's profile:
   - **Skills match**: Compare required/preferred qualifications against Alex's background (check resume if available, plus known priorities: Sec+, AZ-900, MD-102, AI governance, technical project work)
   - **Priority alignment**: Does this role align with Alex's current priorities and career direction?
   - **Growth potential**: Does it offer upskilling or advancement in areas Alex cares about?
   - **Red flags**: Unreasonable requirements, high turnover signals, MLM/scam indicators, "unicorn" postings (wanting 10 years experience for entry pay), mismatched seniority

3. **Verify the posting is still open** (stale leads waste Alex's time -- and 2026-05-08 showed they happen often):

   **CRITICAL -- these signals do NOT prove a listing is open:**
   - The careers page renders without error
   - The LinkedIn job ID is recent (43xxxxx+)
   - The role is cross-listed on aggregators (Built In, Himalayas, RemoteRocketship, Glassdoor, Indeed, ZipRecruiter, etc.)
   - The company has many other open jobs
   - The careers index lists the role
   - Recent "posted X days ago" labels on aggregator mirrors
   - **The full job description renders intact when Alex pastes it** (some ATS systems, notably UltiPro, render expired postings with the complete JD content and no visible expiry banner -- the expiry date is in metadata only). Discovered 2026-05-08 with `<Employer C>`: posting expired 2026-04-28 but the listing page still rendered the full JD ten days later, fooling both an automated agent and Alex's direct visual check.

   These all persisted on closed roles in 2026-05-08 verification (4 of 5 initially-promoted Tier 1 roles were actually closed on direct check, including one (`<Employer C>`) where Alex pasted the full JD believing it was open). The signals above prove the listing PAGE EXISTS, not that it ACCEPTS APPLICATIONS.

   **Always check explicit posting/expiry date metadata.** Look for:
   - "Posted on" / "Date posted" labels (anything >30 days old without a refresh signal is a yellow flag)
   - Explicit "expires on" or "deadline" labels
   - "Job is open for no less than N days" language (Netflix uses this -- strong positive signal of an active window)
   - For UltiPro specifically: there is often an expiry date buried in the URL parameters or metadata; if you can't find one and the role is older than 30 days, treat as suspect.

   **The ONLY definitive signal: load the apply flow and confirm a working submission form.**

   For each candidate role, agents must:
   - Click through to the apply URL (not the listing URL -- the application/submission URL).
   - Confirm the page returns a usable application form: input fields for name/email/resume upload, a working "Submit" button, no banner saying "no longer accepting applications" or "position filled" or "closed."
   - For ATS systems (Greenhouse, Lever, Ashby, Workday, iCIMS, Rippling), navigate the "Apply" button to the actual form and verify it loads.
   - If the apply button redirects to the careers homepage, an error page, a "thanks for your interest" page, or a 404, the role is closed.

   If the apply flow cannot be confirmed via WebFetch (JavaScript-heavy SPAs may not render server-side), explicitly flag the role as **"verification incomplete -- Alex must spot-check the apply form before any package work."** Do NOT promote the role into Tier 1-3 until Alex has confirmed.

   **Other useful signals (corroborating only, never sufficient on their own):**
   - Click through to the actual application form. If it 404s, redirects to a general page, or says "no longer accepting applications," it's dead.
   - LinkedIn job ID age (37xxxxx = 2023-2024; 41-42xxxxx = late 2025; 43xxxxx+ = 2026). Old IDs are a red flag.
   - Cross-reference headcount: if multiple people already hold the exact title, the role may be filled.
   - Posting date >60 days old without refresh indicators is a red flag.

   **Strongest positive verification path (use whenever possible):**
   - Greenhouse: hit the Boards API directly at `https://boards-api.greenhouse.io/v1/boards/<board>/jobs/<id>`. A 200 with content body = open. A 404 = closed. The user-facing `job-boards.greenhouse.io/<board>/jobs/<id>` URL silently redirects to the company index page when a posting is closed, which is misleading.
   - Lever: `api.lever.co/v0/postings/<board>` returns the live JSON list of open postings.
   - Workable: individual job pages are JS-rendered and only return metadata to WebFetch -- flag for Alex spot-check.
   - UltiPro: browser-blocks bot fetchers AND renders expired postings with full content. Always look for an explicit "posted" or "expires" date in the listing -- if absent and >30 days from posting, treat as suspect.

   **Reporting**: When agents return verified-open roles, the verification_signals frontmatter must include the apply-form check explicitly: e.g., "Apply form loaded successfully on Greenhouse 2026-05-08 with active Submit button." If the apply form check was not performed, the role is "verification incomplete" -- not "verified open."

3a. **Write the gate-4 Fit scorecard and run `fit-gate.py --enforce`** (see "Gate 4: Fit Scorecard"). Its verdict caps the fit score in the report below: a FAIL is Weak Fit or Skip, never Moderate or Strong.

3b. **Run the scorecard simulation** (see "JD Scorecard Simulation" above). Do this before writing the fit report, because the knockout flags decide the verdict: a hard bar (`knockout` kind) Alex cannot answer is a predicted auto-reject, and the honest recommendation is skip-or-warm-intro rather than a cold application. Carry the skills column into `## ATS keywords` on the listing note.

4. **Output a fit report**:
   ```
   ## [Job Title] -- [Company]
   **Location**: [location] | **Salary**: [if listed]
   **Apply here**: [direct link to posting]
   **Status**: [Verified open / Possibly filled / Unable to verify]

   ### Fit Score: [Strong Fit / Moderate Fit / Weak Fit / Skip]

   **Knockouts**:
   - [Each required/knockout attribute from the scorecard, marked met or unmet. "None unmet" if clean.]

   **Matches**:
   - [Bullet each matching qualification with Alex's relevant experience]

   **Gaps**:
   - [Bullet each gap -- note if it's learnable vs. hard blocker, and whether the scorecard called it required or nice-to-have]

   **Red Flags**:
   - [Any concerns]

   **Verdict**: [1-2 sentence recommendation: apply, apply with caveats, or skip with reason. Any unmet knockout must be named here.]
   ```

5. If the verdict is "apply" or "apply with caveats," ask if Alex wants a cover letter and/or company research.

6. **Cold outreach** (only when Alex asks for contacts on this role, per "Contact Research"; then Strong Fit first, especially when compensation and remote opportunity are both good):
   - **LinkedIn people search** (via `linkedin` MCP -- read `/linkedin` for read-only rules and pacing): Find the hiring manager, team lead, or department head at the company. Use `get_company_employees` with the company LinkedIn URL and a keyword filter for titles like "IT Manager", "Hiring Manager", "IT Director", "CISO". Pull richer detail on individuals with `get_person_profile`. Draft any outreach as text for Alex to send manually -- never send through the MCP.
   - Cross-reference results against Alex's People/ notes and CRM for warm intro paths
   - Create Things 3 tasks for cold outreach via `/crm potential [name]` for each identified person, with context about the role and why reaching out matters
   - Include in the task notes: the role title, why it's a strong fit, LinkedIn profile URL, and a suggested outreach angle
   - This is highest priority when the role offers strong compensation AND remote/hybrid flexibility -- that combination warrants extra effort beyond just submitting an application

### 1b. Bulk Scan: `/job-search scan [list of companies]`
When Alex provides a list of companies to investigate for open positions:

1. **Search each company's careers page** and major job boards for IT/technology openings
2. **Filter for fit**: Only report roles that are a plausible match for Alex's skills and experience. Skip roles that are clearly out of scope (e.g., senior developer requiring 5+ years of Python, DBA requiring Oracle expertise, CISO-level roles requiring 15+ years management). Use the resume reference above as the baseline.
3. **Verify each posting is still open** (same rules as mode 1, step 3):
   - Check multiple sources -- firm's careers portal AND job board listings. Triangulate with at least 2 signals.
   - Cross-reference LinkedIn job ID age (37xxxxx = 2023-2024; 43xxxxx+ = 2026). Old IDs are a red flag.
   - Search for people already holding the title at that firm -- multiple holders suggests it's filled.
   - Click through to the application form to confirm it's live and accepting submissions.
   - Be skeptical of listings older than 60 days with no signs of refresh.
4. **Every reported role MUST include**:
   - Job title and company
   - Location (and remote/hybrid status)
   - Salary if listed (band rule: DQ only if the band's top is below the comp floor, whose value lives in the gitignored Claude Reference.md; flag band risk when the bottom is below the floor; unlisted comp is a DQ unless a confident `comp_inference` is recorded)
   - A direct link to the posting -- preferably the firm's own careers portal, not just a job board mirror
   - A brief fit assessment (1-2 lines: why it matches, any notable gaps)
   - Verification method (e.g., "confirmed on firm portal 2026-04-01" or "LinkedIn ID 43xxxxx, posted March 2026")
5. **Do NOT report** roles that score "Weak Fit" or "Skip" -- only surface roles worth Alex's time (Strong or Moderate fit)
6. **Do NOT report** roles that cannot be verified as currently open -- list them in a brief "Stale/Filled" section at the end for awareness only
7. Group results by fit strength, with strongest matches first

### 2. Research: `/job-search research [company]`
Deep-dive on a company before applying:

1. **Company overview**: What they do, size, funding stage, recent news
2. **Culture signals**: Glassdoor themes, LinkedIn presence, tech blog, open-source contributions
3. **Key people** (via `linkedin` MCP -- see `/linkedin` for full conventions; read-only, paced like a human):
   - Search for hiring manager / team lead / department head: `get_company_employees` with the company LinkedIn URL and a keyword filter for titles like "IT Manager", "Hiring Manager", "IT Director", "CISO", "Security Manager".
   - For specific people by name: `search_people` with `firstName`/`lastName` and `currentCompany` set to the target company. Use `get_person_profile` to enrich a known profile URL.
   - Check Alex's People/ notes and CRM for any existing connections at the company
4. **Network angle**: Check if anyone in Alex's network works there or has connections (search People/ notes, CRM digest). Cross-reference LinkedIn MCP results against People/ notes for mutual connections. A warm intro is 10x more valuable than a cold app
5. **AI/tech stance**: For tech roles, note the company's position on AI, security, governance (relevant to Alex's interests)
6. **Interview intel**: Any publicly available interview process info (Glassdoor, Blind, etc.)

Output a briefing, then run `/verify` as a background agent to fact-check claims.

### 3. Cover Letter: `/job-search cover-letter`
Generate an ATS-compliant, tailored cover letter:

**ATS Compliance Rules** (apply to ALL cover letters):
- Plain text formatting -- no tables, columns, headers/footers, images, or special characters
- Standard section structure: contact info, date, greeting, body paragraphs, sign-off
- Use keywords and phrases directly from the job posting (ATS keyword matching)
- Spell out acronyms on first use, then abbreviate (e.g., "Application Tracking System (ATS)")
- Standard fonts implied (the content itself should not rely on formatting to convey meaning)
- No fancy bullet characters -- use standard dashes or asterisks if needed
- Keep to one page (~300-400 words)

**Tailoring Process**:
1. **Required input**: the scorecard from "JD Scorecard Simulation" above. If the audit already produced one, reuse it; if this mode is entered cold, run it first. Then extract the top 5-7 keywords/phrases from the posting, **ordered by scorecard weight** -- knockout attributes first, nice-to-haves after. Every knockout Alex genuinely meets must appear somewhere in the letter.
2. Map each to a concrete example from Alex's experience
3. Mirror the company's language and values (from research if available)
4. Structure:
   - **Opening**: Specific role + company name + why this role specifically (not generic)
   - **Body 1**: Strongest qualification match with a concrete achievement/example
   - **Body 2**: Secondary match + how Alex's unique background (AI governance, security upskilling, technical projects) adds value beyond the basic requirements
   - **Body 3** (optional): Culture/mission alignment if the company has clear values
   - **Closing**: Enthusiasm + availability + call to action
5. **Never address a gap in the letter unless it works around a hard requirement** (Alex, 2026-10-09). A knockout Alex fails but can argue around (degree with an equivalency case, a named cert in progress) can earn a sentence. Every other gap stays out: it hands the screener a reason to reject that the JD alone would not have given them. Non-knockout gaps live in `## Gaps` on the listing note and in interview prep.
6. Run through `/de-ai` principles -- the letter must sound like a real human, not ChatGPT. No "I am writing to express my interest," no "I am excited to leverage my synergies," no corporate fluff. Alex's voice: direct, genuine, slightly informal, knowledgeable.

**Output**: The cover letter text, plus a list of ATS keywords embedded and where they appear. After Alex approves the text, generate the PDF via the builder (`build.py cover --md ... --company ... --tag ...` with `--out` pointed at the listing's folder `Job Listings/<Company> - <Role>/`, see "Resume + Cover Letter Generation" above) so it lands in that folder with clean metadata, NOT in `~/Downloads/`. **Embed every built cover letter (and tailored resume) in the chat** as `![Cover letter](/abs/path.pdf)` with a raw path, never as a link, so Alex can skim it inline for corrections (Alex 2026-10-11). Generate a tailored resume alongside it (`build.py resume --tailor ...`) whenever the role meaningfully benefits per [[Claude Reference]].

### 4. Tracker: `/job-search status`
Weekly application tracking via email confirmations:

1. Search Gmail for application confirmation emails from the past 7 days:
   ```
   gmail_search_messages with queries like:
   - "application received" OR "application confirmed" OR "thank you for applying"
   - "we received your application" OR "application submitted"
   - "your application for" OR "successfully applied"
   ```
2. Parse each confirmation for: company name, role title, date applied
3. Cross-reference against previous tracker entries to avoid double-counting
4. Present a weekly summary:
   ```
   ## Application Tracker -- Week of [date]
   **Total this week**: [N] / 10-20 goal
   **Status**: [On track / Behind / Ahead]

   | # | Company | Role | Date Applied | Source |
   |---|---------|------|-------------|--------|
   | 1 | [Co]    | [Role] | [Date]    | [Email subject] |
   ...

   **Pace check**: [If behind, calculate how many per remaining days to hit 10]
   ```
5. Append the summary to today's daily note under a `## Job Search` section
6. Append the same summary to the job hub note (`Projects/Get new job/Get new job.md`) under `## Job Search Log` as a dated `Applications` entry
7. If behind pace (fewer than ~1.5/day average to hit 10), flag it proactively

### 5. Full Pipeline: `/job-search apply [URL or pasted posting]`
Runs modes 1→2→3 in sequence:
1. Audit the posting for fit
2. If fit is "Strong" or "Moderate," automatically research the company
3. Generate a tailored cover letter
4. Surface network connections at the company only if Alex asks for contacts (see "Contact Research")
5. Create a Things 3 task: "Apply to [Role] at [Company]" with the cover letter and research in the notes field. If routing to a project (e.g., "Job hunting"), verify the project has an Obsidian backlink in its notes field (`obsidian://open?vault=Exobrain&file=Projects/...`). If missing, add it via `update_project`.

## Per-Listing Notes & Bases Tracker (canonical)

**Folder**: `/Users/alexhedtke/Exobrain/Projects/Get new job/Job Listings/`
**Bases file**: `/Users/alexhedtke/Exobrain/Projects/Get new job/Job Listings.base`

Every researched, audited, or scanned job listing **MUST get a dedicated note** in the Job Listings folder. The `.base` file aggregates them into a checkable tracker. This is the canonical surface -- not the hub-note tables, which are dated snapshots that drift.

### When to create or update a listing note

- `/job-search audit`: create a note for every audited posting (any verdict -- Strong, Moderate, Weak, or Skip; status reflects the verdict)
- `/job-search scan`: create a note for every reported role (skip the dead/aggregator section)
- **Any discovery scan (daily or full): record near-misses too, in the ledger, not as notes** (ADDED 2026-08-10; ledger since 2026-10-28). **The trigger is "consumed a full JD read," not which gate killed it**: any role that cost a full JD read and then died on ANY gate is written as a note with `status: skipped`, `declined: true`, and a `## Why skipped` section stating the exact failed bar (quote the JD line), then retired. `fit-gate.py --enforce` retires the notes it declines on its own; for a gate 1-3 death found before the scorecard, write the note and run `python3 job-search/listings.py tidy`. **Alex 2026-10-28: near-miss, skipped and unverified listings keep no note.** A retired note's full text goes into `job-search/state/near-miss-ledger.jsonl`, and `dedup-lookup.py`, `ats-watchlist.py`, `workday.py` and `runlog.py yield` read the ledger, so dedup works as before: `dedup-lookup.py` prints a retired row as `status=skipped (retired)`. `python3 job-search/listings.py restore "<Company> - <Role>"` rebuilds a note when Alex overrules a decline. Purpose: tomorrow's scan dedups against it instead of re-reading the same JD. (The first version only covered gate-3/4 deaths; the 2026-08-10 scan then paid full reads on two gate-1 fails, Axos and Centric, that would have come straight back through the alert emails.) Roles killed on the title pre-filter or before a JD read do NOT get notes -- only ones that consumed real evaluation.
- **Contradictory-requirements rule** (ADDED 2026-08-10, the Terumo pattern): when poster-side screening filters contradict the JD body's own stated requirements (e.g. LinkedIn screener demands 6+ years while the JD's Education and Experience section says 2-6), that is a **surface-with-flag, Alex's call** -- not a silent DQ. Create the note as `status: candidate` with the contradiction spelled out under `## Gaps`, and flag it in the scan report.
- `/job-search apply`: create a note as part of the pipeline; set `applied: true` + `application_date` when Alex confirms submission
- `/job-search research`: update the contact, posted date, verification status on the existing note (or create one if research preceded an audit)
- Alex says "I applied to X": set `applied: true`, `application_date: <today>`, `status: applied`

### Note location and naming

- Base folder: `Projects/Get new job/Job Listings/`
- **Every listing lives in its own folder** `Job Listings/<Company> - <Role>/<Company> - <Role>.md` (Alex 2026-10-28). Write a new note straight into its folder. No `.md` sits loose in the Job Listings root. If a company has multiple roles, each gets its own folder. Strip illegal filename characters.
- **Near-miss, skipped and unverified listings keep no note** (Alex 2026-10-28). They go into the near-miss ledger (see "When to create or update a listing note"). `python3 job-search/listings.py tidy` retires them and folds any loose note into a folder; the daily scan wrapper runs it after every scan as a backstop, skipping notes touched in the last 30 minutes. A near-miss folder that holds an artifact (resume, cover letter, prep) is kept, because Alex worked on it.
- **Active listing (we built ANY artifact for it, or applied)** -- folder convention (Alex 2026-06-24, broadened 2026-07-15): the moment we create *any* artifact for a listing -- tailored resume, cover letter, **interview prep doc**, company/interviewer **research**, notes, anything -- promote it to its own dedicated folder `Job Listings/<Company> - <Role>/` and put **everything** for that role inside: the note `<Company> - <Role>.md` PLUS every artifact (resume + cover letter PDFs, interview prep `.md`s, research `.md`s). Do NOT scatter interview prep or research loose in `Projects/Get new job/` or the Job Listings root. When promoting an existing flat note, move the `.md` into the new same-named folder. This keeps everything for one application in one place. (One folder per role.)
- The Bases tracker is unaffected by the flat-vs-folder split: its filter `file.inFolder("Projects/Get new job/Job Listings")` is **recursive** (matches subfolders), and the `file.ext == "md"` + `type == "job-listing"` clauses exclude the PDFs, so artifacts never pollute the table and foldered notes still aggregate. Wikilinks resolve by basename, so `[[<Company> - <Role>]]` keeps working after a note moves into its folder.

### Frontmatter schema (REQUIRED)

```yaml
---
type: job-listing
company: <string>
role: <string>
status: candidate          # candidate | applied | interviewing | rejected | offer | withdrawn | closed | skipped
applied: false             # boolean -- used as the .base checkbox
comp_min: 65000            # USD/yr; null if unlisted
comp_max: 80000            # USD/yr; null if unlisted
comp_listed: true
comp_inference:            # only when comp_listed is false: the specific evidence that the band reaches the floor; without it, fit-gate.py declines (NOCOMP)
remote: true
location: "Remote US"
location_evidence: remote-ats  # remote-jd | remote-ats | kc-local | warm-exception | fellowship | label | relocation (see "Gate 1: Location Evidence")
role_type: standard        # standard | fellowship -- fellowship triggers the modified gate set
term_months:               # fellowship only: program length in months; null for standard roles
relocation: false          # true if the seat requires moving; selects the higher relocation floor in the fellowship lane
apply_url: "https://..."
contact: "[Name], Sr Technical Recruiter"
contact_url: "https://linkedin.com/in/..."
verified: true             # boolean -- survived 2-signal verification
verification_signals: "Live on Rippling ATS; LinkedIn job ID 43xx; application form active"
date_added: 2026-05-08     # date this note first entered the tracker; stamp <today> at creation, NEVER edit after
posted: 2026-05-08         # the employer's posting date (Workday `startDate`, `datePosted`, the date on the page); blank when the posting shows none, never the scan date. The discovery-delay table in `runlog.py yield` is `date_added` minus this
application_date:          # date Alex submitted; null until applied
rejection_date:            # date a rejection was received; null otherwise
invite_date:               # date the employer or its recruiter first asked for a next step: a screen call, an interview, a recorded video, an assessment or a work test. Write once. It stays when Alex declines or the interview never occurs
last_research: 2026-05-08
jd_snapshot: "<Company> - <Role> - posting 2026-05-08.png"  # written by jd-snapshot.py
jd_snapshot_date: "2026-05-08"
jd_snapshot_comp: "seen"  # seen | not-found | unlisted
law_firm: false            # true when the employer is a law firm, from ANY lane; feeds the employer-type funnel in `runlog.py yield`
interviewed: false         # true after a screen or interview took place: a call, a meeting, or a recorded video that Alex sent in (also when the employer calls that video a work sample). A confirmed slot whose time is past counts as held, unless a cancellation, a new time or a no-show is on record. A missing debrief or outcome is no evidence against it. An invitation, a slot in the future or a written work test does not set it. Keep it after a rejection
original_listing:          # intermediary reposts only: the employer's own ATS URL (see "Intermediary Reposts")
source: rippling-ats       # short tag for the board or ATS that holds the posting: greenhouse, lever, ashby, workday, icims, rippling, linkedin, indeed, etc.
lane: ats-watchlist        # the discovery lane that showed the posting first, by its run-record name (the name after `runlog.py wrap`: dice, nicheboards, moreboards, ats-watchlist, workday, workday-wide, aggregator, freehire, lawfirms, usajobs, talify, kcmo, jobspy, indeed, hiringcafe), or gmail-alert, linkedin, xray, 80000hours, warm-watch for a lane with no script, or manual when Alex supplied the posting. Several lanes feed one ATS, so `source` cannot show which lane earns its JD reads; the lane funnel in `runlog.py yield` reads this field (added 2026-12-30)
---
```

Truthful nulls: omit `comp_min` / `comp_max` if unlisted (set `comp_listed: false`); leave `application_date` blank until Alex submits. For fellowships, record `comp_min` / `comp_max` as the **annualized** figures (show the arithmetic in `verification_signals`) so the Bases comp sort stays comparable across lanes.

**Always stamp `date_added: <today>` when creating a new listing note** (whether from a scan, an apply, or an "I applied to X" mention). It records when the listing entered the tracker and is write-once: never change it on later edits or when a flat note is promoted to its own folder. (Historical notes were backfilled from earliest known engagement date since the vault has no git history.)

### Note body (concise, Alex-readable)

```markdown
# <Company> -- <Role>

**Apply**: [<URL>](<URL>)

## Snapshot
- **Comp**: <range or "unlisted">
- **Location**: <details, remote/hybrid posture>
- **Status**: <verified-open / possibly stale / etc.>
- **Verified via**: <signals>

## Why this fits
- <2-4 bullets mapping JD requirements to Alex's experience>

## Gaps
- <2-3 bullets -- concede honestly, note learnable vs hard blocker>

## Highest-impact contact
**<Name>**, <Title> -- [<LinkedIn>](<URL>)
<1-2 sentence outreach angle>

## ATS keywords
<comma-separated list of the top JD keywords this role hits, ordered by scorecard weight -- knockout attributes first, then nice-to-haves. Mark unmet knockouts with (UNMET).>

## Notes
<freeform -- interview prep, follow-up reminders, cold-outreach status, etc.>

> [!info]- Raw JD (archived verbatim)
> <source URL + archive date>
>
> <the FULL job description text, copied verbatim, every line prefixed with `> `>
```

**Always archive the full raw JD inline.** Postings get pulled, ATS pages 404, and recruiter screens happen weeks after the listing disappears (`<Employer D>`, 2026-06-02: original Rippling page was down by interview day; had to recover the JD from a Built In mirror). At create/audit time, copy the complete posting text verbatim into a **collapsible callout** (`> [!info]- Raw JD (archived verbatim)`) at the bottom of the listing note -- intro/about, all responsibilities, required + preferred qualifications, comp, benefits. The `-` after the callout type makes it collapsed by default so it doesn't clutter the note. Do not summarize or trim; the "Why this fits" / "Gaps" bullets are the summary, this callout is the source of truth. Lead the callout with the source URL and archive date. Keep it **inline in the listing note** -- do not split it into a sibling file.

### Listing snapshot (last step for every qualifying JD)

Added 2026-10-22 (Alex standing instruction). The raw JD callout is text only. A full-page image of the posting is the record of the pay range as the employer showed it, which matters weeks later in a salary conversation, after the posting has changed or gone. Some ATS pages also print the band outside the JD body, where the text copy misses it.

**The last step after a note passes all four gates** (fit-gate PASS or OVERRIDE) is:

```bash
python3 "Exobrain harness/job-search/jd-snapshot.py" --note "<listing note path>"
```

- The script loads the posting (`original_listing`, else `listing_url`, else `apply_url`, or `--url`) in headless Chrome, opens "show more" expanders, and saves one full-page PNG.
- A flat note moves into its own folder `Job Listings/<Company> - <Role>/`, and the PNG goes into that folder as an artifact. Wikilinks resolve by basename, so no link breaks.
- The note gets `jd_snapshot*` frontmatter and a collapsed callout under `## Listing snapshots`. A repost run adds a second dated image and keeps the first.
- **The comp check is the positive control.** The script looks for `comp_min` or `comp_max` in the page text and prints `seen` with the matching line. `not-found` (exit 1) means the image does not show the band. Find the page that does (the employer ATS, not a mirror) and run again with `--url`. If no page shows it, record that on the note.
- **Exit 2 with `CLOSED`** means the page says the posting is closed or not found. The note does not move. Treat the role as closed, per the verification rules. Exception: for a role Alex has applied to, a closed page that still shows the band is saved, because it is still the pay record.
- Apply URLs that open an application form, not the posting, give a poor image. Put the posting URL in `listing_url`. Some employer Greenhouse boards show only the form and keep the JD in the API (measured 2026-10-22). Then use a mirror that shows the band, such as the LinkedIn posting or the intermediary's own posting, with `--url`.
- When the posting is gone, try the LinkedIn mirror before giving up. LinkedIn keeps closed postings visible with the pay line for some weeks. The Wayback Machine held none of the four dead postings in the 2026-10-22 backfill.

### Bases file conventions

The `.base` lives at `Projects/Get new job/Job Listings.base` (sibling of the folder, not inside). It must filter on `file.inFolder("Projects/Get new job/Job Listings")` and `type == "job-listing"`. Standard views to include:

- **Active**: `applied == false AND declined != true AND status not in (closed, withdrawn, rejected, skipped)`, sorted by comp DESC
- **Applied**: `applied == true`, sorted by `application_date` DESC
- **All**: ungrouped, all listings, sorted by file.name ASC

**Nearby Listings (added 2026-12-03).** Alex asked for some on-site postings near home with all gates set aside. Their notes live in `Projects/Get new job/Nearby Listings/<Company> - <Role>/`, with their own `Nearby Listings.base`. The notes use the same schema, plus `fit_override` (Alex's instruction, with its date), `lane: nearby-onsite`, `legitimacy`, `distance_mi`, `nearby_fit`, and `address` with `address_source`. Alex wants the work-site street address on each note (2026-12-03). Get it from the posting or from the employer's own page, and record which one in `address_source`. Indeed's location is not sufficient: it put the MCC posting at the district office on Broadway, but the work site is the Maple Woods campus. `fit-gate.py`, the tracker and the reconcile watcher do not read this folder. `dedup-lookup.py` reads it, so a scan does not write a second note for the same posting in Job Listings. When Alex applies to one of these, set `applied`, `status` and `application_date` on the note by hand.

The `applied` boolean is the inline checkbox in the Bases table view -- flipping it updates the note's `applied` frontmatter property in place. Obsidian Bases is a view layer with no property-trigger automation, so flipping the checkbox does NOT directly cascade to other fields. The cascade is handled by a launchd file watcher in the Exobrain harness:

- **Watcher**: `com.exobrain.job-listings-sync` (plist at `~/Library/LaunchAgents/`)
- **Script**: `Exobrain harness/job-listings-sync/reconcile.py`
- **Trigger**: file changes in `Projects/Get new job/Job Listings/` + 5-minute periodic safety net
- **Logic**:
  - `applied=true` AND `status=candidate` (the "checkbox just flipped" case) → set `status=applied` and stamp `application_date=<today>` if empty
  - `status=rejected` AND no `rejection_date` → stamp `rejection_date=<today>`
  - `status=interviewing` or `offer` AND no `invite_date` → stamp `invite_date=<today>` (it never sets `interviewed`)
  - All other states are left alone (avoids back-stamping migrated records or interviewing-stage roles with today's date)

When Alex says "I applied to X" in conversation, Claude can update the frontmatter directly with the same logic. The watcher will then no-op since the state is already correct (the script is idempotent).

For interviewing/offer/withdrawn transitions, Alex updates `status` manually -- the watcher does not infer those state changes.

## Job Hub Note -- "Get new job"

**Path**: `/Users/alexhedtke/Exobrain/Projects/Get new job/Get new job.md`

This note is the one-stop dashboard for all job hunting activity. **Every job-search action must append a log entry to this note** (after the existing Things 3 data / Notes section). Don't touch the existing task sections -- only append below them.

**Relationship to per-listing notes**: the hub note holds dated narrative log entries (research dives, cover letter text, networking touches). The Job Listings folder + `.base` file holds the live, queryable, checkable tracker. Both are canonical for different purposes -- keep them in sync but don't duplicate. Hub-note tables are snapshots; the `.base` is the live source.

### What to log (append under a `## Job Search Log` section, most recent first):

- **Application tracker** (`/job-search status`): Append the weekly summary table with counts and pace check
- **Audits** (`/job-search audit`): Append a compact entry -- role, company, fit score, verdict, link to posting
- **Cover letters** (`/job-search cover-letter`): Append the full cover letter text under a dated sub-heading with the role/company
- **Company research** (`/job-search research`): Append key findings -- company overview, culture signals, network angles, interview intel
- **Full pipeline** (`/job-search apply`): Append the complete pipeline output (audit + research + cover letter) as one dated entry
- **Upskilling milestones**: When cert study sessions are completed, exams passed, or training attended, log it (e.g., "Completed AZ-900 Virtual Training Day Part 2")
- **Interview activity**: Any interview scheduling, prep, or outcomes
- **Networking for job search**: Cold outreach sent, warm intros made, informational interviews conducted

### Log entry format:
```markdown
### [YYYY-MM-DD] [Type]: [Brief description]
[Content -- tables, summaries, cover letters, etc.]
```

Types: `Applications`, `Audit`, `Cover Letter`, `Research`, `Pipeline`, `Upskilling`, `Interview`, `Networking`

## Integration with Other Skills

- **`/daily-briefing`**: Include application count for the current week and pace check. Log daily app count to the job hub note.
- **`/weekly-review`**: Full application tracker summary, trends, and suggestions for next week's targets. Append the weekly job search summary to the job hub note.
- **`/crm`**: Cross-reference company employees with Alex's network for warm intros. For Strong Fit roles (especially high comp + remote), auto-create `/crm potential` tasks for cold outreach to relevant people at the company
- **`/linkedin`**: Canonical reference for the LinkedIn MCP. READ-ONLY -- discovery and lookup only, never send messages or connection requests. Used as one source of job listings (`search_jobs`, `get_job_details`) and for hiring-contact identification (`get_company_employees`)
- Ad-hoc questions like "how's my job search going?" can be answered via tracker mode
- **`/verify`**: Background fact-check on company research claims
- **`/de-ai`**: Applied to all cover letter output to ensure human voice
- **`/evening-winddown`**: Include daily application count in the recap

## Daily Briefing

When called as part of the daily briefing (every day, weekends included):

**Take today's keywords from the rotation** (added 2026-10-13). Run `python3 "Exobrain harness/job-search/angles.py" next` first. It picks 3 titles and 2 duty phrases from `job-search/angles.json`, least recently used first, so a title runs every 5 days and a phrase every 6, and prints the exact command for each keyword lane. Use those arguments as printed. A second call on the same day reprints the same set. `angles.py status` shows when each angle last ran. To add or retire an angle, edit `angles.json`. Before this, the scan model chose its own keywords each morning: on 10/13 Indeed ran one angle, and GRC, IT auditor and help-desk titles did not appear in two days of runs.

**Run the scripted lanes inline.** Chain the lane commands in one Bash call (in the background if they are slow). Do not write a runner script and do not `chmod +x` anything: the scan runs unattended, and the guard hook blocks any command that makes a file executable (2026-10-12, a `/tmp` runner script was blocked and caused a security banner).

**Save API responses to a file, then parse the file.** Use `curl ... -o /tmp/js<MMDD>/x.json`, then `python3 -I` on that file. Do not pipe `curl` into `python3 -c`, and never call `subprocess` or a shell from a script that reads API data: the guard hook blocks network output piped into a script that can execute commands (2026-10-21, an 80,000 Hours query put each `company_name` from Algolia into a `bash -c` string, and the block caused a security banner). For the tracker check, glob the Job Listings folder in Python.

1. **Tracker maintenance**: The canonical tracker is the `Job Listings` Bases file at `/Users/alexhedtke/Exobrain/Projects/Get new job/Job Listings.base` plus the per-listing notes in `Projects/Get new job/Job Listings/`. Search Gmail for new application confirmations and rejection emails since the last entry. For each new confirmation: if a listing note already exists for that company+role, set `applied: true`, `status: applied`, and `application_date: <today>`. If no note exists, create one per the schema in the "Per-Listing Notes & Bases Tracker" section above. For rejections: set `status: rejected` and `rejection_date: <date>`. For an invitation to a next step (a screen call, an interview, a recorded video, an assessment or a work test): set `invite_date` to the date of that e-mail if the field is empty, and set `status: interviewing`. Do not set `interviewed` from an invitation. Then find the interviews that took place. Read the calendar entries of the last 7 days, so that a day with no briefing loses no interview. For each entry that matches a listing note and whose end time is past, set `interviewed: true`. A confirmed slot whose time is past counts as held. Only a cancellation, a new time or a no-show on record keeps the field `false`, so read the e-mail thread and the texts of that day for one before the write. Do not wait for a debrief, an outcome or a thank-you e-mail (2026-12-30: an audit asked for a debrief record and marked a held interview as not held). When the calendar is the only source, set `true` and say so in the hub entry. A slot in the future, an invitation that expired and a video that was not recorded leave it `false`. Before 2026-12-30 this step read only yesterday's entries and had no rule for a slot whose time was past. `runlog.py yield` reads both fields: `invite_date` shows that the application passed the resume filter, and `interviewed` shows that a conversation occurred.

2. **Google/WebSearch discovery scan** (added 2026-05-19; NARROWED 2026-08-14 -- the niche boards moved to their direct data paths in `nicheboards.py`, so never X-ray Himalayas/BuiltIn/WWR/Remotive anymore):
   - Rotate 1-2 Google X-ray searches per day across the ATS boards only. Suggested rotation (alternate which to skip):
     - WebSearch with `allowed_domains: ["boards.greenhouse.io", "job-boards.greenhouse.io"]` and query `"<responsibility phrase>" remote` -- pick a different responsibility phrase each day (Entra ID, phishing remediation, access provisioning, M365 admin, compromised account, Intune endpoint, etc.)
     - WebSearch with `allowed_domains: ["jobs.lever.co"]` and the same query shape
     - **Never put the domain in the query as `site:`** -- see Source #3 for why (the engine drops the operator under load and returns other domains with no error). Ashby and Workable X-rays stay retired; hiring.cafe covers those inventories.
   - The X-ray's remaining job is discovering employers NOT yet in the tracker; once a company gets a listing note, `ats-watchlist.py` polls its whole board daily and the X-ray adds nothing for it.
   - Vary which responsibility phrase you search each day (see "Responsibility-keyword search" in Sources section). Rotating across days makes the activity pattern look like a human exploring rather than a script.
   - For each promising search result: open with `/defuddle` or WebFetch to read the JD directly (no need for separate "verify the title" step -- the page IS the JD).
   - **Staleness check**: Google's index lags real-time. Lever (`jobs.lever.co/*`) silently returns 404 when a listing is removed. If `defuddle` returns empty content or `WebFetch` returns 403, fall back to `curl -sL -A "<browser UA>"` to confirm -- many JS-rendered pages need a real UA, but a 404 page means the listing is dead. Discard 404s.
   - **Cloudflare-protected aggregators**: RemoteRocketship and a few others 1010-block curl with a Cloudflare challenge. Those are not blockers for Alex (he can open them in a browser), so still surface the URL -- just note "verification incomplete, Alex must spot-check JD" in the listing note.
   - Apply the 4-gate hard requirements (remote / FT permanent / comp band reaching the floor per the band rule (value lives in the gitignored Claude Reference.md) or strong inference / gate-4 fit scorecard). **Exception**: if the hit is a paid AI safety fellowship, switch to the fellowship gate variant instead of DQ'ing it -- see "AI Safety Fellowship Lane".
   - Dedupe against `Projects/Get new job/Job Listings/` folder.
   - Create per-listing notes for survivors with `source: greenhouse` / `source: lever` / `source: company-portal` / etc. as appropriate. Every survivor that passes the gates ends with `jd-snapshot.py` (see "Listing snapshot"); this applies to every lane.

2b. **Dice / Indeed / Hiring.cafe scan** (ADDED 2026-07-22 -- see Source #8 above for URLs, query syntax, and per-board gotchas):
   - Hit all three each pass. Rotate the keyword angle day-to-day like the other lanes (title + responsibility phrases).
   - **Dice**: `python3 "Exobrain harness/job-search/dice.py" "<angle1>" "<angle2>" --days 7` (see Source #8). The script does the full-time/remote/contract gating; read survivors and in-lane LEADS.
   - **Indeed**: `python3 "Exobrain harness/job-search/indeed.py" "<angle1>" "<angle2>" "<angle3>" --days 7` (see Source #8). Page 1 per query only, so run 3+ angles. Verify on the employer's own ATS/careers page; mark "verification incomplete" if only the Indeed mirror exists.
   - **Hiring.cafe**: use its structured filters (Remote + US + min salary at the comp floor + full-time + recent); follow through to the primary posting and verify there.
   - Same 4-gate filter + dedup against the Job Listings folder. Create per-listing notes for survivors with `source: dice` / `source: indeed` / `source: hiringcafe` (or the underlying employer-ATS tag if the aggregator resolves to one).

2b2. **Niche boards + ATS watchlist + USAJOBS scripted lanes** (ADDED 2026-08-14 -- see Sources #10-12 for the per-board gotchas):
   - `python3 "Exobrain harness/job-search/nicheboards.py" "<angle1>" "<angle2>" "<angle3>" --days 7` -- rotate angles like the other lanes (Source #10). Survivors: verify on the employer ATS, then the normal note pipeline. Leads (comp unlisted): spend a JD read only when the title is squarely in-lane; the unlisted-comp DQ still applies after the read.
   - `python3 "Exobrain harness/job-search/ats-watchlist.py"` -- new postings since yesterday's snapshot across every tracked employer's Greenhouse/Lever/Ashby board. Each new posting: JD read, 4 gates, status-aware dedup, note. Report polled/failed/baselined counts honestly in the hub log.
   - `python3 "Exobrain harness/job-search/usajobs.py" "IT specialist" "security analyst" --days 7` -- skips itself with instructions if the API key is absent; log the lane as skipped-with-reason in that case.
   - `python3 "Exobrain harness/job-search/talify.py" --days 3` (see Source #14) -- Missouri state board, remote + KC-local passes. Survivors/leads get the normal JD read + note pipeline with `source: talify`; a dry day is the documented expectation, not a failed lane.
   - `python3 "Exobrain harness/job-search/kcmo.py"` (see Source #15) -- City of Kansas City, MO board. Survivors/leads get the JD read + note pipeline with `source: kcmo`; report any WATCH row in the hub log by name.
   - `python3 "Exobrain harness/job-search/moreboards.py" "<angle1>" "<angle2>" "<angle3>" --days 7` (see Source #16) -- the JSON/RSS boards in one run; only postings not shown before.
   - `python3 "Exobrain harness/job-search/aggregator.py" --days 3` (see Source #17) -- ATS-wide dataset; every row is a lead, the posting decides comp.
   - `python3 "Exobrain harness/job-search/lawfirms.py"` (see Source #19) -- law-firm boards. Treat its survivors and leads first, because law-firm IT is Alex's strongest lane. Notes use `source: lawfirm` (or the ATS tag) and `law_firm: true`.
   - `python3 "Exobrain harness/job-search/jobspy_lane.py" "<angle1>" "<angle2>" "<angle3>" --days 7` (see Source #18) -- Glassdoor and ZipRecruiter.
   - `python3 "Exobrain harness/job-search/workday_wide.py" show` (see Source #13a) -- the queued rows of the wide Workday poll, at most 6. Normal JD read and note pipeline with `source: workday` and `lane: workday-wide`; every `~` line goes into the hub log.
   - `python3 "Exobrain harness/job-search/workday.py"` (see Source #13) -- new postings across every pinned + auto-discovered Workday tenant. Survivors come pre-gated on all four gates with `canApply` verified and the JD already fetched, so they go straight to status-aware dedup and a note; LEADS have no comp in the JD and need the usual judgment call. Report polled/failed/baselined counts honestly. To pin a new board Alex hands over, `--add "<board URL with its filters>"` and read back the resolved facet labels before trusting it.

2c. **AI safety fellowship scan** (ADDED 2026-07-25 -- see Source #9 and "AI Safety Fellowship Lane" for the gate variant):
   - One 80k Algolia call on `facetFilters: [["tags_role_type:Fellowship"]]` with **no** location filter, plus a pass over AISafety.com/jobs (including its "Events & training" section).
   - **Hit all six hardcoded program sources every pass** (GovAI, IAPS, Horizon, Talos, the Airtable policy-fellowship base, RAND CAST -- table in Source #9). Rotate 2-3 of the secondary program pages on top of that; don't run all of them daily.
   - Apply the **fellowship gates**, not the standard four: any location; fixed-term OK; annualized comp at or above the standard floor if remote, at or above the relocation floor if it requires moving (both in the gitignored Claude Reference.md); eligibility-based fit. Annualize the stipend before scoring and record the arithmetic.
   - Dedup against the Job Listings folder and `Archive/` like any other lane. Create per-listing notes for survivors with `role_type: fellowship`, `term_months`, `relocation`, and `source: 80000hours` / `aisafety-com` / `program-page`.
   - **Deadlines matter more here than in the open market.** Fellowships run on cohort cycles with hard application windows, so capture `closes_at` (80k returns it) or the program page's stated deadline in the note and flag anything closing inside 14 days to Alex the same morning.

3. **LinkedIn discovery scan** (verified workflow -- never skip the JD read or the comp DQ check):
   - Read `/linkedin` first for read-only rules, pacing, and the `references[]` mapping gotcha.
   - Run 3-4 `mcp__linkedin__search_jobs` calls across rotating angles to vary the daily activity pattern. Suggested rotation (pick 3-4 each day, alternate which to skip):
     - `IT analyst` / `IT operations`
     - `identity access management` / `IAM analyst`
     - `security analyst` / `cybersecurity analyst`
     - `GRC compliance analyst` / `information security GRC`
     - `IT auditor` / `compliance auditor`
     - **`Cybersecurity Analyst I` / `Security Analyst I` / `Associate Cybersecurity Analyst` / `Junior Security Analyst`** (Alex standing instruction 2026-07-25 -- explicitly include the numbered/entry-level variants). These are his target band and the plain-keyword searches miss them: "cybersecurity analyst" alone ranks Senior/Principal/Engineer titles above the `I` roles, so the entry tier never surfaces. Pair with `experience_level=entry,associate`. Note this cuts the other way from the title pre-filter: **`I` and `Associate` titles are KEEPS, not drops** -- only `II` needs the JD experience-cap check.
   - Filters: `work_type=remote`, `job_type=full_time`, `date_posted=past_week`, `sort_by=date` (each angle runs every 5 days, so a 24-hour window missed most postings; dedup removes the repeats).
   - **Use ONLY job_id→title mappings from each response's `references[]` block.** Discard any job_ids from `job_ids[]` not present in `references[]` -- positional alignment is unreliable. (See [[feedback-linkedin-search-job-id-mapping]].)
   - **Title pre-filter** (before any JD read -- saves MCP budget on guaranteed-decline candidates per [[feedback-entry-level-target]]):
     - Drop titles containing: Senior, Sr., Sr, Lead, Principal, Staff, Manager, Director, Head of, Architect, Engineer III/IV/V
     - Drop obvious specialist mismatches: Epic, Cerner, Workday HRIS, Oracle ERP, SAP, Salesforce admin, Dynamics 365, Mainframe, Geospatial/GIS, AI/ML Engineer, EE/ME engineering, sourcing/procurement (Ariba/Coupa/Jaggaer), Tier I (too junior in tools Alex doesn't have)
     - Drop obvious sales/CSM: Account Executive, Customer Success, Solutions Engineer (pre-sales), Sales Engineer, Sales Development Rep
     - Keep: plain Analyst/Administrator/Specialist, Junior/Associate, "I"/"II" (with JD-verify experience cap, see below)
     - For "II" titles: if JD requires ≥6 years specialty tenure, treat as stretch and skip.
   - Dedupe candidates against the existing `Projects/Get new job/Job Listings/` folder (filename `<Company> - <Role>.md`) -- **status-aware, NOT blanket-skip. See "Re-Apply on Repost" below.**
   - For each fresh candidate from references[]:
     a. Call `mcp__linkedin__get_job_details` -- **read the actual JD before any fit label**. No title-only audits.
     b. Apply the 4-gate hard requirements (`feedback-job-hard-requirements`) -- or, if the posting is a paid AI safety fellowship, the fellowship variant in "AI Safety Fellowship Lane":
        - Fully remote (JD says remote, not just LinkedIn label -- Cyderes 2026-05-19 and RGA 2026-09-24 were hybrid despite "Remote" labels). Record the source in `location_evidence`; `fit-gate.py` declines a note without it
        - Full-time permanent (not contract, contract-to-hire, 1099, temp)
        - **Comp band reaches the floor** (band rule, Alex 2026-08-10: a listed range passes if the floor falls anywhere within it -- DQ only when the band's top is below the floor; a bottom under the floor is a pass-with-flag. The floor's value lives in the gitignored Claude Reference.md), OR brief market-data check (Glassdoor/Salary.com/ZipRecruiter median for that title) shows strong evidence the role's band reaches the floor -- *if unlisted and you can't reach high confidence in <2 min of research, DQ*
        - Strong fit: write the `## Fit scorecard` table and let `fit-gate.py --enforce` decide (see "Gate 4: Fit Scorecard"). No unmet knockout, and a score of at least 0.65 at the verb level the JD asks for.
     c. Create a per-listing note **only** if all 4 gates pass, with the scorecard in it. A role that fails only gate 4 becomes a near-miss (the script declines it and retires the note to the ledger). Use the schema in "Per-Listing Notes & Bases Tracker" above. Set `verified: true` and record the comp-evidence inference (if applicable) in `verification_signals`. Then, as the last step, run `jd-snapshot.py` on it (see "Listing snapshot").
   - Pacing: no numerical cap, but follow `/linkedin` qualitative rules -- batch JD reads in small groups (2-4 per turn) with reasoning between, vary keyword angles day-to-day, no tight loops. The natural ceiling is "I've exhausted reasonable search angles," not an arbitrary count.
   - Target volume: 2-5 new verified candidates per day → hits the 10-20 weekly app goal.

4. **No contact research in the scan** (Alex 2026-11-23). Do not look up recruiters, hiring managers or teammates, and do not create outreach tasks. Contact Research runs only when Alex asks for it on a given role (see "Contact Research"). Leave `contact` / `contact_url` empty on new notes unless the posting itself names a person.

5. **Weekly pace check**: Count apps submitted since the most recent Sunday (today, if today is Sunday) vs 10-20 goal. If behind mid-week, suggest time blocks from calendar gaps.

6. **Upcoming interviews**: Surface any job-related events from today's calendar.

7. **Return for briefing** (per `feedback-briefing-compact` -- jobs/contacts go to Things 3, not the briefing body):
   - Under `#### New tasks created`: any Things 3 tasks created during this run (cold outreach, advance-to-package, etc.) with `things:///show?id=ID` deep links.
   - Under `#### Flags`: only mention job-search items if exceptional -- behind pace mid-week, interview today, or a stand-out Strong Fit posting that warrants same-day action. The candidate count goes here ("3 new verified candidates added to tracker -- see Bases for triage") not the candidate list itself.
   - Append a `## Job Search Log` entry to the hub note (`Projects/Get new job/Get new job.md`) summarizing: scan counts (titles searched / JD-verified / passed all gates), new candidate names with apply URLs, declined names with one-line reason. Be honest about counts -- don't pad the survivor list.

## Proactive Behaviors

- During `/daily-briefing`, if it's midweek and Alex is behind on applications, flag it with suggested time blocks from calendar gaps
- When processing transcripts that mention job leads, companies, or networking contacts relevant to job search, surface them
- If Alex hasn't submitted any applications in 3+ days, mention it constructively in ad-hoc interactions
- Track which types of roles Alex applies to most -- surface patterns that might help narrow or broaden the search
