# Changelog

## 0.3.1

- For the harness 0.65: the world skill adds up `usage.cost_usd`.

## 0.3.0

- For the harness 0.64: `harness_world.things.ThingStore`: the cells and creatures perception reads (exact readings outrank guesses until STALE, creatures followed and dropped, another space starts empty); an embodiment gives only its rules.
- `harness_world.world.COMPASS`, the one set of direction words. The observer's replies are read with the core's `json_list()`.

## 0.2.0

- For the harness 0.63: It depends on perception: the observer asks the vlm role, whose client is perception's.

## 0.1.0

- First release as a package of its own (moved out of the harness core).
