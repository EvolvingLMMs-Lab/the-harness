// Where the nodes of the behavior tree are, and which of them are shown.
import assert from 'node:assert/strict'
import test from 'node:test'

const { each, find, foldedAtFirst, layout, LAYOUTS, project, wayTo } = await import('./tree_layout.js')

// A tree of so many nodes at each step: [2, 3] is a root with two that have three each. `first`: how many of those in the root the tree began with.
function treeOf(widths, first = 0) {
    const make = (path, depth, learned) => ({ node: path, kind: depth < widths.length ? 'Selector' : 'leaf', learned,
        nodes: Array.from({ length: widths[depth] || 0 }, (_, at) => make(`${path}/${at + 1}`, depth + 1, learned || at >= first)) })
    return make('/t', 0, false)
}
const paths = (root) => { const found = []; each(root, ({ node }) => found.push(node)); return found }

test('no two nodes are on each other, in every layout, for a small tree and for a wide and a deep one', () => {
    for (const widths of [[], [1], [4], [2, 2], [60], [5, 6], [3, 3, 3], [1, 1, 1, 1, 4], [12, 0], [2, 9, 2]]) {
        for (const mode of LAYOUTS) {
            const root = treeOf(widths), shown = layout(project(root), mode)
            assert.deepEqual(shown.nodes.map((one) => one.path).sort(), paths(root).sort())
            assert.equal(shown.lines.length, shown.nodes.length - 1)
            for (const [at, one] of shown.nodes.entries()) {
                assert.ok(one.x > 0 && one.y > 0 && one.x < shown.width && one.y < shown.height, `${widths} ${mode} ${one.path}`)
                for (const other of shown.nodes.slice(at + 1)) assert.ok(Math.hypot(one.x - other.x, one.y - other.y) >= 48, `${widths} ${mode} ${one.path} ${other.path}`)
            }
        }
    }
    assert.deepEqual(layout(null, 'radial').nodes, [])
})

test('a directed layout goes the way it is called', () => {
    const at = (mode) => { const { at: found } = layout(project(treeOf([2, 2])), mode); return [found.get('/t'), found.get('/t/1'), found.get('/t/1/1')] }
    for (const [mode, on] of [['up', (a, b) => b.y < a.y], ['down', (a, b) => b.y > a.y], ['right', (a, b) => b.x > a.x]]) {
        const [root, inside, deeper] = at(mode)
        assert.ok(on(root, inside) && on(inside, deeper), mode)
    }
})

test('the nodes of a Selector and of a Sequence have their order on the line, others have none', () => {
    const tree = (kind) => ({ ...treeOf([3]), kind })
    const orders = (kind) => layout(project(tree(kind)), 'down').lines.map((one) => one.order)
    assert.deepEqual([orders('Selector'), orders('Sequence')], [[1, 2, 3], [1, 2, 3]])
    assert.ok(orders('Parallel').every((order) => !order))
})

test('a folded node says how many are in it, and that one of them goes on', () => {
    const root = treeOf([2, 3])
    find(root, '/t/1/2').running = true
    const shown = project(root, { folded: new Set(['/t/1']) })
    assert.deepEqual(paths(shown), ['/t', '/t/1', '/t/2', '/t/2/1', '/t/2/2', '/t/2/3'])
    const node = find(shown, '/t/1')
    assert.deepEqual([node.folded, node.hidden, node.running, find(shown, '/t/2').running], [true, 3, true, false])
    assert.equal(find(project(root), '/t/1').running, false)
})

test('a small tree is unfolded at first, of a large one what is below the second step is folded', () => {
    assert.equal(foldedAtFirst(treeOf([2, 3])).size, 0)
    assert.deepEqual([...foldedAtFirst(treeOf([3, 3, 3]))].sort(), paths(treeOf([3, 3])).filter((path) => path.split('/').length === 4).sort())
    assert.equal(foldedAtFirst(null).size, 0)
})

test('only what was learned is shown, with the nodes it is in; the others can be opened', () => {
    const root = treeOf([1, 4], 2) // in the one that the root contains, two of four
    const shown = project(root, { focus: 'learned' }), node = find(shown, '/t/1')
    assert.deepEqual(paths(shown), ['/t', '/t/1', '/t/1/3', '/t/1/4'])
    assert.deepEqual([node.others, node.faint, find(shown, '/t/1/3').faint], [2, true, false])
    const opened = project(root, { focus: 'learned', opened: new Set(['/t/1']) })
    assert.deepEqual([paths(opened).length, find(opened, '/t/1').opened, find(opened, '/t/1').others], [6, true, 0])
    find(root, '/t/1/1').running = true
    assert.equal(find(project(root, { focus: 'learned' }), '/t/1').running, true)
    assert.equal(paths(project(treeOf([1, 4], 9), { focus: 'learned' })).length, 6) // nothing was learned
})

test('what a search found is shown, whatever is folded or left out', () => {
    const root = treeOf([2, 3], 9)
    assert.ok(paths(project(root, { folded: new Set(['/t/1', '/t/2']), found: new Set(['/t/1/2']) })).includes('/t/1/2'))
    const some = treeOf([1, 4], 2)
    assert.deepEqual(paths(project(some, { focus: 'learned', found: new Set(['/t/1/1']) })), ['/t', '/t/1', '/t/1/1', '/t/1/3', '/t/1/4'])
    assert.deepEqual([...wayTo(root, '/t/1/2')].sort(), ['/t', '/t/1', '/t/1/2'])
    assert.equal(wayTo(root, '/t/9').size, 0)
})
