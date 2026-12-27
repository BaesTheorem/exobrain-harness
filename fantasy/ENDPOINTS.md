# ESPN endpoints

`fantasy/bin/espn-endpoints` wrote this file on 2026-12-26. Do not edit it by hand: run the tool again.
ESPN publishes no documentation. Thus each list comes from an ESPN artifact, and the tool names the source.

| Surface | Source of the list | In the catalog | Used by this repo |
| --- | --- | --- | --- |
| Fantasy league views | the web app's scripts (build `39d8c12d1154-1.538`, 83 football pages), each name sent to ESPN | 44 | 15 |
| Fantasy path templates | the same scripts | 55 | 16 |
| X-Fantasy-Filter keys | the same scripts | 85 | 12 |
| Core API v2 | `https://sports.core.api.espn.com/v2/application.wadl` | 409 GET routes | 2 |
| Core API v3 | `https://sports.core.api.espn.com/v3/application.wadl` | 94 GET routes | 1 |
| Site, CDN, news and partner hosts | no list exists: 56 candidates, one GET each | 49 answer | 4 |

## Fantasy league views

A view is a `view=` value on `{reads}/seasons/{year}/segments/0/leagues/{id}`, where `{reads}` is
`https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl`. ESPN ignores a name that it does not know.
The sizes are one read of the league in the credential file on 2026-12-26, plain and with `Accept-Encoding: gzip`.

| View | Plain | Gzip | Adds to the league document | Used by |
| --- | ---: | ---: | --- | --- |
| `mMatchup` | 6.96 MB | 304.2 kB | draftDetail, schedule, teams[].roster | ff, roster-watch, swap-scan, cli.py (+7) |
| `mRoster` | 6.47 MB | 1.15 MB | draftDetail, teams[].roster | ff, playoff-scan, roster-watch, stash-scan (+13) |
| `mRosterRecommends` | 6.37 MB | 1.13 MB | draftDetail, teams[].roster |  |
| `mPositionalRatingsStats` | 1.77 MB | 231.9 kB | draftDetail, positionAgainstOpponent |  |
| `mKeeperRosters` | 1.64 MB | 461.5 kB | teams[].divisionId, teams[].draftStrategy, teams[].isActive, teams[].logo, teams[].logoType |  |
| `kona_communication_league_index` | 1.57 MB | 177.7 kB | communication |  |
| `kona_league_messageboard` | 1.41 MB | 159.4 kB | communication |  |
| `mScoreboard` | 1.04 MB | 106.4 kB | draftDetail, schedule, teams[].divisionId, teams[].logo, teams[].name, teams[].rankCalculatedFinal, teams[].record | scorebug/worker.js |
| `mBoxscore` | 942.9 kB | 82.9 kB | draftDetail, schedule, teams[].divisionId, teams[].logo, teams[].name, teams[].rankCalculatedFinal, teams[].record |  |
| `kona_player_info` | 693.3 kB | 107.7 kB | players, positionAgainstOpponent | client.py, ledger.py, vor.py |
| `kona_playercard` | 669.5 kB | 123.2 kB | players | client.py, scorebug/worker.js |
| `mMatchupScore` | 316.0 kB | 77.8 kB | draftDetail, schedule | cli.py, forecast.py, scorebug/snapshot.py, scorebug/worker.js (+1) |
| `kona_league_communication` | 147.9 kB | 17.3 kB | communication | chat.py, cli.py, client.py, league_log.py (+1) |
| `kona_player_info_edit_draft_strategy` | 119.0 kB | 26.8 kB | players |  |
| `kona_communications_poll` | 87.3 kB | 15.2 kB | communication |  |
| `kona_communication_topic` | 87.3 kB | 15.2 kB | communication |  |
| `mStatRatings` | 71.9 kB | 1.4 kB | players |  |
| `mDraftDetail` | 59.7 kB | 5.3 kB | draftDetail | cli.py |
| `kona_draft_detail` | 58.0 kB | 4.5 kB | draftDetail |  |
| `mRosterPreGame` | 53.5 kB | 9.3 kB | teams[].roster |  |
| `mTeam` | 49.1 kB | 11.3 kB | draftDetail, teams[].currentProjectedRank, teams[].divisionId, teams[].draftDayProjectedRank, teams[].draftStrategy, teams[].eliminated | espn-tx, ff, league-scan, playoff-scan (+19) |
| `mTransactions2` | 37.1 kB | 4.4 kB | draftDetail, transactions | league-scan, roster-watch, cli.py, league_log.py (+3) |
| `mTopPerformers` | 26.0 kB | 4.5 kB | schedule |  |
| `mMatchupScoreLite` | 22.5 kB | 3.4 kB | draftDetail, schedule |  |
| `mStandings` | 20.7 kB | 2.8 kB | draftDetail, schedule, teams[].currentSimulationResults, teams[].playoffClinchType |  |
| `kona_playerAvailability` | 15.6 kB | 2.8 kB | draftDetail, players, teams[].name, teams[].transactionCounter, teams[].waiverRank |  |
| `kona_player_news` | 15.4 kB | 2.5 kB | players |  |
| `kona_history_standings` | 14.1 kB | 2.8 kB | draftDetail, teams[].divisionId, teams[].logo, teams[].logoType, teams[].name, teams[].playoffSeed |  |
| `players_wl` | 13.7 kB | 2.2 kB | players | client.py |
| `mPositionalRatings` | 10.3 kB | 2.3 kB | draftDetail, positionAgainstOpponent |  |
| `mSettings` | 9.3 kB | 2.1 kB | draftDetail | ff, league-scan, playoff-scan, stash-scan (+13) |
| `mNav` | 7.0 kB | 2.2 kB | draftDetail, teams[].logo, teams[].logoType, teams[].name |  |
| `mProjectedPlayoffMatchups` | 6.1 kB | 0.8 kB | draftDetail, schedule |  |
| `mLiveScoring` | 4.0 kB | 0.7 kB | draftDetail, schedule |  |
| `kona_game_state` | 2.9 kB | 1.0 kB | teams[].name |  |
| `mStatCorrections` | 2.9 kB | 1.0 kB | teams[].name |  |
| `proTeamSchedules_wl` | 2.9 kB | 1.0 kB | teams[].name | client.py, vor.py |
| `mInvited` | 2.0 kB | 0.9 kB | draftDetail, invited |  |
| `mMembers` | 1.9 kB | 0.8 kB |  |  |
| `mStatus` | 1.7 kB | 0.8 kB | draftDetail | league-scan, playoff-scan, roster-watch, stash-scan (+11) |
| `mPendingTransactions` | 1.5 kB | 0.7 kB | draftDetail | roster-watch, cli.py, client.py, league_log.py (+3) |
| `mSchedule` | 1.5 kB | 0.7 kB | draftDetail |  |
| `modular` | 1.5 kB | 0.7 kB | draftDetail |  |
| `kona_sharer_league` | 0.4 kB | 0.3 kB | invited |  |

Names in the scripts that the league root ignores (they belong to a different path, or they are not views): `kona_nflFanLeaderboardPreview`, `mEp0`, `mHelper`, `mParticle`, `mProp`, `mProps`, `mPzO`.

## Fantasy path templates

Paths are relative to `{reads}`. The web app sends reads to `lm-api-reads`, writes to `lm-api-writes` and chat
to `lm-api-communication`. The scripts do not give the HTTP method of a path.

| Path | Used by |
| --- | --- |
| `/` |  |
| `/leagueHistory/{}` |  |
| `/member/confirmToken` |  |
| `/nflmigration/league/{}/activate` |  |
| `/nflmigration/league/{}/notifyLm` |  |
| `/nflmigration/member` |  |
| `/nflmigration/member/confirmEmail?email=` |  |
| `/nflmigration/member/linkEmail?email=&token=` |  |
| `/seasons/{}` |  |
| `/seasons/{}/` |  |
| `/seasons/{}/leaguedirectory/{}` |  |
| `/seasons/{}/players` |  |
| `/seasons/{}/players/` |  |
| `/seasons/{}/players?scoringPeriodId=0` |  |
| `/seasons/{}/segments/0/leagues/{}` |  |
| `/seasons/{}/segments/0/leagues/{}/communication/` | chat.py, cli.py, client.py, league_log.py (+2) |
| `/seasons/{}/segments/0/leagues/{}/communication/topics` | chat.py, tx.py, scorebug/worker.js |
| `/seasons/{}/segments/0/leagues/{}/communication/topics/?source=` | chat.py, tx.py, scorebug/worker.js |
| `/seasons/{}/segments/0/leagues/{}/communication/topics/{}` | chat.py, tx.py, scorebug/worker.js |
| `/seasons/{}/segments/0/leagues/{}/communication/topics/{}/lastRead` |  |
| `/seasons/{}/segments/0/leagues/{}/communication/topics/{}/messages?source=` | chat.py, tx.py, scorebug/worker.js |
| `/seasons/{}/segments/0/leagues/{}/communication/topics/{}/poll` |  |
| `/seasons/{}/segments/0/leagues/{}/communication/topics/{}?source=` | chat.py, tx.py, scorebug/worker.js |
| `/seasons/{}/segments/0/leagues/{}/communication/topics?source=` | chat.py, tx.py, scorebug/worker.js |
| `/seasons/{}/segments/0/leagues/{}/communication/topics{}?source=` | chat.py, tx.py, scorebug/worker.js |
| `/seasons/{}/segments/0/leagues/{}/draftDetail` |  |
| `/seasons/{}/segments/0/leagues/{}/invites` |  |
| `/seasons/{}/segments/0/leagues/{}/invites/{}` |  |
| `/seasons/{}/segments/0/leagues/{}/invites/{}?memberId=&join=true` |  |
| `/seasons/{}/segments/0/leagues/{}/invites?copyLMOnInvite=&notifyUnjoined=` |  |
| `/seasons/{}/segments/0/leagues/{}/invites?memberId=&join=true` |  |
| `/seasons/{}/segments/0/leagues/{}/members/{}` |  |
| `/seasons/{}/segments/0/leagues/{}/members/{}/notificationSettings` |  |
| `/seasons/{}/segments/0/leagues/{}/members/{}/notificationSettings/{}` |  |
| `/seasons/{}/segments/0/leagues/{}/players` | swap-scan, consensus.py, cli.py, client.py (+2) |
| `/seasons/{}/segments/0/leagues/{}/players/{}` | swap-scan, consensus.py, ffmodel/injury.py |
| `/seasons/{}/segments/0/leagues/{}/schedule` |  |
| `/seasons/{}/segments/0/leagues/{}/settings?scoringPeriodId=0` |  |
| `/seasons/{}/segments/0/leagues/{}/teams` | consensus.py, forecast.py |
| `/seasons/{}/segments/0/leagues/{}/teams/{}` | consensus.py, forecast.py |
| `/seasons/{}/segments/0/leagues/{}/teams/{}/draftSecurity` |  |
| `/seasons/{}/segments/0/leagues/{}/teams/{}/pendingTransactions` |  |
| `/seasons/{}/segments/0/leagues/{}/teams/{}/pendingTransactions/{}` |  |
| `/seasons/{}/segments/0/leagues/{}/teams/{}/recommendations` |  |
| `/seasons/{}/segments/0/leagues/{}/teams/{}/recommendations?lineupScoringPeriodId=&recommendationTypeId=LINEUP&restOfWeek=` |  |
| `/seasons/{}/segments/0/leagues/{}/teams/{}?switchTeam=true` | consensus.py, forecast.py |
| `/seasons/{}/segments/0/leagues/{}/teams?scoringPeriodId=0` | consensus.py, forecast.py |
| `/seasons/{}/segments/0/leagues/{}/transactions/` | tx.py |
| `/seasons/{}/segments/0/leagues?createAsTypeId=` |  |
| `/seasons/{}/segments/0/mock` |  |
| `/seasons/{}/segments/0/{}/{}` |  |
| `/seasons/{}/segments/{}/leaguedefaults/{}/leaderboard` |  |
| `/seasons/{}/segments/{}/leaguedefaults/{}/leaderboards/PROTEAMS/{}` |  |
| `/seasons/{}/segments/{}/leagues/{}/draftDetail` |  |
| `/seasons/{}/segments/{}/leagues/{}/status` | cloud/worker.js, dashboard/server.py, scorebug/worker.js |

## X-Fantasy-Filter keys

Keys that the web app puts in the `X-Fantasy-Filter` header. ESPN applies a key only on some paths: the
`players` keys trim `kona_player_info` and do nothing on `mRoster`.

| Key | Used by |
| --- | --- |
| `filterActive` | client.py |
| `filterCommunication` |  |
| `filterCurrentMatchupPeriod` |  |
| `filterDateRange` |  |
| `filterDroppable` |  |
| `filterDroppedByEliminatedTeam` |  |
| `filterElem` |  |
| `filterExcludeIds` |  |
| `filterExcludeMessageTypeIds` |  |
| `filterExternalIds` |  |
| `filterId` |  |
| `filterIds` | client.py, scorebug/worker.js |
| `filterIncludeMessageTypeIds` | cli.py, league_log.py, scorebug/wire.js |
| `filterInjured` |  |
| `filterManager` |  |
| `filterMatchupPeriodIds` |  |
| `filterMessageToAndFromIds` |  |
| `filterName` |  |
| `filterOptions` |  |
| `filterPlayer` |  |
| `filterPlaying` |  |
| `filterPositionIds` |  |
| `filterProTeamIds` |  |
| `filterProps` |  |
| `filterRanksForRankTypes` |  |
| `filterRanksForScoringPeriodIds` |  |
| `filterRanksForSlotIds` |  |
| `filterRanksForSourceIds` |  |
| `filterRanksForSplitTypeIds` |  |
| `filterScoringType` |  |
| `filterSlotIds` | cli.py |
| `filterStat` |  |
| `filterStatCorrectionsForScoringPeriodId` |  |
| `filterStatMaximum` |  |
| `filterStatMinimum` |  |
| `filterStatsForContainerIds` |  |
| `filterStatsForCurrentSeasonScoringPeriodId` |  |
| `filterStatsForExternalIds` |  |
| `filterStatsForScoringPeriodIds` |  |
| `filterStatsForSourceIds` |  |
| `filterStatsForSplitTypeIds` |  |
| `filterStatsForTopScoringPeriodIds` | cli.py, client.py |
| `filterStatus` | cli.py |
| `filterTargetIds` |  |
| `filterType` | cli.py, league_log.py, scorebug/wire.js |
| `filterUniqueShapes` |  |
| `filterWeeklyProjectedStats` |  |
| `filterWithNewerThan` |  |
| `limitPerMessageSet` | cli.py, league_log.py, scorebug/wire.js |
| `sortAdp` |  |
| `sortAdpPerc` |  |
| `sortAndAddSlots` |  |
| `sortAppliedStatAverage` |  |
| `sortAppliedStatTotal` |  |
| `sortAppliedStatTotalForLastScoringPeriodId` |  |
| `sortAppliedStatTotalForScoringPeriodId` |  |
| `sortAppliedStatTotalProjection` |  |
| `sortAverageAuction` |  |
| `sortAverageAuctionPerc` |  |
| `sortAverageStatId` |  |
| `sortAverageValue` |  |
| `sortBye` |  |
| `sortColumn` |  |
| `sortDate` |  |
| `sortDefault` |  |
| `sortDraftRanks` | vor.py |
| `sortFor` | cli.py, league_log.py, scorebug/wire.js |
| `sortLabel` |  |
| `sortMaximumBid` |  |
| `sortMessageDate` | cli.py, league_log.py, scorebug/wire.js |
| `sortName` |  |
| `sortOpponentVsPositionRank` |  |
| `sortOptions` |  |
| `sortPercChanged` |  |
| `sortPercOwned` | cli.py, ledger.py |
| `sortPercStarted` |  |
| `sortRank` |  |
| `sortRanks` |  |
| `sortRating` |  |
| `sortRatingPositional` |  |
| `sortRemainingBudget` |  |
| `sortSettings` |  |
| `sortStatId` |  |
| `sortStatIdForScoringPeriodId` |  |
| `sortValue` |  |

## Site, CDN, news and partner hosts

`{web}` is `https://site.web.api.espn.com/apis`. These hosts publish no route list, so this table holds only
the candidates that the tool sent. A status other than 200 is recorded, not hidden.

| Route | Status | Plain | Gzip | Top-level keys | Used by |
| --- | ---: | ---: | ---: | --- | --- |
| `{web}/site/v2/sports/football/nfl/scoreboard` | 200 | 279.8 kB | 25.0 kB | events, leagues, provider, season, week | cli.py, promo_data.py, scorebug/worker.js |
| `{web}/site/v2/sports/football/nfl/scoreboard/{event}` | 200 | 17.7 kB | 3.4 kB | competitions, date, id, links, name, season |  |
| `{web}/site/v2/sports/football/nfl/summary?event={event}` | 200 | 119.7 kB | 17.9 kB | againstTheSpread, article, boxscore, broadcasts, format, gameInfo |  |
| `{web}/site/v2/sports/football/nfl/teams` | 200 | 148.8 kB | 7.5 kB | sports |  |
| `{web}/site/v2/sports/football/nfl/teams/12` | 200 | 21.5 kB | 2.7 kB | team |  |
| `{web}/site/v2/sports/football/nfl/teams/12/roster` | 200 | 375.4 kB | 28.2 kB | athletes, coach, season, status, team, timestamp |  |
| `{web}/site/v2/sports/football/nfl/teams/12/schedule` | 200 | 344.7 kB | 14.4 kB | byeWeek, events, requestedSeason, season, status, team |  |
| `{web}/site/v2/sports/football/nfl/teams/12/statistics` | 200 | 88.4 kB | 12.6 kB | requestedSeason, results, season, status, team |  |
| `{web}/site/v2/sports/football/nfl/teams/12/depthcharts` | 200 | 239.6 kB | 14.3 kB | depthchart, season, status, team, timestamp |  |
| `{web}/site/v2/sports/football/nfl/news` | 200 | 26.9 kB | 4.4 kB | articles, header, link |  |
| `{web}/site/v2/sports/football/nfl/injuries` | 200 | 8.79 MB | 359.5 kB | injuries, season, status, timestamp | client.py |
| `{web}/site/v2/sports/football/nfl/transactions` | 200 | 102.5 kB | 6.1 kB | count, pageCount, pageIndex, pageSize, requestedYear, season |  |
| `{web}/site/v2/sports/football/nfl/draft` | 200 | 16.3 kB | 2.6 kB | displayName, picks, positions, rounds, shortDisplayName, status |  |
| `{web}/site/v2/sports/football/nfl/groups` | 200 | 215.3 kB | 8.8 kB | groups, status |  |
| `{web}/site/v2/sports/football/nfl/freeagents` | 200 | 0.1 kB | 0.1 kB | freeagents, header, link |  |
| `{web}/site/v2/sports/football/nfl/statistics` | 200 | 12.77 MB | 367.6 kB | league, season, stats, status, timestamp |  |
| `{web}/site/v2/sports/football/nfl/athletes/{athlete}/news` | 200 | 0.0 kB | 0.1 kB | articles, header |  |
| `{web}/site/v2/sports/football/nfl/calendar` | 404 | 0.0 kB | 0.0 kB | code |  |
| `{web}/site/v2/sports/football/nfl/standings` | 404 | 0.1 kB | 0.1 kB | code, message |  |
| `{web}/site/v2/sports/football/nfl/odds` | 404 | 0.0 kB | 0.0 kB | code |  |
| `{web}/v2/sports/football/nfl/standings` | 200 | 165.6 kB | 9.5 kB | abbreviation, children, id, isConference, links, name |  |
| `{web}/v2/scoreboard/header?sport=football&league=nfl` | 200 | 299.6 kB | 24.8 kB | sports |  |
| `{web}/site/v3/sports/football/nfl/leaders` | 200 | 2.46 MB | 82.5 kB | currentSeason, leaders, league, requestedSeason |  |
| `{web}/site/v3/sports/football/nfl/teamleaders` | 200 | 368.0 kB | 16.4 kB | currentSeason, requestedSeason, teamLeaders |  |
| `{web}/common/v3/sports/football/nfl/athletes/{athlete}` | 200 | 118.8 kB | 11.2 kB | athlete, league, links, playerSwitcher, quicklinks, season |  |
| `{web}/common/v3/sports/football/nfl/athletes/{athlete}/gamelog` | 200 | 136.2 kB | 5.9 kB | categories, displayNames, events, filters, glossary, labels |  |
| `{web}/common/v3/sports/football/nfl/athletes/{athlete}/overview` | 200 | 189.0 kB | 19.9 kB | fantasy, gameLog, news, nextGame, rotowire, statistics |  |
| `{web}/common/v3/sports/football/nfl/athletes/{athlete}/splits` | 200 | 9.4 kB | 2.0 kB | categories, descriptions, displayName, displayNames, filters, labels |  |
| `{web}/common/v3/sports/football/nfl/athletes/{athlete}/stats` | 200 | 16.2 kB | 3.1 kB | categories, filters, glossary, teams |  |
| `{web}/common/v3/sports/football/nfl/athletes/{athlete}/bio` | 200 | 3.3 kB | 0.7 kB | teamHistory |  |
| `{web}/common/v3/sports/football/nfl/statistics/byathlete` | 200 | 756.1 kB | 42.3 kB | athletes, categories, currentSeason, glossary, league, pagination |  |
| `{web}/common/v3/sports/football/nfl/statistics/byteam` | 200 | 368.7 kB | 50.7 kB | categories, currentSeason, glossary, requestedSeason, teams |  |
| `{web}/common/v3/sports/football/nfl/season` | 200 | 0.6 kB | 0.2 kB | displayName, endDate, startDate, types, year |  |
| `{web}/common/v3/search?query=chiefs&limit=3` | 503 | 0.1 kB | 0.1 kB | code, message |  |
| `{web}/search/v2?query=chiefs&limit=3` | 200 | 25.1 kB | 5.1 kB | resultTypes, results, totalFound |  |
| `{web}/fantasy/v2/games/ffl/games` | 200 | 359.9 kB | 36.8 kB | events, statistics |  |
| `{web}/fantasy/v2/games/ffl/news/players?playerId={athlete}&limit=3` | 200 | 3.7 kB | 1.4 kB | feed, resultsCount, resultsLimit, resultsOffset, status, timestamp | cli.py |
| `{web}/fitt/v3/sports/football/nfl/powerindex` | 200 | 235.4 kB | 16.6 kB | categories, currentSeason, currentValues, glossary, lastUpdated, pagination |  |
| `{web}/site/v2/mondaynightfootball` | 200 | 165.2 kB | 16.1 kB | events, leagues, provider, season |  |
| `{web}/site/v2/sundaynightfootball` | 200 | 176.0 kB | 16.9 kB | events, leagues, provider, season |  |
| `{web}/site/v2/thursdaynightfootball` | 200 | 144.5 kB | 14.8 kB | events, leagues, provider, season |  |
| `https://cdn.espn.com/core/nfl/scoreboard?xhr=1` | 200 | 507.6 kB | 51.9 kB | ads, analytics, content, meta, news, nowFeed |  |
| `https://cdn.espn.com/core/nfl/schedule?xhr=1` | 202 | 0.0 kB | 0.0 kB |  |  |
| `https://cdn.espn.com/core/nfl/standings?xhr=1` | 202 | 0.0 kB | 0.0 kB |  |  |
| `https://cdn.espn.com/core/nfl/playbyplay?xhr=1&gameId={event}` | 200 | 103.9 kB | 15.4 kB | __gamepackage__, ads, analytics, content, customNav, customStyleSheet |  |
| `https://cdn.espn.com/core/nfl/boxscore?xhr=1&gameId={event}` | 202 | 0.0 kB | 0.0 kB |  |  |
| `https://now.core.api.espn.com/v1/sports/news?limit=3&sport=football&league=nfl` | 200 | 88.4 kB | 21.0 kB | breakingNews, headlines, resultsCount, resultsLimit, resultsOffset, status |  |
| `https://partners.api.espn.com/v2/sports/football/nfl/events?limit=3` | 200 | 5.2 kB | 1.0 kB | count, events, pageCount, pageIndex, pageSize |  |
| `https://partners.api.espn.com/v2/sports/football/nfl/athletes?limit=3` | 200 | 1.2 kB | 0.5 kB | athletes, count, pageCount, pageIndex, pageSize |  |
| `https://sportscenter.api.espn.com/apis/v1/events?sport=football&league=nfl` | 200 | 46.2 kB | 5.7 kB | content, productAPIURL |  |
| `https://lm-api-reads.fantasy.espn.com/apis/v3/games` | 200 | 2.0 kB | 0.4 kB | list of 5 |  |
| `https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl` | 200 | 0.4 kB | 0.2 kB | abbrev, active, currentSeason, currentSeasonId, display, displayOrder | ff, client.py, tx.py, ledger.py (+2) |
| `https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl/seasons/{season}` | 200 | 0.2 kB | 0.2 kB | abbrev, active, currentScoringPeriod, display, displayOrder, endDate |  |
| `https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl/seasons/{season}?view=kona_game_state` | 200 | 9.3 kB | 2.8 kB | currentScoringPeriod, settings |  |
| `https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl/seasons/{season}?view=proTeamSchedules_wl` | 200 | 108.8 kB | 10.6 kB | display, settings |  |
| `https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl/seasons/{season}/segments/0/leaguedefaults/3?view=mSettings` | 200 | 8.2 kB | 1.7 kB | gameId, id, scoringPeriodId, seasonId, segmentId, settings |  |

## Core API v2

Each GET route in `https://sports.core.api.espn.com/v2/application.wadl`. `L` is `/sports/{sport}/leagues/{league}`, for example `/sports/football/leagues/nfl`.

| Route | Used by |
| --- | --- |
| `/colleges` |  |
| `/colleges/{college}` |  |
| `/content/recreation/{recreation}` |  |
| `/content/recreation/{recreation}/teams/{teamId}` |  |
| `/content/{id}/categories` |  |
| `/faux` |  |
| `/objects` |  |
| `/objects/{objectType}` |  |
| `/objects/{objectType}/{objectKey}` |  |
| `/olympics` |  |
| `/olympics/competitions/{competitionId}` |  |
| `/olympics/disciplines/{discId}` |  |
| `/olympics/venues/{venueId}` |  |
| `/olympics/{olympicsType}` |  |
| `/olympics/{olympicsType}/{season}` |  |
| `/olympics/{olympicsType}/{season}/athletes` |  |
| `/olympics/{olympicsType}/{season}/athletes/{athleteId}` |  |
| `/olympics/{olympicsType}/{season}/athletes/{athleteId}/competitions` |  |
| `/olympics/{olympicsType}/{season}/calendar` |  |
| `/olympics/{olympicsType}/{season}/calendar/{calendarType}` |  |
| `/olympics/{olympicsType}/{season}/competitions` |  |
| `/olympics/{olympicsType}/{season}/countries` |  |
| `/olympics/{olympicsType}/{season}/countries/{countryId}` |  |
| `/olympics/{olympicsType}/{season}/countries/{countryId}/competitions` |  |
| `/olympics/{olympicsType}/{season}/medals/athletes` |  |
| `/olympics/{olympicsType}/{season}/medals/countries` |  |
| `/olympics/{olympicsType}/{season}/sports` |  |
| `/olympics/{olympicsType}/{season}/sports/{sportId}` |  |
| `/olympics/{olympicsType}/{season}/sports/{sportId}/competitions` |  |
| `/olympics/{olympicsType}/{season}/sports/{sportId}/disciplines` |  |
| `/olympics/{olympicsType}/{season}/sports/{sportId}/disciplines/{discId}` |  |
| `/olympics/{olympicsType}/{season}/sports/{sportId}/disciplines/{discId}/calendar` |  |
| `/olympics/{olympicsType}/{season}/sports/{sportId}/disciplines/{discId}/calendar/{calendarType}` |  |
| `/olympics/{olympicsType}/{season}/sports/{sportId}/disciplines/{discId}/competitions` |  |
| `/olympics/{olympicsType}/{season}/sports/{sportId}/disciplines/{discId}/events` |  |
| `/olympics/{olympicsType}/{season}/sports/{sportId}/disciplines/{discId}/events/{eventId}` |  |
| `/olympics/{olympicsType}/{season}/sports/{sportId}/disciplines/{discId}/events/{eventId}/competitions` |  |
| `/olympics/{olympicsType}/{season}/sports/{sportId}/disciplines/{discId}/events/{eventId}/competitions/{competitionId}` |  |
| `/olympics/{olympicsType}/{season}/sports/{sportId}/disciplines/{discId}/events/{eventId}/competitions/{competitionId}/results` |  |
| `/olympics/{olympicsType}/{season}/sports/{sportId}/disciplines/{discId}/events/{eventId}/competitions/{competitionId}/results/{sequenceNum}` |  |
| `/olympics/{olympicsType}/{season}/sports/{sportId}/disciplines/{discId}/events/{eventId}/standings` |  |
| `/olympics/{olympicsType}/{season}/sports/{sportId}/disciplines/{discId}/events/{eventId}/teams` |  |
| `/olympics/{olympicsType}/{season}/sports/{sportId}/disciplines/{discId}/events/{eventId}/teams/{teamId}` |  |
| `/olympics/{olympicsType}/{season}/sports/{sportId}/disciplines/{discId}/events/{eventId}/teams/{teamId}/standings` |  |
| `/olympics/{olympicsType}/{season}/types/{type}` |  |
| `/ontology/competitions` |  |
| `/ontology/competitions/{guid}` |  |
| `/ontology/competitions/{guid}/broadcasts` |  |
| `/ontology/events` |  |
| `/ontology/events/{guid}` |  |
| `/ontology/leagues` |  |
| `/ontology/leagues/{guid}` |  |
| `/ontology/leagues/{guid}/teams` |  |
| `/ontology/schools` |  |
| `/ontology/schools/{guid}` |  |
| `/ontology/sports` |  |
| `/ontology/sports/{guid}` |  |
| `/ontology/sports/{guid}/leagues` |  |
| `/ontology/teams` |  |
| `/ontology/teams/{guid}` |  |
| `/ontology/venues` |  |
| `/ontology/venues/{guid}` |  |
| `/schema` |  |
| `/shop/items` |  |
| `/shop/items/{id}` |  |
| `/shop/{sport}/items` |  |
| `/shop/{sport}/{league}/items` |  |
| `/spade/{sport}/leagues/{league}` |  |
| `/spade/{sport}/leagues/{league}/events` |  |
| `/spade/{sport}/leagues/{league}/events/{eventId}` |  |
| `/spade/{sport}/leagues/{league}/events/{eventId}/competitions` |  |
| `/spade/{sport}/leagues/{league}/events/{eventId}/competitions/{competitionId}` |  |
| `/spade/{sport}/leagues/{league}/events/{eventId}/competitions/{competitionId}/athletes/{athleteId}` |  |
| `/spade/{sport}/leagues/{league}/events/{eventId}/competitions/{competitionId}/competitors` |  |
| `/spade/{sport}/leagues/{league}/events/{eventId}/competitions/{competitionId}/competitors/{competitorId}` |  |
| `/spade/{sport}/leagues/{league}/events/{eventId}/competitions/{competitionId}/competitors/{competitorId}/linescores` |  |
| `/spade/{sport}/leagues/{league}/events/{eventId}/competitions/{competitionId}/competitors/{competitorId}/roster` |  |
| `/spade/{sport}/leagues/{league}/events/{eventId}/competitions/{competitionId}/competitors/{competitorId}/roster/{athleteId}/statistics` |  |
| `/spade/{sport}/leagues/{league}/events/{eventId}/competitions/{competitionId}/competitors/{competitorId}/score` |  |
| `/spade/{sport}/leagues/{league}/events/{eventId}/competitions/{competitionId}/competitors/{competitorId}/statistics` |  |
| `/spade/{sport}/leagues/{league}/events/{eventId}/competitions/{competitionId}/competitors/{competitorId}/status` |  |
| `/spade/{sport}/leagues/{league}/events/{eventId}/competitions/{competition}/plays` |  |
| `/sports` |  |
| `/sports/{sport}` |  |
| `/sports/{sport}/athletes` |  |
| `/sports/{sport}/athletes/{athlete}` |  |
| `/sports/{sport}/athletes/{athlete}/competitions` |  |
| `/sports/{sport}/athletes/{athlete}/eventlog` |  |
| `/sports/{sport}/athletes/{athlete}/events` |  |
| `/sports/{sport}/athletes/{athlete}/leagues` |  |
| `/sports/{sport}/athletes/{athlete}/notes` |  |
| `/sports/{sport}/athletes/{athlete}/ranks` |  |
| `/sports/{sport}/athletes/{athlete}/records` |  |
| `/sports/{sport}/athletes/{athlete}/records/{split}` |  |
| `/sports/{sport}/athletes/{athlete}/statistics` |  |
| `/sports/{sport}/athletes/{athlete}/statistics/{split}` |  |
| `/sports/{sport}/athletes/{athlete}/statisticslog` |  |
| `/sports/{sport}/athletes/{athlete}/statisticslog/{split}` |  |
| `/sports/{sport}/athletes/{athlete}/transactions` |  |
| `/sports/{sport}/coaches` |  |
| `/sports/{sport}/coaches/{coach}` |  |
| `/sports/{sport}/leagues` |  |
| `L` |  |
| `L/athletes` |  |
| `L/athletes/{athlete}` |  |
| `L/athletes/{athlete}/awards` |  |
| `L/athletes/{athlete}/competitions` |  |
| `L/athletes/{athlete}/contracts` |  |
| `L/athletes/{athlete}/contracts/{year}` |  |
| `L/athletes/{athlete}/eventlog` |  |
| `L/athletes/{athlete}/hotzones` |  |
| `L/athletes/{athlete}/ranks/{rankingTypeId}` |  |
| `L/athletes/{athlete}/records` |  |
| `L/athletes/{athlete}/records/{split}` |  |
| `L/athletes/{athlete}/seasons` |  |
| `L/athletes/{athlete}/statistics` |  |
| `L/athletes/{athlete}/statistics/{split}` |  |
| `L/athletes/{athlete}/statisticslog` |  |
| `L/athletes/{athlete}/statisticslog/{split}` |  |
| `L/athletes/{athlete}/vsathlete/{opponentId}` |  |
| `L/awards` |  |
| `L/awards/{award}` |  |
| `L/bet-types/{betTypeId}` |  |
| `L/calendar` |  |
| `L/calendar/{calendarType}` |  |
| `L/casinos` |  |
| `L/casinos/{id}` |  |
| `L/circuits` |  |
| `L/circuits/{circuit}` |  |
| `L/coaches/{coach}` |  |
| `L/coaches/{coach}/record/{type}` |  |
| `L/countries` |  |
| `L/countries/{id}` |  |
| `L/countries/{id}/athletes` |  |
| `L/draft` |  |
| `L/events` |  |
| `L/events/{event}` |  |
| `L/events/{event}/competitions` |  |
| `L/events/{event}/competitions/{competition}` |  |
| `L/events/{event}/competitions/{competition}/broadcasts` |  |
| `L/events/{event}/competitions/{competition}/commentaries` |  |
| `L/events/{event}/competitions/{competition}/commentaries/{commentaryId}` |  |
| `L/events/{event}/competitions/{competition}/commentaries/{commentaryId}/comments` |  |
| `L/events/{event}/competitions/{competition}/commentaries/{commentaryId}/comments/{commentaryCommentId}` |  |
| `L/events/{event}/competitions/{competition}/competitors` |  |
| `L/events/{event}/competitions/{competition}/competitors/{competitor}` |  |
| `L/events/{event}/competitions/{competition}/competitors/{competitor}/leaders` |  |
| `L/events/{event}/competitions/{competition}/competitors/{competitor}/linescores` |  |
| `L/events/{event}/competitions/{competition}/competitors/{competitor}/linescores/{sourceId}` |  |
| `L/events/{event}/competitions/{competition}/competitors/{competitor}/linescores/{sourceId}/{period}` |  |
| `L/events/{event}/competitions/{competition}/competitors/{competitor}/odds/{oddsId}/similarities` |  |
| `L/events/{event}/competitions/{competition}/competitors/{competitor}/ranks` |  |
| `L/events/{event}/competitions/{competition}/competitors/{competitor}/records` |  |
| `L/events/{event}/competitions/{competition}/competitors/{competitor}/records/{split}` |  |
| `L/events/{event}/competitions/{competition}/competitors/{competitor}/roster` |  |
| `L/events/{event}/competitions/{competition}/competitors/{competitor}/roster/{athlete}` |  |
| `L/events/{event}/competitions/{competition}/competitors/{competitor}/roster/{athlete}/projections` |  |
| `L/events/{event}/competitions/{competition}/competitors/{competitor}/roster/{athlete}/statistics/{split}` |  |
| `L/events/{event}/competitions/{competition}/competitors/{competitor}/score` |  |
| `L/events/{event}/competitions/{competition}/competitors/{competitor}/scores` |  |
| `L/events/{event}/competitions/{competition}/competitors/{competitor}/scores/{source}` |  |
| `L/events/{event}/competitions/{competition}/competitors/{competitor}/statistics` |  |
| `L/events/{event}/competitions/{competition}/competitors/{competitor}/statistics/{split}` |  |
| `L/events/{event}/competitions/{competition}/competitors/{competitor}/status` |  |
| `L/events/{event}/competitions/{competition}/drives` |  |
| `L/events/{event}/competitions/{competition}/drives/{drive}` |  |
| `L/events/{event}/competitions/{competition}/drives/{drive}/plays` |  |
| `L/events/{event}/competitions/{competition}/lastPlay` |  |
| `L/events/{event}/competitions/{competition}/leaders` |  |
| `L/events/{event}/competitions/{competition}/manufacturers/{manufacturer}/statistics` |  |
| `L/events/{event}/competitions/{competition}/manufacturers/{manufacturer}/statistics/{split}` |  |
| `L/events/{event}/competitions/{competition}/momentum` |  |
| `L/events/{event}/competitions/{competition}/notes` |  |
| `L/events/{event}/competitions/{competition}/odds` | ffmodel/props.py |
| `L/events/{event}/competitions/{competition}/odds/{id}` |  |
| `L/events/{event}/competitions/{competition}/odds/{id}/head-to-heads` |  |
| `L/events/{event}/competitions/{competition}/odds/{id}/predictors` |  |
| `L/events/{event}/competitions/{competition}/odds/{id}/propBets` | ffmodel/props.py |
| `L/events/{event}/competitions/{competition}/odds/{oddId}/history/{betType}` |  |
| `L/events/{event}/competitions/{competition}/odds/{oddId}/history/{betType}/movement` |  |
| `L/events/{event}/competitions/{competition}/officials` |  |
| `L/events/{event}/competitions/{competition}/officials/{id}` |  |
| `L/events/{event}/competitions/{competition}/plays` |  |
| `L/events/{event}/competitions/{competition}/plays/{playId}/participants/{participantId}/statistics/{splitType}` |  |
| `L/events/{event}/competitions/{competition}/plays/{playId}/teams/{teamId}/statistics/{splitType}` |  |
| `L/events/{event}/competitions/{competition}/plays/{play}` |  |
| `L/events/{event}/competitions/{competition}/plays/{play}/personnel` |  |
| `L/events/{event}/competitions/{competition}/plays/{source}/play/{play}` |  |
| `L/events/{event}/competitions/{competition}/powerindex` |  |
| `L/events/{event}/competitions/{competition}/powerindex/{team}` |  |
| `L/events/{event}/competitions/{competition}/predictor` |  |
| `L/events/{event}/competitions/{competition}/probabilities` |  |
| `L/events/{event}/competitions/{competition}/probabilities/{playId}` |  |
| `L/events/{event}/competitions/{competition}/relevancy` |  |
| `L/events/{event}/competitions/{competition}/situation` |  |
| `L/events/{event}/competitions/{competition}/statistics` |  |
| `L/events/{event}/competitions/{competition}/status` |  |
| `L/events/{event}/competitions/{competition}/tickets` |  |
| `L/events/{event}/competitions/{competition}/tickets/{ticketid}` |  |
| `L/events/{event}/courses/{courseId}` |  |
| `L/events/{event}/courses/{courseId}/rounds/{roundNumber}/statistics` |  |
| `L/events/{event}/notes` |  |
| `L/events/{event}/tickets` |  |
| `L/events/{event}/tickets/{ticketid}` |  |
| `L/events/{event}/venues` |  |
| `L/franchises` |  |
| `L/franchises/{id}` |  |
| `L/franchises/{id}/awards` |  |
| `L/groups/{group}` |  |
| `L/leaders` |  |
| `L/leaders/{split}` |  |
| `L/media` |  |
| `L/media/{id}` |  |
| `L/meta` |  |
| `L/notes` |  |
| `L/positions` |  |
| `L/positions/{id}` |  |
| `L/providers` |  |
| `L/providers/{provider}` |  |
| `L/qbr/{split}` |  |
| `L/rankings` |  |
| `L/rankings/{id}` |  |
| `L/recruiting` |  |
| `L/recruiting/{season}` |  |
| `L/recruiting/{season}/athletes` |  |
| `L/recruiting/{season}/classes/{team}` |  |
| `L/recruiting/{season}/rankings` |  |
| `L/recruiting/{season}/rankings/{type}` |  |
| `L/recruiting/{season}/rankings/{type}/dates` |  |
| `L/recruiting/{season}/rankings/{type}/dates/{date}` |  |
| `L/recruits` |  |
| `L/recruits/{recruit}` |  |
| `L/season` |  |
| `L/seasons` |  |
| `L/seasons/powerindex` |  |
| `L/seasons/{season}` |  |
| `L/seasons/{season}/athletes` |  |
| `L/seasons/{season}/athletes/{athlete}` |  |
| `L/seasons/{season}/athletes/{athlete}/contract` |  |
| `L/seasons/{season}/athletes/{athlete}/eventlog` |  |
| `L/seasons/{season}/athletes/{athlete}/events` |  |
| `L/seasons/{season}/athletes/{athlete}/injuries` |  |
| `L/seasons/{season}/athletes/{athlete}/injuries/{injury}` |  |
| `L/seasons/{season}/athletes/{athlete}/notes` |  |
| `L/seasons/{season}/awards` |  |
| `L/seasons/{season}/awards/{award}` |  |
| `L/seasons/{season}/coaches` |  |
| `L/seasons/{season}/coaches/{coach}` |  |
| `L/seasons/{season}/corrections` |  |
| `L/seasons/{season}/draft` |  |
| `L/seasons/{season}/draft/athletes` |  |
| `L/seasons/{season}/draft/athletes/{draftAthlete}` |  |
| `L/seasons/{season}/draft/rounds` |  |
| `L/seasons/{season}/draft/rounds/{round}/picks/{pick}` |  |
| `L/seasons/{season}/draft/status` |  |
| `L/seasons/{season}/freeagents` |  |
| `L/seasons/{season}/freeagents/{id}` |  |
| `L/seasons/{season}/futures` |  |
| `L/seasons/{season}/futures/{futureId}` |  |
| `L/seasons/{season}/manufacturers` |  |
| `L/seasons/{season}/manufacturers/{id}` |  |
| `L/seasons/{season}/manufacturers/{id}/eventlog` |  |
| `L/seasons/{season}/players/{player}/rank` |  |
| `L/seasons/{season}/players/{player}/ranks` |  |
| `L/seasons/{season}/playoff-machine` |  |
| `L/seasons/{season}/powerindex` |  |
| `L/seasons/{season}/powerindex/leaders` |  |
| `L/seasons/{season}/powerindex/{team}` |  |
| `L/seasons/{season}/rankings` |  |
| `L/seasons/{season}/rankings/{id}/dates` |  |
| `L/seasons/{season}/rankings/{id}/dates/{date}` |  |
| `L/seasons/{season}/rankings/{poll}` |  |
| `L/seasons/{season}/recruits` |  |
| `L/seasons/{season}/summary` |  |
| `L/seasons/{season}/talentpickers` |  |
| `L/seasons/{season}/teams` |  |
| `L/seasons/{season}/teams/{id}/injuries/{injuryId}` |  |
| `L/seasons/{season}/teams/{team}` |  |
| `L/seasons/{season}/teams/{team}/athletes` |  |
| `L/seasons/{season}/teams/{team}/awards` |  |
| `L/seasons/{season}/teams/{team}/coaches` |  |
| `L/seasons/{season}/teams/{team}/depthcharts` |  |
| `L/seasons/{season}/teams/{team}/events` |  |
| `L/seasons/{season}/teams/{team}/projection` |  |
| `L/seasons/{season}/teams/{team}/rank` |  |
| `L/seasons/{season}/teams/{team}/ranks` |  |
| `L/seasons/{season}/teams/{team}/recruits` |  |
| `L/seasons/{season}/teams/{team}/summary` |  |
| `L/seasons/{season}/teams/{team}/transactions` |  |
| `L/seasons/{season}/tournaments/{tournament}` |  |
| `L/seasons/{season}/transactions` |  |
| `L/seasons/{season}/types` |  |
| `L/seasons/{season}/types/{type}` |  |
| `L/seasons/{season}/types/{type}/athletes/{athlete}/projections` |  |
| `L/seasons/{season}/types/{type}/athletes/{athlete}/records/{split}` |  |
| `L/seasons/{season}/types/{type}/athletes/{athlete}/statistics` |  |
| `L/seasons/{season}/types/{type}/athletes/{athlete}/statistics/{split}` |  |
| `L/seasons/{season}/types/{type}/athletes/{athlete}/vsathlete/{opponentId}` |  |
| `L/seasons/{season}/types/{type}/calendar` |  |
| `L/seasons/{season}/types/{type}/calendar/{calendarType}` |  |
| `L/seasons/{season}/types/{type}/coaches/{coach}/record` |  |
| `L/seasons/{season}/types/{type}/corrections` |  |
| `L/seasons/{season}/types/{type}/events` |  |
| `L/seasons/{season}/types/{type}/group` |  |
| `L/seasons/{season}/types/{type}/groups` |  |
| `L/seasons/{season}/types/{type}/groups/{group}` |  |
| `L/seasons/{season}/types/{type}/groups/{group}/athletes/{athlete}/statistics` |  |
| `L/seasons/{season}/types/{type}/groups/{group}/athletes/{athlete}/statistics/{split}` |  |
| `L/seasons/{season}/types/{type}/groups/{group}/calendar` |  |
| `L/seasons/{season}/types/{type}/groups/{group}/calendar/{calendarType}` |  |
| `L/seasons/{season}/types/{type}/groups/{group}/children` |  |
| `L/seasons/{season}/types/{type}/groups/{group}/events` |  |
| `L/seasons/{season}/types/{type}/groups/{group}/leaders` |  |
| `L/seasons/{season}/types/{type}/groups/{group}/qbr/{split}` |  |
| `L/seasons/{season}/types/{type}/groups/{group}/standings` |  |
| `L/seasons/{season}/types/{type}/groups/{group}/standings/{standingType}` |  |
| `L/seasons/{season}/types/{type}/groups/{group}/standings/{standingType}/teams/{team}` |  |
| `L/seasons/{season}/types/{type}/groups/{group}/statistics` |  |
| `L/seasons/{season}/types/{type}/groups/{group}/statistics/{split}` |  |
| `L/seasons/{season}/types/{type}/groups/{group}/teams` |  |
| `L/seasons/{season}/types/{type}/groups/{group}/teams/{team}/records/{split}` |  |
| `L/seasons/{season}/types/{type}/groups/{group}/teams/{team}/statistics/{split}` |  |
| `L/seasons/{season}/types/{type}/groups/{group}/teams/{team}/statistics/{split}/type/{stat}` |  |
| `L/seasons/{season}/types/{type}/leaders` |  |
| `L/seasons/{season}/types/{type}/leaders/{split}` |  |
| `L/seasons/{season}/types/{type}/manufacturers/{manufacturer}/records/{split}` |  |
| `L/seasons/{season}/types/{type}/standings` |  |
| `L/seasons/{season}/types/{type}/standings/{standingType}` |  |
| `L/seasons/{season}/types/{type}/statistics/{split}/byathlete` |  |
| `L/seasons/{season}/types/{type}/statistics/{split}/byteam` |  |
| `L/seasons/{season}/types/{type}/summary` |  |
| `L/seasons/{season}/types/{type}/teams/{team}/athletes/{athlete}/statistics` |  |
| `L/seasons/{season}/types/{type}/teams/{team}/athletes/{athlete}/statistics/{split}` |  |
| `L/seasons/{season}/types/{type}/teams/{team}/ats` |  |
| `L/seasons/{season}/types/{type}/teams/{team}/attendance` |  |
| `L/seasons/{season}/types/{type}/teams/{team}/events` |  |
| `L/seasons/{season}/types/{type}/teams/{team}/leaders` |  |
| `L/seasons/{season}/types/{type}/teams/{team}/leaders/{split}` |  |
| `L/seasons/{season}/types/{type}/teams/{team}/odds-records` |  |
| `L/seasons/{season}/types/{type}/teams/{team}/record` |  |
| `L/seasons/{season}/types/{type}/teams/{team}/records` |  |
| `L/seasons/{season}/types/{type}/teams/{team}/records/{split}` |  |
| `L/seasons/{season}/types/{type}/teams/{team}/statistics` |  |
| `L/seasons/{season}/types/{type}/teams/{team}/statistics/{split}` |  |
| `L/seasons/{season}/types/{type}/teams/{team}/statistics/{split}/byathlete` |  |
| `L/seasons/{season}/types/{type}/teams/{team}/statistics/{split}/type/{stat}` |  |
| `L/seasons/{season}/types/{type}/teams/{team}/summary` |  |
| `L/seasons/{season}/types/{type}/weeks` |  |
| `L/seasons/{season}/types/{type}/weeks/{week}` |  |
| `L/seasons/{season}/types/{type}/weeks/{week}/events` |  |
| `L/seasons/{season}/types/{type}/weeks/{week}/players/{player}/ranks` |  |
| `L/seasons/{season}/types/{type}/weeks/{week}/players/{player}/ranks/{id}` |  |
| `L/seasons/{season}/types/{type}/weeks/{week}/powerindex` |  |
| `L/seasons/{season}/types/{type}/weeks/{week}/qbr/{split}` |  |
| `L/seasons/{season}/types/{type}/weeks/{week}/rankings` |  |
| `L/seasons/{season}/types/{type}/weeks/{week}/rankings/{id}` |  |
| `L/seasons/{season}/types/{type}/weeks/{week}/rankings/{id}/ranks` |  |
| `L/seasons/{season}/types/{type}/weeks/{week}/talentpicks` |  |
| `L/seasons/{season}/types/{type}/weeks/{week}/teams/{team}/ranks` |  |
| `L/seasons/{season}/types/{type}/weeks/{week}/teams/{team}/ranks/{id}` |  |
| `L/standings` |  |
| `L/standings/season/{season}` |  |
| `L/statistics` |  |
| `L/statistics/{split}/byathlete` |  |
| `L/talentpicks` |  |
| `L/teams` |  |
| `L/teams/{id}/history/{type}` |  |
| `L/teams/{id}/odds/{oddsProvider}/past-performances` |  |
| `L/teams/{team}` |  |
| `L/teams/{team}/awards` |  |
| `L/teams/{team}/calendar` |  |
| `L/teams/{team}/calendar/{calendarType}` |  |
| `L/teams/{team}/coaches` |  |
| `L/teams/{team}/events` |  |
| `L/teams/{team}/injuries` |  |
| `L/teams/{team}/injuries/{injuryId}` |  |
| `L/teams/{team}/leaders` |  |
| `L/teams/{team}/notes` |  |
| `L/teams/{team}/rank` |  |
| `L/teams/{team}/ranks` |  |
| `L/teams/{team}/recruitings` |  |
| `L/teams/{team}/recruits` |  |
| `L/teams/{team}/seasons` |  |
| `L/teams/{team}/series/vs-opponent/{opponentId}` |  |
| `L/teams/{team}/vsathlete/{athlete}` |  |
| `L/tournaments` |  |
| `L/tournaments/{tournament}` |  |
| `L/tournaments/{tournament}/seasons` |  |
| `L/tournaments/{tournament}/seasons/{season}` |  |
| `L/tournaments/{tournament}/seasons/{season}/bracketology` |  |
| `L/tournaments/{tournament}/seasons/{season}/bracketology/{iteration}` |  |
| `L/tournaments/{tournament}/seasons/{season}/events/{event}` |  |
| `L/transactions` |  |
| `L/venues` |  |
| `L/venues/{id}` |  |
| `/sports/{sport}/positions` |  |
| `/sports/{sport}/positions/{id}` |  |
| `/sports/{sport}/teams` |  |
| `/sports/{sport}/teams/{id}` |  |
| `/sports/{sport}/teams/{id}/athletes` |  |
| `/sports/{sport}/teams/{id}/calendar` |  |
| `/sports/{sport}/teams/{id}/events` |  |
| `/sports/{sport}/teams/{id}/leagues` |  |
| `/sports/{sport}/venues` |  |
| `/sports/{sport}/venues/{id}` |  |
| `/sports/{sport}/weight-classes` |  |
| `/tickets/{sport}/{league}/item/{id}` |  |
| `/tickets/{sport}/{league}/{event}` |  |
| `/weather/zip/{zip}` |  |

## Core API v3

Each GET route in `https://sports.core.api.espn.com/v3/application.wadl`. `L` is `/sports/{sport}/{league}`, for example `/sports/football/nfl`.

| Route | Used by |
| --- | --- |
| `/bets/featured` |  |
| `/bets/markets/{market}` |  |
| `/bets/promotions` |  |
| `/bets/trending` |  |
| `/colleges` |  |
| `/colleges/{college}` |  |
| `/designer/models/{model}` |  |
| `/graphiql` |  |
| `/graphql` (POST) |  |
| `/images/{sport}/{league}/athletes/{athlete}` |  |
| `/images/{sport}/{league}/teams/{team}` |  |
| `/ontology/broadcasts` |  |
| `/ontology/events` |  |
| `/ontology/events/{eventGuid}` |  |
| `/ontology/leagues` |  |
| `/ontology/leagues/{leagueGuid}` |  |
| `/ontology/media` |  |
| `/ontology/sports` |  |
| `/ontology/sports/{sportGuid}` |  |
| `/schema` |  |
| `/shop/items` |  |
| `/shop/items/{id}` |  |
| `/sports` |  |
| `/sports/{sport}` |  |
| `/sports/{sport}/athletes` |  |
| `/sports/{sport}/athletes/{athlete}` |  |
| `/sports/{sport}/athletes/{athlete}/eventlog` |  |
| `/sports/{sport}/teams/{team}` |  |
| `L` |  |
| `L/athletes` |  |
| `L/athletes/{athlete}` |  |
| `L/athletes/{athlete}/eventlog` |  |
| `L/athletes/{athlete}/plays` |  |
| `L/athletes/{athlete}/statisticslog` |  |
| `L/broadcasts` |  |
| `L/coaches` |  |
| `L/coaches/{coach}` |  |
| `L/competitions/{competition}` |  |
| `L/events` |  |
| `L/events/{event}` |  |
| `L/events/{event}/competitions/{competition}/competitors/{competitor}` |  |
| `L/events/{event}/competitions/{competition}/drives` |  |
| `L/events/{event}/competitions/{competition}/plays` |  |
| `L/events/{event}/competitions/{competition}/plays/{play}` |  |
| `L/groups` |  |
| `L/injuries` |  |
| `L/marquee-athletes/{product}` |  |
| `L/media` |  |
| `L/odds` | ffmodel/props.py |
| `L/powerindex` |  |
| `L/predictions` |  |
| `L/qbr` |  |
| `L/recruits` |  |
| `L/recruits/{recruit}` |  |
| `L/seasons/{season}` |  |
| `L/seasons/{season}/athletes` |  |
| `L/seasons/{season}/athletes/{athlete}` |  |
| `L/seasons/{season}/athletes/{athlete}/eventlog` |  |
| `L/seasons/{season}/calendar` |  |
| `L/seasons/{season}/coaches` |  |
| `L/seasons/{season}/coaches/{coach}` |  |
| `L/seasons/{season}/draft` |  |
| `L/seasons/{season}/draft/athletes` |  |
| `L/seasons/{season}/draft/athletes/{athlete}` |  |
| `L/seasons/{season}/freeagents` |  |
| `L/seasons/{season}/powerindex` |  |
| `L/seasons/{season}/qbr` |  |
| `L/seasons/{season}/rankings` |  |
| `L/seasons/{season}/series/{series}/events` |  |
| `L/seasons/{season}/standings` |  |
| `L/seasons/{season}/statistics` |  |
| `L/seasons/{season}/teams` |  |
| `L/seasons/{season}/teams/{team}` |  |
| `L/seasons/{season}/teams/{team}/calendar` |  |
| `L/seasons/{season}/teams/{team}/depthcharts` |  |
| `L/seasons/{season}/teams/{team}/eventlog` |  |
| `L/seasons/{season}/teams/{team}/events` |  |
| `L/seasons/{season}/tournaments/{tournament}` |  |
| `L/seasons/{season}/types/{seasonType}/groups` |  |
| `L/seasons/{season}/types/{seasonType}/groups/{group}` |  |
| `L/seasons/{season}/types/{seasonType}/groups/{group}/events` |  |
| `L/seasons/{season}/types/{seasonType}/teams/{team}/events` |  |
| `L/seasons/{season}/types/{seasonType}/weeks/{week}/events` |  |
| `L/series/{series}/events` |  |
| `L/standings` |  |
| `L/statistics` |  |
| `L/talents` |  |
| `L/talents/{talent}` |  |
| `L/teams` |  |
| `L/teams/{team}` |  |
| `L/teams/{team}/events` |  |
| `L/teams/{team}/plays` |  |
| `L/tournaments` |  |
| `L/tournaments/{tournament}` |  |
| `L/transactions` |  |
