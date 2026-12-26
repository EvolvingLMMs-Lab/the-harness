// All timeline and unread state is projected from the host's last observation.
// Moment IDs are opaque. Never infer ordering or a watermark from their spelling.
export const MAX_UNREAD_MOMENT_AUTHORS = 5
export const isOwner = id => id === 'owner' || id === '_owner'

export function momentSeconds(at) {
    const time = Number(at)
    if (Number.isFinite(time)) return time > 1e12 ? time / 1000 : time
    return Date.parse(at) / 1000 || 0
}

export function timeline(data) {
    if (data?.ok === false || data?.available === false || !Array.isArray(data?.moments)) return null
    const rows = data.moments.filter(row => row?.id && row.author_id)
        .sort((a, b) => momentSeconds(b.created_at) - momentSeconds(a.created_at))
    const byId = new Map()
    for (const row of rows) {
        const newer = byId.get(row.id)
        if (!newer) byId.set(row.id, row)
        else if (newer.author_id === row.author_id && !Object.hasOwn(newer, 'has_shared_artifact')
            && Object.hasOwn(row, 'has_shared_artifact')) {
            byId.set(row.id, { ...newer, has_shared_artifact: row.has_shared_artifact === true })
        }
    }
    const posts = [...byId.values()]
    const count = Number.isSafeInteger(data.unread_count) && data.unread_count >= 0
        ? data.unread_count : posts.filter(p => p.unread && !isOwner(p.author_id)).length
    return { posts, count }
}

// What others did with the owner's own words: a like or a comment under a post of the owner, a
// reply to a comment of the owner. Newest first; `key` names each one for good.
export function interactions(posts) {
    const rows = []
    for (const p of posts) {
        const comments = Array.isArray(p.comments) ? p.comments : [], mine = isOwner(p.author_id)
        if (mine) for (const like of p.likes || []) {
            const by = like?.id || like?.author_id || like
            if (by && !isOwner(by)) rows.push({ key:`${p.id}/like/${by}`, kind:'like', post:p, author_id:by, time:0 })
        }
        for (const c of comments) {
            const target = comments.find(x => x.id === c.reply_to_id)
            if (!isOwner(c.author_id) && (mine || (target && isOwner(target.author_id)))) {
                rows.push({ key:`${p.id}/comment/${c.id}`, kind:'comment', post:p, author_id:c.author_id, author_name:c.author_name, text:c.text, time:momentSeconds(c.created_at) })
            }
        }
    }
    return rows.sort((a, b) => b.time - a.time)
}

export function filterMomentsByAuthor(posts, id) {
    return id ? posts.filter(p => p.author_id === id) : posts
}

export function getUnreadMomentAuthors(posts, activeId = null) {
    const latest = new Map()
    for (const row of posts) {
        if (!isOwner(row.author_id) && !latest.has(row.author_id)) latest.set(row.author_id, row)
    }
    const all = [...latest.values()].filter(p => p.unread || p.author_id === activeId)
    const shown = all.slice(0, MAX_UNREAD_MOMENT_AUTHORS)
    if (latest.has(activeId) && !shown.includes(latest.get(activeId))) {
        shown[shown.length - 1] = latest.get(activeId)
    }
    return shown
}

export function momentImage(media, origin) {
    const first = Array.isArray(media) && media[0]
    if (!['image', 'sticker'].includes(first?.kind) || typeof first.uri !== 'string' || !first.uri) return ''
    if (/^data:image\/(png|jpeg|webp|gif);base64,[\w+/]+=*$/i.test(first.uri)) return first.uri
    // A world object URI is not itself a URL. Only load a projected local resource.
    try {
        const url = new URL(first.uri, origin)
        if (url.origin === origin && !url.username && !url.password &&
            (url.pathname.startsWith('/static/') || url.pathname.startsWith('/api/app/attachments/')
                || url.pathname === '/api/app/moment_media')) return url.href
    } catch { /* no displayable resource */ }
    return ''
}

// Invalidate an in-flight read before a mutation and each newer read.
// Do not infer successful changes from the click or a partial write receipt.
export function momentRequests(api, accept) {
    let version = 0
    const pending = new Set()
    async function refresh() {
        const at = ++version
        let data
        try { data = await api.moments() } catch { data = null }
        if (at === version) accept(timeline(data), data?.available === false)
    }
    async function act(op, body, key = op) {
        if (pending.has(key)) return null
        pending.add(key)
        version++
        try {
            const r = await api.momentsAct(op, body)
            if (!r?.ok || !r.data || r.data.ok === false || r.data?.available === false || r.data?.error) {
                throw new Error(r?.error || r?.data?.error || '')
            }
            return r
        } finally {
            pending.delete(key)
        }
    }
    return { refresh, act }
}

// The conversation of the owner with the author of a post, and the post it is about. Nothing is sent by opening it.
export function directReceipt(post) {
    if (!post?.id || !post.author_id || isOwner(post.author_id)) return null
    return { ok: true, chat_id: 'main', peer_id: post.author_id, peer_name: post.author_name || post.author_id,
        source_moment_id: post.id, moment_excerpt: String(post.text || '').split(/\s+/).filter(Boolean).join(' ').slice(0, 160) }
}

// Author selection is not a read receipt. Report only rows in the active scrollport.
export function visibleUnread(entries, posts, active, pending) {
    if (!active || isOwner(active)) return []
    const ids = new Set()
    for (const { isIntersecting, intersectionRect, target } of entries) {
        if (!isIntersecting || !target.isConnected || !intersectionRect.width || !intersectionRect.height) continue
        const id = target.dataset.moment
        if (!pending.has(id) && posts.some(p => p.id === id && p.unread && p.author_id === active)) ids.add(id)
    }
    return [...ids]
}
