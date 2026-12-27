// The transcript of the conversation that is open, after Hermes Desktop's "Chat":
//   - only rows that changed are drawn again;
//   - reading-position memory: coming back to a conversation restores how far from the bottom it was
//     left (kept in this window's storage, prefs.js); one left at the bottom keeps following
//     new output, and "Jump to latest" returns to the live edge;
//   - find in it (Ctrl+F): a bar that searches the transcript as it is drawn, Enter and
//     Shift+Enter step through the matches, Esc closes it.
import { esc, tt } from './i18n.js'
import { $, ic, loading, problem } from './ui.js'
import { icon } from './icons.js'
import { perChat } from './prefs.js'
import { renderFeed, fmtDur, isMessageRecord } from './chat.js'
import { label } from './keys.js'
import { hydrateLocalMedia } from './place_media.js'
import { isWorkspace } from './workspaces.js'
import { isOwn } from './branches.js'
import * as consent from './consent.js'

// Pixels from the bottom within which the chat counts as "at the latest".
const NEAR = 48
const positions = perChat('scroll')

let follow = true // at the live edge: new output stays in view
let unseen = false // something arrived below while an earlier part is being read
let lastMsgSeq = 0 // the highest number of a message seen in this conversation
let restore = null // the saved distance from the bottom, until the chat's first rows are in
let saving = null
let draggingSelection = false
let deferredApp = null
let timerHandle = null // ticks the [data-since] spans once a second

function selectionInTail(feed, fromIndex) {
    if (typeof getSelection !== 'function') return false
    const sel = getSelection()
    if (!sel || sel.isCollapsed || !sel.rangeCount) return false
    const nodes = [sel.anchorNode, sel.focusNode].filter(Boolean)
    if (!nodes.length) return false
    for (let i = fromIndex; i < feed.children.length; i++) {
        const child = feed.children[i]
        if (child && typeof child.contains === 'function' && nodes.some((n) => child.contains(n))) return true
    }
    return false
}

const isLiveHtml = (s) => /class="pe think/.test(s || '')

const distance = (feed) => feed.scrollHeight - feed.scrollTop - feed.clientHeight

// Update running [data-since] timer spans directly via textContent so ticking never triggers
// HTML diffs or row re-renders (matching t3code apps/web/src/lib/tickTextContent.ts).
export function tickTimers(feed, nowSec = Date.now() / 1000) {
    if (!feed || !feed.querySelectorAll) return 0
    const nodes = feed.querySelectorAll('[data-since]')
    for (const el of nodes) {
        const since = Number(el.getAttribute('data-since'))
        if (!Number.isFinite(since)) continue
        const minSec = Number(el.getAttribute('data-min-sec') || '1')
        const elapsed = Math.max(0, nowSec - since)
        const text = elapsed >= minSec ? fmtDur(elapsed) : ''
        if (el.textContent !== text) el.textContent = text
    }
    return nodes.length
}

function syncTimers(feed) {
    const count = tickTimers(feed)
    if (count > 0 && !timerHandle) {
        timerHandle = setInterval(() => {
            const cur = $('.pg-feed')
            if (!cur || tickTimers(cur) === 0) {
                clearInterval(timerHandle)
                timerHandle = null
            }
        }, 1000)
        // Do not pin Node.js event loops (e.g. unit tests) open when a live [data-since] span remains mounted.
        timerHandle?.unref?.()
    } else if (count === 0 && timerHandle) {
        clearInterval(timerHandle)
        timerHandle = null
    }
}

function parseFragment(html) {
    const tpl = document.createElement('template')
    tpl.innerHTML = html
    return tpl.content.firstElementChild
}

// What it does now changes in place, so that its spinner turns on.
function patchNow(cur, next) {
    if (!cur.classList.contains('think') || !next.classList.contains('think')) return false
    cur.className = `${next.className} still`
    const [curT, nextT] = [cur, next].map((el) => el.querySelector('.t'))
    if (curT.textContent !== nextT.textContent) curT.textContent = nextT.textContent
    const [curD, nextD] = [cur, next].map((el) => el.querySelector('[data-since]'))
    if (curD && nextD) curD.setAttribute('data-since', nextD.getAttribute('data-since'))
    else if (nextD) cur.append(nextD)
    else if (curD) curD.remove()
    return true
}

// Reconcile rendered row HTML against the live feed DOM: a changed row is replaced without its entrance, with
// `prepend` the rows at the end stay mounted and only what precedes them is inserted, and only new rows at the end animate in.
export function reconcileFeed(feed, html, { prepend = false } = {}) {
    const old = feed._rows || []
    let k = 0
    while (k < old.length && k < html.length && old[k] === html[k]) k++
    if (k === old.length && k === html.length) return { changed: false, grew: false }

    const grew = html.length > old.length
    const prior = new Set(old.slice(k))
    if (prepend && old.length > 0 && html.length > old.length && feed.children.length === old.length) {
        let tail = 0
        while (tail < old.length && old[old.length - 1 - tail] === html[html.length - 1 - tail]) tail++
        if (tail > 0) {
            for (let i = 0; i < old.length - tail; i++) feed.firstElementChild.remove()
            const anchor = feed.firstElementChild || null
            for (let i = 0; i < html.length - tail; i++) {
                const next = parseFragment(html[i])
                next.classList.add('still')
                feed.insertBefore(next, anchor)
            }
            feed._rows = html
            return { changed: true, grew }
        }
    }
    const shared = Math.min(old.length, html.length)
    for (let i = k; i < shared; i++) {
        if (old[i] === html[i]) continue
        const cur = feed.children[i], next = parseFragment(html[i])
        if (patchNow(cur, next)) continue
        next.classList.add('still')
        feed.replaceChild(next, cur)
    }
    while (feed.children.length > html.length) feed.lastElementChild.remove()
    for (let i = feed.children.length; i < html.length; i++) {
        const next = parseFragment(html[i])
        if (prior.has(html[i])) next.classList.add('still')
        feed.appendChild(next)
    }
    feed._rows = html
    return { changed: true, grew }
}
export function frameHtml() {
    return `<div class="pg-thread"><div class="pg-feed" tabindex="-1" role="region" aria-label="${tt('对话记录', 'Transcript')}">${loading()}</div>`
        + `<button type="button" class="pg-latest" data-act="latest" hidden>${icon('latest', 14)}<span></span></button>`
        + `<div class="pg-findbar" role="search" hidden><input type="text" autocomplete="off" spellcheck="false" placeholder="${tt('在当前对话中查找', 'Find in this chat')}" aria-label="${tt('在当前对话中查找', 'Find in this chat')}"><span class="n" aria-live="polite"></span>`
        + ic('up', tt('上一个', 'Previous match'), { act: 'find-prev', keys: label('shift+enter') }) + ic('down', tt('下一个', 'Next match'), { act: 'find-next', keys: label('enter') })
        + ic('close', tt('关闭查找', 'Close find'), { act: 'find-close', keys: 'Esc' }) + `</div></div>`
}

export function mount(app) {
    const feed = $('.pg-feed')
    const flushDeferred = () => {
        if (!deferredApp) return
        const next = deferredApp
        deferredApp = null
        draw(next)
    }
    feed.addEventListener('pointerdown', (e) => { if (e.button === 0) draggingSelection = true })
    const endDrag = () => {
        if (!draggingSelection) return
        draggingSelection = false
        flushDeferred()
    }
    if (typeof addEventListener === 'function') {
        addEventListener('pointerup', endDrag)
        addEventListener('pointercancel', endDrag)
    }
    if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
        document.addEventListener('selectionchange', () => {
            if (deferredApp && !draggingSelection) flushDeferred()
        })
    }
    feed.addEventListener('scroll', () => {
        follow = distance(feed) < NEAR
        if (follow) unseen = false
        latest()
        if (feed.scrollTop < 160 && app.view === 'chat' && app.loaded && app.loaded[app.chat]
            && app.hasMore && app.hasMore[app.chat] && !(app.loadingOlder && app.loadingOlder[app.chat])
            && typeof app.loadOlder === 'function') {
            app.loadOlder(app.chat)
        }
        clearTimeout(saving)
        saving = setTimeout(() => { if (feed.dataset.chat === key(app)) positions.set(app, follow ? null : Math.round(distance(feed))) }, 200)
    }, { passive: true })
    const field = $('.pg-findbar input')
    field.addEventListener('input', () => { at = -1; refind() })
    field.addEventListener('keydown', (e) => {
        if (e.key !== 'Enter' || e.isComposing || e.keyCode === 229) return
        e.preventDefault(); step(e.shiftKey ? -1 : 1)
    })
}

const key = (app) => `${app.identity.id}/${app.chat}`

function emptyState(app) {
    if (isWorkspace(app.chat)) return `<div class="pg-empty start"><b>${tt('空', 'Empty')}</b></div>`
    const who = app.identity && app.identity.name && app.identity.name !== 'default' ? app.identity.name : ''
    return `<div class="pg-empty start"><b>${esc(who || tt('暂无消息', 'No messages'))}</b></div>`
}

const latestMessageSeq = (records) => {
    let maxSeq = 0
    for (const r of records || []) {
        if (isMessageRecord(r)) {
            const s = Number(r.seq || 0)
            if (s > maxSeq) maxSeq = s
        }
    }
    return maxSeq
}

// Draw the open chat from what the app holds of it (records, the live reply, whether a turn runs).
export function draw(app, { anchorPrepend = false } = {}) {
    const feed = $('.pg-feed'), chat = app.chat, chatKey = key(app)
    const first = feed.dataset.chat !== chatKey
    if (first) {
        deferredApp = null; draggingSelection = false
        feed.innerHTML = ''; feed._rows = []; feed.dataset.chat = chatKey
        restore = positions.get(app); follow = !restore; unseen = false; lastMsgSeq = 0
    }
    const recs = app.records[chat] || []
    const pending = (app.pending && app.pending[chat]) || []
    const busy = app.busy(chat)
    const stopping = typeof app.isStopping === 'function' ? app.isStopping(chat) : false
    const own = isOwn(app)
    const waiting = app.waiting[chat] || []
    const ctx = {
        name: app.identity.name,
        identity: app.identity.id,
        chat,
        busy,
        stopping,
        live: app.live[chat],
        waiting,
        ...(own ? { state: app.life.state, problem: app.life.problem } : {}),
        own,
        meta: app.meta[chat],
        earlier: app.hasMore[chat],
        workspaceName: app.workspaceName,
        asks: own ? consent.rows(app.identity.id, app.identity.name, isWorkspace(chat) ? chat : null) : [],
        ...(isWorkspace(chat) ? { commands: app.commands[chat], opened: app.opened[chat], more: app.hasMore[chat] } : {}),
        handoffUrls: (app.handoff && app.handoff[chat]) || null,
    }
    let html
    if (!app.loaded[chat] && !pending.length && !waiting.length) {
        html = [app.problems[chat] ? problem(app.problems[chat], { title: tt('无法加载对话', 'Failed to load conversation'), retry: 'refresh' }) : loading()]
    } else {
        const all = pending.length ? [...recs, ...pending] : recs
        html = renderFeed(all, ctx)
        if (!html.length) html.push(emptyState(app))
        else if (app.hasMore && app.hasMore[chat]) {
            const loadingMore = Boolean(app.loadingOlder && app.loadingOlder[chat])
            const label = loadingMore
                ? `<span class="spin"></span>${tt('加载中…', 'Loading…')}`
                : tt('加载更早消息', 'Load earlier')
            html.unshift(`<div class="feed-more"><button type="button" class="feed-more-btn" data-act="feed-older"${loadingMore ? ' disabled' : ''}>${label}</button></div>`)
        }
    }
    // Preserve active text selection during streaming updates (avoid wiping user drag/selection)
    const old = feed._rows || []
    let k = 0
    while (k < old.length && k < html.length && old[k] === html[k]) k++
    if (k < old.length || k < html.length) {
        if (!first && !anchorPrepend && (draggingSelection || (selectionInTail(feed, k) && isLiveHtml(old[k]) && isLiveHtml(html[k])))) {
            deferredApp = app
            return
        }
        deferredApp = null
    }
    // Changed rows are replaced in place, without their entrance
    const allForMsg = pending.length ? [...recs, ...pending] : recs
    const curMsgSeq = latestMessageSeq(allForMsg)
    const hasNewMessage = curMsgSeq > lastMsgSeq
    if (curMsgSeq > lastMsgSeq) lastMsgSeq = curMsgSeq
    const prevScrollHeight = anchorPrepend && !first ? feed.scrollHeight : 0
    const prevScrollTop = anchorPrepend && !first ? feed.scrollTop : 0
    if (!first && !anchorPrepend && feed.scrollHeight > feed.clientHeight && distance(feed) >= NEAR) {
        follow = false
    }
    const command = document.activeElement?.closest?.('.pg-feed [data-command]')?.dataset.command
    const keepFocus = consent.keepFocus(feed)
    const { changed, grew } = reconcileFeed(feed, html, { prepend: anchorPrepend && !first })
    if (changed) {
        // the row of a command is drawn anew when something becomes of it, and the keyboard stays on it
        if (command && !feed.contains(document.activeElement)) feed.querySelector(`[data-command="${command}"] button`)?.focus({ preventScroll: true })
        keepFocus()
        if (!first && !anchorPrepend && !follow && (hasNewMessage || (grew && pending.length > 0))) unseen = true
        if (findOpen()) refind()
    }
    syncTimers(feed)
    hydrateLocalMedia(feed, app)
    if (anchorPrepend && !first) {
        feed.scrollTop = prevScrollTop + (feed.scrollHeight - prevScrollHeight)
        follow = distance(feed) < NEAR
    } else if (restore !== null && app.loaded[chat]) {
        feed.scrollTop = feed.scrollHeight - feed.clientHeight - restore
        restore = null; follow = distance(feed) < NEAR
    } else if (follow) feed.scrollTop = feed.scrollHeight
    latest()
}

function latest() {
    const b = $('.pg-latest'), feed = $('.pg-feed')
    if (!b) return
    const away = !follow && distance(feed) >= NEAR
    b.hidden = !away
    b.classList.toggle('new', unseen)
    b.querySelector('span').textContent = unseen ? tt('有新消息', 'New messages') : tt('回到最新', 'Jump to latest')
}
let jumpFlashTimer = null
export function focusRecord(seq) {
    const feed = $('.pg-feed')
    if (!feed || seq == null) return false
    const seqStr = String(seq)
    let target = feed.querySelector(`[data-seq="${seqStr}"]`)
    if (!target) {
        const num = Number(seqStr)
        if (Number.isFinite(num)) {
            let best = null, bestSeq = -Infinity
            for (const el of feed.querySelectorAll('[data-seq]')) {
                const n = Number(el.getAttribute('data-seq'))
                if (Number.isFinite(n) && n <= num && n > bestSeq) { bestSeq = n; best = el }
            }
            target = best
        }
    }
    if (!target) return false
    follow = false
    if (typeof target.scrollIntoView === 'function') target.scrollIntoView({ behavior: 'smooth', block: 'center' })
    for (const old of feed.querySelectorAll('.jump-flash')) old.classList.remove('jump-flash')
    target.classList.add('jump-flash')
    clearTimeout(jumpFlashTimer)
    jumpFlashTimer = setTimeout(() => target.classList.remove('jump-flash'), 1600)
    return true
}

export function toLatest() {
    const feed = $('.pg-feed')
    feed.scrollTop = feed.scrollHeight
    follow = true; unseen = false
    latest()
}

// ── find in the chat ──
let ranges = [], at = -1
const findOpen = () => { const bar = $('.pg-findbar'); return !!bar && !bar.hidden }
const shownNode = (node) => (node.checkVisibility ? node.checkVisibility() : node.offsetParent !== null)
const marks = () => (typeof CSS !== 'undefined' && CSS.highlights && typeof Highlight !== 'undefined' ? CSS.highlights : null)

export function openFind() {
    const bar = $('.pg-findbar'), field = bar.querySelector('input')
    bar.hidden = false
    field.focus(); field.select()
    at = -1; refind()
}
export function closeFind() {
    if (!findOpen()) return false
    $('.pg-findbar').hidden = true
    ranges = []; at = -1
    if (marks()) { marks().delete('find'); marks().delete('find-now') } else getSelection().removeAllRanges()
    $('.pg-compose textarea').focus()
    return true
}
// Every place the text occurs in what the transcript shows now (case does not matter).
function refind() {
    const feed = $('.pg-feed'), bar = $('.pg-findbar'), needle = bar.querySelector('input').value.toLowerCase()
    ranges = []
    if (needle) {
        const walker = document.createTreeWalker(feed, NodeFilter.SHOW_TEXT)
        for (let node = walker.nextNode(); node; node = walker.nextNode()) {
            const text = node.data.toLowerCase()
            let from = text.indexOf(needle)
            if (from < 0 || !node.parentElement || !shownNode(node.parentElement)) continue
            for (; from >= 0; from = text.indexOf(needle, from + needle.length)) {
                const range = document.createRange()
                range.setStart(node, from); range.setEnd(node, from + needle.length)
                ranges.push(range)
            }
        }
    }
    if (!ranges.length) at = -1
    else if (at < 0 || at >= ranges.length) {
        // start with the first match in view, as a page's own find does
        const top = feed.getBoundingClientRect().top
        at = Math.max(0, ranges.findIndex((r) => r.getBoundingClientRect().bottom >= top))
    }
    paint(needle)
}
function paint(needle) {
    const bar = $('.pg-findbar'), feed = $('.pg-feed')
    bar.querySelector('.n').textContent = !needle ? '' : ranges.length ? `${at + 1} / ${ranges.length}` : tt('没有找到', 'No matches')
    bar.classList.toggle('none', !!needle && !ranges.length)
    const now = at >= 0 ? ranges[at] : null
    if (marks()) {
        marks().set('find', new Highlight(...ranges.filter((r) => r !== now)))
        if (now) marks().set('find-now', new Highlight(now)); else marks().delete('find-now')
    } else if (now) { const sel = getSelection(); sel.removeAllRanges(); sel.addRange(now) }
    if (!now) return
    const box = now.getBoundingClientRect(), view = feed.getBoundingClientRect()
    if (box.top < view.top + 8 || box.bottom > view.bottom - 8) feed.scrollTop += box.top - view.top - feed.clientHeight / 2
}
export function step(by) {
    if (!findOpen() || !ranges.length) return
    at = (at + by + ranges.length) % ranges.length
    paint($('.pg-findbar input').value)
}
