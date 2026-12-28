import assert from 'node:assert/strict'
import test from 'node:test'
import { editedFields } from './calendar-edit.js'

const was = { title: 'Stand-up', kind: 'task', at: 1000, until: 4600, repeat: 'daily', note: 'kiwi' }

test('an edit sends only what was changed', () => {
    assert.deepEqual(editedFields({ ...was }, was), {})
    assert.deepEqual(editedFields({ ...was, title: 'Edited', note: '' }, was), { title: 'Edited', note: '' })
})

test('a changed start or end goes with the other time of the occurrence', () => {
    assert.deepEqual(editedFields({ ...was, at: 1900 }, was), { at: 1900, until: 4600 })
    assert.deepEqual(editedFields({ ...was, until: 6400 }, was), { at: 1000, until: 6400 })
    assert.deepEqual(editedFields({ ...was, at: 1900, until: 6400 }, was), { at: 1900, until: 6400 })
})

test('an entry without an end gets none from a new start', () => {
    assert.deepEqual(editedFields({ ...was, at: 1900 }, was, false), { at: 1900 })
    assert.deepEqual(editedFields({ ...was, until: 6400 }, was, false), { at: 1000, until: 6400 })
})
