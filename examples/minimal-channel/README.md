# minimal-channel

A minimal, runnable **Agent Space Protocol (ASP)** chat channel starter for **The Harness & Ghost Bot**.

Desktop App, Terminal TUI (`/channels`), and CLI all read `spaces/echo.toml` directly—you do not need to edit any frontend code to add a new chat service.

## Layout

```text
minimal-channel/
├── package.toml                 # package manifest
├── README.md                    # package documentation (<= 1,500 words)
├── spaces/
│   └── echo.toml                # declarative [channel] fields, login, groups, admission, messages, things
├── minimal_channel/
│   ├── __init__.py
│   └── space.py                 # ASP Space server implementing every declared verb & event
└── tests/
    └── test_echo.py             # fully offline end-to-end tests
```

## Verify locally

```bash
# 1. Validate manifest and harness.sdk import boundaries
python tools/check.py examples/minimal-channel

# 2. Run the offline tests
python -m unittest discover -s examples/minimal-channel/tests

# 3. Link into your local Harness installation
the-harness install ./examples/minimal-channel --link --yes
```

## Turning this into Telegram, Discord, Slack, or Feishu

1. Rename `minimal_channel` and `spaces/echo.toml` to your service name (e.g. `telegram`).
2. Declare secrets with `kind = "secret"` and `env = "HARNESS_<NAME>_TOKEN"` so tokens never touch config JSON files.
3. Replace `receive_inbound(...)` with your transport listener (long-polling or WebSocket) and `_deliver(...)` with your outbound API call.
4. Keep an offline mock/simulator test under `tests/` so CI runs with zero live credentials.
