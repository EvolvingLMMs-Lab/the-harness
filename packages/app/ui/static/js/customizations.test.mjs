import assert from 'node:assert/strict'
import test from 'node:test'

const requests = []
const store = new Map()

class MockEl {
    constructor(tag = 'div') {
        this.tagName = tag.toUpperCase()
        this.className = ''
        this.innerHTML = ''
        this.hidden = false
        this.disabled = false
        this.value = ''
        this.dataset = {}
        this.onclick = null
        this.oninput = null
        this.classList = { toggle() {}, add() {}, remove() {}, contains: () => false }
    }
    querySelector(sel) {
        if (sel === '.cu-body') return this._body || (this._body = new MockEl('div'))
        if (sel === '[data-mem-list]') return this._list || (this._list = new MockEl('div'))
        if (sel === '[data-mem-detail]') return this._detail || (this._detail = new MockEl('div'))
        return null
    }
    querySelectorAll() { return [] }
}

const hostEl = new MockEl('section')
const updEl = new MockEl('div')

globalThis.window = globalThis
globalThis.location = { search: '', href: 'http://localhost/' }
globalThis.history = { replaceState() {} }
globalThis.localStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => { store.set(k, String(v)) },
    removeItem: (k) => { store.delete(k) },
}
globalThis.document = {
    body: new MockEl('body'),
    createElement: (t) => new MockEl(t),
    querySelector: (sel) => {
        if (sel === '.pg-custom') return hostEl
        if (sel === '.pg-upd') return updEl
        return null
    },
    querySelectorAll: () => [],
}
const realSetTimeout = globalThis.setTimeout
globalThis.setTimeout = (...args) => {
    const t = realSetTimeout(...args)
    if (t && typeof t.unref === 'function') t.unref()
    return t
}

globalThis.fetch = async (url, init = {}) => {
    requests.push({ url: String(url), method: init.method || 'GET', body: init.body ? JSON.parse(init.body) : null })
    const payload = String(url).startsWith('/api/app/rules')
        ? { identity: 'gemini', project: null, place: null, files: [{ scope: 'global', name: 'AGENTS.md', path: '/AGENTS.md', exists: true, text: '' }] }
        : { version: '0.87.0', mode: 'auto', installer: 'desktop', shell: { phase: 'idle' } }
    return {
        ok: true,
        status: 200,
        statusText: 'OK',
        json: async () => payload,
        text: async () => JSON.stringify(payload),
    }
}

const customizations = await import('./customizations.js')
const update = await import('./update.js')

function makeApp({ chat = 'main', draft = null } = {}) {
    const app = {
        identity: { id: 'gemini', name: 'gemini' },
        identities: [{ id: 'gemini', name: 'gemini' }],
        chat,
        draft,
        view: 'chat',
        section: null,
        isDraft: (c = app.chat) => c === '__draft__',
        chatScope: (c = app.chat) => (
            app.isDraft(c)
                ? (app.draft && app.draft.place ? { place: app.draft.place } : {})
                : { chat: c }
        ),
    }
    return app
}

test('customizations rules & memory tabs never send chat=__draft__ and preserve draft place', async () => {
    requests.length = 0
    await customizations.open(makeApp({ chat: '__draft__', draft: { place: null } }), 'rules')
    assert.equal(requests.length, 1)
    assert.equal(requests[0].url, '/api/app/rules?identity=gemini')

    requests.length = 0
    await customizations.open(makeApp({ chat: '__draft__', draft: { place: 'harness-policy' } }), 'rules')
    assert.equal(requests.length, 1)
    assert.equal(requests[0].url, '/api/app/rules?identity=gemini&place=harness-policy')

    requests.length = 0
    await customizations.open(makeApp({ chat: '__draft__', draft: { place: 'harness-policy' } }), 'memory')
    assert.equal(requests.length, 1)
    assert.equal(requests[0].url, '/api/app/rules?identity=gemini&place=harness-policy')

    requests.length = 0
    await customizations.open(makeApp({ chat: 'chat-123' }), 'rules')
    assert.equal(requests.length, 1)
    assert.equal(requests[0].url, '/api/app/rules?identity=gemini&chat=chat-123')
})

test('update polling never sends chat=__draft__', async () => {
    requests.length = 0
    await update.refresh(makeApp({ chat: '__draft__', draft: { place: 'harness-policy' } }))
    assert.equal(requests.length, 1)
    assert.equal(requests[0].url, '/api/app/update?chat=main')

    requests.length = 0
    await update.about(makeApp({ chat: '__draft__' }), () => '')
    assert.equal(requests.length, 1)
    assert.equal(requests[0].url, '/api/app/update?chat=main')
})
