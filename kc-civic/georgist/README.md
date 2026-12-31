# georgist-watch

This tool finds the business of Kansas City, Missouri that changes who gets the value of land. It reads each Council file, each planning case and the papers of the incentive boards. It writes one Obsidian note for each item that matters. The note has a position, the reason, the money, the next date and the action that a resident can take. A base (`KC Georgist Watch.base`) shows the notes.

It sends at most one banner and one Discord message each day, and only when there is news. It adds no calendar entries, and it sends no testimony.

## Sources

| Source | What it gives | How it is read |
|---|---|---|
| [Legistar Web API](https://webapi.legistar.com/v1/kansascity/bodies) | Each ordinance, resolution and communication: text, papers, history, votes, agendas | Plain HTTPS with no key. The API refuses a client name that contains a web address. |
| The city map server | Open planning cases, the incentive districts, the TIF map | ArcGIS REST. The server sends an incomplete certificate chain, so the tool uses the certificate store of the Mac. |
| [SpeakEasy KCMO](https://speakeasy.kcmo.gov) | Draft plans and code changes that are open for comment, and open houses | Public JSON. The tool does not request what residents wrote. |
| kcmo.gov | The City Plan Commission docket, the list of zoning code changes | A headless browser, at most one time in 20 hours |
| edckc.com | Agendas, minutes and plans of the TIF Commission, LCRA, PIEA, MODESA and the other EDC boards, and the calendar with their next meetings | The same browser pass. One WordPress request gives the text of each page, then a `HEAD` request for each document shows which file changed. |
| [Port KC](https://portkc.com/resources-and-documents/) | Agendas and presentations | Plain HTTPS |
| The web | News that the city records do not show | One search each week. A find counts only when code opens the page and finds the quote on it. |

## How a pass runs

1. **Collect.** Get each Council file that changed since the last good pass, the agendas, the planning cases, the comment pages and the new board papers. No keyword filter is used.
2. **Sort.** A model reads the title of each new record with the public rubric (`../georgist-rubric.md`). It answers: in scope or not, the mechanism, the weight from 1 to 5, and a first position. Code makes sure that each record gets an answer.
3. **Read.** An item of weight 2 or more gets a full reading: the ordinance text, the docket memo, the fact sheets, the financial papers. Code checks each quoted number against the source text. A number with no match stays in the note with a mark.
4. **Refresh.** Each open item gets its new history, papers, text and dates. A changed text gets a new reading, and the note says what changed. A plan can start at a board, as a planning case or on a comment page. When the Council gets it, the new file takes over the position of the owner, and the two notes link to each other.
5. **Write.** The notes and the base get the new facts. Text of the owner stays as it is.
6. **Tell.** One digest goes out when a line is worth a message. The base shows the small changes.

## Which date counts

A published agenda wins over the date in the history of a file. But an agenda line is not always a hearing. These rules come from the 2026 record of the city (more than 100 committee agendas and 37 Council agendas):

- **A hold note.** The clerk can write "held until January 26, 2027", "held one week" or "held off docket" at the end of a line. The committees decided none of the 58 files with such a note. The tool takes the new date and says that there is no hearing before it.
- **A cancelled meeting.** The city cancelled 13 meetings in 2026. For 5 of them, only the status field said so. One of these was a committee meeting, and its files kept the old date in their history. The tool reads the status and removes the date.
- **An agenda that does not list the file.** A published agenda left out 20 files that were due back on that day, and none of them had an action that day. The tool removes the date.
- **The parts of a Council agenda.** Under "First readings" the Council only sends a file to a committee (605 of 614 actions). Under "Second readings" the vote comes at a later meeting (33 of 33 files). The tool does not call these dates a vote.
- **The chance of a decision.** A committee can hold a file that has no note. The note of the item shows how often that occurred:

| Holds in a row before the meeting | Held again | All such files |
|---|---|---|
| 0 (the first hearing) | 174 | 663 |
| 1 | 80 | 161 |
| 2 | 41 | 75 |
| 3 or 4 | 30 | 50 |
| 5 or more | 30 | 37 |

If the agenda is not published yet, the tool gives the date from the history, and the note and the reminder say so. In 2026, 92% of these dates became an agenda line (1,516 of 1,651). When a date that you got in a message is removed, the next message says it.

## The weekly work

One time each week, a pass also does this work:

- It names the items that had no action for 60 days.
- It closes a board item that no paper named for 90 days. A new paper opens it again.
- It compares its list with the incentive districts on the city map. A district that the tool did not find is a fault.
- It writes `TIF clock.md`: which TIF projects reach the end of their 23 years, and which ran past it.
- It searches the web one time.

## The notes

Each note has a block that the tool writes again on each change. Put your text below the block, or in a `> [!alex]` callout inside it. The tool keeps both.

These fields belong to the owner:

| Field | Effect |
|---|---|
| `my_position` | `support`, `oppose`, `amend` or `watch`. It wins over the position of the tool in each view and message. An item with this field gets a message for each change. |
| `track` | `false` stops the item. A deleted note does the same. A later board paper on the same project does not bring it back. |
| `importance`, `mechanism` | A change by the owner stays. |

You can rename or move a note. The tool finds it by its `key`.

The line "Your notes" links the meeting notes and the testimony that name the file. The tool looks for the number in the folders `Meeting Prep` and `Testimony` next to its own folder, and it only reads them.

The view "Act Now" of the base shows the next three weeks. It leaves out an item with the position `watch`, but a comment period or an open house stays in, because the city asks the public there.

## Commands

```
bin/georgist-watch list [--all]               # open items by date and weight
bin/georgist-watch show 260498                # everything that is stored on one item
bin/georgist-watch add 260123                 # track a Council file that the sort left out
bin/georgist-watch drop 260123                # stop an item
bin/georgist-watch run [--force] [--no-send]  # one pass
bin/georgist-watch read                       # the full readings that wait
bin/georgist-watch backfill --since 2026-01-01
bin/georgist-watch check                      # compare the sort with the city map
bin/georgist-watch events                     # hearings and open houses as JSON, for local-events
bin/georgist-watch render                     # write the notes again from the stored data
bin/georgist-watch status
```

Exit codes: 0 is done or not due. 75 is a deferral: a source or the model did not answer, no cursor moved, and the next slot tries again. 1 is a fault.

## Schedule and missed runs

launchd starts `run-georgist.sh` at 17:45, 20:45 and 08:15 (`com.exobrain.georgist-watch.plist`). The city publishes most agendas between 15:00 and 17:00. The first slot does the work. The other two do something only when no pass succeeded since 17:30, for example because the Mac was off.

A pass after a gap finds everything that it missed, because the change date of the last good pass is the cursor. Board papers wait in a queue on disk. A reminder goes out four days and one day before a hearing or the end of a comment period. Each one goes out one time, also when it is late. A hearing that is over gets no reminder.

The heartbeat check (`scripts/run-heartbeat-check.sh`) reports a gap of more than 80 hours. A failed run sends one message in 20 hours.

```
cp kc-civic/com.exobrain.georgist-watch.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.exobrain.georgist-watch.plist
```

## Make it yours

The policy is in `../georgist-rubric.md`. Change the mechanisms, the weights and the positions there, because the code has no opinion. Your own lens is `../data/lens.md` (gitignored). The full reading uses it, and the tool also works without it. The model is `claude-opus-5-6`. Set `GEORGIST_MODEL` to change it.

For a different city on Legistar, change `BASE` in `../kccivic/legistar.py`. The map layers, the EDC pages and the docket of the City Plan Commission are for Kansas City only.

## Proof

The rubric was tested on the 1,049 Council files of 2026 with no information on the positions that the owner took before. Five files were known as important before the test, and the tool found all five. It also found the five ordinances of 2026 on the city's incentive map. A word search gave 461 files with an incentive or land term. The tool had 453 of them, and the other eight have no effect on land.

`tests/test_georgist_watch.py` holds the unit tests. They use no network and no model.

## What it does not see

- PIEA publishes no agenda and no minutes on its page. The tool sees PIEA business when the Council gets it, or when a paper is on the site.
- LCRA publishes minutes only, some weeks after the meeting.
- No board publishes a list of votes. After a board meeting, the note says that the result is not known.
- The county assessor, the school district and the state legislature are out of scope.
- The TIF clock reads ordinance titles. A plan in the "past 23 years" list is a question for the TIF Commission. It is not proof that money still goes to the plan.

## Security

City records are third-party text. A model call is a headless Claude with no tools, no MCP server, no settings and no session. The text goes in an `UNTRUSTED` block (`security/bin/mist-frame`), and the reply is JSON in a fixed schema. The weekly web search is the one call with tools (search and fetch), and it gets only the public names of the items. The sort call and the web search do not see the owner's lens or notes. Letters from residents are counted and never opened. See the row in `security/README.md`.

## Files

| File | Work |
|---|---|
| `cli.py` | Commands, due times, the order of a pass |
| `watch.py` | The steps of a pass, and the life of an item |
| `city.py` | Legistar: files, agendas, histories, votes, stages |
| `boards.py` | Planning cases, the City Plan Commission, Port KC, the EDC boards |
| `speak.py` | Comment pages and open houses |
| `papers.py` | Text of PDFs, Word files, slides, sheets and scans, and the quote check |
| `judge.py` | The model calls |
| `vault.py` | Notes, the base, and what the owner wrote |
| `digest.py` | Reminders and the daily message |
| `weekly.py`, `tif.py` | The weekly work and the TIF clock |
| `store.py` | The data on disk (`../data/georgist/`, gitignored) |
