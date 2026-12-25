"""How a session of an external agent is launched, restricted as `harness_external_agents.restricted` does it or with the budget for
instructions that a coding session gives it."""

from pathlib import Path

from harness_external_agents.codex_config import apply_codex_instructions_budget
from harness_external_agents.restricted import restricted_launch


class RestrictedRun:
    def __init__(self, config, directory, argv, *, environment=None, authority="owner", **_more):
        self.config, self.directory, self.argv, self.environment = config, Path(directory), list(argv), environment
        self.restricted = authority == "other" or bool(config.runtime.get("shared_room"))
        self.credentials = None

    def launch(self):
        if not self.restricted:
            if "codex" in self.config.main["agent"]:
                return apply_codex_instructions_budget(self.config.main["agent"], list(self.argv), self.environment, config=self.config)
            return list(self.argv), self.environment
        argv, environment, self.credentials = restricted_launch(
            self.config.main["agent"], self.argv, self.environment, self.directory / "restricted-codex-home", config=self.config)
        return argv, environment

    def close(self):
        if self.credentials is not None:
            self.credentials.unlink(missing_ok=True)
