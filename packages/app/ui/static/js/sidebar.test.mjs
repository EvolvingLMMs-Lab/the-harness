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

test('isEmptyDraftGhost hides legacy unstarted default-titled chats only', () => {
    const ghost = { chat: 'chat-1', kind: 'new', title: '新对话', title_source: 'default', workspace_locked: false, busy: false }
    assert.equal(sidebar.isEmptyDraftGhost(ghost, 'main'), true)
    assert.equal(sidebar.isEmptyDraftGhost(ghost, 'chat-1'), false)
    assert.equal(sidebar.isEmptyDraftGhost({ ...ghost, workspace_locked: true }, 'main'), false)
    assert.equal(sidebar.isEmptyDraftGhost({ ...ghost, busy: true }, 'main'), false)
    assert.equal(sidebar.isEmptyDraftGhost({ ...ghost, title_source: 'user', title: 'Custom' }, 'main'), false)
    assert.equal(sidebar.isEmptyDraftGhost({ chat: 'main', kind: 'main', title: 'Main', title_source: 'default' }, 'other'), false)
})

test('sliceProjectChats caps at 5 by default, preserves active tail chat, and toggles expand/collapse', () => {
    const chats = Array.from({ length: 8 }, (_, i) => ({ chat: `c-${i + 1}`, title: `Chat ${i + 1}` }))

    const collapsed = sidebar.sliceProjectChats(chats, { expanded: false, activeChat: 'c-1' })
    assert.deepEqual(collapsed.shown.map((c) => c.chat), ['c-1', 'c-2', 'c-3', 'c-4', 'c-5'])
    assert.equal(collapsed.hiddenCount, 3)
    assert.equal(collapsed.canCollapse, false)

    // Active chat beyond limit remains visible so user never loses selection highlight
    const withTailActive = sidebar.sliceProjectChats(chats, { expanded: false, activeChat: 'c-7' })
    assert.deepEqual(withTailActive.shown.map((c) => c.chat), ['c-1', 'c-2', 'c-3', 'c-4', 'c-5', 'c-7'])
    assert.equal(withTailActive.hiddenCount, 2)

    const expanded = sidebar.sliceProjectChats(chats, { expanded: true, activeChat: 'c-1' })
    assert.equal(expanded.shown.length, 8)
    assert.equal(expanded.hiddenCount, 0)
    assert.equal(expanded.canCollapse, true)

    // Filtering/searching never truncates
    const filtered = sidebar.sliceProjectChats(chats, { expanded: false, filtering: true })
    assert.equal(filtered.shown.length, 8)
    assert.equal(filtered.hiddenCount, 0)
    assert.equal(filtered.canCollapse, false)
})

test('pruneNavHistory removes deleted chats, collapses adjacent duplicates, and preserves cursor', () => {
    assert.deepEqual(
        sidebar.pruneNavHistory(['main', 'c-1', 'main', 'c-2'], 2, 'c-1'),
        { history: ['main', 'c-2'], index: 0 },
    )
    assert.deepEqual(
        sidebar.pruneNavHistory(['main', 'c-1', 'c-2'], 2, 'c-2'),
        { history: ['main', 'c-1'], index: 1 },
    )
    assert.deepEqual(
        sidebar.pruneNavHistory(['c-1'], 0, 'c-1'),
        { history: [], index: -1 },
    )
})

test('showProjectPlaceChat hides untouched place shells and reveals active or run autonomous chats', () => {
    const shell = { chat: 'place-repo', kind: 'place', place: 'repo', has_turns: false, busy: false, unread: 0 }
    assert.equal(sidebar.showProjectPlaceChat(shell, { currentChat: 'main' }), false)
    assert.equal(sidebar.showProjectPlaceChat({ ...shell, has_turns: true }, { currentChat: 'main' }), true)
    assert.equal(sidebar.showProjectPlaceChat({ ...shell, busy: true }, { currentChat: 'main' }), true)
    assert.equal(sidebar.showProjectPlaceChat(shell, { currentChat: 'main', busy: new Set(['place-repo']) }), true)
    assert.equal(sidebar.showProjectPlaceChat({ ...shell, unread: 1 }, { currentChat: 'main' }), true)
    assert.equal(sidebar.showProjectPlaceChat(shell, { currentChat: 'place-repo' }), true)
    assert.equal(sidebar.showProjectPlaceChat({ chat: 'chat-1', kind: 'new', has_turns: true }, { currentChat: 'main' }), false)
})

test('isHiddenPlaceShell hides untouched connected project and disconnected orphan place shells', () => {
    const projectIds = new Set(['ssh-jd-weiyang-weiyang'])
    const connectedPlaceIds = new Set(['ssh-jd-weiyang-weiyang', 'qq'])
    const orphanShell = { chat: 'place-ssh-jd-weiyang', kind: 'place', place: 'ssh-jd-weiyang', has_turns: false, busy: false, unread: 0 }
    const connectedProjectShell = { chat: 'place-ssh-jd-weiyang-weiyang', kind: 'place', place: 'ssh-jd-weiyang-weiyang', has_turns: false, busy: false, unread: 0 }
    const channelPlace = { chat: 'place-qq-1', kind: 'place', place: 'qq', has_turns: false, busy: false, unread: 0 }

    assert.equal(sidebar.isHiddenPlaceShell(orphanShell, { projectIds, connectedPlaceIds, currentChat: 'main' }), true)
    assert.equal(sidebar.isHiddenPlaceShell({ ...orphanShell, has_turns: true }, { projectIds, connectedPlaceIds, currentChat: 'main' }), false)
    assert.equal(sidebar.isHiddenPlaceShell(orphanShell, { projectIds, connectedPlaceIds, currentChat: 'place-ssh-jd-weiyang' }), false)
    assert.equal(sidebar.isHiddenPlaceShell(connectedProjectShell, { projectIds, connectedPlaceIds, currentChat: 'main' }), true)
    assert.equal(sidebar.isHiddenPlaceShell({ ...connectedProjectShell, has_turns: true }, { projectIds, connectedPlaceIds, currentChat: 'main' }), false)
    assert.equal(sidebar.isHiddenPlaceShell(channelPlace, { projectIds, connectedPlaceIds, currentChat: 'main' }), false)
    assert.equal(sidebar.isHiddenPlaceShell({ chat: 'chat-1', kind: 'new', place: 'ssh-jd-weiyang' }, { projectIds, connectedPlaceIds, currentChat: 'main' }), false)
})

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

test('sidebar renders Diagnose & fix button when /api/agent/chats fails with no_life', async () => {
    const api = await import('./api.js')
    assert.equal(typeof api.agent.recover, 'function')

    const prevDoc = globalThis.document
    const listEl = { innerHTML: '' }
    const stubEl = () => ({ textContent: '', innerHTML: '', classList: { toggle() {} }, setAttribute() {}, removeAttribute() {} })
    globalThis.document = {
        querySelector: (sel) => (sel === '.pg-list' ? listEl : (sel === '.pg-me b' || sel === '.pg-me small' ? stubEl() : null)),
        querySelectorAll: () => [],
    }
    const fakeApp = {
        chats: [],
        approvals: [],
        life: { places: [], busy: [] },
        identity: { id: 'default', name: 'Harness' },
        chat: 'main',
        view: 'chat',
        section: '',
    }
    try {
        api.failed.set('/api/agent/chats', {
            status: 503,
            code: 'no_life',
            error: "the agent's life does not run in this session host (RuntimeError: boom)",
            fix: 'the-harness host restart starts it',
        })
        sidebar.draw(fakeApp)
        assert.match(listEl.innerHTML, /data-act="chats-retry"/)
        assert.match(listEl.innerHTML, /data-act="chats-diagnose"/)
        assert.match(listEl.innerHTML, /RuntimeError: boom/)

        api.failed.set('/api/agent/chats', {
            status: 500,
            code: 'other_error',
            error: 'temporary error',
            fix: '',
        })
        sidebar.draw(fakeApp)
        assert.match(listEl.innerHTML, /data-act="chats-retry"/)
        assert.doesNotMatch(listEl.innerHTML, /data-act="chats-diagnose"/)
    } finally {
        api.failed.delete('/api/agent/chats')
        globalThis.document = prevDoc
    }
})

test('sub-chats share CHAT_GROUP_PREVIEW_LIMIT slicing SSOT and always collapse even when a child is active or busy', () => {
    assert.equal(sidebar.CHAT_GROUP_PREVIEW_LIMIT, 5)
    assert.equal(sidebar.PROJECT_PREVIEW_LIMIT, sidebar.CHAT_GROUP_PREVIEW_LIMIT)
    assert.equal(sidebar.sliceProjectChats, sidebar.sliceChatGroup)

    const prevDoc = globalThis.document
    const listEl = { innerHTML: '', _html: '' }
    const stubEl = () => ({ textContent: '', innerHTML: '', classList: { toggle() {} }, setAttribute() {}, removeAttribute() {}, querySelector: () => null })
    globalThis.document = {
        activeElement: null,
        querySelector: (sel) => (sel === '.pg-list' ? listEl : (sel === '.pg-me b' || sel === '.pg-me small' ? stubEl() : null)),
        querySelectorAll: () => [],
    }
    const now = Math.floor(Date.now() / 1000)
    const subChats = Array.from({ length: 7 }, (_, i) => ({
        chat: `sub-${i + 1}`,
        kind: 'new',
        title: `Sub task ${i + 1}`,
        parent_chat: 'main',
        created_by: 'agent',
        updated: now - i * 60,
        busy: i === 0,
    }))
    const fakeApp = {
        chats: [
            { chat: 'main', kind: 'main', title: '主对话', updated: now, children_count: 7 },
            ...subChats,
        ],
        approvals: [],
        life: { places: [], busy: ['sub-1'] },
        identity: { id: 'neon', name: 'Neon' },
        chat: 'sub-7',
        view: 'chat',
        section: '',
    }
    try {
        prefs.set('chat.collapsedParents', null)
        sidebar.draw(fakeApp)
        // Preview slices to 5 + active tail child (sub-7), leaving 1 hidden and showing shared group-more button.
        assert.match(listEl.innerHTML, /data-chat="sub-1"/)
        assert.match(listEl.innerHTML, /data-chat="sub-5"/)
        assert.doesNotMatch(listEl.innerHTML, /data-chat="sub-6"/)
        assert.match(listEl.innerHTML, /data-chat="sub-7"/)
        assert.match(listEl.innerHTML, /data-act="group-more" data-group="sub" data-arg="main"/)

        // Persisted collapse MUST collapse even while sub-1 is busy and sub-7 is active.
        prefs.set('chat.collapsedParents', ['main'])
        sidebar.draw(fakeApp)
        assert.doesNotMatch(listEl.innerHTML, /class="pg-sublist"/)
        assert.match(listEl.innerHTML, /class="sub-tog is-closed[^"]*has-busy[^"]*"/)

        // expandParent clears collapsed state cleanly (SSOT parity with expandProject).
        sidebar.expandParent('main')
        sidebar.draw(fakeApp)
        assert.match(listEl.innerHTML, /class="pg-sublist"/)
    } finally {
        prefs.set('chat.collapsedParents', null)
        globalThis.document = prevDoc
    }
})

test('background status pill is hidden when idle, formats ZH/EN labels, renders popover, and invokes stopBackground', async () => {
    const i18n = await import('./i18n.js')
    const api = await import('./api.js')
    const prevDoc = globalThis.document
    const prevLang = i18n.language()
    const prevStopBg = api.agent.stopBackground

    const stubEl = () => ({ hidden: true, innerHTML: '', _html: '', textContent: '', querySelector: () => null })
    const bgEl = stubEl()
    const meB = stubEl(), meSmall = stubEl()
    globalThis.document = {
        documentElement: { lang: 'en' },
        querySelector: (sel) => (sel === '.pg-bg' ? bgEl : sel === '.pg-me b' ? meB : sel === '.pg-me small' ? meSmall : null),
        querySelectorAll: () => [],
    }
    const nowSec = 1000
    const fakeApp = {
        identity: { id: 'neon', name: 'Neon' },
        chats: [
            { chat: 'main', kind: 'main', title: 'Main conversation' },
            { chat: 'chat-42', kind: 'new', title: 'Fix build' },
        ],
        life: { background: { busy: false, stopping: false, tasks: [] } },
        kicked: 0,
        refreshed: 0,
        kick() { this.kicked += 1 },
        refreshList() { this.refreshed += 1 },
    }
    try {
        // 1. Completely hidden when idle.
        assert.equal(sidebar.backgroundSummary(fakeApp.life.background), null)
        assert.equal(sidebar.renderBackgroundPillHtml(fakeApp.life.background), '')
        sidebar.drawFoot(fakeApp)
        assert.equal(bgEl.hidden, true)
        assert.equal(bgEl.innerHTML, '')

        // 2. EN labels for review, dream, stopping, and fallback.
        i18n.setLanguage('en')
        const revBg = { busy: true, stopping: false, tasks: [{ id: 't1', kind: 'review', target_chat: 'chat-42', started: nowSec - 15 }] }
        const dreamBg = { busy: true, stopping: false, tasks: [{ id: 't2', kind: 'dream', target_chat: null, started: nowSec - 95 }] }
        const stopBg = { busy: true, stopping: true, tasks: [{ id: 't1', kind: 'review', target_chat: 'chat-42', started: nowSec - 15 }] }
        assert.equal(sidebar.backgroundSummary(revBg).label, 'Learning')
        assert.equal(sidebar.backgroundSummary(dreamBg).label, 'Consolidating')
        assert.equal(sidebar.backgroundSummary(stopBg).label, 'Stopping…')
        assert.equal(sidebar.backgroundSummary({ busy: true, stopping: false, tasks: [] }).label, 'Background')

        // 3. ZH labels for review, dream, stopping.
        i18n.setLanguage('zh')
        assert.equal(sidebar.backgroundSummary(revBg).label, '学习中')
        assert.equal(sidebar.backgroundSummary(dreamBg).label, '整理中')
        assert.equal(sidebar.backgroundSummary(stopBg).label, '正在停止…')

        // 4. drawFoot renders pill when active, and popover includes task kind, target chat title, elapsed, and Stop button.
        i18n.setLanguage('en')
        fakeApp.life.background = revBg
        sidebar.drawFoot(fakeApp)
        assert.equal(bgEl.hidden, false)
        assert.match(bgEl.innerHTML, /class="pg-bg-pill"/)
        assert.match(bgEl.innerHTML, /Learning/)

        const popHtml = sidebar.renderBackgroundPopoverHtml(fakeApp, revBg, { nowSec })
        assert.match(popHtml, /Learning/)
        assert.match(popHtml, /Fix build/)
        assert.match(popHtml, /15s/)
        assert.match(popHtml, /data-act="bg-stop"/)
        assert.match(popHtml, />Stop</)

        // 5. stopBackgroundFromUi calls agent.stopBackground(id, false), marks stopping, and calls kick().
        const calls = []
        api.agent.stopBackground = async (id, force) => {
            calls.push([id, force])
            return { ok: true, data: { stopped: true, stopping: true, tasks: 1 } }
        }
        const res = await sidebar.stopBackgroundFromUi(fakeApp)
        assert.equal(res.ok, true)
        assert.deepEqual(calls, [['neon', false]])
        assert.equal(fakeApp.life.background.stopping, true)
        assert.equal(fakeApp.kicked, 1)
        assert.match(bgEl.innerHTML, /Stopping…/)
    } finally {
        api.agent.stopBackground = prevStopBg
        i18n.setLanguage(prevLang)
        globalThis.document = prevDoc
    }
})

test('openBgPopover mounts .pg-bg-pop via overlayHost() and closeBgPopover restores anchor state', () => {
    const prevDoc = globalThis.document
    const prevWinAdd = globalThis.window.addEventListener
    const prevWinRm = globalThis.window.removeEventListener
    const makeContainer = (tag) => {
        const children = []
        return {
            tagName: tag,
            children,
            append(...nodes) {
                for (const n of nodes) {
                    n.parentNode = this
                    children.push(n)
                }
            },
            contains(target) {
                return target === this || children.includes(target)
            },
        }
    }
    const body = makeContainer('BODY')
    const modalDialog = makeContainer('DIALOG')
    let openDialogs = [modalDialog]
    const attrs = new Map()
    let focused = false
    const anchor = {
        setAttribute(k, v) { attrs.set(k, String(v)) },
        getAttribute(k) { return attrs.get(k) ?? null },
        getBoundingClientRect: () => ({ left: 12, right: 200, top: 680, bottom: 706, width: 188, height: 26 }),
        focus() { focused = true },
    }
    globalThis.window.addEventListener = () => {}
    globalThis.window.removeEventListener = () => {}
    globalThis.document = {
        body,
        createElement(tag) {
            const node = {
                tagName: tag.toUpperCase(),
                className: '',
                innerHTML: '',
                style: {},
                offsetWidth: 240,
                offsetHeight: 96,
                parentNode: null,
                attrs: new Map(),
                setAttribute(k, v) { this.attrs.set(k, String(v)) },
                remove() {
                    if (!this.parentNode) return
                    const idx = this.parentNode.children.indexOf(this)
                    if (idx >= 0) this.parentNode.children.splice(idx, 1)
                    this.parentNode = null
                },
            }
            return node
        },
        querySelectorAll: (sel) => (sel === 'dialog[open]' ? openDialogs : []),
        contains: (n) => n === anchor,
        addEventListener() {},
        removeEventListener() {},
    }
    const fakeApp = {
        identity: { id: 'neon', name: 'Neon' },
        chats: [{ chat: 'main', kind: 'main', title: 'Main' }],
        life: { background: { busy: true, stopping: false, tasks: [{ id: 't1', kind: 'dream', target_chat: 'main', started: 900 }] } },
    }
    try {
        // When a modal <dialog open> exists, .pg-bg-pop mounts inside that dialog via overlayHost().
        const node = sidebar.openBgPopover(fakeApp, anchor)
        assert.ok(node)
        assert.equal(node.parentNode, modalDialog, '.pg-bg-pop must mount in active dialog[open] via overlayHost()')
        assert.equal(body.children.length, 0)
        assert.equal(anchor.getAttribute('aria-expanded'), 'true')

        // Closing removes popover, resets aria-expanded, and restores anchor focus.
        assert.equal(sidebar.closeBgPopover(true), true)
        assert.equal(modalDialog.children.length, 0)
        assert.equal(anchor.getAttribute('aria-expanded'), 'false')
        assert.equal(focused, true)

        // When no modal <dialog> is open, mounts in document.body.
        openDialogs = []
        const node2 = sidebar.openBgPopover(fakeApp, anchor)
        assert.ok(node2)
        assert.equal(node2.parentNode, body)
        assert.equal(sidebar.closeBgPopover(false), true)
        assert.equal(body.children.length, 0)
    } finally {
        sidebar.closeBgPopover(false)
        globalThis.document = prevDoc
        globalThis.window.addEventListener = prevWinAdd
        globalThis.window.removeEventListener = prevWinRm
    }
})
