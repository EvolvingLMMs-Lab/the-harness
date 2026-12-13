"""Host extension module for `boot-splash` (`[provides] host = "harness_boot_splash.host"`)."""

from __future__ import annotations

from .splashes import splashes
from .tui import complete_boot_words, run_boot_command, tui_start

ui_plugin = "plugin.mjs"


def get_splashes(server, body):
    """GET /api/boot-splash/splashes -> installed public splash descriptors."""
    return {"splashes": splashes(public_only=True)}


api = {
    "splashes": get_splashes,
}

chat_commands = (
    {
        "name": "boot",
        "aliases": ("splash",),
        "words": "[preset | off]",
        "note": "Preview or pick an installed startup boot animation",
        "group": "action",
        "icon": "play",
        "title_en": "Boot animation",
        "title_zh": "开机动画",
        "description_en": "Preview or set an installed startup boot animation",
        "description_zh": "预览或切换已安装的开机启动动画",
        "arg_hint_en": "[preset|off]",
        "arg_hint_zh": "[preset|off]",
        "needs_arg": False,
        "keywords": "boot splash startup animation 开机 启动 动画",
        "tui": run_boot_command,
        "completions": complete_boot_words,
    },
)

__all__ = ["api", "chat_commands", "tui_start", "ui_plugin"]
