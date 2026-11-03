# Changelog

## 0.5.3

- For the harness 0.65.2: the worker's screen is encoded with the core's `image_data_url`.

## 0.5.2

- For the harness 0.65.2 and computer 0.5.6: the worker uses the computer package's physical input layer. On Linux it now sees the user (the display's idle time, its own input left out) and stops an input when they touch the keyboard or mouse. A window the user brings in front of the game is their taking over (`took_over`): the conversation pauses until they hand the computer back (`hand_back`, a new worker method). Refusals name the game window, the input lock waits up to 120 s (it was 30), and the game is checked in front again once the lock is held. Its devices are desktop/inject.py's; it keeps only its key bindings.

## 0.5.1

- For the harness 0.65: practice reads traces with the core's `read_records`; the observer check adds up `usage.cost_usd`.

## 0.5.0

- For the harness 0.64: `ThingMap` is the world package's `ThingStore` with Minecraft's rules (kinds, tags, groups, air, solid, F3's targeted block and ray); the session's map is a `ThingMap` too, so `perception.Memory` goes and the worker's map and the session's have one STALE.
- One mob naming: `things.mob_kind()` for the map and the session's sightings (`sighting_kind()`: "mob:zombie"); `perception.SIGHTING_KINDS` loses its list of mobs.
- The camera's field of view and eye heights come from `skills/minecraft/geometry.py` only (fuse.py, see.py, the vision model, the live check).
- The vision model loads through perception's `OnnxModel` and installs with the core's `fetch_verified()`; the instance's downloads use it too (a wrong hash is a ValueError).
- The recording audit reads the core's `probe()`; `recording.py`'s copies of `ffmpeg()` and `probe()` go. `world.py`'s `COMPASS` and dead `heading()` go: the compass is the world package's.

## 0.4.1

- `remember(text)` works in Minecraft: the worker keeps the notes for the episode (at most 1800 characters, each call replacing the last ones, kept through a death) and returns them with `get_state()`. Before, every call failed with "Unknown environment method: remember".

## 0.4.0

- For the harness 0.63: The observer check uses perception's VisionModel. Its worker shares the core's BenchWorker; a wrong outcome token is refused as on every worker (PermissionError); the bench names no port of its own.

## 0.3.3

- For the harness 0.62.2: The worker and practice use the core's OutcomeToken: one claim per episode, a wrong token or a second claim is a PermissionError (it was a ValueError, and a second claim gave a new token). The launch lock uses pid_alive and takes its record under a file lock.

## 0.3.2

- For the harness 0.62: the practice sandbox. A segment's learning variant (an active run's) plays a practice world of its own where `sandbox("command", text=...)` runs summon, time, weather, setblock, fill, give, clear, effect, tp, teleport and kill (not the player), and `sandbox("reset")` sets the segment's start again; a task run has none. The audit's new check `sandbox` shows the commands came only in an active run.

## 0.3.1

- `harness audit-run` accepts a learned run with trained perception. The worker's ledger now names its `perception`. When it is `"trained"`, the worker may load the vision model trained for this game, the HUD reader and its font, the picture's cues and the things() map (which imports the `skills.minecraft` package), and the first observation may carry `hud` and `see`. The verdict says "learned, trained perception". The agent's kernel may still load none of them, and everything else of the handwritten baseline still fails: skills, library, prompt, survival reflexes, the world memory's Minecraft kinds.

## 0.3.0

- For the harness 0.59: It depends on world and eval (practice runs are experiments).

## 0.2.1

- `perception = "trained"` (worker option): in learned mode the agent may see through the vision model trained for this game (its blocks, mobs and the things() map, and the HUD read from the picture). The model reads pixels only; the skills, controls and strategy stay the agent's own. The default, `"pixels"`, is the screenshots only.

## 0.2.0

- For the harness 0.58: Depends on computer, whose X11 input and physical-input policy it plays with.

## 0.1.0

- First release as a package of its own (moved out of the harness core).
