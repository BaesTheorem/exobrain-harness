# mist-image

MIST's text-to-image CLI. One file, pure Python stdlib (no installs). Generation
runs on a cloud GPU, so nothing touches this 8GB machine's RAM.

```
mist-image/bin/mist-image "a foggy harbor at dawn"
mist-image/bin/mist-image "a red fox in snow" -o fox.png --size 1024 --seed 42
mist-image/bin/mist-image "wide cinematic vista" --width 1344 --height 768 --open
```

- Default output dir: `mist-image/gallery/` (gitignored). The MIST Console
  renders these inline (it serves the harness root via `/file`, so no Console
  restart is ever needed) and you download the keepers from the lightbox.
  Override with `--dir`, `$MIST_IMAGE_DIR`, or a full path in `-o`.
- `stdout` is the saved path only (so callers can capture it); logs go to stderr.

## Reference / identity-preserving generation (`--ref`)

Keep a specific character, face, or style across new poses instead of describing
it in words. Pass up to 4 reference images and address them as `image 0`..`image 3`
in the prompt. Uses **FLUX.2** on Cloudflare Workers AI (needs `CF_ACCOUNT_ID` +
`CF_API_TOKEN`); references are auto-resized under 512px via `sips`.

```
mist-image/bin/mist-image "full-body shot of the character in image 0, standing" \
    --ref face.png -o out.png --width 768 --height 1152
```

For MIST's own avatar see [`REFERENCE-FACE.md`](REFERENCE-FACE.md). The Workers AI
safety filter false-flags some seeds even on wholesome prompts; the CLI auto-retries
with fresh seeds before giving up.

## Edit a picture and keep the rest (`mist-image-edit`)

An image model redraws the full picture when it edits. `mist-image-edit` asks
FLUX.2 dev for that redraw (the plate) and finds where the plate differs from
the source. It takes the plate only there. All other pixels are the source's own.

```
mist-image/bin/mist-image-edit photo.png "remove the people in the background" -o clean.png
mist-image/bin/mist-image-edit art.png "erase everyone but the hooded figure, fog where they were" \
    --keep-point 512,450 -o solo.png --overlay check.png
```

- `--keep-point X,Y` keeps one subject: the figure around that pixel and a thin
  band of its background (`--halo`). The plate supplies all other pixels.
- `--overlay` writes the source with the replaced area in red. Examine it: an
  object that the plate did not remove is not red.
- `--plate` composites a redraw that you have, and sends nothing to the model.
  `--save-plate` keeps the redraw.
- The tool matches the plate's tone to the source along the seam, then blends
  across `--feather` px.
- The log line gives the percentage of pixels that are the same as the source
  and the measured offset of the plate.

An object on a smooth background (fog, sky, a wall) does not need the model.
`--erase` removes it locally, so it uses no quota:

```
mist-image/bin/mist-image-edit art.png --erase "256,634 300,642 384,663 349,682 278,661" \
    -o out.png --overlay check.png
```

- The points are the outline of the object in source pixels. Make the outline
  approximately 3px loose where the object touches the background. Make it exact
  where the object touches something that must stay.
- The tool refills the outline and the background within `--reach` px of it
  (default 30). The fill takes its color and its slope from the background only.
  Then it gets the grain of the background that is adjacent.
- `--background X,Y` gives the tool a background pixel. Use it when the overlay
  shows that the tool refilled the wrong area.

The script needs numpy, Pillow and scipy. `uv` supplies them from the script
header. The tests are in `tests/test_mist_image_edit.py`.

Measured on 2026-11-30:

- FLUX.2 dev accepted a 1024px reference image, and its output aligned with the
  source with an offset of 0px. With a 480px reference image, parts of the
  picture had an offset of up to 5px.
- The output filter of klein-9b stopped all 8 calls for one fantasy fight scene.
  One of the calls had a neutral prompt. FLUX.2 dev returned the edit.
- One 1024px edit with FLUX.2 dev at 18 steps costs about 4,050 neurons on
  Cloudflare's price list. The free plan gives 10,000 a day, which pays for two
  edits. The limit resets at 00:00 UTC. The tool prints the cost before the call.
- `mist-image --ref` sends 480px reference images by default. `--ref-size 1024`
  sends a larger image, and `--ref-size 0` sends the image with its dimensions unchanged.

## Keys (one-time, required)

The genuinely keyless image APIs are gone as of mid-2026. Pick one free key and
drop it in the **harness `.env`** (gitignored) -- the CLI reads it automatically,
including from scheduled/launchd calls.

**Pollinations (fastest, one token):**
1. Sign in at https://auth.pollinations.ai and create a token.
2. Add to `.env`: `POLLINATIONS_API_KEY=...`

**Cloudflare Workers AI (more reliable; the free plan gives 10,000 neurons a day, about 7 klein-9b images at 1024px; FLUX.1-schnell fallback):**
1. Free Cloudflare account → note your Account ID.
2. Create an API token with the **Workers AI** permission.
3. Add to `.env`: `CF_ACCOUNT_ID=...` and `CF_API_TOKEN=...`

`--backend auto` (the default) uses Cloudflare when its keys are present,
otherwise Pollinations. Force one with `--backend pollinations|cloudflare`.

## Keys are never committed

Keys live only in the gitignored harness `.env`. This directory ships the code,
not the secrets.
