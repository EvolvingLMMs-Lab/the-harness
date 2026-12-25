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

test('reorderProjectIds reorders visible projects while keeping hidden projects in original slots', () => {
    const all = ['p1', 'p2', 'p3', 'p4']
    // Full visible list: drag p3 before p1
    assert.deepEqual(sidebar.reorderProjectIds(all, all, 'p3', 'p1', 'before'), ['p3', 'p1', 'p2', 'p4'])
    // Drag p1 after p4
    assert.deepEqual(sidebar.reorderProjectIds(all, all, 'p1', 'p4', 'after'), ['p2', 'p3', 'p4', 'p1'])
    // No-op moves return null (dropping right where it already is)
    assert.equal(sidebar.reorderProjectIds(all, all, 'p2', 'p1', 'after'), null)
    assert.equal(sidebar.reorderProjectIds(all, all, 'p2', 'p3', 'before'), null)
    assert.equal(sidebar.reorderProjectIds(all, all, 'p2', 'p2', 'before'), null)

    // Filtered subset (p2 and p4 hidden): dragging p3 before p1 swaps only visible slots, preserving p2 and p4 positions
    assert.deepEqual(sidebar.reorderProjectIds(all, ['p1', 'p3'], 'p3', 'p1', 'before'), ['p3', 'p2', 'p1', 'p4'])

    // moveProjectByDelta moves up/down cleanly and blocks out-of-bounds
    assert.deepEqual(sidebar.moveProjectByDelta(all, all, 'p2', -1), ['p2', 'p1', 'p3', 'p4'])
    assert.deepEqual(sidebar.moveProjectByDelta(all, all, 'p2', 1), ['p1', 'p3', 'p2', 'p4'])
    assert.equal(sidebar.moveProjectByDelta(all, all, 'p1', -1), null)
    assert.equal(sidebar.moveProjectByDelta(all, all, 'p4', 1), null)
})

test('applyPlacesOrder reorders folder/ssh projects while preserving non-project place slots', () => {
    const places = [
        { id: 'p1', kind: 'folder' },
        { id: 'qq', kind: 'qq' },
        { id: 'p2', kind: 'ssh' },
        { id: 'p3', kind: 'folder' },
        { id: 'browser', kind: 'browser' },
    ]
    const next = sidebar.applyPlacesOrder(places, ['p3', 'p1', 'p2'])
    assert.deepEqual(next.map((p) => p.id), ['p3', 'qq', 'p1', 'p2', 'browser'])
    // Unlisted project preserved at end of project slots
    const partial = sidebar.applyPlacesOrder(places, ['p2'])
    assert.deepEqual(partial.map((p) => p.id), ['p2', 'qq', 'p1', 'p3', 'browser'])
})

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
        life: { places: [], busy: [] },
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

test('the list holds the main conversation, the projects, and what is on connected platforms, which has no menu', async () => {
    const { setLanguage } = await import('./i18n.js')
    const prevDoc = globalThis.document
    const listEl = { innerHTML: '' }
    globalThis.document = { documentElement: {}, activeElement: null, querySelector: (sel) => (sel === '.pg-list' ? listEl : null), querySelectorAll: () => [] }
    let picked = 'p1'
    const app = {
        chats: [
            { chat: 'qq/1', kind: 'place', title: 'QQ · <b>friends</b>', updated: 20, unread: 2 },
            { chat: 'main', kind: 'main', updated: 10 },
            { chat: 'qq/2', kind: 'place', title: 'QQ · work', updated: 30 },
        ],
        life: { places: [{ id: 'p1', kind: 'folder', title: 'folder · repo', folder: '/repo' }, { id: 'web', kind: 'browser', title: 'Browser' }], busy: ['qq/2'] },
        identity: { id: 'neon', name: 'Neon' }, chat: 'main', view: 'chat', section: null,
        pickedPlace: () => picked,
    }
    try {
        setLanguage('en')
        prefs.set('side.view', null)
        sidebar.draw(app)
        const html = listEl.innerHTML
        const order = ['data-chat="main"', 'data-project="p1"', 'data-chat="qq/2"', 'data-chat="qq/1"'].map((part) => html.indexOf(part))
        assert.deepEqual(order, [...order].sort((a, b) => a - b))
        assert.ok(order.every((at) => at >= 0))
        assert.match(html, /data-act="project-pick" data-arg="p1" aria-pressed="true"[^>]*>.*<span>repo<\/span>/)
        assert.match(html, /&lt;b&gt;friends/)
        assert.doesNotMatch(html, /data-project="web"|chat-menu|project-new-chat|chat-new|archive/)
        picked = null
        prefs.set('side.view', { filter: 'unread' })
        sidebar.draw(app)
        assert.match(listEl.innerHTML, /aria-pressed="false"/)
        assert.match(listEl.innerHTML, /data-chat="qq\/1"/)
        assert.doesNotMatch(listEl.innerHTML, /data-chat="qq\/2"/)
        assert.match(listEl.innerHTML, /data-chat="main"/)
    } finally {
        prefs.set('side.view', null)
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
        sidebar.draw({ chats: [], life: { places: [], busy: [] }, identity: { id: 'default' }, chat: 'main', view: 'chat', section: null })
        assert.match(listEl.innerHTML, /data-act="chats-retry"/)
        assert.match(listEl.innerHTML, /RuntimeError: boom/)
    } finally {
        api.failed.delete('/api/agent/chats')
        globalThis.document = prevDoc
    }
})
