import { contentOf } from './content.js'
import { hasSharedArtifact, previewQuery } from './shared_preview_logic.js'

// SQLite seq is the paging cursor. Only use it as a UI key for pre-ID chats.
function envelope(r, previous) {
    const id = [r.message_id, r.id].find(x => typeof x === 'string' && x.trim())
    const old = id && previous?.get(id)
    return {
        has_shared_artifact: Object.hasOwn(r,'has_shared_artifact') ? hasSharedArtifact(r) : old?.has_shared_artifact,
        id: id || (Number.isSafeInteger(r.seq) ? 'seq:' + r.seq : undefined),
        message_id: id, seq: r.seq, time: r.ts ?? r.server_ts ?? r.time,
    }
}

function ordered(messages) {
    return [...messages.values()].sort((a,b) => {
        if (a.seq != null && b.seq != null) return a.seq - b.seq
        if (a.burst_id && a.burst_id === b.burst_id) return a.burst_index - b.burst_index
        return a.time - b.time
    })
}

// A message's words on one line of a list, without the marks its bubble draws from.
export const plain = text => String(text || '')
    .replace(/```[^\n]*\n?/g, '')
    .replace(/!?\[([^\]]*)\]\([^)\s]*\)/g, '$1')
    .replace(/`([^`\n]*)`/g, '$1')
    .replace(/(\*\*|~~)(?=\S)(.+?)\1/g, '$2')
    .replace(/^\s*(?:#{1,6}|>|[-*+])\s+/gm, '')
    .replace(/\s+/g, ' ').trim()

// The conversation of the person at the frontend and an agent.
export function directMessages(rows, id, previous = []) {
    const messages = new Map(previous.map(m => [m.id,m]))
    for (const r of rows || []) {
        const mine = r.event === 'user' && r.from_owner !== false
        if (!mine && r.event !== 'reply') continue
        const meta = envelope(r,messages)
        if (!meta.id) continue
        // Only stream patches (or repeats in the same batch) can inherit fields.
        // A fresh history page always starts from an empty map.
        const old = meta.message_id && messages.get(meta.message_id)
        const value = {
            ...meta, mine, sender: mine ? 'owner' : id,
            seq:meta.seq ?? old?.seq, time:meta.time ?? old?.time,
            text:r.text ?? old?.text ?? '', client:r.client_id ?? old?.client,
            about:r.about ?? old?.about, source_ref:r.source_ref ?? old?.source_ref, target_ids:r.target_ids ?? old?.target_ids,
            media:r.media ?? old?.media, moment_excerpt:r.moment_excerpt ?? old?.moment_excerpt,
            burst_id:r.burst_id ?? old?.burst_id, burst_index:r.burst_index ?? old?.burst_index,
            source_moment_id:r.source_moment_id ?? old?.source_moment_id,
            // The shared viewer builds authenticated URLs only from local attachment ids.
            files: (r.files ?? old?.files ?? []).filter(f => f?.id).map(({ id, name, type, mime, size }) => ({ id, name, type, mime, size })),
        }
        if (value.text || value.files.length || previewQuery('message',value)) messages.set(meta.id,value)
        else messages.delete(meta.id)
    }
    return ordered(messages)
}

// A history snapshot replaces the loaded page.
// Preserve only the stream tail that arrived while that request was in flight.
export function directPage(thread, data, requestedAt) {
    const rows = data.records || []
    const newest = rows.reduce((n,r) => Math.max(n,r.seq || 0),data.newest_seq || 0)
    const stream = requestedAt === undefined
    const concurrent = thread.cursor > requestedAt && thread.cursor > newest
    const messages = directMessages(rows,thread.id,stream ? thread.messages : [])
    if (concurrent) {
        const ids = new Set(messages.map(m => m.id))
        messages.push(...thread.messages.filter(m => m.seq > newest && !ids.has(m.id)))
    }
    return {
        messages,
        cursor: stream || concurrent ? Math.max(thread.cursor || 0,newest) : newest,
        more: stream ? thread.more : !!data.has_more,
    }
}

// Subscribe only to the selected DM. The next history read reconnects a failed
// stream from its current cursor instead of replaying an old EventSource URL.
export function directStream(connect, receive) {
    let active, source
    function pause() {
        active = null
        source?.close()
        source = null
    }
    function watch(thread) {
        if (active === thread) return
        pause()
        if (!thread || thread.group || !thread.ready) return
        active = thread
        const es = source = connect(thread.id, thread.chat, thread.cursor)
        es.addEventListener('chat', ev => {
            if (es !== source) return
            let data
            try { data = JSON.parse(ev.data) } catch { return }
            if (data?.chat !== thread.chat || (data.identity && data.identity !== thread.id) ||
                !Array.isArray(data.records)) return
            receive(thread,data)
        })
        es.onerror = () => { if (es === source) pause() }
    }
    return { pause, watch, watching: thread => active === thread }
}

// Commons returns a different room if the requested room has gone away.
// Never project messages from that fallback into the requested conversation.
export function groupMessages(data, room) {
    if (!room || data?.room?.id !== room || !Array.isArray(data.messages)) return null
    const messages = new Map()
    for (const m of data.messages) {
        const meta = envelope(m,messages)
        if (meta.id) messages.set(meta.id, {
            ...m, ...meta, mine: !!m.from_owner, sender: m.from_owner ? 'owner' : m.sender,
            text: m.text || '', files: [],
        })
    }
    return ordered(messages)
}

// The conversations as they are listed: each room, and one row for each agent. That is the one with the main conversation, which has the others with
// the agent as `branches`, {chat, title, unread, updated, preview, hidden}.
export const listed = threads => threads.filter(t => t.group || (t.chat || 'main') === 'main')

// What is new in the branches, but for the one that is read now (`open`: its chat).
export function branchesUnread(t, open = null) {
    return (t.branches || []).reduce((sum, b) => sum + (b.chat === open ? 0 : b.unread || 0), 0)
}

// When something was said last in any of its conversations that are shown, and what.
export function latest(t) {
    return (t.branches || []).filter(b => !b.hidden).reduce((last, b) => b.updated > last.time ? { time: b.updated, preview: plain(b.preview) } : last, { time: t.time, preview: t.preview })
}

export function visibleThreads(threads, search = '') {
    const q = search.trim().toLowerCase()
    return listed(threads).filter(t => q
        ? [t.name, t.id, t.draft, t.preview, ...(t.branches || []).map(b => b.title)].some(s => String(s || '').toLowerCase().includes(q))
        : !t.hidden || t.asks).sort((a, b) => Number(!!b.pinned) - Number(!!a.pinned) || latest(b).time - latest(a).time)
}

export function unread(t) {
    const n = t.unread + (t.elsewhere || 0)
    return t.flagged ? Math.max(1, n) : n
}

export function unreadTotal(threads) {
    return listed(threads).reduce((sum, t) => sum + (t.hidden || t.muted ? 0 : unread(t)) + (t.asks || 0), 0)
}

// The rows of a conversation with those of what was requested (`asks`: {time, key, html}) by time. While there are earlier messages (`more`), none
// stands before the first of those that are here; what waits is at the end.
export function withAsks(rows, asks, more = false) {
    const from = more && rows.length ? rows[0].message.time : 0, left = asks.filter(one => one.time >= from), out = []
    for (const row of rows) {
        while (left.length && left[0].time < row.message.time) out.push(left.shift())
        out.push(row)
    }
    return [...out, ...left]
}

// Each seq is another once messages were put before those there were (`earlier`: how many), so what was seen last has another one too. One that
// was kept without that number is of a version that counted otherwise: null, as if nothing was kept.
export function seenAmong(thread, earlier) {
    return thread.seen == null || thread.earlier == null ? null : thread.seen + earlier - thread.earlier
}

export function newGroupPosts(messages, seen) {
    return messages.filter(m => !m.mine && m.seq > seen)
}

export function mentionAtEnd(value, cursor, handles) {
    const match = value.slice(0, cursor).match(/(?:^|\s)(@([^\s@]+) ?)$/u)
    return match && handles.includes(match[2]) ? cursor - match[1].length : null
}

// Never route a queued write via a mutable current thread.
export function dispatch(agent, target, item, name) {
    if (target.group) {
        if (item.files?.length) throw new Error('Room attachments are not supported')
        return agent.commonsAct('send', {
            room: target.id, text: item.text, owner_name: name, idempotency_key: item.client,
            ...(item.reply_to ? { reply_to: item.reply_to } : {}),
        })
    }
    return agent.say(target.id, target.chat, contentOf(item.text, item.files), { client_id: item.client, ...(item.source_moment_id ? { source_moment_id:item.source_moment_id } : {}) })
}

// A queued job has no source ID. A confirmed share can be opened while the
// history refresh is in flight. A prior stream delivery wins over a late ACK.
export function confirmDelivery(thread, item, data) {
    const receipt = data?.message ?? data
    if (!receipt) return
    const meta = envelope(receipt)
    item.serverId = meta.message_id
    if (!previewQuery('message',meta) || !thread.pending.includes(item)) return
    thread.pending = thread.pending.filter(m => m !== item)
    if (thread.messages.some(m => m.id === meta.id)) return
    thread.messages.push({ ...item, ...meta, pending:false, time:meta.time ?? item.time })
}

// A Moments receipt is a navigation target, never an instruction to send.
// Do not let a bad or mismatched receipt fall through to the main conversation.
export function directRoute(id, receipt) {
    if (receipt == null) return { chat: 'main', reference: null }
    if (receipt.ok !== true || receipt.peer_id !== id || typeof receipt.chat_id !== 'string' ||
        !receipt.chat_id.trim() || typeof receipt.source_moment_id !== 'string' || !receipt.source_moment_id.trim()) return null
    return { chat: receipt.chat_id, reference: {
        source_moment_id: receipt.source_moment_id,
        moment_excerpt: String(receipt.moment_excerpt || ''),
    } }
}

export function threadKey(id, group, chat = 'main') {
    return group ? 'room:' + id : 'dm:' + JSON.stringify([id, chat])
}
