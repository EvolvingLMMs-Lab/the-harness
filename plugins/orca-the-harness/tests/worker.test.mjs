import assert from "node:assert/strict";
import { mkdtemp, mkdir, rm, writeFile } from "node:fs/promises";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import test from "node:test";

import { HarnessHostClient } from "../src/host-client.mjs";
import activate, {
  deactivate,
  normalizeWorkspaceContext,
  shellQuote,
} from "../src/worker.mjs";

async function startMockSessionHost() {
  const token = "worker-test-secret";
  const requests = [];
  const state = {
    notifications: [
      {
        id: 10,
        kind: "approval",
        name: "Ghost",
        summary: "Confirm publishing release note",
        time: 1000,
      },
    ],
  };

  const server = http.createServer(async (req, res) => {
    const url = new URL(req.url, "http://127.0.0.1");
    if (req.headers["x-session-api-key"] !== token) {
      res.writeHead(401, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ error: "unauthorized" }));
      return;
    }

    let body = null;
    if (req.method === "POST") {
      const chunks = [];
      for await (const chunk of req) chunks.push(chunk);
      const raw = Buffer.concat(chunks).toString("utf8");
      body = raw ? JSON.parse(raw) : {};
    }
    requests.push({ method: req.method, path: url.pathname, query: url.search, body });

    const json = (data, status = 200) => {
      res.writeHead(status, { "Content-Type": "application/json" });
      res.end(JSON.stringify(data));
    };

    if (url.pathname === "/api/host") {
      return json({ pid: 9999, version: "0.90.0", running: true });
    }
    if (url.pathname === "/api/sessions") {
      return json({
        host: { pid: 9999, version: "0.90.0" },
        sessions: [
          {
            id: "sess-1",
            title: "Verify login page",
            status: "WAITING_FOR_CONFIRMATION",
            waiting: "approval",
            live: true,
            directory: "/work/repo-wt",
            agents: [{ id: "main", status: "WAITING_FOR_CONFIRMATION", waiting: "approval" }],
          },
        ],
      });
    }
    if (url.pathname === "/api/sessions/show") {
      return json({
        id: "sess-1",
        run: "sess-1",
        title: "Verify login page",
        status: "WAITING_FOR_CONFIRMATION",
        waiting: "approval",
        live: true,
        agents: [{ id: "main", status: "WAITING_FOR_CONFIRMATION", waiting: "approval", lines: ["Opened browser"] }],
      });
    }
    if (url.pathname === "/api/sessions/approve") {
      return json({ agent: body.agent || "main", ok: true });
    }
    if (url.pathname === "/api/agent/approvals") {
      if (req.method === "POST") return json({ ok: true, id: body.id });
      return json({
        pending: [{ id: "req-7", title: "Send Feishu message", detail: "feishu: team-room" }],
      });
    }
    if (url.pathname === "/api/agent/identities") {
      return json([{ id: "default", name: "Ghost", current: true }]);
    }
    if (url.pathname === "/api/agent/notifications") {
      const after = Number(url.searchParams.get("after") || 0);
      return json({
        notifications: state.notifications.filter((n) => n.id > after),
      });
    }
    return json({ error: "not found" }, 404);
  });

  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address();
  const dataDir = await mkdtemp(path.join(os.tmpdir(), "orca-worker-test-"));
  await mkdir(path.join(dataDir, "host"), { recursive: true });
  await writeFile(
    path.join(dataDir, "host", "host.json"),
    JSON.stringify({ url: `http://127.0.0.1:${port}`, token, pid: 9999 }),
    "utf8",
  );

  return {
    server,
    dataDir,
    requests,
    state,
    async close() {
      await new Promise((resolve) => server.close(resolve));
      await rm(dataDir, { recursive: true, force: true });
    },
  };
}

function createMockOrca({ workspace = null } = {}) {
  const panelHandlers = new Map();
  const commandHandlers = new Map();
  const hostCalls = [];
  const storage = new Map();

  const orca = {
    panels: {
      handle(name, handler) {
        panelHandlers.set(name, handler);
      },
    },
    commands: {
      register(id, handler) {
        commandHandlers.set(id, handler);
      },
    },
    host: {
      async call(method, params) {
        hostCalls.push({ method, params });
        if (method === "workspace.readContext") return workspace;
        if (method === "storage.get") return storage.get(params.key) ?? null;
        if (method === "storage.set") {
          storage.set(params.key, params.value);
          return true;
        }
        if (method === "terminal.sendText") return { ok: true };
        if (method === "notifications.show") return { ok: true };
        return null;
      },
    },
  };

  return { orca, panelHandlers, commandHandlers, hostCalls, storage };
}

test("shellQuote safely quotes paths with spaces and apostrophes", () => {
  assert.equal(shellQuote("/simple/path"), "/simple/path");
  assert.equal(shellQuote("/my work/it's here"), "'/my work/it'\\''s here'");
});

test("normalizeWorkspaceContext extracts common worktree fields", () => {
  const ctx = normalizeWorkspaceContext({
    id: "wt-1",
    name: "feat-orca",
    branch: "feat/orca",
    worktreePath: "/Users/dev/wt",
    terminalIds: ["term-1"],
  });
  assert.deepEqual(ctx, {
    id: "wt-1",
    name: "feat-orca",
    branch: "feat/orca",
    path: "/Users/dev/wt",
    terminalIds: ["term-1"],
  });
});

test("worker registers panel & command handlers, serves offline snapshot passively, and executes actions", async () => {
  const mockHost = await startMockSessionHost();
  const offlineDir = await mkdtemp(path.join(os.tmpdir(), "orca-worker-offline-"));
  try {
    // 1. Offline host: snapshot stays passive (never spawns CLI).
    let spawned = false;
    const offlineOrca = createMockOrca({
      workspace: {
        id: "w1",
        name: "the-harness",
        branch: "main",
        path: "/work/repo wt",
        terminalIds: ["term-42"],
      },
    });
    const offlineClient = new HarnessHostClient({
      dataDir: offlineDir,
      cliCommand: "harness",
      execFileImpl: async () => {
        spawned = true;
        return { stdout: "", stderr: "" };
      },
    });

    await activate(offlineOrca.orca, { client: offlineClient, pollIntervalMs: 0 });
    const offlineSnap = await offlineOrca.panelHandlers.get("snapshot")({});
    assert.equal(offlineSnap.connected, false);
    assert.equal(spawned, false);

    // TUI command sends quoted worktree folder via terminal.sendText.
    const tuiRes = await offlineOrca.commandHandlers.get("the-harness.open-tui")();
    assert.equal(tuiRes.terminalId, "term-42");
    assert.equal(tuiRes.command, "harness --folder '/work/repo wt'");
    const sendCall = offlineOrca.hostCalls.find((c) => c.method === "terminal.sendText");
    assert.deepEqual(sendCall.params, {
      terminalId: "term-42",
      text: "harness --folder '/work/repo wt'",
      enter: true,
    });
    await deactivate();

    // 2. Online host: snapshot, L4 approvals, notification forwarding (deduped).
    const onlineOrca = createMockOrca({
      workspace: {
        id: "w2",
        name: "repo-wt",
        branch: "feat/plugin",
        path: "/work/repo-wt",
        terminalIds: ["term-9"],
      },
    });
    const onlineClient = new HarnessHostClient({
      dataDir: mockHost.dataDir,
      cliCommand: "harness",
    });

    await activate(onlineOrca.orca, { client: onlineClient, pollIntervalMs: 0 });
    const snap = await onlineOrca.panelHandlers.get("snapshot")({
      selectedSession: "sess-1",
    });
    assert.equal(snap.connected, true);
    assert.equal(snap.sessions.length, 1);
    assert.equal(snap.approvals.pending.length, 1);
    assert.equal(snap.selected.detail.id, "sess-1");

    // Human-only L4 session approval
    await onlineOrca.panelHandlers.get("approveSession")({
      id: "sess-1",
      accept: true,
      remember: "once",
    });
    const sessionApproveReq = mockHost.requests.find(
      (r) => r.path === "/api/sessions/approve",
    );
    assert.equal(sessionApproveReq.body.id, "sess-1");
    assert.equal(sessionApproveReq.body.accept, true);
    assert.equal(sessionApproveReq.body.remember, "once");

    // Human-only L4 Ghost Bot approval
    await onlineOrca.panelHandlers.get("approveAgentRequest")({
      id: "req-7",
      accept: false,
      reason: "Rejected in Orca",
    });
    const agentApproveReq = mockHost.requests.find(
      (r) => r.method === "POST" && r.path === "/api/agent/approvals",
    );
    assert.equal(agentApproveReq.body.id, "req-7");
    assert.equal(agentApproveReq.body.accept, false);

    // Refresh forwards new Ghost Bot notifications once (no duplicates on second refresh)
    const r1 = await onlineOrca.commandHandlers.get("the-harness.refresh")();
    const r2 = await onlineOrca.commandHandlers.get("the-harness.refresh")();
    assert.equal(r1.forwardedNotifications, 1);
    assert.equal(r2.forwardedNotifications, 0);
    const notifCalls = onlineOrca.hostCalls.filter(
      (c) => c.method === "notifications.show",
    );
    assert.equal(notifCalls.length, 1);
    assert.match(notifCalls[0].params.title, /The Harness \(Ghost\): approval/);

    await deactivate();
  } finally {
    await deactivate();
    await mockHost.close();
    await rm(offlineDir, { recursive: true, force: true });
  }
});
