import test from 'node:test'
import assert from 'node:assert/strict'

const store = new Map()
globalThis.window = globalThis
globalThis.location = { search: '', href: 'http://localhost/' }
globalThis.history = { replaceState() {} }
globalThis.localStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => { store.set(k, String(v)) },
    removeItem: (k) => { store.delete(k) },
}

const { groupChildChats, isEmptyDraftGhost, showProjectPlaceChat } = await import('./sidebar.js')
const { buildInboxModel, renderInboxHtml } = await import('./inbox.js')
const { deriveFeedModel, childChatCard } = await import('./chat.js')

test('groupChildChats nests sub-windows under visible parents and keeps orphans top-level', () => {
    const chats = [
        { chat: 'place-repo', kind: 'place', title: 'Repo', place: 'repo', children_count: 1 },
        { chat: 'c-top', kind: 'new', title: 'Top task', place: 'repo' },
        { chat: 'c-sub1', kind: 'new', title: 'Sub 1', parent_chat: 'c-top', place: 'repo', created_by: 'agent' },
        { chat: 'c-sub-main', kind: 'new', title: 'Main sub', parent_chat: 'main', created_by: 'agent' },
        { chat: 'c-orphan', kind: 'new', title: 'Orphan', parent_chat: 'archived-parent' },
    ]
    const parentIds = new Set(['main', 'place-repo', 'c-top'])
    const { topLevel, childrenByParent } = groupChildChats(chats, parentIds)

    assert.deepEqual(topLevel.map((c) => c.chat), ['place-repo', 'c-top', 'c-orphan'])
    assert.deepEqual((childrenByParent.get('c-top') || []).map((c) => c.chat), ['c-sub1'])
    assert.deepEqual((childrenByParent.get('main') || []).map((c) => c.chat), ['c-sub-main'])
})

test('agent-created chats are never hidden as empty draft ghosts, and place shells with children stay visible', () => {
    assert.equal(isEmptyDraftGhost({
        chat: 'c-agent', kind: 'new', created_by: 'agent', title: 'New chat', title_source: 'default', workspace_locked: false, busy: false,
    }), false)
    assert.equal(showProjectPlaceChat({
        chat: 'place-a', kind: 'place', has_turns: false, unread: 0, children_count: 2,
    }), true)
})

test('Inbox surfaces parent breadcrumb for sub-windows needing approval or unread', () => {
    const chats = [
        { chat: 'main', kind: 'main', title: 'Main conversation', updated: 100 },
        { chat: 'c-parent', kind: 'new', title: 'Release prep', place: 'p1', updated: 200 },
        { chat: 'c-sub', kind: 'new', title: 'Run smoke tests', parent_chat: 'c-parent', place: 'p1', unread: 1, waiting: 'approval', approval_count: 1, updated: 300, preview: 'Run pytest' },
    ]
    const model = buildInboxModel({
        chats,
        approvals: [{ id: 'apr_1', chat: 'c-sub', title: 'Run pytest', authority: 'own' }],
        places: [{ id: 'p1', kind: 'folder', title: 'harness-policy' }],
    })
    const subItem = model.items.find((i) => i.chat === 'c-sub')
    assert.ok(subItem)
    assert.equal(subItem.parentLabel, 'Release prep')
    const html = renderInboxHtml(model)
    assert.match(html, /Release prep/)
    assert.match(html, /Run smoke tests/)
})

test('deriveFeedModel deduplicates child_chat opened->done in-place, reflects live status, and labels delegated prompts', () => {
    const records = [
        { seq: 1, event: 'user', text: 'Investigate both issues', from_owner: true, time: 10 },
        { seq: 2, event: 'child_chat', state: 'opened', child: 'chat-sub1', title: 'Audit tests', relation: 'sub', isolation: 'worktree', branch: 'harness/audit', prompt: 'Run unit tests' },
        { seq: 3, event: 'child_chat', state: 'done', child: 'chat-sub1', title: 'Audit tests', relation: 'sub', branch: 'harness/audit', summary: 'All 16 tests passed.' },
    ]
    const model = deriveFeedModel(records, {
        name: 'Neon',
        chat: 'place-repo',
        chats: [{ chat: 'chat-sub1', title: 'Audit tests', branch: 'harness/audit', busy: false }],
    })
    const cards = model.recordHtml.filter((h) => h.includes('data-child-chat="chat-sub1"'))
    assert.equal(cards.length, 1, 'opened + done records merge into a single clickable card')
    assert.match(cards[0], /All 16 tests passed\./)
    assert.match(cards[0], /harness\/audit/)
    assert.match(cards[0], /data-act="chat-open"/)

    // Live busy status overrides static opened state on childChatCard.
    const liveHtml = childChatCard(
        { child: 'chat-sub2', title: 'Build UI', state: 'opened', relation: 'sub' },
        { chats: [{ chat: 'chat-sub2', title: 'Build UI', busy: true }] },
    )
    assert.match(liveHtml, /is-running/)
    assert.match(liveHtml, /spin/)

    // Delegated prompt in child window renders delegated sender badge and omits rewind/fork when nested.
    const childFeed = deriveFeedModel(
        [{ seq: 1, event: 'user', text: 'Check tests', from_owner: false, delegated: true, sender: 'Neon', time: 20 }],
        { name: 'Neon', chat: 'chat-sub1', isSubChat: true },
    )
    assert.match(childFeed.recordHtml[0], /delegated/)
    assert.doesNotMatch(childFeed.recordHtml[0], /data-act="msg-fork"/)
    assert.doesNotMatch(childFeed.recordHtml[0], /data-act="msg-rewind"/)
})
