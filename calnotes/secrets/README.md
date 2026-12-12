# calnotes/secrets

Gitignored. Nothing here may be committed.

| File | What | Rebuild |
|---|---|---|
| `gcal-token.json` | Google OAuth refresh token, `calendar.events` scope | Copy `kc-civic/secrets/gcal-token.json` (same OAuth client and scope), or make a new one with `kc-civic auth-calendar` and copy it here |

The OAuth client id and secret come from the harness `.env` (`GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`).
