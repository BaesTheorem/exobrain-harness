# plan-watch

This watcher reads e-mail, iMessage and Discord every 15 minutes. When Alex and another person agree on a date and a time, it adds the plan to Google Calendar and sends one notification.

It was made on 2026-12-31, after a coffee was agreed by e-mail 28 minutes after the evening scan. The next scan was in the morning.

## How it works

1. Collect: It reads the conversations in which Alex wrote in the last 14 days.
2. Filter: It keeps a conversation only if it has a message that no earlier run judged, and if the text has a time or a day. When nothing is new, no model runs.
3. Judge: One model call for each group of six conversations, with no tools, labels each plan as agreed, moved or cancelled, and cites the messages.
4. Check and write: Code makes sure that the plan cites one message by Alex and one by the other side, that the weekday agrees with the date, and that the calendar does not have the plan. Then it writes the entry.

| Case | Result |
|---|---|
| New agreed plan | New entry. The notification names an overlap, if there is one. |
| Agreed change to an entry from plan-watch | The entry moves |
| Agreed change to any other entry | Notification only |
| Cancelled plan | Notification only. The watcher does not delete. |
| Date without a time ("Friday evening") | Nothing. The daily scans make a task for it. |
| Entry that Alex deleted | It stays deleted, unless the two sides agree again later |

## Sources and their limits

| Source | Read through | Delay before a run can see a message |
|---|---|---|
| E-mail | The local Inbox server, `127.0.0.1:5008` | None |
| iMessage | `imessage/imessage-reader.py json` (tapbacks included) | Up to 15 minutes (`imessage-sync`) |
| Discord servers | `discord/discord-digest.json` | Up to 30 minutes (`discord-digest`) |
| Discord DMs | The desktop app's cache (`discord/bin/discord-cache-messages`) | Until the app loads that chat again. A bot cannot read DMs, so a plan made there can be missed. |

## Commands

```bash
plan-watch/bin/plan-watch --dry-run                    # judge the new messages, write nothing
plan-watch/bin/plan-watch --as-of 2026-12-30T21:29     # replay an earlier moment, write nothing
plan-watch/bin/plan-watch --source email --conversation email:<thread id> --as-of <time>
```

Log: `~/Library/Logs/exobrain/plan-watch.log`. It holds conversation keys and times, not message text. Tests: `pytest tests/test_plan_watch.py`.

## Missed runs

State (`data/state.json`) holds the last judged message of each conversation, and it changes only after the calendar write. After a gap, the next run judges the messages since the last full run, to a maximum of 14 days. If a source, the network or the model is not available, the run exits with code 75 and the next run tries again. An alert goes out only after 24 hours without a full run.

## Install

```bash
cp plan-watch/com.exobrain.plan-watch.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.exobrain.plan-watch.plist
```
