// The app: the left column (sidebar.js), the conversation with its title bar, transcript (thread.js),
// composer (composer.js) and status bar (statusbar.js), the side panel (panel.js), Settings and the
// calendar over them. This file holds what they share: the state read from the host, how it is kept
// up to date, and the frame's own actions and keys.
//
// Following the life. The open conversation comes by its own stream, and the host's pulse says when
// something else changed; nothing else is read again until then. Without the stream the conversation is
// asked every 250 ms while something goes on for it or was just sent, every 1.5 s otherwise.
// With the page closed the life goes on.
import { mountUnifiedShell } from './unified_shell.js'
import { SHELL_PAGES, isPartnerPage } from './shell_logic.js'
import { get, post, failed, onReach, unreachable, agent } from './api.js'
import { esc, problemLines, tt, when, setLanguage, onLanguageChange, word } from './i18n.js'
import { $, ic, tips, toast, said, ask, dialog, closeDialog, escapeDialog, dialogOpen, wireDialogs, wireActions, on, menu, closeMenu, menuOpen, loading, problem, copy, opening, closed } from './ui.js'
import { icon } from './icons.js'
import { sortIdentities } from './settings_logic.js'
import { prefs, perIdentity, resolveRestoredChat } from './prefs.js'
import * as keys from './keys.js'
import { openPalette, closePalette, paletteOpen, openShortcuts, shortcutsOpen, buildViewCommands } from './palette.js'
import * as sidebar from './sidebar.js'
import * as thread from './thread.js'
import { reconcilePending, collectPreviewHandoff } from './chat.js'
import { attachmentUrl } from './attachments.js'
import * as composer from './composer.js'
import { chatBarState, lifeState } from './chat-state.js'
import * as statusbar from './statusbar.js'
import * as panel from './panel.js'
import * as settings from './settings.js'
import * as calendar from './calendar.js'
import * as commons from './commons.js'
import * as onboarding from './onboarding.js'
import { newAgent } from './new_agent.js'
import { refreshPortraitTheme } from './avatars.js'
import * as update from './update.js'
import * as titlebar from './titlebar.js'
import * as sash from './sash.js'
import * as contextmenu from './contextmenu.js'
import { mountAttachments, openLightboxFromButton } from './attachments.js'
import { exportChatMarkdown } from './export.js'
import { localFileContext, revealInFileManager } from './file-reveal.js'
import * as steps from './steps.js'
import { isWorkspace, nameOf, ordered, stateText, whereOf } from './workspaces.js'
import { byMessage, draftOf, draftText, isDraft } from './branches.js'
import { excerpt } from './talk_logic.js'
import * as plugins from './plugins.js'
import * as consent from './consent.js'
import * as objects from './objects.js'
import { label as inboxLabel } from './inbox.js'

// Milliseconds between two reads of the open chat: while it is at work, and otherwise; of the
// list and the life; of usage and the models.
const LIVE_MS = 250, IDLE_MS = 1500, LIST_MS = 1500, SLOW_MS = 60000, USAGE_MS = 5000
// After something was sent or stopped, the chat is read at the fast pace this long whatever it says.
const EXPECT_MS = 4000
// Standard cursor pagination page size (initial load and scroll-up history fetch).
const INITIAL_CHAT_LIMIT = 200

const lastChats = perIdentity('identity.lastChat')
const workspaceOrder = perIdentity('workspaces.order') // paths, as this window lists them
// A branch in which nothing was said is nowhere yet, and is not come back to.
const rememberIdentityChat = (identityId, chat) => { if (identityId && chat && !isDraft(chat)) lastChats.set(identityId, chat) }

// What the app keeps for each chat, under the chat's name. A name can come from the address, so these have no prototype: __proto__ is one more name.
const BY_CHAT = ['records', 'pending', 'handoff', 'meta', 'last', 'live', 'waiting', 'loaded', 'problems', 'hasMore', 'loadingOlder']
const byChat = () => ({ ...Object.fromEntries(BY_CHAT.map((name) => [name, Object.create(null)])), works: new Map(), opened: new Map(), stopping: new Map() })
const app = window.harnessApp = {
    identity: { id: null, name: '' }, identities: [], life: { busy: [], stopping: [] }, chats: [], workspaces: [], chat: 'main',
    ...byChat(),
    usage: {}, view: 'chat', section: null, values: {}, schema: {},
    expect: 0, workspaceStats: {},
}
// `chat` is the conversation that is open, or the path of the workspace whose window is (workspaces.js).
// The files, the changes and the terminal beside it are of that workspace, else of the agent's work directory.
app.workspace = (path = app.chat) => app.workspaces.find((w) => w.workspace === path) || null
app.workspaceName = (path) => (app.workspace(path) || {}).title || (path.startsWith('/App/terminal/') ? nameOf(path) : '')
app.chatScope = () => (isWorkspace(app.chat) ? { workspace: app.chat } : { chat: 'main' })
app.orderWorkspaces = (order) => {
    workspaceOrder.set(app.identity.id, order)
    app.workspaces = ordered(app.workspaces, order)
    sidebar.draw(app)
}
const windows = () => [...app.chats, ...app.workspaces.map((w) => ({ chat: w.workspace }))]
const lastSseBusyAt = {}
const navHistory = []
let navIndex = -1
let navJumping = false

app.canNavBack = () => navIndex > 0
app.canNavForward = () => navIndex >= 0 && navIndex < navHistory.length - 1
app.navBack = () => {
    if (!app.canNavBack()) return
    navIndex -= 1
    navJumping = true
    openChat(navHistory[navIndex]).finally(() => { navJumping = false })
}
app.navForward = () => {
    if (!app.canNavForward()) return
    navIndex += 1
    navJumping = true
    openChat(navHistory[navIndex]).finally(() => { navJumping = false })
}
// Something goes on for the conversation, or was just sent there.
app.busy = (chat) => !!app.live[chat] || (app.life.busy || []).includes(chat)
// Whether the host says so of a conversation: `name` is busy or stopping.
const setLife = (name, chat, on) => { app.life[name] = [...(app.life[name] || []).filter((c) => c !== chat), ...(on ? [chat] : [])] }
// What goes on is to stop: the host says so, or was asked for it and has said nothing since of what became of that (app.stopping).
app.isStopping = (chat = app.chat) => app.busy(chat) && (app.stopping.has(chat) || (app.life.stopping || []).includes(chat))
// The list's row of a conversation (the open one by default), or what its own record says of it.
app.row = (chat = app.chat) => app.chats.find((c) => c.chat === chat)
    || (isWorkspace(chat) ? { chat, kind: 'workspace', title: app.workspaceName(chat) || chat } : null)
    || { chat, kind: chat === 'main' ? 'main' : isDraft(chat) ? 'branch' : (app.meta[chat] || {}).kind || 'place', title: (app.meta[chat] || {}).title || (isDraft(chat) ? '' : chat), branched: (app.meta[chat] || {}).branched }
const row = () => app.row()


function theme(choice) {
    const system = matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark'
    const next = choice === 'light' || choice === 'dark' ? choice : system
    document.documentElement.dataset.theme = next
    try { localStorage.setItem('harness.theme', next) } catch { /* the next start follows the system */ }
    refreshPortraitTheme(app.identities)
}
const narrow = () => matchMedia('(max-width: 699px)').matches

// ── the frame ──
function frame() {
    document.body.innerHTML = `
<div class="app${prefs.get('side.hidden', false) ? ' side-hidden' : ''}" data-view="chat">
${titlebar.frameHtml()}
<div class="app-body">
${sidebar.frameHtml()}
${sash.sashHtml('side')}
<div class="pg-main">
  <div class="pg-stage">
    <header class="pg-bar">
      ${ic('sidebar', tt('展开左栏', 'Show sidebar'), { act: 'side-toggle', keys: keys.keysOf('sidebar'), cls: 'show-side' })}
      <div class="pg-crumb"><h1 class="title"></h1></div>
      <span class="state"></span>
      <span class="grow"></span>
      ${ic('search', tt('查找', 'Find'), { act: 'find', keys: keys.keysOf('find') })}
      ${ic('terminal', tt('终端', 'Terminal'), { act: 'terminal-toggle', keys: keys.keysOf('terminal'), cls: 'term-toggle', attrs: 'aria-pressed="false"' })}
      ${ic('moreVert', tt('更多操作', 'More actions'), { act: 'chat-more' })}
      ${ic('overview', tt('展开右侧面板', 'Show side panel'), { act: 'tools-toggle', keys: keys.keysOf('tools'), cls: 'overview-toggle', attrs: 'aria-pressed="false"' })}
    </header>
    <div class="pg-reach" hidden></div>
    <div class="pg-canvas">
      <div class="pg-center">
        <section class="pg-chatarea" aria-label="${tt('对话', 'Chat')}">
          ${thread.frameHtml()}
          <div class="pg-composer-dock">
            <div class="pg-diffbar" hidden></div>
            ${composer.frameHtml()}
            ${statusbar.frameHtml()}
          </div>
          <aside class="pg-ov-float" aria-label="${tt('概览', 'Overview')}" hidden></aside>
          <div class="pg-drop" aria-hidden="true"><span>${icon('plus')}${tt('松手，作为下一条消息的附件', 'Drop to attach to your next message')}</span></div>
        </section>
        ${sash.sashHtml('terminal')}
        <section class="pg-term-drawer" aria-label="${tt('终端', 'Terminal')}" hidden></section>
      </div>
    </div>
  </div>
  ${sash.sashHtml('panel')}
  <div class="pg-panel-backdrop" data-act="tools-close" aria-hidden="true"></div>
  <section class="pg-panel" aria-label="${tt('右侧面板', 'Side panel')}" hidden>
    <header class="pg-panel-head"></header>
    <div class="pg-panel-stage"><div class="pg-pane"></div></div>
  </section>
</div>
<section class="pc"></section>
<section class="pg-commons" aria-label="${tt('公共空间', 'Commons')}"></section>
<section class="pg-settings" aria-label="${tt('设置', 'Settings')}"><nav></nav>${sash.sashHtml('side')}<div class="pane"></div></section>
<div class="pg-layer"></div>
</div>
</div>`
    wireDialogs()
    mountAttachments()
    titlebar.start(app)
    sidebar.mount(app); thread.mount(app); composer.mount(app)
    reach(unreachable())
}

// The host does not answer: say so over the chat, and keep asking (the polling goes on).
function reach(down) {
    const bar = $('.pg-reach'); if (!bar) return
    bar.hidden = !down
    bar.innerHTML = down ? `${icon('alert')}<span><b>${esc(down.error)}</b> ${esc(down.fix)}</span><button type="button" class="b" data-act="refresh">${esc(tt('重试', 'Try again'))}</button>` : ''
}

// ── the chat ──
function drawDiffBar() {
    const bar = $('.pg-diffbar')
    if (!bar) return
    const ws = app.workspaceStats
    const dirty = ws && ws.is_git ? Number(ws.dirty_count || 0) : 0
    if (!dirty) { bar.hidden = true; bar._html = ''; return }
    const added = Number(ws.diff_added || 0), removed = Number(ws.diff_removed || 0)
    const stats = `${added ? `<b class="c-done">+${added}</b>` : ''}${removed ? `<b class="c-failed">-${removed}</b>` : ''}`
    const html = `<button type="button" class="diffbar-btn" data-act="tool" data-arg="changes">`
        + `${icon('changes', 13)}<span class="diffbar-txt">${esc(tt(`${dirty} 个文件已改动`, `${dirty} file${dirty === 1 ? '' : 's'} changed`))}</span>`
        + (stats ? `<span class="diffbar-stat">${stats}</span>` : '')
        + `<span class="grow"></span><span class="diffbar-cta">${esc(tt('查看', 'View'))}${icon('right', 12)}</span></button>`
    bar.hidden = false
    if (bar._html !== html) { bar._html = html; bar.innerHTML = html }
}
app.updateWorkspaceStats = (ws) => {
    app.workspaceStats = ws || {}
    if (app.view === 'chat') { drawDiffBar(); statusbar.draw(app) }
}
function drawBar() {
    const c = row()
    const titleEl = $('.pg-bar .title')
    const workspace = app.workspace()
    if (titleEl) { titleEl.textContent = sidebar.title(c); titleEl.title = whereOf(workspace) }
    const s = $('.pg-bar .state'), busy = app.busy(app.chat) || c.busy
    const stopping = app.isStopping(app.chat)
    const presence = (app.life && app.life.presence && typeof app.life.presence.text === 'string') ? app.life.presence.text.trim() : ''
    const { text, kind } = chatBarState({ paused: app.life.paused, state: app.life.state, problem: app.life.problem, stopping, busy, presence })
    s.className = kind ? `state ${kind}` : 'state'
    s.textContent = [stateText(workspace), text].filter(Boolean).join(' · ')
    s.title = kind === 'presence' ? presence : problemLines(app.life.problem).join('\n')
}
function drawChat(opts = {}) {
    cancelStreamDraw()
    if (app.view !== 'chat') return
    drawBar(); drawDiffBar()
    if (app.identity && app.identity.moved) {
        const feed = $('.pg-feed')
        if (feed) {
            feed.innerHTML = `<div class="st-problem"><h3>${esc(app.identity.name || app.identity.id)}</h3><p>${tt('已在此设备停用', 'Retired on this device')}</p><div class="btns"><button type="button" class="b" data-act="identity-unretire">${tt('重新启用', 'Re-enable')}</button></div></div>`
        }
        composer.draw(app); statusbar.draw(app)
        return
    }
    thread.draw(app, opts); composer.draw(app); statusbar.draw(app)
}
app.drawChat = drawChat
app.addPending = (chat, entry) => {
    app.pending[chat] = [...(app.pending[chat] || []), entry]
    if (app.view === 'chat' && app.chat === chat) { drawChat(); thread.toLatest() }
}
app.dropPending = (chat, clientId) => {
    const cur = app.pending[chat]
    if (!cur || !cur.length) return
    const next = cur.filter((p) => p.clientId !== clientId)
    if (next.length) app.pending[chat] = next; else delete app.pending[chat]
    if (app.view === 'chat' && app.chat === chat) drawChat()
}
function revokeBlobUrl(url) {
    if (typeof url === 'string' && url.startsWith('blob:') && typeof URL !== 'undefined' && typeof URL.revokeObjectURL === 'function') {
        try { URL.revokeObjectURL(url) } catch { /* ignore */ }
    }
}
function revokePendingBlobs(entries) {
    for (const entry of (Array.isArray(entries) ? entries : [])) {
        for (const f of (Array.isArray(entry && entry.files) ? entry.files : [])) {
            if (f && f.previewUrl) revokeBlobUrl(f.previewUrl)
        }
    }
}
function clearHandoff(chat) {
    const bag = app.handoff && app.handoff[chat]
    if (!bag) return
    for (const url of Object.values(bag)) revokeBlobUrl(url)
    delete app.handoff[chat]
}
function handOffPending(chat, pending, record) {
    const { handoffs, orphanBlobs } = collectPreviewHandoff(pending, record)
    for (const blobUrl of orphanBlobs) revokeBlobUrl(blobUrl)
    for (const { id, blobUrl, file } of handoffs) {
        const serverUrl = attachmentUrl({ ...file, previewUrl: '' }, { identity: app.identity.id, chat })
        if (!app.handoff[chat]) app.handoff[chat] = {}
        const prev = app.handoff[chat][id]
        if (prev && prev !== blobUrl) revokeBlobUrl(prev)
        app.handoff[chat][id] = blobUrl
        if (!serverUrl || typeof Image === 'undefined') continue
        const img = new Image()
        img.addEventListener('load', () => {
            if (!app.handoff[chat] || app.handoff[chat][id] !== blobUrl) return
            delete app.handoff[chat][id]
            if (!Object.keys(app.handoff[chat]).length) delete app.handoff[chat]
            revokeBlobUrl(blobUrl)
            if (app.view === 'chat' && app.chat === chat) drawChat()
        }, { once: true })
        img.src = serverUrl
    }
}
// The host has it: by which id it is found again, among the messages or those that wait.
app.confirmPending = (chat, clientId, ids) => {
    const hit = (app.pending[chat] || []).find((p) => p.clientId === clientId)
    if (!hit) return
    Object.assign(hit, ids)
    settlePending(chat, app.records[chat] || [])
    if (app.view === 'chat' && app.chat === chat) drawChat()
}
function settlePending(chat, records) {
    if (!app.pending[chat]?.length) return
    const left = reconcilePending(app.pending[chat], records, app.waiting[chat], {
        onAck: (p, r) => handOffPending(chat, p, r),
        onWaiting: (p) => revokePendingBlobs([p]),
    })
    if (left.length) app.pending[chat] = left; else delete app.pending[chat]
}

// Read the open conversation: the messages after those that are held, and what goes on for it.
let identityEpoch = 0
let identityAbort = typeof AbortController === 'function' ? new AbortController() : null
const identitySignal = () => (identityAbort ? identityAbort.signal : undefined)
let pulling = null // { epoch, promise }
function pull(opts = {}) {
    const epoch = identityEpoch
    if (!pulling || pulling.epoch !== epoch) {
        const promise = read({ ...opts, epoch }).finally(() => {
            if (pulling && pulling.promise === promise) pulling = null
        })
        pulling = { epoch, promise }
    }
    return pulling.promise
}
// `older`: the stream said since how it is, so of what goes on this says nothing.
function applyChatPayload(id, chat, got, { fromStream = false, initial = false, older = false, epoch = identityEpoch } = {}) {
    if (epoch !== identityEpoch || app.chat !== chat || app.identity.id !== id) return
    delete app.problems[chat]
    app.loaded[chat] = true
    if (got.meta) {
        const known = app.meta[chat]
        if (known && (got.meta.earlier || 0) !== (known.earlier || 0)) { // messages were put before those shown: read it anew
            app.meta[chat] = got.meta
            delete app.records[chat]; delete app.last[chat]
            closeChatStream()
            read({ epoch }).finally(() => { if (epoch === identityEpoch && app.chat === chat) ensureChatStream() })
            return
        }
        const prevTitle = (app.meta[chat] || {}).title
        app.meta[chat] = got.meta
        const hit = app.chats.find((c) => c.chat === chat)
        if (hit && got.meta.title && hit.title !== got.meta.title) {
            hit.title = got.meta.title
            sidebar.draw(app)
        } else if (got.meta.title && got.meta.title !== prevTitle) {
            sidebar.draw(app)
        }
    }
    const wasBusy = app.busy(chat)
    const fresh = got.records || []
    let unseen = []
    let addedRecords = false
    if (fresh.length) {
        const lastSeq = app.last[chat] || 0
        if (lastSeq === 0 && !fromStream) {
            const prev = app.records[chat] || []
            const same = prev.length === fresh.length
                && prev.every((r, i) => r && fresh[i] && r.seq === fresh[i].seq && r.event === fresh[i].event)
            if (!same) {
                app.records[chat] = fresh
                const maxRecSeq = fresh.reduce((m, r) => (typeof r.seq === 'number' && r.seq > m ? r.seq : m), 0)
                app.last[chat] = Math.max(maxRecSeq, typeof got.newest_seq === 'number' ? got.newest_seq : 0)
                unseen = fresh
                addedRecords = true
            }
            if (typeof got.has_more === 'boolean') app.hasMore[chat] = got.has_more
            else if (got.complete === true) app.hasMore[chat] = false
        } else {
            unseen = fresh.filter((r) => r.seq > lastSeq)
            const again = new Map(fresh.filter((r) => r.seq <= lastSeq).map((r) => [r.seq, r])) // another state than before: it was sent
            if (again.size) { app.records[chat] = (app.records[chat] || []).map((r) => again.get(r.seq) || r); addedRecords = true }
            if (unseen.length) {
                app.records[chat] = [...(app.records[chat] || []), ...unseen]
                app.last[chat] = unseen.reduce((m, r) => (typeof r.seq === 'number' && r.seq > m ? r.seq : m), lastSeq)
                addedRecords = true
            }
        }
    } else if (!fromStream && (app.last[chat] || 0) === 0) {
        if (typeof got.newest_seq === 'number' && got.newest_seq > 0) app.last[chat] = got.newest_seq
        if (typeof got.has_more === 'boolean') app.hasMore[chat] = got.has_more
    }
    if (!older) {
        app.live[chat] = got.live || null
        app.waiting[chat] = got.waiting || []
        if (typeof got.state === 'string') { app.life.state = got.state; app.life.problem = got.problem }
    }
    settlePending(chat, unseen)
    if (!older && typeof got.busy === 'boolean') {
        if (fromStream) lastSseBusyAt[chat] = Date.now()
        setLife('busy', chat, got.busy)
        setLife('stopping', chat, got.busy && got.stopping)
        if (!got.busy || got.stopping) app.stopping.delete(chat) // what follows is not what was asked to stop
    }
    const nowBusy = app.busy(chat)
    if (fromStream && !initial && !addedRecords && wasBusy === nowBusy) {
        scheduleStreamDraw(epoch, id, chat)
    } else {
        cancelStreamDraw()
        drawChat()
    }
    readSteps(chat)
    if (!initial && (wasBusy !== nowBusy || addedRecords)) {
        const turnFinished = wasBusy && !nowBusy
        panel.scheduleOverviewRefresh(app, turnFinished ? 300 : 600, { force: turnFinished })
    }
    if (fresh.length) {
        if (!document.hidden) {
            const hit = app.chats.find((c) => c.chat === chat)
            if (hit && hit.unread) { hit.unread = 0; sidebar.draw(app) }
            seen(id, chat).finally(() => tick())
        } else {
            tick()
        }
    }
}

// The person has seen what the open conversation has. The window of a workspace has only some messages of the main one: these are not
// marked as read there, unless nothing else is new in it (`list`).
const seen = (id, chat) => (isWorkspace(chat) ? Promise.resolve() : agent.opened(id, chat))

// What the agent did for a conversation, from the first message that is held on. While it is read once, that it is to be read again is only noted.
const readingSteps = new Map() // by conversation
async function readSteps(chat = app.chat, { earlier = false } = {}) {
    const id = app.identity.id, epoch = identityEpoch, going = readingSteps.get(chat)
    if (going?.epoch === epoch) {
        going.again = true
        going.earlier ||= earlier
        return going.promise
    }
    const now = { epoch, again: true, earlier }
    readingSteps.set(chat, now)
    now.promise = (async () => {
        while (now.again && epoch === identityEpoch) {
            const held = app.works.get(chat), first = app.records[chat]?.[0], from = app.hasMore[chat] && first ? first.time : 0
            const older = now.earlier && held
            Object.assign(now, { again: false, earlier: false })
            const asked = older ? { since: from, ...(held.length ? { before: held[0].work } : {}) } : held?.length ? steps.toAsk(held) : { since: from }
            for (let before = asked.before; before !== null;) {
                const got = await agent.steps(id, chat, { ...asked, ...(before == null ? {} : { before }) }, { signal: identitySignal() })
                if (epoch !== identityEpoch) return
                if (!got) break
                app.works.set(chat, steps.withGiven(app.works.get(chat) || [], got.works, before == null && got.before == null ? asked : {}))
                before = got.before
                if (app.view === 'chat' && app.chat === chat) drawChat({ anchorPrepend: !!older })
            }
            for (const work of app.works.get(chat) || []) for (const step of work.steps) readStep(chat, step)
            if (older) now.again = true // what is new since
        }
    })().finally(() => { if (readingSteps.get(chat) === now) readingSteps.delete(chat) })
    return now.promise
}
// All that is known of a step that is open, once more if something became of it since.
async function readStep(chat, step) {
    const epoch = identityEpoch, name = `step ${step.step}`, known = () => app.opened.get(chat)?.get(name)
    if (!known() || known().state === step.state) return
    known().state = step.state
    const got = await agent.steps(app.identity.id, chat, { step: step.step }, { signal: identitySignal() })
    if (epoch !== identityEpoch || !known()) return
    app.opened.get(chat).set(name, got ? got.step : { state: step.state, problem: (failed.get('/api/agent/steps') || {}).error || tt('无法加载', 'Could not load') })
    if (app.view === 'chat' && app.chat === chat) drawChat()
}
function toggleOpened(name, on) {
    const opened = app.opened.get(app.chat) || new Map()
    app.opened.set(app.chat, opened)
    if (on || name.startsWith('work ')) opened.set(name, on)
    else opened.delete(name)
    drawChat()
}
function toggleStep(name, work) {
    const step = app.works.get(app.chat).find((one) => one.work === Number(work)).steps.find((one) => one.step === name), on = !app.opened.get(app.chat)?.get(`step ${name}`)
    if (on) toggleOpened(`work ${work}`, true) // it stays open when the work is over
    toggleOpened(`step ${name}`, on && {})
    if (on) readStep(app.chat, step)
}

const STREAM_DRAW_MIN_MS = 40
let streamDrawTimer = null, streamDrawRaf = null, lastStreamDrawAt = 0
function cancelStreamDraw() {
    if (streamDrawTimer !== null) { clearTimeout(streamDrawTimer); streamDrawTimer = null }
    if (streamDrawRaf !== null && typeof cancelAnimationFrame === 'function') {
        cancelAnimationFrame(streamDrawRaf)
    }
    streamDrawRaf = null
}
function scheduleStreamDraw(epoch, id, chat) {
    if (typeof requestAnimationFrame !== 'function') {
        drawChat()
        return
    }
    if (streamDrawTimer !== null || streamDrawRaf !== null) return
    const flush = () => {
        streamDrawRaf = null
        if (epoch !== identityEpoch || app.view !== 'chat' || app.chat !== chat || app.identity.id !== id) return
        lastStreamDrawAt = Date.now()
        drawChat()
    }
    const wait = Math.max(0, STREAM_DRAW_MIN_MS - (Date.now() - lastStreamDrawAt))
    if (wait > 0) {
        streamDrawTimer = setTimeout(() => {
            streamDrawTimer = null
            streamDrawRaf = requestAnimationFrame(flush)
        }, wait)
    } else {
        streamDrawRaf = requestAnimationFrame(flush)
    }
}

let chatStream = null, streamKey = '', streamUp = false
function closeChatStream() {
    cancelStreamDraw()
    if (chatStream) { try { chatStream.close() } catch { /* ignore */ } chatStream = null }
    streamKey = ''; streamUp = false
}
function ensureChatStream() {
    const id = app.identity.id, chat = app.chat, epoch = identityEpoch
    if (!id || app.view !== 'chat' || typeof EventSource !== 'function') { closeChatStream(); return }
    const want = `${epoch}:${id}/${chat}`
    if (chatStream && streamKey === want && chatStream.readyState !== EventSource.CLOSED) return
    closeChatStream()
    streamKey = want
    const es = agent.chatStream(id, chat, app.last[chat] || 0)
    chatStream = es
    es.onopen = () => { if (chatStream === es && epoch === identityEpoch) streamUp = true }
    es.addEventListener('chat', (ev) => {
        if (chatStream !== es || epoch !== identityEpoch) return
        streamUp = true
        try { applyChatPayload(id, chat, JSON.parse(ev.data), { fromStream: true, epoch }) } catch { /* ignore */ }
    })
    es.onerror = () => { if (chatStream === es) streamUp = false }
}

async function read({ initial = false, epoch = identityEpoch } = {}) {
    const chat = app.chat, id = app.identity.id
    if (!id) return
    const after = app.last[chat] || 0, heard = lastSseBusyAt[chat]
    const got = await agent.chat(id, chat, after, { limit: after === 0 ? INITIAL_CHAT_LIMIT : 0 }, { signal: identitySignal(), low: false })
    if (epoch !== identityEpoch || app.chat !== chat || app.identity.id !== id) return
    if (!got) {
        if (!app.loaded[chat]) app.problems[chat] = failed.get('/api/agent/chat')
        return drawChat()
    }
    applyChatPayload(id, chat, got, { initial, epoch, older: lastSseBusyAt[chat] !== heard })
}
app.loadOlder = async (chat = app.chat) => {
    const id = app.identity && app.identity.id, epoch = identityEpoch
    if (!id || !chat || !app.hasMore[chat] || app.loadingOlder[chat]) return
    let before = null
    for (const r of (app.records[chat] || [])) {
        if (r && typeof r.seq === 'number' && r.seq > 0 && (before === null || r.seq < before)) before = r.seq
    }
    if (before === null || before <= 1) {
        app.hasMore[chat] = false
        if (app.view === 'chat' && app.chat === chat) drawChat()
        return
    }
    app.loadingOlder[chat] = true
    if (app.view === 'chat' && app.chat === chat) drawChat()
    let got = null
    try {
        got = await agent.chat(id, chat, 0, { before, limit: INITIAL_CHAT_LIMIT }, { signal: identitySignal(), low: false })
    } finally {
        if (epoch === identityEpoch && app.identity.id === id) delete app.loadingOlder[chat]
    }
    if (epoch !== identityEpoch || app.identity.id !== id) return
    if (!got) {
        if (app.view === 'chat' && app.chat === chat) drawChat()
        return
    }
    const older = Array.isArray(got.records) ? got.records : []
    if (older.length) app.records[chat] = [...older, ...(app.records[chat] || [])]
    app.hasMore[chat] = Boolean(got.has_more) && older.length > 0
    if (app.view === 'chat' && app.chat === chat) drawChat({ anchorPrepend: older.length > 0 })
    if (older.length) await readSteps(chat, { earlier: true })
}
const active = () => app.view === 'chat' && (app.busy(app.chat) || Date.now() < app.expect)
let timer = null
function loop() {
    clearTimeout(timer)
    const epoch = identityEpoch
    timer = setTimeout(async () => {
        if (epoch !== identityEpoch) return
        if (app.view === 'chat' && app.identity.id && !streamUp) await pull()
        if (epoch === identityEpoch) loop()
    }, streamUp ? 4000 : (active() && !document.hidden ? LIVE_MS : IDLE_MS))
}
// Something was just sent, stopped or changed: read now, and keep the fast pace for a moment.
app.kick = async () => {
    const epoch = identityEpoch
    app.expect = Date.now() + EXPECT_MS
    if (pulling && pulling.epoch === epoch) await pulling.promise
    if (epoch !== identityEpoch) return
    await pull()
    if (epoch === identityEpoch) loop()
}

let userNavigated = false
// Without a partner the pages are there and have nothing to open.
const alone = (page) => !app.identity.id && (settings.closeSettings(app), app.shell?.show(page), true)
async function openChat(chat) {
    if (alone('work')) return
    userNavigated = true
    if (!navJumping && navHistory[navIndex] !== chat) {
        navHistory.splice(navIndex + 1)
        navHistory.push(chat)
        if (navHistory.length > 50) navHistory.shift()
        navIndex = navHistory.length - 1
    }
    const root = $('.app')
    const prevChat = app.chat, keyboard = document.activeElement
    if (app.view === 'chat') composer.leave(app)
    if (prevChat && prevChat !== chat) clearHandoff(prevChat)
    app.shell?.show('work')
    app.view = 'chat'; app.chat = chat
    rememberIdentityChat(app.identity && app.identity.id, chat)
    const hit = app.chats.find((c) => c.chat === chat)
    if (hit) hit.unread = 0
    root.dataset.view = 'chat'; root.classList.remove('side-open')
    settings.closeSettings(app)
    composer.show(app)
    const myEpoch = identityEpoch
    if (prevChat !== chat) app.workspaceStats = {}
    sidebar.draw(app); drawChat(); panel.syncOpen(app)
    if (app.identity && app.identity.moved) return
    if (pulling && pulling.epoch === myEpoch) await pulling.promise
    if (identityEpoch !== myEpoch || app.chat !== chat) return
    await pull({ initial: true })
    if (identityEpoch !== myEpoch || app.chat !== chat) return
    ensureChatStream()
    loop()
    if (app.view !== 'chat') return
    seen(app.identity.id, chat).finally(() => tick())
    // One can write now, unless the person has put the keyboard elsewhere while the conversation was read.
    if ([keyboard, document.body].includes(document.activeElement) && !document.querySelector('.pg-layer.open')) composer.focus()
}
app.openChat = openChat

// ── branches ──
app.branchFrom = (r) => {
    const chat = draftOf(r.id)
    composer.prepare(app.identity.id, chat, draftText(r))
    return openChat(chat)
}
// A branch with all that was answered. What the person said last without an answer is not taken along: to send that again, changed, is to branch from it.
app.branchFromLast = () => {
    const last = (app.records[app.chat] || []).findLast((r) => r.id && r.event !== 'user')
    if (last) return app.branchFrom(last)
    toast(tt('空', 'Empty'))
}
// Something was said in a branch that was not there before: what is kept for it goes to the conversation it is now. Gives that.
app.branched = (draft, chat) => {
    const id = app.identity.id
    if (app.pending[draft]) app.pending[chat] = [...(app.pending[chat] || []), ...app.pending[draft]]
    delete app.pending[draft]
    for (let i = 0; i < navHistory.length; i++) if (navHistory[i] === draft) navHistory[i] = chat
    if (app.view === 'chat' && app.chat === draft) {
        for (const name of ['records', 'last', 'loaded', 'hasMore', 'meta']) if (app[name][draft] !== undefined) app[name][chat] = app[name][draft]
        composer.prepare(id, chat, composer.written(app))
        openChat(chat)
    }
    composer.prepare(id, draft, { text: '', files: [] })
    for (const name of BY_CHAT) delete app[name][draft]
    app.works.delete(draft)
    app.opened.delete(draft)
    app.stopping.delete(draft)
    return chat
}
// A message of a conversation, wherever it is in it.
async function openAt(chat, seq) {
    await openChat(chat)
    const there = () => (app.records[chat] || []).some((r) => r.seq <= seq)
    for (let count = -1; app.chat === chat && !there() && app.hasMore[chat] && count !== app.records[chat]?.length;) {
        count = app.records[chat]?.length
        await app.loadOlder(chat)
    }
    if (app.view === 'chat' && app.chat === chat) thread.focusRecord(seq)
}
app.openMessage = openAt
app.openFile = (rel, line = null) => panel.openFile(app, rel, line)
app.focusComposer = () => composer.focus()
app.openSettings = (section, opts = null) => { settings.open(app, section, false, opts); panel.syncNativeBrowser(app) }
app.openSettingsFor = async (section, identityId, opts = null) => {
    const row = app.identities.find((i) => i.id === identityId)
    // A partner's pages follow the partner in use, except for a retired one, which cannot be.
    if (row && !row.moved && row.id !== app.identity.id) await app.switchIdentity(row.id, { destination: () => 'customize', tab: section })
    else await settings.openFor(app, section, identityId, opts)
    panel.syncNativeBrowser(app)
}

// Whether a model is usable changed (the first run ended, a model was chosen): the composer says it.
app.modelHint = async () => { await Promise.all([composer.loadSources({ found: true }), app.reloadIdentities()]); if (app.view === 'chat') { composer.draw(app); statusbar.draw(app) } }

// ── the views ──
function openCalendar(at = {}) {
    if (alone('calendar')) return
    userNavigated = true
    const root = $('.app')
    if (app.view === 'chat') composer.leave(app)
    closeChatStream()
    app.shell?.show('calendar')
    app.view = 'calendar'; root.dataset.view = 'calendar'; root.classList.remove('side-open')
    panel.syncNativeBrowser(app)
    settings.closeSettings(app); sidebar.draw(app)
    return calendar.open(app).then(() => at.event && calendar.locate(at.event))
}
function openCommons(tab = null) {
    if (alone('work')) return
    userNavigated = true
    const root = $('.app')
    if (app.view === 'chat') composer.leave(app)
    closeChatStream()
    app.shell?.show('work')
    app.view = 'commons'; root.dataset.view = 'commons'; root.classList.remove('side-open')
    panel.syncNativeBrowser(app)
    settings.closeSettings(app); sidebar.draw(app)
    return commons.open(app, tab)
}
function openCustomizations(tab = null, opts = {}) {
    userNavigated = true
    const id = tab || 'tree', own = isPartnerPage(id)
    const kept = settings.isDirty() && !settings.isOverlay() && own && id === app.shell?.tab
    if (settings.isDirty() && !kept) return settings.guardSettingsUnsaved().then((ok) => ok && openCustomizations(tab, opts))
    const root = $('.app')
    if (app.view === 'chat') composer.leave(app)
    closeChatStream()
    app.shell?.show('customize', id)
    app.view = 'customizations'; root.dataset.view = 'customizations'; root.classList.remove('side-open')
    panel.syncNativeBrowser(app)
    if (kept) { app.section = id; return }
    if (!own || settings.isOverlay()) settings.closeSettings(app)
    sidebar.draw(app)
    return own ? settings.open(app, id, false, opts) : app.shell?.drawTab(opts)
}
// Message and moment pages have no active workspace composer or native webview.
app.openSocial = (page) => {
    userNavigated = true
    if (app.view === 'chat') composer.leave(app)
    closeChatStream()
    app.view = page
    $('.app').dataset.view = page
    $('.app').classList.remove('side-open')
    settings.closeSettings(app)
    panel.syncNativeBrowser(app)
    app.shell.show(page)
}
app.openCustomizations = openCustomizations
app.openCommons = openCommons
app.openCalendar = openCalendar
app.openPanel = (tab) => { if (app.view !== 'chat') return openChat(app.chat).then(() => panel.open(app, tab)); panel.open(app, tab) }
app.openHelp = () => openShortcuts()
app.copyLastReply = () => {
    const recs = app.records[app.chat] || []
    for (let i = recs.length - 1; i >= 0; i--) {
        if (recs[i].event === 'reply' && recs[i].text) return copy(recs[i].text, tt('已复制上一条回复', 'Copied last reply'))
    }
    toast(tt('当前对话还没有可复制的回复', 'No reply to copy yet'))
}
app.exportChat = () => {
    const meta = row(), chat = app.chat, id = app.identity && app.identity.id
    return exportChatMarkdown({
        identity: id,
        chat,
        fallbackTitle: meta && meta.title,
        fetchHistory: async (identity, chatId) => {
            const got = await agent.chat(identity, chatId, 0, { all: 1 })
            return got && isWorkspace(chatId) ? { ...got, meta: { title: meta.title } } : got
        },
        lastError: () => failed.get('/api/agent/chat'),
        notify: toast,
        t: tt,
    })
}
app.showStatus = () => {
    const m = composer.modelOf(app), workspace = app.workspace(), home = app.life.workspace
    const rows = [
        [tt('伙伴', 'Agent'), app.identity.name || app.identity.id],
        [tt('状态', 'State'), lifeState(app.life.state, app.life.problem) || (app.busy(app.chat) ? tt('运行中', 'Running') : tt('空闲', 'Idle'))],
        [tt('模型', 'Model'), `${m.name || '—'}${m.source ? ` (${m.source})` : ''}`],
        workspace ? [tt('工作区', 'Workspace'), whereOf(workspace)] : [word('workspace', 'work directory'), home ? home.path : '—'],
    ]
    const d = dialog(`<h5>${tt('状态', 'Status')}</h5>`
        + `<dl>${rows.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(String(v))}</dd>`).join('')}</dl>`
        + `<div class="row"><span class="res"></span><button type="button" class="btn" data-default data-dismiss>${tt('关闭', 'Close')}</button></div>`)
    d.querySelector('[data-default]').onclick = closeDialog
}
// In a narrow window the left column lies over the page.
function closeNarrowSide() {
    const root = $('.app')
    if (!root.classList.contains('side-open')) return false
    const column = document.activeElement?.closest('.pg-side, .msg-side, .cust-nav-col, .pc-left')
    root.classList.remove('side-open')
    closed('side', column)
    return true
}
function sideToggle() {
    const root = $('.app')
    if (narrow()) { if (!closeNarrowSide()) { opening('side'); root.classList.add('side-open') } return }
    const hidden = root.classList.toggle('side-hidden')
    prefs.set('side.hidden', hidden)
    if (hidden && root.querySelector('.pg-side').contains(document.activeElement)) composer.focus()
}
app.showSide = () => {
    const root = $('.app')
    if (narrow()) root.classList.add('side-open')
    else if (root.classList.contains('side-hidden')) sideToggle()
}
app.openWorkspaceFolder = (options) => composer.openFolder(app, options)
app.openWorkspaceSsh = (options) => composer.openSsh(app, options)
app.reconnectWorkspace = (workspace, options) => composer.reconnect(app, workspace, options)
app.disconnectWorkspace = (workspace, options) => composer.disconnect(app, workspace, options)
app.openSshAuthTerminal = (spec) => panel.openSshAuthTerminal(app, spec)
// In what is on the screen: the conversation of the messages page, the calendar, else the chat of the workspace.
async function find() {
    if (!app.section && app.view === 'messages') return app.shell.find()
    const calendarSearch = !app.section && app.view === 'calendar' && $('.pc-find')
    if (calendarSearch) { calendarSearch.focus(); calendarSearch.select(); return }
    if (app.view !== 'chat' || app.section) await openChat(app.chat)
    thread.openFind()
}

// ── the identity ──
function resetIdentitySessionState(nextIdentity = null) {
    identityEpoch += 1
    if (identityAbort) { try { identityAbort.abort() } catch { /* ignore */ } }
    identityAbort = typeof AbortController === 'function' ? new AbortController() : null
    clearTimeout(timer)
    closeChatStream()
    pulling = null
    ticking = null
    for (const k of Object.keys(lastSseBusyAt)) delete lastSseBusyAt[k]
    for (const list of Object.values(app.pending || {})) revokePendingBlobs(list)
    for (const c of Object.keys(app.handoff || {})) clearHandoff(c)
    if (nextIdentity) app.identity = nextIdentity
    Object.assign(app, { ...byChat(), workspaceStats: {}, chats: [], workspaces: [], chat: 'main', usage: {} })
    navHistory.length = 0; navIndex = -1
    return identityEpoch
}

function avatarFields(current) {
    return {
        avatar_source: current.avatar_source,
        iris_skin: current.iris_skin,
        iris_mounts: current.iris_mounts,
        accessories: current.accessories,
        has_avatar: !!current.has_avatar,
        picture: current.picture || '',
    }
}

// The partners, and what is shown of the open one. A list does not choose who is open: that stays as it is while the partner is there, also when
// another window or the command line made another one the current one. True: it was no longer there, and the one in its place is still to be opened.
async function loadIdentity(preloaded) {
    const id = app.identity.id, epoch = identityEpoch
    const rows = (arguments.length ? preloaded : await get('/api/agent/identities')) || []
    if (epoch !== identityEpoch) return false // it was asked for before the open one was chosen, and may not know it
    const raw = Array.isArray(rows) ? rows : rows.identities || []
    const current = raw.find((i) => i.id === id && !i.moved) || raw.find((i) => i.current && !i.moved) || raw.find((i) => !i.moved) || raw.find((i) => i.current) || raw[0]
    if (current) {
        const prevId = app.identity && app.identity.id
        const prevName = app.identity && app.identity.name
        const next = {
            id: current.id,
            name: current.name || current.id,
            model: current.model || '',
            effort: current.effort || '',
            model_options: current.model_options || null,
            ...avatarFields(current),
            moved: !!current.moved,
        }
        if (prevId && prevId !== current.id) resetIdentitySessionState(next)
        else app.identity = next
        if (prevId && (prevId !== next.id || prevName !== next.name)) {
            plugins.notifyIdentityChanged(app.identity)
        }
    }
    app.identities = sortIdentities(raw, app.identity.id)
    app.refreshShell?.()
    return !!id && app.identity.id !== id
}

async function useIdentity(id, { destination, tab } = {}) {
    const r = await post('/api/agent/identity', { action: 'use', id })
    if (!r.ok) return said(r)
    rememberIdentityChat(app.identity && app.identity.id, app.chat)
    if (app.view === 'chat') composer.leave(app)
    const target = (app.identities || []).find((i) => i.id === id)
    const savedChat = resolveRestoredChat(lastChats.get(id), null)
    const epoch = resetIdentitySessionState({ id, name: (target && target.name) || id, model: (target && target.model) || '', effort: (target && target.effort) || '', model_options: (target && target.model_options) || null })
    settings.follow()
    const preloaded = r.data && (Array.isArray(r.data) || Array.isArray(r.data.identities)) ? r.data : null
    if (preloaded) await loadIdentity(preloaded)
    else await loadIdentity()
    if (identityEpoch !== epoch) return
    plugins.notifyIdentityChanged(app.identity)
    const listTask = refreshList()
    // An identity change may complete after the user has navigated elsewhere.
    // Restore the workspace cursor without opening or marking a hidden thread read.
    const page = destination?.() || 'work'
    slow({ skipIdentities: true })
    if (page !== 'work') {
        app.chat = savedChat
        if (page === 'customize') openCustomizations(tab || app.shell.tab)
        else if (page === 'calendar') openCalendar()
        else app.openSocial(page)
        await listTask
        return
    }
    const chatTask = openChat(savedChat)
    await Promise.all([listTask, chatTask])
    if (identityEpoch !== epoch || app.identity.id !== id || app.chat !== savedChat || savedChat === 'main') return
    if (Array.isArray(app.chats) && app.chats.length > 0 && resolveRestoredChat(savedChat, windows()) !== savedChat) {
        lastChats.set(id, null)
        await openChat('main')
    }
}
app.switchIdentity = useIdentity
// The identities changed (one was renamed, restored or made): the list of them again.
app.reloadIdentities = async () => {
    const replaced = await loadIdentity()
    sidebar.draw(app); settings.syncIdentityChrome(app); if (app.view === 'chat') composer.draw(app)
    if (replaced) await useIdentity(app.identity.id, { destination: () => app.shell.page })
}
app.afterRetire = async (id) => {
    const wasActive = app.identity.id === id
    await loadIdentity()
    if (wasActive && app.identity.id && app.identity.id !== id && !app.identity.moved) {
        await post('/api/agent/identity', { action: 'use', id: app.identity.id })
    }
    sidebar.draw(app)
    if (app.view === 'chat') drawChat()
    await settings.openFor(app, 'profile', id)
    panel.syncNativeBrowser(app)
    if (!app.identity.moved) app.refresh()
}
app.afterUnretire = async (id) => {
    await loadIdentity()
    sidebar.draw(app)
    settings.syncIdentityChrome(app)
    if (app.section) {
        await settings.openFor(app, app.section, id)
    } else if (app.identity.id === id) {
        const restored = resolveRestoredChat(lastChats.get(id), windows())
        await openChat(restored)
    }
    if (!app.identity.moved) app.refresh()
}
// An identity was deleted: when it was the one in use, another takes its place.
app.identityGone = async (id) => {
    lastChats.set(id, null)
    settings.follow()
    const rows = (await get('/api/agent/identities')) || []
    const left = (Array.isArray(rows) ? rows : rows.identities || []).filter((i) => i.id !== id)
    if (id !== app.identity.id || !left.length) { await app.reloadIdentities(); return settings.open(app, 'profile') }
    settings.closeSettings(app)
    return useIdentity((left.find((i) => i.current) || left[0]).id)
}

// An agent was made, or brought over: the conversation with it is open, with the caret where one writes. That of the workspace if
// it was made there. The start of a computer that had none goes on with it.
let firstAgent = null
app.agentMade = (id) => (firstAgent || openMade)(id)
async function openMade(id) {
    if (app.shell.page !== 'work') {
        await app.reloadIdentities()
        return app.shell.openDirect(id)
    }
    if (app.identity.id === id) await openChat('main')
    else await useIdentity(id)
    composer.focus()
}
app.newIdentity = () => newAgent(app)
app.renamePartner = async (id) => {
    const was = app.identities.find((one) => one.id === id)?.name || id
    const name = await ask({ title: tt('重命名', 'Rename'), label: tt('名字', 'Name'), value: was })
    if (name === null || name === was) return
    const r = await post('/api/agent/identity', { action: 'rename', id, name })
    if (r.ok) await app.reloadIdentities()
    else said(r)
}
// What the person is called everywhere on the page. Nobody said: the same word everywhere.
app.owner = ''
app.ownerName = () => app.owner || tt('我', 'Me')
app.renameOwner = async () => {
    const name = await ask({ title: tt('怎么称呼你', 'What to call you'), label: tt('名字', 'Name'), value: app.owner })
    if (name === null || name === app.owner) return
    const r = await post('/api/agent/owner', { name })
    if (!r.ok) return said(r)
    app.owner = r.data.name
    app.shell.ownerRenamed()
}

// ── following the life: the list and the life ──
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))
let ticking = null
function tick() {
    if (!ticking) {
        const p = list().finally(() => { if (ticking === p) ticking = null })
        ticking = p
    }
    return ticking
}
// the list as it is after what was just done (not a read that was already on its way)
async function refreshList() { if (ticking) await ticking; return tick() }
async function list() {
    const id = app.identity.id
    if (!id) return
    if (app.identity.moved) {
        sidebar.draw(app)
        if (app.view === 'chat') drawChat()
        return
    }
    consent.want(id)
    const more = sidebar.query() // a search, beside the list itself
    const reqOpts = { signal: identitySignal() }
    const [life, chats, workspaces, extra] = await Promise.all([get('/api/agent/life', { identity: id }, reqOpts), agent.chats(id, {}, reqOpts),
        agent.workspaces(id, reqOpts), more ? agent.chats(id, more, reqOpts) : null])
    if (app.identity.id !== id) return
    if (life) {
        // SSE precedence guard: never let a stale 1.5s poll snapshot bounce the open chat's busy state. What goes on for a workspace is
        // not among what the life says.
        if (isWorkspace(app.chat) || Date.now() - (lastSseBusyAt[app.chat] || 0) < 3000) {
            const wasBusyInLife = (app.life.busy || []).includes(app.chat)
            const nextBusy = Array.isArray(life.busy) ? life.busy.filter((c) => c !== app.chat) : []
            if (wasBusyInLife) nextBusy.push(app.chat)
            life.busy = nextBusy
            const wasStopInLife = (app.life.stopping || []).includes(app.chat)
            const nextStop = Array.isArray(life.stopping) ? life.stopping.filter((c) => c !== app.chat) : []
            if (wasStopInLife && wasBusyInLife) nextStop.push(app.chat)
            life.stopping = nextStop
        }
        app.life = life
    }
    if (chats) app.chats = chats.chats || []
    const was = app.workspace()
    if (workspaces) app.workspaces = ordered(workspaces.workspaces, workspaceOrder.get(id))
    if (was && app.workspace()?.state !== was.state) panel.render(app, { force: true })
    if (app.view === 'chat' && isWorkspace(app.chat)) {
        const { unread, last_unread_seq: last } = app.meta[app.chat] || {}
        if (unread && !document.hidden && app.row('main').unread === unread) agent.opened(id, 'main', last)
    }
    if (more && JSON.stringify(more) === JSON.stringify(sidebar.query())) sidebar.results(app, extra)
    else sidebar.draw(app)
    if (app.view === 'chat') {
        drawChat()
        if (app.works.get(app.chat)?.every(steps.settled) === false) readSteps() // a command can be allowed, or over, without anything new in the conversation
    } else if (app.view === 'commons') { commons.refresh(app) }
}
// The host says when something changed; nothing is read again until it does. The first answer comes
// before the first reads, so a change made meanwhile is not missed. Without an answer (the host is
// restarting, or older than this page) the list is read at an interval and says why it cannot be.
async function follow() {
    const differs = (a, b) => JSON.stringify(a) !== JSON.stringify(b)
    let seen = null, started = false, slowAt = Date.now()
    for (;;) {
        const id = app.identity.id
        const now = id && !app.identity.moved ? await agent.pulse(id, seen?.token, { signal: identitySignal() }) : null
        if (app.identity.id !== id) continue
        consent.pulse(now?.consent)
        if (!now) { seen = null; await sleep(LIST_MS); await tick(); continue }
        const before = seen
        seen = now
        if (!before) {
            app.shell?.changed(now, null, started)
            started = true
            continue
        }
        if (before.token === now.token) continue
        app.shell?.changed(now, before)
        if (now.accessories !== before.accessories) { await app.reloadIdentities(); app.refreshShell?.() }
        if (now.chats[id] !== before.chats[id] || differs(now.life, before.life)
            || (app.view === 'commons' && now.commons !== before.commons)) {
            await tick()
            if (Date.now() - slowAt > USAGE_MS && !app.life.busy?.length) { slowAt = Date.now(); slow({ skipIdentities: true }) }
        }
        await sleep(LIVE_MS) // a reply being written moves the stamp many times a second
    }
}
async function slow({ skipIdentities = false } = {}) {
    const snapshot = app.identity
    const id = snapshot.id
    if (!id) return
    if (app.identity.moved) {
        if (!skipIdentities) {
            const idRows = await get('/api/agent/identities')
            if (idRows && app.identity.id === id) {
                const raw = Array.isArray(idRows) ? idRows : idRows.identities || []
                app.identities = sortIdentities(raw, app.identity.id)
                const cur = app.identities.find((x) => x.id === id)
                if (cur) app.identity.moved = !!cur.moved
            }
        }
        sidebar.draw(app)
        return
    }
    const reqOpts = { signal: identitySignal() }
    const [usage, idRows] = await Promise.all([
        get('/api/agent/usage', { identity: id }, reqOpts),
        skipIdentities ? null : get('/api/agent/identities', null, reqOpts),
        skipIdentities && composer.hasSources() ? null : composer.loadSources(),
    ])
    if (app.identity.id !== id) return
    app.usage = usage || app.usage
    if (idRows && snapshot === app.identity) {
        const raw = Array.isArray(idRows) ? idRows : idRows.identities || []
        app.identities = sortIdentities(raw, app.identity.id)
        const active = app.identities.find(i => i.id === id)
        if (active) app.identity = { ...app.identity, ...avatarFields(active) }
        app.refreshShell?.()
    }
    const cur = app.identities.find((x) => x.id === id)
    if (cur && app.usage) {
        if (app.usage.budget_available === false || app.usage.today?.budget_available === false) {
            cur.budget_available = false
            cur.today_cost_usd = null
        } else if (app.usage.today && app.usage.today.cost_usd != null) {
            cur.today_cost_usd = Number(app.usage.today.cost_usd) || 0
        }
    }
    sidebar.draw(app)
    if (app.view === 'chat') { drawBar(); composer.draw(app); statusbar.draw(app) }
    else if (app.view === 'commons') { commons.refresh(app) }
}
app.refresh = async () => {
    await Promise.all([refreshList(), slow()])
    if (app.view === 'chat') await app.kick()
    else if (app.view === 'calendar') await calendar.load(true)
}
// A community language's catalog arrives after the page is drawn: its fixed text is drawn again.
onLanguageChange(() => redraw())
app.refreshList = refreshList
app.redrawChat = () => drawChat()

// A setting changed on a settings page, from the palette or from the status bar: what shows it at once.
app.applied = (section, key, value) => {
    app.values[section] = { ...(app.values[section] || {}), [key]: value }
    if (section === 'general' && key === 'theme') theme(value)
    if (section === 'general' && key === 'language') setLanguage(value)
    plugins.notifySettingApplied(section, key, value)
    if (section === 'general' && key === 'language') redraw()
    if (app.view === 'chat') statusbar.draw(app)
}
async function setGeneral(key, value) {
    const r = await post('/api/app/settings', { general: { [key]: value } })
    if (!r.ok) return said(r)
    app.applied('general', key, value)
}
app.saveSetting = async (section, key, value) => {
    const spec = (app.schema && app.schema[section] && app.schema[section][key]) || {}
    const isIdentity = spec.scope === 'identity' && app.identity && app.identity.id
    const r = isIdentity
        ? await post('/api/agent/settings', { identity: app.identity.id, key: `${section}.${key}`, value })
        : await post('/api/app/settings', { [section]: { [key]: value } })
    if (!r.ok) return r
    settings.invalidateCache()
    if (isIdentity) {
        if (app.reloadIdentities) app.reloadIdentities()
    } else {
        app.applied(section, key, value)
    }
    return r
}
app.reopenSettings = (pageId) => {
    if (app.section === pageId) settings.open(app, pageId, true)
}
app.reloadSettings = async () => {
    const s = await get('/api/app/settings')
    if (s) {
        app.values = s.values || {}
        app.schema = s.schema || {}
        app.uiPlugins = s.ui_plugins || []
        app.chatCommands = s.chat_commands || []
        settings.invalidateCache()
        await plugins.sync(app)
    }
    return s
}
// The frame again in the page's language, on the view that was open.
function redraw() {
    const section = settings.isOverlay() ? app.section : null
    const tab = app.shell?.tab
    if (app.view === 'chat') composer.leave(app)
    frame()
    if (app.shell) mountUnifiedShell(app, app.shell.page)
    composer.show(app)
    sidebar.draw(app); drawChat(); panel.render(app); panel.syncTerminal(app)
    if (app.view === 'calendar') openCalendar()
    else if (app.view === 'customizations') openCustomizations(tab)
    else if (app.view === 'messages' || app.view === 'moments') app.openSocial(app.view)
    else if (app.view === 'commons') openCommons()
    if (section) settings.open(app, section)
    update.draw(app)
}

const record = (seq) => (app.records[app.chat] || []).find((r) => String(r.seq) === String(seq))
// Open logs: the end of the host's log, in the window (the page may be on another computer than the log).
async function openLogs() {
    const close = `<div class="row"><span class="res"></span><button type="button" class="btn quiet" data-copy hidden>${tt('复制', 'Copy')}</button><button type="button" class="btn" data-default data-dismiss>${tt('关闭', 'Close')}</button></div>`
    const d = dialog(`<h5>${tt('日志', 'Logs')}</h5><div class="logs">${loading()}</div>${close}`)
    d.classList.add('wide')
    d.querySelector('[data-default]').onclick = closeDialog
    const got = await get('/api/app/log', { lines: 200 })
    if (!document.contains(d)) return
    const box = d.querySelector('.logs'), copyButton = d.querySelector('[data-copy]')
    let text = ''
    if (got && Array.isArray(got.lines)) {
        text = got.lines.join('\n')
        box.innerHTML = `<p class="note">${esc(got.path || '')}</p><pre class="logtail" tabindex="0">${esc(text) || esc(tt('（日志是空的）', '(the log is empty)'))}</pre>`
        const pre = box.querySelector('pre'); pre.scrollTop = pre.scrollHeight
    } else {
        const why = failed.get('/api/app/log') || {}
        const missing = why.status === 404
        box.innerHTML = problem(missing ? { error: tt('当前后台版本不支持在窗口查看日志。', 'This host version does not support viewing logs in-app.'), fix: tt('日志文件位于数据目录的 logs/host.log。', 'Log file: logs/host.log in the data directory.') } : why, { title: tt('无法加载日志', 'Failed to load logs') })
    }
    copyButton.hidden = !text
    copyButton.onclick = () => copy(text)
}

// ── the palette: every place and action by name, and what was said or planned anywhere ──
async function findEverywhere(words, signal) {
    const got = await agent.find(words, { signal })
    if (!got) return []
    const name = (id) => { const i = app.identities.find((x) => x.id === id); return (i && i.name) || id }
    const own = new Set(app.chats.map((c) => c.chat))
    return [
        ...got.chats.filter((c) => c.room).map((c) => ({ title: '#' + c.title, icon: 'users', group: tt('群聊', 'Group'), run: () => app.shell?.reveal(c) })),
        ...got.chats.filter((c) => !c.room && (c.identity !== app.identity.id || !own.has(c.chat))).map((c) => ({ title: c.title, icon: 'chat', group: name(c.identity), run: () => app.shell?.openWork(c.identity, c.chat) })),
        ...got.messages.map((m) => ({
            title: excerpt(m.text), icon: 'chat',
            group: `${m.room ? '#' + m.title : m.chat === 'main' ? name(m.identity) : `${name(m.identity)} · ${m.title}`} · ${when(m.time, { brief: true })}`,
            run: async () => {
                if (m.room || m.chat === 'main') return app.shell?.reveal(m)
                await app.shell?.openWork(m.identity, m.chat)
                await openAt(m.chat, m.seq)
            },
        })),
        ...got.events.map((e) => ({ title: e.title, icon: 'calendar', group: `${name(e.identity)} · ${when(e.start, { brief: true })}`, run: () => app.shell?.openEvent(e) })),
    ]
}
function commands() {
    const go = tt('前往', 'Go to'), act = tt('操作', 'Action'), look = tt('外观', 'Appearance')
    const inChat = app.view === 'chat' && !app.section
    const tool = (id) => ({ title: tt(`打开${panel.toolName(id)}`, `Open ${panel.toolName(id)}`), group: tt('工具', 'Tools'), icon: id, run: async () => { if (!inChat) await openChat(app.chat); panel.open(app, id) } })
    const themes = [['system', '跟随系统', 'follow the system'], ['light', '浅色', 'light'], ['dark', '深色', 'dark']]
    const languages = [['system', '跟随系统', 'follow the system'], ['zh', '中文', '中文'], ['en', 'English', 'English']]
    const partners = tt('伙伴', 'Agent')
    return [
        ...SHELL_PAGES.map(({ id, zh, en }) => ({ title: tt(zh, en), group: go, icon: 'page-' + id, also: `${zh} ${en}`, run: () => app.shell?.go(id) })),
        { title: tt('新建伙伴', 'New agent'), group: act, icon: 'plus', also: 'new agent 新建伙伴', run: () => app.newIdentity() },
        { title: tt('打开文件夹…', 'Open folder…'), group: act, icon: 'folderPlus', also: 'open folder workspace 打开文件夹 工作区', run: () => app.openWorkspaceFolder() },
        { title: tt('检查更新', 'Check for updates'), group: act, icon: 'retry', also: 'update 更新', run: () => { app.openSettings('about'); update.check(app) } },
        ...(inChat && app.busy(app.chat) ? [{ title: tt('停止生成', 'Stop generation'), group: act, icon: 'stop', keys: 'Esc', run: () => composer.stop(app) }] : []),
        { title: tt('查找', 'Find'), group: act, icon: 'search', keys: keys.keysOf('find'), run: find },
        { title: inboxLabel(), group: go, icon: 'page-inbox', also: 'approvals requests 待批准', run: () => app.shell?.inbox() },
        { title: tt('搜索对话', 'Search chats'), group: act, icon: 'search', keys: keys.keysOf('search-chats'), run: () => sidebar.search(app) },
        { title: tt('切换模型…', 'Switch model…'), group: act, icon: 'model', also: 'model 模型', run: async () => { if (!inChat) await openChat(app.chat); composer.pickModel(app) } },
        ...buildViewCommands({
            go,
            openCustomizations,
            openSettings: (id) => settings.open(app, id),
            settingsKeys: keys.keysOf('settings'),
        }),
        { title: tt('收起或展开左栏', 'Hide or show the sidebar'), group: act, icon: 'sidebar', keys: keys.keysOf('sidebar'), run: sideToggle },
        { title: tt('打开或收起右侧面板', 'Hide or show the side panel'), group: act, icon: 'overview', keys: keys.keysOf('tools'), run: () => panel.toggle(app) },
        { title: tt('打开或收起底部终端', 'Toggle bottom terminal'), group: act, icon: 'terminal', keys: keys.keysOf('terminal'), run: async () => { if (!inChat) await openChat(app.chat); panel.toggleTerminal(app) } },
        ...panel.RAIL.filter(([id]) => id !== 'terminal').map(([id]) => tool(id)),
        { title: tt('打开日志', 'Open logs'), group: act, icon: 'log', also: 'log logs 日志', run: openLogs },
        { title: tt('快捷键', 'Keyboard shortcuts'), group: go, icon: 'keyboard', keys: keys.keysOf('shortcuts'), run: openShortcuts },
        ...themes.map(([id, zh, en]) => ({ title: tt(`主题：${zh}`, `Theme: ${en}`), group: look, also: 'theme appearance toggle 切换主题 外观', run: () => setGeneral('theme', id) })),
        ...plugins.paletteCommands(),
        ...languages.map(([id, zh, en]) => ({ title: tt(`语言：${zh}`, `Language: ${en}`), group: look, also: 'language 语言', run: () => setGeneral('language', id) })),
        ...app.identities.map((i) => (i.moved
            ? { title: tt(`重新启用 ${i.name || i.id}`, `Re-enable ${i.name || i.id}`), group: partners, also: i.id, run: () => app.openSettingsFor('profile', i.id) }
            : { title: i.name || i.id, group: partners, icon: 'user', also: i.id, run: () => app.shell?.openDirect(i.id) })),
        ...app.chats.map((c) => ({ title: sidebar.title(c), group: tt('对话', 'Chat'), also: c.chat, run: () => openChat(c.chat) })),
        ...app.workspaces.map((w) => ({ title: w.title, group: tt('工作区', 'Workspace'), icon: w.place.ssh ? 'server' : 'folder', also: whereOf(w), run: () => openChat(w.workspace) })),
    ]
}

// ── actions and keys ──
function actions() {
    on('chat-open', (n) => openChat(n.dataset.arg))
    on('workspace-open-folder', () => app.openWorkspaceFolder())
    on('workspace-open-ssh', () => app.openWorkspaceSsh())
    on('workspace-connect', (n) => app.reconnectWorkspace(app.workspace(n.dataset.arg)))
    on('work-toggle', (n) => toggleOpened(`work ${n.dataset.arg}`, n.getAttribute('aria-expanded') !== 'true'))
    on('work-all', (n) => toggleOpened(`all ${n.dataset.arg}`, true))
    on('step-toggle', (n) => toggleStep(n.dataset.arg, n.closest('[data-work]').dataset.work))
    on('step-whole', (n) => toggleOpened(`whole ${n.dataset.arg}`, n.getAttribute('aria-expanded') !== 'true'))
    on('step-copy', (n) => copy(JSON.stringify((app.opened.get(app.chat)?.get(`step ${n.dataset.arg}`) || {}).record ?? null, null, 2)))
    on('agent-page-retry', () => app.shell?.refreshTab())
    settings.actions(app)
    calendar.actions(app, { blocked: () => dialogOpen() || menuOpen() || paletteOpen() })
    commons.actions(app)
    on('copy-text', (n) => copy(n.dataset.arg))
    on('identity-unretire', async () => {
        const id = app.identity && app.identity.id
        if (!id) return
        const r = await post('/api/agent/take', { identity: id, action: 'unretire' })
        if (!r.ok) return said(r)
        toast(tt('已重新启用', 'Re-enabled'))
        await app.afterUnretire(id)
    })
    on('side-toggle', sideToggle)
    on('find', find)
    on('find-next', () => thread.step(1))
    on('find-prev', () => thread.step(-1))
    on('find-close', () => thread.closeFind())
    on('latest', () => thread.toLatest())
    on('feed-older', () => app.loadOlder(app.chat))
    on('copy-code', (n) => copy(n.closest('.cb').querySelector('pre').textContent))
    on('open-file', (n) => {
        const baseHost = n && typeof n.closest === 'function' ? n.closest('[data-base-path]') : null
        const basePath = baseHost ? (baseHost.dataset.basePath || '') : ''
        return panel.openFile(
            app,
            n.dataset.path || n.dataset.arg,
            n.dataset.line ? Number(n.dataset.line) : null,
            basePath ? { basePath } : {},
        )
    })
    on('reveal-local-path', (n) => revealInFileManager(n.dataset.arg))
    on('open-local-path', async (n) => {
        const baseHost = n && typeof n.closest === 'function' ? n.closest('[data-base-path]') : null
        const basePath = baseHost ? (baseHost.dataset.basePath || '') : ''
        const r = await post('/api/app/open_path', { path: n.dataset.arg, ...localFileContext(app, basePath) })
        if (!r.ok) said(r)
    })
    on('msg-copy', (n) => { const r = record(n.dataset.arg); if (r && r.text) copy(r.text, tt('已复制', 'Copied')) })
    on('msg-branch', (n) => { const r = record(n.dataset.arg); if (r) app.branchFrom(r) })
    on('msg-branches', (n) => {
        const from = byMessage(app.meta[app.chat]).get(record(n.dataset.arg)?.id) || []
        if (from.length === 1) return openChat(from[0].chat)
        menu(n, from.map((one) => ({ label: one.title, icon: 'branch', run: () => openChat(one.chat) })), { label: tt('分支', 'Branches') })
    })
    on('branch-origin', () => { const { branched } = app.meta[app.chat] || {}; if (branched) openAt(branched.chat, branched.seq) })
    on('model-pick', (n) => composer.pickModel(app, n))
    on('where-pick', (n) => composer.pickWhere(app, n))
    on('reload', () => location.reload())
    on('refresh', () => app.refresh())
    on('turn-stop', () => composer.stop(app))
    on('agent-resume', async (n) => {
        n.disabled = true
        const r = await post('/api/agent/resume', { identity: app.identity.id })
        n.disabled = false
        if (!r.ok) return said(r)
        await app.refresh()
    })
    on('attach', () => composer.attachPick())
    on('attach-remove', (n) => composer.attachRemove(app, +n.dataset.arg))
    on('attach-retry', (n) => composer.attachRetry(app, +n.dataset.arg))
    on('att-lightbox', (n) => openLightboxFromButton(n))
    on('att-preview', (n) => {
        if (n.dataset.scope === 'composer') composer.attachPreview(app, +n.dataset.idx)
        else openLightboxFromButton(n)
    })
    on('tool', (n) => panel.open(app, n.dataset.arg || 'home'))
    on('tool-close', (n) => panel.close(app, n.dataset.arg))
    on('tool-tab', (n) => panel.open(app, n.dataset.arg))
    on('tools-toggle', () => panel.toggle(app))
    on('tools-close', () => panel.closePanel(app))
    on('panel-expand', () => panel.toggleExpand(app))
    on('terminal-toggle', () => panel.toggleTerminal(app))
    on('terminal-close', () => panel.closeTerminal(app))
    on('overview-back', () => panel.backToOverview(app))
    on('tab-select', (n) => n.dataset.tabId && panel.activateTab(app, n.dataset.tabId))
    on('tab-close', (n) => n.dataset.tabId && panel.closeTab(app, n.dataset.tabId))
    on('tab-new', () => panel.openNewTab(app, { focusInput: true }))
    on('tab-new-browser', () => panel.openBrowserTab(app, '', { focusInput: true }))
    on('overview-refresh', () => panel.render(app, { force: true }))
    on('overview-menu', (n) => panel.overviewMenu(app, n))
    on('overview-card-toggle', () => panel.setOverviewCardVisible(app, !panel.isOverviewCardVisible()))
    on('tool-retry', () => panel.render(app, { force: true }))
    on('nav-back', () => app.navBack())
    on('nav-forward', () => app.navForward())
    on('chat-more', (n) => {
        menu(n, [
            { label: tt('查找', 'Find'), icon: 'search', keys: keys.keysOf('find'), run: find },
            { label: tt('终端', 'Terminal'), icon: 'terminal', keys: keys.keysOf('terminal'), checked: panel.isTerminalOpen(), run: () => panel.toggleTerminal(app) },
            { label: tt('右侧面板', 'Side panel'), icon: 'overview', keys: keys.keysOf('tools'), checked: panel.isOpen(), run: () => panel.toggle(app) },
            ...(!panel.isOpen() ? [{ label: tt('显示悬浮概览卡', 'Show Overview card'), checked: panel.isOverviewCardVisible(), run: () => panel.setOverviewCardVisible(app, !panel.isOverviewCardVisible()) }] : []),
            '-',
            { label: tt('导出对话', 'Export conversation'), icon: 'file', run: () => app.exportChat() },
        ], { align: 'end', label: tt('对话操作', 'Conversation actions') })
    })
    on('update-go', () => update.restart(app))
    on('update-interrupt', () => update.restart(app, true))
    on('update-cancel', () => update.cancel(app))
    on('update-hide', () => update.dismiss(app))
    on('update-check', () => update.check(app))
    on('host-logs', openLogs)
    sidebar.actions(app)
    consent.actions(app)
    objects.actions(app)
    consent.onChange((id) => {
        app.shell?.asks(id)
        if (id !== app.identity.id) return
        sidebar.draw(app)
        if (app.view === 'chat') drawChat()
    })
}

function shortcuts() {
    for (const page of SHELL_PAGES) keys.bind('page-' + page.id, () => app.shell?.go(page.id))
    keys.bind('palette', () => openPalette(commands(), { find: findEverywhere }))
    keys.bind('capture', () => app.shell?.screenshot())
    keys.bind('shortcuts', openShortcuts)
    keys.bind('settings', () => (settings.isOverlay() ? settings.closeSettings(app) : settings.open(app, 'general')))
    keys.bind('sidebar', sideToggle)
    keys.bind('tools', () => { if (app.view === 'chat' && !app.section) panel.toggle(app) })
    keys.bind('terminal', () => { if (app.view === 'chat' && !app.section) panel.toggleTerminal(app) })
    keys.bind('nav-back', () => app.navBack())
    keys.bind('nav-forward', () => app.navForward())
    keys.bind('find', find)
    keys.bind('chat-up', () => !app.section && app.view === 'messages' && app.shell.step(-1))
    keys.bind('chat-down', () => !app.section && app.view === 'messages' && app.shell.step(1))
    keys.bind('search-chats', () => { app.shell?.go('work'); sidebar.search(app) })
    // Esc, asked in this order: what is open over the page, then what has the keyboard, then
    // the views, and with nothing left the turn at work
    const within = (selector) => !!(document.activeElement && document.activeElement.closest && document.activeElement.closest(selector))
    keys.onEscape(5, () => plugins.handleEscape())
    keys.onEscape(10, closePalette)
    keys.onEscape(20, () => closeMenu(true))
    keys.onEscape(30, escapeDialog)
    keys.onEscape(40, () => within('.pg-findbar') && thread.closeFind())
    keys.onEscape(46, () => sidebar.escape(app))
    keys.onEscape(50, () => thread.closeFind())
    keys.onEscape(55, () => app.view === 'calendar' && !app.section && calendar.escape())
    keys.onEscape(56, () => app.view === 'moments' && !app.section && app.shell.escapeMoments())
    keys.onEscape(60, () => { if (!settings.isOverlay()) return false; settings.closeSettings(app); return true })
    keys.onEscape(65, () => { if (!panel.isOpen() || matchMedia('(min-width: 1040px)').matches) return false; panel.closePanel(app); return true })
    keys.onEscape(68, () => app.view === 'customizations' && !!app.shell?.escape())
    keys.onEscape(70, closeNarrowSide)
    keys.onEscape(90, () => { if (app.view !== 'chat' || !app.busy(app.chat)) return false; composer.stop(app); return true })
    // with a dialog, a menu or the palette open, the keys are theirs
    keys.start({ blocked: (id) => (plugins.isBlockingKeys() || dialogOpen() || menuOpen() || paletteOpen()) && id !== 'palette' && !(id === 'shortcuts' && shortcutsOpen()) })
}

async function main() {
    const [setRaw, idRows, catalog, owner] = await Promise.all([
        get('/api/app/settings'), get('/api/agent/identities'), get('/api/agent/presets'), get('/api/agent/owner'),
    ])
    app.owner = owner?.name || ''
    const set = setRaw || {}
    app.values = set.values || {}; app.schema = set.schema || {}; app.uiPlugins = set.ui_plugins || []; app.chatCommands = set.chat_commands || []
    setLanguage((app.values.general || {}).language)
    theme((app.values.general || {}).theme)
    matchMedia('(prefers-color-scheme: light)').addEventListener('change', () => theme((app.values.general || {}).theme))
    app.record = record
    actions(); shortcuts()
    sash.start()
    wireActions(document); tips(document); contextmenu.mount(app)
    onReach(reach)
    const query = new URLSearchParams(location.search), view = query.get('view'), chat = query.get('chat')
    // The shell is there before any chat or partner is read: a start fills it, and never swaps it.
    const firstPage = view === 'calendar' || view === 'moments' ? view
        : chat || (view && view.startsWith('commons')) ? 'work' : view === 'tree' || view === 'customize' || (view && view.startsWith('customizations')) ? 'customize' : 'messages'
    if (firstPage === 'messages' || firstPage === 'moments') app.view = firstPage
    frame()
    mountUnifiedShell(app, firstPage)
    plugins.initEarly(app)
    // the app's name on this channel (The Harness Dev on the dev channel), where the page shows it
    get('/api/app').then((s) => { if (s && s.product) { document.title = s.product; const mode = $('.pg-mode'); if (mode) mode.textContent = s.product } })
    await loadIdentity(idRows)
    await plugins.sync(app)
    let born = null
    if (!app.identity.id && Array.isArray(idRows)) {
        app.view = 'messages'
        const made = new Promise((resolve) => { firstAgent = resolve })
        $('.app').classList.add('no-agent')
        app.refreshShell()
        on('new-agent', () => newAgent(app))
        on('new-model', () => onboarding.modelDialog(app, { setDefault: true, after: () => app.modelHint() }))
        await onboarding.start(app)
        born = await made
        firstAgent = null
        $('.app').classList.remove('no-agent')
        await loadIdentity()
    }
    if (!app.identity.id) {
        // No identity to show: the host says why (a package it left out, or the request's own failure).
        app.view = 'chat'; app.shell.show('work')
        const host = (await get('/api/host')) || {}
        const left = Object.values(host.problems || {})
        $('.pg-feed').innerHTML = problem(left.length ? { error: left.join(' · ') }
            : failed.get('/api/agent/identities') || { error: tt('没有读到伙伴。', 'The agents could not be read.'), fix: tt('在终端运行 the-harness doctor 查看原因。', 'Run the-harness doctor in a terminal to see why.') },
        { title: tt('无法启动', 'Failed to start'), retry: 'reload' })
        return
    }
    follow()
    await tick()
    if (born) await openMade(born)
    else if (!userNavigated) {
        const initialChat = chat || resolveRestoredChat(lastChats.get(app.identity.id), windows())
        if (!chat && (!view || view === 'messages' || view === 'moments')) {
            app.chat = initialChat
            app.openSocial(view || 'messages')
        } else await openChat(initialChat)
        if (view === 'calendar') openCalendar()
        else if (view === 'customize') openCustomizations('appearance')
        else if (view && view.startsWith('commons')) openCommons(view.split(':')[1] || null)
        else if (view === 'tree' || (view && view.startsWith('customizations'))) openCustomizations(view === 'tree' ? 'tree' : (view.split(':')[1] || null))
        else if (view && view.startsWith('settings')) settings.open(app, view.split(':')[1] || 'general')
    }
    await slow({ skipIdentities: true })
    setInterval(slow, SLOW_MS)
    let lastFocusOverviewRefreshAt = 0
    const refreshOverviewOnFocus = () => {
        if (document.hidden || app.view !== 'chat' || app.section || !app.identity.id) return
        const now = Date.now()
        if (now - lastFocusOverviewRefreshAt < 3000) return
        lastFocusOverviewRefreshAt = now
        panel.scheduleOverviewRefresh(app, 250, { force: true })
    }
    document.addEventListener('visibilitychange', () => {
        if (!document.hidden && app.view === 'chat') {
            if (!app.section && app.identity.id) {
                const hit = app.chats.find((c) => c.chat === app.chat)
                if (hit && hit.unread) {
                    hit.unread = 0; sidebar.draw(app)
                    seen(app.identity.id, app.chat).finally(() => tick())
                }
            }
            app.kick()
            refreshOverviewOnFocus()
        }
    })
    window.addEventListener('focus', refreshOverviewOnFocus)
    onboarding.start(app)
    update.start(app)
}

main()
