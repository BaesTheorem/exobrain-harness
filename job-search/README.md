# job-search automation

Daily unattended discovery scan for the `/job-search` skill.

- **`run-job-scan.sh`** -- launchd wrapper. Runs `claude --print` headless with the daily
  discovery prompt across every lane that works unattended: Gmail job alerts (if the
  claude.ai connector is reachable), `hiringcafe.py` + `indeed.py` + `nicheboards.py` +
  `ats-watchlist.py` + `workday.py` + `usajobs.py` + `talify.py` + `kcmo.py` + `moreboards.py` +
  `aggregator.py` + `jobspy_lane.py` + `lawfirms.py` scripted lanes,
  Greenhouse/Lever X-ray (Ashby/Workable dropped 2026-08-10 -- chronic wrong-domain false
  negatives, and hiring.cafe covers those ATS inventories), 80,000 Hours Algolia, LinkedIn
  (if the MCP is reachable), and the warm-connection + re-apply watchlists. Applies the 4
  hard gates (comp gate = band rule: a listed range passes if the floor falls inside it),
  verifies postings open, dedups STATUS-AWARE against
  `~/Exobrain/Projects/Get new job/Job Listings/` and `Archive/`, writes per-listing notes
  for survivors, records near-misses in the near-miss ledger (so tomorrow does not re-read
  the same JD), appends a hub-note log entry, and fires a `mist-notify` ONLY when new verified
  candidates are added (silent on zero-survivor days). Inline scan (no parallel subagents)
  to keep daily token cost low. 50-min timeout guard per attempt (40 until 2026-10-13), **one automatic retry**
  on failure (added 2026-08-10: half the 7/21-8/10 runs died on "Connection closed
  mid-response" with no retry and no visible trace), and a clickable `mist-notify` failure
  banner pointing at the failed attempt's log.
- **`listings.py`** (added 2026-10-28) -- keeps one folder for each listing and no near-miss
  notes. `tidy` moves each near-miss, skipped or unverified note into
  `state/near-miss-ledger.jsonl` (full note text, gitignored), deletes the note, and folds
  all other loose notes into `Job Listings/<Company> - <Role>/`. A near-miss folder that
  holds an artifact stays. `restore "<name>"` rebuilds a retired note. `dedup-lookup.py`,
  `ats-watchlist.py`, `workday.py` and `runlog.py` read the ledger, and `fit-gate.py --enforce`
  retires the notes it declines. The scan wrapper runs `tidy --min-age 30` after each scan.
- **`jd-snapshot.py`** (added 2026-10-22) -- the last step for every qualifying listing.
  Loads the posting in headless Chrome (patchright under uv, normal UA, no window), opens
  "show more" expanders, and saves a full-page PNG as an artifact in the listing's own folder,
  moving a flat note into `Job Listings/<Company> - <Role>/` first. It records the pay range as
  the employer showed it, for salary talks after the posting changes or goes. The positive
  control is a comp check: the page text must show the note's `comp_min` or `comp_max` (exit 1
  if not). A closed or not-found page exits 2 and leaves the note where it is. A short page
  that reads like a bot wall or a sign-in wall (Akamai "Access Denied", Indeed's sign-in page)
  also exits 2 and saves nothing (added 2026-12-03, after the script saved two of these walls as
  postings). `--dry-run` saves to `tmp/jd-snapshot/` only.
- **`dedup-lookup.py`** reads `Job Listings/`, `Nearby Listings/` and the archive. `Nearby
  Listings/` (added 2026-12-03) holds on-site postings near home. Alex asked for these with the
  gates set aside, so `fit-gate.py` and the tracker do not read that folder.
- **`freehire.py`, `liveness.py`, `runlog.py`, `jobprofile.py`** (added 2026-10-23, shared with the
  public [job-pipeline](https://github.com/BaesTheorem/job-pipeline) package, where they are tested).
  `freehire.py` is a lane over the freehire.me API (iCIMS, UKG, ADP, Paycom and others, with parsed
  required JD lines and ghost-posting flags). `liveness.py` checks that a posting is open through the ATS
  API first (Greenhouse/Lever 404, Ashby board membership, Workday `canApply` or `403 S22`), and
  `--sweep --write` closes dead candidate notes; the first sweep (2026-10-23) closed 45. `runlog.py wrap
  <lane> -- <cmd>` records each lane run in `state/runs.jsonl`; `runlog.py yield` reports yield per lane,
  the funnel from application to invitation to interview, the discovery delay (`date_added` minus
  `posted`) and the recall on postings that `workday_wide.py` sees for the first time. The funnel
  marks a source LOW when the 95% interval of its applications per tracked posting is wholly below
  the rate of all other sources.
  `jobprofile.py` reads the gitignored `profile.yaml` at the harness root (metro, titles, paths); the
  floors still come from `.env`. Keep these four files the same as the package copies.
- **`fit-gate.py`** (added 2026-10-09) -- gate 4 (strong fit) as arithmetic. Each listing
  note carries a `## Fit scorecard` table: one row per JD line, with the level the JD verb
  asks for, Alex's real level from the Capability Boundaries table in the gitignored
  Claude Reference, and Met / Partial / Unmet. The script fails a note when any required
  row is Unmet or when (Met + 0.5 x Partial) / scored rows is under 0.65 (calibrated 2026-10-09 on past applications). `--enforce`
  declines a failed note (`status: skipped`, `declined: true`, a generated
  `## Why skipped`). With no arguments it audits every active candidate and reports
  notes that have no scorecard. It exists because a sysadmin seat passed as a strong fit
  at roughly 50% real overlap: the audit matched topics, not verbs.
- **`nicheboards.py`** (added 2026-08-14) -- niche-board lane through the boards' own data
  paths instead of Google X-ray (whose lagged index + silent wrong-domain results kept the
  lane looking dry). Himalayas is off by default since 2026-12-30, because the yield report
  marks it LOW; `--with-himalayas` runs it. Himalayas public JSON API (search param ignored, `limit` silently
  capped at 20 -- both handled), Remotive API, WeWorkRemotely RSS (no salary in feed, so
  its hits surface as LEADS, never survivors), BuiltIn server-rendered scrape. Applies the
  gates on structured fields; prints survivors / leads / declines. Fetches retry three times
  with backoff (2026-09-07): one stalled read among ten concurrent Himalayas pages used to
  re-raise out of `ex.map` and print DID NOT RUN over 199 good pages. A page that still fails
  after retries is reported as a coverage gap with its offset, and the lane continues. The
  retries then exposed the real cause: Himalayas sits behind Cloudflare rate limiting (~100
  requests in a 10s window returns 429 `Cf-Mitigated: challenge`, no Retry-After, clears in ~25s),
  which ten concurrent pages at ~25 req/s tripped around page 160 on every run. The crawl now
  paces at 5 concurrent pages with a 1s pause per wave (~5 req/s) and waits 30s on a 429; the row
  cap is 6,000 because a normal 3-day window is ~3,900 rows and 4,000 was brushing it.
- **`ats-watchlist.py`** (added 2026-08-14) -- polls the full live posting list of every
  employer that has ever gotten a `type: job-listing` note (tracker + Archive), straight
  from the Greenhouse/Lever/Ashby public APIs, and diffs against the previous snapshot.
  Zero index lag; covers postings that never crosspost. First poll per board is a baseline.
  State (snapshot + employer list) is gitignored under `state/` -- it reveals where Alex
  applies. Pin extra boards in `state/watchlist-extra.json`.
- **`workday_wide.py`** + **`com.exobrain.workday-wide.plist`** (added 2026-12-30) -- the Workday
  boards that no lane picked. `workday.py` reads the boards of employers that the tracker already
  holds. This lane reads a public list of about 6,700 boards (the Workday list of the
  job-board-aggregator project, which cannot read most of them itself from cloud addresses).
  - **`poll`** is the launchd job. Each day it reads one slice, oldest read first, so the list
    turns over in 14 days: two searches per board, a strict title filter, the location test, then
    the detail request and `workday.gate()` for each row that is left. Rows that pass go into a
    queue in `state/workday-wide.json`. One request per second, at most 12 detail requests per
    board per read. A row from an employer on the blocklist (`employer_block.py`) does not go into
    the queue: the test uses the employer name of the detail page, the tenant name and the host.
  - **`show`** is the lane of the daily scan. It sends no request and prints the 6 newest queued
    rows that the tracker does not hold, each with the employer name from the detail page. A row
    leaves when a note or a ledger row exists for it, when its employer goes on the blocklist, or
    after 7 days. Notes from this lane use `source: workday` and `lane: workday-wide`.
  - **`status`** prints the rotation: boards read, boards that Workday does not know, the queue,
    a hold.
  - **Challenge pages.** The poll never works around one. Five in a row, or ten in one run, stop
    the run and start a hold of 3 days, then 6, 12 and 24. `workday.py` and a person's own
    applications use the same address, so this lane is the one that stops.
  - **A board that does not answer.** A board that fails one time (a timeout, a 5xx, data of an
    unknown shape) is read first by the next run. After a second failure in a row, one challenge
    page, or Workday's own 403 answer (a board that is not public: 23 of the 479 boards in the first
    poll), the board
    goes to the back of the rotation. Thus boards that never answer cannot collect at the front and
    stop each run there. A bad answer from one board does not end a run.
  - **A missed run is permitted.** The rotation is by last read date, so a day with no poll makes
    the cycle one day longer and loses no board. The job has six slots each day and goes through
    `bin/net-gate`. The state is saved every 25 boards, so a poll that dies when the laptop sleeps
    loses little, and the next slot reads the rest of the slice. After the slice is complete, the
    later slots exit at once. The lane never reads two slices in one day to catch up.
  - **Recall.** An in-lane posting that is older than 7 days when the lane first sees it was open
    to every keyword lane for that long. The poll writes one line per such posting to
    `state/recall.jsonl`, and `runlog.py yield` prints the share that the tracker already held.
  - The module text has the measurements behind the two searches, the cycle and the title filter.
  - Install: `bin/procname make workday-wide /opt/homebrew/bin/python3` (the plist names that
    interpreter, so Activity Monitor shows the job by name), then copy the plist to
    `~/Library/LaunchAgents/` and bootstrap it as shown below for the scan.
  - Log: `~/Library/Logs/exobrain/workday-wide.log`.
- **`workday.py`** (added 2026-08-26) -- the Workday half of the ATS-direct lane. `ats-watchlist.py`
  covers Greenhouse/Lever/Ashby; a large share of mid-market and enterprise employers host on
  Workday instead, and those postings often never crosspost. Polls each tenant's unauthenticated
  CXS endpoint (`/wday/cxs/<tenant>/<site>/jobs`), diffs against the last snapshot, then fetches
  each in-lane posting's detail page -- which carries the comp band in the JD, the real start
  date, the full JD text for the note's archive callout, and `canApply`/`posted`, the ATS's own
  answer to "still accepting applications" (the apply-flow signal the skill demands, not the
  weaker "listing page renders"). So survivors arrive gated on all four gates and already
  verified. Board list self-builds from `type: job-listing` notes (tracker + `Archive/`), same as
  `ats-watchlist.py`; pin a specific filtered board with
  `--add "<board URL>" --why "..."`. **A board URL's query params are gates 1 and 2 applied
  server-side**, so pinning a hand-filtered board is one command. Facet IDs are opaque per-tenant
  GUIDs and never portable between employers -- `--add` prints each one's resolved human label and
  open count as the positive control. Two gate bugs caught on the first live run and fixed:
  gating remote on the literal word "remote" killed a whole employer's inventory (<Employer A>
  posts remote reqs as "United States Work at Home"), and the location field contradicts the title
  often enough that a hybrid/onsite marker in either field now decides gate 1 (<Employer B> lists
  "Analyst I ... (Hybrid, <City>)" under location "USA - Remote").
  Boards for warm-connection employers are pinned with `--warm`: their rows carry a WARM REFERRAL tag
  in every bucket, and their off-lane titles are listed instead of dropped, since a referral is worth
  more than a title match. It grants no gate exception on its own.
  **Crawl bounds (2026-09-07).** Boards found in the vault carry no facets, so they are polled
  whole, and <Employer C> (total=19016, ~0.75s a page) turned that into a ~950-request crawl that
  hung the lane past the 40-minute scan timeout with zero bytes of output. Boards are
  newest-first on both wd1 and wd5 tenants (verified across pages), so the diff only needs the
  front of the list: `poll()` now caps at `MAX_PAGES`, caps wall clock at `BOARD_DEADLINE`, and on
  an incremental poll of an unfiltered board stops after `KNOWN_STREAK` consecutive full pages of
  req ids the snapshot already holds. Every early exit is printed per board, never silent. Two
  latent bugs fell out of the same probe: `total` was re-read from every page and wd5 tenants
  return `total=0` on every page after the first, which had silently truncated every unfiltered
  board to 40 postings since the lane was built; and a board that failed one run was dropped from
  the snapshot, so its next successful poll became a baseline and lost the postings in between.
  The snapshot is now a merge (union of prev and this run, `last_seen` stamped, aged out after
  `STALE_DAYS`), and a known req id that comes back with a fresh "Posted Today" label after the
  snapshot last saw it at 30+ days is printed as a **REPOST**, the re-apply signal this lane
  exists for. stdout is line-buffered so a killed run leaves evidence.
- **`employer_block.py`** (added 2026-12-30) -- employers to drop from every lane. The list is the gitignored
  `state/employer-blocklist.json` (shape: `state/employer-blocklist.example.json`). `dedup-lookup.py` prints
  `BLOCKED EMPLOYER` for them, and the `moreboards.py` gate, which `jobspy_lane.py` shares, drops their rows.
- **`oraclehcm.py`** (added 2026-12-07, dormant since 2026-12-30: no board pinned) -- the Workday lane's twin for Oracle Recruiting Cloud
  career sites (careers.oracle.com and any `*.fa.*.oraclecloud.com` Candidate Experience site). `--add
  "<careers URL>"` reads the pod host and site number from the page (a vanity domain does not proxy the
  REST API) and keeps the URL's geolocation filter, which the API applies server-side. Each run diffs the
  board against `state/oraclehcm-snapshot.json`, reads each new posting's detail record for the JD and the
  pay range, and gates it (KC metro at the onsite floor, remote at the comp floor). A `--warm` board also
  lists new off-lane titles. Boards: gitignored `state/oraclehcm-boards.json`; shape in
  `state/oraclehcm-boards.example.json`.
- **`talify.py`** (added 2026-08-26) -- Missouri's state talent board at missouri.talify.com
  (the jobs.mo.gov front-end; apply flows route through app.jobs.mo.gov). Rails/Turbo but
  server-rendered: `/jobs.json` returns `{"html": <20 cards>, "next_page": N}` and takes
  Ransack params. Two passes: remote at the standard floor (expected-dry -- the whole board
  held one remote job at build time) and KC-metro local at the onsite floor, which is the
  lane's actual value. The comp threshold normalizes across pay types (hourly/monthly/annual
  encodings of one floor return the identical set), but `compensation_max_gteq` is silently
  ignored -- not Ransack-whitelisted, it returns the unfiltered board, first spotted when a
  Food Service Worker "cleared" a six-figure probe filter -- so the band rule runs client-side: server
  pre-filter at a reduced min, then gate each detail page's band top at the real floor.
  Detail pages are HTML-only (`.json` answers 406). Off-lane KC titles that cleared the comp
  pre-filter are printed for overrule rather than silently dropped.
- **`kcmo.py`** (added 2026-10-06) -- City of Kansas City, MO. The city left NEOGOV
  (`governmentjobs.com/careers/kcmo` shows "No jobs at this time"); its real board is a
  PeopleSoft Candidate Gateway at psweb.kcmo.org. "View All Jobs" is a PeopleSoft postback,
  so the script re-runs itself under `uv` with patchright and drives a headless Chrome,
  then checks the parsed count against the board's own "N jobs found." header. It also reads
  the kcmo.gov executive careers page (behind Cloudflare, same browser). Detail pages give a
  starting pay only, so a start under the onsite floor prints as a lead, not a decline. WATCH
  titles (CISO, information security, cybersecurity, CIO/CTO) always print, whatever the
  seniority or comp. Snapshot in `state/kcmo-snapshot.json`; the first run is a baseline.
- **`angles.py`** + **`angles.json`** (added 2026-10-13) -- the keyword rotation. `next` takes
  the 3 titles and 2 duty phrases used least recently, prints the command line for every
  keyword lane, and records the date in `state/angles-used.json`; a same-day rerun reprints
  the same set. With 14 titles and 12 phrases a title runs
  every 5 days and a phrase every 6. The keyword lanes search `WINDOW` (7) days, which must stay
  longer than that, and every lane gets all three titles.
- **`indeed.py`** (rewritten 2026-10-13) -- real Chrome in new headless mode through patchright.
  Logged-out Indeed shows page 1 only (page 2 and later redirect to the sign-in page), so
  each query loads page 1 sorted by date, with a remote pass and a KC-local pass, and prints
  its row count next to Indeed's own total.
- **`moreboards.py`** (added 2026-10-13) -- twelve boards with public JSON or RSS paths in
  one run: SimplyHired, SmartRecruiters, Workable, ClearanceJobs, Working Nomads, Jobicy,
  RemoteOK, the Jibe careers APIs of Garmin, H&R Block and BJC, HigherEdJobs RSS, and the HN "Who is hiring" thread. One gate for all of them
  (remote US at the comp floor, KC metro at the onsite floor). A seen-file in `state/`
  limits each run to postings it has not shown before. Jooble (`JOOBLE_API_KEY`) and
  Adzuna (`ADZUNA_APP_ID`/`ADZUNA_APP_KEY`) run by default. Adzuna's free plan is 25 calls in
  total; the script counts them in `state/adzuna-quota.json` and archives the source itself
  when they run out.
- **`aggregator.py`** (added 2026-10-13) -- the open job-board-aggregator dataset
  (github.com/Feashliaa/job-board-aggregator, about 1.4M postings from seven ATS platforms,
  rebuilt daily). Streams one gzip chunk at a time and keeps remote-US and KC-metro titles
  first seen in the window. Its salary field is an estimate, so every row is a lead.
  Prints a COVERAGE block per platform, and in-lane titles without a usable location (all iCIMS
  rows, Workday "3 Locations") under LOCATION UNKNOWN.
- **`lawfirms.py`** (added 2026-11-02) -- law-firm careers boards polled directly. Most law
  firms post staff roles on viRecruit (the law-firm ATS), UltiPro, iCIMS, ADP, Paycor, UKG
  Ready, SuccessFactors or Paylocity, which no other lane reads for these firms. viRecruit pages are server-rendered with the full JD inline, one page per
  `FilterREID`; `--discover <tenant>` finds a firm's REIDs. The board list is the gitignored
  `state/lawfirm-boards.json` (schema: `lawfirm-boards.example.json`). `lawfirm.py` holds the
  shared law-firm title pattern that every lane adds to its KEEP filter, and the employer-name
  match behind the `[LAW FIRM]` tag and the employer-type funnel in `runlog.py yield`.
- **`jobspy_lane.py`** (added 2026-10-13) -- Glassdoor and ZipRecruiter through the JobSpy
  library, run under `uv` so nothing is installed. Remote and KC passes. ZipRecruiter
  returned 0 rows on the first run (blocked), and the script says so.
- **`usajobs.py`** (added 2026-08-14) -- official federal API, remote-only public-hiring-path
  search with mechanical comp gating. Needs `USAJOBS_API_KEY` + `USAJOBS_EMAIL` in the
  harness `.env` (free key: https://developer.usajobs.gov/apirequest/); without them it
  prints instructions and exits 0 so the headless scan logs the lane as skipped, not failed.
  `--control ID ...` prints the full record for known postings (the JD-read path; the API
  ignores a `ControlNumber` parameter, so the script matches by keyword and checks the ID).
  Since 2026-12-30 it leaves out a General Schedule posting whose lowest grade is above GS-12
  (`MAX_LOW_GRADE`) and prints the count: of the 92 postings from the lane that had a JD read,
  the 51 that started at GS-13 or higher all failed.
- **`nearby.py`** + **`nearby_report.py`** (added 2026-12-02) -- each posting that has a work
  site in a circle around the home point. The lane keeps each title and each industry. The
  other lanes look for one type of work in the full metro area. This lane gives an answer to
  a different question: which jobs are less than N miles from home. The distance filter of a
  job board measures from a ZIP centroid and gives a sample, so this lane does a full scan.
  It sends one Indeed search for each ZIP at radius 0, through the app GraphQL path that
  JobSpy uses. It does each ZIP one time in full and one time in windows of posting age.
  Craigslist, the open applicant-system dataset and the Workday boards in
  `state/nearby/boards.json` supply the employers that Indeed does not hold. The report
  gives each posting a tier. Tier A is a street address that the Census geocoder measured.
  Tier B is a ZIP or a city that is fully in the circle. Tier C is "likely" (each known
  site of the employer in that city is in the circle). Tiers D, E and F go to a second
  file with the chance that the posting is in the circle. The report removes remote work
  and food and drink work, and it writes each removed row with its cause. The outputs are
  `nearby.csv`, `maybe.csv`, `excluded.csv` and `summary.md` in `state/nearby/<date>/`.
  `nearby.md` is the kept list as tables with a link for each posting.
  The comp floors fill a column and remove no row. Start the lane with
  `python3 nearby.py all --miles 3`. A person keeps two tables, `state/nearby/sites.json`
  and `state/nearby/boards.json` (shapes: `nearby-sites.example.json`,
  `nearby-boards.example.json`). The folder is not in the repo because the distances show
  where the home point is.
- **`nearby_fit.py`** (added 2026-12-03) -- sorts the nearby list by fit. For each posting a
  model fills the same scorecard that `fit-gate.py` checks on a listing note. A card has
  one row for each line that decides who can do the work. Each row has a kind (knockout,
  required, core) and a verdict (Met, Partial, Unmet) against the capability table in the
  reference note. The script takes the weights, the row minimum and the threshold from
  `fit-gate.py` and does the arithmetic itself. Pay and distance do not change the score.
  - **Passes.** The fast pass sends ten postings in one call to a small model and covers
    the full list. A card with less rows than the gate's minimum and a high score goes out
    again (`--redo-thin`). The careful pass (`--careful`) sends one posting in one call to a
    large model. It takes each posting with a fast score of 0.35 or more and each posting
    in or next to the field. It also takes each hard-bar card that fits in its other rows.
    A sort by a score with noise puts the lucky errors at the top, so the report uses the
    careful card there.
  - **Other stages.** `text` gets the description of each posting that came with a title
    only. `live` asks Indeed which postings are open, and a closed posting goes to the end
    of the list. `calibrate` measures the scorer against the postings that have a
    hand-checked gate score. Tune the rubric on the `dev` split only.
  - **Measured 2026-12-03 on the test split.** The fast pass agrees with the hand scores at
    a rank correlation of 0.75 (282 cases, AUC 0.89 for a hand-card pass) and the careful
    pass at 0.84 (80 cases). All 13 test cases in the careful fit band pass the gate by
    hand, and 13 of 23 in the near band do. The two scorers are stricter than the hand cards
    by approximately 0.08. The labeled postings all came from the IT and security lanes, so
    the measures say less about a posting from a different trade.
  - **Outputs.** `nearby-by-fit.csv` and `nearby-by-fit.md` in the run folder. The order is
    the band (fit, near, thin card, low, hard bar, no score, closed), then the score, then
    the distance.
  - **Safety.** Each posting goes to the model in an UNTRUSTED block, and the model has no
    tools. The reference note is read at run time, and the script holds no profile text.
  - **Order of the commands.** `text`, `live`, `score`, `score --redo-thin`,
    `score --careful`, `report`, each with `--run <date>`. A second run of a stage sends
    only what has no card.
- **`com.exobrain.job-scan.plist`** -- source copy of the launchd job. Runs daily at 09:00
  (deliberately staggered after the other morning jobs).
  The live copy is a **real file** at `~/Library/LaunchAgents/com.exobrain.job-scan.plist`
  (never a symlink -- see `feedback_launchd_symlinks`).

## Install / reload
```bash
cp com.exobrain.job-scan.plist ~/Library/LaunchAgents/
launchctl bootout  "gui/$(id -u)/com.exobrain.job-scan" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" ~/Library/LaunchAgents/com.exobrain.job-scan.plist
```

## Change the time
Edit `StartCalendarInterval` (Hour/Minute) in both the repo copy and the LaunchAgents copy,
then reload as above.

## Logs
- `~/Library/Logs/exobrain/job-scan.log` / `.err` -- launchd stdout/stderr
- `~/Library/Logs/exobrain/job-scan-<timestamp>.out/.err` -- per-run Claude output
- `~/Library/Logs/exobrain/job-scan-failures.log` -- timeouts and non-zero exits

## Caveat: interactively-authenticated MCPs in headless runs
The LinkedIn MCP and the claude.ai Gmail connector are interactively authenticated and may
be absent in a launchd run. The scan degrades gracefully to the lanes that always work
(scripted hiring.cafe/Indeed, Google X-ray, 80k Hours) and notes in the hub-note log which
lanes actually ran.

### Lane backfill flags (LinkedIn + Gmail)
When a headless run can't reach one of those MCPs, it raises a flag so the next *interactive*
session backfills that lane before anything else:

- The headless run prints `GMAIL_LANE: RAN|SKIPPED` then `LINKEDIN_LANE: RAN|SKIPPED` as its
  last two lines.
- `run-job-scan.sh` parses the markers and owns the sentinels
  `job-search/.linkedin-scan-pending` and `job-search/.gmail-scan-pending` (gitignored,
  transient): `SKIPPED` stamps today's date into the file, `RAN` clears it, a missing marker
  (timeout/crash) leaves it untouched.
- `.claude/hooks/session-start.sh` checks for each sentinel and, if present, prints a loud
  "ACTION FIRST" banner at the very top of the session telling it to run that lane, then
  `rm` the flag. A later successful scan (headless or interactive) also clears it.

So a missed lane is self-healing: either the next day's headless run reaches it, or the next
interactive session is told to fill the gap manually. The Gmail lane matters most -- alert
emails decay in ~3 days and it has historically been the highest-yield discovery lane.
