---
name: ios-app
description: "Build, sign, ship and debug Alex's iPhone apps from the command line: XcodeGen projects, xcconfig files, signing, TestFlight uploads (bin/testflight-upload, the fleet manifest, App Store Connect records, processing checks, the 90-day build limit), device installs with devicectl, headless Simulator checks, build logs, and Mac apps built with swiftc alone. Use when Alex mentions Xcode, an iPhone or iOS app build, a Swift app project, signing or provisioning, TestFlight, App Store Connect, 'ship it to TestFlight', 'new build', 'put it on my phone', a build that expired, an app extension or widget, the Simulator, devicectl, XcodeGen, an .xcodeproj or .xcconfig file, or a build, upload or install failure on an Apple platform."
---

# iOS app development from the command line

This skill covers the work on Alex's iPhone apps that a terminal can do:
project setup, builds, signing, TestFlight, device installs, Simulator checks
and the diagnosis of errors. The "Audit record" at the end says which facts
were checked on 2026-12-30 and which ones are older.

The Mac on 2026-12-30: Xcode 26.6 on macOS 26.3, and one signing identity of
the paid Apple Developer Program team. `bin/testflight-apps.json` names the
apps that ship through TestFlight.

## Select the path first

| Condition | Path |
| --- | --- |
| The app is in `bin/testflight-apps.json` | TestFlight, always. See "TestFlight". |
| A new app with no App Store Connect record | Device install while you make the app, then "A new app on TestFlight". |
| A UI check with no phone | Simulator, with no window. See "Simulator". |
| The change is Swift logic only | Typecheck or compile check. See "Build". |

Alex's rule of 2026-10-06: after an app is on TestFlight, each subsequent build
goes through TestFlight. Do not install such an app on the phone with
`devicectl`. A direct install replaces the TestFlight copy. It is also not
possible when the phone is not on the Mac's network.

## Toolchain

`xcode-select -p` shows the active developer folder. `xcode-select -s` changes
that folder for the full system, and sudo is necessary. A variable changes it
for one shell:

```bash
export DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer
```

`bin/testflight-upload` and the scripts in the app repos set this variable.
`xcodegen` comes from Homebrew, and a launchd job does not have
`/opt/homebrew/bin` in its PATH.

**Xcode 27 before April 2027.** Apple answered each upload of 2026-12-30 with
this warning: "This app was built with the iOS 26.5 SDK. Starting April 2027,
iOS and iPadOS apps must be built with the iOS 27 SDK or later, included in
Xcode 27 or later, in order to be uploaded to App Store Connect or submitted
for distribution." For each Xcode 27 release, Apple's requirement is "macOS
Tahoe 26.6 or later" (https://developer.apple.com/xcode/system-requirements).
Thus a Mac with an older macOS gets the macOS update first.

Only Alex can install Xcode. `mas install 497799835` stops at a sudo password
prompt, and an App Store download can stop until a person clicks. After the
install:

```bash
xcodebuild -downloadPlatform iOS      # the iOS platform and its Simulator runtime (8.5 GB in August 2026)
xcodebuild -runFirstLaunch            # installs packages and accepts the license
```

- A new Xcode has no iOS platform. The first build then stops with "iOS X.Y is
  not installed".
- After a download that stopped before its end, `xcodebuild -showsdks` shows
  the SDK, but each destination gives an error. Run the download again.
- A long download stops when the session ends. Start it with `nohup ... &
  disown` and read its log.
- The log separates its progress lines with carriage returns:
  `tail -c 4000 dl.log | tr '\r' '\n'`.

## Project layout

Each app is an XcodeGen project. `project.yml` is the source, and `xcodegen
generate` writes the `.xcodeproj`, which git ignores. XcodeGen removes a change
made in the Xcode window when it generates the project again. Thus each build
setting, capability and plist key goes into `project.yml` or into an xcconfig
file.

```
ios/
  project.yml
  Config/Signing.xcconfig            # gitignored: DEVELOPMENT_TEAM, CODE_SIGN_STYLE, BUNDLE_ID_PREFIX
  Config/Signing.xcconfig.example    # committed
  Config/Secrets.xcconfig            # gitignored, when the app has a secret or a host
  Config/App.xcconfig                # committed: #include of the two files above
```

`configFiles:` in `project.yml` points Debug and Release at the xcconfig file.
`bin/testflight-upload` reads `DEVELOPMENT_TEAM` from `Config/*.xcconfig`. The
team id is private, so it stays in the gitignored file.

Rules for the spec:

- **Version keys.** Each target, extensions included, sets `CFBundleVersion:
  $(CURRENT_PROJECT_VERSION)` and `CFBundleShortVersionString:
  $(MARKETING_VERSION)`. The upload tool sets the build number at archive time,
  and it stops when a plist holds a literal number.
- **Generated plist.** With an `info:` block (`path` and `properties`), XcodeGen
  writes the Info.plist each time it generates the project. It adds
  `CFBundleExecutable` and `CFBundlePackageType`. Change `properties`, not the
  plist. The repos track the plist, so commit it together with the spec.
- **Hand-written plist.** A plist that XcodeGen does not write must contain
  `CFBundleExecutable` (`$(EXECUTABLE_NAME)`). Without that key the app compiles
  and signs, and the install stops with `MissingBundleExecutable`.
- **Device family.** The iOS application preset of XcodeGen sets
  `TARGETED_DEVICE_FAMILY` to "1,2" on the target. That value replaces a
  project-level "1". Set "1" on the target. An iPad-capable build must have all
  four `UISupportedInterfaceOrientations~ipad` entries, or App Store Connect
  refuses it with 90474.
- **xcconfig comments.** `//` starts a comment, so an xcconfig value cannot hold
  a URL with a scheme. Keep the host only, and add the scheme in code. The app
  gets a value through `$(VAR)` in the plist properties.
- **Usage descriptions.** Each capability that the app uses must have its
  usage-description key. Without the key, the app stops at the first use.
- **Plain http.** When a plist sets `NSAllowsLocalNetworking`, iOS ignores
  `NSAllowsArbitraryLoads`. Plain http then works only for IP literals and
  `.local` names. Add an `NSExceptionDomains` entry for each other host name
  ([[reference_ats_local_networking_overrides_arbitrary]]).
- **Extensions.** An extension has its own bundle id and its own permissions.
  The app's AlarmKit permission, for example, reads as not determined in the
  extension ([[reference_alarmkit_extension_no_permission]]). For shared data,
  put an App Group in the entitlements of the app and of the extension.
- **App Intents.** Keep "iPhone" out of an App Intent description. See "Errors
  after a good upload".

## Build

A compile check with no signing proves that the code builds against the SDK.
An Apple ID is not necessary:

```bash
xcodegen generate
xcodebuild -project App.xcodeproj -scheme App \
  -destination 'generic/platform=iOS' \
  -derivedDataPath build/dd CODE_SIGNING_ALLOWED=NO build
```

A signed build for a device:

```bash
rm -rf build/dd/Build/Products/Release-iphoneos/App.app
xcodebuild -project App.xcodeproj -scheme App -configuration Release \
  -destination 'generic/platform=iOS' -derivedDataPath build/dd \
  -allowProvisioningUpdates "DEVELOPMENT_TEAM=$TEAM" build
```

Remove the previous product first. A product that is up to date skips the
codesign step and keeps its previous provisioning profile.

A typecheck of a small number of files does not use a project (6 s for 3
files):

```bash
xcrun --sdk iphoneos swiftc -typecheck -target arm64-apple-ios26.0 -swift-version 5 Shared/*.swift
```

The files must be complete as a group. A type from a file that is not in the
command is an error.

Unit tests run on the Simulator with no window:

```bash
xcodebuild test -project App.xcodeproj -scheme App \
  -destination "platform=iOS Simulator,name=iPhone 17 Pro,OS=26.5" \
  -derivedDataPath build/dd CODE_SIGNING_ALLOWED=NO > build/last-test.log 2>&1
```

Signing checks:

- `security find-identity -v -p codesigning` shows the identities. Zero
  identities means that Xcode has no Apple ID. Only Alex can add it (Xcode >
  Settings > Accounts).
- "PLA Update available" in the `xcodebuild` output means that Apple has a new
  Program License Agreement. Alex accepts it at
  https://developer.apple.com/account. Until then Xcode uses the wildcard
  profile. Each error then names a capability and hides the cause
  ([[reference_apple_pla_blocks_signing]]).
- "No Accounts with App Store Connect Access" and "Failed to Use Accounts" can
  occur for a minute. `bin/testflight-upload` tries three times. If the error
  stays, the Apple ID is gone from Xcode, and Alex adds it again.

Run one build at a time, because this Mac has 8 GB of memory.

## TestFlight

```bash
bin/testflight-fleet --check                 # which apps have an App Store Connect record
bin/testflight-fleet --only "MIST Alarms"    # archive and upload one app from the manifest
bin/testflight-fleet                         # each app, one at a time
bin/testflight-upload DIR --scheme NAME [--prep "cmd"] [--archive-only | --upload-only]
bin/testflight-feedback --builds             # recent builds and their state
bin/testflight-feedback                      # screenshot and crash reports from testers
bin/testflight-expiry                        # the day TestFlight stops the newest build of each app
```

`bin/testflight-apps.json` is the manifest. It gives the name, the folder, the
scheme and an optional `prep` command for each app. The prep command runs in
the app folder before `xcodegen`: it copies resources or makes credentials.

An upload does these steps:

1. It runs the prep command and `xcodegen generate`.
2. It archives in Release, with `CURRENT_PROJECT_VERSION` set to the local time
   (`date +%Y%m%d%H%M`).
3. It reads `CFBundleVersion` from each Info.plist in the archive, and it stops
   on a different value.
4. It exports with the `app-store-connect` method and uploads the result.
5. It starts `bin/testflight-ready` in the background.

`testflight-ready` makes sure that the app has an internal group with access to
each build. It adds the testers of the other apps' internal groups, and it
waits for Apple to process the build. It tells Alex when an invite waits for
his tap.

**"Uploaded" does not mean "available".** The upload tool prints "Uploaded" and
exits 0 before Apple processes the build. The result is a line in
`~/Library/Logs/exobrain/testflight-ready.log`:

```
MIST Alarms build 202612300849: COMPLETE
every tester has accepted: the build installs through TestFlight
```

A build that Apple refuses gives `<app> build <n>: FAILED`, with Apple's error
as JSON on the line before it. Read the log before you tell Alex that a build
is available. `testflight-fleet` exits 0 after an upload error, so read its
`uploaded:` and `FAILED:` lines.

Facts about TestFlight:

- TestFlight stops a build 90 days after its upload, and the app then does not
  open. The build number is the upload time, so the stop day is that time plus
  90 days.
- The launchd job `com.exobrain.testflight-expiry` runs `bin/testflight-expiry
  --notify` two times each day. It sends one digest when an app in the manifest
  has 14 days or less. Then it sends no digest for 7 days.
- There are no automatic uploads (Alex, 2026-12-30). A tap on the banner of that
  digest is Alex's approval to upload the apps that the digest names.
- With Automatic Updates on for an app in the phone's TestFlight app, a new
  build installs with no tap.
- A tester accepts the invite of each app one time, with a tap. Apple has no
  API for it.
- The App Store Connect key in the harness `.env` has the Developer role. It
  cannot make an app record, register a bundle id or sign a build.
- An App Store Connect token lasts 20 minutes. A loop that waits signs a new
  token for each call.
- On 2026-12-30 an upload took from 111 s to 268 s.

### A new app on TestFlight

1. Register the bundle ids: `bin/testflight-upload DIR --scheme NAME
   --archive-only`. The local export registers them through Xcode's account.
2. Make the record: `bin/asc-create-app BUNDLE_ID SKU "Name" "Fallback name"`.
   Apple refuses app creation through the API. The tool thus sends the
   website's own request from a saved browser profile that is signed in.
3. If the tool exits 2, the Apple session is at its end. Get Alex's approval
   first. Then run the tool with `--window`: it opens a browser window where
   Alex signs in. Use `--batch FILE` to make more than one record in that
   session.
4. Add the app to `bin/testflight-apps.json`, and run `bin/testflight-fleet
   --check`.
5. Upload: `bin/testflight-fleet --only "Name"`.
6. Alex accepts the invite on the phone.

### Errors after a good upload

- **90626, Invalid Siri Support.** An App Intent description that contains
  "iPhone" passes the archive and the upload. Then Apple's processing stops
  with this error, and the build does not show in the builds list. Write "this
  device" ([[reference_asc_app_intent_text]]).
- **90474.** See "Device family" in "Project layout".
- **A build that stays in PROCESSING.** Use three instruments in this sequence
  before you blame the build. The first is the state of the upload
  (`/apps/<app id>/buildUploads`). The second is Apple's status for developer
  systems, which `apple_incident()` in `bin/testflight-ready` reads. The third
  is Apple's validator (`xcrun altool --validate-app`) on a new
  `--archive-only` build ([[reference_testflight_processing_stuck]]).

The App Store Connect API from Python, with the key of the harness:

```python
from importlib.machinery import SourceFileLoader
tf = SourceFileLoader("testflight_feedback", "bin/testflight-feedback").load_module()
tok = tf.token(tf.env())
apps = tf.paged("/apps?limit=200", tok)   # a path is relative to tf.API, which ends in /v1
```

## Device install

This section is for an app that is not on TestFlight.

```bash
xcrun devicectl list devices
xcrun devicectl device info details --device <UDID>    # starts the tunnel, and shows that the phone is available
xcrun devicectl device install app --device <UDID> /absolute/path/App.app
xcrun devicectl device process launch --device <UDID> --terminate-existing <bundle-id>
xcrun devicectl device info apps --device <UDID> --json-output apps.json
```

- Give `install app` an absolute path. A relative path can give an error after
  the script changes its folder.
- `list devices` shows a state from a cache. A phone that is available can show
  as `disconnected`, because the tunnel starts only when a command uses it.
  `device info details` starts the tunnel.
- The first install after a check can stop with a tunnel timeout
  (CoreDeviceError 4000). Get the details again, then install again.
  `scripts/install.sh` in the app repos does this.
- `--json-output FILE` gives data that a script can read. In `device info
  apps`, the `builtByDeveloper` field separates developer builds from App Store
  apps.
- For an install with no cable, pair the phone with USB one time. Then set
  "Connect via network" in Xcode's Devices window. The phone must be on the
  same network, with Developer Mode on, and unlocked.
- For the first pairing, use a data cable, unlock the phone, and accept Trust
  This Computer. Then set Settings > Privacy & Security > Developer Mode to on
  (the phone restarts).
- The phone cannot connect to the Mac's `127.0.0.1`. For a local backend, bind
  the server to `0.0.0.0` and use the Mac's LAN address (`ipconfig getifaddr
  en0`).

A profile of the paid team lasts one year. `ios-sideload/refresh.py` signs and
installs an app again when its profile nears the end. It runs by hand
(`./refresh.py --status` shows the dates). Two caches give back the previous
profile while the build reports success: Xcode's profile cache in
`~/Library/Developer/Xcode/UserData/Provisioning Profiles/`, and a product that
is up to date. The script removes the two, and it reads `ExpirationDate` from
`embedded.mobileprovision` before the install. `ios-sideload/README.md` has the
details.

## Simulator

Alex works on this Mac while a build runs. Use the Simulator through `xcrun
simctl` only. Do not move Simulator.app to the front. Do not send clicks or
keys to it ([[feedback_simulator_no_focus_steal]]).

```bash
xcrun simctl list devices available
xcrun simctl boot <UDID> && xcrun simctl bootstatus <UDID> -b    # no window opens
xcrun simctl install <UDID> build/dd/Build/Products/Debug-iphonesimulator/App.app
xcrun simctl privacy <UDID> grant location <bundle-id>           # before the launch, so that no prompt shows
xcrun simctl launch <UDID> <bundle-id> -tab settings             # a launch argument that the app reads
xcrun simctl io <UDID> screenshot out.png
xcrun simctl openurl <UDID> https://example.com                  # opens the page in the Simulator's Safari
xcrun simctl shutdown <UDID>
```

- `simctl` cannot tap. For a screen behind a tap, add a launch argument that the
  app reads. If that is not possible, check on the phone, or report that the
  screen is not verified.
- Only the iOS 26.5 runtime is installed (2026-12-30).
- A device that runs uses memory. Free memory went from 48% to 34% on
  2026-11-24. Run it alone, and stop it at the end
  ([[reference_simulator_real_safari_check]]).

## Build logs

```bash
log=$(ls -t ~/Library/Developer/Xcode/DerivedData/<App>-*/Logs/Build/*.xcactivitylog | head -1)
gunzip -c "$log" | strings | grep -iE "error:|signing|provision" | sort -u | head
```

A build with `-derivedDataPath DIR` keeps its logs in `DIR/Logs/Build/`. The
logs are gzip files, and `strings` makes them readable for `grep`. Use this
when Alex reports a build error from the Xcode window. He then does not copy
text by hand. An install error shows an `MIInstallerErrorDomain` code. A
compile error shows `path:line: error:` lines.

## Binary frameworks from a vendor

```bash
file FW.framework/FW          # "ar archive" means static
lipo -info FW.framework/FW    # the architectures
ls FW.xcframework/            # one folder for each slice
```

- A static framework is linked, not embedded: `embed: false` in `project.yml`.
- A framework with no Simulator slice stops a Simulator build with "cannot find
  Swift declaration" errors. Put the code that uses it in an `#if
  canImport(Module)` block, and test that code on a phone.
- The public API is in `FW.framework/Modules/FW.swiftmodule/*.swiftinterface`
  and in `Headers/FW-Swift.h`. Read the signatures there.

## Mac apps with swiftc alone

The Command Line Tools build a Mac app with no Xcode project.
`mist-notifier/build.sh` and `mist-confetti/build.sh` are examples in this
repo:

1. Compile: `swiftc -O -swift-version 5 main.swift -o
   Out.app/Contents/MacOS/Name`.
2. Write `Contents/Info.plist` by hand (`CFBundleExecutable`,
   `CFBundleIdentifier`, usage descriptions).
3. Sign: `codesign --force -s "$IDENTITY" Out.app`, or `-s -` for an ad hoc
   signature.

One file with an `@main` type compiles only with `-parse-as-library`. SwiftUI
code that imports no UIKit can also compile for macOS, with `#if os(iOS)`
around the iOS-only parts.

## Bluetooth apps

A BLE peripheral holds one connection. The vendor's own app on the same phone
can connect in the background, and then your app cannot connect. Stop that app,
and each Mac app that holds the link, before you look for an error in the code.

## Audit record

Checked on 2026-12-30 with Xcode 26.6 on macOS 26.3:

- The help text of `xcodebuild`, `devicectl` and `simctl` shows each subcommand
  and option in this file.
- `bin/testflight-fleet` uploaded 12 apps that day, one at a time.
- The typecheck command passed on 3 files and gave an error for a planted type
  error. The same check with no `--sdk` gave an error for `import UIKit`.
- The build log commands found lines in a log of that day.
- The generated Info.plist of one app has the two keys that XcodeGen adds.
- The Xcode 27 requirement comes from Apple's system requirements page. The
  April 2027 rule comes from Apple's answer to an upload.
- `-parse-as-library`: one file with `@main` gave an error with no flag and
  passed with it.

Carried from the version of August 2026, with no new test:

- The notes on the Xcode install and the platform download.
- `MissingBundleExecutable`.
- The pairing steps.
- The notes on binary frameworks.
- The SwiftUI code that compiles for macOS.
- The Bluetooth note.

## Corrections ledger

Newest first. Read it before you change a rule above.

- **2026-12-30, sideloads.** Was: a free personal team signs for 7 days, and a
  new build each week keeps an app in operation. Falsified by: the paid program
  since September 2026 (a profile lasts one year), and Alex's TestFlight rule
  of 2026-10-06. Now: TestFlight for each app in the manifest, and `refresh.py`
  by hand for the others. Lesson: monitor the 90-day life of a TestFlight
  build.
- **2026-12-30, typecheck.** Was: `swiftc -typecheck Sources/**/*.swift` checks
  an iOS source tree. Falsified by: that command uses the macOS SDK, and it
  gives an error for `import UIKit`. Now: `xcrun --sdk iphoneos swiftc
  -typecheck -target arm64-apple-ios26.0`. Lesson: name the SDK and the target
  in each compiler call.
