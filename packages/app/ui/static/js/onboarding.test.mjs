// The dialog in which a model is chosen (onboarding.js): what each source needs next, signing in, installing, and
// adding a provider preserves the existing global default unless opted in,
// avoids mutating global reasoning_effort, and still sets default on first run / fallback. Then the card of a new partner, which comes after it.
import test from 'node:test'
import assert from 'node:assert/strict'

const requests = []
const store = new Map()
let onboardResponse = null
let catalogResponse = null
let agents = [], acp = null, found = null, answers = {}

function toCamel(k) {
    return k.replace(/-([a-z])/g, (_, ch) => ch.toUpperCase())
}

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
        this._text = ''
        this.offsetWidth = 180
        this.offsetHeight = 34
        this.onclick = null
        this.oninput = null
        this.onchange = null
        this.onkeydown = null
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
    get firstElementChild() { return this.children[0] || null }
    get lastElementChild() { return this.children.at(-1) || null }
    get isConnected() { return true }
    setAttribute(k, v) {
        const val = String(v ?? '')
        this.attrs.set(k, val)
        if (k === 'class') this.className = val
        else if (k === 'value') this.value = val
        else if (k === 'checked') this.checked = true
        else if (k === 'hidden') this.hidden = true
        else if (k === 'disabled') this.disabled = true
        else if (k.startsWith('data-')) this.dataset[toCamel(k.slice(5))] = val
    }
    getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null }
    removeAttribute(k) {
        this.attrs.delete(k)
        if (k === 'hidden') this.hidden = false
        if (k === 'disabled') this.disabled = false
        if (k === 'checked') this.checked = false
    }
    append(...nodes) {
        for (const n of nodes) {
            if (!n || typeof n === 'string') continue
            n.parentNode = this
            this.children.push(n)
        }
    }
    appendChild(n) { this.append(n); return n }
    after(n) { this.parentNode.append(n) }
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
    getClientRects() { return [1] }
    focus() { doc.activeElement = this }
    select() {}
    scrollIntoView() {}
    getContext() { return { drawImage() {} } }
    toDataURL() { return 'data:image/png;base64,AAAA' }
    getBoundingClientRect() { return { left: 20, right: 200, top: 80, bottom: 114, width: 180, height: 34 } }
    addEventListener(type, fn) {
        if (!this.listeners.has(type)) this.listeners.set(type, new Set())
        this.listeners.get(type).add(fn)
    }
    removeEventListener(type, fn) { this.listeners.get(type)?.delete(fn) }
    dispatchEvent(ev) {
        const type = ev.type
        if (type === 'change' && typeof this.onchange === 'function') this.onchange(ev)
        if (type === 'input' && typeof this.oninput === 'function') this.oninput(ev)
        if (type === 'keydown' && typeof this.onkeydown === 'function') this.onkeydown(ev)
        for (const fn of [...(this.listeners.get(type) || [])]) fn(ev)
    }
    async click() {
        const ev = { target: this, preventDefault() {}, stopPropagation() {} }
        // the way up is settled when it is clicked, whatever is taken out of the page meanwhile
        const path = []
        for (let cur = this; cur; cur = cur.parentNode) path.push(cur)
        for (const cur of path) {
            if (typeof cur.onclick === 'function') await cur.onclick(ev)
            for (const fn of [...(cur.listeners.get('click') || [])]) await fn(ev)
        }
    }
    get textContent() { return this._text }
    set textContent(text) { this.innerHTML = ''; this._text = String(text ?? '') }
    get innerHTML() { return this._innerHTML }
    set innerHTML(html) {
        this._innerHTML = String(html ?? '')
        if (this.contains(doc.activeElement) && doc.activeElement !== this) doc.activeElement = doc.body
        this.children.forEach((c) => { c.parentNode = null })
        this.children = []
        this._text = ''
        parseInto(this, this._innerHTML)
    }
    matches(sel) {
        sel = sel.trim()
        // Support simple compound selectors like 'button[data-try]' or '[data-x="y"]'
        const parts = sel.match(/([a-zA-Z0-9_-]+|\.[a-zA-Z0-9_-]+|\[[^\]]+\])/g)
        if (!parts || !parts.length) return false
        for (const p of parts) {
            if (p.startsWith('.')) {
                if (!this.classList.contains(p.slice(1))) return false
            } else if (p.startsWith('[')) {
                const m = p.match(/^\[([a-zA-Z0-9_-]+)(?:="?([^"]*)"?)?\]$/)
                if (!m) return false
                const [, k, val] = m
                if (k === 'hidden') {
                    if (!this.hidden && !this.attrs.has('hidden')) return false
                } else {
                    if (!this.attrs.has(k)) return false
                    if (val !== undefined && this.attrs.get(k) !== val) return false
                }
            } else {
                if (this.tagName !== p.toUpperCase()) return false
            }
        }
        return true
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
        const is = sel.match(/^(.*):is\(([^)]*)\)$/)
        const parts = is ? is[2].split(',').map((s) => is[1] + s.trim()) : sel.split(',').map((s) => s.trim()).filter(Boolean)
        const fits = (c, [last, ...above]) => c.matches(last) && (!above.length || !!c.parentNode?.closest(above[0]) && fits(c.parentNode.closest(above[0]), above))
        const out = []
        const walk = (node) => {
            for (const c of node.children) {
                if (parts.some((p) => fits(c, p.split(/\s+/).reverse()))) out.push(c)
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
            if (top) top._text += m[4]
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
    createElement(tag) { return new MiniEl(tag) },
    contains(node) { return this.body.contains(node) },
    querySelector(sel) { return this.body.querySelector(sel) },
    querySelectorAll(sel) { return this.body.querySelectorAll(sel) },
    addEventListener() {},
    removeEventListener() {},
}

globalThis.document = doc
globalThis.location = { origin: 'http://127.0.0.1:8787', pathname: '/', search: '' }
globalThis.history = { replaceState() {} }
globalThis.innerWidth = 1280
globalThis.innerHeight = 800
globalThis.addEventListener = () => {}
globalThis.removeEventListener = () => {}
globalThis.window = {
    innerWidth: 1280,
    innerHeight: 800,
    location: globalThis.location,
    addEventListener() {},
    removeEventListener() {},
    matchMedia: () => ({ matches: false, addEventListener() {} }),
}
Object.defineProperty(globalThis, 'navigator', { value: { language: 'en-US' }, configurable: true })
globalThis.localStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => { store.set(k, String(v)) },
    removeItem: (k) => { store.delete(k) },
}
globalThis.Image = class { async decode() {} }
globalThis.requestAnimationFrame = (fn) => { fn(); return 1 }
globalThis.getComputedStyle = () => ({})
globalThis.fetch = async (url, init = {}) => {
    const method = (init.method || 'GET').toUpperCase()
    const body = init.body ? JSON.parse(init.body) : null
    requests.push({ url: String(url), method, body })
    const jsonResp = (data) => ({
        ok: true,
        status: 200,
        json: async () => data,
        text: async () => JSON.stringify(data),
    })
    const answer = answers[String(url).split('?')[0]]
    if (answer) {
        const said = typeof answer === 'function' ? await answer(body) : answer
        return { ok: !said.error, status: said.error ? 400 : 200, json: async () => said, text: async () => JSON.stringify(said) }
    }
    if (String(url).startsWith('/api/app/found')) {
        return jsonResp({
            agents,
            keys: found || [{ provider: 'openai', name: 'OpenAI', model: 'gpt-5', kept: true, key_env: 'OPENAI_API_KEY' }],
            local: [],
            elsewhere: [],
            providers: [
                { id: 'openai', name: 'OpenAI', key_env: 'OPENAI_API_KEY', default_model: 'gpt-5' },
                { id: 'openrouter', name: 'OpenRouter', key_env: 'OPENROUTER_API_KEY', default_model: 'deepseek/deepseek-v4.1-flash' },
            ],
        })
    }
    if (String(url).startsWith('/api/app/models/catalog') || String(url).startsWith('/api/app/offered')) {
        const models = catalogResponse || [
            { id: 'gpt-5', name: 'GPT-5', efforts: ['low', 'high'] },
            { id: 'gpt-5-mini', name: 'GPT-5 Mini', efforts: ['low', 'high'] },
        ]
        return jsonResp({ ok: true, models })
    }
    if (String(url).startsWith('/api/app/acp')) {
        const said = await acp(body, method)
        return { ok: !said.error, status: said.error ? 400 : 200, json: async () => said, text: async () => JSON.stringify(said) }
    }
    if (String(url).startsWith('/api/app/onboard')) {
        const resp = typeof onboardResponse === 'function' ? onboardResponse(body) : onboardResponse
        return jsonResp(resp)
    }
    return jsonResp({ ok: true })
}

const { failure, modelDialog, sources } = await import('./onboarding.js')
const { closeDialog, escapeDialog } = await import('./ui.js')
const { importDialog, newAgent } = await import('./new_agent.js')
const { WORDS } = await import('./words.js')

const flush = () => new Promise((r) => setTimeout(r, 10))

function resetState() {
    requests.length = 0
    doc.body.children = []
    const layer = new MiniEl('div', { class: 'pg-layer' })
    doc.body.append(layer)
    closeDialog()
    onboardResponse = null
    catalogResponse = null
    agents = []
    acp = null
    found = null
    answers = {}
}

test('BDD: Add provider (first=false) defaults checkbox unchecked, sends set_default=false, and never mutates global reasoning_effort', async () => {
    resetState()
    onboardResponse = (body) => ({
        ok: true,
        provider: body.provider,
        model: body.model,
        source: 'OpenAI',
        seconds: 0.3,
        efforts: ['low', 'high'],
        is_default: !!body.set_default,
        default_updated: !!body.set_default,
    })

    const d = await modelDialog({}, { first: false })
    await flush()

    const cb = d.querySelector('[data-set-default]')
    assert.ok(cb, 'Add provider dialog must render [data-set-default] checkbox')
    assert.equal(cb.checked, false, '[data-set-default] checkbox must be unchecked by default')

    // Click "Test connection"
    const tryBtn = d.querySelector('[data-try]')
    await tryBtn.click()
    await flush()

    const onboardReqs = requests.filter((r) => r.url === '/api/app/onboard')
    assert.equal(onboardReqs.length, 1)
    assert.equal(onboardReqs[0].body.set_default, false)

    const settingsReqs = requests.filter((r) => r.url === '/api/app/settings')
    assert.equal(settingsReqs.length, 0, 'Adding a non-default provider must not write global settings')
    assert.equal(d.querySelector('[data-ke]'), null, 'Global reasoning effort control must be hidden when not setting default')

    // Switch to second model inside keptBox combobox -> must still send set_default=false and not touch /api/app/settings
    const input = d.querySelector('.mcb-in')
    assert.ok(input, 'API provider keptBox must render model combobox')
    await input.click()
    await flush()
    const items = doc.body.querySelectorAll('.mi')
    const miniItem = items.find((el) => el.dataset.mcbId === 'gpt-5-mini')
    assert.ok(miniItem, 'Catalog dropdown must list gpt-5-mini')
    await miniItem.click()
    await flush()

    const onboardReqsAfter = requests.filter((r) => r.url === '/api/app/onboard')
    assert.equal(onboardReqsAfter.length, 2)
    assert.equal(onboardReqsAfter[1].body.model, 'gpt-5-mini')
    assert.equal(onboardReqsAfter[1].body.set_default, false, 'Switching model inside non-default keptBox must keep set_default=false')
    assert.equal(requests.filter((r) => r.url === '/api/app/settings').length, 0, 'Switching model inside non-default keptBox must never reset global reasoning_effort')
})

test('BDD: Add provider with user checking [data-set-default] sends set_default=true and exposes effort control', async () => {
    resetState()
    onboardResponse = (body) => ({
        ok: true,
        provider: body.provider,
        model: body.model,
        source: 'OpenAI',
        seconds: 0.2,
        efforts: ['low', 'high'],
        is_default: !!body.set_default,
        default_updated: !!body.set_default,
    })

    const d = await modelDialog({}, { first: false })
    await flush()

    const cb = d.querySelector('[data-set-default]')
    assert.ok(cb)
    cb.checked = true

    await d.querySelector('[data-try]').click()
    await flush()

    const onboardReqs = requests.filter((r) => r.url === '/api/app/onboard')
    assert.equal(onboardReqs.length, 1)
    assert.equal(onboardReqs[0].body.set_default, true)
    assert.ok(d.querySelector('[data-ke]'), 'Global reasoning effort control must be shown when set as default')
})

test('BDD: First-run onboarding (first=true) hides checkbox and always sends set_default=true', async () => {
    resetState()
    onboardResponse = (body) => ({
        ok: true,
        provider: body.provider,
        model: body.model,
        source: 'OpenAI',
        seconds: 0.2,
        efforts: ['low', 'high'],
        is_default: true,
        default_updated: true,
    })

    const d = await modelDialog({ identity: { id: 'a' } }, { first: true })
    await flush()

    assert.equal(d.querySelector('h5').textContent, 'Choose a model')
    assert.equal(d.querySelector('[data-set-default]'), null, 'First-run onboarding must not render optional default checkbox')
    await d.querySelector('[data-try]').click()
    await flush()

    const onboardReqs = requests.filter((r) => r.url === '/api/app/onboard')
    assert.equal(onboardReqs.length, 1)
    assert.equal(onboardReqs[0].body.set_default, true)
    assert.ok(d.querySelector('[data-ke]'))
})

test('BDD: Backend auto-fallback (default_updated=true when unchecked) unlocks effort control and preserves default on model switch', async () => {
    resetState()
    onboardResponse = (body) => ({
        ok: true,
        provider: body.provider,
        model: body.model,
        source: 'OpenAI',
        seconds: 0.2,
        efforts: ['low', 'high'],
        is_default: true,
        default_updated: true, // Backend auto-promoted because no ready default existed
    })

    const d = await modelDialog({}, { first: false })
    await flush()

    await d.querySelector('[data-try]').click()
    await flush()

    assert.equal(requests.filter((r) => r.url === '/api/app/onboard')[0].body.set_default, false)
    assert.ok(d.querySelector('[data-ke]'), 'Effort control must show when backend promoted provider to default')

    // Switching model inside keptBox should now keep it as default (set_default: true)
    const input = d.querySelector('.mcb-in')
    await input.click()
    await flush()
    const miniItem = doc.body.querySelectorAll('.mi').find((el) => el.dataset.mcbId === 'gpt-5-mini')
    assert.ok(miniItem)
    await miniItem.click()
    await flush()

    const onboardReqs = requests.filter((r) => r.url === '/api/app/onboard')
    assert.equal(onboardReqs.length, 2)
    assert.equal(onboardReqs[1].body.set_default, true)
})

test('BDD: Explicit setDefault=true with first=false hides checkbox and sends set_default=true', async () => {
    resetState()
    onboardResponse = (body) => ({
        ok: true,
        provider: body.provider,
        model: body.model,
        source: 'OpenAI',
        seconds: 0.2,
        efforts: ['low', 'high'],
        is_default: true,
        default_updated: true,
    })

    const d = await modelDialog({}, { first: false, setDefault: true })
    await flush()

    assert.equal(d.querySelector('[data-set-default]'), null)
    await d.querySelector('[data-try]').click()
    await flush()

    const onboardReqs = requests.filter((r) => r.url === '/api/app/onboard')
    assert.equal(onboardReqs.length, 1)
    assert.equal(onboardReqs[0].body.set_default, true)
    assert.ok(d.querySelector('[data-ke]'))
})

test('BDD: Existing ready default matched by the tested model (default_updated=false) keeps keptBox non-default and never overwrites global default', async () => {
    resetState()
    onboardResponse = (body) => ({
        ok: true,
        provider: body.provider,
        model: body.model,
        source: 'OpenAI',
        seconds: 0.2,
        efforts: ['low', 'high'],
        is_default: body.model === 'gpt-5', // saved entry happens to equal the pre-existing global default openai/gpt-5
        default_updated: false,
    })

    const d = await modelDialog({}, { first: false })
    await flush()

    await d.querySelector('[data-try]').click()
    await flush()

    assert.equal(requests.filter((r) => r.url === '/api/app/onboard')[0].body.set_default, false)
    assert.equal(d.querySelector('[data-ke]'), null, 'Matching the existing default must not unlock global effort control')
    assert.equal(requests.filter((r) => r.url === '/api/app/settings').length, 0)

    // Picking gpt-5-mini in keptBox stays non-default: set_default=false and no /api/app/settings write.
    const input = d.querySelector('.mcb-in')
    assert.ok(input)
    await input.click()
    await flush()
    const miniItem = doc.body.querySelectorAll('.mi').find((el) => el.dataset.mcbId === 'gpt-5-mini')
    assert.ok(miniItem)
    await miniItem.click()
    await flush()

    const onboardReqs = requests.filter((r) => r.url === '/api/app/onboard')
    assert.equal(onboardReqs.length, 2)
    assert.equal(onboardReqs[1].body.model, 'gpt-5-mini')
    assert.equal(onboardReqs[1].body.set_default, false, 'Switching model must keep set_default=false when the default was not updated')
    assert.equal(requests.filter((r) => r.url === '/api/app/settings').length, 0, 'Switching model must not reset global reasoning_effort')
})

const CLAUDE = { kind: 'agent', provider: 'acp:claude-acp', name: 'Claude Code', account: 'Claude', installed: true, standalone: true, signed_in: true, model: 'default' }
const CODEX = { kind: 'agent', provider: 'acp:codex-acp', name: 'Codex', account: 'ChatGPT', installed: true, standalone: true, signed_in: false, model: 'default' }
const GROK = { kind: 'agent', provider: 'acp:grok-build', name: 'Grok', account: 'Grok', installed: false, standalone: true, signed_in: null, model: 'default' }
const AGY = { kind: 'agent', provider: 'acp:antigravity', name: 'Antigravity CLI', account: 'Gemini', installed: false, standalone: false, signed_in: null, page: 'https://antigravity.google/cli', model: 'default' }
const app = { identity: { id: 'a' } }
const row = (d, name) => d.querySelectorAll('[data-i]').find((b) => b.querySelector('b').textContent.trim().startsWith(name))
const state = (d, name) => row(d, name).querySelector('.src-state').textContent
const main = (d) => d.querySelector('[data-try]')
const said = (d) => ['.c-failed', '.fix'].map((s) => d.querySelector('.src-said').querySelector(s)?.textContent || '').join(' | ')

test('what can be used as it is comes first, and an API key to type last', () => {
    const rows = sources({ agents: [GROK, CODEX, CLAUDE, { ...AGY, installed: true }], keys: [{ provider: 'openrouter', name: 'OpenRouter', model: 'a/b' }], local: [{ provider: 'ollama', model: 'llama' }] })
    assert.deepEqual(rows.map((o) => [o.title, o.state]), [['Claude', 'ready'], ['OpenRouter', 'ready'], ['llama', 'ready'], ['Gemini', 'installed'], ['ChatGPT', 'not signed in'], ['Grok', 'not installed'], ['API Key', '']])
})

test('the button is what the chosen source needs next', async () => {
    resetState(); found = []; agents = [CLAUDE, CODEX, GROK]
    const d = await modelDialog(app, { first: true })
    assert.deepEqual([state(d, 'Claude'), main(d).textContent], ['Ready', 'Continue'])
    await row(d, 'ChatGPT').click()
    assert.deepEqual([state(d, 'ChatGPT'), main(d).textContent], ['Not signed in', 'Sign in'])
    await row(d, 'Grok').click()
    assert.deepEqual([state(d, 'Grok'), main(d).textContent], ['Not installed', 'Install'])
    assert.equal(requests.some((r) => r.url === '/api/app/acp'), false, 'choosing starts nothing')
})

test('signing in is done here: a failure is said with what to do, and then the row is ready and choosing later is gone', async () => {
    resetState(); found = []; agents = [CODEX]
    const answers = [{ error: 'ACP request failed (-32000) C:/x/y', code: 'sign_in_failed' }, { result: { signed_in: true } }]
    acp = (body) => body.method ? answers.shift() : { result: [{ id: 'chat-gpt', name: 'ChatGPT' }] }
    const d = await modelDialog(app, { first: true })
    await main(d).click(); await flush()
    assert.equal(said(d), '✕ Could not sign in to ChatGPT | Sign in again and finish on the page that opens')
    assert.deepEqual([state(d, 'ChatGPT'), main(d).textContent, d.querySelector('[data-later]').hidden], ['Not signed in', 'Sign in', false])
    await main(d).click(); await flush()
    assert.deepEqual([state(d, 'ChatGPT'), main(d).textContent, d.querySelector('[data-later]').hidden, said(d)], ['Ready', 'Continue', true, ' | '])
})

test('a sign-in that waits ends when another source is chosen, and what it says then changes nothing', async () => {
    resetState(); found = []; agents = [CODEX, GROK]
    let answer
    acp = (body) => body.method ? new Promise((done) => { answer = done }) : body.action === 'sign_in' ? { result: [{ id: 'chat-gpt', name: 'ChatGPT' }] } : { result: {} }
    const d = await modelDialog(app, { first: true })
    await main(d).click(); await flush()
    assert.equal(main(d).textContent, 'Sign in again')
    await row(d, 'Grok').click()
    assert.deepEqual(requests.filter((r) => r.body?.action === 'sign_in_stop').map((r) => r.body.id), ['acp:codex-acp'])
    answer({ result: { signed_in: true } }); await flush()
    assert.deepEqual([state(d, 'ChatGPT'), main(d).textContent], ['Not signed in', 'Install'])
})

test('of several ways to sign in one is chosen first', async () => {
    resetState(); found = []; agents = [{ ...CLAUDE, signed_in: false }]
    acp = (body) => ({ result: body.method ? { signed_in: true } : [{ id: 'plan', name: 'Claude Subscription' }, { id: 'console', name: 'Anthropic Console' }] })
    const d = await modelDialog(app, { first: true })
    await main(d).click(); await flush()
    assert.deepEqual(d.querySelectorAll('[data-way]').map((b) => b.textContent), ['Claude Subscription', 'Anthropic Console'])
    await d.querySelectorAll('[data-way]')[1].click()
    await main(d).click(); await flush()
    assert.deepEqual(requests.filter((r) => r.body?.method).map((r) => r.body.method), ['console'])
    assert.equal(state(d, 'Claude'), 'Ready')
})

test('installing goes on to whether it is signed in', async () => {
    resetState(); found = []; agents = [GROK]
    acp = (body) => body.action === 'add' ? { result: {} } : { error: 'x', code: 'not_signed_in' }
    const d = await modelDialog(app, { first: true })
    await main(d).click(); await flush()
    assert.deepEqual([state(d, 'Grok'), main(d).textContent, said(d)], ['Not signed in', 'Sign in', ' | '])
})

test('a source that turns out not to be signed in says so on its row, and offers it', async () => {
    resetState(); found = []; agents = [CLAUDE]
    onboardResponse = { ok: false, code: 'not_signed_in', error: 'x', sign_in: [{ id: 'plan', name: 'Claude Subscription' }] }
    const d = await modelDialog(app, { first: true })
    await main(d).click(); await flush()
    assert.deepEqual([state(d, 'Claude'), main(d).textContent, said(d)], ['Not signed in', 'Sign in', ' | '])
})

test('a failure is said by its code and never in the words of the host', () => {
    assert.deepEqual(Object.keys(WORDS['source failed']), Object.keys(WORDS['source next']))
    assert.deepEqual(failure({ code: 'network', error: 'getaddrinfo ENOTFOUND C:/x' }, 'Claude'), ['No connection to Claude', 'Check the network, then try again'])
    assert.deepEqual(failure({ code: 'something new', error: 'Traceback' }, 'Claude'), ['Claude did not answer', 'Try again, or choose another'])
    assert.deepEqual(failure({ code: 'unreachable', error: 'The host is not there', fix: 'Start it' }, 'Claude'), ['The host is not there', 'Start it'])
})

test('Escape goes back to where the dialog was opened from', async () => {
    resetState(); agents = [CLAUDE]
    let back = 0
    const d = await modelDialog(app, { back: () => { back++ } })
    escapeDialog()
    assert.equal(back, 1)
    await d.querySelector('[data-cancel]').click()
    assert.equal(back, 2)
})

const named = (en) => ({ zh: en, en })
const card = async (given = {}) => {
    resetState()
    const made = []
    const offered = { title: named('New partner'), persona: [{ id: 'mood', kind: 'one', label: named('Mood'), options: [{ id: 'calm', label: named('Calm') }], value: 'calm' }], fields: [
            { id: 'name', kind: 'text', label: named('Name'), required: true }, { id: 'avatar', kind: 'avatar', label: named('Look') }, { id: 'model', kind: 'model', label: named('Model') },
            { id: 'text', kind: 'persona', label: named('Persona'), example: named('Brief.') }] }
    const taken = (name) => ({ error: `Another agent is called ${name}. Enter another name`, error_zh: `已经有一个伙伴叫“${name}”，换一个名字`, code: 'name_taken' })
    answers = {
        '/api/agent/presets': (body) => !body ? offered : { wrong: String(body.name).toLowerCase() === 'nova' ? { name: taken(body.name) } : {} },
        '/api/app/models': { models: [{ id: 'm1', provider: 'acp:claude-acp', model: 'opus', name: 'Opus 5.5', enabled: true }] },
        '/api/app': { llm: { id: 'm1', ready: true } },
        '/api/app/elsewhere': { found: [] },
        ...given,
    }
    const d = await newAgent({ agentMade: (id) => made.push(id) })
    const type = (id, value) => { const n = d.querySelector(`[data-field="${id}"]`); n.value = value; n.oninput({ target: n }) }
    return { d, made, type, layer: doc.body.querySelector('.pg-layer'), at: (id) => d.querySelector(`[data-field="${id}"]`), status: () => (d.querySelector('.ps-status').querySelector('.c-failed') || d.querySelector('.ps-status')).textContent }
}

test('the card shows the model that is used by its name, and what a persona can be', async () => {
    const { d, at } = await card()
    assert.match(d.querySelector('[data-model]').querySelector('.mp-label').textContent, /Opus 5\.5/)
    assert.equal(at('text').getAttribute('placeholder'), 'Brief.')
    assert.equal(d.querySelector('[data-create]').disabled, true)
})

test('back from the persona is the card with what was entered', async () => {
    const { d, at, type } = await card()
    type('name', 'Juno')
    type('text', 'Dry.')
    await d.querySelector('[data-ps="persona"]').click()
    assert.equal(at('name'), null)
    await d.querySelector('[data-ps="back"]').click()
    assert.equal(at('name').getAttribute('value'), 'Juno')
    assert.equal(at('text').textContent, 'Dry.')
})

test('Escape closes an empty card, and asks before it discards what was entered', async () => {
    const empty = await card()
    escapeDialog()
    assert.equal(empty.layer.classList.contains('open'), false)
    const { layer, type } = await card()
    const asked = () => layer.querySelector('.dlg-over')
    type('name', 'Juno')
    escapeDialog()
    assert.ok(asked())
    assert.equal(doc.activeElement, asked().querySelector('[data-no]'), 'Enter after it keeps what was entered')
    escapeDialog()
    assert.equal(asked(), null)
    assert.equal(layer.classList.contains('open'), true)
    escapeDialog()
    await asked().querySelector('[data-yes]').click()
    await flush()
    assert.equal(layer.classList.contains('open'), false)
})

test('a failure is said in the card, which keeps the keyboard and takes another try', async () => {
    let answer = { error: 'disk full /home/x', code: 'not_created' }
    const { d, made, type, at, status, layer } = await card({ '/api/agent/identity': () => answer })
    const submit = async () => { d.onkeydown({ key: 'Enter', ctrlKey: true, target: at('name'), preventDefault() {}, stopPropagation() {} }); await flush() }
    type('name', 'Juno')
    at('name').focus()
    await submit()
    assert.equal(status(), '✕ It was not created. Try again')
    assert.equal(doc.activeElement, at('name'))
    assert.ok(!d.inert)
    answer = { error: 'C:/x is not empty', code: 'workspace_refused' }
    await submit()
    assert.equal(status(), '✕ This folder cannot be its own folder. Choose an empty one')
    answer = { identity: 'juno', name: 'Juno' }
    await submit()
    assert.deepEqual(made, ['juno'])
    assert.equal(layer.classList.contains('open'), false)
})

test('what the host says cannot be is said while it is typed, and is not sent', async () => {
    const { d, type, status } = await card()
    type('name', 'nova')
    await flush()
    assert.equal(status(), '✕ Another agent is called nova. Enter another name')
    assert.equal(d.querySelector('[data-create]').disabled, true)
    d.onkeydown({ key: 'Enter', ctrlKey: true, target: d, preventDefault() {}, stopPropagation() {} })
    assert.equal(requests.some((one) => one.url === '/api/agent/identity'), false)
    type('name', 'Nova 2')
    await flush()
    assert.deepEqual([status(), d.querySelector('[data-create]').disabled], ['', false])
})

test('an answer to what was typed before says nothing of what is typed now', async () => {
    const waiting = []
    const { type, status, d } = await card()
    const presets = answers['/api/agent/presets']
    answers['/api/agent/presets'] = (body) => new Promise((done) => waiting.push(() => done(presets(body))))
    type('name', 'nova')
    type('name', 'Juno')
    await flush()
    waiting[1]()
    await flush()
    waiting[0]()
    await flush()
    assert.deepEqual([status(), d.querySelector('[data-create]').disabled], ['', false])
})

test('a name that was taken in the meantime is said as the host says it', async () => {
    const { d, type, at, status } = await card({ '/api/agent/identity': { error: 'Another agent is called Juno. Enter another name', code: 'name_taken' } })
    type('name', 'Juno')
    await flush()
    d.onkeydown({ key: 'Enter', ctrlKey: true, target: at('name'), preventDefault() {}, stopPropagation() {} })
    await flush()
    assert.equal(status(), '✕ Another agent is called Juno. Enter another name')
})

test('an import that fails says what to do, and what the host said is in the details', async () => {
    resetState()
    answers = { '/api/app/elsewhere': { found: [] }, '/api/agent/take': { error: "ValueError: no identity there", fix: 'a <share> link', code: 'ValueError' } }
    await importDialog({})
    const d = doc.body.querySelector('.dlg')
    const said = () => d.querySelector('.src-said')
    await d.querySelector('[data-default]').click()
    assert.equal(said().querySelector('.c-failed').textContent, '✕ Select an option or enter a source')
    d.querySelector('input').value = 'C:/x.png'
    await d.querySelector('[data-default]').click()
    await flush()
    assert.equal(said().querySelector('.c-failed').textContent, '✕ It was not imported. Check the source, then try again')
    assert.match(said().querySelector('pre').textContent, /^ValueError: no identity there\na (<|&lt;)share/)
    assert.ok(said().querySelector('[data-copy]'))
})
