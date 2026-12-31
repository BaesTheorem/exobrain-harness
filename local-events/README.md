# Local Events

Discovers upcoming Kansas City events the user would enjoy. Searches Meetup, venue calendars, library listings, Instagram and Reddit, and has a separate lane for land use and tax events.

## Gitignored Files

### `local-events-log.json`
Log of previously surfaced events with status tracking (active, attended, skipped). Gitignored because it reveals personal interests, attendance patterns, and location details.

**To initialize**: Create an empty file:
```json
[]
```

The `/local-events` skill populates entries. Each entry includes:
- Event name, date, venue, link, category
- Status (active/attended/skipped), personal notes, how it was surfaced

### `local-events-prefs.json`
User preference profile including favorite artists, interest categories (high/medium/low), venue preferences, accessibility constraints, and budget sensitivity. Gitignored because it contains detailed personal preferences and accessibility needs.

**To initialize**: Create a preferences file with your interests:
```json
{
  "favorite_artists": [],
  "interests": {
    "high": [],
    "medium": [],
    "low": []
  },
  "constraints": {},
  "preferred_venues": [],
  "feedback": []
}
```

The `/local-events` skill refines preferences over time based on feedback.

## Tracked Files

- `sync-to-vault.py` -- syncs surfaced events from the log into the Obsidian vault.
- `georgist-lane.json` -- the Georgist lane: topics, Meetup searches and the groups to read. It holds public groups only. Change `groups` for a different city or a different subject.
- `bin/georgist-events` -- reads that lane and writes JSON. The JSON holds the public meetings that `kc-civic/bin/georgist-watch` tracks, and the events of the group calendars. It also holds the text of each group page that has no calendar data. The script needs only the Python standard library.

## The Georgist lane

The lane finds events about land: land use, housing, transit, property tax and city incentives. The scan judges the candidates and writes at most `cap` of them under their own heading. In the log, such an event has `"lane": "georgist"`, and the view "Georgist" of the base shows it.

Each group has a `kind`, which tells the helper how to read it:

| kind | Source |
| --- | --- |
| `ical` | An iCalendar feed (WordPress: add `?ical=1` to the events page) |
| `squarespace` | An events page of a Squarespace site (the helper adds `?format=json`) |
| `jsonld` | A page with schema.org events. Only events whose text names a land topic stay |
| `page` | Any other page. `from` names the words where the list of events starts |

If a group does not answer, the helper puts it in `failed` and continues with the others.
