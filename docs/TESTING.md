# Local testing before a pull request

The public repository runs `.github/workflows/checks.yml` on pull requests and pushes to `main`. The `lint-and-tests` job runs on Linux with Python 3.11 and Node.js 24; the `terminal` job runs on macOS and Linux with Python 3.12, Node.js 24, tmux, and pinned UI dependencies. Tests do not require model keys, a simulator, or a foreground desktop.

Run the `lint-and-tests` checks from the repository root:

```bash
python -m ruff check --isolated --select E9,F63,F7 src tests
python -m unittest discover -s tests -p test_packages.py
python -m unittest discover -s tests -p test_cli.py
python -m unittest discover -s tests -p test_model_attribution.py
python -m unittest discover -s tests -p test_configuration_recovery.py
python -m unittest discover -s tests -p test_package_recovery.py
python -m unittest discover -s tests -p test_package_dependency_recovery.py
python -m unittest discover -s tests -p test_package_source_recovery.py
python -m unittest discover -s tests -p test_environment_recovery.py
python -m unittest discover -s tests -p test_session_recovery.py
python -m unittest discover -s tests -p test_provider_feedback.py
python -m unittest discover -s tests -p test_cli_prepare.py
python -m unittest discover -s tests -p test_release_notes.py
node --test packages/app/ui/static/js/*.test.mjs
PYTHONPATH=src:packages/agent:packages/external-agents:packages/workspace:tests \
  python -m unittest -v \
    test_commons_ergonomics_and_safety \
    test_memory_usage_stats \
    test_memory_full_consolidation_deadlock \
    test_commons_room_read_position \
    test_handoff_silent_delivery_receipt \
    test_unified_self_last_mile_live_visibility \
    test_unified_self_continuity \
    test_commons_unicode_room_creation \
    test_commons_room_and_message_mgmt
python tools/release.py check-pr --base origin/main
```

On Windows, separate `PYTHONPATH` entries with `;` instead of `:`.

For the Windows-specific ConPTY checks, use Python 3.12 with
`prompt-toolkit==3.0.52`, `rich` and `pywinpty==3.1.2`. On Windows, run:

```bash
python -m unittest discover -s tests -p test_tui_resize.py -v
python -m unittest discover -s tests -p test_tui_details.py -v
```

On macOS and Linux, `test_tui_resize_tmux.py` starts the real Chat layout in a private tmux server, changes its terminal size, and checks scrollback, complete wide-character drafts and separator counts. Install tmux before running it; it never opens a foreground window. The `terminal` CI job also checks the installed wheel outside its checkout and the npm launcher's exit signals.

The resize checks launch the actual Chat layout in ConPTY, resize the console and
inspect its native character buffer. They verify separator counts, draft input,
transcript preservation and wide-character prompts without a model or desktop UI.

Lint checks syntax and invalid control flow; it does not enforce formatting, unused imports, or undefined-name rules. The `lint-and-tests` job covers offline package management, the CLI entrypoint, model attribution headers, recovery and release-note contracts, desktop app frontend JS tests, and core Ghost Bot memory/Commons/unified-self contracts, plus PR change-note validation. The `terminal` job also verifies an installed wheel; the full suite, docs build, and live integrations remain outside CI.

Authors and agents must still run the required checks for their change locally before opening a PR or pushing an update. Keep the actual results in the PR description; passing CI does not validate contracts outside its coverage.

## Prepare the environment

Use Python 3.11 or newer in an isolated environment:

```bash
python -m venv .venv-test
. .venv-test/bin/activate
python -m pip install -e .
python -m unittest discover -s tests -p test_packages.py
```

Core and package-management checks use the standard library. For an affected worker,
prepare the dependencies declared by that package's manifest. Desktop/browser integration
checks need the corresponding platform and installed browser; a skip is not evidence.
Checks must not download dependencies or make paid model calls. Real model acceptance
runs are separate, explicitly scoped tasks with their own budget and provenance.

The whole suite (`python -m unittest discover -s tests`) also covers the terminal chat
and the npm launcher. Before running it, install the terminal libraries the chat pins
(`harness.tui.LIBRARIES`), and have tmux and Node.js 18 or newer (the launcher's
`engines.node`; CI runs Node.js 24) on the `PATH`, or name that Node.js in `HARNESS_TEST_NODE`:

```bash
python -m pip install "prompt_toolkit==3.0.52" "rich==15.0.0"
```

Tests set the model key they need themselves; run the suite with `OPENROUTER_API_KEY`
unset so that none of them depends on a key of yours.

For documentation or anything that changes generated references (CLI help, config
keys, skills, services, defaults or Python API docstrings), prepare Deno 2.9.x and the
site dependencies before running checks:

```bash
cd docs
deno install --frozen
```

See [the documentation workflow](README.md) for the site's setup and preview.

## Required checks

Run only checks for the affected modules and integration boundaries. Do not run the full
suite. Public checks live in `tests/`; internal cross-package checks are maintained separately.
Installation and entrypoint changes require an installed wheel outside the checkout and
representative actual task execution. Report scripted transport checks separately from model quality.

For documentation and generated-reference changes, also run these from `docs/`:

```bash
deno task check
deno task build
deno task check:bundle
```

Missing site dependencies do not satisfy the documentation gate. Do not skip type
checks, the build or size budgets when the change affects them. Keep
English and Chinese documentation consistent; edit generated English references at
their source and update the authored Chinese references.

Changes to installation, packaging, resources shipped in the wheel or entrypoints
also need an installed-wheel smoke check in a clean environment outside the checkout.
Exercise the affected entrypoint using synthetic fixtures or a local worker and check
that no source-checkout import or undeclared dependency is masking a failure.

For a platform-specific change, run the affected tests on that platform. Live
simulator/model evaluations are separate, explicitly scoped runs, not unit tests.
Use development layouts and the repository's evidence rules for agent-quality claims;
neither a mock nor a recorded observation replay is a fresh closed-loop result.

## When to add tests

| Change | Required evidence |
|---|---|
| New functional behavior or a changed contract | Add or extend a test that asserts the externally observable result, plus relevant failure paths and boundary cases. |
| Bug fix | Add or extend a regression that reproduces the failure on the old code and passes with the fix. |
| Persistence, resume, concurrency or budget behavior | Test the affected interruption, duplicate-execution, ownership, accounting or limit boundary, as applicable. |
| Performance-sensitive behavior | Add a regression test or repeatable benchmark appropriate to the claim, and measure before/after using the same workload, budget, environment and hardware. |
| Prose, formatting or a reversible change without behavior/performance impact | Run the required existing checks; no new test is needed. |

Tests should verify the contract, not duplicate the implementation or assert private
helper structure. Prefer deterministic work-count, allocation or concurrency-limit
assertions for ordinary regressions. For latency, throughput or memory claims, report
repeated measurements, their spread and the relevant resource/call/cost figures. Use
a representative workload and justify any threshold from the measurements; avoid
fragile wall-clock assertions on shared machines. Do not call a performance change an
improvement solely because its correctness tests pass.

## PR evidence and updates

Before publishing, confirm that the required checks pass for the current change.
After a further behavior change, rerun the affected checks. If
the environment or a required check is blocked, report the exact blocker and complete
the validation before opening or updating the PR.

In the PR description, record:

- The tested revision or working-tree state, OS, Python version and relevant tools.
- Exact commands, pass/fail results and skipped tests with their reasons. Distinguish
  platform skips unrelated to the change from missing validation of changed behavior.
- New or updated tests and the contract or regression they verify.
- For performance-sensitive work, the benchmark, workload, before/after measurements,
  repeated-run spread, resource/call/cost figures and measurement conditions.

Keep logs and run artifacts outside Git. Update the PR description after validation;
do not post progress-only comments or imply that checks outside CI coverage have passed.
