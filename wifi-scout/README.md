# wifi-scout

Forecast the Wi-Fi speed and reliability of a cafe, library, coworking space, bookstore or hotel lobby before you go there. The tool does not connect to the venue's network. It reads public records about the line into the building and the radio hardware in it. From these it makes a forecast with a stated uncertainty.

```
bin/wifi-scout discover            # venues around the configured center
bin/wifi-scout pull                # Ookla speed-test tiles for the region (one time for each quarter)
bin/wifi-scout scan                # collect the evidence (approximately 2 s for each venue)
bin/wifi-scout status              # is each venue open under its name (Apple Maps, approximately 2 s for each venue)
bin/wifi-scout status "plexpod westport" --closed "news page, February 2024"   # record a venue that you know is closed
bin/wifi-scout rank --within 5     # best chance of a good session, 5 km from home
bin/wifi-scout export > runs.csv   # every logged speed test, with its date and results
bin/wifi-scout show "messenger"    # one venue: forecast, what each source adds, quotes
bin/wifi-scout measure "messenger" # on site: measure the network, keep the result as ground truth
bin/wifi-scout validate            # forecasts against the measurements
bin/wifi-scout wigle               # the venue's own access points by network name (WiGLE, a small number each day)
bin/wifi-scout auto                # measure the current network when it is new (the launchd job runs this)
```

`bin/wifi-scout` is a `uv` script. It needs `uv` on the PATH. The first run installs `duckdb` into a cache. `measure` needs macOS (`networkQuality`, `system_profiler`). `status` needs macOS with the Xcode command line tools, because the place search is a Swift program that the tool compiles one time. The Reddit source needs `reddit/bin/reddit-search` from this repo.

## What no remote source can do

No public source measures the Wi-Fi of one venue. Each source limits one part of the chain that decides it:

1. the line into the building (technology, plan),
2. the radio hardware (class, number of access points, neighbors on the same air),
3. the persons who share the line and the radio.

The forecast is a Monte Carlo draw of that chain. Evidence changes the odds of each draw. The output is the chance of a good session and the speed on a bad day (10th percentile), a typical day and a good day. A confidence level says how much of the forecast comes from facts about this venue.

A good session has three conditions:

- the venue has Wi-Fi for visitors,
- download and upload are at or above the needed speeds (25 and 5 Mbps by default),
- the session has no dropout.

`wifi-scout config --need-down N --need-up N` changes the needed speeds.

## Sources

| Source | What it gives | Access |
| --- | --- | --- |
| Apple Wi-Fi positioning database | Access points at an address: hardware vendor, count, channels, position | No account. Not an official interface |
| IEEE OUI registry | The vendor of each access point, thus its class (enterprise, managed, mesh, provider gateway, consumer) | Public file |
| FCC Broadband Data Collection | Providers and technologies that are available in the census block | Public Esri copy of the FCC data, and the Census geocoder |
| Ookla open data | Mean speed, latency and number of tests for each map tile of zoom level 16 (610 m wide at the equator, approximately 475 m at Kansas City), fixed and mobile | Public files on S3, CC BY-NC-SA 4.0 |
| USAC E-Rate filings | The contract speed of a library's line | Public Socrata API |
| DNS and routing records | The address and the provider of a venue that runs mail or a site on its own line | Public DNS, RIPEstat, ARIN |
| RIPE Atlas | Loss and connected time for each provider in the metro, from probes on customer lines | Public API |
| Reddit (Arctic Shift archive) | What visitors wrote about the Wi-Fi | Through `reddit/bin/reddit-search` |
| laptopfriendly.co | A crowd rating of Wi-Fi, sockets, quiet and calls for work spots | One page for each city |
| OpenStreetMap, Overture Maps | The venue list, `internet_access` tags, opening hours | Overpass API. Overture files on S3 |
| WiGLE | The access points that carry the venue's network name: the venue's own hardware, its bands, and a recent date on the air | `api.wigle.net`. Free account, `WIGLE_API_NAME` and `WIGLE_API_TOKEN` in the environment or in the harness `.env` |
| Apple Maps place search | If a venue is open under its name at its address | MapKit, through `wscout_poi.swift`. No account |
| Your own measurements | Ground truth: speed, loss, link, router vendor, provider | `wifi-scout measure` on site |

The model reads the sources as follows.

- The FCC records say which technologies are available at the address. The ratio of upload to download in the Ookla tile shows the mix of fiber and cable lines in that tile. The model takes the upload of a fiber line as near its download. For a cable line it takes approximately one fifteenth of the download.
- The hardware class at the address sets the radio limit. Three or more access points of one managed vendor at one address are a deployment. A provider gateway at the address is a hint of the line.
- A library's contract gives the line speed directly.
- WiGLE has the network name of each access point. A name that contains the venue's name ("mssngr-ibis-coffee") ties those access points to the venue. Their hardware class then has 90% of the weight, and the guess from position has 10%. A venue's name on the air in the last year also sets the open factor to 97% or more.
  - A new WiGLE account gets a small number of queries each day (4 on 2026-12-11). The tool asks one question for a venue and keeps the rows for 180 days. `wigle` with no name asks for the best venues near home first. The launchd job asks for 5 venues each day.
- Testimony moves the bad-session rate, and a report of "no Wi-Fi" moves the chance that Wi-Fi exists at all. Each report loses half of its weight in two years.
- The mobile tile shows what a phone hotspot gives at that position, as a fallback.
- `rank` sorts a measured venue by its speed runs, not by the forecast throughput. Its chance of a good session is the share of runs that met the needed speeds, times the forecast chance of no dropout. The basis column shows `meas k/n`, and the forecast value is at the end of the line. The forecast itself never sees a measurement, so `validate` stays a fair test.
- A place source can keep a venue after it closes. Thus the forecast has a factor for "open under this name", from two checks.
  - The venue list can have a different name of the same kind at the same street number. The factor is then 30% when two sources have the other name, and 60% when one source has each name.
  - The place search of Apple Maps, with the venue's name at the venue's position. It gives one of four answers:
    - the name is at the address: 88%, or 95% when the two sources of the venue list both have the venue,
    - a different place is at the address: 8%,
    - the name is only at a different position: 15%,
    - the search has no such name: 20%.
  - When the search has an answer, its factor replaces the factor of the venue list. When the venue list also has a second name at the address, the four values are 90%, 4%, 5% and 10%.
  - These values are estimates from one comparison: 396 venues in Kansas City on 2026-12-11, against the city's list of business licenses. It used the venues with a license at their address, without hotels and libraries. The license had the venue's name for 41 of the 89 venues that the search has at the address. It had the name for 1 of the 28 other venues. Five venues were closed by a news page or by a license in a different name at the address. The search had two of the five at the address, so that answer is not 100%.
  - "Only at a different position" has two causes: a branch that closed, or a venue list with an incorrect position. In the second case the evidence is from the incorrect position, so a low factor is correct for the two causes.
  - The tool asks a maximum of three questions for a venue. The first two ask for places near the venue only, with the full name and then with the words that are not generic: the search has "Blip Roasters" and finds nothing for "Blip Coffee Roasters". A search of the full region shows only some of the branches of a chain. Thus that question comes last, and it only says where else the name is.
  - When the search has the two names at one address, it cannot say which one is open. The factor of the venue list then applies.
  - `rank` marks a venue with `(closed?)` when the factor is less than 75%. `show` gives the evidence, and `status` gives the answer of the search for each venue.
  - Your own record goes before the two checks. `status NAME --closed HOW` records that a venue is closed, with how you know it. The factor is then 2%, and `rank` shows `(closed)`. `--not-closed` removes the record. The record stays in the venue list through a later `discover`.

## The automatic measurement

`com.exobrain.wifi-scout-auto.plist` runs `wifi-scout auto` when the network changes and each 15 minutes. A run measures the current Wi-Fi network one time in a week. The home network gets one measurement in 30 days, as the baseline that the venues compare with (`auto --list` and `validate` show it). The job does not measure a phone hotspot, a network behind a VPN tunnel or a network behind a login page.

- macOS hides the network name from a program that has no location permission. Thus the job knows a network by a hash of its router's hardware address.
- The job cannot tell which venue a new network belongs to. It sends one notification that asks. `auto --assign KEY VENUE` records the answer, and `auto --ignore KEY` marks a network that is not a venue. Each later visit to a known venue is measured with no question.
- Before a network has a venue, a line from a mobile carrier gets no speed test, because that data can be a phone plan.
- `auto --home` records the current network as the home network. `auto --list` shows the networks that the job knows.
- A speed test moves 100 MB to 500 MB.
- To install the job, copy the plist to `~/Library/LaunchAgents/` and load it with `launchctl bootstrap gui/$UID`. The paths in the plist are for one computer.

A run that cannot measure changes no state, so the next run tries again. A run that the computer missed needs no catch-up: the job measures the network that the computer is on.

## Limits

- The constants are priors. Each number in the `PRIORS` table of `wscout_model.py` comes from general knowledge of the trade. None is fitted to data. The one exception is the open factor of the place search, which comes from the comparison above. `wifi-scout validate` compares forecasts with your measurements. With no measurement, it can say nothing.
- The Apple data is a sample. In a test on 2026-12-11 the service gave two samples with no access point in common: a tile sample that is mostly managed fleets, and an area pool that is mostly small routers on 2.4 GHz. A count is a minimum. When the sample shows no 5 GHz radio, that is not evidence.
- Hardware attribution is a probability. Positions have an error of tens of meters. In a dense block the nearest access point can belong to a neighbor. The confidence level decreases for that condition.
- The Ookla tile is mostly homes. It shows the lines of the district, and the line of one venue can differ.
- A name match can be incorrect. Some venue names are English words. Such a name counts only with capital letters in a thread about places, or with its generic word ("messenger coffee"). That rule does not see a correct report from a person who uses no capital letters. On 1,291 Kansas City posts and comments (2026-12-11), it removed approximately 30 correct mentions and 170 incorrect ones. Text about a chain does not say which branch, so it has a low weight. A district, a street or an institution in a venue name ("River Market Roasting", "KU Med Bookstore") counts only with the venue's generic word. Plain recommendations have a limit on their total weight in the model, because a name match can be incorrect.
- A library needs its own word next to "library" or "branch" ("the Bluford library"). A branch that only a direction names ("South Branch") matches no text, because each library system in a metro has one. A sentence that names a different system does not count.
- The open factor is a probability. Apple Maps can keep a closed venue too: on 2026-12-11 it had a cafe that closed in 2022 and a coworking space that closed in 2024. It does not know each small venue, and it can have no entry for a cafe in a museum or a hospital. Thus an open venue can get the answer "no such name". Look at the venue's own page before you go. When you find that a venue is closed, record it with `status NAME --closed HOW`.
- The load model is general. It does not know that one cafe is full at 10:00 and one is empty.
- The FCC records do not show a dedicated business line.

## Validation

`wifi-scout validate` gives two checks.

1. Forecast against on-site measurements. The first number is how many measured venues are in the 10% to 90% range (a calibrated forecast gets 8 of 10). The second number is the rank correlation between the forecast and the measured download speed.
2. Line guess with the contract hidden: for each library with an E-Rate contract, the model guesses the technology without the contract. In a city with fiber on each block this check shows no skill, and the output says so.

3. Open status: the venue list against the place search. The two are independent sources. They agree when two conditions are true. First, the search does not have most of the venues that the list shows as replaced. Second, the search has most of the venues with no second name at the address. The check also shows the answers of the search for the venues that you recorded as closed.

On-site measurements are not an input to a forecast. Thus the first check compares each forecast with data that the model did not see.

## Privacy

- The center point of the venue list is a public landmark in `config.json`. The home coordinates stay on the computer. The tool reads them from the harness `.env` (`MYKCMO_HOME_LAT` and `MYKCMO_HOME_LON`) or from `WIFI_SCOUT_HOME`. It uses them only to calculate a distance.
- Requests have a generic User-Agent. The two Apple calls have the User-Agent of the iOS component that they imitate.
- The place search sends the name and the position of a venue to Apple. It does not send the home coordinates.
- A WiGLE query sends the position of a venue with your account. It does not send the home coordinates.
- `auto.json` and `measurements.jsonl` show where the computer was and when. They stay in the state directory.
- The tool does not select the E-Rate contact columns (names, e-mail, phone).
- `measurements.jsonl` records where you were and when. It stays in the state directory, and the nightly harness backup holds a copy. `export` writes it as CSV for a person you choose to share it with. The home baseline stays out of an export unless you add `--home`. It keeps the provider of a venue's line. It does not keep the public address or the network name.
- Reddit text has no author names (the search tool does not keep them).

## State

`~/Library/Application Support/exobrain/wifi-scout/` (or `WIFI_SCOUT_STATE_DIR`): `config.json`, `venues.json`, `evidence/<id>.json`, `testimony.json`, `places.json`, `wigle.json`, `auto.json`, `measurements.jsonl`, `ookla.sqlite`, `reddit/`, `cache/`. `WIFI_SCOUT_OFFLINE=1` stops all network access. After a fetch that fails, the tool keeps the answer that it had and marks it stale. A write replaces a file in one step, so no file is left half written.

## Sources that are not open at this time

| Source | What it adds | How to open it |
| --- | --- | --- |
| M-Lab NDT on BigQuery | Each speed test with its provider and address block | Become a member of the M-Lab discuss Google Group with the Google account of the project |
| Google Maps reviews and busy hours | Review text about Wi-Fi, and the load by hour | No lane at this time |
| FCC National Broadband Map | Providers and plans for one address | Not used: its license forbids scripted access to the location data |

## Tests

`pytest tests/test_wifi_scout.py` runs offline in a temporary state directory. The tests are for:

- the Apple wire formats and the tile keys,
- the two rules for virtual hardware addresses,
- the venue merge and the name matcher,
- the rules of the place search, the open factor and the closed record,
- the WiGLE name match and its effect on the model,
- the automatic measurement: when it measures, when it asks, and that a run with no result changes no state,
- the direction of the model (better hardware or a good report must increase the forecast),
- the command line.

## Credits and licenses

- Speedtest by Ookla Global Fixed and Mobile Network Performance Maps, from the AWS open data registry, CC BY-NC-SA 4.0. Personal, non-commercial use.
- Overture Maps places, CDLA Permissive 2.0. OpenStreetMap, ODbL, © OpenStreetMap contributors.
- WiGLE (wigle.net), with a personal account. WiGLE's terms permit personal, non-commercial use of the data.
- Apple Maps place search through MapKit. Apple's terms for the Maps service apply. The tool keeps the answers in a local file for 30 days, for personal use.
- The notes on Apple's wire format come from `acheong08/apple-corelocation-experiments`. The code here is new.
- FCC Broadband Data Collection through Esri's public feature service. USAC open data. RIPE Atlas and RIPEstat. IEEE Registration Authority.
