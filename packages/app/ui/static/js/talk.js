// Unified Talk page (DM & Group Chat · `/api/talk/*` + `/api/app/attachments` + SSE).
import { talk as talkApi, stickers as stickersApi } from './api.js'
import { esc, tt, when } from './i18n.js'
import { icon } from './icons.js'
import { sharedCard, showSharedPreview } from './shared_preview.js'
import { previewQuery, sourceLabel } from './shared_preview_logic.js'
import { ask, confirm, dialog, closeDialog, menu, menuOpen, dialogOpen, copy, copyImage, toast, isImeComposing, dismissWithExit, cancelExit, prefersReducedMotion } from './ui.js'
import { sashHtml } from './sash.js'
import { renderAvatarHtml } from './avatars.js'
import { prefs } from './prefs.js'
import { renderMarkdown } from './markdown.js'
import { keysOf, isStarted as keysStarted } from './keys.js'
import { REACTIONS, isWave, isSticker, pickExpression, saveImageUrlAsSticker, mergedText, forwardDialog } from './talk_extras.js'
import { renderAttachments, isImageAttachment, attachmentUrl, openAttachmentPreview } from './attachments.js'
import { highlightMentionsHtml, matchMentionTrigger } from './mentions.js'
import { newTalkGroupDialog, addTalkMembersDialog } from './room_access.js'
import { historyDialog } from './talk_history.js'
import {
    plain, visibleThreads, unread, unreadTotal, mentionAtEnd, directRoute, threadKey,
    formatLastMessagePreview, formatThreadSummary, formatTypingLabel, groupAvatarMembers, canCreateGroup, buildThreadMenuSpec,
    projectServerThread, projectTalkMessages, normalizeTalkAttachment, normalizeTalkReactions,
    groupTalkReactions, talkMentionCandidates, extractMentions, resolveUnreadDivider,
    formatSystemMessage, collectThreadImages, resolveTaskRefTarget, isCommonsThread,
} from './talk_logic.js'

const btn = (command, glyph, title, keys = '') => `<button type="button" class="tk-icon" data-tk="${command}" data-tip="${esc(title)}"${keys ? ` data-keys="${esc(keys)}"` : ''} aria-label="${esc(title)}">${icon(glyph, 16)}</button>`
const report = r => toast(r?.error || r?.data?.error || tt('请求失败', 'Request failed'), { error: true, fix: r?.fix })
const tile = (row, size) => `<span class="tk-face" style="width:${size}px;height:${size}px">${renderAvatarHtml(row, { size })}</span>`
const label = row => row.name || row.id
const last = a => a[a.length - 1]
const nearEnd = feed => feed.scrollHeight - feed.scrollTop - feed.clientHeight <= 48

function downloadUrl(url, filename = 'file') {
    if (!url || typeof document === 'undefined') return
    const a = document.createElement('a')
    a.href = url
    a.download = filename
    a.rel = 'noopener noreferrer'
    a.style.display = 'none'
    document.body.appendChild(a)
    a.click()
    a.remove()
}

function stickerUrlOf(m, t) {
    if (!m || m.recalled || m.kind === 'recalled') return ''
    if (m.kind === 'sticker' && m.sticker_id) {
        return stickersApi.mediaUrl(m.sticker_id)
    }
    if (isSticker(m.files?.[0]) && m.files.length === 1 && !m.text) {
        return attachmentUrl(m.files[0], { identity: t?.id, chat: t?.chat })
    }
    return ''
}

// Keep untouched rows mounted through refresh, including focus, selection and media.
function reconcile(parent, rows, html, { animateNew = false } = {}) {
    const old = new Map(Array.from(parent.children, el => [el.dataset.tkKey, el]))
    const hadChildren = old.size > 0
    let here = parent.firstElementChild
    for (const row of rows) {
        const key = row.key
        let el = old.get(key)
        const isNew = !el
        const markup = html(row)
        if (!el || el._tkMarkup !== markup) {
            const template = document.createElement('template')
            template.innerHTML = markup
            const next = template.content.firstElementChild
            next.dataset.tkKey = key
            next._tkMarkup = markup
            if (isNew && animateNew && hadChildren && next.classList) {
                next.classList.add('tk-enter')
            }
            if (el) {
                const oldPic = el.querySelector?.('.tk-pic')
                const newPic = next.querySelector?.('.tk-pic')
                if (oldPic && newPic && oldPic.innerHTML === newPic.innerHTML) {
                    newPic.replaceWith(oldPic)
                }
                if (here === el) here = next
                el.replaceWith(next)
            }
            el = next
        }
        old.delete(key)
        if (el !== here) parent.insertBefore(el, here)
        here = el.nextElementSibling
    }
    old.forEach(el => el.remove())
}

export function mountTalk(app, host, { openWork, openProfile, onUnread }) {
    const find = s => host.querySelector(s)
    const threads = new Map()
    const recalledDrafts = new Map()
    const typingTimers = new Map()
    const myId = () => app.me?.participant_id || ''
    const owner = () => app.me?.display_name || app.ownerProfile?.owner_name || tt('主人', 'Owner')
    const ownerAvatarUrl = () => {
        const raw = String(app.me?.avatar?.url || '').trim()
        return raw && (raw.startsWith('/') || raw.startsWith('http://') || raw.startsWith('https://') || raw.startsWith('data:image/')) ? raw : ''
    }
    const ownerAvatarHtml = (cls = 'tk-owner', label = owner()) => {
        const url = ownerAvatarUrl()
        if (url) return `<span class="${cls}"><img src="${esc(url)}" alt="${esc(label)}"></span>`
        return `<span class="${cls}">${esc([...(label || owner())][0])}</span>`
    }
    const isMe = id => Boolean(id) && (myId() ? id === myId() : id === 'owner')
    const activeAgents = () => (app.identities || []).filter(i => i.id && !i.moved)
    const byId = id => activeAgents().find(i => i.id === id)
    const displayNameOf = (id, m) => (m?.mine || isMe(id)) ? owner() : m?.name || byId(id)?.name || id
    const nameOf = m => displayNameOf(m?.sender_id ?? m?.sender, m)
    const visible = () => host.getClientRects().length && !document.hidden
    let picked = null, sleeping = new Set()
    let pausedPeers = new Set(), approvalCounts = new Map(), busyChatsByPeer = new Map()
    let typingPhaseTicker = null
    let current, refreshing, poll = 0, previousUnread, mention, ctrlSend = prefs.get('talk.ctrl', false)

    const peerIdOf = t => (t && !t.group ? (t.peerId || t.id || '') : '')
    const talkChatKeyOf = t => {
        const tid = String(t?.threadId || '')
        return tid ? `talk_${tid}` : ''
    }
    const isPeerPaused = t => {
        const pid = peerIdOf(t)
        return Boolean(pid && pausedPeers.has(pid))
    }
    const peerHasApproval = t => {
        const pid = peerIdOf(t)
        return Boolean(pid && (approvalCounts.get(pid) || 0) > 0)
    }
    const isPeerBusyInThisThread = t => {
        const pid = peerIdOf(t)
        const cid = talkChatKeyOf(t)
        if (!pid || !cid) return false
        return Boolean(busyChatsByPeer.get(pid)?.has(cid))
    }
    const isPeerBusyElsewhere = t => {
        const pid = peerIdOf(t)
        if (!pid) return false
        const set = busyChatsByPeer.get(pid)
        if (!set || !set.size) return false
        const cid = talkChatKeyOf(t)
        for (const c of set) if (c !== cid) return true
        return false
    }
    const activeTypingEntries = t => {
        if (!t) return []
        const now = Date.now()
        const out = []
        const seen = new Set()
        if (t.typingActors instanceof Map) {
            for (const [actorId, info] of t.typingActors.entries()) {
                if (!info || (info.expiresAt && info.expiresAt <= now)) {
                    t.typingActors.delete(actorId)
                    continue
                }
                seen.add(actorId)
                out.push({ actorId, since: info.since || now, phase: info.phase || '' })
            }
        }
        // Pulse fallback: if SSE missed talk.typing, keep indicator honest while talk_<tid> is busy.
        if (!t.group && !out.length && isPeerBusyInThisThread(t)) {
            const pid = peerIdOf(t)
            if (pid && !seen.has(pid)) {
                if (!t._busySince) t._busySince = now
                out.push({ actorId: pid, since: t._busySince, phase: 'working' })
            }
        } else if (!isPeerBusyInThisThread(t)) {
            t._busySince = 0
        }
        return out
    }
    const threadTypingSummary = (t, { bubble = false } = {}) => {
        const entries = activeTypingEntries(t)
        if (!entries.length) return { active: false, actors: [], text: '', kind: '', elapsedMs: 0, phase: '' }
        const now = Date.now()
        const earliest = entries.reduce((min, item) => Math.min(min, item.since || now), now)
        const elapsedMs = Math.max(0, now - earliest)
        const phases = entries.map(e => e.phase).filter(Boolean)
        const phase = phases.includes('working') ? 'working' : phases.includes('thinking') ? 'thinking' : (phases[0] || '')
        const actors = entries.map(e => e.actorId)
        const text = formatTypingLabel(actors, {
            isGroup: Boolean(t.group),
            nameOf: displayNameOf,
            elapsedMs,
            phase,
            bubble,
            tt,
        })
        const kind = (phase === 'working' || elapsedMs >= 4000) ? 'working' : 'typing'
        return { active: true, actors, text, kind, elapsedMs, phase }
    }
    const syncTypingTicker = () => {
        let anyActive = false
        for (const t of threads.values()) {
            if (activeTypingEntries(t).length) { anyActive = true; break }
        }
        if (anyActive && !typingPhaseTicker) {
            typingPhaseTicker = setInterval(() => {
                let stillActive = false
                for (const t of threads.values()) {
                    if (activeTypingEntries(t).length) {
                        stillActive = true
                        updateThreadRow(t)
                    }
                }
                if (current) {
                    renderHeader(current)
                    renderTypingBubble(current)
                    updateEnd()
                }
                if (!stillActive) {
                    clearInterval(typingPhaseTicker)
                    typingPhaseTicker = null
                }
            }, 1000)
        } else if (!anyActive && typingPhaseTicker) {
            clearInterval(typingPhaseTicker)
            typingPhaseTicker = null
        }
    }

    const snippet = (m, t = current) => {
        if (!m) return ''
        if (m.recalled || m.kind === 'recalled') return tt('已撤回一条消息', 'Recalled a message')
        if (m.kind === 'system' || isWave(m)) return formatSystemMessage(m, { nameOf: displayNameOf, isMe, tt })
        if (m.task || m.task_ref || m.kind === 'task_ref') {
            const target = resolveTaskRefTarget(m, t)
            return target?.label ? `${tt('[工作区]', '[Workspace]')} ${target.label}` : tt('[工作区]', '[Workspace]')
        }
        if (stickerUrlOf(m, t)) return tt('[表情]', '[Sticker]')
        if (m.files?.length) {
            return (isImageAttachment(m.files[0]) ? tt('[图片]', '[Image]') : tt('[文件]', '[File]')) + ' ' + m.files[0].name
        }
        return (plain(m.text) || (previewQuery('message', m) ? sourceLabel(m.source_ref) || tt('[共享文件]', '[Shared file]') : '')).slice(0, 120)
    }

    const isPeerSleeping = t => {
        if (!t || t.group) return false
        const st = String(t.peerPresence?.effective_status || t.peerPresence?.status || '').toLowerCase()
        return st === 'resting' || sleeping.has(t.peerId || t.id)
    }

    const draftStorageKey = t => t.threadId ? 'talk.draft.' + t.threadId : 'talk.draft.' + t.key
    const loadDraft = (threadId, fallbackKey = '') => {
        const saved = (threadId && prefs.get('talk.draft.' + threadId))
            || (fallbackKey && prefs.get('talk.draft.' + fallbackKey))
        if (saved && typeof saved === 'object') {
            return { draft: String(saved.draft || ''), reference: saved.reference || null }
        }
        const legacy = fallbackKey && prefs.get('talk.' + fallbackKey)
        if (legacy && typeof legacy === 'object' && legacy.draft) {
            return { draft: String(legacy.draft || ''), reference: legacy.reference || null }
        }
        return { draft: '', reference: null }
    }
    const saveDraft = t => {
        if (!t) return
        const draft = t.draft || ''
        const reference = !t.group && draft ? (t.reference || null) : null
        prefs.set(draftStorageKey(t), { draft, reference })
    }
    let draftSaveTimer = null
    let draftSaveThread = null
    const flushDraftSave = (target = draftSaveThread) => {
        if (draftSaveTimer) {
            clearTimeout(draftSaveTimer)
            draftSaveTimer = null
        }
        const t = target || draftSaveThread
        draftSaveThread = null
        if (t) saveDraft(t)
    }
    const scheduleDraftSave = (t) => {
        if (!t) return
        if (draftSaveThread && draftSaveThread !== t) flushDraftSave(draftSaveThread)
        draftSaveThread = t
        if (draftSaveTimer) clearTimeout(draftSaveTimer)
        draftSaveTimer = setTimeout(() => {
            draftSaveTimer = null
            const target = draftSaveThread
            draftSaveThread = null
            if (!target) return
            saveDraft(target)
            updateThreadRow(target)
        }, 250)
    }
    const onBeforeUnload = () => flushDraftSave(current || draftSaveThread)
    if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
        window.addEventListener('beforeunload', onBeforeUnload)
    }

    const ensure = (id, group, name, chat = 'main') => {
        const key = threadKey(id, group, chat)
        if (!threads.has(key)) {
            const saved = loadDraft(null, key)
            threads.set(key, {
                id, key, threadId: null, group, name, title: group ? name : '',
                peerId: group ? null : id,
                canManage: false,
                legacyPartnerId: group ? null : id,
                legacyChatId: group ? null : chat,
                legacyRoomId: group ? id : null,
                chat, messages: [], pending: [], members: [], memberIds: [], files: [],
                draft: saved.draft, reference: saved.reference,
                pinned: false, muted: false, hidden: false, marked_unread: false, flagged: false,
                mention_me: false, mentioned: false,
                time: 0, updated_ts: 0, preview: '', unread: 0, awayUnread: 0, generation: 0, limit: 100,
                oldestCursor: null, more: false,
            })
        }
        const t = threads.get(key)
        t.name = name
        return t
    }

    function findThreadByPeer(peerId, chat = 'main') {
        for (const t of threads.values()) {
            if (!t.group && (t.peerId === peerId || t.legacyPartnerId === peerId || t.id === peerId) && (t.chat || 'main') === chat) {
                return t
            }
        }
        return null
    }

    function applyServerThread(t, row) {
        const fallbackKey = row.thread_type === 'group'
            ? (t.legacyRoomId ? threadKey(t.legacyRoomId, true) : '')
            : threadKey(row.legacy_partner_id || row.peer_id || t.id, false, row.legacy_chat_id || 'main')
        const saved = loadDraft(row.thread_id || row.id, fallbackKey)
        const draft = t.draft !== undefined ? t.draft : saved.draft
        const projected = projectServerThread(row, {
            existing: t,
            draft,
            nameOf: displayNameOf,
            myId: myId(),
            tt,
        })
        Object.assign(t, projected)
        if (!t.reference && saved.reference) t.reference = saved.reference
        return t
    }

    function upsertServerThread(row) {
        const tid = String(row?.thread_id || row?.id || '')
        if (!tid) return null
        let existing = threads.get(tid)
        if (!existing && row.thread_type !== 'group') {
            const peerId = row.legacy_partner_id || row.peer_id
            const chatId = row.legacy_chat_id || 'main'
            const placeholder = peerId && threads.get(threadKey(peerId, false, chatId))
            if (placeholder && !placeholder.threadId) {
                threads.delete(placeholder.key)
                existing = placeholder
            }
        }
        const fallbackKey = row.thread_type === 'group'
            ? (tid.startsWith('th_commons_') ? threadKey(tid.slice('th_commons_'.length), true) : '')
            : threadKey(row.legacy_partner_id || row.peer_id || '', false, row.legacy_chat_id || 'main')
        const saved = loadDraft(tid, fallbackKey)
        const draft = existing ? existing.draft : saved.draft
        const projected = projectServerThread(row, {
            existing,
            draft,
            nameOf: displayNameOf,
            myId: myId(),
            tt,
        })
        if (existing) {
            const prevKey = existing.key
            Object.assign(existing, projected)
            if (!existing.reference && saved.reference) existing.reference = saved.reference
            threads.set(existing.key, existing)
            if (current === existing && prevKey !== existing.key) {
                prefs.set('talk.current', existing.key)
            }
            return existing
        }
        if (!projected.reference && saved.reference) projected.reference = saved.reference
        threads.set(projected.key, projected)
        return projected
    }

    async function ensureServerThread(t) {
        if (!t) return null
        if (t.threadId) return t.threadId
        if (t.group || !(t.peerId || t.id)) return null
        const res = await talkApi.dm(t.peerId || t.id)
        if (!res.ok || !res.data?.thread) {
            report(res)
            return null
        }
        const prevKey = t.key
        const promoted = upsertServerThread(res.data.thread)
        if (promoted && promoted !== t) {
            threads.delete(prevKey)
            if (current === t) current = promoted
        }
        return (promoted || t).threadId || null
    }

    host.innerHTML = `
        <aside class="msg-side">
          <div class="tk-search"><label>${icon('search', 14)}<input class="msg-search-input" type="search" aria-label="${tt('搜索会话', 'Search chats')}" placeholder="${tt('搜索', 'Search')}"><button type="button" class="tk-search-clear" data-tk="search-clear" aria-label="${tt('清空搜索', 'Clear search')}" data-tip="${tt('清空搜索', 'Clear search')}" hidden>${icon('close', 12)}</button></label>
          ${btn('create', 'plus', tt('新建', 'New'))}</div>
          <div class="tk-list"></div>
        </aside>
        ${sashHtml('side')}
        <main class="us-stage-card msg-main-wrap">
          <div class="tk-empty-zero" hidden>
            <strong>${tt('还没有伙伴', 'No partners yet')}</strong>
            <button type="button" class="btn" data-tk="new-partner">${icon('plus', 14)}<span>${tt('新建伙伴', 'New partner')}</span></button>
          </div>
          <div class="tk-column">
            <header class="tk-head"><button class="msg-head-toggle" type="button" data-act="side-toggle" aria-label="${tt('展开侧栏', 'Show sidebar')}" data-tip="${tt('展开侧栏', 'Show sidebar')}">${icon('sidebar', 16)}</button><div class="tk-head-id"><span class="tk-head-pic"></span><div class="tk-head-meta"><strong></strong><small></small></div></div>${btn('detail', 'more', tt('详情', 'Details'))}</header>
            <div class="tk-flow"><div class="tk-feed" tabindex="0" role="log"><button class="tk-older" hidden data-tk="older">${tt('更早消息', 'Older messages')}</button><div class="tk-rows"></div><div class="tk-typing-slot" role="status" aria-live="polite" aria-atomic="true"></div></div>
              <button data-tk="first" class="tk-first" hidden></button><button data-tk="end" class="tk-end" hidden></button>
            </div>
            <div class="tk-status-bar" hidden></div>
            <div class="tk-sleep-bar" hidden>
              <span>${esc(tt('对方正在休息 · 默认静默送达', 'Partner is resting · Silent delivery by default'))}</span>
              <button type="button" data-tk="wake">${esc(tt('拍醒', 'Wake'))}</button>
            </div>
            <div class="tk-model-bar" hidden>
              <span>${esc(tt('暂未配置模型，伙伴暂时无法回复', 'No model configured — partners cannot reply yet'))}</span>
              <button type="button" data-tk="setup-model">${esc(tt('去配置', 'Set up'))}</button>
            </div>
            <div class="tk-compose">
              <div class="tk-grip" role="separator" tabindex="0" aria-orientation="horizontal" aria-label="${tt('调整输入区', 'Resize composer')}"></div>
              <div class="tk-tools">
                ${btn('emoji', 'smile', tt('表情', 'Emoji'))}
                ${btn('capture', 'cut', tt('截图', 'Screenshot'), keysOf('capture'))}
                ${btn('file', 'attach', tt('添加附件', 'Attach file'))}
                <input type="file" multiple hidden>
                ${btn('key', 'keyboard', tt('发送快捷键', 'Send shortcut'))}
              </div>
              <div class="tk-strip"></div>
              <textarea class="msg-textarea" aria-label="${tt('输入消息', 'Message')}"></textarea>
              <div class="tk-compose-foot">
                <span class="tk-send-hint"></span>
                <button class="tk-send" data-tk="send">${tt('发送', 'Send')}</button>
              </div>
              <div class="tk-mentions" hidden></div>
            </div>
            <div class="tk-picking" hidden></div>
          </div>
          <div class="tk-drop-overlay" hidden><span>${icon('plus', 15)}${esc(tt('松手添加附件', 'Drop to attach'))}</span></div>
          <aside class="tk-drawer" role="dialog" aria-label="${tt('详情', 'Details')}" tabindex="-1" hidden></aside>
        </main>`

    const stageWrap = find('.msg-main-wrap')
    const input = find('.msg-textarea'), search = find('.msg-search-input'), list = find('.tk-list')
    const searchClear = find('.tk-search-clear')
    const feed = find('.tk-feed'), rows = find('.tk-rows'), typingSlot = find('.tk-typing-slot'), drawer = find('.tk-drawer')
    const mentions = find('.tk-mentions'), files = find('[type=file]'), compose = find('.tk-compose')
    const statusBar = find('.tk-status-bar'), sleepBar = find('.tk-sleep-bar'), modelBar = find('.tk-model-bar'), dropOverlay = find('.tk-drop-overlay')
    const first = find('.tk-first'), end = find('.tk-end'), strip = find('.tk-strip'), detail = find('[data-tk=detail]')
    const sendBtn = find('.tk-send'), sendHint = find('.tk-send-hint')
    const createBtn = find('[data-tk=create]')

    const canCreatePartner = () => !app.me || (typeof app.hasPermission === 'function'
        ? app.hasPermission('partner.create')
        : Array.isArray(app.me?.permissions) ? app.me.permissions.includes('partner.create') : true)

    const updateCreateButton = () => {
        const allowed = canCreatePartner() || canCreateGroup(app)
        if (createBtn) {
            createBtn.hidden = !allowed
            createBtn.disabled = !allowed
        }
    }
    updateCreateButton()
    drawList()

    host.addEventListener('error', e => {
        if (e.target.matches?.('.tk-face img')) e.target.parentElement.innerHTML = icon('user', 16)
    }, true)

    function openThreadImage(btnEl) {
        const t = current
        if (!t || !btnEl) return
        const msgId = btnEl.closest('[data-message]')?.dataset.message || ''
        const clickedSrc = btnEl.querySelector('img')?.getAttribute('src') || ''
        const allImages = collectThreadImages(t.messages, { identity: t.id, chat: t.chat }, attachmentUrl)
        if (!allImages.length) {
            const grp = btnEl.closest('[data-lightbox-group]')
            if (grp) {
                try {
                    const fallback = JSON.parse(grp.dataset.lightboxGroup || '[]')
                    openAttachmentPreview(fallback, Number(btnEl.dataset.idx || 0))
                } catch { /* ignore */ }
            }
            return
        }
        let idx = allImages.findIndex(im => im.msgId === msgId && im.url === clickedSrc)
        if (idx < 0 && clickedSrc) idx = allImages.findIndex(im => im.url === clickedSrc)
        if (idx < 0 && msgId) idx = allImages.findIndex(im => im.msgId === msgId)
        openAttachmentPreview(allImages, idx >= 0 ? idx : 0)
    }
    if (stageWrap) stageWrap._tkOpenImage = openThreadImage

    function thumb(t) {
        if (!t.group) return tile(byId(t.peerId || t.id) || t, 38)
        const people = groupAvatarMembers(t, myId())
        return `<span class="tk-grid">${people.length ? people.map(id => tile(byId(id) || { id }, people.length === 1 ? 26 : 18)).join('') : icon('chat', 19)}</span>`
    }

    function threadRow(t) {
        const n = unread(t)
        const typing = threadTypingSummary(t)
        const hasApproval = peerHasApproval(t)
        const summary = formatThreadSummary(t, {
            tt,
            typingText: typing.active ? typing.text : '',
            hasPendingApproval: hasApproval,
        })
        const stKind = !t.group ? headerPresenceState(t) : ''
        const avatarDot = !t.group && stKind
            ? `<span class="tk-avatar-dot" data-status="${esc(stKind)}" aria-hidden="true"></span>`
            : ''
        const prefix = summary.badgeText
            ? `<em${summary.badgeWarn ? ' class="tk-badge-warn"' : ''}>${esc(summary.badgeText)} </em>`
            : (summary.countPrefix ? `${esc(summary.countPrefix)} ` : '')
        const smallHtml = summary.activeText
            ? `<small class="is-active"><span class="tk-typing-dots" aria-hidden="true"><i></i><i></i><i></i></span><span>${esc(summary.activeText)}</span></small>`
            : `<small>${prefix}${esc(summary.bodyText)}</small>`
        return `<button type="button" class="tk-thread${t.pinned ? ' tk-pin' : ''}" aria-current="${current === t}">
            <span class="tk-pic">${thumb(t)}${avatarDot}${n && t.muted ? '<i></i>' : ''}</span>
            <span class="tk-summary">
              <span><b>${esc(t.name)}</b><time>${esc(when(t.updated_ts ?? t.time, { age: true, brief: true }))}</time></span>
              <span>${smallHtml}
              ${t.muted ? `<span class="tk-muted" role="img" aria-label="${tt('已静音', 'Muted')}">${icon('mute', 13)}</span>` : n ? `<em class="tk-count">${n > 99 ? '99+' : n}</em>` : ''}</span>
            </span></button>`
    }

    function updateThreadRow(t) {
        if (!t || !list) return
        const el = [...list.children].find(node => node.dataset?.tkKey === t.key)
        if (!el) return
        const markup = threadRow(t)
        if (el._tkMarkup === markup) return
        const template = document.createElement('template')
        template.innerHTML = markup
        const next = template.content.firstElementChild
        next.dataset.tkKey = t.key
        next._tkMarkup = markup
        el.replaceWith(next)
    }

    function syncSearchClear() {
        if (searchClear) searchClear.hidden = !search.value
    }

    function drawList() {
        syncSearchClear()
        const all = [...threads.values()], sorted = visibleThreads(all, search.value)
        reconcile(list, sorted, threadRow)
        const zeroPartners = activeAgents().length === 0 && all.length === 0
        list.dataset.empty = zeroPartners ? tt('还没有伙伴', 'No partners yet') : tt('没有会话', 'No conversations')
        const zeroBox = find('.tk-empty-zero')
        if (zeroBox) zeroBox.hidden = !zeroPartners
        if (zeroPartners || !current) find('.tk-column').hidden = true
        const total = unreadTotal(all)
        if (total !== previousUnread) { previousUnread = total; onUnread(total) }
    }

    const named = text => text.replace(/@([\w-]+)/g, (all, id) => {
        if (id.toLowerCase() === 'all') return '@' + tt('所有人', 'Everyone')
        return isMe(id) ? '@' + owner() : byId(id)?.name ? '@' + byId(id).name : all
    })

    function body(m) {
        if (!m.text) return ''
        const text = current.group ? named(m.text) : m.text
        const html = m.mine ? esc(text) : renderMarkdown(text)
        return `<div class="tk-bubble${m.mine ? '' : ' md'}">${current.group ? highlightMentionsHtml(html) : html}</div>`
    }

    function messageHtml({ message: m, date, divider, joined, groupPos, picking, checked }) {
        const t = current
        const head = (date ? `<time>${esc(date)}</time>` : '') + (divider ? `<div class="tk-divider">${tt('以下为新消息', 'New messages')}</div>` : '')
        const at = `data-message="${esc(m.id)}" data-time="${esc(m.time ?? '')}"`

        if (m.recalled || m.kind === 'recalled') {
            const canReedit = m.mine && recalledDrafts.has(m.id)
            const msgText = m.mine
                ? tt('你撤回了一条消息', 'You recalled a message')
                : tt(`${nameOf(m)} 撤回了一条消息`, `${nameOf(m)} recalled a message`)
            return `<div class="tk-entry tk-notice" ${at}>${head}<p>${esc(msgText)}${canReedit ? `<button type="button" data-tk="reedit" data-msg-id="${esc(m.id)}">${tt('重新编辑', 'Edit again')}</button>` : ''}</p></div>`
        }

        if (m.kind === 'system' || isWave(m)) {
            const sysText = formatSystemMessage(m, { nameOf: displayNameOf, isMe, tt })
            return `<div class="tk-entry tk-notice" ${at}>${head}<p>${esc(sysText)}</p></div>`
        }

        const who = nameOf(m)
        const av = joined ? '' : m.mine ? ownerAvatarHtml('tk-owner') : tile(byId(m.sender) || { id: m.sender, name: m.name }, 34)
        const stickerSrc = stickerUrlOf(m, t)
        const { imagesHtml, filesHtml } = stickerSrc
            ? { imagesHtml: `<img class="tk-sticker" src="${esc(stickerSrc)}" alt="${esc(tt('表情', 'Sticker'))}" data-tk-sticker="${esc(stickerSrc)}">`, filesHtml: '' }
            : renderAttachments(m.files, 'message', { identity: t.id, chat: t.chat })
        const reply = m.reply_preview || (m.reply_to && t.messages.find(r => r.id === m.reply_to))
        const quote = m.reply_to
            ? (reply
                ? `<button type="button" data-tk="quote" data-ref="${esc(m.reply_to)}" class="tk-quote">${esc(nameOf(reply))} · ${esc((reply.text || reply.excerpt || snippet(reply, t)).slice(0, 96))}</button>`
                : `<button type="button" data-tk="quote" data-ref="${esc(m.reply_to)}" class="tk-quote">${esc(tt('引用消息', 'Quoted message'))}</button>`)
            : ''
        const senderName = id => isMe(id) ? owner() : byId(id)?.name || id
        const reactions = groupTalkReactions(m.reactions, myId()).map(g =>
            `<button type="button" class="tk-reaction${g.mine ? ' mine' : ''}" aria-pressed="${g.mine}" data-tip="${esc(g.senders.map(senderName).join('、'))}" data-reaction="${esc(g.reaction)}">${esc(g.reaction)}${g.count > 1 ? ` ${g.count}` : ''}</button>`
        ).join('')
        const stamp = m.time ? new Date(m.time * 1000).toLocaleString() : ''
        const moment = m.source_moment_id ? `<small class="tk-quote" data-source-moment="${esc(m.source_moment_id)}">${tt('来自动态', 'From Moments')}${m.moment_excerpt ? ` · ${esc(m.moment_excerpt)}` : ''}</small>` : ''
        const taskTarget = resolveTaskRefTarget(m, t)
        const taskBtn = taskTarget
            ? `<button type="button" class="tk-task" data-tk="task">${icon('folder', 15)}${esc(taskTarget.label || tt('工作区', 'Workspace'))}${icon('right', 12)}</button>`
            : ''
        const showBody = !stickerSrc && (m.kind !== 'task_ref' || (m.text && m.text.trim() !== taskTarget?.label))
        const groupCls = groupPos && groupPos !== 'single' ? ` tk-grp-${groupPos}` : ''
        const quickPill = !picking && !m.pending
            ? `<div class="tk-qbar" role="toolbar" aria-label="${esc(tt('快捷操作', 'Quick actions'))}">`
                + `<button type="button" data-tk="qreact" data-tip="${esc(tt('赞一个', 'Like'))}" aria-label="${esc(tt('赞一个', 'Like'))}">👍</button>`
                + `<button type="button" data-tk="qreply" data-tip="${esc(tt('引用回复', 'Reply'))}" aria-label="${esc(tt('引用回复', 'Reply'))}">${icon('reply', 14)}</button>`
                + `<button type="button" data-tk="qcopy" data-tip="${esc(tt('复制', 'Copy'))}" aria-label="${esc(tt('复制', 'Copy'))}">${icon('copy', 14)}</button>`
                + `<button type="button" data-tk="qmore" data-tip="${esc(tt('更多', 'More'))}" aria-label="${esc(tt('更多', 'More'))}">${icon('more', 14)}</button>`
                + `</div>`
            : ''

        return `<div class="tk-entry${joined ? ' tk-joined' : ''}${groupCls}${picking ? ' tk-pickable' : ''}" ${at}${picking ? ` role="checkbox" tabindex="0" aria-checked="${checked}"` : ''}>
            ${head}
            <div class="tk-turn${m.mine ? ' tk-mine' : ''}">
              ${picking ? `<span class="tk-check">${checked ? icon('check', 12) : ''}</span>` : ''}
              <span class="tk-author" data-sender="${esc(m.sender)}" data-tip="${esc(stamp ? who + ' · ' + stamp : who)}">${av}</span>
              <div class="tk-content">${t.group && !m.mine && !joined ? `<small>${esc(who)}</small>` : ''}
                ${moment}${quote}${showBody ? body(m) : ''}
                ${imagesHtml}${filesHtml}
                ${sharedCard('message', m)}
                ${taskBtn}
                ${reactions ? `<div class="tk-reactions">${reactions}</div>` : ''}
                ${quickPill}
              </div>
              ${m.failed ? btn('retry', 'retry', tt('重试', 'Retry')) : m.client && m.pending ? icon('clock', 13) : ''}
            </div></div>`
    }

    function headerPresenceState(t) {
        if (!t || t.error) return ''
        const typing = threadTypingSummary(t)
        if (typing.active) return typing.kind
        if (t.group) return ''
        if (peerHasApproval(t)) return 'waiting_approval'
        if (isPeerPaused(t)) return 'paused'
        if (isPeerSleeping(t)) return 'resting'
        if (t.busy || isPeerBusyElsewhere(t)) return 'focus'
        const raw = String(t.peerPresence?.effective_status || t.peerPresence?.status || '').toLowerCase()
        if (['online', 'focus', 'resting', 'away', 'offline'].includes(raw)) return raw
        if (t.status === tt('在线', 'Online') || t.status === '在线' || t.status === 'Online') return 'online'
        if (t.status === tt('专注中', 'Focus') || t.status === '专注中' || t.status === 'Focus') return 'focus'
        if (t.status === tt('睡眠中', 'Asleep') || t.status === '睡眠中' || t.status === 'Asleep') return 'resting'
        if (t.status === tt('离开', 'Away') || t.status === '离开' || t.status === 'Away') return 'away'
        if (t.status === tt('离线', 'Offline') || t.status === '离线' || t.status === 'Offline') return 'offline'
        return ''
    }

    function headerStatus(t) {
        if (t.error) return tt('加载失败 · 点击重试', 'Unable to load · Retry')
        const typing = threadTypingSummary(t)
        if (typing.active) return typing.text
        if (t.group) return t.members.length ? tt(`${t.members.length} 人`, `${t.members.length} members`) : ''
        if (peerHasApproval(t)) return tt('等待你的批准', 'Needs approval')
        if (isPeerPaused(t)) return tt('已暂停', 'Paused')
        if (isPeerSleeping(t)) return tt('睡眠中', 'Asleep')
        if (isPeerBusyElsewhere(t)) return tt('忙碌中', 'Busy')
        if (t.busy) return tt('专注中', 'Focus')
        return t.status || ''
    }

    function renderHeader(t) {
        if (!t) return
        const headPic = find('.tk-head-pic')
        const headName = find('.tk-head strong')
        const headSmall = find('.tk-head small')
        headName.textContent = t.name
        const stText = headerStatus(t)
        const stKind = headerPresenceState(t)
        if (headPic) {
            const picHtml = t.group
                ? thumb(t)
                : `${tile(byId(t.peerId || t.id) || t, 28)}${stKind ? `<span class="tk-avatar-dot" data-status="${esc(stKind)}" aria-hidden="true"></span>` : ''}`
            if (headPic._tkPic !== picHtml) {
                headPic.innerHTML = picHtml
                headPic._tkPic = picHtml
            }
        }
        if (stKind) headSmall.dataset.status = stKind
        else delete headSmall.dataset.status
        const nextSmall = (stKind === 'typing' || stKind === 'working')
            ? `<span class="tk-typing-dots" aria-hidden="true"><i></i><i></i><i></i></span><span>${esc(stText)}</span>`
            : stKind
                ? `<i class="tk-pdot" aria-hidden="true"></i><span>${esc(stText)}</span>`
                : esc(stText)
        if (headSmall._tkSmall !== nextSmall) {
            headSmall.innerHTML = nextSmall
            headSmall._tkSmall = nextSmall
        }
    }

    function renderTypingBubble(t) {
        if (!typingSlot) return
        if (!t || peerHasApproval(t) || isPeerPaused(t)) {
            if (typingSlot._tkHtml) { typingSlot.innerHTML = ''; typingSlot._tkHtml = '' }
            return
        }
        const typing = threadTypingSummary(t, { bubble: true })
        if (!typing.active) {
            if (typingSlot._tkHtml) { typingSlot.innerHTML = ''; typingSlot._tkHtml = '' }
            return
        }
        const wasNear = nearEnd(feed)
        const lastMsg = last(t.messages)
        const joined = Boolean(!t.group && lastMsg && !lastMsg.mine && lastMsg.sender === typing.actors[0])
        const avHtml = t.group
            ? (typing.actors.length === 1
                ? tile(byId(typing.actors[0]) || { id: typing.actors[0] }, 34)
                : `<span class="tk-typing-stack">${typing.actors.slice(0, 3).map(id => tile(byId(id) || { id }, 24)).join('')}</span>`)
            : (joined ? '' : tile(byId(typing.actors[0]) || t, 34))
        const groupLabel = t.group ? `<small>${esc(typing.text)}</small>` : ''
        const phaseText = !t.group && typing.text
            ? `<span class="tk-typing-phase">${esc(typing.text)}</span>`
            : ''
        const html = `<div class="tk-typing-row${joined ? ' tk-joined' : ''}"><div class="tk-turn">`
            + `<div class="tk-author">${avHtml}</div>`
            + `<div class="tk-content">${groupLabel}<div class="tk-typing-bubble">`
            + `<span class="tk-typing-dots is-bubble" aria-hidden="true"><i></i><i></i><i></i></span>${phaseText}`
            + `</div></div></div></div>`
        if (typingSlot._tkHtml !== html) {
            typingSlot.innerHTML = html
            typingSlot._tkHtml = html
            if (wasNear) feed.scrollTop = feed.scrollHeight
        }
    }

    function syncStatusBanners(t) {
        const hideAll = !t || !!picked
        const noModel = !hideAll && typeof app.hasUsableModel === 'function' && app.hasUsableModel() === false
        if (modelBar) modelBar.hidden = !noModel
        if (hideAll || noModel) {
            if (statusBar) statusBar.hidden = true
            if (sleepBar) sleepBar.hidden = true
            return
        }
        if (peerHasApproval(t)) {
            if (sleepBar) sleepBar.hidden = true
            if (statusBar) {
                statusBar.dataset.kind = 'waiting_approval'
                const html = `<span><i class="tk-pdot" aria-hidden="true"></i><span>${esc(tt('对方正在等待你的批准后继续', 'Waiting for your approval to continue'))}</span></span>`
                    + `<button type="button" data-tk="open-inbox">${esc(tt('查看待批准', 'Review'))}</button>`
                if (statusBar._tkHtml !== html) { statusBar.innerHTML = html; statusBar._tkHtml = html }
                statusBar.hidden = false
            }
            return
        }
        if (isPeerPaused(t)) {
            if (sleepBar) sleepBar.hidden = true
            if (statusBar) {
                statusBar.dataset.kind = 'paused'
                const html = `<span><i class="tk-pdot" aria-hidden="true"></i><span>${esc(tt('伙伴已暂停 · 当前不会自动回复', 'Partner is paused · Auto-reply is off'))}</span></span>`
                    + `<button type="button" data-tk="open-work-paused">${esc(tt('前往工作区', 'Workspace'))}</button>`
                if (statusBar._tkHtml !== html) { statusBar.innerHTML = html; statusBar._tkHtml = html }
                statusBar.hidden = false
            }
            return
        }
        if (statusBar) statusBar.hidden = true
        if (sleepBar) sleepBar.hidden = !isPeerSleeping(t)
    }

    let skeletonTimer = null
    const cancelSkeleton = () => {
        if (skeletonTimer) {
            clearTimeout(skeletonTimer)
            skeletonTimer = null
        }
    }
    function scheduleSkeleton(t) {
        cancelSkeleton()
        if (!t || t.ready || t.messages.length || t.pending.length) return
        skeletonTimer = setTimeout(() => {
            skeletonTimer = null
            if (current !== t || t.ready || t.messages.length || t.pending.length) return
            rows.innerHTML = `<div class="tk-skeleton" role="status" aria-label="${esc(tt('正在加载…', 'Loading…'))}">`
                + `<div class="tk-skel-row"><span class="tk-skel-av"></span><span class="tk-skel-bub"></span></div>`
                + `<div class="tk-skel-row is-mine"><span class="tk-skel-av"></span><span class="tk-skel-bub"></span></div>`
                + `<div class="tk-skel-row"><span class="tk-skel-av"></span><span class="tk-skel-bub"></span></div>`
                + `<div class="tk-skel-row is-mine"><span class="tk-skel-av"></span><span class="tk-skel-bub"></span></div>`
                + `</div>`
        }, 150)
    }

    function syncModelState() {
        syncStatusBanners(current)
        if (current) renderTypingBubble(current)
    }

    function drawFlow({ reset = false, older = false } = {}) {
        const t = current
        find('.tk-column').hidden = !t
        if (!t) {
            cancelSkeleton()
            if (statusBar) statusBar.hidden = true
            sleepBar.hidden = true
            if (modelBar) modelBar.hidden = true
            if (typingSlot) { typingSlot.innerHTML = ''; typingSlot._tkHtml = '' }
            rows.replaceChildren()
            return
        }
        renderHeader(t)
        syncStatusBanners(t)

        const follow = nearEnd(feed)
        const anchor = !reset && !follow && [...rows.children].find(e => e.getBoundingClientRect().bottom > feed.getBoundingClientRect().top)
        const offset = anchor && anchor.getBoundingClientRect().top
        find('.tk-older').hidden = !t.more
        const data = [...t.messages, ...t.pending]
        if (t.ready || data.length) cancelSkeleton()
        const isNoticeRow = msg => !msg || msg.recalled || msg.kind === 'recalled' || msg.kind === 'system' || isWave(msg)
        const sameCluster = (a, b, bHasDate, bHasDivider) =>
            Boolean(a && b && !bHasDate && !bHasDivider && !isNoticeRow(a) && !isNoticeRow(b) && a.sender === b.sender && a.mine === b.mine)
        const dates = data.map((m, i) => (m.time && (!i || m.time - data[i - 1].time > 300) ? when(m.time) : ''))
        const dividers = data.map(m => m.id === t.divider)
        const model = data.map((m, i) => {
            const before = data[i - 1], after = data[i + 1]
            const date = dates[i], divider = dividers[i]
            const joined = sameCluster(before, m, Boolean(date), divider)
            const continuesNext = sameCluster(m, after, Boolean(dates[i + 1]), Boolean(dividers[i + 1]))
            const groupPos = isNoticeRow(m)
                ? 'single'
                : joined && continuesNext ? 'mid'
                    : joined ? 'last'
                        : continuesNext ? 'first' : 'single'
            return {
                key: m.id,
                message: m,
                divider,
                date,
                joined,
                groupPos,
                picking: !!picked && !m.pending && !isNoticeRow(m),
                checked: !!picked?.has(m.id),
            }
        })
        if (!t.ready && !data.length) {
            if (!rows.querySelector('.tk-skeleton')) rows.replaceChildren()
            rows.dataset.empty = ''
        } else {
            reconcile(rows, model, messageHtml, { animateNew: !reset && !older && Boolean(t.ready) })
            rows.dataset.empty = t.ready ? tt('暂无消息', 'No messages') : ''
        }
        if (reset && t.divider) jump(t.divider)
        else if (reset || (!older && follow)) feed.scrollTop = feed.scrollHeight
        else if (anchor?.isConnected) feed.scrollTop += anchor.getBoundingClientRect().top - offset

        renderTypingBubble(t)
        if (reset || (!older && follow)) feed.scrollTop = feed.scrollHeight

        if (reset || t._dividerUpdated) {
            t._dividerUpdated = false
            first.hidden = !t.divider
            if (t.divider) {
                first.textContent = '↑ ' + (t.hadMention
                    ? tt('有人@你', 'Mentioned you')
                    : tt(`${t.startCount} 条新消息`, `${t.startCount} new`))
            }
        }
        updateEnd()
        if (!drawer.hidden) details()
    }

    function jump(id) {
        const el = [...rows.children].find(x => x.dataset.message === id)
        if (!el) return
        el.scrollIntoView?.({ behavior: 'smooth', block: 'center' })
        if (typeof el.scrollIntoView !== 'function') {
            feed.scrollTop += el.getBoundingClientRect().top - feed.getBoundingClientRect().top - 8
        }
        el.animate?.([{ opacity: 0.3 }, { opacity: 1 }], { duration: 450 })
    }

    // A message that was found or quoted may be older than what is loaded: page backwards with `before` until found.
    async function locate(t, same) {
        let guard = 0
        while (t === current && guard++ < 25) {
            const hit = t.messages.find(same)
            if (hit) return jump(hit.id)
            if (!t.more) return toast(tt('这条消息已不在', 'This message is gone'))
            const prevCount = t.messages.length
            await load(t, { older: true })
            if (t.error || t.messages.length === prevCount) return
        }
    }

    function updateEnd() {
        const atBottom = nearEnd(feed)
        if (atBottom && current) current.awayUnread = 0
        end.hidden = atBottom
        const n = Math.max(Number(current?.awayUnread || 0), Number(current?.unread || 0))
        const typing = current ? threadTypingSummary(current) : { active: false, text: '' }
        const labelText = n
            ? tt(`${n} 条新消息`, `${n} new`)
            : (typing.active ? tt('正在输入…', 'Typing…') : '')
        const key = `${n}|${typing.active ? 1 : 0}|${labelText}`
        if (end._tkLabel === key) return
        end._tkLabel = key
        const dots = typing.active ? `<span class="tk-typing-dots" aria-hidden="true"><i></i><i></i><i></i></span>` : ''
        end.innerHTML = icon('latest', 16) + (n ? `${esc(labelText)}${dots}` : (typing.active ? `${dots}<span>${esc(labelText)}</span>` : ''))
        end.classList.toggle('tk-new', !!n || typing.active)
        end.setAttribute('aria-label', labelText || tt('回到底部', 'Latest'))
    }

    async function mark(t) {
        if (!t) return
        const hadUnread = unread(t) > 0 || t.mention_me || t.mentioned || t.marked_unread || t.flagged
        const prev = {
            unread: t.unread,
            marked_unread: t.marked_unread,
            flagged: t.flagged,
            mention_me: t.mention_me,
            mentioned: t.mentioned,
        }
        t.marked_unread = false
        t.flagged = false
        t.mention_me = false
        t.mentioned = false
        t.unread = 0
        t.awayUnread = 0
        drawList()
        if (t.threadId && hadUnread) {
            const res = await talkApi.read({ thread_id: t.threadId })
            if (!res.ok) {
                Object.assign(t, prev)
                drawList()
                report(res)
            }
        }
    }

    async function load(t, { older = false } = {}) {
        if (!t) return
        const token = ++t.generation
        const tid = t.threadId || await ensureServerThread(t)
        if (t.generation !== token || threads.get(t.key) !== t) return
        if (!tid) {
            t.ready = true
            t.error = false
            t.more = false
            if (current === t) drawFlow()
            return
        }
        const query = older
            ? { before: t.oldestCursor || t.messages[0]?.id || '', limit: 100 }
            : { limit: Math.min(200, Math.max(100, t.messages.length || 100)) }
        const data = await talkApi.messages(tid, query)
        if (t.generation !== token || threads.get(t.key) !== t) return
        const listItems = data?.items || data?.messages
        if (!Array.isArray(listItems)) {
            t.error = true
            if (current === t) drawFlow()
            return
        }
        t.error = false
        t.ready = true
        const batch = projectTalkMessages(listItems, { myId: myId(), tt })
        let messages
        if (older) {
            const seen = new Set(batch.map(m => m.id))
            messages = [...batch, ...t.messages.filter(m => !seen.has(m.id))]
            t.more = Boolean(data.has_more)
            t.oldestCursor = data.next_cursor || messages[0]?.id || null
        } else {
            if (t.messages.length > batch.length && batch.length > 0) {
                const firstNewId = batch[0].id
                const cut = t.messages.findIndex(m => m.id === firstNewId)
                const prefix = cut > 0 ? t.messages.slice(0, cut) : []
                const seen = new Set(prefix.map(m => m.id))
                messages = [...prefix, ...batch.filter(m => !seen.has(m.id))]
            } else {
                messages = batch
                t.more = Boolean(data.has_more)
                t.oldestCursor = data.next_cursor || messages[0]?.id || null
            }
        }
        showMessages(t, messages, older)
    }

    function showMessages(t, messages, older) {
        t.messages = messages
        t.pending = t.pending.filter(item => !messages.some(m => m.mine && (m.id === item.serverId || (item.client && m.client === item.client))))
        if (t.unreadSnapshot) {
            t.divider = resolveUnreadDivider(messages, t.unreadSnapshot)
            t.unreadSnapshot = null
            t._dividerUpdated = true
        }
        const tail = last(messages)
        if (tail && Number(tail.time || 0) >= Number(t.updated_ts || 0)) {
            t.time = tail.time || t.time || 0
            t.updated_ts = Math.max(Number(t.updated_ts || 0), Number(tail.time || 0))
            t.preview = formatLastMessagePreview(tail, { nameOf: displayNameOf, isGroup: t.group, myId: myId(), tt })
        }
        if (t === current) {
            const follow = visible() && nearEnd(feed)
            drawFlow({ older })
            if (follow && unread(t) > 0 && !older && !t.marked_unread) mark(t)
        }
        if (poll) drawList()
    }

    const everything = { chats: null, rooms: true }
    async function sync({ chats, rooms: moved, eventThreads } = everything) {
        updateCreateButton()
        const roster = activeAgents()
        const res = await talkApi.threads({ type: 'all', include_hidden: true, limit: 200 })
        const seenKeys = new Set()
        const coveredPeers = new Set()
        let currentChanged = false

        if (res && Array.isArray(res.items || res.threads)) {
            const serverRows = res.items || res.threads
            for (const row of serverRows) {
                const tid = String(row?.thread_id || row?.id || '')
                if (!tid) continue
                const before = threads.get(tid)
                const prevUpdated = before?.updated_ts || 0
                const prevLastId = before?.lastMessage?.msg_id || before?.lastMessage?.id || ''
                const t = upsertServerThread(row)
                if (!t) continue
                seenKeys.add(t.key)
                if (!t.group && t.peerId && (!t.legacyChatId || t.legacyChatId === 'main')) {
                    coveredPeers.add(t.peerId)
                }
                if (t === current) {
                    const nextLastId = String(t.lastMessage?.msg_id || t.lastMessage?.id || '')
                    const alreadyHaveLast = Boolean(nextLastId) && t.messages.some(m => m.id === nextLastId)
                    if ((nextLastId && !alreadyHaveLast) || (!nextLastId && t.updated_ts !== prevUpdated) || (eventThreads && eventThreads.has(tid))) {
                        currentChanged = true
                    }
                }
            }
            for (const ag of roster) {
                if (coveredPeers.has(ag.id)) continue
                const t = ensure(ag.id, false, label(ag), 'main')
                seenKeys.add(t.key)
            }
            for (const [k, t] of threads) {
                if (!seenKeys.has(k)) {
                    threads.delete(k)
                    if (t === current) select(visibleThreads([...threads.values()])[0] || null)
                }
            }
        } else {
            for (const ag of roster) ensure(ag.id, false, label(ag), 'main')
        }

        if (!poll++) find('.msg-side').dataset.ready = ''
        drawList()

        if (!current && visible()) {
            const savedKey = prefs.get('talk.current')
            const restored = savedKey ? (threads.get(savedKey) || [...threads.values()].find(t => t.threadId === savedKey)) : null
            const initial = restored && !restored.hidden ? restored : visibleThreads([...threads.values()])[0]
            if (initial) await select(initial)
            return
        }

        if (current && visible()) {
            const pulseHit = current.group
                ? Boolean(moved)
                : (!chats || chats.includes(current.id))
            if (!current.ready || currentChanged || pulseHit) {
                await load(current)
            }
        }
    }

    let next = null
    function refresh(changed = everything) {
        syncOwnerAvatars()
        if (refreshing) {
            const mergedEvents = new Set([...(next?.eventThreads || []), ...(changed?.eventThreads || [])])
            next = !next ? changed : {
                chats: next.chats && changed.chats && [...next.chats, ...changed.chats],
                rooms: next.rooms || changed.rooms,
                ...(mergedEvents.size ? { eventThreads: mergedEvents } : {}),
            }
            return refreshing
        }
        refreshing = sync(changed).finally(() => {
            refreshing = null
            const then = next
            next = null
            if (then) refresh(then)
        })
        return refreshing
    }

    async function select(t, reference) {
        flushDraftSave(current || draftSaveThread)
        cancelSkeleton()
        openDetails(false)
        hideMentions()
        pick(null)
        current = t
        stageWrap.toggleAttribute('data-open', !!t)
        input.value = t?.draft || ''
        if (t) {
            if (!t.threadId && !t.group && (t.peerId || t.id)) {
                await ensureServerThread(t)
                if (current && threads.has(current.key)) t = current
            }
            if (t.hidden) {
                t.hidden = false
                drawList()
                if (t.threadId) {
                    const unhideRes = await talkApi.threadAct(t.threadId, 'unhide')
                    if (!unhideRes.ok) {
                        t.hidden = true
                        drawList()
                        report(unhideRes)
                    } else if (unhideRes.data?.thread) {
                        applyServerThread(t, unhideRes.data.thread)
                    }
                }
            }
            if (reference) {
                t.reference = reference
                saveDraft(t)
            }
            prefs.set('talk.current', t.key)
            const startCount = unread(t)
            t.startCount = startCount
            t.hadMention = Boolean(t.mention_me || t.mentioned)
            t.awayUnread = 0
            t.unreadSnapshot = startCount > 0 ? {
                lastReadSeq: t.lastReadSeq || 0,
                lastReadMsgId: t.lastReadMsgId || null,
                startCount,
            } : null
            t.divider = startCount > 0 ? resolveUnreadDivider(t.messages, t.unreadSnapshot) : null
            if (visible() && (unread(t) > 0 || t.mention_me || t.mentioned || t.marked_unread || t.flagged)) {
                mark(t)
            }
            composeUI()
        }
        drawList()
        drawFlow({ reset: true })
        if (t && !picked && !dialogOpen() && !menuOpen() && document.activeElement !== search) {
            input.focus({ preventScroll: true })
        }
        if (t) {
            scheduleSkeleton(t)
            return load(t)
        }
    }

    const showCurrent = () => list.querySelector('[aria-current=true]')?.scrollIntoView({ block: 'nearest' })
    async function openDirect(id, receipt) {
        const agentRow = byId(id)
        if (!agentRow) return toast(tt('伙伴不可用', 'Partner unavailable'))
        const route = directRoute(id, receipt)
        if (!route) return toast(tt('私聊入口无效', 'Invalid conversation'))
        search.value = ''
        let target = null
        if (route.chat === 'main') {
            const res = await talkApi.dm(id)
            if (res.ok && res.data?.thread) {
                target = upsertServerThread(res.data.thread)
            } else {
                target = findThreadByPeer(id, 'main') || ensure(id, false, label(agentRow), 'main')
            }
        } else {
            const suffix = tt(' · 动态', ' · Moments')
            target = findThreadByPeer(id, route.chat) || ensure(id, false, label(agentRow) + suffix, route.chat)
        }
        const loaded = await select(target, route.reference)
        showCurrent()
        input.focus()
        return loaded
    }

    search.oninput = drawList
    feed.onscroll = () => {
        if (visible() && current && nearEnd(feed)) {
            if (current.awayUnread) current.awayUnread = 0
            if (unread(current) > 0 && !current.marked_unread) {
                mark(current)
                drawList()
            }
        }
        updateEnd()
    }
    list.onclick = e => {
        const t = threads.get(e.target.closest('[data-tk-key]')?.dataset.tkKey)
        if (!t) return
        search.value = ''
        select(t)
    }

    async function actPin(t) {
        const tid = await ensureServerThread(t)
        if (!tid) return
        const prev = t.pinned
        const nextVal = !prev
        t.pinned = nextVal
        drawList()
        if (!drawer.hidden && current === t) details()
        const res = await talkApi.threadAct(tid, 'pin', { value: nextVal })
        if (!res.ok) {
            t.pinned = prev
            drawList()
            if (!drawer.hidden && current === t) details()
            return report(res)
        }
        if (res.data?.thread) applyServerThread(t, res.data.thread)
        drawList()
        if (!drawer.hidden && current === t) details()
    }

    async function actMute(t) {
        const tid = await ensureServerThread(t)
        if (!tid) return
        const prev = t.muted
        const nextVal = !prev
        t.muted = nextVal
        drawList()
        if (!drawer.hidden && current === t) details()
        const res = await talkApi.threadAct(tid, 'mute', { value: nextVal })
        if (!res.ok) {
            t.muted = prev
            drawList()
            if (!drawer.hidden && current === t) details()
            return report(res)
        }
        if (res.data?.thread) applyServerThread(t, res.data.thread)
        drawList()
        if (!drawer.hidden && current === t) details()
    }

    async function actMarkUnread(t) {
        const tid = await ensureServerThread(t)
        if (!tid) return
        const prev = { marked_unread: t.marked_unread, flagged: t.flagged, unread: t.unread }
        t.marked_unread = true
        t.flagged = true
        t.unread = Math.max(1, t.unread || 0)
        drawList()
        const res = await talkApi.threadAct(tid, 'mark_unread')
        if (!res.ok) {
            Object.assign(t, prev)
            drawList()
            return report(res)
        }
        if (res.data?.thread) applyServerThread(t, res.data.thread)
        drawList()
    }

    async function actHide(t) {
        const tid = await ensureServerThread(t)
        if (!tid) return
        const prev = t.hidden
        t.hidden = true
        if (t === current) select(visibleThreads([...threads.values()], search.value)[0] || null)
        else drawList()
        const res = await talkApi.threadAct(tid, 'hide')
        if (!res.ok) {
            t.hidden = prev
            drawList()
            return report(res)
        }
        if (res.data?.thread) applyServerThread(t, res.data.thread)
        drawList()
    }

    async function actDelete(t) {
        const ok = await confirm({
            title: tt(`删除会话「${t.name}」？`, `Delete "${t.name}"?`),
            text: tt('删除后将移出列表并清空当前可见聊天记录，不能恢复。', 'Removes it from your list and clears its visible history. This cannot be undone.'),
            yes: tt('删除', 'Delete'),
            danger: true,
        })
        if (!ok) return
        const tid = await ensureServerThread(t)
        if (!tid) return
        const res = await talkApi.threadAct(tid, 'delete')
        if (!res.ok) return report(res)
        t.draft = ''
        t.reference = null
        saveDraft(t)
        t.messages = []
        t.pending = []
        t.preview = ''
        t.hidden = true
        t.unread = 0
        t.marked_unread = false
        t.flagged = false
        t.mention_me = false
        t.mentioned = false
        if (res.data?.thread) applyServerThread(t, res.data.thread)
        if (t === current) select(visibleThreads([...threads.values()])[0] || null)
        drawList()
    }

    function threadActions(t) {
        if (!t) return []
        const handlers = {
            pin: () => actPin(t),
            mark_read: () => mark(t),
            mark_unread: () => actMarkUnread(t),
            mute: () => actMute(t),
            hide: () => actHide(t),
            delete: () => actDelete(t),
        }
        return buildThreadMenuSpec(t, { tt }).map(item =>
            item === '-' ? '-' : { label: item.label, danger: !!item.danger, run: handlers[item.action] },
        )
    }

    async function clearHistory(t) {
        if (!await confirm({
            title: tt(`清空「${t.name}」的聊天记录？`, `Clear chat history for "${t.name}"?`),
            text: tt('仅清空你当前的可见记录，不能恢复。', 'Clears visible chat history for you. This cannot be undone.'),
            yes: tt('清空', 'Clear'),
            danger: true,
        })) return
        const tid = await ensureServerThread(t)
        if (!tid) return
        const res = await talkApi.threadAct(tid, 'clear')
        if (!res.ok) return report(res)
        t.messages = []
        t.pending = []
        t.more = false
        t.oldestCursor = null
        t.divider = null
        t.preview = ''
        if (res.data?.thread) applyServerThread(t, res.data.thread)
        drawList()
        if (t === current) drawFlow({ reset: true })
    }

    async function leaveGroup(t) {
        if (!t?.group || !t.threadId) return
        if (!await confirm({
            title: tt(`退出群聊「${t.name}」？`, `Leave group "${t.name}"?`),
            text: tt('退出后将不再接收该群消息，且该群会从列表移除。', 'You will stop receiving messages and this group will be removed from your list.'),
            yes: tt('退出群聊', 'Leave group'),
            danger: true,
        })) return
        const res = await talkApi.threadAct(t.threadId, 'leave_group')
        if (!res.ok) return report(res)
        openDetails(false)
        threads.delete(t.key)
        if (t === current) select(visibleThreads([...threads.values()])[0] || null)
        drawList()
    }

    async function pat(t, targetId) {
        if (!t) return
        const tid = await ensureServerThread(t)
        if (!tid) return
        const charId = targetId || t.peerId || t.id
        const res = await talkApi.threadAct(tid, 'pat', { char_id: charId })
        if (!res.ok) return report(res)
        if (res.data?.thread) applyServerThread(t, res.data.thread)
        await load(t)
        drawList()
    }

    async function wakePeer(t) {
        if (!t || t.group) return
        const tid = await ensureServerThread(t)
        if (!tid) return
        const res = await talkApi.threadAct(tid, 'wake_peer', { char_id: t.peerId || t.id })
        if (!res.ok) return report(res)
        toast(tt('已发送拍醒提醒', 'Wake nudge sent'))
    }

    async function recall(t, m) {
        if (!t?.threadId || !m?.id) return
        const res = await talkApi.msgAct({ thread_id: t.threadId, msg_id: m.id, action: 'recall' })
        if (!res.ok) return report(res)
        const originalText = String(res.data?.recalled_text ?? m.text ?? '')
        if (originalText) recalledDrafts.set(m.id, originalText)
        m.recalled = true
        m.kind = 'recalled'
        m.text = tt('已撤回一条消息', 'Recalled a message')
        m.files = []
        m.sticker_id = null
        m.task = undefined
        m.task_ref = undefined
        if (t === current) drawFlow()
        refresh({ chats: null, rooms: true, eventThreads: new Set([t.threadId]) })
    }

    async function deleteMessage(t, m) {
        if (!t?.threadId || !m?.id) return
        if (!await confirm({
            title: tt('删除这条消息？', 'Delete this message?'),
            text: tt('仅从你的记录中删除，不能恢复。', 'Removed from your history. This cannot be undone.'),
            yes: tt('删除', 'Delete'),
            danger: true,
        })) return
        const res = await talkApi.msgAct({ thread_id: t.threadId, msg_id: m.id, action: 'delete' })
        if (!res.ok) return report(res)
        t.messages = t.messages.filter(x => x.id !== m.id)
        if (t === current) drawFlow()
        refresh({ chats: null, rooms: true, eventThreads: new Set([t.threadId]) })
    }

    function pick(ids) {
        if (!ids && !picked) return
        picked = ids
        compose.hidden = !!picked
        sleepBar.hidden = !!picked || !current || !isPeerSleeping(current)
        syncModelState()
        find('.tk-picking').hidden = !picked
        if (current) drawPicking()
    }
    const chosen = () => current.messages.filter(m => picked.has(m.id))
    function drawPicking() {
        drawFlow()
        if (!picked) return
        const some = chosen()
        find('.tk-picking').innerHTML = `<b>${tt(`已选 ${some.length} 条`, `${some.length} selected`)}</b>
            <button type="button" class="btn quiet" data-tk="pick-forward" ${some.length ? '' : 'disabled'}>${icon('forward', 14)}${tt('转发', 'Forward')}</button>
            <button type="button" class="btn quiet" data-tk="pick-copy" ${some.length ? '' : 'disabled'}>${icon('copy', 14)}${tt('复制', 'Copy')}</button>
            <button type="button" class="btn quiet" data-tk="pick-delete" ${some.length ? '' : 'disabled'}>${icon('trash', 14)}${tt('删除', 'Delete')}</button>
            <button type="button" class="btn quiet" data-tk="pick-close">${tt('取消', 'Cancel')}</button>`
    }
    function togglePicked(id) {
        if (!picked.delete(id)) picked.add(id)
        drawPicking()
    }

    async function forward(t, messages) {
        if (!t?.threadId || !messages?.length) return
        const answer = await forwardDialog({
            threads: visibleThreads([...threads.values()]),
            count: messages.length,
            picture: x => thumb(x),
            textOnly: false,
        })
        if (!answer) return
        pick(null)
        const targetIds = []
        for (const to of answer.targets) {
            const tid = await ensureServerThread(to)
            if (tid) targetIds.push(tid)
        }
        if (!targetIds.length) return
        const isBatch = messages.length > 1
        const payload = {
            thread_id: t.threadId,
            action: isBatch ? 'batch_forward' : 'forward',
            ...(isBatch ? { msg_ids: messages.map(m => m.id) } : { msg_id: messages[0].id }),
            target_thread_ids: targetIds,
            mode: answer.merged ? 'merged' : 'single',
            ...(answer.note ? { note: answer.note } : {}),
        }
        const res = await talkApi.msgAct(payload)
        if (!res.ok) return report(res)
        toast(tt('已转发', 'Forwarded'))
        refresh()
    }

    function postNow(t, item) {
        const client = crypto.randomUUID()
        const m = {
            id: 'pending:' + client,
            mine: true,
            sender: myId() || 'owner',
            sender_id: myId() || 'owner',
            pending: true,
            client,
            kind: item.kind || 'text',
            text: '',
            files: [],
            time: Date.now() / 1000,
            ...item,
        }
        t.pending.push(m)
        return deliver(t, m)
    }

    async function sendSticker(t, id) {
        if (!t || !id) return
        await postNow(t, { kind: 'sticker', sticker_id: id, text: '' })
    }

    function hasThread() {
        return Boolean(current)
    }

    function attachScreenshot(file) {
        if (!current || !file) return
        return upload(current, [file])
    }

    function setCaptureShortcutAvailable(ok) {
        const cap = find('[data-tk=capture]')
        if (!cap) return
        const key = ok ? keysOf('capture') : ''
        const title = tt('截图', 'Screenshot')
        cap.dataset.tip = title
        if (key) cap.dataset.keys = key
        else delete cap.dataset.keys
        cap.removeAttribute('title')
        cap.setAttribute('aria-label', title)
    }

    function syncSendButton() {
        const t = current
        if (!t || !sendBtn) return
        sendBtn.disabled = !!t.uploading || (!input.value.trim() && !t.files.length)
    }

    function composeUI() {
        const t = current
        if (!t) return
        find('[data-tk=file]').hidden = false
        find('[data-tk=capture]').hidden = false
        input.placeholder = ctrlSend
            ? tt('输入消息…', 'Write a message…')
            : tt('输入消息…', 'Write a message…')
        if (sendHint) {
            sendHint.textContent = ctrlSend
                ? tt('Ctrl+Enter 发送 · Enter 换行', 'Ctrl+Enter to send · Enter for newline')
                : tt('Enter 发送 · Shift+Enter 换行', 'Enter to send · Shift+Enter for newline')
        }
        strip.innerHTML = (t.reference ? `<button type="button" data-tk="unreference">${tt('来自动态', 'From Moments')} · ${esc((t.reference.moment_excerpt || t.reference.source_moment_id).slice(0, 96))}${icon('close', 11)}</button>` : '')
            + (t.quote ? `<button type="button" data-tk="unquote">${icon('reply', 12)}${esc(t.quote.text.slice(0, 96))}${icon('close', 11)}</button>` : '')
            + t.files.map((f, i) => `<button type="button" data-drop="${i}">${icon(isImageAttachment(f) ? 'image' : 'file', 12)}${esc(f.name)}${icon('close', 11)}</button>`).join('')
        syncSendButton()
    }

    function edited({ immediate = false } = {}) {
        if (!current) return
        const hadDraft = Boolean((current.draft || '').trim())
        current.draft = input.value
        const hasDraftNow = Boolean((current.draft || '').trim())
        syncSendButton()
        if (immediate) {
            flushDraftSave(current)
            updateThreadRow(current)
            return
        }
        scheduleDraftSave(current)
        if (hadDraft !== hasDraftNow) updateThreadRow(current)
    }
    function hideMentions() {
        mentions.hidden = true
        mention = null
    }
    function insert(text) {
        input.setRangeText(text, input.selectionStart, input.selectionEnd, 'end')
        input.focus()
        edited()
    }
    function choose(index) {
        const { range, items } = mention
        input.setSelectionRange(range.start, range.end)
        insert('@' + items[index].id + ' ')
        hideMentions()
    }
    function searchMentions() {
        hideMentions()
        if (!current?.group) return
        const range = matchMentionTrigger(input.value, input.selectionStart)
        if (!range) return
        const items = talkMentionCandidates(current.members, myId(), range.query, { tt })
        if (!items.length) return
        mention = { range, items, index: 0 }
        mentions.innerHTML = items.map((m, i) =>
            `<button type="button" data-mention="${i}" aria-selected="${!i}">${esc(m.label)}${items.some(x => x !== m && x.label === m.label) ? ` · @${esc(m.id)}` : ''}</button>`
        ).join('')
        mentions.hidden = false
    }
    mentions.onmousedown = e => e.preventDefault()
    mentions.onclick = e => {
        const b = e.target.closest('[data-mention]')
        if (b) choose(+b.dataset.mention)
    }
    input.oninput = () => { edited(); searchMentions() }
    input.onblur = hideMentions
    input.onclick = searchMentions
    input.onkeydown = e => {
        if (isImeComposing(e)) return
        if (mention) {
            if (e.key === 'Escape') {
                if (menuOpen()) return
                e.preventDefault()
                e.stopPropagation()
                hideMentions()
                return
            }
            if (e.key === 'Tab' || e.key === 'Enter') { e.preventDefault(); choose(mention.index); return }
            if (['ArrowDown', 'ArrowUp'].includes(e.key)) {
                e.preventDefault()
                const n = mention.items.length
                mention.index = (mention.index + n + (e.key === 'ArrowUp' ? -1 : 1)) % n
                Array.from(mentions.children).forEach((el, i) => el.setAttribute('aria-selected', i === mention.index))
                mentions.children[mention.index].scrollIntoView({ block: 'nearest' })
                return
            }
            if (e.key.startsWith('Arrow')) hideMentions()
        }
        if (current?.group && e.key === 'Backspace' && input.selectionStart === input.selectionEnd) {
            const handles = ['all', ...(current.members || []).map(m => m.id)]
            const start = mentionAtEnd(input.value, input.selectionStart, handles)
            if (start != null) {
                e.preventDefault()
                input.setSelectionRange(start, input.selectionStart)
                insert('')
                hideMentions()
            }
        }
        if (e.key === 'Enter' && !e.shiftKey && (!ctrlSend || e.ctrlKey || e.metaKey)) {
            e.preventDefault()
            send()
        }
    }

    async function upload(t, selection) {
        if (!t || !selection?.length) return
        const tid = await ensureServerThread(t)
        if (!tid) return
        t.uploading = (t.uploading || 0) + 1
        composeUI()
        try {
            for (const file of selection) {
                const res = await talkApi.uploadAttachment(file, { scope_kind: 'thread', scope_id: tid })
                if (res.ok && res.data?.id) {
                    const norm = normalizeTalkAttachment(res.data)
                    if (norm) t.files.push(norm)
                } else {
                    report(res)
                }
            }
        } catch (e) { report({ error: e?.message || String(e) }) }
        finally { t.uploading--; if (current === t) composeUI() }
    }

    files.onchange = () => { upload(current, [...files.files]); files.value = '' }
    let dragDepth = 0
    const hasFileDrag = e => Array.from(e.dataTransfer?.types || []).includes('Files')
    const setDropHighlight = (on) => {
        if (dropOverlay) dropOverlay.hidden = !on
    }
    stageWrap.ondragenter = e => {
        if (!current || picked || !hasFileDrag(e)) return
        e.preventDefault()
        dragDepth++
        setDropHighlight(true)
    }
    stageWrap.ondragover = e => {
        if (!current || picked || !hasFileDrag(e)) return
        e.preventDefault()
        if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy'
        setDropHighlight(true)
    }
    stageWrap.ondragleave = e => {
        if (!dragDepth) return
        dragDepth = Math.max(0, dragDepth - 1)
        if (dragDepth === 0 || !stageWrap.contains(e.relatedTarget)) {
            dragDepth = 0
            setDropHighlight(false)
        }
    }
    stageWrap.ondrop = e => {
        dragDepth = 0
        setDropHighlight(false)
        if (!current || picked || !e.dataTransfer?.files?.length) return
        e.preventDefault()
        e.stopPropagation()
        upload(current, [...e.dataTransfer.files])
    }
    input.onpaste = e => {
        if (e.clipboardData?.files?.length) {
            e.preventDefault()
            e.stopPropagation()
            upload(current, [...e.clipboardData.files])
        }
    }

    async function deliver(t, m) {
        m.failed = false
        if (t === current) { drawFlow(); feed.scrollTop = feed.scrollHeight }
        const tid = await ensureServerThread(t)
        if (!tid) {
            m.failed = true
            if (t === current) drawFlow()
            return
        }
        let kind = m.kind || 'text'
        if (m.sticker_id) {
            kind = 'sticker'
        } else if (!String(m.text || '').trim() && m.files?.length) {
            kind = m.files.every(isImageAttachment) ? 'image' : 'file'
        }
        const payload = {
            thread_id: tid,
            kind,
            text: m.text || '',
            ...(m.reply_to ? { reply_to_id: m.reply_to } : {}),
            ...(m.files?.length ? { attachments: m.files } : {}),
            ...(m.sticker_id ? { sticker_id: m.sticker_id } : {}),
            ...(m.mentions?.length ? { mentions: m.mentions } : {}),
            ...(m.wake_sleeping ? { wake_sleeping: true } : {}),
        }
        const res = await talkApi.send(payload, { headers: { 'Idempotency-Key': m.client } })
        if (!res.ok || res.data?.ok === false || res.data?.error || !res.data?.message) {
            m.failed = true
            report(res)
            if (t === current) drawFlow()
            return
        }
        const created = projectTalkMessages([res.data.message], { myId: myId(), tt })[0]
        if (created) {
            m.serverId = created.id
            t.pending = t.pending.filter(item => item !== m)
            if (!t.messages.some(x => x.id === created.id)) {
                t.messages = [...t.messages, created]
            }
            t.lastMessage = res.data.message
            t.updated_ts = Math.max(Number(t.updated_ts || 0), Number(created.time || 0))
            t.time = t.updated_ts
            t.preview = formatLastMessagePreview(created, { nameOf: displayNameOf, isGroup: t.group, myId: myId(), tt })
            if (t === current) drawFlow()
            drawList()
            return
        }
        if (t === current) drawFlow()
        drawList()
        await load(t)
    }

    function send() {
        const t = current
        if (sendBtn.disabled || !t) return
        const client = crypto.randomUUID()
        const raw = input.value.trim()
        const quotePrefix = t.quote?.partial ? '> ' + t.quote.text.split('\n').join('\n> ') + '\n\n' : ''
        const text = quotePrefix + raw
        const mentionList = t.group ? extractMentions(text, t.memberIds, myId()) : []
        const m = {
            id: 'pending:' + client,
            mine: true,
            sender: myId() || 'owner',
            sender_id: myId() || 'owner',
            pending: true,
            client,
            kind: 'text',
            text,
            time: Date.now() / 1000,
            files: [...t.files],
            reply_to: t.quote?.id,
            mentions: mentionList,
            source_moment_id: t.reference?.source_moment_id,
            moment_excerpt: t.reference?.moment_excerpt,
        }
        t.pending.push(m)
        t.files = []
        t.quote = t.reference = null
        input.value = ''
        hideMentions()
        composeUI()
        edited({ immediate: true })
        input.focus()
        deliver(t, m)
    }

    async function loadSharedFiles(t) {
        if (!t?.threadId || !isCommonsThread(t)) return
        t.sharedFilesLoading = true
        if (current === t && !drawer.hidden) details()
        const res = await talkApi.files(t.threadId)
        t.sharedFilesLoading = false
        if (res.ok && Array.isArray(res.data?.files)) {
            t.sharedFiles = res.data.files
            t.sharedFilesLoaded = true
        } else if (!t.sharedFilesLoaded) {
            t.sharedFiles = []
            t.sharedFilesLoaded = true
        }
        if (current === t && !drawer.hidden) details()
    }

    async function previewCommonsFile(t, filePath) {
        if (!t?.threadId || !filePath) return
        const abort = new AbortController()
        const d = dialog(
            `<h5>${esc(filePath)}</h5>
             <div class="tk-shared-view" role="status">${esc(tt('正在加载…', 'Loading…'))}</div>
             <div class="row"><span class="res">${esc(tt('共享文件', 'Shared file'))}</span>
               <button type="button" class="btn quiet" data-tk-copy-file hidden>${esc(tt('复制', 'Copy'))}</button>
               <button type="button" class="btn quiet" data-default data-dismiss>${esc(tt('关闭', 'Close'))}</button>
             </div>`,
            { onClose: () => abort.abort(), cls: 'tk-file-dialog' },
        )
        d.querySelector('[data-dismiss]').onclick = closeDialog
        const body = d.querySelector('.tk-shared-view')
        const copyBtn = d.querySelector('[data-tk-copy-file]')
        const metaSpan = d.querySelector('.res')
        const res = await talkApi.files(t.threadId, { path: filePath }, { signal: abort.signal })
        if (!d.isConnected || abort.signal.aborted) return
        const file = res.ok ? res.data?.file : null
        if (!file) {
            body.textContent = res?.error || tt('无法读取此共享文件', 'Unable to read shared file')
            return
        }
        const author = file.author_name || file.author
        const sizeLabel = file.size >= 1024 ? `${(file.size / 1024).toFixed(1)} KB` : `${file.size || 0} B`
        metaSpan.textContent = [author, sizeLabel].filter(Boolean).join(' · ')
        if (file.content_b64) {
            const mime = file.mime || 'image/png'
            body.innerHTML = `<img class="tk-shared-img" src="data:${esc(mime)};base64,${esc(file.content_b64)}" alt="${esc(file.name || filePath)}">`
            return
        }
        const text = String(file.content ?? '')
        if (file.kind === 'markdown') {
            body.classList.add('md')
            body.innerHTML = renderMarkdown(text)
        } else {
            body.innerHTML = `<pre class="tk-shared-pre">${esc(text)}</pre>`
        }
        if (copyBtn && text) {
            copyBtn.hidden = false
            copyBtn.onclick = () => copy(text)
        }
    }

    function details() {
        const t = current, bot = byId(t.peerId || t.id)
        const go = (command, glyph, name, value = '', attrs = '') =>
            `<button type="button" class="tk-go" data-tk="${command}" ${attrs}>${icon(glyph, 15)}<span>${name}</span><em>${esc(value)}</em></button>`
        const key = (command, glyph, name, on) =>
            `<button type="button" data-tk="${command}"${on == null ? '' : ` aria-pressed="${!!on}"`}>${icon(glyph, 16)}<span>${name}</span></button>`
        const kinds = [
            ['image', 'image', tt('图片', 'Images')],
            ['file', 'file', tt('文件', 'Files')],
            ['link', 'link', tt('链接', 'Links')],
            ['task_ref', 'plan', tt('工作卡片', 'Work cards')],
        ].map(([kind, glyph, name]) => go('history', glyph, name, '', `data-kind="${kind}"`)).join('')

        const inside = t.group ? t.members : []
        const canManage = Boolean(t.group && t.canManage)
        const member = p => {
            const me = isMe(p.id), row = byId(p.id) || p, name = me ? owner() : label(p)
            const canExpel = canManage && !me && p.id !== t.creatorId
            return `<li><button type="button"${me ? ' disabled' : ` data-person="${esc(p.id)}"`}>${me ? ownerAvatarHtml('tk-owner', name) : tile(row, 28)}<span title="${esc(name)}">${esc(name)}</span></button>
                ${canExpel ? `<button type="button" class="tk-icon" data-expel="${esc(p.id)}" aria-label="${tt('移出', 'Remove')} ${esc(name)}">${icon('close', 11)}</button>` : ''}</li>`
        }
        const commonsFilesSection = (() => {
            if (!isCommonsThread(t)) return ''
            const items = Array.isArray(t.sharedFiles) ? t.sharedFiles : []
            const countLabel = t.sharedFilesLoaded ? ` (${items.length})` : ''
            const header = `<header><span>${esc(tt('共享文件', 'Shared files') + countLabel)}</span></header>`
            if (t.sharedFilesLoading && !t.sharedFilesLoaded) {
                return `${header}<p class="tk-shared-empty">${esc(tt('正在加载…', 'Loading…'))}</p>`
            }
            if (!items.length) {
                return `${header}<p class="tk-shared-empty">${esc(tt('暂无共享文件', 'No shared files yet'))}</p>`
            }
            const fileRows = items.slice(0, 30).map(f => {
                const sub = f.author_name || f.author || (f.size >= 1024 ? `${(f.size / 1024).toFixed(1)} KB` : `${f.size || 0} B`)
                return `<li><button type="button" class="tk-go tk-shared-row" data-commons-file="${esc(f.path)}" title="${esc(f.path)}">${icon('file', 14)}<span>${esc(f.path)}</span><em>${esc(sub)}</em></button></li>`
            }).join('')
            return `${header}<ul class="tk-shared-files">${fileRows}</ul>`
        })()
        const about = t.group ? tt(`${inside.length} 人`, `${inside.length} members`) : (headerStatus(t) || '')
        const parts = [
            `<div class="tk-card">${t.group ? `<span class="tk-pic">${thumb(t)}</span>` : tile(bot || t, 56)}
              <div><strong title="${esc(t.name)}">${esc(t.name)}</strong><small>${esc(about)}</small></div>
              ${canManage ? btn('rename', 'edit', tt('重命名', 'Rename')) : ''}</div>
             <div class="tk-keys">${key('history', 'search', tt('搜索', 'Search'))}${key('mute', 'mute', tt('静音', 'Mute'), t.muted)}${key('pin', 'pin', tt('置顶', 'Pin'), t.pinned)}${t.group ? '' : key('workspace', 'folder', tt('工作区', 'Workspace'))}</div>`,
            kinds + (t.group ? '' : go('profile', 'user', tt('档案', 'Profile')) + (canCreateGroup(app) ? go('invite', 'userPlus', tt('发起群聊', 'New group')) : '')),
            commonsFilesSection,
            t.group ? `<header><span>${tt('成员', 'Members')}</span>${canManage ? btn('invite', 'plus', tt('添加成员', 'Add members')) : ''}</header><ul>${inside.map(member).join('')}</ul>` : '',
            go('clear', 'trash', tt('清空聊天记录', 'Clear history'), '', t.messages.length ? '' : 'disabled')
                + (t.group ? go('leave-group', 'external', tt('退出群聊', 'Leave group')) : ''),
        ]
        const content = parts.filter(Boolean).map(p => `<section>${p}</section>`).join('')
        if (drawer._tkMarkup === content) return
        const held = drawer.contains(document.activeElement) && document.activeElement.dataset.tk
        drawer.innerHTML = drawer._tkMarkup = content
        if (held) drawer.querySelector(`[data-tk="${held}"]`)?.focus({ preventScroll: true })
    }

    let watching
    function openDetails(open) {
        const isOpen = !drawer.hidden && !drawer.classList.contains('is-exiting')
        if (open === isOpen) return
        detail.setAttribute('aria-expanded', open)
        watching?.abort()
        if (!open) {
            dismissWithExit(drawer, () => { drawer.hidden = true }, 110)
            return
        }
        cancelExit(drawer)
        drawer.hidden = false
        details()
        if (current && isCommonsThread(current)) loadSharedFiles(current)
        drawer.scrollTop = 0
        drawer.focus({ preventScroll: true })
        watching = new AbortController()
        const options = { capture: true, signal: watching.signal }
        document.addEventListener('pointerdown', e => {
            if (!menuOpen() && !dialogOpen() && !drawer.contains(e.target) && !detail.contains(e.target)) openDetails(false)
        }, options)
        document.addEventListener('keydown', e => {
            if (e.key !== 'Escape' || isImeComposing(e) || menuOpen() || dialogOpen() || keysStarted()) return
            e.preventDefault()
            e.stopPropagation()
            openDetails(false)
            detail.focus()
        }, options)
    }

    async function searchHistory(t, kind = 'all') {
        const tid = await ensureServerThread(t)
        if (!tid) return
        historyDialog({
            group: t.group,
            kind,
            search: ({ q, kind: k, cursor }) => talkApi.search(tid, { q, kind: k, cursor, limit: 40 }),
            row: m => {
                const mine = isMe(m.sender_id || m.sender)
                const msg = { ...m, mine }
                return {
                    face: mine ? ownerAvatarHtml('tk-face tk-owner') : tile(byId(m.sender) || { id: m.sender, name: m.name }, 34),
                    name: nameOf(msg),
                    time: when(m.time),
                    text: m.text ? (t.group ? named(plain(m.text)) : plain(m.text)) : snippet(msg, t),
                }
            },
            picture: f => attachmentUrl(f, { identity: t.id, chat: t.chat }),
            onPick: async id => {
                if (t !== current) return
                openDetails(false)
                await locate(t, m => m.id === id)
            },
        })
    }

    async function newGroup(members = []) {
        if (!canCreateGroup(app)) return
        const taken = [...threads.values()].filter(t => t.group).map(t => t.name)
        const serverThread = await newTalkGroupDialog(app, {
            members,
            taken,
            createGroup: (title, ids) => talkApi.createGroup(title, ids),
        })
        if (!serverThread) return
        if (refreshing) await refreshing
        const t = upsertServerThread(serverThread)
        if (!t) return
        search.value = ''
        drawList()
        await select(t)
        showCurrent()
        return t
    }

    async function inviteGroupMembers(t) {
        if (!t?.group || !t.threadId || !t.canManage) return
        const updated = await addTalkMembersDialog(app, {
            currentMemberIds: t.memberIds || [],
            onSubmit: members => talkApi.threadAct(t.threadId, 'update_members', { members }),
        })
        if (!updated) return
        if (updated && typeof updated === 'object' && updated.thread_id) {
            applyServerThread(t, updated)
        }
        drawList()
        if (current === t) drawFlow()
        refresh()
    }

    async function expel(t, id) {
        if (!t?.group || !t.threadId || !t.canManage) return
        const name = label(byId(id) || { id })
        if (!await confirm({ title: tt(`移出 ${name}？`, `Remove ${name}?`), yes: tt('移出', 'Remove'), danger: true })) return
        const nextMembers = (t.memberIds || []).filter(x => x !== id)
        const res = await talkApi.threadAct(t.threadId, 'update_members', { members: nextMembers })
        if (!res.ok) return report(res)
        if (res.data?.thread) applyServerThread(t, res.data.thread)
        drawList()
        if (current === t) drawFlow()
        refresh()
    }

    async function roomName(t) {
        if (!t?.group || !t.threadId || !t.canManage) return
        const name = await ask({
            title: tt('群聊名称', 'Group name'),
            label: tt('名称', 'Name'),
            value: t.title || t.name,
        })
        if (!name || !name.trim()) return
        const res = await talkApi.threadAct(t.threadId, 'rename_group', { title: name.trim() })
        if (!res.ok) return report(res)
        if (res.data?.thread) applyServerThread(t, res.data.thread)
        else t.name = t.title = name.trim()
        drawList()
        if (current === t) drawFlow()
        refresh()
    }

    async function react(t, m, token) {
        if (!t?.threadId || !m || m.pending || m.recalled || m.kind === 'recalled') return
        const res = await talkApi.msgAct({ thread_id: t.threadId, msg_id: m.id, action: 'react', emoji: token })
        if (!res.ok) return report(res)
        if (res.data?.reactions) {
            m.reactions = normalizeTalkReactions(res.data.reactions)
            if (current === t) drawFlow()
        } else {
            await load(t)
        }
    }

    const personActions = id => {
        const row = byId(id)
        return [
            current?.group && { label: tt('@TA', '@' + id), run: () => insert('@' + id + ' ') },
            row && current?.group && { label: tt('发消息', 'Message'), run: () => openDirect(id) },
            { label: tt('拍一拍', 'Pat'), run: () => pat(current, id) },
            row && { label: tt('查看伙伴档案', 'View profile'), run: () => openProfile(id) },
        ].filter(Boolean)
    }

    function messageActions(t, m, node) {
        if (!m || m.recalled || m.kind === 'recalled' || m.kind === 'system') return []
        const selection = window.getSelection()
        const selected = selection && node.contains(selection.anchorNode) && node.contains(selection.focusNode) ? selection.toString() : ''
        const text = selected || m.text
        const stickerSrc = stickerUrlOf(m, t)
        const quoted = () => {
            t.quote = { id: m.id, text: text || snippet(m, t), partial: !!selected }
            composeUI()
            input.focus()
        }
        const items = []
        if (!m.pending) {
            items.push(...REACTIONS.map(token => ({ label: token, run: () => react(t, m, token) })))
        }
        if (selected) {
            items.push(
                { label: tt('复制选中', 'Copy selection'), icon: 'copy', run: () => copy(selected) },
                { label: tt('引用选中片段', 'Quote selection'), icon: 'reply', run: quoted },
            )
        } else {
            if (stickerSrc) {
                const fname = `${m.sticker_id || 'sticker'}.webp`
                items.push(
                    { label: tt('查看大图', 'View image'), icon: 'image', run: () => openAttachmentPreview([{ name: fname, url: stickerSrc, mime: 'image/webp' }], 0) },
                    { label: tt('添加到表情', 'Add to stickers'), icon: 'smile', run: () => saveImageUrlAsSticker(stickerSrc, fname) },
                    { label: tt('复制图片', 'Copy image'), icon: 'copy', run: () => copyImage(stickerSrc) },
                    { label: tt('另存为', 'Save as'), icon: 'download', run: () => downloadUrl(stickerSrc, fname) },
                )
            } else {
                const firstImg = (m.files || []).find(f => isImageAttachment(f))
                if (firstImg) {
                    const imgUrl = attachmentUrl(firstImg, { identity: t?.id, chat: t?.chat })
                    if (imgUrl) {
                        items.push({ label: tt('添加到表情', 'Add to stickers'), icon: 'smile', run: () => saveImageUrlAsSticker(imgUrl, firstImg.name || 'sticker.png') })
                    }
                }
            }
            items.push({ label: tt('引用回复', 'Reply'), icon: 'reply', run: quoted })
            if (text) items.push({ label: tt('复制', 'Copy'), icon: 'copy', run: () => copy(text) })
        }
        if (!m.pending) {
            items.push(
                { label: tt('转发', 'Forward'), icon: 'forward', run: () => forward(t, [m]) },
                { label: tt('多选', 'Select'), icon: 'select', run: () => pick(new Set([m.id])) },
            )
        }
        if (m.mine && !m.pending) {
            items.push({ label: tt('撤回', 'Recall'), icon: 'rewind', run: () => recall(t, m) })
        }
        if (previewQuery('message', m)) {
            items.push({
                label: tt('预览共享文件', 'Preview shared file'),
                icon: 'file',
                run: () => { if (t === current) showSharedPreview('message', t.messages.find(row => row.id === m.id)) },
            })
        }
        if (!m.pending) {
            items.push({ label: tt('删除', 'Delete'), icon: 'trash', danger: true, run: () => deleteMessage(t, m) })
        }
        return items
    }

    host.addEventListener('contextmenu', e => {
        const capBtn = e.target.closest('[data-tk=capture]')
        if (capBtn) {
            e.preventDefault()
            e.stopPropagation()
            app.shell?.captureMenu?.(capBtn, { x: e.clientX, y: e.clientY })
            return
        }
        const row = e.target.closest('.tk-thread')
        const node = e.target.closest('.tk-entry')
        const sender = e.target.closest('[data-sender]')?.dataset.sender
        if (e.target.closest('[data-act], a, img[data-att-img], .cb, pre code')) return
        if (node && picked) return
        const m = node && current?.messages.find(x => x.id === node.dataset.message)
        const items = row ? threadActions(threads.get(row.dataset.tkKey))
            : sender && !isMe(sender) ? personActions(sender)
                : m ? messageActions(current, m, node) : null
        if (!items?.length) return
        e.preventDefault()
        e.stopPropagation()
        menu(row || node, items, { point: { x: e.clientX, y: e.clientY }, cls: m && !sender && !m.pending ? 'tk-reactions-menu' : '' })
    })

    host.addEventListener('dblclick', e => {
        const sender = e.target.closest('.tk-author')?.dataset.sender
        if (!sender || isMe(sender) || picked || !current) return
        window.getSelection()?.removeAllRanges()
        pat(current, sender)
    })

    host.addEventListener('click', e => {
        const row = picked && e.target.closest('.tk-pickable')
        if (row) { e.preventDefault(); e.stopPropagation(); return togglePicked(row.dataset.message) }

        const imgBtn = e.target.closest('[data-act="att-lightbox"]')
        if (imgBtn && host.contains(imgBtn)) {
            e.preventDefault()
            e.stopPropagation()
            openThreadImage(imgBtn)
            return
        }
        const stickerImg = e.target.closest('.tk-sticker[data-tk-sticker]')
        if (stickerImg) {
            const url = stickerImg.dataset.tkSticker
            if (url) openAttachmentPreview([{ name: 'sticker.webp', url, mime: 'image/webp' }], 0)
            return
        }

        const b = e.target.closest('button')
        if (!b) return
        const t = current, id = b.closest('[data-message]')?.dataset.message
        if (b.dataset.drop) { t.files.splice(+b.dataset.drop, 1); composeUI(); return }
        if (b.dataset.reaction) { react(t, t.messages.find(m => m.id === id), b.dataset.reaction); return }
        if (b.dataset.commonsFile) { previewCommonsFile(t, b.dataset.commonsFile); return }
        if (b.dataset.expel) return expel(t, b.dataset.expel)
        if (b.dataset.person) {
            const items = personActions(b.dataset.person)
            if (items.length) menu(b, items)
            return
        }
        switch (b.dataset.tk) {
            case 'search-clear':
                search.value = ''
                drawList()
                search.focus()
                return
            case 'qreact': {
                const m = t?.messages.find(x => x.id === id)
                if (m) return react(t, m, '👍')
                return
            }
            case 'qreply': {
                const m = t?.messages.find(x => x.id === id)
                if (m) {
                    t.quote = { id: m.id, text: m.text || snippet(m, t), partial: false }
                    composeUI()
                    input.focus()
                }
                return
            }
            case 'qcopy': {
                const m = t?.messages.find(x => x.id === id)
                if (m) copy(m.text || snippet(m, t))
                return
            }
            case 'qmore': {
                const node = b.closest('.tk-entry')
                const m = t?.messages.find(x => x.id === id)
                if (!m || !node) return
                const items = messageActions(t, m, node)
                if (items.length) menu(b, items, { align: 'end', cls: !m.pending ? 'tk-reactions-menu' : '' })
                return
            }
            case 'preview': {
                const item = t.messages.find(m => m.id === id)
                if (item) return showSharedPreview('message', item)
                return
            }
            case 'new-partner': return app.newIdentity?.()
            case 'create': {
                const items = [
                    canCreatePartner() ? { label: tt('新建伙伴', 'New partner'), icon: 'userPlus', run: () => app.newIdentity?.() } : null,
                    canCreateGroup(app) ? { label: tt('发起群聊', 'New group'), icon: 'chat', run: () => newGroup() } : null,
                ].filter(Boolean)
                if (!items.length) return
                return menu(b, items, { align: 'end', label: tt('新建', 'New') })
            }
            case 'detail': return openDetails(drawer.hidden)
            case 'history': return searchHistory(t, b.dataset.kind || 'all')
            case 'profile': return openProfile(t.peerId || t.id)
            case 'invite':
                if (!t.group) return newGroup([t.peerId || t.id])
                return inviteGroupMembers(t)
            case 'leave-group': return leaveGroup(t)
            case 'older': return load(t, { older: true })
            case 'rename': return roomName(t)
            case 'workspace': return openWork(t.peerId || t.id, t.chat)
            case 'task': {
                const m = t.messages.find(x => x.id === id)
                const target = resolveTaskRefTarget(m, t)
                if (target) return openWork(target.agentId, target.workChat)
                return
            }
            case 'wake': return wakePeer(t)
            case 'setup-model': return app.openModelSetup?.()
            case 'open-inbox': return app.shell?.inbox?.()
            case 'open-work-paused': return openWork(peerIdOf(t) || t.id, t.chat || 'main')
            case 'pin': return actPin(t)
            case 'mute': return actMute(t)
            case 'send': return send()
            case 'retry': {
                const m = t.pending.find(x => x.id === id)
                if (m?.failed) deliver(t, m)
                return
            }
            case 'file': files.click(); return
            case 'end':
                if (typeof feed.scrollTo === 'function') {
                    feed.scrollTo({ top: feed.scrollHeight, behavior: prefersReducedMotion() ? 'auto' : 'smooth' })
                } else {
                    feed.scrollTop = feed.scrollHeight
                }
                return
            case 'first': jump(t.divider); first.hidden = true; return
            case 'quote': return locate(t, m => m.id === b.dataset.ref)
            case 'capture': return app.shell?.screenshot?.()
            case 'clear': return clearHistory(t)
            case 'reedit': {
                const msgId = b.dataset.msgId || id
                const draftText = recalledDrafts.get(msgId)
                if (draftText) {
                    recalledDrafts.delete(msgId)
                    input.value = draftText
                    edited()
                    drawFlow()
                    input.focus()
                }
                return
            }
            case 'pick-close': return pick(null)
            case 'pick-copy': copy(mergedText(chosen(), nameOf)); return pick(null)
            case 'pick-forward': return forward(t, chosen())
            case 'pick-delete': return (async () => {
                const some = chosen()
                if (!some.length || !t?.threadId) return
                if (!await confirm({
                    title: tt(`删除 ${some.length} 条消息？`, `Delete ${some.length} messages?`),
                    text: tt('仅从你的记录中删除，不能恢复。', 'Removed from your history. This cannot be undone.'),
                    yes: tt('删除', 'Delete'),
                    danger: true,
                })) return
                const res = await talkApi.msgAct({
                    thread_id: t.threadId,
                    action: 'batch_delete',
                    msg_ids: some.map(m => m.id),
                })
                if (!res.ok) return report(res)
                const delSet = new Set(some.map(m => m.id))
                t.messages = t.messages.filter(m => !delSet.has(m.id))
                pick(null)
                drawFlow()
                refresh({ chats: null, rooms: true, eventThreads: new Set([t.threadId]) })
            })()
            case 'unquote': t.quote = null; return composeUI()
            case 'unreference': t.reference = null; saveDraft(t); return composeUI()
            case 'key':
                return menu(b, [false, true].map(value => ({
                    label: value ? 'Ctrl + Enter' : 'Enter',
                    checked: value === ctrlSend,
                    run: () => {
                        prefs.set('talk.ctrl', value)
                        ctrlSend = value
                        composeUI()
                    },
                })), { side: 'top' })
            case 'emoji': return pickExpression(b, {
                stickers: true,
                onEmoji: token => { if (t === current) insert(token) },
                onSticker: stickerId => sendSticker(t, stickerId),
            })
        }
    })

    find('.tk-head small').onclick = () => { if (current?.error) load(current) }
    const grip = find('.tk-grip')
    function height(h) {
        const v = Math.max(116, Math.min(360, h))
        compose.style.setProperty('--tk-height', v + 'px')
        grip.setAttribute('aria-valuenow', v)
        prefs.set('talk.height', v)
    }
    height(prefs.get('talk.height', 124))
    grip.onpointerdown = e => {
        const y = e.clientY, start = compose.clientHeight
        grip.setPointerCapture(e.pointerId)
        grip.onpointermove = ev => height(start + y - ev.clientY)
        grip.onlostpointercapture = () => { grip.onpointermove = null }
    }
    grip.onkeydown = e => {
        if (/^Arrow(Up|Down)$/.test(e.key)) {
            e.preventDefault()
            height(compose.clientHeight + (e.key === 'ArrowUp' ? 12 : -12))
        }
    }
    grip.ondblclick = () => height(110)

    host.addEventListener('keydown', e => {
        const row = e.target.closest?.('.tk-pickable')
        if (row && (e.key === ' ' || e.key === 'Enter')) {
            e.preventDefault()
            const id = row.dataset.message
            togglePicked(id)
            return [...rows.children].find(x => x.dataset.message === id)?.focus()
        }
    })

    let eventRefreshTimer = null
    const pendingEventThreads = new Set()
    const pendingEventMsgIds = new Map() // tid -> Set<msgId> | null (null = non-dedupable event, must reload)
    function scheduleEventRefresh(threadId = '', msgId = '') {
        if (threadId) {
            pendingEventThreads.add(threadId)
            if (msgId) {
                const cur = pendingEventMsgIds.get(threadId)
                if (cur !== null) {
                    const set = cur || new Set()
                    set.add(msgId)
                    pendingEventMsgIds.set(threadId, set)
                }
            } else {
                pendingEventMsgIds.set(threadId, null)
            }
        }
        if (eventRefreshTimer) return
        eventRefreshTimer = setTimeout(() => {
            eventRefreshTimer = null
            const eventThreads = new Set()
            let anyRemaining = pendingEventThreads.size === 0
            for (const tid of pendingEventThreads) {
                const ids = pendingEventMsgIds.get(tid)
                const t = threads.get(tid)
                const allCovered = Boolean(t && ids && ids.size > 0 && [...ids].every(id => t.messages.some(m => m.id === id)))
                if (!allCovered) {
                    eventThreads.add(tid)
                    anyRemaining = true
                }
            }
            pendingEventThreads.clear()
            pendingEventMsgIds.clear()
            if (!anyRemaining) return
            refresh({ chats: null, rooms: true, eventThreads })
        }, 60)
    }

    function pause() {
        flushDraftSave(current || draftSaveThread)
        cancelSkeleton()
        if (eventRefreshTimer) {
            clearTimeout(eventRefreshTimer)
            eventRefreshTimer = null
        }
        for (const tm of typingTimers.values()) clearTimeout(tm)
        typingTimers.clear()
        if (typingPhaseTicker) {
            clearInterval(typingPhaseTicker)
            typingPhaseTicker = null
        }
    }

    function syncOwnerAvatars() {
        const url = ownerAvatarUrl()
        const label = owner()
        const initial = [...(label || tt('我', 'Me'))][0]
        for (const el of host.querySelectorAll('.tk-owner')) {
            const curImg = el.querySelector('img')
            if (url) {
                if (curImg && curImg.getAttribute('src') === url && curImg.getAttribute('alt') === label) continue
                el.innerHTML = `<img src="${esc(url)}" alt="${esc(label)}">`
            } else {
                if (!curImg && el.textContent === initial) continue
                el.textContent = initial
            }
        }
    }

    function onEvent(evt) {
        if (!evt || typeof evt !== 'object') return
        const type = String(evt.type || '')
        const cap = String(evt.capability || '')
        if (type === 'profile.updated') {
            syncOwnerAvatars()
            return
        }
        if (type === 'presence.updated') {
            const pid = String(evt.target?.id || evt.actor_id || '')
            const rawPres = (evt.payload?.presence && typeof evt.payload.presence === 'object')
                ? evt.payload.presence
                : (evt.payload || {})
            const status = String(rawPres.effective_status || rawPres.status || '').toLowerCase()
            if (pid) {
                if (status === 'resting') sleeping.add(pid)
                else sleeping.delete(pid)
                const dm = findThreadByPeer(pid, 'main')
                if (dm) {
                    dm.peerPresence = { ...(dm.peerPresence || {}), ...rawPres }
                    dm.status = status === 'online' ? tt('在线', 'Online')
                        : status === 'focus' ? tt('专注中', 'Focus')
                            : status === 'resting' ? tt('睡眠中', 'Asleep')
                                : status === 'away' ? tt('离开', 'Away')
                                    : status === 'offline' ? tt('离线', 'Offline') : dm.status
                    updateThreadRow(dm)
                    if (current === dm) drawFlow()
                }
            }
            return
        }
        if (type === 'talk.typing') {
            const tid = String(evt.target?.id || evt.payload?.thread_id || '')
            const actor = String(evt.actor_id || evt.payload?.participant_id || '')
            const t = tid ? threads.get(tid) : null
            if (t && actor && !isMe(actor)) {
                const isTyping = evt.payload?.typing !== false
                const phase = String(evt.payload?.phase || '').trim().toLowerCase()
                if (!(t.typingActors instanceof Map)) t.typingActors = new Map()
                const timerKey = `${tid}:${actor}`
                if (typingTimers.has(timerKey)) {
                    clearTimeout(typingTimers.get(timerKey))
                    typingTimers.delete(timerKey)
                }
                if (isTyping) {
                    const prev = t.typingActors.get(actor)
                    const now = Date.now()
                    t.typingActors.set(actor, {
                        since: prev?.since || now,
                        expiresAt: now + 6000,
                        phase: ['thinking', 'working', 'typing'].includes(phase) ? phase : (prev?.phase || ''),
                    })
                    typingTimers.set(timerKey, setTimeout(() => {
                        typingTimers.delete(timerKey)
                        t.typingActors?.delete(actor)
                        updateThreadRow(t)
                        if (current === t) {
                            renderHeader(t)
                            renderTypingBubble(t)
                            updateEnd()
                        }
                        syncTypingTicker()
                    }, 6000))
                } else {
                    t.typingActors.delete(actor)
                }
                updateThreadRow(t)
                if (current === t) {
                    renderHeader(t)
                    renderTypingBubble(t)
                    updateEnd()
                }
                syncTypingTicker()
            }
            return
        }
        if (cap === 'talk' || cap === 'group' || type.startsWith('talk.') || type.startsWith('group.')) {
            const tid = String(evt.target?.id || evt.payload?.thread_id || '')
            if (type === 'group.updated' && evt.payload?.action === 'files_updated') {
                if (current && isCommonsThread(current) && (!tid || current.threadId === tid)) {
                    if (!drawer.hidden) loadSharedFiles(current)
                    else current.sharedFilesLoaded = false
                }
                return
            }
            const evtMsgId = type === 'talk.message.created'
                ? String(evt.payload?.msg_id || evt.payload?.id || evt.payload?.message?.msg_id || evt.payload?.message?.id || '')
                : ''
            if (type === 'talk.message.created' && tid) {
                const existing = threads.get(tid)
                if (existing) {
                    if (existing.hidden) {
                        existing.hidden = false
                        drawList()
                    }
                    if (evt.actor_id && existing.typingActors instanceof Map && existing.typingActors.has(evt.actor_id)) {
                        const timerKey = `${tid}:${evt.actor_id}`
                        if (typingTimers.has(timerKey)) {
                            clearTimeout(typingTimers.get(timerKey))
                            typingTimers.delete(timerKey)
                        }
                        existing.typingActors.delete(evt.actor_id)
                        updateThreadRow(existing)
                        if (existing === current) {
                            renderHeader(existing)
                            renderTypingBubble(existing)
                            updateEnd()
                        }
                        syncTypingTicker()
                    }
                    // Skip redundant 100-message reload when this SSE event echoes a message already applied by deliver().
                    if (evtMsgId && existing.messages.some(m => m.id === evtMsgId)) {
                        return
                    }
                    if (existing === current && !nearEnd(feed) && !isMe(evt.actor_id)) {
                        existing.awayUnread = (existing.awayUnread || 0) + 1
                        updateEnd()
                    }
                }
            }
            scheduleEventRefresh(tid, evtMsgId)
        }
    }

    return {
        refresh, openDirect, pause, onEvent, hasThread, attachScreenshot, setCaptureShortcutAvailable, syncModelState,
        screenshot: () => app.shell?.screenshot?.(),
        asleep(ids) {
            sleeping = new Set(ids)
            for (const t of threads.values()) if (!t.group) updateThreadRow(t)
            if (current && !current.group) {
                renderHeader(current)
                syncStatusBanners(current)
                renderTypingBubble(current)
            }
        },
        syncRuntime({ asleep = [], approvals = {}, busy = {}, paused = [] } = {}) {
            sleeping = new Set(asleep || [])
            pausedPeers = new Set(paused || [])
            const nextApprovals = new Map()
            for (const [pid, listRows] of Object.entries(approvals || {})) {
                const cnt = Array.isArray(listRows) ? listRows.length : Number(listRows || 0)
                if (cnt > 0) nextApprovals.set(pid, cnt)
            }
            approvalCounts = nextApprovals
            const nextBusy = new Map()
            for (const [pid, chats] of Object.entries(busy || {})) {
                if (Array.isArray(chats) && chats.length) nextBusy.set(pid, new Set(chats))
            }
            busyChatsByPeer = nextBusy
            for (const t of threads.values()) {
                if (!t.group) {
                    t.busy = isPeerBusyElsewhere(t)
                    updateThreadRow(t)
                }
            }
            if (current) {
                renderHeader(current)
                syncStatusBanners(current)
                renderTypingBubble(current)
                updateEnd()
            }
            syncTypingTicker()
        },
        async reveal(hit) {
            const tid = hit?.thread_id || hit?.threadId
            let t = tid ? threads.get(tid) : null
            if (!t && hit?.room) {
                t = threads.get(hit.room)
                    || [...threads.values()].find(x => x.group && (x.threadId === hit.room || x.legacyRoomId === hit.room || x.id === hit.room))
            }
            if (!t && hit?.identity) {
                t = findThreadByPeer(hit.identity, hit.chat || 'main')
                    || ensure(hit.identity, false, label(byId(hit.identity) || { id: hit.identity }), hit.chat || 'main')
            }
            if (!t) return
            search.value = ''
            await select(t)
            if (hit.room || tid ? hit.id != null : hit.seq != null) {
                await locate(t, m => (hit.room || tid) ? m.id === hit.id : m.seq === hit.seq)
            }
        },
        stepThread(delta = 1) {
            const all = visibleThreads([...threads.values()], search.value)
            if (!all.length) return false
            const curIdx = all.indexOf(current)
            const nextIdx = curIdx < 0
                ? (delta > 0 ? 0 : all.length - 1)
                : (curIdx + delta + all.length) % all.length
            const target = all[nextIdx]
            if (!target || target === current) return false
            select(target)
            showCurrent()
            return true
        },
        openFind() {
            if (current) {
                searchHistory(current)
                return true
            }
            if (search) {
                search.focus()
                search.select?.()
                return true
            }
            return false
        },
        escape() {
            if (mention) { hideMentions(); return true }
            if (picked) { pick(null); return true }
            if (current?.quote) { current.quote = null; composeUI(); return true }
            if (!drawer.hidden) { openDetails(false); detail.focus(); return true }
            return false
        },
        nextUnread() {
            const all = visibleThreads([...threads.values()])
            const start = all.indexOf(current) + 1
            const nextThread = [...all.slice(start), ...all.slice(0, start)].find(t => unread(t) && !t.muted)
            if (nextThread) { search.value = ''; select(nextThread); showCurrent() }
        },
        async markAllRead() {
            const snapshots = []
            for (const t of threads.values()) {
                if (unread(t) > 0 || t.mention_me || t.mentioned || t.marked_unread || t.flagged) {
                    snapshots.push([t, {
                        unread: t.unread,
                        marked_unread: t.marked_unread,
                        flagged: t.flagged,
                        mention_me: t.mention_me,
                        mentioned: t.mentioned,
                    }])
                    t.unread = 0
                    t.marked_unread = false
                    t.flagged = false
                    t.mention_me = false
                    t.mentioned = false
                }
            }
            drawList()
            const res = await talkApi.read({ all: true })
            if (!res.ok) {
                for (const [t, prev] of snapshots) Object.assign(t, prev)
                drawList()
                report(res)
            }
        },
    }
}
