import test from 'node:test'
import assert from 'node:assert/strict'
import { pickerRows, matchingRows, calendarScope, SHELL_PAGES } from './shell_logic.js'
import { calendarSources, readCalendars } from './calendar-sources.js'

const roster = [
    { id: 'skip', moved: true }, { id: 'all', name: 'Blue', role: 'Editor', model: 'Claude' },
    { id: 'second', name: 'Blue', persona: 'Writer', status: 'Away' },
]
const labels = { all: 'All', me: 'Me', allSub: 'All calendars', meSub: 'Mine' }

test('five peer pages map directly onto their keyboard positions', () => {
    assert.deepEqual(SHELL_PAGES.map(p => [p.id, ...p.keys]), [
        ['messages', 'mod+1'], ['work', 'mod+2'], ['calendar', 'mod+3'],
        ['customize', 'mod+4'], ['moments', 'mod+5'],
    ])
})

test('calendar scope and partner id have separate namespaces; search never rewrites either', () => {
    const rows = pickerRows(roster, true, labels)
    assert.deepEqual(rows.map(x => x.kind), ['all', 'owner', 'partner', 'partner'])
    for (const query of ['claude','writer away','nothing','']) {
        const filtered = matchingRows(rows, query)
        assert.equal(filtered.length, query === '' ? 4 : query === 'nothing' ? 0 : 1)
        assert.equal(rows[0].label, 'All')
        assert.equal(rows[1].label, 'Me')
    }
    assert.equal(matchingRows(rows, ' Blue editor ')[0].id, 'all')
    assert.deepEqual(pickerRows(roster, false, labels).map(r => r.id), ['all', 'second'])
})

test('calendar owner projection preserves actual creator, history type, scoped ids and origin', async () => {
    const result = await readCalendars(calendarSources(roster), async id => ({ entries: [
        { id: '1', by: id === 'second' ? 'owner' : 'agent', start: 1, title: 'Scheduled' },
        { id: 'log-2', who: 'owner', start: 2, title: 'Conversation' },
    ] }))
    const mine = calendarScope(result.entries, true)
    assert.deepEqual(mine.map(e => e.id), ['1/second', 'log-2/all', 'log-2/second'])
    assert.equal(mine[0].source, 'second')
    assert.equal(calendarScope(result.entries, false).length, 4)
})

test('an unavailable partner cannot silently turn an all-calendars view into a partial view', async () => {
    const r = await readCalendars(calendarSources(roster), async id => id === 'all' ? { entries: [] } : null)
    assert.deepEqual(r.unavailable, ['Blue (second)'])
    assert.equal(r.entries, undefined)
})
