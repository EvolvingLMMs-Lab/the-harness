import test from 'node:test'
import assert from 'node:assert/strict'

globalThis.location ??= { search: '' }
globalThis.document ??= { documentElement: { dataset: { theme: 'dark' } } }

const {
    summarizeStructure,
    extractEditableFields,
    verbsForThing,
    formatOutcome,
    buildVerbPayload,
    normalizeBridgeRequest,
} = await import('./space.js')

test('normalizeBridgeRequest validates JSON-RPC 2.0 ASP Host Bridge and rejects unknown methods', () => {
    assert.deepEqual(
        normalizeBridgeRequest({ jsonrpc: '2.0', id: 1, method: 'asp/initialize', params: { protocolVersion: 0 } }, 'lab'),
        { protocol: 'rpc', type: 'initialize', id: 1, params: { protocolVersion: 0 } },
    )
    assert.deepEqual(
        normalizeBridgeRequest({ jsonrpc: '2.0', method: 'asp/notifications/initialized' }, 'lab'),
        { protocol: 'rpc', type: 'initialized' },
    )
    assert.deepEqual(
        normalizeBridgeRequest({
            jsonrpc: '2.0',
            id: 2,
            method: 'asp/act',
            params: { verb: 'lab.put', object: 'item:1', args: { name: 'a' }, basis: 7 },
        }, 'lab'),
        {
            protocol: 'rpc',
            type: 'act',
            id: 2,
            body: { op: 'act', place: 'lab', verb: 'lab.put', object: 'item:1', args: { name: 'a' }, basis: 7 },
        },
    )
    assert.equal(normalizeBridgeRequest({ jsonrpc: '2.0', id: 3, method: 'evil/exec', params: {} }, 'lab'), null)
    assert.equal(normalizeBridgeRequest({ jsonrpc: '2.0', id: 4, method: 'asp/edit', params: { changes: [] } }, 'lab'), null)
})

test('formatOutcome preserves all five ASP outcomes including unknown known/unconfirmed', () => {
    const unk = formatOutcome({
        end: 'unknown',
        seq: 19,
        reason: { code: 'lab.link_lost', text: 'socket dropped' },
        known: { dispatched: true },
        unconfirmed: ['applied', 'persisted'],
    })
    assert.equal(unk.end, 'unknown')
    assert.equal(unk.symbol, '?')
    assert.equal(unk.headline, '? unknown #19')
    assert.equal(unk.detail, 'lab.link_lost: socket dropped')
    assert.deepEqual(unk.known, { dispatched: true })
    assert.deepEqual(unk.unconfirmed, ['applied', 'persisted'])

    const ref = formatOutcome({ end: 'refused', reason: { code: 'stale', text: 'basis outdated' } })
    assert.equal(ref.symbol, '⊘')
    assert.equal(ref.detail, 'stale: basis outdated')
})

test('verbsForThing filters verbs by single-inheritance type ancestry', () => {
    const vocab = {
        types: {
            'home.thing': {},
            'home.note': { parent: 'home.thing' },
            'home.draft': { parent: 'home.thing' },
        },
        verbs: {
            'home.archive': { object: 'home.thing' },
            'home.delete_draft': { object: 'home.draft' },
            'home.write_draft': {},
        },
    }
    const forNote = verbsForThing(vocab, { id: 'note:1', type: 'home.note' }).map(([k]) => k)
    assert.deepEqual(forNote, ['home.archive', 'home.write_draft'])
})

test('summarizeStructure and extractEditableFields + buildVerbPayload boundary checks', () => {
    const obs = {
        seq: 12,
        structure: {
            things: [
                { id: 'room:studio', type: 'home.room', title: 'Studio' },
                { id: 'note:1', type: 'home.note', title: 'Idea 1', status: 'open', updated_at: '2026-01-01', meta: {} },
            ],
            relations: [{ rel: 'home.in', from: 'note:1', to: 'room:studio' }],
        },
    }
    const summary = summarizeStructure(obs)
    assert.equal(summary.seq, 12)
    assert.equal(summary.thingCount, 2)
    assert.equal(summary.relationCount, 1)
    assert.deepEqual(extractEditableFields(obs.structure.things[1]), [
        { key: 'title', value: 'Idea 1' },
        { key: 'status', value: 'open' },
    ])
    assert.throws(() => buildVerbPayload('lab', 'lab.put', '', '[1,2]'), /JSON object/)
    assert.throws(() => buildVerbPayload('lab', '', '', '{}'), /verb is required/)
})
