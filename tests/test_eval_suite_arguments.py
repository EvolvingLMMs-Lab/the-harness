"""The suite options `the-harness run` cannot run are refused by the preview as by the run."""
from __future__ import annotations

import sys
from types import SimpleNamespace
from unittest import TestCase, mock

import helpers

for package in ("eval", "local-models"):
    sys.path.insert(0, str(helpers.ROOT / "packages" / package))

from harness.sdk import UsageError  # noqa: E402


def experiment(**budget):
    return SimpleNamespace(budget=budget, deploy=None, agent=None, path=None, tasks=["free"], seeds=[0])


class CheckArgumentsTests(TestCase):
    def check(self, run=None, **options):
        from harness_eval.suite import check_arguments

        return check_arguments(run or experiment(), **options)

    def test_a_zero_cost_cap_is_refused_not_dropped(self):
        for value in (0, 0.0, -1.5):
            with self.assertRaisesRegex(UsageError, "--max-total-cost-usd must be a positive number"):
                self.check(max_total_cost_usd=value)
        with self.assertRaisesRegex(ValueError, "budget.max_total_cost_usd must be a positive number"):
            self.check(experiment(max_total_cost_usd=0))

    def test_the_cap_in_force_is_the_command_lines_then_the_experiments(self):
        self.assertIsNone(self.check())
        self.assertEqual(self.check(experiment(max_total_cost_usd=20.0)), 20.0)
        self.assertEqual(self.check(experiment(max_total_cost_usd=20.0), max_total_cost_usd=1.5), 1.5)

    def test_counts_below_one_are_usage_errors(self):
        with self.assertRaisesRegex(UsageError, "--workspaces is at least 1"):
            self.check(workspaces=-1)
        with self.assertRaisesRegex(UsageError, "--workers-per-gpu is at least 1"):
            self.check(gpus="0", workers_per_gpu=-2)
        with self.assertRaisesRegex(UsageError, "--workers-per-gpu is at least 1"):
            self.check(workers_per_gpu=0)

    def test_workspaces_do_not_go_with_simulator_gpus(self):
        for options in ({"gpus": "0"}, {"workers_per_gpu": 2}):
            with self.assertRaisesRegex(UsageError, "leave out --gpus and --workers-per-gpu"):
                self.check(workspaces=2, **options)
        self.assertIsNone(self.check(workspaces=2))
        self.assertIsNone(self.check(gpus="0,1", workers_per_gpu=2))

    def test_the_run_refuses_negative_workers_before_it_schedules_anything(self):
        from harness_eval.suite import suite_arguments

        with self.assertRaisesRegex(UsageError, "--workers-per-gpu is at least 1"):
            suite_arguments(experiment(), gpus=[0], workers_per_gpu=-2)


class DryRunTests(TestCase):
    """the-harness run --dry-run takes the same options through the same check."""

    def dry_run(self, *options):
        from harness_eval import commands

        with mock.patch.object(commands, "_load_experiment", return_value=experiment()), \
                mock.patch.object(commands, "output"):
            return commands.run_experiment(["--tasks", "free", "--seeds", "0", "--dry-run", *options])

    def test_the_preview_refuses_what_the_run_refuses(self):
        for options, message in (
                (("--gpus", "0", "--workspaces", "2"), "leave out --gpus and --workers-per-gpu"),
                (("--workspaces", "-1"), "--workspaces is at least 1"),
                (("--gpus", "0", "--workers-per-gpu", "-2"), "--workers-per-gpu is at least 1"),
                (("--max-total-cost-usd", "0"), "--max-total-cost-usd must be a positive number")):
            with self.subTest(options=options), self.assertRaisesRegex(UsageError, message):
                self.dry_run(*options)
