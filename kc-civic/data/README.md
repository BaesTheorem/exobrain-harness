# kc-civic/data

Gitignored runtime data. Safe to delete except `lens.md` and `speaker.md`.

| Path | What | Rebuild |
|---|---|---|
| `state.json` | Calendar sync hashes, event ids, prep records, EDC cache | Delete it and the next sync re-matches calendar events by their `kccivicId` key; nothing duplicates. |
| `packets/` | Per-meeting agenda packets (agenda text, attachments, page snapshots, `summary.json`, `claude.log`) | Rebuilt by `kc-civic prep KEY --force`. |
| `lens.md` | Alex's policy lens that the prep run reads to rank agenda items | Personal; not in git. Without it, `prep.py` writes a neutral default lens into each packet. |
| `speaker.md` | Who signs the testimony drafts of georgist-watch. It starts with the lines `name: ...` and `neighborhood: ...`, then an empty line. The rest is free text: the facts that a letter can say about the person, and one real letter as a sample of the style. | Personal; not in git. Without it, each draft has `[your name]` and `[your neighborhood]`. |
| `georgist/items.json` | One object for each item that georgist-watch tracks: facts, readings, history, the testimony draft, the owner's position | `georgist-watch backfill --since <date>` finds the items again and reads them again, which costs model calls. The owner's positions come back from the vault notes. |
| `georgist/seen.json` | The sort result of each record | Rebuilt by the same backfill. Without it, each record is sorted again. |
| `georgist/state.json` | Cursors, the last good pass, agenda cache, reminders that went out, the queue of board papers | Delete it and the next pass looks back eight days. Old reminders can go out again. |
| `georgist/runs.jsonl` | One line for each run. The heartbeat check reads its age. | Not necessary. |
| `georgist/files/` | Text of the papers that a run read | Rebuilt on demand. |
