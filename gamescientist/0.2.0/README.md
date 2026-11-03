# gamescientist

The `gamescientist` package lets the agent play inside GameScientist (Touchstone-AI-Lab/GameScientist) Trials: games played from screenshots of their window with ordinary keyboard and mouse input, within one wall-clock budget, scored only from the game's own records against a 100-point milestone rubric.

GameScientist's Trial owns everything a benchmark must: the container and its display, capture, executing one validated input at a time, the budget (model inference included), death and recovery, evidence and the score. The harness plays inside the Trial as its external agent, so a harness Trial and a Trial of GameScientist's own `VisionAgent` differ only in the player.

## Install

```bash
harness install gamescientist
```

It builds on the `game` package. Outside Python you need:

1. **GameScientist** at a revision with external-agent support (the TrialSpec `agent` field), its environment and its image:

   ```bash
   python -m venv .venv
   pip install -r requirements.lock.txt
   pip install -e . --no-deps
   python -m gamescientist.cli env-build
   ```

2. **A game installation and a prepared snapshot**, as GameScientist's README describes for each game. Mineclonia needs no licence: `setup-mineclonia`, then `prepare-mineclonia` in a development environment.
3. **The model key** the Trial's model spec names, such as `DEEPSEEK_API_KEY` for `deepseek-flash`.

## Use

Write a Trial spec with the harness as its agent, from one of GameScientist's own specs:

```bash
python -m benches.gamescientist.spec --catalog GAMESCIENTIST/benchmarks \
  --base GAMESCIENTIST/benchmarks/trials/mineclonia/deepseek-pilot.json \
  --output catalog/trials/mineclonia/harness.json
```

`GAMESCIENTIST` is your GameScientist checkout. The spec carries the agent resolved for the game embodiment, with its `main` and `vlm` model roles taken from the Trial's model spec (endpoint, model, generation settings), frozen into `agent_options` with its identity and lock. `--agent` names another agent file, and `--set KEY=VALUE` changes one of its values.

Then, in GameScientist:

1. Create the environment with the harness checkout as its agent source (`env-create --agent-source`, or `Environment.create(..., agent_source=...)`).
2. Start the Trial with that catalog (`Environment.trial(spec, seconds, catalog=...)`).
3. Score it with `score-trial`.

The harness's traces are in each segment's `harness/` folder.

## What the player sees and does

The player gets what GameScientist hands its own player: the window's screenshots (1280 x 720), its own notes (`remember()`, kept after a death), and the attempt notice after a death. It gets no rules, objective, rubric, setup state or evidence.

Programs send GameScientist's generic inputs through the `game` skill; the game shield rejects what GameScientist's action protocol would, before the input leaves. The game runs on while the model thinks: when no program asks for an input in time, the agent hands the Trial a short wait so the next input goes out on a fresh screenshot. A program can look and react within itself (read a screenshot, compare pixels, send the next input) without a model call.

| | GameScientist's VisionAgent | The Harness |
|---|---|---|
| A model call | one action (JSON) | a program of inputs, which can read screenshots between them |
| What reaches the game | GameScientist's generic inputs | the same, each checked by the game shield |
| Observation | screenshots, the last 3 in view, notes, recent actions | screenshots, the last 3 in view, notes, program output and events |
| Context | 8 recent turns, summaries when it grows | the last 8 exchanges |

## What it provides

- **External agent** for GameScientist Trials: the harness's game agent behind GameScientist's agent interface.
- **Spec writer** (`python -m benches.gamescientist.spec`): a Trial spec with the harness as its agent. Options: `--catalog`, `--base`, `--output`, `--agent`, `--set`, `--script` (recorded model replies to replay instead of calling the model).
- **Embodiment `gamescientist`**: GameScientist's window and its generic inputs, with the game shield.
- **Skill `game`** (from the `game` package): the inputs, screenshots, `show()` and `remember()`.

## Settings

The model comes from the Trial's model spec, not from your harness settings. Change the agent with `--agent` or `--set` when you write the spec; the result is frozen into the spec, so a Trial always runs the agent it names.

## Limits and known issues

- The Trial owns the budget, deaths and the score; the harness only plays.
- Each game needs its own installation and snapshot from GameScientist; the harness installs neither.
- GameScientist runs its games in a container with a display of its own, so it does not use your keyboard and mouse.
