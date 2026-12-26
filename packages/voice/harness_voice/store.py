"""GGUF model storage, atomic SHA-256 downloads, cache reuse, GPU policy, and isolated venv spec."""

from __future__ import annotations

from contextlib import suppress
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import sys
import tempfile
from typing import Callable

from harness.sdk import atomic_write, environments, file_lock, home, open_url
from harness_voice.catalog import ModelSpec, engine_version, get_model, get_vad_model, list_models

GPU_FAILURE_MARKER_FILE = "speech-gpu-failed.json"
CUSTOM_PATHS_FILE = "custom-models.json"
VOICE_ENV_NAME = "voice"


def voice_root() -> Path:
    return home() / "voice"


def models_dir() -> Path:
    return voice_root() / "models"


def gpu_marker_path() -> Path:
    return voice_root() / GPU_FAILURE_MARKER_FILE


def custom_paths_file() -> Path:
    return voice_root() / CUSTOM_PATHS_FILE


def voice_environment_spec(*, cuda: bool = False) -> dict:
    """Isolated virtual environment spec for transcribe-cpp under $HARNESS_HOME/envs/voice/<hash>/."""
    ver = engine_version()
    requirement = f"transcribe-cpp[cu12]=={ver}" if cuda else f"transcribe-cpp=={ver}"
    return {
        "python": f"{sys.version_info[0]}.{sys.version_info[1]}",
        "requirements": [requirement],
        "imports": ["transcribe_cpp"],
    }


def voice_environment(*, cuda: bool = False):
    """Resolve the isolated transcribe-cpp Environment via harness.sdk.environments."""
    return environments.resolve(VOICE_ENV_NAME, voice_environment_spec(cuda=cuda))


def engine_status(*, cuda: bool = False) -> dict:
    """Return installation status of the isolated transcribe-cpp environment."""
    if os.environ.get("HARNESS_VOICE_PYTHON"):
        custom_py = Path(os.environ["HARNESS_VOICE_PYTHON"]).expanduser()
        return {
            "installed": custom_py.is_file(),
            "python": str(custom_py),
            "mode": "override",
            "engine_version": engine_version(),
        }
    if environments.mode() == "project":
        return {
            "installed": True,
            "python": sys.executable,
            "mode": "project",
            "engine_version": engine_version(),
        }
    env = voice_environment(cuda=cuda)
    record = env.installed()
    return {
        "installed": record is not None,
        "python": str(env.python),
        "directory": str(env.directory),
        "hash": env.hash,
        "mode": "own",
        "engine_version": engine_version(),
    }


def ensure_engine(*, cuda: bool = False, log: Callable[[str], None] = lambda _m: None) -> Path:
    """Install the isolated transcribe-cpp venv on first use and return its Python executable."""
    if os.environ.get("HARNESS_VOICE_PYTHON"):
        custom_py = Path(os.environ["HARNESS_VOICE_PYTHON"]).expanduser()
        if not custom_py.is_file():
            raise RuntimeError(f"HARNESS_VOICE_PYTHON does not exist: {custom_py}")
        return custom_py
    if environments.mode() == "project":
        return Path(sys.executable)
    env = voice_environment(cuda=cuda)
    environments.on_first_use(env, f"transcribe-cpp=={engine_version()}", log=log)
    return env.python


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while True:
            block = handle.read(1024 * 1024)
            if not block:
                break
            h.update(block)
    return h.hexdigest().lower()


def _load_custom_paths() -> dict[str, str]:
    path = custom_paths_file()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return {str(k): str(v) for k, v in data.items() if isinstance(k, str) and isinstance(v, str)}
    except (OSError, ValueError):
        return {}


def _save_custom_paths(mapping: dict[str, str]) -> None:
    custom_paths_file().parent.mkdir(parents=True, exist_ok=True)
    atomic_write(custom_paths_file(), json.dumps(mapping, indent=2, sort_keys=True) + "\n")


def register_local_model(model_id: str, file_path: str | Path, *, verify_hash: bool = True) -> Path:
    """Point a catalog model ID at an existing local .gguf file (verified by SHA-256 unless disabled)."""
    spec = get_model(model_id)
    target = Path(file_path).expanduser().resolve()
    if not target.is_file():
        raise ValueError(f"model file does not exist: {target}")
    if target.suffix.lower() != ".gguf":
        raise ValueError(f"expected a .gguf model file, got {target.name!r}")
    if verify_hash and spec.sha256:
        actual = sha256_file(target)
        if actual != spec.sha256:
            raise ValueError(
                f"SHA-256 mismatch for {spec.id}: expected {spec.sha256[:12]}..., got {actual[:12]}..."
            )
    mapping = _load_custom_paths()
    mapping[spec.id] = str(target)
    _save_custom_paths(mapping)
    return target


def model_path(model_id: str) -> Path:
    """Canonical destination path in the local voice store for `model_id`."""
    spec = get_model(model_id)
    return models_dir() / spec.filename


def locate_model(model_id: str) -> Path | None:
    """Return the existing local path for `model_id` (store or registered path), or None."""
    spec = get_model(model_id)
    stored = models_dir() / spec.filename
    if stored.is_file():
        return stored
    custom = _load_custom_paths().get(spec.id)
    if custom:
        candidate = Path(custom)
        if candidate.is_file():
            return candidate
    return None


def external_cache_roots() -> list[Path]:
    """Known local cache roots (Handy and Hugging Face Hub) that may already hold verified GGUFs."""
    roots: list[Path] = []
    home_dir = Path.home()

    # Handy caches across Linux / macOS / Windows.
    if sys.platform == "darwin":
        roots.append(home_dir / "Library" / "Application Support" / "com.pais.handy" / "models")
    elif os.name == "nt":
        appdata = os.environ.get("APPDATA")
        if appdata:
            roots.append(Path(appdata) / "com.pais.handy" / "models")
    else:
        xdg = Path(os.environ.get("XDG_DATA_HOME") or (home_dir / ".local" / "share"))
        roots.append(xdg / "com.pais.handy" / "models")

    # Hugging Face Hub cache.
    hf_home = Path(os.environ.get("HF_HOME") or (home_dir / ".cache" / "huggingface"))
    roots.append(hf_home / "hub")
    hf_cache = os.environ.get("HUGGINGFACE_HUB_CACHE")
    if hf_cache:
        roots.append(Path(hf_cache))

    # Optional user-supplied scan directories (os.pathsep-separated).
    extra = os.environ.get("HARNESS_VOICE_CACHE_DIRS") or ""
    for raw in extra.split(os.pathsep):
        if raw.strip():
            roots.append(Path(raw.strip()).expanduser())

    return [root for root in dict.fromkeys(roots) if root.is_dir()]


def find_in_external_caches(spec: ModelSpec, *, extra_roots: list[Path] | None = None) -> Path | None:
    """Scan Handy / Hugging Face caches for a matching filename with exact SHA-256."""
    roots = list(extra_roots) if extra_roots is not None else external_cache_roots()
    for root in roots:
        if not root.is_dir():
            continue
        for candidate in root.rglob(spec.filename):
            if not candidate.is_file():
                continue
            try:
                if spec.size and candidate.stat().st_size != spec.size:
                    continue
                if spec.sha256 and sha256_file(candidate) != spec.sha256:
                    continue
                return candidate.resolve()
            except OSError:
                continue
    return None


def _atomic_copy_or_link(src: Path, dst: Path) -> Path:
    """Install `src` into `dst` atomically via a temporary `.part` file + `os.replace`.

    Never mutates an existing `dst` in place so any running mmap'd worker remains safe.
    """
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dst.name}.", suffix=".part", dir=dst.parent)
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        tmp_path.unlink(missing_ok=True)
        try:
            os.link(src, tmp_path)
        except OSError:
            shutil.copy2(src, tmp_path)
        os.replace(tmp_path, dst)
        return dst
    except BaseException:
        with suppress(OSError):
            tmp_path.unlink(missing_ok=True)
        raise


def download_model(
    model_id: str,
    *,
    urls: list[str] | None = None,
    extra_cache_roots: list[Path] | None = None,
    progress: Callable[[int, int], None] | None = None,
    timeout: float = 120.0,
) -> dict:
    """Ensure `model_id` is present locally: reuse verified store/cache or download atomically."""
    spec = get_model(model_id)
    dest = models_dir() / spec.filename
    models_dir().mkdir(parents=True, exist_ok=True)
    lock_path = home() / "locks" / f"voice-model-{spec.id}.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)

    with file_lock(lock_path):
        existing = locate_model(spec.id)
        if existing is not None:
            if not spec.sha256 or sha256_file(existing) == spec.sha256:
                return {"id": spec.id, "path": str(existing), "source": "cached", "size": existing.stat().st_size}

        cached = find_in_external_caches(spec, extra_roots=extra_cache_roots)
        if cached is not None:
            installed = _atomic_copy_or_link(cached, dest)
            return {"id": spec.id, "path": str(installed), "source": "reused_cache", "size": installed.stat().st_size}

        candidates = list(urls) if urls is not None else spec.download_urls()
        errors: list[str] = []
        for url in candidates:
            fd, tmp_name = tempfile.mkstemp(prefix=f".{spec.filename}.", suffix=".part", dir=models_dir())
            os.close(fd)
            tmp_path = Path(tmp_name)
            try:
                digest = hashlib.sha256()
                downloaded = 0
                with open_url(url, headers={"User-Agent": "the-harness-voice/0.1"}, timeout=timeout) as resp, tmp_path.open("wb") as out:
                    total = int(resp.headers.get("Content-Length") or spec.size or 0)
                    while True:
                        chunk = resp.read(256 * 1024)
                        if not chunk:
                            break
                        out.write(chunk)
                        digest.update(chunk)
                        downloaded += len(chunk)
                        if progress is not None:
                            progress(downloaded, total)
                actual_hash = digest.hexdigest().lower()
                if spec.sha256 and actual_hash != spec.sha256:
                    raise ValueError(
                        f"SHA-256 mismatch from {url}: expected {spec.sha256[:12]}..., got {actual_hash[:12]}..."
                    )
                os.replace(tmp_path, dest)
                return {"id": spec.id, "path": str(dest), "source": url, "size": downloaded}
            except Exception as error:
                with suppress(OSError):
                    tmp_path.unlink(missing_ok=True)
                errors.append(f"{url}: {error}")

        raise RuntimeError(f"failed to download {spec.id} ({spec.filename}): " + "; ".join(errors))


def delete_model(model_id: str) -> dict:
    """Remove a downloaded model from the local store (or unregister a custom path)."""
    spec = get_model(model_id)
    removed = False
    freed = 0
    stored = models_dir() / spec.filename
    if stored.is_file():
        freed = stored.stat().st_size
        stored.unlink()
        removed = True
    mapping = _load_custom_paths()
    if spec.id in mapping:
        del mapping[spec.id]
        _save_custom_paths(mapping)
        removed = True
    return {"id": spec.id, "deleted": removed, "freed_bytes": freed}


def list_model_statuses() -> list[dict]:
    """Return catalog models augmented with local installation state."""
    rows: list[dict] = []
    for spec in (*list_models(), get_vad_model()):
        found = locate_model(spec.id)
        rows.append({
            **spec.as_dict(),
            "downloaded": found is not None,
            "path": str(found) if found is not None else None,
            "disk_bytes": found.stat().st_size if found is not None else 0,
        })
    return rows


def disk_usage() -> dict:
    """Return total bytes occupied by downloaded voice models in the managed store."""
    root = models_dir()
    total = 0
    files = 0
    if root.is_dir():
        for path in root.glob("*.gguf"):
            if path.is_file():
                total += path.stat().st_size
                files += 1
    return {"directory": str(root), "files": files, "bytes": total}


class GpuFailurePolicy:
    """Persists `speech-gpu-failed.json` keyed by engine_version|platform|arch|os_release.

    Mirrors Orca's GPU failure marker: once a GPU crash/load failure triggers a successful CPU
    fallback, subsequent dictations skip the broken GPU until transcribe-cpp or the OS/driver changes.
    """

    def __init__(
        self,
        marker_file: Path | None = None,
        *,
        gpu_enabled: Callable[[], bool] | None = None,
        version_getter: Callable[[], str] | None = None,
    ) -> None:
        self.marker_file = Path(marker_file) if marker_file is not None else gpu_marker_path()
        self._gpu_enabled = gpu_enabled or (lambda: True)
        self._version_getter = version_getter or engine_version
        self._failed_key: str | None = None
        self._loaded = False

    def environment_key(self) -> str:
        ver = str(self._version_getter() or "unknown")
        return f"{ver}|{sys.platform}|{platform.machine()}|{platform.release()}"

    def _read_marker(self) -> str | None:
        try:
            data = json.loads(self.marker_file.read_text(encoding="utf-8"))
            key = data.get("key")
            return str(key) if key else None
        except (OSError, ValueError):
            return None

    def allow_gpu(self) -> bool:
        if not self._gpu_enabled():
            return False
        if not self._loaded:
            self._failed_key = self._read_marker()
            self._loaded = True
        return self._failed_key != self.environment_key()

    def mark_gpu_failed(self) -> str:
        key = self.environment_key()
        self._failed_key = key
        self._loaded = True
        self.marker_file.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(self.marker_file, json.dumps({"key": key}, indent=2) + "\n")
        return key

    def clear_gpu_failed(self) -> None:
        self._failed_key = None
        self._loaded = True
        with suppress(OSError):
            self.marker_file.unlink(missing_ok=True)

    def status(self) -> dict:
        if not self._loaded:
            self._failed_key = self._read_marker()
            self._loaded = True
        current = self.environment_key()
        return {
            "gpu_enabled": bool(self._gpu_enabled()),
            "gpu_allowed": self.allow_gpu(),
            "gpu_failed_recorded": self._failed_key == current,
            "environment_key": current,
            "marker_file": str(self.marker_file),
        }
