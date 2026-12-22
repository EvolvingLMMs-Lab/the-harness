"""Product UI bridge contracts. No agent is run or substituted for an emergence verdict."""
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

import helpers

sys.path.insert(0, str(helpers.ROOT / "packages" / "app"))
from harness_app import host  # noqa: E402


class DesktopWorldApiTests(TestCase):
    def setUp(self):
        self.api = host.api["moments"]
        self.server = object()

    def test_missing_service_is_distinct_from_an_empty_timeline(self):
        with mock.patch.object(host, "_agent", return_value=None):
            self.assertEqual(self.api(self.server, {"viewer": "owner"}), {"available": False})
            with self.assertRaisesRegex(ValueError, "unavailable"):
                self.api(self.server, {"_write": True, "op": "like"})

    def test_reads_keep_active_partner_and_cursor_without_impersonation(self):
        read = mock.Mock(return_value={"ok": True, "moments": [], "unread_count": 0})
        with mock.patch.object(host, "_agent", return_value=read) as lookup:
            query = {"identity": "blue", "viewer": "other", "before": "abc", "limit": "12"}
            self.assertIs(self.api(self.server, query), read.return_value)
            lookup.assert_called_once_with("moments")
            read.assert_called_once_with(self.server, {**query, "viewer": "owner"})
            self.assertEqual(query["viewer"], "other")

    def test_get_strings_cannot_be_misread_as_json_mutations(self):
        with mock.patch.object(host, "_agent") as lookup:
            for body in ({"op": "publish"}, {"_write": "true", "op": "like"},
                         {"_write": True, "op": "send"}, {"action": "publish"}):
                with self.assertRaises(ValueError):
                    self.api(self.server, body)
            lookup.assert_not_called()

    def test_owner_operations_are_forwarded_once_no_automatic_say(self):
        for op, args in [
            ("publish", {"text": "one", "media": [], "source_ref": None}),
            ("like", {"moment_id": "b", "liked": False}),
            ("comment", {"moment_id": "b", "text": "two"}),
            ("mark_read", {"moment_ids": ["a", "b"]}),
            ("open_dm", {"moment_id": "b"}),
        ]:
            relay = mock.Mock(return_value={"ok": True, "chat_id": "main", "source_moment_id": "b"})
            with self.subTest(op=op), mock.patch.object(host, "_agent", return_value=relay) as lookup:
                body = {"_write": True, "op": op, "actor_id": "other", **args}
                self.assertIs(self.api(self.server, body), relay.return_value)
                lookup.assert_called_once_with("moments")
                relay.assert_called_once_with(self.server, {"op": op, "actor_id": "owner", **args})

    def test_only_named_runtime_modules_are_served_and_paths_cannot_be_changed(self):
        with TemporaryDirectory() as tmp:
            packages = Path(tmp) / "packages"
            runtime = packages / "avatar" / "runtime"
            runtime.mkdir(parents=True)
            source = packages / "app" / "harness_app" / "host.py"
            with mock.patch.object(host, "__file__", str(source)):
                for name in ("iris_projection_runtime.mjs", "embodiment_runtime.mjs"):
                    route = host.api[name]
                    with self.assertRaisesRegex(ValueError, "unavailable"):
                        route(self.server, {})
                    (runtime / name).write_bytes(name.encode())
                    data, mime, headers = route(self.server, {"path": "../arbitrary.js"})
                    self.assertEqual(data, name.encode())
                    self.assertTrue(mime.startswith("text/javascript"))
                    self.assertIn(("X-Content-Type-Options", "nosniff"), headers)
                self.assertNotIn("arbitrary.js", host.api)

    def test_runtime_redirected_outside_installed_package_is_unavailable(self):
        # Simulate a directory junction even on hosts without symlink privileges.
        name = "iris_projection_runtime.mjs"
        source = Path(host.__file__).resolve()
        other = source.parent / name
        with mock.patch.object(Path, "is_file", return_value=True), \
                mock.patch.object(Path, "resolve", side_effect=[source, other]):
            with self.assertRaisesRegex(ValueError, "unavailable"):
                host.api[name](self.server, {})
