# digest-skill

A stdlib-only cookbook example for **The Harness & Ghost Bot** that summarizes local Markdown logs, JSON/JSONL records, and RSS/Atom XML feeds into a clean daily Markdown digest.

## Layout

```text
digest-skill/
├── package.toml            # package name, version, summary, compatible harness range
├── README.md               # package documentation & Behavior Tree trigger recipe
├── skills/digest/
│   ├── skill.toml          # declares the skill mixin, exports, and embodiments
│   ├── __init__.py         # DigestSkill mixin wrapper
│   ├── prompt.md           # concise guidance injected when the package skill is loaded
│   ├── SKILL.md            # Ghost Bot skill card (frontmatter + instructions)
│   ├── program.py          # Python 3.11 stdlib-only digest builder
│   └── test.py             # self-contained skill test (compatible with Ghost Bot `run_test`)
└── tests/
    └── test_digest.py      # deterministic offline unit tests
```

## Verify locally

```bash
# 1. Validate manifest and harness.sdk import boundaries
python tools/check.py examples/digest-skill

# 2. Run the offline unit tests
python -m unittest discover -s examples/digest-skill/tests

# 3. Run the standalone skill test
python examples/digest-skill/skills/digest/test.py

# 4. Link it into your local Harness installation
the-harness install ./examples/digest-skill --link --yes
```

## Using as a Ghost Bot skill

`skills/digest/` follows Ghost Bot's executable skill layout (`SKILL.md` + `program.py` + `test.py`):

- `program.py` uses only the Python 3.11 standard library and avoids module-level side effects so it passes the runtime loader gate.
- `test.py` runs both standalone (`python examples/digest-skill/skills/digest/test.py`) and inside Ghost Bot's isolated `run_test()` harness.

To adopt it directly in an identity's skill library, copy `skills/digest/` into `<identity>/skills/digest/`.

## Behavior Tree trigger recipe

Once the `digest` skill is available to an identity, mount it onto the Growing Behavior Tree under `paced_own` with a `cooldown` decorator so it runs at most once per day when a morning or feed-sync event arrives:

```json
{
  "op": "add",
  "name": "daily_digest_summary",
  "kind": "leaf",
  "parent": "paced_own",
  "when": {
    "event": "feed_sync"
  },
  "decorator": {
    "cooldown": 86400
  },
  "do": {
    "skill": "digest"
  }
}
```

Apply this via `tree_evolve` (or customize `"when"` to match a calendar/cron event such as `"calendar.due"` or `"idle"`).
