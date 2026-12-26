import test from 'node:test'
import assert from 'node:assert/strict'

globalThis.location ??= { search: '' }
globalThis.document ??= { documentElement: {} }

const { at, commandsStamp, moveBy, nameOf, ordered, reorder, whereOf } = await import('./workspaces.js')
const { renderFeed } = await import('./chat.js')
const { setLanguage } = await import('./i18n.js')
setLanguage('en')

const PATH = '/App/terminal/C:%2Fpapers'
const say = (seq, time, more = {}) => ({ seq, time, event: 'user', from_owner: true, text: `m${seq}`, ...more })
const command = (number, time, more = {}) => ({ number, time, command: `c${number}`, state: 'ended', exit_code: 0, reason: null, ...more })
const order = (rows) => rows.map((row) => (row.match(/data-(?:seq|command)="(\d+)"/) || [])[1])

test('a window is asked for in the main conversation, about its workspace', () => {
    assert.deepEqual(at('main'), { chat: 'main' })
    assert.deepEqual(at('c-1'), { chat: 'c-1' })
    assert.deepEqual(at(PATH), { chat: 'main', about: PATH })
    assert.equal(nameOf(PATH), 'papers')
    assert.equal(nameOf('/App/terminal/ssh:%2F%2Fada@far%2Fsrv%2Fapp'), 'app')
    assert.equal(whereOf({ place: { ssh: { target: 'ada@far', port: 22, folder: '/srv' } } }), 'SSH · ada@far:22 · /srv')
    assert.notEqual(commandsStamp({ running: 1, last_command: 5 }), commandsStamp({ running: 0, last_command: 5 }))
})

test('the order is what this window keeps, new ones last, and those that are not seen keep their places', () => {
    const rows = ['a', 'b', 'c'].map((workspace) => ({ workspace }))
    assert.deepEqual(ordered(rows, ['c', 'gone', 'a']).map((w) => w.workspace), ['c', 'a', 'b'])
    assert.deepEqual(ordered(rows, null), rows)
    const all = ['1', '2', '3', '4']
    assert.deepEqual(reorder(all, all, '3', '1'), ['3', '1', '2', '4'])
    assert.deepEqual(reorder(all, all, '1', '4', 'after'), ['2', '3', '4', '1'])
    assert.deepEqual(reorder(all, ['1', '3'], '3', '1'), ['3', '2', '1', '4'])
    assert.equal(reorder(all, all, '2', '1', 'after'), null)
    assert.deepEqual(moveBy(all, all, '2', -1), ['2', '1', '3', '4'])
    assert.equal(moveBy(all, all, '4', 1), null)
})

test('the window of a workspace has its messages and its commands by time', () => {
    const ctx = { chat: PATH, name: 'Ada', commands: [command(1, 5), command(2, 15), command(3, 25, { state: 'started', exit_code: undefined })] }
    assert.deepEqual(order(renderFeed([say(7, 10), say(9, 20)], ctx)), ['1', '7', '2', '9', '3'])
    // while there are earlier messages that were not read, no command stands before the first of those that were
    assert.deepEqual(order(renderFeed([say(7, 10), say(9, 20)], { ...ctx, more: true })), ['7', '2', '9', '3'])
})

test('a command says what became of it, and shows its output once it is opened', () => {
    const draw = (one, opened) => renderFeed([], { chat: PATH, commands: [one], opened })[0]
    assert.match(draw(command(1, 5, { state: 'started' })), /Running/)
    assert.match(draw(command(1, 5)), /aria-expanded="false"[\s\S]*Exit 0/)
    assert.match(draw(command(1, 5, { exit_code: 3 })), /class="pe cmdline failed"[\s\S]*Exit 3/)
    assert.match(draw(command(1, 5, { state: 'failed', exit_code: null, reason: 'no <answer>' })), /Failed[\s\S]*no &lt;answer&gt;/)
    assert.doesNotMatch(draw(command(1, 5)), /<pre/)
    assert.match(draw(command(1, 5), { 1: { output: 'a<b' } }), /aria-expanded="true"[\s\S]*<pre tabindex="0">a&lt;b<\/pre>/)
    assert.match(draw(command(1, 5), { 1: { output: '' } }), /No output/)
})

test('in the main conversation a message names its workspace, and in the window it does not', () => {
    const workspaceName = (path) => (path === PATH ? 'papers' : '')
    const reply = { seq: 2, time: 2, event: 'reply', text: 'ok', about: PATH }
    const main = renderFeed([say(1, 1, { about: PATH }), reply, say(3, 3), say(4, 4, { about: '/App/tasks/1' })], { chat: 'main', workspaceName, waiting: [{ id: 'w', text: 'later', about: PATH }] })
    assert.deepEqual(main.map((row) => row.includes(`data-act="chat-open" data-arg="${PATH}"`)), [true, true, false, false, true])
    assert.ok(renderFeed([say(1, 1, { about: PATH }), reply], { chat: PATH, workspaceName }).every((row) => !row.includes('msg-about')))
})
