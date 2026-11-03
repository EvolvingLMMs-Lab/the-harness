# Changelog

## 0.4.2

- For the harness 0.66: `show()` is the episode core's (the robot session's `show_format` is jpeg); the session decodes with `decode_data_url`, the eef skill encodes with `image_data_url`.

## 0.4.1

- For the harness 0.64: The arm probe's camera change is perception's `frames.diff` (with its mask), and its live time the core's `active.Deadline`.

## 0.4.0

- For the harness 0.63: Its dependencies' new versions. fakerobot names no port of its own.

## 0.3.3

- For the harness 0.62.2: The fake robot uses the core's OutcomeToken; the shield's finite check and rejection are the core's (a bool is not a number).

## 0.3.2

- For the harness 0.62: the made-up robot's practice sandbox (`place` a cube, `reset` the cubes) in its learning variant (`pick-learn`) only.

## 0.3.1

- For the harness 0.60: it depends on eval (the fakerobot experiments); the robot's body probe (`arm_probe`: `probe()` and `probe_summary()`, its drills and its lines of the learning goal), and the made-up robot `fakerobot` (embodiment, bench and experiments) for learning without a simulator.

## 0.3.0

- For the harness 0.59: It depends on world.

## 0.2.0

- For the harness 0.58: The robot's session, shield and arm geometry are the package's library (harness_robot), with the robot kind and the robot's base skill (core).

## 0.1.0

- First release as a package of its own (moved out of the harness core).
