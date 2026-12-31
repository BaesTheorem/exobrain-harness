#!/bin/bash
# Wrapper script for launchd to trigger the daily job-search discovery scan.
# Mirrors transcript-processing/run-process-transcript.sh.
#
# Runs /job-search's daily discovery flow headless across every lane that works
# without a human: Gmail job alerts (if the claude.ai connector is reachable),
# hiringcafe.py + dice.py + indeed.py + kcmo.py scripted lanes, Greenhouse/Lever X-ray, 80,000 Hours
# Algolia, LinkedIn (if the MCP is reachable), and the warm-connection/re-apply
# watchlists. Applies the 4 hard gates (comp gate = band rule since 2026-08-10),
# verifies postings are open, dedups STATUS-AWARE against the Job Listings
# folder + Archive/, writes listing notes for survivors AND near-misses, appends
# a hub-note log entry, and notifies ONLY when new verified candidates appeared.
#
# Retries once on failure: ~half of 7/21-8/10 runs died on "Connection closed
# mid-response" with no retry, no hub entry, and a non-clickable osascript
# banner, so crashed days were indistinguishable from real 0-survivor days.
#
# Scheduled by com.exobrain.job-scan.plist (daily). Source copy of the plist lives
# beside this script; the live copy is a REAL FILE in ~/Library/LaunchAgents/
# (never a symlink -- see feedback_launchd_symlinks).

# The body is one brace group, so bash parses the whole file before it runs a line.
# Bash reads a script from disk as it executes, and the scan prompt below gets
# edited while a scan runs: on 2026-11-03 an edit at 09:06 made the 09:00 run
# resume mid-line when claude returned (syntax error, exit 2, tail steps skipped).
{
SCRIPT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
source "$SCRIPT_DIR/config.sh"

# Unattended: the guard hook (.claude/hooks/guard-unattended.py) applies. Job
# descriptions and alert emails are third-party text read with full tools.
export MIST_UNATTENDED=1
# The calls of one run come back to back (98% of the gaps are under 5 min), so a
# 5-minute cache write (1.25x the input price) costs less than a 1-hour one (2x).
export FORCE_PROMPT_CACHING_5M=1

LOG_DIR="$EXOBRAIN_LOG_DIR"
TIMESTAMP=$(date +%Y%m%d_%H%M%S)
NOTIFY="$HARNESS_DIR/mist-voice/bin/mist-notify"

if ! command -v claude &>/dev/null; then
    "$NOTIFY" "Claude CLI not found -- cannot run job scan" "Exobrain ERROR" Basso "$LOG_DIR" \
        || osascript -e 'display notification "Claude CLI not found -- cannot run job scan" with title "Exobrain ERROR" sound name "Basso"'
    exit 1
fi

# 09:00 is often slept through, and launchd fires the catch-up run the instant
# the Mac wakes, before DNS answers. Three scans died that way (7/28, 8/04,
# 8/05) and nobody saw it, because the failure is logged here and the job still
# exits 0.
#
# 2026-08-16: switched from cloudflare.com to api.anthropic.com. The old comment
# argued for a generic host because the scan hits a dozen job boards, but that
# had it backwards: the API is the hard prerequisite, since nothing runs at all
# if claude itself can't reach it, and it is the endpoint that actually keeps
# failing (ENOTFOUND on 7/27, 7/28, 8/04, 8/05, 8/16). Cloudflare was answering
# on those mornings while the API was not, so the gate passed and the run died
# anyway. Probing the API is also safe now: wait-for-network.sh dropped its -f
# flag, so a 401 from an unauthenticated probe counts as reachable.
# Catch-up (2026-12-15): the plist fires several slots a day. The first run
# that completes stamps today's date here, and later slots exit at once. Before
# this, one 09:00 slot that found no network skipped the whole day (12/15), and
# the morning briefing then tried to kickstart the job (the guard refused).
# Lanes read a 3-day window, so a scan after a gap still covers the missed day.
DONE_FILE="$SCRIPT_DIR/job-search/state/last-scan-ok"
TODAY=$(date +%Y-%m-%d)
if [ "$(cat "$DONE_FILE" 2>/dev/null)" = "$TODAY" ]; then
    exit 0
fi

if ! "$SCRIPT_DIR/scripts/wait-for-network.sh" api.anthropic.com 300; then
    echo "[$(date)] No network after 300s. Deferring job scan to the next slot." >> "$LOG_DIR/job-scan-failures.log"
    # Offline is a deferral. Alert only when the last good scan is 2+ days old.
    LAST_OK=$(cat "$DONE_FILE" 2>/dev/null)
    if [ -n "$LAST_OK" ] && [ "$LAST_OK" \< "$(date -v-1d +%Y-%m-%d)" ]; then
        "$NOTIFY" --discord "Job scan has not completed since $LAST_OK (no network at each slot)." "MIST job scan" Basso "$LOG_DIR/job-scan-failures.log" || true
    fi
    exit 0
fi

# cd to harness dir so the project CLAUDE.md (persona + skill context) auto-loads
cd "$HARNESS_DIR"

# --dangerously-skip-permissions is required because launchd runs non-interactively
# and cannot present permission prompts.
# 40 min per attempt: the lane set grew (Gmail + scripted lanes) on 2026-08-10.
# 50 min from 2026-10-13: moreboards, aggregator and jobspy lanes add ~10 min.
TIMEOUT_SEC=3000
MAX_ATTEMPTS=2

PROMPT='Run the daily /job-search discovery scan as defined in the job-search skill (its "Daily Briefing" section). Do this INLINE in this single session -- do NOT spawn parallel subagents, to keep daily token cost low.

Steps:
1. Read the resume PDF and the gitignored Projects/Get new job/Claude Reference.md for the comp floor and the 4 hard gates (read values at runtime, never assume them). NOTE the band rule (2026-08-10): a listed salary RANGE passes gate 3 if the floor falls anywhere inside it -- DQ only when the TOP of the band is below the floor; a bottom under the floor is a pass-with-flag, note the offer risk. Also read the Warm-Connection Watch Lane section of that reference.
2. Run python3 job-search/dedup-lookup.py "<company>" for every match from EVERY lane (Gmail alerts and LinkedIn included) before a JD read. A BLOCKED EMPLOYER line means Alex does not want that employer: drop the row, with no JD read, no note, no re-apply and no notification. Dedup is STATUS-AWARE, never blanket -- see "Re-Apply on Repost" in the skill. Skip a discovered match only when its existing note is status candidate/applied/interviewing, or status skipped with unchanged requirements. A match whose note is rejected/closed/withdrawn AND whose posting is genuinely fresh (different job ID, or posted date materially newer than the note) is a RE-APPLY CANDIDATE -- surface it per the skill (dated Repost section on the old note, status back to candidate). Notes with reapply: true always surface on any repost. Sweep Archive/ too, by frontmatter not folder: grep -rl "^type: job-listing" /Users/alexhedtke/Exobrain/ | grep -v "/Job Listings/".
3. FIRST run  python3 job-search/angles.py next  -- it picks today'\''s keyword angles from a fixed rotation (least recently used first, every title within 5 days and every phrase within 6, so the keyword lanes search 7 days) and prints the exact command line for each keyword lane. Use those arguments VERBATIM wherever a lane below shows "<angle1>" placeholders, use its keywords for LinkedIn and the X-ray, and list the angles in the hub-log entry. Do not invent other angles. Then run these lanes:
   a. GMAIL JOB ALERTS -- the proven highest-yield discovery lane -- IF the claude.ai Gmail MCP is reachable in this headless run: search_threads for (from:indeed.com OR from:linkedin.com OR from:dice.com OR from:ziprecruiter.com) (jobs OR "job alert" OR "new jobs" OR recommended) newer_than:2d, then get_thread each hit (bodies exceed the token cap and auto-save to files -- that is the intended path), extract ALL job IDs and titles from the saved files with the regex snippet in the skill (each alert holds ~6 roles, not just the subject line), dedup across emails and the tracker, apply the title pre-filter, then get_job_details on survivors in paced batches of 2-4. If the Gmail MCP is NOT reachable, skip the lane and note it -- do not fail the run.
   b. HIRING.CAFE scripted lane: python3 job-search/hiringcafe.py "<angle1>" "<angle2>" "<angle3>" --days 7, with 2-3 rotating angles mixing titles and responsibility phrases. The script pre-applies all four gates including the band rule; survivors tagged BAND-STRADDLE pass with the flag carried onto the note. Follow every survivor to its primary posting (employer ATS) and verify there.
   b1. DICE scripted lane: python3 job-search/dice.py "<angle1>" "<angle2>" "<angle3>" --days 7. The script gates remote/full-time/contract/comp itself (Dice ignores its own remote filter; KC-metro onsite seats print as [KC-LOCAL] at the onsite floor). Verify survivors on the employer ATS; read squarely in-lane LEADS only.
   b2. NICHE BOARDS scripted lane: python3 job-search/nicheboards.py "<angle1>" "<angle2>" "<angle3>" --days 7. Direct data paths for Remotive/WWR/BuiltIn -- never Google X-ray these boards. Himalayas is off by default since 2026-12-30 (the yield report marks it LOW); the script prints one line that says so, and that line is not a failure. SURVIVORS: verify on the employer ATS, then the normal note pipeline. LEADS (comp unlisted): spend a JD read only on squarely in-lane titles; the unlisted-comp DQ still applies after the read.
   b3. ATS WATCHLIST scripted lane: python3 job-search/ats-watchlist.py -- diffs every tracked employer'\''s Greenhouse/Lever/Ashby board against yesterday'\''s snapshot. Each NEW posting: JD read, 4 gates, status-aware dedup, listing note. Report the polled/failed/baselined counts in the hub log. The RE-APPLY EMPLOYERS section lists the boards of employers where Alex got furthest (TRM Labs, Coefficient Giving and others with reapply: true): JD-read every ** NEW ** row there whatever its title, put it first in the final report, and repeat any cooldown date. A POLL FAILED row there is a flag in the final report. This lane covers ATS-hosted re-apply watchlist employers automatically.
   b4. USAJOBS scripted lane: python3 job-search/usajobs.py "IT specialist" "security analyst" --days 7. Runs BOTH passes automatically: nationwide remote (standard floor) and local Kansas City 30mi (onsite floor -- higher, binary on any office requirement). [LOCAL] survivors are onsite/hybrid seats in Alex'\''s metro, in scope per his 2026-08-14 standing instruction; do NOT DQ them on gate 1, but still JD-read for fit. The script leaves out General Schedule postings that start above GS-12 and prints a ~ GRADE RULE line with the count: put that line in the hub log. If the script prints that the API key is missing, log the lane as skipped-with-reason and move on -- do not fail the run. Federal survivors close on hard deadlines; capture the close date on the note. For the JD read on a known posting, run python3 job-search/usajobs.py --control <ID> [<ID>...]; never source .env or hand-build a curl with the key (the guard blocks it).
   b5. WORKDAY scripted lane: python3 job-search/workday.py -- diffs every pinned + auto-discovered Workday tenant against the last snapshot. Covers the ATS that b3 cannot see (Greenhouse/Lever/Ashby only), and auto-includes any Workday employer already in the tracker, so reposts surface. SURVIVORS arrive pre-gated on all four gates with the comp band parsed from the JD and canApply verified by the ATS itself, so they go straight to status-aware dedup and a listing note -- the detail call already fetched the full JD for the archive callout. LEADS have no comp stated in the JD: apply the usual unlisted-comp judgment call. Report polled/failed/baselined counts in the hub log; a first poll of a board is a baseline, not a dry lane. A line starting with ~ is the crawl'\''s own coverage statement (TRUNCATED at the page cap or the deadline, or caught up with the snapshot): carry every TRUNCATED line into the hub log verbatim. A ** REPOST ** tag or the REPOSTS section is a re-apply candidate per the skill, not a duplicate.
   b5a. WORKDAY WIDE scripted lane: python3 job-search/workday_wide.py show -- the queue of the wide Workday poll. A separate launchd job (com.exobrain.workday-wide) reads a slice of about 6,700 public Workday boards each day; this command sends no request and prints at most 6 rows that the tracker does not hold. The rows are from employers that no lane picked, and gates 1 to 3 ran on the posting itself. Each row has an employer: line from the posting: use that name for dedup-lookup and for the note. SURVIVORS and LEADS: fetch the JD from the printed URL, then the normal pipeline (status-aware dedup, Fit scorecard, fit-gate, liveness); a LEAD has no comp in the JD and gets the usual unlisted-comp judgment. Write source: workday and lane: workday-wide on every note from this lane. A row prints again each day until a note or a ledger row exists for it, so a row that dies on a gate after a JD read gets its skipped note like any other read. Put every line that starts with ~ in the hub log verbatim (a hold after challenge pages, a stale poll, rows that wait behind the limit). Do not run the poll command from this scan.
   b6. MISSOURI TALIFY scripted lane: python3 job-search/talify.py --days 3 -- Missouri'\''s state board (jobs.mo.gov front-end), two passes automatic: remote (standard floor, expected-dry -- the board held ONE remote job at build, never read a 0 as breakage) and KC-metro local (onsite floor, band rule gated client-side off detail pages). Survivors/leads: JD read on the Talify detail page, status-aware dedup, listing note with source: talify. Off-lane KC titles print for Alex'\''s overrule -- carry stand-outs into the hub log, do not note them.
   b7. CITY OF KCMO scripted lane: python3 job-search/kcmo.py -- the City of Kansas City, MO board (PeopleSoft at psweb.kcmo.org) plus the kcmo.gov executive careers page, read in an off-screen Chrome (about 1 minute). All seats are onsite in KC: onsite floor. Detail pages state a starting pay only, so LEADS (start under the floor, band top unknown) get a JD read and a judgment call on the band, not an automatic DQ. WATCH rows (CISO, information security, cybersecurity leadership) always go into the hub log by name, and a NEW WATCH row triggers the notification in step 7 even if it fails the gates, because Alex asked to track that role. "DID NOT RUN" or a ~ COVERAGE line goes into the hub log verbatim. Notes use source: kcmo and the printed psweb.kcmo.org URL.
   b8. MORE BOARDS scripted lane: python3 job-search/moreboards.py "<angle1>" "<angle2>" "<angle3>" --days 7 -- thirteen boards with public JSON/RSS paths in one run (SimplyHired, SmartRecruiters, Workable, ClearanceJobs, Working Nomads, Jobicy, RemoteOK, Garmin/H&R Block/BJC careers, HigherEdJobs, HN Who is hiring, Jooble). Adzuna runs too, on a free plan of 25 calls in total: report its "free calls used" line, and when it prints ARCHIVED, log that the Adzuna lane retired itself (Alex chose this on 2026-10-13), not that it failed. Remote at the comp floor, KC metro at the onsite floor. It prints only postings it has not shown before (seen-file), and one status line per board: report every NOT RUN / PARTIAL line verbatim. SimplyHired locations read "City [SimplyHired: Remote]": the remote flag comes from the search facet, so the JD read confirms it. Survivors and in-lane leads get the JD read + note pipeline.
   b9. ATS AGGREGATOR scripted lane: python3 job-search/aggregator.py --days 3 -- the open job-board-aggregator dataset (about 1.4M postings scraped daily from Workday, iCIMS, Greenhouse, Paylocity, BambooHR, Ashby, Lever), filtered to remote-US and KC-metro titles first seen in the window. Its salary field is an estimate and never counts for gate 3, so every row is a LEAD: open the posting URL (the employer ATS itself) for comp and the JD. Report every line that starts with "~" (STALE, COVERAGE, COVERAGE GAP, CATCH-UP, TRUNCATED) verbatim. LOCATION UNKNOWN rows have an in-lane title and no usable location in the dataset: open the posting, read the location first, and stop there if gate 1 fails.
   b10. GLASSDOOR / ZIPRECRUITER scripted lane: python3 job-search/jobspy_lane.py "<angle1>" "<angle2>" "<angle3>" --days 7 -- JobSpy under uv, REMOTE + KC passes. A "0 rows: likely blocked" line means that site did not run (ZipRecruiter returned 0 on 2026-10-13); report it as skipped, not dry.
   b11. FREEHIRE scripted lane: python3 job-search/freehire.py "<angle1>" "<angle2>" "<angle3>" --days 7 --json tmp/freehire-today.json -- one free API over many ATSes (iCIMS, UKG, ADP, Paycom, Workday, Greenhouse...). Survivors have a posted band; LEADS have unlisted pay. Rows tagged MASS-POSTED or FAKE-FRESH are ghost-posting signals: read them last. The JSON file holds each row'\''s pre-parsed required JD lines: use them as the first draft of the Fit scorecard'\''s required rows, then check them against the full JD.
   b12. LAW FIRM BOARDS scripted lane: python3 job-search/lawfirms.py -- law-firm careers boards polled directly (viRecruit, UltiPro, iCIMS; list in job-search/state/lawfirm-boards.json). Law-firm IT is where the resume is strongest, so treat its survivors and leads first. Remote at the comp floor, KC metro at the onsite floor. It prints only postings not shown before. LAW-FIRM IT WATCH rows are IT titles a gate removed: list them in the hub log by name for Alex to judge. Report every ~ FAILED and NOT POLLED line verbatim. Set law_firm: true on every note for a law-firm employer, from any lane (rows tagged [LAW FIRM] in other lanes too).
   RUN RECORD: run every scripted lane above through the run record, for example python3 job-search/runlog.py wrap dice -- python3 job-search/dice.py <angles> --days 7. Output passes through unchanged; the record (job-search/state/runs.jsonl) feeds python3 job-search/runlog.py yield.
   c. INDEED scripted lane: python3 job-search/indeed.py "<angle1>" "<angle2>" "<angle3>" --days 7. Logged-out Indeed shows page 1 only (page 2+ is a sign-in wall, measured 10/13), so breadth comes from 3+ angles, not pages; each query runs a REMOTE pass (comp floor) and a LOCAL KC pass (onsite floor). Report the per-query "~ COVERAGE" and "NOT RUN" lines verbatim. Trust the per-row location string over the remote facet. Verify survivors on the employer ATS; if a role exists only on Indeed, mark verification incomplete.
   d. ATS X-RAY: 1-2 WebSearch queries with the domain passed as the tool'\''s allowed_domains parameter -- ["boards.greenhouse.io","job-boards.greenhouse.io"] for Greenhouse, ["jobs.lever.co"] for Lever -- and a plain query, rotating a responsibility phrase (Entra ID, phishing remediation, access provisioning, M365 admin, compromised account, Intune endpoint, IAM analyst). NEVER put the domain in the query as a site: operator: the engine drops it under load and returns builtin.com / themuse.com results with no error, which is what kept logging this lane as dry (fixed 2026-09-07). Do NOT run Ashby or Workable X-rays -- hiring.cafe covers those ATS inventories. Any result from a domain outside allowed_domains = lane did not run; say so.
   e. 80,000 HOURS via the Algolia endpoint (two calls per the skill): the Information security/Operations + Full-time + Remote facet query, and the Fellowship facet query with NO location filter (the fellowship gate variant applies to those hits).
   f. LINKEDIN via mcp__linkedin__search_jobs IF the MCP is reachable (read /linkedin rules; use ONLY references[] job_id-to-title mappings; remote + full_time + past_week, sort_by date; include the entry-level "Cybersecurity Analyst I" / Associate angles with experience_level=entry,associate). If NOT reachable, skip that lane and note it -- do not fail the run.
   g. WARM-CONNECTION + RE-APPLY WATCHLIST: check the careers portals of the firms listed in the Claude Reference watch lane (apply its per-firm gate exceptions) and of employers whose notes carry reapply: true.
4. For each candidate: read the actual JD, apply all 4 gates (band rule on gate 3; the fellowship gate variant for paid AI safety fellowships). Gate 4 is MECHANICAL: write the ## Fit scorecard table on the note against the Capability Boundaries table in the Claude Reference (the JD verb sets the level; a lower level is never Met), then run python3 job-search/fit-gate.py --note "<path>" --enforce. Never write a candidate note from a search-result row: the Raw JD callout must hold the full posting text (fit-gate reports NOJD under 1,000 characters and --enforce declines it). If the posting cannot be read, the role goes in the hub log as a lead, not into the tracker. Set location_evidence in the frontmatter (remote-jd, remote-ats, kc-local, warm-exception, fellowship, label, relocation); a LinkedIn or aggregator Remote label alone is label, and fit-gate declines it. For a role with no listed pay, run python3 job-search/comp-infer.py --note "<path>" --write before fit-gate; without a CONFIDENT result fit-gate declines it (NOCOMP). A BADYAML verdict means the note frontmatter does not parse (Obsidian then hides the note from every view): fix the named line, usually by single-quoting a value that holds double quotes, and run fit-gate again. Report any CONFLICT line from fit-gate (a lane declined a req that has a candidate note) in the hub log. Its verdict is final: a FAIL is a near-miss (the script declines the note), never a survivor and never counted in the notification. Verify every survivor is OPEN (Greenhouse/Lever API where possible; mark "verification incomplete -- Alex must spot-check" if JS-blocked).
4b. LIVENESS: for each survivor, python3 job-search/liveness.py --note "<path>" (ATS API first: Greenhouse/Lever 404, Ashby board membership, Workday canApply or 403 S22 = closed). CLOSED = not a survivor. UNKNOWN = load the apply form or mark verification incomplete. Once per run, python3 job-search/liveness.py --sweep --write closes dead candidate notes (applied notes are reported, never changed); put its CLOSED count in the hub log.
5. Create listing notes in Projects/Get new job/Job Listings/ per the skill schema (full frontmatter + raw JD archived verbatim in the collapsible callout):
   - Every survivor: status candidate.
   - Set lane: in the frontmatter of every note to the run-record name of the lane that showed the posting first (the name after "runlog.py wrap", for example dice, moreboards, ats-watchlist, workday, workday-wide; use gmail-alert, linkedin, xray, 80000hours or warm-watch for a lane with no script). source: stays the board or ATS that holds the posting. The yield report measures each lane from this field.
   - Write every note inside its own folder: Job Listings/<Company> - <Role>/<Company> - <Role>.md. No note goes loose in the Job Listings root (Alex 2026-10-28).
   - Every role that CONSUMED A FULL JD READ but died on ANY gate: status skipped, declined: true, plus a "## Why skipped" section quoting the exact failed bar. fit-gate.py --enforce then retires the note to job-search/state/near-miss-ledger.jsonl (Alex keeps no near-miss notes); dedup-lookup.py reads the ledger, which is what stops tomorrow from re-reading the same JD. Roles killed by the title pre-filter or before a JD read get no record.
   - CONTRADICTORY REQUIREMENTS (poster-side screening filters contradict the bar stated in the JD body, e.g. an application form screening for a degree the JD body lists as optional): status candidate with the contradiction spelled out under ## Gaps, flagged for Alex to decide -- never a silent DQ.
   - NO CONTACT RESEARCH (Alex 2026-11-23): do not look up recruiters, hiring managers or teammates on LinkedIn, and do not create outreach tasks. Alex asks for contacts on demand.
6. Append a dated "Pipeline" entry to the hub note (Projects/Get new job/Get new job.md) under ## Job Search Log: complete lane-coverage table (ran / skipped-with-reason per lane), scan tally (searches / JD-reads / passed / near-missed), each survivor with apply URL, near-misses with one-line reasons. Do not pad counts.
7. NOTIFY ONLY IF new verified candidates were added: run  mist-voice/bin/mist-notify "Job scan: N new verified candidate(s) in the tracker" "MIST" Purr console  -- use a Basso sound and an URGENT title only for a stand-out high-comp remote strong fit. If zero survivors, no notification; the hub-note entry is enough.
8. LANE MARKERS (REQUIRED, the wrapper parses them): the VERY LAST TWO lines of your output must be exactly, in this order:
   GMAIL_LANE: RAN     (or GMAIL_LANE: SKIPPED if the Gmail MCP was unreachable this run)
   LINKEDIN_LANE: RAN  (or LINKEDIN_LANE: SKIPPED if the LinkedIn MCP was unreachable this run)
   Print nothing after the LINKEDIN_LANE line.

Stay in MIST voice in any notification. This is a silent tracker-populating job, not a briefing.'

# === Run with one retry ===
# Each attempt gets its own log pair. The marker/sentinel logic reads the last
# attempt that actually ran.
run_attempt() {
    local attempt=$1
    OUT_FILE="$LOG_DIR/job-scan-$TIMESTAMP-a$attempt.out"
    ERR_FILE="$LOG_DIR/job-scan-$TIMESTAMP-a$attempt.err"

    claude \
        --print \
        --dangerously-skip-permissions \
        -p "$PROMPT" \
        >"$OUT_FILE" \
        2>"$ERR_FILE" &
    local claude_pid=$!
    (
        sleep $TIMEOUT_SEC
        if kill -0 $claude_pid 2>/dev/null; then
            kill -TERM $claude_pid 2>/dev/null
            sleep 5
            kill -KILL $claude_pid 2>/dev/null
            echo "[$TIMESTAMP] TIMEOUT after ${TIMEOUT_SEC}s (attempt $attempt) -- claude --print killed" >> "$LOG_DIR/job-scan-failures.log"
        fi
    ) &
    local killer_pid=$!
    wait $claude_pid 2>/dev/null
    local exit_code=$?
    kill $killer_pid 2>/dev/null
    wait $killer_pid 2>/dev/null
    return $exit_code
}

EXIT_CODE=1
for ATTEMPT in $(seq 1 $MAX_ATTEMPTS); do
    run_attempt $ATTEMPT
    EXIT_CODE=$?
    [ $EXIT_CODE -eq 0 ] && break
    ERROR_MSG=$(tail -1 "$ERR_FILE" 2>/dev/null | head -c 100)
    # claude --print prints API errors (e.g. "Connection closed mid-response") to
    # stdout, not stderr. When stderr is empty, fall back to the stdout tail so the
    # failure log is never blank.
    [ -z "$ERROR_MSG" ] && ERROR_MSG=$(tail -3 "$OUT_FILE" 2>/dev/null | tr '\n' ' ' | head -c 200)
    echo "[$TIMESTAMP] attempt $ATTEMPT FAILED (exit $EXIT_CODE)" >> "$LOG_DIR/job-scan-failures.log"
    echo "  detail: $ERROR_MSG" >> "$LOG_DIR/job-scan-failures.log"
    [ $ATTEMPT -lt $MAX_ATTEMPTS ] && sleep 30
done

# Backstop for the folder rule (Alex 2026-10-28): retire near-miss notes to the
# ledger and fold loose notes into folders. Notes touched in the last 30 minutes
# are left alone in case a session is still writing them.
python3 "$HARNESS_DIR/job-search/listings.py" tidy --min-age 30 >> "$LOG_DIR/job-scan-tidy.log" 2>&1

if [ $EXIT_CODE -eq 0 ]; then
    mkdir -p "$(dirname "$DONE_FILE")"
    echo "$TODAY" > "$DONE_FILE.tmp" && mv "$DONE_FILE.tmp" "$DONE_FILE"
fi

if [ $EXIT_CODE -ne 0 ]; then
    # Clickable failure notification (opens the failed attempt's log). The old
    # bare-osascript banner was non-clickable and easy to miss.
    "$NOTIFY" "Job scan failed after $MAX_ATTEMPTS attempts (exit $EXIT_CODE): $ERROR_MSG" "MIST URGENT" Basso "$OUT_FILE" \
        || osascript -e "display notification \"Job scan failed after retries (exit $EXIT_CODE)\" with title \"Exobrain ERROR\" sound name \"Basso\""
fi

# === Lane sentinels ===
# The session-start hook surfaces these flags so the next interactive session
# backfills discovery lanes a headless run could not reach. Bash owns the flags,
# driven by the markers the run prints as its last lines:
#   RAN     -> lane was covered this run; clear any pending flag.
#   SKIPPED -> lane MCP was unreachable; raise the flag (stamp today).
#   (absent / timeout / crash) -> leave the flag untouched; we cannot know.
LI_SENTINEL="$HARNESS_DIR/job-search/.linkedin-scan-pending"
LI_MARKER=$(grep -oE 'LINKEDIN_LANE: (RAN|SKIPPED)' "$OUT_FILE" 2>/dev/null | tail -1)
case "$LI_MARKER" in
    *RAN)     rm -f "$LI_SENTINEL" ;;
    *SKIPPED) date +%Y-%m-%d > "$LI_SENTINEL" ;;
esac

GM_SENTINEL="$HARNESS_DIR/job-search/.gmail-scan-pending"
GM_MARKER=$(grep -oE 'GMAIL_LANE: (RAN|SKIPPED)' "$OUT_FILE" 2>/dev/null | tail -1)
case "$GM_MARKER" in
    *RAN)     rm -f "$GM_SENTINEL" ;;
    *SKIPPED) date +%Y-%m-%d > "$GM_SENTINEL" ;;
esac

# Clean up empty error/out files across attempts
for f in "$LOG_DIR"/job-scan-$TIMESTAMP-a*.out "$LOG_DIR"/job-scan-$TIMESTAMP-a*.err; do
    [ -s "$f" ] || rm -f "$f" 2>/dev/null
done

exit 0
}
