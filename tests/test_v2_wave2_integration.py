"""Ghost Bot v2 Wave 2 Tier-3 zero-stub cross-object integration tests.

Wires ONLY real world objects and the real Wave 1 world kernel on real files and
subprocesses (no mocks, no preview stubs):
- ``SharedSubstrate`` + ``EventTopologyGraph`` + ``ObjectiveBroadcastField``
- ``TerminalWorldObject`` (W2C)
- ``BrowserWorldObject`` (W2B)
- ``AppWorldObject`` + ``MomentsStore`` + ``CommonsSpace`` (W2A)
- Real ``harness_agent.host.api["artifact_preview"]`` owner-locked bridge

Verifies the full closed loop across Terminal -> Browser -> App -> Host Preview ->
ETG -> OBF, boundary rejections with zero state mutation, exogenous event isolation,
and per-object empowerment calibration via ``action_key``.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[1]
for _sub in (
    "src",
    "packages/agent",
    "packages/app",
    "packages/avatar",
    "packages/browser",
    "packages/computer",
    "packages/external-agents",
    "packages/workspace",
    "tests",
):
    _p = str(REPO / _sub)
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness_agent import host as agent_host
from harness_agent.places.app_object import AppWorldObject
from harness_agent.places.browser_object import BrowserWorldObject
from harness_agent.places.commons import CommonsSpace
from harness_agent.places.event_topology import EventTopologyGraph
from harness_agent.places.moments import MomentsStore
from harness_agent.places.objective_broadcast import ObjectiveBroadcastField
from harness_agent.places.terminal_object import TerminalWorldObject
from harness_agent.places.world_substrate import (
    BoundaryViolationError,
    SharedSubstrate,
    write_follow_up_counts,
)

T0 = 1_800_000_000.0
WAKE = {"kind": "wake", "ref_id": "wake-w2-tier3"}
PY = sys.executable


class _Clock:
    def __init__(self, start: float = T0) -> None:
        self.t = start

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> float:
        self.t += seconds
        return self.t


class TestWave2CrossObjectIntegration(unittest.TestCase):
    """End-to-end Tier-3 closed loop over real Terminal, Browser, App, Host, ETG, and OBF."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.clock = _Clock()

        self.personal = self.root / "personal"
        self.personal.mkdir(parents=True, exist_ok=True)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.outside = self.root / "outside"
        self.outside.mkdir(parents=True, exist_ok=True)
        self.outside_secret = self.outside / "secret.html"
        self.outside_secret.write_text(
            "<html><head><title>Secret</title></head><body><p>OUTSIDE_SECRET_TOKEN_991</p></body></html>",
            encoding="utf-8",
        )

        self.substrate = SharedSubstrate(
            self.personal,
            mounted_roots=(self.workspace,),
            persist_dir=self.root / "world_state",
            clock=self.clock,
        )
        self.etg = EventTopologyGraph()
        self.obf = ObjectiveBroadcastField()
        self.substrate.subscribe(self.etg.ingest_event)
        self.substrate.subscribe(self.obf.ingest_event)

        self.commons = CommonsSpace(self.root / "commons", clock=self.clock)
        self.commons.register_member("neon", "Neon")
        self.commons.register_member("opus", "Opus")
        self.moments = MomentsStore(self.root / "moments", clock=self.clock)

        self.terminal = TerminalWorldObject(
            self.substrate,
            state_path=self.root / "world_state" / "terminal.json",
            clock=self.clock,
        )
        self.browser = BrowserWorldObject(
            self.substrate,
            state_path=self.root / "world_state" / "browser.json",
            content_dir=self.root / "world_state" / "pages",
            clock=self.clock,
        )
        self.app = AppWorldObject(
            substrate=self.substrate,
            persist_dir=self.root / "world_state" / "app_store",
            moments=self.moments,
            commons=self.commons,
            primary_agent_id="neon",
            clock=self.clock,
        )

        for obj in (self.terminal, self.browser, self.app):
            self.substrate.register_object(obj, caused_by=WAKE)
            self.obf.register_prior(obj.spec())

        self.server = SimpleNamespace(
            world_substrate=self.substrate,
            _w2a_app_object=self.app,
            _w2a_moments_store=self.moments,
            background={"agent": SimpleNamespace(get_commons=lambda: self.commons)},
        )

    def tearDown(self) -> None:
        self.terminal.close()
        self.commons.close()
        self._tmp.cleanup()

    def _disk_events(self) -> list[dict]:
        path = self.root / "world_state" / "events.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def test_terminal_browser_app_host_preview_etg_and_obf_closed_loop(self) -> None:
        # (a) Terminal creates demo.html inside the authorized workspace root and rejects escapes with 0 mutation.
        events_before_escape = len(self._disk_events())
        cmds_before_escape = self.terminal.view("neon")["commands_run"]
        with self.assertRaises((BoundaryViolationError, ValueError)):
            self.terminal.act(
                "neon",
                "write_file",
                {"path": str(self.outside / "pwn.html"), "content": "<p>escape</p>"},
                caused_by=WAKE,
            )
        with self.assertRaises((BoundaryViolationError, ValueError)):
            self.terminal.act(
                "neon",
                "run_command",
                {"argv": [PY, "-c", "open('pwn.txt', 'w').write('x')"], "cwd": str(self.outside)},
                caused_by=WAKE,
            )
        self.assertFalse((self.outside / "pwn.html").exists())
        self.assertFalse((self.outside / "pwn.txt").exists())
        self.assertEqual(len(self._disk_events()), events_before_escape)
        self.assertEqual(self.terminal.view("neon")["commands_run"], cmds_before_escape)

        html_body = (
            "<!doctype html><html><head><title>Wave 2 Demo</title>"
            "<script>alert('blocked')</script></head>"
            "<body><h1>Wave 2 Demo</h1><p>Real cross-object artifact content 42.</p></body></html>"
        )
        create_receipt = self.terminal.act(
            "neon",
            "run_command",
            {
                "argv": [
                    PY,
                    "-c",
                    f"import pathlib; pathlib.Path('demo.html').write_text({html_body!r}, encoding='utf-8')",
                ],
                "cwd": str(self.workspace),
            },
            caused_by=WAKE,
        )
        self.assertTrue(create_receipt.ok, create_receipt.error)
        created_uris = create_receipt.data["file_diff"]["created"]
        self.assertEqual(len(created_uris), 1)
        demo_uri = created_uris[0]
        self.assertEqual(demo_uri, self.substrate.resolve_uri(self.workspace / "demo.html").as_uri())

        # (c.1) App publishes a Moment referencing demo.html BEFORE Browser opens it, so opened_by_agent starts False.
        self.clock.advance(10.0)
        pub_receipt = self.substrate.invoke_object(
            "neon",
            "app",
            "publish_moment",
            {
                "text": "Built demo.html in the workspace.",
                "source_ref": str(self.workspace / "demo.html"),
            },
            target_ids=(demo_uri,),
            caused_by={"kind": "event", "ref_id": self._disk_events()[-1]["event_id"]},
        )
        self.assertTrue(pub_receipt.ok, pub_receipt.error)
        self.assertIs(pub_receipt.data["has_shared_artifact"], True)
        moment_id = pub_receipt.data["moment_id"]

        # Preview via real host.api["artifact_preview"] BEFORE agent opens demo.html in Browser -> opened_by_agent=False.
        ev_count_pre = len(self._disk_events())
        browser_view_pre = self.browser.view("owner")
        browser_hist_pre = list(self.browser._history)
        preview_before = agent_host.api["artifact_preview"](
            self.server,
            {"viewer": "spoofed_peer", "moment_id": moment_id},
        )
        self.assertTrue(preview_before["ok"], preview_before)
        self.assertIs(preview_before["opened_by_agent"], False)
        self.assertEqual(preview_before["canonical_uri"], demo_uri)
        self.assertIn("Real cross-object artifact content 42.", preview_before["text_excerpt"])
        self.assertNotIn("alert(", preview_before["text_excerpt"])
        self.assertEqual(preview_before["snapshot_mime"], "text/plain; charset=utf-8")
        self.assertEqual(len(self._disk_events()), ev_count_pre)
        self.assertEqual(self.browser.view("owner"), browser_view_pre)
        self.assertEqual(self.browser._history, browser_hist_pre)

        # (b) Browser opens the exact canonical file:// URI and rejects unauthorized out-of-root file://.
        self.clock.advance(15.0)
        escape_open = self.browser.act(
            "neon",
            "open_local",
            {"path": self.outside_secret.as_uri()},
            caused_by=WAKE,
        )
        self.assertFalse(escape_open.ok)
        self.assertEqual(self.browser.view("neon")["tabs"], [])

        open_receipt = self.browser.act(
            "neon",
            "open_local",
            {"path": demo_uri},
            caused_by={"kind": "event", "ref_id": self._disk_events()[-2]["event_id"]},
        )
        self.assertTrue(open_receipt.ok, open_receipt.error)
        self.assertEqual(open_receipt.data["canonical_uri"], demo_uri)
        self.assertIn("Real cross-object artifact content 42.", open_receipt.data["text_excerpt"])

        # After Browser opens demo.html, real host.api["artifact_preview"] reports opened_by_agent=True with 0 side effects.
        ev_count_post_open = len(self._disk_events())
        browser_view_post_open = self.browser.view("owner")
        browser_hist_post_open = list(self.browser._history)
        preview_after = agent_host.api["artifact_preview"](self.server, {"moment_id": moment_id})
        self.assertTrue(preview_after["ok"], preview_after)
        self.assertIs(preview_after["opened_by_agent"], True)
        self.assertEqual(len(self._disk_events()), ev_count_post_open)
        self.assertEqual(self.browser.view("owner"), browser_view_post_open)
        self.assertEqual(self.browser._history, browser_hist_post_open)

        # (c.2) App send_burst DM carrying has_shared_artifact=True, opaque msg-<12hex> IDs, and source_moment_id.
        self.clock.advance(20.0)
        burst_receipt = self.substrate.invoke_object(
            "neon",
            "app",
            "send_burst",
            {
                "chat_id": "main",
                "bubbles": ["Demo page is live.", "Open the preview card to inspect it."],
                "uris": [demo_uri],
                "source_moment_id": moment_id,
            },
            target_ids=(demo_uri, moment_id),
            caused_by={"kind": "event", "ref_id": self._disk_events()[-1]["event_id"]},
        )
        self.assertTrue(burst_receipt.ok, burst_receipt.error)
        self.assertIs(burst_receipt.data["has_shared_artifact"], True)
        self.assertEqual(burst_receipt.data["source_moment_id"], moment_id)
        bubbles = burst_receipt.data["bubbles"]
        self.assertEqual(len(bubbles), 2)
        for bubble in bubbles:
            self.assertRegex(bubble["id"], r"^msg-[0-9a-f]{12}$")
            self.assertIs(bubble["has_shared_artifact"], True)
            self.assertEqual(bubble["source_moment_id"], moment_id)

        # (d) Real host.api["artifact_preview"] works on second bubble ID with 0 side effects,
        # and strictly denies restricted peer-only rooms and outside-root shares with 0 bytes leaked.
        ev_count_dm = len(self._disk_events())
        browser_view_dm = self.browser.view("owner")
        dm_preview = agent_host.api["artifact_preview"](
            self.server,
            {"message_id": bubbles[1]["id"]},
        )
        self.assertTrue(dm_preview["ok"], dm_preview)
        self.assertEqual(dm_preview["source_kind"], "message")
        self.assertEqual(dm_preview["source_id"], bubbles[1]["id"])
        self.assertEqual(dm_preview["canonical_uri"], demo_uri)
        self.assertIs(dm_preview["opened_by_agent"], True)
        self.assertEqual(len(self._disk_events()), ev_count_dm)
        self.assertEqual(self.browser.view("owner"), browser_view_dm)

        # Restricted peer-only room share (owner excluded) must be denied.
        self.commons.create_room("secret-lab", "Secret Lab", creator_id="neon", members=["neon", "opus"])
        peer_burst = self.substrate.invoke_object(
            "neon",
            "app",
            "send_burst",
            {
                "chat_id": "room:secret-lab",
                "bubbles": ["Internal peer artifact"],
                "uris": [demo_uri],
            },
            caused_by=WAKE,
        )
        denied_room = agent_host.api["artifact_preview"](
            self.server,
            {"message_id": peer_burst.data["id"]},
        )
        self.assertFalse(denied_room["ok"])
        self.assertNotIn("Real cross-object artifact content 42.", json.dumps(denied_room))

        # Outside-root moment share must be denied with zero secret byte leakage.
        evil_ev = self.app.ingest_incoming_moment(
            sender_id="opus",
            text="Trying to leak outside secret",
            source_ref=self.outside_secret.as_uri(),
        )
        denied_outside = agent_host.api["artifact_preview"](
            self.server,
            {"moment_id": evil_ev.payload["moment_id"]},
        )
        self.assertFalse(denied_outside["ok"])
        self.assertNotIn("OUTSIDE_SECRET_TOKEN_991", json.dumps(denied_outside))

        # (c.3) Exogenous inbound message strictly emits object.exogenous with action="".
        self.clock.advance(25.0)
        exo_msg = self.app.ingest_incoming_message(
            sender_id="owner",
            text="Looks great, thanks!",
            chat_id="main",
            source_moment_id=moment_id,
        )
        self.assertEqual(exo_msg.kind, "object.exogenous")
        self.assertEqual(exo_msg.actor_id, "")
        self.assertEqual(exo_msg.action, "")
        self.assertEqual(exo_msg.caused_by["kind"], "exogenous")

        # (e) ETG records real cross-object ref edges (Terminal -> demo_uri, Browser -> demo_uri, App -> demo_uri)
        # AND structural edges (struct_links) across same-contact DM and Moments.
        now_t = self.clock()
        self.assertGreater(self.etg.channel_weights("terminal", demo_uri, t=now_t)["ref"], 0.0)
        self.assertGreater(self.etg.channel_weights("browser", demo_uri, t=now_t)["ref"], 0.0)
        self.assertGreater(self.etg.channel_weights("app", demo_uri, t=now_t)["ref"], 0.0)
        self.assertGreater(self.etg.channel_weights("chat:main", "moments:owner", t=now_t)["struct"], 0.0)
        self.assertGreater(self.etg.channel_weights("chat:main", moment_id, t=now_t)["struct"], 0.0)

        # (f) OBF measures positive empowerment across Terminal, Browser, and App via action_key,
        # and separates exogenous inbound arrivals into H_exo > 0 without lifting empowerment.
        local_pages: list[Path] = []
        for idx in range(6):
            p = self.workspace / f"page_{idx}.html"
            p.write_text(
                f"<html><head><title>P{idx}</title></head><body><p>Distinct content block {idx}</p></body></html>",
                encoding="utf-8",
            )
            local_pages.append(p)

        for _rep in range(4):
            for idx in range(6):
                self.clock.advance(2.0)
                rc = self.terminal.act(
                    "neon",
                    "run_command",
                    {"argv": [PY, "-c", f"print('term-signal-{idx}')"], "cwd": str(self.workspace)},
                    caused_by=WAKE,
                )
                self.assertTrue(rc.ok)
                rb = self.browser.act(
                    "neon",
                    "open_local",
                    {"path": str(local_pages[idx])},
                    caused_by=WAKE,
                )
                self.assertTrue(rb.ok)
                ra = self.substrate.invoke_object(
                    "neon",
                    "app",
                    "send_message",
                    {"chat_id": "main", "text": f"update-channel-{idx}"},
                    caused_by=WAKE,
                )
                self.assertTrue(ra.ok)

        for idx in range(12):
            self.clock.advance(2.0)
            self.app.ingest_incoming_message(
                sender_id="owner",
                text=f"incoming-owner-note-{idx}",
                chat_id="main",
            )

        for oid in ("terminal", "browser", "app"):
            self.obf.update_calibration(oid)
            vec = self.obf.vector(oid)
            self.assertGreater(vec["empowerment"], 1.0, f"{oid} empowerment too low: {vec}")
        self.assertGreater(self.obf.vector("app")["h_exo"], 1.0)

        # Verify pure exogenous inbound App arrivals never lift empowerment on a fresh OBF instance.
        obf_exo_only = ObjectiveBroadcastField()
        obf_exo_only.register_prior(self.app.spec())
        prior_app_emp = obf_exo_only.vector("app")["empowerment"]
        for ev in self.substrate.events_since(0):
            if ev.source_id == "app" and ev.kind == "object.exogenous":
                obf_exo_only.ingest_event(ev)
        obf_exo_only.update_calibration("app")
        self.assertEqual(obf_exo_only.to_dict()["objects"]["app"]["window_actions"], [])
        self.assertEqual(obf_exo_only.vector("app")["empowerment"], prior_app_emp)
        self.assertGreater(obf_exo_only.vector("app")["h_exo"], 1.0)

    def test_a_reference_the_caller_gives_is_declared_as_used_on_every_action_of_every_object(self) -> None:
        note = self.workspace / "note.html"
        page = self.workspace / "page.html"
        for path in (note, page):
            path.write_text("<html><body><p>Something to read.</p></body></html>", encoding="utf-8")
        cited, opened = (self.substrate.resolve_uri(p).as_uri() for p in (note, page))

        def act(obj: str, action: str, args: dict, **kw) -> dict:
            receipt = self.substrate.invoke_object("neon", obj, action, args, caused_by=WAKE, **kw)
            self.assertTrue(receipt.ok, receipt.error)
            ev = next(e for e in reversed(self.substrate.events_since(0)) if e.kind == "object.invoked"
                      and e.source_id == obj and e.action == action)
            self.assertEqual(ev.payload["data"].get("used"), receipt.data.get("used"))  # recorded as returned
            self.assertEqual(ev.payload["receipt"]["data"].get("used"), receipt.data.get("used"))
            return receipt.data

        moment = act("app", "publish_moment", {"text": "late night"})["moment_id"]
        said = act("app", "send_message", {"chat_id": "main", "text": "hi"})["id"]
        act("browser", "self_browse", {"op": "open_local", "path": str(page)})
        cases = (  # the action, and what it uses by itself
            ("terminal", "list_files", {}, []),
            ("terminal", "read_file", {"path": str(page)}, [opened]),
            ("terminal", "write_file", {"path": "out.txt", "content": "x"}, []),
            ("browser", "self_browse", {"op": "read_page"}, [opened]),
            ("browser", "self_browse", {"op": "bookmark"}, []),
            ("app", "like_moment", {"moment_id": moment}, []),  # the liked moment itself is not used
            ("app", "react", {"chat_id": "main", "target_message_id": said, "reaction": "ok"}, []),
            ("app", "comment_moment", {"moment_id": moment, "text": "more"}, []),
            ("app", "set_presence", {"presence_text": "busy"}, []),
        )
        for obj, action, args, own in cases:
            with self.subTest(obj=obj, action=action, args=args):
                self.assertEqual(act(obj, action, args).get("used", []), own)  # no reference given
                expected = [*own, cited, "thought-1"]
                # Beside the arguments or among them, by path or by address: the same declaration, once.
                self.assertEqual(act(obj, action, args, target_ids=(str(note), "thought-1"))["used"], expected)
                self.assertEqual(act(obj, action, {**args, "target_ids": [cited, "thought-1", cited]})["used"], expected)

    def test_what_is_left_and_later_read_across_real_objects_sets_the_follow_up_reading(self) -> None:
        objects = ("terminal", "browser", "app")

        def measure() -> dict[str, float]:
            for oid, (writes, followed) in write_follow_up_counts(self.substrate.events_since(0)).items():
                self.obf.set_write_counts(oid, writes, followed)
            for oid in objects:
                self.obf.update_calibration(oid)
            return {oid: self.obf.vector(oid)["follow_up"] for oid in objects}

        note = self.workspace / "note.html"
        made = self.terminal.act(
            "neon",
            "write_file",
            {"path": str(note), "content": "<html><body><p>A note worth reading.</p></body></html>"},
            caused_by=WAKE,
        )
        self.assertEqual(made.data["wrote"], [self.substrate.resolve_uri(note).as_uri()])
        # Looking at it and announcing it in the burst that wrote it says nothing about being read.
        self.assertTrue(self.browser.act("neon", "open_local", {"path": str(note)}, caused_by=WAKE).ok)
        self.substrate.invoke_object(
            "neon", "app", "send_message", {"chat_id": "main", "text": "wrote a note"}, caused_by=WAKE
        )
        self.assertEqual(
            write_follow_up_counts(self.substrate.events_since(0)), {"terminal": (1, 0), "app": (1, 0)}
        )
        self.assertEqual(measure(), {"terminal": 0.0, "browser": 0.0, "app": 0.0})

        # In a later, separately caused burst the writer opens the file and says what it found. Its own
        # use counts for nothing until someone else follows what that burst left.
        self.clock.advance(600.0)
        later = {"kind": "wake", "ref_id": "wake-w2-later"}
        opened = self.browser.act("neon", "open_local", {"path": str(note)}, caused_by=later)
        self.assertEqual(opened.data["used"], made.data["wrote"])
        self.substrate.invoke_object(
            "neon", "app", "send_message", {"chat_id": "main", "text": "the note holds up"}, caused_by=later
        )
        self.assertEqual(
            write_follow_up_counts(self.substrate.events_since(0)), {"terminal": (1, 0), "app": (2, 0)}
        )
        self.assertEqual(measure(), {"terminal": 0.0, "browser": 0.0, "app": 0.0})
        # The owner answers in the same conversation: both messages are followed, and with them the note.
        self.clock.advance(60.0)
        self.app.ingest_incoming_message(sender_id="owner", text="read it, nice", chat_id="main")
        self.assertEqual(
            write_follow_up_counts(self.substrate.events_since(0)), {"terminal": (1, 1), "app": (2, 2)}
        )
        self.assertEqual(measure(), {"terminal": 1.0, "browser": 0.0, "app": 1.0})


if __name__ == "__main__":
    unittest.main()
