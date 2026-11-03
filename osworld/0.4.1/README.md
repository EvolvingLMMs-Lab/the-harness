# osworld

The `osworld` package runs the agent on OSWorld (xlang-ai/OSWorld): 361 desktop tasks (`test_nogdrive`, the Verified set without the Google Drive tasks) on an Ubuntu virtual machine, in ten domains: Chrome, GIMP, LibreOffice Calc, Impress and Writer, multi-application, the OS, Thunderbird, VLC and VS Code.

## Install

```bash
harness install osworld
```

Outside Python, OSWorld needs a Linux machine with Docker and KVM, and:

1. **OSWorld's checkout** at the revision the harness pins, with its own environment (Python 3.12, `uv sync`; the `agp-client` submodule is not needed). The workers run in that environment. `HARNESS_OSWORLD_ROOT` points to a checkout elsewhere.
2. **The VM image**: `Ubuntu.qcow2` from the Hugging Face dataset `xlangai/ubuntu_osworld` (extracted from `Ubuntu.qcow2.zip`). OSWorld's Docker provider runs it (image `happysixd/osworld-docker`, KVM), mounted read-only; each reset restarts the container from it.
3. **A `[benches.osworld]` table** in your deploy file ([Services](https://harness.lmms-lab.com/docs/configure/services/)), naming the checkout, OSWorld's interpreter, the image and how many VMs run at once:

```toml
[benches.osworld]
checkout = "path/to/OSWorld"
python = "path/to/OSWorld/.venv/bin/python"
vm = "path/to/OSWorld/docker_vm_data/Ubuntu.qcow2"
vms = 4
```

## Use

```bash
harness run configs/experiments/osworld-dev.toml --deploy mine --output osworld-dev
harness report osworld-dev
```

`--deploy mine` names the deploy file with the table above. Each VM runs one worker; `vms` sets how many tasks run at once.

### Tasks

A task is named `<domain>.<id>`. Two tasks of each domain are set aside for development, chosen by the SHA-256 of their id: 20 development tasks and 341 held-out ones. In an experiment, `layouts = "procedural"` runs development tasks and `layouts = "eval"` the held-out ones; asking for a task of the other side is an error. `tasks` takes task names, domains (`chrome`, `os`, ...) or `all`. An OSWorld task has one start state, so seeds number repeated episodes.

### An episode

As in OSWorld's own runner: the VM is reset to the task's configuration (files, launched applications, Chrome's tabs), it waits 60 s, then the model gets the instruction and the 1920 x 1080 screenshot. The agent sees the screen through the screenshot contract: states show only the step count, whether the episode ended and the screen size. Neither the model nor its programs learn the task's name or domain.

Each input step passes the desktop shield and becomes one pyautogui statement run on the VM, sent once (a step that may have run is never sent again); the screen settles 0.3 s after it. The step limit counts input steps. The prompt is the desktop prompt with OSWorld's computer section (its dock, the sudo password).

Some tasks cannot be done; their evaluator scores 1 only when the agent says so. `finish("why", infeasible=True)` sends OSWorld's `FAIL` and ends the episode. The outcome is OSWorld's evaluator, run 20 s after the end on the VM as the episode left it: a score from 0 to 1, success at 1. An evaluator error makes the episode unscorable.

The worker writes `osworld/<task>/<seed>-<episode>/` in the run's output: `traj.jsonl` (one record per input step, with its pyautogui code), the screenshots and `result.json`.

### OSWorld's own agent

The package also runs OSWorld's `PromptAgent` (screenshot only, pyautogui) on the same tasks, in OSWorld's environment and loop with its defaults, for comparison. Run it with OSWorld's interpreter, with the harness and this package importable there:

```bash
path/to/OSWorld/.venv/bin/python -m benches.osworld.baseline \
  --vm path/to/Ubuntu.qcow2 --tasks all --split dev --max-steps 50 --model MODEL --vms 4 --output osworld-baseline
```

Both are limited to the same number of model calls. How they differ:

| | OSWorld's PromptAgent | The Harness |
|---|---|---|
| A model call | one pyautogui code block (any Python in the guest), WAIT, DONE or FAIL | a program of input steps, a verify, or finish |
| What reaches the guest | the code block as written | clicks, drags, scrolls, keys, text and waits, each checked by the shield |
| Observation | instruction, screenshot, the last 3 turns in view | the same, plus program output and events |
| Sampling | temperature 1.0, top_p 0.9, 1500 output tokens | the model's defaults |
| End | DONE, FAIL or `max_steps` model calls | `finish`, `finish(infeasible=True)` or the call budget |

## What it provides

- **Bench `osworld`**: OSWorld's tasks on OSWorld's Docker VM, one worker per VM.
- **Embodiment `osworld`**: the Ubuntu VM's 1920 x 1080 screen, pointer and keyboard, with the desktop shield.
- **Skill `desktop`** (shared with the `computer` package): input steps, screenshots and `finish`, here with `infeasible=True`.
- **Experiments**: `configs/experiments/osworld-dev.toml` (development tasks, 50 model calls an episode) and `configs/experiments/osworld-eval.toml` (the held-out tasks, the same configuration).

## Settings

In the deploy file's `[benches.osworld]` table:

| Key | |
|---|---|
| `checkout` | OSWorld's checkout (default `$HARNESS_OSWORLD_ROOT`) |
| `python` | the interpreter of OSWorld's environment, which runs the workers |
| `vm` | the VM image the Docker provider boots read-only |
| `vms` | how many VMs run at once, one worker each (default 1) |

In an experiment's `[worker]` table:

| Key | |
|---|---|
| `max_steps_cap` | the episode's input steps at most this many (the experiments use 150: three per model call) |
| `settle_seconds` | how long the screen settles after an input step (default 0.3) |
| `ready_seconds` | how long the VM settles after the task's setup (default 60) |
| `evaluate_delay_seconds` | how long before the evaluator runs (default 20) |

## Limits and known issues

- Linux only, with Docker and KVM; the Google Drive tasks are not included.
- `finish(infeasible=True)` is offered only on benches that score it; elsewhere it is refused.
- `PromptAgent`'s OpenAI-compatible branch takes only `gpt` models.
