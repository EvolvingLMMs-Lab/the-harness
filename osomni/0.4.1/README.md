# osomni

The `osomni` package runs the agent on OS-Omni Live: GUI tasks on an Ubuntu 22.04 virtual machine, 48 Linux desktop tasks (native applications such as LibreOffice, Thunderbird, GIMP and Blender) and 48 Web tasks (the Open-series web applications in Chrome on the same VM) in its first release.

## Install

```bash
harness install osomni
```

Outside Python, OS-Omni needs a Linux machine with QEMU and KVM, and:

1. **OS-Omni's checkout** at the revision the harness pins, with its own environment (Python 3.12 or later, `requirements-linux.txt`). The workers run in that environment. `HARNESS_OSOMNI_ROOT` points to a checkout elsewhere.
2. **The VM**: the Hugging Face dataset `Cloudriver/OS-Omni-VM`, `linux/v3`, converted to qcow2 and run under QEMU/KVM with a QMP socket, the guest runtime's port (5001) forwarded to the host, and the snapshot `os_omni_v3_ready`. OS-Omni's headless QEMU guide (`linux_headless.md` in its docs) has the steps. Several VMs run tasks in parallel, one worker each.
3. **The guest runtime's token** in the environment, never in a file of a repository:

   ```bash
   export OS_OMNI_LINUX_RUNTIME_TOKEN=...
   ```

4. **A `[benches.osomni]` table** in your deploy file ([Services](https://harness.lmms-lab.com/docs/configure/services/)), naming the checkout, OS-Omni's interpreter and the VMs:

```toml
[benches.osomni]
checkout = "path/to/OS-Omni"
python = "path/to/OS-Omni/.venv/bin/python"
machines = [
  { runtime_url = "http://localhost:15001", qmp_socket = "path/to/qmp-1.sock" },
  { runtime_url = "http://localhost:15011", qmp_socket = "path/to/qmp-2.sock" },
]
```

## Use

```bash
harness run configs/experiments/osomni-dev.toml --deploy mine --output osomni-dev
harness report osomni-dev
```

`--deploy mine` names the deploy file with the table above. To try programs against one worker you serve yourself, start it in OS-Omni's environment with an options file for one VM and point `harness program` at it:

```toml
# worker.toml
runtime_url = "http://localhost:15001"
qmp_socket = "path/to/qmp-1.sock"
snapshot = "os_omni_v3_ready"
split = "dev"
```

```bash
harness serve --factory benches.osomni.runtime:create_environment --options worker.toml --port 8790
harness program configs/experiments/osomni-dev.toml --set endpoint=http://localhost:8790
```

### Tasks

Every task of the release is an evaluation task, so 12 of each track's 48 are set aside for development: the first 12 by the SHA-256 of their task id, an order that does not depend on their content. In an experiment, `layouts = "procedural"` runs development tasks and `layouts = "eval"` the 36 held-out ones of each track; asking for a task of the other side is an error. `tasks` takes task ids, a track (`linux`, `web`) or `all`. An OS-Omni task has one start state, so seeds number repeated episodes.

### An episode

As in OS-Omni's own QEMU batch runner: the worker restores the snapshot, waits for the guest runtime, fixes the keymap so pyautogui types `<` correctly, and runs the task's initializer (a failed one is an error, not an episode). The model gets the instruction and the full-resolution screenshot, as OS-Omni's screenshot-only agent does, and is not told the step limit. The agent sees the screen through the screenshot contract: states show only the step count, whether the episode ended and the screen size. Neither the model nor its programs learn the task's id or track.

Each input step goes through the desktop shield to the guest; the screen settles 0.3 s after it. The task's step limit counts input steps, as it counts OS-Omni agent actions. The outcome is the task's evaluator on the VM as the episode left it: PASS or FAIL. An evaluator error makes the episode unscorable.

The worker writes OS-Omni's own artifacts under `osomni/<task>/<seed>-<episode>/` in the run's output: `trajectory.jsonl` (one OS-Omni step record per input step; some evaluators count them), `screenshots/`, `result.json` with the initializer and evaluator summaries, and with `capture_end_state` the guest files the task changed.

### How it differs from OS-Omni's agent

| | OS-Omni's agent (reflection + pyautogui) | The Harness |
|---|---|---|
| A model call | one action: a pyautogui code block, WAIT, DONE or FAIL | a program of input steps, a verify, or finish |
| What reaches the guest | any Python run in the guest, shell and files included | clicks, drags, scrolls, keys, text and waits, each checked by the shield |
| Observation | instruction, screenshot, the last 3 in view | the same, plus program output and events |
| Step limit | the task's, one step per action | the task's, one step per input step |
| End | DONE (the evaluator decides) or the step limit | `finish` (the evaluator decides) or the step limit |

## What it provides

- **Bench `osomni`**: OS-Omni Live's Linux desktop and Web tracks, one worker per VM.
- **Embodiment `ubuntu`**: the VM's screen, pointer and keyboard, with the desktop shield.
- **Skill `desktop`** (shared with the `computer` package): input steps, screenshots and `finish`.
- **Experiments**: `configs/experiments/osomni-dev.toml` (the 24 development tasks) and `configs/experiments/osomni-eval.toml` (the 72 held-out tasks, the same configuration).

## Settings

In the deploy file's `[benches.osomni]` table:

| Key | |
|---|---|
| `checkout` | OS-Omni's checkout (default `$HARNESS_OSOMNI_ROOT`) |
| `python` | the interpreter of OS-Omni's environment, which runs the workers |
| `machines` | the VMs, one worker each: `{ runtime_url, qmp_socket }` |

In an experiment's `[worker]` table:

| Key | |
|---|---|
| `snapshot` | the VM snapshot each episode starts from (`os_omni_v3_ready`) |
| `capture_end_state` | archive the guest files the episode changed |
| `max_steps_cap` | the task's step limit, at most this many input steps (the experiments use 180) |
| `report_step_limit` | tell the agent the step limit (default false, as OS-Omni's agent is not told) |
| `settle_seconds` | how long the screen settles after an input step (default 0.3) |

The same Ubuntu VM can also serve as the image of a display workspace in the `computer` package (`computer.vm_image`).

## Limits and known issues

- Linux only, with QEMU and KVM.
- The token must be in the environment of the process that starts the workers.
