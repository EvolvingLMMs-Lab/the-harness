import test from 'node:test'
import assert from 'node:assert/strict'
import { hasSharedArtifact, previewQuery } from './shared_preview_logic.js'

test('local artifacts are indicated by share metadata, never by interpreting message prose', () => {
    assert.ok(hasSharedArtifact({ source_ref:{ kind:'artifact', title:'Page' } }))
    assert.ok(hasSharedArtifact({ target_ids:['file:///a'] }))
    assert.ok(hasSharedArtifact({ media:[{ kind:'file', uri:'file:///a' }] }))
    for (const item of [{ text:'file:///a' }, { target_ids:['https://example.com'] },
        { source_ref:{ kind:'web', uri:'https://example.com' } }, { media:[{ kind:'image', uri:'data:...' }] }])
        assert.equal(hasSharedArtifact(item), false)
})

test('preview requests select exactly one server ID even if a share supplies its own viewer or path', () => {
    const item = { viewer:'agent', id:'seq:7', message_id:'server', uri:'file:///a', source_moment_id:'m' }
    assert.deepEqual(previewQuery('message', item), { viewer:'owner', message_id:'server' })
    assert.deepEqual(previewQuery('moment', { ...item, id:'m' }), { viewer:'owner', moment_id:'m' })
    assert.equal(previewQuery('message', { id:'seq:7' }), null)
    assert.equal(previewQuery('message', { message_id:'file:///a' }), null)
    assert.equal(previewQuery('uri', item), null)
})
