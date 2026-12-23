"""Product UI bridge contracts. No agent is run or substituted for an emergence verdict."""
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

import helpers

sys.path.insert(0, str(helpers.ROOT / "packages" / "app"))
from harness_app import host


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
            folder = Path(tmp).resolve() / "avatar" / "0.1.0-abc"
            runtime = folder / "runtime"
            runtime.mkdir(parents=True)
            with mock.patch.object(host.sdk, "packages", return_value=[mock.Mock(path=folder)], create=True) as found:
                found.return_value[0].name = "avatar"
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
        folder = Path(host.__file__).resolve().parent
        package = mock.Mock(path=folder)
        package.name = "avatar"
        with (
            mock.patch.object(host.sdk, "packages", return_value=[package], create=True),
            mock.patch.object(Path, "is_file", return_value=True),
            mock.patch.object(Path, "resolve", side_effect=[folder, folder.parent / name]),
            self.assertRaisesRegex(ValueError, "unavailable"),
        ):
            host.api[name](self.server, {})

    def preview(self, **query):
        payload, mime, headers = host.api["artifact-preview"](self.server, query)
        self.assertEqual(mime, "application/json; charset=utf-8")
        self.assertIn(("X-Content-Type-Options", "nosniff"), headers)
        return json.loads(payload)

    def test_preview_accepts_only_one_opaque_source_no_path_or_action(self):
        with mock.patch.object(host, "_agent") as lookup:
            for bad in ({}, {"uri": "file:///profile"}, {"moment_id": "m", "message_id": "b"},
                        {"message_id": None}, {"message_id": ["b"]}, {"message_id": "../draft"},
                        {"message_id": "seq:13"}, {"message_id": "pending:local"},
                        {"message_id": "C:/foo"}, {"moment_id": "x", "uri": "file:///test"},
                        {"message_id": "b", "action": "open_local"}, {"moment_id": "   "}):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    self.preview(**bad)
            lookup.assert_not_called()

    def test_preview_only_projects_bound_owner_snapshot_as_text(self):
        for kind in ("message", "moment"):
            key = kind + "_id"
            row = {"ok": True, "source_kind": kind, "source_id": "abc-23", "title": "<img>",
                   "text_excerpt": "<script>abc()</script>" + "x" * 2100,
                   "canonical_uri": "file:///private/a", "screenshot_uri": "file:///private/b",
                   "opened_by_agent": False, "html": "<iframe>", "content_path": "secret"}
            action = mock.Mock(return_value=row)
            with self.subTest(kind=kind), mock.patch.object(host, "_agent", return_value=action) as lookup:
                got = self.preview(viewer="peer", **{key: row["source_id"]})
                lookup.assert_called_once_with("artifact_preview")
                action.assert_called_once_with(self.server, {"viewer": "owner", key: row["source_id"]})
                self.assertTrue(got["ok"])
                self.assertEqual(got["text_excerpt"], row["text_excerpt"][:2000])
                self.assertEqual(got["title"], row["title"])
                self.assertNotIn("html", got)
                self.assertNotIn("content_path", got)
                self.assertNotIn("canonical_uri", got)
                self.assertNotIn("screenshot_uri", got)
                self.assertFalse(got["opened_by_agent"])

    def test_missing_or_denied_preview_never_exposes_stale_content(self):
        with mock.patch.object(host, "_agent", return_value=None):
            self.assertFalse(self.preview(moment_id="m")["available"])
        for result in ({"ok": False, "error": "browser_object_unavailable"},
                       {"ok": False, "error": "secret", "text_excerpt": "secret"},
                       {"ok": True, "source_kind": "moment", "source_id": "other", "title": "secret"},
                       {"ok": True, "source_kind": "message", "source_id": "m", "title": "secret"}):
            with mock.patch.object(host, "_agent", return_value=mock.Mock(return_value=result)):
                answer = self.preview(moment_id="m")
                self.assertFalse(answer["ok"])
                self.assertNotIn("secret", str(answer))
                if result.get("error") == "browser_object_unavailable":
                    self.assertFalse(answer["available"])

    def test_persona_preserves_public_avatar_metadata_only(self):
        with TemporaryDirectory() as tmp:
            public = {"iris_skin": {"id": "sample"}, "iris_mounts": [], "avatar_source": "generated"}
            row = {"id": "bot", "folder": tmp, "private": "not for display", **public}
            with mock.patch.object(host, "_identity_row", return_value=row):
                info = host.api["persona"](self.server, {"identity": "bot"})
                self.assertEqual({k: info.get(k) for k in public}, public)
                self.assertNotIn("private", info)
