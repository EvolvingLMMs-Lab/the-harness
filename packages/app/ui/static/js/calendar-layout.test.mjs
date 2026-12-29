import assert from 'node:assert/strict'
import test from 'node:test'
import { laneCapacity, layoutTimed, minutesAt, sideBySide, stretchAt, timeAt } from './calendar-layout.js'

const item = (id, top, bottom, priority = 2, dot = false, category = 'own') => ({ entry: { id }, top, bottom, priority, dot, category })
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
    assert.equal(result[0].category, 'own')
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

test('continuous bursts split cleanly without checkerboard zigzag or duplicating entries', () => {
    const items = Array.from({ length: 48 }, (_, i) => item(i, 100 + i * 8, 118 + i * 8))
    const result = layout(items)
    assert.ok(groups(result).length > 1)
    assert.deepEqual(result.flatMap((x) => x.group || [x.entry]).map((x) => x.id).sort((a, b) => a - b), items.map((x) => x.entry.id))
    // Every consecutive split group stays full-width in one column rather than alternating 50/50.
    for (const block of result) {
        assert.equal(block.of, 1)
        assert.equal(block.leftPct, 0)
        assert.equal(block.widthPct, 100)
    }
})

test('folds strictly per category and never mixes owner tasks into autonomous or learning groups', () => {
    const items = [
        item('owner-1', 100, 130, 1, false, 'owner'),
        item('owner-2', 116, 146, 1, false, 'owner'),
        item('own-1', 102, 122, 2, false, 'own'),
        item('own-2', 106, 126, 2, false, 'own'),
        item('own-3', 110, 130, 2, false, 'own'),
        item('learn-1', 104, 124, 2, false, 'learn'),
        item('learn-2', 108, 128, 2, false, 'learn'),
        item('learn-3', 112, 132, 2, false, 'learn'),
    ]
    const result = layout(items, 1)
    const singles = result.filter((x) => x.entry).map((x) => x.entry.id).sort()
    assert.deepEqual(singles, ['owner-1', 'owner-2'])
    const grouped = result.filter((x) => x.group)
    assert.equal(grouped.length, 2)
    assert.deepEqual(grouped.map((g) => g.category).sort(), ['learn', 'own'])
    assert.deepEqual(grouped.find((g) => g.category === 'own').group.map((e) => e.id), ['own-1', 'own-2', 'own-3'])
    assert.deepEqual(grouped.find((g) => g.category === 'learn').group.map((e) => e.id), ['learn-1', 'learn-2', 'learn-3'])
})

test('entries that overlap stand side by side, never one over another', () => {
    const staggered = layout([
        item('first', 100, 160, 1, false, 'owner'),
        item('second', 118, 178, 1, false, 'owner'),
        item('third', 136, 196, 1, false, 'owner'),
        item('late', 170, 210, 1, false, 'owner'),
    ], 3)
    for (const a of staggered) for (const b of staggered) {
        if (a === b || a.top >= b.bottom || b.top >= a.bottom) continue
        assert.ok(a.leftPct + a.widthPct <= b.leftPct + 0.01 || b.leftPct + b.widthPct <= a.leftPct + 0.01)
    }

    const coStart = layout([
        item('left', 200, 240, 1, false, 'owner'),
        item('right', 204, 240, 1, false, 'owner'),
    ], 1)
    assert.equal(coStart.length, 2)
    assert.equal(coStart[0].leftPct, 0)
    assert.equal(coStart[0].widthPct, 50)
    assert.equal(coStart[1].leftPct, 50)
    assert.equal(coStart[1].widthPct, 50)
})

test('folds chained overlapping non-owner bursts even when instantaneous overlap stays within lane capacity', () => {
    // 5 chained 20px autonomous mini-blocks stepping by 10px: max instantaneous overlap is only 2,
    // which is <= week capacity (2) and day capacity (4), yet they form a 5-item chain that must fold.
    const chainedOwn = [
        item('o1', 100, 120, 2, false, 'own'),
        item('o2', 110, 130, 2, false, 'own'),
        item('o3', 120, 140, 2, false, 'own'),
        item('o4', 130, 150, 2, false, 'own'),
        item('o5', 140, 160, 2, false, 'own'),
    ]
    for (const cap of [2, 4]) {
        const res = layout(chainedOwn, cap)
        assert.deepEqual(groups(res), [['o1', 'o2', 'o3', 'o4', 'o5']], `expected chained own burst to fold at cap=${cap}`)
        assert.equal(res.length, 1)
        assert.equal(res[0].category, 'own')
        assert.equal(res[0].widthPct, 100)
    }

    const chainedLearn = [
        item('l1', 200, 220, 2, false, 'learn'),
        item('l2', 210, 230, 2, false, 'learn'),
        item('l3', 220, 240, 2, false, 'learn'),
    ]
    const learnRes = layout(chainedLearn, 4)
    assert.deepEqual(groups(learnRes), [['l1', 'l2', 'l3']])
    assert.equal(learnRes[0].category, 'learn')
})

test('counts cross-category overlap when deciding to fold mixed owner, own, and learn windows', () => {
    // Short owner event (< 2*hour) overlaps 2 own + 2 learn events in a 2-lane week column.
    // Neither own nor learn exceeds capacity alone, but together with owner they crowd the slot.
    const mixed = [
        item('owner-meeting', 100, 140, 1, false, 'owner'),
        item('own-1', 104, 124, 2, false, 'own'),
        item('own-2', 108, 128, 2, false, 'own'),
        item('learn-1', 106, 126, 2, false, 'learn'),
        item('learn-2', 110, 130, 2, false, 'learn'),
    ]
    const res = layout(mixed, 2)
    assert.deepEqual(res.filter((x) => x.entry).map((x) => x.entry.id), ['owner-meeting'])
    const grouped = res.filter((x) => x.group)
    assert.equal(grouped.length, 2)
    assert.deepEqual(grouped.find((g) => g.category === 'own').group.map((e) => e.id), ['own-1', 'own-2'])
    assert.deepEqual(grouped.find((g) => g.category === 'learn').group.map((e) => e.id), ['learn-1', 'learn-2'])
})

test('in a narrow column no more stand side by side than their titles have room for, and the others are one block that names them', () => {
    const owner = (id, top, bottom) => item(id, top, bottom, 1, false, 'owner')
    const afternoon = [owner('weekly', 616, 658), owner('issue', 616, 636), owner('mail', 638, 658), owner('review', 627, 669)]
    const at = (width, items = afternoon) => layoutTimed(items, laneCapacity(width, 'week'), 44, 1056, sideBySide(width))
    assert.equal(at(152).length, 4)
    for (const width of [50, 87, 130, 152]) {
        const placed = at(width)
        assert.deepEqual(placed.flatMap((x) => x.group || [x.entry]).map((x) => x.id).sort(), ['issue', 'mail', 'review', 'weekly'])
        for (const block of placed) assert.ok(block.widthPct * width / 100 >= 42 || block.of === 1, `${width}: ${block.widthPct}`)
    }
    assert.deepEqual(groups(at(50)).map((ids) => ids.sort()), [['issue', 'mail', 'review', 'weekly']])
    // one of the owner and one of its own are one block of neither
    const [both] = at(50, [owner('call', 100, 140), item('notes', 110, 130)])
    assert.equal(both.category, 'mixed')
    // what does not go on at the same time stays apart, however narrow the column
    assert.deepEqual(groups(at(50, [owner('a', 100, 120), owner('b', 120, 140)])), [])
})

// New York, wherever this runs: at 02:00 on 14 March 2027 it is 03:00, and at 02:00 on 7 November 2027 it is 01:00 again.
test('a place in a day is that of its clock, and there and back is the same time', (t) => {
    const before = process.env.TZ
    process.env.TZ = 'America/New_York'
    t.after(() => { if (before === undefined) delete process.env.TZ; else process.env.TZ = before })
    const time = (text) => new Date(text).getTime() / 1000
    const [march, november] = [time('2027-03-14T00:00'), time('2027-11-07T00:00')]
    assert.deepEqual([time('2027-03-15T00:00') - march, time('2027-11-08T00:00') - november].map((s) => s / 3600), [23, 25])
    for (const day of [march, november, time('2027-06-01T00:00')]) {
        for (let minutes = 0; minutes <= 1440; minutes += 15) {
            if (day === march && minutes >= 120 && minutes < 180) continue // is not there
            assert.equal(minutesAt(day, timeAt(day, minutes)), minutes)
        }
    }
    assert.equal(minutesAt(march, time('2027-03-13T23:00')), -60)
    assert.equal(minutesAt(march, time('2027-03-15T01:00')), 1500)
    // what is drawn in the hour that is not there begins after it, and is as long as it is drawn
    assert.deepEqual(stretchAt(march, 120, 180), { start: time('2027-03-14T03:00'), end: time('2027-03-14T04:00') })
    assert.deepEqual(stretchAt(march, 90, 210), { start: time('2027-03-14T01:30'), end: time('2027-03-14T03:30') })
    // the hour that is there twice: the first of them, or the one that something is at already
    const second = time('2027-11-07T01:30-05:00')
    assert.equal(minutesAt(november, second), 90)
    assert.equal(timeAt(november, 90), second - 3600)
    assert.equal(timeAt(november, 90, second), second)
    assert.equal(timeAt(november, 105, second), second - 2700)
})
