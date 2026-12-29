# fantasy

Tooling for Alex's ESPN fantasy league **"Roll for First Down"** (his team:
**Chaos Legion**, abbrev **LMAO**). Strategy lives in the `/fantasy-football`
skill and the vault playbook; this dir is the data layer, the draft board, and
the audits that keep the board honest.

## Map

Draft-morning pipeline, in the order `bin/draft-morning` runs it:

| Script | Reads | Writes | Job |
|---|---|---|---|
| `bin/ff draft`, `bin/ff schedule` | ESPN | stdout | Draft date/status; idle week per team (13 teams, one sits weekly) |
| `ringer_board.py` | The Ringer | `ringer_board.json` | Editorial positional ranks (who is best at a position) |
| `examiner.py --refresh` | FantasyPros | `draftbot/ecr.json` | Expert consensus ranks, the outside yardstick |
| `opportunity.py` | nflreadpy (2025) | `draftbot/opportunity.json` | Volume metrics and TD-regression BUY/SELL flags |
| `vor.py` | ESPN + Sleeper projections, Ringer, overrides | `draftbot/vor.json` | The board: value over replacement on this league's scoring |
| `signoff.py status` | board, ECR, `board-overrides.json` | exit code | **The gate.** Unsigned board-vs-consensus divergences block the draft |
| `tier_sheet.py` | board, opportunity | `draft-sheet.html` | Printable tiers (exact 1-D k-means on value) with flags |
| `consensus.py` | CBS + FFToday | `draftbot/consensus.json` | Independent judge for post-draft grading. **Never read by `vor.py`** |

In season, the models under the tools live in `ffmodel/` (league scoring on
nflverse box scores, the prop-line market projection, the correlation table
the win probability uses, the injury and hazard tables, and the proper
scores); its README holds the measurements.

Around the draft: `sim.py` (offline 13-seat simulator, mirrors the autopilot's
scoring), `ledger.py` (board-vs-consensus bets, settled with real season
points), and `draftbot/` (the autopilot itself, the only thing here that
**writes** to ESPN; see its README).

## Tool 1: `bin/ff`

`bin/ff` -- Python, stdlib + `cryptography` (already on the system python). Runs
against the ESPN Fantasy v3 read API. **Read-only by invariant**: it never sets a
lineup, makes a claim, or proposes a trade. It surfaces numbers; decisions stay
with Alex.

```
ff standings     # league table with bye (top 2) and playoff (top 6) cutlines
ff roster        # Chaos Legion's current roster
ff draft         # draft date, clock, order rule, teams joined, started/done
ff schedule      # idle week per team; warns if Alex's is not week 8
ff refresh       # re-pull ESPN cookies from Chrome (when auth expires)
ff raw --views mMatchup,mRoster --limit 0   # raw API dump (default limit 4000 chars, truncated JSON warns on stderr)
```

## Tool 2: `bin/espn`

The in-season sibling of `ff`, built 2026-09-07. Same credential file, same
read-only invariant, plus the cookie-free public NFL API for the slate. Every
subcommand takes `--json` (for other scripts) and `--fresh` (bypass the caches
in gitignored `.cache/`: NFL schedule and the player index for a day, the 9 MB
injury report for 30 minutes).

```
espn teams                 # every team: record, owner initials, WAIVER PRIORITY, moves
espn team [--team X]       # a roster with opponent, kickoff, status, weekly projection
espn matchup [--week N]    # both lineups, the margin (live once anyone has locked), and the variance rule
espn check                 # pre-kickoff checklist: OUT/bye/empty slots, bench upgrades, lock order
espn scoreboard            # every matchup this week, projected and actual
espn fa --pos RB           # free agents + waivers: projection, %owned, 7-day trend, ADP
espn player <name|id>      # card: status, ownership, projections, weekly log, news
espn news <name>           # the player's news feed (Rotowire via ESPN)
espn activity [--pending]  # adds/drops/waivers/trades; pending claims
espn draft [--picks|--mine]  # order, status, every pick as it happens
espn schedule              # a team's H2H schedule and results (ff schedule = idle weeks)
espn settings              # scoring table by stat, lineup, waivers, playoffs, trades
espn nfl [--week N]        # NFL slate: kickoffs (CT), lines, implied totals, weather, TV
espn injuries [--all|--team KC|--pos RB]   # injury report, default scoped to the roster
espn stream --pos DST|K    # streamers with opponent/own implied totals and weather
espn corrections [--week N] [--new]   # ESPN's stat corrections in league points, and the results they change
espn raw --views mMatchup --period 3 --filter '{...}'   # any view, any filter
```

Code lives in `espncli/` (`client.py` transport + helpers, `cli.py` commands,
`statmap.py` stat ids). Tests: `pytest tests/test_espncli.py` (fixture-driven,
no network; the lineup check is tested against a planted-bad roster because
its failure mode is a quiet "all OK").

**Stat corrections (2026-12-27).** `espn corrections` reads the data of
ESPN's Stat Corrections page (`espncli/corrections.py`). A row from ESPN
holds a player id, the stat line of one game and the earlier value of each
changed stat. The command adds the player and the change in this league's
points. It also adds the fantasy team and slot that held the player that
week. It says if the league's own stat line holds the new values. For a
decided matchup with a corrected starter it prints the two totals with the
corrections and without them. It says when the winner is different. The
default span is the current week and the two before it. `--new` prints only
the corrections that are not in the log. Then it records them in the log,
`forecasts/corrections-<season>.jsonl` (tracked, ids only). The Tuesday
routine uses `--new`.

What the 2026 data showed on 2026-12-27, weeks 1 to 16:

- ESPN listed 616 corrected lines, and 8 had points in this league. 3 of
  the 8 were on a fantasy roster and 1 was on a starter (a D/ST, +1.00 in
  week 5). No result changed.
- Most lines are tackles of defensive players. ESPN also lists "team
  quarterback" and coach entries, which have negative ids as a D/ST has.
  Thus a negative id does not mean a defense. A line of a position that the
  league does not roster gets no points.
- A stat line scores as the sum of value x points for each stat id, with
  the D/ST overrides keyed by position id. That sum gave ESPN's own
  `appliedTotal` for 198 of 198 rostered lines in week 14.
- ESPN's matchup total was the sum of its starter lines on 39 of 39 sides in
  weeks 5, 13 and 15. Each of the 3 rostered corrections was in the league's
  stat line. No correction was in ESPN's list and not in its totals. The
  command reports that condition when it occurs.
- Week 16 had 0 rows at about 23:45 on 2026-12-26 and 2 rows at 00:50 on
  2026-12-27. The 2 rows are team-quarterback lines. The list changes
  through the week, so one read does not hold all the corrections of a week.
- One read of the default span was 6 requests and 5 kB. A week with a
  correction that has points adds one lineup read of 1.0 MB.

Tests: `pytest tests/test_espn_corrections.py` (22 tests on planted rows; a
run of `bin/plant-faults` caught 36 of 36 planted faults).

**The win probability is the kickoff view** (2026-12-14). `espn check` and
`espn matchup` print P(win) for the lineups that will play. Before that
date they printed it for the lineups as set. `espncli/value.py`
`kickoff_view` draws 2,000 worlds. Each world has a set of active players
(`ffmodel/injury.py` for a player with a tag, `ffmodel/carry.py` when that
tag is the last game's, `ffmodel/hazard.py` for a player with none) and one
action for each manager before the locks.
`espncli/dynamics.py` measures the actions on this league. It replays
ESPN's activity feed to get the lineup of each rival at each hour of the
week. Then it fits the share of the open points that rivals gain by
kickoff: 0.95 of the points in holes and 0.67 of those in upgrades at
Tuesday 6 PM, and 0 after Sunday 3 PM. Only a team-week with a game counts,
because one of the 13 teams is idle each week. `win_set` in the JSON is the
number for the lineups as set. The two numbers are equal after the last
lock, when ESPN shows points for each starter. The tracked file
`espncli/capture_prior.json` holds the rates as sums with no team id, for a
fresh clone and for the cloud run. `python3 -m espncli.dynamics prior`
writes it again. Tests: `pytest tests/test_fantasy_kickoff.py`. The backtest
is `research/horizon_backtest.py`. `research/kickoff_clock.py --week N` runs
the view on the live rosters at ten simulated moments of a week: run it
after a change to the view.

**A fault in the kickoff view does not stop the check**
(`cli.kickoff_or_error`). The check, the swaps and the watch's lineup fixes
read the lineups as set, so they run as before. `win` and the two ends are
then the numbers for the lineups as set, and `horizon_error` in the JSON
names the fault.
The lineup watch sends one alert for each week and kind of fault. The odds
log marks the line `"view": "as set"` and keeps it out of the drift test.
`forecast record` files the number under the source `model-as-set`, and
`forecast history` scores that source apart from `model`. `bin/plant-faults
tests/faults/fantasy_kickoff_guard.py` plants 29 faults in this code and
counts the ones that the tests catch (29 on 2026-12-14).

## Tool 3: `bin/espn-tx` (the one that writes)

Lineup moves and waiver claims over ESPN's transactions endpoint, added
2026-09-07 to put Jordyn Tyson on IR and file the first two waiver claims.
`ff` and `espn` stay read-only by invariant; `espncli/tx.py` is the only module
that POSTs and this is the only command that imports it. Every write verifies
the result with a read (the roster slot changed, the claim is listed as
pending) and exits nonzero if the read-back disagrees.

```
espn-tx ir "Jordyn Tyson"                 # bench -> IR slot
espn-tx move "Player" --to BE|IR|FLEX|RB  # any slot move
espn-tx plan "In" --for "Out" --week N    # a later week's lineup (ESPN's FUTURE_ROSTER), carried out at that
                                          # week's Tuesday 2:00 AM rollover; verified on the week's roster read
espn-tx claim "Chris Brooks" [--drop "X"] # waiver claim; --fa for a free-agent add
espn-tx pending                           # this team's pending claims
espn-tx cancel <transaction id>
espn-tx --dry-run ...                     # print the payload, send nothing
```

The payload shape ESPN's web client uses is documented at the top of
`espncli/tx.py`. Writes go to `lm-api-writes.fantasy.espn.com` (the reads host
is a different hostname); the same `espn_s2` + `SWID` cookies authorize both.

## Tool 4: `bin/lineup-watch` (launchd, pings only on a problem)

`com.exobrain.lineup-watch` runs `bin/lineup-watch` every 15 minutes. It asks
`espn check --json` for the week's lineup problems and lock order, and sends a
banner (clickable to the ESPN roster page, with an "Ask MIST" button) only
when a problem's starter locks within 75 minutes, once at the edge of the
window and once as a final call at 20 minutes. Definite problems (OUT, empty
slot, IR, suspension, bye) are announced the first time they appear regardless
of the clock. A clean lineup writes one log line and nothing else. State in
`.cache/lineup-watch.json` keeps a problem from being re-announced every run.

Each run also gives the check result to `espncli/oddslog.py`. It appends one
line to `forecasts/odds-<season>.jsonl` when the win probability or a
starter changed. One time each day it writes the injury tag of each
rostered player to `forecasts/status-<season>.jsonl`. `forecast history`
scores the win probability at each time point from the first file. The
second file is the archive of midweek tags that no public source keeps. The
cloud copy of the watch does not write these files.

With `--fix` (the launchd job passes it) the job also writes, one verified
transaction at a time: it repairs definite problems, applies the top swap at
`d_net` +1 or more, and keeps the slot order. Two rules about slots, both
from 2026-11-11, because a slot does not score but it decides who can cover
a late scratch:

- **A bench player can enter through FLEX.** When he cannot play the slot of
  the starter he replaces and the FLEX player can, the FLEX player takes that
  slot and the bench player takes FLEX, in one transaction of three moves
  (`espncli.value.flex_route` proposes it, `EspnWriter.swap` makes it). Before
  this, an RB who was out could only be replaced by a bench RB, even with a
  better WR on the bench and an RB in FLEX.
- **FLEX holds the starter who locks last** among the starters of the FLEX
  player's position (`value.flex_order`, `slot_order` in `espn check`,
  `espn-tx exchange`). The exchange moves no points and sends no banner.

```
bin/lineup-watch --dry-run                # what it would do right now
bin/lineup-watch --dry-run --window 9999  # treat every lock as imminent
bin/lineup-watch --force                  # one real banner per current problem (test)
```

Install or reinstall: copy `com.exobrain.lineup-watch.plist` to
`~/Library/LaunchAgents/` (a real copy, not a symlink) and `launchctl bootstrap
gui/$(id -u)` it. Logs: `~/Library/Logs/exobrain/lineup-watch.log`.

## Tool 5: `bin/roster-watch` (launchd, every 30 minutes)

Diffs the roster's injury statuses, our pending claims, and pending
transactions aimed at the team against the last run. New events go to
`.cache/incidents.jsonl`, a banner, and (when judgment is needed) the
`fantasy-incident` routine via the Console's `run-routine.sh`. Install like
`lineup-watch` with `com.exobrain.roster-watch.plist`.

A swap that the review holds sends no banner when it is worth less than 0.25
points of title odds on the absence model (`espncli/depth.py`,
`QUIET_HOLD_BELOW`; the incident row carries `quiet` and `title_value`). The
model covers RB and WR swaps while the playoff berth is safe. In every other
case the banner goes out as before, and the gate, the review and the
auto-file lane do not change.

Swaps that clear the waiver gate or the K and D/ST stream rule are banners
with Do it / Skip, except one lane that files by itself (Alex, 2026-10-22):
a free-agent K or D/ST, for our bench K or D/ST of the same position, when
the last `rival-scan` build shows another team with the same need, and the
drop is not already in a pending claim or offer. It files through `espn-tx`
and banners "filed" with an Undo button; an unverified write banners the Do
it buttons instead. Every free-agent banner, filed or not, is a row in
`forecasts/fa-races-<season>.jsonl`, and `rival-scan --settle` counts how
often a rival took an unfiled one first. `tests/test_roster_watch_autofile.py`
holds the lane to those conditions.

The plist runs the job under an interpreter that holds **Full Disk Access**
(the uv-managed CPython under `~/.local/share/uv/python/`), not
`/opt/homebrew/bin/python3`. The routine it starts spawns the Things 3 MCP
server, which reads the Things database in its Group Container, and macOS
charges that read to the launchd job's root process. When the root has no
Full Disk Access, sandboxd raises the "would like to access data from other
apps" dialog, and for a bare binary that grant never persists: the row lands
in TCC.db with no code requirement, whatever the signature (ad-hoc and
Apple Development both tested on 2026-09-30), so the dialog returns on every
incident. A root with Full Disk Access never reaches that check at all. The
same rule is why the Console's own routines (root `/bin/bash`, which holds
Full Disk Access here) and Console chats never see it.

Two traps when changing the root: `bash -c "python ..."` with one command
execs it, so python becomes the root anyway; and the Homebrew python
launcher execs `Python.app`, which makes python its own responsible process
even as a child of a bash wrapper. If the uv python ever loses Full Disk
Access or moves (its path carries the patch version), the dialog comes back
and this paragraph is the explanation.

## Tool 6: `bin/forecast` (the weekly prediction-and-review loop)

Alex's standing instruction from 2026-09-17: every week opens with MIST's own
50% and 90% intervals on every rostered player, both team totals and the
league standing after the week, and closes with a review of where reality
landed. ESPN is one input among five, and the intervals are MIST's judgment,
so this tool never predicts them. The win probability is the exception
(2026-12-14): it is the lineup model's kickoff view, and `record` refuses a
stated number. It:

- `forecast dossier --week N --save f.json` builds the evidence pack: weekly
  projections from ESPN, Sleeper and CBS, unit-normalized
  per position (CBS scores a passing touchdown 6, not 4; the factors
  print at the top), the consensus and spread, each player's season log against
  ESPN's number, injury status, the Vegas line and implied total, the historical
  actual/projection ratio quantiles by position and projection tier, and a
  mechanical baseline (consensus times bootstrapped ratio, every matchup
  simulated 5,000 times) that the review uses as a yardstick. The `model`
  block holds the kickoff view: the win probability and the two expected
  totals.
- `forecast record mist.json --dossier f.json` validates MIST's forecast (the
  50 inside the 90, every player present, no stated win probability), adds
  the model's win probability and files `forecasts/<season>-wNN.json`,
  committed.
- `forecast settle` scores the finished week for MIST and the baseline;
  `forecast history` is the season coverage table. For the win probability
  it prints the Brier score by source (stated by hand through week 14 of
  2026, computed after it). It also prints the drift test from the odds
  log: the mean change from the filed number to the last number before the
  first lock. A calibrated forecast has a mean change of zero.
- `forecast calibrate` rebuilds `.cache/residuals.json` from Sleeper's weekly
  projections and actuals over the two seasons before this one and this one
  (gitignored; about 12,000 player-weeks). The Tuesday routine runs it after
  `settle`, so the library includes the week just played.

- `forecast playbook` rewrites the playbook's Season log grouped by
  `### Week N` headers (newest first), each week opening with its Forecast
  table and Review scorecard rendered from the JSON; every dated bullet is
  kept verbatim. `record`, `settle` and `note` run it automatically.
  `forecast note --week N --review "..."` (or `--forecast`) attaches MIST's
  commentary so it renders inside the block.

The Tuesday routine runs `settle` first and the new week's forecast last. The
JSON schema MIST writes is spelled out in `routines/tuesday.md` step 7.

## Tool 7: `bin/chat-watch` (launchd, every 10 minutes)

`com.exobrain.chat-watch` asks `espn chat --unanswered` which threads end with
somebody else's message, drops the ones already handled by message id, and
splits what is left two ways.

- **League-wide threads** (`CHAT`, `CHAT_ALL_MEMBERS`) go to a headless Claude
  on `routines/chat.md`, which writes a draft through `bin/chat-draft` and
  never posts. Six drafts a day, enforced in the watcher rather than the
  prompt: a prompt is a request, a counter is a limit.
- **Direct messages** (`CHAT_DIRECT_MESSAGE`) are escalated to Alex instead,
  never answered unattended (his instruction, 2026-09-20). So is anything from
  a manager we have a trade in flight with, whatever thread it arrived in.

An escalation is three deliveries, grouped per thread: a Discord DM from the
bot to Alex's own DM channel (`DISCORD_NOTIFY_CHAT_ID` in the harness `.env`,
so a leaguemate's message never reaches a channel the friend group can read),
a `mist-notify` banner linking straight to the chat, and a new MIST Console
chat titled `Fantasy DM: <team>` and seeded with the thread plus the standing
"draft it, do not send it" instruction. It uses `POST /sessions` rather than
`/quick-new` on purpose: `/quick-new` also makes the main window jump to the
new chat, and yanking Alex out of what he is typing costs more than a chat he
finds when he looks.

The three paths fail independently (bot token, Console not running, notifier
permissions), so the message id is burned only when **at least one** landed.
All three failing while the id is marked handled anyway is how a DM would
disappear without anybody noticing.

```
bin/chat-watch --dry-run --force     # classify everything waiting, send nothing
bin/chat-watch --self-test           # exercise the Fable -> Opus fallback chain
```

Logs: `~/Library/Logs/exobrain/chat-watch.log`. State (handled ids, drafts per
day): `.cache/chat-watch.json`.

## Tool 8: `bin/nudge-watch` (launchd, at 30-minute intervals)

A nudge is one short DM to the manager of a different team about a lineup
problem that the manager can correct. Two examples: a starter on a team that
does not play this week, and a bench player who projects more points than a
starter. A nudge is useful when the opponent of a rival can win with a lineup
change. The value of that game to us comes first, from
`season_sim.py --force`. Each spec is a JSON file in `.cache/nudges/`
(gitignored, because it identifies a DM thread). The docstring shows the
format: the team, the thread, and the rules in sequence, each with its
message text.

When ESPN is on the week of the spec, the watcher reads the lineup of that
team at each check. The first rule that holds becomes a `chat-draft`, with
the Send / Rewrite / Skip banner and a Discord DM. If a different rule holds
at a subsequent check, the watcher replaces the draft. If no rule holds (the
manager corrected the lineup), the watcher skips the draft and sends Alex a
notice. Thus a delayed tap on Send cannot post a message that is no longer correct.

A rule holds only while all of its players are unlocked and all of its bench
players are healthy. Nothing goes out without Alex's tap. Each spec sends
one message at most, and the watcher makes no new drafts from 22:00 to 08:00.

```sh
bin/nudge-watch list
bin/nudge-watch --dry-run                  # what it can do now
bin/nudge-watch --dry-run --assume-week 6  # test a spec before its week opens
```

Install like `lineup-watch`, with `com.exobrain.nudge-watch.plist`. Logs:
`~/Library/Logs/exobrain/nudge-watch.log`. When no spec is armed, a check
writes one log line and stops.

## The scans (2026-09-20): `bin/volume`, `bin/swap-scan`, `bin/stream-scan`, `bin/league-scan`

All read-only, all `--json`, all built the night Alex asked what else would
raise the odds. The shared pieces live in `espncli/value.py`: `ros_rate`
(the one in-season currency: half ESPN's static preseason `season_proj`,
half the live weekly projection, season PPG from week 5) and the spread model
(`player_sd`, `win_prob`, `best_swaps`, `best_fill`) that turns the playbook's
variance rule into a number in `espn check` and `espn matchup`.

| Tool | Reads | Says |
|---|---|---|
| `volume roster/fa/league/player` | nflreadpy weekly stats + snap counts, ESPN rosters | targets, target share, WOPR, snaps, BUY/SELL/ROLE flags; writes `.cache/player-sd.json` |
| `swap-scan` | roster, wire, settings, Sleeper trending, the volume cache, the pending list | every bench-for-wire swap over the horizon, counted in the games we still play for the title (2026-12-16: the `.cache/leverage.json` weights split those games and no longer set the scale, so a gain is points) vs a gate of 1.0 point a game; never a second QB/TE; a drop already spent in a pending claim is marked `pending_drop` and roster-watch skips it; bye holes |
| `stash-scan [--banner]` | roster, the injured wire, Rotowire news, `.cache/leverage.json` | injured free agents priced as playoff stashes: 0.53 x (rate x return factor - the starter each would replace) x the per-week weights from his return week, gate +20; `--banner` sends one Do it / Skip banner for a PASS that fits the open IR slot |
| `stream-scan` | `espn team/nfl/stream` | the K and D/ST thresholds, byes two weeks out |
| `playoff-scan [--trades]` | every roster and the wire on ESPN's projection for each playoff week, `.cache/leverage.json`, the pending list | the playoff weeks alone, in title points (2026-12-01): our best lineup in each week, the rostered players who start in none, each free agent who raises one of those lineups with the starter he replaces, and each team's lineup in those weeks. `--trades` (before the deadline) adds the 1-for-1 and 2-for-1 deals that raise our title odds while the partner gains points in the regular-season weeks that are left |
| `league-scan` | every closed week's lineups, every period's transactions | zeros started, bench points left, offers answered, per manager |
| `rival-scan [--brief] [--record] [--settle] [--team NAME]` | the league log (`espncli/league_log.py`: the activity feed, every period's `mTransactions2`, the pending rows), this week's and next week's rosters, the waiver pool, `league-scan` | the other twelve teams (2026-10-22): uncovered needs this week and next, adds, K and D/ST streams, claims won and lost, when each manager acts and was last seen; the wire with this league's own claim rates (2 of 68 drops claimed by another team through week 7); the opponent's holes with the free agent who fills each; the bye race; trades in review, votes, visible proposals. `--brief` is the check-in text, `--record` and `--settle` score the waiver odds in `forecasts/rivals-<season>.jsonl` (team ids only). Every ESPN tool's banner carries its 48-hour digest (`espncli.client.league_lines`), and the Scorebug WIRE tab shows the same |
| `trade_scan.py --json` | rosters on `ros_rate`, the season sim | 1-for-1 and 2-for-1 proposals priced in title and bye odds |
| `season_sim.py --json` | rosters on `ros_rate`, results so far | bye/playoff/title odds for the Tuesday log, each team's odds to reach the semifinal and the final, and our playoff road (2026-12-01): for each playoff week, how often we play, our win rate when we play, and the opponents. An empty lineup slot is rated at the `REPLACEMENT` level |
| `season_sim.py --leverage [--json]` | the same, on common random numbers | what each lever is worth to us: title odds with us placed at each seed, a win in each remaining week (bye and title points), a point of Points For, a point in each week including 15-17, the projected points worth 1% of win probability, and the per-week weights for valuing a player; sigma is measured from the played weeks once there are 4 |
| `season_sim.py --live --force 6:TEAM` | the same, with the week in progress at ESPN's live projection and chosen games decided | what another team's game is worth to our bye odds: run once per result and take the difference |

Tests: `tests/test_playoff_scan.py` (a free-agent QB over a star on the playoff weeks, a trade offered only when both sides gain, an empty slot priced against the wire, a playoff week that is over left out), `tests/test_stash_scan.py` (a planted star passes; a player who would not start for us, season-ending news and a held IR slot never do), `tests/test_fantasy_season_sim.py` (the leverage report is an intervention: a zero bump changes nothing, a forced win never lowers the bye odds), `tests/test_fantasy_value.py` (both sides of the variance rule with
planted lineups), `tests/test_swap_scan.py` (the gate's positive control and
the second-TE rule), the opponent-hole case in `tests/test_espncli.py`, and
`tests/test_league_log.py` (each feed message type's team field, including the
slot-and-team id overlap, the `auto` rollover rows, dedupe, pending order, the
claim-rate math, and the Worker's `wire.js` on the same fixture).

## The switch: `bin/season` (2026-12-28)

`bin/season off` stops this system, and `bin/season on` starts it again.
`status` reads each part from its own source and compares it with the last
command. `is-on` gives other scripts an exit code.

| Part | Count | What `off` does |
|---|---|---|
| launchd jobs | 9 | unloads and disables 8 of them, so they stay off when the Mac starts again |
| Cloudflare Workers | 2 | removes the cron and closes the route |
| GitHub workflows | 2 | disables them |
| cloud Claude routines | 4 | nothing, but it tells you which ones are on |

One job stays on (`KEEP_ON` in the script): `bin/standings-post`, the chart in
the league's Discord channel. It posts one time for each week that ESPN closed,
on Tuesday or, if ESPN is late, on Wednesday. It needs the ESPN login,
Playwright and the Discord bot token, and no other job. When ESPN refuses the
login, it takes the new one from Chrome. If Chrome has none, the third failed
run sends an alert. The channel id is in the gitignored `standings-post.json`:
`{"channel_id": "..."}`.

Do not stop the Mac jobs by hand. The hub reads a silent Mac as an outage:
after 35 minutes it sends a DM and starts the cloud copies. Thus `off` stops
the cloud first, and `on` gets a heartbeat to the hub before it starts the
hub's cron.

Claude Code asks for an approval before it changes a routine, and a script has
nobody to give it. An attended session sets the four routines with its
RemoteTrigger tool. Exit code 3 means that only this step remains. While the
Mac is on, a routine only reads the heartbeat and ends, so this step can come
last.

`bin/sunday-poweron` and the fantasy steps of the two briefing skills read the
same switch. If the root daemon armed a power-on before the stop, only root
can cancel it. Alex stopped `nudge-watch` in November, and `on` does not start
it.

## The season on autopilot: `routines/`

`routines/COMMON.md` plus `lineup.md`, `tuesday.md`, and `incident.md` are
the prompts for the headless Claude runs (Opus 5.6, via the MIST Console's
routine runner; the scheduled `~/.claude/scheduled-tasks/fantasy-*` notes
only point at these files, so the prompts are versioned here). `lineup-watch
--fix` and `roster-watch` are the deterministic layer underneath. The whole
arrangement, with its standing limits, is written up in the playbook's
"Season operations" section.

**Dependencies outside this repo.** Three pieces call into the private
`mist-console` repo (checked out at `~/Documents/mist-console` on Alex's
machine) and will not work on a fresh clone without it: `bin/roster-watch`
launches the incident routine through its `run-routine.sh`, `bin/routine-guard`
execs its `run-routine-ontime.sh`, and `draftbot/supervise.py` reports through
its `bin/mist-progress`. Those paths are absolute and machine-specific; point
them at your own routine runner (or remove the calls) before running any of
the three. Everything else here needs only this directory and the gitignored
credential file.

### What happens when the Mac is off

- The two watchers are `StartInterval` jobs with `RunAtLoad`: they run at
  login or boot and then on their interval. Missed intervals are not replayed,
  and they do not need to be: each run reads the current state, so the first
  run after boot repairs anything still repairable. A lock that passed while
  the Mac was off is gone.
- The scheduled routines are hand-managed plists in `launchd/` (copied, never
  symlinked, into `~/Library/LaunchAgents`; the Console's routine editor does
  not own them, which is why they have no `routines-meta` entry). Each goes
  through `bin/routine-guard` (run with `/bin/bash`, not `/bin/sh`, which
  exits 126 under launchd here; weekday check: the Console's on-time wrapper
  checks time of day only, and a RunAtLoad on a Monday evening ran the
  Tuesday routine once) and then the Console's `run-routine-ontime.sh` with a
  window and retry slots: lineup 17:30-23:30 daily (fires 17:30, 19:30,
  22:05), Sunday lineup 10:35-11:50 (10:40, 11:10; after the noon window's
  10:30 inactives) and 14:30-15:20 (14:35, 14:55; the 3:05/3:25 window),
  Tuesday 18:00-23:30 (18:00, 20:00, 22:05). One completed run per day per routine; a transient
  failure leaves the day unstamped so the next slot retries; a boot inside
  the window runs it. The Mac's nightly 9:58 PM `wakepoweron` (pmset) means a
  Mac shut down all day still gets the 22:05 slots.
- The Mac has system sleep disabled (`pmset SleepDisabled 1`), so "asleep" is
  not a case; only powered off or dead battery. The one uncovered hole is a
  Mac that is off across Sunday late morning: the noon-lock repairs then wait
  for boot. `bin/sunday-poweron` plus `launchd/com.exobrain.sunday-poweron.plist`
  (a root LaunchDaemon; install commands in the script header) arm a
  Sunday 10:20 power-on each Monday; pmset holds only one repeating wake and
  the nightly one has it, so this is a weekly one-off.

### API facts that cost time to learn (2026-09-07)

- **`site.api.espn.com` answers 403 to non-browser clients** (Akamai).
  `site.web.api.espn.com` serves the same routes and does not. The fantasy
  host `lm-api-reads` is unaffected.
- **Fetching players by id needs `view=kona_playercard`.** `kona_player_info`
  returns HTTP 400 for `filterIds`, and the `/players` path ignores the
  filter entirely and returns the whole pool.
- **`sortAppliedStatTotalForScoringPeriodId` is ignored**, so `fa` pulls a
  pool sorted by ownership and sorts client-side.
- **Weekly projections exist only for the current scoring period.** A future
  `--week` shows the roster with no projections; that is ESPN, not a bug.
- **`rosterForCurrentScoringPeriod` is keyed to the requested period**, so a
  past week's matchup shows the lineup that actually played.
- **The injury report is ~9 MB** and the edge cuts it off mid-body about one
  time in three; the client retries and caches it for 30 minutes.
  From 2026-12-26 the client asks for gzip, and the transfer is 0.36 MB. The
  cut rate with gzip is not measured.
- **`X-Fantasy-Filter` stat trimming** (`filterStatsForTopScoringPeriodIds`)
  works and is what keeps the wire query small. Codes: `00S` season actual,
  `10S` season projection, `11SW` week projection, `01SW` week actual.
- **Activity feed semantics are unverified.** The league had no transactions
  when this was built; the message-field mapping (178/180 add, 179/239 drop,
  181/244 trade) follows the espn-api package. Check it against the first
  real move.
- **`fan.api.espn.com/apis/v2/fans/<SWID>` needs the braces percent-encoded**
  (`%7B...%7D`). Raw braces return `{"message":"fan not found"}` for *every*
  SWID including a made-up one, so the error reads like a missing account and
  is really a URL parse failure. Encoded, it returns the account's My Teams
  record, which is where the fantasy team shows up on espn.com and in the app.
  Always run the bogus-SWID control before believing a "not found" here.
- **A player record holds the NFL club of today, for every week** (found
  2026-12-29). A roster view of a past week gives each player's
  `proTeamId` as it is now. A player who was released or changed clubs after
  he played has no game in that week on that club, so a reader that takes
  the kickoff from the club sees a bye. `entry_row` now reads the week's
  points when ESPN's stat entry for the week holds stats, and shows the
  opponent as "?". Before the repair, 27 roster rows of 2026 had no points
  and 11 of 176 team-games were up to 16 points short in a late read. The
  control that found it: the starters of each team-week must sum to ESPN's
  official score (`research/season_retro.py`).
- **A player card holds one week's projection**, whatever the stat filter
  asks for, and every week's actual points. For the projections of a past
  week, ask the player pool with `filterIds` for that period, 50 ids to a
  request (`Espn.pool(..., period=w)`). The stored value is the pre-game
  projection (its correlation with the result was 0.46 to 0.58 in three
  weeks of 2026, where a live value would be near 1).
- **The activity feed has an add and its drop as two rows** (found
  2026-12-29). A waiver run executes all of its claims at one timestamp, so
  a match by time gives each add of a run the first drop of that run. The
  pair is in `mTransactions2`: an EXECUTED row of type WAIVER or FREEAGENT
  holds the ADD item and its own DROP item. A FREEAGENT row has no
  `processDate` (use `proposedDate`), and the row's time and the feed's time
  differ by approximately one second. `research/season_retro.py` (`swaps`)
  reads the pairs, and it counts the adds that have no row.

## The endpoint catalog and the request trace (2026-12-26)

ESPN publishes no documentation, and a list of endpoints that a person keeps
by hand goes out of date. Two tools replace such a list.

- `bin/espn-endpoints` writes [`ENDPOINTS.md`](ENDPOINTS.md) and
  `endpoints.json` from ESPN's own artifacts. The core API serves a WADL file
  for v2 and for v3
  (`https://sports.core.api.espn.com/v2/application.wadl?detail=true`). The
  scripts of the fantasy web app hold the view names and the path templates,
  and also the keys of the `X-Fantasy-Filter` header. The site, CDN and news
  hosts publish no route list. For these hosts the tool sends one GET to each
  candidate in its `SITE_ROUTES` and records the status. Then the tool marks
  each view, key and route that the code in `fantasy/` uses. Each run prints
  the changes from the last catalog, for example a new view or a route that
  ESPN removed. Run it before each season, and when an ESPN response changes.
  With `--probe` it also sends each view name to the league with the league
  cookies, and records sizes and key names only.
- `bin/espn-trace -- <command>` runs one command with a recorder on
  `PYTHONPATH` and prints each type of request that the command made: the
  count, the number of bytes that came back, the time, and if the request had
  `Accept-Encoding: gzip`. Run it before and after a change to a fetcher. The
  recorder sees only urllib in a system Python. The command runs as given, so
  give a watcher its own `--dry-run`.

### What the audit measured (2026-12-26)

- **ESPN compresses only on request.** urllib does not send
  `Accept-Encoding`, so each fetcher sent plain requests until this date. The
  five-view league read was 12.2 MB and is 1.6 MB with gzip, and the injury
  report went from 8.8 MB to 0.36 MB. A page of prop lines from the core API
  went from 413 kB to 8 kB, and Sleeper compresses in the same way.
  `tests/test_espn_trace.py` fails when a new
  file in `fantasy/` calls `urlopen` and does not send `Accept-Encoding`. The
  test holds the list of the files that stay plain, and the cause for each.
- **A compressed HTML page can be a different copy.** CBS keeps one cached
  copy for plain requests and one for gzip requests. On 2026-12-26 the two
  copies had a different player in row 100 of the WR table, where two
  players had the same projection. Compare the parsed rows before you change
  an HTML fetcher.
- **An unknown `view` gives the default league document** and no error. A
  known view with nothing to show gives a smaller document. Thus ESPN knows
  a name when the answer is different from the default, and
  `espn-endpoints --probe` uses that test.
- **The `players` filter does not make `mRoster` smaller.** Each shape of
  the filter returned the same 6.5 MB. `rosterForTeamId=<team>` returns the roster of
  one team (501 kB, or 92 kB with gzip). `mRosterPreGame` returns each
  roster with no rankings and no outlooks (53 kB).
- **`/seasons/{year}/players` takes a flat filter.** On this path the keys
  are at the top level of `X-Fantasy-Filter`, not in `players`. With the
  keys in `players`, the path ignores the filter and returns the full pool
  (56 MB for `kona_player_info`).
- **Stat corrections are on that path**: `view=mStatCorrections` with
  `filterStatCorrectionsForScoringPeriodId`,
  `filterStatsForCurrentSeasonScoringPeriodId` and `filterStatsForSourceIds`.
  Week 14 had 19 corrected players and week 15 had 4. Each row holds the
  corrected stats and `updatedStatOriginalValues`. From 2026-12-27
  `espn corrections` reads them.
- **`/communication/topics` ignores each filter** and returns each topic
  (911 topics, 1.4 MB, of which 853 are transaction records).
  `/communication/` with `view=kona_league_communication` and
  `{"topics": {"filterType": {"value": ["CHAT", "CHAT_DIRECT_MESSAGE", "CHAT_ALL_MEMBERS"]}}}`
  returned the same 14 chat topics and the same 148 messages in 160 kB. A
  `limit` needs a sort key, or ESPN answers 400.
- **ESPN sends a weak ETag.** A conditional GET returned 304 with no body for
  `mSettings`, `mTeam` and `mStatus` when nothing changed.
- **`mStandings` holds ESPN's own playoff simulation**
  (`teams[].currentSimulationResults`, `playoffClinchType`). No tool reads
  it. It is an external number to compare with `season_sim.py`.

## Which ESPN account owns the team

Two places on this Mac answer "which login is Chaos Legion under", and both
beat guessing from a display name (ESPN auto-assigns `ESPNFANnnnnnnnn` to
accounts that never set one, so it is not a sign of a throwaway account):

- Chrome local storage key `FAN_EMAIL_PROFILE_<SWID>` holds the email ESPN has
  on file for that SWID.
- The `ESPN-ONESITE.WEB-PROD.token` cookie is a Disney ID JWT; its middle
  segment carries `sub` (the SWID), `email`, `identity_id`, and `nbf` (when
  the identity was created). Decrypt it with the same Chrome Safe Storage key
  `ff refresh` uses. Its second base64 segment needs `=` padding.

A login that shows no leagues is almost always a different session, not a
different account: check the SWID on the device that is missing them against
the one in `espn-credentials.json`.

## Credentials (gitignored, not in the repo)

`espn-credentials.json` holds the ESPN session and is **gitignored** (see the
repo `.gitignore`, "Fantasy football" block). It is `chmod 600`. Shape:

```json
{
  "league_id": <leagueId>,
  "season": 2026,
  "espn_s2": "<long URL-encoded session cookie>",
  "SWID": "{GUID}",
  "team_id": <teamId>,
  "team_name": "Chaos Legion"
}
```

`espn_s2` and `SWID` are **ESPN account session cookies**, not a scoped API key.
Treat them like a password: they authorize reads of any private league the
account can see. That is exactly why this stays local and never touches a
third-party MCP server.

### Rebuilding the credentials

The cookies were pulled from Chrome's cookie store (Alex is logged into
espn.com there). To rebuild or refresh:

- **Automatic:** `ff refresh` copies Chrome's cookie DB, decrypts the ESPN
  cookies with the "Chrome Safe Storage" key from Keychain (triggers a one-time
  macOS Keychain prompt -- click Allow), and rewrites the file. Requires being
  logged into espn.com in Chrome. On a first run with no credential file yet,
  set `ESPN_LEAGUE_ID` (the `leagueId` in your league URL) and optionally
  `ESPN_SEASON`; `ff refresh` seeds the file from them.
- **Manual:** in a browser logged into ESPN, DevTools -> Application -> Cookies
  -> `espn.com`, copy `espn_s2` and `SWID` into the JSON above.

ESPN cookies last roughly a year but rotate on password change or logout. When
`ff` reports auth rejected (HTTP 401/403), run `ff refresh`.

## Known league quirks

**Duplicate team: resolved 2026-08-23.** Alex's SWID briefly owned two teams here,
the ESPN default team and "Chaos Legion". The default one
has since been deleted. The `team_id` pin in the credential file still resolves
to Chaos Legion and is harmless, so it stays as belt-and-braces against the default team
reappearing.

**Odd league size.** The league grew to **13 teams** on/around 2026-08-23, so
ESPN's generated schedule carries 14 slots per week and one team has no opponent
each week. In the raw `mMatchup` view that shows up as a matchup with `home` set
and `away` absent, which is a real bye and not a parsing error. Anything that
walks the schedule has to tolerate a missing side.

## Privacy

No real names anywhere in this dir or the tool output (output redacts league
members to initials). The credential file and the other managers' SWIDs are
opaque GUIDs in the gitignored file only. What is and is not tracked:

- **Tracked:** the code, the routine prompts, `forecasts/*.json` (weekly
  forecasts, team names only) and `ledger.json` (the calibration ledger).
  Also tracked: `forecasts/odds-<season>.jsonl` and
  `forecasts/status-<season>.jsonl` (NFL player ids, team ids, injury tags
  and projections, no owner), and `espncli/capture_prior.json` (league
  sums, no team id).
- **Gitignored:** `espn-credentials.json`, `.cache/`, the draftbot runtime
  files, and `watchlist.json`, the live scouting state `roster-watch` reads
  (players and teams with a `why` and a `trigger`; the Tuesday routine
  rebuilds it). A fresh clone has no watch list until that routine writes one;
  `roster-watch` and `roster-news --watch` treat a missing file as empty.

## Live week dashboard (Scorebug)

The dashboard runs in the cloud: see `scorebug/README.md`. `bin/ff-dash`
(launchd `com.exobrain.ff-dash`) is now the Mac's publisher of the model
snapshot, and <http://127.0.0.1:5023> redirects to the cloud app. Design
tokens are in `dashboard/DESIGN.md`.

A snapshot run can exit 0 and still report a fault that it survived: the
kickoff view raised in a game (that game then shows the lineups as set), or
the season table or the Wire analysis was skipped. The publisher writes one
line to `~/Library/Logs/exobrain/ff-dash-error.log` when such a fault
appears and one when the faults clear, and <http://127.0.0.1:5023/status>
holds the current ones in `faults`. A kickoff-view fault also sends one
banner and one Discord DM for each kind of fault in a fantasy week. No run
ends the publisher thread: a snapshot that passes its 600 s timeout is
logged and the next run goes out. Tests: `pytest
tests/test_fantasy_dashboard.py`, and `bin/plant-faults
tests/faults/fantasy_dashboard.py` for the 27 planted faults behind them.
