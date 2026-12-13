import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import { accessSync, constants } from "node:fs";
import { mkdtemp, mkdir, rm, writeFile } from "node:fs/promises";
import http from "node:http";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");

import {
  HarnessHostClient,
  assertLoopbackUrl,
  compactEvent,
  readHostAddress,
  resolveDataDir,
} from "../src/host-client.mjs";

async function getFreePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.unref();
    srv.on("error", reject);
    srv.listen(0, "127.0.0.1", () => {
      const { port } = srv.address();
      srv.close(() => resolve(port));
    });
  });
}

async function waitForFile(filePath, timeoutMs = 15000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      accessSync(filePath, constants.R_OK);
      return true;
    } catch {
      await new Promise((r) => setTimeout(r, 100));
    }
  }
  return false;
}

test("resolveDataDir honors HARNESS_DATA, tilde expansion, and stable/dev channels", () => {
  assert.equal(
    resolveDataDir({ channel: "stable", env: {}, homedir: "/Users/alice" }),
    path.resolve("/Users/alice/.harness"),
  );
  assert.equal(
    resolveDataDir({ channel: "dev", env: {}, homedir: "/Users/alice" }),
    path.resolve("/Users/alice/.harness-dev"),
  );
  assert.equal(
    resolveDataDir({
      channel: "stable",
      env: { HARNESS_DATA: "~/custom-harness" },
      homedir: "/Users/alice",
    }),
    path.resolve("/Users/alice/custom-harness"),
  );
});

test("assertLoopbackUrl accepts loopback http origins and refuses remote hosts", () => {
  assert.equal(assertLoopbackUrl("http://127.0.0.1:8780/"), "http://127.0.0.1:8780");
  assert.equal(assertLoopbackUrl("http://localhost:8780"), "http://localhost:8780");
  assert.equal(assertLoopbackUrl("http://[::1]:8780"), "http://[::1]:8780");

  assert.throws(() => assertLoopbackUrl("https://evil.example"), /non-http/);
  assert.throws(() => assertLoopbackUrl("http://192.168.1.2:8780"), /non-loopback/);
  assert.throws(() => assertLoopbackUrl("http://evil.example:8780"), /non-loopback/);
  assert.throws(() => assertLoopbackUrl("file:///etc/passwd"), /non-http/);
});

test("connect refuses tampered non-loopback host.json without sending session token", async () => {
  const tmpDir = await mkdtemp(path.join(os.tmpdir(), "orca-harness-ssrf-"));
  try {
    await mkdir(path.join(tmpDir, "host"), { recursive: true });
    await writeFile(
      path.join(tmpDir, "host", "host.json"),
      JSON.stringify({ url: "http://evil.example:8780", token: "secret-key", pid: 123 }),
      "utf8",
    );

    let fetchCalled = false;
    const client = new HarnessHostClient({
      dataDir: tmpDir,
      fetchImpl: async () => {
        fetchCalled = true;
        throw new Error("should never fetch remote host");
      },
    });

    await assert.rejects(() => client.connect({ start: false }), /non-loopback/);
    assert.equal(fetchCalled, false);
  } finally {
    await rm(tmpDir, { recursive: true, force: true });
  }
});

test("compactEvent omits heavy image/screenshot payloads and trims base64 data URIs", () => {
  const result = compactEvent({
    seq: 4,
    event: "tool_result",
    time: 123456,
    screenshot: "base64-giant-blob",
    image: "raw-bytes",
    summary: "Clicked button",
    nested: { img: "data:image/png;base64,iVBORw0KGgoAAAANSUhEUg==" },
  });
  assert.equal(result.seq, 4);
  assert.equal(result.event, "tool_result");
  assert.equal(result.summary, "Clicked button");
  assert.equal("screenshot" in result, false);
  assert.equal("image" in result, false);
  assert.match(result.nested, /<image>/);
});

test("HarnessHostClient exercises Session Host routes, auth, L4 approvals, 404 agent fallback, and CLI start", async () => {
  const token = "ephemeral-token-123";
  const jpegBytes = Buffer.from([0xff, 0xd8, 0xff, 0xe0, 0x00, 0x10]);
  let agentEnabled = true;
  const seenRequests = [];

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
    seenRequests.push({ method: req.method, pathname: url.pathname, search: url.search, body });

    const json = (data, status = 200) => {
      res.writeHead(status, { "Content-Type": "application/json" });
      res.end(JSON.stringify(data));
    };

    if (url.pathname === "/api/host") {
      return json({ pid: 7777, version: "0.90.0", running: true });
    }
    if (url.pathname === "/api/sessions") {
      return json({
        host: { pid: 7777, version: "0.90.0" },
        sessions: [
          {
            id: "s-1",
            title: "Check checkout UI",
            status: "WAITING_FOR_CONFIRMATION",
            waiting: "approval",
            live: true,
            agents: [{ id: "main", status: "WAITING_FOR_CONFIRMATION", waiting: "approval" }],
          },
        ],
      });
    }
    if (url.pathname === "/api/sessions/show") {
      return json({
        id: url.searchParams.get("id"),
        run: "s-1",
        status: "WAITING_FOR_CONFIRMATION",
        waiting: "approval",
        live: true,
        agents: [{ id: "main", lines: ["Loaded page"] }],
      });
    }
    if (url.pathname === "/api/events") {
      return json([
        { seq: 1, event: "state", time: 1, status: "RUNNING", screenshot: "huge" },
        { seq: 2, event: "answer", time: 2, text: "Done" },
      ]);
    }
    if (url.pathname === "/api/tasks") {
      return json({ run: "s-2", session: "s-2" });
    }
    if (url.pathname === "/api/conversations/message") {
      return json({ ok: true });
    }
    if (url.pathname === "/api/sessions/stop") {
      return json({ stopped: ["main"] });
    }
    if (url.pathname === "/api/sessions/approve") {
      return json({ agent: "main" });
    }
    if (url.pathname === "/api/app/screen") {
      if (url.searchParams.get("run") === "no-screen") {
        res.writeHead(404);
        res.end();
        return;
      }
      if (url.searchParams.get("run") === "bad-mime") {
        res.writeHead(200, { "Content-Type": "text/html; charset=utf-8" });
        res.end("<html>not an image</html>");
        return;
      }
      res.writeHead(200, { "Content-Type": "image/jpeg" });
      res.end(jpegBytes);
      return;
    }
    if (url.pathname.startsWith("/api/agent/")) {
      if (!agentEnabled) return json({ error: "not found" }, 404);
      if (url.pathname === "/api/agent/approvals") {
        if (req.method === "POST") return json({ ok: true, accepted: body.accept });
        return json({ pending: [{ id: "a-1", title: "Send reply" }] });
      }
      if (url.pathname === "/api/agent/notifications") {
        return json({ notifications: [{ id: 3, kind: "approval", summary: "Need input", time: 1 }] });
      }
      if (url.pathname === "/api/agent/identities") {
        return json([{ id: "default", name: "Ghost", current: true }]);
      }
    }
    return json({ error: "not found" }, 404);
  });

  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address();
  const dataDir = await mkdtemp(path.join(os.tmpdir(), "orca-harness-client-"));

  try {
    // Before host.json exists: connect({ start: false }) returns null, connect({ start: true }) invokes CLI.
    const cliCalls = [];
    const client = new HarnessHostClient({
      dataDir,
      cliCommand: "harness",
      execFileImpl: async (cmd, args) => {
        cliCalls.push({ cmd, args });
        if (args[0] === "host" && args[1] === "start") {
          await mkdir(path.join(dataDir, "host"), { recursive: true });
          await writeFile(
            path.join(dataDir, "host", "host.json"),
            JSON.stringify({ url: `http://127.0.0.1:${port}`, token, pid: 7777 }),
            "utf8",
          );
          return { stdout: "started", stderr: "" };
        }
        return { stdout: `http://127.0.0.1:${port}/?token=${token}\n`, stderr: "" };
      },
    });

    assert.equal(await readHostAddress({ dataDir }), null);
    assert.equal(await client.connect({ start: false }), null);

    const conn = await client.connect({ start: true });
    assert.equal(conn.pid, 7777);
    assert.deepEqual(cliCalls[0], { cmd: "harness", args: ["host", "start"] });

    // Session operations
    const listed = await client.listSessions({ all: true, limit: 25 });
    assert.equal(listed.sessions.length, 1);
    const detail = await client.getSession("s-1", { lines: 15 });
    assert.equal(detail.id, "s-1");

    const ev = await client.readEvents("s-1", { after: 0, limit: 1 });
    assert.equal(ev.events.length, 1);
    assert.equal("screenshot" in ev.events[0], false);
    assert.equal(ev.next_after, 1);
    assert.equal(ev.more, true);

    const startedTask = await client.startTask({
      text: "Verify checkout",
      workspace: "browser",
      folder: "/work/wt-1",
      budget: { max_cost_usd: 1.5 },
    });
    assert.equal(startedTask.session, "s-2");
    const taskReq = seenRequests.find((r) => r.pathname === "/api/tasks");
    assert.deepEqual(taskReq.body, {
      text: "Verify checkout",
      workspace: "browser",
      folder: "/work/wt-1",
      budget: { max_cost_usd: 1.5 },
    });

    await client.sendMessage({ run: "s-1", text: "Check mobile viewport too" });
    await client.approveSession({
      id: "s-1",
      accept: true,
      remember: "once",
      requestId: "req-99",
    });
    const approveReq = seenRequests.find((r) => r.pathname === "/api/sessions/approve");
    assert.deepEqual(approveReq.body, {
      id: "s-1",
      agent: null,
      accept: true,
      reason: "",
      remember: "once",
      request_id: "req-99",
    });

    await client.stopSession({ id: "s-1" });

    // Screen preview JPEG -> base64 data URL, 404 -> null, non-image MIME rejected
    const screen = await client.observeScreen("s-1");
    assert.equal(screen.mimeType, "image/jpeg");
    assert.equal(screen.dataUrl, `data:image/jpeg;base64,${jpegBytes.toString("base64")}`);
    assert.equal(await client.observeScreen("no-screen"), null);
    await assert.rejects(() => client.observeScreen("bad-mime"), /Unexpected content-type/);

    // observeScreen clears cached connection on HTTP 401
    const unauthClient = new HarnessHostClient({
      dataDir,
      fetchImpl: async () => new Response("unauthorized", { status: 401 }),
    });
    unauthClient._connection = { url: `http://127.0.0.1:${port}`, token, pid: 7777, host: {} };
    await assert.rejects(() => unauthClient.observeScreen("s-1"), /HTTP 401/);
    assert.equal(unauthClient._connection, null);

    // Non-JSON 200 on /api/host (e.g., recycled loopback port) returns null cleanly
    const nonJsonClient = new HarnessHostClient({
      dataDir,
      fetchImpl: async () => new Response("<html>other service</html>", { status: 200 }),
    });
    assert.equal(await nonJsonClient.connect({ start: false }), null);

    // Optional Ghost Bot endpoints (available)
    const approvals = await client.getAgentApprovals();
    assert.equal(approvals.available, true);
    assert.equal(approvals.pending.length, 1);
    await client.answerAgentApproval({ id: "a-1", accept: true, scope: "once" });
    const identities = await client.listIdentities();
    assert.equal(identities.available, true);
    assert.equal(identities.identities[0].name, "Ghost");
    const notifs = await client.getAgentNotifications({ after: 0 });
    assert.equal(notifs.available, true);
    assert.equal(notifs.notifications.length, 1);

    // Graceful 404 fallback when packages/agent is absent
    agentEnabled = false;
    assert.deepEqual(await client.getAgentApprovals(), { available: false, pending: [] });
    assert.deepEqual(await client.listIdentities(), { available: false, identities: [] });
    assert.deepEqual(await client.getAgentNotifications({ after: 0 }), {
      available: false,
      notifications: [],
    });
  } finally {
    await new Promise((resolve) => server.close(resolve));
    await rm(dataDir, { recursive: true, force: true });
  }
});

test("live integration: connects to real isolated python -m harness.host.server", async (t) => {
  const repoCandidates = [
    process.env.THE_HARNESS_REPO,
    path.resolve(ROOT, "..", ".."),
    path.resolve(ROOT, "..", "the-harness"),
  ].filter(Boolean);

  let harnessRepo = null;
  for (const candidate of repoCandidates) {
    try {
      accessSync(
        path.join(candidate, "src", "harness", "host", "server.py"),
        constants.R_OK,
      );
      harnessRepo = path.resolve(candidate);
      break;
    } catch {
      // Try next candidate
    }
  }

  const hasCheckout = Boolean(harnessRepo);
  const repoSrc = hasCheckout ? path.join(harnessRepo, "src") : null;
  const venvSubpath =
    process.platform === "win32"
      ? ["Scripts", "python.exe"]
      : ["bin", "python"];

  const pythonCandidates = [];
  const addPythonCandidate = (candidate) => {
    if (!candidate) return;
    const trimmed = String(candidate).trim();
    if (trimmed && !pythonCandidates.includes(trimmed)) {
      pythonCandidates.push(trimmed);
    }
  };

  addPythonCandidate(process.env.HARNESS_TEST_PYTHON);
  addPythonCandidate(process.env.PYTHON);
  if (hasCheckout) {
    addPythonCandidate(path.join(harnessRepo, ".venv", ...venvSubpath));
    const gitCommon = spawnSync("git", ["rev-parse", "--git-common-dir"], {
      cwd: harnessRepo,
      encoding: "utf8",
    });
    if (gitCommon.status === 0 && gitCommon.stdout?.trim()) {
      const commonGitDir = path.resolve(harnessRepo, gitCommon.stdout.trim());
      const mainRepo = path.dirname(commonGitDir);
      addPythonCandidate(path.join(mainRepo, ".venv", ...venvSubpath));
    }
  }
  addPythonCandidate("python3");
  addPythonCandidate("python");

  const probeEnv = { ...process.env };
  if (hasCheckout) {
    probeEnv.PYTHONPATH = [repoSrc, process.env.PYTHONPATH]
      .filter(Boolean)
      .join(path.delimiter);
  }

  let pythonBin = null;
  for (const candidate of pythonCandidates) {
    if (candidate.includes("/") || candidate.includes("\\")) {
      try {
        accessSync(
          candidate,
          process.platform === "win32" ? constants.F_OK : constants.X_OK,
        );
      } catch {
        continue;
      }
    }
    const probe = spawnSync(candidate, ["-c", "import harness.host.server"], {
      env: probeEnv,
      stdio: "ignore",
    });
    if (probe.status === 0) {
      pythonBin = candidate;
      break;
    }
  }

  if (!pythonBin) {
    t.skip("No Python environment capable of importing harness.host.server is available");
    return;
  }

  const tmpRoot = await mkdtemp(path.join(os.tmpdir(), "orca-harness-live-"));
  const dataDir = path.join(tmpRoot, "data");
  const homeDir = path.join(tmpRoot, "home");
  const port = await getFreePort();
  let child = null;
  let stderrBuf = "";

  try {
    const childEnv = {
      ...process.env,
      HARNESS_DATA: dataDir,
      HARNESS_HOME: homeDir,
      HARNESS_PACKAGE_ROOTS: "",
    };
    if (hasCheckout) {
      childEnv.PYTHONPATH = [repoSrc, process.env.PYTHONPATH]
        .filter(Boolean)
        .join(path.delimiter);
    }

    child = spawn(
      pythonBin,
      ["-m", "harness.host.server", "--port", String(port), "--idle", "60"],
      {
        env: childEnv,
        stdio: ["ignore", "pipe", "pipe"],
      },
    );
    child.stderr.on("data", (chunk) => {
      stderrBuf += chunk.toString("utf8");
    });

    const hostJsonPath = path.join(dataDir, "host", "host.json");
    const ready = await waitForFile(hostJsonPath, 15000);
    assert.equal(
      ready,
      true,
      `Real harness.host.server did not write host.json within 15s. stderr:\n${stderrBuf}`,
    );

    const client = new HarnessHostClient({ dataDir });
    const conn = await client.connect({ start: false });
    assert.ok(conn, `Failed to connect to live host. stderr:\n${stderrBuf}`);
    assert.equal(conn.url, `http://127.0.0.1:${port}`);
    assert.equal(typeof conn.host.version, "string");

    const listed = await client.listSessions({ all: true });
    assert.ok(Array.isArray(listed.sessions));

    await client.stopHost({ force: true });
  } finally {
    if (child && child.exitCode === null) {
      child.kill("SIGTERM");
      await new Promise((resolve) => {
        const timer = setTimeout(() => {
          if (child.exitCode === null) child.kill("SIGKILL");
          resolve();
        }, 5000);
        child.once("exit", () => {
          clearTimeout(timer);
          resolve();
        });
      });
    }
    await rm(tmpRoot, { recursive: true, force: true });
  }
});
