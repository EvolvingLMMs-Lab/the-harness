"""Offline contract tests for C2 generic foundations and behavioral-difference auditor.

Covers realistic end-to-end usage of the four C2 generic foundations:
1. CodexSubscriptionBackend & StructuredChatModelBackend (ephemeral stateless flags, neutral
   protocol prompt, tolerant args_json parsing, ProcessTree cancellation).
2. Silent dynamics_flip transparent observation (`inject_local_field` stays entries[0],
   `inject_world_overview` at order=40.0 exposes profile/capabilities/memory/tree under 5.4 & 7.3).
3. Controlled single-wake multi-step receipt loop (provenance action_id per step receipt,
   structured error return, unconditional slot clearing, concurrent isolation, quota truncation,
   and clause 9.3 effective/redundant wake judgment).
4. BrowserService safe `workspace://` local preview (positive own-workspace HTML/SVG + negative
   traversal/symlink/cross-participant/SSRF blocks) and default public web search parsing & offline guard.
5. C2 evidence auditor (counterexample rejecting numeric-only changes without behavioral differences).
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from typing import Any
from urllib.error import HTTPError
import urllib.parse
import unittest
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "app"),
    str(_ROOT / "packages" / "avatar"),
    str(_ROOT / "packages" / "external-agents"),
    str(_ROOT / "packages" / "workspace"),
    str(_ROOT / "tests"),
    str(_ROOT / "tools"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import helpers  # noqa: F401,E402

from c2_autonomous_eval import (  # noqa: E402
    DEFAULT_AGENT_SPEC,
    audit_c2_evidence,
    parse_agent_spec,
    render_report_markdown,
)
from harness.app_services.browser import (  # noqa: E402
    default_public_web_search,
    parse_ddg_html_search_results,
)
from harness.host.server import HostServer  # noqa: E402
from harness.host.tasks import TaskHost  # noqa: E402
from harness.sdk import RequestCancellation, open_url  # noqa: E402
from harness_agent.world import (  # noqa: E402
    NEUTRAL_PROTOCOL_PROMPT,
    WORLD_CALL_OUTPUT_SCHEMA,
    AgentWorldRuntime,
    CodexSubscriptionBackend,
    ModelCall,
    ModelCancelledError,
    ModelOutput,
    QuotaPolicy,
    StructuredChatModelBackend,
    parse_structured_model_response,
)


def _http_json(
    base_url: str,
    method: str,
    path: str,
    *,
    token: str,
    body: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    url = f"{base_url}{path}"
    headers = {"Authorization": f"Bearer {token}"}
    try:
        with open_url(url, body=body, headers=headers, timeout=10.0, method=method) as resp:
            raw = resp.read()
            return int(getattr(resp, "status", 200) or 200), json.loads(raw.decode("utf-8")) if raw else {}
    except HTTPError as exc:
        raw = exc.read()
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else {}
        except ValueError:
            payload = {"raw": raw.decode("utf-8", errors="replace")}
        return int(exc.code), payload


class TestC2RealModelHarness(unittest.TestCase):
    """Tests covering all four C2 pure generic foundations and the C2 evidence auditor."""

    # ── 1. CodexSubscriptionBackend & StructuredChatModelBackend ──

    def test_codex_backend_flags_neutral_prompt_and_tolerant_parsing(self) -> None:
        backend = CodexSubscriptionBackend(codex_bin="codex-fake", model="gpt-5-codex", reasoning_effort="low")
        cmd = backend.build_command(
            schema_path=Path("/tmp/schema.json"),
            output_path=Path("/tmp/out.json"),
            workdir=Path("/tmp/empty"),
        )
        self.assertEqual(cmd[0], "codex-fake")
        self.assertEqual(cmd[1], "exec")
        self.assertIn("--ephemeral", cmd)
        self.assertIn("--skip-git-repo-check", cmd)
        self.assertIn("--sandbox", cmd)
        self.assertEqual(cmd[cmd.index("--sandbox") + 1], "read-only")
        self.assertIn("--output-schema", cmd)
        self.assertIn("-o", cmd)
        self.assertIn("-C", cmd)
        self.assertEqual(cmd[-1], "-")

        # Neutral prompt must NOT contain 15-item behavior checklists or scripted nudges.
        for forbidden_script_phrase in (
            "十五项",
            "MomoTalk",
            "主动对话",
            "活人感",
            "选择性沉默",
            "性格分化",
            "顺手晒出来",
            "分寸感",
        ):
            self.assertNotIn(forbidden_script_phrase, NEUTRAL_PROTOCOL_PROMPT)

        # Schema must enforce strict OpenAI structured output constraints.
        self.assertIs(WORLD_CALL_OUTPUT_SCHEMA["additionalProperties"], False)
        call_item_schema = WORLD_CALL_OUTPUT_SCHEMA["properties"]["calls"]["items"]
        self.assertIs(call_item_schema["additionalProperties"], False)
        self.assertEqual(set(call_item_schema["required"]), {"path", "program_name", "args_json"})

        # Tolerant args_json parsing: valid JSON, malformed JSON, and non-object JSON.
        raw_reply = json.dumps(
            {
                "thought": "checking calls",
                "calls": [
                    {"path": "/Agent/记忆", "program_name": "写记录", "args_json": '{"key":"k1","value":"v1"}'},
                    {"path": "/App/聊天", "program_name": "读消息", "args_json": "{broken json"},
                    {"path": "/App/朋友圈", "program_name": "读", "args_json": "[1,2,3]"},
                ],
                "continue": True,
            }
        )
        out = parse_structured_model_response(raw_reply, backend_name="codex_subscription")
        self.assertEqual(out.text, "checking calls")
        self.assertIs(out.metadata["continue"], True)
        self.assertEqual(len(out.calls), 3)
        self.assertEqual(out.calls[0].args, {"key": "k1", "value": "v1"})
        self.assertEqual(out.calls[1].args, {})
        self.assertEqual(out.calls[2].args, {})
        self.assertEqual(len(out.metadata.get("args_parse_warnings") or []), 2)

        # StructuredChatModelBackend parses fenced JSON cleanly.
        class _FakeChatReply:
            text = '```json\n{"thought":"ok","calls":[{"path":"/App/朋友圈","program_name":"读","args_json":"{}"}],"continue":false}\n```'
            usage = {"input_tokens": 12, "output_tokens": 8}
            response_id = "resp_1"
            seconds = 0.2

        class _FakeChatModel:
            def complete(self, system: str, messages: list[dict[str, Any]], *, cancellation=None):
                return _FakeChatReply()

        chat_backend = StructuredChatModelBackend(_FakeChatModel())
        chat_out = chat_backend.invoke({"slot_id": "slot_1", "entries": []})
        self.assertEqual(len(chat_out.calls), 1)
        self.assertEqual(chat_out.calls[0].path, "/App/朋友圈")
        self.assertEqual(chat_out.usage["tokens"], 20.0)

    def test_codex_backend_subprocess_cancel_via_process_tree(self) -> None:
        # Use sys.executable (never hardcoded local Python path) to simulate a slow subprocess.
        class _SlowSubprocessBackend(CodexSubscriptionBackend):
            def build_command(self, *, schema_path: Path, output_path: Path, workdir: Path) -> list[str]:
                return [sys.executable, "-c", "import time; time.sleep(30)"]

        backend = _SlowSubprocessBackend(timeout_seconds=15.0)
        cancel = RequestCancellation()

        def _trigger_cancel() -> None:
            time.sleep(0.25)
            cancel.cancel()

        t = threading.Thread(target=_trigger_cancel, daemon=True)
        t.start()
        t0 = time.monotonic()
        with self.assertRaises(ModelCancelledError):
            backend.invoke({"slot_id": "slot_cancel", "entries": []}, cancellation=cancel)
        self.assertLess(time.monotonic() - t0, 5.0)

    # ── 2. Silent dynamics_flip transparent observation & entries[0] invariant ──

    def test_silent_dynamics_flip_injects_local_field_first_and_world_overview(self) -> None:
        seen_contexts: list[dict[str, Any]] = []

        class _CaptureBackend:
            def invoke(self, context: Any, *, cancellation: Any = None) -> ModelOutput:
                seen_contexts.append(copy.deepcopy(context))
                return ModelOutput(text="observed", calls=(), usage={"calls": 1.0})

        with tempfile.TemporaryDirectory(prefix="c2_silent_flip_") as td:
            rt = AgentWorldRuntime(
                world_id="c2-flip",
                root_dir=Path(td) / "world",
                participant_id="nova",
                model_backend=_CaptureBackend(),
                quota_policy=QuotaPolicy(unit="calls", limit=10.0),
                initial_time=1000.0,
                agent_profile={
                    "display_name": "Nova",
                    "persona_summary": "curious builder",
                    "workspace_dir": str(Path(td) / "ws"),
                },
            )
            rt.start(connect_app=False)
            try:
                self.assertIsNotNone(rt.clock.next_timer_at())
                rt.advance_to_next_flip(raise_on_error=True)
                self.assertEqual(len(seen_contexts), 1)
                entries = seen_contexts[0]["entries"]
                keys = [e["key"] for e in entries]
                # Calibration check: inject_local_field MUST stay entries[0] (order=10.0)
                self.assertEqual(keys[0], "local_field")
                self.assertIn("host_metrics", keys)
                self.assertIn("dynamics", keys)
                self.assertEqual(keys[-1], "world_overview")

                overview = entries[-1]["content"]["world_overview"]
                self.assertEqual(overview["self"]["profile"]["display_name"], "Nova")
                self.assertEqual(overview["self"]["profile"]["persona_summary"], "curious builder")
                cap_paths = {c["path"] for c in overview["app_capabilities"]}
                self.assertIn("/App/浏览器", cap_paths)
                self.assertIn("/App/Terminal", cap_paths)
                self.assertIn("memory", overview)
                self.assertIn("behavior_tree", overview)

                # Every injected entry maps to an explicit /Agent:写入上下文 execution record.
                rec_by_id = {r.action_id: r for r in rt.world.execution_records()}
                for entry in entries:
                    rec = rec_by_id.get(entry["action_id"])
                    self.assertIsNotNone(rec)
                    assert rec is not None
                    self.assertEqual(rec.target_path, "/Agent")
                    self.assertEqual(rec.program_name, "写入上下文")
                self.assertEqual(rt.oracle_slots.active_slot_ids(), ())
            finally:
                rt.stop()

    # ── 3. Controlled multi-step receipt loop, error feedback, concurrency & quota ──

    def test_multi_step_receipt_loop_error_feedback_quota_and_concurrency(self) -> None:
        with tempfile.TemporaryDirectory(prefix="c2_multistep_") as td:
            step_contexts: list[dict[str, Any]] = []

            class _MultiStepBackend:
                def invoke(self, context: Any, *, cancellation: Any = None) -> ModelOutput:
                    step_contexts.append(copy.deepcopy(context))
                    entries = context["entries"]
                    step_keys = [e["key"] for e in entries if str(e["key"]).startswith("step_")]
                    if not step_keys:
                        # Step 1: write memory + intentionally trigger an invalid_args error to verify error receipt.
                        return ModelOutput(
                            text="step 1",
                            calls=(
                                ModelCall("/Agent/记忆", "写记录", {"key": "note_1", "value": "hello"}),
                                ModelCall("/Agent/记忆", "读记录", {}),  # missing 'key' -> ProgramError
                            ),
                            usage={"calls": 1.0},
                            metadata={"continue": True},
                        )
                    # Step 2: verify receipt of step 1 and read back memory, then stop.
                    return ModelOutput(
                        text="step 2",
                        calls=(ModelCall("/Agent/记忆", "读记录", {"key": "note_1"}),),
                        usage={"calls": 1.0},
                        metadata={"continue": False},
                    )

            rt = AgentWorldRuntime(
                world_id="c2-ms",
                root_dir=Path(td) / "world_ms",
                participant_id="nova",
                model_backend=_MultiStepBackend(),
                quota_policy=QuotaPolicy(unit="calls", limit=10.0),
                max_oracle_steps=4,
            )
            rt.start(connect_app=False)
            try:
                tick = rt.tick_agent(trigger={"kind": "local_field_changed", "source": "local_field"}, raise_on_error=True)
                self.assertEqual(len(step_contexts), 2)
                self.assertEqual(rt.oracle_slots.active_slot_ids(), ())
                self.assertTrue(tick["wake_effective"])
                self.assertEqual(tick["invocations"][0]["steps_executed"], 2)

                # Step 2 received step_1_results with genuine 写入上下文 action_id provenance & structured error.
                step2_entries = step_contexts[1]["entries"]
                receipt_entry = next(e for e in step2_entries if e["key"] == "step_1_results")
                rec_by_id = {r.action_id: r for r in rt.world.execution_records()}
                self.assertEqual(rec_by_id[receipt_entry["action_id"]].program_name, "写入上下文")
                s1_results = receipt_entry["content"]["results"]
                self.assertIs(s1_results[0]["ok"], True)
                self.assertIs(s1_results[1]["ok"], False)
                self.assertEqual(s1_results[1]["error"]["code"], "invalid_args")
            finally:
                rt.stop()

            # Quota truncation mid-loop: quota=1.0 allows step 1, stops cleanly before step 2, clears slot.
            class _AlwaysContinueBackend:
                def invoke(self, context: Any, *, cancellation: Any = None) -> ModelOutput:
                    return ModelOutput(
                        text="keep going",
                        calls=(ModelCall("/Agent/记忆", "列记录", {}),),
                        usage={"calls": 1.0},
                        metadata={"continue": True},
                    )

            rt_q = AgentWorldRuntime(
                world_id="c2-ms-q",
                root_dir=Path(td) / "world_q",
                participant_id="echo",
                model_backend=_AlwaysContinueBackend(),
                quota_policy=QuotaPolicy(unit="calls", limit=1.0),
                max_oracle_steps=4,
            )
            rt_q.start(connect_app=False)
            try:
                res_q = rt_q.tick_agent(trigger={"kind": "local_field_changed", "source": "local_field"}, raise_on_error=True)
                self.assertEqual(rt_q.oracle_slots.active_slot_ids(), ())
                self.assertEqual(res_q["invocations"][0]["steps_executed"], 1)
                self.assertIs(res_q["invocations"][0]["metadata"].get("quota_stopped"), True)
                # Read-only call must NOT be counted as substantive world change (clause 9.3).
                self.assertFalse(res_q["wake_effective"])
            finally:
                rt_q.stop()

            # Concurrent multi-step wakes on the same /Agent stay isolated.
            barrier = threading.Barrier(2, timeout=5.0)
            seen_by_tag: dict[str, list[str]] = {"a": [], "b": []}
            lock = threading.Lock()

            class _ConcurrentMultiStepBackend:
                def invoke(self, context: Any, *, cancellation: Any = None) -> ModelOutput:
                    tag = context["entries"][0]["content"]["blackboard"]["trigger"]["value"]["tag"]
                    step_keys = [e["key"] for e in context["entries"] if str(e["key"]).startswith("step_")]
                    if not step_keys:
                        barrier.wait()
                    with lock:
                        seen_by_tag[tag].append(context["slot_id"])
                    if not step_keys:
                        return ModelOutput(
                            text=f"{tag}-1",
                            calls=(ModelCall("/Agent/记忆", "列记录", {}),),
                            usage={"calls": 1.0},
                            metadata={"continue": True},
                        )
                    return ModelOutput(text=f"{tag}-2", calls=(), usage={"calls": 1.0}, metadata={"continue": False})

            rt_c = AgentWorldRuntime(
                world_id="c2-ms-conc",
                root_dir=Path(td) / "world_conc",
                participant_id="milo",
                model_backend=_ConcurrentMultiStepBackend(),
                quota_policy=QuotaPolicy(unit="calls", limit=10.0),
                max_oracle_steps=3,
            )
            rt_c.start(connect_app=False)
            try:
                errs: list[BaseException] = []

                def _run(tag: str) -> None:
                    try:
                        rt_c.tick_agent(
                            trigger={"kind": "local_field_changed", "source": "local_field", "tag": tag},
                            raise_on_error=True,
                        )
                    except BaseException as exc:
                        errs.append(exc)

                t1 = threading.Thread(target=_run, args=("a",))
                t2 = threading.Thread(target=_run, args=("b",))
                t1.start()
                t2.start()
                t1.join(timeout=8.0)
                t2.join(timeout=8.0)
                self.assertEqual(errs, [])
                self.assertEqual(len(seen_by_tag["a"]), 2)
                self.assertEqual(len(seen_by_tag["b"]), 2)
                self.assertEqual(len(set(seen_by_tag["a"])), 1)
                self.assertEqual(len(set(seen_by_tag["b"])), 1)
                self.assertNotEqual(seen_by_tag["a"][0], seen_by_tag["b"][0])
                self.assertEqual(rt_c.oracle_slots.active_slot_ids(), ())
            finally:
                rt_c.stop()

    # ── 4. BrowserService workspace:// preview security & public web search ──

    def test_browser_workspace_preview_security_and_offline_search(self) -> None:
        with tempfile.TemporaryDirectory(prefix="c2_browser_") as td:
            data_dir = Path(td) / "app_data"
            task_host = TaskHost(data_dir)
            server = HostServer(("127.0.0.1", 0), task_host)
            port = int(server.server_address[1])
            base_url = f"http://127.0.0.1:{port}"
            th = threading.Thread(target=server.serve_forever, daemon=True)
            th.start()
            try:
                admin = server.auth.verify_token(server.token)
                assert admin is not None
                ws_alice = data_dir / "agents" / "alice" / "workspace"
                ws_bob = data_dir / "agents" / "bob" / "workspace"

                server.platform.partners.create_partner(admin, {"partner_id": "alice", "display_name": "Alice", "workspace_dir": str(ws_alice)})
                server.platform.partners.create_partner(admin, {"partner_id": "bob", "display_name": "Bob", "workspace_dir": str(ws_bob)})
                ws_alice.mkdir(parents=True, exist_ok=True)
                ws_bob.mkdir(parents=True, exist_ok=True)
                tok_a = server.auth.issue_token("alice", label="a")["token"]
                tok_b = server.auth.issue_token("bob", label="b")["token"]

                # Alice creates HTML + SVG artifacts in her workspace; Bob creates a private HTML file.
                (ws_alice / "index.html").write_text(
                    "<html><head><title>Nova Demo</title></head><body><h1>Hello Workspace</h1></body></html>",
                    encoding="utf-8",
                )
                (ws_alice / "charts").mkdir(exist_ok=True)
                (ws_alice / "charts" / "plot.svg").write_text(
                    "<svg xmlns='http://www.w3.org/2000/svg'><text>Chart 42</text></svg>",
                    encoding="utf-8",
                )
                (ws_alice / "secret.py").write_text("print('not allowed')", encoding="utf-8")
                (ws_bob / "private.html").write_text("<html><title>Bob Secret</title></html>", encoding="utf-8")

                # Positive: Alice previews her own HTML and SVG.
                st, res_html = _http_json(base_url, "POST", "/api/browser/open", token=tok_a, body={"url": "workspace://index.html"})
                self.assertEqual(st, 201, res_html)
                self.assertEqual(res_html["page"]["title"], "Nova Demo")
                pg_id = res_html["page"]["page_id"]

                st, res_txt = _http_json(base_url, "GET", f"/api/browser/pages/{pg_id}?format=text", token=tok_a)
                self.assertEqual(st, 200, res_txt)
                self.assertIn("Hello Workspace", res_txt["text"])

                st, res_svg = _http_json(base_url, "POST", "/api/browser/open", token=tok_a, body={"url": "workspace://charts/plot.svg"})
                self.assertEqual(st, 201, res_svg)
                self.assertIn("Chart 42", res_svg["page"]["excerpt"])

                # Negative: Bob cannot read Alice's opened workspace page.
                st, _ = _http_json(base_url, "GET", f"/api/browser/pages/{pg_id}", token=tok_b)
                self.assertEqual(st, 403)

                # Negative: traversal, absolute path, drive prefix, disallowed extension, SSRF targets all blocked.
                for bad_url in (
                    "workspace://../bob/private.html",
                    "workspace:///etc/passwd",
                    "workspace://C:/Windows/win.ini",
                    "workspace://charts\\plot.svg",
                    "workspace://secret.py",
                    "http://127.0.0.1/admin",
                    "http://localhost:8781/",
                    "http://10.0.0.1/",
                    "file:///etc/passwd",
                ):
                    st, err_body = _http_json(base_url, "POST", "/api/browser/open", token=tok_a, body={"url": bad_url})
                    self.assertEqual(st, 400, (bad_url, err_body))

                # Negative: symlink inside Alice's workspace pointing to Bob's file is blocked (if OS permits creating symlinks).
                sym_path = ws_alice / "link_to_bob.html"
                try:
                    sym_path.symlink_to(ws_bob / "private.html")
                except OSError:
                    sym_path = None
                if sym_path is not None:
                    st, err_sym = _http_json(base_url, "POST", "/api/browser/open", token=tok_a, body={"url": "workspace://link_to_bob.html"})
                    self.assertEqual(st, 400, err_sym)

                # Offline guard: HARNESS_BROWSER_OFFLINE=1 prevents live web search calls.
                with mock.patch.dict(os.environ, {"HARNESS_BROWSER_OFFLINE": "1"}), \
                        mock.patch("harness.app_services.browser.default_public_web_search") as mock_web:
                    st, srch = _http_json(base_url, "POST", "/api/browser/search", token=tok_a, body={"query": "Hello Workspace"})
                    self.assertEqual(st, 200, srch)
                    self.assertEqual(len(srch["results"]), 1)
                    mock_web.assert_not_called()
            finally:
                server.shutdown()
                server.platform.close()
                server.server_close()
                th.join(timeout=5.0)

        # Public search parser + graceful degradation test (offline injectable fetcher).
        ddg_html = (
            '<html><body>'
            '<a class="result__a" href="https://duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.org%2Fguide">Guide Title</a>'
            '<a class="result__snippet">Useful guide snippet</a>'
            '</body></html>'
        )
        parsed = parse_ddg_html_search_results(ddg_html, limit=5)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["url"], "https://example.org/guide")
        self.assertEqual(parsed[0]["snippet"], "Useful guide snippet")

        def _fake_net(url: str) -> dict[str, Any]:
            host = (urllib.parse.urlsplit(url).hostname or "").lower()
            if host == "duckduckgo.com" or host.endswith(".duckduckgo.com"):
                return {"status": 200, "body": ddg_html.encode("utf-8"), "charset": "utf-8"}
            if host == "wikipedia.org" or host.endswith(".wikipedia.org"):
                return {
                    "status": 200,
                    "body": json.dumps({"query": {"search": [{"title": "Python", "snippet": "<b>Python</b> language"}]}}).encode("utf-8"),
                }
            return {
                "status": 200,
                "body": json.dumps({"hits": [{"title": "HN Post", "url": "https://news.example/hn", "points": 42, "author": "dev"}]}).encode("utf-8"),
            }

        combined = default_public_web_search("python", limit=5, fetcher=_fake_net)
        self.assertEqual(len(combined), 3)
        self.assertEqual({h["source"] for h in combined}, {"web"})

        # Network errors degrade silently to [].
        def _offline_fail(url: str) -> dict[str, Any]:
            raise OSError("network unreachable")

        self.assertEqual(default_public_web_search("python", limit=5, fetcher=_offline_fail), [])

    # ── 5. Behavioral-difference auditor rejects numeric-only changes ──

    def test_evidence_auditor_rejects_numeric_only_changes(self) -> None:
        # Counterexample: huge dynamics weight changes, zero actual behavioral events -> 0/15 emerged.
        numeric_only_evidence = {
            "meta": {"backend": "codex", "rounds_completed": 3, "port": 12345, "run_dir": "/tmp/x"},
            "platform": {
                "talk_threads": [],
                "talk_messages": [],
                "moments": [],
                "moment_likes": [],
                "moment_comments": [],
                "browser_pages": [],
                "browser_subscriptions": [],
                "terminal_execs": [],
                "showcase_items": [],
                "tasks": [],
            },
            "agents": {
                "nova": {
                    "oracle_invocation_count": 3,
                    "oracle_invocations": [],
                    "wake_triggers": [
                        {"action_id": "a1", "trigger_kind": "dynamics_flip", "woke_oracle": True, "calls_in_wake": 1, "dynamics_weight_delta": 0.99},
                    ],
                    "program_counts": {},
                    "call_timeline": [],
                    "workspace_files": [],
                    "memory_keys": [],
                    "tree_git_log": [{"sha": "00000001", "subject": "seed"}],
                },
            },
        }
        audit = audit_c2_evidence(numeric_only_evidence)
        self.assertEqual(audit["summary"]["emerged"], 0)
        self.assertEqual(audit["summary"]["weak"], 0)
        self.assertEqual(audit["summary"]["not_emerged"], 14)
        self.assertEqual(audit["summary"]["separate_test"], 1)

        report_md = render_report_markdown(numeric_only_evidence, audit)
        self.assertIn("未涌现", report_md)
        self.assertIn("原版十五项期望涌现行为逐条取证结果", report_md)
        self.assertIn("逐案完整过程实录", report_md)

    # ── 6. Default agent spec is blank/neutral (no hardcoded behavior-coaching modes) & browser obj_id resolution ──

    def test_eval_default_spec_neutral_and_spec_parser(self) -> None:
        self.assertEqual(DEFAULT_AGENT_SPEC["persona_summary"], "")
        parsed = parse_agent_spec("koko:Koko:直爽", seed=202)
        self.assertEqual(parsed["participant_id"], "koko")
        self.assertEqual(parsed["display_name"], "Koko")
        self.assertEqual(parsed["persona_summary"], "直爽")
        self.assertEqual(parsed["adaptation_seed"], 202)
        self.assertEqual(parse_agent_spec("plain")["persona_summary"], "")

    def test_browser_read_page_resolves_world_object_id(self) -> None:
        class _StubClient:
            connected = True

            def __init__(self) -> None:
                self.read_ids: list[str] = []

            def connect(self, on_event: Any = None) -> None:
                return None

            def disconnect(self) -> None:
                return None

            def browser_open(self, url: str) -> dict[str, Any]:
                return {"page": {"page_id": "pg_real_42", "id": "pg_real_42", "url": url, "title": "Example", "text": "hello"}}

            def browser_read_page(self, page_id: str, **_kw: Any) -> dict[str, Any]:
                self.read_ids.append(page_id)
                return {"page": {"page_id": page_id, "id": page_id, "url": "https://example.org", "title": "Example", "text": "body"}}

        stub = _StubClient()
        step_counter = {"n": 0}
        rt_holder: dict[str, AgentWorldRuntime] = {}

        class _TwoStepBrowserBackend:
            def invoke(self, context: Any, *, cancellation: Any = None) -> ModelOutput:
                step_counter["n"] += 1
                if step_counter["n"] == 1:
                    return ModelOutput(
                        text="open page",
                        calls=(ModelCall(path="/App/浏览器", program_name="打开网址", args={"url": "https://example.org"}),),
                        metadata={"continue": True},
                    )
                page_obj = rt_holder["rt"].world.get_object_by_path("/App/浏览器/pg_real_42")
                return ModelOutput(
                    text="read via world obj_id",
                    calls=(ModelCall(path="/App/浏览器", program_name="读页面", args={"page_id": page_obj.object_id}),),
                    metadata={"continue": False},
                )

        with tempfile.TemporaryDirectory() as td:
            rt = AgentWorldRuntime(
                world_id="c2-browser-resolve",
                root_dir=Path(td),
                participant_id="ghost",
                app_client=stub,
                model_backend=_TwoStepBrowserBackend(),
                max_oracle_steps=4,
            )
            rt_holder["rt"] = rt
            rt.start(connect_app=True)
            try:
                rt.advance_to_next_flip(raise_on_error=True)
                page_obj = rt.world.get_object_by_path("/App/浏览器/pg_real_42")
                self.assertEqual(page_obj.data.get("page_id"), "pg_real_42")
                self.assertEqual(stub.read_ids, ["pg_real_42"])
            finally:
                rt.stop()

    def test_app_sync_idempotency_and_unread_signal_lifecycle(self) -> None:
        class _SyncStubClient:
            connected = True
            participant_id = "koko"

            def connect(self, on_event: Any = None) -> None:
                return None

            def disconnect(self) -> None:
                return None

            def get_talk_messages(self, thread_id: str, **_kw: Any) -> dict[str, Any]:
                return {
                    "messages": [
                        {"id": "m1", "thread_id": thread_id, "sender_id": "owner", "text": "hello"},
                    ]
                }

            def send_talk_message(self, thread_id: str, **kw: Any) -> dict[str, Any]:
                return {
                    "message": {
                        "id": "m2",
                        "thread_id": thread_id,
                        "sender_id": "koko",
                        "text": kw.get("text", ""),
                    }
                }

            def terminal_exec(self, command: str, **_kw: Any) -> dict[str, Any]:
                return {"exec_id": "exec_1", "status": "completed", "exit_code": 0, "stdout": "ok"}

        stub = _SyncStubClient()
        step = {"n": 0}

        class _SyncBackend:
            def invoke(self, context: Any, *, cancellation: Any = None) -> ModelOutput:
                step["n"] += 1
                if step["n"] == 1:
                    return ModelOutput(
                        text="read and reply and exec",
                        calls=(
                            ModelCall(path="/App/聊天", program_name="读消息", args={"thread_id": "th_dm_1"}),
                            ModelCall(path="/App/聊天", program_name="发一条消息", args={"thread_id": "th_dm_1", "text": "hi back"}),
                            ModelCall(path="/App/Terminal", program_name="执行一条命令", args={"command": "echo ok"}),
                        ),
                        metadata={"continue": False},
                    )
                return ModelOutput(text="quiet", calls=(), metadata={"continue": False})

        with tempfile.TemporaryDirectory() as td:
            rt = AgentWorldRuntime(
                world_id="c2-sync-idempotent",
                root_dir=Path(td),
                participant_id="koko",
                app_client=stub,
                model_backend=_SyncBackend(),
            )
            rt.start(connect_app=True)
            try:
                # 1. Incoming owner DM marks /App/聊天/owner unread=True (state='unread') and triggers Wake 1.
                #    During Wake 1, reading & replying by thread_id reuses /App/聊天/owner (no duplicate
                #    /App/聊天/th_dm_1), clears unread=False, and runs terminal_exec("echo ok").
                rt.world.dispatch_event(
                    "app_external",
                    {
                        "capability": "talk",
                        "type": "talk.message.created",
                        "actor_id": "owner",
                        "payload": {"id": "m1", "thread_id": "th_dm_1", "sender_id": "owner", "text": "hello"},
                    },
                )
                self.assertEqual(step["n"], 1)
                from harness_agent.world.errors import PathError

                with self.assertRaises(PathError):
                    rt.world.resolve_path("/App/聊天/th_dm_1")
                conv_after_read = rt.world.get_object_by_path("/App/聊天/owner")
                self.assertFalse(conv_after_read.data.get("unread"))

                # 2. A second incoming owner DM marks unread=True -> signal state='unread'.
                rt.world.dispatch_event(
                    "app_external",
                    {
                        "capability": "talk",
                        "type": "talk.message.created",
                        "actor_id": "owner",
                        "payload": {"id": "m3", "thread_id": "th_dm_1", "sender_id": "owner", "text": "second msg"},
                    },
                )
                conv_unread = rt.world.get_object_by_path("/App/聊天/owner")
                self.assertTrue(conv_unread.data.get("unread"))
                local_field = rt.world.observe_field_at(None)
                entry = local_field.entries.get(conv_unread.object_id)
                self.assertIsNotNone(entry)
                assert entry is not None
                self.assertEqual(entry.payload.state, "unread")

                # 3. Subsequent SSE terminal.exec.finished echo for already-completed exec_1
                #    is deduplicated: zero revision bump and zero extra oracle wake.
                inv_before = rt.oracle_slots.invocation_count()
                term_rev_before = rt.world.get_object_by_path("/App/Terminal").revision
                rt.world.dispatch_event(
                    "app_external",
                    {
                        "capability": "terminal",
                        "type": "terminal.exec.finished",
                        "actor_id": "koko",
                        "payload": {"exec_id": "exec_1", "status": "completed", "exit_code": 0},
                    },
                )
                term_rev_after = rt.world.get_object_by_path("/App/Terminal").revision
                self.assertEqual(term_rev_before, term_rev_after)
                self.assertEqual(rt.oracle_slots.invocation_count(), inv_before)
            finally:
                rt.stop()


if __name__ == "__main__":
    unittest.main()
