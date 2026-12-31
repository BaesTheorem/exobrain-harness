# job-search/state/ (gitignored)

Runtime state for the scripted discovery lanes. Nothing here is tracked because
the contents reveal where Alex is applying (employer watchlist + posting
snapshots), which is personal data under the repo privacy rules.

To rebuild after a fresh clone: nothing to do. `ats-watchlist.py` regenerates
`ats-snapshot.json` on its first run (that run is a baseline: counts only, the
new-posting diff starts on the second run). `watchlist-extra.json` is optional,
hand-maintained: `{"<ats>:<board>": {"why": "reason"}}` pins boards that have no
listing note yet (e.g. a warm-connection employer we have not audited).

`workday.py` keeps two files here: `workday-snapshot.json` (posting diff, rebuilds
itself on the next run -- that run is a baseline) and `workday-boards.json`, the
hand-pinned board list. The board list is NOT self-rebuilding: tenants already in
the tracker are auto-discovered from `type: job-listing` notes on every run, but a
board pinned with specific filters is only in this file. Re-pin after a fresh clone
with `python3 workday.py --add "<board URL with its filters>" --why "reason"`, then
read back the resolved facet labels it prints to confirm the filters mean what the
URL implied. Schema, one entry per board keyed `"<tenant>/<site>"`:

```json
{"<tenant>/<site>": {"host": "<tenant>.wd1.myworkdayjobs.com", "tenant": "<tenant>",
  "site": "<site>", "facets": {"<facetName>": ["<opaque id>"]}, "search": "",
  "why": "reason", "added": "YYYY-MM-DD", "warm": false}}
```

`ats-blocklist.json` (optional, hand-maintained) holds Greenhouse/Lever/Ashby boards
`ats-watchlist.py` must skip, usually because the employer retired the board and it
404s on every poll. Aggregator boards are blocked in code; this file is only for
employer boards, which is why it is not tracked. Schema:
`{"<ats>:<board>": {"why": "reason"}}`. Missing file = aggregators only.

The two `*.example.json` files here are tracked, with fake entries, to show the
shapes. Copy one without the `.example` infix to start a real list.

`employer-blocklist.json` (optional, hand-maintained) holds the employers that every lane must
drop. `employer_block.py` reads it; a missing file blocks nothing. Not rebuildable.

`kcmo.py` keeps `kcmo-snapshot.json` here (City of KCMO posting ids with first and last
seen dates). It rebuilds itself; the run after a fresh clone is a baseline.

`lawfirm-boards.json` (hand-maintained) is the board list for `lawfirms.py`; schema in
`../lawfirm-boards.example.json`. Rebuild viRecruit entries with
`python3 lawfirms.py --discover <tenant> --firm "<Firm>"`. `lawfirms-seen.json` is its
seen-file and rebuilds itself (the first run shows everything).

`nearby.py` keeps the folder `nearby/` here. `geo/` holds the ZIP polygons, the class of
each ZIP for the circle, the geocoder cache and the city polygon cache. Each time the lane
operates, it writes a folder with the date as its name. That folder has the source files
(`indeed*.jsonl`, `far.jsonl`, `craigslist.jsonl`, `ats.jsonl`, `boards.jsonl`, `cells/`)
and the report files. `python3 nearby.py all --miles <N>` makes all of it again in
approximately 20 minutes. If the home point changes, first remove
`nearby/geo/zip-classes.json` and `nearby/geo/place-reach.json`. The two files hold
distances from the point before the change. The lane cannot make two tables, so a person
keeps them. `nearby/sites.json` has the known sites of an employer when its postings name
only a city, and other names for an employer. `nearby/boards.json` has the Workday boards
of employers that the other sources do not have, with the address of each location name.
Their shapes are in `../nearby-sites.example.json` and `../nearby-boards.example.json`.
Without the two tables the lane operates, and more rows go to the maybe file.

`workday_wide.py` keeps three files here. `workday-wide.json` holds the copy of the public board
list, the last read date and the in-lane req ids of each board, the queue of rows for the daily
scan, and the hold after challenge pages. It rebuilds itself: after a fresh clone the rotation
starts at the first board, and the first cycle takes 14 days. `workday-wide.lock` stops a second
poll at the same time. `recall.jsonl` has one line per in-lane posting that was older than 7 days
when the lane first saw it, with `tracked` true or false. `runlog.py yield` reads it. It is a
measurement record, and it is not rebuildable.
