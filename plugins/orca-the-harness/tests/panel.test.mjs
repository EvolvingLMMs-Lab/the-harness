import assert from "node:assert/strict";
import test from "node:test";

import {
  EMPTY_LABELS,
  OUTCOMES,
  buildViewModel,
  collectPendingApprovals,
  filterSessionsForWorkspace,
  statusOutcome,
} from "../src/panel-model.mjs";

test("OUTCOMES carries The Harness's 5 outcome symbols", () => {
  assert.equal(OUTCOMES.done.symbol, "✓");
  assert.equal(OUTCOMES.refused.symbol, "⊘");
  assert.equal(OUTCOMES.failed.symbol, "✕");
  assert.equal(OUTCOMES.cancelled.symbol, "■");
  assert.equal(OUTCOMES.unknown.symbol, "?");
});

test("statusOutcome maps waiting and status strings", () => {
  assert.equal(statusOutcome("RUNNING", "approval"), OUTCOMES.waiting);
  assert.equal(statusOutcome("WAITING_FOR_CONFIRMATION"), OUTCOMES.waiting);
  assert.equal(statusOutcome("DONE"), OUTCOMES.done);
  assert.equal(statusOutcome("FAILED"), OUTCOMES.failed);
  assert.equal(statusOutcome("CANCELLED"), OUTCOMES.cancelled);
  assert.equal(statusOutcome("RUNNING"), OUTCOMES.running);
  assert.equal(statusOutcome("SOMETHING_NEW"), OUTCOMES.unknown);
});

test("filterSessionsForWorkspace matches active worktree path or name", () => {
  const sessions = [
    { id: "s1", title: "Worktree check", directory: "/repo/wt-feature" },
    { id: "s2", title: "Other project", directory: "/other/project" },
    { id: "s3", title: "Nested dir", metadata: { folder: "/repo/wt-feature/packages/ui" } },
  ];
  const workspace = {
    name: "wt-feature",
    path: "/repo/wt-feature/",
  };

  const unfiltered = filterSessionsForWorkspace(sessions, workspace, false);
  assert.equal(unfiltered.length, 3);

  const filtered = filterSessionsForWorkspace(sessions, workspace, true);
  assert.deepEqual(
    filtered.map((s) => s.id),
    ["s1", "s3"],
  );
});

test("collectPendingApprovals combines session agents and Ghost Bot requests", () => {
  const sessions = [
    {
      id: "sess-1",
      title: "Browser login",
      status: "RUNNING",
      waiting: "approval",
      agents: [
        {
          id: "main",
          status: "WAITING_FOR_CONFIRMATION",
          waiting: "approval",
          waiting_detail: "Click Submit button",
          request_id: "req-1",
        },
      ],
    },
    {
      id: "sess-2",
      title: "Idle session",
      status: "IDLE",
      waiting: null,
      agents: [],
    },
  ];
  const agentApprovals = {
    available: true,
    pending: [
      {
        id: "gh-42",
        identity: "default",
        title: "Post PR comment",
        detail: "github: EvolvingLMMs-Lab/the-harness#42",
      },
    ],
  };

  const approvals = collectPendingApprovals(sessions, agentApprovals);
  assert.equal(approvals.length, 2);
  assert.deepEqual(approvals[0], {
    kind: "session",
    id: "sess-1",
    agent: null,
    title: "Browser login",
    detail: "Click Submit button",
    requestId: "req-1",
  });
  assert.deepEqual(approvals[1], {
    kind: "agent",
    id: "gh-42",
    identity: "default",
    title: "Post PR comment",
    detail: "github: EvolvingLMMs-Lab/the-harness#42",
  });
});

test("buildViewModel keeps pending approvals visible even when worktree filter hides other sessions", () => {
  const snapshot = {
    connected: true,
    pid: 4242,
    host: { version: "0.90.0" },
    workspace: { name: "wt-a", path: "/work/wt-a", branch: "feat/a", terminalIds: ["t1"] },
    identities: {
      available: true,
      items: [{ id: "ghost", name: "Ghost", current: true }],
    },
    approvals: { available: true, pending: [] },
    sessions: [
      {
        id: "s-other",
        title: "Desktop task",
        status: "WAITING_FOR_CONFIRMATION",
        waiting: "approval",
        directory: "/work/wt-b",
        live: true,
        agents: [],
      },
    ],
  };

  const vm = buildViewModel(snapshot, { scopeToWorktree: true });
  assert.equal(vm.host.connected, true);
  assert.equal(vm.host.label, "Connected");
  assert.equal(vm.host.meta, "pid 4242");
  assert.equal(vm.identity.name, "Ghost");
  assert.equal(vm.counts.sessions, 0);
  assert.equal(vm.counts.totalSessions, 1);
  assert.equal(vm.counts.approvals, 1);
  assert.equal(vm.emptyLabels.sessions, EMPTY_LABELS.sessions);
  assert.equal(vm.emptyLabels.approvals, EMPTY_LABELS.approvals);
});

test("buildViewModel handles disconnected state concisely", () => {
  const vm = buildViewModel({ connected: false, error: null });
  assert.equal(vm.host.connected, false);
  assert.equal(vm.host.label, "Stopped");
  assert.equal(vm.host.meta, "Host stopped");
  assert.equal(vm.sessions.length, 0);
  assert.equal(vm.approvals.length, 0);
});
