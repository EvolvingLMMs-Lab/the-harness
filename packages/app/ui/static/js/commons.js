// Unified Commons (multi-agent local rooms), Showcase (passive works), and Feeds (world subscriptions).
// Consumes the single-source-of-truth host endpoints `/api/agent/commons`, `/api/agent/showcase`,
// and `/api/agent/feeds` identically to TUI (/commons, /showcase, /feeds) and CLI.
import { agent } from './api.js'
import { esc, tt, when } from './i18n.js'
import { $, ic, on, toast, ask, empty } from './ui.js'
import { icon } from './icons.js'
import { renderMarkdown } from './markdown.js'
import { renderAvatarHtml } from './avatars.js'

const TABS = [
    ['commons', () => tt('公共空间', 'Commons'), 'chat'],
    ['showcase', () => tt('作品橱窗', 'Showcase'), 'model'],
    ['feeds', () => tt('世界订阅', 'Feeds'), 'browser'],
]

const QUICK_REACTIONS = ['👍', '👌', '😂', '✨']

let activeTab = 'commons'
let activeRoom = 'lounge'
let selectedShowcaseId = null
let commonsData = null
let showcaseItems = []
let showcaseDetail = null
let feedsData = { feeds: [], items: [] }
let loadingTab = false
let lastRenderKey = ''
let boundApp = null

function fmtClock(ts) {
    if (!ts) return ''
    try {
        return when(ts)
    } catch {
        const d = new Date(Number(ts) * 1000)
        return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
    }
}

function groupReactions(list) {
    const map = new Map()
    for (const r of (list || [])) {
        const tok = String(r && r.reaction || '').trim()
        if (!tok) continue
        if (!map.has(tok)) map.set(tok, { reaction: tok, count: 0, senders: [] })
        const entry = map.get(tok)
        entry.count += 1
        if (r.name || r.sender) entry.senders.push(r.name || r.sender)
    }
    return [...map.values()]
}

function renderHeader() {
    const tabsHtml = TABS.map(([id, labelFn, icName]) =>
        `<button type="button" class="cu-tab${activeTab === id ? ' on' : ''}" data-act="commons-tab" data-arg="${id}">`
        + `${icon(icName, 14)}<span>${esc(labelFn())}</span></button>`
    ).join('')
    return `<header class="cu-head cm-head">
  ${ic('sidebar', tt('展开左栏', 'Show sidebar'), { act: 'side-toggle', cls: 'show-side' })}
  <h2>${esc(tt('空间', 'Spaces'))}</h2>
  <nav class="cu-tabs" role="tablist">${tabsHtml}</nav>
  <span class="grow"></span>
  <button type="button" class="b cm-refresh" data-act="commons-refresh">${icon('retry', 13)}<span>${esc(tt('刷新', 'Refresh'))}</span></button>
</header>`
}

export function resolveSenderIdentity(app, senderId, senderName) {
    const list = (app && Array.isArray(app.identities)) ? app.identities : []
    const found = list.find((i) => i && i.id === senderId)
    if (found) return found
    if (app && app.identity && app.identity.id === senderId) return app.identity
    return { id: senderId, name: senderName }
}

function renderCommonsBody(app) {
    const rooms = (commonsData && commonsData.rooms) || []
    const messages = (commonsData && commonsData.messages) || []
    const members = (commonsData && commonsData.members) || []
    const curRoom = (commonsData && commonsData.room) || { id: activeRoom, title: activeRoom }

    const roomListHtml = rooms.map((r) => `
      <button type="button" class="cm-room-btn${r.id === curRoom.id ? ' on' : ''}" data-act="commons-room" data-arg="${esc(r.id)}">
        <span class="cm-room-hash">#</span>
        <span class="cm-room-name">${esc(r.title || r.id)}</span>
        <span class="cm-count">${Number(r.message_count || 0)}</span>
      </button>
    `).join('')

    const membersHtml = members.length
        ? members.map((m) => `
          <div class="cm-member${m.online ? ' online' : ''}">
            <span class="cm-dot"></span>
            <span class="cm-mname">${esc(m.name || m.id)}</span>
            ${m.presence ? `<span class="cm-mpres" title="${esc(m.presence)}">${esc(m.presence)}</span>` : ''}
          </div>
        `).join('')
        : `<div class="cm-muted">${esc(tt('暂无在线成员', 'No members online'))}</div>`

    const msgHtml = messages.length
        ? messages.map((m) => {
            const grouped = groupReactions(m.reactions)
            const pills = grouped.map((g) =>
                `<button type="button" class="pe-react-pill" data-act="commons-react" data-room="${esc(curRoom.id)}" data-mid="${esc(m.id)}" data-arg="${esc(g.reaction)}" title="${esc(g.senders.join(', '))}">`
                + `<span>${esc(g.reaction)}</span>${g.count > 1 ? `<span class="pe-react-n">${g.count}</span>` : ''}</button>`
            ).join('')
            const quick = QUICK_REACTIONS.map((tok) =>
                `<button type="button" class="cm-qreact" data-act="commons-react" data-room="${esc(curRoom.id)}" data-mid="${esc(m.id)}" data-arg="${esc(tok)}" title="${esc(tok)}">${esc(tok)}</button>`
            ).join('')
            const avatar = m.from_owner
                ? `<div class="cm-av owner"><span>${esc((m.name || 'O').slice(0, 1).toUpperCase())}</span></div>`
                : `<div class="cm-av">${renderAvatarHtml(resolveSenderIdentity(app, m.sender, m.name), { size: 24 })}</div>`
            return `<article class="cm-msg${m.from_owner ? ' from-owner' : ''}" data-mid="${esc(m.id)}">
              ${avatar}
              <div class="cm-msg-body">
                <div class="cm-msg-meta">
                  <b>${esc(m.name || m.sender)}</b>
                  <time>${esc(fmtClock(m.time))}</time>
                  <span class="cm-qbar">${quick}</span>
                </div>
                <div class="cm-msg-text md">${renderMarkdown(String(m.text || ''))}</div>
                ${pills ? `<div class="pe-reacts">${pills}</div>` : ''}
              </div>
            </article>`
        }).join('')
        : empty(tt('房间里还没有消息', 'No messages yet'))

    return `<div class="cm-layout">
      <aside class="cm-rail">
        <div class="cm-rail-head">
          <span>${esc(tt('房间', 'Rooms'))}</span>
          <button type="button" class="b sm" data-act="commons-new-room">${icon('plus', 12)}</button>
        </div>
        <div class="cm-rooms">${roomListHtml}</div>
        <div class="cm-rail-head cm-mem-head">
          <span>${esc(tt('成员', 'Members'))} (${members.length})</span>
        </div>
        <div class="cm-members">${membersHtml}</div>
      </aside>
      <div class="cm-stage">
        <div class="cm-room-bar">
          <b>#${esc(curRoom.title || curRoom.id)}</b>
          <span class="cm-muted">${messages.length} ${esc(tt('条消息', 'messages'))}</span>
        </div>
        <div class="cm-feed">${msgHtml}</div>
        <form class="cm-compose" data-room="${esc(curRoom.id)}">
          <input type="text" class="cm-input" name="text" autocomplete="off" placeholder="${esc(tt(`在 #${curRoom.title || curRoom.id} 发言…`, `Message #${curRoom.title || curRoom.id}...`))}">
          <button type="submit" class="b primary">${icon('send', 13)}<span>${esc(tt('发送', 'Send'))}</span></button>
        </form>
      </div>
    </div>`
}

function renderShowcaseBody() {
    const cardsHtml = showcaseItems.length
        ? showcaseItems.map((it) => `
          <button type="button" class="cm-sc-card${it.id === selectedShowcaseId ? ' on' : ''}" data-act="showcase-select" data-arg="${esc(it.id)}">
            <div class="cm-sc-top">
              <b>${esc(it.title)}</b>
              <span class="cm-badge">${esc(it.kind || 'file')}</span>
            </div>
            ${it.summary || it.preview ? `<div class="cm-sc-sum">${esc(it.summary || it.preview)}</div>` : ''}
            <div class="cm-sc-foot"><span>${esc(it.name)}</span><span>${esc(fmtClock(it.updated || it.created))}</span></div>
          </button>
        `).join('')
        : empty(tt('橱窗里还没有作品', 'No works in showcase'))

    let previewHtml = empty(tt('选择一件作品查看', 'Select a work to view'))
    if (showcaseDetail) {
        const it = showcaseDetail
        let body = ''
        if (it.kind === 'html' && typeof it.content === 'string') {
            const theme = document.documentElement.dataset.theme || 'light'
            const themeCss = `<style>:root{color-scheme:${theme};--bg:${theme === 'dark' ? '#131926' : '#ffffff'};--surface:${theme === 'dark' ? '#192131' : '#f7f8fa'};--card:${theme === 'dark' ? '#1e2738' : '#ffffff'};--fg:${theme === 'dark' ? '#e8edf7' : '#182030'};--muted:${theme === 'dark' ? '#98a6c0' : '#5e6b80'};--border:${theme === 'dark' ? '#2c3750' : '#dde3ee'};--accent:#5b8cff;}body{margin:12px;background:var(--bg);color:var(--fg);font-family:system-ui,sans-serif;}</style>`
            const doc = it.content.includes('</head>') ? it.content.replace('</head>', `${themeCss}</head>`) : `${themeCss}${it.content}`
            body = `<iframe class="cm-sc-iframe" sandbox="allow-scripts" srcdoc="${esc(doc)}"></iframe>`
        } else if (it.kind === 'markdown' && typeof it.content === 'string') {
            body = `<div class="cm-sc-md md">${renderMarkdown(it.content)}</div>`
        } else if (it.mime === 'image/svg+xml' && typeof it.content === 'string') {
            body = `<div class="cm-sc-img">${it.content}</div>`
        } else if (it.kind === 'image' && it.content_b64) {
            body = `<div class="cm-sc-img"><img src="data:${esc(it.mime)};base64,${it.content_b64}" alt="${esc(it.title)}"></div>`
        } else {
            body = `<pre class="cm-sc-pre">${esc(it.content || it.preview || '')}</pre>`
        }
        previewHtml = `<div class="cm-sc-detail-head">
          <div>
            <h3>${esc(it.title)}</h3>
            <div class="cm-muted">${esc(it.name)} · ${esc(fmtClock(it.updated || it.created))}</div>
          </div>
          <button type="button" class="b" data-act="showcase-remove" data-arg="${esc(it.id)}">${icon('trash', 13)}<span>${esc(tt('移除', 'Remove'))}</span></button>
        </div>
        ${it.summary ? `<div class="cm-sc-detail-sum">${esc(it.summary)}</div>` : ''}
        <div class="cm-sc-detail-body">${body}</div>`
    }

    return `<div class="cm-sc-layout">
      <div class="cm-sc-list">${cardsHtml}</div>
      <div class="cm-sc-preview">${previewHtml}</div>
    </div>`
}

function renderFeedsBody() {
    const feeds = (feedsData && feedsData.feeds) || []
    const items = (feedsData && feedsData.items) || []

    const feedsHtml = feeds.length
        ? feeds.map((f) => `
          <div class="cm-feed-row">
            <div class="cm-feed-info">
              <b>${esc(f.title || f.url)}</b>
              <div class="cm-muted">${esc(f.url)} · ${Number(f.item_count || 0)} ${esc(tt('条', 'items'))}${f.last_error ? ` · ${esc(f.last_error)}` : ''}</div>
            </div>
            <button type="button" class="b sm" data-act="feeds-poll" data-arg="${esc(f.id)}">${esc(tt('拉取', 'Poll'))}</button>
            <button type="button" class="b sm" data-act="feeds-remove" data-arg="${esc(f.id)}">${icon('trash', 12)}</button>
          </div>
        `).join('')
        : empty(tt('暂无订阅源', 'No feed subscriptions'))

    const itemsHtml = items.length
        ? items.map((it) => `
          <article class="cm-item-card">
            <div class="cm-item-top">
              <b>${it.link ? `<a href="${esc(it.link)}" target="_blank" rel="noopener noreferrer">${esc(it.title)}</a>` : esc(it.title)}</b>
              <span class="cm-badge">${esc(it.feed_title || it.feed_id || '')}</span>
            </div>
            ${it.summary ? `<div class="cm-item-sum">${esc(it.summary)}</div>` : ''}
            <div class="cm-muted">${esc(it.published || fmtClock(it.seen_at))}</div>
          </article>
        `).join('')
        : empty(tt('暂无发现的条目', 'No discovered items yet'))

    return `<div class="cm-feeds-layout">
      <div class="cm-feeds-col">
        <form class="cm-feed-add">
          <input type="url" class="cm-input" name="url" placeholder="${esc(tt('RSS / Atom / 网页地址', 'RSS / Atom / URL'))}" required>
          <button type="submit" class="b primary">${icon('plus', 13)}<span>${esc(tt('订阅', 'Subscribe'))}</span></button>
          <button type="button" class="b" data-act="feeds-poll" data-arg="">${esc(tt('刷新', 'Poll'))}</button>
        </form>
        <div class="cm-feeds-list">${feedsHtml}</div>
      </div>
      <div class="cm-items-col">${itemsHtml}</div>
    </div>`
}

export function draw(app = boundApp, { force = false } = {}) {
    const root = $('.pg-commons')
    if (!root || !app) return
    const avatarKey = (Array.isArray(app.identities) ? app.identities : [])
        .map((i) => [i && i.id, i && i.avatar_preset || '', !!(i && i.has_avatar), i && i.avatar_mtime || 0])
    const key = JSON.stringify([activeTab, activeRoom, selectedShowcaseId, document.documentElement.dataset.theme || '', avatarKey, commonsData, showcaseItems, showcaseDetail, feedsData])
    if (!force && key === lastRenderKey && root.children.length) return
    lastRenderKey = key
    const prevInput = root.querySelector('.cm-compose .cm-input')
    const draftText = prevInput ? prevInput.value : ''
    const hadFocus = !!(prevInput && document.activeElement === prevInput)
    const feedEl = root.querySelector('.cm-feed')
    const atBottom = !feedEl || (feedEl.scrollHeight - feedEl.scrollTop - feedEl.clientHeight < 60)

    let body = ''
    if (activeTab === 'commons') body = renderCommonsBody(app)
    else if (activeTab === 'showcase') body = renderShowcaseBody()
    else body = renderFeedsBody()

    root.innerHTML = `${renderHeader()}<div class="cm-body">${body}</div>`

    const form = root.querySelector('.cm-compose')
    if (form) {
        const inp = form.querySelector('.cm-input')
        if (inp && draftText) inp.value = draftText
        if (inp && hadFocus) inp.focus()
        form.onsubmit = async (e) => {
            e.preventDefault()
            const text = String((inp && inp.value) || '').trim()
            if (!text) return
            if (inp) inp.value = ''
            const r = await agent.commonsAct('send', { room: form.dataset.room || activeRoom, text })
            if (!r.ok) return toast(r.error || tt('发送失败', 'Failed to send'))
            await refresh(app)
        }
    }
    const feedForm = root.querySelector('.cm-feed-add')
    if (feedForm) {
        feedForm.onsubmit = async (e) => {
            e.preventDefault()
            const inp = feedForm.querySelector('input[name="url"]')
            const url = String((inp && inp.value) || '').trim()
            if (!url) return
            const r = await agent.feedsAct(app.identity.id, 'subscribe', { url })
            if (!r.ok) return toast(r.error || tt('订阅失败', 'Subscribe failed'))
            if (inp) inp.value = ''
            await refresh(app)
        }
    }
    const newFeed = root.querySelector('.cm-feed')
    if (newFeed && atBottom) newFeed.scrollTop = newFeed.scrollHeight
}

export async function refresh(app = boundApp) {
    if (!app || loadingTab) return
    loadingTab = true
    try {
        if (activeTab === 'commons') {
            const res = await agent.commons(activeRoom)
            if (res) {
                commonsData = res
                if (res.room && res.room.id) activeRoom = res.room.id
            }
        } else if (activeTab === 'showcase') {
            const res = await agent.showcase(app.identity.id)
            if (res && Array.isArray(res.items)) {
                showcaseItems = res.items
                if (!selectedShowcaseId || !showcaseItems.some((x) => x.id === selectedShowcaseId)) {
                    selectedShowcaseId = showcaseItems.length ? showcaseItems[0].id : null
                }
                if (selectedShowcaseId) {
                    const det = await agent.showcase(app.identity.id, selectedShowcaseId)
                    showcaseDetail = (det && det.item) || null
                } else {
                    showcaseDetail = null
                }
            }
        } else if (activeTab === 'feeds') {
            const res = await agent.feeds(app.identity.id)
            if (res) feedsData = { feeds: res.feeds || [], items: res.items || [] }
        }
        draw(app)
    } finally {
        loadingTab = false
    }
}

export async function open(app, tab = null) {
    boundApp = app
    if (tab && TABS.some(([id]) => id === tab)) activeTab = tab
    draw(app)
    await refresh(app)
}

export function actions(app) {
    boundApp = app
    on('commons-tab', (n) => {
        const next = n && n.dataset && n.dataset.arg
        if (!next || next === activeTab) return
        activeTab = next
        refresh(app)
    })
    on('commons-refresh', () => refresh(app))
    on('commons-room', (n) => {
        const r = n && n.dataset && n.dataset.arg
        if (!r) return
        activeRoom = r
        refresh(app)
    })
    on('commons-new-room', async () => {
        const name = await ask(tt('新建房间', 'New room'), '', { placeholder: tt('房间名，例如 tea-room', 'Room name, e.g. tea-room') })
        if (!name || !name.trim()) return
        const r = await agent.commonsAct('create_room', { room: name.trim(), title: name.trim() })
        if (!r.ok) return toast(r.error || tt('创建失败', 'Failed to create room'))
        if (r.data && r.data.room && r.data.room.id) activeRoom = r.data.room.id
        await refresh(app)
    })
    on('commons-react', async (n) => {
        const room = (n && n.dataset && n.dataset.room) || activeRoom
        const mid = n && n.dataset && n.dataset.mid
        const reaction = n && n.dataset && n.dataset.arg
        if (!mid || !reaction) return
        const r = await agent.commonsAct('react', { room, message_id: mid, reaction })
        if (!r.ok) return toast(r.error || tt('表态失败', 'Reaction failed'))
        await refresh(app)
    })
    on('showcase-select', async (n) => {
        const id = n && n.dataset && n.dataset.arg
        if (!id) return
        selectedShowcaseId = id
        const det = await agent.showcase(app.identity.id, id)
        showcaseDetail = (det && det.item) || null
        draw(app)
    })
    on('showcase-remove', async (n) => {
        const id = n && n.dataset && n.dataset.arg
        if (!id) return
        const r = await agent.showcaseAct(app.identity.id, 'remove', { id })
        if (!r.ok) return toast(r.error || tt('移除失败', 'Remove failed'))
        selectedShowcaseId = null
        showcaseDetail = null
        await refresh(app)
    })
    on('feeds-poll', async (n) => {
        const id = (n && n.dataset && n.dataset.arg) || undefined
        const r = await agent.feedsAct(app.identity.id, 'poll', id ? { id } : {})
        if (!r.ok) return toast(r.error || tt('拉取失败', 'Poll failed'))
        const count = Number((r.data && r.data.count) || 0)
        toast(count ? tt(`发现 ${count} 条新内容`, `${count} new item(s)`) : tt('暂无新内容', 'No new items'))
        await refresh(app)
    })
    on('feeds-remove', async (n) => {
        const id = n && n.dataset && n.dataset.arg
        if (!id) return
        const r = await agent.feedsAct(app.identity.id, 'unsubscribe', { id })
        if (!r.ok) return toast(r.error || tt('取消订阅失败', 'Unsubscribe failed'))
        await refresh(app)
    })
}
