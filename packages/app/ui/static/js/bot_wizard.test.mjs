// Regression and contract tests for bot_wizard.js: its pages, the fields of each mode, and what is sent.
import test from 'node:test'
import assert from 'node:assert/strict'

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
    const body = init.body ? JSON.parse(init.body) : null
    requests.push({ url: String(url), method: init.method || 'GET', body })
    const u = String(url)
    let payload = { ok: true }
    if (u.startsWith('/api/agent/presets')) {
        payload = presetsMockHandler ? presetsMockHandler(body, init.method || 'GET') : PRESETS
    } else if (u.startsWith('/api/app/models')) payload = { models: [{ id: 'anthropic/claude', provider: 'anthropic', model: 'claude-sonnet', enabled: true }] }
    else if (u.startsWith('/api/app/elsewhere')) payload = { found: [] }
    else if (u.startsWith('/api/app/github_star')) payload = { available: true, starred: false }
    else if (u.startsWith('/api/app')) payload = { llm: globalModel }
    else if (u.startsWith('/api/agent/identity')) payload = { ok: true, id: (body && body.id) || 'made' }
    return {
        ok: true,
        status: 200,
        statusText: 'OK',
        json: async () => payload,
        text: async () => JSON.stringify(payload),
    }
}

const PRESETS = {
    dispositions: [{ id: 'active', label: { zh: '主动', en: 'Proactive' } }, { id: 'quiet', label: { zh: '安静', en: 'Quiet' } }],
    base_styles: [{ id: 'default', label: { zh: '默认', en: 'Default' } }],
    characteristics: [{ id: 'warmth', label: { zh: '热情', en: 'Warmth' }, default: 'default', options: [{ id: 'less', label: { zh: '少', en: 'Less' } }, { id: 'default', label: { zh: '默认', en: 'Default' } }] }],
    trait_tags: [{ id: 'calm', label: { zh: '冷静', en: 'Calm' } }],
    max_trait_tags: 5,
    defaults: { disposition: 'active', base_style: 'default', characteristics: { warmth: 'default' }, traits: [], owner_name: 'Alex' },
}

const { openBotWizard } = await import('./bot_wizard.js')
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

setLanguage('en')
const settle = () => new Promise((ok) => setTimeout(ok, 0))

test('the first run has no second model picker, and asks whether to keep working after a restart', async () => {
    const dlg = new MiniEl('div')
    doc.body.append(dlg)
    await openBotWizard(makeApp(), { mode: 'onboarding', existingDialog: dlg })
    assert.equal(dlg.querySelector('[data-model]'), null)
    assert.ok(dlg.querySelector('[data-ws-path]'))
    assert.ok(dlg.querySelector('[data-limit]'))
    assert.ok(dlg.querySelector('[data-autostart]'))
    assert.equal(dlg.querySelector('details'), null)
    dlg.remove()
})

test('a new agent: the choices make a draft of who it is, which can be edited, and the draft is sent as text', async () => {
    const dlg = new MiniEl('div')
    doc.body.append(dlg)
    const asked = []
    presetsMockHandler = (body) => {
        if (!body) return PRESETS
        asked.push(body)
        return { text: `drafted ${body.spec.disposition}` }
    }
    try {
        await openBotWizard(makeApp(), { mode: 'new', existingDialog: dlg, initial: { name: 'Scout', id: 'scout', limit: '15', workspacePath: '/tmp/ws' } })
        assert.ok(dlg.querySelector('[data-model]'))
        assert.equal(dlg.querySelector('[data-autostart]'), null)
        assert.deepEqual(dlg.querySelectorAll('[data-start]').map((b) => b.dataset.start), ['blank', 'import'])
        await dlg.querySelector('[data-primary]').click()
        await dlg.querySelectorAll('[data-disposition]').find((b) => b.dataset.disposition === 'quiet').click()
        await dlg.querySelector('[data-next]').click()
        await settle()
        assert.deepEqual(asked.at(-1), { action: 'synthesize', name: 'Scout', owner_name: 'Alex', lang: 'en',
            spec: { disposition: 'quiet', base_style: 'default', characteristics: { warmth: 'default' }, traits: [] } })
        const text = dlg.querySelector('[data-text]')
        assert.match(dlg.innerHTML, /drafted quiet/)
        text.value = 'You are Scout.'
        text.oninput()
        requests.length = 0
        await dlg.querySelector('[data-finish]').click()
        await settle()
        const sent = requests.find((r) => r.url === '/api/agent/identity')
        assert.deepEqual(sent.body, { action: 'new', id: 'scout', name: 'Scout', text: 'You are Scout.', owner_name: 'Alex', limit: 15, workspace_path: '/tmp/ws' })
    } finally {
        presetsMockHandler = null
        dlg.remove()
    }
})

test('who a new agent is can stay empty', async () => {
    const dlg = new MiniEl('div')
    doc.body.append(dlg)
    await openBotWizard(makeApp(), { mode: 'new', existingDialog: dlg, initial: { name: 'Scout', id: 'scout' } })
    await dlg.querySelector('[data-primary]').click()
    await dlg.querySelector('[data-skip]').click()
    requests.length = 0
    await dlg.querySelector('[data-finish]').click()
    await settle()
    assert.equal('text' in requests.find((r) => r.url === '/api/agent/identity').body, false)
    dlg.remove()
})

test('bot_wizard renders [data-cancel] on Pages 1, 2, and 3, resolves via findDialogDismiss, and cancels cleanly from Page 2/3', async () => {
    // 1. Onboarding mode: every page renders [data-cancel] ("Later"), Pages 2/3 group navigation right with .bw-push[data-back],
    //    and clicking [data-cancel] on Page 3 posts /api/app/onboarded + calls modelHint() without creating an identity.
    requests.length = 0
    let hintCalls = 0
    const appOnboard = makeApp()
    appOnboard.modelHint = () => { hintCalls += 1 }
    const dlg1 = new MiniEl('div')
    doc.body.append(dlg1)

    await openBotWizard(appOnboard, { mode: 'onboarding', existingDialog: dlg1 })
    const p1Cancel = dlg1.querySelector('[data-cancel]')
    assert.ok(p1Cancel, 'Page 1 must render [data-cancel]')
    assert.equal(findDialogDismiss(dlg1), p1Cancel, 'findDialogDismiss must resolve to Page 1 [data-cancel]')

    // Advance to Page 2
    await dlg1.querySelector('[data-primary]').click()
    await new Promise((ok) => setTimeout(ok, 0))
    const p2Cancel = dlg1.querySelector('[data-cancel]')
    const p2Back = dlg1.querySelector('[data-back]')
    assert.ok(p2Cancel, 'Page 2 must render [data-cancel]')
    assert.ok(p2Back && p2Back.classList.contains('bw-push'), 'Page 2 [data-back] must carry .bw-push to right-align navigation')
    assert.equal(findDialogDismiss(dlg1), p2Cancel, 'findDialogDismiss must resolve to Page 2 [data-cancel]')

    // Advance to Page 3
    await dlg1.querySelector('[data-skip]').click()
    await new Promise((ok) => setTimeout(ok, 0))
    const p3Cancel = dlg1.querySelector('[data-cancel]')
    const p3Back = dlg1.querySelector('[data-back]')
    assert.ok(p3Cancel, 'Page 3 must render [data-cancel]')
    assert.ok(p3Back && p3Back.classList.contains('bw-push'), 'Page 3 [data-back] must carry .bw-push to right-align navigation')
    assert.equal(findDialogDismiss(dlg1), p3Cancel, 'findDialogDismiss must resolve to Page 3 [data-cancel]')

    // Cancel from Page 3 in onboarding mode
    requests.length = 0
    await p3Cancel.click()
    await new Promise((ok) => setTimeout(ok, 0))
    assert.ok(requests.some((r) => r.url === '/api/app/onboarded' && r.method === 'POST'), 'onboarding Page 3 cancel must post /api/app/onboarded')
    assert.equal(requests.some((r) => r.url === '/api/agent/identity'), false, 'onboarding cancel must not post /api/agent/identity')
    assert.equal(hintCalls, 1, 'onboarding Page 3 cancel must call app.modelHint()')
    dlg1.remove()

    // 2. New bot mode: cancel from Page 2 posts neither /api/app/onboarded nor /api/agent/identity.
    requests.length = 0
    const dlg2 = new MiniEl('div')
    doc.body.append(dlg2)
    await openBotWizard(makeApp(), {
        mode: 'new',
        existingDialog: dlg2,
        initial: { name: 'Scout', id: 'scout' },
    })
    await dlg2.querySelector('[data-primary]').click()
    await new Promise((ok) => setTimeout(ok, 0))
    const newP2Cancel = dlg2.querySelector('[data-cancel]')
    assert.ok(newP2Cancel, 'new-bot Page 2 must render [data-cancel]')
    assert.equal(findDialogDismiss(dlg2), newP2Cancel)

    requests.length = 0
    await newP2Cancel.click()
    await new Promise((ok) => setTimeout(ok, 0))
    assert.equal(requests.some((r) => r.url === '/api/app/onboarded'), false, 'new-bot cancel must not post /api/app/onboarded')
    assert.equal(requests.some((r) => r.url === '/api/agent/identity'), false, 'new-bot cancel must not post /api/agent/identity')
    dlg2.remove()
})

test('new bot wizard labels an unavailable global fallback Not set', async () => {
    const before = globalModel
    const dlg = new MiniEl('div')
    doc.body.append(dlg)
    setLanguage('en')
    try {
        globalModel = { provider: 'openrouter', model: 'deepseek/deepseek-v4.1-flash', ready: false }
        await openBotWizard(makeApp(), { mode: 'new', existingDialog: dlg })
        const picker = dlg.querySelector('[data-model]')
        assert.ok(picker)
        assert.match(dlg.innerHTML, /Follow global default \(Not set\)/)
        assert.doesNotMatch(dlg.innerHTML, /DeepSeek/)
    } finally {
        globalModel = before
        dlg.remove()
    }
})
