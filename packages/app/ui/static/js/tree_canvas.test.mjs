// How the behavior tree is drawn: the sign and the state of each node, the lines, and what the camera and the saved picture show.
import assert from 'node:assert/strict'
import test from 'node:test'

globalThis.location ??= { search: '' }
globalThis.document ??= { documentElement: { lang: 'en' }, querySelector: () => null, querySelectorAll: () => [] }

const { setLanguage } = await import('./i18n.js')
const { fitted, kept, pictureSize, signOf, treeSvg } = await import('./tree_canvas.js')
const { layout, project, wayTo } = await import('./tree_layout.js')
setLanguage('en')

const call = (path, program, given = {}) => ({ kind: 'call', path, program, arguments: given })
const leaf = (node, action, more = {}) => ({ node, kind: 'leaf', condition: [], action, nodes: [], learned: true, ...more })
const root = {
    node: '/t', kind: 'Parallel', condition: [], nodes: [
        { node: '/t/1', kind: 'Selector', condition: [{ item: 'cause', direction: 'not below', threshold: 1 }], learned: false, nodes: [
            leaf('/t/1/1', { kind: 'wake', before: [call('/Agent', 'write_facts'), call('/Agent', 'write_cause')] }, { running: true }),
            leaf('/t/1/2', { kind: 'nothing' })] },
        leaf('/t/2', call('/App/chat', 'send', { text: '<b>' })),
    ],
}
function draw(state = {}, given = {}) {
    const svg = treeSvg(layout(project(root, given), 'down'), { selected: null, way: new Set(), matches: null, changed: new Set(), ...state })
    const node = (path) => new RegExp(`<g class="([^"]*)" transform="[^"]*" data-bt-node="${path}"[\\s\\S]*?(?=<g class="st-node|</g></g></svg>)`).exec(svg)
    return { svg, node: (path) => node(path)?.[0], classes: (path) => node(path)?.[1].split(' '), lines: [...svg.matchAll(/<path class="(st-line[^"]*)"/g)].map((one) => one[1]) }
}

test('the sign of a node is of what it does, or of how it goes through those it contains', () => {
    assert.deepEqual([{ kind: 'Selector' }, { kind: 'Sequence' }, { kind: 'Parallel' }, leaf('', { kind: 'wake' }), leaf('', { kind: 'nothing' }), leaf('', call('/App/chat', 'send')), leaf('', call('/Agent', 'write_facts')),
        leaf('', call('/Agent', 'move')), leaf('', { kind: 'something new' })].map(signOf), ['Selector', 'Sequence', 'Parallel', 'wake', 'nothing', 'call', 'context', 'call', 'nothing'])
})

test('a node shows that it has a condition, was learned, and how many calls belong to it', () => {
    const { svg, node } = draw()
    assert.deepEqual([...svg.matchAll(/data-bt-node="([^"]*)"/g)].map((one) => one[1]), ['/t', '/t/1', '/t/1/1', '/t/1/2', '/t/2'])
    assert.deepEqual(['/t/1', '/t/2'].map((path) => /st-gate/.test(node(path))), [true, false])
    assert.deepEqual(['/t/1', '/t/2'].map((path) => /st-learned/.test(node(path))), [false, true])
    assert.match(node('/t/1/1'), /st-calls[\s\S]*>\+2</)
    assert.match(node('/t/2'), />Send a message</)
    assert.doesNotMatch(svg, /undefined|NaN|<b>/)
})

test('the root is on until another node is selected, and the way to that one is marked', () => {
    assert.ok(draw().classes('/t').includes('on'))
    const selected = '/t/1/2', { classes, lines } = draw({ selected, way: wayTo(root, selected) })
    assert.deepEqual([classes('/t').includes('on'), classes(selected).includes('on')], [false, true])
    assert.equal(lines.filter((one) => / way/.test(one)).length, 1) // the other part of the way leads to a node that goes on, too
})

test('a node that goes on is marked with the lines that lead to it, also where it is folded', () => {
    const { classes, lines } = draw()
    assert.ok(classes('/t/1/1').includes('run') && !classes('/t/1').includes('run'))
    assert.equal(lines.filter((one) => / run/.test(one)).length, 2)
    const folded = draw({}, { folded: new Set(['/t/1']) })
    assert.ok(folded.classes('/t/1').includes('run'))
    assert.match(folded.node('/t/1'), /st-fold is-folded" data-bt-fold="\/t\/1"[\s\S]*>2</)
})

test('a search leaves the nodes it did not find pale, a change rings those it was about', () => {
    const { classes, node } = draw({ matches: new Set(['/t/2']), changed: new Set(['/t/1/2']) })
    assert.deepEqual(['/t/1', '/t/2', '/t/1/2'].map((path) => classes(path).includes('muted')), [true, false, false])
    assert.deepEqual(['/t/2', '/t/1/2'].map((path) => /st-changed/.test(node(path))), [false, true])
})

test('what the tree began with is pale and can be shown where only what was learned is', () => {
    const { classes, node } = draw({}, { focus: 'learned' })
    assert.ok(classes('/t/1').includes('faint') && !classes('/t/2').includes('faint'))
    const without = structuredClone(root)
    without.nodes[0].nodes[1].learned = false
    const svg = treeSvg(layout(project(without, { focus: 'learned' }), 'radial'), { selected: null, way: new Set(), matches: null, changed: new Set() })
    assert.match(svg, /data-bt-others="\/t\/1"[\s\S]*?>\+1 core</)
    assert.ok(node('/t/1'))
})

test('a node stays where it is on the screen when the tree is drawn anew', () => {
    const before = { at: new Map([['/t', { x: 100, y: 40 }]]) }, after = { at: new Map([['/t', { x: 160, y: 30 }]]) }
    assert.deepEqual(kept(before, after, { scale: .5, x: 10, y: 20 }, '/t'), { scale: .5, x: -20, y: 25 })
    assert.equal(kept(before, after, { scale: 1, x: 0, y: 0 }, '/gone'), null)
})

test('a saved picture has a border, and is no larger than a canvas can be', () => {
    const small = pictureSize({ x: 10, y: 20, width: 300, height: 200 }), large = pictureSize({ x: 0, y: 0, width: 60000, height: 3000 })
    assert.ok(small.width > 300 && small.height > 200 && small.x < 10 && small.y < 20)
    assert.equal(small.scale, 2)
    assert.ok(large.width * large.scale <= 4096 && large.width * large.height * large.scale ** 2 <= 8e6)
})

test('a tree is seen as a whole in the middle, and above the buttons where the stage is low', () => {
    const shown = { width: 1000, height: 800 }
    const high = fitted(shown, { width: 900, height: 700 }), low = fitted(shown, { width: 420, height: 230 })
    assert.equal(high.y + shown.height * high.scale / 2, 350)
    assert.ok(low.y >= 0 && low.y + shown.height * low.scale <= 230 - 44)
    assert.equal(fitted({ width: 100, height: 100 }, { width: 900, height: 700 }).scale, 1)
})
