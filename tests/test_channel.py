"""The channel of an install (harness/channel.py): what the stable channel and the dev channel
each call their app, data, login item and port; what the installers' build puts into a dev
build (tools/installers/build.py), and the dev channel's update file (latest.py)."""
import base64
import importlib
import importlib.util
import json
import os
import runpy
import subprocess
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest import mock

import helpers
from harness import channel, cli, paths
from harness.host import login


def tool(name):
    spec = importlib.util.spec_from_file_location(f"installers_{name}", helpers.ROOT / "tools" / "installers" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Runtime(unittest.TestCase):
    """An installer's runtime in a temporary folder: this Python taken as its runtime/python."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.runtime = Path(folder.name) / "runtime"
        (self.runtime / "python").mkdir(parents=True)
        environment = mock.patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop(paths.HOME_ENV, None)
        os.environ.pop(paths.DATA_ENV, None)
        prefix = mock.patch.object(sys, "prefix", str(self.runtime / "python"))
        prefix.start()
        self.addCleanup(prefix.stop)
        channel._marker.cache_clear()
        self.addCleanup(channel._marker.cache_clear)

    def mark(self, text):
        (self.runtime / "channel").write_text(text, encoding="utf-8")
        channel._marker.cache_clear()


class ChannelTests(Runtime):
    def test_an_install_without_a_channel_file_is_stable_and_keeps_its_names(self):
        from harness import __version__

        self.assertEqual((channel.name(), channel.product(), channel.version()), ("stable", "The Harness", __version__))
        self.assertEqual((channel.tag("harness"), channel.port(8780)), ("harness", 8780))
        self.assertEqual(paths.data(), Path("~/.harness").expanduser().resolve())
        self.assertEqual(paths.home(), Path("~/.cache/harness").expanduser().resolve())
        self.assertEqual(cli.version_line(), f"the-harness {__version__}")

    def test_a_checkout_or_a_pip_install_is_stable_whatever_lies_beside_it(self):
        self.mark("dev\n0.87.0-dev.412\n")
        with mock.patch.object(sys, "prefix", str(self.runtime.parent / "venv")):
            channel._marker.cache_clear()
            self.assertEqual(channel.name(), "stable")

    def test_the_dev_channel_has_its_own_names_data_port_and_version(self):
        self.mark("dev\n0.87.0-dev.412\n")
        self.assertEqual((channel.name(), channel.product(), channel.version()), ("dev", "The Harness Dev", "0.87.0-dev.412"))
        self.assertEqual((channel.tag("harness"), channel.tag("com.lmms-lab.harness", "."), channel.port(8780)),
                         ("harness-dev", "com.lmms-lab.harness.dev", 8781))
        self.assertEqual(paths.data(), Path("~/.harness-dev").expanduser().resolve())
        self.assertEqual(paths.home(), Path("~/.cache/harness-dev").expanduser().resolve())
        self.assertEqual(cli.version_line(), "the-harness-dev 0.87.0-dev.412 (dev channel)")

    def test_the_folders_given_in_the_environment_win_on_any_channel(self):
        self.mark("dev\n0.87.0-dev.412\n")
        os.environ[paths.DATA_ENV] = str(self.runtime / "data")
        os.environ[paths.HOME_ENV] = str(self.runtime / "home")
        self.assertEqual((paths.data(), paths.home()), ((self.runtime / "data").resolve(), (self.runtime / "home").resolve()))

    def test_a_file_that_names_no_channel_is_taken_as_stable(self):
        for text in ("", "../elsewhere\n", "Dev\n", "dev-2\n"):
            self.mark(text)
            self.assertEqual(channel.name(), "stable", text)

    def test_each_channel_has_a_login_item_of_its_own(self):
        self.assertEqual((login.NAME, login.LABEL, login.UNIT),
                         ("The Harness host", "com.lmms-lab.harness.host", "harness-host.service"))
        self.mark("dev\n0.87.0-dev.412\n")
        try:
            dev = importlib.reload(login)
            named = (dev.NAME, dev.LABEL, dev.UNIT)
        finally:
            # the module as every other test has it: read again on the stable channel
            (self.runtime / "channel").unlink()
            channel._marker.cache_clear()
            importlib.reload(login)
        self.assertEqual(named, ("The Harness Dev host", "com.lmms-lab.harness.dev.host", "harness-dev-host.service"))
        self.assertEqual(login.NAME, "The Harness host")


class TerminalCommandTests(Runtime):
    """The app's terminal command (packages/app/harness_app/shell.py) on each channel."""

    def test_the_dev_channels_command_and_shell_have_its_names(self):
        sys.path.insert(0, str(helpers.ROOT / "packages" / "app"))
        self.addCleanup(sys.path.remove, str(helpers.ROOT / "packages" / "app"))
        from harness_app import shell

        self.assertEqual((shell.PRODUCT, shell.BINARY, shell.COMMAND, shell.ALIAS),
                         ("The Harness", "the-harness", "the-harness", "harness"))
        self.mark("dev\n0.87.0-dev.412\n")
        try:
            dev = importlib.reload(shell)
            named = (dev.PRODUCT, dev.BINARY, dev.COMMAND, dev.ALIAS, dev.LINK.name, dev.ALIAS_LINK.name)
            # another install of the same channel says its build after its name, its channel last
            answer = mock.Mock(returncode=0, stdout="the-harness-dev 0.87.0-dev.400 (dev channel)\n")
            with mock.patch("subprocess.run", return_value=answer):
                asked = dev._version(self.runtime / "elsewhere" / "the-harness-dev")
        finally:
            (self.runtime / "channel").unlink()
            channel._marker.cache_clear()
            importlib.reload(shell)
        self.assertEqual(named, ("The Harness Dev", "the-harness-dev", "the-harness-dev", "harness-dev",
                                 "the-harness-dev", "harness-dev"))
        self.assertEqual(asked, "0.87.0-dev.400")


class BuildTests(Runtime):
    def setUp(self):
        super().setUp()
        self.build = tool("build")
        os.environ.pop("TAURI_SIGNING_PRIVATE_KEY", None)

    def test_a_stable_build_puts_only_the_version_and_the_key_over_the_configuration(self):
        config = self.build.configuration()
        self.assertEqual(set(config), {"version", "plugins", "bundle"})
        self.assertEqual(config["version"], self.build.version())
        self.assertEqual(set(config["plugins"]["updater"]), {"pubkey"})
        self.assertEqual(set(config["bundle"]), {"createUpdaterArtifacts"})

    def test_a_dev_build_is_an_app_of_its_own(self):
        shell = self.runtime.parent / "shell"
        (shell / "src-tauri" / "linux").mkdir(parents=True)
        (shell / "src-tauri" / "linux" / "harness").write_bytes(
            (self.build.SHELL / "src-tauri" / "linux" / "harness").read_bytes())
        with mock.patch.object(self.build, "SHELL", shell):
            config = self.build.configuration("dev", 412)
        core = self.build.version()
        self.assertEqual((config["version"], config["productName"], config["mainBinaryName"], config["identifier"]),
                         (f"{core}-dev.412", "The Harness Dev", "the-harness-dev", "com.lmms-lab.harness.dev"))
        self.assertEqual(config["plugins"]["updater"]["endpoints"],
                         ["https://github.com/EvolvingLMMs-Lab/the-harness/releases/download/dev/latest.json"])
        # its own icon, every file of which is in the repository
        self.assertEqual(config["bundle"]["icon"][-1], "icons/dev/icon.ico")
        for icon in [*config["bundle"]["icon"], config["bundle"]["windows"]["nsis"]["installerIcon"]]:
            self.assertTrue((self.build.SHELL / "src-tauri" / icon).is_file(), icon)
        # its own terminal command in the .deb, not the stable one's
        files = config["bundle"]["linux"]["deb"]["files"]
        self.assertEqual(files, {"/usr/bin/harness": None, "/usr/bin/harness-dev": "target/channel/harness-dev"})
        script = (shell / "src-tauri" / "target" / "channel" / "harness-dev").read_text(encoding="utf-8")
        self.assertIn('["/usr/bin/the-harness-dev", "--host"]', script)
        self.assertIn('"/usr/lib/The Harness Dev/runtime/python/bin/python3" -m harness', script)

    def test_what_the_build_names_a_channel_is_what_the_harness_derives_at_run_time(self):
        self.mark("dev\n0.87.0-dev.412\n")
        called = self.build.names("dev")
        self.assertEqual((called["product"], called["command"], called["alias"], called["binary"], called["identifier"]),
                         (channel.product(), channel.tag("the-harness"), channel.tag("harness"),
                          channel.tag("the-harness"), channel.tag("com.lmms-lab.harness", ".")))

    def test_a_dev_build_needs_its_number_and_its_signature(self):
        with self.assertRaises(SystemExit) as refused:
            self.build.build_version("dev", None)
        self.assertIn("--build-number", str(refused.exception))
        with mock.patch.object(self.build, "configuration", return_value={"bundle": {"createUpdaterArtifacts": False}}), \
                mock.patch.object(self.build, "run") as run, self.assertRaises(SystemExit) as unsigned:
            self.build.tauri("x86_64-pc-windows-msvc", "nsis", "dev", 412)
        self.assertIn("always signed", str(unsigned.exception))
        run.assert_not_called()


class MacUpdateNameTests(unittest.TestCase):
    def test_the_mac_update_bundle_is_named_by_its_architecture_on_both_channels(self):
        build = tool("build")
        for product in ("The Harness", "The Harness Dev"):
            with tempfile.TemporaryDirectory() as folder:
                macos = Path(folder) / "macos"
                macos.mkdir()
                (macos / f"{product}.app.tar.gz").write_bytes(b"bundle")
                (macos / f"{product}.app.tar.gz.sig").write_text("signature", encoding="utf-8")
                build.name_mac_update(Path(folder), "aarch64-apple-darwin")
                self.assertEqual(sorted(path.name for path in macos.iterdir()),
                                 [f"{product}_aarch64.app.tar.gz", f"{product}_aarch64.app.tar.gz.sig"])
                build.name_mac_update(Path(folder), "x86_64-pc-windows-msvc")  # not a Mac: nothing changes
                self.assertEqual(len(list(macos.iterdir())), 2)


class MacSigningTests(unittest.TestCase):
    def setUp(self):
        self.build = tool("build")

    def _macho64(self, filetype: int) -> bytes:
        return b"\xcf\xfa\xed\xfe" + struct.pack("<III", 0x0100000C, 0, filetype) + b"\x00" * 16

    def test_macho_kind_classifies_executables_libraries_universal_and_ignores_symlinks_and_class_files(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            exe = root / "python3.12"
            exe.write_bytes(self._macho64(2))  # MH_EXECUTE
            lib = root / "libpython.dylib"
            lib.write_bytes(self._macho64(6))  # MH_DYLIB
            so = root / "_ssl.so"
            so.write_bytes(self._macho64(8))  # MH_BUNDLE
            # Universal (fat) Mach-O with 1 slice starting at offset 64
            fat = root / "universal"
            fat.write_bytes(b"\xca\xfe\xba\xbe" + struct.pack(">IIII", 1, 0x0100000C, 0, 64)
                            + b"\x00" * (64 - 20) + self._macho64(2))
            # Java .class file starts with 0xCAFEBABE followed by minor=0, major=65 (nfat=65 > 8)
            java = root / "Main.class"
            java.write_bytes(b"\xca\xfe\xba\xbe" + struct.pack(">HH", 0, 65) + b"\x00" * 24)
            text = root / "script.py"
            text.write_text("#!/usr/bin/env python3\nprint('hi')\n", encoding="utf-8")
            link = root / "python3"
            link.symlink_to(exe.name)

            self.assertEqual(self.build.macho_kind(exe), "executable")
            self.assertEqual(self.build.macho_kind(lib), "library")
            self.assertEqual(self.build.macho_kind(so), "library")
            self.assertEqual(self.build.macho_kind(fat), "executable")
            self.assertIsNone(self.build.macho_kind(java))
            self.assertIsNone(self.build.macho_kind(text))
            self.assertIsNone(self.build.macho_kind(link))

    def test_sign_mac_runtime_skips_when_unsigned_and_signs_libraries_before_entitled_executables(self):
        with tempfile.TemporaryDirectory() as folder:
            runtime = Path(folder) / "runtime"
            (runtime / "python" / "bin").mkdir(parents=True)
            (runtime / "python" / "lib").mkdir(parents=True)
            exe = runtime / "python" / "bin" / "python3.12"
            exe.write_bytes(self._macho64(2))
            lib = runtime / "python" / "lib" / "libpython3.12.dylib"
            lib.write_bytes(self._macho64(6))
            entitlements = self.build.PYTHON_ENTITLEMENTS
            self.assertTrue(entitlements.is_file())

            with mock.patch.object(self.build, "run") as run:
                self.build.sign_mac_runtime(runtime, {})
                run.assert_not_called()

            calls = []
            with mock.patch.object(self.build, "run", side_effect=lambda cmd, **kw: calls.append(cmd)):
                self.build.sign_mac_runtime(runtime, {"APPLE_SIGNING_IDENTITY": "Developer ID Application: Test (TEAM)"})
            self.assertEqual(len(calls), 2)
            # Library signed first, without entitlements, with secure timestamp
            self.assertEqual(calls[0], ["codesign", "--force", "--options", "runtime", "--timestamp",
                                        "--sign", "Developer ID Application: Test (TEAM)", lib])
            # Executable signed after library, with Python entitlements
            self.assertEqual(calls[1], ["codesign", "--force", "--options", "runtime", "--timestamp",
                                        "--entitlements", entitlements,
                                        "--sign", "Developer ID Application: Test (TEAM)", exe])

            adhoc_calls = []
            with mock.patch.object(self.build, "run", side_effect=lambda cmd, **kw: adhoc_calls.append(cmd)):
                self.build.sign_mac_runtime(runtime, {"APPLE_SIGNING_IDENTITY": "-"})
            self.assertIn("--timestamp=none", adhoc_calls[0])
            self.assertIn("--timestamp=none", adhoc_calls[1])

    def test_apple_signing_env_materializes_pem_and_base64_api_keys_and_cleans_up(self):
        pem = "-----BEGIN PRIVATE KEY-----\nTESTKEY\n-----END PRIVATE KEY-----"
        for label, value in (("pem", pem), ("b64", base64.b64encode((pem + "\n").encode()).decode())):
            with self.subTest(label), mock.patch.object(self.build.sys, "platform", "darwin"):
                with self.build.apple_signing_env({"APPLE_API_KEY": "KEY1234567", "APPLE_API_PRIVATE_KEY": value}) as env:
                    key_path = Path(env["APPLE_API_KEY_PATH"])
                    self.assertTrue(os.access(Path(env["PATH"].split(os.pathsep)[0]) / "xcrun", os.X_OK))
                    self.assertNotIn("APPLE_API_PRIVATE_KEY", env)
                    self.assertTrue(key_path.is_file())
                    self.assertEqual(key_path.name, "AuthKey_KEY1234567.p8")
                    self.assertEqual(key_path.read_text(encoding="utf-8"), pem + "\n")
                self.assertFalse(key_path.exists())

    def test_apple_signing_env_strips_empty_github_actions_secret_vars(self):
        raw = {
            "APPLE_API_KEY": "KEY1234567",
            "APPLE_TEAM_ID": "",
            "APPLE_ID": "",
            "APPLE_PASSWORD": "   ",
            "APPLE_SIGNING_IDENTITY": "",
            "TAURI_SIGNING_PRIVATE_KEY": "",
            "PATH": "/usr/bin",
        }
        for plat in ("darwin", "linux"):
            with self.subTest(plat), mock.patch.object(self.build.sys, "platform", plat):
                with self.build.apple_signing_env(raw) as env:
                    self.assertEqual(env, {"APPLE_API_KEY": "KEY1234567", "PATH": "/usr/bin"})

    def test_notary_timeout_resumes_same_submission_for_app_and_dmg(self):
        wrapper = helpers.ROOT / "tools/installers/macos/xcrun"
        main = runpy.run_path(str(wrapper))["main"]
        auth = ["--key", "/test.p8", "--key-id", "K", "--issuer", "I"]
        for target in ("The Harness.zip", "The Harness.dmg"):
            with self.subTest(target):
                submit = ["notarytool", "submit", target, "--output-format", "json", "--wait", *auth]
                responses = [
                    subprocess.CompletedProcess([], 0, '{"id":"sub-1","message":"Uploaded"}', ""),
                    subprocess.CompletedProcess([], 1, "", 'Code=-1001 "The request timed out."'),
                    subprocess.CompletedProcess([], 1, "", "Error Domain=NSURLErrorDomain Code=-1009"),
                    subprocess.CompletedProcess([], 0, '{"id":"sub-1","status":"Accepted"}', ""),
                ]
                with mock.patch("subprocess.run", side_effect=responses) as run, mock.patch("time.sleep"), \
                        mock.patch("builtins.print") as output:
                    self.assertEqual(main(submit), 0)
                calls = [call.args[0] for call in run.call_args_list]
                self.assertNotIn("--wait", calls[0])
                self.assertEqual(calls[1:], [["/usr/bin/xcrun", "notarytool", "wait", "sub-1",
                                              "--output-format", "json", *auth]] * 3)
                payload = json.loads(output.call_args.args[0])
                self.assertEqual((payload["id"], payload["status"]), ("sub-1", "Accepted"))
                self.assertIn("message", payload)  # Tauri's JSON contract

    def test_notary_wait_propagates_invalid_status_and_bounds_timeout_retries(self):
        main = runpy.run_path(str(helpers.ROOT / "tools/installers/macos/xcrun"))["main"]
        submit = ["notarytool", "submit", "app.zip", "--wait", "--output-format", "json"]
        uploaded = subprocess.CompletedProcess([], 0, '{"id":"sub-1","message":"Uploaded"}', "")
        invalid = subprocess.CompletedProcess([], 0, '{"id":"sub-1","status":"Invalid"}', "")
        with mock.patch("subprocess.run", side_effect=[uploaded, invalid]), mock.patch("builtins.print") as output:
            self.assertEqual(main(submit), 0)
            self.assertEqual(json.loads(output.call_args.args[0])["status"], "Invalid")
        for error, attempts in (("Code=-1001", 4),
                                ('Error Domain=NSURLErrorDomain Code=-1009 "The Internet connection appears to be offline."', 4),
                                ("Unauthorized", 1)):
            failure = subprocess.CompletedProcess([], 1, "", error)
            with self.subTest(error), mock.patch("time.sleep"), mock.patch("builtins.print") as output, \
                    mock.patch("subprocess.run", side_effect=[uploaded] + [failure] * attempts) as run:
                self.assertEqual(main(submit), 1)
                self.assertEqual(run.call_count, attempts + 1)
                self.assertIn("sub-1", output.call_args.args[0])

    def test_notarytool_auth_and_notarize_mac_bundles_handles_team_individual_and_errors(self):
        # Team key (with issuer)
        self.assertEqual(
            self.build.notarytool_auth({"APPLE_API_KEY": "K1", "APPLE_API_ISSUER": "ISS", "APPLE_API_KEY_PATH": "/k.p8"}),
            ["--key", "/k.p8", "--key-id", "K1", "--issuer", "ISS"],
        )
        # Individual key (without issuer)
        self.assertEqual(
            self.build.notarytool_auth({"APPLE_API_KEY": "K1", "APPLE_API_KEY_PATH": "/k.p8"}),
            ["--key", "/k.p8", "--key-id", "K1"],
        )
        # Apple ID fallback
        self.assertEqual(
            self.build.notarytool_auth({"APPLE_ID": "a@b.c", "APPLE_PASSWORD": "pw", "APPLE_TEAM_ID": "T1"}),
            ["--apple-id", "a@b.c", "--password", "pw", "--team-id", "T1"],
        )
        self.assertEqual(self.build.notarytool_auth({}), [])

        with tempfile.TemporaryDirectory() as folder:
            bundle = Path(folder)
            app = bundle / "macos" / "The Harness.app"
            app.mkdir(parents=True)
            dmg = bundle / "dmg" / "The Harness_0.88.0_aarch64.dmg"
            dmg.parent.mkdir(parents=True)
            dmg.write_bytes(b"dmg")

            env = {"APPLE_SIGNING_IDENTITY": "Developer ID Application: Test (TEAM)",
                   "APPLE_API_KEY": "K1", "APPLE_API_ISSUER": "ISS", "APPLE_API_KEY_PATH": "/k.p8"}

            # .app already stapled by Tauri (validate rc=0); .dmg not yet stapled (validate rc=65 -> submit + staple)
            def fake_subproc(cmd, **kw):
                if cmd[:3] == ["xcrun", "stapler", "validate"]:
                    return mock.Mock(returncode=0 if cmd[3].endswith(".app") else 65, stdout="", stderr="")
                if cmd[:3] == ["xcrun", "notarytool", "submit"]:
                    return mock.Mock(returncode=0, stdout=json.dumps({"id": "sub-1", "status": "Accepted"}), stderr="")
                raise AssertionError(f"unexpected subprocess.run: {cmd}")

            stapled = []
            with mock.patch.object(self.build.subprocess, "run", side_effect=fake_subproc), \
                    mock.patch.object(self.build, "run", side_effect=lambda cmd, **kw: stapled.append(cmd)):
                self.build.notarize_mac_bundles(bundle, env)
            self.assertEqual(stapled, [["xcrun", "stapler", "staple", dmg], ["xcrun", "stapler", "validate", dmg]])

            # Rejection fetches notarytool log for diagnostics and raises SystemExit
            logged = []
            def fake_rejected(cmd, **kw):
                if cmd[:3] == ["xcrun", "stapler", "validate"]:
                    return mock.Mock(returncode=0 if cmd[3].endswith(".app") else 65, stdout="", stderr="")
                if cmd[:3] == ["xcrun", "notarytool", "submit"]:
                    return mock.Mock(returncode=0, stdout=json.dumps({"id": "bad-9", "status": "Invalid"}), stderr="")
                if cmd[:3] == ["xcrun", "notarytool", "log"]:
                    logged.append(cmd)
                    return mock.Mock(returncode=0, stdout='{"issues":[{"message":"unsigned"}]}', stderr="")
                raise AssertionError(f"unexpected subprocess.run: {cmd}")

            with mock.patch.object(self.build.subprocess, "run", side_effect=fake_rejected), \
                    self.assertRaises(SystemExit) as failed:
                self.build.notarize_mac_bundles(bundle, env)
            self.assertIn("notarization of The Harness_0.88.0_aarch64.dmg failed", str(failed.exception))
            self.assertEqual(len(logged), 1)
            self.assertEqual(logged[0][:4], ["xcrun", "notarytool", "log", "bad-9"])

    def test_checked_hash_precompilation_keeps_bundle_immutable_even_after_mtime_change(self):
        import subprocess

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            mod = root / "sample_sealed_mod.py"
            mod.write_text("VALUE = 42\n", encoding="utf-8")
            subprocess.run([sys.executable, "-m", "compileall", "-q", "-f", "--invalidation-mode", "checked-hash",
                            str(root)], check=True)
            before = {p.relative_to(root): (p.read_bytes(), p.stat().st_mtime_ns) for p in root.rglob("*") if p.is_file()}
            self.assertTrue(any(p.suffix == ".pyc" for p in before))
            # Shift source mtime forward (simulating copying .app into /Applications)
            st = mod.stat()
            os.utime(mod, ns=(st.st_atime_ns, st.st_mtime_ns + 60_000_000_000))
            subprocess.run([sys.executable, "-c", "import sample_sealed_mod; assert sample_sealed_mod.VALUE == 42"],
                           env={**os.environ, "PYTHONPATH": str(root)}, check=True)
            after_pycs = {p.relative_to(root): (p.read_bytes(), p.stat().st_mtime_ns)
                          for p in root.rglob("*.pyc") if p.is_file()}
            before_pycs = {k: v for k, v in before.items() if k.suffix == ".pyc"}
            self.assertEqual(after_pycs, before_pycs)


class LatestTests(unittest.TestCase):
    def test_the_dev_channels_update_file_names_its_own_signed_bundles(self):
        latest = tool("latest")
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            signed = ("The Harness Dev_0.87.0-dev.412_x64-setup.exe", "The Harness Dev_aarch64.app.tar.gz",
                      "The Harness Dev_0.87.0-dev.412_amd64.AppImage")
            for name in signed:
                (folder / name).write_bytes(b"bundle")
                (folder / f"{name}.sig").write_text(f"signature of {name}\n", encoding="utf-8")
            (folder / "The Harness Dev_0.87.0-dev.412_amd64.deb").write_bytes(b"unsigned")
            found = latest.latest("0.87.0-dev.412", folder, "https://example.test/releases/download/dev/",
                                  "The Harness Dev")
        self.assertEqual((found["version"], found["notes"]), ("0.87.0-dev.412", "The Harness Dev 0.87.0-dev.412"))
        self.assertEqual(set(found["platforms"]), {"windows-x86_64", "windows-x86_64-nsis", "darwin-aarch64",
                                                   "linux-x86_64", "linux-x86_64-appimage"})
        windows = found["platforms"]["windows-x86_64"]
        self.assertEqual(windows["url"],
                         "https://example.test/releases/download/dev/The.Harness.Dev_0.87.0-dev.412_x64-setup.exe")
        self.assertEqual(windows["signature"], "signature of The Harness Dev_0.87.0-dev.412_x64-setup.exe")


class PathLinkTests(unittest.TestCase):
    def test_a_dangling_junction_or_symlink_is_replaced_without_file_exists_error(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            old_target = root / "old"
            new_target = root / "new"
            old_target.mkdir()
            new_target.mkdir()
            link = root / "links" / "harness"
            link.parent.mkdir(parents=True)
            if os.name == "nt":
                import _winapi

                _winapi.CreateJunction(str(old_target), str(link))
                old_target.rmdir()
                self.assertFalse(link.exists())
                with mock.patch.object(Path, "symlink_to", side_effect=OSError("no symlink privilege")):
                    paths._link(new_target, link)
            else:
                link.symlink_to(old_target, target_is_directory=True)
                old_target.rmdir()
                self.assertFalse(link.exists())
                paths._link(new_target, link)
            self.assertEqual(link.resolve(), new_target.resolve())


if __name__ == "__main__":
    unittest.main()
