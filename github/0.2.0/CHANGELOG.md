# Changelog

## 0.2.0

- New `github` package: your GitHub notifications, through the `gh` command line you are signed in with, are a channel of an agent identity. A review request, a mention, an assignment, a failed CI run or a security alert wakes the agent (`wake = involved`, or `all`, `off`); it can read the thread with its latest comment, mark it read, or comment after approval.
- Background subprocesses on Windows now consistently pass `CREATE_NO_WINDOW` through a shared helper so the desktop app no longer flashes black console windows.
