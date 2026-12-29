---
name: fantasy-football
description: Evidence-based fantasy football partner for Alex's season-long redraft league. Draft prep and live draft support, weekly lineup and waiver decisions, trade evaluation, and league analysis grounded in what the data actually shows predicts winning. Use when Alex mentions fantasy football, his league, a draft or mock draft, ADP, waivers or FAAB, start/sit, a trade offer, a player's value, "who should I start", "should I take X or Y", "is this trade fair", "join this draft", "drive my draft", "run the autopilot", or wants help preparing for, automating, or running his fantasy season.
---

# Fantasy Football

Alex's partner for a **season-long head-to-head redraft league**. Everything here is
scoped to that format. Best-ball and DFS findings do not transfer cleanly (see
§8), and importing them is the most common way smart people optimize the wrong
objective.

This skill is built from a multi-agent research pass on 2026-08-16. Every number
below traces to a source in `references/evidence.md`. Claims marked UNVERIFIED
were not confirmable against a primary source. Do not launder them into
confident advice.

## The playbook governs every judgment call

**`~/Exobrain/Areas/Adventure & Creativity/Fantasy Football/Fantasy Football Playbook.md`**
is the decision document for the current season; this skill is the evidence
behind it. Before any judgment call (a lineup, a start/sit, a waiver claim, a
drop, a trade offer or response, an IR move, a streamer, advice to Alex), open
the playbook and apply its rule for that call. Cite the rule you applied. If
the playbook has no rule for the situation, decide from the evidence here,
then **write the new rule into the playbook** in the section it belongs to,
so the next call does not have to reason from scratch. When the two disagree,
the playbook wins; if that is because the playbook is stale, fix the playbook.
Mark a rule that one situation produced "(one case)": of the rules added
from 09-13 to 10-14, about half were used again within three weeks (rule
inventory R146, checked 2026-10-15), so a one-case rule is the first
candidate for removal at the next inventory.

**When a rule changes, the old one is data, not clutter** (Alex, 2026-09-17:
"the corrections themselves can serve as useful data for future versions of
you, so we don't re-tread territory"). Before rewriting any rule, read the
playbook's *Corrections ledger* to see whether the ground has been covered.
When you do change one: put the current rule on top where it lives, add a
ledger entry (what it said, what falsified it, what it says now, the lesson),
and leave a one-line pointer at the rule. Never layer the superseded text
under the new text, and never delete it.

Where each call lives in the playbook:

| Call | Playbook section |
|---|---|
| Lineup, start/sit, flex, questionable starters | *The variance rule*; *The strategic thesis* rules 1-3 (never a zero, the `d_net` swap rule, the idle week) |
| Waiver claims and drops | *Waivers: reverse standings, resets weekly*; *The strategic thesis* rule 4 (the roster is valued for weeks 16-17) |
| Trades, offers in or out | *Trades* (no new proposals); every trade action is Alex's tap (`fantasy/routines/COMMON.md` rule 3) |
| IR, handcuffs, K and D/ST streaming | *Roster management*; handcuffs and injured stashes in *The strategic thesis* rule 4 |
| The season objective and how to weigh a week | *The strategic thesis: play for the bye*; *Set expectations first* |
| Current roster, pending claims, pending offers | Live from `ff roster` and `espn-tx pending` (the playbook keeps no roster-state paragraph since 2026-10-15) |
| What has already been decided and why | *Season log* (newest first) |
| What is still unknown | The "Test (pending)" line at each untested rule; *Open questions* |
| League settings when a tool and memory disagree | *League at a glance* (the note wins) |
| A leaguemate's tendencies, who is engaged | *League observations* (current read on top of each thread; tiers from `league-scan`, needs and behavior live from `rival-scan`); the joke-first rule is in `fantasy/routines/chat.md` rule 8 |
| Who else wants a player, whether a claim lands | *Waivers* (contested for breakouts, nearly never for drops; a free agent is a race); the odds per player from `rival-scan` |
| Whether a rule has already been tried and overturned | *Corrections ledger* (Was / Falsified by / Now / Lesson, newest first) |
| The week's 50%/90% forecast and the Tuesday review | *Weekly forecast and review*; the *Season log*, where each `### Week N` section opens with the generated Forecast and Review blocks |

## Live league data

**Read what is already pending before you touch ESPN at all** (Alex,
2026-09-20: "any time you touch ESPN, you should check for all our current
pending actions"). A claim, a trade offer or a lineup move already in the
queue is *current state*, and answering without it produces confident advice
to do a thing that is already done. Every `ff`, `espn` and `espn-tx` run now
prints the pending banner to stderr unasked, so this is enforced rather than
remembered; `--no-pending` turns it off and nothing routine should pass it.
Read the banner before you reason, and read the playbook's Season log for the
reasoning behind whatever it lists.

The enforcement exists because the prose version of this rule was already in
the skill and got skipped three times in one evening, twice by re-deriving a
Bryce Young claim that was sitting in the queue. Treat a precondition that
depends on remembering as a precondition that will be missed, and move it
into the tool.

**Read the other twelve teams every time, too** (Alex, 2026-10-22: "We want
to play chess when everyone else is playing checkers"). The same banner now
carries a LEAGUE block: each rival move in the last 48 hours and any trade in
its veto review (`espncli.client.league_lines`, cached 10 minutes). It is in
the banner for the reason the pending block is. Before any judgment call,
also run `fantasy/bin/rival-scan --brief`. For a waiver, trade or opponent
question, run the full `rival-scan`. What it gives, and what the 2026 record
says (measured 2026-10-22, weeks 1-7):

- **What ESPN shows and hides.** Shown: every team's executed adds, drops,
  trades and lineup moves (the activity feed); every processed claim, failed
  ones included, so after each run we see who else claimed whom; trade votes
  with the voter; a trade that two teams accepted, during its 24-hour veto
  review. Never shown to any client: another team's open claim or open
  offer. So never say a rival "will" claim a player. Say which rivals need
  the position and what the record says.
- **The wire is contested for breakouts only.** 2 of 68 dropped players were
  claimed off waivers by another team, and 3 of the 26 players claimed drew
  more than one claim (Spencer Shrader drew 8). We pick 13th while we lead, so a
  recycled drop is nearly always ours and a breakout nearly never is. The
  odds for each player on waivers are in `rival-scan`'s wire. The lineup
  routine records them before each run (`--record`) and the Tuesday routine
  scores them (`--settle`). The base rate adds one claim and one non-claim,
  so 0 of 11 reads as 1 in 13, never as 0.
- **A free agent is a race.** It goes to whoever files first. The Titans D/ST
  cleared our gate on the 10-21 4:04 PM banner and went to a rival with a
  D/ST need at 11:48 AM the next day. A routine files a free-agent PASS in the
  same run, and the roster-watch banner names the rivals with the same need
  (`rivals_needing`, from the last `rival-scan` build). roster-watch files
  every gated swap itself (Alex, 2026-11-01, after a rival took Ryan Flournoy
  while two banners waited): free agent or waiver claim, any position, drop on
  our bench or IR and not in a pending row, QB/TE/K/D/ST like for like. Each
  one first goes to a headless Opus 5.6 run of this skill (`opus_review`),
  and only a FILE verdict files. A HOLD becomes a Do it / Skip banner with the
  reason, except an RB or WR swap worth less than 0.25 title points on the
  absence model (`espncli/depth.py`), which is logged with no banner. A
  filed swap's banner carries Undo.
  `rival-scan --settle` counts how often a rival takes an unfiled free agent
  first, which decides whether the lane widens.
- **Needs are computed, not guessed.** For each team: the starter holes this
  week and next (bye, OUT, IR, empty) and the bench cover for each. A covered
  hole is a lineup fix, and an uncovered one is a need from the wire. That
  list says who competes for a position.
- **Behavior is counted.** Adds, K and D/ST streams, claims won and lost,
  weeks with a lineup move, lineups set in advance, the weekday and hour band
  in which a manager acts, and last seen. ESPN lets a manager set a lineup
  for a future week (a `lineup_plan` row; FUTURE_ROSTER in ESPN's terms) and
  carries it out at that week's Tuesday 2:00 AM rollover. Those feed rows
  have no client platform, ESPN logs them under our member id, and they are
  `auto`; the plan counts at the time the manager made it (one manager set
  weeks 2, 5-12 and 14 on 09-12). A pre-set lineup does not react to
  injuries unless the manager comes back, and the opponent line says so.
  Engagement tiers and fix rates stay `league-scan`'s.
- **The opponent's holes are already priced.** `espn check` covers them at
  the league's measured capture rates for the hour of the week (the kickoff
  view). `rival-scan` adds last seen and, for each open hole,
  the free agent who fills it against the next best (`denial_pts`). A denial
  add is untested: it must clear the waiver gate like any other move.
- **A rival's lineup for a later week is readable now.** `espn team --team
  NAME --week N` shows the lineup ESPN will start at that week's rollover,
  plans included (Namaslay's week 11 lineup, set 09-12, starts an RB on
  bye). It changes if the manager comes back, so it is a read, not a fact.
- **The Scorebug app's WIRE tab** shows the same read: every team's history,
  our pending moves with their odds, trades in review (with a push to the
  phone when one appears), the waiver order with needs, and the brief.

`fantasy/bin/ff` in the harness reads the real league over the ESPN API
(read-only). Use it before answering anything that depends on current state:

- `ff standings` — table with the bye (top 2) and playoff (top 6) cutlines
- `ff roster` — Chaos Legion's current roster
- `ff raw --views mMatchup,mRoster,kona_player_info` — raw API for new features
- `ff refresh` — re-pull ESPN cookies from Chrome when auth expires (401/403)

`fantasy/bin/espn` (added 2026-09-07) is the in-season sibling: same
credentials, same read-only invariant, plus ESPN's public NFL API. It is the
weekly routine in §4 made executable, so reach for it before reasoning from
memory or opening the site:

- `espn check` — the pre-kickoff checklist: OUT/IR/bye/questionable starters,
  empty slots, the best bench fix for each, bench players out-projecting a
  starter, lock order, and the projected margin with the variance rule
- `espn matchup` — both lineups with weekly projections and actuals, margin,
  favorite/underdog call (§4 variance rule needs this number first)
- `espn fa --pos RB --sort trend` — the wire with projection, %owned, 7-day
  ownership change, ADP; `--waivers` for players still in the 1-day window
- `espn stream --pos DST|K` — free-agent streamers with the opponent's (D/ST)
  or own (K) implied total from the spread and total, plus weather/dome
- `espn player <name>` / `espn news <name>` — card with ownership, weekly log,
  and Rotowire news; use `player` before any trade or waiver opinion
- `espn teams` — standings **with waiver priority** (the number that matters
  in a reverse-standings league) and move counts per team
- `espn activity` — who added/dropped whom (leaguemate tendencies for the
  playbook); `--pending` for claims in flight
- `espn draft --picks` — the live pick feed and post-draft recap, `--mine`
- `espn nfl` — the slate with kickoffs in Central time, lines, implied totals
- `espn injuries` — the NFL report scoped to the roster by default
- `espn scoreboard` (every game of the week with the lineup model's means
  and win odds, the same model as `espn check`), `espn schedule`,
  `espn settings`, `espn raw`
- `espn corrections [--week N]`: ESPN's stat corrections in this league's
  points, the team and slot that held each player, and a decided result that
  they change. The Tuesday routine runs it with `--new`, which shows each
  correction one time.
- `espn chat [--unanswered]` reads the league chat and the DMs. The two are
  handled differently, and `bin/chat-watch` sorts them every 10 minutes.
  A **league-wide** message may be answered unattended, as a draft through
  `fantasy/bin/chat-draft` (draft, banner, Alex taps Send / Rewrite / Skip);
  `chat-draft list` shows what is waiting on him. A **direct message** never
  is (Alex, 2026-09-20): the watcher escalates it instead, with a Discord DM,
  a banner, and a MIST Console chat titled `Fantasy DM: <team>` seeded with
  the thread, so the reply gets decided with him. Same treatment for anything
  from a manager we have a trade in flight with. `espn-tx chat` posts
  directly and is for interactive sessions only, which is what one of those
  Console chats is: draft there, send when Alex says so. ESPN caps a post near
  240 characters and longer text goes out as several posts, so when Alex
  asks for one message, write it under the cap and pass `--single`, which
  refuses rather than splits.

Every subcommand takes `--json`, so new analysis scripts should consume that
rather than re-implementing the API. Credentials live in the gitignored
`fantasy/espn-credentials.json`; details, the known two-teams-one-account
quirk, and the ESPN API gotchas (which host 403s, which view accepts
`filterIds`) are in `fantasy/README.md`. Neither tool writes to ESPN. Extend
them (TD-regression scan, trade-log-vs-standings study) rather than scraping
the site by hand.

**The scans (added 2026-09-20, all read-only, all `--json`)** sit on top of
`espn` and are what the routines reach for first:

- `fantasy/bin/volume roster|fa --pos RB|league --flag BUY|player <name>` —
  the in-season opportunity feed (nflverse via nflreadpy, a day behind):
  targets, target share, WOPR, carries, weighted opportunities, snap share,
  last week's role move, BUY/SELL (volume rank vs points rank at the
  position) and ROLE-UP/DOWN flags. **"Rank by volume" means this tool.**
  `volume build --fresh` on Tuesday. (It no longer writes per-player spread
  multipliers: spread is not a stable trait, measured 2026-10-15)
- `espn check` / `espn matchup` report `win`, the kickoff view: P(win) for
  the lineups that will play, not the lineups as set now. The model draws
  who is active (a questionable player at the measured `p_play`, a player
  whose tag is the last game's at the measured `carry` cell, a player
  with no tag at the measured hazard) and what each manager does before the
  locks (the league's measured capture rates for the hour of the week,
  `horizon`). It prices each pair of lineups from each unlocked starter's
  `mean`, 0.75 of the betting market's `market` and 0.25 of ESPN's
  projection, with a variance-matched spread by position and tier and
  same-game correlations; locked players are banked. `win_set` is the same
  model on the lineups as set now, with a rival's holes at that manager's
  bye fix rate (`opp_fix`); the two numbers are equal after the last lock.
  If the JSON carries `horizon_error`, the kickoff view raised: `win` is
  then the lineups as set, the swaps and the fills are as before, and the
  fault needs a repair in an interactive session (`cli.kickoff_or_error`;
  `research/kickoff_clock.py --week N` runs the view through a simulated
  week). Say so when you quote the number.
  `swaps` (every swap with a positive `d_net`, best first; apply at `d_net`
  +1, at this week's exchange rate from `--leverage`) reads `win_set`.
  `opp_problems` names the rival's holes, and `win_if_opp_fixed` /
  `win_if_opp_unfixed` are the two ends (the rival sets the best lineup, or
  changes nothing). Never move `win.p` by hand. Checked on 8,735 Sleeper
  matchups stated from the lineups carried into the week: favorites stated
  at 0.627 won 0.622, and the mean change to kickoff was zero
  (`fantasy/research/horizon_backtest.py`). The as-set model is calibrated
  to about a point per decile on 58,779 matchups scored on the lineups that
  played. The
  variance rule is a number; the fill for a problem slot is chosen by it
- `fantasy/ffmodel/`: the models under the tools, built from raw data
  (2026-10-15; its README holds every measurement): `nflraw` (league
  scoring on nflverse box scores, equal to ESPN to the decimal), `props`
  (the sportsbook player props ESPN keeps for every game since 2024),
  `market` (points implied by those lines: ties Sleeper, beats ESPN out of
  sample), `corr` (same-game correlations: QB and his WR1 +0.39, a D/ST and
  the QB it faces -0.48), `score` (the weighted interval score and the
  landing slices), `injury` (P(play) and points when playing, by status and
  practice, 2016-2025), `carry` (the chance to play the next game when a tag
  is the last game's, 2020-2025), `hazard` (the chance that a starter with no injury
  tag does not play, before and after the final report, 2016-2025),
  `fpranks` (FantasyPros' accuracy method as an outside
  judge; Sunday snapshot, Tuesday score) and `role` (a Bayesian opportunity
  model that added nothing to the blend and stays a research artifact).
  Backtests of any rule start from `nflraw` (`fantasy/research/` holds them),
  not a re-scored CSV
- `fantasy/bin/swap-scan`: the waiver gate, `(add - drop) x horizon` (weeks
  left plus weeks 15-17 at their weight) against 1.0 point a game
  (backtested 2026-10-15; it was 2.5), a bench QB/TE drop priced on the
  starter's byes plus the measured 13% injury share,
  never a second QB/TE, Sleeper 24-hour adds as market heat, volume flags as
  the role condition, bye holes two weeks out
- `python3 fantasy/research/playoff_absence.py tree`: the roster against the
  measured absence rates (a starter healthy in week 10 is missing in week 16
  at 15.6% and in week 17 at 18.2%): each starter's failure mode and the
  value of one more point at each bench place, in title points
- `fantasy/bin/stash-scan`: injured free agents priced as playoff stashes
  (return odds 0.53, return factor 0.89 on IR and 0.66 otherwise, against the
  starter each would replace, over the `--leverage` weights); `--banner`
  offers an IR-slot PASS once. The Tuesday routine runs it from week 9
- `fantasy/bin/playoff-scan`: our lineup and the wire priced on the playoff
  weeks alone, in title points. `--trades` adds the trade market before
  the deadline. Use it once the bye is safe: a rest-of-season rate hides a
  bad matchup in weeks 16 and 17. The Tuesday routine runs it from the
  week the bye odds reach 95%
- `fantasy/bin/stream-scan`: the D/ST (our opponent implied 4+ points
  above a free agent's opponent, ranked by the line) and K (a free agent's
  offense 6+ above ours, fair weather) gaps, both backtested 2026-10-15,
  plus K/D/ST byes ahead
- `fantasy/bin/league-scan`: per manager, zeros started, bench points left
  per closed week, VS-PROJ (the lineup against ESPN's projected best), the
  bye-hole fix rate, an engagement tier, adds, and trade offers answered. A
  team's week counts only when it had a game (13 teams, so one is idle each
  week, and an idle manager sets no lineup);
  plus an integrity block (drop-to-pickup chains, league-manager moves). The
  opponent model and the collusion check
- `fantasy/bin/rival-scan [--brief] [--record] [--settle] [--team NAME]`:
  the other twelve teams now (above, under *Read the other twelve teams*):
  needs, behavior, the wire's claim odds, the opponent, the bye race, the
  trade market. The logic is `espncli/rivals.py`; the normalized league log
  is `espncli/league_log.py`, and its JavaScript twin in the Scorebug Worker
  is `fantasy/scorebug/wire.js` (`test_wire.py` holds the two equal)
- `python3 fantasy/trade_scan.py --json [--min-gain 10]` — every 1-for-1
  and 2-for-1 the other side does not lose on its own screen, priced in
  title and bye odds; `python3 fantasy/season_sim.py --json`: bye odds on
  the results so far, as a band over tau 4-12, with team strength drifting 6
  points a week (measured on 857 real Sleeper leagues, 2026-10-15), and our
  win odds in every remaining game (`weekly`). Each future week takes off
  the players on a bye or under an injury tag, with the wire filling an empty
  slot (roster-watch's `bye_hole_events` files that fill for the current
  week, after Opus review). Quote its expected-wins and final-record line as printed; do not
  redo that arithmetic in prose. `--this-week` plays the first
  unplayed week from the lineup model (`espn scoreboard`'s means and
  spreads) instead of team strength; it does not write the outlook files,
  and before the Friday report its injury prices read Wednesday's practice
  line. Both value rosters on `espncli.value.ros_rate`, the one
  in-season currency (before week 5 half prior, half weekly projection; from
  week 5 0.45 weekly projection, 0.35 prior, 0.20 PPG, backtested
  2026-10-15), because ESPN's `season_proj` alone prices August

**Writes go through `fantasy/bin/espn-tx` and nothing else** (added
2026-09-07): `ir`, `move`, `swap`, `plan`, `claim`, `pending`, `cancel`.
`plan "In" --for "Out" --week N` sets a later week's lineup with ESPN's
FUTURE_ROSTER, which ESPN carries out at that week's Tuesday rollover (the
2026-10-04 reading that a later week cannot be written was about ROSTER
writes only; playbook *Corrections ledger*, 2026-10-22). A plan stores the
whole lineup: at its rollover it undoes every change made after it, and it
carries into later weeks until another plan changes them. So no routine
plans our lineup ahead (Alex, 2026-10-22): the watchers fix holes before
every lock, and a plan would only add those two effects. Use `plan` for a
one-off Alex asks for. It verifies every
write with a read-back and exits nonzero when the roster or the pending list
does not show the change. The one exception is chat in the Scorebug app
(`fantasy/scorebug/`): a message Alex types and sends there goes out through
the Worker, with the same endpoints and the same read-back check. MIST never
sends through the app; drafts and replies still go through `chat-draft` and
`espn-tx chat`. Use it when Alex asks for a lineup move or a claim;
never bolt writing onto `ff` or `espn`.

**Every week is forecast and then reviewed (Alex's instruction, 2026-09-17).**
`fantasy/bin/forecast dossier` assembles the evidence (three projection
sources, ESPN, Sleeper and CBS, unit-normalized per position plus the market's prop-implied
points, consensus and spread, season logs,
injuries, Vegas totals, historical actual/projection quantiles by position
and tier, a mechanical baseline, and the lineup model's win probability
and totals); MIST writes the 50% and 90% intervals for every rostered
player, both totals and the standing, each with a `why`, and files them with
`forecast record`, which adds the model's win probability (the kickoff view)
and refuses a stated one; Tuesday's `forecast
settle` scores MIST and the baseline against reality and `forecast history`
keeps the coverage table, the weighted interval score, where results landed
inside each forecast, and the closing line value of MIST's leans off the
market (a lean that the line does not later follow is a guess). For the win
probability it prints the Brier score by time point and the drift from the
filed number to the first lock, from the odds that `bin/lineup-watch` logs
(`fantasy/espncli/oddslog.py`); a calibrated forecast has a mean drift of
zero. Three constraints from Alex: ESPN's number is one
vote, never the model; the intervals are MIST's judgment, never the
baseline's; and the win probability is computed, never judged or adjusted
by hand (2026-12-14). The playbook's *Weekly forecast and review* section holds the
rule; the Season log is grouped by week and each week's section opens
with the generated Forecast table and Review scorecard (`forecast
playbook` regenerates them; commentary goes in via `forecast note`).

**One switch stops or starts all of it: `fantasy/bin/season` (2026-12-28).**
If `season is-on` exits nonzero, the season is off and the next three
paragraphs do not apply: no watcher, routine, cloud fallback or Scorebug
operates. Only `standings-post`, the Tuesday chart in the league's Discord
channel, stays on (Alex, 2026-12-28). The CLIs read ESPN on request. Do not
load one job by hand. Run
`season on`, then set the four cloud routines on with the RemoteTrigger tool,
because that change needs an approval. `season status` reads each part from
its own source. Details: `fantasy/README.md`, *The switch*.

**The season runs on autopilot (since 2026-09-07).** Two launchd watchers
(`lineup-watch --fix`, `roster-watch`, the latter also bannering the waiver
and streaming gates) and the Opus 5.6 routines (`fantasy-lineup` daily, Sunday
10:40 AM and 2:35 PM after the inactives post, `fantasy-tuesday`,
`fantasy-incident` on demand) run the playbook's in-season protocol; the prompts are in
`fantasy/routines/` and each run invokes this skill first and writes back to
the playbook. In an interactive session, do the same: invoke this skill, read
the Season log before advising, and record decisions there. Do not build a
second scheduler; change the prompts or the watchers.

**When the Mac is off, the cloud takes over (since 2026-10-18).** The
`fantasy-hub` Cloudflare Worker keeps the Mac heartbeat (`bin/cloud-sync`,
called by `lineup-watch`). When it is 35 minutes stale, the Worker runs
`lineup-watch --fix` and `roster-watch` on GitHub Actions (private repo
`BaesTheorem/fantasy-cloud`), and four cloud Claude routines on Opus 5.6 stand
in for the Mac routines, following `fantasy/routines/CLOUD.md`. Cloud
notifications are Discord DMs. Cloud edits to the playbook come back as
fast-forwards when the Mac wakes; a `.cloud` copy next to the playbook means
both sides changed it and it needs a merge. When the cookies change on the Mac, `cloud-sync` redeploys the Worker by
itself. Design and limits:
`fantasy/cloud/README.md`.

**The lock-window watcher is already running** (`fantasy/bin/lineup-watch`
under launchd `com.exobrain.lineup-watch`, every 15 minutes, since
2026-09-07): it pings Alex only when a starter with a problem is inside 75
minutes of locking, plus a final call at 20. With `--fix` it repairs problem
slots and, since 2026-11-05, applies any swap at `d_net` +1 or more (never a
bench player in a pending trade). A slot does not score, so the job arranges
them (2026-11-11): FLEX holds the starter who locks last, and a bench player
who cannot play a starter's slot enters through FLEX when the FLEX player
can take that slot (`espn-tx swap` makes the three moves in one
transaction). Do not build a second one; if the
rules need changing, change that script.

## Matchup promo video

A 59-second broadcast-style promo for the week's matchup (first one: week 9, 2026-11-04). The animation kit (`~/Documents/claude-animation`) renders it.

1. `python3 fantasy/promo_data.py --out ~/Documents/claude-animation/src/promo/data/matchup.json --assets ~/Documents/claude-animation/assets/promo/logos`
2. Pick the clips in `src/promo/data/clips.json` (GIPHY ids). Look at each candidate on a contact sheet before you use it. A title such as "National Football League GIF by NFL" does not tell who is in the clip, and the GIFs of a traded player show the jersey of the previous team (use the ESPN headshot then).
3. Start `bin/promo-fetch`, then `node render.mjs --page=promo.html --fps=30 --frames --workers=2 --framesdir=out/frames_promo`, then mix the sound with `bin/sfx-mix src/promo/promo.sfx.json`. The cue sheet comes from `src/promo/sfx_sheet.py` (hits placed on the downbeats in `music.json`). Edit the generator, not the JSON.

The pace is set in `src/promo/music.json`: each shot's length in bars. Two bars (about 4 s) was too fast to read, so text-heavy shots get three or four. Music that reads as "football" is a bright, major-key brass anthem with drums; the current track is Victory News (Sonican, Pixabay). The storylines in `src/promo/shots.js` (S8 to S11) name this week's players. Write new ones for a new week. The data and the output name leaguemates' teams, so they stay in gitignored folders.

## Draft mode: the autopilot

`fantasy/draftbot/` drafts a full roster in the ESPN draft room against a ranked
board. Where `ff` is read-only by invariant, **this one writes** — it clicks the
draft button. Keep that boundary intact; never add pick-making to `ff`.

**Never be in the per-pick loop.** The clock is 30 seconds in mocks and 90 live,
and bot teams pick in about a second. A round trip out to Claude costs 20-60
seconds and can never keep up. So the agent runs *inside* the ESPN page on a
250ms timer and picks in milliseconds; supervise **between** picks, not during
them. This is the whole design, and violating it is how the first attempt failed.

```sh
python3 driver.py &     # holds a logged-in browser; reads url.txt
python3 arm.py board    # rebuild vor.json -- do this the MORNING OF the draft
python3 arm.py arm      # inject and start the autopilot
python3 arm.py queue N  # fill the ESPN queue (autopilot also self-fills)
python3 arm.py status   # roster counts, picks made, recent log
python3 peek.py         # the actual roster with byes; safe mid-pick
python3 arm.py off      # stop picking, leave the queue as a floor
python3 watch.py        # stream picks, one event per line
```

`arm.py` and `watch.py` share one command channel — **never run both at once**,
they race on `result.json`. `state.json` is written independently, so read that
for a race-free look at the room.

### Pre-draft checklist, in order

Everything must be armed and tested **before** the room opens. Building it
against a live clock is how picks get lost.

0. **The draft-morning sequence is one command**: `fantasy/bin/draft-morning`.
   It runs, in the only order that works (each step consumes the one before
   it, so running by hand out of order builds the board on stale sources):

   ```
   ff draft            # draft date/status straight from ESPN
   ff schedule         # idle week per team; warns if Alex's is not week 8
   ringer_board.py     # re-pull the Ringer board
   examiner.py --refresh   # re-pull FantasyPros ECR
   opportunity.py      # 2025 volume + BUY/SELL flags
   vor.py              # build the board
   signoff.py status   # THE GATE -- the script stops here if it fails
   tier_sheet.py       # regen draft-sheet.html with flags
   consensus.py        # refresh the post-draft judge (firewalled from the board)
   ```

   The gate exits nonzero while any board-vs-ECR divergence is unsigned. Alex's
   standing rule (2026-08-24): **no counter-consensus pick reaches the draft
   without a signed thesis.** Source drift overnight can surface new
   divergences (six appeared between 08-24 and 09-02); each gets
   `signoff.py keep --thesis` (registers the bet in the ledger) or `correct`
   (re-slots to consensus). Then run the script again, so the board is rebuilt
   on the signatures. **Check the sign of the gap before reaching for a
   disposition.** `signoff.py` computes `gap = theirs - ours`, positive meaning
   our board is *higher* on the player than consensus. A BUY flag from
   `opportunity.py` argues the player is *underpriced*, so it only supports
   `keep` on a **positive** gap. On a **negative** gap the board is fading a
   player the volume evidence says to buy, and the coherent disposition is
   `correct`. (Corrected 2026-09-06: this line previously read "a BUY flag is
   exactly the kind of thesis a keep wants" with no direction test, which would
   have signed Irving and Robinson as bets against our own overlay.)
   Alex signs; MIST never signs for him.

   Also that morning: second-screen `draft-sheet.html`, start `driver.py`,
   arm before the room opens. **After the draft, before navigating away**:
   `draftbot/grade.py --judge both` (practice leagues 404 later; the live
   league keeps) and `examiner.py --live` for the audit trail.
1. **Be in the draft room before it opens.** Absence is not falling behind, it is
   ESPN drafting your whole team. It made 73 picks in ~90 seconds on 2026-08-24
   because every team was flagged AUTO. Entering clears the flag on *upcoming*
   picks only; what is already drafted is gone.
2. **Exactly one connection per team.** If the bot drives, Alex must not open the
   draft room in his own browser, or ESPN bumps one session with "Duplicate
   Connection" and the bot goes blind against a frozen board. He reads the
   supervisor's feed and never touches the bot's window (*Live-draft rules*).
3. **The queue cannot be preloaded.** ESPN silently ignores queue clicks before
   the draft starts — the click lands and nothing happens. The autopilot fills it
   in the first seconds after the clock starts, and only while not on the clock.
4. Confirm `arm.py status` reports the right round and a nonzero valued count.
5. **Arm once, before the room opens.** Re-arming mid-draft wipes the in-page log
   and pick history (the roster is read from the page, so nothing real is lost,
   but the diagnostics are).
6. A **practice draft can be paused** from the League Manager tab, which makes
   mocks the place to fix things. The live draft will not wait.

### Live-draft rules (2026-09-07, slot 3, 16 for 16, #1 of 13 under both judges)

- **Nobody touches the bot's window, ever.** A refresh throws the autopilot
  away and the page looks healthy afterwards. The supervisor re-arms on a
  missing autopilot now, but the window should be hidden before the room
  opens. Alex reads the supervisor's feed (MIST relays it), nothing else.
- **`supervise.py` is the only channel owner from the room opening to the
  last pick.** Anything else that needs an eval (a queue fix, a DOM probe)
  pauses it with `SIGSTOP`, runs, and `SIGCONT`s it; two writers race on
  `result.json`. Restarting the supervisor is safe at any time.
- **The queue floor is filled RB/WR/TE/QB.** ESPN drafts the top of the queue
  on a missed clock. Check the head of the queue before the room opens.
- **The league API is blind during a live draft** (zero picks, empty rosters
  until ESPN marks it done). The room's Pick History panel is the live source
  and the supervisor reads it into `room_picks.log`; `recap.py` turns that
  into the playbook record. `grade.py` clicks the tab, so it is post-draft
  only.
- **The room's K/D/ST run can start in round 7.** The round-11/13 rule still
  landed the best remaining at each; one room is not evidence to move it.
- **Post-draft, in order:** `grade.py --judge both`, `examiner.py --live`,
  `recap.py`, pull `mDraftDetail` for the autopick flags, write the vault
  record, register the counter-consensus picks in the ledger.

### It scores on value over replacement

Fixed on 2026-08-24, replacing raw board rank. Rank compares a player to the
whole field; a pick is decided by how much better he is than the man you could
have at that position anyway. Ranking on the field is why the first two mocks
took a QB in round 4 and never took a tight end.

`fantasy/vor.py` splits the work by what each source is good at. **The Ringer**
decides *who* is the best player at a position; **ESPN's 2026 projections**,
which come back already scored in this league's full-PPR settings, decide *how
much* a WR3 is worth against an RB5. Value is the player's slot on his position's
projection curve minus the replacement slot (QB13, RB30, WR34, TE14 — starters,
flex weighted to WR).

This reproduces §3's positional rules without hand-tuned constants, which is why
it is the right fix:

- **QB waits by itself.** The curve is a cliff at Josh Allen then nearly flat:
  QB2 to QB10 spans only 30 points across a season. No "don't draft a QB before
  round N" rule is needed, and none is used.
- **A tight end finally competes.** The elite TEs price near 83 VOR against a
  14th TE who is dreadful, so one gets taken while one still exists.
- **The receiver lean falls out of the curve** rather than a bonus constant.

Byes are a tiebreak only, never a reason to reach: a small penalty for stacking a
week already on the roster, and a small bonus for Week 8, free because the league
has 13 teams and Alex's idle week is 8.

**Rebuild the board on draft morning** (`arm.py board`). Both inputs move through
the preseason, and `vor.json` is gitignored derived data.

**What it already models, so nobody rebuilds it:** value over *next available*
(`vona` in `autopilot.js`): a player who will survive to the next turn on ESPN
crowd ADP is his own floor, so the pick goes to the man who will not. That is
the "what will still be there" half of a snake draft, at the crowd-average
level. Two mock-tested refinements lost under measurement and are parked:
survival curves (`sim.py --policy survivalFloor`, a wash at 312 rooms) and
the elite-bias shrink (`VOR_BIAS_STRENGTH`, worse under the consensus judge).

**Still open:** replacement level is static, so late in a draft it understates
how thin a position has actually become; there is no tier awareness (the sheet
has tiers, the bot does not); and the opponent model is crowd ADP, not this
room's tendencies.

### The judge is not the board

`grade.py` scores rosters on the same projections the board drafts from, so
alone it measures execution, never board error. The fix is standing:

- **Grade every drafted room twice**: `python3 fantasy/consensus.py` (CBS +
  FFToday full-PPR averages; FFToday `LeagueID=190` is full PPR) then
  `grade.py --judge both`. Read the **rank gap**; ~0 is robust, large positive
  means the board flatters us. First measurement (2026-08-24): our #3 was the
  judge's #8, driven by the Barkley call and a WR tail our board rates 14-28
  positional ranks rosier than consensus.
- **FIREWALL: `vor.py` never reads `consensus.json`.** A judge the drafter
  ingests stops being a judge.
- **Register disagreements, settle with reality**: `fantasy/ledger.py` holds
  board-vs-consensus calls as predictions; `ledger.py settle` scores them with
  actual ESPN season points weekly in season. Only settled results may change
  how the board is built.
- **The elite-bias correction is parked at strength 0** (`VOR_BIAS_STRENGTH`
  in `vor.py`): shrinking elite projections toward published reality graded
  worse under the consensus judge because all projection sources share the
  same elite optimism. Only the ledger can justify enabling it.

### Verification discipline

Measure the **result, not the action**. Two bugs shipped because success was
checked at the wrong layer: a pick logged "Mike Evans" while drafting a different
player, and a queue filler reported 21 adds when ESPN had accepted zero. Both
reported intent.

- Confirm the **roster count grew** after every pick, never that a click fired.
- Take each player's name from **that row's own player anchor**, never by scanning
  page text for a name. Both earlier schemes (walking a fixed number of parents,
  then matching names across a blob of text) resolved rows to the wrong player.
- **Log the size of the board actually scored on every pick.** ESPN's table keeps
  only ~32 of ~190 rows in the DOM and `innerText` returns '' for anything without
  a layout box, so the bot silently scored a pool of 1 to 19 players and called it
  the board for two mocks. One `board=N` in the pick log would have caught it on
  the first pick. **Use `textContent`, and sweep ESPN's position filter** so every
  position's best available players are in the window by construction — otherwise
  a kicker, ranked past 200, is never visible and the last round finds no
  candidate.
- When a check's failure mode is a quiet zero, **run a known-good fixture through
  it**. A kicker count silently read 0 forever because there is no word boundary
  between the `3` of `TE2/3` and the `K` in the run-together limits string.
- **Any metric that is quietly a subset is the dangerous kind.** A pool of 19 and
  a pool of 190 both produce a confident pick and a plausible-looking roster.

## The living document

**`~/Exobrain/Areas/Adventure & Creativity/Fantasy Football/Fantasy Football Playbook.md`**

That note is the operational source of truth for the current season. **Read it at
the start of any fantasy task and again before every judgment call** (the
section map is at the top of this skill), because it holds the current state
(league observations, the season log; the roster and pending moves come live
from `ff roster` and `espn-tx pending`) and the decided rules that this skill
deliberately does not duplicate.

**Keep it current.** Write back to it whenever something is learned or decided:

- Draft date or slot gets set, or any league setting changes
- A draft happens (record the roster and the reasoning)
- A rule here meets reality and does not survive (correct the rule in the note,
  do not just log the outcome)
- Anything on its **Open questions** list gets answered
- A useful observation about a specific leaguemate's tendencies
- Weekly decisions worth remembering, in the **Season log**

Update its `updated:` frontmatter field when writing. This skill holds the
durable evidence; the note holds this season. When the two disagree about a
league setting, the note wins.

The research report behind all of it is
`~/Exobrain/Research/Fantasy Football Winning Strategy.md`.

The 2026 season is measured in `2026 Season Retrospective.md`, next to the
playbook: what the draft, the roster moves and the lineup calls were worth for
all 13 teams, and 13 tests for 2027 (R1 to R13), each with a prediction that
can fail. Read it before any rule change for 2027, and run R1 and R3 before
the draft, because both change the board.

---

## 0. Alex's league: "Roll for First Down" (full settings, 2026-08-16)

Mirrored in the playbook note above. If a setting changes, fix it in **both**, and
treat the note as authoritative.

ESPN, run by a friend of Alex's (name in the playbook note, not here).
**13 teams** (12 until 2026-08-23), **snake, full PPR head-to-head points.**
Live draft targeted for Labor Day weekend 2026; **check `ff draft` for what
ESPN actually has set**. **Draft order randomized one hour before the draft**,
so slot cannot be planned for. **90 seconds per pick.**

| Setting | Value |
|---|---|
| Roster | 16 (9 starters, 7 bench, 1 IR) |
| Starters | QB, RB, RB, WR, WR, TE, FLEX, D/ST, K |
| Position maximums | RB 8, WR 8, QB 4, TE 3, D/ST 3, K 3 |
| **Waivers** | **Reset weekly to inverse order of standings. NOT FAAB.** 1-day period |
| Regular season | 14 weeks, 1 week per matchup, **no tie breakers** |
| **Idle weeks** | Odd team count, so one team sits each week. **Alex's is Week 8** (`ff schedule`) |
| Playoffs | **6 of 13 teams**, all rounds 1 week (weeks 15/16/17), **top 2 get byes** |
| Seeding tiebreak | Total points for |
| Reseeding | Off |
| Keepers | None, either year. Pure redraft |
| Trades | No limit, deadline Dec 2 2026, 1-day review, **5 votes to veto** |
| **Lineup protection** | **OFF** |
| Lineup locks | Individually at each player's gametime |

### The two settings that matter most

**1. The first-round bye is worth about 8 points of title odds** (measured on
the real league, 2026-10-15, `season_sim.py --leverage`; 13 on 10-14 before
the measured drift). All playoff rounds are one week, so a bye removes one
elimination game. Chaos Legion placed at seed 1 or 2 wins the title about 27%
of the time and at seeds 3-6 about 18%.
Quote the points, never a ratio: the ratio is 1/p, so the stronger the team,
the smaller it gets (1.5x in the simulator, nearer 1.8x in 504 real Sleeper
leagues, where the better seed won only 52.6% of playoff games). Seed 1
against seed 2 is worth at most about 2 points, so never pay for the 1 seed.
A regular-season win moves the title odds about 2.5 points, while a point
scored in week 16 or 17 is worth about 10-11x a point in a regular-season week,
because those are elimination games. **Play for the bye with the lineup;
build the roster for weeks 16-17.** Six of 13 teams make the playoffs, so a
berth is not the thing to optimize, and the seeding tiebreak is total points
for. The playbook's *The strategic thesis* holds the operating rules.

**2. Waivers are reverse-standings priority, not FAAB, which inverts the FAAB
bidding advice (`references/evidence.md` F1).** The FAAB dead-zone guidance does not apply here. What applies instead:

- **Priority resets every week based on standings, so hoarding it is worthless.**
  A claim on a full roster still has to clear the playbook's waiver gate
  (*Waivers*), so a free claim is not by itself a reason to file one.
- **Winning gives you bad priority.** This is a rich-get-poorer mechanic: the
  better Alex's record, the further back he sits. He cannot count on the wire to
  fix roster holes in the second half of the season.
- **Therefore Zero RB is structurally weaker in this league than the research
  implies.** Zero RB's entire mechanism is mining the waiver wire for RBs while
  others paid draft capital (§3). That mechanism is throttled here by
  reverse-standings priority *and* by 208 players rostered across 13 teams of 16.
  Combined with the market having already arbitraged the strategy, do not run it.
- **Early-season claims are the cheap ones, but the wire matters all season.**
  Priority is most favorable before he climbs the standings. Early adds score
  the most in total because they have the most weeks left, but per week left
  late adds score more (non-FAAB Sleeper leagues, 2024-2025: 2.0 a week for
  adds in weeks 1-4, 4.5 for weeks 10-14), and in reverse-standings leagues
  64% of adds were free-agent pickups that need no priority.

### The rest of the format read

- **Full PPR is the WR-friendly extreme.** RB12 produces 56.4% of RB1's output and
  lands **below WR24**; WR12 is at 71.7%. WR value catches RB at the RB4 spot and
  never looks back. Lean receiver. Pass-catching backs gain real value, since
  every reception is a full point.
- **One QB slot, so wait on QB.** Not superflex. QB scoring declines near-linearly
  by rank, QB6 returns ~72% of QB1, and NFL Rounds 2-7 produced 4 QB1 seasons in
  90 tries. Nothing here justifies early QB. The one QB shape worth a tiebreak:
  **a rushing yard is worth 2.5x a passing yard here** (0.10 vs 0.04, verified
  against the league's scoring items 2026-09-02) and a rushing TD 1.5x a passing
  TD (6 vs 4). ESPN's projections already price that in, so it is not a board
  input; between two QBs at the same value, take the legs.
- **Required K and D/ST guarantee the herding edge fires** (§3), and the punt
  has a measured limit (2026-08-24): observed rooms drain all startable defenses
  in rounds 12-13 and kickers in round 14, so waiting to the final two rounds
  donates ~35-40 projected points. **Take the best D/ST at round 11 and K at
  round 13, one round ahead of the run, then stream in-season.** Never mid-round
  capital, and never chase a run that starts earlier than that.
- **Kicker scoring is distance-weighted** (0-39 = 3, 40-49 = 4, 50-59 = 5, 60+ = 6,
  miss = -1). Still stream, but favor strong legs on offenses that stall in field
  goal range, and prefer domes/good weather in the late weeks.
- **D/ST scores on yards allowed *and* points allowed**, with harsh negatives
  (-7 at 550+ yards). Stream against weak offenses; avoid defenses facing
  high-total games regardless of reputation.
- **Lineup Protection is OFF and players lock individually at gametime.** An
  inactive starter scores zero and nothing saves Alex from it. Two consequences:
  a checklist before the first kickoff every week is worth real points, and
  because locks are individual he can wait on late-window and Monday players to
  make information-rich decisions. This is free edge in a casual league.
- **The IR slot** stashes an injured high-upside player without spending a bench
  spot. INJURY_RESERVE qualifies here; OUT alone is untested, so assume it does
  not (playbook *Roster management*).
- **7 bench spots plus no-limit acquisitions** support churning the bottom of
  the roster at the measured gate (1.0 a game over the horizon, playbook
  *Waivers*) over hoarding handcuffs (§4).
- **Trades are rare here** (0 of 11 offers accepted by 2026-10-11), so the
  playbook's *Trades* rule is not to plan on them. Deadline Dec 2, 2026.
- **No keepers**, so there is no future value to protect: only 2026 production counts.
- **90 seconds per pick means the board must be built beforehand.** Boris Chen's
  free tier clustering (§5) is the right tool: at 90 seconds Alex needs to read a
  tier, not evaluate a player.
- **Slot is randomized one hour prior**, so the §3 draft-slot discussion is
  informational only. Prepare for all 13 slots or, better, prepare tiers that are
  slot-agnostic.
- **Playoff weeks are 15, 16, 17.** Playoff-weeks strength of schedule is the one
  SOS use case the research could not rule out, though it remains UNVERIFIED. Do
  not weight it heavily; preseason SOS is dead (§2).

---

## 1. The prior: set expectations before doing anything else

**A normal home league is mostly luck, and Alex should know that going in.**

Applying MIT's R\* skill metric to 4,115 teams across 1,252 repeated public ESPN
leagues (2019 to 2020, managers who missed a lineup filtered out), Alex Cates
measured **R\* = 0.19, roughly 20% skill and 80% luck**, comparable to stock
picking. Year-over-year correlation of a manager's z-scored points was **R² =
0.01**. Essentially no persistence.

This is *not* the same as MIT's widely-cited finding. Getty et al. (SIAM Review
2018, partially funded by FanDuel) studied **daily** fantasy on FanDuel, where you
are pooled against thousands of strangers of wildly varying skill. Even there,
NFL was the second most luck-driven of the four major sports (behind hockey),
needing roughly **25 contests** before skill dominates chance. A home league
compresses skill variance further, because ten friends self-select into similar
competence, then a 13-week head-to-head schedule adds noise on top.

Corroborating the ceiling:
- A genuinely above-average team (53% single-week win probability) wins a
  4-team, 2-round bracket only about **28%** of the time (0.53²). In a
  3-round bracket it is 14.9% (0.53³).
- Schedule luck: about **20% of teams finish "lucky," 20% "unlucky."** Applying a
  different random schedule to identical scores swung one team by **4 wins**.

**How to use this.** Do not promise Alex a title. Frame the goal as *maximizing
his edge per decision*, then accept the variance. When he loses on a 150-point
opponent explosion, that is the format working as designed, not a process
failure. Equally, do not let a championship retroactively validate every choice
he made. Judge process, not outcome. This is the single most important thing
this skill does, because the entire fantasy content industry is built on
survivorship bias.

---

## 2. What actually predicts production, ranked by evidence strength

### Volume is sticky. Efficiency is not. This is the whole game.

Year-over-year self-correlation for WRs (4for4, 2017-2023, ≥30 targets in
consecutive seasons):

| Metric | YoY r | Predicts next-year PPG (r) |
|---|---|---|
| Slot rate | 0.75 | (role, not value) |
| Targets/game | 0.70 | 0.62 |
| Fantasy PPG | 0.68 | — |
| Yards/game | 0.67 | 0.67 |
| aDOT | 0.65 | (role, not value) |
| Targets per route run | 0.64 | 0.53 |
| Yards per route run | 0.56 | 0.59 |
| **TD rate** | **0.19** | — |
| Drop rate | 0.14 | — |
| Contested catch rate | 0.02 | — |

Football Perspective's regressions (2007-2012 PFF, 344 WR seasons) say the same
thing in R² terms: **TPRR R² = 0.41, YPRR R² = 0.21, yards per target R² = 0.08.**
Opportunity repeats. Catch efficiency barely does.

Rushing is worse. SumerSports found EPA per rush attempt has "virtually
negligible" year-over-year correlation, and the stickiest RB stat they located
was tackled-for-loss rate at ~0.40. Their verdict: rushing stats are excellent
*descriptive* statistics with "little predictive value in the long term."

**Operating rule: rank by projected opportunity, not by last year's results.**
When Alex asks about a player, lead with target share, routes run, snap share,
and touch share. Treat a great yards-per-carry season as noise about to
disappear.

### Touchdowns are close to pure noise

RotoViz, 2008-2017, 530 WR seasons with ≥50 targets in both years:

- Total receiving TDs → next-season TDs: **R² = 0.079**
- Red-zone TDs → next-season TDs: **R² = 0.029**
- 10-zone TDs → next-season TDs: **R² = 0.018**

Verbatim: "The R-squared values are all close to zero." A player coming off 12
TDs on modest volume is a sell. A player with heavy volume and bad TD luck is a
buy. This is the most reliable single edge available in a casual league, because
leaguemates price players almost entirely on last year's fantasy points, and
touchdowns are the loudest, least repeatable component of that total.

*Contested:* expected-TD (xTD) models are claimed to be both stickier and more
predictive than raw TDs, but two sourced figure sets disagree on whether xTD
actually out-predicts raw TDs for next season, and neither traced to an open
primary source. Treat xTD as directionally useful, not settled.

### Draft capital predicts, and it predicts by round

DynastyNerds, 11 draft classes:
- **QB:** Round 1 → 59.5% produce at least one QB1 season. Rounds 3-7 combined
  produced **4 QB1 seasons out of 90 quarterbacks (4.4%)**.
- **RB:** Round 1 (n=15) → 66.7% RB1, 80.0% RB2+. Round 2 (n=24) → 33.3% RB1.
  Round 4 → **6.3%** RB1.

PFF (1993-2016, all drafted skill players) found round-level R² of **0.85 to
0.95** for round vs. career fantasy PPG at RB/WR/TE, dropping to ~0.30 at the
individual-pick level. Round matters; exact pick much less.

### Age curves

Northwestern Sports Analytics (2007-2016, half PPR): top-20 RB finishes hold
steady through 28 (22 at age 27, 23 at age 28) then collapse (11 at age 29, 8 at
age 30). Over half of elite RBs posted a top-10 season at 28 and fell out of the
top 10 the very next year. A competing source puts the break at 27→28 instead.
The shape is real; the exact inflection is not settled, so do not quote a precise
cliff age.

WR breakout age (LevelUpFantasy, nflverse + CollegeFootballData): WRs who broke
out in college before age 20 posted top-24 PPR seasons at **38.6%** vs. **9.2%**
for late breakouts, and **10.4%** for those who never broke out.

### Environment

- **Offensive line matters far less than the broadcast narrative.** Adjusted Line
  Yards explains **28.9%** of RB half-PPR production (rushing only, essentially
  zero for receiving). For QBs, adjusted sack rate explains just **13.9%**. Use
  O-line as an RB tiebreaker, not a QB input.
- **PROE** (pass rate over expectation, from nflfastR's xpass model) isolates
  coaching intent from game script better than raw pass rate.

### Preseason strength of schedule is dead

Footballguys, six seasons of fantasy points allowed: "there is little predictive
quality for strength of schedule from one season to the next," and **exactly one
team repeated as stingiest against any position in six years.** 4for4 confirms
with 2015-2025 data: QB defense YoY r = 0.27 (the *highest*), RB 0.22, WR
essentially noise (23% top-5-to-top-5 repeat rate).

If Alex is choosing between two similar players based on schedule, tell him it is
a coin flip and pick on volume instead. Playoff-weeks (15-17) SOS is plausibly
more useful but is UNVERIFIED.

---

## 3. Draft protocol

### The uncomfortable headline: strategy choice barely matters

An independent open-source simulation (dlm1223, half-PPR 12-team, 2008-2018
projections, 2,000 simulated seasons per variant) tested Zero RB, Zero WR, Zero
QB, and backup-position strategies across every draft slot. Conclusion, verbatim:
"Zero RB does seem to perform better than zero WR, but in general, strategy seems
to have only a small effect for most of the draft slots... most strategies did
similarly, **finishing within 10-20 points**." What mattered more was handling of
backup QB and TE.

So do not let Alex agonize over a named strategy. The leverage is in *player
selection within a tier* and *in-season management*, not in the sequencing
doctrine.

### Zero RB specifically: the edge has been arbitraged away

Shawn Siegele's 2013 RotoViz piece founded it. The mechanism was real: mine
league-winning RBs off the wire while others paid up. FTN documented 13 sub-RB40
ADP backs finishing RB15+ from 2017 to 2024, then showed that through Week 8 of
2025 only one sub-RB40 back was inside the top 15 while **14 of the top 16 ADP
backs were hitting as RB2 or better**. Establish The Run separately documented the
"RB dead zone" (rounds 3-6) eroding as ADP corrected.

Note the format dependency that gets lost: a 500,000-run Monte Carlo found RB-heavy
early builds optimal in **best ball**, where there is no waiver wire, which is
exactly the mechanism Zero RB depends on. Zero RB is a *redraft* strategy.

### Positional value depends entirely on scoring

Sharp Football Analysis, 2015-2020:
- **PPR:** WR6 produces 81.5% of WR1's output, WR12 produces 71.7%. RB6 is at
  69.5%, RB12 sags to **56.4%** (below WR24). WR value catches RB at RB4 and never
  looks back.
- **Standard:** the RB advantage holds nearly all the way through the top 24.
- **Half PPR:** they cross around WR12/RB12.

Lee & Liu (peer-reviewed, 1,350 leagues) confirm the underlying math: QB, K, and
DST scoring declines near-linearly by rank (small cliff), while RB/WR/TE drop
sharply then flatten. That is the formal case for "start more RB/WR early, let QB
and K and DST wait."

**Always confirm Alex's actual scoring settings before giving any draft advice.**
PPR vs. standard inverts the RB/WR recommendation. Superflex roughly doubles QB
value by removing the one-QB start constraint. TE premium is smaller than people
assume (one worked example moved a TE's value **+19.9%**, not ~50%).

**TE: one of the elite few, or wait long.** TE has the steepest raw drop-off
(TE1-to-TE5 gap 138 points, against 119 for RB and 77 for WR) but the worst
week-to-week repeatability (66.4% of TEs with a top-12 week repeat it, against
78.7% for WR), so avoid the middle.

### The exploitable edge is your leaguemates, not the players

Lee & Liu's strongest finding: drafters "use a more narrow range of strategies
than is likely optimal," building rosters that *look like* the required starting
lineup (representativeness heuristic). **The three most common team compositions
accounted for ~60% of teams and underperformed.** The compositions with win rates
clearly above 50% skewed toward more RB/WR and fewer K/DST resources.

They also documented **herding**: once one manager drafts a defense, the
conditional probability that the next manager also drafts one jumps far above
baseline, "for almost all kicker and defense selections" and for QBs in roughly
the first 20 picks. Copying the herd showed no win-rate benefit (Bayes factors
4.7 to 8.8 favoring no difference).

**Operating rule: never chase a K/DST/QB run.** Let the room reach. Take the skill
player they skipped.

### K and DST: the least predictable positions

Subvertadown's 3-season weekly projection study found K and DST have the lowest
projection accuracy of any position, "significantly worse" than even WR1. 4for4's
defense data confirms fantasy points allowed barely repeats year to year. Their
stated rule, worth quoting to Alex directly: draft a position early only if it is
scarce, has a high drop-off, is predictable, and does not depend on opponent. K
and DST fail three of four. The draft timing for this league is in §0: the best
D/ST at round 11, the best K at round 13, then stream.

### Draft slot

Weak and contested. A ~4 million draft Monte Carlo (FantasySharks) found
traditional snake order biased toward early picks, worsening as drafters deviate
more from ADP, with third-round reversal reducing but not eliminating it. Lee &
Liu found early slots outperformed *except the literal 1.01*, and the authors
themselves flag it as possibly a one-season artifact needing replication.

FTN claims teams from the first three slots post "win rates 20-30% higher." That
article cites **no source, no methodology**, and shows structural signs of
low-effort SEO content. **Do not repeat that figure.**

### Within-tier tiebreaks, in order

When two players sit in the same tier and the board is a coin flip, and only
then. None of these ever moves a player up a tier.

1. **Alex's idle week.** A player whose NFL bye is Week 8 costs nothing (§0).
   The bot applies this one; the rest are Alex's at the table.
2. **Legs, for quarterbacks.** Rushing yards pay 2.5x passing yards here and
   rushing production is less touchdown-dependent than passing production.
3. **Who he would rather watch.** Four months of Sundays in a format that is
   ~80% luck. A within-tier pick costs nothing measurable and buys the season.
   (The Ringer's 2025 "how to win your league" column is the source; the rest
   of that column either matched this skill or lost to its evidence.)

### Stacking: genuinely contested, present both sides

- **For:** Establish The Run (FFPC ADP, 3 seasons). Pass-catchers attached to a QB
  who hit at "medium" or better beat ADP by **+31.2 points** (71% hit rate,
  n=63); attached to a big-hit QB, **+36.0 points** (74%, n=35). Recommends
  reaching 1 to 1.5 rounds.
- **Against:** One Week Season argues stacking is a variance-manipulation tool
  built for large-field tournaments, and that concentrating correlated risk is
  wrong when you only need to beat one opponent. Case study showed the best
  *unstacked* WR pair produced more combined WR1 weeks than the marquee stack.

Both are credible. They disagree on mechanism, not magnitude. Give Alex both and
note that the "against" case aligns with the formal H2H math in §8.

---

## 4. In-season protocol

This is where the real edge lives, since the draft strategy differences wash out
to 10-20 points.

### Waivers

This league runs reverse-standings priority, not FAAB, so §0 governs claims.
The FAAB bid research (median winning bids, the 10-19% dead zone) lives in
`references/evidence.md` F1 for any FAAB league. It stays out of this file
because Claude Code reads a dollar sign followed by a digit as an argument
slot and overwrites it with whatever follows the slash command.

### Lineups: the variance rule

There is a formal treatment, though it is derived in basketball and applied to
fantasy by inference rather than direct test. Worked example: a 6-point underdog
with a 12-point SD wins 31% of the time. Trading 2 points of expected value for
higher variance (SD → 20) raises win probability to **34.5%**. Symmetrically, a
favorite cutting SD from 12 to 6 at a 2-point EV cost raises win probability from
69.1% to **74.8%**.

**Operating rule:**
- **Projected underdog → start the boom/bust player.** Ceiling wins games you are
  losing on median.
- **Projected favorite → start the safe floor.** Do not need the ceiling; need to
  not lose.

Always check the projected margin before answering a start/sit question. The same
two players produce opposite recommendations depending on which side of the
matchup Alex is on. In this system the rule is a number: `espn check` computes
P(win) for every legal swap and `d_net` decides (playbook *The variance rule*).
Measured 2026-10-15: that win probability is calibrated on 58,779 real Sleeper
matchups scored on the lineups that played (days before kickoff the number
is the kickoff view, which prices the lineups that will play); a player's own spread is not a stable trait (split-half r 0.03), so
the spread comes from position and projection tier only; and same-game
correlations (a QB and his WR1 +0.39) matter for stacked lineups. Over weeks 1-5
our lineup calls scored +0.0 a week against ESPN's projected best
(`league-scan` VS-PROJ): the variance rule buys win probability, not points.

### Questionable players: measured, not read from news

Ten seasons of official injury reports joined to snap counts (nflverse
2016-2025, regular contributors only, `fantasy/ffmodel/injury.py`):

| Report | Played |
|---|---|
| Questionable, did not practice | 0.45 |
| Questionable, limited | 0.73 |
| Questionable, full | 0.88 |
| Questionable QB (any practice) | 0.53 |
| Doubtful | 0.01 |
| Out | 0.001 |

A questionable player who played scored 0.91 of his projection against
players not on the report. Two consequences: a questionable starter's real
expected value depends on who covers him if he sits (the bench player whose
game starts no earlier, because the inactive list posts 90 minutes before
kickoff), and the betting line already prices the report while a projection
site may not. `espn check` does both.

**A tag before the final report is the last game's tag.** The NFL issues a
game status for one game, and ESPN shows the last one until its desk has
news. So on a Monday or a Tuesday an OUT tag can be a record of the last
game, and the tag does not say which.
The player is in the next game at these rates (`fantasy/ffmodel/carry.py`,
2020-2025):

| Line on the final report of the last game | Plays the next game |
|---|---|
| Out, and did not play | 0.35 |
| Doubtful, and did not play | 0.52 |
| Questionable, and did not play | 0.59 |
| Questionable, and played | 0.87 |

`espn check` and `espn matchup` read such a tag from that table until the
final report for the coming game is out (Friday 5 PM Central for a Sunday
game). The row shows `OUT*` or `Q*` with a note that names the last line,
its problem kind is QUESTIONABLE, and `status` in the JSON is "Q" with
ESPN's word in `tag`. The tag stands as ESPN gives it in three cases: ESPN
projects 0 for the player, an OUT player played the last game (the tag is
news), or the last report has no line for the player (for example, a
player on injured reserve). A
player back from a missed game got 0.92 of the projection. `espn team`
prints ESPN's word with no reading.

**Where this week's practice line comes from.** `espn check` takes the newest
word of three sources and prints the source under each problem ("practice
DNP from nfl.com; 38% to play"). The NFL's report page
(`nfl.com/injuries/league/<season>/reg<week>`) is the base: it is the same
data nflverse stores (348 of 348 lines equal for 2026 week 13), read live.
nflverse's file is built once a day, so it is only the fallback when the page
cannot be read. A news line (the ESPN feed's Rotowire text) wins only when it
reports today's practice and the club's report has not changed since the line
was published, so a beat line gives way when the report posts. The news
reader ties each statement to the weekday that it names, and it does not
count predictions ("is set to be a full participant"). Do not relax those
rules without the benchmark: a plain read of the first three story sentences
was wrong in approximately 9 of 24 cases, because a story recaps earlier
days and earlier weeks.

### Trades

Behavioral biases are documented (Renee Miller, University of Rochester):
endowment effect (overvaluing your own roster), primacy (Week 1 anchoring),
recency, confirmation bias. The trade edge in a casual league comes from
exploiting these, mainly by buying players with strong volume and bad TD luck and
selling players with weak volume and great TD luck.

**No trade analyzer on the market has any published calibration evidence.** That
absence is the finding. Treat every "trade fairness" score as an unvalidated
heuristic against that site's own value chart. Reason from volume metrics instead.

No study was found testing whether active traders actually win more.

### Handcuffing does not work the way it is sold

Three independent lines converge:

1. **Lee & Liu (peer-reviewed, verified verbatim at source):** 793 teams that
   drafted both players in one of 32 known handcuff pairs won **51.04%** of games
   vs. **50.56%** for teams with no handcuff pairs. Hierarchical Bayesian test:
   **Bayes factor 4.2 in favor of sameness.** The same paper found "little to no
   evidence for the use" of handcuffing in the first place.
2. **283 team-seasons (2015-2018, 2020-2024):** primary backups finished RB24+
   only **13.8%** of the time, median finish RB51. Even when the starter missed
   6+ games, the rate rose only to 23.3%.
3. **The mechanism, and the actually useful version:** splitting that
   injury-window group by the backup's own early workload, *clean* backups (under
   35% of early carries) hit RB24+ just **6.5%** of the time, while committee
   backs who already had 35%+ of early carries hit **29.3%**. Verbatim: "The best
   predictor of a late-round back's season was touches he already had, not the
   injury he was waiting for."

**Operating rule: do not draft your own stud's backup. Draft ambiguous backfields
where the cheap back already has real touches.** Roughly 4x the hit rate.

---

## 5. Tools

### Run locally (verified against the GitHub API, 2026-08-16)

| Tool | Status | Notes |
|---|---|---|
| `nflreadpy` (Python) | **Active**, 193★ | **Use this.** Official successor to nfl_data_py |
| `nfl_data_py` (Python) | **ARCHIVED 2025-09-25** | Every tutorial still points here. Do not use |
| `nflfastR` (R) | Active, 536★ | Play-by-play engine |
| `nflreadr` (R) | Active, 110★ | Snap counts (2012+), NGS (2016+), depth charts |
| `ffanalytics` (R) | Active, 187★ | Scrapes and aggregates projections from ~10 sources |
| `espn-api` (Python) | Active, 937★, MIT | Best ESPN wrapper. Private leagues need `espn_s2` + `SWID` |
| Sleeper API | Official, no auth | `api.sleeper.app/v1`, GET-only. Easiest to build against |
| `yfpy` / `yahoo_fantasy_api` | Active | Yahoo needs OAuth2 app registration |
| `ffscrapr` / `ffsimulator` (R) | **Stale** since late 2024 | League API access + season sim. **Smoke-test before draft day** |
| Boris Chen tiers | Active (pushed 2026-08-14) | Gaussian mixture clustering on ECR → visual tiers. Free |

Per the automate-it rule: prefer pulling Alex's league via API and computing
answers over eyeballing a website. Sleeper is the easiest target if he has a
choice of platform.

For the three local tools built against ESPN, see **Live league data** (`ff`
and `espn`, read only) and **Draft mode** (`draftbot`, the only thing here that
writes).

### Projections reality check

Fantasy Football Analytics (2019-2023 MAE study): **no single projection source
wins consistently** year over year (CBS was #1 for QBs in 2019, 6th in 2021), but
a simple *average across sources* stayed top-3 or top-4 in every position every
year. Wisdom of crowds is the free lunch.

Their 2025 bias study is the reality check on the accuracy ceiling: over
2019-2024, elite players are systematically **over**-projected. RB1-5 miss
projections by ~55 points per season, QB6-10 by ~42 (worsening to ~80 recently),
WR1-5 by ~31, TE1-5 by ~23.

Footballguys' Harstad found a naive 50/50 blend of preseason ADP and four games
of actual production beat either alone in 4 of 5 position buckets, and a
professional projector beat that blend only "on the margins." **Consensus ADP is
already a strong model.** Beating it requires a specific reason, not vibes.

FantasyPros runs an annual accuracy competition over 150+ analysts with published
methodology. Two independently verified performers: Jody Smith (Draft Sharks) tops
the 2023-2025 multi-year draft leaderboard; Patrick Thorman (Establish The Run)
placed 2nd in 2025 in-season.

---

## 6. Do not bother

Ranked by how confidently the evidence says to skip it:

1. **Preseason strength of schedule.** One team repeated in six years.
2. **Handcuffing your own RB1.** 6.5% hit rate even in the injury scenario.
3. **Chasing a K/DST run.** Documented herding with no win-rate benefit.
4. **Last year's touchdown totals.** R² = 0.079.
5. **Efficiency stats as a projection input.** Yards per target R² = 0.08.
6. **Trade analyzer verdicts.** Zero published calibration.
7. **Agonizing over Zero RB vs. Robust RB.** 10-20 points across a season.
8. **Any "20-30% higher win rate" style claim with no methodology.** The one found
   in this research traced to unsourced SEO content.

---

## 7. How to answer Alex

- **The playbook first, for every judgment call.** Open the section from the
  map at the top of this skill, apply its rule, and say which rule you
  applied. If there is no rule, decide from the evidence here and write the
  rule into the playbook before answering.
- **Team names follow the playbook's owner rule** (*League at a glance*,
  *Team owners*).
- **Confirm format first.** Scoring (PPR/half/standard), league size, roster slots,
  superflex, waiver system. Half this document's advice inverts on these.
- **Lead with opportunity metrics.** Target share, routes, snap share, touch share.
- **Name the confidence level.** Distinguish "peer-reviewed, 1,350 leagues" from
  "one blog with a plausible method." Both appear here and they are not equal.
- **Check the projected margin before any start/sit call.** Underdog wants
  variance, favorite wants floor.
- **Flag the luck prior when he is results-reasoning.** Both directions: a loss
  is not proof of a bad process, and a win is not proof of a good one.
- **Never present a contested question as settled.** Stacking and xTD are live
  disagreements. Say so.
- **Automate the recurring stuff.** League pulls, waiver scans, and roster
  analysis belong in a script against the platform API, not in repeated manual
  lookups. `espn check`, `espn matchup`, `espn fa`, and `espn stream` already
  cover the weekly routine; build on their `--json` output. Log anything
  reusable to the tools registry.

---

## 8. Why best-ball and DFS advice does not transfer

Alex will encounter enormous amounts of content optimized for the wrong game.

Haugh & Singal (*Management Science* 2021, tested with real money on FanDuel
across all 17 weeks of 2017) formally prove that contest structure determines the
objective function:

- **Double-up / head-to-head** (beat one threshold or one opponent): **minimize
  variance conditional on a positive expected edge.**
- **Top-heavy tournament** (climb a huge field): **maximize variance and
  diversify** across entries.

Season-long H2H is structurally the *first* case each week. Best ball is closer to
the second, and it additionally has **no waiver wire, no trades, and no lineup
decisions**, so its entire roster-construction logic assumes you cannot fix a bad
build in-season. That assumption is false in redraft.

So: "embrace volatility, draft for ceiling, load up WR" is correct advice for
best ball and misapplied in Alex's league. The right redraft frame is *acquire a
positive-expectation core, then manage variance week to week based on whether you
are favored*.

One more calibration point. Mahoney & Paniak (arXiv 2023) built an ML projection
plus integer-programming lineup optimizer and it landed at roughly the **31st
percentile** against real human DraftKings lineups. A competent model is not an
automatic edge over a motivated field.

---

## 9. Evidence and caveats

Full sourcing, confidence levels, and every unverified claim are in
`references/evidence.md`. The vault report is at
`~/Exobrain/Research/Fantasy Football Winning Strategy.md`, and the living
season playbook is at
`~/Exobrain/Areas/Adventure & Creativity/Fantasy Football/Fantasy Football Playbook.md`.

Standing caveats:
- Academic work on **season-long redraft is thin**. The rigorous math (Hunter et
  al. 2016, Haugh & Singal 2021, Bergman et al. 2021) is nearly all DFS lineup
  optimization. Only Becker & Sun (2016) and Fry et al. (2007) touch season-long,
  and both are dated. On redraft strategy the practitioner analytics community is
  genuinely ahead of academia, so most sourcing here is industry work whose
  underlying datasets cannot be independently verified.
- **No formal equilibrium analysis of snake or auction drafts exists** in the
  peer-reviewed literature. No academic study of the winner's curse inside a
  fantasy auction exists either; Massey & Thaler (2013) is about real NFL front
  offices and applies only by analogy.
- **Final standings, decomposed (measured 2026-10-15 on 998 public Sleeper
  league-seasons, `fantasy/research/standings_decomp.py`):** Points For splits
  draft 52%, in-season acquisitions 24%, lineups 24%; wins split Points For
  59% and schedule luck 32%. Only acquisitions (r 0.27 year over year for the
  same manager) and dead lineup slots (r 0.44) persist; draft results (0.05),
  trades (0.05), close start/sit choices (0.14) and schedule luck (0.02) do
  not. Effort goes to the waiver wire and to never leaving a dead slot.
- Getty et al. (2018), the most-cited skill-vs-luck paper, **was partially funded
  by FanDuel**, which had a regulatory interest in fantasy being ruled a game of
  skill. The paper states FanDuel exercised no editorial control. Mention the
  funding when citing it.
