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
    const nested = said.error && typeof said.error === 'object' ? said.error : null
    const errMessage = nested ? (nested.message || fallback) : (said.error || fallback)
    const errCode = nested ? (nested.code || '') : (said.code || '')
    const errFix = nested ? (nested.next_action || said.fix || '') : (said.fix || '')
    if (status === 0) {
        return { status, code: 'unreachable', log: '', detail: fallback,
            error: tt('无法连接到本地服务。', 'Cannot reach the local service.'),
            fix: tt('服务可能正在启动或已停止，页面将自动重试；可运行 the-harness doctor 排查原因。', 'The service may still be starting or has stopped. Retrying automatically; run the-harness doctor for details.') }
    }
    if (status === 404 && errMessage === 'no such route') {
        // the page asks for something this host does not have: the two were not updated together
        return { status, code: 'no-route', log: '', detail: errMessage,
            error: tt('当前后台版本不支持此功能。', 'This host version does not support this feature.'),
            fix: tt('前端版本高于后台服务，请更新 The Harness 并重启服务。', 'The UI is newer than the host. Update The Harness and restart the service.') }
    }
    const fix = errFix || (status === 401 ? tt('用 the-harness app 打印的地址重新打开（地址里带着会话密钥）。', 'Open the address the-harness app prints again (it carries the session key).') : '')
    return {
        status,
        error: errMessage,
        fix,
        log: said.log || '',
        code: errCode,
        ...(nested?.permission ? { permission: nested.permission } : {}),
        ...(nested?.target ? { target: nested.target } : {}),
        ...(nested?.approval_id ? { approval_id: nested.approval_id } : {}),
    }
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

// Mutating JSON request helper: {ok, data} or {ok: false, status, error, fix, log}.
async function send(method, path, body, opts = {}) {
    try {
        const hasBody = body !== undefined && body !== null
        const init = {
            method,
            headers: { ...headers(hasBody), ...(opts && opts.headers ? opts.headers : {}) },
            credentials: 'same-origin',
            ...(hasBody ? { body: JSON.stringify(body) } : {}),
        }
        if (opts && opts.signal) init.signal = opts.signal
        const r = await fetch(path, init)
        reached(null)
        const text = await r.text()
        let data = null
        try { data = text ? JSON.parse(text) : null } catch { data = null }
        if (!r.ok) return { ok: false, ...problem(r.status, data, text || r.statusText) }
        return { ok: true, status: r.status, data }
    } catch (e) {
        if (e && e.name === 'AbortError') return { ok: false, aborted: true }
        const found = problem(0, null, String(e && e.message || e))
        reached(found)
        return { ok: false, ...found }
    }
}

// POST: {ok, data} or {ok: false, status, error, fix, log}; callers that only want the answer use `data`.
export const post = (path, body, opts = {}) => send('POST', path, body || {}, opts)
export const patch = (path, body, opts = {}) => send('PATCH', path, body || {}, opts)
export const put = (path, body, opts = {}) => send('PUT', path, body || {}, opts)
export const del = (path, body = undefined, opts = {}) => send('DELETE', path, body, opts)

let cachedMe = null
export async function me(force = false, opts = {}) {
    if (!force && cachedMe) return cachedMe
    const data = await get('/api/me', undefined, opts)
    if (data && typeof data === 'object' && data.participant_id) cachedMe = data
    return data
}
export function resetMeCache() { cachedMe = null }

export async function updateMe(body, opts = {}) {
    const res = await patch('/api/me', body, opts)
    if (res.ok && res.data && typeof res.data === 'object' && res.data.participant_id) cachedMe = res.data
    return res
}

export async function uploadMeAvatar(blobOrBytes, opts = {}) {
    const init = {
        method: 'PUT',
        headers: {
            ...(token ? { Authorization: `Bearer ${token}` } : {}),
            ...(opts.contentType ? { 'Content-Type': opts.contentType } : {}),
            ...(opts.headers || {}),
        },
        body: blobOrBytes,
        ...(opts.signal ? { signal: opts.signal } : {}),
    }
    try {
        const r = await fetch('/api/me/avatar', init)
        if (!r.ok) {
            const payload = await r.json().catch(() => ({}))
            return { ok: false, status: r.status, error: payload.error?.message || payload.error || r.statusText, data: payload }
        }
        const data = await r.json().catch(() => ({}))
        if (data?.profile && typeof data.profile === 'object' && data.profile.participant_id) {
            cachedMe = data.profile
        }
        return { ok: true, status: r.status, data }
    } catch (err) {
        return { ok: false, status: 0, error: String(err?.message || err || 'upload failed') }
    }
}

export async function deleteMeAvatar(opts = {}) {
    const res = await del('/api/me/avatar', undefined, opts)
    if (res.ok && res.data?.profile && typeof res.data.profile === 'object' && res.data.profile.participant_id) {
        cachedMe = res.data.profile
    }
    return res
}

export const approvals = (status = 'pending', opts = {}) => get('/api/approvals', status ? { status } : {}, opts)

export const search = (q, { scopes, limit = 20 } = {}, opts = {}) => get('/api/search', {
    q,
    ...(scopes ? { scopes: Array.isArray(scopes) ? scopes.join(',') : scopes } : {}),
    limit,
}, opts)

export function decideApproval(approvalId, body = {}, idempotencyKey = '', opts = {}) {
    const key = idempotencyKey
        || (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
            ? crypto.randomUUID()
            : `apr-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`)
    return post(`/api/approvals/${encodeURIComponent(approvalId)}/decide`, body, {
        ...opts,
        headers: { ...(opts.headers || {}), 'Idempotency-Key': key },
    })
}

export function eventsStream({ after, topics } = {}) {
    const query = {}
    if (after !== undefined && after !== null && after !== '') query.after = after
    if (topics) query.topics = Array.isArray(topics) ? topics.join(',') : topics
    if (token) query.token = token
    return new EventSource(url('/api/events/stream', query))
}

export const sessionKey = () => token

function makeIdempotencyKey(prefix = 'req') {
    if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') return crypto.randomUUID()
    return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`
}

function toBinaryBlob(blobOrDataUrl, fallbackMime = 'image/png') {
    if (blobOrDataUrl instanceof Blob) return blobOrDataUrl
    const raw = String(blobOrDataUrl || '')
    const match = raw.match(/^data:([^;,]+);base64,(.+)$/i)
    if (!match) throw new Error('Invalid avatar binary payload')
    const mime = match[1] || fallbackMime
    const b64 = match[2]
    const bin = typeof atob === 'function'
        ? atob(b64)
        : Buffer.from(b64, 'base64').toString('binary')
    const bytes = new Uint8Array(bin.length)
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i)
    return new Blob([bytes], { type: mime })
}

// ── Unified Partners Directory (/api/partners*) ──
export const partners = {
    list: (opts = {}) => get('/api/partners', undefined, opts),
    get: (partner_id, opts = {}) => get(`/api/partners/${encodeURIComponent(partner_id)}`, undefined, opts),
    create: (payload, opts = {}) => {
        const hdrs = opts && opts.headers ? opts.headers : {}
        const key = hdrs['Idempotency-Key'] || makeIdempotencyKey('prt')
        return post('/api/partners', payload, {
            ...opts,
            headers: { ...hdrs, 'Idempotency-Key': key },
        })
    },
    update: (partner_id, payload, opts = {}) => patch(`/api/partners/${encodeURIComponent(partner_id)}`, payload, opts),
    remove: (partner_id, opts = {}) => del(`/api/partners/${encodeURIComponent(partner_id)}`, undefined, opts),
    putAvatar: async (partner_id, blobOrDataUrl, opts = {}) => {
        try {
            const blob = toBinaryBlob(blobOrDataUrl, 'image/png')
            const hdrs = {
                ...headers(false),
                'Content-Type': blob.type || 'image/png',
                ...(opts && opts.headers ? opts.headers : {}),
            }
            const init = {
                method: 'PUT',
                headers: hdrs,
                credentials: 'same-origin',
                body: blob,
            }
            if (opts && opts.signal) init.signal = opts.signal
            const r = await fetch(`/api/partners/${encodeURIComponent(partner_id)}/avatar`, init)
            reached(null)
            const text = await r.text()
            let data = null
            try { data = text ? JSON.parse(text) : null } catch { data = null }
            if (!r.ok) return { ok: false, ...problem(r.status, data, text || r.statusText) }
            return { ok: true, status: r.status, data }
        } catch (e) {
            if (e && e.name === 'AbortError') return { ok: false, aborted: true }
            const found = problem(0, null, String(e && e.message || e))
            reached(found)
            return { ok: false, ...found }
        }
    },
    putAppearance: (partner_id, appearance, opts = {}) =>
        put(`/api/partners/${encodeURIComponent(partner_id)}/appearance`, { appearance }, opts),
}

function readBlobBase64(blob) {
    return new Promise((resolve, reject) => {
        if (typeof FileReader !== 'undefined') {
            const reader = new FileReader()
            reader.onload = () => {
                const raw = String(reader.result || '')
                const idx = raw.indexOf(',')
                resolve(idx >= 0 ? raw.slice(idx + 1) : raw)
            }
            reader.onerror = () => reject(reader.error || new Error('Failed to read file'))
            reader.readAsDataURL(blob)
            return
        }
        blob.arrayBuffer().then((buf) => {
            const bytes = new Uint8Array(buf)
            let bin = ''
            for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i])
            resolve(btoa(bin))
        }, reject)
    })
}

// ── Unified Talk (DM & Group Chat · /api/talk/*) ──
export const talk = {
    threads: ({ type = 'all', include_hidden = true, limit = 200, cursor = '' } = {}, opts = {}) =>
        get('/api/talk/threads', {
            type,
            include_hidden: include_hidden ? 'true' : 'false',
            limit,
            ...(cursor ? { cursor } : {}),
        }, opts),
    messages: (thread_id, { before = '', after = '', limit = 100 } = {}, opts = {}) =>
        get(`/api/talk/threads/${encodeURIComponent(thread_id)}/messages`, {
            ...(before ? { before } : {}),
            ...(after ? { after } : {}),
            limit,
        }, opts),
    dm: (peer_id, opts = {}) => post('/api/talk/dm', { peer_id }, opts),
    createGroup: (title, members = [], opts = {}) => post('/api/talk/create_group', { title, members }, opts),
    threadAct: (thread_id, action, extra = {}, opts = {}) => post('/api/talk/thread_act', { thread_id, action, ...extra }, opts),
    read: (payload, opts = {}) => post('/api/talk/read', payload, opts),
    send: (payload, opts = {}) => {
        const hdrs = opts && opts.headers ? opts.headers : {}
        const key = hdrs['Idempotency-Key'] || makeIdempotencyKey('talk')
        return post('/api/talk/send', payload, {
            ...opts,
            headers: { ...hdrs, 'Idempotency-Key': key },
        })
    },
    msgAct: (payload, opts = {}) => post('/api/talk/msg_act', payload, opts),
    search: (thread_id, { q = '', kind = 'all', cursor = '', limit = 50 } = {}, opts = {}) =>
        get('/api/talk/search', {
            thread_id,
            q,
            kind,
            ...(cursor ? { cursor } : {}),
            limit,
        }, opts),
    uploadAttachment: async (file, { scope_kind = 'thread', scope_id = '' } = {}, opts = {}) => {
        const data_b64 = await readBlobBase64(file)
        const res = await post('/api/app/attachments', {
            data_b64,
            filename: file?.name || 'attachment.bin',
            mime: file?.type || '',
            scope_kind,
            scope_id,
        }, opts)
        if (res.ok && res.data && typeof res.data === 'object') {
            const d = res.data
            const name = d.name || d.filename || file?.name || 'attachment.bin'
            const size = Number(d.size ?? d.size_bytes ?? file?.size ?? 0)
            const mime = d.mime || d.type || file?.type || ''
            return {
                ...res,
                data: {
                    ...d,
                    id: d.id || d.attachment_id,
                    name,
                    filename: d.filename || name,
                    mime,
                    type: mime,
                    size,
                    size_bytes: size,
                },
            }
        }
        return res
    },
}

// ── Unified Moments (/api/moments/*) ──
export const moments = {
    feed: ({ author_id = '', cursor = '', limit = 50 } = {}, opts = {}) =>
        get('/api/moments/feed', {
            ...(author_id ? { author_id } : {}),
            ...(cursor ? { cursor } : {}),
            limit,
        }, opts),
    publish: (payload, opts = {}) => {
        const hdrs = opts && opts.headers ? opts.headers : {}
        const key = hdrs['Idempotency-Key'] || makeIdempotencyKey('mom')
        return post('/api/moments/publish', payload, {
            ...opts,
            headers: { ...hdrs, 'Idempotency-Key': key },
        })
    },
    remove: (moment_id, opts = {}) => post('/api/moments/delete', { moment_id }, opts),
    delete: (moment_id, opts = {}) => post('/api/moments/delete', { moment_id }, opts),
    like: (moment_id, liked, opts = {}) => post('/api/moments/like', {
        moment_id,
        ...(typeof liked === 'boolean' ? { liked } : {}),
    }, opts),
    comment: (moment_id, text, reply_to = null, opts = {}) => post('/api/moments/comment', {
        moment_id,
        text,
        ...(reply_to ? { reply_to } : {}),
    }, opts),
    deleteComment: (moment_id, comment_id, opts = {}) => post('/api/moments/delete_comment', {
        moment_id,
        comment_id,
    }, opts),
    read: (payload, opts = {}) => post('/api/moments/read', payload, opts),
    uploadMedia: async (blobOrFile, filename = '', opts = {}) => {
        try {
            const name = filename || blobOrFile?.name || 'moment.png'
            const hdrs = {
                ...headers(false),
                'Content-Type': blobOrFile?.type || 'application/octet-stream',
                'X-Filename': encodeURIComponent(name),
                ...(opts && opts.headers ? opts.headers : {}),
            }
            const init = {
                method: 'POST',
                headers: hdrs,
                credentials: 'same-origin',
                body: blobOrFile,
            }
            if (opts && opts.signal) init.signal = opts.signal
            const r = await fetch('/api/moments/media', init)
            reached(null)
            const text = await r.text()
            let data = null
            try { data = text ? JSON.parse(text) : null } catch { data = null }
            if (!r.ok) return { ok: false, ...problem(r.status, data, text || r.statusText) }
            return { ok: true, status: r.status, data }
        } catch (e) {
            if (e && e.name === 'AbortError') return { ok: false, aborted: true }
            const found = problem(0, null, String(e && e.message || e))
            reached(found)
            return { ok: false, ...found }
        }
    },
}

// ── User sticker library & pluggable search (/api/app/stickers, /api/app/sticker_media) ──
export const stickers = {
    list: (opts = {}) => get('/api/app/stickers', null, opts),
    search: (q, extra = {}, opts = {}) => get('/api/app/stickers', { q, ...extra }, opts),
    saveRemote: (item, opts = {}) => post('/api/app/stickers', {
        action: 'save',
        url: item.url,
        fallback_url: item.fallback_url || '',
        title: item.title || '',
        tags: Array.isArray(item.tags) ? item.tags : [],
        source: item.source || 'remote',
        mark_used: true,
    }, opts),
    upload: (payload, opts = {}) => post('/api/app/stickers', { action: 'upload', ...payload }, opts),
    use: (id, opts = {}) => post('/api/app/stickers', { action: 'use', id }, opts),
    pin: (id, pinned, opts = {}) => post('/api/app/stickers', {
        action: 'pin',
        id,
        ...(typeof pinned === 'boolean' ? { pinned } : {}),
    }, opts),
    remove: (id, opts = {}) => post('/api/app/stickers', { action: 'delete', id }, opts),
    mediaUrl: (id) => url('/api/app/sticker_media', { id, ...(token ? { token } : {}) }),
    withToken: (rawUrl) => {
        if (!rawUrl || !token || /[?&]token=/.test(rawUrl)) return rawUrl
        return `${rawUrl}${rawUrl.includes('?') ? '&' : '?'}token=${encodeURIComponent(token)}`
    },
}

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
    // Local multi-agent Moments & Commons rooms (SSOT across GUI, TUI, CLI; identity from /api/me).
    moments: (identity, page = {}) => get('/api/app/moments', { ...page, identity }),
    momentsAct: (op, body = {}) => post('/api/app/moments', { ...body, op, _write: true }),
    commons: async (room = 'lounge', more = {}, onForbidden) => {
        const data = await get('/api/agent/commons', { room, ...more }, {
            onProblem: issue => { if (issue.code === 'forbidden') onForbidden?.() },
        })
        // Management rights alone do not grant a participant access to restricted conversations.
        if (!Array.isArray(data?.rooms)) return data
        let viewerId = data.actor_id || data.participant_id || cachedMe?.participant_id || ''
        if (!viewerId && data.rooms.some(r => r?.membership_mode === 'explicit')) {
            const selfInfo = await me()
            viewerId = selfInfo?.participant_id || ''
        }
        const rooms = data.rooms.filter(r => r?.id && (r.can_read === undefined || r.can_read === true)
            && (r.membership_mode === undefined || r.membership_mode === 'open_default'
                || r.membership_mode === 'explicit' && Array.isArray(r.members) && Boolean(viewerId) && r.members.includes(viewerId)))
        return { ...data, rooms }
    },
    // Every partner's chats, the rooms and the calendars, by the words in them: {messages, chats, events}.
    find: (q, opts = {}) => get('/api/agent/find', { q }, opts),
    commonsAct: (action, body = {}) => post('/api/agent/commons', { action, ...body }),
    // Passive private Showcase works.
    showcase: (identity, id = '') => get('/api/agent/showcase', id ? { identity, id } : { identity }),
    showcaseAct: (identity, action, body = {}) => post('/api/agent/showcase', { identity, action, ...body }),
    // Shared world subscriptions. The list and subscribe/unsubscribe calls do not send an identity;
    // GET asks for scope=shared, which is also the host default.
    feeds: (id = '') => get('/api/agent/feeds', id ? { scope: 'shared', id } : { scope: 'shared' }),
    feedsAct: (action, body = {}) => post('/api/agent/feeds', { ...body, scope: 'shared', action }),
}
