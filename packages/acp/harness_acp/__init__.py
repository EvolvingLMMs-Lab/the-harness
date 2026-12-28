"""The acp package: The Harness as an agent of the Agent Client Protocol, so editors
such as Zed drive the agent on this computer (agent.py; the command harness acp,
cli.py)."""

from pathlib import Path

from harness.sdk import load_package_manifest

# The version package.toml states (a release raises it there): what initialize names.
__version__ = load_package_manifest(Path(__file__).resolve().parent.parent).version
