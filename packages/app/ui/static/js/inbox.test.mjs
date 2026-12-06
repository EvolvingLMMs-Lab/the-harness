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

const { buildInboxModel, markableReadChats, renderInboxHtml } = await import('./inbox.js')
const { rows } = await import('./chat.js')

test('buildInboxModel prioritizes approval > plan > error > desktop > unread > busy and computes badge', () => {
    const places = [
        { id: 'p1', kind: 'folder', title: 'folder · harness-policy' },
        { id: 'p2', kind: 'ssh', title: 'ssh · jd-weiyang' },
    ]
    const chats = [
        { chat: 'c-busy', kind: 'new', title: 'Running build', place: 'p1', updated: 500, busy: true, unread: 0 },
        { chat: 'c-unread', kind: 'new', title: 'Finished summary', place: 'p2', updated: 600, unread: 2, preview: 'All tests passed.' },
        { chat: 'c-err', kind: 'new', title: 'Broken job', place: 'p1', updated: 400, last_error: 'Timeout waiting for worker' },
        { chat: 'c-plan', kind: 'new', title: 'Plan review', place: 'p1', updated: 300, needs_plan_approval: true, preview: 'Inbox Redesign' },
        { chat: 'c-app-new', kind: 'new', title: 'Newer approval', place: 'p1', updated: 700, waiting: 'approval', approval_count: 1 },
        { chat: 'c-app-old', kind: 'new', title: 'Older approval', place: 'p2', updated: 200, waiting: 'approval', approval_count: 1 },
        { chat: 'c-idle', kind: 'new', title: 'Idle chat', place: 'p1', updated: 900, unread: 0 },
        { chat: 'c-open-unread', kind: 'new', title: 'Open now', place: 'p1', updated: 950, unread: 1 },
    ]
    const approvals = [
        { id: 'apr_000000000002', chat: 'c-app-new', what: 'git push', verb: 'send', created: 200 },
        { id: 'apr_000000000001', chat: 'c-app-old', what: 'rm -rf tmp', verb: 'execute', created: 100, authority: 'own' },
    ]

    const model = buildInboxModel({ chats, approvals, places, currentChat: 'c-open-unread' })
    assert.deepEqual(
        model.items.map((it) => it.chat),
        ['c-app-old', 'c-app-new', 'c-plan', 'c-err', 'c-unread', 'c-busy'],
    )
    assert.equal(model.items[0].autonomous, true)
    assert.equal(model.items[0].preview, 'rm -rf tmp')
    assert.equal(model.items[0].projectLabel, 'jd-weiyang')
    assert.equal(model.items[2].status, 'plan')
    assert.equal(model.items[3].status, 'error')
    assert.equal(model.items[4].status, 'unread')
    assert.equal(model.items[5].status, 'busy')

    // 2 approvals + 1 plan approval = 3 decision items
    assert.equal(model.badge.kind, 'approval')
    assert.equal(model.badge.count, 3)
    assert.equal(model.badge.label, '3')

    // Filtering narrows items without altering badge summary
    const onlyApprovals = buildInboxModel({ chats, approvals, places, currentChat: 'c-open-unread', filter: 'approval' })
    assert.deepEqual(onlyApprovals.items.map((it) => it.chat), ['c-app-old', 'c-app-new', 'c-plan'])
    assert.equal(onlyApprovals.badge.count, 3)

    const onlyUnread = buildInboxModel({ chats, approvals, places, currentChat: 'c-open-unread', filter: 'unread' })
    assert.deepEqual(onlyUnread.items.map((it) => it.chat), ['c-unread'])
    assert.equal(onlyUnread.badge.count, 3)
})

test('buildInboxModel caps badge label at 9+, handles unread-only dot, and never drops orphan approvals', () => {
    const manyApprovals = Array.from({ length: 11 }, (_, i) => ({
        code: `A${i + 1}`,
        chat: `orphan-${i + 1}`,
        what: `cmd ${i + 1}`,
        created: 100 + i,
    }))
    const capped = buildInboxModel({ chats: [], approvals: manyApprovals })
    assert.equal(capped.items.length, 11)
    assert.equal(capped.badge.kind, 'approval')
    assert.equal(capped.badge.label, '9+')

    const unreadOnly = buildInboxModel({
        chats: [{ chat: 'c1', kind: 'new', title: 'Hi', unread: 1, updated: 10 }],
        approvals: [],
        currentChat: 'main',
    })
    assert.equal(unreadOnly.badge.kind, 'unread')
    assert.equal(unreadOnly.badge.count, 1)

    const clean = buildInboxModel({ chats: [{ chat: 'main', kind: 'main', unread: 0 }], approvals: [], currentChat: 'main' })
    assert.equal(clean.items.length, 0)
    assert.equal(clean.badge.kind, 'none')
    assert.equal(clean.badge.label, '')
})

test('buildInboxModel suppresses error alert for currently viewed chat and does not double-count unread error', () => {
    const failedChat = {
        chat: 'c-err',
        kind: 'new',
        title: '这个是啥意思',
        updated: 500,
        unread: 1,
        last_error: "[Errno 13] Permission denied: 'meta.json'",
    }

    // When another chat is open, the failed chat counts once (not twice) for badge and appears as error.
    const away = buildInboxModel({ chats: [failedChat], approvals: [], currentChat: 'main' })
    assert.equal(away.items.length, 1)
    assert.equal(away.items[0].status, 'error')
    assert.equal(away.badge.kind, 'unread')
    assert.equal(away.badge.count, 1)

    // Once the user opens the failed chat, it leaves the priority queue and extinguishes the badge.
    const viewed = buildInboxModel({ chats: [failedChat], approvals: [], currentChat: 'c-err' })
    assert.equal(viewed.items.length, 0)
    assert.equal(viewed.badge.kind, 'none')
    assert.equal(viewed.badge.count, 0)

    // Mark All as Read includes chats with acknowledged-pending last_error (even if unread is 0), skipping archived & current.
    const markable = markableReadChats([
        { chat: 'c-err-only', unread: 0, last_error: 'Permission denied' },
        { chat: 'c-unread', unread: 2, last_error: null },
        { chat: 'c-current', unread: 1, last_error: 'Failed' },
        { chat: 'c-archived', unread: 1, last_error: 'Failed', archived: true },
        { chat: 'c-clean', unread: 0, last_error: null },
    ], 'c-current')
    assert.deepEqual(markable.map((c) => c.chat), ['c-err-only', 'c-unread'])
})

test('renderInboxHtml renders two-line Codex-style rows and empty states cleanly', () => {
    const model = buildInboxModel({
        chats: [
            { chat: 'c1', kind: 'new', title: 'Deploy', place: 'p1', updated: 200, waiting: 'approval', approval_count: 1 },
            { chat: 'c2', kind: 'new', title: 'Notes', place: 'p1', updated: 100, unread: 1 },
        ],
        approvals: [{ id: 'apr_000000000005', chat: 'c1', what: 'git push origin main', created: 100, authority: 'own' }],
        places: [{ id: 'p1', kind: 'folder', title: 'harness-policy' }],
        currentChat: 'main',
    })
    const html = renderInboxHtml(model, { currentChat: 'main' })
    assert.match(html, /inbox-head/)
    assert.match(html, /git push origin main/)
    assert.doesNotMatch(html, /apr_000000000005/)
    assert.match(html, /inbox-auto/)
    assert.match(html, /harness-policy/)
    assert.match(html, /inbox-st is-dot/)

    const emptyHtml = renderInboxHtml(buildInboxModel({ chats: [], approvals: [] }))
    assert.match(emptyHtml, /class="st st-empty"/)
})

test('chat rows suppress redundant approval.waiting event and built-in reminder reaction while tagging autonomous card', () => {
    const rendered = rows([
        { seq: 1, event: 'approval', id: 'apr_000000000002', what: 'Run tool', verb: 'execute', state: 'waiting', authority: 'own' },
        { seq: 2, event: 'event', kind: 'approval.waiting', data: { id: 'apr_000000000002', what: 'Run tool' } },
        { seq: 3, event: 'reaction', node: 'approval_waiting', about: 'needs approval -> remind the owner' },
        { seq: 4, event: 'event', kind: 'folder.changed', data: { path: 'README.md' } },
    ], { name: 'gemini', thinking: true, busy: false, backgroundActivity: 'collapsed' })
    assert.equal(rendered.length, 2)
    assert.match(rendered[0], /card ask waiting/)
    assert.match(rendered[0], /data-approval-id="apr_000000000002"/)
    assert.doesNotMatch(rendered[0], /class="code"/)
    assert.doesNotMatch(rendered.join('\n'), /approval\.waiting/)
    assert.doesNotMatch(rendered.join('\n'), /remind the owner/)
    assert.match(rendered[1], /folder\.changed/)
})
