# minecraft

The `minecraft` package lets the agent play Minecraft Java Edition 1.16.1 on this computer from the game window's pixels, with the keyboard and mouse, under the MCSR speedrun rules (Java rules v8); its main task is Any% Glitchless on a random seed (`rsg`), from a new world until the player enters the end exit portal.

## Install

```bash
harness install minecraft
python -m benches.minecraft.instance install
python -m benches.minecraft.instance login
```

`harness install minecraft` installs the worker's environment; it builds on the `game` package.

The game is the harness's own instance, in the harness's cache folder (`HARNESS_HOME`, by default `~/.cache/harness`): a portable Prism Launcher with a data folder of its own, so your own launchers, instances, saves and options are never touched. `instance install` downloads Minecraft 1.16.1 with Fabric Loader and the speedrun mods the rules allow (SpeedRunIGT, Atum, SpeedRunAPI), checks each download against a pinned hash, and sets options a player could set in the game (GUI scale 2, subtitles on, raw input on, FOV 70, brightness Bright, auto-jump off). Before every launch the mods are checked again: an unknown jar stops the launch.

`instance login` opens Prism: log in with your Microsoft account there, then close it. You need to own Minecraft Java Edition; the harness never reads or writes the account. `instance status` shows what is installed.

## Use

```bash
harness run configs/experiments/minecraft.toml --physical allow
```

The worker launches the instance when no game window is there and brings the game to the front once as the episode starts; an `rsg` episode starts in a new world. `--physical allow` lets the run use your keyboard and mouse without asking (see below). To serve the worker yourself, for `harness program` or a conversation:

```bash
harness serve --factory benches.minecraft.runtime:create_environment --port 8791 --options worker.toml
```

with `physical = { level = "allow" }` and `vision = true` in `worker.toml`.

### Practice segments

A full run is long, so the agent practises it in nine segments first, each from a set-up start on a fresh random world:

| Task | Goal | Limit |
|---|---|---|
| `s1` | a stone pickaxe | 300 s |
| `s2` | a bucket and flint and steel | 600 s |
| `s3` | in the Nether | 600 s |
| `s4` | 10 ender pearls from a bastion | 480 s |
| `s5` | 6 blaze rods from a fortress | 600 s |
| `s6` | back in the Overworld at the stronghold ring | 420 s |
| `s7` | inside the stronghold | 600 s |
| `s8` | in the End | 420 s |
| `s9` | the dragon killed | 900 s |

```bash
harness run configs/experiments/minecraft-practice.toml --physical allow --output mc-practice
python -m benches.minecraft.practice report mc-practice
```

Segments run on a separate development instance, since setting one up takes commands; install it once with `python -m benches.minecraft.labels.devinstance install` (an offline player, no launcher or account). The same seed gives the same world. The worker ends the episode when the game shows the goal or the time is over; the model is not told the limit. The report gives, per segment, the completion rate, median time, deaths, model calls and guard triggers.

### Learning the game

```bash
harness run configs/experiments/minecraft-learned.toml --physical allow --output mc-learned
```

With `[game] knowledge = "learned"` the agent gets none of the Minecraft knowledge written by hand below and starts from an empty library that learns as it plays ([Learn an environment](https://harness.lmms-lab.com/docs/learn/learn-an-environment/)).

## What it provides

- **Bench `minecraft`**: tasks `rsg`, `free` (your own instruction) and the practice segments `s1` to `s9`.
- **Embodiment `minecraft`**: the 1280 x 720 window at 20 ticks a second; channels `move`, `look`, `hands`, `items` and `screen`; looking is raw mouse motion, 0.15 degrees a count.
- **Worker functions**: `new_world()` (Atum's new world, the player's reset, with F3 on) and `show_seed()` (the worker types `/seed` after the finish, never the agent).
- **The HUD reading**: every state carries `hud`, read from the pixels of the latest frame: the open `screen`, the F3 fields (`xyz`, `yaw`, `pitch`, `dimension`, `target_block` and more), `subtitles` with their side, `health`, `hunger`, `armor`, `air`, `xp`, the hotbar and, with a screen open, every slot by name. A value is read exactly or not at all. Programs get it from `get_state()`, reactive rules from `view["hud"]`.
- **Picture cues** (`see`): lava or fire on the ground ahead, and mobs and drops in view.
- **Vision model** (worker option `vision`): labels each pixel with one of 77 classes (lava, ores, logs, portals, mobs and more) and its depth; with F3's position, confident pixels become blocks in the world map. Its weights download on first use, or ahead with `python -m benches.minecraft.vision.model install` (`--from FILE` takes a copy). It runs on DirectML on Windows, CPU or CUDA elsewhere; without it the game goes on.
- **Skill `minecraft`**: actions as closed loops checked against F3 and the HUD, each on only the channels it needs: `get` (plans an item by the game's recipes and does it), `act`, `craft`, `go_to`, `scan`, and for later phases `make_obsidian`, `light_portal`, `barter`, `fight`, `throw_eye`, `triangulate`, `perch_attack` and more.
- **Skill `survival`**: reactive rules without the model. Guards back off from lava and ledges and stop on a fall or the void; reflexes swim, leave fire, fight, flee, shield, eat, hunt, pick up drops and jump obstacles. `reflexes("careful" | "normal" | "aggressive" | "off")` sets how bold they are. The model hears only `HUNGRY` (nothing to eat) and `LOW_HEALTH`.
- **Skill `world`**: `things("#logs", radius=20)` asks the map of blocks and mobs seen; `places("ore", radius=48)` and `remember_place(...)` the memory of things worth a trip, which an observer (`start_observer()`) fills from frames.
- **The route library**: notes and standing guards set at the run's start.
- **Experiments**: `configs/experiments/minecraft.toml`, `configs/experiments/minecraft-practice.toml`, `configs/experiments/minecraft-learned.toml`.
- **`harness audit-run`**: the compliance audit, below.

## Settings

Worker options (`[worker]` in an experiment, or the options file):

| Key | |
|---|---|
| `vision` | run the vision model on every frame (default false; the experiments turn it on) |
| `knowledge` | `handwritten` (default) or `learned`: with `learned` the worker reads nothing of the game for the agent |
| `fairness` | the fairness caps' level, `off`, `human` (default) or `strict` |
| `launch` | launch the instance when no game window is there (default true) |
| `keep_inventory` | practice: the player keeps what it carries when it dies (default false) |

The observer's settings are `runtime.observer`: `every_seconds` (default 1.5) and `max_usd_per_minute` (default 0.05).

## Your keyboard and mouse

Minecraft reads raw input from the window in front, so a run takes this computer's real keyboard and mouse, through the physical-input policy ([Permissions](https://harness.lmms-lab.com/docs/configure/permissions/)). A run with no one to ask needs a policy that allows it: `--physical allow`, or a rule that allows the app `javaw`.

- The game must be in front; otherwise the input is refused and the worker does not take the screen back.
- One harness game runs at a time; games of your own launchers are never touched.
- When you touch the keyboard or mouse, the running input stops, its keys are released, and the next inputs wait until you leave them alone for two seconds. Bringing another window to the front pauses the run until you hand the computer back.
- With an input method on the game window (Microsoft Pinyin, for example), the worker switches that window to English mode before it sends keys.

## Rules the run keeps

The shield blocks the keys the rules forbid during a run (T, /, Escape, L) and the worker's own (F3, F6); typing is allowed only in the recipe book's search. The fairness caps are at the `human` level (`game` package). Programs are refused every file in the Minecraft folder, and each attempt is recorded.

### The compliance audit

```bash
harness audit-run EPISODE --recording run.mp4
```

checks an episode against the MCSR rules and writes `audit.html` and `audit.json` (`--out` puts them elsewhere). It reads nothing the agent says: its evidence is the worker's ledger, the world and the game's log, the trace, the legal-builds list (`--legal-builds` takes a copy) and the recording (`--game-region x,y,width,height` locates the game in it). It checks versions and legal mods, the empty seed box, difficulty, brightness, no pause, chat or commands while timed, practice-sandbox commands only in an active run, no instance file opened, F3 shown, `/seed` after the finish, and that the recording covers the run. For a `learned` run it also checks that no handwritten Minecraft knowledge was loaded. The exit status is 0 only when every check passed.

## Limits and known issues

- Windows and Linux (an X display) only; macOS is not supported.
- The development instance carries a mod that reads the world; it is never allowed in the official instance.
- The vision model's block places are close, not exact; actions confirm a block with the crosshair before acting on it.
- While a run plays, the keyboard and mouse are the game's.
