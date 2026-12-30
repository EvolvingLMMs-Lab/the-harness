"""Strategy-agnostic kernel signal-field engine (clauses 5.1-5.5, 4.1, 4.2).

Computes objective emissions E(o), bottom-up containment-tree aggregations G,
bounded shortest-path local fields Field(p) aligned with `location.step_neighbors`,
transactional incremental updates, and edge-triggered deltas for subscribers.
This module depends strictly on `signal_types.py` and never on concrete strategy formulas.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping, Sequence

from harness_agent.world.execution import EventWaiter
from harness_agent.world.location import step_neighbors
from harness_agent.world.object import WorldObjectRecord
from harness_agent.world.signal_types import (
    LOCAL_FIELD_CHANGED_EVENT,
    AggregationOutput,
    ChildAggregateInput,
    EmissionOutput,
    FieldDelta,
    KernelObjectMeta,
    LocalField,
    ObjectReadView,
    SignalEntry,
    SignalFieldStrategy,
    SignalPayload,
    validate_aggregation_output,
    validate_attenuated_strength,
    validate_emission_output,
    validate_max_hops,
    validate_strategy,
)


def _merge_payload(own_payload: SignalPayload, agg: AggregationOutput) -> SignalPayload:
    if not agg.summary_patch:
        return own_payload
    merged = dict(own_payload.summary)
    merged.update(agg.summary_patch)
    return SignalPayload(
        kind=own_payload.kind,
        state=own_payload.state,
        revision=own_payload.revision,
        digest=own_payload.digest,
        summary=MappingProxyType(merged),
    )


def _object_depth(objects: Mapping[str, WorldObjectRecord], object_id: str) -> int:
    depth = 0
    cursor = objects[object_id].parent_id
    while cursor is not None:
        depth += 1
        cursor = objects[cursor].parent_id
    return depth


def _build_read_view(
    objects: Mapping[str, WorldObjectRecord],
    record: WorldObjectRecord,
    children_ids: Sequence[str],
) -> ObjectReadView:
    link_count = sum(1 for cid in children_ids if objects[cid].content.link_target is not None)
    meta = KernelObjectMeta(
        revision=record.revision,
        child_count=len(children_ids),
        link_count=link_count,
        program_count=len(record.content.programs),
    )
    # Intentionally omit object_id, name, path, and observer identity (clauses 1.3, 5.1, 5.3).
    return ObjectReadView(storage=record.content.data, meta=meta)


def _child_step_target(
    objects: Mapping[str, WorldObjectRecord],
    record: WorldObjectRecord,
) -> str | None:
    """Return the outgoing spatial-graph vertex contributed by record from record.parent_id."""
    lt = record.content.link_target
    if lt is not None:
        return lt if lt in objects else None
    return record.object_id


@dataclass(frozen=True)
class _PreparedFieldCommit:
    """Pre-validated transactional field update ready for atomic in-memory commit."""

    new_objects: Mapping[str, WorldObjectRecord]
    old_objects: Mapping[str, WorldObjectRecord]
    created_ids: frozenset[str]
    removed_ids: frozenset[str]
    moved_ids: frozenset[str]
    link_changed_id: str | None
    updated_emissions: dict[str, EmissionOutput]
    updated_effective: dict[str, tuple[float, SignalPayload]]
    updated_max_hops: dict[str, int]
    has_any_change: bool
    is_salient: bool


class SignalFieldEngine:
    """Purely derived in-memory spatial signal-field engine (never persisted to world.json)."""

    def __init__(self, strategy: SignalFieldStrategy) -> None:
        self._strategy: SignalFieldStrategy = validate_strategy(strategy)
        self._emissions: dict[str, EmissionOutput] = {}
        self._effective: dict[str, tuple[float, SignalPayload]] = {}
        self._max_hops: dict[str, int] = {}
        self._global_max_hops: int = -1
        self._children_map: dict[str | None, set[str]] = {}
        self._sources_by_location: dict[str | None, set[str]] = {}
        # _rev_edge_counts[dst][src] = multiplicity of directed edge src -> dst in G.
        self._rev_edge_counts: dict[str | None, dict[str | None, int]] = {}
        self._field_cache: dict[str | None, LocalField] = {}
        self._waiter_baselines: dict[str, tuple[str | None, dict[str, SignalEntry]]] = {}

    @property
    def strategy(self) -> SignalFieldStrategy:
        return self._strategy

    # ------------------------------------------------------------------
    # Graph edge reference-counting helpers (strict parity with location.step_neighbors)
    # ------------------------------------------------------------------

    def _add_edge(self, src: str | None, dst: str | None) -> None:
        bucket = self._rev_edge_counts.setdefault(dst, {})
        bucket[src] = bucket.get(src, 0) + 1

    def _remove_edge(self, src: str | None, dst: str | None) -> None:
        bucket = self._rev_edge_counts.get(dst)
        if not bucket:
            return
        cnt = bucket.get(src, 0)
        if cnt <= 1:
            bucket.pop(src, None)
            if not bucket:
                self._rev_edge_counts.pop(dst, None)
        else:
            bucket[src] = cnt - 1

    def _validate_source_attenuation(self, s_eff: float) -> int:
        attenuation = self._strategy.attenuation
        cutoff = attenuation.cutoff_threshold
        hops = validate_max_hops(attenuation, s_eff)
        if hops >= 0:
            validate_attenuated_strength(attenuation.attenuate(s_eff, 0), cutoff)
            if hops >= 1:
                validate_attenuated_strength(attenuation.attenuate(s_eff, 1), cutoff)
        return hops

    # ------------------------------------------------------------------
    # Full rebuild (boot / disk reload / snapshot)
    # ------------------------------------------------------------------

    def rebuild(
        self,
        objects: Mapping[str, WorldObjectRecord],
        *,
        waiters: Mapping[str, EventWaiter] | None = None,
    ) -> None:
        """Recompute all emissions, subtree aggregations, graph indices, and optional baselines."""
        children_map: dict[str | None, set[str]] = {}
        sources_by_location: dict[str | None, set[str]] = {}
        rev_edge_counts: dict[str | None, dict[str | None, int]] = {}

        def _inc_edge(src: str | None, dst: str | None) -> None:
            bucket = rev_edge_counts.setdefault(dst, {})
            bucket[src] = bucket.get(src, 0) + 1

        for obj_id, rec in objects.items():
            children_map.setdefault(rec.parent_id, set()).add(obj_id)
            sources_by_location.setdefault(rec.content.current_location, set()).add(obj_id)
            # Edge 1: object -> parent_id (moving "..").
            _inc_edge(obj_id, rec.parent_id)
            # Edge 2: parent_id -> object (or link_target if link points to live object).
            target = _child_step_target(objects, rec)
            if target is not None:
                _inc_edge(rec.parent_id, target)

        emissions: dict[str, EmissionOutput] = {}
        for obj_id, rec in objects.items():
            child_ids = sorted(children_map.get(obj_id, ()))
            view = _build_read_view(objects, rec, child_ids)
            emissions[obj_id] = validate_emission_output(self._strategy.emission.compute_emission(view))

        # Post-order bottom-up aggregation over the acyclic containment tree.
        ordered_bottom_up = sorted(
            objects.keys(),
            key=lambda oid: (-_object_depth(objects, oid), oid),
        )
        effective: dict[str, tuple[float, SignalPayload]] = {}
        max_hops_map: dict[str, int] = {}
        global_max_hops = -1
        for obj_id in ordered_bottom_up:
            own = emissions[obj_id]
            child_ids = sorted(children_map.get(obj_id, ()))
            child_inputs = [
                ChildAggregateInput(effective_strength=effective[cid][0])
                for cid in child_ids
            ]
            agg = validate_aggregation_output(self._strategy.aggregation.aggregate_subtree(own, child_inputs))
            eff_payload = _merge_payload(own.payload, agg)
            effective[obj_id] = (agg.effective_strength, eff_payload)
            hops = self._validate_source_attenuation(agg.effective_strength)
            max_hops_map[obj_id] = hops
            if hops > global_max_hops:
                global_max_hops = hops

        self._emissions = emissions
        self._effective = effective
        self._max_hops = max_hops_map
        self._global_max_hops = global_max_hops
        self._children_map = children_map
        self._sources_by_location = sources_by_location
        self._rev_edge_counts = rev_edge_counts
        self._field_cache = {}

        if waiters is not None:
            self._waiter_baselines = {}
            for waiter in waiters.values():
                if waiter.category == "signal" and waiter.event_type == LOCAL_FIELD_CHANGED_EVENT:
                    self._init_waiter_baseline(waiter, objects)

    # ------------------------------------------------------------------
    # Transactional incremental update (prepare before commit; commit after persist)
    # ------------------------------------------------------------------

    def prepare_commit(
        self,
        *,
        old_objects: Mapping[str, WorldObjectRecord],
        new_objects: Mapping[str, WorldObjectRecord],
        created_ids: set[str],
        removed_ids: set[str],
        mutated_self_id: str | None,
        moved_ids: set[str],
        link_changed_id: str | None,
        removed_parent_ids: set[str | None],
    ) -> _PreparedFieldCommit:
        """Compute and validate incremental emission & aggregation updates without mutating engine state."""
        eps = self._strategy.change_epsilon

        # Identify every object whose read view (storage or KernelObjectMeta) changed.
        emission_dirty: set[str] = set()
        for cid in created_ids:
            if cid in new_objects:
                emission_dirty.add(cid)
                pid = new_objects[cid].parent_id
                if pid is not None and pid in new_objects:
                    emission_dirty.add(pid)
        if mutated_self_id is not None and mutated_self_id in new_objects:
            emission_dirty.add(mutated_self_id)
        if link_changed_id is not None and link_changed_id in new_objects:
            pid = new_objects[link_changed_id].parent_id
            if pid is not None and pid in new_objects:
                emission_dirty.add(pid)
        for pid in removed_parent_ids:
            if pid is not None and pid in new_objects:
                emission_dirty.add(pid)

        def _candidate_children(parent_id: str) -> list[str]:
            # Derive updated direct children of parent_id without full-world scan.
            base = set(self._children_map.get(parent_id, ()))
            base.difference_update(removed_ids)
            for cid in created_ids:
                rec = new_objects.get(cid)
                if rec is not None and rec.parent_id == parent_id:
                    base.add(cid)
            return sorted(base)

        updated_emissions: dict[str, EmissionOutput] = {}
        for oid in emission_dirty:
            child_ids = _candidate_children(oid)
            view = _build_read_view(new_objects, new_objects[oid], child_ids)
            updated_emissions[oid] = validate_emission_output(self._strategy.emission.compute_emission(view))

        # Collect affected nodes and their ancestors, grouped by depth for strict bottom-up pass.
        nodes_by_depth: dict[int, set[str]] = {}
        for oid in emission_dirty:
            cursor: str | None = oid
            while cursor is not None and cursor in new_objects:
                depth = _object_depth(new_objects, cursor)
                nodes_by_depth.setdefault(depth, set()).add(cursor)
                cursor = new_objects[cursor].parent_id

        updated_effective: dict[str, tuple[float, SignalPayload]] = {}
        updated_max_hops: dict[str, int] = {}
        active_dirty: set[str] = set(emission_dirty)
        any_effective_changed = False
        salient_signal_change = False

        for depth in sorted(nodes_by_depth.keys(), reverse=True):
            for oid in sorted(nodes_by_depth[depth]):
                if oid not in active_dirty:
                    continue
                own = updated_emissions[oid] if oid in updated_emissions else self._emissions[oid]
                child_ids = _candidate_children(oid)
                child_inputs: list[ChildAggregateInput] = []
                for cid in child_ids:
                    if cid in updated_effective:
                        cs = updated_effective[cid][0]
                    else:
                        cs = self._effective[cid][0]
                    child_inputs.append(ChildAggregateInput(effective_strength=cs))
                agg = validate_aggregation_output(
                    self._strategy.aggregation.aggregate_subtree(own, child_inputs)
                )
                new_eff_s = agg.effective_strength
                new_eff_payload = _merge_payload(own.payload, agg)
                hops = self._validate_source_attenuation(new_eff_s)

                old_eff = self._effective.get(oid)
                if old_eff is None:
                    changed = True
                    salient = True
                else:
                    old_s, old_p = old_eff
                    strength_changed = abs(new_eff_s - old_s) > eps
                    payload_changed = new_eff_payload != old_p
                    changed = strength_changed or payload_changed
                    salient = strength_changed or (
                        (new_eff_payload.kind, new_eff_payload.state, new_eff_payload.summary)
                        != (old_p.kind, old_p.state, old_p.summary)
                    )

                updated_effective[oid] = (new_eff_s, new_eff_payload)
                updated_max_hops[oid] = hops
                if changed:
                    any_effective_changed = True
                    if salient:
                        salient_signal_change = True
                    parent_id = new_objects[oid].parent_id
                    if parent_id is not None and parent_id in new_objects:
                        active_dirty.add(parent_id)

        structural_or_move = bool(created_ids or removed_ids or moved_ids or link_changed_id is not None)
        has_any_change = structural_or_move or any_effective_changed
        is_salient = structural_or_move or salient_signal_change

        return _PreparedFieldCommit(
            new_objects=new_objects,
            old_objects=old_objects,
            created_ids=frozenset(created_ids),
            removed_ids=frozenset(removed_ids),
            moved_ids=frozenset(moved_ids),
            link_changed_id=link_changed_id,
            updated_emissions=updated_emissions,
            updated_effective=updated_effective,
            updated_max_hops=updated_max_hops,
            has_any_change=has_any_change,
            is_salient=is_salient,
        )

    def commit_prepared(
        self,
        prepared: _PreparedFieldCommit,
        *,
        added_waiters: Sequence[EventWaiter] = (),
        removed_waiter_ids: Sequence[str] = (),
    ) -> None:
        """Apply a previously validated _PreparedFieldCommit atomically in memory."""
        old_objects = prepared.old_objects
        new_objects = prepared.new_objects

        # 1. Remove deleted objects from maps and reverse graph.
        for rid in prepared.removed_ids:
            self._emissions.pop(rid, None)
            self._effective.pop(rid, None)
            self._max_hops.pop(rid, None)
            self._children_map.pop(rid, None)
            self._sources_by_location.pop(rid, None)
            old_rec = old_objects.get(rid)
            if old_rec is not None:
                siblings = self._children_map.get(old_rec.parent_id)
                if siblings is not None:
                    siblings.discard(rid)
                    if not siblings:
                        self._children_map.pop(old_rec.parent_id, None)
                loc_set = self._sources_by_location.get(old_rec.content.current_location)
                if loc_set is not None:
                    loc_set.discard(rid)
                    if not loc_set:
                        self._sources_by_location.pop(old_rec.content.current_location, None)
                self._remove_edge(rid, old_rec.parent_id)
                old_target = _child_step_target(old_objects, old_rec)
                if old_target is not None:
                    self._remove_edge(old_rec.parent_id, old_target)
            # No live edge can terminate at a removed vertex.
            self._rev_edge_counts.pop(rid, None)

        # 2. Add newly created objects.
        for cid in prepared.created_ids:
            rec = new_objects.get(cid)
            if rec is None:
                continue
            self._children_map.setdefault(rec.parent_id, set()).add(cid)
            self._sources_by_location.setdefault(rec.content.current_location, set()).add(cid)
            self._add_edge(cid, rec.parent_id)
            target = _child_step_target(new_objects, rec)
            if target is not None:
                self._add_edge(rec.parent_id, target)

        # 3. Update moved objects' location buckets.
        for mid in prepared.moved_ids:
            old_rec = old_objects.get(mid)
            new_rec = new_objects.get(mid)
            if old_rec is not None:
                old_loc = old_rec.content.current_location
                old_set = self._sources_by_location.get(old_loc)
                if old_set is not None:
                    old_set.discard(mid)
                    if not old_set:
                        self._sources_by_location.pop(old_loc, None)
            if new_rec is not None:
                self._sources_by_location.setdefault(new_rec.content.current_location, set()).add(mid)

        # 4. Update link edge if an existing object changed link_target.
        if prepared.link_changed_id is not None:
            lid = prepared.link_changed_id
            old_rec = old_objects.get(lid)
            new_rec = new_objects.get(lid)
            if old_rec is not None and new_rec is not None:
                old_target = _child_step_target(old_objects, old_rec)
                new_target = _child_step_target(new_objects, new_rec)
                if old_target != new_target:
                    if old_target is not None:
                        self._remove_edge(old_rec.parent_id, old_target)
                    if new_target is not None:
                        self._add_edge(new_rec.parent_id, new_target)

        # 5. Merge updated emissions, effective strengths, and max_hops.
        self._emissions.update(prepared.updated_emissions)
        self._effective.update(prepared.updated_effective)
        self._max_hops.update(prepared.updated_max_hops)
        self._global_max_hops = max(self._max_hops.values(), default=-1)

        if prepared.has_any_change:
            self._field_cache.clear()

        # 6. Update waiter baselines for removed and newly registered local_field_changed waiters.
        for wid in removed_waiter_ids:
            self._waiter_baselines.pop(wid, None)
        for waiter in added_waiters:
            if waiter.category == "signal" and waiter.event_type == LOCAL_FIELD_CHANGED_EVENT:
                self._init_waiter_baseline(waiter, new_objects)

    # ------------------------------------------------------------------
    # Objective LocalField computation Field(p)
    # ------------------------------------------------------------------

    def local_field_at(self, location: str | None) -> LocalField:
        """Return the objective LocalField Field(p) at location vertex p (observer-independent)."""
        cached = self._field_cache.get(location)
        if cached is not None:
            return cached

        if self._global_max_hops < 0:
            empty = LocalField(location=location)
            self._field_cache[location] = empty
            return empty

        attenuation = self._strategy.attenuation
        cutoff = attenuation.cutoff_threshold
        max_depth = self._global_max_hops

        # Bounded reverse BFS in G^rev from p computes exact shortest-path distances d_G(u, p).
        visited: set[str | None] = {location}
        queue: deque[tuple[str | None, int]] = deque([(location, 0)])
        entries: dict[str, SignalEntry] = {}

        while queue:
            vertex, dist = queue.popleft()
            sources_here = self._sources_by_location.get(vertex)
            if sources_here:
                for source_id in sources_here:
                    if dist > self._max_hops.get(source_id, -1):
                        continue
                    s_eff, eff_payload = self._effective[source_id]
                    s_r = validate_attenuated_strength(attenuation.attenuate(s_eff, dist), cutoff)
                    if s_r > 0.0:
                        entries[source_id] = SignalEntry(
                            source_id=source_id,
                            received_strength=s_r,
                            payload=eff_payload,
                        )
            if dist < max_depth:
                incoming = self._rev_edge_counts.get(vertex)
                if incoming:
                    next_dist = dist + 1
                    for prev_vertex in incoming:
                        if prev_vertex not in visited:
                            visited.add(prev_vertex)
                            queue.append((prev_vertex, next_dist))

        local_field = LocalField(location=location, entries=MappingProxyType(entries))
        self._field_cache[location] = local_field
        return local_field

    def effective_signal(self, object_id: str) -> tuple[float, SignalPayload] | None:
        """Return (effective_strength, effective_payload) for an existing object (host inspection)."""
        return self._effective.get(object_id)

    def base_emission(self, object_id: str) -> EmissionOutput | None:
        """Return base EmissionOutput from E(o) for an existing object (host inspection)."""
        return self._emissions.get(object_id)

    # ------------------------------------------------------------------
    # Edge-triggered subscriber baselines and delta computation (5.4)
    # ------------------------------------------------------------------

    def _filtered_entries_for_waiter(
        self,
        waiter: EventWaiter,
        full_field: LocalField,
    ) -> dict[str, SignalEntry]:
        # Exclude self-echo (source_id == waiter.object_id) to prevent self-excitation loops.
        return {
            source_id: entry
            for source_id, entry in full_field.entries.items()
            if source_id != waiter.object_id
        }

    def _init_waiter_baseline(
        self,
        waiter: EventWaiter,
        objects: Mapping[str, WorldObjectRecord],
    ) -> None:
        rec = objects.get(waiter.object_id)
        if rec is None:
            return
        loc = rec.content.current_location
        full_field = self.local_field_at(loc)
        self._waiter_baselines[waiter.waiter_id] = (loc, self._filtered_entries_for_waiter(waiter, full_field))

    def consume_waiter_delta(
        self,
        waiter: EventWaiter,
        objects: Mapping[str, WorldObjectRecord],
    ) -> tuple[FieldDelta, LocalField]:
        """Compute FieldDelta for waiter against its baseline and advance baseline on change."""
        rec = objects[waiter.object_id]
        new_loc = rec.content.current_location
        full_field = self.local_field_at(new_loc)
        new_entries = self._filtered_entries_for_waiter(waiter, full_field)

        baseline = self._waiter_baselines.get(waiter.waiter_id)
        if baseline is None:
            self._waiter_baselines[waiter.waiter_id] = (new_loc, new_entries)
            return (
                FieldDelta(location=new_loc, previous_location=new_loc, moved=False),
                full_field,
            )

        old_loc, old_entries = baseline
        moved = new_loc != old_loc
        eps = self._strategy.change_epsilon

        added_list = [entry for sid, entry in new_entries.items() if sid not in old_entries]
        added_list.sort(key=lambda e: (-e.received_strength, e.source_id))

        removed_list = sorted(sid for sid in old_entries if sid not in new_entries)

        updated_list: list[SignalEntry] = []
        for sid, new_entry in new_entries.items():
            old_entry = old_entries.get(sid)
            if old_entry is None:
                continue
            if (
                abs(new_entry.received_strength - old_entry.received_strength) > eps
                or new_entry.payload != old_entry.payload
            ):
                updated_list.append(new_entry)
        updated_list.sort(key=lambda e: (-e.received_strength, e.source_id))

        delta = FieldDelta(
            location=new_loc,
            previous_location=old_loc,
            moved=moved,
            added=tuple(added_list),
            updated=tuple(updated_list),
            removed=tuple(removed_list),
        )
        if not delta.is_empty():
            self._waiter_baselines[waiter.waiter_id] = (new_loc, new_entries)
        return delta, full_field

    # ------------------------------------------------------------------
    # Ephemeral snapshot computation for uncommitted staged frames
    # ------------------------------------------------------------------

    @classmethod
    def compute_local_field_snapshot(
        cls,
        strategy: SignalFieldStrategy,
        objects: Mapping[str, WorldObjectRecord],
        location: str | None,
    ) -> LocalField:
        """Compute Field(location) on a staged object snapshot without mutating committed state."""
        engine = cls(strategy)
        engine.rebuild(objects)
        return engine.local_field_at(location)

    @staticmethod
    def verify_step_neighbors_parity(
        objects: Mapping[str, WorldObjectRecord],
        vertex: str | None,
    ) -> list[str | None]:
        """Expose canonical step_neighbors helper used by the spatial graph."""
        return step_neighbors(objects, vertex)
