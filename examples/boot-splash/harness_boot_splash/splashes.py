"""Boot splash discovery (`splashes/<id>.toml`) across enabled Harness packages.

Pure Python 3.11 standard library + `harness.sdk` only.
"""

from __future__ import annotations

from pathlib import Path
import re
import tomllib

from harness import sdk

SPLASH_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
RESERVED_IDS = frozenset({"off", "none", "disable", "disabled", "0"})


def _static_url(package_name: str, static_root: Path, relative: str) -> str:
    rel = str(relative or "").strip().replace("\\", "/")
    if not rel or rel.startswith("/") or ":" in rel.split("/")[0]:
        raise ValueError(f"{package_name}: invalid splash static asset path {relative!r}")
    root = static_root.resolve()
    target = (root / rel).resolve()
    if root not in target.parents or not target.is_file():
        raise ValueError(f"{package_name}: splash static asset not found under ui/static/: {relative!r}")
    return f"/static/{package_name}/{target.relative_to(root).as_posix()}"


def _normalize_backdrop(raw) -> str | dict[str, str]:
    if isinstance(raw, dict):
        dark = str(raw.get("dark") or "#0b0b0c").strip() or "#0b0b0c"
        light = str(raw.get("light") or dark).strip() or dark
        return {"dark": dark, "light": light}
    text = str(raw or "#0b0b0c").strip()
    return text or "#0b0b0c"


def load_splash(package, name: str) -> dict:
    """Read and validate `splashes/<name>.toml` of `package`."""
    manifest_path = Path(package.path) / "splashes" / f"{name}.toml"
    with manifest_path.open("rb") as handle:
        raw = tomllib.load(handle)
    if not isinstance(raw, dict):
        raise ValueError(f"{manifest_path}: expected a TOML table")

    splash_id = str(raw.get("id") or name).strip().lower()
    if splash_id != name.lower() or splash_id in RESERVED_IDS or not SPLASH_ID.match(splash_id):
        raise ValueError(f"{manifest_path}: invalid splash id {splash_id!r} (must match filename and not be reserved)")

    title_raw = raw.get("title")
    if isinstance(title_raw, dict):
        en = str(title_raw.get("en") or title_raw.get("zh") or splash_id).strip()
        zh = str(title_raw.get("zh") or title_raw.get("en") or splash_id).strip()
    else:
        label = str(title_raw or splash_id).strip()
        en, zh = label, label

    aliases = []
    for item in raw.get("aliases") or ():
        alias = str(item or "").strip().lower()
        if alias and alias not in RESERVED_IDS and alias not in aliases:
            aliases.append(alias)

    static_root = Path(package.path) / "ui" / "static"
    entry_raw = str(raw.get("entry") or "").strip()
    entry_url = _static_url(package.name, static_root, entry_raw) if entry_raw else ""

    styles_urls = []
    for style in raw.get("styles") or ():
        styles_urls.append(_static_url(package.name, static_root, str(style)))

    settings_section = str(raw.get("settings_section") or "").strip()
    tui_target = str(raw.get("tui") or "").strip()
    if tui_target:
        mod, sep, fn = tui_target.partition(":")
        if not sep or not mod or not fn:
            raise ValueError(f"{manifest_path}: tui must be 'module:function', not {tui_target!r}")

    try:
        duration = max(0.5, float(raw.get("duration", 4.5)))
    except (TypeError, ValueError):
        duration = 4.5

    return {
        "id": splash_id,
        "package": package.name,
        "package_path": str(Path(package.path).resolve()),
        "title": {"en": en, "zh": zh},
        "aliases": aliases,
        "entry": entry_url,
        "styles": styles_urls,
        "backdrop": _normalize_backdrop(raw.get("backdrop")),
        "supports_theme": bool(raw.get("supports_theme", False)),
        "settings_section": settings_section,
        "tui": tui_target,
        "duration": duration,
    }


def _public(row: dict) -> dict:
    return {key: value for key, value in row.items() if key not in ("package_path", "tui")}


def splashes(*, public_only: bool = True) -> list[dict]:
    """All valid boot splashes provided by active packages, deduplicated by id."""
    found: list[dict] = []
    seen: set[str] = set()
    for package in sdk.packages():
        folder = Path(package.path) / "splashes"
        if not folder.is_dir():
            continue
        for manifest_file in sorted(folder.glob("*.toml")):
            try:
                row = load_splash(package, manifest_file.stem)
            except (OSError, ValueError, tomllib.TOMLDecodeError):
                continue
            if row["id"] in seen:
                continue
            seen.add(row["id"])
            found.append(_public(row) if public_only else row)
    return found


def animation_options() -> list[dict]:
    """Dynamic choice options for `boot.animation` in settings.toml."""
    opts = [{"value": "off", "en": "Off", "zh": "关闭"}]
    for row in splashes(public_only=True):
        title = row.get("title") or {}
        opts.append({
            "value": row["id"],
            "en": str(title.get("en") or row["id"]),
            "zh": str(title.get("zh") or title.get("en") or row["id"]),
        })
    return opts
