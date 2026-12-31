// The owner inbox. A DM maps to exactly one identity and chat. Rooms are
// shared Commons rooms; their presence list is not a membership ACL.
import { agent, post, talk as talkApi } from './api.js'
import { esc, tt, when } from './i18n.js'
import { icon } from './icons.js'
import { sharedCard, showSharedPreview } from './shared_preview.js'
import { previewQuery, sourceLabel } from './shared_preview_logic.js'
import { ask, confirm, menu, menuOpen, dialogOpen, copy, toast } from './ui.js'
import { sashHtml } from './sash.js'
import { renderAvatarHtml } from './avatars.js'
import { prefs } from './prefs.js'
import { renderMarkdown } from './markdown.js'
import { capture, connect } from './capture.js'
import { drop, keysOf, isStarted as keysStarted } from './keys.js'
import { REACTIONS, WAVE, isWave, isSticker, stickerFile, filePayload, pickExpression, mergedText, forwardDialog } from './talk_extras.js'
import { renderAttachments, isImageAttachment, attachmentUrl } from './attachments.js'
import { groupReactions, toggleReaction, highlightMentionsHtml, matchMentionTrigger, mentionCandidates } from './commons.js'
import { modelLabel } from './models.js'
import { roomAccess, roomPeople, roomWorkspaces, newTalkGroupDialog, addMembersDialog, updateRoom, canAdd, removable } from './room_access.js'
import { historyDialog } from './talk_history.js'
import {
    plain, directMessages, directPage, directStream, groupMessages, visibleThreads, unread, unreadTotal,
    newGroupPosts, mentionAtEnd, dispatch, confirmDelivery, directRoute, threadKey,
    formatLastMessagePreview, formatThreadSummary, groupAvatarMembers, canCreateGroup, buildThreadMenuSpec,
    projectServerThread, projectTalkMessages,
} from './talk_logic.js'

const btn = (command, glyph, title) => `<button type="button" class="tk-icon" data-tk="${command}" title="${esc(title)}" aria-label="${esc(title)}">${icon(glyph, 16)}</button>`
const report = r => toast(r.error || r.data?.error || tt('请求失败', 'Request failed'), { error: true, fix: r.fix })
const tile = (row, size) => `<span class="tk-face" style="width:${size}px;height:${size}px">${renderAvatarHtml(row, { size })}</span>`
const label = row => row.name || row.id
const last = a => a[a.length - 1]
const nearEnd = feed => feed.scrollHeight - feed.scrollTop - feed.clientHeight <= 48
const snippet = m => isWave(m) ? WAVE : m.task ? tt('[工作区]', '[Workspace]')
    : isSticker(m.files?.[0]) ? tt('[表情]', '[Sticker]')
    : m.files?.length ? (isImageAttachment(m.files[0]) ? tt('[图片]', '[Image]') : tt('[文件]', '[File]')) + ' ' + m.files[0].name
        : (plain(m.text) || (previewQuery('message', m) ? sourceLabel(m.source_ref) || tt('[共享文件]', '[Shared file]') : '')).slice(0, 120)

// Keep untouched rows mounted through refresh, including focus, selection and media.
function reconcile(parent, rows, html) {
    const old = new Map(Array.from(parent.children, el => [el.dataset.tkKey, el]))
    let here = parent.firstElementChild
    for (const row of rows) {
        const key = row.key
        let el = old.get(key)
        const markup = html(row)
        if (!el || el._tkMarkup !== markup) {
            const template = document.createElement('template')
            template.innerHTML = markup
            const next = template.content.firstElementChild
            next.dataset.tkKey = key
            next._tkMarkup = markup
            if (el) {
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
    const myId = () => app.me?.participant_id || ''
    const owner = () => app.me?.display_name || app.ownerProfile?.owner_name || tt('主人', 'Owner')
    const isMe = id => Boolean(id) && (myId() ? id === myId() : id === 'owner')
    const activeAgents = () => (app.identities || []).filter(i => i.id && !i.moved)
    const byId = id => activeAgents().find(i => i.id === id)
    const displayNameOf = (id, m) => (m?.mine || isMe(id)) ? owner() : m?.name || byId(id)?.name || id
    const nameOf = m => displayNameOf(m?.sender_id ?? m?.sender, m)
    const visible = () => host.getClientRects().length && !document.hidden
    let picked = null, sleeping = new Set()
    let current, refreshing, poll = 0, previousUnread, mention, ctrlSend = prefs.get('talk.ctrl', false)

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

    const ensure = (id, group, name, chat = 'main') => {
        const key = threadKey(id, group, chat)
        if (!threads.has(key)) {
            const saved = loadDraft(null, key)
            threads.set(key, {
                id, key, threadId: null, group, name, title: group ? name : '',
                peerId: group ? null : id,
                legacyPartnerId: group ? null : id,
                legacyChatId: group ? null : chat,
                legacyRoomId: group ? id : null,
                chat, messages: [], pending: [], members: [], memberIds: [], files: [],
                draft: saved.draft, reference: saved.reference,
                pinned: false, muted: false, hidden: false, marked_unread: false, flagged: false,
                mention_me: false, mentioned: false,
                time: 0, updated_ts: 0, preview: '', unread: 0, generation: 0, limit: 100,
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
          <div class="tk-search"><label>${icon('search', 14)}<input class="msg-search-input" type="search" aria-label="${tt('搜索会话','Search chats')}" placeholder="${tt('搜索','Search')}"></label>
          ${btn('create', 'plus', tt('发起群聊', 'New group'))}</div>
          <div class="tk-list"></div>
        </aside>
        ${sashHtml('side')}
        <main class="us-stage-card msg-main-wrap">
          <div class="tk-column">
            <header class="tk-head"><button class="msg-head-toggle" type="button" data-act="side-toggle" aria-label="${tt('展开侧栏','Show sidebar')}">${icon('sidebar',16)}</button><strong></strong><small></small>${btn('detail', 'more', tt('详情', 'Details'))}</header>
            <div class="tk-flow"><div class="tk-feed" tabindex="0" role="log"><button class="tk-older" hidden data-tk="older">${tt('更早消息','Older messages')}</button><div class="tk-rows"></div></div>
              <button data-tk="first" class="tk-first" hidden></button><button data-tk="end" class="tk-end" hidden></button>
            </div>
            <div class="tk-compose">
              <div class="tk-grip" role="separator" tabindex="0" aria-orientation="horizontal" aria-label="${tt('调整输入区', 'Resize composer')}"></div>
              <div class="tk-strip"></div>
              <div class="tk-tools">
                ${btn('emoji','smile',tt('表情','Emoji'))}
                ${btn('capture','cut',tt('截图','Screenshot') + ' · ' + keysOf('capture'))}
                ${btn('file','attach',tt('添加附件','Attach file'))}
                <input type="file" multiple hidden>
                ${btn('key','keyboard',tt('发送快捷键','Send shortcut'))}
              </div>
              <textarea class="msg-textarea" aria-label="${tt('输入消息','Message')}"></textarea>
              <button class="tk-send" data-tk="send">${tt('发送','Send')}</button>
              <div class="tk-mentions" hidden></div>
            </div>
            <div class="tk-picking" hidden></div>
          </div>
          <aside class="tk-drawer" role="dialog" aria-label="${tt('详情','Details')}" tabindex="-1" hidden></aside>
        </main>`
    const input = find('.msg-textarea'), search = find('.msg-search-input'), list = find('.tk-list')
    const feed = find('.tk-feed'), rows = find('.tk-rows'), drawer = find('.tk-drawer')
    const mentions = find('.tk-mentions'), files = find('[type=file]'), compose = find('.tk-compose')
    const first = find('.tk-first'), end = find('.tk-end'), strip = find('.tk-strip'), detail = find('[data-tk=detail]')
    const createBtn = find('[data-tk=create]')
    const updateCreateButton = () => {
        const allowed = canCreateGroup(app)
        if (createBtn) {
            createBtn.hidden = !allowed
            createBtn.disabled = !allowed
        }
    }
    updateCreateButton()
    host.addEventListener('error', e => {
        if (e.target.matches?.('.tk-face img')) e.target.parentElement.innerHTML = icon('user', 16)
    }, true)

    function thumb(t) {
        if (!t.group) return tile(byId(t.peerId || t.id) || t, 38)
        const people = groupAvatarMembers(t, myId())
        return `<span class="tk-grid">${people.length ? people.map(id => tile(byId(id) || { id }, people.length === 1 ? 26 : 18)).join('') : icon('chat', 19)}</span>`
    }

    function threadRow(t) {
        const n = unread(t)
        const summary = formatThreadSummary(t, { tt })
        const prefix = summary.badgeText
            ? `<em>${esc(summary.badgeText)} </em>`
            : (summary.countPrefix ? `${esc(summary.countPrefix)} ` : '')
        return `<button type="button" class="tk-thread${t.pinned ? ' tk-pin' : ''}" aria-current="${current === t}">
            <span class="tk-pic">${thumb(t)}${n && t.muted ? '<i></i>' : ''}</span>
            <span class="tk-summary">
              <span><b title="${esc(t.name)}">${esc(t.name)}</b><time>${esc(when(t.updated_ts ?? t.time, { age: true, brief: true }))}</time></span>
              <span><small>${prefix}${esc(summary.bodyText)}</small>
              ${t.muted ? `<span class="tk-muted" role="img" aria-label="${tt('已静音','Muted')}">${icon('mute', 13)}</span>` : n ? `<em class="tk-count">${n > 99 ? '99+' : n}</em>` : ''}</span>
            </span></button>`
    }

    function drawList() {
        const all = [...threads.values()], sorted = visibleThreads(all, search.value)
        reconcile(list, sorted, threadRow)
        list.dataset.empty = tt('没有会话', 'No conversations')
        const total = unreadTotal(all)
        if (total !== previousUnread) { previousUnread = total; onUnread(total) }
    }

    const named = text => text.replace(/@([\w-]+)/g, (all, id) => isMe(id) ? '@' + owner() : byId(id)?.name ? '@' + byId(id).name : all)
    // Tools, thinking and other records never come here: only what was said (talk_logic.js).
    function body(m) {
        if (!m.text) return ''
        const text = current.group ? named(m.text) : m.text
        const html = m.mine ? esc(text) : renderMarkdown(text)
        return `<div class="tk-bubble${m.mine ? '' : ' md'}">${current.group ? highlightMentionsHtml(html) : html}</div>`
    }

    function messageHtml({ message: m, date, divider, joined, notice, picking, checked }) {
        const t = current
        const head = (date ? `<time>${esc(date)}</time>` : '') + (divider ? `<div class="tk-divider">${tt('以下为新消息','New messages')}</div>` : '')
        if (notice) return `<div class="tk-entry tk-notice">${head}<p>${tt('你撤回了一条消息','You recalled a message')}${notice.text ? `<button data-tk="reedit">${tt('重新编辑','Edit again')}</button>` : ''}</p></div>`
        const at = `data-message="${esc(m.id)}" data-time="${esc(m.time ?? '')}"`
        if (isWave(m)) return `<div class="tk-entry tk-notice" ${at}>${head}<p>${esc(m.mine
            ? t.group ? tt('你向大家挥了挥手','You waved to everyone') : tt(`你向${t.name}挥了挥手`,`You waved to ${t.name}`)
            : tt(`${nameOf(m)}向你挥了挥手`,`${nameOf(m)} waved to you`))}</p></div>`
        const who = nameOf(m)
        const av = joined ? '' : m.mine ? `<span class="tk-owner">${esc([...owner()][0])}</span>` : tile(byId(m.sender) || { id: m.sender, name: m.name }, 34)
        const sticker = isSticker(m.files?.[0]) && m.files.length === 1 && !m.text
        const { imagesHtml, filesHtml } = sticker ? { imagesHtml:`<img class="tk-sticker" src="${esc(attachmentUrl(m.files[0],{ identity:t.id, chat:t.chat }))}" alt="${tt('表情','Sticker')}">`, filesHtml:'' }
            : renderAttachments(m.files, 'message', { identity: t.id, chat: t.chat })
        const reply = m.reply_preview || (m.reply_to && t.messages.find(r => r.id === m.reply_to))
        const quote = reply ? `<button data-tk="quote" data-ref="${esc(m.reply_to)}" class="tk-quote">${esc(nameOf(reply))} · ${esc((reply.text || reply.excerpt || '').slice(0,96))}</button>` : ''
        const senderName = id => isMe(id) ? owner() : byId(id)?.name || id
        const reactions = groupReactions(m.reactions).map(g => `<button class="tk-reaction${g.mine ? ' mine' : ''}" aria-pressed="${g.mine}" title="${esc(g.senders.map(senderName).join('、'))}" data-reaction="${esc(g.reaction)}">${esc(g.reaction)}${g.count > 1 ? ` ${g.count}` : ''}</button>`).join('')
        const stamp = m.time ? new Date(m.time * 1000).toLocaleString() : ''
        const moment = m.source_moment_id ? `<small class="tk-quote" data-source-moment="${esc(m.source_moment_id)}">${tt('来自动态','From Moments')}${m.moment_excerpt ? ` · ${esc(m.moment_excerpt)}` : ''}</small>` : ''
        return `<div class="tk-entry${joined ? ' tk-joined' : ''}${picking ? ' tk-pickable' : ''}" ${at}${picking ? ` role="checkbox" tabindex="0" aria-checked="${checked}"` : ''}>
            ${head}
            <div class="tk-turn${m.mine ? ' tk-mine' : ''}">
              ${picking ? `<span class="tk-check">${checked ? icon('check',12) : ''}</span>` : ''}
              <span class="tk-author" data-sender="${esc(m.sender)}" title="${esc(stamp ? who + ' · ' + stamp : who)}">${av}</span>
              <div class="tk-content">${t.group && !m.mine && !joined ? `<small>${esc(who)}</small>` : ''}
                ${moment}${quote}${body(m)}
                ${imagesHtml}${filesHtml}
                ${sharedCard('message', m)}
                ${m.task ? `<button class="tk-task" data-tk="task">${icon('folder',15)}${esc(m.task.title || tt('工作区','Workspace'))}${icon('right',12)}</button>` : ''}
                ${reactions ? `<div class="tk-reactions">${reactions}</div>` : ''}
              </div>
              ${m.failed ? btn('retry','retry',tt('重试','Retry')) : m.client && m.pending ? icon('clock',13) : ''}
            </div></div>`
    }

    function drawFlow({ reset = false, older = false } = {}) {
        const t = current
        find('.tk-column').hidden = !t
        if (!t) { rows.replaceChildren(); return }
        find('.tk-head strong').textContent = find('.tk-head strong').title = t.name
        find('.tk-head small').textContent = t.error ? tt('加载失败 · 点击重试','Unable to load · Retry') :
            t.group ? t.members.length ? tt(`${t.members.length} 人`,`${t.members.length} members`) : '' : t.live ? tt('正在输入…','Typing…') :
                t.busy ? tt('专注中','Busy') : sleeping.has(t.id) ? tt('睡眠中','Asleep') : t.status || ''
        const follow = nearEnd(feed)
        const anchor = !reset && !follow && [...rows.children].find(e => e.getBoundingClientRect().bottom > feed.getBoundingClientRect().top)
        const offset = anchor && anchor.getBoundingClientRect().top
        find('.tk-older').hidden = !t.more
        const data = [...t.messages, ...t.pending]
        const model = data.map((m,i) => {
            const before = data[i-1], divider = m.id === t.divider
            const date = m.time && (!i || m.time - before.time > 300) ? when(m.time) : ''
            return { key: m.id, message: m, divider, date,
                joined: !!before && !date && !divider && !isWave(before) && before.sender === m.sender && before.mine === m.mine,
                picking: !!picked && !m.pending && !isWave(m), checked: !!picked?.has(m.id) }
        })
        if (t.recalled) model.push({ key:'recalled', notice:t.recalled, message:{} })
        reconcile(rows, model, messageHtml)
        rows.dataset.empty = t.ready ? tt('暂无消息', 'No messages') : ''
        if (reset && t.divider) jump(t.divider)
        else if (reset || (!older && follow)) feed.scrollTop = feed.scrollHeight
        else if (anchor?.isConnected) feed.scrollTop += anchor.getBoundingClientRect().top - offset
        if (reset) {
            first.hidden = !t.divider
            first.textContent = '↑ ' + (t.hadMention ? tt('有人@你','Mention') : tt(t.startCount+' 条新消息', t.startCount+' new'))
        }
        updateEnd()
        if (!drawer.hidden) details()
    }

    function jump(id) {
        const el = [...rows.children].find(x => x.dataset.message === id)
        if (!el) return
        feed.scrollTop += el.getBoundingClientRect().top - feed.getBoundingClientRect().top - 8
        el.animate?.([{ opacity:.3 }, { opacity:1 }], { duration:450 })
    }
    // A message that was found or quoted may be older than what is loaded: earlier pages are read until it is here.
    async function locate(t, same) {
        while (t === current) {
            const found = t.messages.find(same)
            if (found) return jump(found.id)
            if (!t.more) return toast(tt('这条消息已不在', 'This message is gone'))
            t.limit += 200
            await load(t, null, true)
            if (t.error) return
        }
    }
    function updateEnd() {
        end.hidden = nearEnd(feed)
        const n = current?.unread
        const label = n ? tt(n + ' 条新消息', n + ' new') : ''
        if (end._tkLabel === label) return
        end._tkLabel = label
        end.innerHTML = icon('latest',16) + label
        end.classList.toggle('tk-new', !!n)
        end.setAttribute('aria-label', label || tt('回到底部','Latest'))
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
        const through = last(t.messages)?.seq
        if (through != null) t.seen = through
        t.marked_unread = false
        t.flagged = false
        t.mention_me = false
        t.mentioned = false
        t.unread = 0
        drawList()
        if (t.threadId && hadUnread) {
            const res = await talkApi.read({ thread_id: t.threadId })
            if (!res.ok) {
                Object.assign(t, prev)
                drawList()
                report(res)
                return
            }
        }
        if (!t.group && t.legacyPartnerId && hadUnread && through != null && through === t.lastUnread) {
            post('/api/agent/opened', { identity: t.id, chat: t.chat, through }).then(r => { if (!r.ok) report(r) })
        }
    }

    const stream = directStream((id,chat,after) => agent.chatStream(id,chat,after,{ dialogue:1 }),(t,data) => {
        if (t !== current || !visible()) return stream.pause()
        if (!data.records.length && !!data.live === t.live && !!data.busy === t.busy) return
        const page = directPage(t,data)
        t.cursor = page.cursor
        showMessages(t,data,page.messages,false)
    })

    async function load(t, supplied, older = false) {
        const token = ++t.generation
        const requestedAt = t.cursor || 0
        const useLegacyCommons = Boolean(t.group && t.legacyRoomId)
        const useLegacyChat = Boolean(!t.group && t.legacyPartnerId)

        if (t.threadId && !useLegacyCommons && !useLegacyChat) {
            const data = await talkApi.messages(t.threadId, { limit: t.limit })
            if (t.generation !== token || threads.get(t.key) !== t) return
            const listItems = data?.items || data?.messages
            if (!Array.isArray(listItems)) {
                t.error = true
                if (current === t) drawFlow()
                return
            }
            t.error = false
            t.ready = true
            t.more = Boolean(data.has_more)
            const messages = projectTalkMessages(listItems, { myId: myId(), tt })
            showMessages(t, data, messages, older, { fromTalkApi: true })
            return
        }

        const data = supplied || await (t.group
            ? agent.commons(t.legacyRoomId || t.id, { limit: t.limit })
            : agent.chat(t.id, t.chat, 0, { limit: t.limit, dialogue: 1 }))
        if (t.generation !== token || threads.get(t.key) !== t) return
        const page = !t.group && data?.chat === t.chat && Array.isArray(data.records) && directPage(t, data, requestedAt)
        let messages = t.group ? groupMessages(data, t.legacyRoomId || t.id) : page?.messages

        const hasPlatformMsg = Boolean(t.threadId && t.lastMessage && !t.lastMessage.legacy)
        if (t.threadId && (!messages || hasPlatformMsg)) {
            const talkData = await talkApi.messages(t.threadId, { limit: t.limit })
            if (t.generation !== token || threads.get(t.key) !== t) return
            const talkItems = talkData?.items || talkData?.messages
            if (Array.isArray(talkItems)) {
                const talkMsgs = projectTalkMessages(talkItems, { myId: myId(), tt })
                if (!messages) {
                    t.error = false
                    t.ready = true
                    t.more = Boolean(talkData.has_more)
                    showMessages(t, talkData, talkMsgs, older, { fromTalkApi: true })
                    return
                }
                const existingIds = new Set(messages.map(m => m.id))
                const extra = talkMsgs.filter(m => !m.legacy && !existingIds.has(m.id))
                if (extra.length) {
                    messages = [...messages, ...extra].sort((a, b) => (a.time || 0) - (b.time || 0))
                }
            }
        }

        if (!messages) {
            t.error = true
            if (current === t) drawFlow()
            return
        }
        t.error = false
        t.ready = true
        t.more = t.group ? messages.length < (t.count || 0) : Boolean(page?.more)
        if (!t.group && page) {
            if (t === current && page.cursor < requestedAt) stream.pause()
            t.cursor = page.cursor
            if (t === current && visible() && typeof EventSource === 'function') stream.watch(t)
        }
        if (t.group && data) {
            t.access = roomAccess(data, t.legacyRoomId || t.id)
            const people = roomPeople(data, activeAgents())
            if (people.length) t.members = people
        }
        showMessages(t, data || {}, messages, older, { fromTalkApi: false })
    }

    function showMessages(t, data, messages, older, { fromTalkApi = false } = {}) {
        t.live = !!data.live
        t.busy = !!data.busy
        t.lastUnread = data.meta?.last_unread_seq
        t.messages = messages
        if (t.recalled && last(messages)?.time > t.recalled.time) t.recalled = null
        t.pending = t.pending.filter(item => !messages.some(m => m.mine && (m.client === item.client || m.id === item.serverId)))
        const tail = last(messages)
        if (tail && (!t.threadId || Number(tail.time || 0) > Number(t.updated_ts || 0))) {
            t.time = tail.time || t.time || 0
            t.updated_ts = Math.max(Number(t.updated_ts || 0), Number(tail.time || 0))
            t.preview = fromTalkApi
                ? formatLastMessagePreview(tail, { nameOf: displayNameOf, isGroup: t.group, myId: myId(), tt })
                : (t.group ? (tail.mine || isWave(tail) ? '' : nameOf(tail) + tt('：', ': ')) + named(snippet(tail)) : snippet(tail))
        }
        // Only fall back to local unread math when this thread is not backed by /api/talk/*
        if (!t.threadId) {
            if (t.seen == null) {
                const n = data.meta?.unread || 0
                const firstReply = messages.filter(m => !m.mine).slice(-n)[0]
                t.seen = n && firstReply ? firstReply.seq - 1 : tail?.seq || 0
            }
            const fresh = newGroupPosts(messages, t.seen)
            t.unread = fresh.length
            t.mention_me = t.mentioned = false
        }
        if (t === current) {
            const follow = visible() && nearEnd(feed)
            drawFlow({ older })
            if (follow && unread(t) > 0 && !older && !t.marked_unread) mark(t)
        }
        if (poll) drawList()
    }

    // `chats`: the partners whose conversations moved, null for all; `rooms`: whether any room did.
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
                    const nextLastId = t.lastMessage?.msg_id || t.lastMessage?.id || ''
                    if (t.updated_ts !== prevUpdated || nextLastId !== prevLastId || (eventThreads && eventThreads.has(tid))) {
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
            if (!current.ready || currentChanged || (pulseHit && !stream.watching(current))) {
                await load(current)
            }
        }
    }

    // What moves while a read is on its way is read once after it.
    let next = null
    function refresh(changed = everything) {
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
        if (t !== current) stream.pause()
        openDetails(false)
        hideMentions()
        pick(null)
        current = t
        find('.msg-main-wrap').toggleAttribute('data-open', !!t)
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
            t.startCount = unread(t)
            t.hadMention = Boolean(t.mention_me || t.mentioned)
            t.divider = unread(t) ? newGroupPosts(t.messages, t.seen || 0)[0]?.id : null
            if (visible() && (unread(t) > 0 || t.mention_me || t.mentioned || t.marked_unread || t.flagged)) {
                mark(t)
            }
            composeUI()
        }
        drawList()
        drawFlow({ reset: true })
        if (t) return load(t)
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
        if (visible() && current && unread(current) > 0 && !current.marked_unread && nearEnd(feed)) {
            mark(current)
            drawList()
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
    // The first room is the host's own and stays.
    const deletable = t => t.group && t.access?.can_manage && t.id !== 'lounge'
    async function clear(t) {
        if (!await confirm({ title:tt(`清空与${t.name}的聊天记录？`,`Clear the history with ${t.name}?`), text:tt('双方的记录都会删除，不能恢复。','It is removed for both of you and cannot be restored.'), yes:tt('清空','Clear'), danger:true })) return
        if (await rewind(t)) { t.recalled = null; load(t) }
    }
    async function removeRoom(t) {
        if (!await confirm({ title:tt(`删除 ${t.name}？`,`Delete ${t.name}?`), text:tt('消息和文件会一起删除，不能恢复。','Its messages are deleted and cannot be restored.'), yes:tt('删除','Delete'), danger:true })) return
        const res = await agent.commonsAct('delete_room', { room:t.id })
        if (!res.ok) return report(res)
        threads.delete(t.key)
        if (t === current) select(visibleThreads([...threads.values()])[0])
        refresh()
    }
    // Takes the conversation back to before record `seq` (none: to its beginning), for the partner too.
    async function rewind(t, seq) {
        const res = await agent.chatsAct(t.id, seq == null ? 'clear' : 'rewind', t.chat, { seq })
        if (!res.ok) { report(res); return false }
        // Taking back stops the turn at work and holds the queue: what is said next is answered again.
        await agent.queueAct(t.id, t.chat, 'resume')
        t.cursor = 0
        return true
    }
    async function recall(t, m) {
        if (t.group) {
            const res = await agent.commonsAct('delete_message', { room:t.id, message_id:m.id })
            if (!res.ok) return report(res)
        } else {
            const after = t.messages.filter(x => x.seq > m.seq).length
            if (after && !await confirm({ title:tt('撤回这条消息？','Recall this message?'), text:tt(`之后的 ${after} 条消息会一起撤回，不能恢复。`,`The ${after} after it go too and cannot be restored.`), yes:tt('撤回','Recall'), danger:true })) return
            if (!await rewind(t, m.seq)) return
        }
        t.recalled = { text:m.text, time:Date.now() / 1000 }
        await load(t)
    }

    function pick(ids) {
        if (!ids && !picked) return
        picked = ids
        compose.hidden = !!picked
        find('.tk-picking').hidden = !picked
        if (current) drawPicking()
    }
    const chosen = () => current.messages.filter(m => picked.has(m.id))
    function drawPicking() {
        drawFlow()
        if (!picked) return
        const some = chosen(), t = current
        find('.tk-picking').innerHTML = `<b>${tt(`已选 ${some.length} 条`,`${some.length} selected`)}</b>
            <button class="btn quiet" data-tk="pick-forward" ${some.length ? '' : 'disabled'}>${icon('forward',14)}${tt('转发','Forward')}</button>
            <button class="btn quiet" data-tk="pick-copy" ${some.length ? '' : 'disabled'}>${icon('copy',14)}${tt('复制','Copy')}</button>
            ${t.group ? `<button class="btn quiet" data-tk="pick-delete" ${some.length && some.every(m => m.mine) ? '' : 'disabled'}>${icon('trash',14)}${tt('删除','Delete')}</button>` : ''}
            <button class="btn quiet" data-tk="pick-close">${tt('取消','Cancel')}</button>`
    }
    function togglePicked(id) {
        if (!picked.delete(id)) picked.add(id)
        drawPicking()
    }

    async function forward(t, messages) {
        const answer = await forwardDialog({
            threads:visibleThreads([...threads.values()]), count:messages.length, picture:x => thumb(x),
            textOnly:messages.some(m => m.files?.length),
        })
        if (!answer) return
        pick(null)
        const sent = await Promise.all(answer.targets.map(async to => {
            const files = async m => {
                const ids = []
                for (const f of m.files || []) {
                    const r = await fetch(attachmentUrl(f,{ identity:t.id, chat:t.chat }))
                    if (!r.ok) throw new Error(tt(`无法读取 ${f.name}`,`Unable to read ${f.name}`))
                    const res = await agent.attach(to.id, to.chat, await filePayload(new File([await r.blob()], f.name, { type:f.mime || f.type || '' })))
                    if (!res.ok) throw res
                    ids.push(res.data)
                }
                return ids
            }
            const parts = answer.merged ? [{ text:mergedText(messages, nameOf), files:(await Promise.all(messages.map(files))).flat() }]
                : await Promise.all(messages.map(async m => ({ text:m.text || '', files:await files(m) })))
            if (answer.note) parts.push({ text:answer.note, files:[] })
            for (const part of parts) {
                const res = await dispatch(agent, to, { ...part, client:crypto.randomUUID() }, owner())
                if (!res.ok || res.data?.error) throw res.ok ? res.data : res
            }
        }).map(p => p.then(() => true, e => { report({ error:e.error || e.message, fix:e.fix }); return false })))
        if (sent.every(Boolean)) toast(tt('已转发','Forwarded'))
        refresh()
    }

    // Sends `item` ({text, files}) as a message of its own, beside what is being written.
    function postNow(t, item) {
        const client = crypto.randomUUID()
        const m = { id:'pending:' + client, mine:true, sender:'owner', pending:true, client, text:'', files:[], time:Date.now() / 1000, ...item }
        t.pending.push(m)
        return deliver(t, m)
    }
    async function sendSticker(t, id) {
        try {
            const res = await agent.attach(t.id, t.chat, await filePayload(await stickerFile(id)))
            if (!res.ok) return report(res)
            await postNow(t, { files:[res.data] })
        } catch (e) { report({ error:e.message }) }
    }
    const wave = t => postNow(t, { text:WAVE })
    function screenshot() {
        const t = current
        // From another program, by the shortcut: to copy, not into the chat behind it.
        return capture({ insert:t && !t.group && visible() && document.hasFocus() ? file => upload(t,[file]) : undefined })
    }
    connect(screenshot, () => {
        drop('capture')
        find('[data-tk=capture]').title = find('[data-tk=capture]').ariaLabel = tt('截图', 'Screenshot')
    })

    function composeUI() {
        const t = current
        find('[data-tk=file]').hidden = find('[data-tk=capture]').hidden = t.group
        input.placeholder = ctrlSend ? tt('输入消息，Ctrl+Enter 发送','Message, Ctrl+Enter to send') : tt('输入消息，Enter 发送，Shift+Enter 换行','Message, Enter to send, Shift+Enter for newline')
        strip.innerHTML = (t.reference ? `<button data-tk="unreference">${tt('来自动态','From Moments')} · ${esc((t.reference.moment_excerpt || t.reference.source_moment_id).slice(0,96))}${icon('close',11)}</button>` : '')
            + (t.quote ? `<button data-tk="unquote">${icon('reply',12)}${esc(t.quote.text.slice(0,96))}${icon('close',11)}</button>` : '')
            + t.files.map((f,i) => `<button data-drop="${i}">${icon(isImageAttachment(f) ? 'image' : 'file',12)}${esc(f.name)}${icon('close',11)}</button>`).join('')
        find('.tk-send').disabled = !!t.uploading || (!input.value.trim() && !t.files.length)
    }
    function edited() {
        current.draft = input.value
        saveDraft(current)
        composeUI()
        drawList()
    }
    function hideMentions() {
        mentions.hidden = true
        mention = null
    }
    function insert(text) {
        input.setRangeText(text,input.selectionStart,input.selectionEnd,'end')
        input.focus()
        edited()
    }
    function choose(index) {
        const { range, items } = mention
        input.setSelectionRange(range.start,range.end)
        insert('@' + items[index].id + ' ')
        hideMentions()
    }
    function searchMentions() {
        hideMentions()
        if (!current?.group) return
        const range = matchMentionTrigger(input.value,input.selectionStart)
        if (!range) return
        const items = mentionCandidates({ identities:[] }, { members:current.members }, range.query)
        if (!items.length) return
        mention = { range, items, index:0 }
        mentions.innerHTML = items.map((m,i) => `<button data-mention="${i}" aria-selected="${!i}">${esc(m.label)}${items.some(x => x !== m && x.label === m.label) ? ` · @${esc(m.id)}` : ''}</button>`).join('')
        mentions.hidden = false
    }
    mentions.onmousedown = e => e.preventDefault()
    mentions.onclick = e => { if (e.target.dataset.mention) choose(+e.target.dataset.mention) }
    input.oninput = () => { edited(); searchMentions() }
    input.onblur = hideMentions
    input.onclick = searchMentions
    input.onkeydown = e => {
        if (e.isComposing) return
        if (mention) {
            if (e.key === 'Escape') {
                if (menuOpen()) return
                e.preventDefault()
                e.stopPropagation()
                hideMentions()
                return
            }
            if (e.key === 'Tab' || e.key === 'Enter') { e.preventDefault(); choose(mention.index); return }
            if (['ArrowDown','ArrowUp'].includes(e.key)) {
                e.preventDefault()
                const n = mention.items.length
                mention.index = (mention.index + n + (e.key === 'ArrowUp' ? -1 : 1)) % n
                Array.from(mentions.children).forEach((el,i) => el.setAttribute('aria-selected', i === mention.index))
                mentions.children[mention.index].scrollIntoView({ block:'nearest' })
                return
            }
            if (e.key.startsWith('Arrow')) hideMentions()
        }
        if (current?.group && e.key === 'Backspace' && input.selectionStart === input.selectionEnd) {
            const start = mentionAtEnd(input.value,input.selectionStart,['all',...current.members.map(m => m.id)])
            if (start != null) {
                e.preventDefault()
                input.setSelectionRange(start,input.selectionStart)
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
        if (!t || t.group) return
        t.uploading = (t.uploading || 0) + 1
        composeUI()
        try {
            for (const file of selection) {
                const res = await agent.attach(t.id,t.chat,await filePayload(file))
                if (res.ok && res.data?.id) t.files.push(res.data)
                else report(res)
            }
        } catch (e) { report(e) }
        finally { t.uploading--; if (current === t) composeUI() }
    }
    files.onchange = () => { upload(current,[...files.files]); files.value = '' }
    compose.ondragover = e => { if (e.dataTransfer.types.includes('Files')) e.preventDefault() }
    compose.ondrop = e => {
        if (!e.dataTransfer.files.length) return
        e.preventDefault()
        e.stopPropagation()
        if (current.group) toast(tt('共享群聊只支持文字','Shared rooms support text only'))
        else upload(current,[...e.dataTransfer.files])
    }
    input.onpaste = e => {
        if (e.clipboardData.files.length) {
            e.preventDefault()
            e.stopPropagation()
            if (current.group) toast(tt('共享群聊只支持文字','Shared rooms support text only'))
            else upload(current,[...e.clipboardData.files])
        }
    }
    async function deliver(t, m) {
        m.failed = false
        if (t === current) { drawFlow(); feed.scrollTop = feed.scrollHeight }
        const useTalkSend = Boolean(t.threadId && ((t.group && !t.legacyRoomId) || (!t.group && !t.legacyPartnerId)))
        const res = useTalkSend
            ? await post('/api/talk/send', {
                thread_id: t.threadId,
                kind: 'text',
                text: m.text,
                ...(m.reply_to ? { reply_to_id: m.reply_to } : {}),
            })
            : await dispatch(agent, t, m, owner())
        if (!res.ok || res.data?.ok === false || res.data?.error || (t.group && !useTalkSend && !res.data?.message?.id)) {
            m.failed = true
            report(res)
            if (t === current) drawFlow()
            return
        }
        confirmDelivery(t, m, res.data)
        if (t === current) drawFlow()
        await load(t)
    }
    function send() {
        const t = current
        if (find('.tk-send').disabled || !t) return
        const client = crypto.randomUUID()
        const quote = t.quote && (!t.group || t.quote.partial) ? '> ' + t.quote.text.split('\n').join('\n> ') + '\n\n' : ''
        const m = {
            id:'pending:' + client, mine:true, sender:'owner', pending:true, client,
            text:quote + input.value.trim(), time:Date.now()/1000, files:t.files,
            reply_to:t.group && t.quote?.id,
            source_moment_id:t.reference?.source_moment_id, moment_excerpt:t.reference?.moment_excerpt,
        }
        t.pending.push(m)
        t.files = []
        t.quote = t.reference = null
        input.value = ''
        hideMentions()
        edited()
        input.focus()
        deliver(t,m)
    }

    function details() {
        const t = current, bot = byId(t.id), workspace = t.access?.workspace
        const go = (command, glyph, name, value = '', attrs = '') => `<button type="button" class="tk-go" data-tk="${command}" ${attrs}>${icon(glyph,15)}<span>${name}</span><em>${esc(value)}</em></button>`
        const key = (command, glyph, name, on) => `<button type="button" data-tk="${command}"${on == null ? '' : ` aria-pressed="${!!on}"`}>${icon(glyph,16)}<span>${name}</span></button>`
        const kinds = (t.group ? [['link','link',tt('链接','Links')]]
            : [['image','image',tt('图片','Images')],['file','file',tt('文件','Files')],['link','link',tt('链接','Links')]])
            .map(([kind,glyph,name]) => go('history',glyph,name,'',`data-kind="${kind}"`)).join('')
        const inside = t.group ? t.members : [], out = new Set(removable(t.access))
        const member = p => {
            const me = isMe(p.id), row = byId(p.id) || p, name = me ? owner() : label(p)
            return `<li><button type="button"${me ? ' disabled' : ` data-person="${esc(p.id)}"`}>${me ? `<span class="tk-owner">${esc([...name][0])}</span>` : tile(row,28)}<span title="${esc(name)}">${esc(name)}</span></button>
                ${out.has(p.id) ? `<button type="button" class="tk-icon" data-expel="${esc(p.id)}" aria-label="${tt('移出','Remove')} ${esc(name)}">${icon('close',11)}</button>` : ''}</li>`
        }
        const about = t.group ? tt(`${inside.length} 人`,`${inside.length} members`) : bot ? modelLabel({ provider:bot.model_provider, model:bot.model, model_name:bot.model_name }) : ''
        const rename = t.group && t.access && t.access.can_manage !== false
        const parts = [
            `<div class="tk-card">${t.group ? `<span class="tk-pic">${thumb(t)}</span>` : tile(bot || t,56)}
              <div><strong title="${esc(t.name)}">${esc(t.name)}</strong><small>${esc(about)}</small></div>
              ${rename ? btn('rename','edit',tt('重命名','Rename')) : ''}</div>
             <div class="tk-keys">${key('history','search',tt('搜索','Search'))}${key('mute','mute',tt('静音','Mute'),t.muted)}${key('pin','pin',tt('置顶','Pin'),t.pinned)}${t.group ? '' : key('workspace','folder',tt('工作区','Workspace'))}</div>`,
            kinds + (t.group ? t.access?.can_manage ? go('bind','folder',tt('工作区','Workspace'),app.life?.places?.find(p => p.id === workspace)?.title || workspace || tt('未绑定','Not linked')) : ''
                : go('profile','user',tt('档案','Profile')) + (canCreateGroup(app) ? go('invite','userPlus',tt('发起群聊','New group')) : '')),
            t.group ? `<header><span>${tt('成员','Members')}</span>${canAdd(t.access) ? btn('invite','plus',tt('添加成员','Add members')) : ''}</header><ul>${inside.map(member).join('')}</ul>` : '',
            !t.group ? go('clear','trash',tt('清空对话','Clear chat'),'',t.messages.length ? '' : 'disabled')
                : deletable(t) ? go('delete-room','trash',tt('删除群聊','Delete room')) : '',
        ]
        const content = parts.filter(Boolean).map(p => `<section>${p}</section>`).join('')
        if (drawer._tkMarkup === content) return
        const held = drawer.contains(document.activeElement) && document.activeElement.dataset.tk
        drawer.innerHTML = drawer._tkMarkup = content
        if (held) drawer.querySelector(`[data-tk="${held}"]`)?.focus({ preventScroll:true })
    }
    // Over the conversation, and gone with the next click elsewhere or Esc.
    let watching
    function openDetails(open) {
        if (open === !drawer.hidden) return
        drawer.hidden = !open
        detail.setAttribute('aria-expanded', open)
        watching?.abort()
        if (!open) return
        details()
        drawer.scrollTop = 0
        drawer.focus({ preventScroll:true })
        watching = new AbortController()
        const options = { capture:true, signal:watching.signal }
        document.addEventListener('pointerdown', e => {
            if (!menuOpen() && !dialogOpen() && !drawer.contains(e.target) && !detail.contains(e.target)) openDetails(false)
        }, options)
        document.addEventListener('keydown', e => {
            if (e.key !== 'Escape' || e.isComposing || menuOpen() || dialogOpen() || keysStarted()) return
            e.preventDefault()
            e.stopPropagation()
            openDetails(false)
            detail.focus()
        }, options)
    }
    function searchHistory(t, kind) {
        historyDialog({
            group:t.group, kind,
            load:async () => {
                const data = await (t.group ? agent.commons(t.id, { limit:100000 })
                    : agent.chat(t.id, t.chat, 0, { limit:0, dialogue:1 }))
                const rows = t.group ? groupMessages(data,t.id) : Array.isArray(data?.records) ? directMessages(data.records,t.id) : null
                return rows && rows.filter(m => !isWave(m))
            },
            row:m => ({ face:m.mine ? `<span class="tk-face tk-owner">${esc([...owner()][0])}</span>` : tile(byId(m.sender) || { id:m.sender, name:m.name },34),
                name:nameOf(m), time:when(m.time), text:m.text ? named(plain(m.text)) : snippet(m) }),
            picture:f => attachmentUrl(f,{ identity:t.id, chat:t.chat }),
            onPick:async id => {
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
    async function bind(t, workspace) {
        try { await updateRoom(agent, t.id, 'set_room_workspace', workspace) }
        catch (e) { report({ error:e.message }) }
        load(t)
    }

    async function expel(t, id) {
        const name = label(byId(id) || { id })
        if (!await confirm({ title:tt(`移出${name}？`,`Remove ${name}?`), yes:tt('移出','Remove'), danger:true })) return
        try { await updateRoom(agent, t.id, 'remove_room_member', id) }
        catch (e) { report({ error:e.message }) }
        load(t)
    }

    async function roomName(t) {
        if (!t.group || t.access?.can_manage === false) return
        const name = await ask({
            title:tt('群聊名称','Group name'),
            label:tt('名称','Name'),
            value:t.name.slice(1),
        })
        if (!name) return
        const res = await agent.commonsAct('rename_room', { room:t.id, title:name })
        if (!res.ok || res.data?.room?.id !== t.id) return report(res)
        t.name = '#' + res.data.room.title
        drawList()
        if (current === t) drawFlow()
        refresh()
    }
    async function react(t,m,token) {
        if (!m || m.pending) return
        if (!t.group) {
            const mine = groupReactions(m.reactions).some(g => g.reaction === token && g.mine)
            const res = await post('/api/agent/react', { identity:t.id, chat:t.chat, seq:m.seq, reaction:token, active:!mine })
            return res.ok ? load(t) : report(res)
        }
        const error = await toggleReaction(t.id,m,token,agent.commonsAct,() => load(t))
        if (error) toast(error,{ error:true })
    }
    const personActions = id => {
        const row = byId(id)
        return [
            current.group && { label:'@' + id, run:() => insert('@' + id + ' ') },
            row && current.group && { label:tt('发消息','Message'), run:() => openDirect(id) },
            row && !current.group && { label:tt('挥挥手','Wave'), run:() => wave(current) },
            row && { label:tt('查看伙伴档案','View profile'), run:() => openProfile(id) },
            row && { label:tt('在工作区打开','Open in workspace'), run:() => openWork(id,'main') },
        ].filter(Boolean)
    }
    function messageActions(t,m,node) {
        const selection = window.getSelection()
        const selected = selection && node.contains(selection.anchorNode) && node.contains(selection.focusNode) ? selection.toString() : ''
        const text = selected || m.text
        const quoted = () => { t.quote = { id:m.id, text:text || snippet(m), partial:!!selected }; composeUI(); input.focus() }
        return [
            ...(m.pending ? [] : REACTIONS.map(token => ({ label:token,run:() => react(t,m,token) }))),
            text && { label:selected ? tt('复制选中','Copy selection') : tt('复制','Copy'), icon:'copy',run:() => copy(text) },
            { label:selected ? tt('引用选中片段','Quote selection') : tt('引用回复','Reply'), icon:'reply',run:quoted },
            !m.pending && { label:tt('转发','Forward'), icon:'forward', run:() => forward(t,[m]) },
            !m.pending && { label:tt('多选','Select'), icon:'select', run:() => pick(new Set([m.id])) },
            m.mine && !m.pending && { label:tt('撤回','Recall'), icon:'rewind', run:() => recall(t,m) },
            previewQuery('message', m) && { label:tt('预览共享文件','Preview shared file'), icon:'file',
                run:() => { if (t === current) showSharedPreview('message', t.messages.find(row => row.id === m.id)) } },
            !t.group && { label:tt('在工作区打开','Open in workspace'),run:() => openWork(t.id,t.chat) },
        ]
    }
    host.addEventListener('contextmenu', e => {
        const row = e.target.closest('.tk-thread')
        const node = e.target.closest('.tk-entry')
        const sender = e.target.closest('[data-sender]')?.dataset.sender
        if (e.target.closest('[data-act], a, img[data-att-img], .cb, pre code')) return
        if (node && picked) return
        const m = node && current.messages.find(m => m.id === node.dataset.message)
        const items = row ? threadActions(threads.get(row.dataset.tkKey)) :
            sender && !isMe(sender) ? personActions(sender) :
            m ? messageActions(current,m,node) : null
        if (!items?.length) return
        e.preventDefault()
        e.stopPropagation()
        menu(row || node,items,{ point:{ x:e.clientX,y:e.clientY }, cls: m && !sender && !m.pending ? 'tk-reactions-menu' : '' })
    })

    host.addEventListener('dblclick', e => {
        const sender = e.target.closest('.tk-author')?.dataset.sender
        if (!sender || isMe(sender) || picked || current.group) return
        window.getSelection()?.removeAllRanges()
        wave(current)
    })
    host.addEventListener('click', e => {
        const row = picked && e.target.closest('.tk-pickable')
        if (row) { e.preventDefault(); e.stopPropagation(); return togglePicked(row.dataset.message) }
        const b = e.target.closest('button')
        if (!b) return
        const t = current, id = b.closest('[data-message]')?.dataset.message
        if (b.dataset.drop) { t.files.splice(+b.dataset.drop,1); composeUI() }
        if (b.dataset.reaction) react(t, t.messages.find(m => m.id === id), b.dataset.reaction)
        if (b.dataset.expel) return expel(t,b.dataset.expel)
        if (b.dataset.person) {
            const items = personActions(b.dataset.person)
            if (items.length) menu(b,items)
        }
        switch (b.dataset.tk) {
            case 'preview': {
                const item = t.messages.find(m => m.id === id)
                if (item) return showSharedPreview('message', item)
                return
            }
            case 'create': return newGroup()
            case 'detail': return openDetails(drawer.hidden)
            case 'history': return searchHistory(t,b.dataset.kind)
            case 'profile': return openProfile(t.id)
            case 'invite':
                if (!t.group) return newGroup([t.peerId || t.id])
                return addMembersDialog(app,t.id,t.access,t.members,() => load(t))
            case 'bind': return menu(b, roomWorkspaces(app.life?.places).map(w => ({
                label:w.label, sub:w.sub, checked:w.value === (t.access.workspace || ''), run:() => bind(t,w.value),
            })), { align:'end' })
            case 'delete-room': return removeRoom(t)
            case 'older': t.limit += 100; return load(t,null,true)
            case 'rename': return roomName(t)
            case 'workspace': return openWork(t.id,t.chat)
            case 'task': {
                const m = t.messages.find(m => m.id === id)
                if (m && !t.group) return openWork(t.id,m.task.chat || m.task.chat_id || t.chat)
                return
            }
            case 'pin': return actPin(t)
            case 'mute': return actMute(t)
            case 'send': return send()
            case 'retry': {
                const m = t.pending.find(m => m.id === id)
                if (m?.failed) deliver(t,m)
                return
            }
            case 'file': files.click(); return
            case 'end': feed.scrollTop = feed.scrollHeight; return
            case 'first': jump(t.divider); first.hidden = true; return
            case 'quote': return locate(t, m => m.id === b.dataset.ref)
            case 'capture': return screenshot()
            case 'clear': return clear(t)
            case 'reedit':
                input.value = t.recalled.text
                t.recalled = null
                edited()
                drawFlow()
                input.focus()
                return
            case 'pick-close': return pick(null)
            case 'pick-copy': copy(mergedText(chosen(), nameOf)); return pick(null)
            case 'pick-forward': return forward(t, chosen())
            case 'pick-delete': return (async () => {
                const some = chosen()
                if (!await confirm({ title:tt(`删除 ${some.length} 条消息？`,`Delete ${some.length} messages?`), text:tt('群里所有人都看不到，不能恢复。','They are removed for everyone and cannot be restored.'), yes:tt('删除','Delete'), danger:true })) return
                for (const m of some) {
                    const res = await agent.commonsAct('delete_message', { room:t.id, message_id:m.id })
                    if (!res.ok) { report(res); break }
                }
                pick(null)
                load(t)
            })()
            case 'unquote': t.quote = null; return composeUI()
            case 'unreference': t.reference = null; saveDraft(t); return composeUI()
            case 'key':
                return menu(b,[false,true].map(value => ({ label:value ? 'Ctrl + Enter' : 'Enter',checked:value === ctrlSend, run:() => {
                    prefs.set('talk.ctrl', value)
                    ctrlSend = value
                    composeUI()
                } })), { side:'top' })
            case 'emoji': return pickExpression(b, {
                stickers:!t.group, onEmoji:token => { if (t === current) insert(token) }, onSticker:id => sendSticker(t,id),
            })
        }
    })
    find('.tk-head small').onclick = () => { if (current?.error) load(current) }
    const grip = find('.tk-grip')
    function height(h) {
        const v = Math.max(100,Math.min(360,h))
        compose.style.setProperty('--tk-height',v + 'px')
        grip.setAttribute('aria-valuenow',v)
        prefs.set('talk.height',v)
    }
    height(prefs.get('talk.height',110))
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
    host.addEventListener('keydown',e => {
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
    function scheduleEventRefresh(threadId = '') {
        if (threadId) pendingEventThreads.add(threadId)
        if (eventRefreshTimer) return
        eventRefreshTimer = setTimeout(() => {
            eventRefreshTimer = null
            const eventThreads = new Set(pendingEventThreads)
            pendingEventThreads.clear()
            refresh({ chats: null, rooms: true, eventThreads })
        }, 60)
    }

    function onEvent(evt) {
        if (!evt || typeof evt !== 'object') return
        const type = String(evt.type || '')
        const cap = String(evt.capability || '')
        if (type === 'presence.updated') {
            const pid = String(evt.target?.id || evt.actor_id || '')
            const status = String(evt.payload?.effective_status || evt.payload?.status || '').toLowerCase()
            if (pid) {
                if (status === 'resting') sleeping.add(pid)
                else sleeping.delete(pid)
                const dm = findThreadByPeer(pid, 'main')
                if (dm) {
                    dm.peerPresence = { ...(dm.peerPresence || {}), ...(evt.payload || {}) }
                    dm.status = status === 'online' ? tt('在线', 'Online')
                        : status === 'focus' ? tt('专注中', 'Focus')
                            : status === 'resting' ? tt('睡眠中', 'Asleep')
                                : status === 'away' ? tt('离开', 'Away')
                                    : status === 'offline' ? tt('离线', 'Offline') : dm.status
                    if (current === dm) drawFlow()
                }
            }
            return
        }
        if (cap === 'talk' || cap === 'group' || type.startsWith('talk.') || type.startsWith('group.')) {
            const tid = String(evt.target?.id || evt.payload?.thread_id || '')
            if (type === 'talk.message.created' && tid) {
                const existing = threads.get(tid)
                if (existing && existing.hidden) {
                    existing.hidden = false
                    drawList()
                }
            }
            scheduleEventRefresh(tid)
        }
    }

    return {
        refresh, openDirect, screenshot, pause: stream.pause, onEvent,
        asleep(ids) {
            sleeping = new Set(ids)
            if (current && !current.group) drawFlow()
        },
        // `hit`: a message the host found ({identity, chat, seq} or {room, id} or {thread_id, id}).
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
            const next = [...all.slice(start), ...all.slice(0, start)].find(t => unread(t) && !t.muted)
            if (next) { search.value = ''; select(next); showCurrent() }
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
