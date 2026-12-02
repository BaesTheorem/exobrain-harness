# shortform

Tools for research on short-form video channels (TikTok first). They read public data only, with no login.

## tiktok-scan

```
bin/tiktok-scan profiles HANDLE [HANDLE ...] [--limit 1000]
bin/tiktok-scan report [--match REGEX] [--sort views|ratio] [--top 40]
bin/tiktok-scan comments VIDEO_URL_OR_ID [...] [--max 300]
```

- `profiles` saves the public video list of each account (views, likes, comments, shares, saves, date, caption) and its follower count.
- `report` prints the median and the 90th percentile of views for each account. Then it ranks the videos that have a regex hit in the caption, by views or by views divided by the account median. The default regex finds AI-risk captions. It also writes `data/report.csv`.
- `comments` saves the public comment text of each video. It keeps the text, the like count, the reply count and the time. It drops usernames and user ids.

## Data sources

| Data | Source |
|---|---|
| Video lists | yt-dlp's TikTok flat playlist |
| Follower counts | The JSON embedded in the profile page |
| Comments | `/api/comment/list/`, the endpoint that TikTok's web app calls |

On 2026-12-01, yt-dlp could not read TikTok comments, hashtag pages or search. TikTok's discover pages redirected to the home page, and its search endpoint returned 403.

## reel

```
bin/reel build RAW --hook "TEXT" [--out OUT.mp4] [--terms "names, jargon"] [--no-cut]
bin/reel sheet VIDEO [--n 12]
```

`build` turns a raw phone take into a finished vertical video: crop to 1080x1920 at 30 fps, cut silence with auto-editor, time each word with whisper.cpp (large-v3-turbo), burn in captions and a hook box, normalize loudness to -16 LUFS, and write OUT.mp4, OUT.srt and OUT.txt. The captions are PNGs drawn with Pillow and laid over the video, because this machine's ffmpeg has no libass or freetype. `sheet` makes a contact sheet for a quick look.

## Posting through Buffer

Posting uses Buffer's official CLI (`npm install -g @bufferapp/cli`), not a script in this folder. The CLI reads `BUFFER_API_KEY` from the environment. Keep the key in the gitignored root `.env` and export it for each command. Buffer has no upload endpoint, so each video must be at a public, direct HTTPS URL until the post publishes. `bin/media-host put FILE` uploads a file to a Cloudflare R2 bucket under a random name and prints its public URL. `media-host setup` makes the bucket once, turns on its r2.dev URL and deletes objects after 30 days. Its credentials go into the root `.env` through the repo-level `bin/env-set` (hidden prompt). The `/social-media` skill has the procedure.

## Data folder

`data/` is gitignored because it holds third-party content (other people's comments and captions). To get the data again, use the `profiles` and `comments` subcommands.
