import assert from 'node:assert/strict'
import test from 'node:test'

globalThis.location ??= { search: '' }
globalThis.document ??= { documentElement: { lang: 'en' }, querySelector: () => null, querySelectorAll: () => [] }

const { setLanguage, when } = await import('./i18n.js')
const { actionText, callText, judgmentText, nested, numberText, readRecords, recordText, resultText, valueText, whatText, withLatest } = await import('./agent_text.js')
const { blackboardHtml, recordsHtml, treeHtml } = await import('./agent_pages.js')
setLanguage('en')

test('a judgment says the item, the direction and the threshold as they are given', (t) => {
    t.after(() => setLanguage('en'))
    assert.equal(judgmentText({ item: 'cause', direction: 'not below', threshold: 21.98765 }), 'Whatever arrived not below 21.99')
    assert.equal(judgmentText({ item: { what: 'external event chat/message', object: '/App/Chat/you/3' }, direction: 'not below', threshold: 5 }),
        'External event chat/message /App/Chat/you/3 not below 5')
    assert.equal(judgmentText({ item: { what: 'signal received', in: '/App/Tasks' }, direction: 'not above', threshold: 0.004 }),
        'Signal received /App/Tasks/* not above 0')
    assert.equal(judgmentText({ item: { what: 'external event probe/a', no_object: true }, direction: 'not below', threshold: 5 }), 'External event probe/a no object not below 5')
    const at = 1766600000.5
    assert.equal(judgmentText({ item: { what: 'clock' }, direction: 'not below', threshold: { at, given: at - 60 } }), `Clock not below ${when(at)}`)
    setLanguage('zh')
    assert.equal(judgmentText({ item: { what: 'remaining quota' }, direction: 'not above', threshold: 20 }), '剩余额度 不高于 20')
})

test('numbers are shortened, never changed otherwise, and what is unknown is shown as it is', () => {
    assert.deepEqual([100, 22.5, 0.126, -3].map(numberText), ['100', '22.5', '0.13', '-3'])
    assert.equal(valueText('clock', 1766600000), when(1766600000))
    assert.equal(valueText('remaining quota', 1766600000), '1766600000')
    assert.deepEqual([0, 7.1, 22.5, 23.9999, 24].map((hours) => valueText('time of day', hours)), ['00:00', '07:06', '22:30', '23:59', '24:00'])
    assert.equal(whatText('something new'), 'something new')
})

test('an action is a call, a wake with the calls before it, or nothing', () => {
    assert.deepEqual(actionText({ kind: 'call', path: '/App/Chat', program: 'say', arguments: { text: 'hi', n: 2 } }), { name: 'Call', calls: ['/App/Chat say(text: hi, n: 2)'] })
    assert.deepEqual(actionText({ kind: 'wake', before: [{ path: '/Agent', program: 'write_facts', arguments: {} }] }), { name: 'Wake the model', calls: ['/Agent write_facts'] })
    assert.deepEqual(actionText({ kind: 'nothing' }), { name: 'Nothing', calls: [] })
    assert.equal(callText('cut short'), 'cut short')
    assert.equal(callText({ own_tool: 'edit', title: 'Edit files', paths: ['/x/a.txt'], result: '' }), 'Own tool · Edit files · /x/a.txt')
    assert.equal(callText({ own_tool: 'execute', title: 'Run tests', paths: [], input: { command: ['npm', 'test'] } }), 'Own tool · Run tests · npm test')
    assert.equal(callText({ path: null, program: null, arguments: '{', failed: 'no JSON' }), '{')
})

const TREE = [
    { node: '/Agent/behavior_tree/1', kind: 'Selector', condition: [], children: ['2', '3'] },
    { node: '/Agent/behavior_tree/1/2', kind: 'Parallel', condition: [{ item: 'cause', direction: 'not below', threshold: 5 }], children: ['1'] },
    { node: '/Agent/behavior_tree/1/2/1', kind: 'leaf', condition: [], action: { kind: 'nothing' } },
    { node: '/Agent/behavior_tree/1/3', kind: 'leaf', condition: [], action: { kind: 'call', path: '/<b>', program: 'go', arguments: {} } },
]

test('the nodes are nested by their paths, in the order they are given', () => {
    const root = nested(TREE)
    assert.deepEqual([root.name, root.nodes.map((n) => n.name), root.nodes[0].nodes.map((n) => n.node)], ['1', ['2', '3'], ['/Agent/behavior_tree/1/2/1']])
    assert.equal(nested([]), null)
    const html = treeHtml(TREE)
    assert.equal(html.match(/<details /g).length, 2)
    assert.match(html, /\/&lt;b&gt; go/)
    assert.doesNotMatch(html, /<button|<input/)
    assert.match(treeHtml([]), /Empty/)
})

test('the blackboard marks the item that the last tick was for', () => {
    const html = blackboardHtml({ items: [{ what: 'clock', object: null, value: 1766600000 }, { what: 'signal received', object: '/App/Chat', value: 41.123 }], came: [1] })
    assert.equal(html.match(/<tr class="on">/g).length, 1)
    assert.match(html, /<tr class="on"><td>Signal received/)
    assert.match(html, /41\.12/)
    assert.match(blackboardHtml({ items: [], came: [] }), /Empty/)
})

test('a record is of a trigger, with what it led to, or of the model', () => {
    assert.deepEqual(recordText({ record: '/m/1', time: 1, text: 'remember' }), { trigger: false, by: 'Model', text: 'remember', came: [], result: null })
    const trigger = { record: '/m/2', time: 2, node: '/t/1', tick: 9, cause: { what: 'signal that arrived', object: '/App/Chat', value: 60 }, result: null }
    assert.deepEqual(recordText(trigger), { trigger: true, by: '/t/1', text: '', came: [{ name: 'Signal that arrived', object: '/App/Chat', value: '60' }], result: null })
    assert.deepEqual(resultText({ calls: [{ path: '/a', program: 'p', arguments: {}, failed: 'no' }], returned: 'failure', reason: 'it broke' }),
        { state: 'Failed', tone: 'failed', due: '', reason: 'it broke', calls: [{ text: '/a p', output: '', failed: 'no' }] })
    assert.deepEqual(resultText({ calls: [], ended: 'done', reason: null, executed: true, due: false }), { state: 'Done', tone: 'eff', due: 'Not due', reason: '', calls: [] })
    assert.equal(resultText({ calls: [], ended: 'interrupted' }).state, 'Interrupted')
    const html = recordsHtml([trigger, { record: '/m/1', time: 1, text: '<script>' }])
    assert.match(html, /In progress/)
    assert.match(html, /&lt;script&gt;/)
    assert.equal(html.match(/class="ag-day"/g).length, 1)
})

test('the latest records are put before those that are shown, and replace those that went on', () => {
    const one = (n, result = null) => ({ record: `/m/${n}`, result })
    const shown = [one(3), one(2), one(1)]
    const { records, joined } = withLatest(shown, [one(4), one(3, 'over')])
    assert.equal(joined, true)
    assert.deepEqual(records.map((r) => [r.record, r.result]), [['/m/4', null], ['/m/3', 'over'], ['/m/2', null], ['/m/1', null]])
    assert.deepEqual(withLatest(shown, [one(90), one(89)]), { records: [one(90), one(89)], joined: false })
})

test('an empty page with more after it is read on from there', async () => {
    const pages = { undefined: { records: [], before: 300 }, 300: { records: [], before: 100 }, 100: { records: [{ record: '/m/7' }], before: 7 } }
    const asked = []
    const read = async (at) => { asked.push(at); return pages[at] }
    assert.deepEqual(await readRecords(read), pages[100])
    assert.deepEqual(asked, [undefined, 300, 100])
    assert.deepEqual(await readRecords(async () => ({ records: [], before: null })), { records: [], before: null })
    asked.length = 0
    await readRecords(read, undefined, () => false)
    assert.deepEqual(asked, [undefined])
})
