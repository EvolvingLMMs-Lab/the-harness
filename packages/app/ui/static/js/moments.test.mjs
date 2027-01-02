import test from 'node:test'
import assert from 'node:assert/strict'
import {
    filterMomentsByAuthor, getUnreadMomentAuthors, momentImage, momentRequests, timeline,
} from './moments_logic.js'

const row = (author_id, id, created_at, unread = true) => ({ author_id, id, created_at, unread })
const authors = (list, active) => getUnreadMomentAuthors(list, active).map(p => p.author_id)

test('timeline distinguishes service absence and an empty stream, preserves host unread count', () => {
    assert.equal(timeline(null), null)
    assert.equal(timeline({ available: false, moments: [] }), null)
    assert.equal(timeline({ moments: {} }), null)
    assert.deepEqual(timeline({ moments: [] }), { posts: [], count: 0 })
    assert.deepEqual(timeline({ moments: [], unread_count: 8 }), { posts: [], count: 8 })
})

test('opaque IDs, duplicate rows and mixed timestamp formats preserve chronological order', () => {
    const older = row('A', 'zz', '2025-01-01T00:00:00Z', false)
    const newest = row('A', 'aa', Date.UTC(2025, 1, 1))
    const middle = row('owner', 'owner-id', Date.UTC(2025, 0, 2) / 1000)
    const moments = Object.freeze([older, newest, null, middle, newest])
    const result = timeline({ moments })
    assert.deepEqual(result.posts, [newest, middle, older])
    assert.equal(result.count, 1)
    assert.deepEqual(filterMomentsByAuthor(result.posts, 'A'), [newest, older])
    assert.deepEqual(filterMomentsByAuthor(result.posts, 'unknown'), [])
    assert.deepEqual(filterMomentsByAuthor(result.posts, null), result.posts)
})

test('duplicate moment pages retain a missing marker without overriding a newer explicit false', () => {
    const a = row('A', 'x', 3)
    const shared = { ...a, created_at:2, has_shared_artifact:true }
    const get = newer => timeline({ moments:[newer, shared] }).posts[0]
    assert.equal(get(a).has_shared_artifact, true)
    assert.equal(get({ ...a, has_shared_artifact:false }).has_shared_artifact, false)
    assert.notEqual(get({ ...a, author_id:'B' }).has_shared_artifact, true)
    assert.equal(a.has_shared_artifact, undefined)
})

test('latest row reflects read watermark, viewing pins an author and new posts reappear', () => {
    const stream = [row('owner', 'o', 3), row('A', 'a', 2, false), row('A', 'b', 1)]
    assert.deepEqual(authors(stream), [])
    assert.deepEqual(authors(stream, 'A'), ['A'])
    assert.deepEqual(authors(stream, 'owner'), [])
    assert.deepEqual(authors([row('A', 'new', 4), ...stream]), ['A'])
})

test('five newest unique authors including the current author if outside the top five', () => {
    const rows = [...'AABCDEF'].map((author, i) => row(author, String(i), 50 - i))
    assert.deepEqual(authors(rows), [...'ABCDE'])
    assert.deepEqual(authors(rows, 'F'), [...'ABCDF'])
})

test('only a single locally resolved picture is displayed, never a raw world URI or off-host fetch', () => {
    const origin = 'http://localhost:4567'
    const image = (uri, kind = 'image') => momentImage([{ uri, kind }], origin)
    assert.equal(image('/static/1.png', 'sticker'), origin + '/static/1.png')
    assert.equal(image('/api/app/attachments/123'), origin + '/api/app/attachments/123')
    assert.equal(image('data:image/png;base64,AAAA'), 'data:image/png;base64,AAAA')
    for (const uri of ['world://item', '//elsewhere/static/x', 'data:image/svg+xml;base64,AAAA',
        'javascript:void(0)', '/static/../path', '/api/app/artifact-preview?moment_id=other',
        '/api/app/attachments/../moments', '']) assert.equal(image(uri), '')
    assert.equal(image('/static/1.png', 'video'), '')
})

function deferred() {
    let resolve
    const promise = new Promise(done => { resolve = done })
    return { promise, resolve }
}

test('a late read cannot undo a newer host receipt or a committed change', async () => {
    const a = deferred(), b = deferred(), c = deferred(), calls = [a, b, c], accepted = []
    const { refresh, act } = momentRequests({
        moments: () => calls.shift().promise,
        momentsAct: async () => ({ ok: true, data: { ok: true } }),
    }, state => accepted.push(state))
    const old = refresh(), fresh = refresh()
    b.resolve({ moments: [], unread_count: 1 })
    await fresh
    a.resolve({ moments: [], unread_count: 2 })
    await old
    const beforeWrite = refresh()
    await act('like', { moment_id: 'x' })
    c.resolve({ moments: [], unread_count: 3 })
    await beforeWrite
    assert.deepEqual(accepted, [{ posts: [], count: 1 }])
})

test('duplicate writes are suppressed until settled, failures retain the retry path', async () => {
    const first = deferred()
    let n = 0
    const { act } = momentRequests({
        momentsAct: () => ++n === 1 ? first.promise : { ok: true, data: { id: 'ok' } },
    }, assert.fail)
    const pending = act('publish', { text: 'first' })
    assert.equal(await act('publish', { text: 'duplicate' }), null)
    first.resolve({ ok: true, data: { available: false } })
    await assert.rejects(pending)
    assert.equal((await act('publish', { text: 'retry' })).data.id, 'ok')
    assert.equal(n, 2)
})

test('only resolve a DM to the displayed author, original post and a real chat', async () => {
    const { matchesDirect } = await import('./moments_logic.js')
    const p = row('reed', 'm-10', 11)
    const r = { ok: true, peer_id: 'reed', source_moment_id: 'm-10', chat_id: 'main' }
    assert.ok(matchesDirect(p, r))
    for (const bad of [{ peer_id:'luna' }, { chat_id:' ' }, { chat_id: 1 }, { ok:false }, { source_moment_id:'other' }])
        assert.equal(matchesDirect(p, { ...r, ...bad }), false)
    assert.equal(matchesDirect({ ...p, author_id:'owner' }, { ...r, peer_id:'owner' }), false)
})

test('per-post read receipts require visibility and match only the selected timeline', async () => {
    const { visibleUnread } = await import('./moments_logic.js')
    const posts = [row('b','1',3), row('a','2',2), row('b','3',1,false), row('b','4',0)]
    const entries = posts.map(p => ({ target: { dataset:{ moment:p.id }, isConnected:true },
        isIntersecting:true, intersectionRect:{ width:100, height:24 } }))
    const seen = new Set(['4'])
    assert.deepEqual(visibleUnread(entries, posts, 'b', seen), ['1'])
    assert.deepEqual(visibleUnread(entries, posts, 'a', seen), ['2'])
    assert.deepEqual(visibleUnread(entries, posts, null, seen), [])
    entries[0].target.isConnected = false
    entries[1].intersectionRect.height = 0
    assert.deepEqual(visibleUnread(entries, posts, 'b', seen), [])
    assert.deepEqual(visibleUnread(entries, posts, 'a', seen), [])
})

test('an unsuccessful application response cannot be projected as a timeline', () => {
    assert.equal(timeline({ ok:false, moments:[] }), null)
})

test('A4.1 momentImage allows /api/moments/media/* and watermark map tracks read state per author', () => {
    const origin = 'http://localhost:4567'
    assert.equal(
        momentImage({ image_url: '/api/moments/media/mm_1234.png', image_kind: 'image' }, origin),
        origin + '/api/moments/media/mm_1234.png',
    )
    assert.equal(
        momentImage({ image_url: '/api/moments/media/mm_1234.png', image_kind: 'image' }, origin, 'secret'),
        origin + '/api/moments/media/mm_1234.png?token=secret',
    )
    assert.equal(momentImage({ image_url: '/api/moments/media/../secret.png' }, origin), '')
    const stream = [
        { author_id: 'usr_me', id: 'm0', created_at: 30 },
        { author_id: 'ag_a', id: 'm2', created_at: 20 },
        { author_id: 'ag_b', id: 'm1', created_at: 10 },
    ]
    assert.deepEqual(
        getUnreadMomentAuthors(stream, { ag_a: 'm2' }, { myId: 'usr_me' }).map(p => p.author_id),
        ['ag_b'],
    )
    assert.deepEqual(
        getUnreadMomentAuthors(stream, { ag_a: 'm2', ag_b: 'm1' }, { myId: 'usr_me' }),
        [],
    )
})
