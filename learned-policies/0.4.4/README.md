# learned-policies

The learned-policies package runs learned visuomotor policies (VLAs) and world-action models as skills: a program hands the robot to a policy for a bounded execution with `run_policy`, or asks a world model what would happen with `predict_future`.

## Install

```bash
harness install learned-policies
```

It needs the `robot` package. A run whose agent names a policy or world model installs it by itself the first time (`packages.auto_install`, see [Packages](https://harness.lmms-lab.com/docs/configure/packages/)).

Each policy is a service with an environment of its own (its Python version, pinned requirements, and XPolicyLab's policy code at a fixed commit, from the RoboDojo checkout), built the first time a run uses it; its checkpoint is downloaded and checked by sha256 then too. To do it ahead of time:

```bash
harness install simate g05
```

Outside Python you need an NVIDIA GPU with a driver recent enough for CUDA 12.8 builds of PyTorch, and room for each model:

| Service | Kind | GPU memory |
|---|---|---|
| `simate` | policy | about 14 GB |
| `g05` | policy | about 16 GB |
| `pi05` | policy (JAX) | about 16 GB |
| `dm05` | policy | about 13 GB |
| `openwam-policy` | policy | about 15 GB |
| `openwam` | world model | about 15 GB |

On a GPU without room for every model, put them on demand in one swap group (see Configuration): they then share the GPU, one loaded at a time.

## Use

Turn on the learned skills and name the policies in the agent file:

```toml
[skills]
layers = { learned = true }

[services]
policies = ["simate", "g05"]
world_models = ["openwam"]
```

or for one run:

```bash
harness run dev --set 'agent.services.world_models=["openwam"]' --output runs/dev-openwam
```

Programs then see:

```python
print(list_policies())                     # name, description, arms of each policy
trace = run_policy("g05", max_seconds=8)   # the task's own instruction, both arms
print(trace.event.kind, get_state()["step"])

future = predict_future("openwam", "put the red cup in the basket")
show(future.frames[-1])                    # a predicted camera view; nothing moved
```

`run_policy(name, instruction=None, arms=ARMS, max_seconds=None, region=None, until=None, reset=False, stall_seconds=5.0, from_anywhere=False)` is a bounded execution like any motion: guards, `until`, `region`, the shield and handlers apply. Every tick the policy gets the observation RoboDojo's evaluation client would hand it, and each action chunk is executed whole.

- A fresh run (the first, another instruction or arms, or `reset=True`) starts only from the start pose its demonstrations start from. Elsewhere it ends at once with `SKILL_ERROR` ("not at the start pose"); call `home()` first, or pass `from_anywhere=True`.
- Calls with the same policy, instruction and arms continue where the last one stopped, with the rest of the action chunk, so slices of `max_seconds` act like one long run.
- Without `max_seconds` it runs until the episode ends, `until` holds, or the arms stop moving for `stall_seconds` once they have moved (`COMPLETED`, detail `stopped = "stalled"`).

`start(strategy, kind, policy=None)` is the first motion when `runtime.strategy_first` is on: `"A"` hands the whole task to the policy and supervises, `"C"` runs the policy first and finishes what it leaves, `"B"` uses the programs' own tools only. `kind` is the line of the policy's description the task matches.

### Add a policy

Any policy XPolicyLab can serve becomes a learned skill with one service manifest, `services/<name>.toml`. XPolicyLab's own policy server runs it; no server code is needed.

```toml
kind = "policy"
summary = "G0.5 VLA through XPolicyLab's G05 adapter"
protocol = "xpolicylab"          # no command: XPolicyLab's policy server runs it
port = 19005
vram_gb = 16.4
load_seconds = 120
needs_files = ["{weights}/g05/checkpoints/checkpoint"]

[client]
url = "{url}"
description = "..."              # what the model is told (list_policies)

[xpolicylab]
policy = "G05"                   # the folder under XPolicyLab/policy/
ckpt_name = "RoboDojo-sim-arx_x5-joint-0"
action_type = "joint"            # or "ee": link6 poses, solved by IK every step

[xpolicylab.overrides]           # keys of the policy's deploy.yml
ckpt_path = "{weights}/g05/checkpoints/checkpoint"

[environment]
python = "3.11"
requirements = ["torch==2.7.0", "..."]
sources = [{ source = "robodojo", nested = ["XPolicyLab"] }]

[[weights]]
dir = "g05"
modelscope_dataset = "RoboDojo-Benchmark/RoboDojo"
root = "ckpt/RoboDojo/G05/RoboDojo-sim-arx_x5-joint-0"
```

| Key | What it is for |
|---|---|
| `[xpolicylab]` | the policy folder, checkpoint, action type, `overrides` of its `deploy.yml`, `pythonpath` and `cwd` when it needs them |
| `vram_gb`, `load_seconds` | placement and swapping use them |
| `client.description` | what the model decides from: the kinds of manipulation the policy does reliably, partly or not at all, what it cannot do, the signs that it is failing; never task names |
| `client.scoped` | the policy keeps a memory per evaluation id; `run_policy` gives each episode its own |
| `[environment]`, `[[weights]]`, `needs_files` | where it runs, where its checkpoint comes from, what must exist before it starts |

`{weights}`, `{xpolicylab}`, `{robodojo}`, `{python}`, `{port}` and `{url}` are filled in from the deploy.

Write the description from what the policy does alone. Hand it every task from the start pose with no model calls, then sort the tasks by mean score into reliable (at least 0.7), partial (at least 0.1) and unreliable:

```bash
harness run policy-alone-dev --set 'agent.services.policies=["g05"]' --script policy_alone --output runs/g05-alone
python scripts/policy_card.py runs/g05-alone
```

Generalise the tasks behind each group into kinds of manipulation ("nesting bowls or cups", not a task name): the model meets tasks it has no line for.

Check the new policy without a model:

```bash
harness run dev --set 'agent.services.policies=["g05"]' --script run_policy_check --tasks stack_bowls --output runs/g05-check
```

`run_policy_check` lists the policies and runs the first for 6 s; `run_policy_rules_check` checks the start-pose rule.

## What it provides

Skills (layer `learned`, off unless `layers.learned = true`):

- `vla`: `start`, `run_policy`, `list_policies` (needs a policy service).
- `wam`: `predict_future(name, instruction, horizon=None)`, `list_world_models` (needs a world model service).

Services:

- `simate`: Simate-beta VLA with a memory of past frames, joint actions, both arms.
- `g05`: G0.5 VLA, joint actions, both arms.
- `pi05`: pi0.5 VLA (openpi, JAX), joint actions.
- `dm05`: DM0.5 VLA with a memory of past frames, joint actions.
- `openwam-policy`: OpenWAM-alpha world-action model run as a policy, end-effector actions.
- `openwam`: OpenWAM world-action model: predicted camera views and end-effector motion for an instruction.

All are RoboDojo checkpoints for the ARX X5, served through XPolicyLab's adapters.

Experiments and scripts:

- `policy-alone-dev`: a learned policy alone on every task, two development layouts each.
- `policy_alone`, `run_policy_check`, `run_policy_rules_check`: scripted programs (`--script`).

## Configuration

Agent file:

| Key | Meaning |
|---|---|
| `[skills] layers.learned` | turn on `vla` and `wam` |
| `[services] policies` | policy services, in order; `start` uses the first unless it names another |
| `[services] world_models` | world model services |
| `[runtime] strategy_first` | nothing moves before `start(strategy, kind)` |
| `[runtime] policy_progress_seconds` | also end a policy run when the tracked objects have not moved 3 cm for this long |
| `[runtime] post_policy_calls` | model calls after the first run of a handed-over task, then the policy runs on to the end of the episode |

Deploy file, to share one GPU between models:

```toml
[services.g05]
gpu = "auto"
mode = "on_demand"
swap = "learned"        # one loaded at a time
idle_seconds = 600

[services.openwam]
gpu = "auto"
mode = "on_demand"
swap = "learned"
```

See [Services](https://harness.lmms-lab.com/docs/configure/services/).

## Limits and known issues

- The served checkpoints were trained on whole RoboDojo tasks on the simulated ARX X5: from the start pose, with the task's own instruction. Other instructions, one arm, or a start in the middle of a task are outside what they learned. Another robot needs a policy trained for it.
- A policy with memory (`scoped = true`) that is swapped out starts its memory afresh when it loads again.
- Swapping costs wall time, not episode steps: the simulator does not advance while a model loads.
- `predict_future` takes about a minute per call.
- The served policies need RoboDojo's observations; they have no RoboTwin counterpart.
