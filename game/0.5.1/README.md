# game

The `game` package lets the agent play a game from the pixels of its window with ordinary keyboard and mouse input, and learn a game it has never seen; the `minecraft` and `gamescientist` packages build on it.

## Install

```bash
harness install game
```

It needs nothing outside Python. Its made-up test game (`fakegame`) runs anywhere, in the worker's own process: NumPy draws each frame and time passes only with inputs. A real game is installed by its own package.

## Use

Play the made-up game with the agent's generic game skills, or let the agent learn it from nothing first:

```bash
harness run configs/experiments/fakegame.toml --output fakegame
harness run configs/experiments/fakegame-learned.toml --output fakegame-learned
```

`fakegame.toml` runs two tasks: `fps` (walk up to the red flag in a first-person view) and `platformer` (reach the flag at the right end of a side-view level). `fakegame-learned.toml` runs one active run before the task's runs, in which the agent gets to know the game ([Learn an environment](https://harness.lmms-lab.com/docs/learn/learn-an-environment/)).

A program the agent writes uses the game's generic inputs:

```python
press("e")                         # open a screen
hold("w", 1.5)                     # walk forward
look(200, 0)                       # turn the camera (raw mouse counts)
control(keys=["w"], buttons=["left"], dx=120, seconds=1.0)   # run, turn and hold a button together
shot = get_observation()           # the window now: shot.image (RGB), shot.size
show(shot, "after the turn")
remember("E opens the inventory; the mouse turns 0.15 degrees a count.")
```

### The game embodiment

A game is described by an embodiment file of kind `game` ([Add an environment](https://harness.lmms-lab.com/docs/extend/environments/)): its window's size (`screen`), its tick rate (`control_hz`), the keys an input may press (`keys`), its channels, and its shield.

- **Inputs** are generic: clicks and pointer moves in the window, key presses and holds, chords of up to eight keys, relative mouse motion for the camera, mouse-button holds, the wheel, and waits. Keys and buttons held as state are released when an input ends, is stopped or fails, and when the worker exits.
- **The picture** is the game window's own, at the embodiment's size. The model sees the last few screenshots, its own notes and program output; it is not given the game's rules or objective unless the task says them.
- **The game runs on while the model thinks.** A program can look and react within itself (read a screenshot, compare pixels, send the next input) without a model call.

### Channels and the tick

A game with channels splits its controls into named groups, for example `move` (walking keys), `look` (relative pointer), `hands` (mouse buttons), `items` (hotbar keys and the wheel) and `screen` (a key that opens screens, the absolute pointer, typed text). An always-on tick runs at the game's rate and merges every holder's command each period. Several parts of a program run at once as entries (skill `entries`), each holding only the channels it needs: one walks while another turns to look. An entry may `claim()` channels; `key_down()` and `key_up()` keep keys down across code. With no entry running, the tick sends a hold that leaves everything as it is, and the guards still watch.

### Guards, reflexes and reactive rules

Reactive rules run on the tick without the model (skill `guards`):

- **Guards** are predicates over what the worker reads. `when(...)` stops what runs (stop, hold, back off, or an event) and lets go of the keys it held; `watch(...)` only raises an event.
- **Reflexes** act: `reflex(control, priority)` runs `control(view)` every period, and the input it returns wins the channels it needs over lower priorities and over the entries, which get them back when it stops. `reflex_state()` lists the running ones.

### Fairness caps

The game shield checks every input against the game's action protocol and, with channels, each channel's state. It also holds the fairness caps, so that what a recording shows is play a person could match. They are graded; a game names a level, a worker may choose another, and any cap may be set by itself.

| Level | Clicks a second | View turn a period | Keys down together |
|---|---|---|---|
| `off` | – | – | – |
| `human` (the default where a game names the table) | 12 | 90° | 8 |
| `strict` | 7 | 30° | 4 |

A click is a press of a mouse button; a button held across periods is one press. A rejected input is not sent, and the program is told why. `runtime.reaction_delay_ms` adds a delay between an observation and the action decided on it, rounded up to whole tick periods (0 by default).

### Learned or handwritten knowledge

`[game] knowledge` decides what the agent starts with:

- `handwritten` (the default): the game's own package may load skills, reactive rules and readers written for that game by hand, marked `knowledge = "handwritten"` in their `skill.toml`.
- `learned`: none of those is loaded or even imported, and the agent starts from an empty library that learns. It proposes notes, memory entries and skills with their tests as it plays (`library.propose`); each is admitted only when its test passes and takes effect at once.

In a run that learns, `probe_inputs()` (skill `probe`) tries the inputs one by one and measures from the frames what each does, with no model and no knowledge of the game. It reports the latency, the mouse's pixels per count and counts in a full turn, each key's effect (pan, zoom, transient, screen and whether a second press closes it, HUD, toggle, or blocked), and the still parts of the screen. `controls_summary()` gives its lines. `probe()` and `probe_summary()` are the same under the names every body's probe has, and `probe()` keeps the table in the library. See what was learned with `harness library` or `harness tui --library`.

### Sub-agents only look

A game has one player, so sub-agents (`delegate`, skill `agents`) are for analysis while the main agent keeps playing: they see its frames and may ask the vision model about pictures, but every input of theirs is refused and never reaches the game. What they find comes back as their report.

## What it provides

- **Skill `game`**: `click`, `move`, `drag`, `press`, `hold`, `hold_keys`, `look`, `mouse_hold`, `scroll`, `control`, `wait`, `key_down`, `key_up`; `get_state`, `get_observation`, `show`, `remember`; the constants `SCREEN`, `KEYS`, `CONTROL_HZ`, `CHANNELS`.
- **Skill `guards`**: `when`, `watch`, `clear_guards`, `reflex`, `remove_reflex`, `reflex_state`.
- **Skill `entries`**: `spawn`, `receive`, `entries`, `claim`, `unclaim`, `channels`.
- **Skill `probe`**: `probe_inputs`, `controls_summary`, `probe`, `probe_summary` (the game's body probe).
- **Skill `world`**: a map and memory of things seen in the episode, shared by programs, the observer and sub-agents.
- **Embodiment `fakegame`** and **bench `fakegame`**: a made-up game (`fps`, `platformer`, and `practice-` variants with the flag nearer).
- **Experiments**: `configs/experiments/fakegame.toml` and `configs/experiments/fakegame-learned.toml`.

## Settings

In an agent or experiment file:

| Key | |
|---|---|
| `[game] knowledge` | `handwritten` (default) or `learned` |
| `[game.runtime] reaction_delay_ms` | delay from an observation to its action (default 0) |
| `[game.runtime.library]` | `path`, `learn = "on"`, `replay`, `reflect`, `active_before`, `active_minutes` (1 to 240): the library and how it learns |

In an embodiment's `[shield.fairness]` table: `level` (`off`, `human`, `strict`) and `degrees_per_count`, the turn of one count of raw motion. A worker's `fairness` option chooses another level.

The made-up game's worker options: `latency` (frames from an input to the frame that shows it, default 2) and `ambient` (a world that moves by itself, default false).

## Limits and known issues

- A game that runs on this computer takes its real keyboard and mouse through the physical-input policy ([Permissions](https://harness.lmms-lab.com/docs/configure/permissions/)). A run with no one to ask needs a policy that allows it, such as `--physical allow`.
- The made-up game is for developing and testing learning; it is not a benchmark.
