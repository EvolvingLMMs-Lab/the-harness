"""Service manifests: the model processes skills and agents call.

A service is one deployable model server, described by services/<name>.toml:

    kind = "segmenter"            segmenter | vision | pointer | vlm | llm | policy | world_model | kinematics
    summary = "..."
    protocol = "http"             http | openai_chat | mcp, or one a package handles
    command = ["{python}", "services/servers/serve.py", "--checkpoint", "{weights}/NAME/model.pt",
               "--port", "{port}"]
    port = 8810                   default port
    vram_gb = 7.2                 GPU memory it holds once loaded (measured)
    load_seconds = 60             start until it answers
    client = { url = "{url}" }    the kernel's or agent's config for it ({url}, {host}, {port})
    [environment]                 the environment it runs in, installed on first use
    python = "3.11"               (harness/packages/environments.py); {python} is its interpreter
    requirements = ["torch==2.7.0", ...]
    [[weights]]                   where its weights come from, downloaded with it
    dir = "NAME"
    modelscope_model = "OWNER/NAME"

A service of a protocol that is not the core's names it and gives that protocol's own
table ([<protocol>]): the package that starts such services reads the table (ServiceSpec
.options), and the service needs no command of its own.
Where a service runs (GPU, port, resident or on demand, or not at all) is the deploy
file's business (deploy.py), not the manifest's.
"""

from dataclasses import dataclass, field
from pathlib import Path
import tomllib

from ..paths import ROOT


SERVICES_ROOT = ROOT / "services"
KINDS = ("segmenter", "vision", "pointer", "vlm", "llm", "policy", "world_model", "kinematics", "mcp")
# mcp: the Model Context Protocol over streamable HTTP (services/mcp.py).
PROTOCOLS = ("http", "openai_chat", "mcp")
WEIGHT_SOURCES = ("modelscope_model", "modelscope_dataset", "hf_model", "hf_dataset", "local")
# The keys of services/<name>.toml.
MANIFEST_KEYS = {
    "kind": f"what the service is for: one of {', '.join(KINDS)}",
    "summary": "one line: the model and where it comes from",
    "protocol": f"how clients talk to it: one of {', '.join(PROTOCOLS)} (default http), or a protocol a package "
                "handles, with that protocol's own table under its name",
    "port": "its default port (a deploy may give another)",
    "vram_gb": "GPU memory it takes, measured; placement and swapping use it",
    "load_seconds": "how long it takes to answer after a start (waits allow three times this)",
    "command": "argv that starts it, with {python} {port} {weights} {repo} and the names a deploy gives "
               "(optional for a protocol a package handles: that package starts it)",
    "env": "environment variables of the process",
    "python": "interpreter (default {python}: its environment's)",
    "environment": "the environment it runs in, installed the first time a run needs it: [environment] with "
                   "python, requirements, sources, ... (the keys below), or the name of a service or benchmark "
                   "whose environment it shares",
    "cwd": "working directory (default {package}: the folder of the package, or of the core, that holds the "
           "manifest)",
    "client": "the config its users get: url = \"{url}\" and what the model is told about it (description)",
    "weights": "[[weights]] entries: dir below the deploy's weights root and one source "
               f"({', '.join(WEIGHT_SOURCES)}), with include/exclude globs, a dataset's root, and parallel "
               "(files at once, for many small ones); downloaded with the service",
    "needs_files": "paths that must exist before it can start (checked by the-harness doctor and up)",
    "notes": "anything an operator should know",
}


@dataclass(frozen=True)
class ServiceSpec:
    """A service manifest (MANIFEST_KEYS) as loaded: `name` is the file's stem and `path`
    the file. Placeholders such as {python} or {port} are left for the deploy to fill."""

    name: str
    kind: str
    summary: str
    protocol: str
    port: int
    vram_gb: float
    load_seconds: float = 120.0
    command: tuple = ()
    # The table of its protocol, for a protocol that is not the core's ([<protocol>]).
    options: dict = field(default_factory=dict)
    env: dict = field(default_factory=dict)
    python: str = "{python}"
    cwd: str = "{package}"
    client: dict = field(default_factory=dict)
    weights: tuple = ()
    # Its [environment] table, the name of another one, or None (it has none to install).
    environment: dict | str | None = None
    # Paths that must exist before the service can start, with placeholders ({weights}/...).
    needs_files: tuple = ()
    notes: str = ""
    path: Path = field(default=None, compare=False)


def _spec(path: Path) -> ServiceSpec:
    with path.open("rb") as handle:
        data = tomllib.load(handle)
    # (The table of a protocol that is not the core's has the protocol's name.)
    unknown = set(data) - set(MANIFEST_KEYS) - {data.get("protocol")}
    if unknown:
        raise ValueError(f"{path}: unknown keys {sorted(unknown)}")
    if data.get("kind") not in KINDS:
        raise ValueError(f"{path}: kind must be one of {KINDS}")
    protocol = data.get("protocol", "http")
    if not isinstance(protocol, str) or not protocol.isidentifier():
        raise ValueError(f"{path}: protocol is a name: one of {PROTOCOLS}, or a protocol a package handles")
    if protocol not in PROTOCOLS:
        # Another package's protocol: its own table says what that package needs.
        if not isinstance(data.get(protocol), dict) or not data[protocol]:
            raise ValueError(f"{path}: protocol {protocol!r} is not one of {PROTOCOLS}: a protocol a package "
                             f"handles comes with its table [{protocol}]")
    elif not data.get("command"):
        raise ValueError(f"{path}: needs a command")
    if "environment" in data:
        from ..packages.environments import validate

        validate(data["environment"], str(path))
    for entry in data.get("weights", []):
        sources = [key for key in WEIGHT_SOURCES if key in entry]
        if "dir" not in entry or len(sources) != 1:
            raise ValueError(f"{path}: each [[weights]] has a dir and exactly one of {WEIGHT_SOURCES}")
    return ServiceSpec(
        name=path.stem, kind=data["kind"], summary=data.get("summary", ""), protocol=protocol,
        port=int(data["port"]), vram_gb=float(data.get("vram_gb", 0.0)),
        load_seconds=float(data.get("load_seconds", 120.0)), command=tuple(data.get("command", ())),
        options=dict(data.get(protocol, {})) if protocol not in PROTOCOLS else {}, env=dict(data.get("env", {})),
        python=data.get("python", "{python}"), cwd=data.get("cwd", "{package}"), client=dict(data.get("client", {})),
        weights=tuple(dict(entry) for entry in data.get("weights", [])), environment=data.get("environment"),
        needs_files=tuple(data.get("needs_files", ())), notes=data.get("notes", ""), path=path)


_CACHE: dict[tuple, dict[str, ServiceSpec]] = {}


def load_services(root: Path = SERVICES_ROOT) -> dict[str, ServiceSpec]:
    """Every service manifest under `root` (its *.toml files) by name, validated; read
    once per root. The core's root also brings the services of its packages
    (services/*.toml of each, paths.roots), the first one of a name winning."""
    from ..paths import find

    root = Path(root).resolve()
    folders = [root] + ([folder.resolve() for folder in find("services") if folder.resolve() != root]
                        if root == SERVICES_ROOT.resolve() else [])
    key = (root, *folders)
    if key not in _CACHE:
        found = {}
        for folder in folders:
            for path in sorted(folder.glob("*.toml")):
                try:
                    spec = _spec(path)
                except ValueError as error:
                    if folder == root:
                        raise
                    # A package's manifest that does not check: left out, not fatal.
                    from ..paths import content_problem

                    content_problem(path, str(error))
                    continue
                found.setdefault(spec.name, spec)
        _CACHE[key] = found
    return _CACHE[key]


def service(name: str, root: Path = SERVICES_ROOT) -> ServiceSpec:
    """The manifest of service `name`; an unknown name is an error."""
    services = load_services(root)
    if name not in services:
        raise ValueError(f"Unknown service {name!r}; known: {sorted(services)}")
    return services[name]
