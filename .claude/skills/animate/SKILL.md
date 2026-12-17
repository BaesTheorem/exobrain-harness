---
name: animate
description: "Make hand-painted 2D animated videos and music videos in code: p5.js + p5.brush watercolour, the Clawd character rig, rendered frame by frame in headless Chrome, optionally synced to a song MIST generated. Use when Alex says 'animate', 'make an animation', 'animated video', 'music video', 'cartoon', 'make a video of Clawd', 'animate this song', 'a video like the P(doom) one', or wants a short animated clip, loop or GIF-style piece. Also for 3D animation, a lit 3D shot or product orbit, VFX, smoke/fire/particle or rigid-body simulation, motion graphics and animated titles, and anything that names vork (the 3D/VFX renderer; this skill says when to use it and loads the vork skill)."
metadata:
  kit: "~/Documents/claude-animation (fork of JohnHeibel/ClaudeAnimationBase, MIT; upstream remote = upstream)"
  guide: "~/Documents/claude-animation/ANIMATION_GUIDE.md (rules, workflow, full API)"
  song_sync: "~/Documents/claude-animation/bin/song-sync (uv + librosa)"
  reference_video: "github.com/JohnHeibel/PDoomVideo (156 s, 9 chapters, parallel subagents)"
---

# /animate

Videos are code. Each frame is a pure function of time `t`, painted with p5.brush in `studio.html`, captured by `render.mjs` through headless Chrome, and encoded with ffmpeg. There's no video model involved: Opus writes the scenes, renders contact sheets, looks at them and fixes what it sees.

**Read `~/Documents/claude-animation/ANIMATION_GUIDE.md` before writing any scene code.** It is the spec: the rules (handmade medium, no text, something happens in every shot, transitions at every seam), the storyboard format, the review loop and the whole API. This skill covers only how the kit fits into MIST.

## When MIST herself is in the video

Her form is the crystal pack, not a p5.brush drawing: `~/Documents/mist-anims` (see the Design section of CLAUDE.md). Take a clip from `dist/webm/<look>/<anim>.webm` (VP9 with alpha) and composite it over the rendered frames with ffmpeg (`overlay` filter, or `-filter_complex "[0][1]overlay=x:y"`), or for a standalone MIST piece skip this kit and write the scene in `src/anims.js` there. New moods or poses go into that repo so they stay on model.

## Performance on this Mac

On the M1 Air's Metal GPU (`--use-angle=metal`) frames take about 100–275 ms each, so an 11 s clip renders in about a minute. That is well inside the guide's 2.5 s/frame budget, so the watercolour fills can stay. RAM is the tighter limit on 8 GB: keep `--workers` at 2–3 for `--frames`.

## Workflow

1. **Project.** Each video gets its own scene file, `src/scenes/<slug>.js`, and its script tag replaces `demo.js` in `studio.html`. For anything bigger than a one-off, branch the kit (`git checkout -b video/<slug>`) so `main` stays a clean base that can pull from `upstream`.
2. **Music (optional).**
   - Generate a song with `/music` (MIST Studio on :5032 or `mist-music gen`). **Set the BPM explicitly** in the request. Tempo detection on the finished audio is unreliable, and a tempo you chose yourself is ground truth.
   - Copy the song into `assets/`. Audio there is gitignored.
   - `bin/song-sync assets/song.mp3 --bpm=<bpm>` writes `duration`, `bpm`, `offset` (first beat) and `audio` into `src/config.js`. For a song you didn't generate, run it without `--bpm` first. It prints three tempo candidates, and the true one may not be first (on P(doom) it came third). Pick by counting beats against the audio.
   - Lyrics: run the `lyrics-video/` alignment (`/music` skill, whisper + `build_ass.py`), then pass `--lyrics=<work>/timings.json` to get `LYRICS` cue times in `src/lyrics.js`. Use them to act each line and cut on it. The kit's rule is no on-screen text; a karaoke bar is a deliberate exception, and only when Alex asks for one.
3. **Storyboard first.** Write `STORYBOARD.md` in the guide's format (logline, world, motif, arc, shots with timed reads) and check it against the guide's checklist before writing code. For a music video, give each musical phrase its own shot and put the cuts on bar lines.
4. **Build and review, one shot at a time.** Use `--sheet` for the shape of a shot, `--strip` for every frame of a move or transition, and `--crop` for faces. Read every image. This review loop is what makes the result good, so do the full budget the guide asks for.
5. **Parallelise long pieces.** For videos over roughly 30 s, follow the P(doom) pattern:
   - write a chapter brief like its `ANIMATION_GUIDE.md`;
   - give each chapter file to a subagent, each running its own sheets;
   - the subagents only touch their own files, and shared files belong to the orchestrator.
   Run the subagents in the foreground: skill-heavy agents in the background fail without reporting it.
6. **Render.** Short pieces: `node render.mjs --clip --out=out/video.mp4`. Long ones: `node render.mjs --frames --workers=3`, which can resume, then `node render.mjs --encode --audio=assets/song.mp3`.
7. **Sound effects.** Every cartoon needs them, so do this by default.
   - Write `src/scenes/<slug>.sfx.json` with cue times taken from the scene's own constants (`beat(n)`, landing times, and so on). For things driven by physics, compute the hit times with the same formula the scene uses, like the goo splats in `video/dungeon`.
   - Sources, in order: Kenney's CC0 audio packs (kenney.nl: RPG Audio, Impact Sounds, Sci-Fi Sounds, Digital Audio, Interface Sounds; scrape the `.zip` link from each asset page), then UI SFX (CC0), then the mixer's built-in synths (`slide`, `whoosh`, `bubbles`, `tweet`, `hum`). Copy only the files you use into `assets/sfx/` and keep the license alongside them.
   - `bin/sfx-mix <sheet> --video=out/<slug>.mp4 --out=out/<slug>_sfx.mp4` mixes and muxes without re-rendering the frames.
   - You can't hear the mix, so measure it. Render the effects alone (set `music` to null) and look at the waveform: a solid block is a sustained tone that's too loud. Compare `ebur128` loudness for effects alone against music alone and keep them within about 2 LU; the first dungeon pass had effects 5.5 LU over the music. Check the final file's true peak is below 0 dBFS.
8. **Deliver.**
   - Copy the MP4 to `~/Documents/Exobrain harness/tmp/video/<slug>.mp4` and embed it as `![<title>](<that raw path>)`. The Console plays videos from under the harness; don't percent-encode the path.
   - Use a new filename for each version.
   - Credit a Kevin MacLeod track per the CLAUDE.md music rule.

## Abstract and mathematical videos (luminous 3D)

For a geometric or mathematical piece, the p5.brush look is the wrong medium. Write a three.js page instead
and render it through the same `render.mjs`: `node render.mjs --page=<page>.html` (the page defines
`window.ready`, `renderAt`, `renderSheet`, `gpuInfo` and `DUR`), and pass review switches with
`--query=nobloom=1&tm=none`. The worked example is branch `video/descendendo` (`descendendo.html`,
`src/descendendo/scene.js`, `vendor/three-geo.bundle.js` with EffectComposer, UnrealBloomPass and Line2).

- **Sync to the performance, not to a detected beat.** For a pianokit piece, export every performed note with
  its time in the MP3 (`--notes-json` in `mist-music/piano/descendendo_ascendit_piano.py`) and draw from that.
- **One mapping, morphed.** Put every element through one position function with a few continuous
  parameters, and make the chapter transitions a change of those parameters. Then every transition is exact.
- **Keep the camera heading continuous.** Interpolating an azimuth between chapters that differ by more than a
  turn spins the camera through the transition. Carry one heading across the whole film.
- **Speed:** about 32 ms per 1080p frame with bloom on 2 workers, so a 4:19 video at 60 fps renders in about 9 minutes.

## vork: 3D, VFX, simulation and 2D motion graphics

Consider `vork` for every animation request, next to p5.brush and three.js. It is a headless GPU
renderer (`~/.local/bin/vork`, v0.9.2 since 2026-12-17, source-available research preview, free
for commercial work). A scene is one JSON file. Use it when a shot needs:

- physically lit 3D: glTF models, area lights, shadows, depth of field, custom Slang shaders;
- simulation: rigid and soft bodies, smoke and fire, particles (`vork help sim`);
- 2D motion graphics: titles, lower thirds, captions timed from cues, animated charts, with sound
  (`vork help 2d`, `captions`, `sound`);
- an element with alpha to composite over p5.brush or three.js (`.mov` output keeps alpha).

Procedure:

1. Load the `vork` skill. It is vork's own authoring skill, linked from the installed release
   (`.claude/skills/vork` points into `~/.local/lib/vork/skills/vork`), so it matches the binary.
2. Start with `vork help` and `vork help TOPIC --all`. Use `vork init`, `vork check` and
   `vork ask` (it gives screen bounds of a node) before a full render.
3. Examples: quickstart scenes are in `~/.local/lib/vork/examples/`. The full set (murmuration,
   product orbits, walks, VFX, water) is the clone at `~/Documents/vork-examples`
   (`git pull` it after an upgrade). Copy an example before you run its `generate.py`.

Facts for this Mac:

- **Speed on the M1 Air (0.9.2):** a 720p `std/final` clip of the quickstart camera move took 15 s
  for 8 frames (approximately 1.9 s per frame, 220 MB peak), and a 640x480 still took 12 s.
  A new shader program adds 20 to 30 s of compile time on its first render. A full showcase
  scene is much slower: Lamplighter (`stylized/lamplighter`) took 2:46 to generate and 102 s for
  one 960x540 `std/final` still (1 GB peak). Thus a 30 s film of that density is approximately
  20 hours on this Mac; render showcase-class shots on a cloud GPU or keep the scene small.
- **The showcase examples assume `std/path`.** With `--profile std/final` they render, but the
  fog volumes do not show, so judge the look of a volume-heavy shot on a stronger machine.
- **No `std/path` on the M1.** The M1 has no hardware ray tracing. The path-traced black-hole
  example took more than 3 minutes for one 320x180 frame. Use `std/previs` for blocking and
  `std/final` for delivery (`std/draft` is now an alias of `std/final`).
- **Scenes from 0.1.0 can fail.** `render.display` became `composition.view`, and profile
  `"level"` became `"base"`. `vork help upgrade --all` gives each change and its rewrite.
- **Upgrade:** download `install.sh` from the newest GitHub release (`voyager-so/vork`) and run it
  with `VORK_NO_MODIFY_PATH=1`. Move the old `~/.local/lib/vork` aside first, because the
  installer refuses a folder that it did not write. Read the new LICENSE: each version has its
  own terms, and later versions can be paid.

## Silhouette films (shadow and light)

For a serious piece where light carries the story, start from branch `video/uplift` (`uplift.html`,
`src/uplift/`, `DESIGN.md`, `CHAPTER_BRIEF.md`). It uses three.js silhouettes against shader skies, the
rigged CC0 cast posed with the Universal Animation Library clips, and bloom on lights only.
`CHAPTER_BRIEF.md` is the brief to give chapter agents, and it records these lessons in full.

- **Camera heights are above the ground** (`gcam`). With an absolute height on rolling terrain the
  camera goes under the ground, and the sky shows through it as a pale band.
- **A silhouette reads only against the sky or a light.** Keep the camera low so that subjects stand
  above the horizon, and give each fire a light pool on the ground.
- **Stars draw in the opaque pass right after the sky dome** (`transparent: false`, additive blending,
  `renderOrder` -9). As transparent objects they draw over every silhouette.
- **Close-ups:** use a long lens (fov 15 to 24) from 2 to 3 m, with the subject in profile against the
  sky. To put hands on a task (striking flint, typing), use two-bone IK over a clip.
- **Trap errors per shot** (a broken shot draws a red sky). Then a chapter agent's bug cannot stop
  the other chapters from rendering.
- **Storyboarding a song whose lyrics cannot enter the chat:** a separate `claude -p --tools ""` call
  writes a summary of each line with no quotes. Mask every 3-word run it shares with the lyrics, and
  read only the masked summary. Before a commit, test the staged files for 4-word runs from the lyrics.
- **Cost:** the 28-shot "Uplift" animatic took about an hour, with two Sonnet chapter agents in
  parallel. The full 3-minute render at 720p took 2 minutes (26 ms per frame).

## Kinetic typography (the lyrics are the picture)

For a lyric video where the type is the whole image, start from branch `video/spark`
(`spark.html`, `src/spark/`, `DESIGN.md`): a Canvas2D page through `render.mjs --page`, with
stacked rows fitted to the width, type that changes color over each shape it crosses, and
weight that follows the vocal stem.

- **Lyrics of a song we do not own never enter the chat or git.** They live in the
  gitignored `private/<slug>/` folder. `bin/lyrics-fetch` (LRCLIB), `bin/audio-features`,
  `bin/lyrics-align` (mist-vid's MMS_FA forced aligner plus `bin/lyrics-repair.py`) print
  numbers only. Wrap every command in `bin/lyricguard -- ...`. `private/README.md` lists the
  rebuild steps.
- **Review layout on the masked timeline,** where each word is a placeholder of the same
  length. The page loads it unless `--query=real=1` is passed. Never Read a frame rendered
  with the real words. Check the real layout with numbers instead:
  `node bin/page-eval.mjs --page=spark.html --query=real=1 "window.audit()"` (safe area,
  screen time per word, contrast).
- **Forced alignment beats Whisper for word starts.** On Spark, MMS_FA starts sat on the
  vocal onsets (onset profile peak at 0 ms, 2.3x the random-time control). Whisper word
  times peaked 50 ms late, and the LRC line times led the voice by 0.3 s. Where lines run
  together, the aligner can give a line's first word to the previous line's tail;
  `lyrics-repair.py` fixes the side that the LRC time says is wrong.
- **Prove sync from the encoded file:** `bin/av-sync-check out/x.mp4 private/<slug>/mix.wav
  private/<slug>/cuts.json` (audio lag in samples, cut frames against intended times).
- `bin/song-sync --lyrics` writes lyric text to `src/lyrics.js`, which is gitignored. Use
  `git add -f` only for public domain lyrics or lyrics we wrote.

## Gotchas

- `npm install` once per fresh clone. If it's missing, render.mjs dies with `ERR_MODULE_NOT_FOUND: puppeteer-core`.
- Frames render in parallel and out of order. No `Math.random()` and no state carried between frames: use `hash(i)` and the kit's seeded helpers.
- The renderer never plays audio, so test runs are already silent. Show results through the Console embed; don't `open` them in a player that starts playing out loud.
- Headless Chrome here uses the real GPU, not the `--headless=new` screen-flash path that `/browser-render` warns about.
- Pull kit fixes with `git fetch upstream && git merge upstream/main` on `main`.
- **`out/frames` is shared by every video, and `--frames` resumes.** Leftover frames from an older video count as "already done" and get encoded into the new one. Before the first `--frames` run of a new video, empty `out/frames`. The harness disk hygiene job removes any `out/frames*` dir under `~/Documents/claude-animation*` once its newest frame is 14 days old; frames are functions of time, so `--frames` makes them again. A crash mid-render (`TargetCloseError: Target closed`) is fine: run the same command again and it renders only the missing frames.
- **Music played with rubato:** set `PROJECT.beats` to the time of every beat (pianokit writes them to `<slug>.timing.json`), so idles and `pulse()` follow the performance, and put every cut on `BAR(n)`-style times computed from that list.
- **Parallel Opus chapter agents use up the account's session limit in about an hour.** When an agent dies without a report, check for a 429 first. For long pieces, give the well-specified chapters to Sonnet agents.
- **Run song-sync on the trimmed excerpt you'll use, not the full track.** On "Carefree" the full-song offset came out 0.38 s off. song-sync scans the beat phase against onset energy and prints how much stronger the beat is than the half-beat. Under 1.25x, check the offset by hand. For Kevin MacLeod tracks the true BPM is in `https://incompetech.com/music/royalty-free/pieces.json` (`bpm` field).
- **A sheet showing the kit's placeholder (a smiling Clawd on blank paper) means the scene file threw.** Run `node --check src/scenes/<slug>.js`.
- **Match the effective size across cuts** (`u × zoom`) and end a moving thing's path in shot A where shot B picks it up on screen. Otherwise a cut on action reads as a jump.
- Wand or prop tips: compute the world point from the rig's arm transform (see `tipPt` in `video/dungeon`'s scene) so spells leave from the tip, not near it.
- Pigment mixing catches more than glows. A cream dust puff painted over Clawd turned purple, so draw effects that sit behind a character before `clawd()`.
