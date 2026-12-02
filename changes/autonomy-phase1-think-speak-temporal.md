minor: Decouple autonomous thinking from overt messaging with unified timestamps, explicit send/react/presence primitives, and natural closure habits

- Inject local wall-clock timestamps and sender tags uniformly across all conversations (`turn`, `steer`, `wake`, and turn context) without introducing relationship- or channel-specific blackboard variables.
- Make autonomous wakes private/silent by default so internal wrap-up and background work never leak into chat as status reports; add explicit `send`, `react`, and `set_presence` primitives (with `silent_only` and `authority == "other"` L4 boundaries).
- Persist and render lightweight message reactions (`msg_reaction` / `.pe-react-pill` + TUI reaction lines) and peripheral ambient presence (`presence.json` / Desktop App header + TUI status line) from a single source of truth, plus symmetric owner `POST /api/agent/react`.
- Add the evolvable `soft` `conversational_presence` Behavior Tree seed node on `agent/ghost-bot` while keeping `t_min` minimal.
