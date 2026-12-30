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

    def _server_with_platform(self, *, moments_dispatch=None, preview_fn=None):
        from types import SimpleNamespace

        return SimpleNamespace(
            platform=SimpleNamespace(
                moments=SimpleNamespace(legacy_dispatch=moments_dispatch or mock.Mock()),
                browser=SimpleNamespace(get_shared_preview=preview_fn or mock.Mock()),
            )
        )

    def test_missing_service_is_distinct_from_an_empty_timeline(self):
        self.assertEqual(self.api(self.server, {"viewer": "owner"}), {"available": False})
        with self.assertRaisesRegex(ValueError, "unavailable"):
            self.api(self.server, {"_write": True, "op": "like"})

    def test_reads_keep_active_partner_and_cursor_without_impersonation(self):
        read = mock.Mock(return_value={"ok": True, "moments": [], "unread_count": 0})
        srv = self._server_with_platform(moments_dispatch=read)
        query = {"identity": "blue", "viewer": "other", "before": "abc", "limit": "12"}
        self.assertIs(self.api(srv, query), read.return_value)
        read.assert_called_once()
        _principal, forwarded = read.call_args.args
        self.assertEqual(forwarded, {**query, "viewer": "owner"})
        self.assertEqual(query["viewer"], "other")

    def test_get_strings_cannot_be_misread_as_json_mutations(self):
        dispatch = mock.Mock()
        srv = self._server_with_platform(moments_dispatch=dispatch)
        for body in ({"op": "publish"}, {"_write": "true", "op": "like"},
                     {"_write": True, "op": "send"}, {"action": "publish"}):
            with self.assertRaises(ValueError):
                self.api(srv, body)
        dispatch.assert_not_called()

    def test_owner_operations_are_forwarded_once_no_automatic_say(self):
        for op, args in [
            ("publish", {"text": "one", "media": [], "source_ref": None}),
            ("like", {"moment_id": "b", "liked": False}),
            ("comment", {"moment_id": "b", "text": "two"}),
            ("mark_read", {"moment_ids": ["a", "b"]}),
            ("open_dm", {"moment_id": "b"}),
        ]:
            relay = mock.Mock(return_value={"ok": True, "chat_id": "main", "source_moment_id": "b"})
            srv = self._server_with_platform(moments_dispatch=relay)
            with self.subTest(op=op):
                body = {"_write": True, "op": op, "actor_id": "other", **args}
                self.assertIs(self.api(srv, body), relay.return_value)
                relay.assert_called_once()
                _principal, forwarded = relay.call_args.args
                self.assertEqual(forwarded, {"op": op, "actor_id": "owner", **args})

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

    def preview(self, server=None, **query):
        payload, mime, headers = host.api["artifact-preview"](server if server is not None else self.server, query)
        self.assertEqual(mime, "application/json; charset=utf-8")
        self.assertIn(("X-Content-Type-Options", "nosniff"), headers)
        return json.loads(payload)

    def test_preview_accepts_only_one_opaque_source_no_path_or_action(self):
        lookup = mock.Mock()
        srv = self._server_with_platform(preview_fn=lookup)
        for bad in ({}, {"uri": "file:///profile"}, {"moment_id": "m", "message_id": "b"},
                    {"message_id": None}, {"message_id": ["b"]}, {"message_id": "../draft"},
                    {"message_id": "seq:13"}, {"message_id": "pending:local"},
                    {"message_id": "C:/foo"}, {"moment_id": "x", "uri": "file:///test"},
                    {"message_id": "b", "action": "open_local"}, {"moment_id": "   "}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.preview(srv, **bad)
        lookup.assert_not_called()

    def test_preview_only_projects_bound_owner_snapshot_as_text(self):
        for kind in ("message", "moment"):
            key = kind + "_id"
            row = {"ok": True, "source_kind": kind, "source_id": "abc-23", "title": "<img>",
                   "text_excerpt": "<script>abc()</script>" + "x" * 2100,
                   "canonical_uri": "file:///private/a", "screenshot_uri": "file:///private/b",
                   "opened_by_agent": False, "html": "<iframe>", "content_path": "secret"}
            action = mock.Mock(return_value=row)
            srv = self._server_with_platform(preview_fn=action)
            with self.subTest(kind=kind):
                got = self.preview(srv, viewer="peer", **{key: row["source_id"]})
                action.assert_called_once()
                _principal = action.call_args.args[0]
                self.assertEqual(_principal.participant_id, "owner")
                self.assertEqual(action.call_args.kwargs, {key: row["source_id"]})
                self.assertTrue(got["ok"])
                self.assertEqual(got["text_excerpt"], row["text_excerpt"][:2000])
                self.assertEqual(got["title"], row["title"])
                self.assertNotIn("html", got)
                self.assertNotIn("content_path", got)
                self.assertNotIn("canonical_uri", got)
                self.assertNotIn("screenshot_uri", got)
                self.assertFalse(got["opened_by_agent"])

    def test_missing_or_denied_preview_never_exposes_stale_content(self):
        self.assertFalse(self.preview(moment_id="m")["available"])
        for result in ({"ok": False, "error": "browser_object_unavailable"},
                       {"ok": False, "error": "secret", "text_excerpt": "secret"},
                       {"ok": True, "source_kind": "moment", "source_id": "other", "title": "secret"},
                       {"ok": True, "source_kind": "message", "source_id": "m", "title": "secret"}):
            srv = self._server_with_platform(preview_fn=mock.Mock(return_value=result))
            answer = self.preview(srv, moment_id="m")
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
