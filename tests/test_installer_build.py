"""The installers' build (tools/installers/build.py) on macOS: which files of the bundled Python
are Mach-O and how each is signed, the keychain a CI certificate goes into and out of, the order
of a signed build; and the bytecode compiled at build time, so that an installed app writes
nothing into its own folder (which a signature seals)."""
import base64
import contextlib
import importlib.util
import io
import os
from pathlib import Path
import plistlib
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

import helpers


def tool(name):
    spec = importlib.util.spec_from_file_location(f"installers_{name}", helpers.ROOT / "tools" / "installers" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ARM64 = 0x0100000C


def thin(kind: int) -> bytes:
    """A 64-bit little-endian Mach-O header of file type `kind`."""
    return b"\xcf\xfa\xed\xfe" + struct.pack("<iiI", ARM64, 0, kind) + bytes(16)


def universal(kind: int, magic=b"\xca\xfe\xba\xbe") -> bytes:
    """A universal file with one architecture at 4096, of file type `kind`."""
    width = 8 if magic == b"\xca\xfe\xba\xbf" else 4
    arch = struct.pack(">ii", ARM64, 0) + (4096).to_bytes(width, "big") + (64).to_bytes(width, "big") + struct.pack(">I", 14)
    head = magic + struct.pack(">I", 1) + arch
    return head + bytes(4096 - len(head)) + thin(kind)


class Build(unittest.TestCase):
    def setUp(self):
        self.build = tool("build")
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def write(self, relative: str, data: bytes) -> Path:
        path = self.folder / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path


class MachOTests(Build):
    def test_the_type_of_thin_and_universal_files_and_nothing_else(self):
        cases = {
            "python3.12": (thin(2), 2), "libpython3.12.dylib": (thin(6), 6), "_dbm.so": (thin(8), 8),
            "fat-python": (universal(2), 2), "fat64-lib": (universal(6, b"\xca\xfe\xba\xbf"), 6),
            # a Java class shares the universal magic: minor 0, major 61
            "Probe.class": (b"\xca\xfe\xba\xbe" + struct.pack(">HH", 0, 61) + bytes(32), None),
            "os.py": (b"import sys\n", None), "short": (b"\xcf\xfa\xed\xfe", None), "empty": (b"", None),
        }
        for name, (data, kind) in cases.items():
            with self.subTest(name):
                self.assertEqual(self.build.mach_o(self.write(name, data)), kind)

    def test_a_link_is_not_signed_through_its_name(self):
        target = self.write("python3.12", thin(2))
        (self.folder / "python3").symlink_to(target.name)
        self.assertIsNone(self.build.mach_o(self.folder / "python3"))
        self.assertIsNone(self.build.mach_o(self.folder / "missing"))


class SignRuntimeTests(Build):
    def setUp(self):
        super().setUp()
        self.write("python/bin/python3.12", thin(2))
        (self.folder / "python/bin/python3").symlink_to("python3.12")
        self.write("python/lib/libpython3.12.dylib", thin(6))
        self.write("python/lib/python3.12/lib-dynload/_dbm.cpython-312-darwin.so", thin(8))
        self.write("python/lib/python3.12/os.py", b"import sys\n")
        self.write("python/lib/itcl4.3.8/libitclstub.a", b"!<arch>\n")
        self.write("bin/the-harness", b"#!/bin/sh\nexec python3 -m harness\n")
        self.commands = []
        for patch in (mock.patch.object(self.build, "RUNTIME", self.folder),
                      mock.patch.object(self.build, "run", lambda command, **_: self.commands.append(list(command)))):
            patch.start()
            self.addCleanup(patch.stop)

    def test_libraries_first_then_the_python_with_its_entitlements(self):
        signed = self.build.sign_runtime("Developer ID Application: Someone (TEAM123456)")
        libraries = [self.folder / "python/lib/libpython3.12.dylib",
                     self.folder / "python/lib/python3.12/lib-dynload/_dbm.cpython-312-darwin.so"]
        python = [self.folder / "python/bin/python3.12"]
        self.assertEqual(signed, libraries + python)
        first, second = self.commands
        flags = ["codesign", "--force", "--timestamp", "--options", "runtime",
                 "--sign", "Developer ID Application: Someone (TEAM123456)"]
        self.assertEqual(first, [*flags, *libraries])
        self.assertEqual(second, [*flags, "--entitlements", self.build.ENTITLEMENTS, *python])

    def test_an_ad_hoc_signature_takes_no_timestamp(self):
        self.build.sign_runtime("-")
        for command in self.commands:
            self.assertIn("--timestamp=none", command)
            self.assertNotIn("--timestamp", command)

    def test_the_entitlements_are_the_one_exception_the_python_needs(self):
        # Third-party wheels (the environments', the skills') are signed by others: without this
        # the hardened runtime refuses to load them. Any further exception is a decision.
        with open(self.build.ENTITLEMENTS, "rb") as file:
            self.assertEqual(plistlib.load(file), {"com.apple.security.cs.disable-library-validation": True})


class FakeSecurity:
    """`security` as subprocess.run sees it: what it was asked, the search list it keeps."""

    def __init__(self, identities='  1) 0123ABCD "Developer ID Application: Someone (TEAM123456)"\n'):
        self.calls, self.identities = [], identities
        self.search = ["/Users/someone/Library/Keychains/login.keychain-db"]

    def __call__(self, argv, **_):
        argv = [str(word) for word in argv]
        self.calls.append(argv)
        out = ""
        if argv[1:] == ["list-keychains", "-d", "user"]:
            out = "".join(f'    "{path}"\n' for path in self.search)
        elif argv[1:4] == ["list-keychains", "-d", "user"] and "-s" in argv:
            self.search = argv[argv.index("-s") + 1:]
        elif argv[1] == "create-keychain":
            Path(argv[-1]).write_bytes(b"keychain")
        elif argv[1] == "delete-keychain":
            Path(argv[-1]).unlink()
        elif argv[1] == "find-identity":
            out = self.identities
        return subprocess.CompletedProcess(argv, 0, out, "")

    def asked(self, verb):
        return [call for call in self.calls if call[1] == verb]


class AppleSigningTests(Build):
    GIVEN = {"APPLE_CERTIFICATE": base64.b64encode(b"p12 bytes").decode(), "APPLE_CERTIFICATE_PASSWORD": " cert-pass",
             "APPLE_API_KEY": "KEY123", "APPLE_API_ISSUER": "issuer-id",
             "APPLE_API_PRIVATE_KEY": "-----BEGIN PRIVATE KEY-----\nsecret\n-----END PRIVATE KEY-----", "PATH": "/usr/bin"}

    def signing(self, environ, security=None):
        security = security or FakeSecurity()
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(sys, "platform", "darwin"))
        stack.enter_context(mock.patch.object(self.build.subprocess, "run", security))
        printed = io.StringIO()
        stack.enter_context(contextlib.redirect_stdout(printed))
        return stack, security, printed

    def test_without_an_identity_the_build_is_unsigned_and_tauri_sees_no_secret(self):
        with mock.patch.object(sys, "platform", "darwin"), self.build.apple_signing(dict(self.GIVEN, APPLE_CERTIFICATE="")) as (
                identity, environ):
            self.assertIsNone(identity)
            for name in ("APPLE_CERTIFICATE", "APPLE_CERTIFICATE_PASSWORD", "APPLE_API_PRIVATE_KEY"):
                self.assertNotIn(name, environ)
            self.assertEqual(environ["PATH"], "/usr/bin")

    def test_another_system_never_signs(self):
        with mock.patch.object(sys, "platform", "linux"), self.build.apple_signing(dict(self.GIVEN)) as (identity, environ):
            self.assertIsNone(identity)
            self.assertNotIn("APPLE_CERTIFICATE", environ)

    def test_a_ci_certificate_lives_in_a_keychain_of_the_builds_own_for_the_build_only(self):
        stack, security, printed = self.signing(self.GIVEN)
        with stack:
            with self.build.apple_signing(dict(self.GIVEN)) as (identity, environ):
                keychain = security.asked("create-keychain")[0][-1]
                during = list(security.search)
                key = Path(environ["APPLE_API_KEY_PATH"])
                self.assertEqual(key.read_text(encoding="utf-8").strip(), self.GIVEN["APPLE_API_PRIVATE_KEY"])
                self.assertEqual(key.stat().st_mode & 0o777, 0o600)
        self.assertEqual(identity, "Developer ID Application: Someone (TEAM123456)")
        # Tauri gets the identity and the key's file, never the certificate or the key's text
        self.assertEqual(environ["APPLE_SIGNING_IDENTITY"], identity)
        for name in ("APPLE_CERTIFICATE", "APPLE_CERTIFICATE_PASSWORD", "APPLE_API_PRIVATE_KEY"):
            self.assertNotIn(name, environ)
        self.assertEqual(during, [keychain, "/Users/someone/Library/Keychains/login.keychain-db"])
        imported = security.asked("import")[0]
        self.assertEqual(imported[imported.index("-k") + 1], keychain)
        self.assertEqual(imported[imported.index("-P") + 1], " cert-pass", "a password is taken as it is")
        # afterwards: the search list as it was, the keychain and the key gone
        self.assertEqual(security.search, ["/Users/someone/Library/Keychains/login.keychain-db"])
        self.assertEqual(security.asked("delete-keychain")[0][-1], keychain)
        self.assertFalse(Path(keychain).exists())
        self.assertFalse(key.exists())
        password = security.asked("create-keychain")[0][3]
        for secret in ("cert-pass", password, "secret", self.GIVEN["APPLE_CERTIFICATE"]):
            self.assertNotIn(secret, printed.getvalue())

    def test_a_failed_build_still_takes_the_keychain_out(self):
        stack, security, _ = self.signing(self.GIVEN)
        with stack, self.assertRaises(RuntimeError):
            with self.build.apple_signing(dict(self.GIVEN)):
                raise RuntimeError("tauri failed")
        self.assertEqual(security.search, ["/Users/someone/Library/Keychains/login.keychain-db"])
        self.assertEqual(len(security.asked("delete-keychain")), 1)

    def test_a_certificate_without_a_developer_id_is_refused(self):
        stack, security, _ = self.signing(self.GIVEN, FakeSecurity(identities="     0 valid identities found\n"))
        with stack, self.assertRaises(SystemExit) as refused:
            with self.build.apple_signing(dict(self.GIVEN)):
                self.fail("signed with no identity")
        self.assertIn("Developer ID Application", str(refused.exception))
        self.assertEqual(len(security.asked("delete-keychain")), 1)

    def test_an_identity_in_the_keychain_needs_no_import(self):
        given = {"APPLE_SIGNING_IDENTITY": "Developer ID Application: Someone (TEAM123456)", "PATH": "/usr/bin"}
        stack, security, _ = self.signing(given)
        with stack, self.build.apple_signing(given) as (identity, environ):
            self.assertEqual(identity, given["APPLE_SIGNING_IDENTITY"])
            self.assertNotIn("APPLE_API_KEY_PATH", environ)
        self.assertEqual(security.calls, [])

    def test_a_signed_build_without_an_app_is_refused(self):
        (self.folder / "macos").mkdir()
        with self.assertRaises(SystemExit):
            self.build.check_signature(self.folder, {})

    def test_notarization_is_asked_with_an_api_key_or_an_apple_id(self):
        self.assertTrue(self.build.notarizes({"APPLE_API_KEY": "K", "APPLE_API_ISSUER": "I"}))
        self.assertTrue(self.build.notarizes({"APPLE_ID": "a@b", "APPLE_PASSWORD": "p"}))
        self.assertFalse(self.build.notarizes({"APPLE_API_KEY": "K"}))
        self.assertFalse(self.build.notarizes({}))


class SignedBuildTests(Build):
    def run_main(self, identity):
        steps, environ = [], {"APPLE_SIGNING_IDENTITY": identity or "", "PATH": "/usr/bin"}

        @contextlib.contextmanager
        def signing():
            yield identity, environ

        patches = {
            "stage": lambda *a: steps.append("stage"),
            "apple_signing": signing,
            "sign_runtime": lambda who: steps.append(("sign_runtime", who)),
            "tauri": lambda *a: steps.append(("tauri", a[-1])) or self.folder,
            "check_signature": lambda bundle, given: steps.append(("check_signature", given)),
            "name_mac_update": lambda *a: steps.append("name_mac_update"),
        }
        with contextlib.ExitStack() as stack:
            for name, value in patches.items():
                stack.enter_context(mock.patch.object(self.build, name, value))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            self.assertEqual(self.build.main(["--bundles", "app"]), 0)
        return steps, environ

    def test_the_runtime_is_signed_before_tauri_signs_the_app_and_the_result_is_checked(self):
        steps, environ = self.run_main("Developer ID Application: Someone (TEAM123456)")
        self.assertEqual(steps, ["stage", ("sign_runtime", "Developer ID Application: Someone (TEAM123456)"),
                                 ("tauri", environ), ("check_signature", environ), "name_mac_update"])

    def test_an_unsigned_build_signs_and_checks_nothing(self):
        steps, environ = self.run_main(None)
        self.assertEqual(steps, ["stage", ("tauri", environ), "name_mac_update"])


class PrecompileTests(Build):
    def version(self):
        return "python" + ".".join(self.build.PYTHON.split(".")[:2])

    def test_the_library_is_pythons_own_on_each_system(self):
        with mock.patch.object(self.build, "RUNTIME", self.folder):
            self.assertEqual(self.build.library("x86_64-pc-windows-msvc"), self.folder / "python" / "Lib")
            for triple in ("aarch64-apple-darwin", "x86_64-unknown-linux-gnu"):
                self.assertEqual(self.build.library(triple), self.folder / "python" / "lib" / self.version())

    def test_the_runtime_is_compiled_last_once_everything_is_in_it(self):
        archive = self.folder / "python.tar.gz"
        with tarfile.open(archive, "w:gz") as tar:
            source = self.write("source/python/bin/python3", b"#!/bin/sh\n")
            tar.add(source, arcname="python/bin/python3")
        runtime = self.folder / "runtime"
        runtime.mkdir()
        steps = []
        pins = subprocess.CompletedProcess([], 0, "textual==1.0\n", "")
        with contextlib.ExitStack() as stack:
            for name, value in {"RUNTIME": runtime, "download": lambda triple: archive, "wheel": lambda: "harness.whl",
                                "run": lambda command, **_: steps.append(("run", *map(str, command[1:4]))),
                                "command": lambda *a: steps.append("command"),
                                "precompile": lambda *a: steps.append(("precompile", *a))}.items():
                stack.enter_context(mock.patch.object(self.build, name, value))
            stack.enter_context(mock.patch.object(self.build.subprocess, "run", lambda *a, **k: pins))
            self.build.stage("aarch64-apple-darwin", [])
        self.assertEqual(steps[-1], ("precompile", runtime / "python" / "bin" / "python3",
                                     runtime / "python" / "lib" / self.version()))
        self.assertIn("command", steps)
        self.assertEqual(len([step for step in steps if step[:3] == ("run", "-m", "pip")]), 2)

    def test_an_installed_runtime_writes_no_bytecode_into_its_own_folder(self):
        lib = self.folder / "python" / "lib"
        self.write("python/lib/probe_module.py", b"VALUE = 1\n")
        self.write("python/lib/probe_package/__init__.py", b"from . import inner\n")
        self.write("python/lib/probe_package/inner.py", b"VALUE = 2\n")
        with contextlib.redirect_stdout(io.StringIO()):
            self.build.precompile(Path(sys.executable), lib)
        compiled = sorted(lib.rglob("*.pyc"))
        self.assertEqual(len(compiled), 3)
        for pyc in compiled:
            # flags 0b11: validated by the source's hash (checked), not by its modification time
            self.assertEqual(int.from_bytes(pyc.read_bytes()[4:8], "little"), 0b11, pyc.name)

        # the source's time changes, as copying may change it: the bytecode still holds
        for source in lib.rglob("*.py"):
            os.utime(source, (1, 1))
        before = {path: path.stat().st_mtime_ns for path in self.folder.rglob("*")}
        environment = {key: value for key, value in os.environ.items() if not key.startswith("PYTHON")}
        subprocess.run([sys.executable, "-c", "import probe_module, probe_package; assert probe_package.inner.VALUE == 2"],
                       cwd=lib, env=environment, check=True)
        after = {path: path.stat().st_mtime_ns for path in self.folder.rglob("*")}
        self.assertEqual(after, before, "the import wrote into the runtime's folder")


if __name__ == "__main__":
    unittest.main()
