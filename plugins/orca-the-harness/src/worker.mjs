import { HarnessHostClient } from "./host-client.mjs";

const DEFAULT_PREFERENCES = Object.freeze({
  channel: "stable",
  cliCommand: "",
  scopeToWorktree: false,
  pollNotifications: true,
});

const DEFAULT_POLL_INTERVAL_MS = 10_000;

let activeState = null;

export function shellQuote(value) {
  const str = String(value ?? "");
  if (!str) return "''";
  if (/^[A-Za-z0-9_./:@-]+$/.test(str)) return str;
  return `'${str.replace(/'/g, `'\\''`)}'`;
}

export function normalizeWorkspaceContext(raw) {
  if (!raw || typeof raw !== "object") return null;
  const terminalIds = Array.isArray(raw.terminalIds)
    ? raw.terminalIds.map(String).filter(Boolean)
    : Array.isArray(raw.terminals)
      ? raw.terminals
          .map((item) => (typeof item === "string" ? item : item?.id))
          .filter(Boolean)
          .map(String)
      : [];
  const worktreePath =
    raw.path ||
    raw.worktreePath ||
    raw.directory ||
    raw.rootPath ||
    raw.cwd ||
    null;
  return {
    id: raw.id ? String(raw.id) : null,
    name: raw.name ? String(raw.name) : null,
    branch: raw.branch ? String(raw.branch) : null,
    path: worktreePath ? String(worktreePath) : null,
    terminalIds,
  };
}

function sanitizePreferences(raw) {
  const input = raw && typeof raw === "object" ? raw : {};
  return {
    channel: input.channel === "dev" ? "dev" : "stable",
    cliCommand: typeof input.cliCommand === "string" ? input.cliCommand.trim() : "",
    scopeToWorktree: Boolean(input.scopeToWorktree),
    pollNotifications:
      input.pollNotifications === undefined
        ? DEFAULT_PREFERENCES.pollNotifications
        : Boolean(input.pollNotifications),
  };
}

async function safeHostCall(orca, method, params = {}) {
  if (!orca?.host?.call) return null;
  try {
    return await orca.host.call(method, params);
  } catch {
    return null;
  }
}

async function sendTerminalCommand(orca, terminalId, command) {
  try {
    await orca.host.call("terminal.sendText", {
      terminalId,
      text: command,
      enter: true,
    });
    return;
  } catch (firstErr) {
    const message = String(firstErr?.message || "");
    const looksLikeParamMismatch =
      /terminalId|unknown|unrecogni|invalid param|schema/i.test(message);
    if (!looksLikeParamMismatch) {
      throw firstErr;
    }
    await orca.host.call("terminal.sendText", {
      id: terminalId,
      text: `${command}\n`,
    });
  }
}

export default async function activate(orca, options = {}) {
  if (activeState) {
    await deactivate();
  }

  const stored = await safeHostCall(orca, "storage.get", { key: "preferences" });
  let preferences = sanitizePreferences(stored);

  const client =
    options.client ||
    new HarnessHostClient({
      channel: preferences.channel,
      cliCommand: preferences.cliCommand,
      ...(options.clientOptions || {}),
    });

  const seenNotificationIds = new Set();
  let lastNotificationId = 0;
  let pollTimer = null;
  let lastRefreshAt = null;

  async function readWorkspaceContext() {
    const raw = await safeHostCall(orca, "workspace.readContext", {});
    return normalizeWorkspaceContext(raw);
  }

  async function pollNotificationsOnce() {
    if (!preferences.pollNotifications) {
      return { forwarded: 0, available: false };
    }
    let connected;
    try {
      connected = await client.connect({ start: false });
    } catch {
      return { forwarded: 0, available: false };
    }
    if (!connected) {
      return { forwarded: 0, available: false };
    }

    let result;
    try {
      result = await client.getAgentNotifications({ after: lastNotificationId });
    } catch {
      return { forwarded: 0, available: false };
    }
    if (!result.available || !result.notifications.length) {
      return { forwarded: 0, available: result.available };
    }

    let forwarded = 0;
    for (const item of result.notifications) {
      const numericId = Number(item?.id);
      if (Number.isFinite(numericId) && numericId > lastNotificationId) {
        lastNotificationId = numericId;
      }
      const dedupeKey =
        item?.id !== undefined && item?.id !== null
          ? String(item.id)
          : `${item?.kind || ""}:${item?.time || ""}:${item?.summary || item?.message || ""}`;
      if (seenNotificationIds.has(dedupeKey)) continue;
      seenNotificationIds.add(dedupeKey);

      const who = item?.name ? ` (${item.name})` : "";
      const kind = item?.kind ? String(item.kind) : "notice";
      const title = `The Harness${who}: ${kind}`;
      const message = String(
        item?.summary || item?.message || item?.title || "Action needs attention.",
      );
      await safeHostCall(orca, "notifications.show", { title, message });
      forwarded += 1;
    }

    return { forwarded, available: true };
  }

  function configurePoller() {
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
    const intervalMs =
      options.pollIntervalMs === undefined
        ? DEFAULT_POLL_INTERVAL_MS
        : Number(options.pollIntervalMs);
    if (preferences.pollNotifications && intervalMs > 0) {
      pollTimer = setInterval(() => {
        void pollNotificationsOnce();
      }, intervalMs);
      if (typeof pollTimer.unref === "function") {
        pollTimer.unref();
      }
    }
  }

  async function buildSnapshot(params = {}) {
    const workspace = await readWorkspaceContext();
    const status = await client.getStatus();
    if (!status.connected) {
      return {
        connected: false,
        host: null,
        url: null,
        pid: null,
        error: status.error,
        workspace,
        preferences,
        identities: { available: false, items: [] },
        approvals: { available: false, pending: [] },
        sessions: [],
        selected: null,
      };
    }

    const [sessionsRes, approvalsRes, identitiesRes] = await Promise.all([
      client.listSessions({
        all: Boolean(params?.all),
        limit: params?.limit || 50,
      }),
      client.getAgentApprovals(),
      client.listIdentities(),
    ]);

    let selected = null;
    const selectedId =
      params?.selectedSession && String(params.selectedSession).trim();
    if (selectedId) {
      try {
        const detail = await client.getSession(selectedId, {
          lines: params?.lines ?? 30,
        });
        let screen = null;
        if (params?.includeScreen) {
          try {
            screen = await client.observeScreen(detail?.run || selectedId);
          } catch {
            screen = null;
          }
        }
        selected = { detail, screen };
      } catch (err) {
        selected = {
          detail: null,
          screen: null,
          error: err?.message || String(err),
        };
      }
    }

    lastRefreshAt = Date.now();
    return {
      connected: true,
      host: sessionsRes.host || status.host,
      url: status.url,
      pid: status.pid,
      error: null,
      workspace,
      preferences,
      identities: {
        available: identitiesRes.available,
        items: identitiesRes.identities,
      },
      approvals: approvalsRes,
      sessions: sessionsRes.sessions,
      selected,
    };
  }

  async function openTuiInTerminal(params = {}) {
    const workspace = await readWorkspaceContext();
    const terminalId =
      (params?.terminalId && String(params.terminalId).trim()) ||
      workspace?.terminalIds?.[0] ||
      null;
    if (!terminalId) {
      throw new Error(
        "No active terminal in the focused worktree. Open a terminal in Orca first.",
      );
    }
    const cli = client.getCliCommand();
    const folder =
      (params?.folder && String(params.folder).trim()) || workspace?.path || "";
    const command = folder
      ? `${shellQuote(cli)} --folder ${shellQuote(folder)}`
      : shellQuote(cli);
    await sendTerminalCommand(orca, terminalId, command);
    return { ok: true, terminalId, command };
  }

  async function handleStartHost() {
    const conn = await client.connect({ start: true });
    return {
      connected: true,
      host: conn.host,
      url: conn.url,
      pid: conn.pid,
    };
  }

  async function handleSetPreferences(params = {}) {
    const next = sanitizePreferences({ ...preferences, ...params });
    preferences = next;
    client.configure({
      channel: preferences.channel,
      cliCommand: preferences.cliCommand,
    });
    await safeHostCall(orca, "storage.set", {
      key: "preferences",
      value: preferences,
    });
    configurePoller();
    return preferences;
  }

  const panelHandlers = {
    snapshot: (params) => buildSnapshot(params),
    startHost: () => handleStartHost(),
    startTask: (params) =>
      client.startTask({
        text: params?.text,
        workspace: params?.workspace || "auto",
        folder: params?.folder || null,
        budget: params?.budget || null,
      }),
    sendMessage: (params) =>
      client.sendMessage({
        run: params?.run || params?.session || params?.id,
        text: params?.text,
      }),
    stopSession: (params) =>
      client.stopSession({
        id: params?.id || params?.session,
        agent: params?.agent || null,
      }),
    approveSession: (params) =>
      client.approveSession({
        id: params?.id || params?.session,
        accept: Boolean(params?.accept),
        reason: params?.reason || "",
        agent: params?.agent || null,
        remember: params?.remember || "once",
        requestId: params?.requestId || params?.request_id || null,
      }),
    approveAgentRequest: (params) =>
      client.answerAgentApproval({
        id: params?.id ?? params?.code,
        accept: Boolean(params?.accept),
        reason: params?.reason || "",
        scope: params?.scope || "once",
        identity: params?.identity || null,
      }),
    observeScreen: (params) =>
      client.observeScreen(params?.run || params?.session || params?.id),
    readEvents: (params) =>
      client.readEvents(params?.run || params?.session || params?.id, {
        after: params?.after,
        limit: params?.limit,
      }),
    openTuiInTerminal: (params) => openTuiInTerminal(params),
    openDesktopApp: () => client.openDesktopWindow(),
    setPreferences: (params) => handleSetPreferences(params),
  };

  if (orca?.panels?.handle) {
    for (const [name, handler] of Object.entries(panelHandlers)) {
      orca.panels.handle(name, handler);
    }
  }

  const commandHandlers = {
    "the-harness.start-host": async () => {
      const started = await handleStartHost();
      const pidText = started.pid ? ` (pid ${started.pid})` : "";
      await safeHostCall(orca, "notifications.show", {
        title: "The Harness",
        message: `Session host running${pidText}.`,
      });
      return started;
    },
    "the-harness.open-tui": async (params) => openTuiInTerminal(params),
    "the-harness.open-app": async () => client.openDesktopWindow(),
    "the-harness.refresh": async () => {
      const poll = await pollNotificationsOnce();
      const snap = await buildSnapshot({ all: false });
      return {
        connected: snap.connected,
        sessions: snap.sessions.length,
        forwardedNotifications: poll.forwarded,
        refreshedAt: lastRefreshAt || Date.now(),
      };
    },
  };

  if (orca?.commands?.register) {
    for (const [id, handler] of Object.entries(commandHandlers)) {
      orca.commands.register(id, handler);
    }
  }

  configurePoller();

  activeState = {
    stop() {
      if (pollTimer) {
        clearInterval(pollTimer);
        pollTimer = null;
      }
    },
    pollNotificationsOnce,
  };

  return activeState;
}

export async function deactivate() {
  if (activeState) {
    activeState.stop();
    activeState = null;
  }
}
