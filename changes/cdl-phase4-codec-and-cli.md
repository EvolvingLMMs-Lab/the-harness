---
agent: minor
core: patch
---

Add Phase 4 CDL protocol support: pure-stdlib bidirectional `.cdl` codec (`packages/agent/harness_agent/cdl_codec.py`) covering WAFR 2024 CDL-Core grammar (`typedef`, `feature`, `controller`, `generator`, `behavior`/`action`, `goal:`, `body:` with `let`/`bind ... where`/`assert`/`do`/`achieve`/`commit`/`sequential`/`unordered`/`foreach`/`promotable` `<L, M, R>`, and `eff:`), Appendix D.1 static validator rejecting `while` loops and direct/indirect self-recursive behavior cycles with line/column diagnostics, Skill + Standard Growing Behavior Tree importer/exporter with lossless round-trip and local `achieve` hole compilation, opt-in bounded closed-world symbolic pre-verifier (Crow-IW / Proposition 1), and `harness cdl validate | import | export` CLI commands.
