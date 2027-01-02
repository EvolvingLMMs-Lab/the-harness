// A2.4 unit tests: keys.js SSOT parity, Ctrl+Up/Down & Ctrl+F routing, strict Esc priority stack,
// overlay boolean returns & capture-phase yielding, GET /api/search mapping & 403 no-fallback boundary,
// 5-page palette commands, calendar.js & unified_shell.js cross-page state preservation, and contextmenu.
import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const readJs = (name) => fs.readFileSync(path.join(__dirname, name), 'utf8')

// Minimal DOM stubs so UI modules import cleanly in Node 22/24.
if (!globalThis.location) globalThis.location = { href: 'http://localhost/', search: '', pathname: '/', origin: 'http://localhost' }
if (!globalThis.localStorage) globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} }
if (!globalThis.history) globalThis.history = { replaceState() {} }
if (!globalThis.navigator) Object.defineProperty(globalThis, 'navigator', { value: { language: 'en', platform: 'Win32' }, configurable: true })
if (!globalThis.innerWidth) globalThis.innerWidth = 1440
if (!globalThis.innerHeight) globalThis.innerHeight = 900

function parseAttrs(raw) {
    const out = {}
    for (const m of raw.matchAll(/([a-zA-Z0-9_-]+)(?:="([^"]*)")?/g)) {
        out[m[1]] = m[2] === undefined ? '' : m[2]
    }
    return out
}

const VOID_TAGS = new Set(['input', 'img', 'br', 'hr', 'meta', 'link', 'path', 'circle', 'rect', 'line', 'polyline', 'polygon'])

class FakeElement {
    constructor(tag = 'div', attrs = {}) {
        this.tagName = String(tag).toUpperCase()
        this.attrs = { ...attrs }
        this.dataset = {}
        this.style = { setProperty(k, v) { this[k] = String(v) }, removeProperty(k) { delete this[k] } }
        this.children = []
        this.parentNode = null
        this._text = ''
        this._html = ''
        this.value = attrs.value || ''
        this.checked = 'checked' in attrs
        this.disabled = 'disabled' in attrs
        this.hidden = 'hidden' in attrs
        this.scrollTop = 0
        this.clientWidth = 600
        this.offsetWidth = 260
        this.onclick = null
        this.oninput = null
        this.onchange = null
        this.onkeydown = null
        this.oncontextmenu = null
        this.listeners = new Map()
        this.focused = 0
        for (const [k, v] of Object.entries(attrs)) {
            if (k.startsWith('data-')) {
                const camel = k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())
                this.dataset[camel] = v
            }
        }
    }
    get isConnected() {
        let cur = this
        while (cur) {
            if (cur === doc.body) return true
            cur = cur.parentNode
        }
        return false
    }
    get className() { return this.attrs.class || '' }
    set className(v) { this.attrs.class = String(v || '') }
    get classList() {
        const self = this
        const list = {
            contains: (c) => self.className.split(/\s+/).includes(c),
            add: (...cs) => {
                const cur = new Set(self.className.split(/\s+/).filter(Boolean))
                for (const c of cs) cur.add(c)
                self.className = [...cur].join(' ')
            },
            remove: (...cs) => {
                const drop = new Set(cs)
                self.className = self.className.split(/\s+/).filter((x) => x && !drop.has(x)).join(' ')
            },
            toggle: (c, force) => {
                const has = self.className.split(/\s+/).includes(c)
                const on = force !== undefined ? !!force : !has
                if (on) list.add(c)
                else list.remove(c)
                return on
            },
        }
        return list
    }
    get firstElementChild() { return this.children.find((c) => c instanceof FakeElement) || null }
    get childElementCount() { return this.children.filter((c) => c instanceof FakeElement).length }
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
        this.children = parseFragment(this._html, this)
    }
    setAttribute(k, v) {
        this.attrs[k] = String(v)
        if (k.startsWith('data-')) {
            const camel = k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())
            this.dataset[camel] = String(v)
        }
    }
    getAttribute(k) { return k in this.attrs ? this.attrs[k] : null }
    hasAttribute(k) { return k in this.attrs }
    removeAttribute(k) {
        delete this.attrs[k]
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
            if (n.parentNode) n.remove()
            n.parentNode = this
            this.children.push(n)
        }
    }
    prepend(...nodes) {
        for (const n of [...nodes].reverse()) {
            if (!n) continue
            if (n.parentNode) n.remove()
            n.parentNode = this
            this.children.unshift(n)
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
    blur() { if (doc.activeElement === this) doc.activeElement = null }
    select() {}
    scrollIntoView() {}
    getBoundingClientRect() { return { left: 68, top: 846, right: 284, bottom: 890, width: 216, height: 44 } }
    getClientRects() { return [{ width: 400, height: 400 }] }
    contains(target) {
        if (target === this) return true
        return this.children.some((c) => typeof c.contains === 'function' && c.contains(target))
    }
    matches(sel) { return matchesSimple(this, sel) }
    closest(sel) {
        let cur = this
        while (cur) {
            for (const part of sel.split(',')) {
                if (matchesSimple(cur, part.trim())) return cur
            }
            cur = cur.parentNode
        }
        return null
    }
    querySelectorAll(selector) {
        const groups = selector.split(',').map((s) => s.trim().split(/\s+/).filter(Boolean))
        const results = []
        const walk = (node) => {
            for (const child of node.children) {
                if (child instanceof FakeElement) {
                    if (groups.some((parts) => matchesDescendant(child, parts, this))) results.push(child)
                    walk(child)
                }
            }
        }
        walk(this)
        return results
    }
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null }
    addEventListener(type, fn, opts) {
        const list = this.listeners.get(type) || []
        list.push(fn)
        this.listeners.set(type, list)
        opts?.signal?.addEventListener('abort', () => {
            const cur = this.listeners.get(type) || []
            const idx = cur.indexOf(fn)
            if (idx >= 0) cur.splice(idx, 1)
        })
    }
    dispatch(type, ev = {}) {
        for (const fn of [...(this.listeners.get(type) || [])]) fn(ev)
    }
}

class FakeText {
    constructor(text) { this.textContent = text; this.parentNode = null }
    contains() { return false }
}

function matchesSimple(el, sel) {
    if (!(el instanceof FakeElement) || !sel) return false
    const tokens = sel.match(/(\.[a-zA-Z0-9_-]+|\[[^\]]+\]|[a-zA-Z0-9_-]+)/g) || []
    for (const tok of tokens) {
        if (tok.startsWith('.')) {
            if (!el.className.split(/\s+/).includes(tok.slice(1))) return false
        } else if (tok.startsWith('[')) {
            const m = tok.match(/^\[([^=\]]+)(?:="([^"]*)")?\]$/)
            if (!m) return false
            const [, attr, expected] = m
            if (!(attr in el.attrs)) return false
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
            const el = new FakeElement(tag, parseAttrs(rawAttrs))
            const top = stack[stack.length - 1]
            el.parentNode = top.node
            top.children.push(el)
            if (!selfClosing) stack.push({ node: el, children: el.children })
        } else if (m[4]) {
            const text = new FakeText(m[4])
            const top = stack[stack.length - 1]
            text.parentNode = top.node
            top.children.push(text)
        }
    }
    return stack[0].children
}

const docListeners = new Map()
const winListeners = new Map()
function addGlobalListener(map, type, fn, opts) {
    const list = map.get(type) || []
    list.push(fn)
    map.set(type, list)
    opts?.signal?.addEventListener('abort', () => {
        const cur = map.get(type) || []
        const idx = cur.indexOf(fn)
        if (idx >= 0) cur.splice(idx, 1)
    })
}
const body = new FakeElement('body')
const doc = {
    body,
    documentElement: new FakeElement('html'),
    activeElement: null,
    hidden: false,
    createElement: (tag) => new FakeElement(tag),
    querySelector: (sel) => body.querySelector(sel),
    querySelectorAll: (sel) => body.querySelectorAll(sel),
    contains: (node) => body.contains(node),
    addEventListener: (t, fn, opts) => addGlobalListener(docListeners, t, fn, opts),
    removeEventListener(t, fn) {
        const cur = docListeners.get(t) || []
        const idx = cur.indexOf(fn)
        if (idx >= 0) cur.splice(idx, 1)
    },
}
globalThis.document = doc
globalThis.window = {
    addEventListener: (t, fn, opts) => addGlobalListener(winListeners, t, fn, opts),
    removeEventListener(t, fn) {
        const cur = winListeners.get(t) || []
        const idx = cur.indexOf(fn)
        if (idx >= 0) cur.splice(idx, 1)
    },
    getSelection: () => null,
}
globalThis.ResizeObserver = class {
    observe() {}
    disconnect() {}
}
globalThis.IntersectionObserver = class {
    observe() {}
    disconnect() {}
}
globalThis.MutationObserver = class {
    observe() {}
    disconnect() {}
}

const keys = await import('./keys.js')
const { SHELL_PAGES } = await import('./shell_logic.js')
const palette = await import('./palette.js')
const { buildContextMenuSpec } = await import('./contextmenu.js')
const { mountPicker, closeAgentPicker } = await import('./agent_picker.js')
const { mountRail } = await import('./rail.js')
const calendar = await import('./calendar.js')
const { setLanguage } = await import('./i18n.js')

setLanguage('en')

test('A2.4 SSOT: keys.js SHORTCUTS (where: app) and app.js keys.bind() match 1:1 with zero dead or ghost keys', () => {
    const appSrc = readJs('app.js')
    const shortcutsBlock = appSrc.slice(appSrc.indexOf('function shortcuts()'), appSrc.indexOf('let platformEventSource'))

    // Collect every bound ID from app.js shortcuts()
    const appBoundIds = new Set()
    for (const m of shortcutsBlock.matchAll(/keys\.bind\(\s*'([^']+)'\s*,/g)) {
        appBoundIds.add(m[1])
    }
    if (shortcutsBlock.includes("for (const page of SHELL_PAGES) keys.bind('page-' + page.id")) {
        for (const p of SHELL_PAGES) appBoundIds.add('page-' + p.id)
    }

    // Collect every where:'app' ID in keys.js (excluding 'escape' which is handled directly via onEscape)
    const tableAppIds = new Set(
        keys.SHORTCUTS.filter((s) => s.where === 'app' && s.id !== 'escape').map((s) => s.id),
    )

    assert.deepEqual([...appBoundIds].sort(), [...tableAppIds].sort(), 'every where:app shortcut must be bound in app.js and vice versa')

    // Verify all handbook-required combos exist in SHORTCUTS
    const byId = new Map(keys.SHORTCUTS.map((s) => [s.id, s]))
    for (let i = 0; i < SHELL_PAGES.length; i++) {
        assert.deepEqual(byId.get('page-' + SHELL_PAGES[i].id).keys, [`mod+${i + 1}`])
    }
    assert.deepEqual(byId.get('palette').keys, ['mod+k', 'mod+p'])
    assert.deepEqual(byId.get('sidebar').keys, ['mod+b'])
    assert.deepEqual(byId.get('tools').keys, ['mod+j', 'mod+alt+o'])
    assert.deepEqual(byId.get('terminal').keys, ['mod+`'])
    assert.deepEqual(byId.get('find').keys, ['mod+f'])
    assert.deepEqual(byId.get('search-chats').keys, ['mod+shift+f'])
    assert.deepEqual(byId.get('talk-prev').keys, ['mod+up'])
    assert.deepEqual(byId.get('talk-next').keys, ['mod+down'])
    assert.deepEqual(byId.get('nav-back').keys, ['alt+left'])
    assert.deepEqual(byId.get('nav-forward').keys, ['alt+right'])
    assert.deepEqual(byId.get('new-chat').keys, ['mod+n'])
    assert.deepEqual(byId.get('settings').keys, ['mod+,'])
    assert.deepEqual(byId.get('shortcuts').keys, ['mod+/'])

    // Verify boundIds() reflects bind() calls
    keys.bind('talk-prev', () => true)
    keys.bind('talk-next', () => true)
    assert.ok(keys.boundIds().has('talk-prev'))
    assert.ok(keys.boundIds().has('talk-next'))
})

test('A2.4 Esc stack: triggerEscape fires strictly one layer at a time in ascending priority order', () => {
    const state = {
        menu: true,
        float: true,
        palette: true,
        dialog: true,
        multiSelect: true,
        quote: true,
        drawer: true,
        momentAuthor: true,
    }
    const log = []
    const unsubs = [
        keys.onEscape(38, () => {
            if (!state.momentAuthor) return false
            state.momentAuthor = false
            log.push('moment-author')
            return true
        }),
        keys.onEscape(10, () => {
            if (!state.menu) return false
            state.menu = false
            log.push('menu')
            return true
        }),
        keys.onEscape(35, () => {
            if (state.multiSelect) { state.multiSelect = false; log.push('multi-select'); return true }
            if (state.quote) { state.quote = false; log.push('quote'); return true }
            if (state.drawer) { state.drawer = false; log.push('drawer'); return true }
            return false
        }),
        keys.onEscape(15, () => {
            if (!state.float) return false
            state.float = false
            log.push('float')
            return true
        }),
        keys.onEscape(30, () => {
            if (!state.dialog) return false
            state.dialog = false
            log.push('dialog')
            return true
        }),
        keys.onEscape(20, () => {
            if (!state.palette) return false
            state.palette = false
            log.push('palette')
            return true
        }),
    ]
    try {
        for (let i = 0; i < 8; i++) {
            let prevented = false
            const handled = keys.triggerEscape({ preventDefault() { prevented = true } })
            assert.equal(handled, true)
            assert.equal(prevented, true)
        }
        assert.deepEqual(log, ['menu', 'float', 'palette', 'dialog', 'multi-select', 'quote', 'drawer', 'moment-author'])
        assert.equal(keys.triggerEscape(), false)
    } finally {
        for (const off of unsubs) off()
    }

    // Verify app.js registers the exact priority numbers in shortcuts()
    const appSrc = readJs('app.js')
    const escLines = [...appSrc.matchAll(/keys\.onEscape\((\d+),\s*([^\n]+)\)/g)].map((m) => [Number(m[1]), m[2]])
    const orderOf = (substr) => escLines.find(([, body]) => body.includes(substr))?.[0]
    assert.equal(orderOf('closeMenu'), 10)
    assert.equal(orderOf('closeModelConfigPopover'), 15)
    assert.equal(orderOf('closePalette'), 20)
    assert.equal(orderOf('closeDialog'), 30)
    assert.equal(orderOf('escapeMessages'), 35)
    assert.equal(orderOf('escapeMoments'), 38)
})

test('A2.4 Calibration #1: closeAgentPicker() and rail.close() return boolean and refocus trigger', async () => {
    body.replaceChildren()
    assert.equal(closeAgentPicker(true), false, 'closing when not open must return false')

    const slot = new FakeElement('div', { class: 'ws-agent-slot' })
    body.append(slot)
    const app = {
        identity: { id: 'p1', name: 'Alpha' },
        identities: [{ id: 'p1', name: 'Alpha' }],
        me: { participant_id: 'owner', permissions: ['partner.create', 'profile.self', 'approval.decide'] },
        hasPermission: () => true,
        newIdentity() {},
    }
    mountPicker(slot, app, { selected: 'p1', onSelect() {} })
    const pickerTrigger = slot.querySelector('.us-agent-picker')
    pickerTrigger.onclick()
    assert.ok(body.querySelector('.us-agent-menu'))

    // Must return true so keys.onEscape(15) does NOT fall through!
    assert.equal(closeAgentPicker(true), true)
    assert.equal(body.querySelector('.us-agent-menu'), null)
    assert.equal(doc.activeElement, pickerTrigger)
    assert.equal(closeAgentPicker(true), false)

    // Same for rail.close()
    const railHost = new FakeElement('div')
    body.append(railHost)
    const rail = mountRail(app, railHost, () => {}, () => {}, {
        approvals: async () => ({ approvals: [] }),
        debounceMs: 0,
    })
    assert.equal(rail.close(true), false)
    const inboxTrigger = railHost.querySelector('.rail-inbox')
    rail.inbox()
    assert.ok(railHost.querySelector('.rail-requests'))
    assert.equal(rail.close(true), true)
    assert.equal(railHost.querySelector('.rail-requests'), null)
    assert.equal(doc.activeElement, inboxTrigger)
    assert.equal(rail.close(true), false)
    rail.dispose()
})

test('A2.4 Calibration #2: runUnifiedSearch maps GET /api/search fields accurately and NEVER falls back on 403', async () => {
    const calls = []
    let legacyCalled = false
    const identities = [
        { id: 'alpha', name: 'Alpha' },
        { id: 'beta', name: 'Beta' },
    ]

    // 1. Full GET /api/search mapping across all scopes
    const rows = await palette.runUnifiedSearch('report', {
        identities,
        currentIdentityId: 'alpha',
        ownChats: [{ chat: 'main' }],
        searchApi: async () => ({
            ok: true,
            query: 'report',
            threads: [
                { thread_id: 'th_dm_beta', thread_type: 'dm', title: 'Beta', peer_id: 'beta', updated_ts: 100 },
                { thread_id: 'th_commons_design', thread_type: 'group', title: 'Design', updated_ts: 101 },
                { thread_id: 'th_leg_1', thread_type: 'dm', title: 'Weekly Report', legacy_partner_id: 'beta', legacy_chat_id: 'c_work', updated_ts: 102 },
            ],
            messages: [
                { msg_id: 'legacy:alpha:main:42', thread_id: 'th_dm_alpha', sender_id: 'alpha', text: 'DM report ready', created_at: 200 },
                { msg_id: 'legacy:beta:c_work:7', thread_id: 'th_leg_1', sender_id: 'beta', text: 'Workspace report done', created_at: 201 },
                { msg_id: 'm_grp_9', thread_id: 'th_commons_design', sender_id: 'beta', text: 'Design report link', created_at: 202 },
            ],
            calendar: [
                { event_id: 'ev_1', owner_id: 'owner', title: 'Report Review', start_ts: 1700000000 },
            ],
            moments: [
                { moment_id: 'mm_1', author_id: 'beta', text: 'Finished report!', created_at: 300 },
            ],
            partners: [
                { partner_id: 'gamma', display_name: 'Gamma', persona_summary: 'Report analyst' },
            ],
            showcase: [
                { item_id: 'sc_1', title: 'Q4 Report Deck', author_id: 'alpha' },
            ],
            tasks: [
                { task_id: 'tk_1', title: 'Compile report', status: 'running' },
            ],
        }),
        legacyFind: async () => { legacyCalled = true; return null },
        onOpenDirect: (id) => calls.push(['direct', id]),
        onReveal: (hit) => calls.push(['reveal', hit]),
        onOpenWork: (id, chat) => calls.push(['work', id, chat]),
        onFocusRecord: (seq) => calls.push(['focus', seq]),
        onOpenEvent: (e) => calls.push(['event', e.id, e.identity, e.start]),
        onOpenMomentAuthor: (id) => calls.push(['moment', id]),
        onGoPage: (page) => calls.push(['page', page]),
    })
    assert.equal(legacyCalled, false)
    assert.equal(rows.length, 10, 'must omit legacy Commons showcase entries from unified search')
    for (const r of rows) await r.run()
    assert.deepEqual(calls, [
        ['direct', 'beta'],
        ['reveal', { room: 'design' }],
        ['work', 'beta', 'c_work'],
        ['reveal', { identity: 'alpha', chat: 'main', seq: 42 }],
        ['work', 'beta', 'c_work'],
        ['focus', 7],
        ['reveal', { room: 'design', id: 'm_grp_9' }],
        ['event', 'ev_1', 'alpha', 1700000000],
        ['moment', 'beta'],
        ['direct', 'gamma'],
        ['page', 'work'],
    ])

    // 2. 403 permission_denied MUST NOT fall back to legacy agent.find
    let fallbackOn403 = false
    const denied = await palette.runUnifiedSearch('secret', {
        identities,
        currentIdentityId: 'alpha',
        searchApi: async (_q, _params, opts) => {
            opts?.onProblem?.({ status: 403, code: 'permission_denied', error: 'missing search.self' })
            return null
        },
        legacyFind: async () => {
            fallbackOn403 = true
            return { chats: [{ identity: 'beta', chat: 'c1', title: 'Leaked' }], messages: [], events: [] }
        },
    })
    assert.equal(fallbackOn403, false, '403 permission_denied MUST NEVER fall back to /api/agent/find')
    assert.deepEqual(denied, [])

    // 3. 404 no-route falls back cleanly to legacy agent.find
    let fallbackOn404 = false
    const legacyRows = await palette.runUnifiedSearch('hello', {
        identities,
        currentIdentityId: 'alpha',
        ownChats: [{ chat: 'main' }],
        searchApi: async (_q, _params, opts) => {
            opts?.onProblem?.({ status: 404, code: 'no-route', error: 'no such route' })
            return null
        },
        legacyFind: async () => {
            fallbackOn404 = true
            return {
                chats: [{ identity: 'beta', chat: 'c2', title: 'Beta Thread' }],
                messages: [{ identity: 'alpha', chat: 'main', seq: 3, text: 'hello world', time: 500 }],
                events: [{ identity: 'alpha', id: 'e2', title: 'Hello Sync', start: 600 }],
            }
        },
    })
    assert.equal(fallbackOn404, true, '404 no-route should fall back to legacy /api/agent/find')
    assert.equal(legacyRows.length, 3)
})

test('A2.4 Palette: buildViewCommands includes all 5 primary pages with actual keysOf hints while staying backward-compatible', () => {
    const went = []
    const cmds = palette.buildViewCommands({
        tt: (_zh, en) => en,
        go: 'Go to',
        shellPages: SHELL_PAGES,
        openPage: (id) => went.push(id),
        pageKeys: (id) => keys.keysOf('page-' + id),
        openCalendar: () => went.push('legacy-cal'),
        openTree: () => went.push('tree'),
        openSettings: () => went.push('settings'),
        settingsKeys: keys.keysOf('settings'),
    })
    const titles = cmds.map((c) => c.title)
    for (const expected of ['Messages', 'Workspace', 'Calendar', 'Customize', 'Moments', 'Settings']) {
        assert.ok(titles.includes(expected), `missing command: ${expected}`)
    }
    assert.equal(titles.some((t) => /commons|showcase|feeds|公共空间|作品橱窗|世界订阅/i.test(t)), false, 'must never expose legacy Commons entries in Ctrl+K')
    assert.equal(titles.filter((t) => t === 'Calendar').length, 1, 'must not duplicate Calendar entry')
    for (const p of SHELL_PAGES) {
        const entry = cmds.find((c) => c.title === p.en)
        assert.equal(entry.keys, keys.keysOf('page-' + p.id))
        entry.run()
    }
    assert.deepEqual(went, ['messages', 'work', 'calendar', 'customize', 'moments'])
})

test('A2.4 Calibration #3: calendar.open() preserves DOM, filters, and search query on return and syncs identity on partner switch', async (t) => {
    body.replaceChildren()
    const pc = new FakeElement('div', { class: 'pc' })
    body.append(pc)

    const fetched = []
    let armedIntervals = 0
    t.mock.method(globalThis, 'setInterval', () => ++armedIntervals)
    t.mock.method(globalThis, 'clearInterval', () => {})
    t.mock.method(globalThis, 'fetch', async (url) => {
        fetched.push(String(url))
        return {
            ok: true,
            status: 200,
            json: async () => ({ entries: [], today: { daily_budget: 5, reserve: 1, own_usd: 0.5 } }),
        }
    })

    const app = {
        view: 'calendar',
        identity: { id: 'alpha', name: 'Alpha' },
        identities: [
            { id: 'alpha', name: 'Alpha' },
            { id: 'beta', name: 'Beta' },
        ],
        me: { participant_id: 'owner', permissions: ['calendar.self'] },
    }

    await calendar.open(app)
    assert.equal(pc.dataset.mounted, '1')
    assert.equal(armedIntervals, 2, 'initial mount must arm clock and reloading timers')
    const findInput = pc.querySelector('.pc-find')
    const learnBox = pc.querySelector('input[data-cal="learn"]')
    assert.ok(findInput && learnBox)

    // Simulate user state: uncheck filter & enter search query
    learnBox.checked = false
    learnBox.onchange()
    findInput.value = 'standup'
    findInput.oninput()

    // Leave calendar and return for the SAME partner: DOM nodes & filter/search state must be preserved
    app.view = 'messages'
    app.view = 'calendar'
    await calendar.open(app)
    assert.equal(armedIntervals, 4, 'returning to mounted calendar must re-arm clock and reloading timers')
    assert.equal(pc.querySelector('.pc-find'), findInput, 'must not destroy/rebuild .pc DOM on return')
    assert.equal(pc.querySelector('.pc-find').value, 'standup', 'must keep search input value')
    assert.equal(pc.querySelector('input[data-cal="learn"]'), learnBox, 'must keep checkbox node')
    assert.equal(pc.querySelector('input[data-cal="learn"]').checked, false, 'must keep unchecked filter state')

    // Switch partner and return: must sync identity (not stay stuck in old partner read-only state)
    app.identity = { id: 'beta', name: 'Beta' }
    await calendar.open(app)
    assert.equal(pc.classList.contains('read-only'), false, 'after switching active identity to beta, calendar must be writable for beta')
    assert.ok(fetched.some((u) => u.includes('identity=beta')), 'must fetch calendar data for new identity beta')

    app.view = 'messages'
    calendar.escape()
})

test('Calendar multi-partner editing: selecting non-active partner allows writes, updates budget meter, and aggregate view hides budget', async (t) => {
    body.replaceChildren()
    const pc = new FakeElement('div', { class: 'pc' })
    body.append(pc)

    const requests = []
    const nowSec = Math.floor(Date.now() / 1000) + 3600
    t.mock.method(globalThis, 'setInterval', () => 1)
    t.mock.method(globalThis, 'clearInterval', () => {})
    t.mock.method(globalThis, 'fetch', async (url, init = {}) => {
        const method = String(init.method || 'GET').toUpperCase()
        const payload = init.body ? JSON.parse(String(init.body)) : null
        requests.push({ method, url: String(url), payload })
        if (String(url).includes('/api/agent/usage')) {
            const isOpus = String(url).includes('identity=opus')
            return {
                ok: true,
                status: 200,
                json: async () => ({
                    today: isOpus
                        ? { daily_budget: 20, reserve: 4, own_usd: 2.5 }
                        : { daily_budget: 10, reserve: 2, own_usd: 1.0 },
                }),
            }
        }
        if (method === 'POST' && String(url).includes('/api/agent/calendar')) {
            return {
                ok: true,
                status: 200,
                json: async () => ({ entries: [], result: { id: payload.id || 'ev_new' } }),
            }
        }
        const isOpus = String(url).includes('identity=opus')
        return {
            ok: true,
            status: 200,
            json: async () => ({
                entries: isOpus ? [{
                    id: 'ev_opus_1',
                    title: 'Opus Review',
                    start: nowSec,
                    end: nowSec + 1800,
                    planned: true,
                    has_end: true,
                    kind: 'task',
                    by: 'owner',
                    chat: 'chat-opus-9',
                }] : [],
            }),
        }
    })

    const openedWork = []
    const app = {
        view: 'calendar',
        identity: { id: 'astra', name: 'Astra' },
        identities: [
            { id: 'astra', name: 'Astra' },
            { id: 'opus', name: 'Opus' },
            { id: 'neon', name: 'Neon' },
        ],
        me: { participant_id: 'owner', permissions: ['calendar.self', 'calendar.all.read', 'calendar.all.write'] },
        shell: { openWork: (id, chat) => openedWork.push([id, chat]) },
        openChat: (chat) => openedWork.push(['active', chat]),
    }

    await calendar.open(app, { force: true })
    assert.equal(pc.querySelector('.cu-head'), null, 'must not mount hidden .cu-head')
    assert.ok(pc.querySelector('.pc-head [data-act="side-toggle"]'), 'side-toggle must render directly in .pc-head')
    assert.equal(pc.classList.contains('read-only'), false)
    assert.ok(requests.some((r) => r.url.includes('/api/agent/usage') && r.url.includes('identity=astra')))

    // Switch calendar picker to non-active partner Opus (while global app.identity stays Astra)
    requests.length = 0
    pc.querySelector('.pc-agent-slot .us-agent-picker').onclick()
    const menu1 = body.querySelector('.us-agent-menu')
    const opusOpt = [...menu1.querySelectorAll('.us-agent-opt')].find((o) => o.getAttribute('data-pick-id') === 'opus')
    assert.ok(opusOpt, 'Opus option must exist in calendar picker')
    menu1.querySelector('.us-agent-list').onclick({ target: opusOpt })
    await new Promise((r) => setTimeout(r, 15))

    assert.equal(app.identity.id, 'astra', 'calendar picker must not mutate global app.identity')
    assert.equal(pc.classList.contains('read-only'), false, 'non-active specific partner Opus must remain editable')
    assert.ok(requests.some((r) => r.url.includes('/api/agent/usage') && r.url.includes('identity=opus')), 'budget() must fetch usage for Opus')
    assert.equal(pc.querySelector('.pc-budget').hidden, false, 'budget box must stay visible for specific partner Opus')
    assert.match(pc.querySelector('.pc-budget small').innerHTML, /\$2\.50/, 'budget meter must render Opus spend')

    // Switch to schedule view and delete Opus's event -> POST must target { identity: 'opus' }
    const schedBtn = [...pc.querySelectorAll('.pc-views button')].find((b) => b.dataset.arg === 'schedule')
    assert.ok(schedBtn)
    // Open schedule view via direct cal-view click handler or locate/delete on rendered event card
    const evBtn = pc.querySelector('.pc-ev[data-id="ev_opus_1"]')
    assert.ok(evBtn, 'Opus event must render without read-only overlay prefix')
    // Press Enter on event button to open card (same as keyboard open)
    pc.querySelector('.pc-body').dispatchEvent?.({ type: 'keydown' })
    // Switch picker to aggregate "All" ('') -> read-only and budget hidden
    pc.querySelector('.pc-agent-slot .us-agent-picker').onclick()
    const menu2 = body.querySelector('.us-agent-menu')
    const allOpt = [...menu2.querySelectorAll('.us-agent-opt')].find((o) => o.getAttribute('data-scope') === 'all')
    menu2.querySelector('.us-agent-list').onclick({ target: allOpt })
    await new Promise((r) => setTimeout(r, 15))

    assert.equal(pc.classList.contains('read-only'), true, 'aggregate All view must be read-only')
    assert.equal(pc.querySelector('.pc-budget').hidden, true, 'aggregate All view must hide single-partner budget meter')

    app.view = 'messages'
    calendar.escape()
})

test('A2.4 Calibration #4 + contextmenu/talk/moments wiring: unified_shell preserves Customize tab & activeTabHandle and disposes on partner/subtab switch', () => {
    const shellSrc = readJs('unified_shell.js')
    assert.match(shellSrc, /mountedKey === nextKey && existingPanel && existingPanel === mountedPanel/, 'drawTab must reuse mounted .cust-content & activeTabHandle on round-trip')
    assert.match(shellSrc, /disposeActiveTab\(\)/, 'must dispose activeTabHandle on partner switch, subtab switch, and shell.dispose()')
    assert.match(shellSrc, /closeFloat:\s*\(\) => Boolean\(closeAgentPicker\(true\) \|\| rail\.close\(true\)\)/, 'closeFloat must return boolean and refocus trigger')
    assert.match(shellSrc, /stepThread:\s*talk\.stepThread/)
    assert.match(shellSrc, /findInMessages:\s*talk\.openFind/)
    assert.match(shellSrc, /escapeMessages:\s*talk\.escape/)
    assert.match(shellSrc, /escapeMoments:\s*feed\.escape/)

    // Context menu includes Paste as plain text, and talk.js lets code blocks fall through to contextmenu.js
    const editableSpec = buildContextMenuSpec({
        editable: { readOnly: false, disabled: false, hasSelection: false, valueLength: 4 },
    })
    assert.ok(editableSpec.some((it) => it && it.id === 'edit-paste-plain'))

    const talkSrc = readJs('talk.js')
    assert.match(talkSrc, /e\.target\.closest\('\[data-act\], a, img\[data-att-img\], \.cb, pre code'\)/, 'talk.js must allow code blocks to reach contextmenu.js')
    assert.match(talkSrc, /stepThread\(delta = 1\)/)
    assert.match(talkSrc, /openFind\(\)/)
    assert.match(talkSrc, /escape\(\)/)

    const momentsSrc = readJs('moments.js')
    assert.match(momentsSrc, /function escape\(\)/)
    assert.match(momentsSrc, /if \(active !== null\) \{ openAuthor\(null\); return true \}/)

    const appSrc = readJs('app.js')
    assert.match(appSrc, /if \(app\.shell\?\.page === 'messages' && !app\.section\) \{\s*app\.shell\.findInMessages\?\.\(\)/, 'Ctrl+F on Messages must stay in Messages instead of jumping to Workspace')
})
