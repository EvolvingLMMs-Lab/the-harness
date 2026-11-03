# Changelog

## 0.5.1

- For the harness 0.66: `show()` is the episode core's (png); `png_data_url` goes; the session decodes with `decode_data_url` and the fake game encodes with `image_data_url`.

## 0.5.0

- For the harness 0.64: Depends on perception: the probe reads every input's effect off its frame difference (`harness_perception.frames.diff`); `measure.diff`, `shift_between`, `gray` and `THRESHOLD` go, `measure.py` keeps `scale` and `still_boxes`.
- The probe's live time is the core's `active.Deadline`; its own `_OutOfTime` goes.

## 0.4.0

- For the harness 0.63: Its dependencies' new versions. fakegame names no port of its own.

## 0.3.2

- For the harness 0.62.2: The fake game and the sub-agent view use the core's OutcomeToken: one claim per episode, a wrong token or a second claim is a PermissionError. The game shield's checks are the core's: a point is on the screen when 0 <= x < width, as on a computer.

## 0.3.1

- For the harness 0.60: the probe is the game's body probe: `probe()` (probe_inputs, its table kept in the library) and `probe_summary()`, and its `[probe]` lines of the learning goal.

## 0.3.0

- For the harness 0.59: A game's view (harness_game/viewing.py) is the package's, named by its kind (kinds.toml place); it depends on world and eval.

## 0.2.0

- For the harness 0.58: The game's session and shield are the package's library (harness_game), with the game kind.

## 0.1.0

- First release as a package of its own (moved out of the harness core).
