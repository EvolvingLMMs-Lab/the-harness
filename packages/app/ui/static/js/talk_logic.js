import { hasSharedArtifact, previewQuery } from './shared_preview_logic.js'

// SQLite seq is the paging cursor. Only use it as a UI key for pre-ID chats.
function envelope(r) {
    const id = [r.message_id, r.id].find(x => typeof x === 'string' && x.trim())
    return {
        id: id || (Number.isSafeInteger(r.seq) ? 'seq:' + r.seq : undefined),
        message_id: id, seq: r.seq, time: r.ts ?? r.server_ts ?? r.time,
    }
}

function ordered(messages) {
    const byId = new Map()
    for (const m of messages) if (m.id) byId.set(m.id,m)
    return [...byId.values()].sort((a,b) => {
        if (a.seq != null && b.seq != null) return a.seq - b.seq
        if (a.burst_id && a.burst_id === b.burst_id) return a.burst_index - b.burst_index
        return a.time - b.time
    })
}

// The public conversation contains only exchanges visible to the owner.
// Tool traces, background records and reasoning belong to the workspace.
export function directMessages(rows, id) {
    return ordered((rows || []).flatMap(r => {
        const mine = r.event === 'user' && !r.delegated && r.from_owner !== false
        if (!mine && r.event !== 'reply') return []
        const meta = envelope(r)
        if (!r.text && !r.files?.length && !r.task_ref &&
            !(hasSharedArtifact(r) && previewQuery('message',meta))) return []
        return [{
            ...meta, mine, sender: mine ? 'owner' : id,
            text: r.text || '', client: r.client_id,
            task: r.task_ref, reactions: r.reactions,
            source_ref:r.source_ref, target_ids:r.target_ids, media:r.media,
            moment_excerpt:r.moment_excerpt,
            burst_id:r.burst_id, burst_index:r.burst_index, source_moment_id:r.source_moment_id,
            // Let the shared viewer build authenticated URLs only from local attachment ids.
            files: (r.files || []).filter(f => f?.id).map(({ id, name, type, mime, size }) => ({ id, name, type, mime, size })),
        }]
    }))
}

// A history snapshot replaces the loaded page (including rewinds and reactions).
// Preserve only the stream tail that arrived while that request was in flight.
export function directPage(thread, data, requestedAt) {
    const rows = data.records || []
    const newest = rows.reduce((n,r) => Math.max(n,r.seq || 0),data.newest_seq || 0)
    const incoming = directMessages(rows,thread.id)
    const stream = requestedAt === undefined
    const concurrent = thread.cursor > requestedAt && thread.cursor > newest
    const keep = stream ? thread.messages : concurrent ? thread.messages.filter(m => m.seq > newest) : []
    return {
        messages: keep.length ? ordered([...keep,...incoming]) : incoming,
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
    return { pause, watch }
}

// Commons returns a different room if the requested room has gone away.
// Never project messages from that fallback into the requested conversation.
export function groupMessages(data, room) {
    if (!room || data?.room?.id !== room || !Array.isArray(data.messages)) return null
    return ordered(data.messages.map(m => ({
        ...m, ...envelope(m), mine: !!m.from_owner, sender: m.from_owner ? 'owner' : m.sender,
        text: m.text || '', files: [], task: undefined,
    })))
}

export function visibleThreads(threads, search = '') {
    const q = search.trim().toLowerCase()
    return threads.filter(t => q
        ? [t.name, t.id, t.draft, t.preview].some(s => String(s || '').toLowerCase().includes(q))
        : !t.hidden).sort((a, b) => Number(!!b.pinned) - Number(!!a.pinned) || b.time - a.time)
}

export function unread(t) {
    if (t.flagged) return Math.max(1, t.unread)
    return t.unread
}

export function unreadTotal(threads) {
    return threads.reduce((sum, t) => sum + (t.hidden || t.muted ? 0 : unread(t)), 0)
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
    return agent.say(target.id, target.chat, item.text, { client_id: item.client, ...(item.source_moment_id ? { source_moment_id:item.source_moment_id } : {}), files: item.files.map(f => f.id) })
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
