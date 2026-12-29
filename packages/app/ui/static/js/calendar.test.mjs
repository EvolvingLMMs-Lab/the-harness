import test from 'node:test'
import assert from 'node:assert/strict'

globalThis.location ??= { search: '', origin: 'http://localhost', href: 'http://localhost/', pathname: '/' }
globalThis.localStorage ??= { getItem: () => null, setItem() {} }
globalThis.document ??= { addEventListener() {}, querySelector: () => null, querySelectorAll: () => [], documentElement: { dataset: {} } }
const { KEYS, stepped } = await import('./calendar.js')
const { SHORTCUTS } = await import('./keys.js')

test('every shortcut of the calendar does something', () => {
    const ids = SHORTCUTS.filter((key) => key.where === 'calendar').map((key) => key.id)
    assert.ok(ids.includes('cal-schedule'))
    assert.deepEqual(ids.filter((id) => typeof KEYS[id] !== 'function'), [])
})

test('previous and next go on by what the view shows', () => {
    const day = new Date(2026, 11, 29), days = (view, n) => Math.round((stepped(view, day, n) - day) / 86400000)
    assert.deepEqual(['day', 'week', 'schedule', 'year'].map((view) => days(view, 1)), [1, 7, 28, 365])
    assert.equal(days('schedule', -1), -28)
    assert.deepEqual([stepped('month', day, 1).getMonth(), stepped('month', day, 1).getDate()], [0, 1])
})
