import assert from 'node:assert/strict'
import test from 'node:test'
import { laneCapacity, layoutTimed } from './calendar-layout.js'

const item = (id, top, bottom, priority = 2, dot = false) => ({ entry: { id }, top, bottom, priority, dot })
const layout = (items, capacity = 2) => layoutTimed(items, capacity, 44, 1056)
const groups = (items) => items.filter((x) => x.group).map((x) => x.group.map((e) => e.id))

test('keeps sparse events separate and gives visually overlapping items separate lanes', () => {
    const result = layout([item('plan', 100, 120, 1), item('activity', 104, 122), item('later', 124, 144)])
    assert.deepEqual(groups(result), [])
    assert.deepEqual(result.map(({ lane, of }) => [lane, of]), [[0, 2], [1, 2], [0, 1]])
})

test('one burst is one group when there is nothing important to keep outside', () => {
    const result = layout([item('one', 100, 125), item('two', 105, 125), item('three', 110, 128)])
    assert.deepEqual(groups(result), [['one', 'two', 'three']])
    assert.equal(result[0].of, 1)
    assert.ok(result[0].bottom - result[0].top >= 24)
})

test('preserves a directly actionable priority item only when the column can fit it', () => {
    const items = [item('one', 100, 118), item('attention', 102, 122, 0), item('plan', 104, 122, 1), item('two', 106, 124)]
    const wide = layout(items, laneCapacity(144, 'week'))
    assert.deepEqual(wide.filter((x) => x.entry).map((x) => x.entry.id), ['attention'])
    assert.deepEqual(groups(wide), [['one', 'plan', 'two']])
    const narrow = layout(items, laneCapacity(143, 'week'))
    assert.deepEqual(groups(narrow), [['one', 'attention', 'plan', 'two']])
})

test('dense trigger dots group even on a wide day, but isolated ones remain separate', () => {
    const items = [item('one', 100, 116, 2, true), item('two', 108, 124, 2, true), item('later', 200, 216, 2, true)]
    const result = layout(items, laneCapacity(600, 'day'))
    assert.deepEqual(groups(result), [['one', 'two']])
    assert.equal(result.find((x) => x.entry)?.entry.id, 'later')
})

test('a long event does not bridge two bursts, and groups do not spill past midnight', () => {
    const items = [item('long plan', 900, 1056, 1), item('a', 905, 923), item('b', 908, 930), item('c', 1040, 1056), item('d', 1042, 1056)]
    const result = layout(items)
    assert.deepEqual(groups(result), [['a', 'b'], ['c', 'd']])
    assert.equal(result.find((x) => x.entry)?.entry.id, 'long plan')
    assert.equal(result.at(-1).bottom, 1056)
    assert.equal(result.at(-1).bottom - result.at(-1).top, 24)
})

test('continuous bursts never collapse a day into a single block or duplicate an entry', () => {
    const items = Array.from({ length: 48 }, (_, i) => item(i, 100 + i * 8, 118 + i * 8))
    const result = layout(items)
    assert.ok(groups(result).length > 1)
    assert.deepEqual(result.flatMap((x) => x.group || [x.entry]).map((x) => x.id).sort((a, b) => a - b), items.map((x) => x.entry.id))
})
