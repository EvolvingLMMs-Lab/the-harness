# robot

The robot package lets the harness drive dual-arm robots: the robot session, the skills that move the arms, guards and controllers on every tick, the shield, the ARX X5 and PiPER embodiments, and the kinematics service.

## Install

```bash
harness install robot
```

A run on a robot installs it by itself the first time it needs it (`packages.auto_install`, see [Packages](https://harness.lmms-lab.com/docs/configure/packages/)).

Outside Python you need:

- a robot to drive: a simulator from a benchmark package (`robodojo`, `robotwin`), or a real robot through an evaluator's client (see [Run on a real robot](#run-on-a-real-robot));
- for a robot outside a simulator (an exported policy, a real robot), an NVIDIA GPU for the kinematics service (about 2 GB). It runs RoboDojo's cuRobo planner and robot description, so it runs in RoboDojo's environment, installed on first use or with `harness install robodojo`. Simulator workers answer `fk`, `ik` and `plan_path` themselves.

## Use

The model writes programs, and programs call skills. On a robot, a command is the joint vector of both arms, and every motion is a **bounded execution**: it runs tick by tick until it completes, a predicate or guard fires, it leaves its region, or `max_seconds` passes. It then returns a trace that ends with an **event**.

```python
def back_off(trace):
    home()                       # returning None (or True) resolves the event here

on("REGION_EXIT", back_off)
when(lambda obs: obs["left_ee"][2] < TABLE_Z + 0.02, "stop")   # a guard, checked every tick

state = get_state()              # joints, link6 poses, grippers, step
trace = move_eef("left_arm", target_pose, max_seconds=5)
print(trace.event.kind)          # COMPLETED, GUARD_TRIGGERED, ...
finish("done")
```

| Event | Meaning |
|---|---|
| `COMPLETED`, `PREDICATE_SATISFIED` | the execution did what it was asked (`until` held) |
| `TIMEOUT` | `max_seconds` passed |
| `BLOCKED` | the arm stopped short of its target (more than 1 cm or 0.05 rad after settling) |
| `GUARD_TRIGGERED` (or the guard's own event name) | a guard fired |
| `REGION_EXIT` | an arm left the region the execution was given |
| `SHIELD_REJECTED` | the shield refused a command, with its reasons |
| `REACTIVE_FAULT` | a guard or controller failed or ran over its time budget |
| `SKILL_ERROR` | a skill could not do what was asked |
| `EPISODE_ENDED` | the benchmark ended the episode |

A non-nominal event goes to the handler the program registered with `on(event, handler)`; `handler(trace)` returns `False` to pass it on. Without a handler, or when it returns `False`, the program stops and the model is called with the trace.

### Guards and controllers

Guards and controllers run on every control tick (25 Hz on the ARX X5) without asking the model:

- `when(predicate, action)`: when the predicate holds, `stop`, `hold`, `open_gripper`, or raise an event of that name.
- `watch(signal, low, high)`: a guard on a numeric signal leaving a range, such as `"left_gripper"` or `"left_ee.2"`.
- `clear_guards(names=None)`.
- `run_controller(fn, until, max_seconds, region, hz, cameras, camera_hz)`: `fn(obs)` returns joint, end-effector (`left_eef` / `right_eef`, solved by IK) or gripper targets, or `None` to stop. With `cameras`, `obs` also carries fresh images and calibration, for visual servoing.

Each call of a guard or controller has a time budget (`runtime.reactive_budget_ms`) and may not do I/O, sleep or call a model; a violation ends the execution with `REACTIVE_FAULT`.

### The shield

The shield runs in the worker, outside the programs' reach, and checks every command of every tick. It rejects commands that are bugs and changes nothing else: it never clamps, shortens or slows a command.

| Check | Rejects |
|---|---|
| shape, finite | a malformed command |
| joint limits | a target further past a limit than the joint already is (1e-3 rad tolerance) |
| joint jump | an arm joint jumping more than `max_joint_jump_rad` from both the last accepted command and the measured state |
| workspace | an end effector further outside the workspace box than it already is |
| Cartesian jump | an end effector jumping more than `max_cartesian_jump_m` from both the last command and the measured pose |

A rejected command is not executed; the execution ends with `SHIELD_REJECTED` and the reasons. The limits come from the embodiment's `[shield]` table; a benchmark's experiment may override them in `[worker] shield`.

### Run on a real robot

A real robot is reached the way an evaluator reaches it: you export the agent as an XPolicyLab policy folder, and the evaluator's client drives the robot and calls the policy. The robot is an embodiment profile plus a kinematics service for it.

1. **Calibrate the profile.** `embodiments/<name>/embodiment.toml` holds what the agent may know about the robot. `embodiments/piper` ships with the PiPER's URDF facts and `calibrated = false`. Measure on your rig and write:

   | Key | What to measure |
   |---|---|
   | `arm_bases` | each arm's mount pose in the env frame |
   | `table_z` | the table top's height in the env frame |
   | `[shield] workspace` | the box the fingertips may reach without hitting the rig |
   | `[calibration.<camera>]` | intrinsics and `camera_to_world` (head camera) or `camera_on_link6` (wrist cameras), OpenCV convention |
   | `gripper_empty_opening`, `gripper_full_stroke_seconds` | the reading of an empty closed gripper, and the time of a full stroke |
   | `control_hz` | the rate at which the client asks for actions |
   | `kinematics_service`, `planner_world` | a service of kind `kinematics` (fk, ik, plan_path) for this robot, and its planner's world |

   Then set `calibrated = true`.

2. **Export and run.**

   ```bash
   harness export xpolicylab --name TheHarness --out XPolicyLab/policy/TheHarness --embodiment piper
   ```

   The export refuses an uncalibrated profile, and a profile other than the ARX X5 that names no `kinematics_service` of its own. Run the folder like any XPolicyLab policy on the robot's client. Keep a person at the emergency stop during every trial; the traces record every shield rejection.

On a new robot with a calibrated profile and its kinematics service, joint-space programs, guards, handlers and the shield work as they do in simulation. See the limits below for what does not carry over.

## What it provides

Skills:

- `core`: `get_state`, `get_observation`, `show`, `finish`, `ARMS`, `CONTROL_HZ`.
- `motion`: `move_joints`, `move_eef`, `open_gripper`, `close_gripper`, `holding`, `hold`, `home`.
- `kinematics`: `fk`, `ik`, `plan_path` (needs the kinematics service).
- `geometry`: frames, link6 and fingertip poses, camera geometry (`transform`, `pixel_to_plane`, `mask_to_plane`, `link6_for_tip`, `fingertip_of`, `TABLE_Z`).
- `grasping`: `plan_grasp` on a mask: top-down, pitched, side, part and rim grasps.
- `eef`: tools by object id: `locate`, `pick`, `release`, `transfer`, `push`, `move_tip` (needs a segmenter from the `perception` package).
- `manipulation`: `pick`, `place` and `push` by name (optional; replaces `eef`, needs a segmenter and pointing).
- `reactive`: `when`, `watch`, `clear_guards`, `run_controller`.
- `handlers`: `on(event, handler)`.
- `reflexes`: `intercept`, catching an object moving past with a visual-servo controller (optional; needs a segmenter).
- `arm_probe`: `probe`, `probe_summary`: in a run that learns, each joint and gripper moved a little under the shield and measured from the state and cameras ([Learn an environment](https://harness.lmms-lab.com/docs/learn/learn-an-environment/)).

Embodiments:

- `arx_x5`: two ARX X5 arms with parallel grippers, 25 Hz, cameras `cam_head`, `cam_left_wrist`, `cam_right_wrist`.
- `piper`: two AgileX PiPER arms with parallel grippers, 25 Hz, the same three cameras; not calibrated.
- `fakerobot`: made-up arms drawn by NumPy (bench `fakerobot`: `pick`, `place`; experiments `fakerobot`, `fakerobot-learned`).

Services:

- `kinematics`: ARX X5 fk, ik and plan_path through RoboDojo's cuRobo planner, without the simulator.

## Configuration

In the agent file:

```toml
[skills]
layers = { reactive = true, handlers = true }   # guards, controllers and handlers (both on by default)
enable = ["manipulation"]                       # optional skills
disable = ["eef"]                               # eef and manipulation are never on together

[runtime]
reactive_budget_ms = 20.0       # time a guard or controller may take per tick (default 5)
default_max_seconds = 30.0      # bound of a motion that gives no max_seconds
cameras = ["cam_head", "cam_left_wrist", "cam_right_wrist"]
```

In an embodiment profile: the keys of the calibration table above, `action_low` / `action_high` (the shield's joint bounds), `tip_offset_m`, `tool_axis_link6`, and `[shield] max_joint_jump_rad`, `max_cartesian_jump_m`, `workspace`. `harness config` shows which skills are on and why the others dropped. See [Configuration](https://harness.lmms-lab.com/docs/configure/configuration/) and [Services](https://harness.lmms-lab.com/docs/configure/services/).

## Limits and known issues

- The analytic skills (`locate`, `pick`, `release`, `push`) assume the ARX X5's tool along link6's x axis. A robot whose tool points along another axis (the PiPER's `tool_axis_link6 = [0, 0, 1]`) runs joint-space programs, guards, controllers and learned policies, but not these skills.
- The `kinematics` service is the ARX X5's. Another robot needs a kinematics service of its own before `fk`, `ik`, `plan_path`, the shield's workspace check or the Cartesian jump check can run for it.
- Learned policies trained for the simulated ARX X5 do not transfer to another robot; you need a policy trained for that robot.
- The `eef` tools are tuned to the ARX X5 on RoboDojo (table height, parking spots, jaw width). On other robots, use `manipulation` instead.
- `eef` and `manipulation` export some of the same names; requesting both is an error.
- Contact-rich motions are not deterministic from run to run, so the same program can end differently on unchanged code.
