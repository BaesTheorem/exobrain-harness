---
name: luma
description: Manage Luma (luma.com) events for the Kansas City EA calendar through the cookie-auth write lane -- create, clone, update, cancel events and read guest lists on the free plan via bin/luma. Use when the user mentions Luma or lu.ma, wants to create/reschedule/cancel an EA event (coffee, coworking, book club), change venues or times on the events calendar, check RSVPs or guests, automate anything on luma.com, or keep the event mirrors on Meetup, LessWrong, the EA Forum and the Facebook Page in step with Luma (eventsync: 'sync my events', 'post this event everywhere', 'is the Meetup listing right').
---

# Luma -- Event Management Reference

Canonical reference for working with Luma. Everything here was verified live against the real API; the executable half is `bin/luma` in this repo.

## The Lane

Luma's official developer API is paywalled (Luma Plus), but the web app itself talks to `api.luma.com` authenticated by nothing more than the browser session cookie. `bin/luma` drives those same endpoints, so full write access works on the free plan.

- **Calendars**: Kansas City Effective Altruism, `cal-fBh86BiGcw6yiHW`, is the CLI's default and the only id named in source. Alex has other calendars (a personal one among them); their ids live in the harness `.env` as `LUMA_CALENDARS=name=cal-xxx,other=cal-yyy` because a bare `cal-` id lets anyone read that calendar's whole event list unauthenticated, and this repo is public. `bin/luma calendars` prints the known names. **Do not assume an event is on the KC EA calendar** -- if a named event isn't there, ask which calendar rather than editing a similarly-named one.
- **Selecting a calendar**: `--calendar` takes a name (`personal`), a `cal-` api id, or any luma.com calendar URL, and works either before or after the subcommand.
- **Auth**: `LUMA_AUTH_SESSION_KEY` in the harness `.env` (gitignored). It is the user's `luma.auth-session-key` browser cookie and grants the whole account -- treat like a password, never commit, never echo into committed files.

## The CLI

```bash
bin/luma whoami                 # cookie health check (run first when anything 401/403s)
bin/luma calendars               # known calendar names (builtins + .env)
bin/luma events [--past] [--limit N] [--calendar NAME|cal-id|URL]
bin/luma create --name X --start "YYYY-MM-DD HH:MM" [--duration 2h] [--desc TEXT] \
    [--venue "Name, Address" | --venue-from EVT] [--venue-note TEXT] \
    [--visibility public|private] [--capacity N] [--cover URL]
bin/luma clone EVT --start "YYYY-MM-DD HH:MM" [--name X] [--visibility V]
bin/luma clone EVT --start "YYYY-MM-DD HH:MM" --weekly-until YYYY-MM-DD [--dry-run] [--pause S]
bin/luma update EVT [--name] [--start] [--duration] [--desc] [--capacity] [--visibility] \
    [--venue "Name, Address" | --venue-from EVT] [--venue-note TEXT]
bin/luma venue "Name, Address"   # preview how a venue query resolves, no write
bin/luma cancel EVT [--refund]
bin/luma guests EVT
```

Every subcommand accepts `--calendar`; without it they act on KC EA. Times are entered in America/Chicago local ("2026-09-20 11:00"); the CLI converts to the UTC wire format. `EVT` accepts an `evt-` api id, a full luma.com URL, or a bare event slug.

`clone` is the workhorse for recurring-style events: it copies name, venue, duration, cover, timezone, and the rich description from the source event. With `--weekly-until` it makes one clone a week through that date at the same local time (it steps in wall-clock days, so a clock change does not move the hour), and it skips each date that the calendar already has under that name. So a batch that stopped can be run again as it is. Run it with `--dry-run` first.

**Rate limit on creates.** Luma answered `429 api/rate-limit` after approximately 59 creates in 4 minutes (2026-11-29), and creates worked again within the hour. A year of one weekly series is 52 creates, so do one series, wait, then do the next. Do not wrap the batch in `mist-progress` with a redirect: the log comes back empty.

**Venues.** `--venue` takes free text ("Crows Coffee, 304 E 51st St, Kansas City, MO 64112") or a raw Google `ChIJ...` place id and resolves it into the block the validator wants. `--venue-from` still copies a block off an existing event. On `update`, a venue move **keeps the event's existing venue note** ("We will have a table sign") unless `--venue-note` replaces it. Always run `bin/luma venue "<query>"` first and check the returned address and coordinates: Google's first match for a chain with several locations is not always the one you meant.

## Operational Rules

1. **Never trigger guest email without explicit per-send approval.** Blast/invite endpoints are deliberately not implemented in the CLI. If they are ever added, each send requires the user's explicit go-ahead for that specific send.
2. **Check guest counts before bulk edits.** Venue/time changes on events that have RSVPs may email those guests. `guests` returning 0 across the board means zero notification risk; otherwise surface it to the user before proceeding.
3. **Test-then-batch.** Any field or endpoint not previously verified gets one test write first (on a private test event, or a single instance of the batch), independently verified, before touching the rest.
4. **Verify writes through the public read side**, not the write response: re-pull `calendar/get-items` (unauthenticated) or the event page and diff the field you wrote. Same-instrument verification proves nothing.
5. **Bulk edits touch future events only.** Past events are records; leave them.
6. **Test events are `--visibility private` and cancelled immediately after.** Creation alone does not email calendar subscribers, and private events never render on the public calendar.
7. **Every change goes to the mirrors through eventsync.** Luma is where these events are written. Meetup, LessWrong, the EA Forum and the Facebook Page are mirrors. After *any* create, reschedule, venue move, or cancellation on the Luma side, run `eventsync/bin/eventsync apply` and read what it reports, or leave it to the launchd job (three runs a day). See below.

## Mirrors (eventsync)

`eventsync/` copies the KC EA calendar to the Meetup group `kc_rat_ea`, the LessWrong group
page, the EA Forum group page and the Facebook Page, and keeps the copies right. Its README
and the `INVARIANTS` block of each module are the reference.

```bash
eventsync/bin/eventsync plan      # the difference, no write
eventsync/bin/eventsync apply     # do it now (the schedule obeys "mode" in eventsync/config.json)
eventsync/bin/eventsync status    # each event, each mirror, each lane
```

Current rules (Alex, 2026-11-29):

- **All public events go to each platform, and publish, change and cancel are automatic.**
  No go-ahead for a publish. The tool's guards are correctness checks only.
- **Every mirror opens with `Also on Luma: https://luma.com/<slug>`.** eventsync writes that
  line, and it is how eventsync finds a mirror again. Keep it on anything made by hand.
- **Time and venue: Luma wins. Title and text: a hand edit on the mirror stays.**
- **A text edit on Luma can take up to 20 hours to reach the mirrors.** eventsync caches each
  event's description for 20 hours (`DOC_TTL`, `eventsync/data/docs.json`), and `plan` then
  says "nothing to do". After `bin/luma update --desc`, remove that event's key from
  `docs.json`, then run `eventsync apply`.
- **A Luma cancellation removes the Meetup mirror and marks the forum mirrors `[Cancelled]`.**
  The digest gives the RSVP count of each. The evidence is Luma's own `event-deleted` answer.
  An event that is only absent from the feed is reported and left alone: after Alex confirms,
  `eventsync cancel EVT --apply`.
- **Venues are a checked list, `eventsync/venues.json`, keyed by Google place id.** An event at
  a venue that is not there is held and reported. Add a venue only after its address is
  confirmed. A private address never goes in (the repo is public): put that event's slug in
  `skip_slugs` in `eventsync/config.json`.
- **Meetup mirrors are announced to the group automatically** (Alex, 2026-12-01): one time,
  when the event is 14 days out or less, one announcement per run at most 15 minutes apart
  (`announce_days` and `announce_gap_minutes` in `eventsync/config.json`). A refusal is kept
  on the ledger link as `announce_refused`, reported one time, and not retried.
- **Each Meetup mirror RSVPs Alex as going** (Alex, 2026-12-13), one time for each mirror
  (`"attend": true` in `eventsync/config.json`, kept as `attending` on the ledger link).
  Meetup stops RSVPs after approximately 30 in a short time ("You've RSVP'd to a lot of events
  recently"). The rest then wait for the next run.
- **Luma blasts are still per-send.** They are not built, and each send needs Alex's go-ahead.
- **The Facebook Page lane has its own pace** (one new event a day, any network with the VPN
  off, stop on any checkpoint). Any other use of Alex's Facebook session still needs his say-so
  each time.
- **eventsync edits and cancels the Facebook mirrors** (Alex, 2026-12-07): one edit or cancel
  a day, through the host's controls on the event page. A series mirror goes when Luma answers
  `event-deleted` for every date ahead. A label it does not know ends the step as a step for a
  person, with the controls recorded. `eventsync fb cancel|edit EVENT` without `--submit` is
  the look before a first real write.

### Corrections (superseded rules, kept as data)

- 2026-12-07: "The Facebook lane runs only on the home network or the iPhone hotspot" is
  superseded. Alex: the account flag did not come from the network. The VPN-off rule stays.

- 2026-12-07: "On Facebook a change or a cancel is reported as a step for a person", and "a
  series with no date left on Luma is left alone: cancel it by hand", are superseded. Alex
  asked eventsync to edit and cancel the Facebook events itself.

- 2026-12-01: "Group-wide mail is still per-send: Meetup's `announceEvent` is not built"
  (2026-11-29) is superseded for the Meetup mirrors. Alex asked for automatic announcements
  of events within about two weeks.
- 2026-11-29: `bin/luma-to-meetup` is removed. It could only create, so a reschedule, a venue
  move and a cancellation did not reach Meetup, and its match on title and start minute broke
  when an event moved. eventsync replaces it.
- 2026-11-29: "Publishing needs Alex's explicit go-ahead, drafting does not" (2026-09-08) is
  superseded. Alex chose automatic publish for every platform when eventsync was planned.
- 2026-11-29: "When the orphan is one you just cancelled on Luma, delete it without asking:
  `meetup delete-event <id> --yes`" (Alex, 2026-09-24: "Always") is now what eventsync does.
  The part that stays: an orphan that nobody cancelled is drift, so report it and do not act.

## API Map (for extending beyond the CLI)

Host is **`api.luma.com`**. The legacy `api.lu.ma` host still serves some reads but rejects `event/create` with an error indistinguishable from a payload mistake -- never use it for writes.

| Call | Notes |
|---|---|
| `GET /user` | Auth check; returns the logged-in user |
| `GET /calendar/get-items?calendar_api_id=&period=future\|past&pagination_limit=` | **No auth needed** on public calendars; full event objects incl. venue blocks. Paged: `has_more` and `next_cursor`, passed back as `pagination_cursor=` |
| (none found) | There is no endpoint that lists *your* calendars. `calendar/list`, `user/get-calendars`, `calendar/list-user-calendars`, `home/get-calendars` all 404. Calendar ids have to be supplied by hand, hence `LUMA_CALENDARS`. |
| `GET /calendar/get?api_id=` | Calendar metadata; no auth needed |
| `GET /ics/get?entity=calendar&id=` | iCal feed; no auth needed |
| `GET /event/get?event_api_id=` | One event by id, **no auth needed**: the same data as the event page, with `description_mirror`. A cancelled event answers **HTTP 400 `{"code":"event-deleted"}`**, an id that never existed answers 404 (checked 2026-11-29 on a private test event). This is the cancel evidence eventsync uses |
| `GET /url?url=<slug>` | The same data by slug, as `{kind: "event", data}`; no auth needed. 404 after a cancel |
| `POST /event/create` | Whole event in one request; see payload rules below |
| `POST /event/admin/update` | `event_api_id` + only the fields to change; accepts `geo_address_json` + `coordinate` for venue moves |
| `POST /event/admin/cancel-event` | Requires `should_refund` (bool) or it 400s |
| `POST /maps/resolve-place-id` | Body `{"place_id": "ChIJ..."}`. Expands a Google place id into the exact `address_info` + `coordinate` block events store. **POST only** (GET 405s). This is what `--venue` calls |
| `GET /event/admin/get-guests?event_api_id=` | Host-side guest list (`entries[]`, `has_more`); the public `get-guest-list` 403s when the event hides its guest list |
| Event page `luma.com/<slug>` | `__NEXT_DATA__` JSON embeds the full event incl. `guest_count` and `description_mirror`; fetch with the cookie for private events |

**Gotchas (each one cost real debugging):**

- **The validator is silent.** Every create/update rejection is the same bare `400 {"message":"Invalid request."}` with no field detail. For `create`, always send the full known-good template in `bin/luma` and vary values only. When probing, a 404 means wrong path; a bare 400 means the path exists and the payload is wrong.
- **Descriptions are ProseMirror.** Rich text lives in `description_mirror` (TipTap/ProseMirror doc JSON). The plain `description` field is write-nothing/read-null.
- **`start_at` is always UTC** (`...T16:00:00.000Z`); the event's display timezone is the separate `timezone` field.
- **Venues need a fully resolved Google Places block** in `geo_address_json` (place_id, full_address, city/region/country fields, `place_coordinate`) plus a top-level `coordinate`. Plain address strings are rejected. Use `--venue` (which resolves one) or lift a block from an existing event. The venue note ("we'll have a table sign") is the `description` key **inside** `geo_address_json`.
- **Getting a Google place id without a Google key.** Luma's web venue picker uses the Places JS SDK behind a referrer-restricted browser key, so there is nothing to borrow, and there is no Luma endpoint that searches places by text (only `resolve-place-id`, which needs the id you don't have yet). Google Maps' own **embed** serves the id in plain HTML: `https://maps.google.com/maps?output=embed&q=<address>`, then grep `ChIJ[A-Za-z0-9_-]+`. The main Maps page is JS-rendered and has nothing to grep. `google_place_id()` in `bin/luma` does this.
- **Cross-check the geocode.** Nominatim (`nominatim.openstreetmap.org/search?format=jsonv2`) is a free second opinion on the coordinates before a bulk venue move. Its business search is weak, so query the bare street address.
- **Cloudflare blocks non-browser user agents** (error 1010 on python-urllib's default). Send a browser UA on every request. A named client passes: `exobrain-harness/1.0 (+repo URL)` got 200 on the API and on an event page (2026-11-29).
- **Two fields gave `create` the bare 400 when no venue and no cover were passed** (found and fixed 2026-11-29, each with its own test): `location_type: "tbd"` is refused, and Luma's own form sends `"offline"` with a null venue block. `cover_url: null` is refused too. The web form puts in a gallery image, and `bin/luma create` now borrows the cover of the calendar's newest event unless `--cover URL` is given. The form's default values are in the client code of luma.com/create (`initialValues`), which is where to look when the template drifts again.
- **Cookie lifecycle**: the session key dies when the user logs out of that browser session. `401`, or `403` mentioning code 1010, means re-copy it: DevTools > Application > Cookies > luma.com > `luma.auth-session-key`, paste into `.env`.

## If Official Access Is Ever Wanted

The sanctioned API needs a Luma Plus subscription: per-calendar keys created in calendar settings, sent as `x-luma-api-key` to `public-api.luma.com` (docs at docs.luma.com, OpenAPI spec at `public-api.luma.com/openapi.json`). Same data model, so the CLI's payload knowledge transfers.
