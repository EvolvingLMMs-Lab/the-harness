import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import {
    MAX_UNREAD_MOMENT_AUTHORS,
    computeMomentsBadgeCount,
    filterMomentsByAuthor,
    getUnreadMomentAuthors,
    isOwner,
    momentImage,
    timeline,
} from './moments_logic.js'

const jsDir = path.dirname(fileURLToPath(import.meta.url))
const staticDir = path.resolve(jsDir, '..')

const post = (author_id, id, created_at, extra = {}) => ({
    author_id,
    id,
    moment_id: id,
    created_at,
    text: `post ${id}`,
    ...extra,
})

test('A4.1 watermark state machine: cap 5, advance removes author, active stays highlighted, all read empties, new post reappears', () => {
    const myId = 'usr_alice'
    const stream = [
        post('usr_alice', 'm_self', 100),
        post('ag_a', 'm_a2', 90),
        post('ag_b', 'm_b1', 80),
        post('ag_c', 'm_c1', 70),
        post('ag_d', 'm_d1', 60),
        post('ag_e', 'm_e1', 50),
        post('ag_f', 'm_f1', 40),
        post('ag_a', 'm_a1', 30),
    ]

    // 6 unread non-self authors -> truncated to 5 newest, self excluded
    const initial = getUnreadMomentAuthors(stream, {}, { myId })
    assert.equal(initial.length, MAX_UNREAD_MOMENT_AUTHORS)
    assert.deepEqual(initial.map(x => x.author_id), ['ag_a', 'ag_b', 'ag_c', 'ag_d', 'ag_e'])
    assert.deepEqual(initial.map(x => x.moment_id), ['m_a2', 'm_b1', 'm_c1', 'm_d1', 'm_e1'])
    assert.ok(initial.every(x => x.unread === true))

    // Viewing ag_a advances watermark to m_a2: while active, ag_a stays highlighted in top bar with unread=false
    const wmAfterA = { ag_a: 'm_a2' }
    const whileViewingA = getUnreadMomentAuthors(stream, wmAfterA, { activeId: 'ag_a', myId })
    assert.equal(whileViewingA.length, 5)
    assert.equal(whileViewingA[0].author_id, 'ag_a')
    assert.equal(whileViewingA[0].unread, false)

    // Returning to All Moments (activeId=null): ag_a disappears, ag_f slides in
    const afterBack = getUnreadMomentAuthors(stream, wmAfterA, { activeId: null, myId })
    assert.deepEqual(afterBack.map(x => x.author_id), ['ag_b', 'ag_c', 'ag_d', 'ag_e', 'ag_f'])

    // All read -> empty array (strip removed from DOM)
    const allRead = {
        ag_a: 'm_a2', ag_b: 'm_b1', ag_c: 'm_c1', ag_d: 'm_d1', ag_e: 'm_e1', ag_f: 'm_f1',
    }
    assert.deepEqual(getUnreadMomentAuthors(stream, allRead, { activeId: null, myId }), [])

    // Viewing an already-read author still pins them while in single-author timeline
    const pinnedRead = getUnreadMomentAuthors(stream, allRead, { activeId: 'ag_c', myId })
    assert.deepEqual(pinnedRead.map(x => ({ id: x.author_id, unread: x.unread })), [{ id: 'ag_c', unread: false }])

    // Previously-read author ag_a posts a newer moment m_a3 -> automatically reappears as unread!
    const withNewPost = [post('ag_a', 'm_a3', 110), ...stream]
    const reappeared = getUnreadMomentAuthors(withNewPost, allRead, { activeId: null, myId })
    assert.deepEqual(reappeared.map(x => ({ id: x.author_id, mid: x.moment_id, unread: x.unread })), [
        { id: 'ag_a', mid: 'm_a3', unread: true },
    ])

    // Handbook §5 numeric maxCount shorthand also works
    assert.equal(getUnreadMomentAuthors(stream, {}, 3).length, 3)
})

test('A4.1 unified participant identity: zero owner hardcoding when myId is set', () => {
    assert.equal(isOwner('usr_alice', 'usr_alice'), true)
    assert.equal(isOwner('owner', 'usr_alice'), false)
    assert.equal(isOwner('ag_linxi', 'usr_alice'), false)
    // Legacy compatibility when myId is omitted
    assert.equal(isOwner('owner'), true)
    assert.equal(isOwner('_owner'), true)
    assert.equal(isOwner('ag_linxi'), false)

    const stream = [
        post('usr_alice', 'm1', 20),
        post('owner', 'm2', 10),
    ]
    const unread = getUnreadMomentAuthors(stream, {}, { myId: 'usr_alice' })
    assert.deepEqual(unread.map(x => x.author_id), ['owner'])
    assert.deepEqual(filterMomentsByAuthor(stream, 'usr_alice').map(x => x.id), ['m1'])
})

test('A4.1 timeline preserves legacy {posts, count} shape and projects v2 watermarks & unread_interactions', () => {
    // Legacy shape (must remain exact for moments.test.mjs)
    assert.deepEqual(timeline({ moments: [] }), { posts: [], count: 0 })

    // V2 shape with watermarks + unread_interactions
    const res = timeline({
        moments: [
            post('usr_alice', 'm1', 30),
            post('ag_linxi', 'm2', 20),
            post('ag_mika', 'm3', 10),
        ],
        read_watermark_by_author: { ag_linxi: 'm2' },
        unread_interactions: [
            { kind: 'like', moment_id: 'm1', actor_id: 'ag_linxi', created_at: 35 },
            { kind: 'comment', moment_id: 'm1', actor_id: 'ag_mika', comment_id: 'mc_1', text: 'nice', created_at: 36 },
        ],
        next_cursor: 'cur_next',
        has_more: true,
    }, { myId: 'usr_alice' })

    assert.equal(res.posts.length, 3)
    assert.deepEqual(res.watermarks, { ag_linxi: 'm2' })
    assert.equal(res.unreadInteractions.length, 2)
    // 1 unread author (ag_mika) + 2 unread interactions = 3
    assert.equal(res.count, 3)
    assert.equal(res.nextCursor, 'cur_next')
    assert.equal(res.hasMore, true)

    assert.equal(computeMomentsBadgeCount({
        posts: res.posts,
        watermarks: { ag_linxi: 'm2', ag_mika: 'm3' },
        unreadInteractions: [],
        myId: 'usr_alice',
    }), 0)
})

test('A4.1 momentImage allows /api/moments/media/* and post.image_url, appends token only when supplied, blocks traversal & off-origin', () => {
    const origin = 'http://127.0.0.1:4567'
    // A1.2 top-level image_url
    assert.equal(
        momentImage({ image_url: '/api/moments/media/mm_abc123.png', image_kind: 'image' }, origin),
        `${origin}/api/moments/media/mm_abc123.png`,
    )
    // With session token
    assert.equal(
        momentImage({ image_url: '/api/moments/media/mm_abc123.png', image_kind: 'image' }, origin, 'tok_xyz'),
        `${origin}/api/moments/media/mm_abc123.png?token=tok_xyz`,
    )
    // Media array fallback
    assert.equal(
        momentImage([{ kind: 'image', uri: '/api/moments/media/mm_def456.webp' }], origin),
        `${origin}/api/moments/media/mm_def456.webp`,
    )
    // Static path without token
    assert.equal(
        momentImage([{ kind: 'image', uri: '/static/x.png' }], origin, 'tok_xyz'),
        `${origin}/static/x.png`,
    )
    // Reject traversal, nested path, bad schemes, and off-origin URLs
    const bad = [
        '/api/moments/media/../secret.png',
        '/api/moments/media/%2e%2e/secret.png',
        '/api/moments/media/sub/file.png',
        'javascript:alert(1)',
        'world://artifact/1',
        'https://evil.example/api/moments/media/mm_abc123.png',
        '//evil.example/api/moments/media/mm_abc123.png',
        'data:image/svg+xml;base64,PHN2Zz4=',
    ]
    for (const uri of bad) {
        assert.equal(momentImage({ image_url: uri, image_kind: 'image' }, origin, 'tok_xyz'), '', `must reject ${uri}`)
    }
})

test('A4.1 static guards: unified /api/moments/* wiring, SSE subscription, zero prefs/agent coupling, zero hex colors in moments.css', () => {
    const momentsSrc = fs.readFileSync(path.join(jsDir, 'moments.js'), 'utf8')
    const apiSrc = fs.readFileSync(path.join(jsDir, 'api.js'), 'utf8')
    const appSrc = fs.readFileSync(path.join(jsDir, 'app.js'), 'utf8')
    const shellSrc = fs.readFileSync(path.join(jsDir, 'unified_shell.js'), 'utf8')
    const momentsCss = fs.readFileSync(path.join(staticDir, 'moments.css'), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '')

    // moments.js must NOT import agent or prefs or use moments.looked or IntersectionObserver or hardcoded 'owner' avatar
    assert.doesNotMatch(momentsSrc, /\bimport\s*\{[^}]*\bagent\b/)
    assert.doesNotMatch(momentsSrc, /\bimport\s*\{[^}]*\bprefs\b/)
    assert.equal(momentsSrc.includes('moments.looked'), false)
    assert.equal(momentsSrc.includes('IntersectionObserver'), false)
    assert.equal(momentsSrc.includes("avatar('owner'"), false)
    assert.equal(momentsSrc.includes('open_dm'), false)

    // moments.js must use unified API, liked_by_me, reply_to, myId, and expose onEvent + escape lock
    assert.match(momentsSrc, /momentsApi\.read\(\{\s*author_id:\s*authorId,\s*last_moment_id:\s*latest\.id\s*\}\)/)
    assert.match(momentsSrc, /momentsApi\.read\(\{\s*interactions:\s*true\s*\}\)/)
    assert.ok(momentsSrc.includes('p.liked_by_me'))
    assert.ok(momentsSrc.includes('payload.reply_to = comment.id'))
    assert.ok(momentsSrc.includes('avatar(myId(), 36)'))
    assert.match(momentsSrc, /function onEvent\(evt\)/)
    assert.match(momentsSrc, /function escape\(\)/)
    assert.match(momentsSrc, /if \(active !== null\) \{ openAuthor\(null\); return true \}/)

    // api.js wraps unified /api/moments/*
    for (const ep of [
        '/api/moments/feed',
        '/api/moments/publish',
        '/api/moments/delete',
        '/api/moments/like',
        '/api/moments/comment',
        '/api/moments/delete_comment',
        '/api/moments/read',
        '/api/moments/media',
    ]) {
        assert.ok(apiSrc.includes(ep), `api.js must wrap ${ep}`)
    }

    // app.js subscribes to moments SSE topic & 5 event types; unified_shell forwards to feed.onEvent
    assert.match(appSrc, /topics:\s*['"][^'"]*\bmoments\b[^'"]*['"]/)
    for (const ev of [
        'moments.post.created',
        'moments.post.deleted',
        'moments.liked',
        'moments.comment.created',
        'moments.comment.deleted',
    ]) {
        assert.ok(appSrc.includes(`'${ev}'`), `app.js must subscribe to ${ev}`)
    }
    assert.match(shellSrc, /feed\.onEvent\?\.\(evt\)/)

    // moments.css locks border-radius: 0 on .mom-canvas and has zero hardcoded hex colors
    assert.match(momentsCss, /\.mom-canvas\s*\{[^}]*border-radius:\s*0;/)
    const hexMatches = momentsCss.match(/#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})\b/g) || []
    assert.deepEqual(hexMatches, [])
})
