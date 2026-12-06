"""Cross-frontend SSOT contract tests locking Web GUI (chat.js), Terminal TUI (tui/agent.py),
and CLI (harness_agent/cli.py) to identical approval semantics and quiet-background folding."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest

import helpers  # noqa: F401
from harness.runtime.safety import approval as approval_ssot
from harness.tui import agent as tui_agent
from harness_agent.cli import format_cli_approval


class CrossFrontendGhostParityTests(unittest.TestCase):
    def test_approval_ssot_parity_across_web_tui_and_cli(self):
        raw_request = {
            "kind": "other",
            "title": "Run shell command",
            "input": {"command": "git push origin main", "cwd": "/repo"},
        }
        presented = approval_ssot.present(raw_request, place_name="demo-repo")
        card_record = {
            "event": "approval",
            "id": "apr_000000000004",
            "state": "waiting",
            "place": "demo-repo",
            **presented,
        }

        # 1. CLI formatter
        cli_text = format_cli_approval(raw_request)
        self.assertIn("Push commits to remote", cli_text)
        self.assertIn("git push origin main", cli_text)
        self.assertIn("Send / Push", cli_text)
        self.assertNotIn("{", cli_text)
        self.assertNotIn("other", cli_text.lower())

        # 2. TUI lines, approval_ask, and cross-chat notice
        tui_line = tui_agent.lines(card_record)[0][0]
        tui_ask = tui_agent.approval_ask(card_record)
        tui_notice = tui_agent.notice("demo-repo", [card_record])[0]
        for text in (tui_line, tui_ask["what"], tui_notice):
            self.assertIn("Push commits to remote: git push origin main", text)
            self.assertNotIn("{", text)
            self.assertNotIn("apr_000000000004", text)
        self.assertIn("Send / Push", tui_ask["why"])
        self.assertNotIn("other", tui_ask["why"].lower())
        self.assertNotIn("apr_000000000004", tui_ask["why"])

        # 3. Web chat.js (real Node.js execution, both en and zh)
        if shutil.which("node") is not None:
            static_js = Path(__file__).resolve().parents[1] / "packages" / "app" / "ui" / "static" / "js"
            chat_js = (static_js / "chat.js").as_uri()
            i18n_js = (static_js / "i18n.js").as_uri()
            script = f"""
globalThis.location = {{ origin: 'http://127.0.0.1', search: '' }};
globalThis.window = {{ location: globalThis.location }};
globalThis.document = {{ documentElement: {{ lang: 'en' }} }};
const i18n = await import({json.dumps(i18n_js)});
const mod = await import({json.dumps(chat_js)});
i18n.setLanguage('en');
const enHtml = mod.approvalCard({json.dumps(card_record)}, {{ name: 'Ghost', titles: {{}} }});
i18n.setLanguage('zh');
const zhHtml = mod.approvalCard({json.dumps(card_record)}, {{ name: 'Ghost', titles: {{}} }});
console.log(JSON.stringify({{ enHtml, zhHtml }}));
"""
            done = subprocess.run(
                ["node", "--input-type=module", "-e", script],
                capture_output=True, text=True, encoding="utf-8", check=True, timeout=15,
            )
            rendered = json.loads(done.stdout)
            en_html = rendered["enHtml"]
            zh_html = rendered["zhHtml"]
            self.assertIn("Push commits to remote", en_html)
            self.assertIn("git push origin main", en_html)
            self.assertIn("Send / Push", en_html)
            self.assertNotIn(" · other", en_html)
            self.assertIn("推送提交到远端", zh_html)
            self.assertIn("发送 / 推送", zh_html)

    def test_quiet_background_folding_parity_across_web_and_tui(self):
        records = [
            {"seq": 1, "event": "event", "kind": "folder.changed", "data": {}},
            {"seq": 2, "event": "event", "kind": "folder.changed", "data": {}},
            {"seq": 3, "event": "event", "kind": "folder.changed", "data": {}},
            {"seq": 4, "event": "reaction", "node": "unhandled_world", "about": "wake System 2"},
            {"seq": 5, "event": "woken", "why": ["3 file(s) changed"]},
            {"seq": 6, "event": "done", "note": "quiet observation"},
            {"seq": 7, "event": "user", "text": "status?"},
            {"seq": 8, "event": "reply", "text": "All good."},
        ]

        # TUI folds the 6 quiet background rows into 1 compact summary + user + reply = 3 rows
        tui_folded = tui_agent.fold_quiet_records(records)
        self.assertEqual(len(tui_folded), 3)
        self.assertEqual(tui_folded[0]["event"], "quiet_cluster")
        tui_summary = tui_agent.lines(tui_folded[0])[0][0]
        self.assertIn("background", tui_summary)
        self.assertIn("3 events", tui_summary)
        self.assertIn("1 wake", tui_summary)
        # Human message events are NEVER folded
        human_msg = {"seq": 9, "event": "event", "kind": "chat.message", "data": {"from": "Alice", "text": "hi"}}
        self.assertEqual(len(tui_agent.fold_quiet_records([records[0], human_msg, records[1]])), 3)

        # Web chat.js folds the exact same 6 quiet background rows into 1 <details class="pe quiet-run"> + user + reply = 3 rows
        if shutil.which("node") is not None:
            static_js = Path(__file__).resolve().parents[1] / "packages" / "app" / "ui" / "static" / "js"
            chat_js = (static_js / "chat.js").as_uri()
            i18n_js = (static_js / "i18n.js").as_uri()
            script = f"""
globalThis.location = {{ origin: 'http://127.0.0.1', search: '' }};
globalThis.window = {{ location: globalThis.location }};
globalThis.document = {{ documentElement: {{ lang: 'en' }} }};
const i18n = await import({json.dumps(i18n_js)});
const mod = await import({json.dumps(chat_js)});
i18n.setLanguage('en');
const enRows = mod.rows({json.dumps(records)}, {{ name: 'Ghost', titles: {{}}, thinking: false, busy: false, backgroundActivity: 'collapsed' }});
i18n.setLanguage('zh');
const zhRows = mod.rows({json.dumps(records)}, {{ name: 'Ghost', titles: {{}}, thinking: false, busy: false, backgroundActivity: 'collapsed' }});
console.log(JSON.stringify({{ enRows, zhRows }}));
"""
            done = subprocess.run(
                ["node", "--input-type=module", "-e", script],
                capture_output=True, text=True, encoding="utf-8", check=True, timeout=15,
            )
            data = json.loads(done.stdout)
            web_rows = data["enRows"]
            self.assertEqual(len(web_rows), len(tui_folded))
            self.assertIn('class="pe quiet-run"', web_rows[0])
            self.assertIn("3 events", web_rows[0])
            self.assertIn("1 wake", web_rows[0])
            self.assertIn("3 条事件", data["zhRows"][0])
            self.assertIn("1 次唤醒", data["zhRows"][0])

    def test_consecutive_silent_wakes_with_steps_fold_identically_in_web_and_tui(self):
        records = [
            {"seq": 1, "event": "user", "text": "watch repo", "time": 100.0},
            {"seq": 2, "event": "reply", "text": "watching", "time": 102.0},
            {"seq": 3, "event": "woken", "why": ["active_idle"], "time": 200.0},
            {"seq": 4, "event": "task_step", "kind": "skill", "skill": "run", "ok": True, "args": {"command": "git status"}, "time": 201.0},
            {"seq": 5, "event": "done", "note": "quiet", "time": 202.0},
            {"seq": 6, "event": "woken", "why": ["active_idle"], "time": 500.0},
            {"seq": 7, "event": "task_step", "kind": "skill", "skill": "read", "ok": True, "args": {"path": "a.py"}, "time": 501.0},
            {"seq": 8, "event": "task_step", "kind": "skill", "skill": "run", "ok": True, "args": {"command": "git diff"}, "time": 503.0},
            {"seq": 9, "event": "done", "note": "still quiet", "time": 504.0},
        ]
        tui_folded = tui_agent.fold_quiet_records(records)
        self.assertEqual(len(tui_folded), 3)
        self.assertEqual(tui_folded[2]["event"], "quiet_cluster")
        tui_line = tui_agent.lines(tui_folded[2])[0][0]
        self.assertIn("2 wakes", tui_line)
        self.assertIn("3 steps", tui_line)

        if shutil.which("node") is not None:
            static_js = Path(__file__).resolve().parents[1] / "packages" / "app" / "ui" / "static" / "js"
            chat_js = (static_js / "chat.js").as_uri()
            i18n_js = (static_js / "i18n.js").as_uri()
            script = f"""
globalThis.location = {{ origin: 'http://127.0.0.1', search: '' }};
globalThis.window = {{ location: globalThis.location }};
globalThis.document = {{ documentElement: {{ lang: 'en' }} }};
const i18n = await import({json.dumps(i18n_js)});
const mod = await import({json.dumps(chat_js)});
i18n.setLanguage('en');
console.log(JSON.stringify(mod.rows({json.dumps(records)}, {{ name: 'Ghost', titles: {{}}, thinking: false, busy: false, backgroundActivity: 'collapsed' }})));
"""
            done = subprocess.run(
                ["node", "--input-type=module", "-e", script],
                capture_output=True, text=True, encoding="utf-8", check=True, timeout=15,
            )
            web_rows = json.loads(done.stdout)
            self.assertEqual(len(web_rows), len(tui_folded))
            self.assertIn('class="pe quiet-run"', web_rows[2])
            self.assertIn("2 wakes", web_rows[2])
            self.assertIn("3 steps", web_rows[2])

    def test_internal_evolution_records_fold_identically_in_tui_and_web(self):
        from harness.tui import agent as tui_agent

        records = [
            {"seq": 1, "event": "user", "text": "Ignore routine reconnects", "time": 100.0},
            {"seq": 2, "event": "learned", "kind": "reaction", "name": "ignore_reconnect", "evidence": "proposed", "time": 102.0},
            {"seq": 3, "event": "action", "verb": "tree_evolve", "args": {"op": "add", "name": "ignore_reconnect"}, "time": 103.0},
            {"seq": 4, "event": "outcome", "verb": "tree_evolve", "end": "done", "time": 104.0},
            {"seq": 5, "event": "reply", "text": "Got it, I will keep quiet on routine reconnects.", "time": 105.0},
        ]
        tui_folded = tui_agent.fold_quiet_records(records)
        self.assertEqual(len(tui_folded), 3)
        self.assertEqual(tui_folded[1]["event"], "quiet_cluster")
        self.assertIn("1 update", tui_agent.lines(tui_folded[1])[0][0])

        if shutil.which("node") is not None:
            static_js = Path(__file__).resolve().parents[1] / "packages" / "app" / "ui" / "static" / "js"
            chat_js = (static_js / "chat.js").as_uri()
            i18n_js = (static_js / "i18n.js").as_uri()
            script = f"""
globalThis.location = {{ origin: 'http://127.0.0.1', search: '' }};
globalThis.window = {{ location: globalThis.location }};
globalThis.document = {{ documentElement: {{ lang: 'en' }} }};
const i18n = await import({json.dumps(i18n_js)});
const mod = await import({json.dumps(chat_js)});
i18n.setLanguage('en');
console.log(JSON.stringify(mod.rows({json.dumps(records)}, {{ name: 'Neon', titles: {{}}, thinking: false, busy: false, backgroundActivity: 'collapsed' }})));
"""
            done = subprocess.run(
                ["node", "--input-type=module", "-e", script],
                capture_output=True, text=True, encoding="utf-8", check=True, timeout=15,
            )
            web_rows = json.loads(done.stdout)
            self.assertEqual(len(web_rows), len(tui_folded))
            self.assertIn('class="pe quiet-run"', web_rows[1])
            self.assertIn("1 update", web_rows[1])

    def test_background_wake_deduplicates_reaction_and_localizes_quiet_labels(self):
        from harness.tui import agent as tui_agent

        records = [
            {"seq": 1, "event": "user", "text": "？你怎么猜到的", "time": 100.0},
            {"seq": 2, "event": "reply", "text": "哈哈，真猜中了？", "time": 102.0},
            {
                "seq": 3,
                "event": "reaction",
                "node": "active_idle",
                "about": "open quiet time within my waking pace -> endogenous wandering thought",
                "time": 280.0,
            },
            {"seq": 4, "event": "woken", "why": ["open quiet time"], "time": 280.1},
            {"seq": 5, "event": "done", "note": "quiet", "time": 282.0},
        ]
        tui_folded = tui_agent.fold_quiet_records(records)
        self.assertEqual(len(tui_folded), 3)
        self.assertEqual(tui_folded[2]["event"], "quiet_cluster")
        self.assertEqual(tui_folded[2]["wakes"], 1)
        self.assertEqual(tui_folded[2]["reactions"], 0)

        if shutil.which("node") is not None:
            static_js = Path(__file__).resolve().parents[1] / "packages" / "app" / "ui" / "static" / "js"
            chat_js = (static_js / "chat.js").as_uri()
            i18n_js = (static_js / "i18n.js").as_uri()
            script = f"""
globalThis.location = {{ origin: 'http://127.0.0.1', search: '' }};
globalThis.window = {{ location: globalThis.location }};
globalThis.document = {{ documentElement: {{ lang: 'zh' }} }};
const i18n = await import({json.dumps(i18n_js)});
const mod = await import({json.dumps(chat_js)});
i18n.setLanguage('zh');
const zh = mod.rows({json.dumps(records)}, {{ name: 'astra', titles: {{}}, thinking: false, busy: false, backgroundActivity: 'collapsed' }});
i18n.setLanguage('en');
const en = mod.rows({json.dumps(records)}, {{ name: 'astra', titles: {{}}, thinking: false, busy: false, backgroundActivity: 'collapsed' }});
console.log(JSON.stringify({{ zh, en }}));
"""
            done = subprocess.run(
                ["node", "--input-type=module", "-e", script],
                capture_output=True, text=True, encoding="utf-8", check=True, timeout=15,
            )
            data = json.loads(done.stdout)
            zh_bg = data["zh"][2]
            en_bg = data["en"][2]
            # Redundant reaction line immediately before woken must be omitted in both zh and en
            self.assertNotIn('<span class="k reaction">', zh_bg)
            self.assertNotIn('<span class="k reaction">', en_bg)
            # Chinese UI renders clean localized wake/done labels with zero raw English BT arrows
            self.assertIn("空闲漫想", zh_bg)
            self.assertIn("静默", zh_bg)
            self.assertNotIn("endogenous wandering thought", zh_bg)
            self.assertIn("open quiet time", en_bg)


if __name__ == "__main__":
    unittest.main()
