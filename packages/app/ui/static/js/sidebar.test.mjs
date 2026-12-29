import test from 'node:test'
import assert from 'node:assert/strict'

// Stub browser globals required at module load (do not assign globalThis.navigator in Node 24+)
const store = new Map()
globalThis.window = globalThis
globalThis.location = { search: '', href: 'http://localhost/' }
globalThis.history = { replaceState() {} }
globalThis.localStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => { store.set(k, String(v)) },
    removeItem: (k) => { store.delete(k) },
}

const sidebar = await import('./sidebar.js')
const { prefs } = await import('./prefs.js')

test('toggleSearch opens and closes cleanly even when focus moves to the search button, and clears query', () => {
    const makeClasses = () => {
        const set = new Set()
        return {
            add: (c) => set.add(c),
            remove: (c) => set.delete(c),
            contains: (c) => set.has(c),
            toggle: (c, force) => { if (force === undefined) { if (set.has(c)) set.delete(c); else set.add(c) } else if (force) set.add(c); else set.delete(c) },
        }
    }
    const findEl = { value: '', classList: makeClasses(), focused: false, selected: false, focus() { this.focused = true }, select() { this.selected = true } }
    const btnEl = { classList: makeClasses(), attrs: {}, setAttribute(k, v) { this.attrs[k] = String(v) } }
    const prevDoc = globalThis.document
    let refreshed = 0
    globalThis.document = {
        activeElement: btnEl,
        querySelector(sel) {
            if (sel === '.pg-find') return findEl
            if (sel === '.pg-ic.search-btn') return btnEl
            return null
        },
        querySelectorAll: () => [],
    }
    const fakeApp = {
        showSide() {},
        refreshList() { refreshed += 1 },
        chats: [],
        workspaces: [],
        life: { busy: [] },
        identity: { id: 'default', name: 'Harness' },
    }
    try {
        // First click opens search, focuses input, and highlights button
        assert.equal(sidebar.toggleSearch(fakeApp), true)
        assert.equal(findEl.classList.contains('on'), true)
        assert.equal(findEl.focused, true)
        assert.equal(btnEl.classList.contains('on'), true)
        assert.equal(btnEl.attrs['aria-pressed'], 'true')

        // Simulate user typing a query, then clicking search button (focus is now on btnEl, NOT findEl)
        findEl.value = 'git'
        globalThis.document.activeElement = btnEl
        assert.equal(sidebar.toggleSearch(fakeApp), false)
        assert.equal(findEl.classList.contains('on'), false)
        assert.equal(findEl.value, '')
        assert.equal(btnEl.classList.contains('on'), false)
        assert.equal(btnEl.attrs['aria-pressed'], 'false')
        assert.equal(refreshed, 1)

        // Opening again and pressing Escape while unfocused also closes cleanly
        assert.equal(sidebar.toggleSearch(fakeApp), true)
        globalThis.document.activeElement = null
        assert.equal(sidebar.escape(fakeApp), true)
        assert.equal(findEl.classList.contains('on'), false)
        assert.equal(btnEl.attrs['aria-pressed'], 'false')
    } finally {
        globalThis.document = prevDoc
    }
})

test('the list holds the main conversation, the workspaces with their state, and what is said with others, a partner by its name', async () => {
    const { setLanguage } = await import('./i18n.js')
    const prevDoc = globalThis.document
    const listEl = { innerHTML: '' }
    globalThis.document = { documentElement: {}, activeElement: null, querySelector: (sel) => (sel === '.pg-list' ? listEl : null), querySelectorAll: () => [] }
    const path = '/App/terminal/%2Frepo'
    const app = {
        chats: [
            { chat: 'qq/1', kind: 'place', title: 'QQ · <b>friends</b>', updated: 20, unread: 2 },
            { chat: 'main', kind: 'main', updated: 10 },
            { chat: 'qq/2', kind: 'place', title: 'QQ · work', updated: 30 },
            { chat: 'c-7', kind: 'place', place: 'harness', thing: 'private:mika-7f', title: 'Mika', updated: 5 },
        ],
        workspaces: [{ workspace: path, title: 'repo', state: 'connected', running: 0, place: { folder: '/repo' } },
            { workspace: '/App/terminal/far', title: '<i>srv</i> @ far', state: 'disconnected', running: 0, place: { ssh: { target: 'ada@far', folder: '/srv' } } }],
        life: { busy: ['qq/2'] }, identities: [{ id: 'neon', name: 'Neon' }, { id: 'mika-7f', name: 'Mika' }],
        identity: { id: 'neon', name: 'Neon' }, chat: path, view: 'chat', section: null,
    }
    try {
        setLanguage('en')
        prefs.set('side.view', null)
        sidebar.draw(app)
        const html = listEl.innerHTML
        const order = ['data-chat="main"', `data-workspace="${path}"`, 'data-workspace="/App/terminal/far"', 'data-chat="qq/2"', 'data-chat="qq/1"', 'data-chat="c-7"'].map((part) => html.indexOf(part))
        assert.deepEqual(order, [...order].sort((a, b) => a - b))
        assert.ok(order.every((at) => at >= 0))
        assert.match(html, /data-act="chat-open" data-arg="\/App\/terminal\/%2Frepo" aria-current="page"[^>]*>.*<span>repo<\/span>/)
        assert.match(html, /<span>&lt;i&gt;srv&lt;\/i&gt; @ far<\/span><span class="chat-meta">Disconnected<\/span>/)
        assert.match(html, /&lt;b&gt;friends/)
        assert.match(html, /<span>With others<\/span>[\s\S]*data-arg="c-7"[^>]*><span class="chat-line"><span class="chat-face">.*<span class="chat-name">Mika<\/span>/)
        assert.doesNotMatch(html, /mika-7f/)
        assert.deepEqual([...html.matchAll(/data-act="chat-menu"[^>]*data-arg="([^"]+)"/g)].map((m) => m[1]), ['main', 'c-7'])
        assert.doesNotMatch(html, /chat-new|archive/)
        app.chat = 'main'
        prefs.set('side.view', { filter: 'unread' })
        sidebar.draw(app)
        assert.doesNotMatch(listEl.innerHTML, /class="ws-head on"/)
        assert.match(listEl.innerHTML, /data-chat="qq\/1"/)
        assert.doesNotMatch(listEl.innerHTML, /data-chat="qq\/2"/)
        assert.match(listEl.innerHTML, /data-chat="main"/)
    } finally {
        prefs.set('side.view', null)
        globalThis.document = prevDoc
    }
})

test('the branches are under the main conversation, each with its own menu, and one that is not to be shown is not', async () => {
    const { setLanguage } = await import('./i18n.js')
    const prevDoc = globalThis.document, listEl = { innerHTML: '' }
    globalThis.document = { documentElement: {}, activeElement: null, querySelector: (sel) => (sel === '.pg-list' ? listEl : null), querySelectorAll: () => [] }
    const branch = (n, more) => ({ chat: `c-${n}`, kind: 'branch', title: `<${n}>`, updated: n, branched: { chat: 'main' }, ...more })
    const app = { chats: [{ chat: 'main', kind: 'main', updated: 10 }, branch(1, { unread: 1 }), branch(2), branch(3, { hidden: true }), { chat: 'qq', kind: 'place', title: 'QQ', updated: 1 }],
        workspaces: [], life: { busy: [] }, identities: [], identity: { id: 'neon', name: 'Neon' }, chat: 'main', view: 'chat', section: null }
    const rows = () => [...listEl.innerHTML.matchAll(/class="pg-row([^"]*)" data-chat="([^"]+)"/g)].map((m) => [m[2], m[1].includes('branch')])
    try {
        setLanguage('en')
        prefs.set('side.view', null)
        sidebar.draw(app)
        assert.deepEqual(rows(), [['main', false], ['c-2', true], ['c-1', true], ['qq', false]])
        assert.equal(listEl.innerHTML.match(/data-act="chat-menu"/g).length, 3)
        assert.match(listEl.innerHTML, /&lt;1&gt;<\/span><span class="chat-meta"><span class="dot"/)
        app.chat = 'c-3'
        sidebar.draw(app)
        assert.deepEqual(rows().map(([chat]) => chat), ['main', 'c-3', 'c-2', 'c-1', 'qq']) // while it is open
        assert.deepEqual(sidebar.branchItems('neon', app.chats[1], () => {}).map((item) => item.label), ['Rename', 'Hide'])
    } finally {
        globalThis.document = prevDoc
    }
})

test('a list that could not be read says why and can be tried again', async () => {
    const api = await import('./api.js')
    const prevDoc = globalThis.document
    const listEl = { innerHTML: '' }
    globalThis.document = { activeElement: null, querySelector: (sel) => (sel === '.pg-list' ? listEl : null), querySelectorAll: () => [] }
    try {
        api.failed.set('/api/agent/chats', { status: 503, code: 'no_life', error: 'RuntimeError: boom', fix: 'the-harness host restart starts it' })
        sidebar.draw({ chats: [], workspaces: [], life: { busy: [] }, identity: { id: 'default' }, chat: 'main', view: 'chat', section: null })
        assert.match(listEl.innerHTML, /data-act="chats-retry"/)
        assert.match(listEl.innerHTML, /RuntimeError: boom/)
    } finally {
        api.failed.delete('/api/agent/chats')
        globalThis.document = prevDoc
    }
})
