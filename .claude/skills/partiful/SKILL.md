---
name: partiful
description: Partiful (partiful.com) for Alex's personal events and one-offs, on demand. Use when the user mentions Partiful, a Partiful invite or link, or wants to inspect Partiful events, RSVP, create or manage an event, invite or review guests, choose built-in posters, manage cohosts, or send a text blast on Partiful.
---

# Partiful CLI

Operate Partiful through the JSON-first `partiful` CLI. Load only the
reference needed for the current task.

## Start Here

1. Run `partiful doctor` before assuming authentication works.
2. Keep default JSON output for agent workflows. Use `partiful schema <command.path>` when exact parameters matter. There is no `--format` flag.
3. Add `--dry-run` to any remote mutation for a redacted preview with no remote write.
4. Without `--dry-run`, a remote mutation validates, performs required read checks, and dispatches once.
5. `events cancel`, `events delete`, `cohosts remove`, `cohosts revoke-invite`, and `cohosts link revoke` prompt on a TTY. Use `--force` only after approval, or `--no-input` to fail rather than prompt.

## Route by Task

| Task | Read |
|---|---|
| Login, auth status, credential resolution, or authentication diagnostics | [Authentication](references/authentication.md) |
| Output envelopes, global flags, schema discovery, errors, or safety flow | [CLI output and safety](references/cli-output-and-safety.md) |
| List, inspect, create, update, cancel, or delete events | [Events](references/events.md) |
| RSVP or express interest as an attendee | [RSVPs and interest](references/rsvps-and-interest.md) |
| List guests, resolve contacts, invite guests, or manage cohosts as a host | [Guests, invitations, and cohosts](references/guests-invitations-and-cohosts.md) |
| Browse built-in posters and apply poster IDs to events | [Posters and images](references/posters-and-images.md) |
| Draft, approve, or send a text blast | [Text blasts](references/text-blasts.md) |

Read multiple references only when a task crosses those boundaries.

## Universal Rules

- Event timestamps use RFC 3339. Event writes also require an IANA timezone such as `America/Los_Angeles`.
- Event descriptions are plain text, not Markdown.
- Never print authentication tokens. Do not expose phone numbers, email addresses, or Partiful user IDs in user-facing summaries.
- Guest lists are host-only. A `403` while attending but not hosting is expected.
- Contacts expose display names and shared-event counts, not email addresses or phone numbers.
- The CLI supports built-in poster IDs. Custom image upload is unavailable through the CLI.

## MIST rules (added by the harness, not upstream)

- Source: [KalebCole/partiful-cli](https://github.com/KalebCole/partiful-cli) v3.1.1, MIT (see `LICENSE`). The binary is at `~/.local/bin/partiful`. The `references/` files are upstream copies. To update, download the new release binary, check its checksum, and copy the new `skills/partiful/` files.
- Scope: Partiful is for Alex's personal events and one-offs, on demand only. It is not an eventsync lane, and no watcher or routine polls it. The KC Rationality and EA events stay on Luma.
- If `partiful doctor` reports missing or expired credentials, tell Alex to run `partiful auth login` in a terminal. It asks for his phone number and an SMS code. MIST cannot do this step.
- Text blasts, invites, RSVPs, cancels and deletes reach other people. Show the `--dry-run` preview to Alex and get his approval before the live call.
- Guest names that come back from Partiful are private. Do not commit them to any repo.
- When Alex accepts an invite, add it to the calendar as the `/calendar` skill specifies.
