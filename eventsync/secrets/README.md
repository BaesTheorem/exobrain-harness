# eventsync/secrets

Sign-in material. Everything here except this file is gitignored, and each file has mode 0600.

| File | What it is | How to make it again |
| --- | --- | --- |
| `lesswrong.token` | The `loginToken` cookie of lesswrong.com. It is the whole account | Sign in to lesswrong.com in Chrome, then `eventsync auth lesswrong` (or `eventsync auth lesswrong --paste` and paste the cookie's value) |
| `eaforum.token` | The `loginToken` cookie of forum.effectivealtruism.org | The same, with `eventsync auth eaforum` |

The Meetup sign-in is not here: the Meetup lane uses `meetup/secrets/` through the meetup CLI.
The Facebook sign-in is in the browser profile under `data/profiles/facebook/`.
