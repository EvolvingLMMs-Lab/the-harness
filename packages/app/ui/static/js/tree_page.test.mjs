// The page of the behavior tree: what it says of a node, of the changes, in the list and on the blackboard, of what the routes gave in each
// situation (tests/test_agent_page_samples.py keeps it).
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

globalThis.location ??= { search: '' }
globalThis.document ??= { documentElement: { lang: 'en' }, querySelector: () => null, querySelectorAll: () => [] }

const { setLanguage } = await import('./i18n.js')
const { nested } = await import('./agent_text.js')
const { blackboardHtml, changedNodes, changesHtml, listHtml, matching, nodeHtml, triggersHtml } = await import('./tree_page.js')
const { each, find } = await import('./tree_layout.js')
const samples = JSON.parse(readFileSync(new URL('../../../../../tests/agent_page_samples.json', import.meta.url), 'utf8'))
setLanguage('en')

const TREE = '/Agent/behavior_tree/1'
const words = (html) => html.replace(/<svg[\s\S]*?<\/svg>/g, '').replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim()
const rows = ({ blackboard }) => blackboardHtml(blackboard).match(/<tr[\s\S]*?<\/tr>/g).slice(1)
const marked = (sample) => rows(sample).filter((row) => row.startsWith('<tr class="on">')).map(words)
const rootOf = ({ behavior_tree }) => nested(behavior_tree.nodes)
const nodeOf = (sample, path, given = {}) => nodeHtml(find(rootOf(sample), path), { depth: path === TREE ? 0 : 1, rewrites: sample.behavior_tree.rewrites, ...given })
const said = (...given) => words(nodeOf(...given))

test('the items that the last tick was for are marked on the blackboard, one or several', () => {
    assert.deepEqual(marked(samples.own).map((row) => row.replace(/ [\d.]+$/, '')), ['Done in a wake that goes on This tick /App/tasks/9'])
    const several = marked(samples.together)
    assert.equal(several.length, 8)
    for (const row of several) assert.match(row, /^Signal that arrived This tick \/App\/tasks\/\d [\d.]+$/)
    assert.match(marked(samples.earlier)[0], /^Signal that arrived This tick \/App\/chat [\d.]+$/) // recorded with one cause by an earlier version
    assert.equal(words(blackboardHtml({ items: [], came: [] })), 'Empty')
})

test('a node says when it is triggered, what it does and what it did last', () => {
    const { nodes } = samples.together.behavior_tree, records = samples.together.memory.records.filter((one) => one.node === `${TREE}/3`)
    assert.ok(records.length)
    const html = nodeOf(samples.together, `${TREE}/3`, { records }), text = words(html)
    assert.match(text, /^Write memory Call · 1 trigger Learned When Signal that arrived Tasks\/1 .* Does Write memory Text Something is here Recent triggers Signal that arrived .* Done \/Agent\/behavior_tree\/1\/3$/)
    assert.doesNotMatch(text, /[{}[\]"]|Selector|leaf/)
    assert.match(said(samples.together, `${TREE}/1`), /Whatever arrived strength not below [\d.]+ Does Wake the model Before that Add facts /)
    const inside = nodes.length - 1
    assert.match(said(samples.together, TREE), new RegExp(`^Behavior tree Selector · \\d+ triggers When None Contains ${inside} `))
    assert.equal(nodeOf(samples.together, TREE).match(/data-bt-go="/g).length, inside)
    assert.equal(words(triggersHtml([])), 'Recent triggers None')
})

test('a tree begins with a node that does nothing for what the agent does itself, and one that wakes the model', () => {
    assert.match(said(samples.beginning, `${TREE}/2`), /^Done in a wake that goes on Nothing · 0 triggers When Done in a wake that goes on strength not below [\d.]+ Does Nothing \/Agent/)
    assert.match(said(samples.beginning, `${TREE}/1`), /^Wake the model 2 triggers When Whatever arrived strength not below /)
    assert.match(said(samples.earlier, `${TREE}/2`), /Signal that arrived Messages strength not below/)
})

test('a judgment of several items says each of them', (t) => {
    t.after(() => setLanguage('en'))
    const node = samples.together.behavior_tree.nodes.find((one) => one.condition.some(({ item }) => item.any && item.any.length > 3))
    const html = nodeOf(samples.together, node.node)
    for (const one of node.condition[0].item.any) assert.ok(html.includes(`title="${one.object || `${one.in}/*`}"`), JSON.stringify(one))
    const added = samples.rewritten.behavior_tree.nodes.find((one) => one.condition.some(({ item }) => item.what === 'time of day')).node
    assert.match(said(samples.rewritten, added),
        /When · all of Message arrived Messages\/harness:@user · any or Signal that arrived Messages Calendar or External event probe\/a strength not below [\d.]+ Time of day not below 22:\d\d /)
    setLanguage('zh')
    assert.match(said(samples.rewritten, added), /条件 · 全部满足 来了消息 消息\/harness:@user · 任一 或 到达的信号 消息 日历 或 外部事件 probe\/a 强度 不低于 [\d.]+ 一天里的时刻 不低于 22:\d\d /)
})

test('the time of day is a time on the blackboard', (t) => {
    t.after(() => setLanguage('en'))
    const row = () => words(rows(samples.earlier).find((one) => /Time of day|一天里的时刻/.test(one)))
    const { value } = samples.earlier.blackboard.items.find((one) => one.what === 'time of day')
    assert.equal(row(), `Time of day ${String(Math.floor(value)).padStart(2, '0')}:${String(Math.floor((value % 1) * 60 + 1e-3)).padStart(2, '0')}`)
    setLanguage('zh')
    assert.match(row(), /^一天里的时刻 \d\d:\d\d$/)
    assert.deepEqual(marked(samples.own).map((one) => one.replace(/ [\d.]+$/, '')), ['进行中的唤醒做成的 本次处理 /App/tasks/9'])
})

test('a node that was rewritten is marked, and the root says how often the tree was', (t) => {
    t.after(() => setLanguage('en'))
    const changed = samples.rewritten.behavior_tree.nodes.filter((one) => 'rewritten' in one)
    assert.equal(changed.length, 2)
    for (const { node } of changed) assert.match(said(samples.rewritten, node), / Rewritten When/)
    assert.match(said(samples.rewritten, TREE), / · 3 rewrites When/)
    each(rootOf(samples.beginning), ({ node }) => assert.doesNotMatch(said(samples.beginning, node), /[Rr]ewrit|Learned/))
    setLanguage('zh')
    assert.match(said(samples.rewritten, changed[0].node), / 已改写 条件/)
    assert.match(said(samples.rewritten, TREE), / · 改写 3 次 条件/)
})

test('a node that goes on says so, in its own words and in the list', () => {
    const root = nested(samples.beginning.behavior_tree.nodes.map((one) => (one.node === `${TREE}/1` ? { ...one, running: true } : one)))
    assert.match(words(nodeHtml(find(root, `${TREE}/1`))), /In progress When/)
    assert.equal(listHtml(root, { open: new Set([TREE]) }).match(/<i title="In progress">/g).length, 1)
    assert.match(words(triggersHtml([{ record: '/m/2', time: 2, node: TREE, tick: 9, cause: { what: 'signal that arrived', object: '/App/chat', value: 60 }, result: null }])), /Signal that arrived Messages .* In progress$/)
})

test('a change says what happened to how many nodes, and those that are gone are named by what they were', (t) => {
    t.after(() => setLanguage('en'))
    const root = rootOf(samples.together), leaf = { kind: 'leaf', condition: [], action: { kind: 'call', path: '/App/chat', program: 'send', arguments: {} } }
    const changes = [
        { number: 10, time: 6, program: 'remove', nodes: ['/Agent/behavior_tree/1/71'], given: { node: '/Agent/behavior_tree/1/71' } },
        { number: 9, time: 5, program: 'remove', nodes: ['/Agent/behavior_tree/1/70'], given: { node: '/Agent/behavior_tree/1/70' } },
        { number: 8, time: 4, program: 'change', nodes: [`${TREE}/3`], given: { node: `${TREE}/3` } },
        { number: 7, time: 3, program: 'add', nodes: ['/Agent/behavior_tree/1/71'], given: leaf },
        { number: 6, time: 2, program: 'grow', nodes: [`${TREE}/3`, '/Agent/behavior_tree/1/72'], given: { nodes: [{ node: leaf }, { node: leaf }] } },
        { number: 1, time: 1, program: 'plant', nodes: [TREE, `${TREE}/1`], given: {} },
    ]
    const text = words(changesHtml(changes, root))
    for (const one of [/^Removed a node .{0,40} Send message Removed a node/, /Removed a node .* behavior tree\/1\/70/i, /Changed a node .* Write memory/, /Added a node .* Send message/, /Grew 2 nodes .* Write memory, Send message/, /The first nodes .* Behavior tree, Wake the model/]) assert.match(text, one)
    const open = changesHtml(changes, root, { selected: 6, more: true })
    assert.equal(open.match(/data-bt-go="/g).length, 1) // the one that is there can be gone to
    assert.match(words(open), /Write memory Send message Removed/)
    assert.match(open, /data-bt-earlier/)
    assert.deepEqual(changedNodes(changes.find((one) => one.program === 'add'), root, changes).map(({ there, node }) => [there, node.kind]), [[false, 'leaf']])
    assert.equal(words(changesHtml([], root)), 'Empty')
    setLanguage('zh')
    assert.match(words(changesHtml(changes, root)), /长出 2 个节点/)
})

test('the list shows what is unfolded, or the nodes that a search found with those they are in', () => {
    const root = rootOf(samples.together), all = samples.together.behavior_tree.nodes.length
    const count = (given) => (listHtml(root, { open: new Set(), ...given }).match(/class="bt-row/g) || []).length
    assert.deepEqual([count({}), count({ open: new Set([TREE]) })], [1, all])
    const whole = { node: '/Agent/behavior_tree', kind: 'Parallel', condition: [], nodes: [root] }, learned = listHtml(whole, { open: new Set([whole.node, TREE]), focus: 'learned' })
    assert.equal(learned.match(/class="bt-row/g).length, 2 + samples.together.behavior_tree.nodes.filter((one) => one.learned).length)
    const found = matching(root, 'something IS here')
    assert.ok(found.size > 0 && !found.has(TREE))
    assert.equal(count({ matches: found }), 1 + found.size)
    assert.deepEqual([...matching(root, 'wake the model')], [`${TREE}/1`])
    assert.equal(matching(root, ' '), null)
    assert.match(words(listHtml(root, { open: new Set(), matches: matching(root, 'no such words') })), /No matching nodes/)
})

test('no sample is shown with something that is no text, and what is written in a node is no markup', () => {
    for (const sample of Object.values(samples)) {
        if (sample.blackboard) assert.doesNotMatch(blackboardHtml(sample.blackboard), /undefined|\[object|NaN|>null|null null/)
        if (!sample.behavior_tree) continue
        each(rootOf(sample), ({ node }) => {
            const records = (sample.memory?.records || []).filter((one) => one.node === node)
            assert.doesNotMatch(nodeOf(sample, node, { records }), /undefined|\[object|NaN|>null|null null/, node)
        })
    }
    const html = nodeHtml({ node: '/t/<i>', kind: 'leaf', condition: [], nodes: [], action: { kind: 'call', path: '/<b>', program: 'go', arguments: { text: '<script>' } } })
    assert.doesNotMatch(html, /<b>go|<script|\/<i>/i)
})
