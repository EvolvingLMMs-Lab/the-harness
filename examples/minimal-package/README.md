# minimal-package

A minimal starter template for building your own package for **The Harness & Ghost Bot**.

## Layout

```text
minimal-package/
├── package.toml            # package name, version, summary, compatible harness range
├── README.md               # shown on the package page (<= 1,500 words)
├── skills/hello/
│   ├── skill.toml          # declares the skill mixin, exports, and embodiments
│   ├── __init__.py         # Python mixin implementation (import harness only via harness.sdk)
│   └── prompt.md           # concise guidance injected when the skill is loaded
└── tests/
    └── test_hello.py       # offline unit tests
```

## Try it locally

```bash
# 1. Validate manifest and harness.sdk import boundaries
python tools/check.py examples/minimal-package

# 2. Run the offline tests
python -m unittest discover -s examples/minimal-package/tests

# 3. Link it into your local Harness installation
the-harness install ./examples/minimal-package --link --yes
```

## Customize it

1. Copy this folder to your own repository or under `packages/<your-name>/`.
2. Update `name`, `summary`, and `license` in `package.toml`.
3. Replace `skills/hello/` with your own skills, services, settings, or CLI commands.
4. Keep core imports strictly under `harness.sdk` and verify with `python tools/check.py <path>`.
