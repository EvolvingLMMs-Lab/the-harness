# robodojo

The robodojo package runs the agent on RoboDojo, 42 dual-arm manipulation tasks on the simulated ARX X5 (Isaac Lab), scores runs the way RoboDojo does, and exports the agent as an XPolicyLab policy folder that RoboDojo's own client evaluates.

## Install

```bash
harness install robodojo
```

It needs the `robot`, `perception` and `learned-policies` packages; a run on RoboDojo installs what is missing by itself the first time (`packages.auto_install`, see [Packages](https://harness.lmms-lab.com/docs/configure/packages/)).

Installing the package also installs RoboDojo's official environment: the RoboDojo checkout at its pinned commit with XPolicyLab, Isaac Sim, Isaac Lab and cuRobo. The simulator workers and the kernel that runs the model's programs run in it. Its assets: `harness checkout robodojo`, or the first run. To use a checkout of your own, set `robodojo` in your deploy file or `HARNESS_ROBODOJO_ROOT`.

Outside Python you need:

- NVIDIA GPUs for the simulator: each worker takes 6–9 GB, one task at a time;
- GPU room for the agent's services: the kinematics service, SAM 3 and the Simate policy fit one 24 GB GPU (see the `perception` and `learned-policies` packages);
- the API key of the model you run with (the default model reads `OPENROUTER_API_KEY`).

## Use

### Preview and check

```bash
harness run dev --tasks general_pickup,stack_bowls --dry-run
harness doctor dev --tasks general_pickup,stack_bowls
```

`dev` is an experiment: the default agent with its default model, on development layouts, seed 0 unless `--seeds` says otherwise, with a $4 cost cap per episode. `--dry-run` prints the resolved run as JSON (agent, identity, model, tasks, seeds, skills on and off, services, budgets, output) without installing anything or calling a model.

`harness doctor` checks what that run needs on this machine (services, weights, the benchmark, simulator slots, GPU memory, the model's key). Each check is `ready`, `will_install` (the first run installs it) or `missing` with the line that fixes it; it exits 1 while anything is missing.

### Check the pipeline without a model

```bash
harness run dev --script pipeline_check --output runs/pipeline-check
```

This replays fixed model replies instead of calling a model. It costs nothing and passes or fails on the pipeline, not on the model.

| Script | Checks |
|---|---|
| `pipeline_check` | state, cameras, a motion, a guard stopping a motion, grippers, a controller, an error report, the verifier, finish |
| `eef_check` | the tools by object id on stack_bowls: `locate`, `pick`, `release`, `push`, then `home()` |
| `run_policy_check` | the first configured learned policy for 6 s |
| `run_policy_rules_check` | a fresh policy run refused away from the start pose, run after `home()`, continued until the arms stop |
| `xpolicylab_check` | an exported policy under XPolicyLab's debug environment |

`--script` also takes your own JSON file: a list of replies, or `{"replies": [...], "verifier": [...]}`. When the replies run out, the episode finishes. To replay a recorded episode against changed code:

```bash
python scripts/replay_script.py runs/dev/general_pickup/seed-0 > replay.json
harness run dev --tasks general_pickup --seeds 0 --script replay.json --output runs/replay-check
```

Expect small differences.

### Run

```bash
harness run dev --tasks general_pickup,stack_bowls
harness run subset8 --output runs/subset8
```

`harness run` starts one simulator worker per slot (`--gpus` × `--workers-per-gpu`, default the deploy's `[sim]`), hands the slots tasks from a queue, writes one directory per task and seed, and ends with `outcome.json`. Exit status: 0 every episode ran (succeeded or not), 3 an episode ended in an error, 4 one did not finish, 5 the cost cap stopped new episodes, 130 Ctrl-C.

An episode ends `finished` when a program called `finish()`, `episode_ended` when the benchmark ended it.

### Watch, resume, read

```bash
harness inspect runs/dev                    # state of every requested episode, and the next commands
harness run --resume runs/dev --dry-run     # what a resume would run
harness run --resume runs/dev --rerun-errors
harness report runs/dev                     # scores per task and dimension, calls, cost
harness view runs/dev                       # every model request, program, event and action, as HTML
```

A suite resumes by its directory: episodes with a result are skipped, unfinished ones restart from reset. With `--resume`, only where it runs may change (`--gpus`, `--workers-per-gpu`) and `--rerun-errors` may be added. A changed agent, model or layouts need a new `--output`. See [CLI](https://harness.lmms-lab.com/docs/use/cli/) and [Replay](https://harness.lmms-lab.com/docs/use/replay/).

`harness report` follows RoboDojo's scoring: an episode scores 1 on success, else its process score / 100; an error scores 0; an episode the simulator dropped as unstable is not scored. Tasks pool their `_random` variants; the five dimensions (Generalization, Memory, Precision, Long-Horizon, Open) average their tasks, and the overall score averages the dimensions, given only when every task has a score.

### Layouts

Develop on **development layouts** (`layouts = "procedural"`): generated with RoboDojo's own generator, checked never to repeat an evaluation layout, unlimited seeds, and the same (task, seed) always gives the same layout. The official evaluation uses fixed layout packs (`layouts = "eval"`, `layout_pack_seed` 0, 1 or 2):

```bash
harness run eval --seeds 0-49 --max-total-cost-usd 200 --rerun-errors --output runs/eval-pack0
```

Evaluation layouts resolve strictly: a missing service stops the run instead of running a smaller configuration. An episode RoboDojo marks unstable is moved aside and the next free layout runs.

### Export to XPolicyLab

RoboDojo evaluates a policy through XPolicyLab: a folder `XPolicyLab/policy/<Name>/` that RoboDojo's client calls. The agent runs under XPolicyLab's observation contract by default (`runtime.contract = "xpolicylab"`): it sees what the official client hands a policy, with the camera calibration taken from the embodiment, grippers as their last commands, no step limit and no task name. Development results are therefore what the exported policy should reach.

```bash
harness lock dev                             # the identity the folder will record
harness export xpolicylab --name TheHarness --out XPolicyLab/policy/TheHarness
harness export xpolicylab --name TheHarness --out XPolicyLab/policy/TheHarness --check --gpu <policy_gpus> --env <policy_env>
```

The export freezes the agent with its model (`--model NAME` picks another). It refuses an agent that does not run under the contract, reads task descriptions or does not resolve strictly, and uncommitted code changes (`--allow-dirty` overrides that, for trials). `--vendor` copies the harness into the folder instead of letting its `install.sh` clone the commit. `--check` runs XPolicyLab's checks (`bash -n`, `py_compile`, no image decoding in `model.py` or `deploy.py`) and ten episodes of XPolicyLab's debug environment with scripted replies; `--env` names the conda environment RoboDojo's `eval.sh` runs the policy in.

The folder holds `model.py`, `deploy.yml`, `agent.json` (the agent's lock and identity), `install.sh`, `download_checkpoints.sh` and XPolicyLab's standard scripts. To run it: `install.sh` in the policy environment, `download_checkpoints.sh`, the model's API key, then RoboDojo's client:

```bash
cd XPolicyLab/policy/TheHarness
EVAL_NUM=1 bash eval.sh RoboDojo general_pickup TheHarness arx_x5 joint <seed> <policy_gpus> <sim_gpu> <policy_env> <eval_env>
```

At start the policy resolves `agent.json` again and refuses to run unless it gets the exported identity. It places its services on the GPUs it is given, on ports of its own, loading models on demand when they do not all fit. Each instance writes its traces to `results/<task>-<time>-<pid>/` in the folder; RoboDojo writes videos and scores under `eval_result/`.

## What it provides

- Bench `robodojo`: 42 tasks on the dual-arm ARX X5, one task per worker; tasks by name, dimension (`Memory`, ...), `moving` or `all`.
- Experiments: `dev` (one task, development layouts), `subset8` (eight tasks, ten development seeds each), `eval` (all tasks on the official layouts).
- Prompt packs for the ARX X5 on RoboDojo, and task descriptions for simulation runs (`runtime.task_descriptions`).
- The XPolicyLab observation contract, connector and `harness export xpolicylab`.
- The scripted checks above, and RoboDojo's scoring in `harness report`.

## Configuration

Experiment file (`configs/experiments/<name>.toml`):

| Key | Meaning |
|---|---|
| `bench` | `"robodojo"` |
| `tasks`, `seeds` | tasks (names, dimensions, `moving`, `all`) and seeds (`"0-9"`) |
| `layouts` | `"procedural"` (development) or `"eval"` |
| `layout_pack_seed` | the official layout pack, 0, 1 or 2 |
| `[budget]` | `max_wall_seconds`, `max_cost_usd` per episode, `max_total_cost_usd` per suite |
| `[worker] record_video` | one MP4 per camera in each episode's `videos/` |
| `[worker] shield` | the shield's limits, overriding the embodiment's |
| `[overrides.agent]` | changes to the agent for this experiment |

Agent: `runtime.contract` (`xpolicylab` by default; `native` shows a development run everything the simulator measures, under another identity), `runtime.task_descriptions`. Deploy: `robodojo` (the checkout), `xpolicylab`, `[sim] gpus`, `workers_per_gpu`. See [Configuration](https://harness.lmms-lab.com/docs/configure/configuration/) and [Environments](https://harness.lmms-lab.com/docs/extend/environments/).

## Limits and known issues

- `cover_blocks`, `swap_blocks` and `play_tic_tac_toe` have no development layouts: the evaluation packs already hold every arrangement, so the generator gives up ("repeats evaluation layout") and the worker does not start.
- On `imitate_sorting_sequence`, RoboDojo can mark development layouts unstable partway through the episode; such episodes are not scored.
- An interrupted episode restarts from reset on resume; the simulator's in-flight state is not restored.
- While a model loads or the model thinks, the exported policy returns empty action chunks and the simulator does not advance, so only wall time grows.
- A policy server needs its services' GPU memory back before the next `eval.sh` starts on the same GPU: wait until the previous instance's services have exited.
- Isaac Lab writes under `$TMPDIR/isaaclab`; point `TMPDIR` at a disk with room.
- Contact-rich motions are not deterministic from run to run.
