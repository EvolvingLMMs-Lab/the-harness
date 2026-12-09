---
agent: patch
---
Fixed `Tree.restore_node_snapshot()` indexing `self._stats["nodes"]` instead of `self._stats` (fixing provenance rollback and preventing phantom `"nodes": {}` corruption in `tree-stats.json`), and fixed `_match_value()`/`holds()` to evaluate all operators in multi-operator `match` dicts and guard against `TypeError` on mismatched types.
