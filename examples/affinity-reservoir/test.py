"""Offline self-test for the standalone `affinity_reservoir` skill."""

from pathlib import Path
import runpy

if "main" not in globals():
    _ns = runpy.run_path(str(Path(__file__).resolve().with_name("program.py")))
    main = _ns["main"]
    evaluate_reservoir = _ns["evaluate_reservoir"]
    extract_event_facets = _ns["extract_event_facets"]


def _pr(seq, number, title, ts, *, author="SihanXU", files=None, body="", additions=None, deletions=None):
    data = {
        "kind": "PullRequest",
        "repo": "org/the-harness",
        "number": number,
        "title": title,
        "author": author,
        "reason": "subscribed",
        "addressed": True,
    }
    if files is not None:
        data["files"] = files
    if body:
        data["body"] = body
    if additions is not None:
        data["additions"] = additions
    if deletions is not None:
        data["deletions"] = deletions
    return {"seq": seq, "time": float(ts), "kind": "github.notification", "scope": "world", "data": data}


# 1. Unrelated same-author PRs stay isolated into separate clusters.
t0 = 1000.0
pr_ci = _pr(1, 631, "chore(ci): cache python registry check", t0, files=[".github/workflows/registry.yml"])
pr_qq = _pr(2, 632, "feat(qq): add sandbox message simulator", t0 + 10, files=["packages/qq/simulator.py"])
snap_iso = evaluate_reservoir([pr_ci, pr_qq], now=t0 + 10, policy={"initial_s": 60.0, "bonus_s": 45.0})
assert len(snap_iso["clusters"]) == 2, f"expected 2 isolated clusters, got {len(snap_iso['clusters'])}"
assert snap_iso["ready_cluster"] is None

# 2. Correlated PRs coalesce, extend budget, and rank causally (#628 before #629).
pr_628 = _pr(10, 628, "feat(app): render skill tree canvas", t0, files=["packages/app/ui/skill_tree.mjs"])
pr_629 = _pr(
    11,
    629,
    "feat(app): wire skill tree zoom follow-up to #628",
    t0 + 20,
    files=["packages/app/ui/skill_tree.mjs", "packages/app/ui/skill_tree.css"],
    body="Builds on #628.",
)
pr_631 = _pr(12, 631, "chore(ci): harden release workflow", t0 + 20, files=[".github/workflows/release.yml"])

# At t0 + 75, Cluster A (#628+#629) still holds because #629 extended its budget; #631 also holds (due t0+80).
hold_res = main(event=pr_631, waiting=[pr_628, pr_629, pr_631], now=t0 + 75, initial_s=60.0, bonus_s=45.0)
assert hold_res.get("holding") is True
assert hold_res.get("escalate") is None
assert hold_res.get("recheck_in") is not None and 4.5 <= hold_res["recheck_in"] <= 5.5

# At t0 + 81, Cluster B (#631) fires alone in escalate mode while Cluster A still waits.
fire_b = main(event=pr_628, waiting=[pr_628, pr_629, pr_631], now=t0 + 81, initial_s=60.0, bonus_s=45.0)
assert fire_b.get("escalate"), fire_b
assert fire_b["consume_seqs"] == [12], fire_b
assert fire_b["recheck_in"] is not None and fire_b["recheck_in"] > 0.0

# Once Cluster A reaches its extended deadline, mode="gate" emits ready=True in causal order [10, 11].
gate_a = main(event=pr_629, waiting=[pr_628, pr_629], now=t0 + 200, initial_s=60.0, bonus_s=45.0, mode="gate")
assert gate_a.get("ready") is True, gate_a
assert gate_a["consume_seqs"] == [10, 11], gate_a
assert gate_a["recheck_in"] is None

# 3. Same-entity rapid pushes deduplicate load while preserving all raw events.
push1 = _pr(20, 629, "feat(app): wire skill tree", t0, additions=200, deletions=50)
push2 = _pr(21, 629, "feat(app): wire skill tree", t0 + 5, additions=220, deletions=55)
push3 = _pr(22, 629, "feat(app): wire skill tree", t0 + 10, additions=220, deletions=55)
snap_push = evaluate_reservoir([push1, push2, push3], now=t0 + 10, policy={"initial_s": 60.0, "max_load": 4.0})
assert len(snap_push["clusters"]) == 1
assert snap_push["ready_cluster"] is None
assert snap_push["clusters"][0]["entity_count"] == 1
assert snap_push["clusters"][0]["ordered_seqs"] == [20, 21, 22]

# 4. max_load and max_age_s guarantee termination.
heavy = _pr(30, 700, "refactor(core): large rewrite", t0, additions=1600, deletions=400)
heavy_res = main(event=heavy, waiting=[heavy], now=t0, initial_s=600.0, max_load=4.0)
assert heavy_res.get("escalate") and "trigger=max_load" in heavy_res["escalate"]
assert heavy_res["consume_seqs"] == [30]

stream = [_pr(40 + i, 800 + i, f"fix(ui): patch {i}", t0 + i * 20, files=["packages/app/ui/app.mjs"]) for i in range(6)]
snap_age = evaluate_reservoir(stream, now=t0 + 110, policy={"initial_s": 60.0, "bonus_s": 60.0, "max_s": 120.0, "max_age_s": 100.0, "max_load": 50.0})
assert snap_age["ready_cluster"] is not None
assert snap_age["ready_cluster"]["fire_reason"] == "max_age"

# 5. Busy chat defers without consuming.
busy_res = main(event=heavy, waiting=[heavy], now=t0, chat_busy=True, initial_s=600.0, max_load=4.0)
assert busy_res.get("holding") is True and busy_res.get("deferred_busy") is True
assert "escalate" not in busy_res and "consume_seqs" not in busy_res

# 6. Fileless watched GitHub notification payloads cluster via body paths/refs while isolating template-only peers.
tpl = "## What problem this solves\n{desc}\n## Verification evidence\n- [x] Ran checks locally\n## AI assistance\n- [x] AI-assisted\n"
fl_1 = _pr(50, 710, "fix(app): normalize panel scroll height", t0, body=tpl.format(desc="Updates `packages/app/ui/static/js/panel.js`."))
fl_2 = _pr(51, 711, "fix(app): follow-up panel resize observer", t0 + 15, body=tpl.format(desc="Builds on #710 in `packages/app/ui/static/js/panel.js`."))
fl_3 = _pr(52, 712, "chore(ci): tune release matrix cache", t0 + 20, body=tpl.format(desc="Adjusts `.github/workflows/release.yml` caching."))
snap_fl = evaluate_reservoir([fl_1, fl_2, fl_3], now=t0 + 20, policy={"initial_s": 60.0, "bonus_s": 45.0})
fl_groups = [[e["data"]["number"] for e in c["ordered_events"]] for c in snap_fl["clusters"]]
assert fl_groups == [[710, 711], [712]], f"unexpected fileless groups: {fl_groups}"
