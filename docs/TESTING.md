# Local testing before a pull request

The public repository runs `.github/workflows/checks.yml` on pull requests and pushes to `main`. The required check `lint-and-tests` passes when all of these have: `static` (lint, package boundaries, change note), `python` (every Python test file, in parts, on Linux with Python 3.11 and on Windows with Python 3.12), `js-tests` (every `*.test.mjs`, with Chrome) and, when the desktop shell changed, `rust-check` (clippy and `cargo test`). The `terminal` jobs run the terminal chat's tests on Linux, macOS and Windows with Python 3.12 and its pinned libraries. Tests do not require model keys, a simulator, or a foreground desktop.

A test is in the checks because of where its file is: `tests/test_*.py`, `packages/*/tests/test_*.py`, and `*.test.mjs` in `tests/`, `packages/*/tests/`, `plugins/*/tests/` or the desktop app's `static/js/`. There is no list to add it to. The names `tests/test_tui_*.py` and `tests/test_terminal_*.py` are the terminal chat's. `tests/test_other_strengths_agent.py` takes about an hour, so `.github/workflows/nightly.yml` runs it.

Run the checks from the repository root with the runner that CI uses, `tools/dev_check.py`. It runs each Python test file in a process of its own, goes on after a failure, and ends with the files that failed and the tests that were skipped, with their reasons:

```bash
# The files your change affects
python tools/dev_check.py --only python --match test_packages 'test_world_agent_*'
python tools/dev_check.py --only js --match '*_browser'

# Whole groups
python tools/dev_check.py --only lint packages
python tools/dev_check.py --only terminal
python tools/dev_check.py --only pr --base origin/main

# All that a pull request needs, but for the terminal (more than half an hour)
python tools/dev_check.py
```

Use `python tools/dev_check.py --list` to see the groups and the files in each.

For the Windows-specific ConPTY checks, use Python 3.12 with
`prompt-toolkit==3.0.52`, `rich` and `pywinpty==3.1.2`. On Windows, run:

```bash
python tools/dev_check.py --only terminal --match test_tui_resize test_tui_details
```

On macOS and Linux, `test_tui_resize_tmux.py` starts the real Chat layout in a private tmux server, changes its terminal size, and checks scrollback, complete wide-character drafts and separator counts. Install tmux before running it; it never opens a foreground window. The `terminal` CI job also checks the installed wheel outside its checkout and the npm launcher's exit signals.

The resize checks launch the actual Chat layout in ConPTY, resize the console and
inspect its native character buffer. They verify separator counts, draft input,
transcript preservation and wide-character prompts without a model or desktop UI.

Lint checks syntax and invalid control flow; it does not enforce formatting, unused imports, or undefined-name rules. The `terminal` jobs also verify an installed wheel (Linux and macOS). Live integrations, and tests that skip on both Linux and Windows, remain outside CI.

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

Some tests need more:

- `packages/dingtalk/tests` need `packages/dingtalk/requirements.txt`. Two tests of `tests/test_views.py` need NumPy and Pillow.
- The group `terminal` needs the libraries the chat pins (`python -m pip install -e ".[dev]"`),
  on macOS and Linux tmux, on Windows `pywinpty==3.1.2`, and Node.js 18 or newer (the launcher's
  `engines.node`; CI runs Node.js 24) on the `PATH` or named in `HARNESS_TEST_NODE`.
- `tests/*_browser.test.mjs` need Chrome, installed or named in `HARNESS_TEST_CHROME`. With
  `HARNESS_SCREENSHOT_DIR` set they keep pictures of the pages there.
- `tests/test_documents.py` needs the libraries that read documents, in the interpreter that
  `HARNESS_DOCUMENTS_PYTHON` names. With `packages/documents` on `PYTHONPATH` this installs them
  as the package does itself, and prints that interpreter:
  `python -c "import harness_documents; print(harness_documents.interpreter())"`

Without a library, a browser or a terminal that it needs a test is skipped, and the runner says so at the end.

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
suite. Internal cross-package checks are maintained separately.
Installation and entrypoint changes require an installed wheel outside the checkout and
representative actual task execution. Report scripted transport checks separately from model quality.

For documentation and generated-reference changes, also run these from `docs/`:

```bash
deno task check
deno task test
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
