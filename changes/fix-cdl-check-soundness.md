---
agent: patch
core: patch
---

Harden CDL check soundness: include `check_disputed` in `achieve_rate` denominator and block promotion when `check_needs_repair` is set (while keeping disputed runs exempt from demotion), require explicit `expect` on inline `observe` dispute evidence and same-skill ownership on `experience:` dispute rows, enforce the L4 read-only guard on all `program` `check.py` evaluations with a pre-execution baseline check distinguishing `already_satisfied` from genuine state-transition achievement, and compare concrete literal goal arguments case-sensitively in `cdl_goal_matches`.
