---
name: game-dev
description: Game design and development partner -- auto-starts the Godot and Blender MCP tool hosts, then helps with mechanics, level design, balance, playtesting, and asset generation. Use when Alex mentions game design, game dev, a Godot project, Blender, Pocket Dungeon, level design, game balance, game feel, playtesting, a game mechanic, sprites/tilesets/3D assets for a game, or says "work on the game", "the game project", "let's build a game", "start the game tools".
---

# Game Dev

Design and build games with direct control of the running engine, instead of writing code blind and hoping.

## Start here, always

**Run the bootstrap before anything else.** Both MCP servers are hosted *by* their app: no app open, no tools. The script is idempotent, so running it when things are already up is free.

```bash
bash .claude/skills/game-dev/scripts/gamedev.sh start all      # godot + blender
bash .claude/skills/game-dev/scripts/gamedev.sh start godot    # just the engine
bash .claude/skills/game-dev/scripts/gamedev.sh status         # what's up right now
bash .claude/skills/game-dev/scripts/gamedev.sh stop all
```

`start` auto-detects the Godot project by walking up from the cwd, then checking one level down (repos often keep the project in a `game/` subdir). Pass a path as the third argument to override.

### Order matters: bootstrap BEFORE the session starts

The two servers attach differently, and it changes the startup order:

- **blender is on demand (since 2026-12-16).** It is not in the config. Run `mcp-lazy/bin/mcp-ondemand add blender` before `gamedev.sh start`. A Console chat restarts at its next message with the tools. Run `mcp-lazy/bin/mcp-ondemand remove blender` when the game work is done.
- **blender is stdio.** Claude spawns `uvx blender-mcp` on demand, so its tools are present regardless of whether Blender was open at session start. Start Blender whenever; only the *socket* needs to be up before a tool call.
- **godot-ai is HTTP.** Claude tries to reach `127.0.0.1:8000` once, at session start. If the editor was not already running, the server does not exist yet, the connection is dropped, and **no `mcp__godot-ai__*` tools exist for the whole session.** Starting the editor afterward does not backfill them.

So: **run the bootstrap first, then start or restart Claude Code.** If you are mid-session without godot tools, `start godot` then restart.

Do not trust `claude mcp list` here. It spawns a fresh connection check, so it happily reports godot-ai as Connected while the current session has none of its tools. The only real test is whether `mcp__godot-ai__*` tools exist in the session. To verify a server without burning a restart, speak JSON-RPC to it directly (HTTP POST to `127.0.0.1:8000/mcp`, or a stdio subprocess for blender).

## The toolchain

| Tool | Where | Port | What it gives you |
|---|---|---|---|
| godot-ai | Godot editor plugin | 8000 (MCP), 9500 (ws) | 43 tools: scene tree, nodes, scripts, signals, materials, animations, editor screenshots, in-editor test suites |
| blender-mcp | Blender addon | 9876 | 22 tools: scene/object info, viewport screenshot, `execute_blender_code`, Poly Haven, Sketchfab, Hyper3D Rodin, Hunyuan3D |
| mist-image | `mist-image/bin/mist-image` | none | Concept art, textures, UI mockups. Cloud GPU, never touches local RAM |
| mist-music | `mist-music/bin/mist-music` | none | Full songs, plus text-to-SFX for creature and foley sounds |

See [[project_gamedev_mcp_tooling]] for install details, ports, and the active project pointers.

## Working in Godot

The reason this setup exists: **textured GLBs segfault `godot --headless`**, so visual verification had no path. Driving the live editor sidesteps the dummy renderer entirely.

- Prefer `editor_screenshot` over reasoning about what the scene probably looks like. Look at it.
- The plugin ships an in-editor GDScript test framework (`McpTestSuite` under `res://tests/`, run via `test_run`). Prefer real suites over one-off `--test-*` CLI flags for anything you will run more than twice.
- `class_name` only registers after an editor scan, which a bare `godot --path` run never does. Use explicit `const X := preload(...)` instead.
- Grep test output for `SCRIPT ERROR` before diagnosing a hang: a GDScript parse error boots a silent empty scene that looks identical to a freeze.
- Mute every test run (`--audio-driver Dummy`) unless audio is the thing under test.

### Rendering with no window (screenshots and frame times while the Mac is in use)

A windowed Godot run activates itself at startup, even under `open -g`, and takes the keyboard from whoever is at the Mac. `~/Documents/duel-rpg/bin/godot-offscreen` avoids that: it loads a small library into Godot (`tools/offscreen/noactivate.m`, allowed by the official build's entitlements) that blocks activation and keeps the window off screen. The GPU still renders.

- The script must draw for itself. With no visible window Godot skips its own draw, so set `RenderingServer.render_loop_enabled = false`, disable the root viewport, render into a `SubViewport`, and call `RenderingServer.force_draw(false)` per frame. `game/look/offscreen.gd` in that repo wraps this, with `save_png` and `time_frames`.
- `game/look/contact_sheet.gd` renders every model of a kit on one labeled sheet. Use it to see a kit before a level uses it.
- Check focus did not move with `lsappinfo info -only name "$(lsappinfo front)"`, and list windows with `tools/offscreen/windows.js`.
- `godot --headless --path game --import` imported 360 textured Kenney GLBs with no crash (Godot 4.7.2), and headless scripts can load them to read sizes and animation names.
- GPU time from `viewport_get_measured_render_time_gpu` reads 0 on the Metal driver. Time frames by wall clock over many `force_draw` calls and read the image back before stopping the clock.
- On the 8 GB M1 Air the Mobile renderer drew a low-poly city scene in 5 ms at 2560 x 1600 with MSAA 4x. Forward+ took 18 to 23 ms for the same picture. Start flat-shaded projects on Mobile.
- A `blend_mul` material drew differently in Mobile and Forward+. Use plain alpha blending for ground darkening.

### Anime-style people and 3D creatures (worked out in `~/Documents/duel-rpg`, 2026-11-27)

Alex rejected chunky toy-kit people as too childish and asked for anime-style characters. The path that worked, all scriptable:

- **Characters:** VRM files from VRoid Studio, imported with the `godot-vrm` addon (MIT, use its HEAD commit, the `v2.1.0` tag is a subtree without the MToon shader). pixiv's nine beta sample models are CC0 and sit in `madjin/vrm-samples`. Each imports with a `GeneralSkeleton` in Godot's humanoid bone names and renders with MToon under the Mobile renderer.
- **Animations:** the free Standard part of the Quaternius Universal Animation Library (CC0, 43 animations, Unreal bone names). Give its `.glb.import` a `retarget/bone_map` under `_subresources` and Godot retargets it at import, then every animation plays on every VRM (`game/world/people.gd`, `game/tools/make_ual_bone_map.gd`). itch.io free downloads work by script: POST `<page>/download_url` with the page's `csrf_token`, then POST `<page>/file/<upload_id>?source=game_download` with no key.
- **Texture memory:** a VRoid model holds about 28 textures up to 2048 px, uncompressed in Godot: nine characters took 1.1 GB of video memory. Shrink the textures inside the file before import (`tools/optimize_vrm.py --max 512`, 142 MB to 24 MB each, no visible loss at game distance). A post-import script that compresses to BPTC took over 10 minutes for one character. Do not use it.
- **Creatures from 2D art:** redraw the art as a whole-body figure on white with `mist-image --ref`, then send that to an image-to-3D Space on Hugging Face (`tools/monsters/make_monster.py`, TRELLIS.2 through `gradio_client` under `uv run --with gradio_client`). One model took 62 s and held up from all sides. The free ZeroGPU allowance ended after two runs in a day. PRO is $9 a month for 40 minutes a day.
- **Scale check:** real-proportion people look small next to chunky kit monsters and far cameras. Add a camera behind the shoulder for stills that must show the characters.

## Working in Blender

- Blender's socket does not open on launch. The bootstrap starts it via a deferred timer; if you opened Blender by hand, click **N sidebar > BlenderMCP > Connect to Claude**.
- Scene-reading tools require a `user_prompt` argument. Omitting it is a pydantic validation error, not a connection failure.
- Telemetry is opt-in and off. Leave it: enabled, it uploads prompts, code snippets, and screenshots.
- For game-ready output, check scale and origin before export. Read the target project's own scale constant rather than assuming Blender units map 1:1.

## Design practice

Engine control is the mature part of this ecosystem. The *design* layer is mostly research papers, not shipping tools, so this is where judgment carries the weight rather than tooling.

- **Playtest before balancing.** A balance change justified by a spreadsheet and not by play is a guess. Run the thing, then change one number.
- **Make the discriminating test.** "Does this feel bad because the hitbox is wrong, or because the animation lies about the timing?" Those predict different observations. Find the one where the two disagree and check that, instead of tweaking both.
- **Feel is measurable in frames.** Input latency, animation start, hitstop, recovery. When something feels off, count frames before theorizing.
- **Keep a difficulty intuition separate from a difficulty measurement.** The designer has played it hundreds of times and is the worst available judge of first-run difficulty.
- **Scope honestly.** A vertical slice that is fully finished teaches more than three half-built systems. Pick the first complete loop and cut everything past it.

## Gotchas that cost real time

- The Godot process registers as **`godot`** (lowercase) from the homebrew binary, but **`Godot`** from `/Applications/Godot.app`. `pgrep -x Godot` silently matches neither on a homebrew launch and reports a live editor as "not running". Always match case-insensitively (`pgrep -ix godot`). This one falsely reported success for several kills in a row while editors quietly stacked up.
- The godot-ai Python server **outlives a force-quit editor** and keeps holding 8000/9500. An open port therefore does NOT mean an editor is attached. Readiness requires port AND process. `status` reports this third state as STALE, and `start godot` re-attaches to it.
- Never launch an app in the background and return immediately: the script exiting can take the still-initializing editor down with it. Wait for the process, not the port.
- macOS App Nap parks occluded Godot windows in the AppKit event loop (a 2% CPU zombie that looks like a hang). The bootstrap sets `NSAppSleepDisabled`; diagnose suspected stalls with `sample <pid>`.
- An HTTP-transport MCP server that was down at session start stays absent for the whole session even after it comes up, because the client does not retry. A stdio server does not have this problem. This is why the bootstrap runs before the session, not after.

## Not installed, deliberately

**Unreal.** The MCP tooling is the best of the three engines ([remiphilippe/mcp-unreal](https://github.com/remiphilippe/mcp-unreal), 49 tools with headless builds and tests), but UE5 is not viable on an 8GB Air with [[project_mem_watchdog]] killing anything over 12GB. Candidate for the Mac Mini split, not this machine. Do not re-pitch it for the Air.
