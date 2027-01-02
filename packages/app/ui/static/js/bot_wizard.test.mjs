// Regression and contract tests for bot_wizard.js Page 1 progressive disclosure,
// mode-specific fields (onboarding vs. + New Ghost Bot), and themed clone selector.
import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const wizardSrcPath = path.join(__dirname, 'bot_wizard.js')

const requests = []
let globalModel = { id: 'anthropic/claude', provider: 'anthropic', model: 'claude-sonnet' }
const store = new Map()
let presetsMockHandler = null

function toCamel(k) {
    return k.replace(/-([a-z])/g, (_, ch) => ch.toUpperCase())
}

// Lightweight DOM node with HTML parser for <details>, <label>, <input>, <button>, <select>, <span>
// so openBotWizard() runs end-to-end in Node without external dependencies.
class MiniEl {
    constructor(tag = 'div', attrs = {}) {
        this.tagName = tag.toUpperCase()
        this.children = []
        this.parentNode = null
        this.attrs = new Map()
        this.dataset = {}
        this.style = {
            setProperty(k, v) { this[k] = String(v) },
            removeProperty(k) { delete this[k] },
        }
        this.listeners = new Map()
        this.className = ''
        this.value = ''
        this.checked = false
        this.hidden = false
        this.disabled = false
        this.open = false
        this.textContent = ''
        this.offsetWidth = 180
        this.offsetHeight = 34
        this.onclick = null
        this.oninput = null
        this.onchange = null
        this._innerHTML = ''
        this.classList = {
            add: (...cls) => {
                const cur = new Set(this.className.split(/\s+/).filter(Boolean))
                cls.forEach((c) => cur.add(c))
                this.className = [...cur].join(' ')
            },
            remove: (...cls) => {
                const cur = new Set(this.className.split(/\s+/).filter(Boolean))
                cls.forEach((c) => cur.delete(c))
                this.className = [...cur].join(' ')
            },
            toggle: (c, force) => {
                const cur = new Set(this.className.split(/\s+/).filter(Boolean))
                const on = force === undefined ? !cur.has(c) : !!force
                if (on) cur.add(c); else cur.delete(c)
                this.className = [...cur].join(' ')
                return on
            },
            contains: (c) => this.className.split(/\s+/).includes(c),
        }
        for (const [k, v] of Object.entries(attrs)) this.setAttribute(k, v)
    }
    get parentElement() { return this.parentNode }
    get isConnected() { return true }
    setAttribute(k, v) {
        const val = String(v ?? '')
        this.attrs.set(k, val)
        if (k === 'class') this.className = val
        else if (k === 'value') this.value = val
        else if (k === 'checked') this.checked = true
        else if (k === 'hidden') this.hidden = true
        else if (k === 'disabled') this.disabled = true
        else if (k === 'open') this.open = true
        else if (k.startsWith('data-')) this.dataset[toCamel(k.slice(5))] = val
    }
    getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null }
    removeAttribute(k) {
        this.attrs.delete(k)
        if (k === 'hidden') this.hidden = false
        if (k === 'disabled') this.disabled = false
        if (k === 'open') this.open = false
    }
    append(...nodes) {
        for (const n of nodes) {
            if (!n || typeof n === 'string') continue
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
    contains(other) {
        let cur = other
        while (cur) {
            if (cur === this) return true
            cur = cur.parentNode
        }
        return false
    }
    focus() { doc.activeElement = this }
    getBoundingClientRect() { return { left: 20, right: 200, top: 80, bottom: 114, width: 180, height: 34 } }
    addEventListener(type, fn) {
        if (!this.listeners.has(type)) this.listeners.set(type, new Set())
        this.listeners.get(type).add(fn)
    }
    removeEventListener(type, fn) { this.listeners.get(type)?.delete(fn) }
    async click() {
        const ev = { target: this, preventDefault() {} }
        if (typeof this.onclick === 'function') await this.onclick(ev)
        for (const fn of [...(this.listeners.get('click') || [])]) await fn(ev)
    }
    get innerHTML() { return this._innerHTML }
    set innerHTML(html) {
        this._innerHTML = String(html ?? '')
        this.children = []
        parseInto(this, this._innerHTML)
    }
    matches(sel) {
        sel = sel.trim()
        if (sel.startsWith('.')) return this.classList.contains(sel.slice(1))
        const attrMatch = sel.match(/^\[([a-zA-Z0-9_-]+)(?:="([^"]*)")?\]$/)
        if (attrMatch) {
            const [, k, val] = attrMatch
            if (!this.attrs.has(k)) return false
            return val === undefined ? true : this.attrs.get(k) === val
        }
        return this.tagName === sel.toUpperCase()
    }
    closest(sel) {
        const parts = sel.split(',').map((s) => s.trim()).filter(Boolean)
        let cur = this
        while (cur) {
            if (typeof cur.matches === 'function' && parts.some((p) => cur.matches(p))) return cur
            cur = cur.parentNode
        }
        return null
    }
    querySelectorAll(sel) {
        const parts = sel.split(',').map((s) => s.trim()).filter(Boolean)
        const out = []
        const walk = (node) => {
            for (const c of node.children) {
                if (parts.some((p) => c.matches(p))) out.push(c)
                walk(c)
            }
        }
        walk(this)
        return out
    }
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null }
}

const VOID_TAGS = new Set(['input', 'img', 'br', 'hr', 'meta', 'link', 'path', 'circle', 'rect', 'line', 'polyline', 'polygon'])

function parseInto(root, html) {
    const stack = [root]
    const tokenRe = /<(\/?)([a-zA-Z0-9-]+)([^>]*)>|([^<]+)/g
    let m
    while ((m = tokenRe.exec(html))) {
        if (m[4] !== undefined) {
            const top = stack[stack.length - 1]
            if (top) top.textContent += m[4]
            continue
        }
        const [, closing, rawTag, rawAttrs] = m
        const tag = rawTag.toLowerCase()
        if (closing) {
            for (let i = stack.length - 1; i > 0; i--) {
                if (stack[i].tagName.toLowerCase() === tag) {
                    stack.length = i
                    break
                }
            }
            continue
        }
        const attrs = {}
        for (const am of rawAttrs.matchAll(/([a-zA-Z0-9_:-]+)(?:="([^"]*)")?/g)) {
            attrs[am[1]] = am[2] !== undefined ? am[2] : ''
        }
        const el = new MiniEl(tag, attrs)
        stack[stack.length - 1].append(el)
        if (!VOID_TAGS.has(tag) && !rawAttrs.trim().endsWith('/')) {
            stack.push(el)
        }
    }
}

const doc = {
    documentElement: new MiniEl('html'),
    body: new MiniEl('body'),
    activeElement: null,
    createElement: (tag) => new MiniEl(tag),
    querySelector: (sel) => doc.body.querySelector(sel),
    querySelectorAll: (sel) => doc.body.querySelectorAll(sel),
    contains: (node) => !!node,
    addEventListener() {},
    removeEventListener() {},
}
doc.documentElement.append(doc.body)

globalThis.window = globalThis
globalThis.document = doc
globalThis.innerWidth = 1280
globalThis.innerHeight = 800
globalThis.location = { search: '', href: 'http://localhost/', origin: 'http://localhost' }
globalThis.history = { replaceState() {} }
globalThis.addEventListener = () => {}
globalThis.removeEventListener = () => {}
globalThis.localStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => { store.set(k, String(v)) },
    removeItem: (k) => { store.delete(k) },
}

globalThis.fetch = async (url, init = {}) => {
    const body = init.body && typeof init.body === 'string' ? JSON.parse(init.body) : null
    requests.push({ url: String(url), method: init.method || 'GET', headers: init.headers || {}, body })
    const u = String(url)
    let payload = { ok: true }
    let status = 200
    if (u.startsWith('/api/agent/presets')) {
        payload = presetsMockHandler ? presetsMockHandler(body, init.method || 'GET') : {}
    } else if (u.startsWith('/api/app/models')) payload = { models: [{ id: 'anthropic/claude', provider: 'anthropic', model: 'claude-sonnet', enabled: true }] }
    else if (u.startsWith('/api/app/elsewhere')) payload = { found: [] }
    else if (u.startsWith('/api/app/github_star')) payload = { available: true, starred: false }
    else if (u.startsWith('/api/app')) payload = { llm: globalModel }
    else if (u === '/api/partners' && (init.method || 'GET') === 'POST') {
        status = 201
        const pid = (body && (body.partner_id || body.id)) || 'cloned-bot'
        payload = { ok: true, partner: { id: pid, partner_id: pid, display_name: (body && body.display_name) || pid } }
    } else if (u.startsWith('/api/agent/identity')) payload = { ok: true, id: (body && body.id) || 'cloned-bot' }
    return {
        ok: true,
        status,
        statusText: status === 201 ? 'Created' : 'OK',
        json: async () => payload,
        text: async () => JSON.stringify(payload),
    }
}

const { openPersonalityEditor } = await import('./bot_wizard.js')
const { setLanguage } = await import('./i18n.js')
const { findDialogDismiss } = await import('./ui.js')

function makeApp() {
    return {
        identity: { id: 'default', name: 'Default' },
        identities: [
            { id: 'default', name: 'Default' },
            { id: 'helper', name: 'Helper' },
        ],
        switchIdentity: async () => {},
        reloadIdentities: async () => {},
        refresh: async () => {},
        modelHint: () => {},
    }
}

test('bot_wizard.js uses zero raw <select>/<datalist> and removes dead openBotWizard', () => {
    const src = fs.readFileSync(wizardSrcPath, 'utf8')
    const codeOnly = src.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '')
    assert.doesNotMatch(codeOnly, /<select\b/, 'bot_wizard.js must not use raw <select>')
    assert.doesNotMatch(codeOnly, /<datalist\b/, 'bot_wizard.js must not use raw <datalist>')
    assert.doesNotMatch(src, /export\s+async\s+function\s+openBotWizard/, 'dead openBotWizard must be removed')
})

test('openPersonalityEditor edits detected standard/mixed SOUL.md directly and preserves custom lines', async () => {
    requests.length = 0
    presetsMockHandler = (body, method) => {
        if (method === 'GET') return {}
        if (body && body.action === 'inspect') {
            return {
                identity: 'helper',
                name: 'Helper',
                status: 'mixed',
                detected: true,
                needs_normalize: false,
                has_custom_lines: true,
                lang: 'en',
                detected_name: 'Helper',
                spec: {
                    proactive_mode: 'quiet',
                    base_style: 'professional',
                    characteristics: { warmth: 'default', length: 'less', pushback: 'more', emoji: 'default' },
                    traits: ['rigorous'],
                },
                custom_lines: ['Always run unit tests.'],
                custom_text: 'Always run unit tests.',
                body_text: 'You are Helper.\n- Reserved...\n\nAlways run unit tests.',
            }
        }
        if (body && body.action === 'synthesize') {
            return { soul: 'Synthesized' + (body.custom_text ? `\n\n${body.custom_text}` : '') }
        }
        if (body && body.action === 'apply') {
            return { ok: true, identity: body.identity, proactive: 'on' }
        }
        return {}
    }

    let savedCalls = 0
    const dlg = new MiniEl('div')
    doc.body.append(dlg)
    await openPersonalityEditor(makeApp(), {
        identityId: 'helper',
        identityName: 'Helper',
        existingDialog: dlg,
        onSaved: () => { savedCalls += 1 },
    })

    // Pre-selected from detected spec + custom line notice + Normalize option
    assert.equal(dlg.querySelector('[data-pro="quiet"]').classList.contains('on'), true)
    assert.equal(dlg.querySelector('[data-style="professional"]').classList.contains('on'), true)
    assert.equal(dlg.querySelector('[data-tag="rigorous"]').classList.contains('on'), true)
    assert.ok(dlg.querySelector('[data-start-normalize]'), 'mixed SOUL.md must offer Normalize… link')
    assert.equal(findDialogDismiss(dlg), dlg.querySelector('[data-cancel]'))

    // Change base style and click Save
    await dlg.querySelector('[data-style="candid"]').click()
    await dlg.querySelector('[data-save]').click()
    await new Promise((ok) => setTimeout(ok, 0))

    const applyReq = requests.find((r) => r.url === '/api/agent/presets' && r.body && r.body.action === 'apply')
    assert.ok(applyReq, 'expected POST /api/agent/presets action=apply')
    assert.equal(applyReq.body.identity, 'helper')
    assert.equal(applyReq.body.spec.base_style, 'candid')
    assert.equal(applyReq.body.spec.proactive_mode, 'quiet')
    assert.equal(applyReq.body.normalize, false)
    assert.equal(applyReq.body.keep_custom, true)
    assert.equal(savedCalls, 1)
    presetsMockHandler = null
    dlg.remove()
})

test('openPersonalityEditor gates custom SOUL.md and requires double-check confirmation before normalizing', async () => {
    requests.length = 0
    presetsMockHandler = (body, method) => {
        if (method === 'GET') return {}
        if (body && body.action === 'inspect') {
            return {
                identity: 'custom-bot',
                name: 'Pirate',
                status: 'custom',
                detected: false,
                needs_normalize: true,
                has_custom_lines: true,
                lang: 'en',
                detected_name: '',
                spec: {
                    proactive_mode: 'off',
                    base_style: 'default',
                    characteristics: { warmth: 'default', length: 'default', pushback: 'default', emoji: 'less' },
                    traits: [],
                },
                custom_lines: ['You are a pirate captain.', 'Ahoy!'],
                custom_text: 'You are a pirate captain.\nAhoy!',
                body_text: 'You are a pirate captain.\nAhoy!',
            }
        }
        if (body && body.action === 'synthesize') {
            const core = `You are Pirate.\n- ${body.spec.base_style}`
            return { soul: body.custom_text ? `${core}\n\n${body.custom_text}` : core }
        }
        if (body && body.action === 'apply') {
            return { ok: true, identity: body.identity }
        }
        return {}
    }

    let rawOpened = 0
    let savedCalls = 0
    const dlg = new MiniEl('div')
    doc.body.append(dlg)

    // 1. Custom gate opens first (no option buttons yet, zero writes)
    await openPersonalityEditor(makeApp(), {
        identityId: 'custom-bot',
        identityName: 'Pirate',
        existingDialog: dlg,
        onOpenRaw: () => { rawOpened += 1 },
        onSaved: () => { savedCalls += 1 },
    })
    assert.ok(dlg.querySelector('[data-current-soul]'), 'custom gate must show current SOUL.md preview')
    assert.equal(dlg.querySelector('[data-style="candid"]'), null, 'custom gate must not show style options until Normalize is chosen')
    assert.equal(findDialogDismiss(dlg), dlg.querySelector('[data-cancel]'))

    // Clicking Edit SOUL.md triggers onOpenRaw with zero apply calls
    await dlg.querySelector('[data-open-raw]').click()
    assert.equal(rawOpened, 1)
    assert.equal(requests.some((r) => r.body && r.body.action === 'apply'), false)

    // 2. Re-open and walk through Normalize Step 1 (Options) -> Step 2 (Confirm)
    await openPersonalityEditor(makeApp(), {
        identityId: 'custom-bot',
        identityName: 'Pirate',
        existingDialog: dlg,
        onSaved: () => { savedCalls += 1 },
    })
    await dlg.querySelector('[data-start-normalize]').click()
    assert.ok(dlg.querySelector('[data-style="candid"]'), 'Normalize Step 1 must render style options')
    await dlg.querySelector('[data-style="candid"]').click()
    await dlg.querySelector('[data-review]').click()
    await new Promise((ok) => setTimeout(ok, 0))

    // Step 2: Before vs After shown; Replace button is DISABLED until confirmation checkbox is checked
    assert.ok(dlg.querySelector('[data-before-soul]'), 'Confirm step must display current SOUL.md')
    const normArea = dlg.querySelector('[data-norm-soul]')
    assert.ok(normArea && normArea.textContent.includes('candid'))
    const replaceBtn = dlg.querySelector('[data-confirm-replace]')
    const ackEl = dlg.querySelector('[data-norm-ack]')
    assert.equal(replaceBtn.disabled, true, 'Replace SOUL.md button must start disabled until confirmed')

    // Clicking disabled replace button must NOT submit
    await replaceBtn.click()
    await new Promise((ok) => setTimeout(ok, 0))
    assert.equal(requests.some((r) => r.body && r.body.action === 'apply'), false, 'unconfirmed click must not submit apply')

    // Toggling Keep custom lines updates the preview textarea
    const keepEl = dlg.querySelector('[data-norm-keep]')
    keepEl.checked = true
    await keepEl.onchange()
    assert.ok(normArea.value.includes('You are a pirate captain.'), 'checking keep custom must preserve custom lines in preview')
    keepEl.checked = false
    await keepEl.onchange()
    assert.equal(normArea.value.includes('You are a pirate captain.'), false)

    // Check confirmation box -> enables Replace SOUL.md -> submits with confirm_overwrite=true
    ackEl.checked = true
    ackEl.onchange()
    assert.equal(replaceBtn.disabled, false, 'checking confirmation must enable Replace SOUL.md button')
    await replaceBtn.click()
    await new Promise((ok) => setTimeout(ok, 0))

    const applyReq = requests.find((r) => r.url === '/api/agent/presets' && r.body && r.body.action === 'apply')
    assert.ok(applyReq, 'confirmed normalize must POST action=apply')
    assert.equal(applyReq.body.normalize, true)
    assert.equal(applyReq.body.confirm_overwrite, true)
    assert.equal(applyReq.body.keep_custom, false)
    assert.equal(savedCalls, 1)
    presetsMockHandler = null
    dlg.remove()
})
