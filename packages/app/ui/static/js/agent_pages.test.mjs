// The pages of the behavior tree, the blackboard and the memory, drawn from what the routes gave in each situation (tests/test_agent_page_samples.py keeps it).
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

globalThis.location ??= { search: '' }
globalThis.document ??= { documentElement: { lang: 'en' }, querySelector: () => null, querySelectorAll: () => [] }

const { setLanguage } = await import('./i18n.js')
const { blackboardHtml, recordHtml, recordsHtml, treeHtml } = await import('./agent_pages.js')
const samples = JSON.parse(readFileSync(new URL('../../../../../tests/agent_page_samples.json', import.meta.url), 'utf8'))
setLanguage('en')

const words = (html) => html.replace(/<svg[\s\S]*?<\/svg>/g, '').replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim()
const rows = ({ blackboard }) => blackboardHtml(blackboard).match(/<tr[\s\S]*?<\/tr>/g).slice(1)
const marked = (sample) => rows(sample).filter((row) => row.startsWith('<tr class="on">')).map(words)
// The words of one node, without those it contains.
function nodeText({ behavior_tree: { nodes, rewrites } }, path) {
    const html = treeHtml(nodes, rewrites), at = html.indexOf(`<code title="${path}">`)
    assert.ok(at >= 0, path)
    const ends = [html.indexOf('<ul class="ag-tree">', at), html.indexOf('</div></li>', at)].filter((end) => end > 0)
    return words(html.slice(at, Math.min(...ends)))
}
const TREE = '/Agent/behavior_tree/1'

test('the items that the last tick was for are marked, one or several', () => {
    assert.deepEqual(marked(samples.own).map((row) => row.replace(/ [\d.]+$/, '')), ['Done in a wake that goes on This tick /App/tasks/9'])
    const several = marked(samples.together)
    assert.equal(several.length, 8)
    for (const row of several) assert.match(row, /^Signal that arrived This tick \/App\/tasks\/\d [\d.]+$/)
})

test('a record says each thing that came', () => {
    const one = samples.together.memory.records.find((record) => record.cause && record.cause.each && record.cause.each.length > 8)
    const html = recordHtml(one)
    assert.match(words(html), new RegExp(`Signal that arrived · ${one.cause.each.length} `))
    for (const { object } of one.cause.each) assert.ok(html.includes(`<code>${object}</code>`), object)
    assert.match(words(recordHtml(samples.own.memory.records[0])), /Done in a wake that goes on \/App\/tasks\/9 [\d.]+/)
})

test('what an earlier version recorded with one cause is shown with that one', () => {
    assert.deepEqual(marked(samples.earlier), ['Signal that arrived This tick /App/chat 60.25'])
    assert.match(words(recordHtml(samples.earlier.memory.records[0])), /Signal that arrived \/App\/chat 60\.25/)
    assert.match(nodeText(samples.earlier, `${TREE}/2`), /Signal that arrived \/App\/chat not below/)
})

test('a judgment of several items says each of them', (t) => {
    t.after(() => setLanguage('en'))
    const node = samples.together.behavior_tree.nodes.find((one) => one.condition.some(({ item }) => item.any && item.any.length > 3))
    const text = nodeText(samples.together, node.node)
    for (const one of node.condition[0].item.any) assert.ok(text.includes(one.object || `${one.in}/*`), JSON.stringify(one))
    const added = samples.rewritten.behavior_tree.nodes.find((one) => one.condition.some(({ item }) => item.what === 'time of day')).node
    assert.match(nodeText(samples.rewritten, added),
        /External event chat\/message \/App\/chat\/harness:@user\/\* or Signal that arrived \/App\/chat \/App\/calendar or External event probe\/a not below [\d.]+ /)
    setLanguage('zh')
    assert.match(nodeText(samples.rewritten, added), /外部事件 chat\/message \S+ 或 到达的信号 \/App\/chat \/App\/calendar 或 外部事件 probe\/a 不低于 [\d.]+ /)
})

test('the time of day is a time, on the blackboard and as a threshold', (t) => {
    t.after(() => setLanguage('en'))
    const row = () => words(rows(samples.earlier).find((one) => /Time of day|一天里的时刻/.test(one)))
    const { value } = samples.earlier.blackboard.items.find((one) => one.what === 'time of day')
    assert.equal(row(), `Time of day ${String(Math.floor(value)).padStart(2, '0')}:${String(Math.floor((value % 1) * 60 + 1e-3)).padStart(2, '0')}`)
    assert.match(words(treeHtml(samples.rewritten.behavior_tree.nodes)), /Time of day not below 22:\d\d/)
    setLanguage('zh')
    assert.match(row(), /^一天里的时刻 \d\d:\d\d$/)
    assert.deepEqual(marked(samples.own).map((one) => one.replace(/ [\d.]+$/, '')), ['进行中的唤醒做成的 本次处理 /App/tasks/9'])
})

test('a node that was rewritten is marked, and the root says how often the tree was', (t) => {
    t.after(() => setLanguage('en'))
    const { nodes, rewrites } = samples.rewritten.behavior_tree, changed = nodes.filter((one) => 'rewritten' in one)
    assert.equal(changed.length, 2)
    assert.equal(treeHtml(nodes, rewrites).match(/>Rewritten</g).length, 2)
    for (const { node } of changed) assert.match(nodeText(samples.rewritten, node), / Rewritten /)
    assert.match(nodeText(samples.rewritten, TREE), /3 rewrites$/)
    assert.doesNotMatch(treeHtml(samples.beginning.behavior_tree.nodes, samples.beginning.behavior_tree.rewrites), /[Rr]ewrit/)
    setLanguage('zh')
    assert.match(nodeText(samples.rewritten, changed[0].node), / 已改写 /)
    assert.match(nodeText(samples.rewritten, TREE), /改写 3 次$/)
})

test('a record of a node that is gone names it', () => {
    const there = new Set(samples.rewritten.behavior_tree.nodes.map((one) => one.node))
    const gone = samples.rewritten.memory.records.filter((one) => one.node && !there.has(one.node))
    assert.ok(gone.length)
    const html = recordsHtml(samples.rewritten.memory.records)
    for (const { node } of gone) assert.ok(html.includes(`<code>${node}</code>`))
    assert.doesNotMatch(html, /undefined|null|\[object/)
})

test('a tree begins with a node that does nothing for what the agent does itself, and one that wakes the model', () => {
    assert.match(nodeText(samples.beginning, `${TREE}/2`), /^2 Nothing Done in a wake that goes on not below [\d.]+$/)
    assert.match(nodeText(samples.beginning, `${TREE}/1`), /^1 Wake the model Whatever arrived not below /)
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
    for (const sample of Object.values(samples)) {
        for (const html of [sample.behavior_tree && treeHtml(sample.behavior_tree.nodes, sample.behavior_tree.rewrites), sample.blackboard && blackboardHtml(sample.blackboard),
            sample.memory && recordsHtml(sample.memory.records)]) assert.doesNotMatch(html || '', /undefined|\[object|NaN|>null|null null/)
    }
})
