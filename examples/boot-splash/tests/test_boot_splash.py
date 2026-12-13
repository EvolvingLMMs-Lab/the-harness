"""End-to-end tests for the `examples/boot-splash` UI/TUI plugin package.

Imports The Harness exclusively through `harness.sdk` so `tools/check.py examples/boot-splash`
verifies clean SDK boundaries across both package source and tests.
"""

from __future__ import annotations

import ast
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest import mock
from urllib.request import urlopen

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = PLUGIN_ROOT.parent.parent

if (REPO_ROOT / "src").is_dir() and str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from harness import sdk


def _make_splash_theme_package(
    root: Path,
    pkg_name: str,
    splash_id: str,
    *,
    with_tui: bool = True,
    with_settings: bool = True,
) -> Path:
    folder = root / pkg_name
    (folder / "splashes").mkdir(parents=True)
    (folder / "ui" / "static").mkdir(parents=True)
    (folder / "ui" / "static" / "adapter.mjs").write_text(
        "export async function mount(ctx) { ctx.onDone && ctx.onDone() }\nexport function unmount() {}\n",
        encoding="utf-8",
    )
    (folder / "ui" / "static" / "splash.css").write_text(".demo-splash { position: fixed; }\n", encoding="utf-8")

    provides_lines = []
    splash_lines = [
        f'id = "{splash_id}"',
        f'title = {{ en = "Demo {splash_id}", zh = "示例 {splash_id}" }}',
        f'aliases = ["alias_{splash_id}", "别名{splash_id}"]',
        'entry = "adapter.mjs"',
        'styles = ["splash.css"]',
        'backdrop = { dark = "#101012", light = "#f2f2ef" }',
        "supports_theme = true",
        "duration = 3.2",
    ]
    if with_settings:
        sec = f"splash_{splash_id}"
        provides_lines.append(f'settings = ["{sec}"]')
        splash_lines.append(f'settings_section = "{sec}"')
        (folder / "settings.toml").write_text(
            f"[{sec}]\napplies = \"now\"\npage = \"general\"\nsurfaces = [\"app\"]\n\n"
            f"[{sec}.mode]\ndefault = \"fast\"\nkind = \"choice\"\nchoices = [\"fast\", \"calm\"]\n"
            f"about = \"Demo splash mode\"\nabout_zh = \"示例模式。\"\n"
            f"title = {{ en = \"Mode\", zh = \"模式\" }}\n"
            f"labels = {{ fast = {{ en = \"Fast\", zh = \"快\" }}, calm = {{ en = \"Calm\", zh = \"慢\" }} }}\n",
            encoding="utf-8",
        )
    if with_tui:
        py_pkg = pkg_name.replace("-", "_")
        (folder / py_pkg).mkdir()
        (folder / py_pkg / "__init__.py").write_text("", encoding="utf-8")
        (folder / py_pkg / "tui.py").write_text(
            "def render_frame(elapsed, width, height, *, identity_name='Ghost', identity_id='HRN0001', version=''):\n"
            f"    return f'DEMO-TUI:{splash_id}:{{identity_name}}:{{elapsed:.2f}}'\n",
            encoding="utf-8",
        )
        splash_lines.append(f'tui = "{py_pkg}.tui:render_frame"')

    (folder / "splashes" / f"{splash_id}.toml").write_text("\n".join(splash_lines) + "\n", encoding="utf-8")
    provides_block = ("\n[provides]\n" + "\n".join(provides_lines) + "\n") if provides_lines else ""
    (folder / "package.toml").write_text(
        f'[package]\nname = "{pkg_name}"\nversion = "0.1.0"\nsummary = "Demo boot splash"\nlicense = "MIT"\n'
        + provides_block,
        encoding="utf-8",
    )
    return folder


class BootSplashPluginTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="harness-boot-plugin-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.patcher = mock.patch.dict(
            os.environ,
            {
                "HARNESS_HOME": str(self.tmp / "home"),
                "HARNESS_DATA": str(self.tmp / "data"),
                "HARNESS_REGISTRY": str(self.tmp / "registry"),
                "HARNESS_PACKAGE_ROOTS": "",
            },
        )
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def _set_package_roots(self, *folders: Path) -> None:
        os.environ["HARNESS_PACKAGE_ROOTS"] = os.pathsep.join(str(p) for p in folders)

    def test_core_has_zero_boot_presence_when_plugin_is_not_installed(self):
        self._set_package_roots()
        self.assertNotIn("boot", sdk.settings_schema)
        self.assertNotIn("boot_animation", sdk.settings_schema["general"])
        self.assertNotIn("boot_sound", sdk.settings_schema["general"])
        self.assertFalse(any(row["name"] == "boot" for row in sdk.chat_commands()))

    def test_plugin_imports_only_stdlib_and_harness_sdk(self):
        stdlib = set(sys.stdlib_module_names)
        for py_file in sorted((PLUGIN_ROOT / "harness_boot_splash").glob("*.py")):
            tree = ast.parse(py_file.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        self.assertIn(top, stdlib | {"harness", "harness_boot_splash"}, f"{py_file}: {alias.name}")
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    top = node.module.split(".")[0]
                    if top == "harness":
                        self.assertTrue(
                            node.module in ("harness", "harness.sdk") or node.module.startswith("harness.sdk."),
                            f"{py_file}: illegal harness import {node.module}",
                        )
                    else:
                        self.assertIn(top, stdlib | {"harness_boot_splash"}, f"{py_file}: {node.module}")

    def test_builtin_and_custom_splash_lifecycle_tui_and_security(self):
        from harness_boot_splash import splashes as pkg_splashes, tui as tui_boot

        pkg_tui = _make_splash_theme_package(self.tmp / "pkgs", "splash-custom", "nebula", with_tui=True)
        pkg_web = _make_splash_theme_package(
            self.tmp / "pkgs", "splash-webonly", "prism", with_tui=False, with_settings=False
        )

        self._set_package_roots(PLUGIN_ROOT, pkg_tui, pkg_web)

        # Plugin registers /boot & /splash commands and discovers built-in `harness` + custom packs.
        cmds = {row["name"]: row for row in sdk.chat_commands()}
        self.assertIn("boot", cmds)
        self.assertIn("splash", cmds["boot"]["aliases"])
        self.assertEqual(cmds["boot"]["completions"](None), ["harness", "nebula", "prism", "off"])

        anim_desc = sdk.describe_setting("boot", "animation", sdk.settings_schema["boot"]["animation"])
        sound_desc = sdk.describe_setting("boot", "sound", sdk.settings_schema["boot"]["sound"])
        self.assertEqual(anim_desc["choices"], ["off", "harness", "nebula", "prism"])
        self.assertEqual(anim_desc["page"], "general")
        self.assertNotIn("declared_page", anim_desc)
        self.assertEqual(sound_desc["surfaces"], ["app"])

        store = sdk.Settings(self.tmp / "data")
        saved = store.update({"boot": {"animation": "nebula"}, "splash_nebula": {"mode": "calm"}})
        self.assertEqual(saved["boot"]["animation"], "nebula")
        self.assertEqual(saved["splash_nebula"]["mode"], "calm")
        with self.assertRaises(ValueError):
            store.update({"boot": {"animation": "missing"}})

        # Disabling splash-custom drops 'nebula' and falls back to 'off'; re-enabling restores saved choice.
        self._set_package_roots(PLUGIN_ROOT, pkg_web)
        self.assertEqual(sdk.settings_schema["boot"]["animation"].bounds, ("off", "harness", "prism"))
        self.assertEqual(store.get()["boot"]["animation"], "off")
        self._set_package_roots(PLUGIN_ROOT, pkg_tui, pkg_web)
        self.assertEqual(store.get()["boot"]["animation"], "nebula")

        # TUI rendering (built-in `harness`, custom `nebula`, and web-only `prism` fallback) + non-TTY safety
        self.assertEqual(tui_boot.normalize_preset("minimal"), "harness")
        self.assertEqual(tui_boot.normalize_preset("alias_nebula"), "nebula")
        self.assertEqual(tui_boot.normalize_preset("别名prism"), "prism")

        builtin_frame = tui_boot.render_frame(
            "harness", 1.3, 100, 28, identity_name="Ghost", identity_id="HRN0001", version="0.91.2"
        )
        self.assertIn("THE HARNESS", builtin_frame)
        self.assertIn("IDENTITY · Ghost (HRN0001)", builtin_frame)
        self.assertIn("DEMO-TUI:nebula:Ghost:1.25", tui_boot.render_frame("nebula", 1.25, 100, 28, identity_name="Ghost"))
        self.assertIn("DEMO PRISM", tui_boot.render_frame("prism", 1.0, 100, 28, identity_name="Ghost", version="0.9"))

        fake_in, fake_out = io.StringIO(""), io.StringIO()
        self.assertFalse(tui_boot.play("harness", stdin=fake_in, stdout=fake_out, max_duration=0.1))
        self.assertEqual(fake_out.getvalue(), "")

        # TUI /boot reads chat.settings_values() and localizes via chat.language() (SSOT)
        import asyncio

        notes: list[str] = []
        saved_patches: list[dict] = []
        picker_calls: list[tuple] = []

        async def fake_choose(title, rows, *, current=0, hint=""):
            picker_calls.append((title, rows, current, hint))
            return None

        zh_chat = SimpleNamespace(
            app=None,
            settings_values=lambda: {"general": {"language": "zh"}, "boot": {"animation": "nebula"}},
            language=lambda: "zh",
            update_settings=lambda patch: saved_patches.append(patch),
            note=lambda msg, *_args: notes.append(msg),
            problem=lambda err: notes.append(str(err)),
            choose=fake_choose,
        )
        tui_boot.run_boot_command(zh_chat, "off")
        self.assertEqual(saved_patches[-1], {"boot": {"animation": "off"}})
        self.assertEqual(notes[-1], "开机动画：关闭")
        coro = tui_boot.run_boot_command(zh_chat, "")
        self.assertIsNotNone(coro)
        asyncio.run(coro)
        self.assertEqual(picker_calls[0][0], "开机动画")
        self.assertIn("· 当前", picker_calls[0][1][1])
        self.assertIn("↑↓ 选择", picker_calls[0][3])

        # Path traversal & reserved id rejection
        bad_dir = _make_splash_theme_package(self.tmp / "bad", "splash-bad", "escape")
        (bad_dir / "splashes" / "escape.toml").write_text(
            'id = "escape"\ntitle = { en = "Bad", zh = "坏" }\nentry = "../../package.toml"\n',
            encoding="utf-8",
        )
        with self.assertRaises(ValueError):
            pkg_splashes.load_splash(SimpleNamespace(name="splash-bad", path=bad_dir), "escape")

        # Removing boot-splash cleanly removes /boot and boot.* settings.
        self._set_package_roots()
        self.assertFalse(any(row["name"] == "boot" for row in sdk.chat_commands()))
        self.assertNotIn("boot", sdk.settings_schema)

    def test_live_http_roundtrip_and_cli_install(self):
        pkg_custom = _make_splash_theme_package(self.tmp / "pkgs", "splash-custom", "nebula", with_tui=True)

        env = {
            **os.environ,
            "HARNESS_HOME": str(self.tmp / "home"),
            "HARNESS_DATA": str(self.tmp / "data"),
            "HARNESS_REGISTRY": str(self.tmp / "registry"),
            "PYTHONPATH": str(REPO_ROOT / "src"),
        }
        env.pop("HARNESS_PACKAGE_ROOTS", None)
        install_cmd = [
            sys.executable, "-m", "harness", "install", "--yes", "--link",
            str(PLUGIN_ROOT), str(pkg_custom),
        ]
        done = subprocess.run(install_cmd, env=env, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

        server = sdk.TaskServer(("127.0.0.1", 0), sdk.TaskHost(self.tmp / "data"))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        host, port = server.server_address[:2]
        base = f"http://{host}:{port}"

        with urlopen(f"{base}/api/app/settings?token={server.token}") as resp:
            settings_data = json.loads(resp.read().decode("utf-8"))
        self.assertEqual(
            settings_data["ui_plugins"],
            [{"package": "boot-splash", "entry": "/static/boot-splash/plugin.mjs"}],
        )
        boot_cmd = next((c for c in settings_data.get("chat_commands", []) if c["name"] == "boot"), None)
        self.assertIsNotNone(boot_cmd)
        self.assertEqual(boot_cmd["aliases"], ["splash"])
        self.assertEqual(
            set(settings_data["schema"]["boot"]["animation"]["choices"]),
            {"off", "harness", "nebula"},
        )

        with urlopen(f"{base}/api/boot-splash/splashes?token={server.token}") as resp:
            splashes_data = json.loads(resp.read().decode("utf-8"))
        self.assertEqual({s["id"] for s in splashes_data["splashes"]}, {"harness", "nebula"})

        for static_path, expected_ct in (
            ("/static/boot-splash/plugin.mjs", "text/javascript; charset=utf-8"),
            ("/static/boot-splash/boot.css", "text/css; charset=utf-8"),
            ("/static/boot-splash/harness-splash.mjs", "text/javascript; charset=utf-8"),
            ("/static/boot-splash/harness-splash.css", "text/css; charset=utf-8"),
            ("/static/splash-custom/adapter.mjs", "text/javascript; charset=utf-8"),
        ):
            with urlopen(f"{base}{static_path}") as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.headers.get("Content-Type"), expected_ct)


if __name__ == "__main__":
    unittest.main()
