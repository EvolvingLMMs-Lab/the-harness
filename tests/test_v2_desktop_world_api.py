"""Ghost Bot v2 M5: desktop live world_v2 projection, owner/moments sync, avatar_asset security,
and existing sessions/chats.db continuity tests (zero stubs, real WorldV2Runtime + real Chats)."""

from __future__ import annotations

import base64
from http import HTTPStatus
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from harness.sdk import Problem
from harness_agent import host as agent_host
from harness_agent.identity import presets as presets_mod
from harness_agent.memory import state as agent_state
from harness_agent.places.chats import Chats, MAIN
from harness_agent.runtime import world_runtime
from harness_agent.runtime.world_runtime import WorldV2Runtime
from harness_app import host as app_host


# Minimal valid 1x1 transparent PNG
_PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGBgAAAABQABpfZFQAAAAABJRU5ErkJggg=="
)
_PNG_1X1_B64 = base64.b64encode(_PNG_1X1).decode("ascii")


class _CaptureHandler:
    """Minimal HTTP handler stub capturing status, body, content-type, and headers from `_serve(handler)`."""

    def __init__(self) -> None:
        self.status = None
        self.body = b""
        self.content_type = ""
        self.headers = []

    def _send(self, status, body, content_type, headers=None):
        self.status = status
        self.body = body
        self.content_type = content_type
        self.headers = list(headers or [])


class _LiveLifeHarness:
    """Minimal real Life adapter backed by real Identity, real WorldV2Runtime, and real SQLite Chats."""

    def __init__(self, identity: agent_state.Identity, world_root: Path) -> None:
        self.identity = identity
        self.world_root = world_root
        self.world_v2 = WorldV2Runtime(root_dir=world_root, agent_id=identity.id)
        self.chats = Chats(identity)
        self.busy: set[str] = set()
        self.live: dict[str, dict] = {}
        self.approvals = SimpleNamespace(pending=lambda: [])

    def stopping(self, name: str) -> bool:
        return False

    def context(self, name: str) -> dict:
        return {"chat": name, "tokens": 0}

    def close(self) -> None:
        self.chats.close()


class _FakeService:
    def __init__(self, lives: dict[str, _LiveLifeHarness]) -> None:
        self.lives = lives

    def life(self, ident_id: str) -> _LiveLifeHarness:
        if ident_id not in self.lives:
            raise KeyError(f"no live identity {ident_id!r}")
        return self.lives[ident_id]


def _diy_counter_spec(object_id: str, owner: str) -> dict:
    return {
        "id": object_id,
        "kind": "diy.counter",
        "owner": owner,
        "vis": [owner],
        "cap": ["read", "reversible"],
        "payload": {"count": 0, "note": ""},
        "actions": {
            "bump": {
                "name": "bump",
                "effect": "reversible",
                "cost": 0.1,
                "code": (
                    "def run(state, args, ctx):\n"
                    "    payload = dict(state['payload'])\n"
                    "    step = int(args.get('step', 1))\n"
                    "    note = str(args.get('note', payload.get('note', '')))\n"
                    "    nxt = int(payload.get('count', 0)) + step\n"
                    "    return {\n"
                    "        'payload_patch': {'count': nxt, 'note': note},\n"
                    "        'state': 'ok',\n"
                    "        'result': {'count': nxt, 'note': note},\n"
                    "    }\n"
                ),
            },
        },
        "view": {
            "template": "card",
            "fields": [
                {"key": "count", "label": "Count"},
                {"key": "note", "label": "Note"},
            ],
            "actions": ["bump"],
        },
    }


def _wearable_spec(object_id: str, owner: str) -> dict:
    return {
        "id": object_id,
        "kind": "seed.wearable",
        "owner": owner,
        "vis": ["*"],
        "cap": ["read", "reversible"],
        "payload": {"anchor": "iris_lens", "geometry": {"tint": "amber"}, "equipped_on": None},
        "actions": {
            "equip": {
                "name": "equip",
                "effect": "reversible",
                "cost": 0.1,
                "code": (
                    "def run(state, args, ctx):\n"
                    "    target = str(args.get('target_entity_id') or '')\n"
                    "    return {'payload_patch': {'equipped_on': target}, 'refs': [target], 'state': 'ok', 'result': {'equipped_on': target}}\n"
                ),
            },
        },
        "view": {
            "template": "wearable",
            "fields": [{"key": "anchor", "label": "Anchor"}, {"key": "equipped_on", "label": "Worn by"}],
            "actions": ["equip"],
        },
    }


class TestV2DesktopWorldApi(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self._prev_home = os.environ.get("HARNESS_HOME")
        self._prev_data = os.environ.get("HARNESS_DATA")
        self._prev_cache = os.environ.get("HARNESS_CACHE")
        os.environ["HARNESS_HOME"] = str(self.tmp_path / "home")
        os.environ["HARNESS_DATA"] = str(self.tmp_path / "data")
        os.environ["HARNESS_CACHE"] = str(self.tmp_path / "cache")

        self.identity = agent_state.create("neon", display="Neon")
        agent_state.use("neon")
        self.world_root = self.tmp_path / "world_root"
        self.life = _LiveLifeHarness(self.identity, self.world_root)
        self.server = SimpleNamespace(background={"agent": _FakeService({"neon": self.life})})

    def tearDown(self) -> None:
        try:
            self.life.close()
        except Exception:
            pass
        with world_runtime._SHARED_LOCK:
            world_runtime._SHARED.clear()
        if self._prev_home is None:
            os.environ.pop("HARNESS_HOME", None)
        else:
            os.environ["HARNESS_HOME"] = self._prev_home
        if self._prev_data is None:
            os.environ.pop("HARNESS_DATA", None)
        else:
            os.environ["HARNESS_DATA"] = self._prev_data
        if self._prev_cache is None:
            os.environ.pop("HARNESS_CACHE", None)
        else:
            os.environ["HARNESS_CACHE"] = self._prev_cache
        self._tmp.cleanup()

    def test_world_v2_observe_list_diy_lifecycle_refusal_and_restart_persistence(self) -> None:
        # 1. observe & list_objects return live seeded world
        obs = agent_host.world_v2(self.server, {"identity": ["neon"], "op": ["observe"]})
        self.assertTrue(obs["ok"])
        self.assertEqual(obs["identity"], "neon")
        self.assertEqual(obs["agent_id"], "neon")
        self.assertGreaterEqual(len(obs["objects"]), 5)

        listed = agent_host.world_v2(self.server, {"identity": ["neon"], "op": ["list_objects"], "mounted_only": ["1"]})
        self.assertTrue(listed["ok"])
        ids = {obj["id"] for obj in listed["objects"]}
        self.assertIn("seed.moments_stream@neon", ids)
        self.assertIn("seed.web_feed@neon", ids)

        # 2. Invalid op raises ValueError
        with self.assertRaises(ValueError):
            agent_host.world_v2(self.server, {"identity": "neon", "op": "not_a_real_op"})

        # 3. DIY object create -> test -> mount -> invoke
        diy_id = "diy.desk_counter@neon"
        created = agent_host.world_v2(self.server, {
            "identity": "neon",
            "op": "create",
            "spec": _diy_counter_spec(diy_id, "neon"),
        })
        self.assertTrue(created["ok"])

        tested = agent_host.world_v2(self.server, {
            "identity": "neon",
            "op": "test",
            "object_id": diy_id,
            "test_cases": [
                {"action": "bump", "args": {"step": 2, "note": "probe"}, "expect_ok": True,
                 "expect_payload_subset": {"count": 2}},
            ],
        })
        self.assertTrue(tested["ok"])
        self.assertTrue(tested.get("test_passed", tested["ok"]))

        mounted = agent_host.world_v2(self.server, {
            "identity": "neon",
            "op": "mount",
            "object_id": diy_id,
        })
        self.assertTrue(mounted["ok"])

        invoked = agent_host.world_v2(self.server, {
            "identity": "neon",
            "op": "invoke",
            "object_id": diy_id,
            "action": "bump",
            "args": {"step": 5, "note": "live-ui"},
        })
        self.assertTrue(invoked["ok"])
        self.assertEqual(invoked["result"], {"count": 5, "note": "live-ui"})

        # 4. Boundary refusal when requesting capability above ceiling
        refused = agent_host.world_v2(self.server, {
            "identity": "neon",
            "op": "invoke",
            "object_id": diy_id,
            "action": "bump",
            "args": {"step": 1},
            "allowed_cap": ["read", "reversible", "irreversible"],
        })
        self.assertFalse(refused["ok"])
        self.assertTrue(refused["refused"])
        self.assertTrue(refused["reason"])

        # 5. App proxy `/api/app/world_v2` routes cleanly to agent handler
        prev_agent = app_host._agent
        app_host._agent = lambda name: agent_host.api.get(name)
        try:
            proxied = app_host.world_v2(self.server, {"identity": ["neon"], "op": ["list_objects"]})
            self.assertTrue(proxied["ok"])
            diy_row = next(o for o in proxied["objects"] if o["id"] == diy_id)
            self.assertEqual(diy_row["payload"]["count"], 5)
            self.assertEqual(diy_row["payload"]["note"], "live-ui")
        finally:
            app_host._agent = prev_agent

        # 6. Process restart: clear in-memory shared cache and boot a fresh runtime on same root
        with world_runtime._SHARED_LOCK:
            world_runtime._SHARED.clear()
        self.life.world_v2 = WorldV2Runtime(root_dir=self.world_root, agent_id="neon")

        after_restart = agent_host.world_v2(self.server, {"identity": ["neon"], "op": ["list_objects"]})
        self.assertTrue(after_restart["ok"])
        restored = next(o for o in after_restart["objects"] if o["id"] == diy_id)
        self.assertEqual(restored["payload"]["count"], 5)
        self.assertEqual(restored["payload"]["note"], "live-ui")

    def test_owner_profile_and_app_proxy(self) -> None:
        initial = agent_host.owner(self.server, {})
        self.assertEqual(initial["id"], "_owner")
        self.assertEqual(initial["avatar_preset"], "shell-owner")
        self.assertFalse(initial["has_avatar"])

        saved = agent_host.owner(self.server, {
            "owner_name": "Sihan",
            "owner_bio": "Building Ghost Bot v2",
            "avatar_preset": "bean-neon",
            "avatar_png_b64": _PNG_1X1_B64,
        })
        self.assertEqual(saved["owner_name"], "Sihan")
        self.assertEqual(saved["owner_bio"], "Building Ghost Bot v2")
        self.assertTrue(saved["has_avatar"])
        self.assertTrue(saved["avatar_preset"].startswith("bean-neon@"))

        prev_agent = app_host._agent
        app_host._agent = lambda name: agent_host.api.get(name)
        try:
            loaded = app_host.owner(self.server, {})
            self.assertEqual(loaded["owner_name"], "Sihan")
            self.assertEqual(loaded["owner_bio"], "Building Ghost Bot v2")
            self.assertTrue(loaded["has_avatar"])
        finally:
            app_host._agent = prev_agent

        # Verify owner PNG is served via `/api/agent/avatar?identity=_owner`
        responder = agent_host.avatar(self.server, {"identity": ["_owner"]})
        cap = _CaptureHandler()
        responder(cap)
        self.assertEqual(cap.status, HTTPStatus.OK)
        self.assertEqual(cap.content_type, "image/png")
        self.assertEqual(cap.body, _PNG_1X1)

    def test_moments_bidirectional_sync_with_world_v2_and_restart_persistence(self) -> None:
        # 1. Post via `/api/agent/moments` -> writes moments.json AND seed.moments_stream@neon
        posted = agent_host.moments(self.server, {
            "identity": "neon",
            "action": "post",
            "author_kind": "agent",
            "author_id": "neon",
            "author_name": "Neon",
            "text": "Live world v2 moment",
            "image_b64": _PNG_1X1_B64,
            "location": "Workshop",
        })
        post_id = posted["post"]["id"]
        self.assertTrue(posted["world_v2_sync"]["ok"])
        self.assertEqual(posted["world_v2_sync"]["result"]["post_id"], post_id)

        # Verify media serving
        media_fn = agent_host.moments(self.server, {"media": [posted["post"]["media"]]})
        cap = _CaptureHandler()
        media_fn(cap)
        self.assertEqual(cap.status, HTTPStatus.OK)
        self.assertEqual(cap.content_type, "image/png")
        self.assertEqual(cap.body, _PNG_1X1)

        # 2. Like & comment sync into world_v2 reactions
        liked = agent_host.moments(self.server, {
            "identity": "neon",
            "action": "like",
            "post_id": post_id,
            "actor_id": "owner",
            "actor_name": "Owner",
        })
        self.assertTrue(liked["liked"])
        self.assertTrue(liked["world_v2_sync"]["ok"])

        commented = agent_host.moments(self.server, {
            "identity": "neon",
            "action": "comment",
            "post_id": post_id,
            "author_id": "owner",
            "author_name": "Owner",
            "text": "Nice!",
        })
        self.assertEqual(commented["comment"]["text"], "Nice!")
        self.assertTrue(commented["world_v2_sync"]["ok"])

        # 3. Direct world_v2 publish_post also appears in GET /api/agent/moments
        direct = agent_host.world_v2(self.server, {
            "identity": "neon",
            "op": "invoke",
            "object_id": "seed.moments_stream@neon",
            "action": "publish_post",
            "args": {"post_id": "world-native-1", "text": "Direct from WorldV2Runtime"},
        })
        self.assertTrue(direct["ok"])

        # 4. Restart WorldV2Runtime and verify both posts & reactions persist bidirectionally
        with world_runtime._SHARED_LOCK:
            world_runtime._SHARED.clear()
        self.life.world_v2 = WorldV2Runtime(root_dir=self.world_root, agent_id="neon")

        listed = agent_host.moments(self.server, {"identity": ["neon"]})
        by_id = {p["id"]: p for p in listed["posts"]}
        self.assertIn(post_id, by_id)
        self.assertIn("world-native-1", by_id)
        self.assertEqual(by_id["world-native-1"]["text"], "Direct from WorldV2Runtime")
        self.assertIn("owner", by_id[post_id]["world_v2_reactions"]["like"])
        self.assertIn("owner", by_id[post_id]["world_v2_reactions"]["comment"])

        # 5. mark_read & delete
        wm = agent_host.moments(self.server, {"action": "mark_read", "author_id": "neon", "moment_id": post_id})
        self.assertEqual(wm["read_watermarks"]["neon"], post_id)
        deleted = agent_host.moments(self.server, {"action": "delete", "post_id": post_id})
        self.assertEqual(deleted["deleted"], post_id)

    def test_avatar_info_exposes_offline_ed25519_iris_skin_and_mounts(self) -> None:
        # Equip a wearable onto neon in world_v2
        wid = "wearable.amber_lens@neon"
        c_res = agent_host.world_v2(self.server, {"identity": "neon", "op": "create", "spec": _wearable_spec(wid, "neon")})
        self.assertTrue(c_res["ok"])
        t_res = agent_host.world_v2(self.server, {
            "identity": "neon",
            "op": "test",
            "object_id": wid,
            "test_cases": [{"action": "equip", "args": {"target_entity_id": "neon"}, "expect_ok": True}],
        })
        self.assertTrue(t_res["ok"])
        m_res = agent_host.world_v2(self.server, {"identity": "neon", "op": "mount", "object_id": wid})
        self.assertTrue(m_res["ok"])
        e_res = agent_host.world_v2(self.server, {
            "identity": "neon",
            "op": "invoke",
            "object_id": wid,
            "action": "equip",
            "args": {"target_entity_id": "neon"},
        })
        self.assertTrue(e_res["ok"])

        info = agent_host.avatar(self.server, {"identity": ["neon"], "info": ["1"]})
        self.assertEqual(info["identity"], "neon")
        skin = info["iris_skin"]
        self.assertEqual(len(skin["pubkey_hex"]), 64)
        self.assertEqual(len(skin["seed_hex"]), 64)
        self.assertEqual(len(skin["skin_hash"]), 64)
        self.assertIn("iris_genome", skin)
        self.assertEqual(len(skin["mounts"]), 1)
        self.assertEqual(skin["mounts"][0]["object_id"], wid)
        self.assertEqual(skin["mounts"][0]["anchor"], "iris_lens")

    def test_avatar_asset_serves_allowed_files_and_rejects_traversal(self) -> None:
        # 1. Valid JS module inside packages/avatar/runtime/
        fn = app_host.avatar_asset(self.server, {"path": ["runtime/embodiment_runtime.mjs"]})
        cap = _CaptureHandler()
        fn(cap)
        self.assertEqual(cap.status, HTTPStatus.OK)
        self.assertEqual(cap.content_type, "application/javascript; charset=utf-8")
        self.assertGreater(len(cap.body), 32)

        # 2. Missing file inside allowed packs/ returns clean 404 JSON
        missing_fn = app_host.avatar_asset(self.server, {"path": ["packs/iris-studio-v1/look/missing.json"]})
        cap404 = _CaptureHandler()
        missing_fn(cap404)
        self.assertEqual(cap404.status, HTTPStatus.NOT_FOUND)
        self.assertEqual(cap404.content_type, "application/json; charset=utf-8")
        self.assertIn("error", json.loads(cap404.body.decode("utf-8")))

        # 3. Path traversal & out-of-scope subdirs strictly rejected
        bad_paths = [
            "../package.toml",
            "runtime/../package.toml",
            "runtime/../../README.md",
            "packs/../../secret.txt",
            "schemas/body.protocol.schema.json",
            "/etc/passwd",
            "runtime\\body_runtime.js",
            "C:/Windows/win.ini",
            "",
        ]
        for bad in bad_paths:
            with self.subTest(bad=bad):
                with self.assertRaises(Problem):
                    app_host.avatar_asset(self.server, {"path": [bad]})

    def test_avatar_asset_rewrites_m3_esm_relative_imports_and_preserves_boundary(self) -> None:
        # Simulate M3C iris-studio-v1/look/*.mjs + M3B runtime/iris_projection_runtime.mjs layout
        fake_root = self.tmp_path / "avatar_pkg"
        look_dir = fake_root / "packs" / "iris-studio-v1" / "look"
        rt_dir = fake_root / "runtime"
        look_dir.mkdir(parents=True, exist_ok=True)
        rt_dir.mkdir(parents=True, exist_ok=True)

        (look_dir / "atlas.mjs").write_text("export const ATLAS_ID = 'atlas-natural-v7'\n", encoding="utf-8")
        (look_dir / "field.mjs").write_text("import { ATLAS_ID } from './atlas.mjs'\nexport const FIELD = ATLAS_ID\n", encoding="utf-8")
        (look_dir / "paint.mjs").write_text("import { FIELD } from './field.mjs'\nexport const PAINT = FIELD\n", encoding="utf-8")
        (look_dir / "seeds.mjs").write_text("export const SEEDS = []\n", encoding="utf-8")
        (look_dir / "portrait.mjs").write_text(
            "import { PAINT } from './paint.mjs'\n"
            "import { SEEDS } from './seeds.mjs'\n"
            "import { evil } from '../../../../secret.mjs'\n"
            "export const mountSvg = () => `${PAINT}:${SEEDS.length}`\n",
            encoding="utf-8",
        )
        (rt_dir / "iris_projection_runtime.mjs").write_text(
            "import { mountSvg } from '../packs/iris-studio-v1/look/portrait.mjs'\n"
            "export function renderIrisSvg() { return `<svg>${mountSvg()}</svg>` }\n",
            encoding="utf-8",
        )

        prev_root = app_host._AVATAR_ASSET_ROOT
        app_host._AVATAR_ASSET_ROOT = fake_root
        try:
            # 1. All 5 look modules + runtime module serve as application/javascript; charset=utf-8
            for rel in (
                "packs/iris-studio-v1/look/atlas.mjs",
                "packs/iris-studio-v1/look/field.mjs",
                "packs/iris-studio-v1/look/paint.mjs",
                "packs/iris-studio-v1/look/portrait.mjs",
                "packs/iris-studio-v1/look/seeds.mjs",
                "runtime/iris_projection_runtime.mjs",
            ):
                cap = _CaptureHandler()
                app_host.avatar_asset(self.server, {"path": [rel], "token": ["tok-123"]})(cap)
                self.assertEqual(cap.status, HTTPStatus.OK, rel)
                self.assertEqual(cap.content_type, "application/javascript; charset=utf-8", rel)

            # 2. Same-directory relative imports rewrite to /api/app/avatar_asset?path=...&token=...
            cap_p = _CaptureHandler()
            app_host.avatar_asset(self.server, {"path": ["packs/iris-studio-v1/look/portrait.mjs"], "token": ["tok-123"]})(cap_p)
            body_p = cap_p.body.decode("utf-8")
            self.assertIn("/api/app/avatar_asset?path=packs%2Firis-studio-v1%2Flook%2Fpaint.mjs&token=tok-123", body_p)
            self.assertIn("/api/app/avatar_asset?path=packs%2Firis-studio-v1%2Flook%2Fseeds.mjs&token=tok-123", body_p)
            # Out-of-bounds relative import is NEVER rewritten to escape allowed subdirs
            self.assertNotIn("secret.mjs&", body_p)
            self.assertIn("from '../../../../secret.mjs'", body_p)

            # 3. Cross-subdir import from runtime/ -> ../packs/iris-studio-v1/look/portrait.mjs rewrites cleanly
            cap_rt = _CaptureHandler()
            app_host.avatar_asset(self.server, {"path": ["runtime/iris_projection_runtime.mjs"]})(cap_rt)
            body_rt = cap_rt.body.decode("utf-8")
            self.assertIn("/api/app/avatar_asset?path=packs%2Firis-studio-v1%2Flook%2Fportrait.mjs", body_rt)

            # 4. raw=1 returns unmodified source bytes
            cap_raw = _CaptureHandler()
            app_host.avatar_asset(self.server, {"path": ["packs/iris-studio-v1/look/field.mjs"], "raw": ["1"]})(cap_raw)
            self.assertIn("from './atlas.mjs'", cap_raw.body.decode("utf-8"))
        finally:
            app_host._AVATAR_ASSET_ROOT = prev_root

    def test_existing_sessions_chats_db_history_continuity(self) -> None:
        # Seed pre-existing conversation history directly in sessions/chats.db
        self.life.chats.record(MAIN, "user", text="Legacy history line 1")
        self.life.chats.record(MAIN, "reply", text="Legacy reply line 2")
        self.life.chats.close()

        # Re-open Chats on the exact same identity & sessions/chats.db (simulating upgrade/restart)
        self.life.chats = Chats(self.identity)
        db_path = self.identity.directory / "sessions" / "chats.db"
        self.assertTrue(db_path.is_file())

        chat_listing = agent_host.chats(self.server, {"identity": ["neon"]})
        self.assertTrue(any(c["chat"] == MAIN for c in chat_listing["chats"]))

        transcript = agent_host.chat(self.server, {"identity": ["neon"], "chat": [MAIN]})
        texts = [r.get("text") for r in transcript["records"]]
        self.assertIn("Legacy history line 1", texts)
        self.assertIn("Legacy reply line 2", texts)

        # Append a new turn and verify continuity
        self.life.chats.record(MAIN, "user", text="Continued turn 3")
        after = agent_host.chat(self.server, {"identity": ["neon"], "chat": [MAIN]})
        after_texts = [r.get("text") for r in after["records"]]
        self.assertEqual(after_texts[-3:], ["Legacy history line 1", "Legacy reply line 2", "Continued turn 3"])


if __name__ == "__main__":
    unittest.main()
