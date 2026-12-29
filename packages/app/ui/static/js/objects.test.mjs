// How an object of an agent's world is called wherever a page names one, and where that goes.
import assert from 'node:assert/strict'
import test from 'node:test'

globalThis.location ??= { search: '' }
globalThis.localStorage ??= { getItem: () => null, setItem() {}, removeItem() {} }
globalThis.document ??= { documentElement: { lang: 'en' }, querySelector: () => null, querySelectorAll: () => [], addEventListener() {} }
const { setLanguage, when } = await import('./i18n.js')
const { actions, objectHtml, objectName, objectSaid } = await import('./objects.js')
const { wireActions } = await import('./ui.js')
setLanguage('en')

const YOU = { platform: 'harness', account: '@user' }
const message = { text: 'My name is Alex', by: YOU, chat: 'main', seq: 41, path: '/App/chat/harness:@user/41', time: 5 }
const attached = { text: 'plan.pdf', file: true, by: YOU, chat: 'main', seq: 41, path: '/App/chat/harness:@user/41/attachment-1' }

test('an object is called by what it says: who said which sentence, which file, which event', () => {
    assert.equal(objectSaid(message.path, message), 'You: My name is Alex')
    assert.equal(objectSaid(attached.path, attached), 'File · plan.pdf')
    assert.equal(objectSaid('/App/calendar/3', { text: 'Weekly review', by: YOU, time: 86400, path: '/App/calendar/3' }), `Calendar · Weekly review · ${when(86400)}`)
    assert.equal(objectSaid('/App/moments/1', { text: 'Look', by: { platform: 'test', account: 'lin' }, path: '/App/moments/1' }), 'Moments · test:lin: Look')
    assert.equal(objectSaid('/App/tasks/9', { text: 'Water the plants', by: YOU, path: '/App/tasks/9' }), 'Tasks · Water the plants')
    assert.equal(objectSaid('/Agent/memory/7', { text: 'There are notes', path: '/Agent/memory/7' }), 'Memory · There are notes')
    setLanguage('zh')
    try { assert.equal(objectSaid(message.path, message), '你：My name is Alex') } finally { setLanguage('en') }
})

test('one that is gone is called by where it was, and never by its path', () => {
    assert.deepEqual(['/App/chat/harness:@user/41', '/App/terminal/C%3A%5Cwork%5Cshop', '/App/tasks/9', '/Agent/memory/7', '/C:/work/shop/notes.md', '/App/chat'].map((path) => objectName(path)),
        ['You', 'Terminal · shop', 'Tasks · 9', 'Memory', 'File · notes.md', 'Messages'])
})

test('one that the app can show goes there, and another is only named', () => {
    assert.match(objectHtml(message.path, message), /^<button [^>]*data-act="object-open"/)
    assert.match(objectHtml('/C:/work/notes.md'), /^<button /)
    assert.match(objectHtml('/App/chat/harness:@user/41'), /^<span /) // it is gone
    assert.match(objectHtml('/Agent/memory/7', { text: '<b>', path: '/Agent/memory/7' }), /^<span [^>]*>Memory · &lt;b&gt;<\/span>$/)
})

test('each goes to where it is', async () => {
    const went = [], open = (name) => async (...given) => { went.push([name, ...given]) }
    actions({ identity: { id: 'ada' }, workspaces: [{ workspace: '/App/terminal/far', place: { ssh: 'x', folder: 'C:\\work' } }, { workspace: '/App/terminal/shop', place: { folder: 'C:\\work\\shop' } }],
        openMessage: open('message'), openCalendar: open('calendar'), openChat: open('chat'), openFile: open('file') })
    let click = null
    wireActions({ addEventListener: (_kind, run) => { click = run }, contains: () => true })
    const press = async (path, told) => {
        const at = objectHtml(path, told).match(/data-at="([^"]*)"/)?.[1].replaceAll('&quot;', '"'), before = went.length
        const node = { dataset: { act: 'object-open', arg: path, ...(at ? { at } : {}) }, getAttribute: () => null, setAttribute() {}, removeAttribute() {}, closest: () => node }
        click({ target: node, preventDefault() {} })
        while (went.length === before || went.at(-1)[0] === 'chat' && !path.startsWith('/App/')) await new Promise(setImmediate)
    }
    await press(attached.path, attached)
    await press('/App/calendar/3/due', { text: 'Weekly review', time: 9, path: '/App/calendar/3' })
    await press('/App/terminal/shop')
    await press('/C:/work/shop/notes.md')
    await press('/C:/work/other.md')
    assert.deepEqual(went, [['message', 'main', 41], ['calendar', { event: { identity: 'ada', id: '/App/calendar/3', start: 9 } }], ['chat', '/App/terminal/shop'],
        ['chat', '/App/terminal/shop'], ['file', '/C:/work/shop/notes.md'], ['chat', 'main'], ['file', '/C:/work/other.md']])
})
