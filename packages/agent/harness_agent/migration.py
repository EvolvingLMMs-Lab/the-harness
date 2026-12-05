"""Lossless legacy agent self-check (`doctor`), dual-equivalence `upgrade`, and byte-exact `rollback` (SSOT).

Consumed by:
- CLI (`harness agent doctor` / `harness agent upgrade --dry-run|--apply|--rollback <id>`)
- `life__state` (`schema_health` read-only snapshot)
- Desktop App startup / migration verification

Guarantees (v2.1 Spec Section 5 & G7):
1. Immutable pre-upgrade backup: Git tag `backup/pre-upgrade-<id>` + full SHA-256 file snapshot.
2. 100% custom node preservation: never drops, renames, or overwrites custom nodes.
3. Selector execution equivalence: existing `Selector` children preserve identical relative order
   and parent guards; custom nodes with missing/unverified replay facts stay strictly in place and
   are flagged `pending_review` (never blindly relocated into a `Parallel` container).
4. Context-assembly render byte-equivalence: verifies `ExperienceStream.render_delta()` equals
   `ExperienceStream.render_for_providers()` under the upgraded tree before committing.
5. Byte-for-byte `--rollback <backup_id>` verified by SHA-256 manifest.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import shutil
import time
from typing import Any

from harness.sdk import atomic_write
from .experience import ExperienceStream
from .reactions import PRIVATE_CONTEXT_PROVIDERS, Tree
from .tree_git import (
    ACTION_BEFORE_REPLY_NODE,
    COMMONS_ETIQUETTE_NODE,
    CONVERSATIONAL_PRESENCE_NODE,
    EXT_CALENDAR_NODES,
    EXT_CHANNELS_NODES,
    EXT_LEARNING_NODES,
    EXT_PLAN_MODE_NODES,
    NATURAL_VOICE_NODE,
    RULE_AUTONOMOUS_NODES,
    SEED_NODE_NAMES,
    T_MIN_NODES,
    TreeGitRepo,
    _canonical_node_payload,
    _node_filename,
    _run_git,
    load_nodes_from_dir,
    remove_node_file,
    write_node_file,
)

SCHEMA_VERSION = "4plane-v1"
REQUIRED_PLANES: tuple[str, ...] = ("safety", "context_assembly", "dispatch", "self_maintenance")

# Canonical builtin context leaves whose parent moves from `root` to `context_assembly` on upgrade.
_BUILTIN_CONTEXT_LEAVES: frozenset[str] = frozenset({
    "base_context",
    "wake_context",
    "wake_calendar_context",
    "plan_mode_context",
    "shared_space_context",
    "natural_voice",
    "conversational_presence",
    "action_before_reply",
    "commons_etiquette",
})

# Canonical Plane 2 + Plane 4 nodes introduced by the 4-plane topology.
_CANONICAL_ALL_BY_NAME: dict[str, dict[str, Any]] = {
    n["name"]: _canonical_node_payload(n)
    for group in (
        T_MIN_NODES,
        EXT_CHANNELS_NODES,
        EXT_CALENDAR_NODES,
        EXT_PLAN_MODE_NODES,
        EXT_LEARNING_NODES,
        RULE_AUTONOMOUS_NODES,
        (NATURAL_VOICE_NODE, CONVERSATIONAL_PRESENCE_NODE, ACTION_BEFORE_REPLY_NODE, COMMONS_ETIQUETTE_NODE),
    )
    for n in group
}

_FOUR_PLANE_REQUIRED_NODES: tuple[str, ...] = (
    "context_assembly",
    "experience_context",
    "shared_room_exp",
    "private_exp",
    "shadow_habits_ctx",
    "self_maintenance",
    "context_compaction",
    "own_consolidation",
    "experience_curation",
    "memory_consolidation",
    "tree_evolution",
)


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _collect_condition_facts(cond: Any, out: set[str]) -> None:
    if not isinstance(cond, dict):
        return
    if "fact" in cond and isinstance(cond["fact"], str):
        out.add(cond["fact"].strip())
    for key in ("all", "any"):
        sub = cond.get(key)
        if isinstance(sub, list):
            for child in sub:
                _collect_condition_facts(child, out)
    if isinstance(cond.get("not"), dict):
        _collect_condition_facts(cond["not"], out)


def _known_trace_facts(identity_dir: Path) -> set[str]:
    """Read objective fact keys observed in historical `decision-trace.jsonl` (if any)."""
    trace_path = identity_dir / "decision-trace.jsonl"
    if not trace_path.is_file():
        return set()
    facts: set[str] = set()
    try:
        for line in trace_path.read_text(encoding="utf-8", errors="replace").splitlines()[-500:]:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            f = row.get("facts")
            if isinstance(f, dict):
                facts.update(str(k) for k in f)
    except OSError:
        pass
    return facts


def _list_backups(identity_dir: Path) -> list[dict[str, Any]]:
    broot = identity_dir / "backups"
    if not broot.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for p in sorted(broot.iterdir(), key=lambda x: x.name):
        if not p.is_dir() or not p.name.startswith("upgrade-"):
            continue
        mf = p / "manifest.json"
        if not mf.is_file():
            continue
        try:
            meta = json.loads(mf.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(meta, dict):
            out.append({
                "backup_id": str(meta.get("backup_id") or p.name[len("upgrade-"):]),
                "created_at": meta.get("created_at"),
                "git_tag": meta.get("git_tag"),
                "file_count": len(meta.get("files") or {}),
            })
    return out


def _analyze_selector_customs(
    nodes: dict[str, dict[str, Any]],
    identity_dir: Path,
) -> tuple[list[str], list[dict[str, Any]]]:
    """Identify custom nodes and flag any custom Selector children lacking historical trace
    fact coverage so upgrade preserves them strictly in place (`pending_review`)."""
    custom_names = sorted(n for n in nodes if n not in SEED_NODE_NAMES)
    trace_facts = _known_trace_facts(identity_dir)
    ambiguous: list[dict[str, Any]] = []
    for cname in custom_names:
        node = nodes[cname]
        parent_name = node.get("parent")
        parent = nodes.get(parent_name) if parent_name else None
        if parent is not None and parent.get("kind") == "selector":
            needed_facts: set[str] = set()
            _collect_condition_facts(node.get("when"), needed_facts)
            missing_facts = sorted(f for f in needed_facts if f not in trace_facts)
            if missing_facts or not trace_facts:
                ambiguous.append({
                    "node": cname,
                    "parent": parent_name,
                    "order": float(node.get("order") or 100.0),
                    "missing_trace_facts": missing_facts,
                    "action": "keep_in_place_pending_review",
                })
    return custom_names, ambiguous


def _check_selector_equivalence(
    before: dict[str, dict[str, Any]],
    after: dict[str, dict[str, Any]],
) -> tuple[bool, list[str]]:
    """Verify every pre-existing `Selector` preserves exact child membership & priority order
    for all pre-existing children (G7 Selector execution equivalence)."""
    issues: list[str] = []
    for sname, snode in before.items():
        if snode.get("kind") != "selector":
            continue
        if sname not in after or after[sname].get("kind") != "selector":
            issues.append(f"selector {sname!r} missing or kind changed")
            continue
        if after[sname].get("when") != snode.get("when"):
            issues.append(f"selector {sname!r} parent guard changed")
        before_kids = sorted(
            (n for n in before.values() if n.get("parent") == sname),
            key=lambda n: (float(n.get("order") or 100.0), str(n["name"])),
        )
        before_names = [n["name"] for n in before_kids]
        after_kids = sorted(
            (n for n in after.values() if n.get("parent") == sname and n["name"] in before),
            key=lambda n: (float(n.get("order") or 100.0), str(n["name"])),
        )
        after_names = [n["name"] for n in after_kids]
        if before_names != after_names:
            issues.append(f"selector {sname!r} child order changed: {before_names} -> {after_names}")
        for cname in before_names:
            if after[cname].get("when") != before[cname].get("when"):
                issues.append(f"selector child {cname!r} condition changed")
            if after[cname].get("do") != before[cname].get("do"):
                issues.append(f"selector child {cname!r} action changed")
    return len(issues) == 0, issues


def _eval_experience_providers_for_nodes(
    nodes: dict[str, dict[str, Any]],
    *,
    is_shared: bool,
) -> set[str]:
    """Pure evaluation of Plane 2 `experience_context` provider selection over a candidate node map."""
    exp_provs = {"action_ledger", "experience", "curated_experience_shared"}
    # Walk `experience_context` selector or fallback to scanning enabled inject leaves.
    ctx_node = nodes.get("experience_context")
    if ctx_node is not None and ctx_node.get("enabled", True):
        kids = sorted(
            (n for n in nodes.values() if n.get("parent") == "experience_context" and n.get("enabled", True)),
            key=lambda n: (float(n.get("order") or 100.0), str(n["name"])),
        )
        for kid in kids:
            when = kid.get("when") or {}
            if when == {"fact": "chat_others", "is": is_shared}:
                provs = set(((kid.get("do") or {}).get("inject") or {}).get("providers") or ())
                provs &= exp_provs
                if is_shared:
                    provs -= set(PRIVATE_CONTEXT_PROVIDERS)
                return provs
    return set()


def _check_render_parity(identity, after_nodes: dict[str, dict[str, Any]]) -> tuple[bool, list[str]]:
    """Verify byte-for-byte rendering parity between direct `ExperienceStream.render_delta()`
    and tree-driven `ExperienceStream.render_for_providers()` under `after_nodes` (G7)."""
    stream = ExperienceStream(identity.directory)
    issues: list[str] = []
    for chat_id, trust, is_shared in (
        ("main", "private_owner", False),
        ("place-commons-room-lounge", "local_commons", True),
    ):
        old_block, old_seq = stream.render_delta(for_chat=chat_id, target_trust=trust, after_seq=0)
        provs = _eval_experience_providers_for_nodes(after_nodes, is_shared=is_shared)
        new_block, new_seq = stream.render_for_providers(
            for_chat=chat_id, target_trust=trust, providers=provs, after_seq=0
        )
        if old_block != new_block or old_seq != new_seq:
            issues.append(
                f"render parity mismatch for {chat_id} ({trust}): "
                f"len(old)={len(old_block)} seq={old_seq} vs len(new)={len(new_block)} seq={new_seq}"
            )
    return len(issues) == 0, issues


def doctor(identity) -> dict[str, Any]:
    """Read-only self-check of an identity's Behavior Tree & state schema health (SSOT)."""
    tree_dir = identity.directory / "tree"
    manifest, nodes = load_nodes_from_dir(tree_dir) if tree_dir.is_dir() else ({"format": 0, "root": "root"}, {})
    git_repo = TreeGitRepo(tree_dir)
    git_status = git_repo.status() if tree_dir.is_dir() else {"git": False, "clean": True, "dirty": []}

    planes = {p: (p in nodes) for p in REQUIRED_PLANES}
    missing_planes = [p for p in REQUIRED_PLANES if p not in nodes]
    missing_nodes = [n for n in _FOUR_PLANE_REQUIRED_NODES if n not in nodes]
    misplaced_context = sorted(
        name for name in _BUILTIN_CONTEXT_LEAVES
        if name in nodes and nodes[name].get("parent") == "root"
    )
    custom_names, ambiguous_selectors = _analyze_selector_customs(nodes, identity.directory)
    legacy_learning = sorted(n for n in ("learning_evolution", "dreaming", "quiet_review") if n in nodes)

    issues: list[str] = []
    if not tree_dir.is_dir() or not nodes:
        issues.append("Behavior Tree directory not initialized")
    if missing_planes:
        issues.append("Missing plane(s): " + ", ".join(missing_planes))
    if missing_nodes:
        issues.append("Missing 4-plane node(s): " + ", ".join(missing_nodes))
    if misplaced_context:
        issues.append("Builtin context leaf(ves) still directly under root: " + ", ".join(misplaced_context))
    if not git_status.get("clean", True):
        issues.append("Behavior Tree git worktree has uncommitted changes")

    if not nodes or not git_status.get("clean", True):
        status = "needs_attention"
    elif missing_planes or missing_nodes or misplaced_context:
        status = "upgrade_available"
    else:
        status = "current"

    return {
        "identity": identity.id,
        "schema_version": SCHEMA_VERSION,
        "status": status,
        "tree_format": int(manifest.get("format") or 0),
        "git_enabled": bool(git_status.get("git")),
        "git_clean": bool(git_status.get("clean", True)),
        "git_branch": git_status.get("branch", "main"),
        "planes": planes,
        "missing_planes": missing_planes,
        "missing_nodes": missing_nodes,
        "misplaced_context_nodes": misplaced_context,
        "legacy_learning_nodes": legacy_learning,
        "custom_node_count": len(custom_names),
        "custom_nodes": custom_names,
        "ambiguous_selector_nodes": ambiguous_selectors,
        "experience_epoch": ExperienceStream(identity.directory).epoch(),
        "backups": _list_backups(identity.directory),
        "issues": issues,
    }


def _plan_upgrade_nodes(
    before_nodes: dict[str, dict[str, Any]],
) -> tuple[dict[str, dict[str, Any]], list[str], list[str]]:
    """Compute upgraded node map purely in memory, preserving 100% of custom nodes and
    existing Selector sibling priority."""
    after = {k: deepcopy(v) for k, v in before_nodes.items()}
    added: list[str] = []
    moved: list[str] = []

    for req_name in _FOUR_PLANE_REQUIRED_NODES:
        if req_name not in after and req_name in _CANONICAL_ALL_BY_NAME:
            after[req_name] = deepcopy(_CANONICAL_ALL_BY_NAME[req_name])
            added.append(req_name)

    if "context_assembly" in after:
        for ctx_name in sorted(_BUILTIN_CONTEXT_LEAVES):
            if ctx_name in after and after[ctx_name].get("parent") == "root":
                after[ctx_name]["parent"] = "context_assembly"
                moved.append(ctx_name)

    return after, added, moved


def upgrade(
    identity,
    *,
    dry_run: bool = True,
    verify_render_parity: bool = True,
) -> dict[str, Any]:
    """Lossless upgrade of a legacy identity to the 4-plane Behavior Tree topology (G7).

    - `dry_run=True` computes full diff, Selector equivalence, and render parity with zero disk writes.
    - `dry_run=False` creates an immutable Git tag + SHA-256 file backup snapshot BEFORE applying,
      validates via `Tree._validate_nodes`, and commits cleanly to `<identity>/tree/.git`.
    """
    tree = Tree(identity)
    tree_dir = identity.directory / "tree"
    _, before_nodes = load_nodes_from_dir(tree_dir)
    custom_names, ambiguous_selectors = _analyze_selector_customs(before_nodes, identity.directory)
    after_nodes, added, moved = _plan_upgrade_nodes(before_nodes)

    # Validate upgraded tree structure via Invariant Gate.
    tree._validate_loaded_nodes(after_nodes)
    selector_ok, selector_issues = _check_selector_equivalence(before_nodes, after_nodes)
    if not selector_ok:
        raise ValueError("upgrade aborted — Selector equivalence violated: " + "; ".join(selector_issues))

    render_ok, render_issues = (
        _check_render_parity(identity, after_nodes) if verify_render_parity else (True, [])
    )
    if not render_ok:
        raise ValueError("upgrade aborted — context_assembly render parity violated: " + "; ".join(render_issues))

    needs_change = bool(added or moved)
    report: dict[str, Any] = {
        "ok": True,
        "identity": identity.id,
        "schema_version": SCHEMA_VERSION,
        "dry_run": bool(dry_run),
        "changed": needs_change,
        "added_nodes": added,
        "moved_nodes": moved,
        "preserved_custom_nodes": custom_names,
        "pending_review_nodes": ambiguous_selectors,
        "selector_equivalent": selector_ok,
        "render_parity_ok": render_ok,
    }
    if dry_run or not needs_change:
        return report

    # Create immutable pre-upgrade backup snapshot + SHA-256 manifest + Git tag BEFORE writing!
    now_ts = time.time()
    digest = hashlib.sha256(
        f"{identity.id}|{now_ts}|{sorted(before_nodes)}".encode("utf-8")
    ).hexdigest()[:8]
    backup_id = f"{int(now_ts)}-{digest}"
    backup_dir = identity.directory / "backups" / f"upgrade-{backup_id}"
    backup_dir.mkdir(parents=True, exist_ok=True)

    file_hashes: dict[str, str] = {}
    targets_to_backup: list[Path] = []
    if (tree_dir / "manifest.json").is_file():
        targets_to_backup.append(tree_dir / "manifest.json")
    nodes_dir = tree_dir / "nodes"
    if nodes_dir.is_dir():
        targets_to_backup.extend(sorted(nodes_dir.glob("*.json")))
    for extra_name in ("tree-stats.json", "experience-meta.json", "maintenance-state.json"):
        ep = identity.directory / extra_name
        if ep.is_file():
            targets_to_backup.append(ep)

    for src in targets_to_backup:
        rel = src.relative_to(identity.directory).as_posix()
        dst = backup_dir / "files" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        file_hashes[rel] = _file_sha256(dst)

    git_repo = TreeGitRepo(tree_dir)
    git_tag = f"backup/pre-upgrade-{backup_id}"
    git_tag_created = False
    if git_repo.is_repo():
        # Ensure clean baseline before tagging
        if not git_repo.status().get("clean", True):
            git_repo.commit_all("pre-upgrade checkpoint", author="agent")
        git_repo.create_tag(git_tag, message=f"Pre-upgrade immutable backup {backup_id}")
        git_tag_created = True

    manifest_payload = {
        "backup_id": backup_id,
        "identity": identity.id,
        "schema_version": SCHEMA_VERSION,
        "created_at": now_ts,
        "git_tag": git_tag if git_tag_created else None,
        "files": file_hashes,
    }
    atomic_write(
        backup_dir / "manifest.json",
        json.dumps(manifest_payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        private=True,
    )

    # Apply upgraded nodes atomically and commit cleanly to Git.
    changed_paths: list[str] = []
    for name in [*added, *moved]:
        write_node_file(tree_dir, after_nodes[name])
        changed_paths.append(f"nodes/{_node_filename(name)}")
    if git_repo.is_repo():
        git_repo.commit_all(
            f"upgrade: lossless 4-plane migration (backup {backup_id})",
            author="agent",
            paths=changed_paths or None,
        )
    # Touch experience epoch metadata so `experience-meta.json` is initialized cleanly.
    _ = ExperienceStream(identity.directory).epoch()

    report.update({
        "backup_id": backup_id,
        "backup_dir": str(backup_dir),
        "git_tag": git_tag if git_tag_created else None,
        "file_count_backed_up": len(file_hashes),
    })
    return report


def rollback(identity, backup_id: str) -> dict[str, Any]:
    """Restore an identity byte-for-byte to a pre-upgrade backup snapshot verified by SHA-256."""
    clean_id = str(backup_id or "").strip()
    if clean_id.startswith("upgrade-"):
        clean_id = clean_id[len("upgrade-"):]
    if not clean_id:
        raise ValueError("backup_id is required")
    backup_dir = identity.directory / "backups" / f"upgrade-{clean_id}"
    manifest_path = backup_dir / "manifest.json"
    if not manifest_path.is_file():
        raise ValueError(f"backup {clean_id!r} not found")

    meta = json.loads(manifest_path.read_text(encoding="utf-8"))
    files_map = meta.get("files") or {}
    if not isinstance(files_map, dict) or not files_map:
        raise ValueError(f"backup {clean_id!r} manifest is empty or corrupt")

    # Verify backup archive integrity BEFORE touching live files.
    for rel, expected_sha in files_map.items():
        src = backup_dir / "files" / rel
        if not src.is_file() or _file_sha256(src) != expected_sha:
            raise ValueError(f"backup integrity check failed for {rel!r}")

    tree_dir = identity.directory / "tree"
    git_tag = meta.get("git_tag")
    git_repo = TreeGitRepo(tree_dir)
    if git_tag and git_repo.is_repo():
        _run_git(tree_dir, "config", "core.autocrlf", "false", check=False)
        git_repo.reset(git_tag)

    # Remove any tree node files not present in the backup snapshot.
    backed_node_rels = {rel for rel in files_map if rel.startswith("tree/nodes/")}
    nodes_dir = tree_dir / "nodes"
    if nodes_dir.is_dir():
        for existing in list(nodes_dir.glob("*.json")):
            rel = existing.relative_to(identity.directory).as_posix()
            if rel not in backed_node_rels:
                existing.unlink()

    # Copy every backed-up file back byte-for-byte and verify SHA-256 post-restore.
    restored_files: list[str] = []
    for rel, expected_sha in files_map.items():
        src = backup_dir / "files" / rel
        dst = identity.directory / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        if _file_sha256(dst) != expected_sha:
            raise RuntimeError(f"post-rollback SHA-256 mismatch for {rel!r}")
        restored_files.append(rel)

    if git_repo.is_repo():
        _run_git(tree_dir, "update-index", "-q", "--refresh", check=False)

    return {
        "ok": True,
        "identity": identity.id,
        "backup_id": clean_id,
        "git_tag": git_tag,
        "restored_files": sorted(restored_files),
        "verified_sha256": True,
    }
