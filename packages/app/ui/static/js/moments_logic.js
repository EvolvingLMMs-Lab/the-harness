// All timeline and unread state is projected from the host's last observation.
// Moment IDs are opaque. Never infer ordering or a watermark from their spelling.
export const MAX_UNREAD_MOMENT_AUTHORS = 5

export function isOwner(id, myId = '') {
    const selfId = typeof myId === 'string' ? myId.trim() : ''
    if (selfId) return Boolean(id) && id === selfId
    return id === 'owner' || id === '_owner'
}

export function momentSeconds(at) {
    const time = Number(at)
    if (Number.isFinite(time)) return time > 1e12 ? time / 1000 : time
    return Date.parse(at) / 1000 || 0
}

export function timeline(data, opts) {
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
    const hasV2 = Boolean(opts)
        || Object.hasOwn(data, 'read_watermark_by_author')
        || Object.hasOwn(data, 'unread_interactions')
    if (!hasV2) {
        const count = Number.isSafeInteger(data.unread_count) && data.unread_count >= 0
            ? data.unread_count : posts.filter(p => p.unread && !isOwner(p.author_id)).length
        return { posts, count }
    }
    const myId = typeof opts?.myId === 'string' ? opts.myId.trim() : ''
    const watermarks = data.read_watermark_by_author && typeof data.read_watermark_by_author === 'object'
        && !Array.isArray(data.read_watermark_by_author)
        ? { ...data.read_watermark_by_author } : {}
    const unreadInteractions = Array.isArray(data.unread_interactions)
        ? data.unread_interactions.filter(Boolean) : []
    const count = computeMomentsBadgeCount({ posts, watermarks, unreadInteractions, myId })
    return {
        posts,
        count,
        watermarks,
        unreadInteractions,
        nextCursor: typeof data.next_cursor === 'string' && data.next_cursor ? data.next_cursor : null,
        hasMore: Boolean(data.has_more),
    }
}

// What others did with the owner's own words: a like or a comment under a post of the owner, a
// reply to a comment of the owner. Newest first; `key` names each one for good.
export function interactions(posts, myId = '') {
    const rows = []
    for (const p of (Array.isArray(posts) ? posts : [])) {
        if (!p) continue
        const comments = Array.isArray(p.comments) ? p.comments : [], mine = isOwner(p.author_id, myId)
        if (mine) for (const like of p.likes || []) {
            const by = like?.id || like?.author_id || like
            if (by && !isOwner(by, myId)) rows.push({ key:`${p.id}/like/${by}`, kind:'like', post:p, author_id:by, time:0 })
        }
        for (const c of comments) {
            const replyTargetId = c.reply_to || c.reply_to_id
            const target = replyTargetId ? comments.find(x => x.id === replyTargetId) : null
            if (!isOwner(c.author_id, myId) && (mine || (target && isOwner(target.author_id, myId)))) {
                rows.push({ key:`${p.id}/comment/${c.id}`, kind:'comment', post:p, author_id:c.author_id, author_name:c.author_name, text:c.text, time:momentSeconds(c.created_at) })
            }
        }
    }
    return rows.sort((a, b) => b.time - a.time)
}

export function filterMomentsByAuthor(posts, id) {
    const list = Array.isArray(posts) ? posts : []
    return id ? list.filter(p => p && p.author_id === id) : list
}

export function getUnreadMomentAuthors(posts, activeOrWatermarks = null, opts = {}) {
    const list = Array.isArray(posts) ? posts : []
    const normOpts = typeof opts === 'number' ? { maxCount: opts } : (opts || {})
    const myId = typeof normOpts.myId === 'string' ? normOpts.myId.trim() : ''
    const maxCount = normOpts.maxCount === Infinity || Number.isFinite(normOpts.maxCount)
        ? normOpts.maxCount : MAX_UNREAD_MOMENT_AUTHORS
    const latest = new Map()
    for (const row of list) {
        if (!row?.author_id || !row?.id || isOwner(row.author_id, myId)) continue
        if (!latest.has(row.author_id)) latest.set(row.author_id, row)
    }
    const isWatermarkArg = activeOrWatermarks !== null && activeOrWatermarks !== undefined
        && typeof activeOrWatermarks === 'object'
    if (isWatermarkArg) {
        const isMapObj = !(activeOrWatermarks instanceof Set) && !Array.isArray(activeOrWatermarks)
        const legacySet = !isMapObj ? new Set(activeOrWatermarks) : null
        const activeId = typeof normOpts.activeId === 'string' && normOpts.activeId ? normOpts.activeId : null
        const project = (row) => {
            const isRead = isMapObj
                ? activeOrWatermarks[row.author_id] === row.id
                : legacySet.has(row.author_id)
            return { ...row, moment_id: row.id, unread: !isRead }
        }
        const all = []
        for (const row of latest.values()) {
            const projected = project(row)
            if (projected.unread || row.author_id === activeId) all.push(projected)
        }
        const shown = maxCount === Infinity ? all : all.slice(0, maxCount)
        if (activeId && latest.has(activeId) && !shown.some(item => item.author_id === activeId) && shown.length > 0) {
            shown[shown.length - 1] = project(latest.get(activeId))
        }
        return shown
    }
    const activeId = typeof activeOrWatermarks === 'string' && activeOrWatermarks ? activeOrWatermarks : null
    const all = [...latest.values()].filter(p => p.unread || p.author_id === activeId)
    const shown = maxCount === Infinity ? all : all.slice(0, maxCount)
    if (activeId && latest.has(activeId) && !shown.includes(latest.get(activeId)) && shown.length > 0) {
        shown[shown.length - 1] = latest.get(activeId)
    }
    return shown
}

export function computeMomentsBadgeCount({ posts = [], watermarks = {}, unreadInteractions = [], myId = '' } = {}) {
    const unreadAuthors = getUnreadMomentAuthors(posts, watermarks, { myId, maxCount: Infinity }).length
    const interactionCount = Array.isArray(unreadInteractions)
        ? unreadInteractions.length
        : (Number.isFinite(Number(unreadInteractions)) ? Number(unreadInteractions) : 0)
    return unreadAuthors + Math.max(0, interactionCount)
}

export function momentImage(mediaOrPost, origin, token = '') {
    let rawUri = ''
    if (Array.isArray(mediaOrPost)) {
        const first = mediaOrPost[0]
        if (!['image', 'sticker'].includes(first?.kind) || typeof first.uri !== 'string' || !first.uri) return ''
        rawUri = first.uri
    } else if (mediaOrPost && typeof mediaOrPost === 'object') {
        if (typeof mediaOrPost.image_url === 'string' && mediaOrPost.image_url.trim()) {
            const kind = mediaOrPost.image_kind || 'image'
            if (!['image', 'sticker'].includes(kind)) return ''
            rawUri = mediaOrPost.image_url.trim()
        } else if (Array.isArray(mediaOrPost.media)) {
            return momentImage(mediaOrPost.media, origin, token)
        } else {
            return ''
        }
    } else {
        return ''
    }
    if (!rawUri || /[\x00-\x1f\x7f\\]/.test(rawUri)) return ''
    if (/^data:image\/(png|jpeg|webp|gif);base64,[\w+/]+=*$/i.test(rawUri)) return rawUri
    if (rawUri.includes('..')) return ''
    // A world object URI is not itself a URL. Only load a projected local resource.
    try {
        const url = new URL(rawUri, origin)
        if (url.origin !== origin || url.username || url.password) return ''
        let decodedPath = ''
        try { decodedPath = decodeURIComponent(url.pathname) } catch { return '' }
        if (decodedPath.includes('..') || decodedPath.includes('\\')) return ''
        const isStatic = url.pathname.startsWith('/static/')
        const isAttachment = url.pathname.startsWith('/api/app/attachments/')
        const isLegacyMedia = url.pathname === '/api/app/moment_media'
        const isMomentMedia = /^\/api\/moments\/media\/[A-Za-z0-9._-]{4,120}$/.test(url.pathname)
        if (!isStatic && !isAttachment && !isLegacyMedia && !isMomentMedia) return ''
        const tok = typeof token === 'string' ? token.trim() : ''
        if (tok && (isAttachment || isLegacyMedia || isMomentMedia) && !url.searchParams.has('token')) {
            url.searchParams.set('token', tok)
        }
        return url.href
    } catch { /* no displayable resource */ }
    return ''
}

// Invalidate an in-flight read before a mutation and each newer read.
// Do not infer successful changes from the click or a partial write receipt.
export function momentRequests(api, accept, opts = null) {
    let version = 0
    const pending = new Set()
    async function refresh() {
        const at = ++version
        let data
        try { data = await api.moments() } catch { data = null }
        if (at === version) {
            const projected = opts ? timeline(data, { myId: opts.myId?.() || '' }) : timeline(data)
            accept(projected, data?.available === false)
        }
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

export function matchesDirect(post, receipt, myId = '') {
    return !!post?.author_id && !isOwner(post.author_id, myId) && receipt?.ok === true
        && receipt.peer_id === post.author_id && receipt.source_moment_id === post.id
        && typeof receipt.chat_id === 'string' && !!receipt.chat_id.trim()
}

// Author selection is not a read receipt. Report only rows in the active scrollport.
export function visibleUnread(entries, posts, active, pending, myId = '') {
    if (!active || isOwner(active, myId)) return []
    const ids = new Set()
    for (const { isIntersecting, intersectionRect, target } of entries) {
        if (!isIntersecting || !target.isConnected || !intersectionRect.width || !intersectionRect.height) continue
        const id = target.dataset.moment
        if (!pending.has(id) && posts.some(p => p.id === id && p.unread && p.author_id === active)) ids.add(id)
    }
    return [...ids]
}
