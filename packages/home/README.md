# Home Space (`packages/home`)

An agent identity's persistent local **Home Space**, implemented as a standard Agent Space Protocol (ASP v0) space.

Serve directly:

```bash
python -m harness.space.serve home --dir /path/to/home --listen ws://127.0.0.1:0
```

Capabilities declared:
- `state: "held"`, `lifetime: "lasting"`
- `participants`: `owner`, `agent`, `guest`
- `forms`: `["text"]`
- `edit`: `add`, `set`, `remove`, `relate`, `unrelate`
- `snapshot` (`restore: true`)
- `views`: built-in workbench bundle served by content hash
- `doors`: `takes: true` with nearest-parent fallback into `home.artifact` / `home.note` / `home.thing`
