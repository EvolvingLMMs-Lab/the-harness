"""Minimal built-in terminal boot splash renderer for `examples/boot-splash`.

Pure Python 3.11 standard library only.
"""

from __future__ import annotations

_RESET = "\x1b[0m"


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
        return text[:width]
    left = (width - w) // 2
    right = width - w - left
    return (" " * left) + text + (" " * right)


def render_frame(
    elapsed: float,
    width: int,
    height: int,
    *,
    identity_name: str = "Ghost",
    identity_id: str = "HRN0001",
    version: str = "",
) -> str:
    """Render one deterministic ANSI frame of the built-in `harness` splash."""
    cols = max(44, int(width))
    rows = max(16, int(height))
    dur = 2.6
    frac = max(0.0, min(1.0, float(elapsed) / dur))

    if frac < 0.35:
        stage = "[ BOOT // L4-BOUNDARY-OK ]"
    elif frac < 0.78:
        stage = "[ BOOT // RUNTIME-SYNC ]"
    else:
        stage = "[ BOOT // KERNEL-READY ]"

    ver_suffix = f"  v{version}" if version else ""
    title = f"THE HARNESS{ver_suffix}"
    pct = f"{int(round(frac * 100)):3d}%"
    bar_w = max(16, min(36, cols - 20))
    filled = int(round(bar_w * frac))
    bar_line = f"{'━' * filled}{'─' * (bar_w - filled)}  {pct}"
    ident_line = f"IDENTITY · {identity_name} ({identity_id})"

    bg = "\x1b[48;2;12;13;16m"
    fg_main = "\x1b[38;2;240;239;233m"
    fg_accent = "\x1b[38;2;240;137;62m"
    fg_dim = "\x1b[38;2;132;136;145m"

    mid = rows // 2
    lines: list[str] = []
    for r in range(rows):
        if r == mid - 3:
            lines.append(bg + fg_dim + _pad_center(stage, cols) + _RESET)
        elif r == mid - 1:
            lines.append(bg + fg_main + "\x1b[1m" + _pad_center(title, cols) + _RESET)
        elif r == mid + 1:
            lines.append(bg + fg_accent + _pad_center(bar_line, cols) + _RESET)
        elif r == mid + 3:
            lines.append(bg + fg_dim + _pad_center(ident_line, cols) + _RESET)
        elif r == rows - 1:
            lines.append(bg + fg_dim + _pad_center("[skip: any key]", cols) + _RESET)
        else:
            lines.append(bg + (" " * cols) + _RESET)
    return "\x1b[H" + "\n".join(line + "\x1b[K" for line in lines[:rows])
