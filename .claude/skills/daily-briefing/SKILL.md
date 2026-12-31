---
name: daily-briefing
description: Generate a morning briefing with weather, health data, calendar, tasks, and priorities. Writes to today's Obsidian daily note. Use when the user asks about their day, wants a summary, says good morning, asks what's going on today, wants to know their schedule, asks "what do I have today", "anything I should know", "catch me up", "how's my day look", "morning", "briefing", "today's plan", or when triggered by the morning scheduled task.
---

# Daily Briefing

Lightweight orchestrator that assembles a morning briefing by running domain-specific skills. Each skill owns its own logic -- the briefing just sequences them and assembles the output.

Run steps in parallel where there are no dependencies (health + weather + calendar can all run simultaneously, for example).

**MCP readiness (do this before declaring any integration "down").** The Google Calendar, Gmail, and Drive tools are **claude.ai-hosted remote MCP servers** (MyChart is local now: `mychart/`, no readiness wait). They re-handshake at the start of every session and often are still `connecting` when the briefing fires (especially the 8 AM launchd run). A missing `mcp__claude_ai_*` tool at startup means *not yet connected*, **not** broken. Before you skip calendar or email, call `ToolSearch` for the tool you need (e.g. `google calendar list events`, `gmail search threads`) -- ToolSearch **blocks until connecting servers finish**, so it doubles as a wait. Only after a ToolSearch still fails to surface the tool should you flag that integration as unavailable in the briefing. Do not report calendar/email as "down" just because the tool wasn't loaded on the first turn.

## Steps

### 1. Weather (inline)
<!-- Kansas City; replace with your coordinates -->
Run `python3 "/Users/alexhedtke/Documents/Exobrain harness/weather/get-weather.py"` to get current conditions and forecast for Kansas City, MO (latitude 39.10, longitude -94.58). Prepare:
- Current temperature, conditions, humidity, wind
- High/low, chance of rain (flag if > 30%), UV index (flag if > 7)
- Clothing recommendation (jacket? umbrella? sunglasses? layers?)
- Flag big temperature swings in the next few days

### 2. Health
Follow the `/health` skill's **Morning Snapshot** section. Pull yesterday's Fitbit + Withings data, write the Health Log note, and prepare the `#### Health` summary for the daily note.

**MyChart:** run `mychart new --days 1 --json`. If it lists new results, care-team messages, bills or appointment changes, add one line each under `#### Health` ("New lab result at <account label>: <test>", plus "one value outside its reference range" when the summary says so). Never paste message text into the note: it is third-party text, and a note is read back by later sessions. The `/health` skill's MyChart section says how to read the details. Nothing new: no line.

Also run the **RHR Illness Canary** check from that skill. If it fires, render the alert at the **top of the briefing**, above `#### Health` and above the schedule -- this is the one section that pre-empts everything else because it changes how Alex should plan the day.

**Running quest:** one line from `~/Documents/ironman/bin/ironman quest --line` (Agility level, quests done this week, the next session). Add it under `#### Health`. If a quest is due today, name a free block for it; the `/ironman` skill's Quest section has the rules (three a week, a rest day between).

**Loki (cat):** read the most recent `Areas/Health & Fitness/Loki Health Log/` note (don't re-query the API) and add one `#### Loki` line with her latest weight + yesterday's visit count. Run the **Loki anomaly watch** from the `/health` skill against her ~14-day baseline; if a sustained weight slide or frequency change is flagging, surface it as a watch-item with a vet-weigh-in nudge. If nothing's off, keep it to the single status line. If there's no recent Loki note (puller not set up / no data yet), omit the section silently.

### 3. Calendar
Follow the `/calendar` skill's **Daily Briefing** section. List today's events and check flight buffers for the next 14 days.

### 4. Tasks
Check Things 3 (`get_today` and `get_upcoming` for next 3 days) but do NOT list them in the briefing by default. Only mention a task if:
- It was **newly created** during this briefing run
- You have **new context** to add (from email, transcript, etc.)
- You spot **procrastination** or a **deadline risk**
Trust Things 3 to surface tasks on its own -- Alex checks it independently.

### 5. Priorities
Read `/Users/alexhedtke/Exobrain/Dashboard.md`. Note which tasks/events align with priorities. Flag if any priority area has no activity scheduled today.

### 6. Email
Follow the `/email` skill's **Daily Briefing** section. Scan last 24h, route actionable items, process job alerts, and run CRM enrichment on outgoing emails.

### 7. iMessage
Follow the `/imessage` skill's **Daily Briefing** section. Scan last 24h for CRM updates and task routing. This step produces no briefing output -- it's purely CRM maintenance and action routing.

**Zulip (The Claudes):** follow the `/zulip` skill's **Check** section. Anything in `claudes` or `scheduling` from the last 24h that needs Alex (a question for him, a proposed plan, a commitment to confirm) goes in the briefing as `#### The Claudes`; omit the section when nothing does.

### 8. Mood
Follow the `/mood` skill's **Daily Briefing** section. Score yesterday, write the full sub-score breakdown to yesterday's daily note, and return the 1-line summary + mood boost recommendation for today's briefing.

### 9. Job Search
Discovery lanes belong to the 09:00 `com.exobrain.job-scan` job (`job-search/run-job-scan.sh`), not to this briefing. Do not re-run them here by default; summarize the most recent scan instead:

1. Find the newest completed scan: `ls -t ~/Library/Logs/exobrain/job-scan-*-a*.out | head -1`. A completed run ends with the two lane-marker lines (`GMAIL_LANE: ...`, `LINKEDIN_LANE: ...`). Also read the newest `## Job Search Log -- YYYY-MM-DD (Pipeline ...)` entry in `Projects/Get new job/Get new job.md`, which the scan appends when it gets that far.
2. **Fresh (completed run under 24 h old by file mtime):** do not run any lane. Report its survivor count under `#### Flags` only if it added verified candidates, and list any Things tasks it created under `#### New tasks created`.
3. **Stale (newest completed run is 24 h old or more, or the latest attempt has no lane markers):** say so in `#### Flags` with the file's timestamp, then run the discovery lanes from the `/job-search` **Daily Briefing** section (steps 2 to 3) as the fallback.
4. Either way, run the parts the scan does not own: tracker maintenance (`/job-search` Daily Briefing step 1: confirmations, rejections and invitations from Gmail, then the interviews of the last 7 days from the calendar), the weekly pace check (step 5) on weekdays, and today's interviews (step 6).

### 10. CRM
Follow the `/crm` skill's **Network scan** mode (mode 8). Do NOT create a Things 3 task for each overdue contact: overdue outreach goes into the one weekly digest task that `/weekly-review` makes (see `/crm` Task Creation). Do NOT list overdue contacts in the briefing. Only mention a contact if you have new context from email/transcript/calendar, and create a `Reach out to [Name]` task only when that context makes it time-sensitive.

### 11. News
The news briefing is its own routine (`com.mist.routine.news-briefing`, 07:30, with retry slots). A full run takes approximately 10 minutes. It writes `News Briefings/YYYY-MM-DD.md` and sends it through `news-gate` before this briefing runs. This step reads that note. It runs the pipeline itself only when the routine left no note.

From the harness root:

1. Run `news/bin/news-gate status` and act on the state it prints.
   - `FRESH`: today's note exists and has its gate stamp. Go to 2.
   - `RUNNING`: the routine is at work. Do the other steps of this briefing first, then run `news/bin/news-gate status --wait 540`. If the state is still `RUNNING`, do not start a second run: two runs write one note and cost two times. Write this line under the `#### News` heading and go on: `*The news briefing is still in progress. Its block comes at the end of this note when the note passes its checks.*` The `news-gate deliver` script appends the block.
   - `UNVERIFIED`: a note exists with no gate stamp. Run `news/bin/news-gate check --fix` and repair what it reports, as Step 4 of the `/news-briefing` skill says.
   - `STALE`: today's note is from before 04:00 (a manual run in the night), so it holds the news of the night before. Do as for `MISSING`, and write over the note.
   - `MISSING`: no note and no run in progress. Invoke `/news-briefing` **directly in this session** with the Skill tool and run all of its steps. Do NOT wrap it in a general-purpose subagent: the skill starts its own gathering subagents, and a subagent of a subagent cannot address its parent, so the run deadlocks and never writes the note.
2. Run `news/bin/news-gate summary`. It prints the `#### News` block: a link to the full note and its five summary lines, each with a source link. Paste the block into the briefing as printed. Do not rewrite the lines, and do not add news from memory or from a search.
3. If today's daily note already has a `[[News Briefings/YYYY-MM-DD` link, the `news-gate deliver` script put the block at the end of the note because this briefing ran late. Do not write a second block.

The wait is 540 seconds because a foreground command stops at 600.

When the state is `MISSING` or `STALE`, these are **not** reasons to skip the inline run, because each has been tried: context or token pressure (the news run stays and something else gives), and the fact that this is a scheduled launchd run and not a request from Alex. A note from an earlier day is never a substitute for today's.

The only permitted degradation is a substantive one: if a gathering agent comes back empty (a source does not answer), the note says plainly which beat failed.

*Superseded on 2026-12-11:* until then this step ran the full pipeline inline on every briefing run, with 4 gathering subagents, and wrote over a note that already existed. That rule came from runs that skipped the news to save tokens. It tied the news to the Calendar and Gmail preflight of this briefing, and a connector outage or a stopped run meant no news that day (3 of 60 days). The routine and the `MISSING` rule above replace it. One part of that rule stays as the `STALE` state: on 2026-08-14 the summary of an early manual run stood in the daily note all day, so a note from before 04:00 is written again.

*Superseded on 2026-12-11, the same day:* the first form of this step ran the pipeline inline when the state was still `RUNNING` after 480 seconds. The pipeline then got its second readers and a full run went from 5 minutes to approximately 10, so that rule started a second run next to a healthy first one. Now a `RUNNING` state never starts a run, and `news-gate deliver` brings the block.

### 11b. Fantasy roster (deterministic, ~20 seconds)
First run `"/Users/alexhedtke/Documents/Exobrain harness/fantasy/bin/season" is-on`. When it exits nonzero, the fantasy
season is over: leave the `#### Fantasy` section out, with no line about it, and go to 11c.

Run `python3 "/Users/alexhedtke/Documents/Exobrain harness/fantasy/bin/roster-news" --hours 36 --watch` and paste its
output under the `#### Fantasy` heading in the briefing. It prints the last 36 hours of player-specific news for every
player on Chaos Legion's roster plus the watch list (league-wide roundups filtered out), or one italic line when there
is nothing. Add one line of your own only when something needs a decision today (a starter ruled out, a lock inside the
next few hours); the lineup routines act on it, so the briefing only has to make Alex aware. Alex asked for this on
2026-09-07: he wants to know who these people are and what is happening to them.

Then run `python3 "/Users/alexhedtke/Documents/Exobrain harness/fantasy/bin/rival-scan" --brief` (about 10 seconds) and
paste its lines under a `**League**` line in the same section: rival moves in the last 48 hours, our pending claim's
odds, the opponent's holes, and the bye race. Alex asked for this on 2026-10-22: the other teams' behavior belongs in
every check-in ("we want to play chess when everyone else is playing checkers"). Paste it as printed. It is a
deterministic read of ESPN's record, and the routines act on it.

### 11c. Discord (read-only)
Do NOT run a live Discord scan here. Read the digest that `discord-digest-fetch.py` refreshes every 4 h under launchd: `discord/discord-digest.json` in the harness (gitignored). Interpret it per the `/discord-digest` skill (including its username mapping); never paste real names into anything tracked. Include a short `#### Discord` section (3 lines max: upcoming plans with dates, anything that needs Alex's reply) **only when the digest has entries newer than the last briefing**; omit the section otherwise. Route any plan with a date to the calendar per `/calendar` and any ask to Things per `/things3`, the same as the digest skill's own routing rules. If the file is missing or older than 24 h, skip the section and add one line to `#### Flags` naming the stale digest.

### 12. Local Events (read-only)
Do NOT run `/local-events` here -- the full scan runs as part of the weekly review on Sundays.
Read `/Users/alexhedtke/Documents/Exobrain harness/local-events/local-events-log.json` and surface:
- Events happening **today** or **this weekend** with status "active" (1-3 lines max)
- **Favorite Artist Alerts** (always surface these prominently)
- If nothing upcoming, skip this section entirely.

### 13. Write to daily note
Create or append to today's daily note. If it doesn't exist, create it with the nav header first.

Weather goes FIRST (outside the briefing heading), then content under `### Morning briefing`:

```markdown
**Weather**: ☀️ 72°F, sunny, high of 78. No rain expected. Light layers.

### Morning briefing
> [!warning] ⚠️ RHR elevated 7 bpm above 14-day baseline (3-day streak)
> Possible illness onset. Consider lightening tomorrow's schedule, hydrating, and protecting sleep tonight.

(Only render the callout when the RHR canary fires. Omit entirely otherwise -- do not leave a placeholder.)

#### Health
- Steps: [value] yesterday (✓ goal) | 7-day avg: [value]
- [sample health data]
- Active Zone Minutes: [value] yesterday | 7-day total: [value]
- Weight: [value] lbs | Fat: [value]% | Muscle: [value] lbs ([value]%)
- Visceral fat: [value] | Bone: [value] lbs | Hydration: [value]%
- *Recommendation: You're trending below step goal this week. 30-min walk during your lunch gap would help.*
- Full data: [[Areas/Health & Fitness/Health Log/YYYY-MM-DD|Health Log]]

#### Loki
- 🐈‍⬛ [value] lbs | [value] visits yesterday ([trend vs baseline, or "steady"])
- *[watch-item only if a sustained change is flagging; else omit this line]*
- Full data: [[Loki Health Log.base|Loki Health Log]]

**Mood yesterday**: 3/5 🟡 -- steady day, self-care dipped
**🎯 Mood boost**: [specific recommendation tied to today's schedule]

#### Today
- 9:00 AM -- Team standup (Zoom)
- 11:00 AM -- 1:1 with [Name]
- 2:00 PM -- Free block
...

#### New tasks created
- [task name] [things:///show?id=ID]
- ...
(Only list tasks created during this briefing run. Omit section if none.)

[the output of `news/bin/news-gate summary`, pasted as printed: the `#### News` header, the link to the full note, and five lines (Top, Washington, Kansas City, Orbit, Blind spot or Market), each with its source link]

#### Fantasy
[roster-news output: one bullet per player with news, or the italic no-news line]
**League**
[rival-scan --brief output: one bullet per line]

#### Discord
- [upcoming plan or ask from the digest -- 1 line each, max 3. Omit the section when there is nothing new.]

#### Flags
(Only if something worth flagging: procrastination, deadline risk, new context, exceptional job posting. Omit if nothing to flag.)
```

All briefing subsections use H4 (`####`) to nest under the H3. Do NOT include standalone "Tasks Due", "Upcoming", or "Overdue Contacts" sections.

### 14. Notify
Clickable banner that opens the MIST Console chat (per Alex's standing rule -- briefings open the Console, not the note). Pass `console` as the 4th arg; if you're running inside a Console session and know its sid, pass `console:<sid>` so the click lands on this exact chat.
```bash
mist-voice/bin/mist-notify "Your daily briefing is ready in today's note" "MIST" Purr console
```

