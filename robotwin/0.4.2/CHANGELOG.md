# Changelog

## 0.4.2

- RoboTwin's assets come with the first run or `harness checkout robotwin` (the README).

## 0.4.1

- For the harness 0.65: camera images are encoded with the core's `image_data_url`.

## 0.4.0

- For the harness 0.63: Its dependencies' new versions. Its worker shares the core's BenchWorker (calls, the outcome behind a token claimed once).

## 0.3.4

- For the harness 0.62.2: The outcome token is the core's OutcomeToken.

## 0.3.3

- The prompt reuses RoboDojo's shared-turns.md and shared-api.md instead of a copy that
  had drifted; core.md keeps only the ALOHA (cameras, frames, randomized table, gripper,
  reach, jaw width, speeds). So it now works in short programs like RoboDojo's, and
  describes pick(near=), place's surface, contact and warning, ik's branch flips, push,
  press, watch_scene and home as the code has them.
- Depends on robodojo 0.3.3, which has these sections.

## 0.3.2

- For the harness 0.62: declares its practice sandbox: none yet.

## 0.3.1

- The prompt describes the robot's probe when a run that learns has it.

## 0.3.0

- For the harness 0.59: It depends on eval.

## 0.2.0

- For the harness 0.58: Imports what moved out of harness.sdk from the packages that hold it now.

## 0.1.0

- First release as a package of its own (moved out of the harness core).
