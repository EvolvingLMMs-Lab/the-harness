import test from 'node:test'
import assert from 'node:assert/strict'
import { movedSeries, upcoming } from './calendar-repeat.js'

const at = (day, hour, minute = 0) => new Date(2026, 11, day, hour, minute).getTime() / 1000
const now = at(29, 12)

test('moving an occurrence moves the entry to the next time of the moved series, never to one in the past', () => {
    const run = { first: at(20, 7), start: at(31, 7), repeat: 'daily' }
    assert.equal(movedSeries(run, at(31, 8, 30), now), at(30, 8, 30))
    assert.equal(movedSeries(run, at(31, 18), now), at(29, 18)) // still to come today
    const meeting = { first: at(1, 14), start: at(29, 14), repeat: 'weekly' }
    assert.equal(movedSeries(meeting, at(30, 15), now), at(30, 15))
    assert.equal(movedSeries({ ...meeting, start: at(22, 14) }, at(21, 14), now), at(28 + 7, 14))
})

test('a series that has not begun keeps the day it begins on', () => {
    const later = { first: at(40, 9), start: at(45, 9), repeat: 'daily' }
    assert.equal(movedSeries(later, at(45, 10), now), at(40, 10))
    assert.equal(movedSeries({ first: at(40, 9), start: at(54, 9), repeat: 'weekly' }, at(55, 9), now), at(41, 9))
})

test('a daily entry put on another day, and a weekly one put a week away, stay as they are', () => {
    assert.equal(movedSeries({ first: at(20, 7), start: at(30, 7), repeat: 'daily' }, at(33, 7), now), at(20, 7))
    assert.equal(movedSeries({ first: at(1, 14), start: at(29, 14), repeat: 'weekly' }, at(36, 14), now), at(1, 14))
})

test('the next time of a series is after now, and its first when that is to come', () => {
    assert.equal(upcoming(at(20, 7), 'daily', now), at(30, 7))
    assert.equal(upcoming(at(1, 14), 'weekly', now), at(29, 14))
    assert.equal(upcoming(at(29, 12), 'daily', now), at(30, 12))
    assert.equal(upcoming(at(40, 7), 'weekly', now), at(40, 7))
})
