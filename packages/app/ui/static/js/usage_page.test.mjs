// Customize › Usage: the ways to split the calls, and the one that is shown.
import assert from 'node:assert/strict'
import test from 'node:test'

globalThis.location ??= { search: '' }
globalThis.localStorage ??= { getItem: () => null, setItem() {}, removeItem() {} }
globalThis.document ??= { documentElement: {}, body: {}, querySelector: () => null, querySelectorAll: () => [], addEventListener() {} }
const { setLanguage } = await import('./i18n.js')
const { renderBreakdown, actions } = await import('./pages/usage.js')
const { wireActions } = await import('./ui.js')
setLanguage('en')

const usage = { calls: { total: 5 }, cost_usd: 0.5, by_chat: [], by_model: [{ model: 'a-model', basis: 'reported', calls: 5, cost_usd: 0.5 }], by_task: [{ kind: 'other', id: '', calls: 5, cost_usd: 0.5 }] }
const chats = [{ chat: 'main', there: true, calls: 2, cost_usd: 0.1, last: 1 }], tasks = [{ kind: 'learning', id: 'l', calls: 1, cost_usd: 0.1 }]
const tabs = (html) => [...html.matchAll(/aria-selected="(true|false)"[^>]*data-arg="(\w+)"/g)].map(([, on, name]) => (on === 'true' ? `[${name}]` : name))

test('a way in which nothing is told apart is not offered, and the first that says something is shown', () => {
    const only = renderBreakdown(usage)
    assert.deepEqual(tabs(only), ['[models]'])
    assert.match(only, /A Model/)
    assert.doesNotMatch(only, /Other/)
    const all = renderBreakdown({ ...usage, by_chat: chats, by_task: tasks })
    assert.deepEqual(tabs(all), ['[chats]', 'models', 'tasks'])
    assert.match(all, /Other/) // what is in no conversation, beside those that are
    assert.deepEqual(tabs(renderBreakdown({ ...usage, by_task: tasks })), ['[models]', 'tasks'])
    assert.equal(renderBreakdown({ calls: { total: 0 } }), '')
})

test('the way that was chosen is shown again where it says something', () => {
    let click = null
    actions({})
    wireActions({ addEventListener: (type, run) => { if (type === 'click') click = run }, contains: () => true })
    const node = { dataset: { act: 'usage-tab', arg: 'tasks' }, disabled: false, getAttribute: () => null, setAttribute() {}, removeAttribute() {} }
    click({ target: { closest: () => node }, preventDefault() {} })
    assert.deepEqual(tabs(renderBreakdown({ ...usage, by_chat: chats, by_task: tasks })), ['chats', 'models', '[tasks]'])
    assert.deepEqual(tabs(renderBreakdown(usage)), ['[models]'])
    assert.deepEqual(tabs(renderBreakdown({ ...usage, by_task: tasks })), ['models', '[tasks]'])
})
