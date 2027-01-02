import { previewQuery } from './shared_preview_logic.js'

// A message's words on one line of a list, without the marks its bubble draws from.
export const plain = text => String(text || '')
    .replace(/```[^\n]*\n?/g, '')
    .replace(/!?\[([^\]]*)\]\([^)\s]*\)/g, '$1')
    .replace(/`([^`\n]*)`/g, '$1')
    .replace(/(\*\*|~~)(?=\S)(.+?)\1/g, '$2')
    .replace(/^\s*(?:#{1,6}|>|[-*+])\s+/gm, '')
    .replace(/\s+/g, ' ').trim()

export function visibleThreads(threads, search = '') {
    const q = String(search || '').trim().toLowerCase()
    return threads.filter(t => q
        ? [t.name, t.id, t.threadId, t.peerId, t.draft, t.preview].some(s => String(s || '').toLowerCase().includes(q))
        : !t.hidden).sort((a, b) => Number(!!b.pinned) - Number(!!a.pinned)
            || (Number(b.updated_ts ?? b.time ?? 0) - Number(a.updated_ts ?? a.time ?? 0)))
}

export function unread(t) {
    const base = Number(t?.unread || 0)
    if (t?.marked_unread || t?.flagged) return Math.max(1, base)
    return base
}

export function unreadTotal(threads) {
    return threads.reduce((sum, t) => sum + (t.hidden || t.muted ? 0 : unread(t)), 0)
}

const DEFAULT_TT = (zh) => zh
const WAVE_TEXTS = new Set(['👋 向你挥了挥手', '👋 拍了拍你'])
const IMAGE_EXT_RE = /\.(png|jpe?g|gif|webp|bmp|svg|avif|heic|heif)$/i

function isStickerAttachment(att) {
    if (!att || typeof att !== 'object') return false
    const name = String(att.name || att.file_name || '')
    return name.startsWith('sticker-') && /\.webp$/i.test(name)
}

function isImageAttachmentMeta(att) {
    if (!att || typeof att !== 'object') return false
    const mime = String(att.mime || att.type || '')
    if (mime.startsWith('image/')) return true
    const name = String(att.name || att.file_name || '')
    return IMAGE_EXT_RE.test(name)
}

export function formatLastMessagePreview(lastMsg, { nameOf, isGroup = false, myId = '', tt = DEFAULT_TT } = {}) {
    if (!lastMsg || typeof lastMsg !== 'object') return ''
    const kind = String(lastMsg.kind || '').toLowerCase()
    if (lastMsg.recalled || kind === 'recalled') {
        return tt('已撤回一条消息', 'Recalled a message')
    }
    const rawText = String(lastMsg.text || '')
    const isWaveMsg = WAVE_TEXTS.has(rawText)
    const atts = Array.isArray(lastMsg.attachments) ? lastMsg.attachments
        : Array.isArray(lastMsg.files) ? lastMsg.files : []
    const plainText = plain(rawText)

    let core = ''
    if (isWaveMsg) {
        core = rawText
    } else if (kind === 'sticker' || Boolean(lastMsg.sticker_id) || (atts.length > 0 && isStickerAttachment(atts[0]))) {
        core = tt('[表情]', '[Sticker]')
    } else if (kind === 'task_ref' || Boolean(lastMsg.task_ref || lastMsg.task)) {
        core = tt('[工作区]', '[Workspace]')
    } else if (kind === 'image' || (atts.length > 0 && !plainText && isImageAttachmentMeta(atts[0]))) {
        core = tt('[图片]', '[Image]')
    } else if (kind === 'file' || (atts.length > 0 && !plainText)) {
        core = tt('[文件]', '[File]')
    } else if (plainText) {
        core = plainText.slice(0, 120)
    } else if (previewQuery('message', lastMsg)) {
        core = tt('[共享文件]', '[Shared file]')
    }

    if (!core) return ''
    if (isGroup && kind !== 'system' && !isWaveMsg && typeof nameOf === 'function') {
        const senderId = String(lastMsg.sender_id ?? lastMsg.sender ?? '')
        const isMine = lastMsg.mine === true || (Boolean(myId) && senderId === myId)
        if (!isMine && senderId) {
            const who = nameOf(senderId, lastMsg)
            if (who) return `${who}${tt('：', ': ')}${core}`
        }
    }
    return core
}

export function formatTypingVerb(phase, { elapsedMs = 0, bubble = false, tt = DEFAULT_TT } = {}) {
    if (elapsedMs >= 20000) return tt('仍在处理中…', 'Still working…')
    if (phase === 'working') return tt('正在处理…', 'Working…')
    if (phase === 'thinking') {
        if (bubble && elapsedMs < 4000) return ''
        return tt('正在思考…', 'Thinking…')
    }
    if (bubble) {
        if (elapsedMs < 4000) return ''
        return tt('正在处理…', 'Working…')
    }
    return tt('正在输入…', 'Typing…')
}

export function formatTypingLabel(actors, { isGroup = false, nameOf = (id) => id, elapsedMs = 0, phase = '', bubble = false, tt = DEFAULT_TT } = {}) {
    const list = Array.isArray(actors) ? actors.filter(Boolean) : []
    if (!list.length) return ''
    if (!isGroup) {
        return formatTypingVerb(phase, { elapsedMs, bubble, tt })
    }
    const names = list.map(id => String(nameOf(id) || id))
    const working = phase === 'working' || (elapsedMs >= 4000 && phase !== 'typing')
    if (names.length === 1) {
        return working
            ? tt(`${names[0]} 正在处理…`, `${names[0]} is working…`)
            : tt(`${names[0]} 正在输入…`, `${names[0]} is typing…`)
    }
    if (names.length === 2) {
        return working
            ? tt(`${names[0]}、${names[1]} 正在处理…`, `${names[0]} & ${names[1]} are working…`)
            : tt(`${names[0]}、${names[1]} 正在输入…`, `${names[0]} & ${names[1]} are typing…`)
    }
    return working
        ? tt(`${names[0]} 等 ${names.length} 人正在处理…`, `${names[0]} & ${names.length - 1} others are working…`)
        : tt(`${names[0]} 等 ${names.length} 人正在输入…`, `${names[0]} & ${names.length - 1} others are typing…`)
}

// Strict summary priority:
// (1) [草稿] + draft > (2) [有人@你] (unread mention) > (3) live typing/working > (4) [待批准] > (5) muted unread [N条] > (6) preview.
export function formatThreadSummary(thread, { tt = DEFAULT_TT, typingText = '', hasPendingApproval = false } = {}) {
    const t = thread || {}
    const n = unread(t)
    const draftRaw = String(t.draft || '')
    const draftClean = draftRaw.replace(/\s+/g, ' ').trim()
    const preview = String(t.preview || '')

    if (draftClean) {
        return {
            badgeText: tt('[草稿]', '[Draft]'),
            badgeHot: true,
            countPrefix: '',
            bodyText: draftClean,
        }
    }
    if ((t.mention_me || t.mentioned) && n > 0) {
        return {
            badgeText: tt('[有人@你]', '[Mentioned]'),
            badgeHot: true,
            countPrefix: '',
            bodyText: preview,
        }
    }
    const active = String(typingText || '').trim()
    if (active) {
        return {
            badgeText: '',
            badgeHot: false,
            activeText: active,
            countPrefix: '',
            bodyText: active,
        }
    }
    if (hasPendingApproval) {
        return {
            badgeText: tt('[待批准]', '[Approval]'),
            badgeHot: false,
            badgeWarn: true,
            countPrefix: '',
            bodyText: preview,
        }
    }
    if (t.muted && n > 0) {
        return {
            badgeText: '',
            badgeHot: false,
            countPrefix: tt(`[${n}条]`, `[${n}]`),
            bodyText: preview,
        }
    }
    return {
        badgeText: '',
        badgeHot: false,
        countPrefix: '',
        bodyText: preview,
    }
}

export function groupAvatarMembers(thread, myId = '') {
    const raw = Array.isArray(thread?.memberIds) && thread.memberIds.length
        ? thread.memberIds
        : Array.isArray(thread?.members)
            ? thread.members.map(m => typeof m === 'string' ? m : m?.id).filter(Boolean)
            : []
    const seen = new Set()
    const result = []
    for (const id of raw) {
        const clean = String(id || '').trim()
        if (!clean || (myId && clean === myId) || seen.has(clean)) continue
        seen.add(clean)
        result.push(clean)
        if (result.length >= 4) break
    }
    if (result.length) return result
    if (Array.isArray(thread?.messages)) {
        for (let i = thread.messages.length - 1; i >= 0; i--) {
            const m = thread.messages[i]
            const sid = String(m?.sender_id ?? m?.sender ?? '').trim()
            if (!sid || m?.mine || (myId && sid === myId) || seen.has(sid)) continue
            seen.add(sid)
            result.push(sid)
            if (result.length >= 4) break
        }
    }
    return result
}

export function canCreateGroup(app) {
    if (typeof app?.hasPermission === 'function') {
        return app.hasPermission('talk.group.create') !== false
    }
    if (Array.isArray(app?.me?.permissions)) {
        return app.me.permissions.includes('talk.group.create')
    }
    return true
}

// Strict 1.2 §2 thread-row context menu: no dead items ("独立窗口显示", "收藏").
export function buildThreadMenuSpec(thread, { tt = DEFAULT_TT } = {}) {
    const t = thread || {}
    const n = unread(t)
    return [
        { action: 'pin', label: t.pinned ? tt('取消置顶', 'Unpin') : tt('置顶', 'Pin') },
        { action: n > 0 ? 'mark_read' : 'mark_unread', label: n > 0 ? tt('标为已读', 'Mark read') : tt('标为未读', 'Mark unread') },
        { action: 'mute', label: t.muted ? tt('取消免打扰', 'Unmute notifications') : tt('消息免打扰', 'Mute notifications') },
        '-',
        { action: 'hide', label: tt('不显示', 'Hide') },
        '-',
        { action: 'delete', label: tt('删除', 'Delete'), danger: true },
    ]
}

function presenceStatusText(presence, tt) {
    if (!presence || typeof presence !== 'object') return ''
    const status = String(presence.effective_status || presence.status || '').toLowerCase()
    if (status === 'online') return tt('在线', 'Online')
    if (status === 'focus') return tt('专注中', 'Focus')
    if (status === 'resting') return tt('睡眠中', 'Asleep')
    if (status === 'away') return tt('离开', 'Away')
    if (status === 'offline') return tt('离线', 'Offline')
    return ''
}

export function projectServerThread(row, { existing, draft, nameOf, myId = '', tt = DEFAULT_TT } = {}) {
    const threadId = String(row?.thread_id || row?.id || '')
    const group = String(row?.thread_type || '') === 'group'
    const memberIds = Array.isArray(row?.members) ? row.members.map(String).filter(Boolean) : []
    const peerId = group ? null : String(
        row?.peer_id
        || row?.legacy_partner_id
        || memberIds.find(m => m !== myId)
        || ''
    )
    const legacyPartnerId = row?.legacy_partner_id ? String(row.legacy_partner_id) : null
    const legacyChatId = row?.legacy_chat_id ? String(row.legacy_chat_id) : null
    const legacyRoomId = group && threadId.startsWith('th_commons_') ? threadId.slice('th_commons_'.length) : null

    const rawTitle = String(row?.title || '').trim()
    let name = rawTitle
    if (group) {
        name = rawTitle || legacyRoomId || threadId
    } else {
        const peerName = (typeof nameOf === 'function' && peerId ? nameOf(peerId) : '') || peerId
        if (legacyChatId && legacyChatId !== 'main' && rawTitle && rawTitle !== peerId) {
            name = `${peerName} · ${rawTitle}`
        } else {
            name = peerName || rawTitle || threadId
        }
    }

    const updatedTs = Number(row?.updated_ts || row?.last_message?.created_at || row?.created_at || 0)
    const lastMessage = row?.last_message && typeof row.last_message === 'object' ? row.last_message : null
    const preview = formatLastMessagePreview(lastMessage, { nameOf, isGroup: group, myId, tt })
    const markedUnread = Boolean(row?.marked_unread)
    const mentionMe = Boolean(row?.mention_me)
    const existingById = new Map((existing?.members || []).filter(m => m?.id).map(m => [m.id, m]))
    const members = memberIds.map(id => {
        const prev = existingById.get(id)
        const resolvedName = (typeof nameOf === 'function' ? nameOf(id) : '') || prev?.name || id
        return { ...(prev || {}), id, name: resolvedName }
    })

    return {
        ...(existing || {}),
        key: threadId,
        threadId,
        id: group ? (legacyRoomId || threadId) : (legacyPartnerId || peerId || threadId),
        chat: group ? 'main' : (legacyChatId || 'main'),
        group,
        name,
        title: rawTitle,
        peerId,
        creatorId: String(row?.creator_id || ''),
        canManage: Boolean(row?.can_manage),
        legacyPartnerId,
        legacyChatId,
        legacyRoomId,
        memberIds,
        members,
        pinned: Boolean(row?.pinned),
        muted: Boolean(row?.muted),
        hidden: Boolean(row?.hidden),
        marked_unread: markedUnread,
        flagged: markedUnread,
        unread: Number(row?.unread || 0),
        mention_me: mentionMe,
        mentioned: mentionMe,
        lastReadMsgId: row?.last_read_msg_id || null,
        lastReadSeq: Number(row?.last_read_seq || 0),
        lastMessage,
        preview,
        updated_ts: updatedTs,
        time: updatedTs,
        created_at: Number(row?.created_at || 0),
        peerPresence: row?.peer_presence || null,
        status: group ? '' : (presenceStatusText(row?.peer_presence, tt) || existing?.status || ''),
        draft: draft !== undefined ? String(draft || '') : String(existing?.draft || ''),
        messages: existing?.messages || [],
        pending: existing?.pending || [],
        files: existing?.files || [],
        generation: existing?.generation || 0,
        limit: existing?.limit || 100,
    }
}

export function normalizeTalkAttachment(f) {
    if (!f || typeof f !== 'object') return null
    const id = f.id || f.attachment_id || ''
    const url = f.url || ''
    if (!id && !url) return null
    const name = String(f.name || f.filename || f.file_name || id || 'file')
    const mime = String(f.mime || f.type || '')
    const size = Number(f.size ?? f.size_bytes ?? 0)
    return {
        ...(id ? { id: String(id) } : {}),
        ...(url ? { url: String(url) } : {}),
        name,
        filename: String(f.filename || f.file_name || name),
        type: mime,
        mime,
        size: Number.isFinite(size) ? size : 0,
        size_bytes: Number.isFinite(size) ? size : 0,
        ...(f.local_path ? { local_path: String(f.local_path) } : {}),
    }
}

export function normalizeTalkReactions(raw) {
    if (Array.isArray(raw)) return raw
    if (!raw || typeof raw !== 'object') return []
    const out = []
    for (const [emoji, senders] of Object.entries(raw)) {
        if (!Array.isArray(senders)) continue
        for (const sender of senders) {
            if (sender) out.push({ reaction: emoji, sender: String(sender) })
        }
    }
    return out
}

export function groupTalkReactions(raw, myId = '') {
    const list = normalizeTalkReactions(raw)
    const groups = new Map()
    for (const r of list) {
        const token = String(r?.reaction || '').trim()
        const sender = String(r?.sender || '').trim()
        if (!token || !sender) continue
        if (!groups.has(token)) groups.set(token, new Set())
        groups.get(token).add(sender)
    }
    const selfKey = myId || 'owner'
    return Array.from(groups, ([reaction, sendersSet]) => ({
        reaction,
        count: sendersSet.size,
        mine: sendersSet.has(selfKey),
        senders: [...sendersSet],
    }))
}

export function talkMentionCandidates(members = [], myId = '', query = '', { tt = DEFAULT_TT } = {}) {
    const q = String(query || '').trim().toLowerCase()
    const out = []
    const seen = new Set()
    const pushItem = (item) => {
        const key = String(item.id || '').toLowerCase()
        if (!key || seen.has(key)) return
        seen.add(key)
        const matches = !q
            || key.includes(q)
            || String(item.name || '').toLowerCase().includes(q)
            || String(item.label || '').toLowerCase().includes(q)
        if (matches) out.push(item)
    }
    pushItem({
        id: 'all',
        name: 'all',
        label: tt('所有人', 'Everyone'),
        isAll: true,
    })
    for (const raw of members || []) {
        const id = typeof raw === 'string' ? raw : String(raw?.id || '').trim()
        if (!id || (myId && id === myId)) continue
        const name = typeof raw === 'string' ? id : String(raw?.name || id)
        pushItem({ id, name, label: name || id, isAll: false })
    }
    return out
}

const MENTION_TOKEN_RE = /(?:^|[\s(\[「（，、。！？:：])@([A-Za-z0-9_\-\u4e00-\u9fff]+)/g

export function extractMentions(text, memberIds = [], myId = '') {
    const str = String(text || '')
    if (!str) return []
    const allowed = new Set((memberIds || []).map(String).filter(id => id && id !== myId))
    const mentioned = new Set()
    let m
    MENTION_TOKEN_RE.lastIndex = 0
    while ((m = MENTION_TOKEN_RE.exec(str)) !== null) {
        const handle = m[1]
        if (!handle) continue
        if (handle.toLowerCase() === 'all' || handle === '所有人') {
            for (const id of allowed) mentioned.add(id)
        } else if (allowed.has(handle)) {
            mentioned.add(handle)
        }
    }
    return [...mentioned]
}

export function resolveUnreadDivider(messages = [], { lastReadSeq = 0, lastReadMsgId = null, startCount = 0 } = {}) {
    const count = Number(startCount || 0)
    if (count <= 0 || !Array.isArray(messages) || !messages.length) return null
    if (lastReadMsgId) {
        const idx = messages.findIndex(m => m && m.id === lastReadMsgId)
        if (idx >= 0) {
            const firstAfter = messages.slice(idx + 1).find(m => m && !m.mine)
            if (firstAfter) return firstAfter.id
        }
    }
    const seq = Number(lastReadSeq || 0)
    if (seq > 0) {
        const firstBySeq = messages.find(m => m && !m.mine && Number(m.seq || 0) > seq)
        if (firstBySeq) return firstBySeq.id
    }
    const others = messages.filter(m => m && !m.mine)
    if (!others.length) return null
    return others[Math.max(0, others.length - count)]?.id || null
}

const PAT_RE = /^(\S+)\s+patted\s+(\S+)$/i
const GROUP_CREATED_RE = /^Group created:\s*(.+)$/i

export function formatSystemMessage(m, { nameOf, isMe, tt = DEFAULT_TT } = {}) {
    const text = String(m?.text || '').trim()
    const resolveName = (id) => (typeof nameOf === 'function' ? nameOf(id) : id) || id
    const checkMe = (id) => (typeof isMe === 'function' ? Boolean(isMe(id)) : false)

    const pat = text.match(PAT_RE)
    if (pat) {
        const [, actor, target] = pat
        const actorMe = checkMe(actor)
        const targetMe = checkMe(target)
        if (actorMe && targetMe) return tt('你拍了拍自己', 'You patted yourself')
        if (actorMe) return tt(`你拍了拍 ${resolveName(target)}`, `You patted ${resolveName(target)}`)
        if (targetMe) return tt(`${resolveName(actor)} 拍了拍你`, `${resolveName(actor)} patted you`)
        return tt(`${resolveName(actor)} 拍了拍 ${resolveName(target)}`, `${resolveName(actor)} patted ${resolveName(target)}`)
    }
    const created = text.match(GROUP_CREATED_RE)
    if (created) {
        const title = created[1].trim()
        return tt(`群聊「${title}」已创建`, `Group "${title}" created`)
    }
    if (WAVE_TEXTS.has(text)) {
        const sender = String(m?.sender_id ?? m?.sender ?? '')
        if (m?.mine || checkMe(sender)) return tt('你拍了拍对方', 'You waved')
        return tt(`${resolveName(sender)} 拍了拍你`, `${resolveName(sender)} waved to you`)
    }
    return text
}

export function collectThreadImages(messages = [], ctx = {}, resolveUrl = null) {
    const out = []
    for (const m of messages || []) {
        if (!m || m.recalled || m.kind === 'recalled' || m.kind === 'sticker') continue
        const files = Array.isArray(m.files) ? m.files : Array.isArray(m.attachments) ? m.attachments : []
        for (const raw of files) {
            const f = normalizeTalkAttachment(raw)
            if (!f || isStickerAttachment(f) || !isImageAttachmentMeta(f)) continue
            const url = typeof resolveUrl === 'function'
                ? resolveUrl(f, ctx)
                : (f.url || (f.id ? `/api/app/attachments/${encodeURIComponent(f.id)}` : ''))
            if (!url) continue
            out.push({
                id: f.id || '',
                msgId: m.id,
                name: f.name,
                url,
                size: f.size,
                mime: f.mime,
            })
        }
    }
    return out
}

export function resolveTaskRefTarget(m, thread = null) {
    const ref = m?.task_ref || m?.task
    if (!ref || typeof ref !== 'object') return null
    const fallbackAgent = thread && !thread.group
        ? (thread.peerId || thread.legacyPartnerId || thread.id || '')
        : (m?.sender_id || m?.sender || '')
    const agentId = String(ref.agent_id || ref.partner_id || ref.identity || fallbackAgent || '').trim()
    if (!agentId) return null
    const workChat = String(
        ref.work_chat || ref.chat_id || ref.chat || (thread && !thread.group ? (thread.chat || 'main') : 'main')
    ).trim() || 'main'
    const label = String(ref.label || ref.title || m?.text || '').trim()
    return { agentId, workChat, label }
}

export function projectTalkMessages(items, { myId = '', tt = DEFAULT_TT } = {}) {
    const out = []
    for (const m of items || []) {
        if (!m || typeof m !== 'object') continue
        const id = String(m.msg_id || m.id || '')
        if (!id) continue
        const senderId = String(m.sender_id || m.sender || '')
        const mine = myId ? senderId === myId : senderId === 'owner'
        const recalled = Boolean(m.recalled || m.kind === 'recalled')
        const rawAtts = Array.isArray(m.attachments) ? m.attachments : Array.isArray(m.files) ? m.files : []
        const files = recalled ? [] : rawAtts.map(normalizeTalkAttachment).filter(Boolean)
        const taskRef = recalled ? undefined : (m.task_ref || m.task || undefined)
        out.push({
            id,
            message_id: id,
            seq: Number.isFinite(Number(m.msg_seq)) ? Number(m.msg_seq) : undefined,
            time: Number(m.created_at || m.ts || 0),
            mine,
            sender: senderId,
            sender_id: senderId,
            kind: recalled ? 'recalled' : String(m.kind || 'text'),
            recalled,
            legacy: Boolean(m.legacy),
            text: recalled ? tt('已撤回一条消息', 'Recalled a message') : String(m.text || ''),
            sticker_id: recalled ? null : (m.sticker_id ? String(m.sticker_id) : null),
            delivery_priority: String(m.delivery_priority || 'normal'),
            reply_to: m.reply_to_id || undefined,
            mentions: Array.isArray(m.mentions) ? m.mentions : [],
            files,
            task: taskRef,
            task_ref: taskRef,
            reactions: normalizeTalkReactions(m.reactions),
        })
    }
    return out
}

export function mentionAtEnd(value, cursor, handles) {
    const match = value.slice(0, cursor).match(/(?:^|\s)(@([^\s@]+) ?)$/u)
    return match && handles.includes(match[2]) ? cursor - match[1].length : null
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

export function isCommonsThread(thread) {
    if (!thread || !thread.group) return false
    const tid = String(thread.threadId || thread.thread_id || thread.key || '')
    return Boolean(thread.legacyRoomId || tid.startsWith('th_commons_'))
}
