// A2.2 AgentPicker unit tests: 60+ partners search/perf, keyboard navigation, scrollIntoView,
// partner.create permission gating, calendar scope mode, and calendarScope(meId).
import { test } from 'node:test'
import assert from 'node:assert/strict'

function parseAttrs(raw) {
    const out = {}
    for (const m of raw.matchAll(/([a-zA-Z0-9_-]+)(?:="([^"]*)")?/g)) {
        out[m[1]] = m[2] === undefined ? '' : m[2]
    }
    return out
}

const VOID_TAGS = new Set(['input', 'img', 'br', 'hr', 'meta', 'link', 'path', 'circle', 'rect', 'line', 'polyline', 'polygon'])

class FakeElement {
    constructor(tag, attrs = {}) {
        this.tagName = String(tag).toUpperCase()
        this.attrs = { ...attrs }
        this.dataset = {}
        this.style = {}
        this.children = []
        this.parentNode = null
        this._text = ''
        this._html = ''
        this.value = attrs.value || ''
        this.onclick = null
        this.oninput = null
        this.offsetWidth = 260
        this.focusedCount = 0
        this.scrolledOpts = []
        for (const [k, v] of Object.entries(attrs)) {
            if (k.startsWith('data-')) {
                const camel = k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())
                this.dataset[camel] = v
            }
        }
    }
    get className() { return this.attrs.class || '' }
    set className(v) { this.attrs.class = String(v || '') }
    get firstElementChild() { return this.children.find((c) => c instanceof FakeElement) || null }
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
    append(...nodes) {
        for (const n of nodes) {
            if (!n) continue
            n.parentNode = this
            this.children.push(n)
        }
    }
    remove() {
        if (!this.parentNode) return
        const idx = this.parentNode.children.indexOf(this)
        if (idx >= 0) this.parentNode.children.splice(idx, 1)
        this.parentNode = null
    }
    focus() {
        this.focusedCount += 1
        focusedElement = this
    }
    scrollIntoView(opts) {
        this.scrolledOpts.push(opts)
    }
    getBoundingClientRect() {
        return { left: 68, top: 846, right: 284, bottom: 890, width: 216, height: 44 }
    }
    contains(target) {
        if (target === this) return true
        return this.children.some((c) => typeof c.contains === 'function' && c.contains(target))
    }
    closest(sel) {
        let cur = this
        while (cur) {
            if (matchesSimple(cur, sel)) return cur
            cur = cur.parentNode
        }
        return null
    }
    querySelectorAll(selector) {
        const parts = selector.trim().split(/\s+/)
        const results = []
        const walk = (node) => {
            for (const child of node.children) {
                if (child instanceof FakeElement) {
                    if (matchesDescendant(child, parts, this)) results.push(child)
                    walk(child)
                }
            }
        }
        walk(this)
        return results
    }
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null }
}

class FakeText {
    constructor(text) { this.textContent = text; this.parentNode = null }
    contains() { return false }
}

function matchesSimple(el, sel) {
    if (!(el instanceof FakeElement)) return false
    const tagMatch = sel.match(/^([a-zA-Z0-9]+)/)
    if (tagMatch && el.tagName !== tagMatch[1].toUpperCase()) return false
    for (const m of sel.matchAll(/\.([a-zA-Z0-9_-]+)/g)) {
        if (!el.className.split(/\s+/).includes(m[1])) return false
    }
    for (const m of sel.matchAll(/\[([a-zA-Z0-9_-]+)(?:="([^"]*)")?\]/g)) {
        const val = el.getAttribute(m[1])
        if (val === null) return false
        if (m[2] !== undefined && val !== m[2]) return false
    }
    return true
}

function matchesDescendant(el, parts, root) {
    if (!matchesSimple(el, parts[parts.length - 1])) return false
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
            if (top.node !== parent) top.node.children.push(el)
            if (!selfClosing) stack.push({ node: el, children: el.children })
        } else if (m[4]) {
            const text = new FakeText(m[4])
            const top = stack[stack.length - 1]
            text.parentNode = top.node
            top.children.push(text)
            if (top.node !== parent) top.node.children.push(text)
        }
    }
    return stack[0].children
}

let focusedElement = null
const docListeners = new Map()
const winListeners = new Map()

function addListener(map, type, fn, opts) {
    const list = map.get(type) || []
    list.push(fn)
    map.set(type, list)
    opts?.signal?.addEventListener('abort', () => {
        const cur = map.get(type) || []
        const idx = cur.indexOf(fn)
        if (idx >= 0) cur.splice(idx, 1)
    })
}

function emit(map, type, ev) {
    for (const fn of [...(map.get(type) || [])]) fn(ev)
}

const body = new FakeElement('body')
globalThis.innerWidth = 1440
globalThis.innerHeight = 900
globalThis.location = { href: 'http://localhost/', search: '', pathname: '/', origin: 'http://localhost' }
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} }
globalThis.window = {
    addEventListener: (t, fn, opts) => addListener(winListeners, t, fn, opts),
    removeEventListener() {},
}
globalThis.document = {
    documentElement: { lang: 'zh', dataset: { theme: 'dark' } },
    body,
    createElement: (tag) => new FakeElement(tag),
    querySelectorAll: (sel) => body.querySelectorAll(sel),
    querySelector: (sel) => body.querySelector(sel),
    addEventListener: (t, fn, opts) => addListener(docListeners, t, fn, opts),
    contains: (node) => body.contains(node),
}

const { mountPicker, closeAgentPicker } = await import('./agent_picker.js')
const { calendarScope } = await import('./shell_logic.js')

function makeRoster(count = 60) {
    const roles = ['Researcher', 'Coder', 'Designer', 'Reviewer', 'Planner']
    const statuses = ['Online', 'Focus', 'Idle', 'Busy']
    return Array.from({ length: count }, (_, idx) => ({
        id: `partner-${String(idx + 1).padStart(2, '0')}`,
        name: idx === 41 ? 'Starlight Architect' : `Partner ${idx + 1}`,
        role: roles[idx % roles.length],
        persona: idx === 41 ? 'Distributed systems mentor' : `Specialist ${idx + 1}`,
        status: statuses[idx % statuses.length],
        model_provider: 'anthropic',
        model: idx === 55 ? 'claude-opus-4-6' : 'claude-sonnet-4-6',
    }))
}

function makeApp(identities, perms = ['partner.create']) {
    let created = 0
    return {
        identity: identities[0],
        identities,
        me: { participant_id: 'owner', permissions: perms },
        hasPermission: (p) => perms.includes(p),
        newIdentity: () => { created += 1 },
        get createdCount() { return created },
    }
}

test('A2.2: AgentPicker searches 60+ partners accurately and supports ArrowUp/Down/Home/End/Enter/Escape + scrollIntoView', () => {
    body.children = []
    closeAgentPicker()
    const roster = makeRoster(60)
    const app = makeApp(roster, ['partner.create'])
    const slot = new FakeElement('div', { class: 'ws-agent-slot' })
    body.append(slot)

    let selectedId = null
    mountPicker(slot, app, { selected: roster[0].id, onSelect: (id) => { selectedId = id } })

    const trigger = slot.querySelector('.us-agent-picker')
    assert.ok(trigger)
    trigger.onclick()

    const pop = body.querySelector('.us-agent-menu')
    assert.ok(pop, 'popover must mount via overlayHost()')
    assert.equal(trigger.getAttribute('aria-expanded'), 'true')
    assert.equal(pop.style.bottom, '60px', 'popover bottom edge must anchor 6px above trigger top (900 - 846 + 6)')

    const input = pop.querySelector('.us-agent-search')
    const list = pop.querySelector('.us-agent-list')
    assert.equal(focusedElement, input, 'search input must auto-focus on open')
    assert.equal(list.querySelectorAll('button').length, 60)

    // Search across 60 partners by name/persona/id/model — verify accuracy and speed
    const t0 = performance.now()
    input.value = 'starlight mentor'
    input.oninput()
    assert.equal(list.querySelectorAll('button').length, 1)
    assert.equal(list.querySelector('button').getAttribute('data-pick-id'), 'partner-42')

    input.value = 'partner-56 opus'
    input.oninput()
    assert.equal(list.querySelectorAll('button').length, 1)
    assert.equal(list.querySelector('button').getAttribute('data-pick-id'), 'partner-56')

    input.value = 'nonexistent-xyz'
    input.oninput()
    assert.equal(list.querySelectorAll('button').length, 0)
    assert.ok(list.querySelector('.us-agent-empty'))

    // Empty query fast path restores all 60 partners
    input.value = ''
    input.oninput()
    const elapsed = performance.now() - t0
    assert.equal(list.querySelectorAll('button').length, 60)
    assert.ok(elapsed < 200, `60-partner search cycle took ${elapsed.toFixed(1)}ms`)

    // Keyboard navigation: ArrowDown -> first item, End -> last item, Home -> first item, scrollIntoView called
    const opts = list.querySelectorAll('button')
    emit(winListeners, 'keydown', { key: 'ArrowDown', target: input, preventDefault() {}, stopPropagation() {} })
    assert.equal(focusedElement, opts[0])
    assert.deepEqual(opts[0].scrolledOpts[0], { block: 'nearest' })

    emit(winListeners, 'keydown', { key: 'End', target: opts[0], preventDefault() {}, stopPropagation() {} })
    assert.equal(focusedElement, opts[59])
    assert.deepEqual(opts[59].scrolledOpts[0], { block: 'nearest' })

    emit(winListeners, 'keydown', { key: 'Home', target: opts[59], preventDefault() {}, stopPropagation() {} })
    assert.equal(focusedElement, opts[0])

    // Escape closes popover and returns focus to trigger
    emit(winListeners, 'keydown', { key: 'Escape', target: opts[0], preventDefault() {}, stopPropagation() {} })
    assert.equal(body.querySelector('.us-agent-menu'), null)
    assert.equal(trigger.getAttribute('aria-expanded'), 'false')
    assert.equal(focusedElement, trigger)

    // Re-open, filter to partner-42, press Enter from input -> selects partner-42
    trigger.onclick()
    const pop2 = body.querySelector('.us-agent-menu')
    const input2 = pop2.querySelector('.us-agent-search')
    input2.value = 'starlight'
    input2.oninput()
    emit(winListeners, 'keydown', { key: 'Enter', target: input2, preventDefault() {}, stopPropagation() {} })
    assert.equal(selectedId, 'partner-42')
    assert.equal(body.querySelector('.us-agent-menu'), null)
    assert.equal(focusedElement, trigger)

    // Event delegation via list.onclick also selects partner without per-button closure binding
    trigger.onclick()
    const pop3 = body.querySelector('.us-agent-menu')
    const list3 = pop3.querySelector('.us-agent-list')
    const thirdBtn = list3.querySelectorAll('button')[2]
    assert.equal(thirdBtn.onclick, null, 'options must rely on list.onclick delegation instead of per-item closures')
    list3.onclick({ target: thirdBtn })
    assert.equal(selectedId, 'partner-03')
})

test('A2.2: AgentPicker gates "+ New partner" footer on partner.create permission', () => {
    body.children = []
    closeAgentPicker()
    const roster = makeRoster(5)
    const slot = new FakeElement('div', { class: 'ws-agent-slot' })
    body.append(slot)

    // Without partner.create permission -> footer hidden
    const lockedApp = makeApp(roster, ['talk.use'])
    mountPicker(slot, lockedApp, { selected: roster[0].id, onSelect() {} })
    slot.querySelector('.us-agent-picker').onclick()
    let pop = body.querySelector('.us-agent-menu')
    assert.equal(pop.querySelector('.us-agent-foot'), null, 'must hide footer without partner.create')
    assert.equal(pop.querySelector('.us-agent-create'), null)
    closeAgentPicker()

    // Grant partner.create -> same component unlocks footer immediately
    const unlockedApp = makeApp(roster, ['talk.use', 'partner.create'])
    mountPicker(slot, unlockedApp, { selected: roster[0].id, onSelect() {} })
    slot.querySelector('.us-agent-picker').onclick()
    pop = body.querySelector('.us-agent-menu')
    const createBtn = pop.querySelector('.us-agent-create')
    assert.ok(createBtn, 'must render + New partner when partner.create is granted')
    createBtn.onclick()
    assert.equal(unlockedApp.createdCount, 1)
    assert.equal(body.querySelector('.us-agent-menu'), null)
})

test('A2.2: Calendar mode prepends All & Me, hides "+ New partner", and calendarScope matches meId without hardcoded owner', () => {
    body.children = []
    closeAgentPicker()
    const roster = [
        { id: 'all', name: 'Allie', role: 'Planner' },
        { id: 'p2', name: 'Nova', role: 'Coder' },
    ]
    const app = makeApp(roster, ['partner.create'])
    const slot = new FakeElement('div', { class: 'pc-agent-slot' })
    body.append(slot)

    const picked = []
    mountPicker(slot, app, { calendar: true, selected: 'all', onSelect: (v) => picked.push(v) })
    slot.querySelector('.us-agent-picker').onclick()

    const pop = body.querySelector('.us-agent-menu')
    assert.equal(pop.querySelector('.us-agent-foot'), null, 'calendar mode must not render + New partner')
    const opts = pop.querySelectorAll('.us-agent-opt')
    assert.equal(opts.length, 4)
    assert.equal(opts[0].getAttribute('data-scope'), 'all')
    assert.equal(opts[0].getAttribute('data-pick-id'), 'all')
    assert.equal(opts[1].getAttribute('data-scope'), 'owner')
    assert.equal(opts[1].getAttribute('data-pick-id'), '_owner')
    assert.equal(opts[2].getAttribute('data-scope'), 'partner')
    assert.equal(opts[2].getAttribute('data-pick-id'), 'all')
    assert.equal(opts[3].getAttribute('data-scope'), 'partner')
    assert.equal(opts[3].getAttribute('data-pick-id'), 'p2')

    // Specific partners and aggregate scopes must NOT carry "只读" / "Read only" labels.
    for (const opt of opts) {
        const sub = opt.querySelector('.us-ap-sub')?.textContent || ''
        assert.doesNotMatch(sub, /只读|Read only/i, `unexpected read-only label in option subtitle: ${sub}`)
    }

    // Click "All" -> ''
    pop.querySelector('.us-agent-list').onclick({ target: opts[0] })
    assert.equal(picked[0], '')

    // Reopen and click "Me" -> null
    slot.querySelector('.us-agent-picker').onclick()
    const pop2 = body.querySelector('.us-agent-menu')
    pop2.querySelector('.us-agent-list').onclick({ target: pop2.querySelectorAll('.us-agent-opt')[1] })
    assert.equal(picked[1], null)

    // calendarScope matches passed meId rather than hardcoded 'owner'
    const entries = [
        { id: 'e1', by: 'owner', title: 'Legacy owner entry' },
        { id: 'e2', by: 'agent-ops', title: 'Agent ops entry' },
        { id: 'e3', who: 'agent-ops', title: 'Agent ops log' },
        { id: 'e4', owner_id: 'agent-ops', title: 'Owned by agent ops' },
        { id: 'e5', by: 'other', title: 'Other' },
    ]
    assert.deepEqual(calendarScope(entries, true, 'agent-ops').map((e) => e.id), ['e2', 'e3', 'e4'])
    assert.deepEqual(calendarScope(entries, true).map((e) => e.id), ['e1'])
    assert.equal(calendarScope(entries, false, 'agent-ops').length, 5)
})
