"""Terminal startup boot animation runner and `/boot` command handler.

Pure Python 3.11 standard library + `harness.sdk` only (zero prompt_toolkit imports).
"""

from __future__ import annotations

import importlib
import os
import select
import shutil
import sys
import time
from typing import TextIO

from harness import sdk

from .splashes import splashes as _discover_splashes

_OFF_ALIASES = frozenset({"off", "none", "disable", "disabled", "0", "关闭"})
_RESET = "\x1b[0m"


def available_presets() -> list[dict]:
    """Installed boot splash descriptors (full metadata including optional TUI target)."""
    return _discover_splashes(public_only=False)


def preset_info(preset: str) -> dict | None:
    """Metadata dict for `preset` (or Off descriptor), or None if not installed."""
    key = resolve_preset(preset)
    if key == "off":
        return {"id": "off", "en": "Off", "zh": "关闭", "duration": 0.0}
    if not key:
        return None
    for row in available_presets():
        if row["id"] == key:
            title = row.get("title") or {}
            return {
                **row,
                "en": str(title.get("en") or key),
                "zh": str(title.get("zh") or title.get("en") or key),
            }
    return None


def resolve_preset(value: str | None) -> str | None:
    """Resolve user input or alias to 'off', an installed splash id, or None if unknown."""
    raw = str(value or "").strip().lower()
    if not raw or raw in _OFF_ALIASES:
        return "off"
    for row in available_presets():
        if raw == row["id"] or raw in (row.get("aliases") or ()):
            return row["id"]
    return None


def normalize_preset(value: str | None) -> str:
    """Resolve user input or alias to an installed splash id, or 'off'."""
    return resolve_preset(value) or "off"


def duration_of(preset: str) -> float:
    """Nominal animation length in seconds for an installed splash (0.0 for off/unknown)."""
    info = preset_info(preset)
    return float(info.get("duration", 0.0)) if info else 0.0


def is_interactive_tty(stdin: TextIO | None = None, stdout: TextIO | None = None) -> bool:
    """Return True only when attached to a real interactive terminal."""
    in_stream = sys.stdin if stdin is None else stdin
    out_stream = sys.stdout if stdout is None else stdout
    if os.environ.get("TERM", "").strip().lower() == "dumb":
        return False
    try:
        return bool(in_stream and out_stream and in_stream.isatty() and out_stream.isatty())
    except Exception:
        return False


def _display_width(text: str) -> int:
    total = 0
    for ch in text:
        code = ord(ch)
        if (
            0x1100 <= code <= 0x115F
            or 0x2E80 <= code <= 0xA4CF
            or 0xAC00 <= code <= 0xD7A3
            or 0xF900 <= code <= 0xFAFF
            or 0xFE10 <= code <= 0xFE6F
            or 0xFF00 <= code <= 0xFF60
            or 0x20000 <= code <= 0x2FFFD
        ):
            total += 2
        else:
            total += 1
    return total


def _pad_center(text: str, width: int) -> str:
    w = _display_width(text)
    if w >= width:
        return text
    left = (width - w) // 2
    right = width - w - left
    return (" " * left) + text + (" " * right)


def _fallback_frame(
    info: dict,
    elapsed: float,
    width: int,
    height: int,
    *,
    identity_name: str,
    version: str,
) -> str:
    """Clean minimal ANSI splash frame for web-only splash packages without a TUI renderer."""
    dur = max(0.5, float(info.get("duration") or 3.0))
    frac = max(0.0, min(1.0, elapsed / dur))
    bar_w = max(12, min(32, width - 16))
    filled = int(round(bar_w * frac))
    bar = ("━" * filled) + ("─" * (bar_w - filled))
    title = info.get("en") or info.get("id") or "THE HARNESS"
    ver_tag = f"v{version}" if version else ""
    sub = f"THE HARNESS {ver_tag} · {identity_name}".strip()
    mid = height // 2
    bg = "\x1b[48;2;14;15;18m"
    fg_main = "\x1b[38;2;236;235;231m"
    fg_accent = "\x1b[38;2;240;137;62m"
    fg_dim = "\x1b[38;2;128;132;140m"
    lines: list[str] = []
    for r in range(height):
        if r == mid - 2:
            lines.append(bg + fg_main + "\x1b[1m" + _pad_center(title.upper(), width) + _RESET)
        elif r == mid:
            lines.append(bg + fg_accent + _pad_center(bar, width) + _RESET)
        elif r == mid + 2:
            lines.append(bg + fg_dim + _pad_center(sub, width) + _RESET)
        elif r == height - 1:
            lines.append(bg + fg_dim + _pad_center("[skip: any key]", width) + _RESET)
        else:
            lines.append(bg + (" " * width) + _RESET)
    return "\x1b[H" + "\n".join(line + "\x1b[K" for line in lines[:height])


def _load_tui_renderer(info: dict):
    target = str(info.get("tui") or "").strip()
    if not target:
        return None
    pkg_path = str(info.get("package_path") or "").strip()
    if pkg_path and pkg_path not in sys.path:
        sys.path.append(pkg_path)
    mod_name, _, fn_name = target.partition(":")
    if not mod_name or not fn_name:
        return None
    module = importlib.import_module(mod_name)
    fn = getattr(module, fn_name, None)
    return fn if callable(fn) else None


def render_frame(
    preset: str,
    elapsed: float,
    width: int,
    height: int,
    *,
    identity_name: str = "Ghost",
    identity_id: str = "HRN0001",
    version: str = "",
) -> str:
    """Render a single deterministic ANSI frame for an installed splash at `elapsed` seconds."""
    info = preset_info(preset)
    if not info or info["id"] == "off":
        return ""
    cols = max(44, int(width))
    rows = max(16, int(height))
    name = str(identity_name or "Ghost").strip() or "Ghost"
    ident = str(identity_id or "HRN0001").strip() or "HRN0001"
    renderer = _load_tui_renderer(info)
    if renderer is not None:
        return str(renderer(elapsed, cols, rows, identity_name=name, identity_id=ident, version=version))
    return _fallback_frame(info, elapsed, cols, rows, identity_name=name, version=version)


def _key_pressed(stdin: TextIO, timeout: float) -> bool:
    if sys.platform == "win32":
        try:
            import msvcrt

            deadline = time.monotonic() + max(0.0, timeout)
            while True:
                if msvcrt.kbhit():
                    msvcrt.getwch()
                    return True
                rem = deadline - time.monotonic()
                if rem <= 0:
                    return False
                time.sleep(min(0.02, rem))
        except Exception:
            time.sleep(max(0.0, timeout))
            return False
    try:
        fd = stdin.fileno()
        ready, _, _ = select.select([fd], [], [], max(0.0, timeout))
        if ready:
            try:
                os.read(fd, 64)
            except OSError:
                pass
            return True
        return False
    except Exception:
        time.sleep(max(0.0, timeout))
        return False


def play(
    preset: str,
    *,
    identity_name: str | None = None,
    identity_id: str | None = None,
    version: str = "",
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    fps: int = 24,
    max_duration: float | None = None,
) -> bool:
    """Play an installed splash inside the terminal alternate screen; False on off/non-TTY."""
    key = normalize_preset(preset)
    if key == "off":
        return False
    in_stream = sys.stdin if stdin is None else stdin
    out_stream = sys.stdout if stdout is None else stdout
    if not is_interactive_tty(in_stream, out_stream):
        return False

    dur = duration_of(key)
    if max_duration is not None:
        dur = min(dur, max(0.0, float(max_duration)))
    if dur <= 0:
        return False

    saved_termios = None
    fd = None
    if sys.platform != "win32":
        try:
            import termios
            import tty

            fd = in_stream.fileno()
            saved_termios = termios.tcgetattr(fd)
            tty.setcbreak(fd)
        except Exception:
            saved_termios = None

    frame_dt = 1.0 / max(1, int(fps))
    entered = False
    try:
        out_stream.write("\x1b[?1049h\x1b[?25l\x1b[2J")
        out_stream.flush()
        entered = True
        started = time.monotonic()
        while True:
            elapsed = time.monotonic() - started
            if elapsed >= dur:
                break
            size = shutil.get_terminal_size((100, 30))
            frame = render_frame(
                key,
                elapsed,
                size.columns,
                size.lines,
                identity_name=identity_name or "Ghost",
                identity_id=identity_id or "HRN0001",
                version=version,
            )
            out_stream.write(frame)
            out_stream.flush()
            wait = min(frame_dt, max(0.0, dur - (time.monotonic() - started)))
            if _key_pressed(in_stream, wait):
                break
        return True
    finally:
        if entered:
            try:
                out_stream.write("\x1b[0m\x1b[?25h\x1b[?1049l")
                out_stream.flush()
            except Exception:
                pass
        if saved_termios is not None and fd is not None:
            try:
                import termios

                termios.tcsetattr(fd, termios.TCSADRAIN, saved_termios)
            except Exception:
                pass


def _saved_preset(chat=None) -> str:
    try:
        reader = getattr(chat, "settings_values", None)
        values = reader() if callable(reader) else sdk.Settings(sdk.data()).get()
        return normalize_preset(((values or {}).get("boot") or {}).get("animation"))
    except Exception:
        return "off"


def _lang_of(chat=None) -> str:
    try:
        reader = getattr(chat, "language", None)
        lang = reader() if callable(reader) else "en"
        return "zh" if str(lang or "").lower().startswith("zh") else "en"
    except Exception:
        return "en"


def _t(zh: str, en: str, lang: str) -> str:
    return zh if lang == "zh" else en


def _play_for_chat(chat, preset: str) -> bool:
    app = getattr(chat, "app", None)
    if app is not None:
        out_name = type(getattr(app, "output", None)).__name__
        in_name = type(getattr(app, "input", None)).__name__
        if out_name.startswith("Dummy") or in_name.startswith("Dummy"):
            return False
    identity = getattr(chat, "identity", None) or {}
    return play(
        preset,
        identity_name=identity.get("name") or "The Harness",
        identity_id=identity.get("id") or "HRN-0001",
        version=sdk.version,
    )


def tui_start(chat) -> None:
    """Host hook invoked before the TUI banner on real terminals."""
    preset = _saved_preset(chat)
    if preset != "off":
        _play_for_chat(chat, preset)


def complete_boot_words(chat) -> list[str]:
    """Dynamic Tab completions for `/boot <preset|off>`."""
    return [*(row["id"] for row in available_presets()), "off"]


def run_boot_command(chat, words: str):
    """Handler for `/boot [preset | off]` in the terminal chat."""
    raw = str(words or "").strip()
    lang = _lang_of(chat)
    installed = available_presets()

    def label_of(info: dict) -> str:
        return info["zh"] if lang == "zh" else info["en"]

    async def preview_and_persist(preset: str) -> None:
        chat.update_settings({"boot": {"animation": preset}})
        info = preset_info(preset) or {"en": preset, "zh": preset}
        await chat.full_screen(_play_for_chat, chat, preset)
        chat.note(_t(f"开机动画：{label_of(info)}", f"Boot animation: {label_of(info)}", lang))

    if raw:
        resolved = resolve_preset(raw)
        if resolved == "off":
            try:
                chat.update_settings({"boot": {"animation": "off"}})
                chat.note(_t("开机动画：关闭", "Boot animation: off", lang))
            except Exception as error:  # noqa: BLE001
                chat.problem(error)
            return None
        if not resolved:
            opts = ", ".join([*(row["id"] for row in installed), "off"])
            chat.note(_t(f"用法：/boot [{opts}]", f"Usage: /boot [{opts}]", lang), "red")
            return None
        if getattr(getattr(chat, "app", None), "is_running", False):
            return preview_and_persist(resolved)
        try:
            chat.update_settings({"boot": {"animation": resolved}})
            info = preset_info(resolved) or {"en": resolved, "zh": resolved}
            chat.note(_t(f"开机动画：{label_of(info)}", f"Boot animation: {label_of(info)}", lang))
        except Exception as error:  # noqa: BLE001
            chat.problem(error)
        return None

    if not installed:
        chat.note(_t("未安装开机动画扩展包。", "No boot animation packages installed.", lang))
        return None

    async def pick() -> None:
        cur = _saved_preset(chat)
        choices = [*(row["id"] for row in installed), "off"]
        rows = []
        for key in choices:
            info = preset_info(key) or {"en": key, "zh": key}
            mark = _t(" · 当前", " · active", lang) if key == cur else ""
            rows.append(f"{info['en']} ({info['zh']}){mark}")
        picked = await chat.choose(
            _t("开机动画", "Boot animation", lang),
            rows,
            current=choices.index(cur) if cur in choices else 0,
            hint=_t("↑↓ 选择 · Enter 确认并预览 · Esc 取消", "↑↓ choose · Enter select & preview · Esc cancel", lang),
        )
        if picked is None:
            return
        chosen = choices[picked]
        if chosen == "off":
            chat.update_settings({"boot": {"animation": "off"}})
            chat.note(_t("开机动画：关闭", "Boot animation: off", lang))
            return
        await preview_and_persist(chosen)

    return pick()
