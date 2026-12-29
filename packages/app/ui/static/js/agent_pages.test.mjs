// The page of the memory, drawn from what the routes gave in each situation (tests/test_agent_page_samples.py keeps it).
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

globalThis.location ??= { search: '' }
globalThis.document ??= { documentElement: { lang: 'en' }, querySelector: () => null, querySelectorAll: () => [] }

const { setLanguage } = await import('./i18n.js')
const { recordHtml, recordsHtml } = await import('./agent_pages.js')
const samples = JSON.parse(readFileSync(new URL('../../../../../tests/agent_page_samples.json', import.meta.url), 'utf8'))
setLanguage('en')

const words = (html) => html.replace(/<svg[\s\S]*?<\/svg>/g, '').replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim()

test('a record says each thing that came', () => {
    const one = samples.together.memory.records.find((record) => record.cause && record.cause.each && record.cause.each.length > 8)
    const html = recordHtml(one)
    assert.match(words(html), new RegExp(`Signal that arrived · ${one.cause.each.length} `))
    for (const { object } of one.cause.each) assert.ok(html.includes(`<code>${object}</code>`), object)
    assert.match(words(recordHtml(samples.own.memory.records[0])), /Done in a wake that goes on \/App\/tasks\/9 [\d.]+/)
})

test('what an earlier version recorded with one cause is shown with that one', () => {
    assert.match(words(recordHtml(samples.earlier.memory.records[0])), /Signal that arrived \/App\/chat 60\.25/)
})

test('a record of a node that is gone names it', () => {
    const there = new Set(samples.rewritten.behavior_tree.nodes.map((one) => one.node))
    const gone = samples.rewritten.memory.records.filter((one) => one.node && !there.has(one.node))
    assert.ok(gone.length)
    const html = recordsHtml(samples.rewritten.memory.records)
    for (const { node } of gone) assert.ok(html.includes(`<code>${node}</code>`))
    assert.doesNotMatch(html, /undefined|null|\[object/)
})

test('what an external agent did by its own tools is in the record, with what came of it', () => {
    const record = samples.external.memory.records.find((one) => one.result && one.result.calls.some((call) => call.own_tool))
    const html = recordHtml(record), calls = html.match(/<ol class="ag-calls">([\s\S]*)<\/ol>/)[1].split('</li>').slice(0, -1).map(words)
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

test('no sample is shown with something that is no text', () => {
    for (const { memory } of Object.values(samples)) if (memory) assert.doesNotMatch(recordsHtml(memory.records), /undefined|\[object|NaN|>null|null null/)
})
