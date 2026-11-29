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
