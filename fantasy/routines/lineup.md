# Lineup routine (daily 5:30 PM CT, Sunday 10:40 AM and 2:35 PM CT)

Follow `fantasy/routines/COMMON.md` first. (The two Sunday copies of this
routine run only on Sundays; on any other day they stop here. They are timed
after the inactives post: 10:30 for the noon window, about 1:35 and 1:55 for
the 3:05 and 3:25 windows. Before 2026-09-20 the Sunday run fired at 10:15,
fifteen minutes before the reports it existed to read.)

1. `fantasy/bin/espn check --json` and `fantasy/bin/espn team --json`. (A run
   with no starter locking in the next 27 hours never reaches you:
   `bin/routine-guard` runs `bin/lineup-precheck` first. The Wednesday waiver
   result is the incident routine's to log, from roster-watch's
   `waiver_result`.) **Every run, also check `fantasy/bin/espn-tx pending` for a trade of ours
   in review**, and note which of our starters it would send away and when
   that starter locks. `espn check` cannot see this: a trade in review is not
   a lineup problem until the roster moves, so the checklist reads clean right
   up until a starting slot is empty. If one is in review and the starter it
   sends away locks before the next scheduled run, say so in the log and plan
   the replacement now rather than discovering it later.
   **Every run, also `fantasy/bin/rival-scan --brief --record`** (COMMON
   rule 2). `--record` saves the wire's claim odds before the overnight
   waiver run, and the Tuesday routine scores them. Its opponent line is the
   read on the rival's holes: `win.p` already prices them at the league's
   measured rates for this hour of the week (`horizon`), so quote the
   last-seen time as context and do not apply a rate again.
   **From week 15 with the bye held, and in week 14 once the bye odds pass
   95%, every run, also `fantasy/bin/playoff-scan`** (2026-12-10). The
   Tuesday run comes one time each week, and in the playoff weeks the news
   moves each day: a free agent who starts for an injured player raises one
   week's lineup, and `swap-scan` prices him on a season rate that hides it.
   We pick 13th in every claim run, so the add must be a free-agent add,
   made before his game locks him. A free agent at +0.3 title points or more
   is a candidate. Check the role and the news (`espn news`, `volume
   player`), then file it in the same run (`espn-tx claim --fa`) with a
   player from the scan's own spare list as the drop, like for like at TE,
   K and D/ST. A third QB is permitted through week 17 (playbook *Never a
   second QB or TE*) and takes the spare with the lowest playoff value.
   Never drop a player in the scan's playoff lineups (`roster-watch` holds
   the same guard, `playoff_starters`), and never a player who starts this
   week. In a week we do not play (the week-15 bye), this week's lineup
   scores nothing, so that second guard does not apply: a spare in this
   week's QB slot is a permitted drop (Lawrence for Daniels, 2026-12-18,
   which two runs held back on this guard). A fourth QB, or an add whose only drop is a playoff starter, goes
   to Alex as a banner. A backup quarterback whose starter can return
   before that week fails the role check (Tommy DeVito, 2026-12-10).
   Week 15 with the bye is a week we do not play: fill the slots by
   projection as in an idle week, and treat each other step as the
   rehearsal for weeks 16 and 17 (the Tuesday routine has the list).
   **Sunday morning run only:** `python3 -m ffmodel.fpranks snapshot <week>`
   (run from `fantasy/`; it saves MIST's ranks and FantasyPros' consensus
   side by side before the 1 p.m. ET games for the outside accuracy test).
2. Definite problems (OUT, IR, bye, suspension, empty slot) are normally fixed
   by the `lineup-watch` job. If any remain, fix them now:
   `fantasy/bin/espn-tx swap "<bench player>" --for "<starter>"` (or
   `espn-tx move` into an empty slot) and confirm `"verified": true`.
   Since 2026-11-05 the same job also applies the top `swaps` row at
   `d_net` +1 or more every 15 minutes (never a bench player in a pending
   trade), so an upgrade still listed here means the job has not run yet
   or the swap is blocked by a trade; apply it under step 4 as before.
   A fix or a `swaps` row that names `via` enters through FLEX: the FLEX
   player takes the starter's slot and the bench player takes FLEX.
   `espn-tx swap` makes those three moves in one transaction, so the
   command is the same. The job also keeps FLEX on the starter who locks
   last (`slot order` in `espn check`, `espn-tx exchange`); do not move a
   player out of FLEX to tidy the lineup.
3. QUESTIONABLE starters are priced in `espn check` now (2026-10-15): each
   row carries `practice` (the latest practice line), `p_play` (the share of
   regular contributors with that status and practice who played,
   2016-2025) and `injury_ratio` (what they scored against projection when
   they did), and our starter counts as a mixture with the bench cover that
   kicks off no earlier than he does. The `swaps` list already includes it.
   Read `fantasy/bin/espn news "<name>"` only for what a report cannot hold
   (a ruling, a confirmed role), and quote `p_play` in the log line.
   A row with `OUT*` or `Q*` has the tag of the last game (2026-12-14). The
   note below the row names the line on that game's final report.
   `p_play` is the measured chance to play the next game. Such a row is a
   QUESTIONABLE one until the final report for the coming game. Do not bench
   that player as a definite problem before that report.
4. The variance rule, as a number (from 2026-09-20). `fantasy/bin/espn
   check --json` (and `matchup`) reports `win` (P(win) with both sides' means
   and spreads. From 2026-12-14 `win` is the kickoff view: the lineups that
   will play, not the lineups as set now. The model draws who is active and
   what each manager does before the locks, at the league's measured rates
   for this hour of the week (`horizon`: `hour`, `k_hole`, `k_up`). `win_set`
   is the number for the lineups as set now, and the two are equal after the
   last lock. If the JSON carries `horizon_error`, the kickoff view raised
   and `win` is the lineups as set: the swaps do not change, so go on, and
   quote the error in the log line. In each lineup every unlocked starter is a normal around `mean`, 0.75 of
   the betting market's `market` and 0.25 of ESPN's projection when the
   books post a line (ESPN alone otherwise), with a measured spread by
   position and tier, and starters in the same NFL game correlated as
   measured; a locked one is his banked actual) and `swaps`, every legal
   bench-for-starter swap with a positive `d_net`, best first, each with
   `d_p` and `d_proj` (the lineup's expected-points change) so you can see
   whether variance or the mean made the call. **Apply a swap when `d_net`
   is at least +1**: `d_net` is the win probability gained in points plus
   `d_proj` over `points_per_win_pct`, this week's exchange rate from
   `season_sim.py --leverage` (3.6 to 4.2 on 2026-10-15, after the drift).
   Below +1 it is churn.
   The old reading (favorite by 3 = floor, underdog by 3 = ceiling, within 3
   = projection) is what the number encodes, so state which side we are on
   in the log line and cite `win.p` before and after. `margin_source` still
   says whether the margin is pre-game or live; a banked Thursday score can
   flip the side, as 2026-09-19 showed. `win.p` already prices the
   opponent's holes (bye, OUT), questionable starters and possible upgrades
   at the league's measured rates for this hour of the week (`horizon`, in
   code since 2026-12-14). Do not apply a rate again, and do not move
   `win.p` by hand. Quote `win.p` and its two ends in the log line:
   `win_if_opp_fixed` (the rival sets the best lineup) and
   `win_if_opp_unfixed` (the rival changes nothing). `opp_problems` names
   the holes. Early in the week `win.p` is lower than `win_set` when the
   rival has open holes, because the model expects the rival to fill them.
   Do not report that difference as news. `swaps` and `d_net` still come
   from `win_set` with the rival's
   holes at that manager's bye fix rate (`opp_fix`, in code since
   2026-10-15).
   **Idle week (week 8), or any week ESPN shows no opponent:** the week is
   worth nothing (idle-week points do not count toward Points For). Fill the
   nine slots by projection, with no variance adjustment, escalation or ping.
   `d_net` applies in every other week, the bye race included (playbook
   *Corrections ledger*, 2026-10-14 (3)).
5. **Tips for Alex to send (2026-12-10, one case).** From week 14 to week
   16, the result of a game between two other teams changes the team we
   meet in the playoffs. A true lineup tip to one side is thus worth title
   odds (playbook *Trades*, the playoff price of a rival's game). MIST
   writes the tip and Alex sends it himself. MIST sends nothing to another
   manager: ESPN outbound is off (2026-11-06) and `nudge-watch` stays off.
   (a) The targets are the teams we want to win that week. The Season log
   names them under the week. If it does not, find them first and write
   them there. In week 14 they come from `python3 fantasy/season_sim.py
   --this-week --table` (our title odds under each result of each game). In
   weeks 15 and 16 they come from `mine.playoff` in `python3
   fantasy/season_sim.py --json`. Look at each playoff game between two
   teams that we can meet. The target is the team against which our win
   odds are higher. Skip the game when the gap is less than 3 points of win
   probability.
   (b) For each target, run `fantasy/bin/rival-scan --team "<name>"` and
   `fantasy/bin/espn team --team "<name>" --week N`. A tip is true only
   when all of these hold:
   - a starter in the lineup is OUT, on IR, inactive or on a bye,
   - that starter has not locked, and
   - a healthy bench player who has not locked can take the slot.
   A QUESTIONABLE starter is not a tip. Read `fantasy/bin/espn news
   "<player>"` to make sure of the status. `espn team` prints ESPN's tag
   as it is. Before the final report for the coming game (Friday 5 PM
   Central for a Sunday game), an OUT tag can be the tag of the last game.
   Such a tag is not a tip until that report or a ruling confirms it.
   (c) Write the tip as one or two sentences in Alex's voice (the texting
   register of `~/Exobrain/Writing Voice.md`): the player who is out, the
   player to start, and the lock time. Send it to Alex with `mist-notify
   --discord`. Give the manager's name (playbook *League at a glance*) and
   the price of the game in title points.
   (d) Limits. A tip is a lineup change for that week only. Do not tell a
   team that we can meet in the playoffs to add a player. The add stays on
   that roster. No tip goes to a team we want to lose, or to the team we
   play that week. Write one tip for each team in a week, and record it in
   the Season log. In the next run, record if the manager acted.
6. If you changed the lineup or decided anything, write one Season log line:
   date, opponent, `win.p` before and after, what changed and why, and from
   week 9 the bye-race position (games and points ahead of or behind the #2
   line). If nothing changed, write only `fantasy/bin/routine-log lineup
   "<date>: win.p <x>, no change"` and leave the playbook alone (rule
   inventory R158: the Season log is for decisions).
7. Notify Alex only if something changed.
