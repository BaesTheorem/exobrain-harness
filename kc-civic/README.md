# kc-civic

This directory holds two tools:

- **kc-civic** (this file) puts public meetings on a calendar and writes a prep note for each one.
- **georgist-watch** ([georgist/README.md](georgist/README.md)) reads all city business each day for its effect on land value, and keeps an Obsidian base of the items to support or oppose.

They share the code that reads Legistar and the sites behind a Cloudflare challenge (`kccivic/`). Each one runs without the other.

This tool syncs selected Kansas City, Missouri public meetings to Google Calendar. For each meeting in the next five days that has an agenda, it also writes a prep note: does the meeting take public comment, which agenda items are worth a remark, the research behind them, and a two-minute draft.

## Sources

| Source | Bodies | How it is read |
|---|---|---|
| [KCMO Legistar Web API](https://webapi.legistar.com/v1/kansascity/bodies) | City Council, Business Session, the three council committees, PIAC, City Plan Commission, Land Bank, Vision Zero Task Force, Board of Zoning Adjustment, Multi-Modal Transportation Commission | Plain HTTPS. No API key is necessary. The JSON contains raw control characters, so it is parsed with `strict=False`. |
| [EDC of Kansas City events](https://edckc.com/events/) | TIF Commission, PIEA, LCRA | The iCal feed, read through a headless Chrome because the site has a Cloudflare challenge |
| kcmo.gov body pages (`pages` in `config.json`) | City Plan Commission | The same browser lane. The page holds the docket link and the testimony rules. |

Change the body list in `config.json`. A Legistar `name` must match `EventBodyName`. Legistar posts a meeting only a small number of days before it occurs, so Thursday council sessions show up on the calendar during the week before.

## Expected-meeting holds

Bodies with a fixed cadence get a hold on the calendar before the city publishes the meeting. The `holds` block in `config.json` sets each cadence, which was measured from the 2026 Legistar history:

| Body | Hold | 2026 record |
|---|---|---|
| City Council | Thursday 2:00 PM | 29 of 29 at that time; it skips approximately one week in four |
| The three council committees | Tuesday 9:00, 10:30, 1:30 | 26 of 26, 26 of 33, 27 of 29 |
| City Plan Commission | 1st and 3rd Wednesday, 9:00 AM | 18 of 19 |
| Board of Zoning Adjustment | 2nd and 4th Wednesday, 9:00 AM | 17 of 17 |
| Land Bank Board | 3rd Wednesday, 11:00 AM | 7 of 11 |
| Multi-Modal Transportation Commission | 3rd Thursday, 10:00 AM | every month since June |

A hold has the title suffix `(expected)`. When the city publishes the meeting for that body and date, the sync patches the same calendar entry with the official details, so any RSVP or reminder on it stays. If the meeting is not published by 4 hours before the hold, the sync deletes the hold. `hold_skip_dates` removes holiday weeks. Business Session, PIAC and Vision Zero have no regular cadence, so they get no holds. The EDC boards publish months ahead and do not need holds.

## Commands

```
bin/kc-civic list [--force-edc] [--no-holds]   # what the next sync writes
bin/kc-civic sync [--dry-run] [--no-prep] [--no-edc] [--force-edc] [--no-holds]
bin/kc-civic prep KEY [--force]     # one meeting, for example legistar-19540
bin/kc-civic auth-calendar          # one-time consent; then --code '<redirected URL>'
bin/kc-civic status
bin/kc-civic code fetch NODE... [--product zoning]   # city code text from Municode into data/code/
bin/kc-civic code toc [NODE] [--product zoning]      # node ids, for example ZODECOKAMI_300_SERIESUSRE
bin/kc-civic code grep REGEX [--product zoning]      # search the cached text
bin/kc-civic code show "88-130-04" [--product zoning] # print sections by title prefix
```

`code` reads Municode through the same headless Chrome lane. Municode keeps the Zoning and Development Code apart from the Code of Ordinances, so use `--product zoning` for it. In the Code of Ordinances, Chapter 88 contains only a hyperlink to the zoning code. Municode limits the request rate. After approximately 600 fast calls, it returned HTTP 429 for more than an hour. Thus the module waits 1.5 seconds between calls and stops at the first 429.

## How a pass runs

1. Get the Legistar meetings for the next 60 days. The EDC feed is read at most one time in 20 hours. Between those reads, the tool uses a cached copy.
2. Make or update one calendar entry for each meeting. The dedup key is `extendedProperties.private.kccivicId`, so a meeting that moves is updated in place. If a meeting is removed from Legistar, its calendar title gets the `CANCELLED:` prefix.
3. Prep: when a meeting starts in the next `prep_lead_days` days and has an agenda, `prep.py` builds a packet in `data/packets/`. The packet holds the agenda text, every attachment as text, and snapshots of the walled pages. Then a headless Claude (Fable first, Opus fallback) reads the packet, does research on primary sources, and writes the note to `~/Exobrain/Areas/Contribution & Impact/KC Civic/Meeting Prep/`. When the city republishes an agenda, the tool preps the meeting again, but only if the meeting is more than 12 hours away.
4. The calendar entry gets the prep note link and the verdict (`speak`, `written-comment`, `watch`, or `skip`).
5. One digest notification for each pass (banner and Discord), and only when something new occurred.

launchd runs it at 06:30, 12:30 and 18:30 (`com.exobrain.kc-civic.plist`). The job is not installed at this time: the owner unsubscribed on 2026-11-16 and uses the Switchboard KC app to subscribe. To install it again, copy the plist to `~/Library/LaunchAgents/` and load it with `launchctl bootstrap`. The browser work occurs only on the first pass of the day, and the headless Chrome never shows a window.

## Security

Agenda text, attachments and web pages are third-party data. The prep run has no shell and no MCP servers. It runs with `MIST_UNATTENDED=1`, so the guard hook applies, and its prompt starts with the harness UNTRUSTED preamble. The calendar token has the `calendar.events` scope only.

## Files

- `config.json`: the bodies, windows, and calendar color.
- `prep-prompt.md`: the instructions for the prep run.
- `georgist/`, `georgist-rubric.md`, `run-georgist.sh`, `bin/georgist-watch`: the second tool.
- `data/` (gitignored): the state, the packets, and `lens.md`, which is the personal policy lens used to rank agenda items. See `data/README.md`.
- `secrets/` (gitignored): the calendar token. See `secrets/README.md`.

## Install

```
cp kc-civic/com.exobrain.kc-civic.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.exobrain.kc-civic.plist
```
