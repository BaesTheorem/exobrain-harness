# News tools

These scripts supply each headline, link, lean label, market figure and coverage claim of the daily news briefing. A model selects the stories and writes the analysis. A gate then tests the note against the web, and two second readers test its prose against the cited pages.

The skill that uses the tools is `.claude/skills/news-briefing/SKILL.md`. The routine that runs the skill each morning is `news/routine/SKILL.md`.

## The reason for the tools

An audit of 68 briefing notes (October to December 2026) measured what the earlier pipeline printed. In that pipeline, models searched the web and typed each headline and figure. Each row below became a rule in a script.

| Measured in the earlier notes | With the tools |
| --- | --- |
| 25% of prediction market links were dead, and two figures were the price of the other outcome | `news-markets` reads the market APIs, names the outcome, builds each link and tests it |
| 32% of quoted headlines had no article page behind them | `news-feeds` takes each headline and its link from the feed of the outlet, and the gate compares the quote with the article page |
| 16% of framing tables had a right-leaning outlet, and one outlet carried two different lean labels | One lean table (`outlets.json`, AllSides ratings), and a row is added for a side that covered the story |
| 3 of 60 days had no briefing, because the news ran in a routine that needs Calendar and Gmail | Its own routine with retry slots and a test of its output |
| The footer said "All headlines linked to sources", and no step tested that | The gate writes the footer from the counts that it measured |

The first note of the new pipeline passed each script test. But model readers then found 5 sentences that its cited pages did not support, and 2 statements with no link to the page that states them. Thus the name test and the second readers were added on the same day.

## Sequence of a run

```
news-feeds refresh        headline bank: approximately 1,100 headlines from 105 outlets, grouped by story
news-markets brief        watchlist figures, and what the last note printed
3 gathering agents        each reads one lane of the bank and the articles behind it
editor                    selects, analyzes, writes the note in one write
news-gate check --fix     tests the note, repairs what needs no judgment, stamps the result
2 second readers          each tests half of the prose against the cited pages
news-gate check --fix     shows each open finding of the readers, then stamps again
```

## The tools

Run each tool from the repository root. Each one prints its commands and options with `-h`.

| Tool | Function |
| --- | --- |
| `bin/news-feeds` | The headline bank. `refresh` builds it. `brief --lane world\|dc\|kc\|interest` is the text that a gathering agent reads. `rows <ids>` prints a framing table and `links <ids>` prints a Sources line, so a model does not type a headline or a URL. `coverage <ids>` tells you which side covered a story and gives the one sentence about missing coverage that the bank supports. `washington` reads the Federal Register API and the Senate vote list. |
| `bin/news-markets` | Prediction market figures from the Polymarket and Manifold APIs. `brief` shows the watchlist with the change in 24 hours and 7 days. `table` and `line` print the Markdown for the note. Each quote goes into a daily series. |
| `bin/news-fetch` | One article as clean text. It reads the page with a browser TLS profile, because many news sites answer 403 to a plain script. When less than 1,500 characters come back, it says that the text can be a teaser. |
| `bin/news-gate` | `check [--fix]` tests a note. `status`, `ensure` and `summary` are for the routines. `claims` holds the work of the second readers. `deliver` puts the News block in the daily note when the morning briefing could not. |
| `bin/news-use` | Counts which cited links were opened in the 72 hours after the note, for each section of the note. After 21 briefings it sends one notification with the numbers. |
| `bin/news-lean` | Tests each lean label against the AllSides page that it cites. `check` reads the Internet Archive copy of each page. `check --newest` reads the newest copy and says which ratings changed. `read <slug>` prints the rating of one page and the lines for `outlets.json`. |
| `bin/news-share` | The shared edition: Top Stories and Kansas City for other readers. `render` prints the edition and each line that it leaves out. `site --out DIR` writes the public site to a local folder. `publish` puts the edition on the public site and sends one link. `unpublish --day DAY` removes one edition. `status` prints the settings and the last three days. |
| `bin/news-tick` | The launchd tick: `news-gate deliver` and `news-share publish`, and one time each day `news-use collect` and `news-lean remind`. |

Text from a feed, an article or a market is third-party data. The tools put it in `<<<UNTRUSTED ...>>>` blocks (`security/bin/mist-frame`) before a model reads it.

## What the gate tests

`news-gate check` reads the note and fetches each link one time.

| Test | Rule |
| --- | --- |
| Links | Each link must answer. A dead link is a FAIL. A live page as a source is a WARN, because its text changes. |
| Quoted headlines | Each row of a framing table needs its own article link. The quote is the headline of the page when the gate can read the page, and the text of the feed when it cannot. |
| Lean labels | Each label must equal `outlets.json`. |
| Sides | When the story group has a left-leaning, center or right-leaning outlet that the table lacks, the gate adds one row. When no outlet of a side covered the story, a line below the table says so. |
| Coverage claims | "No US outlet carried it", "right-only" and the other forms are tested against the bank. The gate also examines the bank for a headline on the same story, in different words, from the class that the claim calls missing. Such a headline is a WARN that the editor must read. |
| Market figures | Each figure must agree with the API figure for the outcome that the note names. `--fix` builds the Market Watch rows and the market lines again from the API. |
| Figures and names | Each number and each capitalized word of the prose must be on a page that its item links. A miss is a WARN. |
| Items | Each list item needs a link to the page that states it. |
| Length | The note and each section have a word budget. |

The gate has three levels. FIXED is a repair that needs no judgment, done only with `--fix`. FAIL is for the editor to repair. WARN does not stop the note. With `--fix` the gate writes the "Generated" line, the `verified:` key and the footer. Without `--fix` it writes nothing. With no network it stamps nothing and exits 75.

## The second readers

A script can find a number or a name on a page. It cannot tell that a sentence gives two events in the incorrect sequence. `news-gate claims --prompt 1` and `--prompt 2` print the instructions for two readers (models). Each one reads half of the note and each page that its items cite, and reports each statement that the pages do not support. `claims --record` stores the two replies. The gate then shows each open finding as a WARN with the words of the page.

When no reader tested a note, the gate prints the WARN `no-second-reader` and the footer of the note says so. The warning does not stop the note, because the script tests still apply to it.

Each finding goes to the editor. The editor reads the page first, and then does one of these actions:

- Correct the sentence.
- Add a link to the page that states the claim.
- Dismiss the finding with the words of the page (`claims --dismiss N --why "..."`).

Measured on 2026-12-11:

- The test note had 10 known errors: 4 from the first run and 6 planted. Two readers on the middle model found 10 of 10 in 84 seconds, for approximately $1.00. One reader on the small model found 8 of 10 for $0.07.
- A reader with the largest model reported 6 findings on the first note. Four were correct and two were incorrect. Thus a finding needs the editor.
- On the corrected note the two readers tested 133 claims and found one more unsupported phrase. Three earlier reader runs on the same text did not report it. Thus the readers decrease the number of errors, and they do not find all of them.

## Schedule and delivery

| launchd job | Function |
| --- | --- |
| `com.mist.routine.news-briefing` | Runs the routine at 07:30, before the morning briefing at 08:00. The slots at 08:40, 10:10, 12:10 and 15:10 are for a run that did not finish. |
| `com.exobrain.news-tick` | Each 15 minutes: `bin/news-tick`. |

The routine job starts `run-routine-catchup.sh` from the MIST Console repository. That script stamps the day only when the postcheck of the run (`news-gate ensure`) finds a note with a gate stamp. A run that stops thus gets a subsequent slot, and a slot after a good run exits immediately. A note of today from before 04:00 holds the news of the night before. `news-gate status` calls it `STALE`, and the routine writes the note again. The routine names only the Anthropic API as a host that must answer, so an outage of a Google connector does not stop the news.

The morning briefing reads the state with `news-gate status` and pastes the output of `news-gate summary` into the daily note. When the news note is not ready at that time, the briefing goes on without it. `news-gate deliver` then appends the block to the end of the daily note and sends one banner. After 16:00 on a day with no verified note, one banner says so.

To install the two jobs, copy the plists from `news/launchd/` to `~/Library/LaunchAgents/` and start each one with `launchctl bootstrap gui/$(id -u) <plist>`.

## The shared edition

The note has one reader. Two of its sections, Top Stories and Kansas City, hold general news. `bin/news-share` gives those two sections to other readers.

`news_share.py` reads the two sections into data: each story with its framing rows, its market line, its labeled lines and its sources, and each local item. It reads no other section.

A line stays out of the edition in these conditions:

- It has the mark `**For you:**`.
- It uses the second person, and the words are not in a quotation or in the text of a link.
- It has a link to a vault note.
- It is in an Obsidian callout (for example `> [!alex]`).
- It has a private term of the share config.

When the title of a story is such a line, the full story stays out. `render` prints each line that stays out, with its line number and the cause. The edition as data (`render --json`) does not contain those lines. The gate gives a `shared-personal` warning for each such line that has no `**For you:**` mark and is not in a callout. Then the editor can write the line again for all readers.

`news_page.py` makes the pages from the data: the page of one day, the page that names all days, and an Atom feed. A page has no look of its own, and a style sheet gives it one. `DESIGN.md` records the look, and `page/` holds the style sheet, the fonts and the mark of the site. The module escapes each piece of note text, and a link must be `http` or `https`.

## The public page

`news-share publish` puts the edition on a public site. The tick runs this command each 15 minutes. With `"publish": false` in the settings, which is the default, the command does nothing.

The command sends out an edition only when all these conditions are true:

- The note has a gate stamp that says `pass`.
- The routine holds no lock.
- The hash of the two shared sections is the hash in the gate report of that day. `news-gate check --fix` records that hash. Thus a change to those sections after the gate run does not go out until the gate runs again.
- No file of the output has a private term of the settings.

The sequence of one run:

1. The command gets the newest commit of the site repository into its own clone (`site/` in the state folder).
2. It writes all pages again from the data of each edition that is out (`data/DAY.json`), and it adds the edition of the day.
3. It makes a commit and pushes it, if a file changed.
4. It reads the public address until that address gives the new page.
5. It sends one message with the link to the Discord channel of the settings. One day gets one message.

The site folder holds `index.html` (the newest day), one folder for each day, `archive/`, `feed.xml`, `data/`, `news.css` and `fonts/`.

The command works only in its own clone. That clone has the marker file `.git/news-publisher`. The command does not reset a folder that has no marker, and it does not write to one.

One run works at a time. A lock file in the state folder (`share.lock`) lets one run work. A second `publish` stops with `publish: wait`, and `unpublish` waits for the lock. Thus the tick and a run by hand do not send two links.

With no network, a run changes nothing and a subsequent run does the work. A note of an earlier day that is not out goes out with the next run, without a link message. When a note passed its gate 180 minutes ago and its page is not out, one banner goes out. After 16:00, a note with a gate stamp that gives no edition (for example, a failed gate) also sends one banner. A day with no stamped note gets the banner of `news-gate deliver` at that time. Each day gets one banner at most.

`news-share unpublish --day DAY` removes one edition from the site, deletes its link message, and keeps that day off the site. `news-share site --out DIR` writes the same files to a local folder. There a person can examine a change of the style sheet before an edition goes out. `news-share publish --dry-run` builds the files in memory and shows the changes of a run.

### Settings

The settings are in `share-config.json` in the state folder, and `share-config.example.json` shows each key. That file holds the id of the Discord channel and the private terms (a name, a street address), so it is not in this repository. If the file is missing, copy the example into the state folder and set its values. `publish` and `discord.enabled` are `false` until a person sets them to `true`.

### The site repository

The site repository must have one commit on its branch before the first run. When `repo.folder` is empty, the root of the repository is the site folder: a GitHub Pages project site with the name `news` has the address `/news/`. When `repo.folder` names a folder, the pages go into that folder of a larger repository. Then the command adds only that folder to its commits.

For a new GitHub Pages site, do the first publication in this sequence:

1. Make the repository with one commit (`gh repo create OWNER/NAME --public --add-readme`).
2. Set `publish` to `true`. Then run `news-share publish --no-link`. The run pushes the edition, then stops with `publish: wait`, because the address gives no page.
3. Start GitHub Pages for the branch, in the settings of the repository or with the `pages` endpoint of the API.
4. Run `news-share publish` again. It stops with `publish: out` when the address gives the edition.

In this sequence, the first public build is the edition. If GitHub Pages starts before the first push, the README of step 1 is a public page until that push. Step 2 can send the banner, if the note passed its gate more than 180 minutes before.

## State and privacy

All state is in `~/Library/Application Support/exobrain/news/` (`NEWS_STATE_DIR` moves it): the headline banks, the market series, the gate reports, the findings of the readers, the use counts, the settings and the state of the public page, and the publisher's clone of the site repository. The use counts come from the browser history, which is personal data. They stay in that folder and do not go into this repository. `news-use report` prints counts and no URL.

A request to a site or an API carries a browser profile or the project's own User-Agent. It does not carry the name or the e-mail address of the user.

## The lean table

`outlets.json` holds one entry for each outlet: its names, domains, feeds, lane and lean. Each lean label is the rating on the outlet's AllSides page, read from the Internet Archive copy of that page. `lean_source` is the page and `lean_snapshot` is the date of the copy. An outlet with no AllSides page, or with the rating "Mixed", is "Not rated". When no script can read an Internet Archive copy of the page of an outlet, that outlet is also "Not rated". When AllSides rates the news and the opinion of an outlet on two pages, the label is the rating of the news page. One entry does not follow this rule, and its `lean_note` says so: Newsmax has the rating of its opinion page, because the Internet Archive has no copy of its news page.

To add an outlet, add an entry with its feed. To set or change a label, run `news/bin/news-lean read <slug>`. The slug is the last part of the address of the AllSides page. The command prints the rating, the outlet that the page names, and the three lines for the entry. Make sure that the page is the page of that outlet, because AllSides has pages for different publications with almost the same name. Do not set a label from memory.

`news/bin/news-lean check` tests each label against the page that it cites, and `check --newest` reads the newest copy of each page. A full check takes approximately 15 minutes. It changes no label: it prints each label that does not agree, and a person corrects the entry after a look at the page. A full check in which each label agrees writes its date to `meta.lean_checked`. When that date is 180 days old, the tick sends one banner.

## Tests

`tests/test_news_tools.py`, `tests/test_news_gate.py`, `tests/test_news_deliver.py` and `tests/test_news_lean.py` run against planted pages, a planted market API and a planted headline bank. `tests/test_news_share.py` tests the edition and the pages against a planted note. `tests/test_news_publish.py` publishes to a git repository in a temporary folder, with a planted web and a planted Discord sender. `NEWS_OFFLINE=1` stops each network call, and a temporary folder holds all state. Each error that a note from the routine had is one test. The runner scripts have their tests in the MIST Console repository.

## Limits

- The gate tests that a figure or a name is on a cited page. It does not test that the sentence around it is correct. The second readers do that test, and they do not find all errors.
- A page behind a bot wall cannot be read, so the claims that cite it are not tested. The footer of the note gives the number of such links.
- A live page changes after the gate reads it.
- The story groups come from word overlap. Two headlines for one story in different words can be in two groups. Thus the gate also examines the bank for such headlines when it tests a coverage claim.
- A lean label is the AllSides rating of the whole outlet, so one article can lean a different way.
- `news-lean` compares names. It cannot tell two publications with the same name apart, so a new label needs a look at the page.
- Metaculus and Kalshi figures are not in the note, because no script can read them without an account.
- A full run takes approximately 10 minutes and costs approximately $3.50.
- The public page shows the text that the gate tested. The filter for personal lines reads marks, pronouns, links and the private terms. It cannot tell that a sentence in the third person is about the reader of the note, so the skill tells the writer to write the two shared sections for all readers.
