# calnotes

Each Google Calendar event gets a note in the Obsidian vault, and the links go in both directions:

- The event description ends with a `📓 Obsidian note` link to the note. Google Calendar makes only http(s) links clickable, so the link goes to [obsidian-open](https://github.com/BaesTheorem/obsidian-open), a static page that sends the browser on to `obsidian://open`. The note path is in the `#` fragment, so GitHub does not see it.
- The note (`Calendar/<year>/<Title> (<date>).md`) has the daily note in its `daily` property and in a `**Day**:` line.
- The daily note gets a line in its `### Calendar` section that links to the event note.
- When a processed Plaud recording overlaps an event, the event note gets a `#### 📼 Recording` block that embeds the recording's `### 📼 Transcript:` section from the daily note. Edits to the summary in the daily note show in the event note, because it is an embed and not a copy.

## How it runs

`com.exobrain.calnotes` (launchd, every 15 minutes and at login) runs `run-watch.sh`, which runs `calnotes.py`. Each run reads the primary calendar from yesterday to 30 days ahead and compares it with the vault. There is no sync state: a missed run catches up on the next run, and a second run changes nothing. Offline runs log one line and exit 0. Other failures send one banner and one Discord DM per day.

Run it by hand with `bin/calnotes` or `bin/calnotes --dry-run`.

## Rules

- Skipped: routine blocks (Sleep, Walk, Wind down, Bootup routine, Extra sleep cycle, Exercise), birthdays, focus time, working location, declined invites, Guild meetings, and events that are cancelled before the first run.
- An event that starts before 2:00 AM belongs to the previous day (the vault rule for late nights).
- A recurring event gets one note per instance.
- The filename keeps the first date. After a move, the frontmatter, the `**Day**:` line, and the daily-note line follow the new date, and wikilinks to the note do not break.
- A cancelled or deleted event gets `status: "cancelled"` and a struck line. The note stays, because it can hold your text.
- The script changes only its own frontmatter keys, the `**Day**:` line, its link in the description, and daily-note lines that link into `Calendar/`. Your text and `> [!alex]` callouts stay.
- Daily notes come from Templater. If the daily note for a date does not exist yet, a later run adds the line.
- Recordings: the start time comes from the renamed file (`YYYY-MM-DD_HHmm_...`) in `processing-log.json`, and the length from the last time stamp in the transcript (cached in `data/recording-durations.json`). The event with the most overlap wins, with 10 minutes of slack at each end. If two events overlap the same amount, the shorter one wins. The daily-note section is found by the Plaud title or the filename in its first lines. The pass looks back 45 days, and it runs when the Calendar API is offline. The log line counts `rec_pending`: recordings that match an event but have no daily summary yet.
- Google drops description changes on events that Gmail made (`fromGmail`, for example ticket e-mails). Those events get the note and the daily line, but no link in the calendar.

Tests: `pytest tests/test_calnotes.py`.
