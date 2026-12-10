## Summary

<!-- Briefly describe what this pull request changes and why. -->

## Related issue / discussion

<!-- Link the issue or discussion this addresses, e.g. Fixes #123. For changes to core runtime, L4 safety boundaries, or the Behavior Tree protocol, please align in an issue or discussion first. -->

## Verification

<!-- Record the exact commands you ran locally, OS/Python version, and pass/fail results. -->

- [ ] Ran affected tests and lint locally (`python -m ruff check --isolated --select E9,F63,F7 src tests`)
- [ ] Added or updated regression/contract tests (required for bug fixes and behavior changes)
- [ ] Added a change note in `changes/<slug>.md` (or confirmed none is needed for docs/tests/CI-only changes) and verified with `python tools/release.py check-pr --base origin/main`
- [ ] Confirmed no secrets, personal paths, or private logs are included in the diff

## AI assistance

<!-- Both human and agent contributors are welcome. Please disclose if an AI coding agent authored or verified this PR. -->

- [ ] No AI assistance used
- [ ] Authored or assisted by an AI agent (reviewed and verified by a human contributor)
