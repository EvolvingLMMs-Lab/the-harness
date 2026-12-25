// The host's API, the only thing the page reads and writes. The session key arrives in the
// address (?token=); the host then keeps it in a cookie, and the page also sends it as a header.
// A GET the host refuses or cannot answer gives null, and why is kept in `failed` (the
// host's {error, fix, log}: what went wrong, what to do, where the log is), so that the
// page says it instead of showing that part empty. A host that does not answer at all is told
// to whoever listens (onReach): the frame then says so and keeps asking.
import { tt } from './i18n.js'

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
    return { status, error: said.error || fallback, fix, log: said.log || '', code: said.code || '' }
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

export async function get(path, query, opts = {}) {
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
// (the agent package's /api/agent/<name>; every one takes the identity).
export const agent = {
    // The record after number `after`, and the reply being written:
    // {chat, meta, records, has_more, oldest_seq, live: null | {job, text, reasoning, since}}.
    chat: (identity, chat, after, extra = {}, opts = {}) => get('/api/agent/chat', { identity, chat, after, ...extra }, opts),
    // What changed since `seen`: the answer waits until something did (see the agent host's pulse).
    pulse: (identity, seen, opts = {}) => get('/api/agent/pulse', { identity, seen }, opts),
    chatStream: (identity, chat, after, extra = {}) => new EventSource(url('/api/agent/stream', { identity, chat, after, slim:1, ...extra, token })),
    // The owner's words into the chat's queue: {queued: id, chat}. `more`: {place, files}.
    say: (identity, chat, text, more = {}) => post('/api/agent/say', { identity, chat, text, ...more }),
    // Live mid-turn steering into the active chat brain: {steered: true, chat} or queued fallback.
    steer: (identity, chat, text, more = {}) => post('/api/agent/steer', { identity, chat, text, ...more }),
    // What waits in the chat: {chat, held, running: null | {id, text, since}, queued: [{id, text, queued}]}.
    queue: (identity, chat, opts = {}) => get('/api/agent/queue', { identity, chat }, opts),
    // action: edit {id, text} | remove {id} | clear | send_now {id} | resume → the queue after it.
    queueAct: (identity, chat, action, more = {}) => post('/api/agent/queue', { identity, chat, action, ...more }),
    // Stop the turn at work in the chat; hold keeps what is queued from starting, force escalates:
    // {stopped, stopping, forced, queued, held}.
    stop: (identity, chat, hold, force = false) => post('/api/agent/stop', {
        identity, chat, hold: !!hold, ...(force ? { force: true } : {}),
    }),
    // Stop active/queued background maintenance tasks (quiet review / dreaming consolidation):
    // {stopped, stopping, tasks}.
    stopBackground: (identity, force = false) => post('/api/agent/background/stop', {
        identity, force: !!force,
    }),
    // The list: [{chat, kind, title, updated, unread, waiting, busy, pinned, archived, model, effort}],
    // without the archived ones unless asked for; q finds by title and content.
    chats: (identity, { archived = false, q = '' } = {}, opts = {}) => get('/api/agent/chats', { identity, archived: archived ? 1 : 0, q }, opts),
    // action: rename {title} | pin | unpin | archive | unarchive | delete | model {model, effort}
    // | place {place, isolation} (where a chat the owner started works) → the list after it.
    chatsAct: (identity, action, chat, more = {}) => post('/api/agent/chats', { identity, action, chat, ...more }),
    // `more`: {place, isolation}: the chat is opened on that place (isolation "worktree": in an isolated copy of the project).
    newChat: (identity, title, more = {}) => post('/api/agent/new_chat', { identity, title, ...more }),
    // {action: 'project', folder}: the place of that project folder, connected when it was not: {places, place}.
    places: (identity, body = {}) => post('/api/agent/places', { identity, ...body }),
    opened: (identity, chat) => post('/api/agent/opened', { identity, chat }),
    commands: (identity, chat) => get('/api/agent/commands', { identity, chat }),
    worktree: (identity, chat, more = {}) => get('/api/agent/worktree', { identity, chat, ...more }),
    worktreeAct: (identity, chat, action, more = {}) => post('/api/agent/worktree', { identity, chat, action, ...more }),
    approvals: (identity, opts = {}) => get('/api/agent/approvals', { identity }, opts),
    // The owner's answer to an approval request; the first answer wins. `scope`: 'once' | 'session'.
    answer: (identity, id, accept, reason = '', scope = 'once') => post('/api/agent/approvals', { identity, id, accept, reason, scope }),
    // A file for the next message: {identity, chat, name, type, data (base64)} → {id, name, size}.
    attach: (identity, chat, file) => post('/api/agent/attach', { identity, chat, ...file }),
    // Full context window usage & per-category breakdown for a chat.
    context: (identity, chat) => get('/api/agent/context', { identity, chat }),
    // Self-heal and restart the agent background service in-process; diagnose=true runs a Life-free agent turn.
    recover: (identity, diagnose = false) => post('/api/agent/recover', { identity, diagnose: !!diagnose }),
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
    // Every partner's chats, the rooms and the calendars, by the words in them: {messages, chats, events}.
    find: (q, opts = {}) => get('/api/agent/find', { q }, opts),
    commonsAct: (action, body = {}) => post('/api/agent/commons', { action, ...body }),
    // The Showcase that everybody here shares, as it is in the world of an identity; its tasks; and doing something in its App.
    showcase: (identity, id = '') => get('/api/agent/showcase', id ? { identity, id } : { identity }),
    showcaseAct: (identity, action, body = {}) => post('/api/agent/showcase', { identity, action, ...body }),
    tasks: (identity) => get('/api/agent/tasks', { identity }),
    exchange: (identity, component, kind, more = {}) => post('/api/agent/exchange', { identity, component, kind, ...more }),
    // Shared world subscriptions. The list and subscribe/unsubscribe calls do not send an identity;
    // GET asks for scope=shared, which is also the host default.
    feeds: (id = '') => get('/api/agent/feeds', id ? { scope: 'shared', id } : { scope: 'shared' }),
    feedsAct: (action, body = {}) => post('/api/agent/feeds', { ...body, scope: 'shared', action }),
}
