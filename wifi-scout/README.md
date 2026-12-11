# wifi-scout

Forecast the Wi-Fi speed and reliability of a cafe, library, coworking space, bookstore or hotel lobby before you go there. The tool does not connect to the venue's network. It reads public records about the line into the building and the radio hardware in it. From these it makes a forecast with a stated uncertainty.

```
bin/wifi-scout discover            # venues around the configured center
bin/wifi-scout pull                # Ookla speed-test tiles for the region (one time for each quarter)
bin/wifi-scout scan                # collect the evidence (approximately 2 s for each venue)
bin/wifi-scout rank --within 5     # best chance of a good session, 5 km from home
bin/wifi-scout show "messenger"    # one venue: forecast, what each source adds, quotes
bin/wifi-scout measure "messenger" # on site: measure the network, keep the result as ground truth
bin/wifi-scout validate            # forecasts against the measurements
```

`bin/wifi-scout` is a `uv` script. It needs `uv` on the PATH. The first run installs `duckdb` into a cache. `measure` needs macOS (`networkQuality`, `system_profiler`). The Reddit source needs `reddit/bin/reddit-search` from this repo.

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
| Your own measurements | Ground truth: speed, loss, link, router vendor, provider | `wifi-scout measure` on site |

The model reads the sources as follows.

- The FCC records say which technologies are available at the address. The ratio of upload to download in the Ookla tile shows the mix of fiber and cable lines in that tile. The model takes the upload of a fiber line as near its download, and the upload of a cable line as approximately one fifteenth of its download.
- The hardware class at the address sets the radio limit. Three or more access points of one managed vendor at one address are a deployment. A provider gateway at the address is a hint of the line.
- A library's contract gives the line speed directly.
- Testimony moves the bad-session rate, and a report of "no Wi-Fi" moves the chance that Wi-Fi exists at all. Each report loses half of its weight in two years.
- The mobile tile shows what a phone hotspot gives at that position, as a fallback.
- A place source can keep a venue after it closes. When the venue list has a different name of the same kind at the same street number, the forecast gets a factor for "open under this name": 30% when two sources have the other name, 60% when one source has each name. `rank` marks such a venue with `(closed?)`, and `show` names the other venue.

## Limits

- The constants are priors. Each number in the `PRIORS` table of `wscout_model.py` comes from general knowledge of the trade. None is fitted to data. `wifi-scout validate` compares forecasts with your measurements. With no measurement, it can say nothing.
- The Apple data is a sample. In a test on 2026-12-11 the service gave two samples with no access point in common: a tile sample that is mostly managed fleets, and an area pool that is mostly small routers on 2.4 GHz. A count is a minimum. When the sample shows no 5 GHz radio, that is not evidence.
- Hardware attribution is a probability. Positions have an error of tens of meters. In a dense block the nearest access point can belong to a neighbor. The confidence level decreases for that condition.
- The Ookla tile is mostly homes. It shows the lines of the district, and the line of one venue can differ.
- A name match can be incorrect. Some venue names are English words. Such a name counts only with capital letters in a thread about places, or with its generic word ("messenger coffee"). That rule does not see a correct report from a person who uses no capital letters. On 1,291 Kansas City posts and comments (2026-12-11), it removed approximately 30 correct mentions and 170 incorrect ones. Text about a chain does not say which branch, so it has a low weight. A district, a street or an institution in a venue name ("River Market Roasting", "KU Med Bookstore") counts only with the venue's generic word. Plain recommendations have a limit on their total weight in the model, because a name match can be incorrect.
- A library needs its own word next to "library" or "branch" ("the Bluford library"). A branch that only a direction names ("South Branch") matches no text, because each library system in a metro has one. A sentence that names a different system does not count.
- The closed-venue check finds only a venue whose next tenant is in the list. A venue that closed and left an empty room stays in the ranking. Look at the venue's own page before you go.
- The load model is general. It does not know that one cafe is full at 10:00 and one is empty.
- The FCC records do not show a dedicated business line.

## Validation

`wifi-scout validate` gives two checks.

1. Forecast against on-site measurements. The first number is how many measured venues are in the 10% to 90% range (a calibrated forecast gets 8 of 10). The second number is the rank correlation between the forecast and the measured download speed.
2. Line guess with the contract hidden: for each library with an E-Rate contract, the model guesses the technology without the contract. In a city with fiber on each block this check shows no skill, and the output says so.

On-site measurements are not an input to a forecast. Thus the first check compares each forecast with data that the model did not see.

## Privacy

- The center point of the venue list is a public landmark in `config.json`. The home coordinates stay on the computer. The tool reads them from the harness `.env` (`MYKCMO_HOME_LAT` and `MYKCMO_HOME_LON`) or from `WIFI_SCOUT_HOME`. It uses them only to calculate a distance.
- Requests have a generic User-Agent. The two Apple calls have the User-Agent of the iOS component that they imitate.
- The tool does not select the E-Rate contact columns (names, e-mail, phone).
- `measurements.jsonl` records where you were and when. It stays in the state directory. It keeps the provider of a venue's line. It does not keep the public address or the network name.
- Reddit text has no author names (the search tool does not keep them).

## State

`~/Library/Application Support/exobrain/wifi-scout/` (or `WIFI_SCOUT_STATE_DIR`): `config.json`, `venues.json`, `evidence/<id>.json`, `testimony.json`, `measurements.jsonl`, `ookla.sqlite`, `reddit/`, `cache/`. `WIFI_SCOUT_OFFLINE=1` stops all network access. After a fetch that fails, the tool keeps the answer that it had and marks it stale. A write replaces a file in one step, so no file is left half written.

## Sources that are not open at this time

| Source | What it adds | How to open it |
| --- | --- | --- |
| WiGLE | The network name of each access point, which ties an access point to a venue with certainty | Free account and API token |
| M-Lab NDT on BigQuery | Each speed test with its provider and address block | Become a member of the M-Lab discuss Google Group with the Google account of the project |
| Google Maps reviews and busy hours | Review text about Wi-Fi, and the load by hour | No lane at this time |
| FCC National Broadband Map | Providers and plans for one address | Not used: its license forbids scripted access to the location data |

## Tests

`pytest tests/test_wifi_scout.py` runs offline in a temporary state directory. The tests are for:

- the Apple wire formats and the tile keys,
- the two rules for virtual hardware addresses,
- the venue merge and the name matcher,
- the direction of the model (better hardware or a good report must increase the forecast),
- the command line.

## Credits and licenses

- Speedtest by Ookla Global Fixed and Mobile Network Performance Maps, from the AWS open data registry, CC BY-NC-SA 4.0. Personal, non-commercial use.
- Overture Maps places, CDLA Permissive 2.0. OpenStreetMap, ODbL, © OpenStreetMap contributors.
- The notes on Apple's wire format come from `acheong08/apple-corelocation-experiments`. The code here is new.
- FCC Broadband Data Collection through Esri's public feature service. USAC open data. RIPE Atlas and RIPEstat. IEEE Registration Authority.
