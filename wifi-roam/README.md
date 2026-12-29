# wifi-roam

`wifi-roam` moves this Mac from a phone hotspot, or from a Wi-Fi network that has no internet, to the best known network in range.

macOS reads its list of known networks only when it joins a network. After the Mac joins a phone hotspot, it stays there and uses cellular data, also when the home network is in range again. A network that loses its internet line has the same effect: the Mac stays on it.

## What one run does

launchd starts a run at each network change and each 2 minutes. A run reads the link and then does one of these:

| State of the link | Work of the run |
| --- | --- |
| Unmetered Wi-Fi with internet | One 70-byte HTTP request, then stop. No scan, no speed test. |
| Phone hotspot | A sweep: a directed scan for each candidate. If a candidate is in range and better, the Mac joins it. |
| Wi-Fi with no internet (2 checks in sequence) | A sweep that includes the hotspot. The Mac joins the first candidate that has internet. |
| Login page on the current network | No action. |
| No link | No action. The auto-join of macOS selects a network, and it starts the hotspot of the phone when no known Wi-Fi is in range. |

The candidates of a sweep are the pinned networks, then the networks that the tool measured before, then the other known networks in rotation. A sweep does 3 scans at most. While the link does not change, the time between sweeps increases from 3 minutes to 15 minutes.

## How it decides

- A known Wi-Fi with a measured speed of 25 Mbps or more wins against the hotspot. The run does not measure the hotspot for this decision.
- A slower Wi-Fi wins when it has 80% or more of the speed of the hotspot, because it has no data cost.
- A Wi-Fi with no measurement in the last 7 days gets a trial. The run joins it, makes sure that it has internet, and measures it.
- Each move is checked. If the new network has no internet, shows a login page, or loses the trial, the Mac goes back to the hotspot. The network then waits before its next try: 15 minutes that double to 6 hours for a failure, 6 hours for a login page, 24 hours for a lost trial.
- Signal strength is only a gate (-75 dBm). It does not rank networks.

A speed is the median of the last 3 measurements. A measurement is a download from Cloudflare that is timed from the first byte: 20 MB at most on Wi-Fi, 2 MB at most on the hotspot, and not more than one time in 30 minutes there.

## No Location grant

macOS hides network names from a process that has no Location grant. The first version of this tool ran in an app bundle to hold that grant. This version does not need it:

- A directed scan for one known name returns results only for that name. The results have no name, but they have a signal strength.
- The subnet of the link shows a phone hotspot (`172.20.10.x` for an iPhone).
- After the tool joins a network, the MAC address of the gateway names that network in later runs.

`networksetup -setairportnetwork` does the join, with the password from the Keychain. A failed join leaves the current link in place.

## Limits

- An iPhone does not transmit its hotspot name until a device asks through Bluetooth or the Personal Hotspot screen is open. Thus a run on a dead Wi-Fi network can find the hotspot only at those times.
- A directed scan takes approximately 6 seconds, so a sweep cannot examine all known networks. A known network that the tool did not measure before gets its turn through the rotation.
- The tool does not move between two unmetered networks that each have internet.
- The speed test goes through the VPN tunnel when one is up.

## Commands

```
wifi-roam status              the link, the last result, the learned networks
wifi-roam scan [NAME...|--all]  which known networks are in range
wifi-roam run --dry-run       scan and decide, but do not join
wifi-roam probe               measure the current link
wifi-roam pause 120           no moves for 120 minutes (for a deliberate stay on the hotspot)
wifi-roam resume
wifi-roam report              each move, with the speed before and after
```

`report` is the check of the tool: it shows how many moves went to a faster network, and each return and failure.

## Files

- `roam.py`: all logic. `bin/wifi-roam`: the command, with its `uv` dependency header.
- `com.exobrain.wifi-roam.plist`: the launchd job. Copy it to `~/Library/LaunchAgents/` and run `launchctl bootstrap gui/$(id -u)` on the copy.
- `~/Library/Application Support/exobrain/wifi-roam/`: `config.json` (copy `config.example.json`, then set the pinned and hotspot names), `state.json`, `decisions.jsonl`. These files hold network names, so they stay out of the repository.
- `~/Library/Logs/exobrain/wifi-roam.log`: one line each time the result of a run changes.
- Tests: `pytest tests/test_wifi_roam.py` (a simulated Mac, no radio).
