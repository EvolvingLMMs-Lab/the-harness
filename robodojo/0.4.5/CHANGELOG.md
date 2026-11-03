# Changelog

## 0.4.5

- RoboDojo's assets come with the first run or `harness checkout robodojo` (the README).

## 0.4.4

- For the harness 0.66.1: the xpolicylab connector's kinematics calls use the core's `post_json`.

## 0.4.3

- For the harness 0.65: the XPolicyLab connector's camera images are encoded with the core's `image_data_url`.

## 0.4.2

- For the harness 0.65: the bench config and the dev layouts are written with the core's `atomic_write`.

## 0.4.1

- For the harness 0.64: Motion clips are encoded with the core's `ffmpeg()` (PATH, else imageio-ffmpeg).

## 0.4.0

- For the harness 0.63: The XPolicyLab export installs the skills' requirements from the local-models package (packages/local-models/environment/requirements-skills.txt). Its worker shares the core's BenchWorker (calls, the outcome behind a token claimed once, evaluated once); the connectors take ports from the core.

## 0.3.4

- For the harness 0.62.2: The worker and the XPolicyLab connector use the core's OutcomeToken; the reaper waits on its parent with pid_alive (os.kill(pid, 0) would interrupt it on Windows).

## 0.3.3

- The prompt's API and way of working are in shared-api.md and shared-turns.md, which
  RoboTwin's pack reuses; core.md keeps the ARX X5 (cameras, frames, reach, jaw width,
  speeds) and costs.md RoboDojo's step costs. The text is the same as before, moved,
  except: positions are in the world frame (the name transform() takes), and plan_path's
  waypoints are one per tick.

## 0.3.2

- For the harness 0.62: declares its practice sandbox: none.

## 0.3.1

- The prompt describes the robot's probe when a run that learns has it.

## 0.3.0

- For the harness 0.59: It depends on eval (its export and connectors use the eval package's experiments, runs and lock); its report scores the run pages (host module: score_report).

## 0.2.0

- For the harness 0.58: RoboDojo's connectors, export, report, direct control's actions and the XPolicyLab contract are the package's library (harness_robodojo); harness export and harness report are its commands.

## 0.1.0

- First release as a package of its own (moved out of the harness core).
