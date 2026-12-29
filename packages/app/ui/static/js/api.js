// The host's API, the only thing the page reads and writes. The session key arrives in the
// address (?token=); the host then keeps it in a cookie, and the page also sends it as a header.
// A GET the host refuses or cannot answer gives null, and why is kept in `failed` (the
// host's {error, fix, log}: what went wrong, what to do, where the log is), so that the
// page says it instead of showing that part empty. A host that does not answer at all is told
// to whoever listens (onReach): the frame then says so and keeps asking.
import { language, tt } from './i18n.js'
import { at } from './workspaces.js'

const KEY = 'harness.token'
let token = new URLSearchParams(location.search).get('token')
try {
    if (token) sessionStorage.setItem(KEY, token)
    else token = sessionStorage.getItem(KEY)
} catch { /* storage may be unavailable: the cookie still carries the key */ }

const headers = (json) => ({ ...(json ? { 'Content-Type': 'application/json' } : {}), ...(token ? { 'X-Session-API-Key': token } : {}) })

function url(path, query) {
    const q = new URLSearchParams()
    for (const [k, v] of Object.entries(query || {})) if (v !== undefined && v !== null && v !== '') q.set(k, v)
    const s = q.toString()
    return s ? `${path}?${s}` : path
}

// path -> {status, error, fix, log} of its last failed GET; absent once it answers again.
export const failed = new Map()

function problem(status, data, fallback) {
    const said = data && typeof data === 'object' ? data : {}
    if (status === 0) {
        return { status, code: 'unreachable', log: '', detail: fallback,
            error: tt('无法连接到本地服务。', 'Cannot reach the local service.'),
            fix: tt('服务可能正在启动或已停止，页面将自动重试；可运行 the-harness doctor 排查原因。', 'The service may still be starting or has stopped. Retrying automatically; run the-harness doctor for details.') }
    }
    if (status === 404 && said.error === 'no such route') {
        // the page asks for something this host does not have: the two were not updated together
        return { status, code: 'no-route', log: '', detail: said.error,
            error: tt('当前后台版本不支持此功能。', 'This host version does not support this feature.'),
            fix: tt('前端版本高于后台服务，请更新 The Harness 并重启服务。', 'The UI is newer than the host. Update The Harness and restart the service.') }
    }
    const fix = said.fix || (status === 401 ? tt('用 the-harness app 打印的地址重新打开（地址里带着会话密钥）。', 'Open the address the-harness app prints again (it carries the session key).') : '')
    // The host says it in English, and in Chinese where it can. A Chinese page has no English sentence after a Chinese one.
    const chinese = language() === 'zh' && said.error_zh
    return { status, error: chinese || said.error || fallback, fix: chinese ? '' : fix, log: said.log || '', code: said.code || '' }
}

// Whether the host answers at all: null, or the problem of the request that found it gone.
let down = null
const listeners = []
export function onReach(listener) { listeners.push(listener) }
export const unreachable = () => down
function reached(found) {
    if ((found === null) === (down === null)) { down = found; return }
    down = found
    for (const listener of listeners) listener(down)
}

// A browser has six connections to one host, and what is asked beyond them waits there, unseen, in the order it was asked. What is read
// of an agent is answered between two of its steps, which takes seconds while it is at work, and a start asks that of every partner. So
// these reads have four connections together: with the one of the pulse there is always one left for a page that waits for no agent.
// `low` ones, the conversations that nobody has open, come after the others.
const AT_ONCE = 4
let reading = 0
const next = [], later = []
async function inTurn(low, read) {
    if (reading < AT_ONCE) reading++
    else await new Promise((go) => (low ? later : next).push(go))
    try { return await read() } finally {
        const go = next.shift() || later.shift()
        if (go) go()
        else reading--
    }
}

export const get = (path, query, opts) => path.startsWith('/api/agent/') ? inTurn(opts?.low, () => ask(path, query, opts)) : ask(path, query, opts)
async function ask(path, query, opts = {}) {
    try {
        const init = { headers: headers(false), credentials: 'same-origin' }
        if (opts && opts.signal) init.signal = opts.signal
        const r = await fetch(url(path, query), init)
        reached(null)
        if (!r.ok) {
            let data = null
            try { data = await r.json() } catch { data = null }
            const issue = problem(r.status, data, r.statusText)
            failed.set(path, issue)
            opts?.onProblem?.(issue)
            return null
        }
        failed.delete(path)
        return await r.json()
    } catch (e) {
        if (e && e.name === 'AbortError') return null
        const found = problem(0, null, String(e && e.message || e))
        failed.set(path, found)
        reached(found)
        return null
    }
}

// POST: {ok, data} or {ok: false, status, error, fix, log}; callers that only want the answer use `data`.
export async function post(path, body, opts = {}) {
    try {
        const init = { method: 'POST', headers: headers(true), credentials: 'same-origin', body: JSON.stringify(body || {}) }
        if (opts && opts.signal) init.signal = opts.signal
        const r = await fetch(path, init)
        reached(null)
        const text = await r.text()
        let data = null
        try { data = text ? JSON.parse(text) : null } catch { data = null }
        if (!r.ok) return { ok: false, ...problem(r.status, data, text || r.statusText) }
        return { ok: true, data }
    } catch (e) {
        if (e && e.name === 'AbortError') return { ok: false, aborted: true }
        const found = problem(0, null, String(e && e.message || e))
        reached(found)
        return { ok: false, ...found }
    }
}

export const sessionKey = () => token

// ── The chat's own requests, one function each, as the host's API gives them ──
// (the agent package's /api/agent/<name>; every one takes the identity). Where one takes a `chat`, that is a conversation
// or the path of a workspace, for the messages of the main conversation about it (workspaces.js).
export const agent = {
    // The messages after number `after`, and what goes on for the conversation:
    // {chat, meta, records, has_more, oldest_seq, busy, stopping, state, problem, live: null | {since, work, made, step?}, waiting: [{id, text, queued, files, about?}]}.
    chat: (identity, chat, after, extra = {}, opts = {}) => get('/api/agent/chat', { identity, ...at(chat), after, ...extra }, { low: true, ...opts }),
    // What it did for the conversation: {works, before}; `asked`: {since, record, before, work, after}. With {step}: {step}, all that is known of that.
    steps: (identity, chat, asked = {}, opts = {}) => get('/api/agent/steps', { identity, ...at(chat), ...asked }, opts),
    // What changed since `seen`: the answer waits until something did (see the agent host's pulse).
    pulse: (identity, seen, opts = {}) => ask('/api/agent/pulse', { identity, seen }, opts),
    // How every partner is now: {agents: {id: {state, problem, busy, live}}}.
    doing: () => get('/api/agent/doing', {}, { low: true }),
    chatStream: (identity, chat, after) => new EventSource(url('/api/agent/stream', { identity, ...at(chat), after, token })),
    // What the person says, a text or content blocks (content.js): {chat: where it is, message_id}, or {queued: id} while the agent is stopped. `more`: {client_id}.
    say: (identity, chat, content, more = {}) => post('/api/agent/say', { identity, ...at(chat), content, ...more }),
    // Stop what goes on for the conversation: {stopped, stopping}.
    stop: (identity, chat) => post('/api/agent/stop', { identity, ...at(chat) }),
    // The conversations: [{chat, kind, title, updated, unread, busy, model, effort}]; q finds by title and content.
    chats: (identity, { q = '' } = {}, opts = {}) => get('/api/agent/chats', { identity, q }, { low: true, ...opts }),
    // {model, effort, model_options}: the entry of the model list the agent uses from now on, null for the one of its settings → the list.
    setModel: (identity, more = {}) => post('/api/agent/chats', { identity, action: 'model', ...more }),
    // Another title for a branch, its first message again if it is empty; and whether it is left out of the lists.
    rename: (identity, chat, title) => post('/api/agent/chats', { identity, action: 'rename', chat, title }),
    hide: (identity, chat, hidden = true) => post('/api/agent/chats', { identity, action: 'hide', chat, hidden }),
    // The workspaces: {workspaces: [{workspace: its path, place: {folder} | {ssh}, title, state, running, last_command, …}]}.
    workspaces: (identity, opts = {}) => get('/api/agent/workspaces', { identity }, opts),
    // One of them with its last commands, {workspace: {…, commands}}; with `number`, all of one command: {command}.
    workspace: (identity, workspace, more = {}, opts = {}) => get('/api/agent/workspaces', { identity, workspace, ...more }, opts),
    // {folder} or {ssh: {host, port?, folder}}: → {workspace: the row, or null while the agent is stopped, workspaces}.
    connect: (identity, place) => post('/api/agent/workspaces', { identity, action: 'connect', place }),
    disconnect: (identity, workspace) => post('/api/agent/workspaces', { identity, action: 'disconnect', workspace }),
    opened: (identity, chat, through) => post('/api/agent/opened', { identity, chat, ...(through == null ? {} : { through }) }),
    // A file for the next message: {identity, chat, name, type, data (base64)} → {id, name, size}.
    attach: (identity, chat, file) => post('/api/agent/attach', { identity, chat: at(chat).chat, ...file }),
    // Quarantines what is corrupt and starts the agent's service anew: {recovered, problems, …}.
    recover: (identity) => post('/api/agent/recover', { identity }),
    // What the agent consists of, as it is now: its behavior tree, what the last tick measured, and its records.
    behaviorTree: (identity, opts = {}) => get('/api/agent/behavior_tree', { identity }, opts),
    behaviorTreeChanges: (identity, page = {}, opts = {}) => get('/api/agent/behavior_tree_changes', { identity, ...page }, opts),
    blackboard: (identity, opts = {}) => get('/api/agent/blackboard', { identity }, opts),
    memory: (identity, page = {}, opts = {}) => get('/api/agent/memory', { identity, ...page }, opts),
    // Local multi-agent Commons rooms (SSOT across GUI, TUI, CLI).
    moments: (identity, page = {}) => get('/api/app/moments', { ...page, identity, viewer: 'owner' }),
    momentsAct: (op, body = {}) => post('/api/app/moments', { ...body, op, actor_id: 'owner', _write: true }),
    commons: async (room = 'lounge', more = {}, onForbidden) => {
        const data = await get('/api/agent/commons', { room, ...more }, {
            onProblem: issue => { if (issue.code === 'forbidden') onForbidden?.() },
        })
        // Management rights alone do not grant the desktop owner a conversation.
        if (!Array.isArray(data?.rooms)) return data
        const rooms = data.rooms.filter(r => r?.id && (r.can_read === undefined || r.can_read === true)
            && (r.membership_mode === undefined || r.membership_mode === 'open_default'
                || r.membership_mode === 'explicit' && Array.isArray(r.members) && r.members.includes('owner')))
        return { ...data, rooms }
    },
    // Every partner's conversations, the rooms and the calendars, by the words in them: {messages, chats, events}.
    find: (q, opts = {}) => get('/api/agent/find', { q }, opts),
    commonsAct: (action, body = {}) => post('/api/agent/commons', { action, ...body }),
    // The Showcase that everybody here shares, as it is in the world of an identity; its tasks; and doing something in its App.
    showcase: (identity, id = '') => get('/api/agent/showcase', id ? { identity, id } : { identity }),
    showcaseAct: (identity, action, body = {}) => post('/api/agent/showcase', { identity, action, ...body }),
    tasks: (identity) => get('/api/agent/tasks', { identity }),
    // What the person decides on: {requests, answered, objects, held, not_entered}; and deciding one of the host's kinds: the same, and {entered, waits, reason}.
    consent: (identity) => get('/api/agent/consent', { identity }),
    decide: (identity, object, kind, content) => post('/api/agent/consent', { identity, object, kind, content }),
    exchange: (identity, component, kind, more = {}) => post('/api/agent/exchange', { identity, component, kind, ...more }),
    // Shared world subscriptions. The list and subscribe/unsubscribe calls do not send an identity;
    // GET asks for scope=shared, which is also the host default.
    feeds: (id = '') => get('/api/agent/feeds', id ? { scope: 'shared', id } : { scope: 'shared' }),
    feedsAct: (action, body = {}) => post('/api/agent/feeds', { ...body, scope: 'shared', action }),
}
