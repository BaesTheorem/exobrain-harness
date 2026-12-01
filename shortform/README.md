# shortform

Tools for research on short-form video channels (TikTok first). They read public data only, with no login.

## tiktok-scan

```
bin/tiktok-scan profiles HANDLE [HANDLE ...] [--limit 1000]
bin/tiktok-scan report [--match REGEX] [--sort views|ratio] [--top 40]
bin/tiktok-scan comments VIDEO_URL_OR_ID [...] [--max 300]
```

- `profiles` saves the public video list of each account (views, likes, comments, shares, saves, date, caption) and its follower count.
- `report` prints the median and the 90th percentile of views for each account. Then it ranks the videos whose caption matches a regex, by views or by views divided by the account median. The default regex finds AI-risk captions. It also writes `data/report.csv`.
- `comments` saves the public comment text of each video. It keeps the text, the like count, the reply count and the time. It drops usernames and user ids.

## Data sources

| Data | Source |
|---|---|
| Video lists | yt-dlp's TikTok flat playlist |
| Follower counts | The JSON embedded in the profile page |
| Comments | `/api/comment/list/`, the endpoint that TikTok's web app calls |

On 2026-12-01, yt-dlp could not read TikTok comments, hashtag pages or search. TikTok's discover pages redirected to the home page, and its search endpoint returned 403.

## Data folder

`data/` is gitignored because it holds third-party content (other people's comments and captions). To get the data again, use the `profiles` and `comments` subcommands.
