# georgist-watch

This tool finds the business of Kansas City, Missouri that changes who gets the value of land. It reads each Council file, each planning case and the papers of the incentive boards. It writes one Obsidian note for each item that matters. The note has a position, the reason, the money, the next date and the action that a resident can take. It also has a short testimony for that position, with a mail link to the correct address. A base (`KC Georgist Watch.base`) shows the notes.

Each update of each item goes to Discord. A run with no news is silent. The tool adds no calendar entries, and it sends no testimony: the link opens a mail, and you send it.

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
5. **Draft.** Each item with a position gets a testimony that takes two minutes at most.
6. **Write.** The notes and the base get the new facts. Text of the owner stays as it is.
7. **Tell.** One banner goes out for each run with news. Discord gets each update: all updates of one item are one bullet, and the bullets fill as many messages as they need. When a run needs more than eight messages, the last ones give only the name of each item and the kind of the change. A line that Discord did not take goes out in the next slot.

## The testimony

An item gets a draft when it has a position of support, oppose or amend, from you or from the tool. These items get no draft:

- An item with the position `watch`. Set `my_position`, and the next slot writes one.
- A board item after its meeting, because the boards publish no result. When an agenda has the item again, its letter comes back. If you set `my_position`, the item keeps a letter, and that letter asks for something that the board can still do.
- A comment page on which the city takes no comments at that time. While it takes them, the page gets a comment that asks for one thing.

A model writes the middle of the letter. It gets the papers, the reading, your lens and what you already sent on the file. It also gets your guide to your own style (`Writing Voice.md` in the vault). The program writes the greeting, your name, your neighborhood and the thanks from `../data/speaker.md`.

The letter is public record in your name, so three checks come before you see it:

1. Code checks the length (250 words), the position, the ask, the file number and the kind of the file. It also looks for words that a letter must not have, and for statements on your own life.
2. Code looks for a quote from the papers behind each number.
3. A second model call, which did not write the letter, compares each statement with the papers. A test put nine false statements in six letters. The second call reported all nine and nothing else.

A letter with a fault goes back two times at most. If a fault stays, the note shows it above the text, and the message says so. Read each letter before you send it, because the checks do not find each mistake.

The letter can ask for something that the reading did not, for example when you already sent one on the file. The message thus gives the ask of the letter. The note keeps the ask of the reading in the part "Why".

**Where it goes.** The tool reads the address on the agendas of the Council committees, the City Plan Commission and Port KC. A change there gets a line in the message. The other addresses come from the pages of each office:

| Item | Address |
|---|---|
| Council file | The testimony address on the head of each committee agenda. When the full Council votes, a second link goes to the offices of the members. |
| Planning case | The address of the City Plan Commission, at least 24 hours before the hearing |
| Port KC | The address of its board, at least 3 hours before the meeting |
| EDC boards | The staff address on the page of the agency, because these boards publish no testimony address |
| Comment page | The box of the form that has room for a letter, then the staff address |

If no address is published, the note says so and tells where the text can go.

**Your changes.** You can change the text between the two testimony markers. From then on it is yours: no run writes over it, and the mail link follows your version at the next slot or after `georgist-watch render`. If the record changes later, the note and the message tell you. Remove the text to get a new draft. If you want a different argument, write a remark in a `> [!alex]` callout or below the block. The next slot then writes a draft that follows it.

**After you send it**, check the box `testified`. The text then stays as it is, and the reminders stop asking. A new letter with your name in the public record of the file has the same effect.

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
| `my_position` | `support`, `oppose`, `amend` or `watch`. It wins over the position of the tool in each view and message, and the testimony follows it. |
| `testified` | `true` after you sent the testimony. |
| `track` | `false` stops the item. A deleted note does the same. A later board paper on the same project does not bring it back. |
| `importance`, `mechanism` | A change by the owner stays. |

You can rename or move a note. The tool finds it by its `key`.

The line "Your notes" links the meeting notes and the testimony that name the file. The tool looks for the number in the folders `Meeting Prep` and `Testimony` next to its own folder, and it only reads them.

The view "Act Now" of the base shows the next three weeks. It leaves out an item with the position `watch`, but a comment period or an open house stays in, because the city asks the public there. The view "Testimony" shows each item with a letter: its state, the date, the address as a mail link, and a box for a sent letter. The state is one of these words:

| State | What it says |
|---|---|
| `ready` | The draft passed each check. |
| `check` | A check failed. The note shows the fault. |
| `yours` | You changed the text. |
| `sent` | You sent it. |

## Commands

```
bin/georgist-watch list [--all]               # open items by date and weight
bin/georgist-watch show 260498                # everything that is stored on one item
bin/georgist-watch add 260123                 # track a Council file that the sort left out
bin/georgist-watch drop 260123                # stop an item
bin/georgist-watch run [--force] [--no-send]  # one pass
bin/georgist-watch read                       # the full readings that wait
bin/georgist-watch draft [260498] [--again]   # the drafts that wait, or the draft of one item
bin/georgist-watch intro --days 8 [--no-send] # one digest of the dates that come
bin/georgist-watch backfill --since 2026-01-01
bin/georgist-watch check                      # compare the sort with the city map
bin/georgist-watch events                     # hearings and open houses as JSON, for local-events
bin/georgist-watch render                     # write the notes again from the stored data
bin/georgist-watch status
```

Exit codes: 0 is done or not due. 75 is a deferral: a source or the model did not answer, no cursor moved, and the next slot tries again. 1 is a fault.

## Schedule and missed runs

launchd starts `run-georgist.sh` at 17:45, 20:45 and 08:15 (`com.exobrain.georgist-watch.plist`). The city publishes most agendas between 15:00 and 17:00. The first slot does the work. The other two do a pass only when no pass succeeded since 17:30, for example because the Mac was off. In each case they read your changes in the notes and write the drafts that wait. They also send each reminder and each line that did not go out.

A pass after a gap finds everything that it missed, because the change date of the last good pass is the cursor. Board papers wait in a queue on disk. A reminder goes out four days and one day before a hearing. The City Plan Commission takes no text in the last 24 hours, so its reminders go out two days and one day before. A comment period also gets one on its last day. Each reminder goes out one time, also when it is late. A hearing that is over gets no reminder. When the model does not answer, the updates go out with no drafts, and the next slot writes the drafts.

The heartbeat check (`scripts/run-heartbeat-check.sh`) reports a gap of more than 80 hours. A failed run sends one message in 20 hours.

```
cp kc-civic/com.exobrain.georgist-watch.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.exobrain.georgist-watch.plist
```

## Make it yours

The policy is in `../georgist-rubric.md`. Change the mechanisms, the weights and the positions there, because the code has no opinion. Your own lens is `../data/lens.md` (gitignored). The full reading and the drafts use it, and the tool also works without it. The name, the neighborhood and the facts that a letter can say about you are in `../data/speaker.md` (gitignored, see `../data/README.md`). Without that file, each letter has blanks for the name and the neighborhood. The model is `claude-opus-5-6`. Set `GEORGIST_MODEL` to change it. The first 74 letters cost 12.22 USD, with the second call for each one.

For a different city on Legistar, change `BASE` in `../kccivic/legistar.py`. The map layers, the EDC pages, the docket of the City Plan Commission and the addresses in `addresses.py` are for Kansas City only.

## Proof

The rubric was tested on the 1,049 Council files of 2026 with no information on the positions that the owner took before. Five files were known as important before the test, and the tool found all five. It also found the five ordinances of 2026 on the city's incentive map. A word search gave 461 files with an incentive or land term. The tool had 453 of them, and the other eight have no effect on land.

`tests/test_georgist_watch.py` and `tests/test_georgist_testimony.py` hold the unit tests. They use no network and no model. `tests/faults/georgist_watch.py` holds the planted faults (`bin/plant-faults`). Run it in four parts at the same time.

## What it does not see

- PIEA publishes no agenda and no minutes on its page. The tool sees PIEA business when the Council gets it, or when a paper is on the site.
- LCRA publishes minutes only, some weeks after the meeting.
- No board publishes a list of votes. After a board meeting, the note says that the result is not known.
- The page of the Mayor gives no address. Half of the Council members publish only the address of an aide, and the link then goes there.
- A planning case has only a short record until the Council gets it. Its letter is short for that reason.
- The county assessor, the school district and the state legislature are out of scope.
- The TIF clock reads ordinance titles. A plan in the "past 23 years" list is a question for the TIF Commission. It is not proof that money still goes to the plan.

## Security

City records are third-party text. A model call is a headless Claude with no tools, no MCP server, no settings and no session. The text goes in an `UNTRUSTED` block (`security/bin/mist-frame`), and the reply is JSON in a fixed schema. The weekly web search is the one call with tools (search and fetch), and it gets only the public names of the items. The sort call and the web search do not see the owner's lens or notes. The draft call sees them, the style guide and `speaker.md`, and it has no tools. The second call sees the letter without your name, and the papers. A paper can try to put words in the letter, and that second call and your own reading are the controls. Letters, speaker cards and petitions from the public are counted, and no model gets them, except a letter of your own. Most of them show in the name that the clerk gave the paper. If a letter has only the name of its sender, code finds the mail address of the clerk or the mail header at its start. The addresses that hold a name stay in `state.json`. See the row in `security/README.md`.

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
| `testimony.py` | The letters: when, the draft, the checks, the mail link, the owner's text |
| `addresses.py` | Where a letter goes, and the rule of each body |
| `vault.py` | Notes, the base, and what the owner wrote |
| `digest.py` | Reminders and messages |
| `weekly.py`, `tif.py` | The weekly work and the TIF clock |
| `store.py` | The data on disk (`../data/georgist/`, gitignored) |
