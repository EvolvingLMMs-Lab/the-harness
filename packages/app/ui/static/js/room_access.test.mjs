import { describe, it } from 'node:test'
import assert from 'node:assert/strict'

globalThis.location = { search: '' }
const { roomTitle, newTalkGroupDialog, addTalkMembersDialog } = await import('./room_access.js')

describe('Talk group dialog helpers', () => {
    it('escapes data-arg values on icon buttons without interpreting markup', async () => {
        const { ic } = await import('./ui.js')
        const button = ic('more', 'Group', { act: 'group-menu', arg: 'a"&b' })
        assert.ok(button.includes('data-arg="a&quot;&amp;b"'))
        assert.doesNotMatch(ic('more', 'Other'), /data-arg/)
    })
    it('names an unnamed group by who is in it, and never duplicates an existing title', () => {
        const people = ['a', 'b', 'c', 'd'].map(id => ({ id, name: id.toUpperCase() }))
        const two = roomTitle(people.slice(0, 2), false)
        assert.match(two, /^A.+B$/)
        assert.notEqual(roomTitle(people, false), roomTitle(people.slice(0, 3), false))
        assert.equal(roomTitle(people.slice(0, 2), false, [two.toLowerCase(), two + ' 2']), two + ' 3')
        assert.equal(roomTitle([], false), '')
        assert.ok(roomTitle([], true))
    })
    it('exports unified Talk group creation and member invitation dialogs', () => {
        assert.equal(typeof newTalkGroupDialog, 'function')
        assert.equal(typeof addTalkMembersDialog, 'function')
    })
})
