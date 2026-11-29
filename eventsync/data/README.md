# eventsync/data

Local state. Everything here except this file is gitignored.

| File | What it is | If it is lost |
| --- | --- | --- |
| `ledger.json` | Which mirror belongs to which Luma event, and what was last written there | Run `eventsync adopt --apply`. It links each mirror again by the Luma link in its text. Facebook links cannot be found again that way: add them with `eventsync link EVT facebook ID` |
| `actions.jsonl` | One line for each write the tool made | Nothing to rebuild. It is a record |
| `docs.json` | Cache of each event's text from Luma (20 hours) | The next run reads the text again |
| `plan-notified.txt` | The last plan that a plan-only run sent a digest for | The next plan-only run sends its digest again |
| `lock` | Held while a run is in progress | Made again by the next run |
| `profiles/facebook/` | The Chrome profile of the Facebook lane, with its sign-in | Run `eventsync fb login` and sign in by hand |
| `fb-trace/` | Screenshots from the Facebook lane (before and after each submit, and at each stop) | Nothing to rebuild |
