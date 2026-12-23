import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { readFileSync, readdirSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

// Minimal DOM implementation for testing thread.draw() and chat.rows() in Node without external deps.
const VOID_TAGS = new Set(['AREA', 'BASE', 'BR', 'COL', 'EMBED', 'HR', 'IMG', 'INPUT', 'LINK', 'META', 'PARAM', 'SOURCE', 'TRACK', 'WBR'])

class MockClassList {
    constructor(el) { this.el = el }
    _list() { return (this.el.getAttribute('class') || '').split(/\s+/).filter(Boolean) }
    contains(c) { return this._list().includes(c) }
    add(...cs) {
        const s = new Set(this._list())
        for (const c of cs) if (c) s.add(c)
        this.el.setAttribute('class', [...s].join(' '))
    }
    toggle(c, force) {
        const has = this.contains(c)
        const want = force === undefined ? !has : !!force
        const s = new Set(this._list())
        if (want) s.add(c); else s.delete(c)
        this.el.setAttribute('class', [...s].join(' '))
        return want
    }
}

function parseAttrs(raw) {
    const attrs = new Map()
    const re = /([:@\w-]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/g
    let m
    while ((m = re.exec(raw))) {
        const name = m[1].toLowerCase()
        const val = m[2] ?? m[3] ?? m[4] ?? ''
        attrs.set(name, val)
    }
    return attrs
}

function matchesCompound(el, compound) {
    let rest = compound
    const tagMatch = rest.match(/^[a-zA-Z][\w-]*/)
    if (tagMatch) {
        if (el.tagName !== tagMatch[0].toUpperCase()) return false
        rest = rest.slice(tagMatch[0].length)
    }
    const tokenRe = /(\.[a-zA-Z0-9_-]+|\[[^\]]+\])/g
    let m
    while ((m = tokenRe.exec(rest))) {
        const tok = m[1]
        if (tok.startsWith('.')) {
            if (!el.classList.contains(tok.slice(1))) return false
        } else {
            const inner = tok.slice(1, -1)
            const eq = inner.indexOf('=')
            if (eq < 0) {
                if (!el.hasAttribute(inner.toLowerCase())) return false
            } else {
                const k = inner.slice(0, eq).trim().toLowerCase()
                const v = inner.slice(eq + 1).trim().replace(/^["']|["']$/g, '')
                if (el.getAttribute(k) !== v) return false
            }
        }
    }
    return true
}

function matchesSelector(el, selector) {
    const parts = selector.trim().split(/\s+/)
    if (!matchesCompound(el, parts[parts.length - 1])) return false
    let cur = el.parentElement
    for (let i = parts.length - 2; i >= 0; i--) {
        while (cur && !matchesCompound(cur, parts[i])) cur = cur.parentElement
        if (!cur) return false
        cur = cur.parentElement
    }
    return true
}

class MockElement {
    constructor(tagName, attrs = new Map()) {
        this.tagName = tagName.toUpperCase()
        this._attrs = attrs
        this.children = []
        this.parentElement = null
        this._text = ''
        this.dataset = {}
        this.classList = new MockClassList(this)
        this.scrollTop = 0
        this.scrollHeight = 100
        this.clientHeight = 100
        for (const [k, v] of attrs.entries()) {
            if (k.startsWith('data-')) {
                const camel = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase())
                this.dataset[camel] = v
            }
        }
    }
    getAttribute(name) { const v = this._attrs.get(name.toLowerCase()); return v === undefined ? null : v }
    hasAttribute(name) { return this._attrs.has(name.toLowerCase()) }
    setAttribute(name, val) { this._attrs.set(name.toLowerCase(), String(val)) }
    removeAttribute(name) { this._attrs.delete(name.toLowerCase()) }
    get open() { return this._attrs.has('open') }
    set open(v) { if (v) this._attrs.set('open', ''); else this._attrs.delete('open') }
    get lastElementChild() { return this.children[this.children.length - 1] || null }
    get nextElementSibling() {
        if (!this.parentElement) return null
        const idx = this.parentElement.children.indexOf(this)
        return idx >= 0 ? (this.parentElement.children[idx + 1] || null) : null
    }
    get textContent() { return this._text + this.children.map((c) => c.textContent).join('') }
    set textContent(v) { this._text = String(v ?? ''); this.children = [] }
    set innerHTML(html) {
        this.children = []
        this._text = ''
        if (html) this.insertAdjacentHTML('beforeend', html)
    }
    appendChild(child) {
        child.parentElement = this
        this.children.push(child)
        return child
    }
    remove() {
        if (!this.parentElement) return
        const i = this.parentElement.children.indexOf(this)
        if (i >= 0) this.parentElement.children.splice(i, 1)
        this.parentElement = null
    }
    insertAdjacentHTML(position, html) {
        assert.equal(position, 'beforeend')
        const stack = [this]
        const tagRe = /<!--[\s\S]*?-->|<(\/)?([a-zA-Z][\w-]*)([^>]*?)(\/)?>|([^<]+)/g
        let m
        while ((m = tagRe.exec(html))) {
            if (m[5] !== undefined) {
                stack[stack.length - 1]._text += m[5]
                continue
            }
            if (!m[2]) continue
            const closing = !!m[1]
            const tag = m[2].toUpperCase()
            const attrRaw = m[3] || ''
            const selfClose = !!m[4] || VOID_TAGS.has(tag)
            if (closing) {
                for (let i = stack.length - 1; i > 0; i--) {
                    if (stack[i].tagName === tag) { stack.length = i; break }
                }
            } else {
                const el = new MockElement(tag, parseAttrs(attrRaw))
                stack[stack.length - 1].appendChild(el)
                if (!selfClose) stack.push(el)
            }
        }
    }
    matches(sel) { return matchesSelector(this, sel) }
    querySelectorAll(sel) {
        const out = []
        const walk = (node) => {
            for (const c of node.children) {
                if (matchesSelector(c, sel)) out.push(c)
                walk(c)
            }
        }
        walk(this)
        return out
    }
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null }
    focus() {}
}

const feed = new MockElement('div')
feed.setAttribute('class', 'pg-feed')
const tl = new MockElement('div')
tl.setAttribute('class', 'tl')

globalThis.location = { search: '' }
globalThis.document = {
    documentElement: { lang: 'en' },
    compatMode: 'CSS1Compat',
    activeElement: null,
    body: new MockElement('body'),
    querySelector(sel) {
        if (sel === '.pg-feed') return feed
        if (sel === '.tl') return tl
        return null
    },
    querySelectorAll() { return [] },
}

const { draw, drawTimeline } = await import('./thread.js')
const timeline = await import('./timeline.js')
const { rows, renderFeed, deriveFeedModel, call, liveRow, working, reconcilePending, collectPreviewHandoff, mergeChatRecords, isMessageRecord } = await import('./chat.js')
const { setLanguage, language } = await import('./i18n.js')

function makeApp({ chat = 'c1', records = [], pending = {}, handoff = {}, live = null, busy = true, loaded = true, showTimeline = false, thinking = 'collapsed' } = {}) {
    return {
        identity: { id: 'default', name: 'Harness' },
        chat,
        records: { [chat]: records },
        pending,
        handoff,
        loaded: { [chat]: loaded },
        problems: {},
        live: { [chat]: live },
        busy: () => busy,
        titles: () => ({}),
        row: () => ({}),
        values: { general: { thinking } },
        thinkingMode: () => thinking,
        showTimeline,
    }
}

function deferred() {
    let resolve, reject
    const promise = new Promise((res, rej) => { resolve = res; reject = rej })
    return { promise, resolve, reject }
}

const flushAsync = () => new Promise((resolve) => setImmediate(resolve))

async function withMockLanesFetch(fn) {
    const prevFetch = globalThis.fetch
    const pending = new Map()
    const requests = []
    globalThis.fetch = (rawUrl) => {
        const parsed = new URL(String(rawUrl), 'http://localhost')
        assert.equal(parsed.pathname, '/api/lanes')
        const run = parsed.searchParams.get('run')
        const d = deferred()
        requests.push({ run, deferred: d })
        if (!pending.has(run)) pending.set(run, [])
        pending.get(run).push(d)
        return d.promise
    }
    const respond = (run, lanes, index = 0) => {
        const list = pending.get(run) || []
        const target = list[index]
        assert.ok(target, `expected pending /api/lanes request for run=${run} at index=${index}`)
        target.resolve({ ok: true, json: async () => ({ lanes }) })
    }
    try {
        await fn({ respond, requests })
    } finally {
        globalThis.fetch = prevFetch
    }
}

const taskRunRecords = (run, baseTime = 1000) => [
    { seq: 1, event: 'action', verb: 'task', goal: `goal ${run}`, time: baseTime },
    { seq: 2, event: 'outcome', verb: 'task', end: 'done', run, time: baseTime + 10 },
]

test('CSS hides .task-live immediately following an open details.act', () => {
    const css = readFileSync(new URL('../app.css', import.meta.url), 'utf8')
    const baseIdx = css.indexOf('.task-live {')
    const hideIdx = css.search(/details\.act\[open\]\s*\+\s*\.task-live\s*\{\s*display:\s*none;?\s*\}/)
    assert.ok(baseIdx >= 0, 'expected .task-live base rule in app.css')
    assert.ok(hideIdx > baseIdx, 'expected details.act[open] + .task-live { display: none; } after .task-live')

    // Verify rendered DOM places .task-live as the immediate next sibling of details.act while running,
    // and removes .task-live once the task finishes.
    const ctx = { name: 'Harness', identity: 'default', chat: 'c1', titles: {}, thinking: true, busy: true }
    const runningRecs = [
        { seq: 1, event: 'action', verb: 'task', goal: 'run tests', time: 100 },
        { seq: 2, event: 'task_step', kind: 'cell', number: 1, code: 'pytest', status: 'ok', time: 101 },
    ]
    const host = new MockElement('div')
    host.innerHTML = rows(runningRecs, ctx).join('')
    const actDetails = host.querySelector('details.act')
    assert.ok(actDetails, 'running task with steps renders details.act')
    assert.ok(actDetails.nextElementSibling?.classList.contains('task-live'), '.task-live is immediate sibling of details.act')

    const endedRecs = [...runningRecs, { seq: 3, event: 'outcome', verb: 'task', end: 'done', time: 105 }]
    host.innerHTML = rows(endedRecs, { ...ctx, busy: false }).join('')
    assert.equal(host.querySelector('.task-live'), null, 'ended task omits .task-live')
})

test('thread.draw preserves expanded details.act across live task_step updates', () => {
    const recs = [
        { seq: 1, event: 'user', text: 'Run checks', time: 100 },
        { seq: 2, event: 'action', verb: 'task', goal: 'Run checks', time: 101 },
        { seq: 3, event: 'task_step', kind: 'cell', number: 1, code: 'step 1', status: 'ok', time: 102 },
    ]
    draw(makeApp({ chat: 'chat-steps', records: recs, busy: true }))

    let act = feed.querySelector('details.act')
    assert.ok(act)
    assert.equal(act.open, false)

    // User expands the running task details
    act.open = true

    // Several new task_step records arrive; each causes row replacement in thread.draw()
    for (let n = 2; n <= 7; n++) {
        recs.push({ seq: n + 2, event: 'task_step', kind: 'cell', number: n, code: `step ${n}`, status: 'ok', time: 101 + n })
        draw(makeApp({ chat: 'chat-steps', records: recs, busy: true }))
        act = feed.querySelector('details.act')
        assert.ok(act)
        assert.equal(act.open, true, `details.act should stay open after step ${n}`)
        assert.match(act.textContent, new RegExp(`Steps \\(${n}\\)|执行步骤 \\(${n}\\)`))
    }

    // If user collapses it while still running, subsequent steps keep it collapsed
    act.open = false
    recs.push({ seq: 20, event: 'task_step', kind: 'cell', number: 8, code: 'step 8', status: 'ok', time: 120 })
    draw(makeApp({ chat: 'chat-steps', records: recs, busy: true }))
    assert.equal(feed.querySelector('details.act').open, false)
})

test('thread.draw preserves details open state across group transitions, sumup, thinking, and chat switch', () => {
    // 1. Single action expanded -> gains second action in same group -> first stays open, second starts closed
    const recs = [
        { seq: 10, event: 'action', verb: 'task', goal: 'first task', time: 200 },
        { seq: 11, event: 'task_step', kind: 'cell', number: 1, code: 'cmd 1', status: 'ok', time: 201 },
    ]
    draw(makeApp({ chat: 'chat-trans', records: recs, busy: true }))
    const firstAct = feed.querySelector('details.act')
    firstAct.open = true

    recs.push({ seq: 12, event: 'action', verb: 'task', goal: 'second task', time: 202 })
    recs.push({ seq: 13, event: 'task_step', kind: 'cell', number: 1, code: 'cmd 2', status: 'ok', time: 203 })
    draw(makeApp({ chat: 'chat-trans', records: recs, busy: true }))

    let acts = feed.querySelectorAll('details.act')
    assert.equal(acts.length, 2)
    assert.equal(acts[0].open, true, 'first action stays open when group grows from 1 to 2 actions')
    assert.equal(acts[1].open, false, 'newly added second action starts closed')

    // 2. Turn ends -> group wraps into details.pe.acts.sumup; inner open state survives,
    //    and once sumup is opened, further redraws keep both sumup and inner act open.
    recs.push({ seq: 14, event: 'outcome', verb: 'task', end: 'done', time: 204 })
    recs.push({ seq: 15, event: 'outcome', verb: 'task', end: 'done', time: 205 })
    draw(makeApp({ chat: 'chat-trans', records: recs, busy: false }))

    let sumup = feed.querySelector('details.sumup')
    assert.ok(sumup)
    assert.equal(sumup.open, false)
    assert.equal(sumup.querySelectorAll('details.act')[0].open, true)

    sumup.open = true
    // Trigger replacement of the sumup row (e.g., an action_result arrives on the last action)
    recs.push({ seq: 16, event: 'action_result', result: 'all passed', time: 206 })
    draw(makeApp({ chat: 'chat-trans', records: recs, busy: false }))
    sumup = feed.querySelector('details.sumup')
    assert.equal(sumup.open, true, 'sumup details stays open across row replacement')
    assert.equal(sumup.querySelectorAll('details.act')[0].open, true, 'inner act stays open inside sumup')

    // 3. Live thinking in expanded mode starts open, respects user collapse during streaming, and resets to closed on final reply
    draw(makeApp({ chat: 'chat-trans', records: recs, live: { reasoning: 'part 1', text: '' }, busy: true, thinking: 'expanded' }))
    let liveThink = feed.querySelector('details.thinking')
    assert.equal(liveThink.open, true)
    liveThink.open = false
    draw(makeApp({ chat: 'chat-trans', records: recs, live: { reasoning: 'part 1 + part 2', text: '' }, busy: true, thinking: 'expanded' }))
    liveThink = feed.querySelector('details.thinking')
    assert.equal(liveThink.open, false, 'manually collapsed live thinking stays collapsed while streaming')

    recs.push({ seq: 17, event: 'reply', reasoning: 'part 1 + part 2', text: 'hi', time: 207 })
    draw(makeApp({ chat: 'chat-trans', records: recs, live: null, busy: false, thinking: 'expanded' }))
    const replyThink = feed.querySelector('details.thinking')
    assert.equal(replyThink.open, false)

    // 4. Switching to another chat does not inherit open state
    const otherRecs = [
        { seq: 10, event: 'action', verb: 'task', goal: 'other chat task', time: 300 },
        { seq: 11, event: 'task_step', kind: 'cell', number: 1, code: 'other', status: 'ok', time: 301 },
    ]
    draw(makeApp({ chat: 'chat-other', records: otherRecs, busy: true }))
    assert.equal(feed.querySelector('details.act').open, false, 'chat switch resets details open state')
})

test('thread.draw preserves details.act open state even when records omit seq', () => {
    const recs = [
        { event: 'action', verb: 'task', goal: 'no seq task', time: 400 },
        { event: 'task_step', kind: 'cell', number: 1, code: 'a', status: 'ok', time: 401 },
    ]
    draw(makeApp({ chat: 'chat-noseq', records: recs, busy: true }))
    feed.querySelector('details.act').open = true

    recs.push({ event: 'task_step', kind: 'cell', number: 2, code: 'b', status: 'ok', time: 402 })
    draw(makeApp({ chat: 'chat-noseq', records: recs, busy: true }))
    assert.equal(feed.querySelector('details.act').open, true)
})

test('stale out-of-order timeline fetch from an old chat does not replace the current chat timeline', async () => {
    await withMockLanesFetch(async ({ respond }) => {
        tl.innerHTML = ''
        const app = {
            identity: { id: 'default', name: 'Harness' },
            chat: 'chat-old',
            records: {
                'chat-old': taskRunRecords('run-old', 1000),
                'chat-new': taskRunRecords('run-new', 2000),
            },
            loaded: { 'chat-old': true, 'chat-new': true },
            problems: {},
            live: {},
            busy: () => false,
            titles: () => ({}),
            row: () => ({}),
            showTimeline: true,
        }

        // Open old chat: starts async /api/lanes?run=run-old
        draw(app)

        // Switch to new chat before old chat's /api/lanes resolves
        app.chat = 'chat-new'
        draw(app)
        assert.equal(tl.textContent, '', 'switching chats clears the previous timeline while the new one loads')

        // New chat's response resolves first and renders into .tl
        respond('run-new', [{ kind: 'task', label: 'new-chat-lane', spans: [{ start: 2001, end: 2005, status: 'ok' }] }])
        await flushAsync()
        assert.match(tl.textContent, /new-chat-lane/)
        assert.doesNotMatch(tl.textContent, /old-chat-lane/)

        // Stale response from the old chat arrives later (out of order) and must be ignored
        respond('run-old', [{ kind: 'task', label: 'old-chat-lane', spans: [{ start: 1001, end: 1005, status: 'ok' }] }])
        await flushAsync()
        assert.match(tl.textContent, /new-chat-lane/)
        assert.doesNotMatch(tl.textContent, /old-chat-lane/)
    })
})

test('stale old-chat timeline fetch does not overwrite empty, hidden, or revisited chat timelines', async () => {
    await withMockLanesFetch(async ({ respond }) => {
        // 1. Old chat (slow run) -> switch to empty chat (immediate render) -> old response arrives late
        tl.innerHTML = ''
        draw(makeApp({ chat: 'chat-slow', records: taskRunRecords('run-slow', 3000), busy: false, showTimeline: true }))
        draw(makeApp({ chat: 'chat-empty', records: [], busy: false, showTimeline: true }))
        assert.ok(tl.querySelector('.tl-empty'), 'empty chat renders empty timeline immediately')

        respond('run-slow', [{ kind: 'task', label: 'stale-empty-leak', spans: [{ start: 3001, end: 3004, status: 'ok' }] }])
        await flushAsync()
        assert.ok(tl.querySelector('.tl-empty'), 'empty timeline remains after stale response resolves')
        assert.doesNotMatch(tl.textContent, /stale-empty-leak/)

        // 2. Old chat (slow run) -> timeline hidden before response arrives -> stale response does not draw
        tl.innerHTML = ''
        const hidingApp = makeApp({ chat: 'chat-hide', records: taskRunRecords('run-hide', 4000), busy: false, showTimeline: true })
        draw(hidingApp)
        hidingApp.showTimeline = false
        respond('run-hide', [{ kind: 'task', label: 'hidden-stale-lane', spans: [{ start: 4001, end: 4004, status: 'ok' }] }])
        await flushAsync()
        assert.doesNotMatch(tl.textContent, /hidden-stale-lane/)

        // 3. Old chat A -> switch to B -> switch back to A; first visit's stale response arrives after second visit's
        tl.innerHTML = ''
        draw(makeApp({ chat: 'chat-revisit', records: taskRunRecords('run-revisit', 5000), busy: false, showTimeline: true }))
        draw(makeApp({ chat: 'chat-middle', records: [], busy: false, showTimeline: true }))
        draw(makeApp({ chat: 'chat-revisit', records: taskRunRecords('run-revisit', 5000), busy: false, showTimeline: true }))

        respond('run-revisit', [{ kind: 'task', label: 'revisit-fresh', spans: [{ start: 5001, end: 5004, status: 'ok' }] }], 1)
        await flushAsync()
        assert.match(tl.textContent, /revisit-fresh/)

        respond('run-revisit', [{ kind: 'task', label: 'revisit-stale', spans: [{ start: 5001, end: 5004, status: 'ok' }] }], 0)
        await flushAsync()
        assert.match(tl.textContent, /revisit-fresh/)
        assert.doesNotMatch(tl.textContent, /revisit-stale/)
    })
})

test('timeline.draw and thread.drawTimeline ignore superseded out-of-order responses on the same host', async () => {
    await withMockLanesFetch(async ({ respond }) => {
        const host = new MockElement('div')
        const first = timeline.draw(host, taskRunRecords('run-v1', 6000))
        const second = timeline.draw(host, taskRunRecords('run-v2', 6100))

        respond('run-v2', [{ kind: 'task', label: 'lane-v2', spans: [{ start: 6101, end: 6105, status: 'ok' }] }])
        await second
        assert.match(host.textContent, /lane-v2/)

        respond('run-v1', [{ kind: 'task', label: 'lane-v1', spans: [{ start: 6001, end: 6005, status: 'ok' }] }])
        await first
        assert.match(host.textContent, /lane-v2/)
        assert.doesNotMatch(host.textContent, /lane-v1/)

        // Explicit drawTimeline() also drops superseded responses when chats switch before completion
        tl.innerHTML = ''
        const app = {
            identity: { id: 'default', name: 'Harness' },
            chat: 'chat-dt-a',
            records: {
                'chat-dt-a': taskRunRecords('run-dt-a', 7000),
                'chat-dt-b': taskRunRecords('run-dt-b', 7100),
            },
            loaded: { 'chat-dt-a': true, 'chat-dt-b': true },
            problems: {},
            live: {},
            busy: () => false,
            titles: () => ({}),
            row: () => ({}),
            showTimeline: true,
        }
        const staleDraw = drawTimeline(app)
        app.chat = 'chat-dt-b'
        const currentDraw = drawTimeline(app)

        respond('run-dt-b', [{ kind: 'task', label: 'dt-lane-b', spans: [{ start: 7101, end: 7105, status: 'ok' }] }])
        await currentDraw
        assert.match(tl.textContent, /dt-lane-b/)

        respond('run-dt-a', [{ kind: 'task', label: 'dt-lane-a', spans: [{ start: 7001, end: 7005, status: 'ok' }] }])
        await staleDraw
        assert.match(tl.textContent, /dt-lane-b/)
        assert.doesNotMatch(tl.textContent, /dt-lane-a/)
    })
})

test('CSS centers .pg-latest with .pg-feed and .pg-composer-dock when .pg-ov-float is visible and resets at <=1039px', () => {
    const css = readFileSync(new URL('../app.css', import.meta.url), 'utf8')
    const tokens = readFileSync(new URL('../tokens.css', import.meta.url), 'utf8')
    assert.match(tokens, /--chat-pad-x:\s*24px;/)
    assert.match(tokens, /--overview-width:\s*284px;/)

    const baseIdx = css.search(/\.pg-latest\s*\{[^}]*left:\s*50%;[^}]*transform:\s*translateX\(-50%\);/)
    assert.ok(baseIdx >= 0, 'expected base .pg-latest centering rule in app.css')

    const wideRe = /\.pg-chatarea:has\(\s*>\s*\.pg-ov-float:not\(\[hidden\]\)\s*\)\s+\.pg-latest\s*\{\s*left:\s*calc\(50%\s*-\s*\(var\(--overview-width,\s*284px\)\s*\+\s*32px\s*-\s*var\(--chat-pad-x(?:,\s*24px)?\)\)\s*\/\s*2\);?\s*\}/
    const wideIdx = css.search(wideRe)
    assert.ok(wideIdx > baseIdx, 'expected wide-viewport .pg-latest centering override after base .pg-latest rule')

    const mediaIdx = css.indexOf('@media (max-width: 1039px)')
    assert.ok(mediaIdx > wideIdx, 'expected @media (max-width: 1039px) after wide-viewport .pg-latest override')
    const resetRe = /\.pg-chatarea:has\(\s*>\s*\.pg-ov-float:not\(\[hidden\]\)\s*\)\s+\.pg-latest\s*\{\s*left:\s*50%;?\s*\}/
    assert.ok(resetRe.test(css.slice(mediaIdx)), 'expected @media (max-width: 1039px) to reset .pg-latest left to 50%')
})

test('CSS disables rise animation on .pe.pe-user-wrap and reserves .msg-foot height', () => {
    const css = readFileSync(new URL('../app.css', import.meta.url), 'utf8')
    assert.match(css, /\.pe\.still[^{]*\.pe\.pe-user-wrap[^{]*\{\s*animation:\s*none;?\s*\}/)
    assert.match(css, /\.msg-foot\s*\{[^}]*min-height:\s*22px/)
})

test('optimistic user message renders above working/thinking and reconciles without duplicates', () => {
    const chat = 'chat-opt'
    const now = Date.now() / 1000
    const pending = {
        [chat]: [{
            event: 'user',
            optimistic: true,
            clientId: 'p-1',
            afterSeq: 0,
            text: 'Hello there',
            serverText: 'Hello there',
            time: now,
            files: [{ id: 'f1', name: 'note.txt', mime: 'text/plain', size: 12 }],
        }],
    }

    // 1. Immediately on send (before POST /api/agent/say finishes): optimistic bubble appears
    draw(makeApp({ chat, records: [], pending, busy: false }))
    let wraps = feed.querySelectorAll('.pe-user-wrap')
    assert.equal(wraps.length, 1)
    assert.equal(wraps[0].getAttribute('data-pending'), 'p-1')
    assert.equal(wraps[0].querySelector('[data-act="msg-rewind"]'), null, 'optimistic row omits rewind button until confirmed')
    assert.match(wraps[0].textContent, /Hello there/)
    assert.match(wraps[0].textContent, /note\.txt/)

    // 2. Turn becomes busy before server user event arrives: user bubble stays above working/thinking
    draw(makeApp({ chat, records: [], pending, busy: true }))
    assert.equal(feed.children.length, 2)
    assert.ok(feed.children[0].classList.contains('pe-user-wrap'))
    assert.ok(feed.children[1].classList.contains('think'))

    draw(makeApp({ chat, records: [], pending, live: { text: '', reasoning: '', since: now }, busy: true }))
    assert.equal(feed.children.length, 2)
    assert.ok(feed.children[0].classList.contains('pe-user-wrap'))
    assert.ok(feed.children[1].classList.contains('think'))

    // 3. Server user + hidden checkpoint records arrive: deduplicates to 1 confirmed user bubble
    const serverRecs = [
        { seq: 1, event: 'user', text: 'Hello there', time: now + 0.1, files: [{ id: 'f1', name: 'note.txt', mime: 'text/plain', size: 12 }] },
        { seq: 2, event: 'checkpoint', target_seq: 1, checkpoint: { sha: 'abc123' }, time: now + 0.2 },
    ]
    pending[chat] = reconcilePending(pending[chat], serverRecs)
    assert.equal(pending[chat].length, 0)
    draw(makeApp({ chat, records: serverRecs, pending, busy: true }))
    wraps = feed.querySelectorAll('.pe-user-wrap')
    assert.equal(wraps.length, 1, 'no duplicate user bubble after server confirmation')
    assert.equal(wraps[0].getAttribute('data-seq'), '1')
    assert.ok(wraps[0].querySelector('[data-act="msg-rewind"]'), 'confirmed row includes rewind button')
    assert.equal(feed.children.length, 2, 'hidden checkpoint event renders no row')
})

test('reconcilePending handles place suffix, slash commands, repeated messages, and server-queued jobs', () => {
    const placePending = [{
        event: 'user', optimistic: true, clientId: 'p-place', afterSeq: 2,
        text: 'Fix bug', serverText: 'Fix bug\n\n(Work in the place p1.)',
    }]
    assert.equal(reconcilePending(placePending, [{ seq: 2, event: 'user', text: 'Fix bug' }]).length, 1, 'ignores records at or before afterSeq')
    assert.equal(reconcilePending(placePending, [{ seq: 3, event: 'user', text: 'Fix bug\n\n(Work in the place p1.)' }]).length, 0)

    const slashPending = [{
        event: 'user', optimistic: true, clientId: 'p-slash', afterSeq: 3,
        text: '/review src/app.py', serverText: '/review src/app.py',
    }]
    assert.equal(reconcilePending(slashPending, [{ seq: 4, event: 'user', text: '/review src/app.py', command: 'review' }]).length, 0)

    const queuedPending = [{
        event: 'user', optimistic: true, clientId: 'p-q', jobId: 'job-99', afterSeq: 4,
        text: 'Follow up', serverText: 'Follow up',
    }]
    assert.equal(reconcilePending(queuedPending, [], { queued: [{ id: 'job-99', text: 'Follow up' }] }).length, 0)
})

test('draft image optimistic bubble matches server UI, reconciles via client_id and hands off blob preview without duplicates', () => {
    const chat = 'chat-draft-img'
    const now = Date.now() / 1000
    const pending = {
        [chat]: [{
            event: 'user', optimistic: true, clientId: 'p-img-1', afterSeq: 0,
            text: '为啥卡住了', serverText: '为啥卡住了', time: now,
            files: [{ id: null, name: 'image.png', mime: 'image/png', type: 'image/png', size: 24332, url: '', previewUrl: 'blob:draft-shot' }],
        }],
    }
    // 1. Optimistic frame renders image thumbnail outside bubble (no file-card degradation)
    draw(makeApp({ chat, records: [], pending, busy: false }))
    let wraps = feed.querySelectorAll('.pe-user-wrap')
    assert.equal(wraps.length, 1)
    const optImg = wraps[0].querySelector('.msg-att-img img')
    assert.ok(optImg, 'optimistic image must render in .msg-att-img slot')
    assert.equal(optImg.getAttribute('src'), 'blob:draft-shot')
    assert.equal(wraps[0].querySelector('.msg-att-card'), null, 'optimistic image must never render as a file card')

    // 2. Server confirms with client_id + uploaded attachment id: exact ack + blob preview handoff
    const serverRecs = [{
        seq: 3, event: 'user', client_id: 'p-img-1', text: '为啥卡住了', time: now + 0.2,
        files: [{ id: 'f09d087cc23', name: 'image.png', mime: 'image/png', type: 'image/png', size: 24332, url: '/api/app/attachments/f09d087cc23' }],
    }]
    const handoff = {}
    pending[chat] = reconcilePending(pending[chat], serverRecs, null, {
        onAck(p, r) {
            const { handoffs } = collectPreviewHandoff(p, r)
            assert.equal(handoffs.length, 1)
            assert.equal(handoffs[0].id, 'f09d087cc23')
            assert.equal(handoffs[0].blobUrl, 'blob:draft-shot')
            handoff[chat] = { [handoffs[0].id]: handoffs[0].blobUrl }
        },
    })
    assert.equal(pending[chat].length, 0, 'client_id ack must remove optimistic bubble even when draft file id was null')

    // 3. During handoff: single confirmed bubble still displays blob preview seamlessly
    draw(makeApp({ chat, records: serverRecs, pending, handoff, busy: true }))
    wraps = feed.querySelectorAll('.pe-user-wrap')
    assert.equal(wraps.length, 1, 'no duplicate bubble after server ack')
    assert.equal(wraps[0].getAttribute('data-seq'), '3')
    assert.equal(wraps[0].querySelector('.msg-att-img img').getAttribute('src'), 'blob:draft-shot')

    // 4. After server image preload finishes and handoff clears: switches cleanly to server URL
    delete handoff[chat]
    draw(makeApp({ chat, records: serverRecs, pending, handoff, busy: true }))
    wraps = feed.querySelectorAll('.pe-user-wrap')
    assert.equal(wraps.length, 1)
    assert.match(wraps[0].querySelector('.msg-att-img img').getAttribute('src'), /\/api\/app\/attachments\/f09d087cc23/)

    // 5. Legacy host fallback (no client_id) still matches null-id draft files by name+size and rejects mismatches
    const legacyPending = [{
        event: 'user', optimistic: true, clientId: 'p-leg', afterSeq: 0,
        text: 'hello', serverText: 'hello',
        files: [{ id: null, name: 'shot.png', size: 1234 }],
    }]
    assert.equal(reconcilePending(legacyPending, [{ seq: 1, event: 'user', text: 'hello', files: [{ id: 'a1', name: 'other.png', size: 1234 }] }]).length, 1)
    assert.equal(reconcilePending(legacyPending, [{ seq: 1, event: 'user', text: 'hello', files: [{ id: 'a1', name: 'shot.png', size: 1234 }] }]).length, 0)
})

test('optimistic user messages stay isolated per chat across switching and roll back on failure', () => {
    const pending = {
        'chat-a': [{ event: 'user', optimistic: true, clientId: 'p-a', afterSeq: 0, text: 'Only in A', serverText: 'Only in A', time: Date.now() / 1000 }],
    }
    draw(makeApp({ chat: 'chat-a', records: [], pending, busy: false }))
    assert.equal(feed.querySelectorAll('.pe-user-wrap').length, 1)

    // Switch to chat-b: chat-a pending message does not bleed into chat-b
    draw(makeApp({ chat: 'chat-b', records: [], pending, busy: false }))
    assert.equal(feed.querySelectorAll('.pe-user-wrap').length, 0)

    // Switch back to chat-a: still visible until reconciled or rolled back
    draw(makeApp({ chat: 'chat-a', records: [], pending, busy: false }))
    assert.equal(feed.querySelectorAll('.pe-user-wrap').length, 1)

    // Send failure rollback removes the optimistic bubble
    delete pending['chat-a']
    draw(makeApp({ chat: 'chat-a', records: [], pending, busy: false }))
    assert.equal(feed.querySelectorAll('.pe-user-wrap').length, 0)
})

test('artifact card renders at turn footer after reply and merges surrounding actions', () => {
    const ctx = { name: 'Harness', identity: 'default', chat: 'c1', titles: {}, thinking: true, busy: false }

    // (a) user -> action -> artifact -> reply renders user -> activity -> reply -> artifact
    const standardRecs = [
        { seq: 1, event: 'user', text: 'Write a plan', time: 100 },
        { seq: 2, event: 'action', verb: 'read_file', args: { path: 'a.js' }, time: 101 },
        { seq: 3, event: 'outcome', verb: 'read_file', end: 'done', time: 102 },
        { seq: 4, event: 'artifact', name: 'implementation_plan.md', title: 'Plan', summary: 'v1', time: 103 },
        { seq: 5, event: 'reply', text: 'Here is the plan.', time: 104 },
    ]
    const hostA = new MockElement('div')
    hostA.innerHTML = rows(standardRecs, ctx).join('')
    assert.equal(hostA.children.length, 4)
    assert.ok(hostA.children[0].classList.contains('pe-user-wrap'))
    assert.ok(hostA.children[1].classList.contains('acts'))
    assert.ok(hostA.children[2].classList.contains('say'))
    assert.ok(hostA.children[3].classList.contains('artifact'))

    // (b) user -> action1 -> artifact -> action2 -> reply keeps one merged activity group and places artifact after reply
    const mergedRecs = [
        { seq: 1, event: 'user', text: 'Inspect and plan', time: 200 },
        { seq: 2, event: 'action', verb: 'read_file', args: { path: 'a.js' }, time: 201 },
        { seq: 3, event: 'outcome', verb: 'read_file', end: 'done', time: 202 },
        { seq: 4, event: 'artifact', name: 'implementation_plan.md', title: 'Plan', summary: 'draft', time: 203 },
        { seq: 5, event: 'action', verb: 'read_file', args: { path: 'b.js' }, time: 204 },
        { seq: 6, event: 'outcome', verb: 'read_file', end: 'done', time: 205 },
        { seq: 7, event: 'reply', text: 'Done.', time: 206 },
    ]
    const hostB = new MockElement('div')
    hostB.innerHTML = rows(mergedRecs, ctx).join('')
    assert.equal(hostB.children.length, 4)
    assert.ok(hostB.children[0].classList.contains('pe-user-wrap'))
    assert.equal(hostB.querySelectorAll('.pe.acts').length, 1, 'actions around artifact stay in one merged activity group')
    assert.ok(hostB.children[1].classList.contains('sumup'))
    assert.equal(hostB.children[1].querySelectorAll('.act').length, 2)
    assert.ok(hostB.children[2].classList.contains('say'))
    assert.ok(hostB.children[3].classList.contains('artifact'))

    // CSS rule anchors artifact card under reply
    const css = readFileSync(new URL('../app.css', import.meta.url), 'utf8')
    assert.match(css, /\.pe\.say\s*\+\s*\.pe\.card\.artifact\s*\{\s*margin-top:\s*-4px;?\s*\}/)
})

test('artifact cards deduplicate same filename to latest record and preserve distinct filename order', () => {
    const ctx = { name: 'Harness', identity: 'default', chat: 'c1', titles: {}, thinking: true, busy: false }
    const recs = [
        { seq: 1, event: 'user', text: 'Draft specs', time: 100 },
        { seq: 2, event: 'artifact', name: 'plan.md', title: 'Plan v1', summary: 'old summary', time: 101 },
        { seq: 3, event: 'artifact', name: 'notes.md', title: 'Notes', summary: 'notes summary', time: 102 },
        { seq: 4, event: 'artifact', name: 'plan.md', title: 'Plan v2', summary: 'latest summary', time: 103 },
        { seq: 5, event: 'reply', text: 'Updated both.', time: 104 },
    ]
    const host = new MockElement('div')
    host.innerHTML = rows(recs, ctx).join('')
    const cards = host.querySelectorAll('.pe.card.artifact')
    assert.equal(cards.length, 2)
    assert.equal(cards[0].getAttribute('data-artifact'), 'plan.md')
    assert.match(cards[0].textContent, /Plan v2/)
    assert.match(cards[0].textContent, /latest summary/)
    assert.doesNotMatch(cards[0].textContent, /old summary/)
    assert.equal(cards[1].getAttribute('data-artifact'), 'notes.md')
    assert.match(cards[1].textContent, /Notes/)
})

test('thread.draw keeps streaming liveRow before trailing artifact and marks settled reply and artifact .still', () => {
    const recs = [
        { seq: 1, event: 'action', verb: 'read_file', args: { path: 'a.js' }, time: 100 },
        { seq: 2, event: 'outcome', verb: 'read_file', end: 'done', time: 101 },
        { seq: 3, event: 'artifact', name: 'implementation_plan.md', title: 'Plan', summary: 'Steps', time: 102 },
    ]
    draw(makeApp({ chat: 'chat-art-stream', records: recs, live: { text: 'Writing summary...' }, busy: true }))
    assert.equal(feed.children.length, 3)
    assert.ok(feed.children[0].classList.contains('acts'))
    assert.ok(feed.children[1].classList.contains('say') && feed.children[1].classList.contains('live'))
    assert.ok(feed.children[2].classList.contains('artifact'))

    // Reply lands and live clears: reply stays at index 1, artifact stays at index 2, both get .still
    recs.push({ seq: 4, event: 'reply', text: 'Writing summary... done.', time: 103 })
    draw(makeApp({ chat: 'chat-art-stream', records: recs, live: null, busy: false }))
    assert.equal(feed.children.length, 3)
    assert.ok(feed.children[0].classList.contains('acts'))
    assert.ok(feed.children[1].classList.contains('say') && !feed.children[1].classList.contains('live'))
    assert.ok(feed.children[1].classList.contains('still'), 'settled reply should get .still')
    assert.ok(feed.children[2].classList.contains('artifact'))
    assert.ok(feed.children[2].classList.contains('still'), 'trailing artifact already shown should get .still')
})

test('active action followed by un-replied artifact stays live and omits working()', () => {
    // Multiple actions with an active (pending) action + trailing artifact: group stays live and no working()
    const recs = [
        { seq: 1, event: 'user', text: 'Run work', time: 100 },
        { seq: 2, event: 'action', verb: 'read_file', args: { path: 'a.js' }, time: 101 },
        { seq: 3, event: 'outcome', verb: 'read_file', end: 'done', time: 102 },
        { seq: 4, event: 'action', verb: 'run_command', args: { cmd: 'npm test' }, time: 103 },
        { seq: 5, event: 'artifact', name: 'implementation_plan.md', title: 'Plan', summary: 'WIP', time: 104 },
    ]
    draw(makeApp({ chat: 'chat-art-pending', records: recs, live: null, busy: true }))
    assert.equal(feed.children.length, 3)
    assert.ok(feed.children[0].classList.contains('pe-user-wrap'))
    assert.ok(feed.children[1].classList.contains('acts'))
    assert.equal(feed.children[1].tagName, 'DIV', 'active action group before trailing artifact stays live, not collapsed sumup')
    assert.ok(!feed.children[1].classList.contains('sumup'))
    assert.ok(feed.children[2].classList.contains('artifact'))
    assert.equal(feed.querySelector('.pe.think'), null, 'pending action already indicates activity; working() must not be appended')
})

test('completed turn with artifact places next turn working() and liveRow after previous artifact', () => {
    const recs = [
        { seq: 1, event: 'user', text: 'Plan it', time: 100 },
        { seq: 2, event: 'artifact', name: 'implementation_plan.md', title: 'Plan 1', summary: 'Done', time: 101 },
        { seq: 3, event: 'reply', text: 'Plan ready.', time: 102 },
    ]
    // Next turn busy (no live text yet): working() renders AFTER artifact1
    draw(makeApp({ chat: 'chat-art-next', records: recs, live: null, busy: true }))
    assert.equal(feed.children.length, 4)
    assert.ok(feed.children[0].classList.contains('pe-user-wrap'))
    assert.ok(feed.children[1].classList.contains('say'))
    assert.ok(feed.children[2].classList.contains('artifact'))
    assert.ok(feed.children[3].classList.contains('think'), 'working() must appear after completed turn artifact')

    // Next turn streaming liveRow: liveRow also renders AFTER artifact1
    draw(makeApp({ chat: 'chat-art-next', records: recs, live: { text: 'Next reply...' }, busy: true }))
    assert.equal(feed.children.length, 4)
    assert.ok(feed.children[1].classList.contains('say') && !feed.children[1].classList.contains('live'))
    assert.ok(feed.children[2].classList.contains('artifact'))
    assert.ok(feed.children[3].classList.contains('say') && feed.children[3].classList.contains('live'), 'liveRow must appear after completed turn artifact')
})

test('interrupted preserves trailing artifact, new user flushes prior artifact, and approval button obeys later user', () => {
    const ctx = { name: 'Harness', identity: 'default', chat: 'c1', titles: {}, thinking: true, busy: false }

    // Interrupted turn keeps trailing artifact after cut text and stopped line
    const intRecs = [
        { seq: 1, event: 'user', text: 'Make plan', time: 100 },
        { seq: 2, event: 'artifact', name: 'plan.md', title: 'Plan', request_approval: true, time: 101 },
        { seq: 3, event: 'interrupted', text: 'Partial answer', reason: 'Stopped by user', time: 102 },
    ]
    const hostInt = new MockElement('div')
    hostInt.innerHTML = rows(intRecs, ctx).join('')
    assert.equal(hostInt.children.length, 4)
    assert.ok(hostInt.children[0].classList.contains('pe-user-wrap'))
    assert.ok(hostInt.children[1].classList.contains('cut'))
    assert.ok(hostInt.children[2].classList.contains('line'))
    assert.ok(hostInt.children[3].classList.contains('artifact'))
    assert.ok(hostInt.children[3].querySelector('[data-act="artifact-approve"]'), 'approve button renders when no later user exists')

    // Subsequent user flushes prior un-replied artifact before the new user and removes its approve button
    const flushRecs = [
        { seq: 1, event: 'user', text: 'First turn', time: 200 },
        { seq: 2, event: 'artifact', name: 'plan.md', title: 'Plan 1', request_approval: true, time: 201 },
        { seq: 3, event: 'user', text: 'Actually do something else', time: 202 },
        { seq: 4, event: 'artifact', name: 'plan2.md', title: 'Plan 2', request_approval: true, time: 203 },
        { seq: 5, event: 'reply', text: 'Here is plan 2.', time: 204 },
    ]
    const hostFlush = new MockElement('div')
    hostFlush.innerHTML = rows(flushRecs, ctx).join('')
    assert.equal(hostFlush.children.length, 5)
    assert.ok(hostFlush.children[0].classList.contains('pe-user-wrap'))
    assert.ok(hostFlush.children[1].classList.contains('artifact'))
    assert.equal(hostFlush.children[1].getAttribute('data-artifact'), 'plan.md')
    assert.equal(hostFlush.children[1].querySelector('[data-act="artifact-approve"]'), null, 'prior artifact before later user must not render approve button')
    assert.ok(hostFlush.children[2].classList.contains('pe-user-wrap'))
    assert.ok(hostFlush.children[3].classList.contains('say'))
    assert.ok(hostFlush.children[4].classList.contains('artifact'))
    assert.equal(hostFlush.children[4].getAttribute('data-artifact'), 'plan2.md')
    assert.ok(hostFlush.children[4].querySelector('[data-act="artifact-approve"]'), 'latest artifact with no later user renders approve button')
})

test('mergeChatRecords preserves earliest dialogue and artifacts when long tasks exceed 800 steps', () => {
    let records = mergeChatRecords([], [
        { seq: 1, event: 'user', text: 'First prompt', time: 100 },
        { seq: 2, event: 'checkpoint', target_seq: 1, checkpoint: { sha: 'abc123' }, time: 100.1 },
        { seq: 3, event: 'artifact', name: 'audit.md', title: 'Audit Report', time: 101 },
        { seq: 4, event: 'reply', text: 'Initial reply', time: 102 },
        { seq: 5, event: 'user', text: 'Approve and execute all waves', time: 103 },
        { seq: 6, event: 'action', verb: 'task', goal: 'Wave 1', time: 104 },
    ])
    // Stream 1,100 task_step records in incremental batches (far exceeding legacy KEPT = 800)
    for (let start = 7; start <= 1106; start += 100) {
        const batch = []
        for (let seq = start; seq < start + 100; seq++) {
            batch.push({ seq, event: 'task_step', kind: 'skill', skill: 'read', label: `Read file_${seq}.py`, ok: true, time: 104 + seq * 0.1 })
        }
        records = mergeChatRecords(records, batch)
    }
    assert.equal(records.length, 1106)
    assert.equal(records[0].seq, 1)
    assert.equal(records[0].text, 'First prompt')
    assert.deepEqual(records[0].checkpoint, { sha: 'abc123' })
    const rendered = rows(records, { name: 'Harness', identity: 'default', chat: 'c-long', titles: {}, thinking: true, busy: true }).join('')
    assert.match(rendered, /First prompt/)
    assert.match(rendered, /Audit Report/)
    assert.match(rendered, /Initial reply/)
    assert.match(rendered, /Approve and execute all waves/)
    assert.match(rendered, /Wave 1/)
})

test('thread.draw preserves active text selection inside streaming liveRow until selection clears', () => {
    const recs = [{ seq: 1, event: 'user', text: 'Explain this', time: 1700000000 }]
    draw(makeApp({ chat: 'chat-sel-keep', records: recs, live: { text: 'First streaming chunk' }, busy: true }))
    assert.equal(feed.children.length, 2)
    const liveNode = feed.children[1]
    assert.ok(liveNode.classList.contains('live'))

    const prevGetSelection = globalThis.getSelection
    const fakeAnchor = { _inLive: true }
    liveNode.contains = (n) => n === fakeAnchor
    let collapsed = false
    globalThis.getSelection = () => ({
        isCollapsed: collapsed,
        rangeCount: collapsed ? 0 : 1,
        anchorNode: collapsed ? null : fakeAnchor,
        focusNode: collapsed ? null : fakeAnchor,
    })
    try {
        draw(makeApp({ chat: 'chat-sel-keep', records: recs, live: { text: 'First streaming chunk + more tokens' }, busy: true }))
        assert.equal(feed.children[1], liveNode, 'live DOM node must not be replaced while user selection is inside it')

        collapsed = true
        draw(makeApp({ chat: 'chat-sel-keep', records: recs, live: { text: 'First streaming chunk + more tokens' }, busy: true }))
        assert.notEqual(feed.children[1], liveNode)
        assert.match(feed.children[1].textContent, /more tokens/)
    } finally {
        globalThis.getSelection = prevGetSelection
    }
})


test('synthetic tool activity headers use standard Working/Worked copy in zh and en without duplicate running badge', () => {
    const prevLang = language()
    const runningRecs = [
        { seq: 1, event: 'user', text: 'check repo', time: 100 },
        { seq: 2, event: 'task_step', kind: 'skill', skill: 'read', ok: true, args: { path: 'a.py' }, result: {}, time: 101 },
        { seq: 3, event: 'task_step', kind: 'skill', skill: 'run', ok: true, args: { command: 'git status' }, result: { exit_code: 0 }, time: 102 },
    ]
    const doneRecs = [
        ...runningRecs,
        { seq: 4, event: 'reply', text: 'All good.', reasoning: 'Checked files.', time: 109 },
    ]
    try {
        setLanguage('zh')
        const zhRun = rows(runningRecs, { name: 'Harness', identity: 'default', chat: 'c-zh', titles: {}, thinking: true, busy: true }).join('')
        assert.match(zhRun, /<span class="spin"><\/span><span class="t ts-sum">工作中<\/span><span class="tk">2 步<\/span>/)
        assert.ok(!zhRun.includes('1 读'), 'must not render telegraphic 读 count')
        assert.ok(!zhRun.includes('1 运行'), 'must not render telegraphic 运行 count')
        assert.ok(!zhRun.includes('class="oc pending"'), 'running synthetic header must not duplicate pending badge beside spinner')

        const zhDone = rows(doneRecs, { name: 'Harness', identity: 'default', chat: 'c-zh', titles: {}, thinking: true, busy: false }).join('')
        assert.match(zhDone, /<span class="ts-ok">✓<\/span><span class="t ts-sum">已工作 1 秒<\/span><span class="tk">2 步<\/span>/)
        assert.match(zhDone, /思考过程/)
        assert.ok(!zhDone.includes('想过的'))

        const zhLive = liveRow({ reasoning: 'step 1', text: '' }, { name: 'Harness', thinking: true })
        assert.match(zhLive, /思考中/)
        assert.ok(!zhLive.includes('正在想'))

        setLanguage('en')
        const enRun = rows(runningRecs, { name: 'Harness', identity: 'default', chat: 'c-en', titles: {}, thinking: true, busy: true }).join('')
        assert.match(enRun, /<span class="spin"><\/span><span class="t ts-sum">Working<\/span><span class="tk">2 steps<\/span>/)
        assert.ok(!enRun.includes('1 read'))
        assert.ok(!enRun.includes('1 cmd'))
        assert.ok(!enRun.includes('class="oc pending"'))

        const enDone = rows(doneRecs, { name: 'Harness', identity: 'default', chat: 'c-en', titles: {}, thinking: true, busy: false }).join('')
        assert.match(enDone, /<span class="ts-ok">✓<\/span><span class="t ts-sum">Worked for 1 s<\/span><span class="tk">2 steps<\/span>/)
    } finally {
        setLanguage(prevLang)
    }
})

test('UI JS copy stays free of retired colloquial and telegraphic phrases', () => {
    const jsDir = new URL('./', import.meta.url)
    const walk = (dirUrl) => {
        const out = []
        for (const ent of readdirSync(dirUrl, { withFileTypes: true })) {
            const child = new URL(ent.name + (ent.isDirectory() ? '/' : ''), dirUrl)
            if (ent.isDirectory()) out.push(...walk(child))
            else if (ent.name.endsWith('.js')) out.push(child)
        }
        return out
    }
    const banned = [
        '没有读出来', '读不出来', '没有加载出来', '没有画出来',
        '想过的', '正在想', '不再自己做事', '又自己做事了',
        '它在睡觉', '它现在起不来', '它正在做事', '先问它一个词',
        '没改成', '没存上', '没搜成', '没换成', '没装上', '没更新成',
        '没发出去', '没传上去', '没能停下', '没要到码', '没登录上',
        '重新读一遍', '放一件事到日历上', '反射树', '已完成动作',
    ]
    const hits = []
    for (const fileUrl of walk(jsDir)) {
        const src = readFileSync(fileUrl, 'utf8')
        for (const phrase of banned) {
            if (src.includes(phrase)) hits.push(`${fileUrl.pathname}: ${phrase}`)
        }
    }
    assert.deepEqual(hits, [], `retired UI phrases found:\n${hits.join('\n')}`)
})

test('UI JS user-facing CLI hints use the-harness instead of bare harness', () => {
    const jsDir = new URL('./', import.meta.url)
    const walk = (dirUrl) => {
        const out = []
        for (const ent of readdirSync(dirUrl, { withFileTypes: true })) {
            const child = new URL(ent.name + (ent.isDirectory() ? '/' : ''), dirUrl)
            if (ent.isDirectory()) out.push(...walk(child))
            else if (ent.name.endsWith('.js')) out.push(child)
        }
        return out
    }
    const bareCli = /(?<![a-zA-Z0-9_.-])(?<!the )harness\s+(?:doctor|app|update|install|remove|host|config|status|logs|sessions|setup|model|usage|agent|agents|mcp|channels|skills|calendar|run)\b/
    const hits = []
    for (const fileUrl of walk(jsDir)) {
        const lines = readFileSync(fileUrl, 'utf8').split(/\r?\n/)
        lines.forEach((line, idx) => {
            if (line.trim().startsWith('//')) return
            if (bareCli.test(line)) hits.push(`${fileUrl.pathname}:${idx + 1}: ${line.trim()}`)
        })
    }
    assert.deepEqual(hits, [], `bare harness CLI strings found in UI JS:\n${hits.join('\n')}`)
})

test('draft attachment pending reconciles without duplicate bubble or collapsing live tool logs', () => {
    // 1. Draft-staged image (id: null) reconciles cleanly against server confirmed file by name + size
    const draftPending = [{
        event: 'user',
        optimistic: true,
        clientId: 'p-draft-1',
        afterSeq: 0,
        text: 'check screenshot',
        files: [{ id: null, name: 'image.png', mime: 'image/png', size: 18030, url: '', previewUrl: 'blob:local-img' }],
    }]
    const serverUser = {
        seq: 3,
        event: 'user',
        text: 'check screenshot',
        files: [{ id: 'fcabefde381', name: 'image.png', mime: 'image/png', size: 18030, url: '/api/app/attachments/fcabefde381' }],
        time: 100,
    }
    assert.equal(reconcilePending(draftPending, [serverUser]).length, 0, 'draft attachment pending must clear when server user record arrives')
    // Mismatched size/name must NOT falsely match
    const otherUser = { ...serverUser, files: [{ id: 'f2', name: 'other.png', mime: 'image/png', size: 999 }] }
    assert.equal(reconcilePending(draftPending, [otherUser]).length, 1)

    // 2. Optimistic image with previewUrl renders as thumbnail (.msg-att-img), not degraded file card
    const optHtml = rows(draftPending, { name: 'Harness', identity: 'default', chat: '__draft__', titles: {}, thinking: true, busy: true }).join('')
    assert.match(optHtml, /class="msg-att-img"/, 'optimistic image with previewUrl must render as thumbnail')
    assert.match(optHtml, /src="blob:local-img"/)

    // 3. Even if an optimistic user record trails running task_steps, live tool logs must stay open/live
    const recsWithOptimistic = [
        serverUser,
        { seq: 7, event: 'task_step', kind: 'skill', skill: 'run', ok: true, args: { command: 'git status' }, result: { exit_code: 0 }, time: 101 },
        ...draftPending,
    ]
    const mixedHtml = rows(recsWithOptimistic, { name: 'Harness', identity: 'default', chat: 'c-live', titles: {}, thinking: true, busy: true }).join('')
    assert.match(mixedHtml, /class="task-live"/, 'optimistic trailing user must never settle running tool group and hide .task-live')
    assert.match(mixedHtml, /<span class="spin"><\/span>/, 'running tool group must retain active spinner')
})

test('activity header shows live action summary + elapsed timer, and steps render ext badges + clean run previews', () => {
    const prevLang = language()
    try {
        setLanguage('zh')
        const recs = [
            { seq: 1, event: 'user', text: 'inspect', time: 100 },
            {
                seq: 2, event: 'task_step', kind: 'skill', skill: 'read', ok: true,
                args: { path: 'packages/app/ui/static/js/chat.js', start_line: 690, end_line: 835 },
                result: { start_line: 690, end_line: 835 }, time: 101,
            },
            {
                seq: 3, event: 'task_step', kind: 'skill', skill: 'run', ok: true,
                args: { command: ['C:\\Users\\chica\\.venv\\Scripts\\python.exe', '-c', '# Inspect live sessions\nprint(1)'] },
                result: { exit_code: 0, output: '1' }, time: 104,
            },
        ]
        const html = rows(recs, {
            name: 'Harness', identity: 'default', chat: 'c-ag', titles: {}, thinking: true, busy: true, now: 151,
            live: { step: { skill: 'run', args: { command: 'git log -n 5 --oneline' }, label: 'Run git log -n 5 --oneline', since: 148 } },
        }).join('')
        // Header shows live action summary + step count + ticking elapsed timer (50s)
        assert.match(html, /运行 git log -n 5 --oneline/, 'running header should surface live action summary')
        assert.match(html, /class="tk ts-elapsed" data-since="101"/, 'running header should include live ticking data-since timer')
        assert.match(html, />50s</, 'elapsed timer should show initial 50s')
        // File read shows JS extension badge + basename while keeping full data-path
        assert.match(html, /<span class="ts-ext is-js">JS<\/span><span class="ts-fname">chat\.js<\/span>/)
        assert.match(html, /data-path="packages\/app\/ui\/static\/js\/chat\.js"/)
        // Verbose python -c wrapper surfaces clean # comment preview while preserving verbatim command inside <pre>
        assert.match(html, /<code class="ts-cmd-prev">python: Inspect live sessions<\/code>/)
        assert.match(html, /C:\\Users\\chica\\\.venv\\Scripts\\python\.exe/)
    } finally {
        setLanguage(prevLang)
    }
})

test('preparing, thinking, and working share one unified ring-spinner design language with localized prep labels', () => {
    const prevLang = language()
    try {
        setLanguage('zh')
        const ctx = { name: 'Harness', identity: 'default', chat: 'c-uni', titles: {}, thinking: true }
        const prepHtml = liveRow({ step: { label: 'Preparing workspace…', since: 100 }, since: 100, text: '' }, ctx, 103.2)
        const thinkHtml = liveRow({ since: 100, text: '' }, ctx, 105.1)
        const workHtml = working()
        for (const snippet of [prepHtml, thinkHtml, workHtml]) {
            assert.match(snippet, /<span class="spin"><\/span>/, 'every live state must use the unified ring spinner')
            assert.doesNotMatch(snippet, /class="dots"/, 'legacy three-square .dots indicator must not be emitted')
        }
        assert.match(prepHtml, /正在准备工作区…/, 'English Preparing workspace… must localize in zh mode')
        assert.match(prepHtml, /3\.2s/)
        assert.match(thinkHtml, /<span class="t ts-sum">思考中<\/span>/)
        assert.match(thinkHtml, /class="tk ts-elapsed" data-since="100" data-min-sec="1">5\.1s<\/span>/)
        assert.match(workHtml, /<span class="t ts-sum">工作中<\/span>/)

        setLanguage('en')
        const prepEn = liveRow({ step: { label: 'Connecting to SSH…', since: 100 }, since: 100, text: '' }, ctx, 102)
        assert.match(prepEn, /Connecting to SSH…/)
        setLanguage('zh')
        const prepSshZh = liveRow({ step: { label: 'Connecting to SSH…', since: 100 }, since: 100, text: '' }, ctx, 102)
        assert.match(prepSshZh, /正在连接 SSH…/)

        const css = readFileSync(new URL('../app.css', import.meta.url), 'utf8')
        assert.doesNotMatch(css, /\.dots\s*\{/, 'legacy .dots CSS rules should be removed')
        assert.match(css, /\.pe\.think\.task-live\s*\{[^}]*border-left:\s*0[^}]*flex-direction:\s*row/,
            'standalone live step row must stay left-aligned in horizontal flex without orphan border-left')
    } finally {
        setLanguage(prevLang)
    }
})

test('Plan B single projection: every active turn state has at most ONE spinner in the entire feed and zero HTML regexes in thread.js', () => {
    const prevLang = language()
    try {
        setLanguage('zh')
        const recs = [
            { seq: 1, event: 'user', text: 'submit PR', time: 100 },
            { seq: 2, event: 'task_step', kind: 'thought', text: 'First check gh auth status before creating gist.', seconds: 2.4, time: 102.4 },
            { seq: 3, event: 'task_step', kind: 'skill', skill: 'run', label: 'Run', args: {}, result: {}, ok: true, seconds: 1.1, time: 103.5 },
            { seq: 4, event: 'task_step', kind: 'thought', text: 'Now write PR body file cleanly.', seconds: 1.8, time: 105.3 },
            { seq: 5, event: 'task_step', kind: 'skill', skill: 'run', label: 'Run', args: { title: 'gh pr create --draft' }, result: { exit_code: 0 }, ok: true, seconds: 3.2, time: 108.5 },
        ]
        const countSpins = () => feed.querySelectorAll('.spin').length
        const actSummary = () => feed.querySelector('details.act').children[0]

        // State 1 (REGRESSION — exact screenshot bug): gap between tool steps (live === null, busy === true).
        // Activity group header owns the ONLY spinner ("工作中"); NO trailing working() row may be appended!
        draw(makeApp({ chat: 'chat-planb-gap', records: recs, live: null, busy: true }))
        assert.equal(countSpins(), 1, 'between-tools gap must render EXACTLY 1 spinner across the entire feed')
        assert.equal(feed.querySelectorAll('.pe.think').length, 0, 'must never append a second trailing working() below an open activity group')
        assert.match(actSummary().textContent, /工作中/)

        // State 2: active tool step running (even if stale reasoning is also present).
        // Header owns the ONLY spinner and surfaces the live command; expanded list uses calm dot; preview omits duplicate command.
        draw(makeApp({
            chat: 'chat-planb-tool',
            records: recs,
            live: {
                step: { skill: 'run', args: { command: 'gh pr checks --watch' }, label: 'Run gh pr checks --watch', since: 110 },
                reasoning: 'stale reasoning from earlier step',
                text: '',
                since: 100,
            },
            busy: true,
        }))
        assert.equal(countSpins(), 1, 'active tool phase must render EXACTLY 1 spinner across the entire feed')
        assert.equal(feed.querySelectorAll('.pe.say.live').length, 0, 'must not render parallel live thinking below active tool')
        assert.equal(feed.querySelectorAll('.pe.think').length, 0, 'must not render trailing working() below active tool')
        assert.match(actSummary().textContent, /运行 gh pr checks --watch/)
        assert.equal(actSummary().querySelectorAll('.spin').length, 1)
        assert.equal(feed.querySelectorAll('.task-live .ts-live-step').length, 0, 'collapsed preview must not duplicate running command already in header')
        assert.equal(feed.querySelectorAll('.ad .ts-live-step .ts-live-dot').length, 1, 'expanded list shows calm dot for active step')

        // Chronological order & zero redundant Run labels
        const rendered = feed.children.map((c) => c.textContent).join('\n')
        const idxT1 = rendered.indexOf('思考 2.4s')
        const idxR1 = rendered.indexOf('运行命令')
        const idxT2 = rendered.indexOf('思考 1.8s')
        const idxR2 = rendered.indexOf('gh pr create --draft')
        assert.ok(idxT1 >= 0 && idxR1 > idxT1 && idxT2 > idxR1 && idxR2 > idxT2,
            `expected chronological order thought1 -> run1 -> thought2 -> run2, got:\n${rendered}`)
        assert.ok(!rendered.includes('运行 Run'), 'must never render redundant 运行 Run')
        assert.ok(!rendered.includes('Run Run'), 'must never render redundant Run Run')
        assert.match(rendered, /2 步/)
        assert.doesNotMatch(rendered, /4 步/)

        // State 3: mid-turn thinking after prior tools (live.reasoning active, no live.step).
        // Header owns the ONLY spinner ("思考中"), ZERO detached liveRow below!
        // Default collapsed mode keeps raw monologue out of .task-live; expanded mode shows calm snippet.
        draw(makeApp({
            chat: 'chat-planb-midthink',
            records: recs,
            live: { reasoning: 'Verifying CI check statuses before reporting.', text: '', since: 112 },
            busy: true,
        }))
        assert.equal(countSpins(), 1, 'mid-turn thinking must render EXACTLY 1 spinner across the entire feed')
        assert.equal(feed.querySelectorAll('.pe.say.live').length, 0, 'mid-turn thinking must stay inside activity group, not spawn a second live row')
        assert.match(actSummary().textContent, /思考中/)
        assert.equal(feed.querySelectorAll('.task-live .ts-thought-live').length, 0, 'collapsed mode must not leak raw monologue into .task-live')

        draw(makeApp({
            chat: 'chat-planb-midthink-expanded',
            records: recs,
            live: { reasoning: 'Verifying CI check statuses before reporting.', text: '', since: 112 },
            busy: true,
            thinking: 'expanded',
        }))
        assert.equal(countSpins(), 1)
        assert.match(feed.querySelector('.task-live .ts-thought-live').textContent, /Verifying CI check statuses/)

        // State 4: streaming final visible reply after tools -> activity group settles (no spinner), reply streams below (0 spinners).
        draw(makeApp({
            chat: 'chat-planb-reply',
            records: recs,
            live: { text: 'PR #241 is ready for review.', reasoning: '', since: 115 },
            busy: true,
        }))
        assert.equal(countSpins(), 0, 'streaming reply phase must settle activity group and have 0 spinners')
        assert.equal(feed.querySelectorAll('.task-live').length, 0, 'settled activity group omits .task-live')
        assert.match(actSummary().textContent, /已工作/)
        assert.equal(feed.querySelectorAll('.pe.say.live').length, 1)

        // State 4b (REGRESSION): mid-turn commentary prose followed by a subsequent active tool call
        // (e.g. "Pushing branch to origin..." then running `git push`).
        // Preceding activity stays settled (0 spinners), commentary prose renders WITHOUT `.live`
        // blinking cursor, and the active tool row below owns the ONLY spinner + live elapsed timer.
        const commentaryLive = {
            text: 'Pushing fix/inbox-error-ack to origin; once it finishes I will open the pull request.',
            reasoning: '',
            step: {
                skill: 'run',
                args: { command: 'git push -u origin fix/inbox-error-ack' },
                label: 'Run git push -u origin fix/inbox-error-ack',
                since: 115,
            },
            since: 100,
        }
        assert.equal(
            deriveFeedModel(recs, { name: 'Harness', thinking: true, busy: true, live: commentaryLive }).phase,
            'commentary_tool',
        )
        draw(makeApp({
            chat: 'chat-planb-commentary-tool',
            records: recs,
            live: commentaryLive,
            busy: true,
        }))
        assert.equal(countSpins(), 1, 'commentary + active tool must render EXACTLY 1 spinner across the entire feed')
        assert.match(actSummary().textContent, /已工作/, 'preceding activity group before commentary stays settled')
        assert.equal(actSummary().querySelectorAll('.spin').length, 0, 'settled activity group has 0 spinners')
        assert.equal(feed.querySelectorAll('.pe.say.live').length, 0, 'commentary prose must not show blinking cursor while tool runs')
        const assistantSays = feed.querySelectorAll('.pe.say').filter((el) => !el.classList.contains('me'))
        assert.equal(assistantSays.length, 1, 'commentary prose remains visible as calm assistant block')
        assert.match(assistantSays[0].textContent, /Pushing fix\/inbox-error-ack to origin/)
        const activeToolRow = feed.querySelector('.pe.think.task-live')
        assert.ok(activeToolRow, 'active tool row must render below commentary prose')
        assert.equal(activeToolRow.querySelectorAll('.spin').length, 1, 'active tool row owns the single spinner')
        assert.match(activeToolRow.textContent, /运行 git push -u origin fix\/inbox-error-ack/)
        assert.equal(activeToolRow.querySelector('[data-since]')?.getAttribute('data-since'), '115')

        // Once that tool finishes and model resumes streaming text, transition cleanly back to replying (0 spinners, blinking cursor)
        draw(makeApp({
            chat: 'chat-planb-commentary-tool',
            records: recs,
            live: { text: 'Pushing fix/inbox-error-ack to origin...\n\nOpened PR #245.', reasoning: '', since: 100 },
            busy: true,
        }))
        assert.equal(countSpins(), 0)
        assert.equal(feed.querySelectorAll('.pe.think.task-live').length, 0)
        assert.equal(feed.querySelectorAll('.pe.say.live').length, 1)

        // State 5: waiting approval -> 0 spinners, no trailing working()
        const waitRecs = [
            ...recs,
            { seq: 6, event: 'approval', code: 'A1', verb: 'run', what: 'git push', state: 'waiting', time: 112 },
        ]
        draw(makeApp({ chat: 'chat-planb-approve', records: waitRecs, live: null, busy: true }))
        assert.equal(countSpins(), 0, 'waiting approval must have 0 spinners')
        assert.equal(feed.querySelectorAll('.pe.think').length, 0)

        // State 6: brand-new turn before any tool step (standalone preparing / thinking / working) -> EXACTLY 1 spinner each
        const freshRecs = [{ seq: 1, event: 'user', text: 'hello', time: 200 }]
        draw(makeApp({ chat: 'chat-planb-fresh-prep', records: freshRecs, live: { step: { label: 'Preparing workspace…', since: 200 }, text: '' }, busy: true }))
        assert.equal(countSpins(), 1)
        draw(makeApp({ chat: 'chat-planb-fresh-think', records: freshRecs, live: { reasoning: 'Thinking...', text: '', since: 200 }, busy: true }))
        assert.equal(countSpins(), 1)
        draw(makeApp({ chat: 'chat-planb-fresh-work', records: freshRecs, live: null, busy: true }))
        assert.equal(countSpins(), 1)

        // State 7: idle turn -> 0 spinners
        draw(makeApp({ chat: 'chat-planb-idle', records: recs, live: null, busy: false }))
        assert.equal(countSpins(), 0)

        // Pure projection phase checks
        assert.equal(deriveFeedModel(recs, { name: 'Harness', thinking: true, busy: true, live: null }).phase, 'activity_group')
        assert.equal(deriveFeedModel(recs, { name: 'Harness', thinking: true, busy: true, live: { text: 'hi' } }).phase, 'replying')
        assert.equal(deriveFeedModel(waitRecs, { name: 'Harness', thinking: true, busy: true, live: null }).phase, 'waiting_approval')
        assert.equal(deriveFeedModel(freshRecs, { name: 'Harness', thinking: true, busy: true, live: null }).phase, 'standalone_working')

        // Standalone liveRow with both step and reasoning enforces single active phase too
        const standHtml = liveRow(
            { step: { skill: 'run', args: {}, label: 'Run', since: 110 }, reasoning: 'stale', text: '', since: 100 },
            { name: 'Harness', thinking: true },
            114,
        )
        assert.match(standHtml, /运行命令/)
        assert.doesNotMatch(standHtml, /思考中/)
        assert.equal((standHtml.match(/class="spin"/g) || []).length, 1)

        // Hiding thinking in settings hides chronological thought segments too
        const hiddenHtml = rows(recs, { name: 'Harness', identity: 'default', chat: 'c-hide', titles: {}, thinking: false, busy: false }).join('')
        assert.doesNotMatch(hiddenHtml, /思考 2\.4s/)
        assert.match(hiddenHtml, /gh pr create --draft/)

        // Trajectory timeline folds chronological thought segments onto the model lane
        const folded = timeline.fold(recs, 120)
        const thoughtSpans = folded.spans.filter((s) => s.kind === 'thought')
        assert.equal(thoughtSpans.length, 2)
        assert.equal(thoughtSpans[0].laneKey, 'model')
        assert.match(thoughtSpans[0].subtitle, /First check gh auth status/)

        // Architectural contract: thread.js delegates directly to renderFeed() with ZERO HTML regex guessing
        const threadSrc = readFileSync(new URL('./thread.js', import.meta.url), 'utf8')
        assert.doesNotMatch(threadSrc, /class="oc pending"/, 'thread.js must not inspect HTML strings with regexes')
        assert.doesNotMatch(threadSrc, /ts-live-step/, 'thread.js must not detect live steps via HTML regex')
    } finally {
        setLanguage(prevLang)
    }
})

test('inline HTML widget renders flush with expand button and preserves live iframe across draw() ticks', () => {
    const htmlCard = renderFeed([
        { seq: 1, event: 'user', text: 'show logo variants', time: 100 },
        { seq: 2, event: 'reply', text: 'Here are M1 and M2:', time: 101 },
        { seq: 3, event: 'artifact', name: 'logo.html', title: 'Logo Variants', mime: 'text/html', display: 'inline', rev: 'abc123', request_approval: true, time: 102 },
    ], { name: 'Harness', identity: 'default', chat: 'c-wg', titles: {}, thinking: true, busy: false })
    const joined = htmlCard.join('')
    assert.match(joined, /class="pe widget"/)
    assert.match(joined, /data-widget-key="logo\.html:abc123"/)
    assert.match(joined, /data-act="artifact-open" data-arg="logo\.html"/)
    assert.match(joined, /data-act="artifact-approve" data-arg="logo\.html"/)

    // Card-mode HTML artifact renders clickable card instead of inline widget
    const cardOnly = renderFeed([
        { seq: 1, event: 'artifact', name: 'dashboard.html', title: 'Full Dashboard', mime: 'text/html', display: 'card', rev: 'def456', time: 103 },
    ], { name: 'Harness', identity: 'default', chat: 'c-wg-card', titles: {}, thinking: true, busy: false }).join('')
    assert.match(cardOnly, /class="pe card artifact"/)
    assert.doesNotMatch(cardOnly, /class="pe widget"/)

    // Zero-flicker reconciliation (real browser canPatch path): when awaiting approval flips
    // while widget key stays identical, the mounted iframe DOM node MUST remain the exact same instance.
    const prevCreate = globalThis.document.createElement
    const prevReplace = feed.replaceChild
    globalThis.document.createElement = (tag) => {
        if (tag === 'template') {
            const box = new MockElement('div')
            return {
                set innerHTML(h) { box.innerHTML = h },
                get content() { return { firstElementChild: box.children[0] || null } },
            }
        }
        return new MockElement(tag)
    }
    feed.replaceChild = (nextNode, oldNode) => {
        const idx = feed.children.indexOf(oldNode)
        if (idx >= 0) {
            oldNode.parentElement = null
            nextNode.parentElement = feed
            feed.children[idx] = nextNode
        }
        return oldNode
    }
    try {
        const recs = [
            { seq: 1, event: 'user', text: 'show logo', time: 100 },
            { seq: 2, event: 'reply', text: 'Pick one:', time: 101 },
            { seq: 3, event: 'artifact', name: 'logo.html', title: 'Logo', mime: 'text/html', display: 'inline', rev: 'rev1', request_approval: true, time: 102 },
        ]
        draw(makeApp({ chat: 'c-wg-live', records: recs, busy: false }))
        const wgEl = feed.querySelector('.pe.widget')
        assert.ok(wgEl)
        const body = wgEl.querySelector('.wg-body')
        const fakeIframe = new MockElement('iframe')
        fakeIframe.setAttribute('class', 'wg-frame')
        body.innerHTML = ''
        body.appendChild(fakeIframe)
        wgEl._widgetKey = 'logo.html:rev1'

        // Follow-up user message clears awaiting approval button without replacing the live iframe
        const nextRecs = [...recs, { seq: 4, event: 'user', text: 'looks good', time: 105 }]
        draw(makeApp({ chat: 'c-wg-live', records: nextRecs, busy: true }))
        assert.equal(feed.querySelector('iframe.wg-frame'), fakeIframe, 'mounted widget iframe must survive approval/streaming reconcile untouched')
        assert.equal(feed.querySelector('.wg-approve'), null, 'trailing approve bar clears once user replies')

        // Updating the artifact to a new rev replaces the widget cleanly
        const updatedRecs = [
            ...nextRecs,
            { seq: 5, event: 'reply', text: 'Updated:', time: 106 },
            { seq: 6, event: 'artifact', name: 'logo.html', title: 'Logo v2', mime: 'text/html', display: 'inline', rev: 'rev2', time: 107 },
        ]
        draw(makeApp({ chat: 'c-wg-live', records: updatedRecs, busy: false }))
        assert.ok(feed.querySelector('[data-widget-key="logo.html:rev2"]'))
    } finally {
        globalThis.document.createElement = prevCreate
        feed.replaceChild = prevReplace
    }
})

test('thread.draw timer interval unrefs so Node exits cleanly while a live [data-since] span is mounted', () => {
    const threadUrl = new URL('./thread.js', import.meta.url).href
    const script = `
const feed = {
    dataset: {}, children: [], _rows: [], scrollTop: 0, scrollHeight: 0, clientHeight: 0,
    set innerHTML(_) { this.children = []; this._html = '' },
    insertAdjacentHTML(_, html) { this._html = (this._html || '') + html },
    querySelectorAll(sel) {
        if (sel === '[data-since]' && /data-since=/.test(this._html || '')) {
            return [{ getAttribute: (k) => (k === 'data-since' ? '100' : '1'), textContent: '' }]
        }
        return []
    },
    querySelector() { return null },
}
globalThis.location = { search: '' }
globalThis.document = {
    documentElement: { lang: 'en' },
    querySelector: (sel) => (sel === '.pg-feed' ? feed : null),
    querySelectorAll: () => [],
}
const { draw } = await import(${JSON.stringify(threadUrl)})
draw({
    identity: { id: 'default', name: 'Harness' },
    chat: 'c1',
    records: [{ seq: 1, event: 'user', text: 'hi', time: 100 }],
    loaded: { c1: true },
    problems: {},
    live: { c1: { step: { label: 'Running', since: 100 }, text: '' } },
    busy: () => true,
    titles: () => ({}),
    row: () => ({}),
    showTimeline: false,
})
`
    const result = spawnSync(process.execPath, ['--input-type=module', '-e', script], {
        cwd: fileURLToPath(new URL('.', import.meta.url)),
        encoding: 'utf8',
        timeout: 4000,
    })
    assert.equal(result.error, undefined, `Node child hung with active timer interval: ${result.error?.message || ''}`)
    assert.equal(result.status, 0, `unexpected exit status ${result.status}: ${result.stderr}`)
})

test('general.thinking modes (collapsed, expanded, hidden) govern streaming, auto-collapse, and duration labels', () => {
    const prevLang = language()
    try {
        setLanguage('en')
        const userRec = [{ seq: 1, event: 'user', text: 'explain this', time: 100 }]

        // 1. Collapsed (default): streaming thinking is CLOSED by default with spinner + elapsed timer
        draw(makeApp({
            chat: 'chat-think-collapsed',
            records: userRec,
            live: { reasoning: 'Step 1: inspect architecture.', text: '', since: 100, thinking_since: 102 },
            busy: true,
            thinking: 'collapsed',
        }))
        let det = feed.querySelector('details.thinking')
        assert.ok(det, 'collapsed mode renders clickable thinking details')
        assert.equal(det.open, false, 'collapsed mode must NOT auto-open raw thinking during streaming')
        assert.match(det.children[0].textContent, /Thinking/)
        assert.equal(det.querySelector('[data-since]')?.getAttribute('data-since'), '102')

        // User explicitly opens thinking while streaming -> preserved across subsequent reasoning & answer ticks
        det.open = true
        draw(makeApp({
            chat: 'chat-think-collapsed',
            records: userRec,
            live: { reasoning: 'Step 1: inspect architecture.\nStep 2: summarize.', text: '', since: 100, thinking_since: 102 },
            busy: true,
            thinking: 'collapsed',
        }))
        assert.equal(feed.querySelector('details.thinking').open, true, 'manual open must survive streaming updates')

        draw(makeApp({
            chat: 'chat-think-collapsed',
            records: userRec,
            live: { reasoning: 'Step 1: inspect architecture.\nStep 2: summarize.', text: 'Here is the answer.', since: 100, thinking_since: 102, thinking_seconds: 4.2 },
            busy: true,
            thinking: 'collapsed',
        }))
        det = feed.querySelector('details.thinking')
        assert.equal(det.open, true, 'manual open stays open while user is reading')
        assert.match(det.children[0].textContent, /Thought for 4\.2s/)

        // 2. Expanded: streaming thinking starts OPEN, then auto-collapses once answer text begins streaming
        draw(makeApp({
            chat: 'chat-think-expanded',
            records: userRec,
            live: { reasoning: 'Debugging internal steps...', text: '', since: 200, thinking_since: 200 },
            busy: true,
            thinking: 'expanded',
        }))
        det = feed.querySelector('details.thinking')
        assert.ok(det)
        assert.equal(det.open, true, 'expanded mode opens thinking during reasoning phase')

        draw(makeApp({
            chat: 'chat-think-expanded',
            records: userRec,
            live: { reasoning: 'Debugging internal steps...', text: 'Final answer starts...', since: 200, thinking_since: 200, thinking_seconds: 3.5 },
            busy: true,
            thinking: 'expanded',
        }))
        det = feed.querySelector('details.thinking')
        assert.ok(det)
        assert.equal(det.open, false, 'expanded mode must auto-collapse thinking once answer text starts streaming')
        assert.match(det.children[0].textContent, /Thought for 3\.5s/)

        // 3. Hidden: streaming thinking falls back to plain .pe.think status row; completed reply omits thinking block
        draw(makeApp({
            chat: 'chat-think-hidden',
            records: userRec,
            live: { reasoning: 'Secret monologue', text: '', since: 300, thinking_since: 300 },
            busy: true,
            thinking: 'hidden',
        }))
        assert.equal(feed.querySelectorAll('details.thinking').length, 0, 'hidden mode omits details.thinking while thinking')
        assert.equal(feed.querySelectorAll('.pe.think').length, 1, 'hidden mode still shows calm single-line Thinking status')

        const doneRecs = [
            ...userRec,
            { seq: 2, event: 'reply', text: 'Done!', reasoning: 'Internal trace', thinking_seconds: 6.0, time: 110 },
            { seq: 3, event: 'reply', text: 'Legacy!', reasoning: 'Old trace without seconds', time: 120 },
        ]
        draw(makeApp({ chat: 'chat-think-hidden', records: doneRecs, live: null, busy: false, thinking: 'hidden' }))
        assert.equal(feed.querySelectorAll('details.thinking').length, 0, 'hidden mode omits thinking on completed replies')

        // 4. Completed replies in collapsed mode show localized duration label (and clean fallback without seconds)
        draw(makeApp({ chat: 'chat-think-done-en', records: doneRecs, live: null, busy: false, thinking: 'collapsed' }))
        const doneDetailsEn = feed.querySelectorAll('details.thinking')
        assert.equal(doneDetailsEn.length, 2)
        assert.equal(doneDetailsEn[0].open, false)
        assert.match(doneDetailsEn[0].children[0].textContent, /Thought for 6\.0s/)
        assert.match(doneDetailsEn[1].children[0].textContent, /^Thinking$/)

        setLanguage('zh')
        draw(makeApp({ chat: 'chat-think-done-zh', records: doneRecs, live: null, busy: false, thinking: 'collapsed' }))
        const doneDetailsZh = feed.querySelectorAll('details.thinking')
        assert.match(doneDetailsZh[0].children[0].textContent, /已思考 6\.0s/)
        assert.match(doneDetailsZh[1].children[0].textContent, /^思考过程$/)
    } finally {
        setLanguage(prevLang)
    }
})

test('chronological commentary settles above tools so post-tool thinking keeps activity group live with spinner', () => {
    const prevLang = language()
    setLanguage('zh')
    try {
        const countSpins = () => feed.querySelectorAll('.spin').length
        const recsDuringTools = [
            { seq: 1, event: 'user', text: '推进这个项目', time: 100 },
            { seq: 2, event: 'commentary', text: '可以。我先把 notes/16 读完，然后直接开工。', time: 101 },
            { seq: 3, event: 'task_step', kind: 'skill', skill: 'read', label: 'Read paper_fixed.txt', ok: true, time: 105 },
        ]

        // 1. After tool completes and model enters long thinking (live.text cleared, live.step null, live.reasoning active):
        //    Commentary stays settled ABOVE the open activity group; activity group shows spinner + 思考中 (NOT settled ✓ 已工作).
        assert.equal(
            deriveFeedModel(recsDuringTools, {
                name: 'fable',
                thinking: 'collapsed',
                busy: true,
                live: { text: '', reasoning: 'Analyzing Appendix A...', since: 106 },
            }).phase,
            'activity_group',
        )
        draw(makeApp({
            chat: 'chat-chrono-commentary',
            records: recsDuringTools,
            live: { text: '', reasoning: 'Analyzing Appendix A...', since: 106 },
            busy: true,
            now: 120,
        }))
        assert.equal(countSpins(), 1, 'must render exactly 1 spinner during post-tool thinking')
        assert.equal(feed.querySelectorAll('.pe.say.live').length, 0, 'commentary must not show blinking streaming cursor')
        const commentaryEl = feed.querySelector('.pe.say.commentary')
        assert.ok(commentaryEl, 'commentary renders as settled assistant block')
        const actSummary = () => feed.querySelector('details.act').children[0]
        assert.ok(actSummary(), 'activity group renders below commentary')
        assert.match(actSummary().textContent, /思考中/)
        assert.doesNotMatch(actSummary().textContent, /已工作/)
        const textOrder = feed.children.map((c) => c.textContent).join('\n')
        assert.ok(
            textOrder.indexOf('可以。我先把 notes/16 读完') < textOrder.indexOf('思考中'),
            `commentary must appear above live activity group, got:\n${textOrder}`,
        )

        // 2. While waiting for first token after tool completes (live is null, busy is true):
        //    Activity group stays live with spinner + 工作中 (never prematurely ✓ 已工作).
        draw(makeApp({
            chat: 'chat-chrono-commentary',
            records: recsDuringTools,
            live: null,
            busy: true,
            now: 125,
        }))
        assert.equal(countSpins(), 1)
        assert.match(actSummary().textContent, /工作中/)
        assert.doesNotMatch(actSummary().textContent, /已工作/)

        // 3. Once final reply arrives, activity group settles to ✓ 已工作 between commentary and reply.
        const recsDone = [
            ...recsDuringTools,
            { seq: 4, event: 'reply', text: '读完了，下面是下一步方案。', time: 130 },
        ]
        draw(makeApp({
            chat: 'chat-chrono-commentary',
            records: recsDone,
            live: null,
            busy: false,
            now: 131,
        }))
        assert.equal(countSpins(), 0)
        assert.match(actSummary().textContent, /已工作/)
        const finalOrder = feed.children.map((c) => c.textContent).join('\n')
        const idxC = finalOrder.indexOf('可以。我先把 notes/16 读完')
        const idxA = finalOrder.indexOf('已工作')
        const idxR = finalOrder.indexOf('读完了，下面是下一步方案。')
        assert.ok(idxC >= 0 && idxA > idxC && idxR > idxA, `expected commentary -> settled tools -> reply, got:\n${finalOrder}`)
    } finally {
        setLanguage(prevLang)
    }
})

test('consecutive silent background wakes with tool steps collapse into one expandable quiet-run row and never flip unseen pill', () => {
    const prevLang = language()
    setLanguage('zh')
    try {
        const recs = [
            { seq: 1, event: 'user', text: '帮我看着这个仓库', time: 100 },
            { seq: 2, event: 'reply', text: '好的，有变化我再告诉你。', time: 105 },
        ]
        let seq = 3
        let t = 200
        for (let i = 0; i < 6; i++) {
            recs.push({ seq: seq++, event: 'woken', why: ['active_idle'], time: t })
            recs.push({ seq: seq++, event: 'task_step', kind: 'skill', skill: 'run', ok: true, args: { command: 'git status' }, result: { exit_code: 0 }, time: t + 1 })
            if (i % 2 === 0) {
                recs.push({ seq: seq++, event: 'task_step', kind: 'skill', skill: 'read', ok: true, args: { path: 'README.md' }, result: {}, time: t + 3 })
            }
            recs.push({ seq: seq++, event: 'done', note: 'nothing changed', time: t + 4 })
            t += 300
        }
        const rendered = rows(recs, { name: 'WhaleBot', identity: 'default', chat: 'c-bg-fold', titles: {}, thinking: 'collapsed', busy: false, backgroundActivity: 'collapsed' })
        assert.equal(rendered.length, 3, `expected user + reply + 1 folded quiet-run row, got ${rendered.length}`)
        assert.match(rendered[2], /class="pe quiet-run"/)
        assert.match(rendered[2], /data-dk="bg:3"/)
        assert.match(rendered[2], /后台观察/)
        assert.match(rendered[2], /6 次唤醒/)
        assert.match(rendered[2], /9 步/)
        assert.match(rendered[2], /class="qr-list"/)
        assert.match(rendered[2], /git status/)

        // Currently running 7th background wake stays live and unfolded while prior 6 remain folded into 1 row.
        const withLiveWake = [
            ...recs,
            { seq: seq++, event: 'woken', why: ['active_idle'], time: t },
            { seq: seq++, event: 'task_step', kind: 'skill', skill: 'run', ok: true, args: { command: 'git diff' }, result: {}, time: t + 1 },
        ]
        const liveModel = deriveFeedModel(withLiveWake, { name: 'WhaleBot', identity: 'default', chat: 'c-bg-fold', titles: {}, thinking: 'collapsed', busy: true, backgroundActivity: 'collapsed' })
        assert.equal(liveModel.phase, 'activity_group')
        assert.equal(liveModel.recordHtml.length, 4)

        // A background wake that produces a reply keeps its work card visible right above the reply (not swallowed).
        const withReplyWake = [
            ...recs,
            { seq: seq++, event: 'woken', why: ['folder.changed'], time: t },
            { seq: seq++, event: 'task_step', kind: 'skill', skill: 'run', ok: true, args: { command: 'pytest' }, result: { exit_code: 0 }, time: t + 1 },
            { seq: seq++, event: 'reply', text: '测试全部通过。', time: t + 5 },
        ]
        const replyRows = rows(withReplyWake, { name: 'WhaleBot', identity: 'default', chat: 'c-bg-fold', titles: {}, thinking: 'collapsed', busy: false, backgroundActivity: 'collapsed' })
        assert.equal(replyRows.length, 5, 'expected user + reply + 1 quiet-run (6 prior wakes + 7th woken) + visible activity card + reply')
        assert.match(replyRows[3], /pytest/)
        assert.match(replyRows[4], /测试全部通过/)

        // isMessageRecord distinguishes real messages/alerts from silent background wakes & sensor events.
        assert.equal(isMessageRecord({ seq: 1, event: 'woken', why: ['active_idle'] }), false)
        assert.equal(isMessageRecord({ seq: 2, event: 'task_step', kind: 'skill', skill: 'read' }), false)
        assert.equal(isMessageRecord({ seq: 3, event: 'done', note: 'quiet' }), false)
        assert.equal(isMessageRecord({ seq: 4, event: 'event', kind: 'desktop.active', data: { window: 'Code' } }), false)
        assert.equal(isMessageRecord({ seq: 5, event: 'reaction', node: 'unhandled_world' }), false)
        assert.equal(isMessageRecord({ seq: 6, event: 'error', quiet: true, error: 'bg retry' }), false)
        assert.equal(isMessageRecord({ seq: 7, event: 'reply', text: '发现一个问题' }), true)
        assert.equal(isMessageRecord({ seq: 8, event: 'user', text: 'hello' }), true)
        assert.equal(isMessageRecord({ seq: 9, event: 'approval', code: 'A1' }), true)
        assert.equal(isMessageRecord({ seq: 10, event: 'event', kind: 'qq.message', data: { from: 'Alice', text: 'hi' } }), true)

        // Scrolled away from bottom (simulated via saved scroll offset): silent background wake must NOT
        // flip .pg-latest to .new ("有新消息"), whereas a real reply MUST flip it to .new.
        const latestBtn = new MockElement('button')
        latestBtn.setAttribute('class', 'pg-latest')
        const latestSpan = new MockElement('span')
        latestBtn.appendChild(latestSpan)
        const prevQS = globalThis.document.querySelector
        const prevLS = globalThis.localStorage
        const store = new Map()
        globalThis.localStorage = {
            getItem: (k) => (store.has(k) ? store.get(k) : null),
            setItem: (k, v) => { store.set(k, String(v)) },
            removeItem: (k) => { store.delete(k) },
        }
        globalThis.document.querySelector = (sel) => (sel === '.pg-latest' ? latestBtn : prevQS(sel))
        try {
            const baseRecs = [
                { seq: 1, event: 'user', text: 'hello', time: 100 },
                { seq: 2, event: 'reply', text: 'hi', time: 105 },
            ]
            localStorage.setItem('harness.app.scroll', JSON.stringify({ 'default/chat-unseen-bg': 400 }))
            feed.scrollHeight = 1200
            feed.clientHeight = 400
            draw(makeApp({ chat: 'chat-unseen-bg', records: baseRecs, busy: false }))
            assert.equal(latestBtn.classList.contains('new'), false)

            const afterQuietWake = [
                ...baseRecs,
                { seq: 3, event: 'woken', why: ['active_idle'], time: 200 },
                { seq: 4, event: 'task_step', kind: 'skill', skill: 'read', ok: true, args: { path: 'a.py' }, result: {}, time: 201 },
                { seq: 5, event: 'done', note: 'quiet', time: 202 },
            ]
            draw(makeApp({ chat: 'chat-unseen-bg', records: afterQuietWake, busy: false }))
            assert.equal(latestBtn.classList.contains('new'), false, 'silent background wake must not flip .pg-latest to unseen "有新消息"')

            const afterRealReply = [
                ...afterQuietWake,
                { seq: 6, event: 'reply', text: '发现一个需要你确认的问题。', time: 300 },
            ]
            draw(makeApp({ chat: 'chat-unseen-bg', records: afterRealReply, busy: false }))
            assert.equal(latestBtn.classList.contains('new'), true, 'real assistant reply must flip .pg-latest.new')
            assert.equal(latestSpan.textContent, '有新消息')
        } finally {
            globalThis.document.querySelector = prevQS
            if (prevLS === undefined) delete globalThis.localStorage
            else globalThis.localStorage = prevLS
        }
    } finally {
        setLanguage(prevLang)
    }
})

test('internal self-evolution records (learned + tree_evolve) fold cleanly without raw JSON banners', () => {
    const prevLang = language()
    setLanguage('zh')
    try {
        const evoRecs = [
            { seq: 1, event: 'event', kind: 'place.connected', place: 'harness-policy', time: 100 },
            { seq: 2, event: 'woken', why: ['connected place harness-policy'], time: 101 },
            { seq: 3, event: 'learned', kind: 'reaction', name: 'ignore_harness_policy_reconnect', evidence: 'proposed', time: 110 },
            { seq: 4, event: 'action', verb: 'tree_evolve', args: { op: 'add', name: 'ignore_harness_policy_reconnect', parent: 'paced_own', do: { nothing: true } }, time: 111 },
            { seq: 5, event: 'outcome', verb: 'tree_evolve', end: 'done', time: 112 },
            { seq: 6, event: 'reply', text: '已经连上仓库并看完当前状态。', time: 115 },
        ]
        const evoRows = rows(evoRecs, { name: 'Neon', identity: 'default', chat: 'place-hp', titles: {}, thinking: 'collapsed', busy: false, backgroundActivity: 'collapsed' })
        assert.equal(evoRows.length, 2, `expected 1 folded quiet-run + 1 reply, got ${evoRows.length}`)
        assert.match(evoRows[0], /class="pe quiet-run"/)
        assert.match(evoRows[0], /更新行为树 · add ignore_harness_policy_reconnect/)
        assert.doesNotMatch(evoRows[0], /tree_evolve\(\{"op"/)
        assert.match(evoRows[1], /已经连上仓库并看完当前状态/)

        // Even inside a user turn, standalone learned + tree_evolve folds cleanly into a collapsed disclosure.
        const userTurnEvo = [
            { seq: 1, event: 'user', text: '以后重连别打扰我', time: 100 },
            { seq: 2, event: 'learned', kind: 'reaction', name: 'ignore_reconnect', evidence: 'proposed', time: 102 },
            { seq: 3, event: 'action', verb: 'tree_evolve', args: { op: 'add', name: 'ignore_reconnect' }, time: 103 },
            { seq: 4, event: 'outcome', verb: 'tree_evolve', end: 'done', time: 104 },
            { seq: 5, event: 'reply', text: '好的，记下了。', time: 105 },
        ]
        const userRows = rows(userTurnEvo, { name: 'Neon', identity: 'default', chat: 'place-hp', titles: {}, thinking: 'collapsed', busy: false, backgroundActivity: 'collapsed' })
        assert.equal(userRows.length, 3, `expected user + 1 folded quiet-run + reply, got ${userRows.length}`)
        assert.match(userRows[1], /class="pe quiet-run"/)
        assert.match(userRows[1], /后台记录/)
    } finally {
        setLanguage(prevLang)
    }
})

test('interleaved task_step and action records unify chronologically inside one Working container without piling actions below', () => {
    const prevLang = language()
    setLanguage('en')
    try {
        const recs = [
            { seq: 1, event: 'user', text: 'Add arena page', time: 100 },
            { seq: 2, event: 'task_step', kind: 'thought', text: 'Inspect project structure first.', seconds: 1.5, time: 101 },
            {
                seq: 3, event: 'action', verb: 'python',
                goal: 'root = r"C:\\Users\\chica\\Documents\\ai-compass"',
                args: { code: 'import os\nroot = r"C:\\Users\\chica\\Documents\\ai-compass"\nfor base, dirs, files in os.walk(root):\n    print(base)\n' },
                time: 102,
            },
            { seq: 4, event: 'outcome', verb: 'python', end: 'done', result: 'ok', time: 103 },
            { seq: 5, event: 'task_step', kind: 'thought', text: 'Now start preview server.', seconds: 0.8, time: 104 },
            { seq: 6, event: 'task_step', kind: 'skill', skill: 'start', ok: false, label: 'Run npx astro preview --port 4399', seconds: 0.4, time: 105 },
            {
                seq: 7, event: 'action', verb: 'python',
                goal: 'root = r"C:\\Users\\chica\\Documents\\ai-compass"',
                args: { code: 'import subprocess\nroot = r"C:\\Users\\chica\\Documents\\ai-compass"\nsubprocess.run(["npm", "run", "build"], cwd=root)\n' },
                time: 106,
            },
            { seq: 8, event: 'outcome', verb: 'python', end: 'done', result: 'built', time: 108 },
            { seq: 9, event: 'action', verb: 'open', args: { url: 'http://localhost:4399/arena/' }, time: 109 },
        ]
        const ctx = { name: 'DeepSeek', identity: 'deepseek', chat: 'c-ds', titles: {}, thinking: 'collapsed', busy: true, now: 112 }
        const model = deriveFeedModel(recs, ctx)
        assert.equal(model.phase, 'activity_group')

        const host = new MockElement('div')
        host.innerHTML = model.html.join('')

        // Exactly ONE top-level activity disclosure (Working container), ZERO sibling action rows piling underneath.
        const acts = host.querySelectorAll('.pe.acts details.act')
        assert.equal(acts.length, 1, `expected 1 unified details.act, got ${acts.length}`)
        assert.equal(host.querySelectorAll('.spin').length, 1, 'at most one spinner in feed')

        // Summary counts ALL tool/action steps (2 python + 1 skill + 1 open = 4 steps).
        const summaryText = acts[0].querySelector('summary').textContent
        assert.match(summaryText, /4 steps/, `expected 4 steps in header, got: ${summaryText}`)
        // In-flight action (open) surfaces cleanly in the single spinning header.
        assert.match(summaryText, /open\(.*localhost:4399/, `expected in-flight action in header, got: ${summaryText}`)

        // Steps inside .ts-list stay in strict chronological order: thought(2) -> python(3) -> thought(5) -> skill(6) -> python(7) -> open(9).
        const stepEls = acts[0].querySelectorAll('.ts-list [data-step-key]')
        const keys = stepEls.map((el) => el.getAttribute('data-step-key'))
        assert.deepEqual(keys, ['s:2', 's:3', 's:5', 's:6', 's:7', 's:9'])

        // Also verify when an action precedes the first task_step, it folds into the same unified container.
        const actionFirst = [
            { seq: 1, event: 'user', text: 'Check repo', time: 200 },
            { seq: 2, event: 'action', verb: 'read_file', args: { path: 'README.md' }, time: 201 },
            { seq: 3, event: 'outcome', verb: 'read_file', end: 'done', time: 202 },
            { seq: 4, event: 'task_step', kind: 'thought', text: 'Looks good.', seconds: 0.5, time: 203 },
            { seq: 5, event: 'reply', text: 'Done.', time: 205 },
        ]
        const settledHost = new MockElement('div')
        settledHost.innerHTML = rows(actionFirst, { ...ctx, busy: false }).join('')
        const settledActs = settledHost.querySelectorAll('.pe.acts details.act')
        assert.equal(settledActs.length, 1, 'leading action + following task_step merge into one settled Worked block')
        assert.match(settledActs[0].querySelector('summary').textContent, /Worked for/)
        assert.deepEqual(
            settledActs[0].querySelectorAll('.ts-list [data-step-key]').map((el) => el.getAttribute('data-step-key')),
            ['s:2', 's:4'],
        )
    } finally {
        setLanguage(prevLang)
    }
})

test('python action preview skips boilerplate imports and path assignments to surface real intent', () => {
    const prevLang = language()
    setLanguage('en')
    try {
        const buildLabel = call({
            verb: 'python',
            goal: 'root = r"C:\\Users\\chica\\Documents\\ai-compass"',
            args: { code: 'import subprocess, os\nroot = r"C:\\Users\\chica\\Documents\\ai-compass"\nr = subprocess.run(["npm", "run", "build"], cwd=root)\n' },
        })
        assert.match(buildLabel, /npm run build/, `expected npm run build, got: ${buildLabel}`)
        assert.doesNotMatch(buildLabel, /root = r/, 'must not display boilerplate path assignment')

        const commentLabel = call({
            verb: 'python',
            goal: 'root = r"C:\\Users\\chica\\Documents\\ai-compass"',
            args: { code: 'import os, re\nroot = r"C:\\Users\\chica\\Documents\\ai-compass"\n# Update i18n keys for arena\np = "src/lib/i18n.js"\n' },
        })
        assert.match(commentLabel, /Update i18n keys for arena/, `expected comment intent, got: ${commentLabel}`)

        const walkLabel = call({
            verb: 'python',
            goal: 'root = r"C:\\Users\\chica\\Documents\\ai-compass"',
            args: { code: 'import os\nroot = r"C:\\Users\\chica\\Documents\\ai-compass"\nfor base, dirs, files in os.walk(root):\n    print(base)\n' },
        })
        assert.match(walkLabel, /os\.walk\(root\)/, `expected substantive statement, got: ${walkLabel}`)
        assert.doesNotMatch(walkLabel, /root = r/)
    } finally {
        setLanguage(prevLang)
    }
})

test('handoff receipt replaces the queued output in place and does not add a bubble', () => {
    const prevLang = language()
    setLanguage('zh')
    try {
        const queued = {
            ok: true,
            action_id: '#handoff-abc',
            room: 'ghost-in-the-shell',
            status: 'queued_for_room_seat',
            delivery_status: 'queued',
            message: 'Handed off to your #ghost-in-the-shell room seat',
        }
        const base = [
            { seq: 1, event: 'action', verb: 'commons', args: { op: 'send', room: 'ghost-in-the-shell' }, time: 100 },
            { seq: 2, event: 'outcome', verb: 'commons', end: 'done', result: queued, time: 101 },
        ]
        assert.equal(isMessageRecord({ seq: 3, event: 'handoff_status', action_id: '#handoff-abc', status: 'delivered' }), false)

        const queuedRows = rows(base, { name: 'Harness' })
        assert.equal(queuedRows.length, 1)
        assert.match(queuedRows[0], /data-action-id="#handoff-abc"/)
        assert.match(queuedRows[0], /排队中/)
        assert.doesNotMatch(queuedRows[0], /queued_for_room_seat/)
        assert.doesNotMatch(queuedRows[0], /Handed off/)
        assert.equal((queuedRows[0].match(/data-action-id=/g) || []).length, 1)

        const asString = rows([
            base[0],
            { ...base[1], result: JSON.stringify(queued) },
        ], { name: 'Harness' })
        assert.match(asString[0], /排队中/)
        assert.match(asString[0], /data-action-id="#handoff-abc"/)

        const wrapped = rows([
            base[0],
            { ...base[1], result: { value: JSON.stringify(queued) } },
        ], { name: 'Harness' })
        assert.match(wrapped[0], /data-action-id="#handoff-abc"/)

        const legacyQueued = rows([
            base[0],
            { ...base[1], result: { ok: true, action_id: '#handoff-legacy', room: 'ghost-in-the-shell', status: 'queued_for_room_seat' } },
        ], { name: 'Harness' })
        assert.match(legacyQueued[0], /data-action-id="#handoff-legacy"/)
        assert.match(legacyQueued[0], /排队中/)

        const delivered = rows([
            ...base,
            { seq: 4, event: 'handoff_status', action_id: '#handoff-abc', status: 'skipped', resolved_at: 1600000000 },
            { seq: 9, event: 'handoff_status', action_id: '#handoff-abc', status: 'delivered', resolved_at: 1600000100, msg_id: 'm-new' },
            { seq: 3, event: 'handoff_status', action_id: '#handoff-other', status: 'skipped' },
        ], { name: 'Harness' })
        assert.equal(delivered.length, 1)
        assert.match(delivered[0], /已落房/)
        assert.match(delivered[0], /m-new/)
        assert.doesNotMatch(delivered[0], /已审未发/)
        assert.doesNotMatch(delivered[0], /房间席/)
        assert.doesNotMatch(delivered[0], /#ghost-in-the-shell/)
        assert.equal((delivered[0].match(/data-action-id=/g) || []).length, 1)
        assert.doesNotMatch(delivered[0], /class="pe say/)

        const outOfOrder = rows([
            ...base,
            { seq: 9, event: 'handoff_status', action_id: '#handoff-abc', status: 'delivered', resolved_at: 1600000100, msg_id: 'm-hi' },
            { seq: 4, event: 'handoff_status', action_id: '#handoff-abc', status: 'skipped', resolved_at: 1600000000 },
        ], { name: 'Harness' })
        assert.match(outOfOrder[0], /已落房/)
        assert.match(outOfOrder[0], /m-hi/)
        assert.doesNotMatch(outOfOrder[0], /已审未发/)

        const missingSeq = rows([
            ...base,
            { seq: 5, event: 'handoff_status', action_id: '#handoff-abc', status: 'delivered', resolved_at: 1600000100, msg_id: 'm-num' },
            { event: 'handoff_status', action_id: '#handoff-abc', status: 'skipped', resolved_at: 1600000200 },
            { seq: 'bad', event: 'handoff_status', action_id: '#handoff-abc', status: 'invalidated', resolved_at: 1600000300 },
        ], { name: 'Harness' })
        assert.match(missingSeq[0], /已落房/)
        assert.match(missingSeq[0], /m-num/)
        assert.doesNotMatch(missingSeq[0], /已审未发/)
        assert.doesNotMatch(missingSeq[0], /已作废/)

        const sameRoom = rows([
            ...base,
            { seq: 5, event: 'handoff_status', action_id: '#handoff-abc', status: 'delivered', resolved_at: 1600000100, msg_id: 'm-same', room: 'ghost-in-the-shell' },
        ], { name: 'Harness' })
        assert.match(sameRoom[0], /已落房/)
        assert.match(sameRoom[0], /m-same/)
        assert.doesNotMatch(sameRoom[0], /#ghost-in-the-shell/i)

        const sameRoomNormalized = rows([
            ...base,
            { seq: 5, event: 'handoff_status', action_id: '#handoff-abc', status: 'delivered', resolved_at: 1600000100, msg_id: 'm-norm', room: '#Ghost-In-The-Shell' },
        ], { name: 'Harness' })
        assert.match(sameRoomNormalized[0], /已落房/)
        assert.match(sameRoomNormalized[0], /m-norm/)
        assert.doesNotMatch(sameRoomNormalized[0], /#ghost-in-the-shell/i)

        const moved = rows([
            ...base,
            { seq: 5, event: 'handoff_status', action_id: '#handoff-abc', status: 'delivered', resolved_at: 1600000100, msg_id: 'm-room', room: 'design' },
        ], { name: 'Harness' })
        assert.match(moved[0], /#design/)
        assert.match(moved[0], /m-room/)

        const invalidated = rows([
            ...base,
            { seq: 5, event: 'handoff_status', action_id: '#handoff-abc', status: 'invalidated', reason: 'auth_rev', resolved_at: 1600000100 },
        ], { name: 'Harness' })
        assert.match(invalidated[0], /已作废/)
        assert.doesNotMatch(invalidated[0], /已审未发/)
        assert.doesNotMatch(invalidated[0], /auth_rev/)
        assert.doesNotMatch(invalidated[0], /已落房/)

        const skipped = rows([
            ...base,
            { seq: 5, event: 'handoff_status', action_id: '#handoff-abc', status: 'skipped', resolved_at: 1600000100 },
        ], { name: 'Harness' })
        assert.match(skipped[0], /已审未发/)
        assert.doesNotMatch(skipped[0], /房间席/)
        assert.doesNotMatch(skipped[0], /已作废/)

        const other = rows([
            { seq: 1, event: 'action', verb: 'commons', args: { op: 'rooms' }, time: 100 },
            { seq: 2, event: 'outcome', verb: 'commons', end: 'done', result: { ok: true, rooms: ['lounge'] }, time: 101 },
        ], { name: 'Harness' })
        assert.doesNotMatch(other[0], /<pre[^>]*>[^<]*&quot;ok&quot;/, 'the record as kept is copied, not shown')
        assert.match(other[0], /data-act="raw-copy"/)
        assert.doesNotMatch(other[0], /handoff-receipt/)

        const plain = rows([
            { seq: 1, event: 'action', verb: 'register', time: 100 },
            { seq: 2, event: 'outcome', verb: 'register', end: 'done', result: { ok: true, action_id: '#plain', note: 'registered' }, time: 101 },
        ], { name: 'Harness' })
        assert.match(plain[0], /registered/)
        assert.doesNotMatch(plain[0], /handoff-receipt/)
        assert.doesNotMatch(plain[0], /data-action-id/)
        assert.doesNotMatch(plain[0], /排队中/)

        const nonHandoffQueued = rows([
            { seq: 1, event: 'action', verb: 'register', time: 100 },
            { seq: 2, event: 'outcome', verb: 'register', end: 'done', result: { ok: true, action_id: '#non-handoff', delivery_status: 'queued', note: 'queued elsewhere' }, time: 101 },
        ], { name: 'Harness' })
        assert.match(nonHandoffQueued[0], /<pre/)
        assert.match(nonHandoffQueued[0], /queued elsewhere/)
        assert.doesNotMatch(nonHandoffQueued[0], /handoff-receipt/)
        assert.doesNotMatch(nonHandoffQueued[0], /data-action-id/)
        assert.doesNotMatch(nonHandoffQueued[0], /排队中/)
    } finally {
        setLanguage(prevLang)
    }
})

test('boundary done settles flushed wake synthetic activities so distant wakes never merge and paired remember renders semantic label', () => {
    const prevLang = language()
    setLanguage('zh')
    try {
        const records = [
            // Flushed wake 1 at t=1000..1004 (paired remember action + failed outcome + note-free boundary done)
            { seq: 2, event: 'task_step', kind: 'skill', skill: 'read', args: { path: 'a.py' }, ok: true, time: 1001 },
            { seq: 3, event: 'action', verb: 'remember', args: { key: 'receipt_gate_test', text: 'v1' }, time: 1002 },
            { seq: 4, event: 'outcome', verb: 'remember', end: 'failed', reason: 'memory changed', time: 1003 },
            { seq: 5, event: 'done', time: 1004 },
            // Flushed wake 2 330 minutes later at t=20835..20838
            { seq: 10, event: 'task_step', kind: 'skill', skill: 'read', args: { path: 'b.py' }, ok: true, time: 20835 },
            { seq: 11, event: 'action', verb: 'remember', args: { key: 'second_note', text: 'v2' }, time: 20836 },
            { seq: 12, event: 'outcome', verb: 'remember', end: 'failed', reason: 'memory changed', time: 20837 },
            { seq: 13, event: 'done', time: 20838 },
        ]
        const rendered = rows(records, { name: 'Grok', backgroundActivity: 'hidden', busy: false })
        // Two separate activity rows — never merged into one 330-minute synthetic span!
        assert.equal(rendered.length, 2, `expected 2 separate activity groups, got ${rendered.length}`)
        const joined = rendered.join('\n')
        assert.match(joined, /记住 · receipt_gate_test/)
        assert.match(joined, /记住 · second_note/)
        assert.doesNotMatch(joined, /remember\(\)/)
        assert.doesNotMatch(joined, /330\s*分/)
        assert.doesNotMatch(joined, /330\s*min/)
        // Note-free boundary done emits zero quiet "完成" rows.
        assert.doesNotMatch(joined, /class="pe quiet"/)
    } finally {
        setLanguage(prevLang)
    }
})

test('mid-turn learned record does not split an open activity group or falsely mark retried steps as failed', () => {
    const prevLang = language()
    setLanguage('zh')
    try {
        // Exact production sequence: recall (ok) -> tree_evolve (failed) -> learned (mid-turn
        // written during successful retry) -> tree_evolve (ok) -> done.
        const recs = [
            { seq: 1, event: 'user', text: '把节点更新一下', time: 1000 },
            { seq: 2, event: 'task_step', kind: 'skill', skill: 'life__recall', args: { key: 'ship_pr' }, ok: true, time: 1001 },
            { seq: 3, event: 'task_step', kind: 'skill', skill: 'life__tree_evolve', args: { op: 'edit', target: 'ship_pr_harness_policy' }, ok: false, error: "no node ''", time: 1002 },
            { seq: 4, event: 'learned', kind: 'reaction', name: 'ship_pr_harness_policy', evidence: 'owner', op: 'edit', time: 1003 },
            { seq: 5, event: 'task_step', kind: 'skill', skill: 'life__tree_evolve', args: { op: 'edit', name: 'ship_pr_harness_policy' }, ok: true, time: 1004 },
            { seq: 6, event: 'reply', text: '已经更新好了。', time: 1005 },
        ]
        const rendered = rows(recs, { name: 'Neon', identity: 'neon', chat: 'place-hp', titles: {}, thinking: 'collapsed', busy: false, backgroundActivity: 'collapsed' })
        const host = new MockElement('div')
        host.innerHTML = rendered.join('')

        // Single unified activity group containing ALL 3 steps (not split into 2 groups).
        const acts = host.querySelectorAll('.pe.acts details.act')
        assert.equal(acts.length, 1, `expected 1 unified activity group, got ${acts.length}`)
        const summary = acts[0].querySelector('summary')
        assert.match(summary.textContent, /3\s*步/, `expected 3 steps in unified header, got: ${summary.textContent}`)
        assert.doesNotMatch(summary.textContent, /失败/, `group header must settle as done (not failed), got: ${summary.textContent}`)
        assert.equal(summary.querySelector('.ts-ok')?.textContent, '✓', 'group header must carry ✓ ok mark')
        assert.equal(summary.querySelector('.ts-err'), null, 'group header must not carry × error mark')
        assert.equal(summary.querySelector('.oc.failed'), null, 'group header must not carry failed class')

        // Inside expanded details, all 3 steps stay in chronological order and step 3 stays marked failed.
        const stepEls = acts[0].querySelectorAll('.ts-list [data-step-key]')
        assert.deepEqual(
            stepEls.map((el) => el.getAttribute('data-step-key')),
            ['s:2', 's:3', 's:5'],
        )
        assert.ok(stepEls[1].classList.contains('err'), 'intermediate failed retry step must remain marked .err inside details')
        assert.ok(!stepEls[2].classList.contains('err'), 'final successful retry step must remain ok')

        // Buffered learned row flushes AFTER the settled activity group (before reply).
        assert.equal(rendered.length, 4, `expected [user, activity, learned, reply], got ${rendered.length}`)
        assert.match(rendered[1], /class="pe acts\b/)
        assert.match(rendered[2], /ship_pr_harness_policy · owner/)
        assert.match(rendered[3], /已经更新好了/)

        // Default hidden backgroundActivity mode also keeps 1 unified done activity group.
        const hiddenRendered = rows(recs, { name: 'Neon', identity: 'neon', chat: 'place-hp', titles: {}, thinking: 'collapsed', busy: false, backgroundActivity: 'hidden' })
        assert.equal(hiddenRendered.length, 3)
        assert.match(hiddenRendered[1], /3\s*步/)
        assert.doesNotMatch(hiddenRendered[1], /class="oc failed"/)

        // While still live (busy: true) right when mid-turn learned arrives before step 5 completes,
        // the open synthetic activity keeps the single active spinner (phase === 'activity_group').
        const liveModel = deriveFeedModel(recs.slice(0, 4), { name: 'Neon', identity: 'neon', chat: 'place-hp', titles: {}, busy: true, now: 1004 })
        assert.equal(liveModel.phase, 'activity_group')
        const liveHost = new MockElement('div')
        liveHost.innerHTML = liveModel.html.join('')
        assert.equal(liveHost.querySelectorAll('.pe.acts details.act').length, 1)
        assert.equal(liveHost.querySelectorAll('.spin').length, 1)
        assert.doesNotMatch(liveHost.querySelector('.pe.acts details.act summary').textContent, /失败/)

        // Silent wake turn ending with note-free `done` also keeps 1 unified group and flushes learned cleanly.
        const wakeRecs = [
            { seq: 10, event: 'task_step', kind: 'skill', skill: 'life__recall', ok: true, time: 2001 },
            { seq: 11, event: 'task_step', kind: 'skill', skill: 'life__tree_evolve', ok: false, error: "no node ''", time: 2002 },
            { seq: 12, event: 'learned', kind: 'reaction', name: 'ship_pr_harness_policy', evidence: 'own', op: 'edit', time: 2003 },
            { seq: 13, event: 'task_step', kind: 'skill', skill: 'life__tree_evolve', ok: true, time: 2004 },
            { seq: 14, event: 'done', time: 2005 },
        ]
        const wakeRendered = rows(wakeRecs, { name: 'Neon', busy: false, backgroundActivity: 'collapsed' })
        const wakeHost = new MockElement('div')
        wakeHost.innerHTML = wakeRendered.join('')
        const wakeActs = wakeHost.querySelectorAll('.pe.acts details.act')
        assert.equal(wakeActs.length, 1, `expected 1 unified wake activity group, got ${wakeActs.length}`)
        assert.doesNotMatch(wakeActs[0].querySelector('summary').textContent, /失败/)
        assert.match(wakeRendered.join('\n'), /ship_pr_harness_policy · own/)

        // Direct API action/outcome path with mid-turn learned between action and outcome stays in 1 group.
        const apiRecs = [
            { seq: 30, event: 'user', text: '修改规则', time: 4000 },
            { seq: 31, event: 'action', verb: 'recall', args: { key: 'k' }, time: 4001 },
            { seq: 32, event: 'outcome', verb: 'recall', end: 'done', time: 4002 },
            { seq: 33, event: 'action', verb: 'tree_evolve', args: { op: 'edit', target: 'rule_x' }, time: 4003 },
            { seq: 34, event: 'learned', kind: 'reaction', name: 'rule_x', evidence: 'owner', op: 'edit', time: 4004 },
            { seq: 35, event: 'outcome', verb: 'tree_evolve', end: 'done', time: 4005 },
            { seq: 36, event: 'reply', text: '完成。', time: 4006 },
        ]
        const apiRendered = rows(apiRecs, { name: 'Neon', busy: false, backgroundActivity: 'collapsed' })
        const apiHost = new MockElement('div')
        apiHost.innerHTML = apiRendered.join('')
        assert.equal(apiHost.querySelectorAll('.pe.acts').length, 1, 'direct-API action/outcome + mid-turn learned must stay in one activity container')
        assert.match(apiRendered.join('\n'), /rule_x · owner/)

        // Standalone learned outside an open activity group still renders in its original position.
        const standalone = [
            { seq: 20, event: 'user', text: '记一下', time: 3000 },
            { seq: 21, event: 'learned', kind: 'memory', name: 'pref_dark', evidence: 'owner', time: 3001 },
            { seq: 22, event: 'reply', text: '记下了。', time: 3002 },
        ]
        const standaloneRows = rows(standalone, { name: 'Neon', busy: false, backgroundActivity: 'collapsed' })
        assert.equal(standaloneRows.length, 3)
        assert.match(standaloneRows[1], /pref_dark · owner/)
    } finally {
        setLanguage(prevLang)
    }
})

test('silent interrupted wake renders nothing in foreground feed and reason_code localizes cleanly in zh and en', () => {
    const prevLang = language()
    try {
        // 1. Silent zero-output wake interrupted -> completely clean blank feed (no ghost 已停止 row)
        setLanguage('zh')
        const silentRecords = [
            { seq: 1, event: 'woken', why: ['quiet learning review'], time: 1000 },
            { seq: 2, event: 'interrupted', silent: true, reason: 'the owner stopped it', reason_code: 'owner_stopped', time: 1001 },
        ]
        const blankHidden = renderFeed(silentRecords, { name: 'Neon', busy: false, backgroundActivity: 'hidden' })
        assert.deepEqual(blankHidden, [], 'silent zero-output wake interruption must leave blank chat completely clean')

        const blankCollapsed = renderFeed(silentRecords, { name: 'Neon', busy: false, backgroundActivity: 'collapsed' }).join('\n')
        assert.doesNotMatch(blankCollapsed, /已停止|the owner stopped it/)

        // 2. Non-silent owner_stopped and legacy "the owner stopped it" localize cleanly in Chinese without raw English
        const zhOwner = renderFeed([
            { seq: 10, event: 'user', text: '帮我查一下', time: 2000 },
            { seq: 11, event: 'interrupted', reason: 'the owner stopped it', reason_code: 'owner_stopped', time: 2001 },
        ], { name: 'Neon', busy: false }).join('\n')
        assert.match(zhOwner, /已停止/)
        assert.doesNotMatch(zhOwner, /the owner stopped it/)

        const zhLegacy = renderFeed([
            { seq: 12, event: 'user', text: '旧记录', time: 2010 },
            { seq: 13, event: 'interrupted', reason: 'the owner stopped it', time: 2011 },
        ], { name: 'Neon', busy: false }).join('\n')
        assert.match(zhLegacy, /已停止/)
        assert.doesNotMatch(zhLegacy, /the owner stopped it/)

        const zhHostQuit = renderFeed([
            { seq: 14, event: 'interrupted', reason: 'the host quit', reason_code: 'host_quit', time: 2020 },
            { seq: 15, event: 'interrupted', reason: 'interrupted by unexpected shutdown', reason_code: 'unexpected_shutdown', time: 2021 },
            { seq: 16, event: 'interrupted', reason: 'custom <tag> abort', time: 2022 },
        ], { name: 'Neon', busy: false }).join('\n')
        assert.match(zhHostQuit, /服务已停止/)
        assert.match(zhHostQuit, /服务异常中断/)
        assert.match(zhHostQuit, /custom &lt;tag&gt; abort/)

        // 3. English localization also avoids raw "the owner stopped it"
        setLanguage('en')
        const enOwner = renderFeed([
            { seq: 20, event: 'interrupted', reason: 'the owner stopped it', reason_code: 'owner_stopped', time: 3000 },
            { seq: 21, event: 'interrupted', reason: 'the host quit', reason_code: 'host_quit', time: 3001 },
            { seq: 22, event: 'interrupted', reason: 'interrupted by unexpected shutdown', reason_code: 'unexpected_shutdown', time: 3002 },
        ], { name: 'Neon', busy: false }).join('\n')
        assert.doesNotMatch(enOwner, /the owner stopped it/)
        assert.match(enOwner, /Stopped by user/)
        assert.match(enOwner, /Host stopped/)
        assert.match(enOwner, /Interrupted by unexpected shutdown/)
    } finally {
        setLanguage(prevLang)
    }
})

test('delegated sub-chat stays live in hidden backgroundActivity mode while true silent wakes stay idle', () => {
    const prevLang = language()
    try {
        const delegatedRecs = [
            { seq: 1, event: 'user', text: 'Fix bug in worktree', from_owner: false, delegated: true, sender: 'Neon', time: 1000 },
            { seq: 2, event: 'task_step', kind: 'skill', skill: 'read', args: { path: 'chat.js' }, ok: true, time: 1001 },
            { seq: 3, event: 'task_step', kind: 'skill', skill: 'run', args: { command: 'node --test' }, ok: true, time: 1060 },
        ]
        for (const lang of ['zh', 'en']) {
            setLanguage(lang)
            const model = deriveFeedModel(delegatedRecs, {
                name: 'Neon',
                identity: 'neon',
                chat: 'sub-1',
                titles: {},
                thinking: 'collapsed',
                busy: true,
                backgroundActivity: 'hidden',
                runningKind: 'delegated',
                now: 1355,
            })
            assert.equal(model.phase, 'activity_group', `${lang}: delegated sub-chat must keep activity_group phase`)
            const html = model.html.join('\n')
            assert.doesNotMatch(html, /class="pe acts sumup"/, `${lang}: delegated sub-chat must not collapse into sumup`)
            assert.doesNotMatch(html, /已工作|Worked for|已完成|Done/, `${lang}: live delegated sub-chat must not render settled summary`)
            assert.match(html, /class="spin"/, `${lang}: live delegated sub-chat must render active spinner`)

            // Compact turns also stay active instead of being misclassified as silent background wakes.
            const compactModel = deriveFeedModel(delegatedRecs, {
                name: 'Neon',
                identity: 'neon',
                chat: 'sub-1',
                titles: {},
                busy: true,
                backgroundActivity: 'hidden',
                runningKind: 'compact',
                now: 1355,
            })
            assert.equal(compactModel.phase, 'activity_group', `${lang}: compact turn must not be forced idle`)

            // True silent background wakes still stay idle when backgroundActivity is hidden (#435).
            for (const bgKind of ['wake', 'review_only', 'dream_only']) {
                const wakeModel = deriveFeedModel(
                    [{ seq: 1, event: 'woken', why: ['quiet check'], time: 1000 }],
                    {
                        name: 'Neon',
                        identity: 'neon',
                        chat: 'main',
                        titles: {},
                        busy: true,
                        backgroundActivity: 'hidden',
                        runningKind: bgKind,
                        now: 1005,
                    },
                )
                assert.equal(wakeModel.phase, 'idle', `${lang}: silent ${bgKind} must remain idle when backgroundActivity is hidden`)
            }
        }
    } finally {
        setLanguage(prevLang)
    }
})

test('non-live multi-action activity group with pending action shows Working/Stopping instead of settled duration', () => {
    const prevLang = language()
    try {
        const pendingWithApproval = [
            { seq: 1, event: 'user', text: 'Deploy build', time: 1000 },
            { seq: 2, event: 'action', verb: 'read_file', args: { path: 'a.js' }, time: 1000 },
            { seq: 3, event: 'outcome', verb: 'read_file', end: 'done', time: 1001 },
            { seq: 4, event: 'action', verb: 'run_command', args: { cmd: 'deploy' }, time: 1002 },
            { seq: 5, event: 'approval', id: 'ap-1', title: 'Run deploy', state: 'waiting', time: 1003 },
        ]

        const outerSummaryText = (htmlList) => {
            const host = new MockElement('div')
            host.innerHTML = htmlList.join('')
            const sumup = host.querySelector('details.sumup')
            assert.ok(sumup, 'expected non-live multi-action sumup before waiting approval')
            const summary = sumup.children.find((c) => c.tagName === 'SUMMARY')
            assert.ok(summary, 'expected direct summary child on details.sumup')
            return summary.textContent
        }

        // zh: normal pending + stopping
        setLanguage('zh')
        const zhModel = deriveFeedModel(pendingWithApproval, {
            name: 'Neon',
            chat: 'c-pend',
            busy: true,
            runningKind: 'owner',
            now: 1010,
        })
        assert.equal(zhModel.phase, 'waiting_approval')
        const zhSummary = outerSummaryText(zhModel.html)
        assert.equal(zhSummary, '工作中 · 2 项操作')
        assert.doesNotMatch(zhSummary, /已工作|已完成|1\s*秒/)

        const zhStoppingSummary = outerSummaryText(deriveFeedModel(pendingWithApproval, {
            name: 'Neon',
            chat: 'c-pend',
            busy: true,
            stopping: true,
            runningKind: 'owner',
            now: 1010,
        }).html)
        assert.equal(zhStoppingSummary, '正在停止… · 2 项操作')
        assert.doesNotMatch(zhStoppingSummary, /已工作|已完成|1\s*秒/)

        // en: normal pending + stopping
        setLanguage('en')
        const enModel = deriveFeedModel(pendingWithApproval, {
            name: 'Neon',
            chat: 'c-pend',
            busy: true,
            runningKind: 'owner',
            now: 1010,
        })
        assert.equal(enModel.phase, 'waiting_approval')
        const enSummary = outerSummaryText(enModel.html)
        assert.equal(enSummary, 'Working · 2 actions')
        assert.doesNotMatch(enSummary, /Worked for|Done|1\s*s\b/)

        const enStoppingSummary = outerSummaryText(deriveFeedModel(pendingWithApproval, {
            name: 'Neon',
            chat: 'c-pend',
            busy: true,
            stopping: true,
            runningKind: 'owner',
            now: 1010,
        }).html)
        assert.equal(enStoppingSummary, 'Stopping… · 2 actions')
        assert.doesNotMatch(enStoppingSummary, /Worked for|Done|1\s*s\b/)

        // Settled multi-action group still displays Worked for / 已工作 duration normally.
        const settled = [
            { seq: 1, event: 'user', text: 'Check', time: 1000 },
            { seq: 2, event: 'action', verb: 'read_file', args: { path: 'a.js' }, time: 1000 },
            { seq: 3, event: 'outcome', verb: 'read_file', end: 'done', time: 1001 },
            { seq: 4, event: 'action', verb: 'read_file', args: { path: 'b.js' }, time: 1002 },
            { seq: 5, event: 'outcome', verb: 'read_file', end: 'done', time: 1004 },
            { seq: 6, event: 'reply', text: 'All good.', time: 1005 },
        ]
        assert.match(rows(settled, { name: 'Neon', busy: false }).join('\n'), /Worked for 4 s · 2 actions/)
        setLanguage('zh')
        assert.match(rows(settled, { name: 'Neon', busy: false }).join('\n'), /已工作 4 秒 · 2 项操作/)
    } finally {
        setLanguage(prevLang)
    }
})

test('unmatched non-task outcome folds into open synthetic timeline and stays standalone outside synthetic tasks', () => {
    const prevLang = language()
    try {
        const midTurnRecs = [
            { seq: 1, event: 'user', text: 'Ship PR', from_owner: false, delegated: true, sender: 'Neon', time: 1000 },
            { seq: 2, event: 'task_step', kind: 'skill', skill: 'life__run_skill', args: { name: 'ship_pr' }, ok: true, time: 1000 },
            { seq: 3, event: 'outcome', verb: 'skill ship_pr', end: 'done', result: { end: 'done' }, time: 1001 },
            { seq: 4, event: 'task_step', kind: 'skill', skill: 'run', args: { command: 'node --test' }, ok: true, time: 1005 },
        ]
        for (const lang of ['zh', 'en']) {
            setLanguage(lang)
            for (const runningKind of ['delegated', 'owner']) {
                const liveModel = deriveFeedModel(midTurnRecs, {
                    name: 'Neon',
                    chat: 'sub-2',
                    busy: true,
                    backgroundActivity: 'hidden',
                    runningKind,
                    now: 1355,
                })
                assert.equal(liveModel.phase, 'activity_group', `${lang}/${runningKind}: active turn with unmatched outcome must stay live`)
                const liveHost = new MockElement('div')
                liveHost.innerHTML = liveModel.html.join('')
                assert.equal(liveHost.querySelector('details.sumup'), null, `${lang}/${runningKind}: must not create outer 2-action sumup`)
                const liveActs = liveHost.querySelectorAll('.pe.acts details.act')
                assert.equal(liveActs.length, 1, `${lang}/${runningKind}: expected 1 unified synthetic activity, got ${liveActs.length}`)
                assert.doesNotMatch(liveHost.textContent, /2 项操作|2 actions|已工作|Worked for/)
                const liveStepKeys = liveActs[0].querySelectorAll('.ts-list [data-step-key]').map((el) => el.getAttribute('data-step-key'))
                assert.deepEqual(liveStepKeys, ['s:2', 's:3', 's:4'], `${lang}/${runningKind}: unmatched outcome folds chronologically into synthetic steps`)
            }

            // Once settled with a reply, it remains 1 unified activity (not a 2-action sumup) with full 5s duration.
            const settledRecs = [...midTurnRecs, { seq: 5, event: 'reply', text: 'PR opened.', time: 1006 }]
            const settledHost = new MockElement('div')
            settledHost.innerHTML = rows(settledRecs, { name: 'Neon', chat: 'sub-2', busy: false, backgroundActivity: 'hidden' }).join('')
            assert.equal(settledHost.querySelector('details.sumup'), null, `${lang}: settled turn must stay 1 unified activity, not sumup`)
            const settledActs = settledHost.querySelectorAll('.pe.acts details.act')
            assert.equal(settledActs.length, 1)
            const summaryText = settledActs[0].querySelector('summary').textContent
            assert.match(summaryText, lang === 'zh' ? /已工作 5 秒/ : /Worked for 5 s/)
            assert.doesNotMatch(summaryText, /2 项操作|2 actions/)

            // Standalone unmatched outcome when no synthetic task is open preserves standalone action rendering.
            const standaloneRecs = [
                { seq: 10, event: 'user', text: 'Run skill', time: 2000 },
                { seq: 11, event: 'outcome', verb: 'skill ship_pr', end: 'done', time: 2001 },
                { seq: 12, event: 'reply', text: 'Done.', time: 2002 },
            ]
            const standaloneHtml = rows(standaloneRecs, { name: 'Neon', chat: 'c-stand', busy: false }).join('\n')
            assert.match(standaloneHtml, /skill ship_pr\(\)/)
        }
    } finally {
        setLanguage(prevLang)
    }
})
