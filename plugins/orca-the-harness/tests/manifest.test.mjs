import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { generatePanelHtml } from "../scripts/build-panel.mjs";
import { validatePlugin } from "../scripts/validate.mjs";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");

test("orca-plugin.json v2 passes manifest and CSP validation", async () => {
  const result = await validatePlugin(ROOT);
  assert.deepEqual(result.errors, []);
  assert.equal(result.ok, true);
  assert.equal(result.manifest.manifestVersion, 2);
  assert.equal(result.manifest.execution, "trusted-worker");
  assert.equal(result.manifest.pluginApi, 1);
  assert.equal(result.manifest.main, "src/worker.mjs");
  assert.equal(
    result.manifest.repository,
    "https://github.com/EvolvingLMMs-Lab/the-harness",
  );
  assert.deepEqual(
    result.manifest.capabilities.map((c) => c.kind),
    ["workspace:read", "terminal:send", "notifications:show", "storage:own"],
  );
  assert.deepEqual(result.manifest.contributes.mcpServers, [
    { name: "harness", command: "harness", args: ["mcp"] },
  ]);
  assert.deepEqual(result.manifest.contributes.skills, [
    { path: "skills", providers: ["codex", "claude", "agent-skills"] },
  ]);
});

test("panel.html matches scripts/build-panel.mjs generated output", async () => {
  const expected = await generatePanelHtml();
  const actual = await readFile(path.join(ROOT, "panel.html"), "utf8");
  assert.equal(actual, expected);
});

test("bundled SKILL.md files reference MCP tools and preserve L4 approval boundary", async () => {
  const actSkill = await readFile(
    path.join(ROOT, "skills", "act-with-the-harness", "SKILL.md"),
    "utf8",
  );
  const followSkill = await readFile(
    path.join(ROOT, "skills", "follow-harness-sessions", "SKILL.md"),
    "utf8",
  );
  const combined = `${actSkill}\n${followSkill}`;

  for (const toolName of [
    "run_task",
    "get_session",
    "list_sessions",
    "send_message",
    "stop_session",
    "observe_screen",
    "read_events",
    "list_library",
  ]) {
    assert.ok(
      combined.includes(toolName),
      `Expected bundled skills to mention MCP tool "${toolName}"`,
    );
  }

  assert.match(actSkill, /Never approve\s+it yourself; there is\s+no tool for it/i);
  assert.match(followSkill, /never through these tools/i);
  assert.match(actSkill, /The Harness\s+panel in Orca/);
  assert.match(followSkill, /The Harness\s+panel in Orca/);
});
