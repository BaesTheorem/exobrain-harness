# Tuesday routine (6:00 PM CT): review, recap, ledger, waivers, trades, tendencies, forecast

Follow `fantasy/routines/COMMON.md` first. If today is not Tuesday, stop.

0. **Settle last week's forecast and write the review** (Alex's standing
   instruction, 2026-09-17; the playbook's *Weekly forecast and review*
   section is the rule). `fantasy/bin/forecast settle` scores MIST's 50% and
   90% intervals and the mechanical baseline against the week's actuals;
   `fantasy/bin/forecast history` gives the season coverage and, from week 3,
   the per-source error ranking (which of ESPN, Sleeper, CBS, the market
   and the consensus ran hot, by MAE); note it. A source marked `retired` is
   no longer pulled, and its rows are from the weeks it answered: FantasyPros
   holds weeks 3 to 7 of 2026, the top 10 of each position only, so its
   number is no comparison with the others. (FFToday, retired the same day,
   never gave a value on a Tuesday and has no rows.) Do not
   reweight sources by hand: the consensus is an equal-weight mean, and hand
   moves off it are on probation (playbook, 2026-10-15). It also prints the weighted interval score (MIST against the
   baseline on the same lines), where results landed in six slices of each
   forecast, and the closing line value of MIST's leans off the market;
   quote all three in the review. It also prints the win probability by
   source (stated by hand through week 14 of 2026, computed after it) and
   the drift test: the mean change from the filed number to the last number
   before the first lock, with its se, and the Brier score by day of the
   week. Quote the drift line. A calibrated forecast has a mean change of
   zero. If the mean is outside +/- 2 se, write that in the review as a
   model fault for an interactive session. Do not adjust a number by hand
   (playbook, *Weekly forecast and review*, 2026-12-14). Two alarms, sized so a calibrated
   forecaster trips them about 1 season in 20 (backtest R88, 2026-10-15):
   season-to-date 50% coverage outside 0.50 +/- 1.25 / sqrt(lines), checked
   from week 3; and from week 6, one middle landing slice at 35% or more.
   A lean that keeps pointing against the line's later move is a reasoning
   signal too. Then
   `cd fantasy && python3 -m ffmodel.fpranks score`: MIST's ranks against
   FantasyPros' consensus on FantasyPros' own method, every saved week
   (lower is better for MIST); quote last week and the running mean. Then judge each
   miss: was it variance inside a well-shaped band (log it, change nothing)
   or a reasoning error (a role read that was wrong, a source weighted
   wrongly, a band too narrow for the position)? Write the coverage numbers,
   the reasoning misses, and any rule change as the week's judgment:
   `fantasy/bin/forecast note --week <last week> --review "<text>"` renders
   it into that week's Review block at the top of its Season log section
   (the scorecard table above it is generated; never edit inside the
   markers), and a dated Season log bullet under the current week's header
   carries the same conclusions. A strategy change needs a failed reason, not a
   number outside a band; three weeks of 50% coverage under 0.35 or over
   0.65 is the signal the band widths are wrong. If `settle` says the week is
   not over, stop this step and say so.
1. **Recap.** `fantasy/bin/espn matchup --week <last week> --json`,
   `fantasy/bin/espn scoreboard --json`, `fantasy/bin/espn teams --json`
   (record, points for, and WAIVER PRIORITY, which resets weekly by reverse
   standings). Season log line (dated bullets go under the current `###
   Week N` header, below the generated Forecast and Review blocks;
   `forecast playbook` regroups any that land elsewhere): score, opponent,
   record, points-for rank,
   waiver priority, and one sentence on what decided it, judged as process.
   **Then the stat corrections (2026-12-27).** Run `fantasy/bin/espn
   corrections --new` one time and read the output. It reads the changes
   that the NFL made to official statistics after the games (ESPN's Stat
   Corrections page). The span is this week and the two before it. It prints each
   change in this league's points, with the fantasy team and slot that held
   the player. For a decided matchup with a corrected starter it prints the
   two totals with the corrections and without them. `--new` shows a
   correction one time and then records it in
   `fantasy/forecasts/corrections-<season>.jsonl`. Most runs print none:
   through week 16 of 2026 ESPN listed 616 corrected lines, and 8 had points
   in this league. 1 of the 8 was on a starter, and no result changed. Record a
   correction on a starter of ours or of our opponent in the Season log,
   with its points. A line that says THE WINNER CHANGED moves a record, and
   in weeks 15 to 17 it moves the bracket. Put that line first in the
   notification of step 6. A line that says NOT in the score yet is a
   correction that ESPN's list holds and its totals do not. Report that
   line also. When the corrected player is in a settled forecast, write in
   the review that `settle` scored the earlier number.
   Then the bye race, which is the season's actual objective (a top-2 seed
   skips a single-week round; for us it was worth 8.3 points of title
   odds on 2026-10-15, measured by `season_sim.py --leverage`; quote the
   latest number in points): `fantasy/bin/ff standings` shows the cutline; log games and
   points ahead of or behind the #2 seed, and name the teams we are racing.
   **Then the bye odds themselves**: `python3 fantasy/season_sim.py --sims
   20000 --json` folds the results so far into the simulation and prints
   our `bye`, `playoffs`, `champ` and `seed1` probabilities; log them every
   week beside last week's, so the objective has a number and a trend.
   The same JSON has `mine.playoff` (2026-12-01): for each playoff week, how
   often we play, our win rate when we play, and the opponents with their
   share. Log the semifinal and final lines.
   **Then the levers**: `python3 fantasy/season_sim.py --leverage --sims
   40000` prints what a win is worth each remaining week, the projected
   points worth 1% of win probability, and the per-week weights (weeks
   16-17 against a regular-season week). Log the exchange rate and the
   week 16/17 weights; *The strategic thesis* rules 2 and 4 read them.
   **Run `fantasy/bin/volume build --fresh` here** (nflverse posts the
   week's stats by Tuesday) so every scan below reads this week's volume.
2. **Ledger.** `python3 fantasy/ledger.py settle`; note the running score in
   the Season log. Only settled ledger results may change how the board is
   built next year.
3. **Waivers.** Priority resets weekly, so never hoard it; but a claim still
   has to clear the gate. **Start with `fantasy/bin/swap-scan`**
   (Alex, 2026-09-20: actively monitor for these): it prices every
   bench-for-wire swap as `(add - drop) x horizon`, the horizon counted in
   games we still play (regular-season weeks left plus the playoff weeks that
   are not our bye or after a playoff loss; the `--leverage` weights only split
   those games, since 2026-12-16), against a gate of 1.0 point a game (2.5
   until the 2026-10-15 backtest), and marks the ones that clear it, with position maximums
   applied (WR sits at 8/8 since the Bateman add, so a WR add needs a WR
   drop), never a second QB or TE, with Sleeper's 24-hour adds (`heat`, the
   national wire) and the volume flags beside each candidate, and the bye
   holes two weeks out with the bench cover for each. A PASS is a candidate,
   not a verdict: check the role evidence before filing, and a swap that
   fails the gate on points can still clear it on the role condition (a
   `ROLE` mark: BUY or ROLE-UP from the volume feed). **Then
   `fantasy/bin/stream-scan`**: the D/ST and K thresholds; a STREAM there is
   a candidate under the same drop rules. **Then, from week 9 or whenever our
   IR slot is empty, `fantasy/bin/stash-scan --banner`** (Alex, 2026-10-14):
   injured free agents priced as playoff stashes, `0.53 x (rate x return
   factor - the starter he would replace) x the --leverage weights from his
   return week`, gate +20. It banners Alex once for a PASS that fits the open
   IR slot; a PASS that needs a bench spot is logged for his decision, never
   filed. **Then, from the week our bye odds reach 95% or the regular season
   ends, `fantasy/bin/playoff-scan`** (2026-12-01; the 95% line is MIST's
   choice and has no backtest): it prices our lineup and every free agent
   on ESPN's projections for the weighted playoff weeks alone, in title
   points. `swap-scan` and `stash-scan` price a rest-of-season rate, and a
   star's rate can hide a bad playoff matchup (our QB on 2026-12-01: a
   different free agent projected above him in each of weeks 16 and 17).
   A row is a candidate: check the role and the news, then file it under
   the playbook's playoff rules in *Never a second QB or TE*. Drop only a
   player the scan shows as a spare. The position maximums still apply.
   **Week 15 with the bye held is the rehearsal for weeks 16 and 17
   (2026-12-10).** A dead slot costs about 9 title points in week 16 and 13
   in week 17, more than every add on the wire together, and a fault found
   in week 15 costs nothing. In that week's Tuesday run:
   (a) `fantasy/bin/espn nfl --week 16` and `--week 17`: write each
   starter's kickoff day in the Season log, and name each game whose status
   is `TBD`. The NFL sets some Saturday games late, and ESPN holds a
   placeholder time for them until then (Sat 11:00p in `espn nfl`, Sun 2:01a
   in `espn team`), which is not a lock time. Each lineup run reads the
   slate again until no starter's game is TBD.
   (b) Make sure that the cloud fallback ran in the last 7 days (`gh run list
   -R BaesTheorem/fantasy-cloud --workflow watch --limit 5`). Weeks 16 and
   17 lock on Christmas Eve, Christmas Day, New Year's Eve and two
   Saturdays, when the Mac can be off for a day. The Mac's power-on
   schedule holds Sunday 10:20 AM and 9:58 PM each day only (`pmset -g
   sched`). On a lock day that is not a Sunday, the cloud fallback is thus
   the only lane while the Mac is off: tell Alex those days in this run's
   notification.
   (c) Make each week 16 add as a free-agent add before that player's week
   15 game, and each week 17 add in week 16 (`lineup.md` step 1). Do not
   keep an important add for a claim run: we pick 13th.
   (d) Read the two quarterfinals. As seed 1 we play the winner of 4 v 5 (as
   seed 2, the winner of 3 v 6). `python3 fantasy/season_sim.py --json`
   prints `mine.playoff`, our win odds against each possible opponent:
   write them in the Season log (playbook *Trades*, the playoff price of a
   rival's game).
   Then `fantasy/bin/volume fa --pos
   RB` (the same for WR and TE; `--sort trend` for risers): targets, target
   share, WOPR, snap share, last week's role move, and the BUY/SELL/ROLE-UP
   flags, which is what "rank by opportunity" means from now on; `espn fa
   --sort proj` for the projections, `fantasy/bin/espn injuries`, and the
   bench in `espn team --json`. Rank by opportunity (targets, touches, snap
   share; `volume player <name>` shows the weekly log), never by last week's points; committee backs who already
   have touches beat clean handcuffs; touchdowns on thin volume are a sell,
   heavy volume with bad touchdown luck is a buy. No second QB or TE. Drop the
   bench player `swap-scan` names for the swap (the lowest `ros_rate` that
   fits the position limits); never drop a starter. **Read `rival-scan`'s wire
   before you file** (playbook *Waivers*, 2026-10-22): a claim on a player
   this league just dropped nearly always lands even from 13th (2 of 68
   drops claimed by another team through week 7), and a claim on a breakout
   nearly never does, so file it but plan the roster as if it fails. **A free
   agent that clears the gate is a race:** file it in this run with
   `espn-tx claim --fa`, before the next manager with the same need (the
   Titans D/ST, 10-21 to 10-22). From week 5 on, value every player on
   `ros_rate`: 0.45 weekly projection, 0.35 prior, 0.20 season points per
   game (backtest, 2026-10-15: better than the old 50/50 of prior and PPG in
   all 12 held-out season-weeks), weighting each week by its `--leverage`
   weight: weeks 16 and 17 about 11 regular-season weeks each, week 15 about
   2 (*The strategic thesis* rule 4, 2026-10-14; it was weeks 15-17 at half),
   never by one input alone. File up to two claims, best first:
   `fantasy/bin/espn-tx claim "<name>" --drop "<bench player>"` (no `--drop`
   when a slot is open), confirming `"verified": true`. If nothing beats the
   bench, say so and file nothing.

   **File in value order the first time.** ESPN's API does not expose
   claim order, and ESPN tries a team's claims in filed order. A claim can
   be cancelled (`fantasy/bin/espn-tx cancel <id>`, which takes the 8-character
   prefix from the pending banner and exits nonzero unless the claim left the
   pending list; working since 2026-10-18). Until then there was no cancel,
   and the rules below come from 2026-09-08:
   - **Never file a second claim for the same player as a hedge**, and never
     attach a drop to a claim as insurance against your own earlier one. It
     is dominated when the order is right and destructive when it is wrong.
     With one open bench spot, the hedge let a worse player land *and* cost
     the drop.
   - **Count open bench spots before deciding on `--drop`.** Only attach a
     drop when the roster is genuinely full after every earlier claim in the
     list has landed. If an earlier claim fills the last spot, the later one
     should have the drop; if it does not, the later claim just fails, which
     is the safe failure.
   If you find you have filed in the wrong order, cancel the claims and
   re-file them in value order (traditional waivers rank by team priority,
   not filing time, so a re-file costs nothing). Say so in the summary.
4. **Trades: do not plan on them (Alex, 2026-10-11).** The league has made
   0 trades and accepted 0 of our 11 offers, so **write no new proposals and
   send no banner for one**. Plan every roster move on the roster we hold.
   An offer still pending stays up; incoming offers are the incident
   routine's. The BUY and SELL flags (`fantasy/bin/volume league --flag
   BUY|SELL`) still feed the watch list and the waiver and lineup calls. (The
   old proposal procedure and the *Standing offers* list are in the
   playbook's *Corrections ledger*, 2026-10-11, and its archive.)
   **Watch list.** `fantasy/watchlist.json` is the set of players
   roster-watch tracks between runs, each with a `why` and a `trigger`. Keep
   only entries whose trigger can change a decision of ours: our own players'
   roles and returns, a waiver target's role, a backup whose starter is
   hurt. Trade targets are retired with the trade lane (rule inventory R141,
   2026-10-15: none of the 9 watch-list incidents since 09-22 changed a
   roster decision). Act on fired triggers, prune the rest, bump `updated`.
5. **Tendencies.** Start with `fantasy/bin/rival-scan --settle`: it scores
   the wire's recorded claim odds against what each run did. Quote the
   recycled rows (the mean predicted rate against the observed rate, and the
   Brier score) and the fresh rows (how many were claimed). When the
   observed rate sits outside what the recorded odds allowed for three weeks
   running, the base rate is wrong: say so in the review and fix
   `espncli/rivals.py`, not the odds by hand. Then `fantasy/bin/rival-scan`
   (the full board: each team's needs, adds, K and D/ST streams, claims won
   and lost, weeks with a lineup move, when the manager acts, last seen),
   `fantasy/bin/league-scan` (zeros started, bench points left per week,
   adds, offers sent and received and how they ended, per manager, from
   every closed week in which the team had a game: an idle week is counted
   apart, 2026-12-14) and `fantasy/bin/espn activity --json` since last
   Tuesday: who is active, who leaves holes (the opponent model in the
   lineup routine counts on a hole only for a manager with a record of
   them), who answers offers, who streams which position, and any vote or
   proposal between other teams that ESPN has shown. Update the playbook's
   league observations from the numbers, not just the log.
   **On the Mac only, also `cd fantasy && python3 -m espncli.dynamics
   prior`** (2026-12-14). It writes `espncli/capture_prior.json`: the
   league's capture rates with last week added, as sums with no team id. The
   cloud run and a fresh clone read that file, because they cannot build
   the league history.
6. Notify Alex with a compact summary (result, record, claims filed, priority,
   last week's coverage, this week's win probability, and the league read:
   the rival-moves, opponent and bye-race lines of `rival-scan --brief`),
   linked to the league page.
7. **Forecast the new week, last, on the roster as it stands.** The
   intervals are MIST's judgment call, not a script's number. The win
   probability is the model's number, not MIST's (2026-12-14; playbook,
   *Weekly forecast and review*). `fantasy/bin/forecast
   dossier --save /tmp/fc-dossier.json` assembles the evidence (three
   projection sources, ESPN, Sleeper and CBS, unit-normalized per position plus the betting market's
   prop-implied points, consensus and spread,
   season logs, injuries, Vegas totals, the historical error distribution by
   position and projection tier, a mechanical baseline for comparison, and
   the `model` block: the kickoff view's `win_prob`, `our_total` and
   `opp_total` for the lineups that will play, `as_set` for the lineups as
   they are now, and the two ends `if_opp_fixed` and `if_opp_unfixed`).
   Read it, then write a JSON forecast with, for every rostered player, a
   median, `p50`, `p90` and a one-sentence `why`; a `team_total` and
   `opp_total` with the same shape; and a `standing` block
   (`median`, `p50`, `p90` on our rank after the week, `p_first`, `p_top2`,
   `why`). **Leave `win_prob` out.** `record` files `model.win_prob`. It
   refuses a forecast that states a different number, and it refuses a
   dossier with no `model` block. Start the two totals from
   `model.our_total` and `model.opp_total`: they already hold the rival's
   holes at the league's rate and our pending claims. If your total
   disagrees with the model's, give the reason in the forecast note
   (`forecast note --forecast`). The filed win probability does not move.
   If the dossier prints "with the lineups AS SET", the kickoff view did not
   run and `record` files the number under the source `model-as-set`. Do not
   adjust it. Quote the reason that the dossier gives in the forecast note
   and in the briefing: the number does not count the moves that managers
   make before kickoff, and the fault needs a repair in an interactive
   session. Also run `grep "kickoff view failed"
   ~/Library/Logs/exobrain/ff-dash-error.log | tail -1`. The line starts
   with its time. Report it when it is from the last 7 days: the Scorebug
   publisher runs the view for each game of the league, so a fault can show
   there in a week when our own matchup has none.
   ESPN is one vote; move off the consensus whenever you have a
   reason the lines could not price when they were set (news after the line
   moved, a role change confirmed by two weeks of volume) and say the reason
   (the playbook's probation rule, 2026-10-15: on weeks 2-5 hand moves lost
   to the consensus and the market). Anchor medians and widths on the tier
   quantiles in the pack (`settle` rebuilds them each week). File it with `fantasy/bin/forecast record /tmp/fc-mist.json
   --dossier /tmp/fc-dossier.json`; it refuses a 50 outside its 90, a missing
   player, or a stated win probability, and it regenerates the playbook's
   Season log so the new week's Forecast table sits at the top of its
   section. Pending claims are not on the roster yet, so they are not in the
   forecast; say so with `fantasy/bin/forecast note --week <week> --forecast
   "<text>"`, which renders under the table.
