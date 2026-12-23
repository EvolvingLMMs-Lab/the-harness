import test from 'node:test'
import assert from 'node:assert/strict'
import { hasSharedArtifact, previewQuery } from './shared_preview_logic.js'

globalThis.location = { search: '' }
const { sharedCard, showSharedPreview } = await import('./shared_preview.js')

test('only a server boolean can identify a share, even when the row contains local references', async () => {
    const hint = { message_id:'dm1', id:'p1', text:'file:///a', target_ids:['file:///a'],
        source_ref:{ kind:'artifact', uri:'file:///a' }, media:[{ kind:'file', uri:'file:///a' }] }
    assert.equal(hasSharedArtifact({ has_shared_artifact:true }), true)
    for (const value of [undefined, false, 'true', 1, null]) {
        const row = { ...hint, has_shared_artifact:value }
        assert.equal(hasSharedArtifact(row), false)
        for (const kind of ['message', 'moment']) {
            assert.equal(previewQuery(kind, row), null)
            assert.equal(sharedCard(kind, row), '')
            await showSharedPreview(kind, row) // No dialog or request, even on direct invocation.
        }
    }
})

test('ordinary messages with server IDs cannot offer a preview', () => {
    for (const text of ['Hi', 'https://example.org/', 'file:///example']) {
        const row = { message_id:'m:5', text }
        assert.equal(previewQuery('message', row), null)
        assert.equal(sharedCard('message', row), '')
    }
})

test('both types of share select one real source ID and never forward a path or supplied viewer', () => {
    const item = { has_shared_artifact:true, viewer:'agent', id:'m', message_id:'server',
        uri:'file:///a', source_moment_id:'elsewhere' }
    assert.deepEqual(previewQuery('message', item), { viewer:'owner', message_id:'server' })
    assert.deepEqual(previewQuery('moment', item), { viewer:'owner', moment_id:'m' })
    assert.deepEqual(previewQuery('message', { id:'room-id', has_shared_artifact:true }),
        { viewer:'owner', message_id:'room-id' })
    assert.equal(previewQuery('uri', item), null)
    for (const id of [undefined, '', ' ', 4, 'seq:7', 'pending:abc', 'file:///a', 'C:/a', 'a'.repeat(257)]) {
        for (const kind of ['message', 'moment']) {
            const row = { has_shared_artifact:true, id }
            assert.equal(previewQuery(kind, row), null)
            assert.equal(sharedCard(kind, row), '')
        }
    }
})

test('card labels never expose local paths, external web sources remain readable', async () => {
    const { sourceLabel } = await import('./shared_preview_logic.js')
    for (const uri of ['file:///private/page', 'C:\\private\\page', '\\\\host\\private', '/private/page', '../private']) {
        const source_ref = { kind:'artifact', title:uri, uri }
        assert.equal(sourceLabel(source_ref), '')
        assert.equal(sourceLabel({ uri }), '')
        assert.equal(sourceLabel(uri), '')
        for (const kind of ['message', 'moment']) {
            const html = sharedCard(kind, { id:'abc', has_shared_artifact:true, source_ref })
            assert.match(html, /shared-card/)
            assert.doesNotMatch(html, /private/)
        }
    }
    assert.equal(sourceLabel('https://example.org/weather'), 'https://example.org/weather')
    assert.equal(sourceLabel({ kind:'web', uri:'https://example.org/weather' }), 'https://example.org/weather')
    assert.equal(sourceLabel({ kind:'web', title:'Forecast', uri:'https://example.org' }), 'Forecast')
    assert.match(sharedCard('message', { id:'abc', has_shared_artifact:true, source_ref:{title:'<report>'} }), /&lt;report&gt;/)
})
