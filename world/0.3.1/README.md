# world

What an agent remembers of a world it moves in: places and things, where and when they
were seen, which an observer keeps current while the agent acts (the skill `world`:
remember, places, forget). Games, robots and Minecraft depend on it.

Its library, `harness_world`: `WorldMemory` (`world.py`) keeps the coarse places a model
names. `ThingStore` (`things.py`) keeps every cell and creature perception reads: exact
readings outrank a model's guesses until they are a minute old, creatures are followed from
frame to frame, and another space (a dimension) starts an empty store. An embodiment
supplies only its rules: which kinds answer a query, which are empty space, which are solid
(Minecraft's `ThingMap`).

```bash
harness install world
```
