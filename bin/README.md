# bin/

Loose command-line tools that belong to no single module. Each line below comes from the tool's own header comment or docstring; read the file for usage and flags.

| Tool | What it does |
|------|--------------|
| `amc` | Prints showtimes and ticket links for the Kansas City area AMC theaters, read from amctheatres.com in headless Chrome because AMC blocks curl. Filters by theater, date and movie. |
| `avatar-fit` | Sizes an image so nothing clips in a circular avatar cropper (ESPN Fantasy, most social platforms), which pad-to-square alone does not guarantee. |
| `deezer-dl` | Downloads a track from Deezer given a Deezer or Spotify link, for when Spotify's free tier cannot download. |
| `drive-evict` | Drops the local bytes of Google Drive (or any File Provider) files, leaving cloud-only placeholders; same as Finder's "Remove Download". |
| `drive-fetch` | Reads a Google Drive file's bytes through the Drive API, bypassing the DriveFS mount when its on-demand hydration wedges (EDEADLK). |
| `icon-render` | Draws the icon that macOS shows for a file or app bundle into a PNG, as Finder and the Dock get it, to check how macOS frames a new app icon. |
| `jackbox` | Plays Jackbox party games from the command line: launch a CDP-driven Chrome, join a room, run the autopilot. Used by the `/jackbox` skill. |
| `kcpl-rooms` | Finds, books, looks up and cancels Kansas City Public Library study rooms through the library's Communico endpoints, with the card and PIN read from the Keychain. |
| `letter-pdf` | Renders a plain-markdown letter into a formal, print-ready PDF. |
| `linkedin-mcp` | Launches `mcp-server-linkedin` in real headless mode instead of macOS hidden-target mode, which breaks every navigation. Registered as the `linkedin` MCP server. |
| `luma` | Luma event management CLI (cookie-auth write lane, works on the free plan), using `LUMA_AUTH_SESSION_KEY` from the harness `.env`. Used by the `/luma` skill. |
| `nextdns` | NextDNS profile CLI: relink the home IP, read the query log and domain tallies, edit deny and allow lists, natives and blocklists. Built for the Samsung TV's log-only telemetry baseline. |
| `pe-triage` | Static triage of a Windows PE file (headers, sections, imports, resources, packer tells, hashes); never executes it. |
| `plant-faults` | Counts the planted faults that a test file catches: one wrong line at a time goes into a scratch copy, and a fault that no test catches is a line with no test behind it. The clean copy must pass before and after, or no count is printed. Specs live in `tests/faults/`. |
| `pubmed` | Searches PubMed and prints abstracts through the NCBI E-utilities API (no key), so a health or science claim is read from the paper's own abstract. |
| `repair-queue` | Holds tickets for broken tools that an unattended session cannot repair. The guard hook adds one for each denied call, a routine adds one with `add`, and an attended session reviews and closes them. |
| `source-digest` | Fetches every outbound link on a web page (Jina Reader and Wayback Machine for blocked ones), pulls Europe PMC abstracts and Crossref correction records for papers, and writes one digest per source for a fact-check. |
| `spotify-dl` | Downloads a Spotify track by URL or id, taking metadata from the embed page instead of the rate-limited Spotify Web API. Needs Premium. |
| `stop-route` | Puts a set of stops (street addresses or lat,lon) in the order that gives the fastest round trip from home by bicycle, on foot or by car, then prints a timetable and Google Maps links for a phone. Only the stop addresses go to the geocoder and the router. The legs to and from home are estimated on this machine. |
| `yt-transcript` | Pulls a YouTube video's captions as clean, readable text (wraps `yt-dlp`, then strips the auto-caption duplication). |

Anything executable in a `bin/` directory is picked up automatically by the tools registry (`tools-registry/tools-registry-scan.py` scans every `~/Documents/*/bin`), so a new tool here needs no manual `log-tool.py add`. Add a line to this table when you add one.
