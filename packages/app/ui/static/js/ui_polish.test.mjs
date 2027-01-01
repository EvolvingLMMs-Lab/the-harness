// Regression & behavior tests for App UI/UX Silky Polish (UX-01 ~ UX-22).
import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const staticDir = path.resolve(__dirname, '..')
const readStatic = (rel) => fs.readFileSync(path.join(staticDir, rel), 'utf8')

// Lightweight DOM harness with template parsing & localStorage write spy
const storage = new Map()
let storageSetCount = 0
globalThis.localStorage = {
    getItem: (k) => (storage.has(k) ? storage.get(k) : null),
    setItem: (k, v) => { storageSetCount += 1; storage.set(k, String(v)) },
    removeItem: (k) => { storage.delete(k) },
}
globalThis.location = { href: 'http://localhost/', search: '', pathname: '/', origin: 'http://localhost' }
globalThis.history = { replaceState() {} }
if (!globalThis.navigator) Object.defineProperty(globalThis, 'navigator', { value: { language: 'zh-CN', platform: 'Win32' }, configurable: true })
globalThis.innerWidth = 1440
globalThis.innerHeight = 900

const VOID_TAGS = new Set(['input', 'img', 'br', 'hr', 'meta', 'link', 'path', 'circle', 'rect', 'line', 'polyline', 'polygon'])
function parseAttrs(raw) {
    const out = {}
    for (const m of raw.matchAll(/([a-zA-Z0-9_-]+)(?:="([^"]*)")?/g)) {
        out[m[1]] = m[2] === undefined ? '' : m[2]
    }
    return out
}

class FakeText {
    constructor(t) { this.nodeType = 3; this.textContent = t; this.parentNode = null }
    contains() { return false }
}

class FakeEl {
    constructor(tag = 'div', attrs = {}) {
        this.nodeType = 1
        this.tagName = String(tag).toUpperCase()
        this.attrs = { ...attrs }
        this.dataset = {}
        this.style = {
            setProperty(k, v) { this[k] = String(v) },
            removeProperty(k) { delete this[k] },
        }
        this.children = []
        this.parentNode = null
        this._text = ''
        this._html = ''
        this.value = attrs.value || ''
        this.disabled = 'disabled' in attrs
        this.hidden = 'hidden' in attrs
        this.scrollTop = 0
        this.scrollHeight = 400
        this.clientHeight = 400
        this.offsetWidth = 160
        this.offsetHeight = 32
        this.listeners = new Map()
        this.focused = 0
        for (const [k, v] of Object.entries(attrs)) {
            if (k.startsWith('data-')) {
                const camel = k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())
                this.dataset[camel] = v
            }
        }
        if (this.tagName === 'TEMPLATE') {
            this.content = new FakeEl('fragment')
        }
    }
    get parentElement() { return this.parentNode && this.parentNode.nodeType === 1 ? this.parentNode : null }
    get isConnected() {
        let cur = this
        while (cur) {
            if (cur === doc.body || cur === doc.documentElement) return true
            cur = cur.parentNode
        }
        return false
    }
    get className() { return this.attrs.class || '' }
    set className(v) { this.attrs.class = String(v || '') }
    get classList() {
        const self = this
        return {
            contains: (c) => self.className.split(/\s+/).includes(c),
            add: (...cs) => {
                const cur = new Set(self.className.split(/\s+/).filter(Boolean))
                cs.forEach((c) => cur.add(c))
                self.className = [...cur].join(' ')
            },
            remove: (...cs) => {
                const drop = new Set(cs)
                self.className = self.className.split(/\s+/).filter((x) => x && !drop.has(x)).join(' ')
            },
            toggle: (c, force) => {
                const has = self.className.split(/\s+/).includes(c)
                const on = force !== undefined ? !!force : !has
                if (on) self.classList.add(c)
                else self.classList.remove(c)
                return on
            },
        }
    }
    get firstElementChild() { return this.children.find((c) => c instanceof FakeEl) || null }
    get nextElementSibling() {
        if (!this.parentNode) return null
        const siblings = this.parentNode.children.filter((c) => c instanceof FakeEl)
        const idx = siblings.indexOf(this)
        return idx >= 0 ? siblings[idx + 1] || null : null
    }
    get textContent() {
        if (this.children.length) return this.children.map((c) => c.textContent).join('')
        return this._text
    }
    set textContent(v) {
        this.children = []
        this._html = ''
        this._text = String(v ?? '')
    }
    get innerHTML() { return this._html }
    set innerHTML(html) {
        this._html = String(html || '')
        this._text = ''
        if (this.tagName === 'TEMPLATE') {
            this.content.children = parseFragment(this._html, this.content)
        } else {
            this.children = parseFragment(this._html, this)
        }
    }
    setAttribute(k, v) {
        this.attrs[k] = String(v)
        if (k === 'disabled') this.disabled = true
        if (k === 'hidden') this.hidden = true
        if (k.startsWith('data-')) {
            const camel = k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())
            this.dataset[camel] = String(v)
        }
    }
    getAttribute(k) { return k in this.attrs ? this.attrs[k] : null }
    hasAttribute(k) { return k in this.attrs }
    removeAttribute(k) {
        delete this.attrs[k]
        if (k === 'disabled') this.disabled = false
        if (k === 'hidden') this.hidden = false
        if (k.startsWith('data-')) {
            const camel = k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())
            delete this.dataset[camel]
        }
    }
    toggleAttribute(k, force) {
        const on = force !== undefined ? !!force : !(k in this.attrs)
        if (on) this.setAttribute(k, '')
        else this.removeAttribute(k)
        return on
    }
    append(...nodes) {
        for (const n of nodes) {
            if (!n) continue
            if (typeof n === 'string') {
                const t = new FakeText(n)
                t.parentNode = this
                this.children.push(t)
                continue
            }
            if (n.parentNode) n.remove()
            n.parentNode = this
            this.children.push(n)
        }
    }
    insertBefore(node, ref) {
        if (!node) return node
        if (node.parentNode) node.remove()
        node.parentNode = this
        const idx = ref ? this.children.indexOf(ref) : -1
        if (idx >= 0) this.children.splice(idx, 0, node)
        else this.children.push(node)
        return node
    }
    replaceWith(node) {
        if (!this.parentNode) return
        const idx = this.parentNode.children.indexOf(this)
        if (idx >= 0) {
            node.parentNode = this.parentNode
            this.parentNode.children[idx] = node
        }
        this.parentNode = null
    }
    replaceChildren(...nodes) {
        for (const c of this.children) c.parentNode = null
        this.children = []
        this.append(...nodes)
    }
    remove() {
        if (!this.parentNode) return
        const idx = this.parentNode.children.indexOf(this)
        if (idx >= 0) this.parentNode.children.splice(idx, 1)
        this.parentNode = null
    }
    focus() { this.focused += 1; doc.activeElement = this }
    select() {}
    scrollIntoView() {}
    scrollTo(opts) {
        this._lastScrollTo = opts
        if (opts && typeof opts.top === 'number') this.scrollTop = opts.top
    }
    getBoundingClientRect() { return { left: 10, top: 10, right: 310, bottom: 310, width: 300, height: 300 } }
    getClientRects() { return this.hidden ? [] : [{ width: 300, height: 300 }] }
    contains(target) {
        if (target === this) return true
        return this.children.some((c) => typeof c.contains === 'function' && c.contains(target))
    }
    matches(sel) { return sel.split(',').some((s) => matchesSimple(this, s.trim())) }
    closest(sel) {
        let cur = this
        while (cur) {
            if (cur instanceof FakeEl && cur.matches(sel)) return cur
            cur = cur.parentNode
        }
        return null
    }
    querySelectorAll(selector) {
        const groups = selector.split(',').map((s) => s.trim().split(/\s+/).filter(Boolean))
        const out = []
        const walk = (node) => {
            for (const c of node.children) {
                if (c instanceof FakeEl) {
                    if (groups.some((parts) => matchesDescendant(c, parts, this))) out.push(c)
                    walk(c)
                }
            }
        }
        walk(this)
        return out
    }
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null }
    addEventListener(type, fn) {
        if (!this.listeners.has(type)) this.listeners.set(type, [])
        this.listeners.get(type).push(fn)
    }
    removeEventListener(type, fn) {
        const list = this.listeners.get(type)
        if (!list) return
        const idx = list.indexOf(fn)
        if (idx >= 0) list.splice(idx, 1)
    }
    dispatch(type, ev = {}) {
        const event = { target: this, preventDefault() {}, stopPropagation() {}, ...ev }
        const prop = this['on' + type]
        if (typeof prop === 'function') prop(event)
        for (const fn of [...(this.listeners.get(type) || [])]) fn(event)
        return event
    }
}

function matchesSimple(el, sel) {
    if (!(el instanceof FakeEl) || !sel) return false
    const tokens = sel.match(/(\.[a-zA-Z0-9_-]+|\[[^\]]+\]|[a-zA-Z0-9_-]+)/g) || []
    for (const tok of tokens) {
        if (tok.startsWith('.')) {
            if (!el.className.split(/\s+/).includes(tok.slice(1))) return false
        } else if (tok.startsWith('[')) {
            const m = tok.match(/^\[([^=\]]+)(?:=(?:"([^"]*)"|'([^']*)'|([^\]]*)))?\]$/)
            if (!m) return false
            const attr = m[1]
            const expected = m[2] ?? m[3] ?? m[4]
            if (attr === 'hidden') {
                if (!el.hidden && !(attr in el.attrs)) return false
            } else if (!(attr in el.attrs)) return false
            if (expected !== undefined && el.attrs[attr] !== expected) return false
        } else {
            if (el.tagName !== tok.toUpperCase()) return false
        }
    }
    return tokens.length > 0
}

function matchesDescendant(el, parts, root) {
    if (!parts.length || !matchesSimple(el, parts[parts.length - 1])) return false
    let cur = el.parentNode
    for (let i = parts.length - 2; i >= 0; i--) {
        while (cur && cur !== root && !matchesSimple(cur, parts[i])) cur = cur.parentNode
        if (!cur || cur === root) return false
        cur = cur.parentNode
    }
    return true
}

function parseFragment(html, parent) {
    const stack = [{ node: parent, children: [] }]
    const re = /<!--[\s\S]*?-->|<\/([a-zA-Z0-9_-]+)>|<([a-zA-Z0-9_-]+)([^>]*)>|([^<]+)/g
    let m
    while ((m = re.exec(html))) {
        if (m[0].startsWith('<!--')) continue
        if (m[1]) {
            const close = m[1].toUpperCase()
            for (let i = stack.length - 1; i > 0; i--) {
                if (stack[i].node.tagName === close) { stack.length = i; break }
            }
        } else if (m[2]) {
            const tag = m[2]
            const rawAttrs = m[3] || ''
            const selfClosing = rawAttrs.trim().endsWith('/') || VOID_TAGS.has(tag.toLowerCase())
            const el = new FakeEl(tag, parseAttrs(rawAttrs))
            const top = stack[stack.length - 1]
            el.parentNode = top.node
            top.children.push(el)
            if (!selfClosing) stack.push({ node: el, children: el.children })
        } else if (m[4]) {
            const t = new FakeText(m[4])
            const top = stack[stack.length - 1]
            t.parentNode = top.node
            top.children.push(t)
        }
    }
    return stack[0].children
}

const body = new FakeEl('body')
const doc = {
    body,
    documentElement: new FakeEl('html'),
    activeElement: null,
    hidden: false,
    createElement: (tag) => new FakeEl(tag),
    querySelector: (sel) => body.querySelector(sel),
    querySelectorAll: (sel) => body.querySelectorAll(sel),
    contains: (node) => body.contains(node),
    addEventListener() {},
    removeEventListener() {},
}
doc.documentElement.append(body)
globalThis.document = doc
globalThis.window = {
    addEventListener() {},
    removeEventListener() {},
    getSelection: () => null,
}
globalThis.addEventListener = () => {}
globalThis.removeEventListener = () => {}

const { isImeComposing, dismissWithExit, cancelExit, problem } = await import('./ui.js')
const { setLanguage } = await import('./i18n.js')
const { findSelectableScope } = await import('./keys.js')
const { buildTitleMenuSpec } = await import('./titlebar.js')
const { formatCalendarTitle } = await import('./calendar.js')
const { buildViewCommands, runUnifiedSearch } = await import('./palette.js')
const { mountTalk } = await import('./talk.js')
const { mountMoments } = await import('./moments.js')

test('UX-01: zero faux-bold Space Grotesk (600/700) and zero font-weight 550 across all CSS sheets', () => {
    const cssFiles = fs.readdirSync(staticDir).filter((f) => f.endsWith('.css'))
    const violations = []
    for (const file of cssFiles) {
        const stripped = readStatic(file).replace(/\/\*[\s\S]*?\*\//g, '')
        for (const m of stripped.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
            const sel = m[1].trim()
            const decls = m[2]
            if (/font-weight:\s*550\b|\b550\s+var\(--fs-/.test(decls)) {
                violations.push(`${file} (${sel}): dangling weight 550`)
            }
            if (/var\(--ar-display\)/.test(decls) && (/\b(?:600|700)\b[^;]*var\(--ar-display\)/.test(decls) || /font-weight:\s*(?:600|700)\b/.test(decls))) {
                violations.push(`${file} (${sel}): faux-bold Space Grotesk`)
            }
        }
    }
    assert.deepEqual(violations, [])
})

test('UX-04: dismissWithExit completes synchronously in headless DOM and supports animated timer + cancelExit when getComputedStyle exists', async () => {
    const node = new FakeEl('div')
    let done = 0
    dismissWithExit(node, () => { done += 1 }, 80)
    assert.equal(done, 1, 'headless DOM without getComputedStyle completes synchronously')

    // Simulate real browser with getComputedStyle
    globalThis.window.getComputedStyle = () => ({})
    try {
        let done2 = 0
        dismissWithExit(node, () => { done2 += 1 }, 35)
        assert.equal(done2, 0)
        assert.equal(node.classList.contains('is-exiting'), true)
        await new Promise((r) => setTimeout(r, 55))
        assert.equal(done2, 1)
        assert.equal(node.classList.contains('is-exiting'), false)

        // Rapid reopen cancellation prevents stale exit callback from firing
        let done3 = 0
        dismissWithExit(node, () => { done3 += 1 }, 35)
        assert.equal(node.classList.contains('is-exiting'), true)
        cancelExit(node)
        assert.equal(node.classList.contains('is-exiting'), false)
        await new Promise((r) => setTimeout(r, 55))
        assert.equal(done3, 0)
    } finally {
        delete globalThis.window.getComputedStyle
    }
})

test('UX-05 / UX-06 / UX-09: single-frame theme switch + syncTerminalTheme + dark switch contrast + shell-level .pg-reach', () => {
    const appJs = readStatic('js/app.js')
    const appCss = readStatic('app.css')
    const tokensCss = readStatic('tokens.css')
    const panelJs = readStatic('js/panel.js')

    assert.match(appJs, /classList\.add\('theme-switching'\)/)
    assert.match(appJs, /panel\.syncTerminalTheme\(\)/)
    assert.match(panelJs, /export function syncTerminalTheme\(\)/)

    // .mo-switch.on::after uses var(--on-accent) instead of hardcoded #fff
    assert.match(appCss, /\.mo-switch\.on::after\s*\{[^}]*background:\s*var\(--on-accent\)/)
    assert.match(tokensCss, /:root\[data-theme="light"\][\s\S]*--ar-scrim:\s*rgba\(15,\s*23,\s*42,\s*0\.20\)/)
    assert.match(appCss, /\.pg-settings nav \.nav-search input\s*\{[^}]*border:\s*1px solid var\(--line-card\)/)

    // .pg-reach is mounted at shell level directly inside .app before .app-body (never trapped in .pg-main)
    const reachIdx = appJs.indexOf('<div class="pg-reach" hidden></div>')
    const bodyIdx = appJs.indexOf('<div class="app-body">')
    assert.ok(reachIdx > 0 && bodyIdx > reachIdx, '.pg-reach must live above .app-body so all 5 pages show it')
})

test('UX-08: isImeComposing guards both isComposing and keyCode === 229, and all 7 audited modules use it', () => {
    assert.equal(isImeComposing({ isComposing: true, keyCode: 13 }), true)
    assert.equal(isImeComposing({ isComposing: false, keyCode: 229 }), true)
    assert.equal(isImeComposing({ isComposing: false, keyCode: 13 }), false)
    assert.equal(isImeComposing(null), false)

    for (const rel of ['js/talk.js', 'js/moments.js', 'js/ui.js', 'js/models.js', 'js/room_access.js', 'js/capture.js', 'js/sidebar.js']) {
        const src = readStatic(rel)
        assert.match(src, /isImeComposing\(/, `${rel} must call isImeComposing()`)
        const bare = src.match(/\.isComposing\b(?!\s*\|\|\s*[a-zA-Z0-9_.]+\.keyCode\s*===\s*229)/g) || []
        assert.equal(bare.length, 0, `${rel} must not contain raw .isComposing checks without keyCode === 229`)
    }
})

test('UX-10 / UX-11 / UX-12 / UX-13: Talk debounced typing does zero per-keystroke list/strip redraws, single-POST send, auto-focus & grouped bubbles', async (t) => {
    setLanguage('zh')
    body.replaceChildren()
    storage.clear()
    storageSetCount = 0

    const calls = []
    t.mock.method(globalThis, 'fetch', async (url, opts = {}) => {
        const u = String(url)
        const method = (opts.method || 'GET').toUpperCase()
        calls.push([method, u])
        if (u.includes('/messages')) {
            return {
                ok: true,
                status: 200,
                json: async () => ({
                    ok: true,
                    items: [
                        { msg_id: 'm1', msg_seq: 1, sender_id: 'koko', kind: 'text', text: 'Hi 1', created_at: 990 },
                        { msg_id: 'm2', msg_seq: 2, sender_id: 'koko', kind: 'text', text: 'Hi 2', created_at: 991 },
                        { msg_id: 'm3', msg_seq: 3, sender_id: 'koko', kind: 'text', text: 'Hi 3', created_at: 992 },
                    ],
                    has_more: false,
                }),
            }
        }
        if (u.includes('/api/talk/threads')) {
            return {
                ok: true,
                status: 200,
                json: async () => ({
                    ok: true,
                    items: [{
                        thread_id: 'th_dm_koko',
                        thread_type: 'dm',
                        title: 'Koko',
                        peer_id: 'koko',
                        peer_presence: { effective_status: 'online' },
                        updated_ts: 1000,
                        unread_count: 0,
                    }],
                }),
            }
        }
        if (u.includes('/api/talk/send')) {
            const payload = {
                ok: true,
                message: { msg_id: 'm4', msg_seq: 4, sender_id: 'owner', kind: 'text', text: 'Hello world', created_at: 1001 },
            }
            return {
                ok: true,
                status: 200,
                text: async () => JSON.stringify(payload),
                json: async () => payload,
            }
        }
        return { ok: true, status: 200, text: async () => JSON.stringify({ ok: true }), json: async () => ({ ok: true }) }
    })

    const host = new FakeEl('section', { class: 'us-page' })
    body.append(host)
    const app = {
        me: { participant_id: 'owner', display_name: 'Owner', permissions: ['group.create'] },
        identities: [{ id: 'koko', name: 'Koko' }],
    }
    const talk = mountTalk(app, host, { openWork() {}, openProfile() {}, onUnread() {} })
    await talk.refresh()

    // Composer auto-focused on thread selection (UX-11)
    const textarea = host.querySelector('.msg-textarea')
    assert.ok(textarea.focused >= 1, 'select() must auto-focus composer textarea')

    // Grouped consecutive bubbles (UX-12) & presence dot & 4-action quick pill (UX-13)
    const entries = host.querySelectorAll('.tk-entry')
    assert.equal(entries.length, 3)
    assert.equal(entries[0].classList.contains('tk-grp-first'), true)
    assert.equal(entries[1].classList.contains('tk-grp-mid'), true)
    assert.equal(entries[2].classList.contains('tk-grp-last'), true)
    assert.ok(host.querySelector('.tk-head small .tk-pdot'), 'topbar must render 6px semantic presence dot')
    assert.equal(entries[0].querySelectorAll('.tk-qbar button').length, 4, 'each message must have 4-action hover quick pill')

    // IME keyCode=229 Enter must NOT send (UX-08)
    textarea.value = '拼音'
    textarea.dispatch('input')
    const sendCountBeforeIme = calls.filter(([m, u]) => m === 'POST' && u.includes('/api/talk/send')).length
    textarea.dispatch('keydown', { key: 'Enter', keyCode: 229, isComposing: false })
    assert.equal(calls.filter(([m, u]) => m === 'POST' && u.includes('/api/talk/send')).length, sendCountBeforeIme)

    // Typing 30 characters after draft exists triggers 0 sync localStorage writes, 0 list node swaps, 0 strip innerHTML writes
    const listRowRef = host.querySelector('.tk-thread')
    const strip = host.querySelector('.tk-strip')
    let stripWrites = 0
    const origDesc = Object.getOwnPropertyDescriptor(FakeEl.prototype, 'innerHTML')
    Object.defineProperty(strip, 'innerHTML', {
        get() { return origDesc.get.call(this) },
        set(v) { stripWrites += 1; origDesc.set.call(this, v) },
    })
    const writesBefore = storageSetCount
    for (let i = 0; i < 30; i++) {
        textarea.value += 'a'
        textarea.dispatch('input')
    }
    assert.equal(storageSetCount, writesBefore, 'typing must debounce localStorage draft writes')
    assert.equal(stripWrites, 0, 'typing must never rebuild strip.innerHTML')
    assert.equal(host.querySelector('.tk-thread'), listRowRef, 'typing must not recreate sidebar thread DOM nodes')

    // Send message: single POST /api/talk/send and ZERO redundant GET messages (including after SSE echo)
    const msgGetsBefore = calls.filter(([m, u]) => m === 'GET' && u.includes('/messages')).length
    textarea.value = 'Hello world'
    textarea.dispatch('input')
    textarea.dispatch('keydown', { key: 'Enter', keyCode: 13, isComposing: false })
    await new Promise((r) => setTimeout(r, 25))
    // Simulate backend SSE talk.message.created echo for the just-sent message m4
    talk.onEvent({ type: 'talk.message.created', capability: 'talk', actor_id: 'owner', target: { id: 'th_dm_koko' }, payload: { thread_id: 'th_dm_koko', msg_id: 'm4' } })
    await new Promise((r) => setTimeout(r, 90))
    const sendPosts = calls.filter(([m, u]) => m === 'POST' && u.includes('/api/talk/send')).length
    const msgGetsAfter = calls.filter(([m, u]) => m === 'GET' && u.includes('/messages')).length
    assert.equal(sendPosts, 1, 'sending must POST /api/talk/send once')
    assert.equal(msgGetsAfter, msgGetsBefore, 'sending + SSE echo must not trigger a redundant GET messages reload')
    // .tk-qbar is anchored directly inside .tk-content beside the bubble
    const qbar = entries[0].querySelector('.tk-qbar')
    assert.equal(qbar?.parentElement, entries[0].querySelector('.tk-content'), '.tk-qbar must be nested directly inside .tk-content beside the bubble')
    talk.pause()
})

test('UX-15 / UX-16 / UX-17: Moments keyed reconcile preserves untouched <img>, 0ms optimistic like with rollback, and spec empty copy', async (t) => {
    setLanguage('zh')
    body.replaceChildren()

    let resolveLike = null
    let shouldFailLike = false
    const mockPosts = [
        { id: 'mm1', author_id: 'koko', text: 'First post', likes: [], comments: [], created_at: 2000 },
        { id: 'mm2', author_id: 'koko', text: 'Photo post', image_url: '/api/moments/media/pic.png', image_kind: 'image', likes: [], comments: [], created_at: 1900 },
    ]
    t.mock.method(globalThis, 'fetch', async (url) => {
        const u = String(url)
        if (u.includes('/api/moments/like')) {
            return new Promise((resolve) => {
                resolveLike = () => resolve({
                    ok: !shouldFailLike,
                    status: shouldFailLike ? 500 : 200,
                    json: async () => (shouldFailLike ? { ok: false, error: 'server error' } : { ok: true }),
                })
            })
        }
        return {
            ok: true,
            status: 200,
            json: async () => ({
                ok: true,
                moments: mockPosts,
                read_watermark_by_author: {},
                unread_interactions: [],
                has_more: false,
            }),
        }
    })

    const host = new FakeEl('section', { class: 'us-page' })
    body.append(host)
    const app = {
        me: { participant_id: 'owner', display_name: 'Owner' },
        identities: [{ id: 'koko', name: 'Koko' }],
    }
    const moments = mountMoments(app, host, {})
    await new Promise((r) => setTimeout(r, 20))

    const post1 = host.querySelector('[data-moment="mm1"]')
    const post2Before = host.querySelector('[data-moment="mm2"]')
    const img2Before = post2Before.querySelector('.mom-image img')
    assert.ok(post1 && post2Before && img2Before)

    // 0ms optimistic like: aria-pressed flips BEFORE fetch resolves, and untouched post2 <img> ref is unchanged!
    const heartBtn = post1.querySelector('[data-heart]')
    assert.equal(heartBtn.getAttribute('aria-pressed'), 'false')
    shouldFailLike = true
    host.querySelector('.mom-canvas').dispatch('click', { target: heartBtn })
    assert.equal(heartBtn.getAttribute('aria-pressed'), 'true', 'like must flip synchronously at 0ms')
    assert.equal(host.querySelector('[data-moment="mm2"]'), post2Before, 'keyed reconcile must keep untouched post DOM node')
    assert.equal(host.querySelector('[data-moment="mm2"] .mom-image img'), img2Before, 'keyed reconcile must preserve untouched <img> node')

    // Rejecting like rolls back cleanly
    resolveLike()
    await new Promise((r) => setTimeout(r, 25))
    assert.equal(host.querySelector('[data-moment="mm1"] [data-heart]').getAttribute('aria-pressed'), 'false', 'failed like must roll back')

    // Empty state uses spec-aligned copy (no bare '空')
    moments.openAuthor('nobody')
    assert.equal(host.querySelector('.mom-empty').textContent, '暂无该伙伴的动态')
    moments.dispose()
})

test('UX-18 / UX-19 / UX-21 / UX-22: zero Commons in Ctrl+K, dual-month Calendar title, error-card diag hierarchy, Ctrl+A scope, and 5-page titlebar', async () => {
    setLanguage('zh')
    // UX-18
    const cmds = buildViewCommands({
        tt: (z) => z,
        go: '前往',
        openCalendar() {},
        openTree() {},
        openSettings() {},
    })
    assert.equal(cmds.some((c) => /公共空间|作品橱窗|世界订阅|Commons/i.test(c.title)), false)
    const searchRows = await runUnifiedSearch('deck', {
        searchApi: async () => ({
            ok: true,
            threads: [],
            messages: [],
            calendar: [],
            moments: [],
            partners: [],
            showcase: [{ item_id: 's1', title: 'Legacy Deck' }],
            tasks: [],
        }),
    })
    assert.deepEqual(searchRows, [], 'runUnifiedSearch must omit legacy showcase entries')

    // UX-19: dual-month week title (cross-year, same-year cross-month, same-month)
    assert.equal(formatCalendarTitle('week', new Date(2026, 11, 30), { tt: (z) => z }), '2026年12月 – 2027年1月')
    assert.equal(formatCalendarTitle('week', new Date(2026, 10, 30), { tt: (z) => z }), '2026年11月 – 12月')
    assert.equal(formatCalendarTitle('week', new Date(2027, 0, 14), { tt: (z) => z }), '2027年1月')
    assert.equal(formatCalendarTitle('week', new Date(2026, 11, 30), { tt: (_z, e) => e }), 'Dec 2026 – Jan 2027')
    assert.equal(formatCalendarTitle('week', new Date(2026, 10, 30), { tt: (_z, e) => e }), 'Nov – Dec 2026')
    const appCss = readStatic('app.css')
    const midMedia = appCss.slice(appCss.indexOf('@media (max-width: 1039px)'), appCss.indexOf('@media (max-width: 699px)'))
    assert.doesNotMatch(midMedia, /\.pc-left\s*\{\s*display:\s*none/, '700-1039px must not hide .pc-left via rogue media query')

    // UX-21: problem() places actions before subordinated monospace diagnostic box
    const errHtml = problem({ error: 'raw english diagnostic', fix: '请重试连接', log: '/tmp/host.log' }, { title: '无法连接服务', retry: 'refresh' })
    assert.ok(errHtml.indexOf('class="st-acts"') < errHtml.indexOf('class="st-diag"'), 'actions must appear above technical diagnostic box')

    // UX-22: Ctrl+A scope selects visible .tk-feed and .mom-canvas over hidden .pg-feed
    body.replaceChildren()
    const hiddenPgFeed = new FakeEl('div', { class: 'pg-feed', hidden: '' })
    const tkFeed = new FakeEl('div', { class: 'tk-feed' })
    const bubble = new FakeEl('div', { class: 'tk-bubble' })
    tkFeed.append(bubble)
    body.append(hiddenPgFeed, tkFeed)
    assert.equal(findSelectableScope(bubble), tkFeed)
    assert.equal(findSelectableScope(null), tkFeed)

    body.replaceChildren()
    const momCanvas = new FakeEl('section', { class: 'mom-canvas' })
    const momText = new FakeEl('div', { class: 'mom-text' })
    momCanvas.append(momText)
    body.append(hiddenPgFeed, momCanvas)
    assert.equal(findSelectableScope(momText), momCanvas)
    assert.equal(findSelectableScope(null), momCanvas)

    // UX-22: Windows titlebar File & View menus cover all 5 pages with direct handlers (no querySelector().click())
    const went = []
    const appStub = {
        newChat: () => went.push('newChat'),
        openLocalFolder: () => went.push('openLocalFolder'),
        openSshProject: () => went.push('openSshProject'),
        openSettings: (s) => went.push('settings:' + s),
        shell: { go: (p) => went.push('page:' + p) },
    }
    const fileItems = buildTitleMenuSpec(appStub, 'file').filter((x) => x !== '-')
    const viewItems = buildTitleMenuSpec(appStub, 'view').filter((x) => x !== '-')
    fileItems.forEach((it) => it.run())
    for (const expected of ['消息', '工作区', '日历', '自定义', '动态']) {
        const hit = viewItems.find((it) => it.label === expected)
        assert.ok(hit, `View menu missing ${expected}`)
        hit.run()
    }
    assert.deepEqual(went, [
        'newChat', 'openLocalFolder', 'openSshProject', 'settings:general',
        'page:messages', 'page:work', 'page:calendar', 'page:customize', 'page:moments',
    ])
    const tbSrc = readStatic('js/titlebar.js')
    assert.doesNotMatch(tbSrc, /querySelector\([^)]*\)\.click\(/, 'titlebar.js must not rely on brittle querySelector().click()')
})

test('Design Critic fixes: opaque clip-path .tk-drawer, beside-bubble .tk-qbar, .pal-group eyebrows, active color ring, and light selected thread tint', () => {
    const talkCss = readStatic('talk.css')
    assert.match(talkCss, /\.tk-drawer\s*\{[^}]*isolation:\s*isolate/)
    assert.match(talkCss, /@keyframes tk-drawer-in\s*\{[^}]*clip-path:\s*inset\(0 0 0 100% round var\(--r-lg\)\)/)
    assert.doesNotMatch(talkCss, /@keyframes tk-drawer-(?:in|out)\s*\{[^}]*opacity:\s*0/)
    assert.match(talkCss, /\.tk-content\s*\{[^}]*position:\s*relative/)
    assert.match(talkCss, /\.tk-qbar\s*\{[^}]*left:\s*calc\(100% \+ 8px\)/)
    assert.match(talkCss, /:root\[data-theme="light"\] \.msg-side \.tk-thread\[aria-current=true\]/)

    const appCss = readStatic('app.css')
    assert.match(appCss, /\.pal-group\s*\{[^}]*height:\s*36px/)
    assert.match(appCss, /\.po\s*\{[^}]*height:\s*36px/)
    const palJs = readStatic('js/palette.js')
    assert.match(palJs, /class="pal-group"/)

    const psJs = readStatic('js/partner_studio.js')
    const psCss = readStatic('partner_studio.css')
    assert.match(psJs, /hex\.toLowerCase\(\)\s*===\s*curHex/)
    assert.match(psJs, /customActive/)
    assert.match(psJs, /allImages\.findIndex\(img => opts\[Number\(img\.dataset\.index\)\]\?\.selected\)/)
    assert.match(psCss, /\.ps-options span\s*\{[^}]*background:/)
    assert.match(psCss, /\.ps-inks \[aria-pressed=true\],\s*\.ps-inks input\.is-active/)
})
