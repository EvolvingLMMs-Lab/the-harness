# robotwin

The robotwin package runs the agent on RoboTwin 2.0, 50 dual-arm manipulation tasks on the Aloha-AgileX robot in the SAPIEN simulator, each task served by its own worker with the same robot API as RoboDojo.

## Install

```bash
harness install robotwin
```

It needs the `robot` package, and the agent's pick and place use SAM 3 from the `perception` package. A run on RoboTwin installs what is missing by itself the first time (`packages.auto_install`, see [Packages](https://harness.lmms-lab.com/docs/configure/packages/)).

Installing the package also installs RoboTwin's official environment:

- the RoboTwin checkout at its pinned revision; its assets (background textures, embodiments, objects, from the Hugging Face dataset `TianxingChen/RoboTwin2.0`) come with the first run, or ahead of it with `harness checkout robotwin`;
- SAPIEN 3.0.1, mplib and toppra, with two source edits RoboTwin needs on the pinned versions;
- RoboTwin's own cuRobo 0.7.8, with its CUDA extensions built in place. Workers put it first on `PYTHONPATH`, so it never conflicts with the newer cuRobo of RoboDojo.

To use a checkout of your own, set `HARNESS_ROBOTWIN_ROOT`.

Outside Python you need:

- an NVIDIA GPU per simulator worker, with a driver recent enough for CUDA 12.8 builds of PyTorch;
- `bash` and `git` for the cuRobo build; the installer assembles the CUDA 12.8 build toolkit it compiles with;
- GPU room for SAM 3 (about 7 GB) and the API key of the model you run with.

## Use

```bash
harness run robotwin-dev --dry-run
harness run robotwin-dev
harness run robotwin-dev --tasks all --seeds 0-9 --output runs/robotwin-all
harness run robotwin-eval --output runs/robotwin-eval
```

`robotwin-dev` runs the agent on `stack_blocks_two`, development seed 0, with a $4 cost cap per episode. `robotwin-eval` runs the 50 tasks, five randomized episodes each (`demo_randomized`), on the official evaluation seeds of group 0.

Suites behave as on any benchmark: `harness inspect`, `harness run --resume`, `harness report` and `harness view` read and continue them. See [CLI](https://harness.lmms-lab.com/docs/use/cli/) and [Replay](https://harness.lmms-lab.com/docs/use/replay/).

### The agent on RoboTwin

The experiments run the default agent with these changes (`[overrides.agent]` of `robotwin-dev`):

```toml
[overrides.agent]
prompt = "../../prompts/robotwin"
skills = { layers = { learned = false }, enable = ["manipulation"], disable = ["eef"] }
services = { policies = [], world_models = [] }
runtime = { task_descriptions = false, contract = "native" }
```

- The RoboTwin prompt pack describes the Aloha-AgileX's frames, reach and timings.
- The `manipulation` skill's `pick` and `place` by name replace the tools by object id, which are tuned to the ARX X5.
- No learned skill: no policy or world model trained on RoboTwin is served, so there is no strategy step.
- The worker shows programs its own observations (`contract = "native"`); RoboTwin has no task descriptions.

### Seeds

A RoboTwin seed is valid only if RoboTwin's expert solves it. Episode index *n* is the *n*-th valid seed:

| Split | Seeds from | Selected by |
|---|---|---|
| evaluation (official) | 100000 × (1 + group) | `layouts = "eval"` |
| development | 10,000,000 + 100000 × group | `layouts = "procedural"` |

`layout_pack_seed` selects the group. Valid seeds are cached in `<seed_cache_dir>/<split>-<group>/<task_config>/<task>.json`, so the same episode index always names the same scene.

### Differences from RoboDojo

| | RoboDojo | RoboTwin |
|---|---|---|
| Robot | ARX X5 | Aloha-AgileX |
| Control rate | 25 Hz | 10 Hz |
| Fingertip offset | 0.150 m | 0.12 m |
| Arms back to the start pose after `finish` | yes | no |
| Learned skills | served | none |
| Manipulation tools | by object id (`locate`, `pick`, `release`, ...) | `pick` and `place` by name |
| Prompt pack | `prompts/robodojo` | `prompts/robotwin` |

## What it provides

- Bench `robotwin`: RoboTwin 2.0's 50 tasks, one task per worker on one GPU, step limits from RoboTwin's official per-task limits; tasks by name or `all`.
- Experiments: `robotwin-dev` (one task, development seeds), `robotwin-eval` (50 tasks × 5 evaluation episodes).
- The RoboTwin prompt pack, with its own `core.md` and the other sections shared with RoboDojo's.

## Configuration

Experiment file (`configs/experiments/<name>.toml`):

| Key | Meaning |
|---|---|
| `bench` | `"robotwin"` |
| `tasks`, `seeds` | task names or `"all"`; episode indices (`"0-4"`) |
| `layouts` | `"procedural"` (development seeds) or `"eval"` (official seeds) |
| `layout_pack_seed` | the seed group |
| `[budget]` | `max_wall_seconds`, `max_cost_usd` per episode, `max_total_cost_usd` per suite |
| `[worker] task_config` | RoboTwin's task configuration (default `demo_randomized`) |
| `[worker] seed_cache_dir` | where valid seeds are cached (default `harness_seeds` in the RoboTwin checkout) |
| `[overrides.agent]` | changes to the agent for this experiment |

See [Configuration](https://harness.lmms-lab.com/docs/configure/configuration/) and [Environments](https://harness.lmms-lab.com/docs/extend/environments/).

## Limits and known issues

- No learned policy or world model is served for the Aloha-AgileX; the `vla` and `wam` skills stay off.
- The RoboTwin worker has no XPolicyLab embodiment profile, so it runs only under the native observation contract, and `harness export xpolicylab` does not apply.
- Finding valid seeds runs RoboTwin's expert; the first run of a task and split takes longer while the cache fills.
- Contact-rich motions are not deterministic from run to run, so the same program can end differently on unchanged code.
