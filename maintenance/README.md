# maintenance/

Background housekeeping jobs that keep the machine tidy. Driven by launchd.

## rotate-logs.sh

Caps the size of the scheduled-job logs in `~/Library/Logs/exobrain/`.

Those logs used to live in `/tmp`, where macOS reaped them unprompted. That
reaping is exactly what destroyed the evidence of a run that died with exit -9
before anyone read it (2026-07-28), so the logs moved somewhere durable. The
tradeoff: nothing prunes them now, because launchd appends to
`StandardOutPath` forever. This puts the ceiling back without losing the
history that matters.

- Logs over **512KB** rotate to `.1` (one generation kept). Rotation is a
  **copy-then-truncate, never a move** -- launchd holds an open file descriptor
  on `StandardOutPath`, so renaming the file would leave the job writing into an
  unlinked inode nobody can read again.
- Timestamped per-run artifacts (`job-scan-*.out/.err`,
  `bodyguard-weekly-*.json`) are deleted after **30 days**.

Locks and scratch files stay in `/tmp` on purpose -- clearing those on reboot is
the correct behavior.

### Run by

`~/Library/LaunchAgents/com.exobrain.rotate-logs.plist` (Sundays 04:00, and at
load). After the rotation it runs `disk-hygiene.sh` when that script's last
success is more than 6 days old, so a Sunday the Mac spent powered off is
caught up at the next login, then `disk-report.py`.

```bash
bash maintenance/rotate-logs.sh   # run once now
```

## disk-hygiene.sh

Weekly sweep of disk use that regrows on its own. `rotate-logs.sh` runs it when
the stamp `~/Library/Application Support/exobrain/disk-hygiene/last-success` is
more than 6 days old; the stamp is written only after a completed pass.
`--dry-run` prints the plan. Each step logs one line; none of them alerts on
space freed. Steps, with the size each one found on 2026-12-01:

- Harness `tmp/`: files older than 21 days, then empty dirs (0.7 GB). The old
  sweep removed top-level entries by age, so a container dir such as
  `tmp/unmix/` stayed as long as its newest child was fresh (1.6 GB).
- `~/Documents/claude-animation*/out/frames*`: a frames dir whose newest file
  is 14 days old (4.2 GB). Frames are functions of time; `render.mjs --frames`
  makes them again.
- iOS simulators: a shut-down device with over 100 MB of data and no boot in
  30 days is erased, and unavailable devices are deleted (3.7 GB). `SIM_DAYS=0`
  erases every shut-down device with data.
- `uv cache prune`, skipped with a log line while any `uv` process is resident.
  The daemons that once held the cache lock run from venvs now
  (`bin/run-script-venv`).
- `npm cache verify` and `brew cleanup`.
- Chrome, report only: with two framework versions installed, the line says
  how much a relaunch frees (old version plus the code-sign clone, 2.9 GB).
- `drive-cold-evict.sh`, below.

```bash
bash maintenance/disk-hygiene.sh --dry-run
SIM_DAYS=0 bash maintenance/disk-hygiene.sh
```

## drive-cold-evict.sh

Drops the local bytes of Google Drive files nothing has opened for 14 days, so
they go back to cloud-only placeholders. Drive for desktop keeps every file it
uploaded or downloaded on the disk; the `Videos` folder held 12.3 GB that no
app had opened (2026-12-01), and the backups folder once held 77 GB the same
way. This is Finder's "Remove Download", done by rule once a week.

Per top-level folder under My Drive: a name in `DRIVE_COLD_SKIP` (config.sh)
is left alone, and so is a folder pinned "Available offline" (the pin is
Alex's call). A file is a candidate when it has local blocks, is at least
`DRIVE_COLD_MIN_MB`, and both its mtime and Finder's last-open date are older
than `DRIVE_COLD_DAYS`. atime is not a signal: an indexer read 25 video files
in one minute on 2026-11-23 and would have kept them local for two more weeks.
Eviction goes through `bin/drive-evict`, which refuses pinned items and items
Drive has not uploaded; refusals are counted, never retried blindly.

An absent mount or a failing `fileproviderctl` is a deferral (exit 0, no
state change). The state file `drive-evict.json` and the log `drive-evict.log`
sit next to the hygiene stamp. One banner and Discord digest only for a real
cost: a file Drive has not uploaded in 7 days, eviction failing for over 10%
of candidates two runs in a row, or the mount missing for 14 days.

```bash
bash maintenance/drive-cold-evict.sh --dry-run
```

## disk-report.py

Weekly measurement of where the disk goes, so the two sweeps above are checked
by an instrument and not by memory. `rotate-logs.sh` runs it after the hygiene
pass; by hand: `maintenance/disk-report.py` (`--dry-run` prints and writes
nothing). It uses du, stat and df only, so no Drive file hydrates. A run takes
one to two minutes.

- Writes `~/Library/Application Support/exobrain/disk-report/`: `history.jsonl`
  (one line per run), `latest.json` and `latest.md` (tmp + rename).
- Buckets: free space, the uv cache, Drive per folder (local against logical
  bytes, pinned or not), backup staging, render frames, simulators, harness
  `tmp/`, Console data, Chrome (profile, caches, framework versions that wait
  for a relaunch), regenerable dirs by repo, models, Trash, Mail, `traces/data`,
  `~/Library/Caches`.
- Deltas: week over week (against the newest report 6 or more days old) and,
  for the buckets fixed on 2026-12-01, since the fix. A fixed bucket is
  REGRESSED when it exceeds its baseline by more than its tolerance: uv 8 GB,
  Drive local bytes in unpinned folders 5 GB, idle frames 0.5 GB, idle
  simulators 0.5 GB, tmp files over 21 days 0.2 GB.
- `.claude/hooks/session-start.sh` reads `latest.json`: one OK line with the
  weekly change, or WARN lines for a regression, a drop of more than 10 GB in
  a week, an unpinned Drive folder over 5 GB local in two reports, a report
  older than 9 days, and a Chrome relaunch that would free space.

## headless-chrome-reaper.sh

Kills orphaned headless Chrome render processes (and their hung shell wrappers)
older than 10 minutes (`THRESHOLD_SECS=600` default). These accumulate when a `Google Chrome --headless`
screenshot / `--dump-dom` / `--print-to-pdf` invocation hangs and never exits, a
known macOS failure mode (see the `browser-render` skill, which is the preferred,
timeout-guarded path that avoids spawning these in the first place).

**Targeting is narrow and safe.** It only kills processes whose command line
contains both `--user-data-dir=/tmp/` (the render profile marker) and a Chrome
headless marker. It will **not** touch:

- LinkedIn MCP's `chrome-headless-shell` (uses `~/.linkedin-mcp/profile`, not /tmp)
- Plaud / other Electron apps (different binary, no /tmp profile)
- Fresh in-flight renders younger than 10 minutes

### Run by

`~/Library/LaunchAgents/com.exobrain.headless-chrome-reaper.plist` (every 120s,
also at load). Logs to `~/.claude/channels/maintenance/`.

### Manage

```bash
launchctl unload ~/Library/LaunchAgents/com.exobrain.headless-chrome-reaper.plist   # stop
launchctl load   ~/Library/LaunchAgents/com.exobrain.headless-chrome-reaper.plist   # start
bash maintenance/headless-chrome-reaper.sh                                          # run once now
```

When it reaps something it appends a one-line timestamped count to the stdout log;
otherwise it's silent.

## tcc_carry_forward.py

Stops the endless `"2.1.235" would like to access files in your Documents
folder` popups from the Claude Code CLI.

**Root cause.** The CLI is a bare Mach-O with no bundle, so TCC identifies it by
**path** (`identifier_type=Path` in tccd's log), and the native installer gives
every release its own path:

```
~/.local/share/claude/versions/2.1.233
~/.local/share/claude/versions/2.1.234   <- new path = brand-new TCC identity
~/.local/share/claude/versions/2.1.235
```

The CLI auto-updates roughly daily. Each bump mints an identity with zero
grants, so Documents, Desktop, Google Drive, app-data, and Things 3 / System
Events automation all get re-approved from scratch. This is the same mechanism
the `session-start` Full Disk Access check already warns about; this script is
the half that can actually be fixed without root.

**Why re-pointing the grant is legitimate, not a bypass.** Every grant stores a
code requirement, and macOS writes a version-independent one here:

```
identifier "com.anthropic.claude-code" and anchor apple generic
  and certificate leaf[subject.OU] = Q6L2SF6YDW
```

Any Anthropic-signed `claude` satisfies it. The consent was never withdrawn or
scoped to a version, macOS just lost track of which binary it was talking to.
The script copies the existing row to the new path **and refuses to write a
grant onto any binary that fails that stored requirement** (`verify_binary`).
Verified with a negative control: Apple's own `/bin/ls` is rejected, so the gate
tests identity, not merely "is it signed".

It never invents a grant. Newest donor row wins, so a permission revoked two
versions ago stays revoked instead of being resurrected. TCC.db is backed up to
`~/Library/Logs/exobrain/tcc-backups/` (7 kept) before any write.

```bash
maintenance/bin/mist-tcc-carry           # carry grants forward
maintenance/bin/mist-tcc-carry --check   # report only; exit 1 = grants pending
maintenance/bin/mist-tcc-carry --prune   # also drop rows for uninstalled versions
```

**Two triggers.** The `com.exobrain.tcc-carry-forward` agent watches the
versions **directory** and fires the instant the updater drops a new binary,
which is what covers launchd routines firing overnight before Alex ever opens a
session. WatchPaths targets the directory, not a file: the changing filename
*is* the problem, so there is no stable file to watch. `claude-stable-path.sh`
(below) also runs it with `--prune` after every re-pin.

The `session-start` hook does **not** run it and must never probe TCC itself.
Inside a hook, TCC judges the claude CLI, which sits at an explicit "Don't
Allow", so every probe raised the "access data from other apps" dialog (about
five a day by 2026-08-21). The hook only reads the verdict the launchd job
leaves in `.claude/hooks/state/tcc-report`; see the comment block above its TCC
section.

Full Disk Access itself (`kTCCServiceSystemPolicyAllFiles`) lives in the
**system** database and needs root, so it cannot be carried. It still has to be
re-added by hand after an upgrade, which is what the hook's separate FDA check
is for.

### One-time setup (Full Disk Access), in this order

Reading TCC.db requires FDA, and TCC keys that grant to the **interpreter's**
path, so the script runs under a dedicated copy we own rather than the shared
Homebrew python (which would hand FDA to every script on the machine).

1. Build the interpreter (gitignored):
   ```bash
   cd maintenance
   python3.12 -m venv --copies venv
   cp venv/bin/python3.12 venv/bin/mist-tcc-python3
   ```
   `venv/`, not the usual `.venv/`: Finder hides dot-directories, so the Full
   Disk Access file picker in step 2 cannot browse to a binary inside one.
2. **System Settings → Privacy & Security → Full Disk Access** → **+** →
   **⌘⇧G** → `maintenance/venv/bin/mist-tcc-python3` → toggle ON.
3. Only then load the agent:
   ```bash
   launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.exobrain.tcc-carry-forward.plist
   ```

**Do not reverse steps 2 and 3.** The script lives under `~/Documents`, so
without FDA the launchd job blocks on a Documents prompt just to read its own
source, and hangs there holding a dialog open. Observed on 2026-08-19: the fix
triggering the exact popup it exists to remove. The plist invokes the
interpreter directly rather than the `bin/` wrapper for the same reason -- for a
launchd job TCC judges the executable launchd started, and going through the
`#!/bin/sh` wrapper would demand FDA on `/bin/sh`.

## Post-Homebrew self-heal (`post-brew-heal.sh`)

Unattended `brew upgrade` runs break harness systems three distinct ways,
all observed at once on 2026-08-25:

1. **dyld** -- venv `--copies` python stubs hard-reference the versioned
   Cellar framework path (`Cellar/python@3.12/3.12.13/...`), which brew
   deletes on every patch bump. Killed `imessage-sync` and
   `tcc-carry-forward`. `bin/heal-python-stubs.sh` re-copies the stub and
   rewrites the reference to the version-stable `/opt/homebrew/opt/...`
   path, so this class cannot recur within a python minor series.
2. **launchd LWCR** -- any job whose `Program` is a brew binary
   (`/opt/homebrew/bin/python3`) fails `EX_CONFIG` /
   `OS_REASON_CODESIGNING` after brew replaces that binary, until the job
   is re-bootstrapped. Took down six watchers.
3. **Ordinary crashes during the swap** -- e.g. the 5etools node server;
   these self-recover, but the canary verifies.

`com.exobrain.post-brew-heal` (plist tracked here, real copy in
`~/Library/LaunchAgents`) fires on **WatchPaths=/opt/homebrew/Cellar**, so
it runs within about a minute of any brew change no matter who ran brew,
with a 7:40 AM daily backstop. It heals the stubs, re-bootstraps any job
stuck in the LWCR states, canaries every known venv, checks brew
python3/node spawn, reinstalls Playwright's chromium when a package bump
orphans the browser cache, and notifies only when something was healed or
stays broken.

A fourth class appeared on 2026-12-09. A job that runs during the upgrade keeps
the old interpreter in memory after brew deletes its Cellar folder, and then
fails later. That night `plex-reencode` lost write access to the external drive
10 minutes after the upgrade. `bin/restart-stale-jobs` finds each running
`com.exobrain.*` or `com.mist.*` job that maps a deleted Cellar file and
restarts it with `launchctl kickstart -k`. The heal runs this step after the
`python3` pin. Jobs that hold live state (`table-conductor`,
`mist-duel-brain`) are held while busy and restarted on the first heal run
that finds them idle (no scene playing, or no pending duel decision and no
duel log write for 30 minutes). A hold is logged but does not raise a banner.
The banner fires only when a job stays held for 24 hours
(`~/.local/state/exobrain/brew-heal-held.tsv` records the first hold). Use
`--dry-run` to see the result first.

**TCC caveat**: a *rebuilt* stub carries a new ad-hoc signature; macOS
then treats it as a different program and its FDA row must be removed and
re-added by hand (toggling is not enough). The heal notification says so.
This is one-time per python minor series now that stubs link via the
stable opt path.

## Automatic software updates (`auto-update.sh`)

This script keeps installed tools current: Homebrew formulae and casks, global
npm packages, uv tools, and cargo binaries. The Claude CLI has its own job
(`claude-cli-autoupdate.sh`). Mac App Store apps and macOS use the automatic
updates in System Settings, because `mas upgrade` and `softwareupdate` need
sudo. Project venvs are not upgraded, because their versions are pinned on
purpose.

After the upgrades, `bin/pin-python3-default` puts `/opt/homebrew/bin/python3`
back on Python 3.14, where the harness packages are. Homebrew gives the
unversioned name to its default python formula, and on 2026-10-23 a yt-dlp
dependency made that 3.15. `post-brew-heal.sh` runs the same check after any
Homebrew change. The script also records a formula that installed but did not
link. The usual cause is an older pip copy in Homebrew's site-packages: remove
it with `pip uninstall`, then run `brew link --overwrite`.

`com.exobrain.auto-update` starts the script every hour. The script does work
at most once in 20 hours, only on AC power, and only from 1 AM to 6 AM or after
20 minutes of idle time. A cask upgrade can quit a running app, thus the idle
gate. `auto-update.sh --force` skips the gates.

A Homebrew change starts `post-brew-heal.sh` through its WatchPaths, so the
known breakage classes above get repaired after each run. To hold a formula at
its current version, use `brew pin <name>`.

The log is `~/Library/Logs/exobrain/auto-update.log`. A banner and a Discord DM
go out only when a step fails or a package changes its major version. A major
bump is the usual cause of a broken dependent, for example ffmpeg 8 to 9 and
torchcodec in 2026.

## claude-stable-path.sh

Pins the Claude Code CLI to one path that never changes, so its TCC grants stop
evaporating on every auto-update. The native installer drops each release at its
own versioned path (`~/.local/share/claude/versions/<version>`), and TCC keys
every grant the bare `claude` binary holds by path, so each release is a new
identity; Full Disk Access lives in the SIP-protected system database, so no
script can carry it forward.

The script keeps a real copy (not a symlink; tccd records the resolved target)
of the newest release at `~/.local/share/claude/stable/claude` and points
`~/.local/bin/claude` at it. Grant Full Disk Access to the stable path once and
it holds, because the code requirement macOS stores for this binary is
version-independent. It refuses any binary that fails `codesign --verify
--strict` against Anthropic's requirement, and replaces by rename so running
processes keep their inode. Afterwards it runs `tcc_carry_forward.py --prune`.

Since 2.1.349 a release is an app bundle, so the stable copy is
`~/.local/share/claude/stable/claude.app` and TCC files its grants under the
bundle id `com.anthropic.claude-code`. The report that the session-start hook
reads looks up that id.

### Run by

`com.exobrain.claude-stable-path` (WatchPaths on the versions dir and
`~/.local/bin/claude`, plus RunAtLoad). `claude-cli-autoupdate.sh` also calls it
with `--now` right after an update to close the race.

## wifi-diag.sh

A one-shot captive-portal Wi-Fi diagnostic, run by hand while connected to a
portal network that has no internet yet. It records the associated network,
DHCP lease and default route, DNS servers, MAC randomization state, and related
checks into `wifi-diag-out.txt` next to the script (gitignored), so MIST can read
it after you reconnect to a working network. No launchd job.

## plex-guard.sh

Keeps Plex Media Server running while the media SSD (`/Volumes/Extreme SSD`)
is mounted.

- When the drive mounts, or at login with the drive present, the guard starts
  Plex. This start is silent.
- When the server process stops (crash or kill), the guard stops the orphan
  plug-in processes, starts Plex again, and sends one banner and one Discord DM.
- When the process exists but `/identity` gives no answer for 5 minutes, the
  guard stops the hung process and starts it again, with the same alert.
- When the drive goes away, the guard exits and does not stop Plex.

The guard starts Plex with `open -g -a`, thus a reload of the launchd task does not stop
the server.

This guard replaces an older version that only started Plex, and that launchd
did not load. On 2026-11-02 the server stopped without a shutdown line in its
log, and it stayed down for 7 days.

### Run by

`~/Library/LaunchAgents/com.alexhedtke.plex.plist` (KeepAlive PathState on the
drive path, RunAtLoad). The log is `~/Library/Logs/exobrain/plex-guard.log`.

```bash
cp maintenance/com.alexhedtke.plex.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.alexhedtke.plex.plist
```

## ops-tick.sh (run history for launchd jobs, and the held Discord DMs)

The background tick of the operations dashboard in the MIST Console. It does
two steps, and each step is safe to repeat.

1. `bin/launchd-history ingest` copies new job runs out of launchd's own log
   into `~/Library/Application Support/exobrain/launchd-history/runs.db`.
   launchd keeps no run history: `launchctl print` gives a run count and the
   last exit code. But launchd writes one line when a job starts and one when
   it ends, with the exit code, and the log holds approximately 9 hours. The
   store keeps 35 days.
2. `bin/discord-dm --flush` sends the DMs that quiet hours held, as one digest,
   when quiet hours are over.

A missed tick loses nothing. The ingest reads from the high-water mark in the
store, and the held DMs stay in a file until Discord accepts the digest. With
no network the digest waits for the next tick, and the script exits 0.

```bash
bin/launchd-history status                  # where the store is and what it holds
bin/launchd-history runs com.exobrain.ops-tick --limit 20
bin/launchd-history bins --hours 24 --bins 48   # the strips the dashboard draws
```

A run has one class:

| Class | Definition |
| --- | --- |
| `ok` | exit 0 |
| `defer` | exit 75: the job postponed itself |
| `fail` | a different exit code |
| `kill` | a signal or the system ended it |
| `term` | stopped on request |
| `run` | not ended |
| `gone` | the process is not there and the log has no end line |

### Run by

`~/Library/LaunchAgents/com.exobrain.ops-tick.plist`, every 15 minutes and at
load. The log is `~/Library/Logs/exobrain/ops-tick.log`, and it gets a line
only when a step fails.

```bash
cp maintenance/com.exobrain.ops-tick.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.exobrain.ops-tick.plist
```
