"""Phase 1b acceptance & contract tests for the Unbounded Blackboard + Hot Register + BT Pointer
Memory Architecture (`notes/blackboard_bt_memory_proposal.md` v2.3):

1. Falsifiable O(k) slope assertion (N=100 vs N=3,000 scoped entries, 30x scale):
   - Steady-state `assemble_context()` (matching k=3 BT pointers) reads <= k + 2 `.md` files
     with slope <= 1.5x across 30x N (NOT linear in N).
   - `memory_context()` reads only visible hot-scope `.md` files (0 scoped / 0 archive reads).
   - Single `remember()` insert/update reads <= 2 `.md` files even at N=3,000.
2. One-shot self-heal on missing/corrupt `memory/.index.json` and post-restart external edit:
   - 1st `assemble_context()` rebuilds & persists `.index.json` once.
   - 2nd `assemble_context()` reads <= k + 2 `.md` files (never rescanning every turn).
3. Existing `.memory.lock` concurrent write consistency:
   - N interleaved barrier-synchronized rounds with 2 concurrent writer threads writing distinct
     keys simultaneously preserve BOTH keys in `.index.json` on every round with immediate
     write-then-read consistency.
4. Index-miss single-stat disk-fallback + zero false `dangling_bt_refs`:
   - Deleting a healthy mounted key from `.index.json` (leaving `.md` intact on disk) still
     allows `recall(key=...)` and `assemble_context()` to read it via disk fallback and heal
     `.index.json`, and NEVER falsely reports it in `dangling_bt_refs` (both `audit_bt_memory_refs`
     and delete fallback to lower-priority scope).
5. Arbitrary-cell read-head completeness on `life__recall` + L4 `total` privacy + MCP <= 1450 B:
   - 500 scoped entries + 20 archived + 15 private + 1 private-with-outline: target outside top-8
     lexical search is directly readable in O(1) via `recall(key=...)`; `recall(op="list")`
     enumerates 100% of visible keys with 0 duplicates/drops and 0 `.md` reads; in a shared room,
     `total` strictly counts ONLY shared-visible entries, private `recall(key=...)` returns
     `found=False`, and `sealed_payload_read_probe().count == 0`.
   - `life__recall` MCP descriptor stays <= 1450 B with `additionalProperties=False`.
6. Uncapped `.usage.json` (>4,000 active entries):
   - Recording usage for 4,200 active entries preserves all 4,200 records without silently
     LRU-truncating at 4,000; deleted files are pruned cleanly.
7. Same-key cross-scope `.index.json` isolation (keyed by filename, never bare key).
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "tests"),
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "app"),
    str(_ROOT / "packages" / "external-agents"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness.runtime.decision.model import USAGE, ChatReply
from harness_agent.places.chats import MAIN
from harness_agent.runtime.life import Life
from harness_agent.memory.state import (
    MEMORY_INDEX_SCHEMA,
    Identity,
    _entry_text,
    _memory_file,
    sealed_payload_read_probe,
)
from harness_external_agents.tool_bridge import DEFAULT_MAX_TOOL_SCHEMA_BYTES, HostToolServer


class _StubChat:
    model = "stub-offline"

    def complete(self, system, messages, **_kw):
        return ChatReply(text="ok", usage=dict(USAGE))


def _bulk_seed_entries(
    ident: Identity,
    specs: list[dict],
    *,
    archived: bool = False,
) -> list[str]:
    """Write `.md` files directly and rebuild `.index.json` once for fast deterministic seeding."""
    folder = ident.directory / "memory" / ("archive" if archived else "")
    folder.mkdir(parents=True, exist_ok=True)
    filenames: list[str] = []
    base_ts = 1_700_000_000.0
    for idx, spec in enumerate(specs):
        key = str(spec["key"])
        scope = str(spec.get("scope", "scoped"))
        place = spec.get("place")
        chat = spec.get("chat")
        fn = _memory_file(key, scope=scope, place=place, chat=chat)
        entry = {
            "text": str(spec.get("text", f"body-{idx}")),
            "source": str(spec.get("source", MAIN)),
            "updated": float(spec.get("updated", base_ts + idx)),
            "recorded_at": float(spec.get("recorded_at", base_ts + idx)),
            "scope": scope,
            "visibility": str(spec.get("visibility", "shared")),
            "file": fn,
            **({"place": place} if scope == "project" and place else {}),
            **({"chat": chat} if scope == "chat" and chat else {}),
            **({"outline": spec["outline"]} if spec.get("outline") else {}),
            **({"sealed_payload": spec["sealed_payload"]} if spec.get("sealed_payload") else {}),
            **({"archived_at": base_ts + idx, "archive_reason": "seed"} if archived else {}),
        }
        (folder / fn).write_text(_entry_text(key, entry), encoding="utf-8")
        filenames.append(fn)
    ident.rebuild_memory_index()
    return filenames


class _MdReadCounter:
    """Instruments `Path.read_text` to count `.md` file reads under `ident.directory / 'memory'`."""

    def __init__(self, mem_dir: Path) -> None:
        self.mem_dir = mem_dir.resolve()
        self.paths: list[str] = []
        self._orig = Path.read_text
        self._patcher = None

    def __enter__(self) -> "_MdReadCounter":
        orig = self._orig
        mem_dir = self.mem_dir
        paths = self.paths

        def _counting_read_text(path_self: Path, *args, **kwargs):
            try:
                if path_self.suffix == ".md":
                    resolved = path_self.resolve()
                    if resolved == mem_dir or mem_dir in resolved.parents:
                        paths.append(str(resolved))
            except Exception:
                pass
            return orig(path_self, *args, **kwargs)

        self._patcher = mock.patch.object(Path, "read_text", _counting_read_text)
        self._patcher.start()
        return self

    def __exit__(self, *exc) -> None:
        if self._patcher is not None:
            self._patcher.stop()

    @property
    def count(self) -> int:
        return len(self.paths)


class TestMemoryBlackboardPhase1b(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self._env = mock.patch.dict(
            os.environ,
            {"HARNESS_DATA": str(self.root / "data"), "HARNESS_HOME": str(self.root / "home")},
        )
        self._env.start()
        self._closables: list = []

    def tearDown(self):
        for obj in reversed(self._closables):
            try:
                obj.close()
            except Exception:
                pass
        self._closables.clear()
        self._env.stop()
        self._tmp.cleanup()

    def _make_life(self, name: str = "phase1b-agent") -> tuple[Identity, Life]:
        ident = Identity(name)
        life = Life(ident, model=lambda *a, **k: _StubChat(), orient_on_start=False)
        life.identity.set_setting("proactive", "on")
        life.levels[MAIN] = "owner"
        self._closables.append(life)
        return ident, life

    # ── 1. O(k) falsifiable slope assertion (N=100 vs N=3,000) ──

    def test_01_ok_falsifiable_slope_n100_vs_n3000(self):
        results: dict[int, dict[str, int]] = {}
        k = 3
        for n_scoped in (100, 3000):
            ident, life = self._make_life(f"p1b-slope-{n_scoped}")
            specs = [
                {"key": f"bg_scoped_{i:04d}", "text": f"background scoped rule {i}", "scope": "scoped"}
                for i in range(n_scoped)
            ]
            mounted_keys = [f"mounted_ptr_{j}" for j in range(k)]
            for j, mk in enumerate(mounted_keys):
                specs.append({"key": mk, "text": f"MOUNTED_PAYLOAD_{n_scoped}_{j}", "scope": "scoped"})
            specs.append({"key": "hot_pref_a", "text": "Always keep concise output.", "scope": "private"})
            specs.append({"key": "hot_pref_b", "text": "Use UTC ISO timestamps.", "scope": "private"})
            _bulk_seed_entries(ident, specs)

            life.tree_evolve(MAIN, {
                "op": "add",
                "name": f"ctx_slope_{n_scoped}",
                "parent": "root",
                "kind": "leaf",
                "about": "phase1b O(k) slope test",
                "when": {"action": "slope_probe"},
                "do": {"inject": {"memory": mounted_keys}},
            })
            # Warm up startup index validation once so we measure steady-state hot path.
            warm = life.assemble_context(MAIN, {"name": "slope_probe", "verb": "slope_probe"})
            for j in range(k):
                self.assertIn(f"MOUNTED_PAYLOAD_{n_scoped}_{j}", warm["rendered"])

            # (a) Steady-state assemble_context (k=3 BT pointers)
            with _MdReadCounter(ident.directory / "memory") as rc_asm:
                ctx = life.assemble_context(MAIN, {"name": "slope_probe", "verb": "slope_probe"})
            for j in range(k):
                self.assertIn(f"MOUNTED_PAYLOAD_{n_scoped}_{j}", ctx["rendered"])
            self.assertLessEqual(
                rc_asm.count,
                k + 2,
                f"assemble_context at N={n_scoped} read {rc_asm.count} .md files (> k+2={k + 2})",
            )

            # (b) Steady-state memory_context (2 hot entries, 0 scoped reads)
            with _MdReadCounter(ident.directory / "memory") as rc_mctx:
                mctx = ident.memory_context(chat=MAIN, place=None, private=True)
            self.assertEqual(mctx["stats"]["scoped"], n_scoped + k)
            self.assertIn("hot_pref_a", mctx.get("global", {}))
            self.assertIn("hot_pref_b", mctx.get("global", {}))
            self.assertLessEqual(
                rc_mctx.count,
                2 + 2,
                f"memory_context at N={n_scoped} read {rc_mctx.count} .md files (should only read 2 hot entries)",
            )

            # (c) Single remember() insert & update (must NOT rescan N entries)
            with _MdReadCounter(ident.directory / "memory") as rc_ins:
                ident.remember(
                    "fresh_insert_key",
                    "fresh scoped value",
                    source=MAIN,
                    expected=ident.memory_revision(),
                    scope="scoped",
                )
            self.assertLessEqual(
                rc_ins.count,
                2,
                f"remember insert at N={n_scoped} read {rc_ins.count} .md files",
            )
            with _MdReadCounter(ident.directory / "memory") as rc_upd:
                ident.remember(
                    "fresh_insert_key",
                    "updated scoped value",
                    source=MAIN,
                    expected=ident.memory_revision(),
                    scope="scoped",
                )
            self.assertLessEqual(
                rc_upd.count,
                2,
                f"remember update at N={n_scoped} read {rc_upd.count} .md files",
            )
            entry = ident.recall_entry("fresh_insert_key", chat=MAIN, private=True)
            self.assertIsNotNone(entry)
            self.assertEqual(entry["text"], "updated scoped value")

            results[n_scoped] = {
                "assemble_md_reads": rc_asm.count,
                "memory_context_md_reads": rc_mctx.count,
                "remember_insert_md_reads": rc_ins.count,
                "remember_update_md_reads": rc_upd.count,
            }

        # Across a 30x increase in N (100 -> 3,000), assemble_context .md reads MUST stay <= 1.5x.
        r100 = results[100]["assemble_md_reads"]
        r3000 = results[3000]["assemble_md_reads"]
        self.assertGreaterEqual(r100, k, "sanity check: must actually read the k mounted entries")
        self.assertLessEqual(
            r3000 / float(max(1, r100)),
            1.5,
            f"non-constant slope across 30x N: N=100 read {r100}, N=3000 read {r3000} ({results})",
        )

    # ── 2. One-shot self-heal on missing/corrupt index and external disk edit ──

    def test_02_one_shot_self_heal_missing_corrupt_and_external_edit(self):
        ident, life = self._make_life("p1b-self-heal")
        k = 3
        specs = [{"key": f"s_{i:03d}", "text": f"body {i}", "scope": "scoped"} for i in range(120)]
        mounted = [f"heal_ptr_{j}" for j in range(k)]
        for j, mk in enumerate(mounted):
            specs.append({"key": mk, "text": f"HEAL_BODY_{j}", "scope": "scoped"})
        _bulk_seed_entries(ident, specs)

        life.tree_evolve(MAIN, {
            "op": "add",
            "name": "ctx_heal_probe",
            "parent": "root",
            "kind": "leaf",
            "about": "self-heal probe",
            "when": {"action": "heal_probe"},
            "do": {"inject": {"memory": mounted}},
        })

        idx_path = ident.directory / "memory" / ".index.json"
        self.assertTrue(idx_path.is_file())
        raw_idx = json.loads(idx_path.read_text(encoding="utf-8"))
        self.assertEqual(raw_idx["schema"], MEMORY_INDEX_SCHEMA)
        for req_hdr in ("dir_file_count", "dir_max_mtime", "archive_file_count", "archive_max_mtime", "built_at", "entries"):
            self.assertIn(req_hdr, raw_idx)
        self.assertEqual(raw_idx["dir_file_count"], 123)

        # (a) Delete `.index.json`: 1st call self-heals ONCE; 2nd call MUST read <= k + 2 `.md` files!
        idx_path.unlink()
        with _MdReadCounter(ident.directory / "memory") as rc1:
            ctx1 = life.assemble_context(MAIN, {"name": "heal_probe", "verb": "heal_probe"})
        self.assertTrue(idx_path.is_file(), "1st call must persist rebuilt .index.json")
        self.assertGreaterEqual(rc1.count, 120, "1st call after deletion must scan disk once to rebuild")
        for j in range(k):
            self.assertIn(f"HEAL_BODY_{j}", ctx1["rendered"])

        with _MdReadCounter(ident.directory / "memory") as rc2:
            ctx2 = life.assemble_context(MAIN, {"name": "heal_probe", "verb": "heal_probe"})
        self.assertLessEqual(rc2.count, k + 2, f"2nd call must be O(k), got {rc2.count} .md reads")
        for j in range(k):
            self.assertIn(f"HEAL_BODY_{j}", ctx2["rendered"])

        # (b) Corrupt `.index.json`: 1st call self-heals ONCE; 2nd call MUST read <= k + 2 `.md` files!
        idx_path.write_text("{corrupt json!!!", encoding="utf-8")
        with _MdReadCounter(ident.directory / "memory") as rc3:
            ctx3 = life.assemble_context(MAIN, {"name": "heal_probe", "verb": "heal_probe"})
        self.assertGreaterEqual(rc3.count, 120)
        for j in range(k):
            self.assertIn(f"HEAL_BODY_{j}", ctx3["rendered"])

        with _MdReadCounter(ident.directory / "memory") as rc4:
            ctx4 = life.assemble_context(MAIN, {"name": "heal_probe", "verb": "heal_probe"})
        self.assertLessEqual(rc4.count, k + 2, f"2nd call after corruption must be O(k), got {rc4.count}")
        for j in range(k):
            self.assertIn(f"HEAL_BODY_{j}", ctx4["rendered"])

        # (c) Fresh Identity startup after out-of-band `.md` edit on disk -> one-shot startup self-heal
        target_fn = _memory_file("heal_ptr_0", scope="scoped")
        target_path = ident.directory / "memory" / target_fn
        target_path.write_text(
            _entry_text("heal_ptr_0", {"text": "HEAL_BODY_0_EDITED", "source": "ext", "updated": time.time(), "scope": "scoped"}),
            encoding="utf-8",
        )
        # Ensure mtime strictly advances beyond 10ms tolerance even on coarse filesystems.
        future_mt = time.time() + 5.0
        os.utime(target_path, (future_mt, future_mt))

        fresh_ident = Identity("p1b-self-heal")
        with _MdReadCounter(fresh_ident.directory / "memory") as rc_start1:
            e1 = fresh_ident.recall_entry("heal_ptr_0", chat=MAIN, private=True)
        self.assertIsNotNone(e1)
        self.assertEqual(e1["text"], "HEAL_BODY_0_EDITED")
        self.assertGreaterEqual(rc_start1.count, 120)

        with _MdReadCounter(fresh_ident.directory / "memory") as rc_start2:
            e2 = fresh_ident.recall_entry("heal_ptr_0", chat=MAIN, private=True)
        self.assertIsNotNone(e2)
        self.assertEqual(e2["text"], "HEAL_BODY_0_EDITED")
        self.assertLessEqual(rc_start2.count, 2, f"2nd read after startup heal must be O(1), got {rc_start2.count}")

    # ── 3. Concurrent writes inside existing `.memory.lock` ──

    def test_03_concurrent_writers_preserve_both_keys_every_round(self):
        ident, _ = self._make_life("p1b-concurrent")
        rounds = 20
        errors: list[Exception] = []

        for r in range(rounds):
            barrier = threading.Barrier(2)
            key_a = f"conc_a_{r:03d}"
            key_b = f"conc_b_{r:03d}"
            val_a = f"writer-A-round-{r}"
            val_b = f"writer-B-round-{r}"

            def _writer(k: str, v: str, src: str) -> None:
                try:
                    # Distinct Identity instances pointing at the same folder simulate room + workspace writers.
                    local_ident = Identity("p1b-concurrent")
                    barrier.wait(timeout=5.0)
                    local_ident.remember(k, v, source=src, scope="scoped")
                except Exception as exc:
                    errors.append(exc)

            t1 = threading.Thread(target=_writer, args=(key_a, val_a, "room-side"))
            t2 = threading.Thread(target=_writer, args=(key_b, val_b, "workspace-side"))
            t1.start()
            t2.start()
            t1.join(timeout=10.0)
            t2.join(timeout=10.0)
            self.assertFalse(errors, f"concurrent writer errors on round {r}: {errors}")

            # Immediately verify BOTH keys exist in `.index.json` AND read back cleanly.
            raw_idx = json.loads((ident.directory / "memory" / ".index.json").read_text(encoding="utf-8"))
            fn_a = _memory_file(key_a, scope="scoped")
            fn_b = _memory_file(key_b, scope="scoped")
            self.assertIn(fn_a, raw_idx["entries"], f"lost update for {key_a} on round {r}")
            self.assertIn(fn_b, raw_idx["entries"], f"lost update for {key_b} on round {r}")

            got_a = ident.recall_entry(key_a, chat=MAIN, private=True)
            got_b = ident.recall_entry(key_b, chat=MAIN, private=True)
            self.assertIsNotNone(got_a)
            self.assertIsNotNone(got_b)
            self.assertEqual(got_a["text"], val_a)
            self.assertEqual(got_b["text"], val_b)

        self.assertEqual(len(ident.load_memory_index()["entries"]), rounds * 2)

    # ── 4. Index-miss disk-fallback + zero false dangling ──

    def test_04_index_miss_disk_fallback_and_zero_false_dangling(self):
        ident, life = self._make_life("p1b-fallback")
        ident.remember("mounted_healthy", "HEALTHY_DISK_FALLBACK_BODY", source=MAIN, scope="scoped")
        ident.remember("dual_key", "LOWER_GLOBAL_BODY", source=MAIN, scope="private")
        evo = life.tree_evolve(MAIN, {
            "op": "add",
            "name": "ctx_fb_node",
            "parent": "root",
            "kind": "leaf",
            "about": "fallback audit test",
            "when": {"action": "fb_action"},
            "do": {"inject": {"memory": ["mounted_healthy", "dual_key"]}},
        })
        self.assertIn("added", evo, f"tree_evolve failed: {evo}")
        # Add higher-priority scoped `dual_key` after mount (now bare `dual_key` resolves to scoped -> falls back to global).
        ident.remember("dual_key", "HIGHER_SCOPED_BODY", source=MAIN, scope="scoped")
        sess = life._session(MAIN)
        idx_path = ident.directory / "memory" / ".index.json"
        fn_healthy = _memory_file("mounted_healthy", scope="scoped")
        fn_dual_global = _memory_file("dual_key", scope="private")

        def _drop_from_index(fn: str) -> None:
            raw = json.loads(idx_path.read_text(encoding="utf-8"))
            self.assertIn(fn, raw["entries"])
            del raw["entries"][fn]
            idx_path.write_text(json.dumps(raw), encoding="utf-8")

        # (a) Drop `mounted_healthy` from `.index.json`: `recall(key=...)` MUST still read it and heal `.index.json`!
        _drop_from_index(fn_healthy)
        res = sess.recall(key="mounted_healthy")
        self.assertTrue(res["found"])
        self.assertEqual(res["entry"]["text"], "HEALTHY_DISK_FALLBACK_BODY")
        healed_raw = json.loads(idx_path.read_text(encoding="utf-8"))
        self.assertIn(fn_healthy, healed_raw["entries"], "disk fallback must heal .index.json")

        # (b) Drop `mounted_healthy` again: `audit_bt_memory_refs` MUST NOT falsely report it as dangling!
        _drop_from_index(fn_healthy)
        audit = ident.audit_bt_memory_refs(life.tree.memory_mount_index(), chat=MAIN, private=True)
        dangling_addrs = {d["address"] for d in audit["dangling_bt_refs"]}
        self.assertNotIn("mounted_healthy", dangling_addrs)
        healthy_refs = {h["ref"] for h in audit["healthy_bt_refs"]}
        self.assertIn("mounted_healthy", healthy_refs)
        self.assertIn(fn_healthy, json.loads(idx_path.read_text(encoding="utf-8"))["entries"])

        # (c) Drop `mounted_healthy` again: `assemble_context` MUST still inject it cleanly!
        _drop_from_index(fn_healthy)
        ctx = life.assemble_context(MAIN, {"name": "fb_action", "verb": "fb_action"})
        self.assertIn("HEALTHY_DISK_FALLBACK_BODY", ctx["rendered"])
        self.assertFalse(ctx.get("inject_errors"))

        # (d) Drop `global:dual_key` from `.index.json`, then delete `scoped:dual_key`:
        #     disk-fallback MUST find `global:dual_key` on disk and report `rebound_bt_refs` (NOT `dangling_bt_refs`)!
        _drop_from_index(fn_dual_global)
        del_res = ident.remember("dual_key", None, source=MAIN, scope="scoped")
        dangling_nodes = {d["node"] for d in (del_res.get("dangling_bt_refs") or ())}
        self.assertNotIn("ctx_fb_node", dangling_nodes, "healthy global fallback on disk must not be reported dangling")
        rebound = del_res.get("rebound_bt_refs") or []
        self.assertTrue(
            any(r["node"] == "ctx_fb_node" and r["to_address"] == "global:dual_key" for r in rebound),
            f"expected rebound_bt_refs to global:dual_key, got {del_res}",
        )

    # ── 5. Arbitrary-cell read-head completeness + L4 `total` privacy + MCP <= 1450 B ──

    def test_05_arbitrary_cell_read_head_and_l4_total_privacy(self):
        ident, life = self._make_life("p1b-readhead")
        active_specs: list[dict] = []
        # 500 shared scoped entries all matching the same lexical token so oldest (`cell_000`) ranks outside top-8.
        for i in range(500):
            active_specs.append({
                "key": f"cell_{i:03d}",
                "text": f"common_blackboard_token payload for cell {i:03d}",
                "scope": "scoped",
                "visibility": "shared",
                "updated": 1_700_000_000.0 + i,
            })
        # 15 strictly private / sealed entries (no outline -> invisible in shared rooms).
        for i in range(15):
            active_specs.append({
                "key": f"priv_secret_{i:02d}",
                "text": f"PRIVATE_TEXT_{i:02d}",
                "sealed_payload": f"TOP_SECRET_TOKEN_{i:02d}",
                "scope": "scoped",
                "visibility": "private",
                "updated": 1_700_001_000.0 + i,
            })
        # 1 private entry WITH public outline + sealed_payload (visible as outline-only in shared rooms).
        active_specs.append({
            "key": "outlined_secret",
            "text": "Owner full text with internal note",
            "outline": "Public coarse summary only",
            "sealed_payload": "SEALED_VAULT_SECRET_999",
            "scope": "scoped",
            "visibility": "private",
            "updated": 1_700_002_000.0,
        })
        _bulk_seed_entries(ident, active_specs, archived=False)

        arch_specs = [
            {
                "key": f"arch_cell_{i:02d}",
                "text": f"common_blackboard_token archived cell {i:02d}",
                "scope": "scoped",
                "visibility": "shared",
                "updated": 1_699_000_000.0 + i,
            }
            for i in range(20)
        ]
        _bulk_seed_entries(ident, arch_specs, archived=True)

        # Mount `cell_010` via BT so `mounted=True` vs `mounted=False` filtering is non-trivial.
        life.tree_evolve(MAIN, {
            "op": "add",
            "name": "ctx_mount_cell10",
            "parent": "root",
            "kind": "leaf",
            "about": "mount cell_010",
            "when": {"action": "use_cell10"},
            "do": {"inject": {"memory": ["cell_010"]}},
        })

        priv_sess = life._session(MAIN)
        # (a) Lexical top-8 search does NOT include `cell_000` (oldest of 500 identical-score entries).
        lex = priv_sess.recall("common_blackboard_token", limit=8)
        self.assertEqual(len(lex["matches"]), 8)
        self.assertNotIn("cell_000", {m["key"] for m in lex["matches"]})

        # (b) Exact-key O(1) direct read reaches `cell_000` AND `arch_cell_05` in <= 2 `.md` reads!
        with _MdReadCounter(ident.directory / "memory") as rc_get:
            got0 = priv_sess.recall(key="cell_000")
        self.assertTrue(got0["found"])
        self.assertEqual(got0["entry"]["text"], "common_blackboard_token payload for cell 000")
        self.assertEqual(got0["entry"]["tier"], "core")
        self.assertEqual(got0["entry"]["why_loaded"], "unmounted_scoped")
        self.assertEqual(got0["entry"]["mounted_by"], [])
        self.assertLessEqual(rc_get.count, 2, f"recall(key=...) read {rc_get.count} .md files")

        got_arch = priv_sess.recall(key="arch_cell_05", include_archive=True)
        self.assertTrue(got_arch["found"])
        self.assertEqual(got_arch["entry"]["tier"], "archive")
        self.assertEqual(got_arch["entry"]["text"], "common_blackboard_token archived cell 05")

        # (c) Paginated `recall(op="list")` enumerates 100% of visible keys with 0 duplicates, 0 drops, 0 `.md` reads!
        expected_priv_total = 500 + 15 + 1 + 20
        seen_priv_keys: list[str] = []
        cursor = 0
        with _MdReadCounter(ident.directory / "memory") as rc_list:
            while True:
                page = priv_sess.recall(op="list", cursor=cursor, limit=50, include_archive=True)
                self.assertEqual(page["total"], expected_priv_total)
                seen_priv_keys.extend(item["key"] for item in page["items"])
                if page["next_cursor"] is None:
                    break
                cursor = page["next_cursor"]
        self.assertEqual(rc_list.count, 0, f"recall(op='list') must read 0 .md files, got {rc_list.count}")
        self.assertEqual(len(seen_priv_keys), expected_priv_total)
        self.assertEqual(len(set(seen_priv_keys)), expected_priv_total, "zero duplicate keys across pages")
        self.assertIn("cell_000", seen_priv_keys)
        self.assertIn("priv_secret_00", seen_priv_keys)
        self.assertIn("arch_cell_19", seen_priv_keys)

        # Verify `mounted=True` vs `mounted=False` filters.
        mounted_only = priv_sess.recall(op="list", mounted=True, include_archive=False)
        self.assertEqual([it["key"] for it in mounted_only["items"]], ["cell_010"])
        self.assertEqual(mounted_only["total"], 1)

        # (d) Shared room L4 boundary: `total` strictly excludes the 15 private entries;
        #     `recall(key=<private>)` returns `found=False`; `sealed_payload_read_probe().count == 0`!
        room_chat = "place-commons-room-agent"
        life.chats.ensure(room_chat, kind="place", title="Commons #agent", place="commons", thing="room:agent")
        room_sess = life._session(room_chat)
        expected_shared_total = 500 + 1 + 20  # 15 private-no-outline entries MUST NOT be counted in `total`!

        with sealed_payload_read_probe() as probe:
            seen_shared_keys: list[str] = []
            cursor = 0
            while True:
                page = room_sess.recall(op="list", cursor=cursor, limit=50, include_archive=True)
                self.assertEqual(
                    page["total"],
                    expected_shared_total,
                    "shared room total MUST strictly equal shared-visible count (never leak private count)",
                )
                for item in page["items"]:
                    seen_shared_keys.append(item["key"])
                    self.assertNotIn("TOP_SECRET_TOKEN", json.dumps(item, ensure_ascii=False))
                    self.assertNotIn("SEALED_VAULT_SECRET_999", json.dumps(item, ensure_ascii=False))
                if page["next_cursor"] is None:
                    break
                cursor = page["next_cursor"]
            self.assertEqual(len(seen_shared_keys), expected_shared_total)
            self.assertEqual(len(set(seen_shared_keys)), expected_shared_total)
            for i in range(15):
                self.assertNotIn(f"priv_secret_{i:02d}", seen_shared_keys)

            # Direct key read of private entry from shared room returns not-found without leaking existence.
            priv_get = room_sess.recall(key="priv_secret_00")
            self.assertFalse(priv_get["found"])
            self.assertIsNone(priv_get["entry"])

            # Direct key read of private-with-outline returns ONLY public outline and ZERO sealed_payload.
            outlined_get = room_sess.recall(key="outlined_secret")
            self.assertTrue(outlined_get["found"])
            self.assertEqual(outlined_get["entry"]["text"], "Public coarse summary only")
            self.assertNotIn("sealed_payload", outlined_get["entry"])
            self.assertNotIn("SEALED_VAULT_SECRET_999", json.dumps(outlined_get, ensure_ascii=False))

            self.assertEqual(probe.count, 0, f"shared room triggered {probe.count} sealed payload reads!")

        # (e) MCP tool descriptor cap: `life__recall` <= 1450 B with `additionalProperties=False`!
        srv = HostToolServer(priv_sess._host_tools(), max_tool_schema_bytes=None)
        descs = {d["name"]: d for d in srv.list_descriptors()}
        self.assertIn("life__recall", descs)
        recall_desc = descs["life__recall"]
        self.assertFalse(recall_desc["inputSchema"].get("additionalProperties", True))
        raw_bytes = len(json.dumps(recall_desc, ensure_ascii=False).encode("utf-8"))
        self.assertLessEqual(raw_bytes, DEFAULT_MAX_TOOL_SCHEMA_BYTES, f"life__recall MCP descriptor is {raw_bytes} B (> {DEFAULT_MAX_TOOL_SCHEMA_BYTES} B)")

    # ── 6. Uncapped `.usage.json` (>4,000 active entries) ──

    def test_06_uncapped_usage_stats_over_4000_entries(self):
        ident, _ = self._make_life("p1b-usage-uncapped")
        total = 4200
        specs = [{"key": f"u_{i:04d}", "text": f"v{i}", "scope": "scoped"} for i in range(total)]
        files = _bulk_seed_entries(ident, specs)
        self.assertEqual(len(files), total)

        recorded = ident.record_memory_use(files, via="inject", now=1000.0)
        self.assertEqual(recorded, total)
        usage_entries = ident.memory_usage()["entries"]
        self.assertEqual(
            len(usage_entries),
            total,
            f".usage.json must NOT truncate active entries at 4,000 (got {len(usage_entries)})",
        )
        self.assertIn(files[0], usage_entries)
        self.assertIn(files[-1], usage_entries)

        # Delete 10 files -> next usage write prunes ONLY those 10 dead files, keeping all 4,190 live ones.
        deleted = files[:10]
        for fn in deleted:
            ident.delete_memory_file(fn)
        ident.record_memory_use([files[10]], via="recall", now=1000.0 + 4000.0)
        after_entries = ident.memory_usage()["entries"]
        self.assertEqual(len(after_entries), total - 10)
        for fn in deleted:
            self.assertNotIn(fn, after_entries)
        self.assertIn(files[-1], after_entries)

    # ── 7. Same-key cross-scope `.index.json` isolation ──

    def test_07_same_key_cross_scope_no_index_collision(self):
        ident, _ = self._make_life("p1b-cross-scope")
        ident.remember("deploy_cmd", "scoped body", source=MAIN, scope="scoped")
        ident.remember("deploy_cmd", "global body", source=MAIN, scope="global")
        ident.remember("deploy_cmd", "proj body", source=MAIN, scope="project", place="proj-x")
        ident.remember("deploy_cmd", "chat body", source=MAIN, scope="chat", chat="chat-y")

        raw_idx = json.loads((ident.directory / "memory" / ".index.json").read_text(encoding="utf-8"))
        self.assertEqual(len(raw_idx["entries"]), 4, "same key across 4 scopes must have 4 distinct filename entries")
        self.assertEqual(ident.recall_entry("scoped:deploy_cmd", chat="chat-y", place="proj-x")["text"], "scoped body")
        self.assertEqual(ident.recall_entry("global:deploy_cmd", chat="chat-y", place="proj-x")["text"], "global body")
        self.assertEqual(ident.recall_entry("project:proj-x:deploy_cmd", chat="chat-y", place="proj-x")["text"], "proj body")
        self.assertEqual(ident.recall_entry("chat:chat-y:deploy_cmd", chat="chat-y", place="proj-x")["text"], "chat body")


if __name__ == "__main__":
    unittest.main()
