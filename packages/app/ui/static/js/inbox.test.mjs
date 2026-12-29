// What waits for the person, of every partner, at one place: counted, with the answers of its card, and the way to its conversation.
import assert from 'node:assert/strict'
import test from 'node:test'

globalThis.location ??= { search: '' }
globalThis.document ??= { documentElement: {}, querySelector: () => null, querySelectorAll: () => [], addEventListener() {}, createElement: () => ({ dataset: {} }) }
const { agent } = await import('./api.js')
const consent = await import('./consent.js')
const { chatOf, inboxHtml, total } = await import('./inbox.js')
const { setLanguage } = await import('./i18n.js')
setLanguage('en')

const T = '/App/terminal', PAPERS = `${T}/C:%2Fpapers`
const ask = (object, number) => ({ object, number, program: 'execute', arguments: { command: `run <${number}>` }, where: { here: true, folder: null }, by: { id: '7', path: '/Agent' }, time: number })
const people = [{ id: 'ada', name: 'Ada <A>' }, { id: 'bo', name: 'Bo' }, { id: 'gone', name: 'Gone', moved: true }]
const given = (requests) => ({ requests, answered: [], held: [], not_entered: [], objects: [] })

test('the inbox has the requests of all partners, each with its answers and its conversation', async (t) => {
    const has = { ada: given([ask(T, 1)]), bo: given([ask(PAPERS, 2), ask(T, 3)]), gone: given([ask(T, 4)]) }
    t.mock.method(agent, 'consent', async (id) => has[id])
    consent.pulse({ bo: ['x', 2] })
    assert.equal(total(people), 2, 'counted by the pulse before it is read')
    for (const one of people) await consent.read(one.id)
    assert.equal(total(people), 3)
    const html = inboxHtml(people)
    assert.equal(html.match(/data-act="ask-once"/g).length, 3)
    assert.equal(html.match(/data-act="ask-refuse"/g).length, 3)
    assert.match(html, /run &lt;1&gt;/)
    assert.match(html, /Ada &lt;A&gt;/)
    assert.ok(!html.includes('Gone') && !html.includes('<A>'))
    assert.match(html, /data-open="ada" data-chat="main"/)
    // Answered, it is gone from here and from the count.
    has.ada = given([])
    await consent.read('ada')
    assert.equal(total(people), 2)
    assert.ok(!inboxHtml(people).includes('Ada'))
    has.bo = given([])
    await consent.read('bo')
    assert.equal(total(people), 0)
    assert.match(inboxHtml(people), /Empty/)
})

test('a request goes to the window of its workspace, or to the main conversation', () => {
    assert.equal(chatOf(ask(T, 1)), 'main')
    assert.equal(chatOf(ask('/App/messages', 1)), 'main')
    assert.equal(chatOf(ask(PAPERS, 1)), PAPERS)
})
