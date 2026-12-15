---
name: wifi-scout
description: "Forecast and measure the Wi-Fi of cafes, libraries, coworking spaces, bookstores and hotel lobbies with the wifi-scout CLI: rank venues by the chance of a good work session before a visit, show the evidence for one venue, measure a network on site, compare the home network with venues, name the networks that the automatic job measured, find where the Mac was when it measured an unknown network, record a closed venue, and check the forecasts against measurements. Use when Alex says 'where should I cowork', 'where can I work today', 'somewhere new to work', 'good wifi near me', 'how is the wifi at X', 'is X good for a video call', 'wifi scout', 'rank the cafes', 'how does my home wifi compare', 'what network was that', 'where was I on that network', 'that place closed', answers a wifi-scout banner with a venue name, or asks about the wifi-scout launchd job, its WiGLE quota or its forecasts."
metadata:
  repo: "~/Documents/wifi-scout (public: BaesTheorem/wifi-scout, moved out of the harness 2026-12-15)"
  cli: "~/Documents/bin/wifi-scout (a uv script)"
  page: "becomingstronger.github.io/wifi-scout/ (daily sync: harness wifi-scout-ops/sync.sh)"
  job: "com.exobrain.wifi-scout-auto (WatchPaths on the resolver file, and each 15 minutes)"
  state: "~/Library/Application Support/exobrain/wifi-scout/ (not in the repo)"
---

# /wifi-scout

wifi-scout answers one question: **where can Alex work today with Wi-Fi that
holds?** It does not connect to a venue's network to make a forecast. It reads
public records about the line into the building and the radio hardware in it,
then a Monte Carlo model gives the chance of a good session with a range. A
good session has Wi-Fi for visitors, 25 Mbps down and 5 Mbps up, and no dropout
(`config --need-down N --need-up N` changes the speeds).

Read `~/Documents/wifi-scout/README.md` before deep work. It has the source table, each
value of the open factor and where it came from, the limits, and the licenses.
This skill is the fast start and the procedures.

## What to say about a forecast

- A forecast is a prior with a range. It is not a measurement. Give the three
  speeds (bad day, typical day, good day), the chance of a good session and the
  confidence level. Do not give one number alone.
- Only the open factor of the place search is fitted to data. Each other
  constant in `PRIORS` (`wscout_model.py`) comes from general knowledge.
- With three measured venues on 2026-12-13, two were in the 10% to 90% range
  and the forecast order was the reverse of the measured order. One cafe
  measured 445 Mbps against a forecast range of 4.5 to 135. Thus trust a
  measurement before a forecast, and say which of the two a number is.
- `(closed?)` in `rank` means that the open factor is less than 75%.
  `(closed)` means that Alex recorded the venue as closed.
- A venue list can keep a venue after it closes, and Apple Maps can too. Tell
  Alex to look at the venue's own page before a first visit.

## Commands

Run each command from `~/Documents/wifi-scout`. `WIFI_SCOUT_OFFLINE=1` stops all
network access, and is correct for `rank`, `show`, `validate` and `auto --list`.

```bash
bin/wifi-scout rank --within 5 --top 12   # best venues, km from home
bin/wifi-scout rank --kind cafe --no-chains
bin/wifi-scout show "messenger"           # forecast, what each source adds, quotes
bin/wifi-scout status "NAME" --closed "news page, February 2024"
bin/wifi-scout status "NAME" --not-closed
bin/wifi-scout measure "NAME"             # on site, with Alex's agreement
bin/wifi-scout validate                   # forecasts against measurements, home baseline
bin/wifi-scout sources                    # the state of each source
bin/wifi-scout auto --list                # home baseline and each measured network
bin/wifi-scout auto --assign KEY "VENUE"  # the venue of a measured network
bin/wifi-scout auto --ignore KEY          # a network that is not a venue
bin/wifi-scout wigle "NAME"               # one WiGLE question for one venue
```

Setup or a new city: `discover` (venue list around a public landmark), `pull`
(Ookla tiles, one time for each quarter), `scan` (evidence, approximately 2 s
for each venue), `status` (place search), `testimony --refresh` (Reddit).
`add NAME --address ...` puts one venue in by hand.

## Procedures

### Pick a venue for today

1. Run `rank --within 5` (or the distance that Alex gives).
2. For the top candidates, run `show` and read the drivers and the open
   evidence.
3. Give a short table: venue, chance of a good session, the three download
   speeds, typical upload, distance, and `measured` where a measurement exists.
4. For a video call, compare upload and latency, not download.

### Alex names a network from a banner

The job cannot tell which venue a new network belongs to, so its banner asks.
When Alex answers with a venue name, run `auto --assign KEY "VENUE"`. When the
network is a home or a private network, run `auto --ignore KEY`. Then run
`validate` and report the new comparison.

### Compare home with the venues

`auto --list` and `validate` show the home baseline (one measurement in 30
days). Read `measurements.jsonl` for latency, loss, signal and link rate. Put
measured networks and forecasts in one table and mark which is which. If home
is slow against its line, a wired test at the router separates the line from
the Wi-Fi link.

### Find where the Mac was on an unnamed network

A measurement has no position: macOS hides the network name and the access
point address from a program with no location permission. Use these sources in
this order.

1. `location/bin/where DATE`. It has GPS stays when the phone logger is on.
   If it has no points, continue.
2. The calendar and the daily note for the time of the measurement. An entry
   with a location at that time is strong evidence.
3. `networksetup -listpreferredwirelessnetworks en0`. It shows the saved
   network names with no root access. The list includes names that came from
   the phone through iCloud, and its order is not the order of visits.
4. For a candidate name, ask WiGLE with `ssid=NAME` and a box around the metro
   (`wscout_wigle.credentials()` and `wscout_wigle.API`). The answer has a
   position and a street address. One name costs one query of the daily quota.
5. Alex's own messages near the time ("parking now", "on my way to X").
6. Compare the line and the router vendor in the measurement with each
   candidate. A provider gateway (AT&T with a Commscope router, for example) is
   probably a home network.

State a certainty for each network and the evidence for it. Assign a venue
only when a calendar entry or Alex's own words agree with the line. The exact
join time of each saved network is in
`/Library/Preferences/com.apple.wifi.known-networks.plist` and in
`/var/db/dhcpclient/leases/`. Root access is necessary for the two, so ask
Alex before you use them.

For a map, draw a static image from OpenStreetMap tiles (the `staticmap`
package through `uv run --with staticmap --with pillow`) into the harness
`tmp/` folder and embed it. A MapLibre page drew no tiles in a headless
render. Do not put the home position on a map.

### A venue is closed

Run `status "NAME" --closed "HOW YOU KNOW"`. The record stays through a later
`discover`, and the factor becomes 2%.

## The automatic job

- `wifi-scout auto` runs when the network changes and each 15 minutes. It
  measures a new Wi-Fi network one time in a week, and the home network one
  time in 30 days.
- It does not measure a phone hotspot, a network behind a VPN tunnel, or a
  network behind a login page. A line from a mobile carrier gets no speed test
  before the network has a venue.
- A speed test moves 100 MB to 500 MB.
- A network is known by a hash of its router's hardware address (10 hex
  characters). One venue can have two networks with two keys.
- The job also asks WiGLE for 5 venues each day.
- Log: `~/Library/Logs/exobrain/wifi-scout-auto.log`. State: `auto.json`. A run
  that cannot measure changes no state, so the next run tries again.
- `mullvad status` shows a cached address. Do not use it to identify the line.

## Rules that an edit must keep

- The home coordinates stay on the computer. Venue discovery uses a public
  landmark as its center, and the tool calculates the distance from home
  locally. No query to Apple, WiGLE or a map service has the home position.
- `auto.json`, `measurements.jsonl`, network keys, distances from home and
  WiGLE answers are personal data. They stay in the state directory and in the
  chat. Do not put them in the repo, a commit message or this skill.
- The WiGLE credentials are in the gitignored harness `.env` (the repo's `.env` is a link to it)
  (`WIGLE_API_NAME`, `WIGLE_API_TOKEN`). Do not print them.
- The WiGLE quota of a new account is small (4 queries each day on
  2026-12-11) and a refusal is HTTP 429 or a "too many" message. The tool keeps
  the raw rows for 180 days, and `wigle` runs `rebuild` first. Thus a change to
  the name rules needs no new query.
- On-site measurements are not an input to a forecast. This keeps `validate`
  a test on data that the model did not see. When a forecast is biased, change
  the structure of the model or fit a parameter to measured data. Do not add a
  correction factor by hand.
- The FCC National Broadband Map license forbids scripted access. Do not add
  it as a source. Ookla data is CC BY-NC-SA: personal use only.
- `rank` and `show` use `M.N_SAMPLES`, so the two give the same numbers.
- The files with an `INVARIANTS` block (`wscout_model.py`, `wscout_auto.py`)
  state more constraints.

## Tests

`pytest` in `~/Documents/wifi-scout` runs offline in a temporary state directory.
The fixture removes the `WIGLE_*` variables and points `wigle.HARNESS` at the
temporary directory. Thus no test reads the credentials in `.env`. Keep that
fixture in each new test that calls the command line.

## Public page and crowd tests (2026-12-15)

- Page: becomingstronger.github.io/wifi-scout/, under the site's "Tools and Resources" tab. `wifi-scout-ops/sync.sh` (launchd `com.exobrain.wifi-scout-sync`, each hour, works one time a day) pulls crowd tests, runs `publish` into the site repo, commits only `wifi-scout/` and pushes.
- The page shows one row per venue: no time of day, no distance from home. Alex's own runs wait 7 days (`OWN_HOLD_DAYS`) before they count on the page. Residences are never venues: `auto --ignore` them, and never write a resident's name anywhere.
- Crowd tests: Worker `wifi-scout` on Cloudflare (KV namespace `wifi-scout-submissions`), deploy with `worker/bin/deploy`. Keys in the harness `.env`: `WIFI_SCOUT_CF_TOKEN`, `WIFI_SCOUT_SYNC_TOKEN`, `WIFI_SCOUT_SALT`, `WIFI_SCOUT_ORIGINS`. Turnstile is off until `WIFI_SCOUT_TURNSTILE_SECRET` and `WIFI_SCOUT_TURNSTILE_SITEKEY` exist (no token here can create a widget; Alex makes one in the dashboard).
- New venues from visitors wait in `crowd review`; the sync DMs a digest when any wait.
