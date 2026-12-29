// The page of the memory, drawn from what the routes gave in each situation (tests/test_agent_page_samples.py keeps it).
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

globalThis.location ??= { search: '' }
globalThis.document ??= { documentElement: { lang: 'en' }, querySelector: () => null, querySelectorAll: () => [] }

const { setLanguage } = await import('./i18n.js')
const { experienceHtml, recordsHtml, rememberedHtml } = await import('./agent_pages.js')
const samples = JSON.parse(readFileSync(new URL('../../../../../tests/agent_page_samples.json', import.meta.url), 'utf8'))
setLanguage('en')

const words = (html) => html.replace(/<svg[\s\S]*?<\/svg>/g, '').replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim()

const line = (html) => words(html.match(/<button[\s\S]*?<\/button>/)[0])

test('what it went through is a line in plain words, and the node is inside it', () => {
    for (const { memory } of Object.values(samples)) for (const record of memory?.records.filter((one) => one.node) || []) {
        const closed = experienceHtml([record])
        assert.doesNotMatch(words(closed), /\/(App|Agent)\//)
        assert.ok(experienceHtml([record], { open: true }).includes(`<code>${record.node}</code>`))
    }
    assert.match(line(experienceHtml([samples.own.memory.records[1]])), /Message arrived You Create task Done$/)
    const other = (what, object) => line(experienceHtml([{ record: '/Agent/memory/9', node: '/Agent/behavior_tree/1/1', time: 1, cause: { what, object }, result: null }]))
    assert.match(other('external event terminal/withdraw', '/App/terminal'), /\d Terminal changed In progress$/)
    assert.match(other('external event far/message', '/App/far/private:lin/3'), /Message arrived far · private:lin In progress$/)
})

test('a line says what came by its name in the tables, in both languages', () => {
    const record = samples.together.memory.records.find((one) => one.cause?.each?.length > 8), { length } = record.cause.each
    assert.match(line(experienceHtml([record])), new RegExp(`Signal arrived ${length} items `))
    setLanguage('zh')
    try {
        assert.match(line(experienceHtml([record])), new RegExp(`来了信号 ${length} 项 完成`))
        assert.match(line(experienceHtml([{ record: '/Agent/memory/9', node: '/Agent/behavior_tree/1/1', time: 1, result: null }])), /时钟事件 进行中$/)
    } finally { setLanguage('en') }
})

test('opened, it says each thing that came', () => {
    const one = samples.together.memory.records.find((record) => record.cause && record.cause.each && record.cause.each.length > 8)
    const html = experienceHtml([one], { open: true })
    for (const { object } of one.cause.each) assert.ok(html.includes(`title="${object}"`), object)
    const { records: [record], objects } = samples.own.memory
    assert.match(words(experienceHtml([record], { open: true, objects })), /Progress in its work Tasks · Water the plants Done Came Tasks · Water the plants [\d.]+/)
    assert.match(words(experienceHtml([record], { open: true })), /Progress in its work Tasks · 9 Done/) // it is gone
})

test('a record of a node that is gone names it', () => {
    const there = new Set(samples.rewritten.behavior_tree.nodes.map((one) => one.node)), { records } = samples.rewritten.memory
    const gone = records.filter((one) => one.node && !there.has(one.node)), html = recordsHtml(records, { open: new Set(gone.map((one) => one.record)) })
    assert.ok(gone.length)
    for (const { node } of gone) assert.ok(html.includes(`<code>${node}</code>`))
})

test('what an external agent did by its own tools is in the record, with what came of it', () => {
    const record = samples.external.memory.records.find((one) => one.result && one.result.calls.some((call) => call.own_tool))
    assert.match(line(experienceHtml([record])), /Read, Write memory, Edit, Run command Done/ )
    const html = experienceHtml([record], { open: true }), calls = html.match(/<ol class="ag-calls">([\s\S]*)<\/ol>/)[1].split('</li>').slice(0, -1).map(words)
    assert.equal(calls.length, record.result.calls.length)
    const [read, called, edited, executed, failed, unanswered, none] = calls
    assert.match(read, /^Own tool · Read notes\.md · \S+notes\.md # Notes - &lt;b&gt;one&lt;\/b&gt; - two$/)
    assert.equal(called, '/Agent/memory create(text: There are notes)')
    assert.match(edited, /^Own tool · Edit files · \S+plan\.md · \S+notes\.md$/)
    assert.match(executed, /^Own tool · python -m unittest Ran 3 tests in 0\.1s OK \.+ \[\d+ characters\]$/)
    assert.match(failed, /^Own tool · false exit code 1$/)
    assert.match(unanswered, /^Own tool · npm install nobody answered in 0\.2 seconds/)
    assert.equal(none, '{ the arguments of the tool are no JSON')
})

test('what it remembered is its words; opened, what it is about and when it was written', () => {
    const { records, objects } = samples.external.memory, one = records.find((record) => record.text), made = records.find((record) => record.result?.calls.some((call) => call.result === one.record))
    assert.equal(line(rememberedHtml(one)).replace(/^\S+ /, ''), one.text)
    const html = rememberedHtml(one, { open: true, made, objects }), text = words(html)
    assert.match(text, /About You: test it Terminal File · plan\.md File · notes\.md Written during Message arrived You: test it Read, Write memory, Edit, Run command Done /)
    assert.doesNotMatch(text, /There are notes.*There are notes|\/App\/|\/Agent\//) // neither that it is itself nor where anything is kept
    assert.match(text, /Written during .* Done /)
    assert.match(words(rememberedHtml(one, { open: true, made: null })), /Written during —$/)
    assert.match(rememberedHtml(one, { open: true }), /class="spin"/)
})

test('no sample is shown with something that is no text', () => {
    for (const { memory } of Object.values(samples)) if (memory) assert.doesNotMatch(recordsHtml(memory.records, { open: new Set(memory.records.map((one) => one.record)) }), /undefined|\[object|NaN|>null|null null/)
})

test('what several nodes did about the same is one line, and what a node writes for the model is nothing that was done', () => {
    const cause = { what: 'external event terminal/ended', object: '/App/terminal', value: 100 }, done = (calls = []) => ({ calls, failed: 0, returned: 'success' })
    const one = (n, node, result, other = {}) => ({ record: `/Agent/memory/${n}`, node: `/Agent/behavior_tree/${node}`, time: n, tick: n, cause, result, ...other })
    const written = done([{ path: '/Agent', program: 'write_record', arguments: { record: '/Agent/memory/1' } }])
    const rows = (records, how) => [...recordsHtml(records, how).matchAll(/data-record="([^"]+)"/g)].map((found) => found[1])
    // Twice the same came: two nodes did something about each. The line stands for the first record of it, which stays when another node joins.
    const records = [one(14, '1/85', done()), one(13, '2', written), one(12, '1/85', done()), one(11, '2', written)]
    assert.deepEqual(rows(records), ['/Agent/memory/13', '/Agent/memory/11'])
    assert.doesNotMatch(words(recordsHtml(records)), /Add one memory/)
    const opened = recordsHtml(records, { open: new Set(['/Agent/memory/13']) })
    for (const { node } of records.slice(0, 2)) assert.ok(opened.includes(`<code>${node}</code>`), node)
    assert.match(opened, /write_record/) // opened it says each call
    // What went wrong is said before that the rest is done; what goes on is not said to be done.
    assert.match(line(experienceHtml([one(2, '1/1', { calls: [], ended: 'not begun', returned: 'failure' }), one(1, '2', written)])), /Command ended .*Not begun$/)
    assert.match(line(experienceHtml([one(2, '1/1', null), one(1, '2', written)])), /In progress$/)
    // Another object, or another thing between them: apart. So are two times of the clock.
    assert.equal(rows([one(2, '1', done(), { cause: { ...cause, object: '/App/tasks/1' } }), one(1, '2', done())]).length, 2)
    assert.equal(rows([one(3, '1', done()), { record: '/Agent/memory/2', time: 2, text: 'x' }, one(1, '2', done())]).length, 3)
    assert.equal(rows([one(2, '1', done(), { cause: null }), one(1, '2', done(), { cause: null })]).length, 2)
})
