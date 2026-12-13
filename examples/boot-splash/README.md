# boot-splash

A complete example package demonstrating The Harness's generic package UI, TUI, and `settings.toml` extension hooks (`ui_plugin`, `chat_commands`, `tui_start`, dynamic `options`, `page`, and `surfaces`).

Installing this package adds:
- A pluggable startup boot animation engine for both the desktop app and terminal TUI (default `off`).
- A lightweight built-in reference splash (`harness` / `极简终端`) that works out of the box in dark and light themes.
- Automatic discovery of external splash theme packages that drop `splashes/<id>.toml` manifests beside their static assets.
- `Settings › General` integration, Command Palette preview entries, and `/boot` (`/splash`) slash commands across GUI and TUI.

## Layout

```text
boot-splash/
├── package.toml                        # declares host extension and boot settings
├── settings.toml                       # dynamic boot.animation choice + desktop-only boot.sound
├── README.md                           # package guide
├── splashes/
│   └── harness.toml                    # built-in minimal reference splash descriptor
├── harness_boot_splash/
│   ├── __init__.py
│   ├── host.py                         # exports ui_plugin, api, chat_commands, tui_start
│   ├── splashes.py                     # discovers splashes/<id>.toml via harness.sdk.packages()
│   ├── tui.py                          # alternate-screen TTY runner and /boot command handler
│   └── default_splash.py               # ANSI terminal frame renderer for the built-in splash
├── ui/static/
│   ├── plugin.mjs                      # desktop UI plugin lifecycle & preview toolbar
│   ├── boot.css                        # curtain, overlay guard, and preview switcher styles
│   ├── harness-splash.mjs              # built-in desktop splash adapter (mount / unmount)
│   └── harness-splash.css              # built-in desktop splash styles (dark & light)
└── tests/
    ├── test_boot_splash.py             # Python SDK boundary, TUI, and live HTTP roundtrip tests
    └── boot.test.mjs                   # headless Node.js plugin and reference splash tests
```

## Try it locally

```bash
# 1. Validate manifest and harness.sdk import boundaries
python tools/check.py examples/boot-splash

# 2. Run the Python and Node.js tests
python -m unittest discover -s examples/boot-splash/tests
node --test examples/boot-splash/tests/boot.test.mjs

# 3. Link it into your local Harness installation
the-harness install ./examples/boot-splash --link --yes
```

Once linked, open **Settings › General › Boot animation** in the desktop app, or run `/boot` in the desktop or terminal chat. Removing or disabling `boot-splash` cleanly removes its settings, commands, and UI plugin without touching core files.

## Adding an external splash theme pack

Any separate Harness package can contribute additional boot animations without modifying `boot-splash` or core:

1. Add `splashes/<id>.toml`:
   ```toml
   id = "aurora"
   title = { en = "Aurora", zh = "极光" }
   aliases = ["northern"]
   entry = "adapter.mjs"                   # relative to ui/static/
   styles = ["splash.css"]                 # relative to ui/static/
   backdrop = { dark = "#101216", light = "#f4f3ef" }
   supports_theme = true
   settings_section = "splash_aurora"      # optional settings.toml section
   tui = "my_splash_pkg.tui:render_frame"  # optional terminal ANSI renderer
   duration = 3.5
   ```
2. Implement `ui/static/adapter.mjs` exporting `async function mount(ctx)` and `function unmount()`.
3. Optionally declare a `settings.toml` section matching `settings_section` with `page = "general"` and `surfaces = ["app"]`; `boot-splash` shows those settings inline whenever that splash is active and exposes them in its preview toolbar.
