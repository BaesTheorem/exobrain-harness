# wifi-scout-ops

The local jobs of [wifi-scout](https://github.com/BaesTheorem/wifi-scout), which lives in `~/Documents/wifi-scout`.

| File | Use |
| --- | --- |
| `com.exobrain.wifi-scout-auto.plist` | Runs `wifi-scout auto` when the network changes and each 15 minutes. |
| `com.exobrain.wifi-scout-sync.plist` | Runs `sync.sh` each hour. |
| `sync.sh` | One time a day: pulls the crowd tests, builds the public page into the site repo, and commits and pushes only its `wifi-scout/` folder. It sends one digest when new tests arrive or new venues wait for review. |

The last successful sync date is in `~/Library/Application Support/exobrain/wifi-scout/site-sync.json`. A run after a missed day does the work at the next hour. When the computer is offline, the push waits for the next hour. `sync.sh --force` runs the sync again on the same day.

To install, copy both plists to `~/Library/LaunchAgents/` and load them with `launchctl bootstrap gui/$UID`.
