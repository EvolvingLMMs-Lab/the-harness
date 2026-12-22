// The public conversation contains only exchanges visible to the owner.
// Tool traces, background records and reasoning belong to the workspace.
export function directMessages(rows, id) {
    return (rows || []).flatMap(r => {
        const mine = r.event === 'user' && !r.delegated && r.from_owner !== false
        if (!mine && r.event !== 'reply') return []
        if (!r.text && !r.files?.length && !r.task_ref) return []
        return [{
            id: 'seq:' + r.seq, seq: r.seq, mine, sender: mine ? 'owner' : id,
            time: r.time, text: r.text || '', client: r.client_id,
            task: r.task_ref, reactions: r.reactions,
            burst_id:r.burst_id, burst_index:r.burst_index, source_moment_id:r.source_moment_id,
            // Let the shared viewer build authenticated URLs only from local attachment ids.
            files: (r.files || []).filter(f => f?.id).map(({ id, name, type, mime, size }) => ({ id, name, type, mime, size })),
        }]
    })
}

// Commons returns a different room if the requested room has gone away.
// Never project messages from that fallback into the requested conversation.
export function groupMessages(data, room) {
    if (!room || data?.room?.id !== room) return null
    return data.messages.map(m => ({
        ...m, mine: !!m.from_owner, sender: m.from_owner ? 'owner' : m.sender,
        text: m.text || '', files: [], task: undefined,
    }))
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
    if (receipt.ok !== true || receipt.peer_id !== id || !String(receipt.chat_id || '').trim() ||
        !receipt.source_moment_id || typeof receipt.chat_id !== 'string') return null
    return { chat: receipt.chat_id, reference: {
        source_moment_id: receipt.source_moment_id,
        moment_excerpt: String(receipt.moment_excerpt || ''),
    } }
}

export function threadKey(id, group, chat = 'main') {
    return group ? 'room:' + id : 'dm:' + JSON.stringify([id, chat])
}
