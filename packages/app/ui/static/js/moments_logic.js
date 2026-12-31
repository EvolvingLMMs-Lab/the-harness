// All timeline and unread state is projected from the host's last observation.
// Moment IDs are opaque. Never infer ordering or a watermark from their spelling.
export const MAX_UNREAD_MOMENT_AUTHORS = 5
export const MAX_MOMENT_IMAGE_BYTES = 4 * 1024 * 1024

const DEFAULT_TT = (zh) => zh
const ALLOWED_MOMENT_IMAGE_MIME_RE = /^image\/(png|jpeg|webp|gif)$/i
const ALLOWED_MOMENT_IMAGE_EXT_RE = /\.(png|jpe?g|webp|gif)$/i

export function normalizeMomentImageName(file) {
    const raw = typeof file?.name === 'string' ? file.name.trim() : ''
    if (raw) return raw
    const mime = String(file?.type || '').trim().toLowerCase()
    if (mime === 'image/jpeg') return 'moment.jpg'
    if (mime === 'image/webp') return 'moment.webp'
    if (mime === 'image/gif') return 'moment.gif'
    return 'moment.png'
}

export function validateMomentImageFile(fileOrFiles, maxBytesOrOpts = MAX_MOMENT_IMAGE_BYTES, maybeOpts = {}) {
    const isOptsSecond = typeof maxBytesOrOpts === 'object' && maxBytesOrOpts !== null
    const maxBytes = isOptsSecond ? MAX_MOMENT_IMAGE_BYTES : maxBytesOrOpts
    const opts = isOptsSecond ? maxBytesOrOpts : (maybeOpts || {})
    const tt = typeof opts.tt === 'function' ? opts.tt : DEFAULT_TT

    let file = fileOrFiles
    const isCollection = fileOrFiles && typeof fileOrFiles === 'object'
        && (Array.isArray(fileOrFiles)
            || (typeof fileOrFiles.length === 'number' && !('size' in fileOrFiles) && !('type' in fileOrFiles)))
    if (isCollection) {
        if (fileOrFiles.length === 0) {
            return { ok: false, error: tt('请选择一张 PNG、JPEG、GIF 或 WebP 图片', 'Choose one PNG, JPEG, GIF or WebP image') }
        }
        if (fileOrFiles.length > 1) {
            return { ok: false, error: tt('每条动态最多添加 1 张图片', 'Each moment supports at most 1 image') }
        }
        file = fileOrFiles[0]
    }
    if (!file || typeof file !== 'object') {
        return { ok: false, error: tt('请选择一张 PNG、JPEG、GIF 或 WebP 图片', 'Choose one PNG, JPEG, GIF or WebP image') }
    }
    const mime = String(file.type || '').trim().toLowerCase()
    const name = typeof file.name === 'string' ? file.name.trim() : ''
    const mimeOk = mime
        ? ALLOWED_MOMENT_IMAGE_MIME_RE.test(mime)
        : (Boolean(name) && ALLOWED_MOMENT_IMAGE_EXT_RE.test(name))
    if (!mimeOk) {
        return { ok: false, error: tt('请选择一张 PNG、JPEG、GIF 或 WebP 图片', 'Choose one PNG, JPEG, GIF or WebP image') }
    }
    const limit = Number.isFinite(maxBytes) && maxBytes > 0 ? maxBytes : MAX_MOMENT_IMAGE_BYTES
    const size = Number(file.size)
    if (Number.isFinite(size) && size <= 0) {
        return { ok: false, error: tt('图片文件为空', 'Image file is empty') }
    }
    if (Number.isFinite(size) && size > limit) {
        const mb = Math.round((limit / (1024 * 1024)) * 10) / 10
        return { ok: false, error: tt(`图片不能超过 ${mb} MB`, `Image cannot exceed ${mb} MB`) }
    }
    return { ok: true, file, name: normalizeMomentImageName(file), mime: mime || 'image/png' }
}

export function formatComposeDraftPreview({
    text = '',
    hasImage = false,
    location = '',
    prompt = '',
    tt = DEFAULT_TT,
} = {}) {
    const t = typeof tt === 'function' ? tt : DEFAULT_TT
    const cleanText = String(text || '').replace(/\s+/g, ' ').trim()
    const cleanLoc = String(location || '').replace(/\s+/g, ' ').trim()
    const fallbackPrompt = prompt || t('此刻想记点什么…', 'What’s on your mind?')
    if (!cleanText && !hasImage && !cleanLoc) {
        return { text: fallbackPrompt, hasDraft: false }
    }
    const parts = []
    if (cleanText) parts.push(cleanText.slice(0, 80))
    if (hasImage) parts.push(t('[图片]', '[Photo]'))
    if (cleanLoc) parts.push(`· ${cleanLoc.slice(0, 40)}`)
    return {
        text: `${t('[草稿] ', '[Draft] ')}${parts.join(' ')}`,
        hasDraft: true,
    }
}

export function buildMomentContextMenuSpec(ctx = {}, { tt = DEFAULT_TT } = {}) {
    const t = typeof tt === 'function' ? tt : DEFAULT_TT
    const surface = ctx?.surface || ''

    if (surface === 'avatar') {
        const items = [
            { id: 'view_timeline', label: t('查看单人时间线', 'View timeline'), icon: 'user' },
        ]
        if (!ctx.isMine && ctx.canDirect) {
            items.push({ id: 'open_direct', label: t('去发私信', 'Send message'), icon: 'chat' })
        }
        return items
    }

    if (surface === 'image') {
        return [
            { id: 'view_image', label: t('查看大图', 'View image'), icon: 'image' },
            { id: 'copy_image', label: t('复制图片', 'Copy image'), icon: 'copy' },
            { id: 'save_image', label: t('另存为', 'Save as'), icon: 'download' },
        ]
    }

    if (surface === 'comment' || surface === 'post') {
        const items = []
        const rawSelection = typeof ctx.selectedText === 'string' ? ctx.selectedText : ''
        const hasSelection = Boolean(rawSelection.trim())
        const bodyText = typeof ctx.text === 'string' ? ctx.text : ''
        if (hasSelection) {
            items.push({ id: 'copy_text', label: t('复制选中', 'Copy selection'), icon: 'copy', copyText: rawSelection })
        } else if (bodyText.trim()) {
            items.push({ id: 'copy_text', label: t('复制文字', 'Copy text'), icon: 'copy', copyText: bodyText })
        }
        items.push({ id: 'reply', label: t('回复', 'Reply'), icon: 'chat' })
        if (surface === 'post' && ctx.hasSharedPreview) {
            items.push({ id: 'preview_shared', label: t('预览共享文件', 'Preview shared file'), icon: 'file' })
        }
        if (ctx.isMine) {
            items.push('-', { id: 'delete', label: t('删除', 'Delete'), icon: 'trash', danger: true })
        }
        return items
    }

    return []
}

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
