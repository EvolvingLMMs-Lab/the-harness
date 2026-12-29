import assert from 'node:assert/strict'
import test from 'node:test'

globalThis.location ??= { search: '' }
globalThis.document ??= { documentElement: { lang: 'en' } }
const { byMessage, draftOf, draftText, isDraft, isOwn, lineAt, titleOf } = await import('./branches.js')
const { setLanguage } = await import('./i18n.js')
setLanguage('en')

test('a message of the person is there to be sent again, and one of the agent is not', () => {
    const files = [{ id: 'f1', name: 'a.png' }]
    assert.deepEqual(draftText({ event: 'user', text: 'look', files }), { text: 'look', files: [{ id: 'f1', name: 'a.png', state: 'done' }] })
    assert.deepEqual(draftText({ event: 'reply', text: 'done', files }), { text: '', files: [] })
})

test('the person says something in the conversation with the agent, its branches and the workspaces', () => {
    const app = { chat: 'main', chats: [{ chat: 'c-1', kind: 'branch' }, { chat: 'c-2', kind: 'place' }], meta: { 'c-3': { kind: 'branch' } } }
    assert.deepEqual(['main', 'c-1', 'c-3', draftOf('/m/1'), '/App/terminal/x', 'c-2', 'c-4'].map((chat) => isOwn(app, chat)), [true, true, true, true, true, false, false])
    assert.ok(isDraft(draftOf('/m/1')) && !isDraft('main'))
})

test('a branch is called by its title, and before it has one by where it is from', () => {
    const branched = { chat: 'c-1', title: 'Tea' }
    assert.deepEqual([{ chat: 'main', title: 'Main conversation' }, { chat: 'c-2', title: 'Hall', branched }, { chat: draftOf('/m/1'), title: '', branched }, { chat: draftOf('/m/1') }].map(titleOf),
        ['Main conversation', 'Hall', 'Branched from Tea', ''])
    assert.deepEqual([...byMessage({ branches: [{ id: 'a', chat: '1' }, { id: 'b', chat: '2' }, { id: 'a', chat: '3' }] })].map(([id, all]) => [id, all.map((one) => one.chat)]), [['a', ['1', '3']], ['b', ['2']]])
})

test('the line is before the first message of the branch itself, if that is known', () => {
    assert.equal(lineAt([1, 2, 3], { after: 2 }), 2)
    assert.equal(lineAt([1, 2, null], { after: 2 }), 2)
    assert.equal(lineAt([1, 2], { after: 2 }), 2)
    assert.equal(lineAt([1], { after: 0 }), 0)
    assert.equal(lineAt([], { after: 0 }), 0)
    assert.equal(lineAt([5, 6], { after: 2 }, true), -1)
    assert.equal(lineAt([1, 2], undefined), -1)
})
