# meetup

Unofficial command-line client for **meetup.com**. Search events by keyword, browse what is
on near a place, read an event or a group in full, and, with a login cookie, list your
RSVPs and groups or RSVP from the terminal.

Meetup's documented API (`api.meetup.com/gql-ext`) is OAuth-only, and the OAuth consumer
keys behind it come with paid plans. The website itself talks to a second GraphQL endpoint,
`https://www.meetup.com/gql2`, that answers anonymous requests for search, events, groups,
and locations, and reads the browser's session cookie for anything personal. This CLI speaks
to that endpoint. Nothing here is official; Meetup can change it at any time. Introspection
is enabled on it, which is where the field names came from.

## Install / invoke

`bin/meetup` is a stdlib-only Python 3.11+ script: no venv, no dependencies. It registers
itself with the tools registry through the `bin/` scan.

```sh
"meetup/bin/meetup" -h
"meetup/bin/meetup" search -h      # flags for one command
```

## Quick tour

```sh
meetup search "board games" --days 14                  # keyword search near home, next two weeks
meetup search AI --near "Lawrence, KS" --radius 10 --type physical
meetup events --days 3 --free                          # what is on, no keyword needed
meetup event 316119292                                 # full details; an event URL works too
meetup event 316119292 --similar 5                     # plus five similar events
meetup group pythonkc                                  # profile, ratings, next events, last event
meetup group-events pythonkc --past --limit 10
meetup groups "effective altruism"                     # group search near home
meetup locations "Overland Park"                       # what --near resolves to
meetup home                                            # default location and timezone

meetup auth import                                     # pull the login cookie out of Chrome (see below)
meetup whoami
meetup my-events                                       # what you RSVP'd to (--past for what you went to)
meetup my-calendar                                     # everything upcoming in your groups
meetup my-groups                                       # active memberships (--all for dead/blocked too)
meetup payments --invoices                             # paid invoices, with billing periods
meetup rsvp 316119292 yes                              # asks first; --yes to skip; --guests N
meetup save 316119292                                  # bookmark; --unsave to undo
meetup raw '{ locationSearch(query: "Lawrence, KS") { name lat lon } }'
```

Everything above the `auth` line works **without an account**. Add `--json` to any command to
get the CLI's normalized records instead of text; `raw` prints the server's `data` verbatim.

## Location and time

- **Home** is Kansas City, MO (`39.0999,-94.5999`, `America/Chicago`). Override with
  `MEETUP_HOME='lat,lon,label'` and `MEETUP_TZ` in the environment or the harness `.env`.
- `--near PLACE` runs Meetup's own location search and takes the first hit; `meetup locations`
  shows what it would pick. `--lat`/`--lon` skip the lookup.
- `--radius` is in **miles**. Online events carry no location and pass every radius; add
  `--type physical` when distance matters.
- `--days N` means from now through the end of the Nth day. `--from`/`--to` accept
  `YYYY-MM-DD`, `'YYYY-MM-DD HH:MM'`, `today`, `tomorrow`, or `+Nd`; a bare date in `--to`
  means the end of that day. Times are interpreted in the home timezone. `events` defaults
  to the next 7 days; `search` defaults to everything upcoming.
- Event times print in the event's own local time, as Meetup returns them.

## Search versus browse

`search` is Meetup's keyword search. Its relevance ranking is fuzzy and semantic, so the top
results for "AI" are AI talks but the tail is anything loosely related; with `--sort date`
that tail is interleaved with the good matches. Use relevance (the default) and take the top
few, or use `events` for the whole feed and filter yourself. `events` is the same
recommendation feed the site's "find events" page shows for a location, sorted by date.

## JSON records

Event records (`search`, `events`, `event`, `group-events`, `my-events`, `--similar`):

| Field | Meaning |
| --- | --- |
| `id`, `title`, `url` | Event id, title, page URL |
| `start`, `end`, `duration` | ISO-8601 in the event's local offset; `duration` is ISO-8601 (`PT2H`) |
| `type`, `online` | `physical`, `online`, or `hybrid`; `online` is true when there is no venue to go to |
| `venue` | `{name, address, city, state, postalCode, country, lat, lon}`, or `null` for online events |
| `group` | `{id, name, urlname, url}` |
| `going`, `waitlist`, `maxTickets` | Yes RSVPs, waitlist size (detail only), capacity (`null` = unlimited) |
| `fee`, `free` | `{amount, currency}` when Meetup collects a fee; `free` is true when it does not (external tickets are invisible here) |
| `status`, `rsvpState` | `ACTIVE`, `PAST`, `CANCELLED`...; `JOIN_OPEN`, `CLOSED`, `FULL`... |
| `isAttending`, `isSaved`, `myRsvp`, `myGuests` | Only meaningful with a cookie; `myRsvp` is the RSVP status on `my-events` rows |
| `description`, `howToFindUs`, `hosts`, `topics`, `series` | Detail commands only |

Group records add `members`, `rating`, `ratings`, `category`, `private`, `joinMode`,
`founded`, `organizer`, `topics`, `upcomingCount`, `pastCount`, and `lastEvent`.

## Login (the cookie lane)

Personal commands send your browser's `Cookie` header for meetup.com. Two ways to get it:

- `meetup auth import` reads it out of Chrome (`--browser safari|firefox|...` for others)
  through yt-dlp's cookie extractor, which already knows how to decrypt the store. Only the
  meetup.com lines are kept; the full jar is overwritten before its temp directory goes away.
  How you signed in (Google, email) makes no difference: the session cookie is the same
  either way.
- `meetup auth set` takes a pasted header: DevTools, Network tab, any request to
  `www.meetup.com/gql2`, copy the `cookie:` request header.

Either way it lands in `secrets/cookie.txt` (mode `0600`, gitignored), and `MEETUP_COOKIE` in
the environment or the harness `.env` overrides the file. Logging out of that browser session
kills it; `meetup auth status` tells you when it has died. Details in `secrets/README.md`.

A rejected cookie does not error on the wire: Meetup answers `self: null`. The CLI turns that
into exit status 3 with a message to refresh the cookie.

What the personal commands mean:

- `my-events` is what you RSVP'd to (yes or waitlist), soonest first. `--past` is what you
  went to, newest first.
- `my-calendar` is every upcoming event across the groups you belong to, RSVP'd or not. On
  the site this is the "your groups" calendar.
- `my-groups` lists active memberships plus any group you organize. `--all` adds the dead
  and blocked memberships Meetup still keeps on the account.
- `payments` is the billing history: every paid invoice, oldest first, with the amount in
  dollars. `--since YYYY-MM-DD` trims it and `--invoices` fetches each hosted invoice for
  the human invoice number, the period it covers, the product, and any discount. Only
  paid invoices appear, so a failed renewal leaves a gap in the order-number sequence.
  Beware the invoice's own `Order date`: Meetup leaves a stale one on some invoices (one
  2023 renewal reads `Oct 19, 2022`), so trust `date` (the charge) when the two disagree.

`rsvp` is the only command that changes anything on your account. It prints the event, asks
for confirmation, and refuses to run non-interactively without `--yes`.

**Status:** every read command was verified live against meetup.com on 2026-09-06, and the
cookie lane (`auth import` from Chrome, `whoami`, `my-events`, `my-calendar`, `my-groups`) on
2026-09-07. `payments --invoices` was verified live on 2026-09-07 against 27 invoices, whose
totals matched the API's charged amounts exactly. `save` is written from the schema and has not been run on a real event yet. `rsvp` was
verified live on 2026-12-13: Meetup refused it after 30 RSVPs in approximately 2 minutes
("You've RSVP'd to a lot of events recently. Please try again later.").

## Organizer writes

Creating events needs the cookie and organizer rights on the group. `create-event` makes a
**draft** unless you pass `--publish`, and publishing is a separate, prompted step.

```sh
meetup venues "Crows Coffee"                       # search Meetup's venue records
meetup create-venue --name "Pawn and Pint" --address "613 Walnut St" --city "Kansas City" --state MO
meetup create-event kc_rat_ea --title "Coworking" --start 2026-09-14T11:00 \
    --duration PT4H --venue 25566301 --desc-file coworking.txt
meetup publish 316471432                            # asks first; makes it member-visible
meetup announce 316471432                           # asks first; notifies the whole group
meetup edit-event 316471432 --start 2026-09-14T12:00 --duration PT3H   # only the named fields change
meetup delete-event 316471432                       # asks first
meetup --anon group-events kc_rat_ea --json         # what a logged-out visitor sees
```

- **Drafts are unannounced, not secret.** A draft never reaches the group page, the group's
  upcoming list, or a member notification. It is still readable by anyone who queries the
  group for `status: DRAFT` explicitly, which returns the id and title with `venue` nulled.
  Fine for mirroring listings that are already public elsewhere; not a place to park a
  private detail.
- **`--start` is local wall-clock**, `YYYY-MM-DDTHH:MM`, interpreted in the group's own
  timezone. `--duration` is an ISO-8601 duration (`PT2H`, `PT4H`).
- **Check the venue before you use its id.** `venues` ranks by fuzzy name rather than
  distance, so a chain returns the wrong branch first (`Minskys Pizza` lists Lenexa and
  Overland Park ahead of the KC one). Records are member-entered and go stale, too: Meetup's
  `Pawn and Pint` still carries a Southwest Blvd address the venue moved away from. When the
  stored address disagrees with the real one, `create-venue` a correct record instead.
- **`edit-event` sends only the fields you name** (`--title`, `--start`, `--duration`,
  `--venue`, `--desc`, `--how-to-find-us`), so a hand edit to any other field survives. On a
  published event, a new time or venue notifies the members who RSVP'd Yes or Maybe, the
  waitlist, hosts and commenters: push at once, email and inbox within 15 minutes
  ([Meetup help](https://help.meetup.com/hc/en-us/articles/40708711774221-What-notifications-Meetup-can-send)).
  Checked on a draft on 2026-11-29: the organizer drafts list showed the new title, start and
  duration, the logged-out read showed the new title and start, and the draft stayed a draft.
- **`--anon` goes before the command** and keeps the login cookie off every call that works
  without it (`MEETUP_ANON=1` does the same). Use it to check an organizer write through the
  public side. This group is private, so a logged-out read returns id, title, time and status,
  with `venue` null.
- **`announce` sends the group announcement** of a published event (`announceEvent`, input
  `{eventId}`). Publishing alone notifies nobody. Meetup's help page "Announcing your events"
  says the Announce button leaves the event page seven days before the event, and asks for at
  least fifteen minutes between two announcements. No Event field says whether an event was
  announced, so the caller keeps that record (eventsync keeps it in its ledger).

## Wire notes (for extending beyond the CLI)

| | |
| --- | --- |
| Endpoint | `POST https://www.meetup.com/gql2`, JSON `{query, variables}`, HTTP 200 even on GraphQL errors |
| Required header | `apollographql-client-name`. Without it the edge answers **HTTP 403 with an empty body** to every POST, whatever the User-Agent, cookie, query or client. Two values were tried and both passed: the web app's `nextjs-web` and this client's `meetup-cli`, which is the one it sends. See "The empty 403" below |
| Auth | Cookie header; no CSRF token was needed for anonymous reads |
| Introspection | On. `meetup raw '{ __schema { queryType { fields { name } } } }'` lists 90+ root fields; `eventSearch`, `recommendedEvents`, `groupByUrlname`, `groupSearch`, `event`, `events(where: {ids})`, `similarEvents`, `locationSearch`, `self` are the ones used here |
| `eventSearch` | Needs a non-empty `query`; an empty one returns nothing. `filter: {query, lat, lon, radius, startDateRange, endDateRange, eventType}`, `sort: {sortField: RELEVANCE\|DATETIME}` |
| `recommendedEvents` | Keyword-less browse. Same filter fields (dates are strings there); `sort: {sortField: DATETIME\|RELEVANCE}` |
| `totalCount` on search connections | Offset plus rows returned so far. Do not read it as a result-set size; `pageInfo.hasNextPage` is the only end signal, and `endCursor` is a base64 offset |
| `first` | Approximate: the server pads a few extra rows. The client truncates to the requested limit |
| Dates | ISO-8601 with an explicit offset works (`2026-09-06T00:00:00-05:00`); the site itself sends a zoned form (`...-04:00[US/Eastern]`), which also works |
| Radius | Miles. Checked by measuring returned venues: `radius: 2` kept everything within 1.2 mi |
| `Event.rsvps` | Filter by status for counts: `rsvps(filter: {rsvpStatus: [YES]}) { totalCount }`; aliases work |
| `Group.events` | `status: ACTIVE\|PAST`, `sort: ASC\|DESC`, optional `filter: {afterDateTime, beforeDateTime}`; `totalCount` here is real |
| `feeSettings` | `null` means free through Meetup; `maxTickets: 0` means unlimited |
| Private groups | `groupByUrlname` still answers with public fields; member counts read 0 |
| `self.memberEvents` | Upcoming events across the member's groups; every edge came back `isAttending: false`. Attendance is `self.rsvps(filter: {eventStatus: [UPCOMING\|PAST], rsvpStatus: [YES, WAITLIST, ...]}, sort: {sortField: DATETIME})` |
| `self.paymentsHistory` | Paid invoices. `filter: {subscriptionType: MEMBER\|ORGANIZER}`; the unfiltered connection answered with the organizer lane only, so the CLI sweeps both and merges by id. `amount` is **cents**; `invoiceNumber` is the *order* number (`A1B2C3D4-0007`), while the human invoice number (`US2022-100001`) lives only on the hosted `url` |
| Hosted invoices | `invoice.taxamo.com` pages, public capability URLs, no cookie. Plain HTML with the invoice number, billing cycle, order date, product and totals. Money is written `US$\u00a098.94` on pre-2023 invoices and `98.94 USD` after; both shapes are parsed |
| `self.memberships` | Includes dead and blocked groups (`metadata.status` DEAD, GROUP_BLOCKED, ...); filter `{status: [ACTIVE, LEADER]}` for the live ones. `metadata.role` reads ORGANIZER on a group you run |
| Chrome cookies | yt-dlp `--cookies-from-browser chrome` decrypted the store with no Keychain prompt on this machine (the grant already existed from another tool); the export is the same trick the Instagram toolkit uses |
| Mutations | `rsvp(input: {eventId, response: YES\|NO, guestsCount})`, `saveEvent`, `unsaveEvent`; organizer-side `createEvent`, `editEvent(input: {eventId, title, description, startDateTime, duration, venueId, howToFindUs, publishStatus, ...})`, `publishEventDraft`, `announceEvent`, `deleteEvent`, `createVenue` are built. `joinGroup`, `createGroupEventPhoto` (cover photos, with `featuredPhotoId` on create and edit) and `closeEventRsvps` exist and are not built. |

### The empty 403 (2026-11-29)

Every command failed with `HTTP 403: non-JSON response:` and an empty body. The cause was a
new rule at Meetup's edge. Four curl requests with no login cookie narrowed it:

| Request | Result |
| --- | --- |
| `POST /gql2`, this client's headers, no cookie | 403, 0 bytes |
| The same with a normal Chrome User-Agent | 403, 0 bytes |
| `GET` of the public group page with plain curl | 200, full page |
| `POST /gql2` with `apollographql-client-name` added, this client's User-Agent | 200 |

Two logged-out page views in headless Chrome gave the positive control. The site's own
calls passed, a hand-written query sent from that page with the header passed, and one of the
site's own operations sent from that page without the header got the 403. The same IP
address, TLS client, User-Agent and query that failed got 200 once the header was there. If
the empty 403 comes back, compare a browser's request headers with this client's before
anything else, and keep the login cookie off the test requests.

## Tests

```sh
pytest tests/test_meetupcli.py
```

They drive the client through a fake transport, so nothing touches the network: ref parsing,
date windows, request shapes, pagination, error handling, normalization, and the cookie store.
