---
app: patch
---

- Dismiss the Right Side Panel when launching Terminal from the Side Panel launcher or narrow overlay mode so `.pg-term-drawer` is never occluded behind `.pg-panel-backdrop`, switch back to `shell` mode, and focus xterm on click.
- Define full 16-color Light/Dark ANSI palettes in `termTheme()` so PowerShell and shell command verbs (`brightYellow`, `brightCyan`, `brightWhite`) stay high-contrast on light themes instead of falling back to xterm neon defaults.
