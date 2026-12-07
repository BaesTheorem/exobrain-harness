# eventsync

The Kansas City Rationality and EA events are written on Luma. This tool copies them to
Meetup, LessWrong, the EA Forum and the Facebook Page. It also corrects a copy when its event
moves, and it removes a copy when its event is cancelled. It replaces `bin/luma-to-meetup`,
which could only make new copies.

```sh
eventsync/bin/eventsync plan      # read everything, print the difference, write nothing
eventsync/bin/eventsync apply     # do it
eventsync/bin/eventsync status    # each event and its mirrors
```

A copy of an event on a platform is a "mirror" in this tool.

## How one run works

1. Read the public Luma calendar feed to the last page. No Luma login is used.
2. Read what each platform holds.
3. For each event that has a mirror: correct the time and the venue if they are different.
   Send a new title or text only if nobody edited the mirror by hand.
4. For each mirror of an event that left the feed: read that event from Luma by its id. If
   Luma answers `event-deleted`, remove the mirror. If not, report it and change nothing.
5. For each event without a mirror: look for one on the platform (by the Luma link in its
   text, then by title and start). If there is none, make a draft, read it, and publish it.
6. Send one digest if something was done or is new to report.

`plan` and `apply` are the same code. `plan` works on a copy of the ledger, and each write is
replaced by its expected result.

## Rules

| Rule | Cause |
| --- | --- |
| Luma is the only source | One record. No mirror goes back into Luma |
| A feed error or an empty feed stops the run | A read that is not complete looks like many cancellations |
| A cancel must have Luma's `event-deleted` answer. Two cancels for each run at most | A removal cannot be undone, and members who sent an RSVP see it |
| Time and venue: Luma wins. Title and text: a hand edit stays | Members go to the time and venue that they read |
| A venue that is not in `venues.json` holds the event | An incorrect address sends members to an incorrect venue |
| A mirror that left its platform is not made again | A person removed it |
| A platform error stops that lane for the run. Two runs with an error stop it until `probe` | A platform that refuses is left alone |
| A network failure (timeout, DNS) never stops a lane. It sends a notification only after 12 hours | A short outage clears at the next run, so it is not worth a banner |

The docstring of each module has an `INVARIANTS` block with the rules for that module.

## The platforms

| Platform | How it writes | Sign-in | Who gets a notification |
| --- | --- | --- | --- |
| Meetup | `meetup/bin/meetup` (this repo), as a subprocess | `meetup auth import` | New time or new venue: the members who sent an RSVP. Removal: not measured, and the digest gives the RSVP count. Publish: no group mail. Announce (one time, event 14 days out or less, 15 minutes apart): the whole group, on-site and by email or push as each member's settings allow |
| LessWrong | GraphQL, `createPost` and `updatePost` | `eventsync auth lesswrong` | Publish: the group's subscribers, and the users who set a notification radius that includes the venue. New time or venue: each person who sent an RSVP |
| EA Forum (switched off in `config.json` since 2026-11-29) | The same client, through the site's bot host | `eventsync auth eaforum` | The same |
| Facebook Page | The Chrome browser through patchright, one new event a day | `eventsync fb login`, by hand | Not measured |

LessWrong and the EA Forum get a mirror when the event is 14 days away or less. Each run makes
one new mirror at most on each of the two sites. On Facebook a weekly series is one repeating
event, and a single event goes up 60 days before its date.

## Commands

| Command | What it does |
| --- | --- |
| `plan`, `apply` | See above. `--target meetup` limits a run to one platform |
| `run --notify` | The command that launchd starts. It does a plan or an apply, as `"mode"` in `config.json` says |
| `status [--all]` | The ledger: each event, each mirror, each lane |
| `adopt [--apply]` | Connect each mirror that is there to its Luma event. Nothing changes on a platform |
| `cancel EVT --apply` | Remove the mirrors of an event that left Luma with no cancel answer |
| `link EVT TARGET ID` | Connect one mirror to a Luma event by hand |
| `release EVT TARGET` | Remove one connection from the ledger, and the next run looks for the mirror again |
| `probe [TARGET]` | One read of a lane. A stopped lane that answers starts again |
| `auth lesswrong`, `auth eaforum` | Read the site's login token from Chrome (or `--paste`) and check it |
| `fb here`, `fb login`, `fb check`, `fb explore` | Setup of the Facebook lane (see below) |
| `fb create EVENT [--submit]` | Run the scripted Facebook steps for one event with a person present. Without `--submit` it fills the form, checks each field and saves a screenshot. With `--submit` it then presses "Create event" and records the new event in the ledger |
| `fb cancel EVENT [--submit]` | Cancel one Facebook mirror from the ledger (a series by its title). Without `--submit` it opens the cancel dialog, checks it, records its controls and closes it. With `--submit` it confirms, then reads the event page again for the cancelled state |
| `fb edit EVENT` | Open the edit form of one Facebook mirror, record its controls, and close it. It changes nothing: changes go through the scheduled runs |
| `fb drive [--submit]` | A supervised session on the Facebook event form. It takes one step at a time from files in `data/fb-drive/`, and it refuses a submit control unless `--submit` is given |

## Setup

```sh
cp eventsync/com.exobrain.eventsync.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.exobrain.eventsync.plist
```

launchd starts the tool at 9:40, 13:20 and 17:50. With `"mode": "plan"` in `config.json`, a
run changes nothing, and its digest says what an apply run will do. Set `"mode": "apply"` to
let it write. `"apply_after"` holds an instant: from that instant the schedule applies with no
other change, which makes a plan-only trial end by itself.

Forums: sign in to the site in Chrome, then run `eventsync auth lesswrong` and
`eventsync auth eaforum`. See `secrets/README.md`.

Facebook, in this sequence:

1. Run `eventsync fb here` on each network the lane may use (the home router and the iPhone
   hotspot). The lane operates only on those networks, with the VPN off. Each run adds one network.
2. Run `eventsync fb login`. A Chrome window opens on the lane's own profile. Sign in, change
   to the Page, and close the window. No window opens after this step.
3. Run `eventsync fb check`. It loads one page with no window and shows if the profile is
   signed in.
4. Run `eventsync fb explore`. It records the controls of the Page's event form and sends
   nothing. The docstring of `evsync/facebook.py` has what the form looked like on 2026-11-29.
5. Run `eventsync fb create "TITLE"` for one event. Look at the screenshot. Then run it with
   `--submit`, and look at the event on the Page.
6. Set `"enabled": true` for `facebook` in `config.json`. The schedule then makes one new
   event a day, on a run that is on a known network, off the VPN and between 10:00 and 19:00.

The session must be the Page, not the personal profile. If the host line of the form shows
the personal name, use the account menu's "Switch to" control one time. The lane's profile
keeps that choice.

## Add a venue

Add an entry to `venues.json` with the Google `place_id` that Luma has for the venue. Examine
the street address on Google first. For Meetup, find the venue id with `meetup venues NAME`.
Examine that address too, because some of Meetup's venue records have an incorrect address.
Do not add a private address: this repo is public. An event at a private address goes in
`skip_slugs` in `config.json`.

## When a lane stops

`eventsync status` shows each lane and its last error.

| What you see | What to do |
| --- | --- |
| `lane stopped ... no login token` | Sign in to the site in Chrome, then `eventsync auth TARGET` |
| `meetup ... HTTP 403` | Read "The empty 403" in `meetup/README.md` |
| `Facebook lane stopped at ...` | Open Facebook in your usual browser and look. Do not start the lane again until the account is correct again. Then `eventsync probe facebook` |
| `held ... not in venues.json` | Add the venue (see above), or correct the venue on Luma |
| `held ... did not match Luma` | Open the mirror, correct or remove it, then `eventsync release EVT TARGET` |

## Tests

```sh
pytest tests/test_eventsync.py
```

The tests use fakes for each platform and for Luma. They test the rules of the engine, the
text of a mirror, the daylight-time change, and the calls that each adapter sends.

## Limits

- Online events are held, because no adapter can make one.
- Cover images do not go to Meetup or the forums.
- The Facebook lane is signed in, and a supervised session filled the whole event form as
  the Page with no submit (2026-11-29). The scripted steps that make an event are written from
  that session and have tests for their checks, but they did not run against the real form
  yet, and no event was submitted. The lane is off in `config.json` until one attended create
  is correct on the Page.
- On Facebook, a change on Luma (time, venue, and the title or text when nobody edited the
  mirror) goes through the host's edit form, and a cancel goes through the host's cancel
  dialog, one of the two a day (Alex, 2026-12-07). A series mirror is cancelled when Luma
  answers `event-deleted` for each of its dates ahead. Each control is found by an exact label
  from a short list in `evsync/facebook.py`. A label that is not there ends the step before
  any submit as a step for a person, with the page's controls recorded in `data/fb-trace/`.
  The labels were written before a supervised session saw the two forms, so run
  `eventsync fb cancel EVENT` and `eventsync fb edit EVENT` (no submit) first and correct the
  lists from the record.
- A series whose dates are not one unbroken weekly chain is held on Facebook (the form's
  Custom calendar is not scripted).
- The EA Forum lane is switched off. Its group page shows one shared organizer account, and a
  post with the group id from a different account was not tested.
