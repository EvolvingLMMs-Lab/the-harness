"""Build the desktop installers of this computer's system: the Tauri shell (packages/app/shell)
with a bundled Python runtime (python-build-standalone), the Harness wheel installed in it, the
package folders the app needs, which the shell installs on its first start, and the `harness`
command for terminals (runtime/bin, which the installers put on the PATH).

    python tools/installers/build.py                      # this system's installers
    python tools/installers/build.py --bundles nsis,msi   # only these (Windows)
    python tools/installers/build.py --stage-only         # the runtime only, no Tauri build
    python tools/installers/build.py --channel dev --build-number 412   # a build of the dev channel

Windows gives .exe (NSIS) and .msi, macOS .app and .dmg, Linux AppImage and .deb, under
packages/app/shell/src-tauri/target/release/bundle/. Needs Rust, Node.js and, on Linux,
WebKitGTK 4.1 and libayatana-appindicator (the release workflow installs them).

The shell's updater checks GitHub Releases against its own key (separate from code signing):
TAURI_UPDATER_PUBKEY (or tools/installers/updater.pub) is put into the build, and with
TAURI_SIGNING_PRIVATE_KEY set the build also signs the update bundles. Without the private
key the installers are built without update bundles. Never commit a private key.

On macOS, when APPLE_SIGNING_IDENTITY (or APPLE_CERTIFICATE + APPLE_CERTIFICATE_PASSWORD in CI)
is set, every Mach-O binary inside runtime/ is signed with Hardened Runtime and a secure
timestamp (and python3.12 with macos/python.entitlements) before Tauri bundles the .app. When
notarization credentials are also given (APPLE_API_KEY + APPLE_API_KEY_PATH or
APPLE_API_PRIVATE_KEY, with optional APPLE_API_ISSUER for Team keys; or APPLE_ID +
APPLE_PASSWORD + APPLE_TEAM_ID), .app and .dmg bundles are notarized and stapled.

A channel is decided here and nowhere else. The stable channel is the release: The Harness.
The dev channel (--channel dev) is an app of its own beside it, as VS Code Insiders is beside
VS Code: The Harness Dev, version CORE-dev.N (N: --build-number, the CI run's number), its
own identifier, icon, terminal command (harness-dev), data (~/.harness-dev) and update
address (the files of the prerelease tagged dev). The build puts the channel into the Tauri
configuration (what the shell and the installers are named) and into runtime/channel (what
the harness and the shell read at run time: harness/channel.py); a dev build is always
signed, since it lives on its updates.
"""

import argparse
import base64
import contextlib
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import secrets
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
SHELL = ROOT / "packages" / "app" / "shell"
RUNTIME = SHELL / "src-tauri" / "runtime"
LAUNCHER = SHELL / "launcher"
PYTHON_ENTITLEMENTS = SHELL / "src-tauri" / "macos" / "python.entitlements"
WORK = ROOT / "build" / "installers"

# python-build-standalone: one release, pinned with each archive's SHA-256 (its SHA256SUMS).
PYTHON = "3.12.16"
RELEASE = "20261124"
ARCHIVES = {
    "x86_64-pc-windows-msvc": "96694b50dcfde13d56e40346ddaa552a9cd650290e9b933cecf83c1d82226960",
    "x86_64-unknown-linux-gnu": "7e1adaea26c959d13aa1120be1ae62a1ea1bb52adcb382679fffe9217e22adff",
    "aarch64-unknown-linux-gnu": "518e24b37e356775d82d5609cd9d48e27e211381a39ae416381ba696bf76c25c",
    "aarch64-apple-darwin": "9d6d9d0d85feda3f9cb4eb3e048f0fed21ed280feda087927eaa4fbc7124826f",
    "x86_64-apple-darwin": "6d7ef4efa1adf65f312e6e865040ce03ef8a4bd7e1b45415193295c9ffc0dbdd",
}
# The package folders the app needs at its first start; the rest install on first use.
PACKAGES = ("agent", "app", "external-agents", "workspace", "computer", "browser")
BUNDLES = {"win32": "nsis,msi", "darwin": "app,dmg", "linux": "appimage,deb"}
STABLE = "stable"
CHANNELS = (STABLE, "dev")
REPOSITORY = "https://github.com/EvolvingLMMs-Lab/the-harness"


def target() -> str:
    machine = platform.machine().lower()
    arch = "aarch64" if machine in ("arm64", "aarch64") else "x86_64"
    if sys.platform == "win32":
        return f"{arch}-pc-windows-msvc"
    if sys.platform == "darwin":
        return f"{arch}-apple-darwin"
    return f"{arch}-unknown-linux-gnu"


def version() -> str:
    text = (ROOT / "src" / "harness" / "__init__.py").read_text(encoding="utf-8")
    return re.search(r'__version__\s*=\s*"([^"]+)"', text).group(1)


def build_version(channel: str = STABLE, number: int | None = None) -> str:
    """The version of a channel's build: the core's on the stable channel, else
    CORE-CHANNEL.NUMBER (0.87.0-dev.412), whose builds follow each other by that number."""
    if channel == STABLE:
        return version()
    if number is None or number < 1:
        raise SystemExit(f"--channel {channel} needs --build-number (the CI run's number)")
    return f"{version()}-{channel}.{number}"


def names(channel: str) -> dict:
    """What a channel's app is called: its product name, the shell's binary, the primary
    terminal command (`the-harness`), its compatible shorthand alias (`harness`), and the
    identifier, as harness/channel.py derives them at run time."""
    if channel == STABLE:
        return {"product": "The Harness", "binary": "the-harness", "command": "the-harness",
                "alias": "harness", "identifier": "com.lmms-lab.harness"}
    return {"product": f"The Harness {channel.capitalize()}", "binary": f"the-harness-{channel}",
            "command": f"the-harness-{channel}", "alias": f"harness-{channel}",
            "identifier": f"com.lmms-lab.harness.{channel}"}


def run(command, **options):
    print("+", " ".join(map(str, command)), flush=True)
    subprocess.run([str(word) for word in command], check=True, **options)


def download(triple: str) -> Path:
    name = f"cpython-{PYTHON}+{RELEASE}-{triple}-install_only_stripped.tar.gz"
    archive = WORK / "cache" / name
    if not archive.is_file() or hashlib.sha256(archive.read_bytes()).hexdigest() != ARCHIVES[triple]:
        archive.parent.mkdir(parents=True, exist_ok=True)
        url = f"https://github.com/astral-sh/python-build-standalone/releases/download/{RELEASE}/{name}"
        print(f"downloading {url}", flush=True)
        with urllib.request.urlopen(url, timeout=300) as answer, open(archive, "wb") as out:
            shutil.copyfileobj(answer, out)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    if digest != ARCHIVES[triple]:
        archive.unlink()
        raise SystemExit(f"{name}: SHA-256 {digest} is not the pinned {ARCHIVES[triple]}")
    return archive


def wheel() -> Path:
    out = WORK / "wheel"
    shutil.rmtree(out, ignore_errors=True)
    run([sys.executable, "-m", "pip", "wheel", "--no-deps", "--wheel-dir", out, ROOT])
    return next(out.glob("the_harness-*.whl"))


def command(triple: str, channel: str = STABLE) -> None:
    """runtime/bin/the-harness (primary) and runtime/bin/harness (compatible alias): the
    terminal commands (a channel's own: the-harness-dev and harness-dev), which run the
    harness with runtime/python. Windows: a small program (packages/app/shell/launcher),
    built here; macOS: a script. Linux needs none here: the .deb installs /usr/bin/the-harness
    (which also dispatches CLI invocations) and /usr/bin/harness (tauri.conf.json), and an
    AppImage has no command."""
    called = names(channel)
    entries = (called["command"], called["alias"])
    python = RUNTIME / "python"
    # The console scripts pip made name the Python of this build by its full path: they run
    # nowhere else, so the app's runtime has the launcher only.
    for script in (python / "Scripts" / "the-harness.exe", python / "Scripts" / "harness.exe",
                   python / "bin" / "the-harness", python / "bin" / "harness"):
        script.unlink(missing_ok=True)
    folder = RUNTIME / "bin"
    if "windows" in triple:
        run(["cargo", "build", "--release", "--target", triple, "--manifest-path", LAUNCHER / "Cargo.toml"])
        folder.mkdir()
        built = LAUNCHER / "target" / triple / "release" / "harness.exe"
        for name in entries:
            shutil.copy2(built, folder / f"{name}.exe")
    elif "apple" in triple:
        folder.mkdir()
        for name in entries:
            shutil.copyfile(SHELL / "src-tauri" / "macos" / "harness", folder / name)
            (folder / name).chmod(0o755)
    else:
        return
    probe_env = {**os.environ, "HARNESS_DATA": str(WORK / "probe-data"), "HARNESS_HOME": str(WORK / "probe-home")}
    for name in entries:
        run([folder / (f"{name}.exe" if "windows" in triple else name), "--version"], env=probe_env)


def stage(triple: str, packages, channel: str = STABLE, number: int | None = None) -> None:
    """runtime/python with the wheel installed in it, runtime/packages and runtime/bin; for another
    channel than the stable one, runtime/channel (its name, then the build's version)."""
    for item in RUNTIME.iterdir():
        if item.name != "README.txt":
            shutil.rmtree(item) if item.is_dir() else item.unlink()
    if channel != STABLE:
        (RUNTIME / "channel").write_text(f"{channel}\n{build_version(channel, number)}\n", encoding="utf-8")
    with tarfile.open(download(triple)) as archive:
        archive.extractall(RUNTIME, **({"filter": "data"} if hasattr(tarfile, "data_filter") else {}))
    python = RUNTIME / "python" / ("python.exe" if "windows" in triple else "bin/python3")
    run([python, "-m", "pip", "install", "--no-cache-dir", "--no-warn-script-location",
         "--disable-pip-version-check", wheel()])
    probe = {**os.environ, "HARNESS_DATA": str(WORK / "probe-data"), "HARNESS_HOME": str(WORK / "probe-home")}
    run([python, "-m", "harness", "--version"], env=probe)
    # The terminal chat's libraries at the harness's own pins (harness.tui), so the harness
    # command opens at once in a terminal, offline too; a pip install gets them on first use.
    pins = subprocess.run([str(python), "-c", "from harness import tui; print(' '.join(tui.LIBRARIES + tui.PINS))"],
                          env=probe, capture_output=True, text=True, check=True).stdout.split()
    run([python, "-m", "pip", "install", "--no-cache-dir", "--no-warn-script-location", "--disable-pip-version-check",
         "--no-deps", *pins])
    # Deterministic hash-based bytecode for every module in runtime/python/lib so running the
    # bundled Python never writes or rewrites .pyc files inside a signed macOS .app bundle.
    run([python, "-m", "compileall", "-q", "-f", "--invalidation-mode", "checked-hash",
         RUNTIME / "python" / "lib"], env=probe)
    # The app package's shell/ is this desktop shell (with this runtime in it), not part of the package.
    skip = shutil.ignore_patterns("tests", "__pycache__", "node_modules", "*.pyc", ".pytest_cache", "shell", "target")
    for name in packages:
        source = ROOT / "packages" / name
        if (source / "package.toml").is_file():
            shutil.copytree(source, RUNTIME / "packages" / name, ignore=skip)
        else:
            print(f"warning: packages/{name} has no package.toml; not bundled", flush=True)
    command(triple, channel)


def public_key() -> str:
    key = os.environ.get("TAURI_UPDATER_PUBKEY", "").strip()
    file = Path(__file__).with_name("updater.pub")
    if not key and file.is_file():
        key = file.read_text(encoding="utf-8").strip()
    return key


def launcher(channel: str) -> str:
    """The .deb's compatible `harness` alias of a channel (linux/harness is the stable one's;
    /usr/bin/the-harness[-dev] is the shell binary which also handles CLI invocations), written
    under target/ and named in the configuration: where it is, from src-tauri."""
    called = names(channel)
    text = (SHELL / "src-tauri" / "linux" / "harness").read_text(encoding="utf-8")
    text = text.replace("/usr/bin/the-harness", f"/usr/bin/{called['binary']}").replace(
        "/usr/lib/The Harness/", f"/usr/lib/{called['product']}/")
    file = SHELL / "src-tauri" / "target" / "channel" / called["alias"]
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8", newline="\n")
    return f"target/channel/{called['alias']}"


def configuration(channel: str = STABLE, number: int | None = None) -> dict:
    """What this build puts over tauri.conf.json: the version and the updater's key, and for
    another channel than the stable one everything that makes it an app of its own (name,
    binary, identifier, icon, where its updates are, its terminal command in the .deb)."""
    signing = bool(os.environ.get("TAURI_SIGNING_PRIVATE_KEY"))
    config = {"version": build_version(channel, number), "plugins": {"updater": {"pubkey": public_key()}},
              "bundle": {"createUpdaterArtifacts": signing and bool(public_key())}}
    if channel == STABLE:
        return config
    called = names(channel)
    icons = f"icons/{channel}"
    config.update(productName=called["product"], mainBinaryName=called["binary"], identifier=called["identifier"])
    config["plugins"]["updater"]["endpoints"] = [f"{REPOSITORY}/releases/download/{channel}/latest.json"]
    config["bundle"].update(
        icon=[f"{icons}/{name}" for name in ("48x48.png", "64x64.png", "128x128.png", "256x256.png", "512x512.png",
                                              "icon.icns", "icon.ico")],
        windows={"nsis": {"installerIcon": f"{icons}/icon.ico", "uninstallerIcon": f"{icons}/icon.ico"}},
        # null takes the stable alias out of this build's .deb (a JSON merge patch)
        linux={"deb": {"files": {"/usr/bin/harness": None, f"/usr/bin/{called['alias']}": launcher(channel)}}})
    return config


def macho_kind(path: Path) -> str | None:
    """Return 'executable' for a Mach-O MH_EXECUTE file, 'library' for other Mach-O files
    (.dylib, .so), or None for symlinks and non-Mach-O files (including Java .class files)."""
    if not path.is_file() or path.is_symlink():
        return None
    with open(path, "rb") as file:
        head = file.read(32)
    if len(head) < 16:
        return None
    magic = head[:4]
    if magic in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe"):
        filetype = struct.unpack("<I", head[12:16])[0]
    elif magic in (b"\xfe\xed\xfa\xcf", b"\xfe\xed\xfa\xce"):
        filetype = struct.unpack(">I", head[12:16])[0]
    elif magic == b"\xca\xfe\xba\xbe" and len(head) >= 20:
        nfat = struct.unpack(">I", head[4:8])[0]
        if not (1 <= nfat <= 8):
            return None
        offset = struct.unpack(">I", head[16:20])[0]
        with open(path, "rb") as file:
            file.seek(offset)
            sub = file.read(16)
        if len(sub) < 16:
            return None
        if sub[:4] in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe"):
            filetype = struct.unpack("<I", sub[12:16])[0]
        elif sub[:4] in (b"\xfe\xed\xfa\xcf", b"\xfe\xed\xfa\xce"):
            filetype = struct.unpack(">I", sub[12:16])[0]
        else:
            return None
    else:
        return None
    return "executable" if filetype == 2 else "library"


@contextlib.contextmanager
def apple_signing_env(environ: dict | None = None):
    """Prepare ephemeral macOS signing credentials (optional base64 .p12 keychain and/or inline
    .p8 App Store Connect API private key) and clean them up on exit."""
    env = dict(os.environ if environ is None else environ)
    # GitHub Actions expands unset secrets to empty strings; Rust's std::env::var treats "" as
    # present (e.g. passing `--team-id ""` to notarytool), so strip empty signing variables.
    for key in list(env):
        if (key.startswith("APPLE_") or key in ("TAURI_SIGNING_PRIVATE_KEY", "TAURI_SIGNING_PRIVATE_KEY_PASSWORD",
                                                "TAURI_UPDATER_PUBKEY")) and not str(env[key]).strip():
            env.pop(key)
    if sys.platform != "darwin":
        yield env
        return
    with tempfile.TemporaryDirectory(prefix="harness-apple-sign-") as temp_dir:
        temp = Path(temp_dir)
        inline_key = env.pop("APPLE_API_PRIVATE_KEY", "").strip()
        if inline_key and not env.get("APPLE_API_KEY_PATH", "").strip():
            key_bytes = (inline_key + "\n").encode("utf-8") if inline_key.startswith("-----BEGIN") else base64.b64decode(inline_key)
            key_id = env.get("APPLE_API_KEY", "").strip() or "api"
            key_file = temp / f"AuthKey_{key_id}.p8"
            key_file.write_bytes(key_bytes)
            key_file.chmod(0o600)
            env["APPLE_API_KEY_PATH"] = str(key_file)

        if notarytool_auth(env):
            # Keep the app stapled before Tauri copies it into the DMG and updater archive.
            # Both Tauri and our DMG notarization use the same resumable xcrun wait.
            shim_dir = Path(__file__).resolve().parent / "macos"
            env["PATH"] = os.pathsep.join((str(shim_dir), env.get("PATH", os.defpath)))

        cert_b64 = env.pop("APPLE_CERTIFICATE", "").strip()
        cert_pw = env.pop("APPLE_CERTIFICATE_PASSWORD", "")
        if not cert_b64:
            yield env
            return

        p12 = temp / "certificate.p12"
        p12.write_bytes(base64.b64decode(cert_b64))
        p12.chmod(0o600)
        kc_pw = secrets.token_hex(24)
        keychain = temp / "signing.keychain-db"
        listed = subprocess.run(["security", "list-keychains", "-d", "user"],
                                capture_output=True, text=True, check=True).stdout
        existing = [line.strip().strip('"') for line in listed.splitlines() if line.strip()]
        try:
            subprocess.run(["security", "create-keychain", "-p", kc_pw, str(keychain)], check=True)
            subprocess.run(["security", "set-keychain-settings", "-lut", "21600", str(keychain)], check=True)
            subprocess.run(["security", "unlock-keychain", "-p", kc_pw, str(keychain)], check=True)
            subprocess.run(["security", "import", str(p12), "-k", str(keychain), "-P", cert_pw,
                            "-T", "/usr/bin/codesign", "-T", "/usr/bin/security"], check=True)
            subprocess.run(["security", "set-key-partition-list", "-S", "apple-tool:,apple:,codesign:",
                            "-s", "-k", kc_pw, str(keychain)], check=True)
            subprocess.run(["security", "list-keychains", "-d", "user", "-s", str(keychain), *existing], check=True)
            if not env.get("APPLE_SIGNING_IDENTITY", "").strip():
                found = subprocess.run(["security", "find-identity", "-v", "-p", "codesigning", str(keychain)],
                                       capture_output=True, text=True, check=True).stdout
                identities = re.findall(r'"([^"]+)"', found)
                if not identities:
                    raise SystemExit("APPLE_CERTIFICATE contains no valid code-signing identity")
                env["APPLE_SIGNING_IDENTITY"] = next(
                    (item for item in identities if item.startswith("Developer ID Application:")),
                    identities[0],
                )
            yield env
        finally:
            if existing:
                subprocess.run(["security", "list-keychains", "-d", "user", "-s", *existing], check=False)
            subprocess.run(["security", "delete-keychain", str(keychain)], check=False)


def sign_mac_runtime(runtime: Path, env: dict, entitlements: Path = PYTHON_ENTITLEMENTS) -> None:
    """Sign all Mach-O binaries inside the staged macOS runtime before Tauri bundles them.
    Shared libraries (.dylib, .so) are signed first without entitlements; main executables
    (python3.12) are signed last with Hardened Runtime Python entitlements."""
    identity = env.get("APPLE_SIGNING_IDENTITY", "").strip()
    if not identity:
        return
    libraries, executables = [], []
    for path in sorted(runtime.rglob("*")):
        kind = macho_kind(path)
        if kind == "library":
            libraries.append(path)
        elif kind == "executable":
            executables.append(path)
    timestamp = ["--timestamp=none"] if identity == "-" else ["--timestamp"]
    for path in libraries:
        run(["codesign", "--force", "--options", "runtime", *timestamp, "--sign", identity, path], env=env)
    for path in executables:
        run(["codesign", "--force", "--options", "runtime", *timestamp, "--entitlements", entitlements,
             "--sign", identity, path], env=env)


def notarytool_auth(env: dict) -> list[str]:
    """Authentication flags for xcrun notarytool: Team API key (with --issuer), Individual API
    key (without --issuer), or Apple ID + app-specific password + Team ID."""
    key_id = env.get("APPLE_API_KEY", "").strip()
    key_path = env.get("APPLE_API_KEY_PATH", "").strip()
    issuer = env.get("APPLE_API_ISSUER", "").strip()
    if key_id and key_path:
        return ["--key", key_path, "--key-id", key_id, *(["--issuer", issuer] if issuer else [])]
    apple_id = env.get("APPLE_ID", "").strip()
    password = env.get("APPLE_PASSWORD", "").strip()
    team_id = env.get("APPLE_TEAM_ID", "").strip()
    if apple_id and password and team_id:
        return ["--apple-id", apple_id, "--password", password, "--team-id", team_id]
    return []


def _redact_auth(command: list[str]) -> list[str]:
    redacted = []
    hide_next = False
    for word in command:
        redacted.append("***" if hide_next else str(word))
        hide_next = word == "--password"
    return redacted


def notarize_mac_bundles(bundle: Path, env: dict) -> None:
    """Notarize and staple macOS .app (if not already stapled by Tauri) and .dmg bundles."""
    auth = notarytool_auth(env)
    if not auth:
        return
    if not env.get("APPLE_SIGNING_IDENTITY", "").strip():
        raise SystemExit("macOS notarization needs APPLE_SIGNING_IDENTITY (or APPLE_CERTIFICATE)")

    def _notarize(target: Path, archive: Path) -> None:
        command = ["xcrun", "notarytool", "submit", str(archive), *auth, "--wait", "--output-format", "json"]
        print("+", " ".join(_redact_auth(command)), flush=True)
        result = subprocess.run(command, env=env, capture_output=True, text=True)
        try:
            payload = json.loads(result.stdout) if result.stdout.strip() else {}
        except json.JSONDecodeError:
            payload = {}
        if result.returncode != 0 or payload.get("status") != "Accepted":
            if payload.get("id"):
                log = subprocess.run(["xcrun", "notarytool", "log", str(payload["id"]), *auth],
                                     env=env, capture_output=True, text=True)
                print(log.stdout or log.stderr, file=sys.stderr, flush=True)
            detail = (result.stderr or result.stdout).strip()
            raise SystemExit(f"notarization of {target.name} failed: {detail}")
        run(["xcrun", "stapler", "staple", target], env=env)
        run(["xcrun", "stapler", "validate", target], env=env)

    macos_dir = bundle / "macos"
    if macos_dir.is_dir():
        for app in sorted(macos_dir.glob("*.app")):
            if subprocess.run(["xcrun", "stapler", "validate", str(app)], env=env, capture_output=True).returncode != 0:
                with tempfile.TemporaryDirectory(prefix="harness-notarize-") as temp_dir:
                    zip_path = Path(temp_dir) / f"{app.name}.zip"
                    run(["ditto", "-c", "-k", "--keepParent", "--sequesterRsrc", app, zip_path], env=env)
                    _notarize(app, zip_path)

    dmg_dir = bundle / "dmg"
    if dmg_dir.is_dir():
        for dmg in sorted(dmg_dir.glob("*.dmg")):
            if subprocess.run(["xcrun", "stapler", "validate", str(dmg)], env=env, capture_output=True).returncode != 0:
                _notarize(dmg, dmg)


def tauri(triple: str, bundles: str, channel: str = STABLE, number: int | None = None, *,
          env: dict | None = None) -> Path:
    config = configuration(channel, number)
    if not config["bundle"]["createUpdaterArtifacts"]:
        if channel != STABLE:
            raise SystemExit(f"a {channel} build is always signed: give TAURI_SIGNING_PRIVATE_KEY and the updater's "
                             "public key (TAURI_UPDATER_PUBKEY or tools/installers/updater.pub)")
        print("note: no updater key pair given; building without update bundles", flush=True)
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as file:
        json.dump(config, file)
    extra = {"env": env} if env is not None else {}
    try:
        # The Tauri CLI pinned in package.json, matching the tauri crate of Cargo.lock.
        windows = sys.platform == "win32"
        run(["npm", "install", "--no-audit", "--no-fund"], cwd=SHELL, shell=windows, **extra)
        run(["npx", "tauri", "build", "--bundles", bundles, "--target", triple, "--config", file.name], cwd=SHELL,
            shell=windows, **extra)
    finally:
        os.unlink(file.name)
    return SHELL / "src-tauri" / "target" / triple / "release" / "bundle"


def name_mac_update(bundle: Path, triple: str) -> None:
    """Tauri names the .app's update bundle without its architecture (The Harness.app.tar.gz);
    latest.py finds each system's bundle by it, as it does the other systems' files: give it
    one (The Harness_aarch64.app.tar.gz), with its signature beside it."""
    arch = {"aarch64-apple-darwin": "aarch64", "x86_64-apple-darwin": "x64"}.get(triple)
    if not arch:
        return
    for path in sorted((bundle / "macos").glob("*.app.tar.gz")):
        named = path.with_name(f"{path.name[:-len('.app.tar.gz')]}_{arch}.app.tar.gz")
        path.rename(named)
        signature = path.with_name(path.name + ".sig")
        if signature.exists():
            signature.rename(named.with_name(named.name + ".sig"))


def main(argv=None) -> int:
    parsed = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parsed.add_argument("--target", default=target(), choices=sorted(ARCHIVES),
                        help="the system to build for: this one (a bundled Python runs during the build)")
    parsed.add_argument("--bundles", help=f"Tauri bundle kinds (default {BUNDLES})")
    parsed.add_argument("--packages", nargs="*", default=list(PACKAGES), help="package folders to bundle")
    parsed.add_argument("--stage-only", action="store_true", help="prepare the runtime, do not build")
    parsed.add_argument("--channel", default=STABLE, choices=CHANNELS,
                        help="stable (the release), or dev: an app of its own beside it (The Harness Dev)")
    parsed.add_argument("--build-number", type=int, help="the number of a dev build (the CI run's number)")
    given = parsed.parse_args(argv)
    if given.target != target():
        raise SystemExit(f"build {given.target} on that system: the bundled Python runs during the build")
    build_version(given.channel, given.build_number)  # refused before anything is staged
    stage(given.target, given.packages, given.channel, given.build_number)
    if given.stage_only:
        return 0
    platform_key = "linux" if sys.platform.startswith("linux") else sys.platform
    with apple_signing_env() as signing_env:
        if "apple" in given.target:
            sign_mac_runtime(RUNTIME, signing_env)
        bundle = tauri(given.target, given.bundles or BUNDLES[platform_key], given.channel, given.build_number,
                       env=signing_env)
        name_mac_update(bundle, given.target)
        if "apple" in given.target:
            notarize_mac_bundles(bundle, signing_env)
    print(f"installers: {bundle}")
    for path in sorted(bundle.rglob("*")):
        if path.is_file() and path.suffix in (".exe", ".msi", ".dmg", ".AppImage", ".deb", ".sig", ".gz"):
            print(f"  {path.relative_to(bundle)}  {path.stat().st_size // (1024 * 1024)} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
