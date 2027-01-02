"""Focused unit & integration tests for unified Showcase, Feeds/Browser, Tasks Board,
Moments legacy migration root + artifact_preview, and Search unification."""

from __future__ import annotations

import http.client
import json
import os
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
from unittest import TestCase, mock

import helpers  # noqa: F401

from harness.app_services import AppPlatform
from harness.host.acl import AclStore, ApprovalStore
from harness.host.auth import AuthStore, PERMISSIONS, Principal
from harness.host.http import Server as HostServer
from harness.host.tasks import TaskHandler, TaskHost
from harness_agent import host as agent_host
from harness_agent.memory.state import Identity
from harness_agent.places.commons import CommonsSpace
from harness_agent.runtime.life import Life


_PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _make_platform(data_root: Path, *, agents_root: Path | None = None) -> tuple[AppPlatform, Principal]:
    auth_db = data_root / "app" / "auth.sqlite3"
    auth = AuthStore(auth_db, bootstrap_admin_id="owner", bootstrap_admin_name="Owner")
    acl = AclStore(auth_db)
    approvals = ApprovalStore(auth_db, acl_store=acl)
    auth.ensure_bootstrap_admin()
    plat = AppPlatform(
        data_root,
        auth=auth,
        acl=acl,
        approvals=approvals,
        bootstrap_admin_id="owner",
        agents_root=agents_root,
    )
    owner = Principal(
        participant_id="owner",
        display_name="Owner",
        permissions=frozenset(PERMISSIONS),
        token_id="test-owner",
    )
    return plat, owner


def _http_json(port: int, method: str, path: str, *, token: str, body: dict | None = None) -> tuple[int, dict]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10.0)
    headers = {"Authorization": f"Bearer {token}"}
    raw = None
    if body is not None:
        raw = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    try:
        conn.request(method, path, body=raw, headers=headers)
        resp = conn.getresponse()
        data = resp.read().decode("utf-8", errors="replace")
        return resp.status, (json.loads(data) if data.strip() else {})
    finally:
        conn.close()


class UnifiedShowcaseFeedsTasksMomentsSearchTests(TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.home_root = Path(self.tmp.name) / "home"
        self.data_root = Path(self.tmp.name) / "data"
        self.home_root.mkdir(parents=True, exist_ok=True)
        self.data_root.mkdir(parents=True, exist_ok=True)
        self.env = mock.patch.dict(
            os.environ,
            {"HARNESS_HOME": str(self.home_root), "HARNESS_DATA": str(self.data_root)},
        )
        self.env.start()
        self.closables: list = []

    def tearDown(self) -> None:
        for obj in reversed(self.closables):
            try:
                obj.close()
            except Exception:
                pass
        self.env.stop()
        self.tmp.cleanup()

    # ── 1. Showcase bridge ──

    def test_showcase_bridge_publish_read_comment_search_and_binary(self) -> None:
        agents_root = self.home_root / "agents"
        ident = Identity("neon", root=agents_root)
        # Seed a legacy showcase item before platform starts
        legacy_dir = ident.directory / "showcase"
        (legacy_dir / "items").mkdir(parents=True, exist_ok=True)
        (legacy_dir / "items" / "slegacy1-old.md").write_text("# Legacy Note\nOld starlight essay", encoding="utf-8")
        (legacy_dir / "index.json").write_text(
            json.dumps([
                {
                    "id": "slegacy1",
                    "title": "Legacy Starlight",
                    "summary": "Imported work",
                    "name": "old.md",
                    "file": "slegacy1-old.md",
                    "mime": "text/markdown",
                    "kind": "markdown",
                    "size": 32,
                    "tags": ["legacy"],
                    "created": 100.0,
                    "updated": 100.0,
                }
            ]),
            encoding="utf-8",
        )

        plat, owner = _make_platform(self.data_root, agents_root=agents_root)
        self.closables.append(plat)
        life = Life(ident, model=lambda *a, **k: SimpleNamespace(), platform=plat)
        self.closables.append(life)

        # Agent publishes a markdown creation -> immediately visible in platform.showcase & /api/search
        pub = life.showcase_action("main", {
            "op": "publish",
            "title": "Harbor Sketchbook",
            "summary": "Watercolor notes on twilight",
            "name": "harbor.md",
            "content": "# Harbor\nCobalt blue piers and lantern glow.",
            "tags": ["watercolor", "harbor"],
        })
        self.assertTrue(pub.get("ok"), pub)
        iid = pub["item"]["id"]
        self.assertEqual(pub["item"]["kind"], "markdown")
        self.assertEqual(pub["item"]["author_id"], "neon")

        plat_list = plat.showcase.list_items(owner)
        self.assertTrue(any(it["item_id"] == iid for it in plat_list["items"]))

        srch = plat.search.search(owner, "lantern glow", scopes="showcase")
        self.assertTrue(any(it["item_id"] == iid for it in srch["showcase"]))

        # Owner posts a comment on agent's showcase item AND publishes an owner item
        plat.showcase.add_comment(owner, iid, "Love the cobalt palette!")
        owner_item = plat.showcase.publish_item(
            owner,
            {"title": "Owner Blueprint", "summary": "Shared design", "body": "Specs here", "tags": ["design"]},
        )["item"]

        # Agent sees both items via op='list' and sees owner's comment via op='read'
        listed = life.showcase_action("main", {"op": "list"})
        listed_ids = {it["id"] for it in listed["items"]}
        self.assertIn(iid, listed_ids)
        self.assertIn(owner_item["item_id"], listed_ids)
        self.assertIn("leg_neon_slegacy1", listed_ids)

        detail = life.showcase_action("main", {"op": "read", "id": iid})
        self.assertIn("Cobalt blue piers", detail["item"]["content"])
        self.assertEqual(len(detail["item"]["comments"]), 1)
        self.assertEqual(detail["item"]["comments"][0]["text"], "Love the cobalt palette!")

        # Legacy item is readable by its legacy short id as well
        leg_detail = life.showcase_action("main", {"op": "read", "id": "slegacy1"})
        self.assertIn("Old starlight essay", leg_detail["item"]["content"])

        # Agent comments on owner's showcase item
        c_res = life.showcase_action("main", {"op": "comment", "id": owner_item["item_id"], "text": "Looks solid!"})
        self.assertTrue(c_res.get("ok"), c_res)
        owner_detail = plat.showcase.get_item(owner, owner_item["item_id"])["item"]
        self.assertEqual(owner_detail["comments"][0]["author_id"], "neon")

        # Agent updates own item in place (same item_id, preserves comments)
        upd = life.showcase_action("main", {
            "op": "publish",
            "id": iid,
            "title": "Harbor Sketchbook v2",
            "content": "# Harbor v2\nUpdated twilight sketch.",
            "name": "harbor.md",
        })
        self.assertTrue(upd.get("ok"), upd)
        self.assertEqual(upd["item"]["id"], iid)
        self.assertEqual(upd["item"]["title"], "Harbor Sketchbook v2")
        self.assertEqual(len(plat.showcase.get_item(owner, iid)["item"]["comments"]), 1)

        # Agent publishes a binary PNG from workspace and reads it back as base64
        png_path = ident.workspace_dir() / "dot.png"
        png_path.write_bytes(_PNG_BYTES)
        img_pub = life.showcase_action("main", {"op": "publish", "title": "Pixel Dot", "path": "dot.png"})
        self.assertTrue(img_pub.get("ok"), img_pub)
        self.assertEqual(img_pub["item"]["kind"], "image")
        img_read = life.showcase_action("main", {"op": "read", "id": img_pub["item"]["id"]})
        self.assertTrue(img_read["item"].get("content_b64"))

        # Agent removes own item -> soft-deleted in platform.showcase
        rm = life.showcase_action("main", {"op": "remove", "id": iid})
        self.assertTrue(rm.get("ok"), rm)
        self.assertFalse(any(it["item_id"] == iid for it in plat.showcase.list_items(owner)["items"]))

    # ── 2. Feeds / Browser bridge ──

    def test_feeds_browser_bridge_legacy_import_and_bidirectional_sync(self) -> None:
        agents_root = self.home_root / "agents"
        ident = Identity("watcher", root=agents_root)
        # Seed legacy personal feeds.json and legacy commons/feeds.json BEFORE platform init
        (ident.directory / "feeds.json").write_text(
            json.dumps({
                "feeds": [{
                    "id": "fold1",
                    "url": "https://legacy.example/rss.xml",
                    "title": "Legacy Personal Feed",
                    "seen_ids": ["li1"],
                    "items": [{"id": "li1", "title": "Migrated Entry", "link": "https://legacy.example/1", "summary": "Alpha summary"}],
                    "created": 50.0,
                    "last_checked": 60.0,
                }]
            }),
            encoding="utf-8",
        )
        commons_dir = self.home_root / "commons"
        commons_dir.mkdir(parents=True, exist_ok=True)
        (commons_dir / "feeds.json").write_text(
            json.dumps({
                "feeds": [{
                    "id": "fcom1",
                    "url": "https://shared.example/atom.xml",
                    "title": "Shared Commons Feed",
                    "seen_ids": ["sc1"],
                    "items": [{"id": "sc1", "title": "Shared Bulletin", "link": "https://shared.example/1", "summary": "Town square news"}],
                    "created": 70.0,
                    "last_checked": 80.0,
                }]
            }),
            encoding="utf-8",
        )

        plat, owner = _make_platform(self.data_root, agents_root=agents_root)
        self.closables.append(plat)

        # Verify legacy feeds.json imported cleanly into platform.sqlite3:browser_subscriptions
        agent_principal = Principal(
            participant_id="watcher",
            display_name="Watcher",
            permissions=frozenset(PERMISSIONS),
            token_id="t-watcher",
        )
        subs0 = plat.browser.list_subscriptions(agent_principal)["items"]
        self.assertEqual(len(subs0), 1)
        self.assertEqual(subs0[0]["url"], "https://legacy.example/rss.xml")
        self.assertEqual(subs0[0]["items"][0]["title"], "Migrated Entry")

        # Shared commons feed is imported under owner_id='commons' and searchable via /api/search
        srch_sub = plat.search.search(agent_principal, "Town square news", scopes="browser")
        self.assertTrue(any(h["url"] == "https://shared.example/atom.xml" for h in srch_sub["browser"]))

        # Inject deterministic fetcher on platform.browser; FeedWatch picks it up automatically!
        feed_ver = {"v": 1}

        def _fake_fetch(url: str) -> dict:
            if url == "https://live.example/rss.xml":
                items = "<item><guid>n1</guid><title>Issue One</title><link>https://live.example/1</link><description>First</description></item>"
                if feed_ver["v"] >= 2:
                    items = "<item><guid>n2</guid><title>Issue Two</title><link>https://live.example/2</link><description>Second</description></item>" + items
                xml = f"<rss version='2.0'><channel><title>Live RSS</title>{items}</channel></rss>"
                return {"url": url, "final_url": url, "mime": "application/rss+xml", "charset": "utf-8", "body": xml.encode("utf-8")}
            if url == "https://direct.example/rss.xml":
                xml = "<rss version='2.0'><channel><title>Direct Browser Sub</title><item><guid>d1</guid><title>Direct Entry</title><link>https://direct.example/1</link></item></channel></rss>"
                return {"url": url, "final_url": url, "mime": "application/rss+xml", "charset": "utf-8", "body": xml.encode("utf-8")}
            return {"url": url, "final_url": url, "mime": "text/plain", "charset": "utf-8", "body": b"ok"}

        plat.browser.set_fetcher(_fake_fetch)

        commons = CommonsSpace(commons_dir)
        commons.feeds.attach_platform(plat, owner_id="commons")
        self.closables.append(commons)
        life = Life(ident, model=lambda *a, **k: SimpleNamespace(), commons_space=commons, platform=plat)
        self.closables.append(life)

        # Agent subscribes via life.feeds -> appears immediately in platform.browser.list_subscriptions
        sub_res = life.feeds_action("main", {"op": "subscribe", "scope": "personal", "url": "https://live.example/rss.xml"})
        self.assertIn("subscribed", sub_res)
        live_sub_id = sub_res["subscribed"]["id"]
        plat_subs = plat.browser.list_subscriptions(agent_principal)["items"]
        self.assertTrue(any(s["sub_id"] == live_sub_id and s["url"] == "https://live.example/rss.xml" for s in plat_subs))

        # Poll delta via life.feeds updates browser_subscriptions and emits browser.subscription.updated
        ev_before = plat.events.latest_seq()
        feed_ver["v"] = 2
        polled = life.feeds_action("main", {"op": "poll", "scope": "personal", "id": live_sub_id})
        self.assertEqual(polled["count"], 1)
        self.assertEqual(polled["new_items"][0]["title"], "Issue Two")
        plat_after = {s["sub_id"]: s for s in plat.browser.list_subscriptions(agent_principal)["items"]}
        self.assertTrue(any(it["title"] == "Issue Two" for it in plat_after[live_sub_id]["items"]))
        evs = plat.events.poll(agent_principal, after=ev_before, topics="browser")["events"]
        self.assertTrue(any(e["type"] == "browser.subscription.updated" for e in evs))

        # Subscription added directly via platform.browser -> visible in life.feeds(op='list' & op='read')
        direct = plat.browser.add_subscription(agent_principal, "https://direct.example/rss.xml")["subscription"]
        listed = life.feeds_action("main", {"op": "list", "scope": "personal"})
        self.assertTrue(any(f["id"] == direct["sub_id"] for f in listed["feeds"]))
        read_direct = life.feeds_action("main", {"op": "read", "scope": "personal", "id": direct["sub_id"]})
        self.assertTrue(any(it["title"] == "Direct Entry" for it in read_direct["items"]))

        # Unsubscribe via life.feeds deletes from browser_subscriptions
        unsub = life.feeds_action("main", {"op": "unsubscribe", "scope": "personal", "id": live_sub_id})
        self.assertEqual(unsub["unsubscribed"], live_sub_id)
        self.assertFalse(any(s["sub_id"] == live_sub_id for s in plat.browser.list_subscriptions(agent_principal)["items"]))

        # Delete via platform.browser removes from life.feeds
        plat.browser.delete_subscription(agent_principal, direct["sub_id"])
        listed2 = life.feeds_action("main", {"op": "list", "scope": "personal"})
        self.assertFalse(any(f["id"] == direct["sub_id"] for f in listed2["feeds"]))

    # ── 3. Tasks Board bridge & post_tasks dispatch fix ──

    def test_tasks_board_bridge_list_claim_update_create_and_l4_isolation(self) -> None:
        agents_root = self.home_root / "agents"
        id_a = Identity("alice", root=agents_root)
        id_b = Identity("bob", root=agents_root)
        plat, owner = _make_platform(self.data_root, agents_root=agents_root)
        self.closables.append(plat)

        life_a = Life(id_a, model=lambda *a, **k: SimpleNamespace(), platform=plat)
        life_b = Life(id_b, model=lambda *a, **k: SimpleNamespace(), platform=plat)
        self.closables.extend([life_a, life_b])

        # Owner posts a public open task and an assignee_only private task for Alice
        t_pub = plat.tasks.create(owner, {
            "title": "Summarize changelog",
            "description": "Draft short release summary",
            "metadata": {"source": "board"},
        })["task"]
        t_priv = plat.tasks.create(owner, {
            "title": "Private audit for Alice",
            "description": "SECRET_ASSIGNEE_ONLY_DETAIL",
            "assignee_id": "alice",
            "metadata": {"visibility": "assignee_only"},
        })["task"]

        # Alice sees both in private main list & render_projection; Bob only sees public task
        list_a = life_a.task_board_action("main", {"op": "list"})
        ids_a = {t["task_id"] for t in list_a["tasks"]}
        self.assertIn(t_pub["task_id"], ids_a)
        self.assertIn(t_priv["task_id"], ids_a)
        rendered_a = life_a.task_board.render_projection(trust="private_owner")
        self.assertIn("Summarize changelog", rendered_a)
        self.assertIn("board_status=open", rendered_a)

        list_b = life_b.task_board_action("main", {"op": "list"})
        ids_b = {t["task_id"] for t in list_b["tasks"]}
        self.assertIn(t_pub["task_id"], ids_b)
        self.assertNotIn(t_priv["task_id"], ids_b)

        # Shared-room projection NEVER leaks assignee_only tasks
        shared_proj = life_a.task_board.project(trust="local_shared", room="lounge")
        self.assertFalse(any(t["task_id"] == t_priv["task_id"] for t in shared_proj))
        self.assertNotIn("SECRET_ASSIGNEE_ONLY_DETAIL", json.dumps(shared_proj))

        # Alice claims the public task via life.task(op='claim'); Bob hits CAS conflict
        c_a = life_a.task_board_action("main", {"op": "claim", "task_id": t_pub["task_id"]})
        self.assertTrue(c_a.get("ok"), c_a)
        self.assertEqual(c_a["task"]["status"], "claimed")
        self.assertEqual(c_a["task"]["assignee_id"], "alice")

        c_b = life_b.task_board_action("main", {"op": "claim", "task_id": t_pub["task_id"]})
        self.assertFalse(c_b.get("ok"))
        self.assertTrue(c_b.get("conflict"))

        # Alice updates progress and completes via life.task(op='update') without losing metadata
        u_a = life_a.task_board_action("main", {
            "op": "update",
            "task_id": t_pub["task_id"],
            "state": "completed",
            "last_progress": "summarized 12 PRs",
            "result_summary": "Changelog ready",
        })
        self.assertTrue(u_a.get("ok"), u_a)
        self.assertEqual(u_a["task"]["status"], "completed")
        self.assertEqual(u_a["task"]["result"], {"summary": "Changelog ready"})
        self.assertEqual(u_a["task"]["metadata"]["source"], "board")
        self.assertEqual(u_a["task"]["metadata"]["last_progress"], "summarized 12 PRs")

        # Alice creates & removes a platform task via life.task(op='create' / 'remove')
        created = life_a.task_board_action("main", {"op": "create", "title": "Follow-up task"})
        self.assertTrue(created.get("ok"), created)
        new_tid = created["task"]["task_id"]
        self.assertIsNotNone(plat.tasks.get_raw(new_tid))
        removed = life_a.task_board_action("main", {"op": "remove", "task_id": new_tid})
        self.assertTrue(removed.get("ok"), removed)
        self.assertIsNone(plat.tasks.get_raw(new_tid))

    def test_post_tasks_invalid_board_requests_do_not_launch_legacy_taskhost(self) -> None:
        class _TestTaskServer(HostServer):
            handler_class = TaskHandler

        srv = _TestTaskServer(("127.0.0.1", 0), self.data_root)
        fake_app = mock.Mock(spec=TaskHost)
        fake_app.start.return_value = "legacy-run-1"
        srv.app = fake_app
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        self.closables.append(SimpleNamespace(close=lambda: (srv.shutdown(), srv.server_close(), srv.platform.close())))
        port = srv.server_address[1]
        tok = srv.token

        # Invalid app_tasks payloads must return HTTP 400 and NEVER invoke TaskHost.start!
        for bad_body in (
            {},
            {"description": "missing title"},
            {"assignee_id": "alice"},
            {"title": "   "},
            {"title": "Bad cap", "target_ref": {"capability": "invalid_cap"}},
        ):
            st, res = _http_json(port, "POST", "/api/tasks", token=tok, body=bad_body)
            self.assertEqual(st, 400, (bad_body, res))
            fake_app.start.assert_not_called()

        # Valid app_tasks payload creates a board task (201) and does NOT invoke TaskHost.start
        st, created = _http_json(port, "POST", "/api/tasks", token=tok, body={"title": "Clean board task"})
        self.assertEqual(st, 201, created)
        self.assertEqual(created["task"]["title"], "Clean board task")
        fake_app.start.assert_not_called()

        # Explicit legacy TaskHost payload routes to TaskHost.start
        st, legacy = _http_json(port, "POST", "/api/tasks", token=tok, body={"text": "run python", "workspace": "none"})
        self.assertEqual(st, 200, legacy)
        self.assertEqual(legacy["run"], "legacy-run-1")
        fake_app.start.assert_called_once()

    # ── 4. Moments legacy migration root & /api/agent/artifact_preview ──

    def test_moments_legacy_migration_from_home_root_and_artifact_preview(self) -> None:
        agents_root = self.home_root / "agents"
        agents_root.mkdir(parents=True, exist_ok=True)
        # Put legacy moments under HARNESS_HOME/moments (NOT HARNESS_DATA/moments)
        home_moments = self.home_root / "moments"
        (home_moments / "media").mkdir(parents=True, exist_ok=True)
        (home_moments / "media" / "legacy_pic.png").write_bytes(_PNG_BYTES)
        (home_moments / "moments.json").write_text(
            json.dumps({
                "posts": [{
                    "id": "m_home_1",
                    "author_id": "owner",
                    "text": "Sunset from legacy home root",
                    "created_at": 1234.0,
                    "media": [{"kind": "image", "media_file": "legacy_pic.png"}],
                    "likes": [{"actor_id": "neon"}],
                    "comments": [{"id": "c1", "author_id": "neon", "text": "Great sky!"}],
                }]
            }),
            encoding="utf-8",
        )

        # Simulate pre-existing DB that already had migrated_moments="1" set with 0 rows from the old bug
        plat0, _ = _make_platform(self.data_root, agents_root=None)
        plat0.db.meta_set("migrated_moments", "1")
        plat0.db.meta_set("migrated_moments_v2", "0")
        plat0.close()

        plat, owner = _make_platform(self.data_root, agents_root=agents_root)
        self.closables.append(plat)

        feed = plat.moments.feed(owner)["items"]
        self.assertTrue(any(m["moment_id"] == "m_home_1" for m in feed))
        m_row = next(m for m in feed if m["moment_id"] == "m_home_1")
        self.assertEqual(m_row["text"], "Sunset from legacy home root")
        self.assertEqual(m_row["likes"], ["neon"])
        self.assertEqual(m_row["comments"][0]["text"], "Great sky!")

        # Legacy media fallback serves image from HARNESS_HOME/moments/media
        media = plat.moments.read_media("legacy_pic.png")
        self.assertIsNotNone(media)
        self.assertEqual(media[0], _PNG_BYTES)
        self.assertEqual(media[1], "image/png")

        # /api/agent/artifact_preview reads from server.platform.moments when available
        fake_server = SimpleNamespace(platform=plat, bootstrap_admin_id="owner")
        preview = agent_host.artifact_preview(fake_server, {"moment_id": "m_home_1"})
        self.assertTrue(preview.get("ok"), preview)
        self.assertEqual(preview["source_kind"], "moment")
        self.assertEqual(preview["source_id"], "m_home_1")
        self.assertIn("Sunset from legacy home root", preview["text_excerpt"])

    # ── 5. Search unification (no dropped migrated items) ──

    def test_search_covers_unified_tables_without_dropping_older_migrated_items(self) -> None:
        agents_root = self.home_root / "agents"
        agents_root.mkdir(parents=True, exist_ok=True)
        plat, owner = _make_platform(self.data_root, agents_root=agents_root)
        self.closables.append(plat)

        # Insert 215 moments & 215 showcase items where the oldest migrated row has the search needle
        with plat.db.transaction() as conn:
            conn.execute(
                "INSERT INTO moments (moment_id, author_id, text, created_at) VALUES (?, ?, ?, ?)",
                ("mom_old_migrated", "owner", "Ancient migrated lighthouse note", 1.0),
            )
            for i in range(215):
                conn.execute(
                    "INSERT INTO moments (moment_id, author_id, text, created_at) VALUES (?, ?, ?, ?)",
                    (f"mom_new_{i}", "owner", f"Newer filler post {i}", 1000.0 + i),
                )
            conn.execute(
                "INSERT INTO showcase_items "
                "(item_id, kind, author_id, title, summary, content_type, body, attachment_ids_json, tags_json, preview_meta_json, created_at, updated_at) "
                "VALUES (?, 'artifact', ?, ?, ?, 'text/markdown', ?, '[]', ?, '{}', ?, ?)",
                ("leg_neon_old1", "neon", "Ancient Compass", "Migrated piece", "Brass needle lore", '["cartography"]', 1.0, 1.0),
            )
            for i in range(215):
                conn.execute(
                    "INSERT INTO showcase_items "
                    "(item_id, kind, author_id, title, summary, content_type, body, attachment_ids_json, tags_json, preview_meta_json, created_at, updated_at) "
                    "VALUES (?, 'artifact', ?, ?, ?, 'text/markdown', ?, '[]', '[]', '{}', ?, ?)",
                    (f"sh_new_{i}", "neon", f"Filler item {i}", "", "filler body", 1000.0 + i, 1000.0 + i),
                )

        # Also add a comment match on a showcase item, an assignee_only task for bob, and a visible task
        plat.showcase.add_comment(owner, "sh_new_0", "UniqueCommentKeyword42")
        plat.tasks.create(owner, {"title": "Public Searchable Task", "description": "Visible everywhere"})
        plat.tasks.create(
            owner,
            {"title": "Secret Bob Task", "description": "HiddenNeedle99", "assignee_id": "bob", "metadata": {"visibility": "assignee_only"}},
        )

        # Older migrated moment beyond 200 newer rows is found
        s_mom = plat.search.search(owner, "lighthouse note", scopes="moments")
        self.assertTrue(any(m["moment_id"] == "mom_old_migrated" for m in s_mom["moments"]))

        # Older migrated showcase item beyond 200 newer rows is found (by body AND by tag)
        s_sh1 = plat.search.search(owner, "Brass needle lore", scopes="showcase")
        self.assertTrue(any(it["item_id"] == "leg_neon_old1" for it in s_sh1["showcase"]))
        s_sh2 = plat.search.search(owner, "cartography", scopes="showcase")
        self.assertTrue(any(it["item_id"] == "leg_neon_old1" for it in s_sh2["showcase"]))

        # Showcase comment text is searchable
        s_sh3 = plat.search.search(owner, "UniqueCommentKeyword42", scopes="showcase")
        self.assertTrue(any(it["item_id"] == "sh_new_0" for it in s_sh3["showcase"]))

        # Task visibility isolation is preserved in /api/search
        alice = Principal(
            participant_id="alice",
            display_name="Alice",
            permissions=frozenset({"search.self", "tasks.use"}),
            token_id="t-alice",
        )
        s_tsk_alice = plat.search.search(alice, "HiddenNeedle99", scopes="tasks")
        self.assertEqual(s_tsk_alice["tasks"], [])
        s_tsk_pub = plat.search.search(alice, "Public Searchable Task", scopes="tasks")
        self.assertEqual(len(s_tsk_pub["tasks"]), 1)
