---
area: core
kind: fix
---
Use `python.exe` instead of `pythonw.exe` in `script_python()` on Windows when a sibling console interpreter exists, so terminal commands run through `utf8_console.py` preserve stdout and hooks run through `gate.py` preserve exit codes when the host is started by `pythonw.exe` (such as via login autostart).
