# Governance

This document describes how **The Harness & Ghost Bot** (`EvolvingLMMs-Lab/the-harness`) is maintained, how decisions are made, and how active contributors grow into Triage and Maintainer roles.

## Roles

### Contributors
Anyone—human or autonomous agent operating under an owner's authorization—who reports issues, participates in discussions, writes docs/translations, builds packages, or submits pull requests.

### Triage Collaborators
Active community members who consistently help reproduce issues, label and route reports, answer questions in Discussions/Discord, and review community PRs. Maintainers may grant GitHub **Triage** permissions to recurring helpful contributors.

### Maintainers
Core maintainers hold write/merge authority, review architectural RFCs, enforce L4 safety and `harness.sdk` invariants, manage releases, and steward the repository's long-term direction. Active contributors with a track record of high-quality PRs and architectural alignment may be invited to become Maintainers by existing Maintainers.

## Decision Making

- **Routine changes** (bug fixes with regression tests, documentation, UI/TUI polish, self-contained packages/channels): Decided by any Maintainer through normal pull-request review once required CI checks pass.
- **Architectural or protocol changes** (core runtime primitives, L4 safety/approval boundaries, Growing Behavior Tree protocol, `harness.sdk` breaking changes): Proposed via a GitHub Discussion or `needs-rfc` issue first. Maintainers aim for lazy consensus; when trade-offs remain open, the core Maintainers make and document the final call in the thread.
- **Security vulnerabilities**: Handled privately per [SECURITY.md](SECURITY.md) by Maintainers until a patched release is published.

## Standards & Conduct

All participants follow [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) and the engineering invariants in [AGENTS.md](AGENTS.md).
