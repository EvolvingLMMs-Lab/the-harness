import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const read = (rel) => fs.readFileSync(path.join(HERE, rel), 'utf8')

test('Talk guards against owner avatar innerHTML flicker, premature drawList, and thread avatar replacement', () => {
    const talkJs = read('talk.js')

    const syncAvIdx = talkJs.indexOf('function syncOwnerAvatars()')
    assert.ok(syncAvIdx !== -1)
    const syncAvBody = talkJs.slice(syncAvIdx, syncAvIdx + 600)
    assert.match(syncAvBody, /curImg\.getAttribute\('src'\)\s*===\s*url/)
    assert.match(syncAvBody, /el\.textContent\s*===\s*initial/)

    const syncIdx = talkJs.indexOf('async function sync(')
    assert.ok(syncIdx !== -1)
    const syncHead = talkJs.slice(syncIdx, syncIdx + 180)
    assert.doesNotMatch(syncHead, /drawList\(\)/, 'sync() should not redundantly redraw list before threads arrive')

    const recIdx = talkJs.indexOf('function reconcile(')
    assert.ok(recIdx !== -1)
    const recBody = talkJs.slice(recIdx, recIdx + 1100)
    assert.match(recBody, /oldPic\.innerHTML\s*===\s*newPic\.innerHTML/)
})
