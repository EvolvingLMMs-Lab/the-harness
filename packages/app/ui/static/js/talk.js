// The owner inbox. A DM maps to exactly one identity and chat; the list has one row for each identity, and
// what branched from its conversation is chosen in the header. Rooms are
// shared Commons rooms; their presence list is not a membership ACL.
import { agent, post } from './api.js'
import { esc, problemLines, tt, when, word } from './i18n.js'
import { icon } from './icons.js'
import { sharedCard, showSharedPreview } from './shared_preview.js'
import { previewQuery, sourceLabel } from './shared_preview_logic.js'
import { ask, confirm, menu, menuOpen, dialogOpen, copy, keepEnd, rowMenus, toast } from './ui.js'
import { sashHtml } from './sash.js'
import { renderAvatarHtml } from './avatars.js'
import { prefs } from './prefs.js'
import { renderMarkdown } from './markdown.js'
import { capture, connect } from './capture.js'
import { drop, keysOf } from './keys.js'
import { REACTIONS, WAVE, isWave, waveText, isSticker, stickerPicture, stickerFile, filePayload, pickExpression, mergedText, forwardDialog } from './talk_extras.js'
import { renderAttachments, isImageAttachment, attachmentUrl, openAttachmentPreview, widenPreview } from './attachments.js'
import { attachmentItems } from './contextmenu.js'
import { groupReactions, toggleReaction, highlightMentionsHtml, matchMentionTrigger, mentionCandidates } from './commons.js'
import { modelLabel } from './models.js'
import { nameOf as workspaceName } from './workspaces.js'
import { roomAccess, roomPeople, newRoomDialog, addMembersDialog, updateRoom, canAdd, removable } from './room_access.js'
import { historyDialog, kindsIn } from './talk_history.js'
import { lifeState } from './chat-state.js'
import { plain, directMessages, directPage, directStream, groupMessages, visibleThreads, unread, unreadTotal, newGroupPosts, roomNews, directNews, workspaceOf, mentionable, mentionsToIds, mentionsToNames, mentionAtEnd, reactor, dispatch, confirmDelivery, directRoute, threadKey, withAsks, listed, latest, branchesUnread } from './talk_logic.js'
import { branchLabel, byMessage, countLabel, draftOf, draftText, fromLabel, isDraft, lineAt, titleOf } from './branches.js'
import { branchItems } from './sidebar.js'
import * as consent from './consent.js'

const btn = (command, glyph, title) => `<button type="button" class="tk-icon" data-tk="${command}" title="${esc(title)}" aria-label="${esc(title)}">${icon(glyph, 16)}</button>`
const report = r => toast(r.error || r.data?.error || tt('请求失败', 'Request failed'), { error: true, fix: r.fix })
const tile = (row, size) => `<span class="tk-face" style="width:${size}px;height:${size}px">${renderAvatarHtml(row, { size })}</span>`
const label = row => row.name || row.id
const last = a => a[a.length - 1]
const nearEnd = feed => feed.scrollHeight - feed.scrollTop - feed.clientHeight <= 48
const snippet = m => isSticker(m.files?.[0]) ? tt('[表情]', '[Sticker]')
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

export function mountTalk(app, host, { openWork, partner, onUnread }) {
    const find = s => host.querySelector(s)
    const threads = new Map()
    const owner = () => app.ownerName()
    const ownerThere = () => app.owner || tt('主人', 'Owner') // what those who read it are told
    const activeAgents = () => app.identities.filter(i => i.id && !i.moved)
    const byId = id => activeAgents().find(i => i.id === id)
    const nameOf = m => m.sender === 'owner' || m.mine ? owner() : m.name || byId(m.sender)?.name || m.sender
    const visible = () => host.getClientRects().length && !document.hidden
    let picked = null, spent = new Set()
    let current, refreshing, poll = 0, previousUnread, mention, ctrlSend = prefs.get('talk.ctrl', false)
    const ensure = (id, group, name, chat = 'main') => {
        const key = threadKey(id, group, chat)
        if (!threads.has(key)) {
            const { seen, ...saved } = prefs.get('talk.' + key, {})
            threads.set(key, {
                ...saved, seen: group ? undefined : seen,
                id, key, group, name, chat, messages: [], pending: [], members: [], files: [], draft: saved.draft || '',
                time: 0, preview: '', unread: 0, generation: 0, limit: 100,
            })
        }
        const t = threads.get(key)
        t.name = name
        if (!group && chat === 'main') t.asks = consent.count(id)
        return t
    }
    const mainOf = t => threads.get(threadKey(t.id, false))
    const rowOf = t => t && (t.group ? t : mainOf(t))
    const shown = () => visibleThreads([...threads.values()])
    const save = t => {
        if (isDraft(t.chat)) return // nothing is there yet
        const { pinned, muted, hidden, flagged, draft, seen, earlier } = t // where a room was read to is kept by the host
        const reference = !t.group && draft ? t.reference : null
        prefs.set('talk.' + t.key, { pinned, muted, hidden, flagged, draft, seen: t.group ? undefined : seen, earlier, reference })
    }
    host.innerHTML = `
        <aside class="msg-side">
          <div class="tk-search"><label>${icon('search', 14)}<input class="msg-search-input" type="search" aria-label="${tt('搜索会话','Search chats')}" placeholder="${tt('搜索','Search')}"></label>
          ${btn('create', 'plus', tt('新建', 'New'))}</div>
          <div class="tk-list"></div>
        </aside>
        ${sashHtml('side')}
        <main class="us-stage-card msg-main-wrap">
          <div class="tk-column">
            <header class="tk-head"><button class="msg-head-toggle" type="button" data-act="side-toggle" aria-label="${tt('展开侧栏','Show sidebar')}">${icon('sidebar',16)}</button><strong></strong><button type="button" class="tk-branch" data-tk="branches" aria-haspopup="menu" hidden></button><small></small>${btn('detail', 'more', tt('详情', 'Details'))}</header>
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
    host.addEventListener('error', e => {
        if (e.target.matches?.('.tk-face img')) e.target.parentElement.innerHTML = icon('user', 16)
    }, true)

    function thumb(t) {
        if (!t.group) return tile(byId(t.id) || t, 38)
        const people = t.access?.membership_mode === 'explicit' ? t.members.map(m => m.id).filter(id => id !== 'owner').slice(0,4)
            : [...new Set([...t.messages].reverse().filter(m => !m.mine).map(m => m.sender))].slice(0,4)
        return `<span class="tk-grid">${people.length ? people.map(id => tile(byId(id) || { id }, people.length === 1 ? 26 : 18)).join('') : icon('chat', 19)}</span>`
    }

    function threadRow(t) {
        const n = unread(t), ask = t.asks && consent.waiting(t.id)[0]
        const { time, preview } = latest(t)
        const intro = t.asks ? tt('[等你审批]', '[Needs approval]') : t.draft ? tt('[草稿]', '[Draft]') : t.mentioned && n ? tt('[有人@你]', '[Mentioned you]') : ''
        return `<button type="button" class="tk-thread${t.pinned ? ' tk-pin' : ''}" aria-current="${rowOf(current) === t}">
            <span class="tk-pic">${thumb(t)}${n && t.muted ? '<i></i>' : ''}</span>
            <span class="tk-summary">
              <span><b title="${esc(t.name)}">${esc(t.name)}</b><time>${esc(when(time, { age: true, brief: true }))}</time></span>
              <span><small>${intro ? `<em>${intro} </em>` : ''}${n && t.muted && !intro ? tt('[' + n + '条] ', '[' + n + '] ') : ''}${esc(ask ? ask.arguments.command : t.draft || preview)}</small>
              ${t.muted ? `<span class="tk-muted" role="img" aria-label="${tt('已静音','Muted')}">${icon('mute', 13)}</span>` : n ? `<em class="tk-count">${n > 99 ? '99+' : n}</em>` : ''}</span>
            </span></button>`
    }

    function drawList() {
        const all = [...threads.values()]
        for (const t of listed(all)) if (!t.group) t.elsewhere = branchesUnread(t, current?.id === t.id && visible() ? current.chat : null)
        const sorted = visibleThreads(all, search.value)
        reconcile(list, sorted, threadRow)
        list.dataset.empty = tt('没有会话', 'No conversations')
        const total = unreadTotal(all)
        if (total !== previousUnread) { previousUnread = total; onUnread(total) }
    }

    // What is sent in a room names people by id, and what is read or written by name.
    const people = t => mentionable(t.members.map(m => ({ id:m.id, name:m.id === 'owner' ? owner() : byId(m.id)?.name || m.name })), tt('所有人', 'Everyone'))
    const named = (text, t = current) => t.group ? mentionsToNames(text, people(t)) : text
    const said = (m, t = current) => isWave(m) ? waveText(m, t, nameOf) : named(snippet(m), t)
    function body(m) {
        if (!m.text) return ''
        const text = named(m.text)
        const html = m.mine ? esc(text) : renderMarkdown(text)
        return `<div class="tk-bubble${m.mine ? '' : ' md'}">${current.group ? highlightMentionsHtml(html, people(current).map(p => p.name)) : html}</div>`
    }

    // Who said what a message is a reply to, and the passage of it, or how it begins.
    function quoted(m, t) {
        const original = t.messages.find(r => r.id === m.reply_to), { excerpt = '' } = m.reply_preview || {}
        const words = original && (!original.text || isWave(original)) ? said(original,t) : isSticker({ name:excerpt }) ? snippet({ files:[{ name:excerpt }] }) : named(plain(excerpt || original?.text),t)
        return nameOf(m.reply_preview || original || {}) + ' · ' + words.slice(0,96)
    }

    function messageHtml({ html, message: m, date, divider, joined, notice, picking, checked, branched, from }) {
        if (branched) return `<div class="tk-entry tk-from"><button type="button" data-tk="origin">${icon('branch',12)}<span>${esc(fromLabel(branched))}</span></button></div>`
        if (html) return `<div class="tk-entry tk-ask">${html}</div>`
        const t = current
        const head = (date ? `<time>${esc(date)}</time>` : '') + (divider ? `<div class="tk-divider">${tt('以下为新消息','New messages')}</div>` : '')
        if (notice) return `<div class="tk-entry tk-notice">${head}<p>${tt('你撤回了一条消息','You recalled a message')}${notice.text ? `<button data-tk="reedit">${tt('重新编辑','Edit again')}</button>` : ''}</p></div>`
        const at = `data-message="${esc(m.id)}" data-time="${esc(m.time ?? '')}"`
        if (isWave(m)) return `<div class="tk-entry tk-notice" ${at}>${head}<p>${esc(said(m))}</p></div>`
        const who = nameOf(m)
        const av = joined ? '' : m.mine ? `<span class="tk-owner">${esc([...owner()][0])}</span>` : tile(byId(m.sender) || { id: m.sender, name: m.name }, 34)
        const sticker = isSticker(m.files?.[0]) && m.files.length === 1 && !m.text
        const { imagesHtml, filesHtml } = renderAttachments(sticker ? [stickerPicture(m.files[0])] : m.files, 'message', { identity: t.id, chat: t.chat })
        const quote = m.reply_to ? `<button data-tk="quote" data-ref="${esc(m.reply_to)}" class="tk-quote">${esc(quoted(m,t))}</button>` : ''
        const reactions = groupReactions(m.reactions?.map(r => ({ ...r, name:nameOf(r) }))).map(g => `<button class="tk-reaction${g.mine ? ' mine' : ''}" aria-pressed="${g.mine}" title="${esc(g.senders.join('、'))}" data-reaction="${esc(g.reaction)}">${esc(g.reaction)}${g.count > 1 ? ` ${g.count}` : ''}</button>`).join('')
        const stamp = m.time ? new Date(m.time * 1000).toLocaleString() : ''
        const moment = m.source_moment_id ? `<small class="tk-quote" data-source-moment="${esc(m.source_moment_id)}">${tt('来自动态','From Moments')}${m.moment_excerpt ? ` · ${esc(m.moment_excerpt)}` : ''}</small>` : ''
        const about = workspaceOf(m) ? `<button data-tk="about" data-ref="${esc(m.about)}" class="msg-about">${icon('folder',12)}<span>${esc((t.id === app.identity.id && app.workspaceName(m.about)) || workspaceName(m.about))}</span></button>` : ''
        return `<div class="tk-entry${joined ? ' tk-joined' : ''}${picking ? ' tk-pickable' : ''}" ${at}${picking ? ` role="checkbox" tabindex="0" aria-checked="${checked}"` : ''}>
            ${head}
            <div class="tk-turn${m.mine ? ' tk-mine' : ''}">
              ${picking ? `<span class="tk-check">${checked ? icon('check',12) : ''}</span>` : ''}
              <span class="tk-author" data-sender="${esc(m.sender)}" title="${esc(stamp ? who + ' · ' + stamp : who)}">${av}</span>
              <div class="tk-content">${t.group && !m.mine && !joined ? `<small>${esc(who)}</small>` : ''}
                ${about}${moment}${quote}${body(m)}
                ${sticker ? `<div class="tk-sticker">${imagesHtml}</div>` : imagesHtml}${filesHtml}
                ${sharedCard('message', m)}
                ${reactions ? `<div class="tk-reactions">${reactions}</div>` : ''}
                ${from ? `<button type="button" class="msg-branches" data-tk="from-here">${icon('branch',12)}<span>${esc(countLabel(from.length))}</span></button>` : ''}
              </div>
              ${m.failed ? btn('retry','retry',tt('重试','Retry')) : m.client && m.pending ? icon('clock',13) : ''}
            </div></div>`
    }

    function drawFlow({ reset = false, older = false } = {}) {
        const t = current
        find('.tk-column').hidden = !t
        if (!t) { rows.replaceChildren(); return }
        find('.tk-head strong').textContent = find('.tk-head strong').title = t.name
        const others = t.group ? [] : mainOf(t)?.branches || [], choose = find('.tk-branch')
        choose.hidden = t.group
        choose.disabled = !others.length && t.chat === 'main'
        const chosen = titleOf(branchOf(t)), news = [mainOf(t), ...others].some(b => b && b.chat !== t.chat && b.unread)
        const markup = `<span>${esc(chosen)}</span>${choose.disabled ? '' : icon('down',12)}${news ? '<i></i>' : ''}`
        if (choose._tkMarkup !== markup) { choose.innerHTML = choose._tkMarkup = markup; choose.title = chosen }
        find('.tk-head small').textContent = t.error ? tt('加载失败 · 点击重试','Unable to load · Retry') :
            t.group ? t.members.length ? tt(`${t.members.length} 人`,`${t.members.length} members`) : '' : t.live || t.busy ? word('step', 'working') :
                spent.has(t.id) ? word('life', 'out of quota') : lifeState(t.state, t.problem) || t.status || ''
        find('.tk-head small').title = t.group ? '' : problemLines(t.problem).join('\n')
        const follow = nearEnd(feed)
        const anchor = !reset && !follow && [...rows.children].find(e => e.getBoundingClientRect().bottom > feed.getBoundingClientRect().top)
        const offset = anchor && anchor.getBoundingClientRect().top
        find('.tk-older').hidden = !t.more
        const data = [...t.messages, ...t.pending]
        const marks = byMessage({ branches:t.marks }), line = t.group ? -1 : lineAt(data.map(m => m.seq), t.branched, t.more)
        const model = data.map((m,i) => {
            const before = i === line ? undefined : data[i-1], divider = m.id === t.divider
            const date = m.time && (!before || m.time - before.time > 300) ? when(m.time) : ''
            return { key: m.id, message: m, divider, date, from: marks.get(m.id),
                joined: !!before && !date && !divider && !isWave(before) && before.sender === m.sender && before.mine === m.mine,
                picking: !!picked && !m.pending && !isWave(m), checked: !!picked?.has(m.id) }
        })
        if (line >= 0) model.splice(line, 0, { key:'branched', branched:t.branched, message:{ time:data[line]?.time ?? Infinity } })
        if (t.recalled) model.push({ key:'recalled', notice:t.recalled, message:{} })
        const asks = t.group ? [] : consent.rows(t.id, t.name).map(one => ({ ...one, key:'ask:' + one.key }))
        const keepFocus = consent.keepFocus(rows)
        reconcile(rows, withAsks(model, asks, t.more), messageHtml)
        keepFocus()
        rows.dataset.empty = t.ready ? tt('空', 'Empty') : ''
        if (reset && t.divider) feed.scrollTop += above(t.divider)
        else if (reset || (!older && follow)) feed.scrollTop = feed.scrollHeight
        else if (anchor?.isConnected) feed.scrollTop += anchor.getBoundingClientRect().top - offset
        if (reset) {
            first.hidden = !t.divider
            first.textContent = '↑ ' + (t.hadMention ? tt('有人@你','Mention') : tt(t.startCount+' 条新消息', t.startCount+' new'))
        }
        updateEnd()
        if (!drawer.hidden) details()
    }

    const rowOfMessage = id => [...rows.children].find(x => x.dataset.message === id)
    const above = id => (rowOfMessage(id)?.getBoundingClientRect().top ?? feed.getBoundingClientRect().top + 8) - feed.getBoundingClientRect().top - 8
    let flashing
    function jump(id) {
        const el = rowOfMessage(id)
        if (!el) return
        feed.scrollTo({ top:feed.scrollTop + above(id) - Math.max(0, (feed.clientHeight - el.clientHeight) / 2), behavior:matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' })
        rows.querySelector('.jump-flash')?.classList.remove('jump-flash')
        const block = el.querySelector('.tk-content') || el
        block.classList.add('jump-flash')
        clearTimeout(flashing)
        flashing = setTimeout(() => block.classList.remove('jump-flash'), 1600)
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

    function mark(t) {
        const through = last(t.messages)?.seq
        if (through != null) t.seen = through
        if (t.group && t.unread) agent.commonsAct('opened', { room:t.id, through }).then(r => { if (!r.ok) report(r) })
        if (!t.group && t.unread && through >= t.lastUnread) {
            post('/api/agent/opened', { identity:t.id, chat:t.chat, through }).then(r => { if (!r.ok) report(r) })
        }
        t.flagged = t.mentioned = false
        t.unread = 0
        const row = !t.group && t.chat !== 'main' && mainOf(t)?.branches?.find(b => b.chat === t.chat)
        if (row) row.unread = 0
        save(t)
    }
    // All that is new with an agent, in each of the conversations.
    function markAll(t) {
        mark(t)
        for (const b of t.branches || []) if (b.unread) {
            b.unread = 0
            post('/api/agent/opened', { identity:t.id, chat:b.chat }).then(r => { if (!r.ok) report(r) })
        }
    }

    // ── branches ──
    const branchOf = t => mainOf(t)?.branches?.find(b => b.chat === t.chat) || { chat:t.chat, title:t.title, branched:t.branched }
    async function loadBranches(id) {
        const got = await agent.chats(id), t = threads.get(threadKey(id,false))
        if (!got || !t) return
        const before = branchesUnread(t)
        t.branches = got.chats.filter(c => c.kind === 'branch')
        if (t.hidden && branchesUnread(t) > before) { t.hidden = false; save(t) }
        if (poll) drawList()
        if (current && !current.group && current.id === id) drawFlow()
    }
    const openChat = (t, chat, reference) => select(ensure(t.id, false, mainOf(t).name, chat), reference)
    function branchFrom(t, m) {
        const there = ensure(t.id, false, mainOf(t).name, draftOf(m.id)), { text, files } = draftText({ event:m.mine ? 'user' : 'reply', text:m.text, files:m.files })
        there.draft = text
        there.files = files
        select(there)
        input.focus()
    }
    // The first message is in it, so it is there now, under this name.
    function begun(t, m, chat) {
        const there = ensure(t.id, false, t.name, chat)
        there.pending.push(...t.pending.filter(item => !there.pending.includes(item)))
        there.draft = t.draft
        there.files = t.files
        threads.delete(t.key)
        loadBranches(t.id)
        if (t === current) select(there)
        return there
    }
    function branchMenu(t, anchor) {
        const main = mainOf(t), own = main.branches?.find(b => b.chat === t.chat)
        const item = b => ({ label:titleOf(b), checked:b.chat === t.chat, right:b.chat !== t.chat && b.unread ? String(b.unread) : '', run:() => { if (b.chat !== t.chat) openChat(t, b.chat) } })
        menu(anchor, [item({ chat:'main', unread:main.unread }), ...(main.branches || []).filter(b => !b.hidden || b === own).map(item),
            ...(own ? ['-', ...branchItems(t.id, own, () => { loadBranches(t.id).then(() => { if (main.branches.find(b => b.chat === t.chat)?.hidden && t === current) select(main) }) })] : [])], { label:tt('分支','Branches') })
    }

    const stream = directStream((id,chat,after) => agent.chatStream(id,chat,after),(t,data) => {
        if (t !== current || !visible()) return stream.pause()
        if ((data.meta?.earlier || 0) !== t.earlier) { stream.pause(); load(t); return } // messages were put before those shown
        if (!data.records.length && !!data.live === t.live && !!data.busy === t.busy && data.state === t.state
            && data.problem?.error === t.problem?.error && (data.waiting || []).length === t.waits) return
        const page = directPage(t,data)
        t.cursor = page.cursor
        showMessages(t,data,page.messages,false)
    })

    async function load(t, supplied, older = false) {
        const token = ++t.generation
        const requestedAt = t.cursor || 0
        const data = supplied || await (t.group
            ? agent.commons(t.id, { limit:t.limit })
            : agent.chat(t.id, t.chat, 0, { limit:t.limit }))
        if (t.generation !== token || threads.get(t.key) !== t) return
        const page = !t.group && data?.chat === t.chat && Array.isArray(data.records) && directPage(t,data,requestedAt)
        const messages = t.group ? groupMessages(data,t.id) : page?.messages
        if (!messages) {
            t.error = true
            if (current === t) drawFlow()
            return
        }
        t.error = false
        t.ready = true
        t.more = t.group ? messages.length < t.count : page.more
        if (!t.group) {
            if (t === current && page.cursor < requestedAt) stream.pause()
            t.cursor = page.cursor
            if (t === current && visible() && typeof EventSource === 'function') stream.watch(t)
        }
        if (t.group) {
            t.access = roomAccess(data,t.id)
            t.members = roomPeople(data,activeAgents())
        }
        showMessages(t,data,messages,older)
    }

    function showMessages(t,data,messages,older) {
        t.live = !!data.live
        t.busy = !!data.busy
        t.state = data.state
        t.problem = data.problem
        // What was sent while the agent takes nothing: it is received later, and shown as on its way until then.
        t.waits = (data.waiting || []).length
        for (const { id, text, queued, files } of data.waiting || []) {
            if (!t.pending.some(m => m.client === id)) t.pending.push({ id:'pending:' + id, mine:true, sender:'owner', pending:true, client:id, text, files, time:queued })
        }
        t.lastUnread = data.meta?.last_unread_seq
        if (!t.group) { t.branched = data.meta?.branched; t.title = data.meta?.title; t.marks = data.meta?.branches }
        t.messages = messages
        if (t.recalled && last(messages)?.time > t.recalled.time) t.recalled = null
        t.pending = t.pending.filter(item => !messages.some(m => m.mine && (m.client === item.client || m.id === item.serverId)))
        const tail = last(messages)
        t.time = tail?.time || data.room?.created || 0
        t.preview = !tail ? '' : (t.group && !tail.mine && !isWave(tail) ? nameOf(tail) + tt('：',': ') : '') + said(tail,t)
        if (t.group) Object.assign(t, roomNews(t, data.rooms.find(r => r.id === t.id), messages))
        else {
            const kept = t.seen
            Object.assign(t, directNews(t,data.meta,messages))
            if (t.seen !== kept) save(t)
        }
        if (t.unread && t.hidden) { t.hidden = false; save(t) }
        if (t === current) {
            const follow = visible() && nearEnd(feed)
            drawFlow({ older })
            if (follow && t.unread && !older && !t.flagged) mark(t)
        }
        if (poll) drawList()
    }

    // `chats`: the partners whose conversations moved, null for all; `rooms`: whether any room did.
    const everything = { chats:null, rooms:true }
    async function sync({ chats, rooms: moved }) {
        const roster = activeAgents()
        const available = new Set(roster.map(i => threadKey(i.id,false)))
        const dm = roster.map(i => ensure(i.id, false, label(i)))
        const rooms = moved || !poll ? await agent.commons('lounge', { limit:100 }) : null
        if (rooms) {
            for (const info of rooms.rooms) {
                const t = ensure(info.id, true, '#' + (info.title || info.id).replace(/^#/, ''))
                t.changed = t.count !== info.message_count || t.time !== info.last_at
                t.count = info.message_count
                if (t.ready && !t.changed) Object.assign(t, roomNews(t, info, t.messages)) // it can have been read elsewhere
                available.add(t.key)
            }
            for (const t of dm) {
                const status = rooms.members?.find(m => m.id === t.id)
                t.status = status ? (status.online ? tt('在线','Online') : tt('离线','Offline')) : ''
            }
        }
        for (const [k,t] of threads) {
            if (t.group ? rooms && !available.has(k) : !byId(t.id)) {
                threads.delete(k)
                if (t === current) select(null)
            }
        }
        // The first list waits for every thread's last time, so no row moves once it is on screen.
        if (poll) drawList()
        const branches = dm.filter(t => !t.branches || !chats || chats.includes(t.id)).map(t => loadBranches(t.id))
        await Promise.all([...branches, ...[...threads.values()].filter(t => !t.ready || (t.group
            ? moved && (t.changed || t === current)
            : (!chats || chats.includes(t.id) || (t === current && visible())) && !stream.watching(t))).map(t =>
            load(t, t.group && rooms?.room?.id === t.id && t.limit === 100 ? rooms : null))])
        if (!poll++) { find('.msg-side').dataset.ready = ''; drawList() }
        if (!current && visible()) {
            const key = prefs.get('talk.current'), restored = threads.get(key) || dm.find(t => key?.startsWith(`dm:[${JSON.stringify(t.id)},`))
            await select(restored && !restored.hidden ? restored : shown()[0])
        }
    }

    // What moves while a read is on its way is read once after it.
    let next = null
    function refresh(changed = everything) {
        if (refreshing) {
            next = !next ? changed : {
                chats: next.chats && changed.chats && [...next.chats, ...changed.chats], rooms: next.rooms || changed.rooms,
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

    function select(t, reference) {
        if (t !== current) stream.pause()
        if (current && current !== t && isDraft(current.chat) && !current.pending.length) threads.delete(current.key) // nothing was said in it
        openDetails(false)
        hideMentions()
        pick(null)
        current = t
        if (t && !t.group) consent.want(t.id)
        find('.msg-main-wrap').toggleAttribute('data-open', !!t)
        input.value = t?.draft || ''
        if (t) {
            if (reference) {
                t.reference = reference
                save(t)
            }
            prefs.set('talk.current',t.key)
            const row = rowOf(t)
            if (row?.hidden) { row.hidden = false; save(row) }
            t.startCount = t.unread
            t.hadMention = t.mentioned
            t.divider = t.unread ? newGroupPosts(t.messages,t.seen)[0]?.id : null
            if (visible()) mark(t)
            composeUI()
        }
        drawList()
        drawFlow({ reset:true })
        if (t) return load(t)
    }

    const showCurrent = () => list.querySelector('[aria-current=true]')?.scrollIntoView({ block:'nearest' })
    function openDirect(id, receipt) {
        const agentRow = byId(id)
        if (!agentRow) return toast(tt('伙伴不可用','Agent unavailable'))
        const route = directRoute(id,receipt)
        if (!route) return toast(tt('私聊入口无效','Invalid conversation'))
        search.value = ''
        const loaded = select(ensure(id,false,label(agentRow),route.chat), route.reference)
        showCurrent()
        input.focus()
        return loaded
    }
    // The row of an agent opens the conversation where something is new, else the main one.
    const openRow = t => {
        const news = !t.group && !t.unread && (t.branches || []).find(b => b.unread && b.chat !== current?.chat)
        return news ? openChat(t, news.chat) : select(rowOf(current) === t && !t.unread ? current : t)
    }
    search.oninput = drawList
    keepEnd(feed, () => end.hidden)
    feed.onscroll = () => {
        if (visible() && current?.unread && nearEnd(feed)) { mark(current); drawList() }
        updateEnd()
    }
    list.onclick = e => {
        const t = threads.get(e.target.closest('[data-tk-key]')?.dataset.tkKey)
        if (!t) return
        search.value = ''
        openRow(t)
    }
    const toggle = (t, key) => { t[key] = !t[key]; save(t); drawList(); if (!drawer.hidden) details() }
    function threadActions(t) {
        return [
            { label:t.pinned ? tt('取消置顶','Unpin') : tt('置顶','Pin'), run:() => toggle(t,'pinned') },
            { label:unread(t) ? tt('标为已读','Mark read') : tt('标为未读','Mark unread'), run:() => {
                if (unread(t)) markAll(t)
                else toggle(t,'flagged')
                drawList()
            } },
            { label:t.muted ? tt('取消静音','Unmute') : tt('静音','Mute'), run:() => toggle(t,'muted') },
            '-',
            { label:tt('不显示','Hide'), run:() => {
                markAll(t)
                toggle(t,'hidden')
                if (t === rowOf(current)) select(shown()[0])
            } },
            ...(renamable(t) ? ['-', { label:tt('重命名','Rename'), key:'f2', run:() => roomName(t) }] : []),
            ...(deletable(t) ? [{ label:tt('删除群聊','Delete room'), key:'delete', danger:true, run:() => removeRoom(t) }] : []),
        ]
    }
    // The first room is the host's own and stays.
    const renamable = t => t.group && t.access && t.access.can_manage !== false
    const deletable = t => t.group && t.access?.can_manage && t.id !== 'lounge'
    async function removeRoom(t) {
        if (!await confirm({ title:tt(`删除 ${t.name}？`,`Delete ${t.name}?`), text:tt('消息和文件会一起删除，不能恢复。','Its messages are deleted and cannot be restored.'), yes:tt('删除','Delete'), danger:true })) return
        const res = await agent.commonsAct('delete_room', { room:t.id })
        if (!res.ok) return report(res)
        threads.delete(t.key)
        if (t === current) select(shown()[0])
        refresh()
    }
    async function recall(t, m) {
        const res = await agent.commonsAct('delete_message', { room:t.id, message_id:m.id })
        if (!res.ok) return report(res)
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
            threads:shown(), count:messages.length, picture:x => thumb(x),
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
            const parts = answer.merged ? [{ text:mergedText(messages, m => m.sender === 'owner' || m.mine ? ownerThere() : nameOf(m)), files:(await Promise.all(messages.map(files))).flat() }]
                : await Promise.all(messages.map(async m => ({ text:m.text || '', files:await files(m) })))
            if (answer.note) parts.push({ text:answer.note, files:[] })
            for (const part of parts) {
                const res = await dispatch(agent, to, { ...part, client:crypto.randomUUID() }, ownerThere())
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
    const wave = (t, to) => postNow(t, { text:to ? `@${to} ${WAVE}` : WAVE })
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
            + (t.quote ? `<button data-tk="unquote">${icon('reply',12)}${esc(t.quote.words.slice(0,96))}${icon('close',11)}</button>` : '')
            + t.files.map((f,i) => `<button data-drop="${i}">${icon(isImageAttachment(f) ? 'image' : 'file',12)}${esc(f.name)}${icon('close',11)}</button>`).join('')
        find('.tk-send').disabled = !!t.uploading || (!input.value.trim() && !t.files.length)
    }
    function edited() {
        current.draft = input.value
        save(current)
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
        mentionThem(items[index].id)
        hideMentions()
    }
    // A mention begins a word.
    function mentionThem(id) {
        const before = input.value.slice(0,input.selectionStart)
        insert(`${!before || /\s$/.test(before) || matchMentionTrigger(before + '@') ? '' : ' '}@${people(current).find(p => p.id === id)?.name ?? id} `)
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
            if (e.key === 'Escape') { e.preventDefault(); hideMentions(); return }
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
            const start = mentionAtEnd(input.value,input.selectionStart,people(current).map(p => p.name))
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
    async function deliver(t,m) {
        m.failed = false
        if (t === current) { drawFlow(); feed.scrollTop = feed.scrollHeight }
        const res = await dispatch(agent,t,m,ownerThere())
        if (!res.ok || res.data?.ok === false || res.data?.error || (t.group && !res.data?.message?.id)) {
            m.failed = true
            report(res)
            if (t === current) drawFlow()
            return
        }
        if (isDraft(t.chat) && res.data?.chat) t = begun(t,m,res.data.chat)
        confirmDelivery(t,m,res.data)
        if (t === current) drawFlow()
        await load(t)
    }
    function send() {
        const t = current
        if (find('.tk-send').disabled || !t) return
        const client = crypto.randomUUID()
        const text = input.value.trim(), { id:to, sender, words, partial } = t.quote || {}
        const m = {
            id:'pending:' + client, mine:true, sender:'owner', pending:true, client,
            text:t.group ? mentionsToIds(text,people(t)) : text, time:Date.now()/1000, files:t.files,
            ...(to ? { reply_to:to, reply_preview:{ id:to, sender, excerpt:words }, quote:partial ? words : undefined } : {}),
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
        const t = current, bot = byId(t.id)
        const go = (command, glyph, name, value = '', attrs = '') => `<button type="button" class="tk-go" data-tk="${command}" ${attrs}>${icon(glyph,15)}<span>${name}</span><em>${esc(value)}</em></button>`
        const key = (command, glyph, name, on) => `<button type="button" data-tk="${command}"${on == null ? '' : ` aria-pressed="${!!on}"`}>${icon(glyph,16)}<span>${name}</span></button>`
        const kinds = kindsIn(t.whole || t.messages).filter(([kind]) => kind !== 'all').map(([kind,zh,en,,glyph]) => go('history',glyph,tt(zh,en),'',`data-kind="${kind}"`)).join('')
        const inside = t.group ? t.members : [], out = new Set(removable(t.access))
        const member = p => {
            const me = p.id === 'owner', row = byId(p.id) || p, name = me ? owner() : label(p)
            return `<li><button type="button"${me ? ' disabled' : ` data-person="${esc(p.id)}"`}>${me ? `<span class="tk-owner">${esc([...name][0])}</span>` : tile(row,28)}<span title="${esc(name)}">${esc(name)}</span></button>
                ${out.has(p.id) ? `<button type="button" class="tk-icon" data-expel="${esc(p.id)}" aria-label="${tt('移出','Remove')} ${esc(name)}">${icon('close',11)}</button>` : ''}</li>`
        }
        const about = t.group ? tt(`${inside.length} 人`,`${inside.length} members`) : bot ? modelLabel({ provider:bot.model_provider, model:bot.model, model_name:bot.model_name }) : ''
        const parts = [
            `<div class="tk-card">${t.group ? `<span class="tk-pic">${thumb(t)}</span>` : tile(bot || t,56)}
              <div><strong title="${esc(t.name)}">${esc(t.name)}</strong><small>${esc(about)}</small></div>
              ${renamable(t) ? btn('rename','edit',tt('重命名','Rename')) : ''}</div>
             <div class="tk-keys">${key('history','search',tt('搜索','Search'))}${key('mute','mute',tt('静音','Mute'),t.muted)}${key('pin','pin',tt('置顶','Pin'),t.pinned)}${t.group ? '' : key('workspace','folder',tt('工作区','Workspace'))}</div>`,
            kinds + (t.group ? ''
                : go('profile','user',tt('档案','Profile')) + go('invite','userPlus',tt('新建群聊','New group'))),
            t.group ? `<header><span>${tt('成员','Members')}</span>${canAdd(t.access) ? btn('invite','plus',tt('添加成员','Add members')) : ''}</header><ul>${inside.map(member).join('')}</ul>` : '',
            deletable(t) ? go('delete-room','trash',tt('删除群聊','Delete room')) : '',
        ]
        if (t.wholeTo !== last(t.messages)?.id) {
            t.wholeTo = last(t.messages)?.id
            whole(t).then(all => { if (all) t.whole = all; if (t === current && !drawer.hidden) details() })
        }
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
            if (e.key !== 'Escape' || e.isComposing || menuOpen() || dialogOpen()) return
            e.preventDefault()
            e.stopPropagation()
            openDetails(false)
            detail.focus()
        }, options)
    }
    // All that was said in it, or null.
    async function whole(t) {
        const data = await (t.group ? agent.commons(t.id, { limit:100000 }) : agent.chat(t.id, t.chat, 0, { limit:0 }))
        return t.group ? groupMessages(data,t.id) : Array.isArray(data?.records) ? directMessages(data.records,t.id) : null
    }
    // A picture is seen among all of the conversation. Those of earlier messages follow when they are read.
    function showPicture(t, id, index) {
        const pictures = messages => messages.flatMap(m => (m.files || []).filter(f => isImageAttachment(f) && !isSticker(f)).map(f => ({ ...f, of:m.id, url:attachmentUrl(f,{ identity:t.id, chat:t.chat }) })))
        const here = [...t.messages, ...t.pending], own = here.find(m => m.id === id), all = pictures(here)
        if (isSticker(own.files[0])) return openAttachmentPreview([{ ...stickerPicture(own.files[0]), url:attachmentUrl(own.files[0],{ identity:t.id, chat:t.chat }) }], 0, { turns:true })
        openAttachmentPreview(all, all.findIndex(f => f.of === id) + index, { turns:true })
        if (t.more) whole(t).then(rows => rows && widenPreview(pictures(rows)))
    }
    function searchHistory(t, kind) {
        historyDialog({
            kind,
            load:async () => (await whole(t))?.filter(m => !isWave(m)),
            row:m => ({ face:m.mine ? `<span class="tk-face tk-owner">${esc([...owner()][0])}</span>` : tile(byId(m.sender) || { id:m.sender, name:m.name },34),
                name:nameOf(m), time:when(m.time), text:m.text ? named(plain(m.text),t) : snippet(m) }),
            picture:f => attachmentUrl(f,{ identity:t.id, chat:t.chat }),
            onPick:async id => {
                if (t !== current) return
                openDetails(false)
                await locate(t, m => m.id === id)
            },
        })
    }
    async function newRoom(members) {
        const info = await newRoomDialog(app, { members })
        if (!info) return
        // An older room listing must not evict the newly created thread.
        if (refreshing) await refreshing
        search.value = ''
        await select(ensure(info.id,true,'#' + (info.title || info.id)))
        showCurrent()
        return refresh()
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
        const error = await toggleReaction(t.key,m,token,(action,body) => reactor(agent,t)(action,{ ...body, room:t.id }),() => load(t))
        if (error) toast(error,{ error:true })
    }
    const personActions = id => {
        const row = byId(id)
        return [
            current.group && { label:'@' + (people(current).find(p => p.id === id)?.name ?? id), run:() => mentionThem(id) },
            row && current.group && partner.message(id),
            row && { label:tt('挥挥手','Wave'), run:() => wave(current,current.group && id) },
            row && partner.profile(id),
            row && partner.work(id),
        ].filter(Boolean)
    }
    function messageActions(t,m,node,target) {
        const selection = window.getSelection()
        const selected = selection && node.contains(selection.anchorNode) && node.contains(selection.focusNode) ? selection.toString() : ''
        const text = selected || (t.group ? named(m.text,t) : m.text), code = target.closest('.cb')?.querySelector('pre')
        const reply = () => { t.quote = { id:m.id, sender:m.sender, words:selected || plain(m.text && named(m.text,t)) || snippet(m), partial:!!selected }; composeUI(); input.focus() }
        const files = attachmentItems(target)
        return [
            ...(m.pending ? [] : REACTIONS.map(token => ({ label:token,run:() => react(t,m,token) }))),
            ...files, files.length && '-',
            code && { label:tt('复制代码','Copy code'), icon:'copy', run:() => copy(code.textContent, tt('代码已复制','Code copied')) },
            text && { label:selected ? tt('复制选中','Copy selection') : tt('复制','Copy'), icon:'copy',run:() => copy(text) },
            !t.group && !m.pending && { label:branchLabel(), icon:'branch', run:() => branchFrom(t,m) },
            !m.pending && { label:selected ? tt('引用选中片段','Quote selection') : tt('引用回复','Reply'), icon:'reply',run:reply },
            !m.pending && { label:tt('转发','Forward'), icon:'forward', run:() => forward(t,[m]) },
            !m.pending && { label:tt('多选','Select'), icon:'select', run:() => pick(new Set([m.id])) },
            t.group && m.mine && !m.pending && { label:tt('撤回','Recall'), icon:'rewind', run:() => recall(t,m) },
            previewQuery('message', m) && { label:tt('预览共享文件','Preview shared file'), icon:'file',
                run:() => { if (t === current) showSharedPreview('message', t.messages.find(row => row.id === m.id)) } },
            !t.group && { label:tt('在工作区打开','Open in workspace'),run:() => openWork(t.id,t.chat) },
        ].filter(Boolean)
    }
    rowMenus(list, '.tk-thread', row => threadActions(threads.get(row.dataset.tkKey)))
    host.addEventListener('contextmenu', e => {
        const node = e.target.closest('.tk-entry')
        const sender = e.target.closest('[data-sender]')?.dataset.sender
        if (e.target.closest('a, [data-act]:not([data-idx])')) return
        if (node && picked) return
        const m = node && current.messages.find(m => m.id === node.dataset.message)
        const items = sender && sender !== 'owner' ? personActions(sender) :
            m ? messageActions(current,m,node,e.target) : null
        if (!items?.length) return
        e.preventDefault()
        e.stopPropagation()
        menu(node,items,{ point:{ x:e.clientX,y:e.clientY }, cls: m && !sender && !m.pending ? 'tk-reactions-menu' : '' })
    })

    host.addEventListener('dblclick', e => {
        const sender = e.target.closest('.tk-author')?.dataset.sender
        if (!sender || sender === 'owner' || picked || current.group) return
        window.getSelection()?.removeAllRanges()
        wave(current)
    })
    host.addEventListener('click', e => {
        const row = picked && e.target.closest('.tk-pickable')
        if (row) { e.preventDefault(); e.stopPropagation(); return togglePicked(row.dataset.message) }
        const b = e.target.closest('button')
        if (!b) return
        const t = current, id = b.closest('[data-message]')?.dataset.message
        if (b.dataset.act === 'att-lightbox') { e.stopPropagation(); return showPicture(t, id, +b.dataset.idx) }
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
            case 'create': return menu(b,[
                { label:tt('新建群聊','New group'), icon:'chat', run:() => newRoom() },
                { label:tt('新建伙伴','New agent'), icon:'userPlus', run:() => app.newIdentity() },
            ], { align:'end', label:tt('新建','New') })
            case 'branches': return branchMenu(t,b)
            case 'origin': return openChat(t,t.branched.chat).then(() => locate(current, m => m.seq === t.branched.seq))
            case 'from-here': {
                const from = byMessage({ branches:t.marks }).get(id) || []
                if (from.length === 1) return openChat(t,from[0].chat)
                return menu(b,from.map(one => ({ label:one.title, icon:'branch', run:() => openChat(t,one.chat) })), { label:tt('分支','Branches') })
            }
            case 'detail': return openDetails(drawer.hidden)
            case 'history': return searchHistory(t,b.dataset.kind)
            case 'profile': return partner.profile(t.id).run()
            case 'invite':
                if (!t.group) return newRoom([t.id])
                return addMembersDialog(app,t.id,t.access,t.members,() => load(t))
            case 'delete-room': return removeRoom(t)
            case 'older': t.limit += 100; return load(t,null,true)
            case 'rename': return roomName(t)
            case 'workspace': return openWork(t.id,t.chat)
            case 'about': return openWork(t.id,b.dataset.ref)
            case 'pin': return toggle(t,'pinned')
            case 'mute': return toggle(t,'muted')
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
            case 'reedit':
                input.value = named(t.recalled.text)
                t.recalled = null
                edited()
                drawFlow()
                input.focus()
                return
            case 'pick-close': return pick(null)
            case 'pick-copy': copy(mergedText(chosen().map(m => ({ ...m, text:named(m.text) })), nameOf)); return pick(null)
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
            case 'unreference': t.reference = null; save(t); return composeUI()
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
        grip.setAttribute('aria-valuenow',v)
        document.documentElement.style.setProperty('--tk-height',v + 'px') // what is said about it stands over it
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
        if (e.key !== 'Escape' || e.defaultPrevented) return
        if (picked) { e.preventDefault(); return pick(null) }
        if (current?.quote) { e.preventDefault(); current.quote = null; return composeUI() }
    })
    return {
        refresh, redraw() { drawList(); if (current) drawFlow() }, openDirect, screenshot, pause:stream.pause,
        outOfQuota(ids) {
            spent = new Set(ids)
            if (current && !current.group) drawFlow()
        },
        // What an identity requests, or who may, changed.
        asks(id) {
            const t = threads.get(threadKey(id,false))
            if (!t) return
            t.asks = consent.count(id)
            if (t === current) drawFlow()
            if (poll) drawList()
        },
        // `hit`: a message the host found ({identity, chat, seq} or {room, id}), or a room ({room}).
        async reveal(hit) {
            const t = hit.room ? threads.get(threadKey(hit.room,true)) : ensure(hit.identity,false,label(byId(hit.identity) || { id:hit.identity }),hit.chat)
            if (!t) return
            search.value = ''
            await select(t)
            if (hit.room && !hit.id) return showCurrent()
            await locate(t, m => hit.room ? m.id === hit.id : m.seq === hit.seq)
        },
        find() { if (current && !dialogOpen()) searchHistory(current) },
        // To the conversation before or after this one in the list.
        step(by) {
            const all = visibleThreads([...threads.values()], search.value), next = all[all.indexOf(rowOf(current)) + by]
            if (next) { openRow(next); showCurrent() }
        },
        nextUnread() {
            const all = shown()
            const start = all.indexOf(rowOf(current))+1
            const next = [...all.slice(start), ...all.slice(0,start)].find(t => t.asks || (unread(t) && !t.muted))
            if (next) { search.value = ''; openRow(next); showCurrent() }
        },
        markAllRead() {
            for (const t of listed([...threads.values()])) if (unread(t)) markAll(t)
            drawList()
        },
    }
}
