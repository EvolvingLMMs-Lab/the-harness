import assert from 'node:assert/strict'
import test from 'node:test'

globalThis.location ??= { search: '' }
globalThis.document ??= { documentElement: { lang: 'en' }, querySelector: () => null, querySelectorAll: () => [] }

const { setLanguage, when } = await import('./i18n.js')
const { callText, callsText, judgmentText, nested, nodeName, numberText, objectText, readRecords, recordText, resultText, valueText, whatText, withLatest } = await import('./agent_text.js')
const { recordsHtml } = await import('./agent_pages.js')
setLanguage('en')

test('a judgment says the item, the direction and the threshold as they are given', (t) => {
    t.after(() => setLanguage('en'))
    assert.equal(judgmentText({ item: 'cause', direction: 'not below', threshold: 21.98765 }), 'Whatever arrived not below 21.99')
    assert.equal(judgmentText({ item: { what: 'external event chat/message', object: '/App/Chat/you/3' }, direction: 'not below', threshold: 5 }),
        'Message arrived /App/Chat/you/3 not below 5')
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

test('a call is said as it is written, and as a person says it', (t) => {
    t.after(() => setLanguage('en'))
    const call = { path: '/App/chat', program: 'send', arguments: { text: 'hi', to: { platform: 'harness', account: '@user' } } }, time = 1766600000
    assert.equal(callText(call), '/App/chat send(text: hi, to: {"platform":"harness","account":"@user"})')
    assert.deepEqual(callsText({ kind: 'call', ...call }), [{ name: 'Send message', path: '', given: [{ name: 'Text', value: 'hi' }, { name: 'To', value: '@user' }] }])
    const both = [{ path: '/App/calendar', program: 'create', arguments: { text: 'x', time } }, { path: '/Agent', program: 'write_record', arguments: { record: '/Agent/memory/1' } }]
    assert.deepEqual(callsText({ kind: 'call', path: '/Agent', program: 'call_in_order', arguments: { calls: both } }), callsText({ kind: 'wake', before: both }))
    assert.deepEqual(callsText({ kind: 'wake', before: both }).map(({ name, given }) => [name, ...given.map((one) => one.value)]), [['Create event', 'x', when(time)], ['Add one memory', 'Memory/1']])
    assert.deepEqual(callsText({ kind: 'call', path: '/App/terminal/x', program: 'execute', arguments: '{' }), [{ name: 'Run command', path: '/App/terminal/x', given: [{ name: '', value: '{' }] }])
    assert.deepEqual(callsText({ kind: 'call', path: '/App/new', program: 'go', arguments: { list: [1.234, { a: 'b' }] } }), [{ name: 'new go', path: '', given: [{ name: 'list', value: '1.23; a b' }] }])
    assert.deepEqual([['/notes.md', 'write'], ['/App/slack', 'send']].map(([path, program]) => callsText({ kind: 'call', path, program })[0].name), ['Edit notes.md', 'Send message slack'])
    assert.deepEqual([callsText({ kind: 'nothing' }), callsText(undefined)], [[], []])
    setLanguage('zh')
    assert.equal(callsText({ kind: 'call', ...call })[0].name, '发消息')
    setLanguage('en')
    assert.equal(callText('cut short'), 'cut short')
    assert.equal(callText({ own_tool: 'edit', title: 'Edit files', paths: ['/x/a.txt'], result: '' }), 'Own tool · Edit files · /x/a.txt')
    assert.equal(callText({ own_tool: 'execute', title: 'Run tests', paths: [], input: { command: ['npm', 'test'] } }), 'Own tool · Run tests · npm test')
    assert.equal(callText({ path: null, program: null, arguments: '{', failed: 'no JSON' }), '{')
})

test('the nodes are nested by their paths, in the order they are given', () => {
    const root = nested([{ node: '/t/1', children: ['2', '3'] }, { node: '/t/1/2', children: ['1'] }, { node: '/t/1/2/1' }, { node: '/t/1/3' }])
    assert.deepEqual([root.nodes.map((n) => n.node), root.nodes[0].nodes.map((n) => n.node)], [['/t/1/2', '/t/1/3'], ['/t/1/2/1']])
    assert.equal(nested([]), null)
})

test('a node is called by what it does, or by what it is for, or by what it is', (t) => {
    t.after(() => setLanguage('en'))
    const judgment = (item, threshold = 1, direction = 'not below') => ({ item, direction, threshold }), nothing = { kind: 'nothing' }
    const of = (action, ...condition) => nodeName({ kind: 'leaf', condition, action })
    assert.equal(nodeName({ kind: 'Selector', condition: [] }, 0), 'Behavior tree')
    assert.equal(nodeName({ kind: 'Selector', condition: [judgment('cause')] }), 'Selector')
    assert.equal(of({ kind: 'call', path: '/Agent/memory', program: 'create', arguments: {} }, judgment({ what: 'time of day' }, 5)), 'Write memory')
    assert.equal(of(nothing, judgment('cause')), 'Nothing')
    assert.equal(of({ kind: 'wake', before: [] }, judgment({ what: 'signal that arrived', object: '/App/chat/you/3' })), 'Messages/you/3')
    assert.equal(of(nothing, judgment({ any: [{ what: 'external event chat/message', in: '/App/chat' }, { what: 'external event probe/a' }, { what: 'signal received', in: '/App/tasks/' }] })),
        'Message arrived, External event probe/a, Tasks')
    assert.equal(of(nothing, judgment({ what: 'remaining quota' })), 'Remaining quota')
    assert.equal(of(nothing, judgment({ what: 'time of day' }, 9), judgment({ what: 'time of day' }, 17.5, 'not above')), '09:00 – 17:30')
    setLanguage('zh')
    assert.deepEqual([of(nothing, judgment({ what: 'time of day' }, 23)), of(nothing, judgment({ what: 'time of day' }, 7, 'not above'))], ['23:00 起', '07:00 前'])
    assert.deepEqual(['/App', '/App/chat/*', '/Agent/memory/4', '/notes.md'].map(objectText), ['App', '消息', '记忆/4', 'notes.md'])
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
