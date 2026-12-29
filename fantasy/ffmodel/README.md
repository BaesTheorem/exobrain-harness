# ffmodel

Statistical models for the fantasy tools. They start from raw data: box
scores, betting lines, and the archived projections that the models score
against. Built 2026-10-15, when Alex asked for a deeper version of the system
rather than a bigger one. Each module answers one question, and its number
has been tested on seasons that the fit did not see.

| Module | Question | Raw input | Used by |
|---|---|---|---|
| `nflraw.py` | What did each player score in this league? | nflverse box scores, schedules with closing lines, the cross-site id table, Sleeper's archived weekly projections | all modules here |
| `props.py` | What did the betting market forecast for each box score? | ESPN's core API player props (ESPN BET to late 2025, DraftKings from 2026) | `market.py` |
| `market.py` | How many points do those lines give? | `props.py` + `nflraw.py` | `forecast dossier` (the `market` vote), `forecast settle` and `history` (closing line value) |
| `corr.py` | Which starters' weekly surprises move together? | `nflraw.py` residuals against Sleeper's projections | `espncli.value.win_prob`, so `espn check` and `espn matchup` |
| `score.py` | Is a forecast good, and not only sufficiently wide? | the filed `forecasts/*.json` | `forecast history` |
| `injury.py` | How often does a player on the injury report play, and how many points does he get? | nflverse injury reports and snap counts, 2016-2025 | `espn check` (`p_play`, `practice`, `injury_ratio`) |
| `hazard.py` | How often does a starter with no injury tag not play? | nflverse snap counts and injury reports 2016-2025, Sleeper's kickoff projections 2022-2025 | `espncli.value.kickoff_view` (the chance to be active of a player with no tag), so `espn check` and `forecast record` |
| `carry.py` | What does a tag of the last game say about the next game? | nflverse snap counts and final injury reports 2020-2025, Sleeper's projections 2022-2025 | `espncli.cli.attach_injury` (a tag from before the final report), so `espn check`, `espn matchup` and `forecast record` |
| `fpranks.py` | Do MIST's weekly ranks beat the FantasyPros consensus on FantasyPros' own method? | the four FantasyPros weekly ranking pages, the projections above, box scores | `fpranks snapshot` (Sunday lineup run), `fpranks score` (Tuesday review) |
| `role.py` | Can a projection built from opportunity shares alone add to Sleeper and the market? | nflverse box scores, snap counts, participation (routes, 2016-2025) | nothing: it did not earn a vote (research artifact) |

## What each one measured

**Scoring (`nflraw`).** Compared with ESPN's weekly totals for all players
rostered in the league, 2026 weeks 1-5. QB, RB, WR, TE and K agree with
ESPN to the decimal on 854 of 854 player-weeks. D/ST agrees on 66 of 72,
with a mean error of -0.15. The differences are a sack or a return
touchdown that nflverse does not record. ESPN's yards allowed is the opponent's net yards (sack
yardage subtracted), and its points allowed leaves out the opponent's
defensive and return touchdowns.

**Correlations (`corr`).** Residual correlations, 2022-2025, stable in each
season. The largest correlations are these:

| Pair | rho |
|---|---|
| A D/ST and the quarterback it faces | -0.48 |
| A quarterback and his own WR1 | +0.39 |
| A quarterback and his own TE1 | +0.31 |
| A D/ST and the RB1 it faces | -0.29 |
| A D/ST and the kicker it faces | -0.27 |
| A quarterback and his own WR2 | +0.26 |
| A D/ST and its own kicker | +0.22 |
| The two quarterbacks in one game | +0.17 |

`python3 -m ffmodel.corr validate` estimates on 2022-2024 and scores
synthetic 2025 matchups, with the spread table `espncli/value.py` uses
(CV_TABLE, variance-matched on 2026-10-15). Random lineups: the 90% interval
of the margin contained 91.2% of results with no correlation and 91.3% with
correlations, thus no change. Stacked lineups (QB with his WR1, D/ST against
the other QB): 86.6% with no correlation and 90.5% with correlations.

**Market (`market`).** One linear model for each position, on the core
lines of the position plus the implied team total. Out of sample, the market
model and Sleeper have the same error on all players with lines (MAE 5.13
against 5.13 on 2024, 5.09 against 5.06 on 2025, 5.16 against 5.16 on
2026). The mean of the two is better than each source alone. In `espn
check` the lineup mean weights the market 0.75: on 842 rostered 2026
player-weeks the error fell as the market's weight rose (ESPN alone 5.885,
even 5.777, market alone 5.721). On players rostered in the league in
2026, weeks 1-5 (n = 833), the market's MAE is 5.70, Sleeper's is 5.78 and
ESPN's is 5.86. The market beats ESPN by 0.162 (95% CI 0.065 to 0.261) with
closing lines and by 0.135 (0.032 to 0.237) with opening lines. The weight
held on the weeks after it was set (`research/market_weight.py`,
2026-12-29): on the 1,697 rostered player-weeks of weeks 6-16 the blend at
0.75 has an MAE of 5.351 against 5.451 for ESPN alone (difference -0.101,
95% CI -0.161 to -0.040) and 5.360 for the market alone. By position the
best weight was 1.00 at QB and K, 0.75 at RB and WR and 0.25 at TE, for a
gain of 0.008 over one weight, so one weight stays. The running-back value
ran 0.76 low in those weeks (ESPN 0.45 high). The model
reads only core lines, because books post different menus. A model that
read "this line is missing" as information gave 2024 quarterbacks an error
of 8.4, against 6.0 for Sleeper.

**Injury report (`injury`).** Regular contributors (40% or more of the
snaps in a recent game) listed questionable played 0.71 of the time: 0.45
after a missed practice, 0.73 after a limited one, 0.88 after a full one,
and 0.53 for a quarterback. Doubtful played 0.01, out 0.001. When a
questionable player played, he got 0.91 of his projection against
players not on the report. `espn check` reads this week's practice line,
scales ESPN's part of the mean by the ratio (the market already prices the
report), and treats a questionable starter as a mixture with the bench
cover that kicks off no earlier than he does. Our side gets the cover at
rate 1, because `lineup-watch --fix` makes the swap. A rival gets it at his
manager's measured fix rate (bye holes fixed over faced, shrunk as
(fixed + 1) / (faced + 2)), and his bye and OUT holes are priced the same
way. Until 2026-10-15 a rival's questionable starter counted as certain to
play, which put the week 6 opponent 12.1 points too high. From 2026-12-14
the headline number of `espn check` is the kickoff view, which covers a
rival at the league's capture rates for the hour of the week
(`espncli/dynamics.py`). The fix rate stays in `win_set` and in the swap
list.

This week's practice line has three sources, and `pick_practice()` takes the
newest word. `official()` reads the NFL's report page, which is the data
that nflverse stores (348 of 348 lines equal for 2026 week 13, practice and
game status) and is live: at 12:46 CST on 2026-12-10 it held 268 lines
against 221 in the nflverse file built at 07:00 UTC. A page line counts
for a week only when its matchup is the team's game of that week
(`same_game()`): the NFL serves the last report under the new week's
address until the clubs file again, and on 2026-12-14 `/reg15` held the 329
lines of week 14. `current()` (nflverse) is the fallback when the page
cannot be read. `news_practice()` reads the
ESPN news feed, where a beat line often posts before the club files its
report. It wins only for today's practice, and only until the club's lines
on the page change (`official_cached()` records each change in
`.cache/official-changes.jsonl`, which also measures how late the page
posts, and keeps the changed lines in `.cache/official-lines.jsonl`, the
harness's only record of a practice line from before the final report).
The news reader ties each statement to the weekday that it names
and drops predictions, negations and days outside the week. It was scored
against the final practice status of 377 player-weeks (2026 weeks 5-13):
the headline alone gave a final-day code 24 times, all correct, and three
story sentences gave 66, with 65 correct.

**No tag (`hazard`).** A forecast made days before kickoff also needs the
players who are not on the injury report. A regular starter (40% of the
offensive snaps in the last game of the team) is on the week's final report
and out at these rates: QB 0.041, RB 0.034, WR 0.038, TE 0.029, K 0.012
(`report`, 2016-2025). A player whom Sleeper projects for 3 points or more
at kickoff, and who is not on the final report, is out at 0.0006, 0.013,
0.007, 0.0025 and 0.0025 (`surprise`, 2022-2025). A player with no tag has
the sum of the two rates before the final report for that game, and
`surprise` after it. The final report comes two days before a Saturday,
Sunday or Monday game (2,867 of 2,896 team-games, 2019-2024). It comes one
day before a Thursday, Friday or Wednesday game (216 of 219). Hold-out: the
rates of the earlier seasons were tested against the later seasons. 7 of 12
cells were in the test interval, and the largest miss was 0.010
(`python3 research/horizon_backtest.py hazard`).

**A tag of the last game (`carry`).** The NFL issues a game status for one
game, and ESPN shows the last tag until its desk has news. Thus between a
team's game and the final report for the next game, a tag can be the tag of
the last game. The rates below are for 2020-2025 and for a regular
contributor who did not play the last game. They give the share who play
the next game, by the game status on the final report of the missed game:
Questionable 0.59 (n 483), Doubtful 0.52 (n 180), Out 0.35 (n 1,103), and
listed with no status 0.34 (n 170). After that line is known, the number of
games missed in a row has a small effect (Out: 0.325 after one game, 0.391
after two or more), and the cells do not use it. A player who was
Questionable and played is in the next game at 0.87 (n 1,320), where the
Questionable cell of `injury` gives 0.71. A player who comes back from a
missed game gets 0.92 of the projection (95% interval 0.85 to 0.98, n 449).
A player who played with the tag gets 1.00 of it (n 634). The table also
holds `final`: the players who missed the last game, by the line on the
final report of the coming game (Questionable after limited practice: 0.60,
against 0.73 in `injury`). Hold-out: 2020-2022 against 2023-2025. The four
`before` cells and the `played` cell agree. One of five `final` cells does
not agree (Questionable after limited practice: 0.675, then 0.516).
`espncli.cli.attach_injury` reads `before` and `played` only when the tag
is the last game's (`carried_tag`): the final report for the coming game is
not out, ESPN projects points for the player, and the last report explains
the tag. On the week 15 rosters of 2026-12-14 this moved one playoff game
from 0.236 to 0.352 (the code before this change and the code after it, run
in the same minute).

**Proper scores (`score`).** The weighted interval score (WIS), and the
position of each result in the forecast distribution. On the 59 settled player lines of weeks
2-5, MIST's WIS is 3.11 and the baseline's is 3.25 (difference -0.14, se
0.12). 36% of results occurred between MIST's 75th and 95th percentiles,
against 20% for a calibrated forecaster. Thus MIST's medians and the top of
the 50% band are too low.

**Closing line value (`market.clv`).** On weeks 2-5, with the opening line
standing in for the market at forecast time (n = 47, 21 lines that moved),
MIST's lean against the market had a correlation of +0.16 with the
subsequent move, and the lean had the direction of the move 9 times in 21.
This gives no indication of an edge above the market. On the same rows the closing market
had an MAE of 5.54. MIST's MAE was 6.10, the consensus 5.70 and ESPN 5.63.
From 2026-10-15, `forecast record` keeps the market value at forecast
time, thus subsequent weeks measure the actual lean.

**FantasyPros method (`fpranks`).** On 31 past weeks (2024-2026) scored by
FantasyPros' published accuracy method, MIST's ranks (the mean of Sleeper,
ESPN and the market, on half PPR) had a mean gap of 6.581 points a scored
player-week against 6.707 for FantasyPros' consensus (difference -0.126,
95% CI -0.182 to -0.071), 6.623 for Sleeper and 6.646 for the market. The
archived consensus is a Friday snapshot in PPR order, so part of the lead
can be timing. From week 6 the Sunday lineup run saves both lists at the
same moment before the 1 p.m. ET games (`forecasts/fp/`), and the Tuesday
review scores them.

**Role model (`role`).** Team volume from the spread and the total, player
shares from a discounted Beta-Binomial filter with partial pooling, and
points per opportunity shrunk to the position. Walk-forward on 2022-2025
(16,596 player-games) it is worse than Sleeper alone (MAE 4.51 against
4.35) and adds nothing to the Sleeper and market blend (+0.002, 95% CI
-0.009 to +0.014): its errors correlate 0.96 with both. Routes from the
participation data beat snap share by 0.004, all of it at tight end. A
planted source with the same error and a small amount of new information
moves the blend by -0.099, so the test can see a gain. It stays out of the
lineup and the forecast.

## Outside checks on actual leagues

`fantasy/research/sleeper_validation.py` tests the models on hundreds of
public Sleeper leagues (2024-2025) that played no part in fitting them.

- **Win probability:** on 58,779 regular-season matchups in 754 leagues,
  the `espn check` model (Sleeper projections scored on each league's own
  rules, the CV_TABLE spreads) is calibrated to about one point in every
  decile (Brier 0.202). Correlations change nothing there, because real
  lineups seldom stack.
- **Bye odds:** from the week-5 standings of 857 leagues, a fixed-strength
  season model was overconfident about the leaders (0.55 predicted, 0.47
  observed; 0.65 against 0.55). A 6-point weekly drift in team strength
  brings those to 0.54 and 0.64 with the best Brier score, and
  `season_sim.py` now uses it.

## Commands

```sh
python3 -m ffmodel.nflraw 2025            # build the parquet caches for a season
python3 -m ffmodel.props 2026 --weeks 6-6 # crawl a finished week's props (settle does this)
python3 -m ffmodel.market fit --seasons 2024,2025
python3 -m ffmodel.market evaluate        # leave-one-season-out + 2026 three-way
python3 -m ffmodel.market week 7          # this week's market projections
python3 -m ffmodel.corr                   # rebuild corr_table.json
python3 -m ffmodel.corr validate          # the out-of-sample coverage check
python3 -m ffmodel.injury                 # rebuild injury_table.json
python3 -m ffmodel.hazard                 # rebuild hazard_table.json, print the hold-out cells
python3 -m ffmodel.carry                  # rebuild carry_table.json (after injury_table.json), print the hold-out cells
python3 -m ffmodel.fpranks week 7         # MIST's half-PPR ranks at contest depth
python3 -m ffmodel.fpranks snapshot 7     # save MIST and FantasyPros side by side (Sunday)
python3 -m ffmodel.fpranks score          # score every saved week
python3 -m ffmodel.role 7                 # the role model's projection (research)
```

Start the commands in `fantasy/`. Caches go to `fantasy/.cache/nflraw/` and
`fantasy/.cache/props/` (gitignored). `corr_table.json` and
`market_model.json` are fitted coefficients and are tracked, thus a new
clone computes the same numbers.

## Limits

- The 2026 DraftKings data has no prices. A line is read as the market
  median, and touchdown odds are not available. Thus the touchdown part of
  the market projection comes from the implied total and the yardage lines.
- ESPN BET props stop after 2025 week 13. ESPN then moved to DraftKings, and
  the late-2025 DraftKings games have no props in the data.
- A prop is void when the player does not play. Thus a market projection is
  conditional on playing. The injury status gives the risk that the player
  does not play.
- The injury table is fitted on the final report of each week (Friday for a
  Sunday game). Before that report, `espn check` reads the practice line so
  far, often Wednesday's. A Wednesday DNP that becomes a Friday LP thus
  reads as a final DNP (0.45 against 0.73). nflverse's injury file keeps
  one row per player-week (6,068 of 6,068 in 2025), so this is not
  measured; read a Thursday price as provisional. From 2026-12-14
  `.cache/official-lines.jsonl` keeps each change of the report page with
  its lines, and a subsequent fit can use them.
- A `carry` cell counts each player who had that line on the last report.
  Before the next game ESPN moves some of them to injured reserve and
  removes the tag of others. The rows that continue to show the tag are
  thus a selected group. The harness kept no tag by day before 2026-12-14,
  so the effect of that selection is not measured. It kept no practice line
  by day before that date, and thus a new practice line does not move an
  OUT tag of the last game: the `before` cell stays until the final report.
- A Questionable tag that ESPN sets after a game (the final report of that
  game has no game status for the player) is read from the Questionable
  cell of `injury`. That cell measures a status on a final report, so the
  rate for such a tag is not measured.
- The hazard of a player with no tag is a maximum on a Tuesday. ESPN tags
  part of the injuries from the last game by then, and those players get
  the number from the injury table. No archive holds the tags of a Tuesday,
  so the true number is not measured. `bin/lineup-watch` keeps the tags of
  each day from 2026-12-14 (`forecasts/status-<season>.jsonl`), and a
  subsequent fit can use them.
