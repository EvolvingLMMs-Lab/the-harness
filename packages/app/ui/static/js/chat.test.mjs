import assert from 'node:assert/strict'
import test from 'node:test'

globalThis.location ??= { search: '' }
globalThis.document ??= { documentElement: { lang: 'en' }, querySelector: () => null, querySelectorAll: () => [] }

const { collectPreviewHandoff, matchesPending, reconcilePending, renderFeed, stateCard } = await import('./chat.js')
const { setLanguage } = await import('./i18n.js')
setLanguage('en')

const ctx = { name: 'Nova', identity: 'nova', chat: 'main', busy: false }

test('a message shows its words, who said it, and what became of it', () => {
    const [mine, reply, other, failed, sending] = renderFeed([
        { seq: 1, event: 'user', from_owner: true, text: 'see @file:src/a.py <b>', time: 10, state: 'received' },
        { seq: 2, event: 'reply', text: '**done**', time: 11, state: 'sent' },
        { seq: 3, event: 'user', from_owner: false, name: '<i>Lee</i>', text: 'hello', time: 12 },
        { seq: 4, event: 'reply', text: 'no', time: 13, state: 'not sent', reason: 'refused: "blocked"' },
        { seq: 5, event: 'reply', text: 'soon', time: 14, state: 'sending' },
    ], ctx)
    assert.match(mine, /class="pe say me"/)
    assert.match(mine, /data-act="open-file" data-path="src\/a\.py"/)
    assert.match(mine, /&lt;b&gt;/)
    assert.match(reply, /<small>Nova<\/small>/)
    assert.match(reply, /<strong>done<\/strong>/)
    assert.doesNotMatch(reply, /Not sent|Sending/)
    assert.doesNotMatch(other, /say me/)
    assert.match(other, /&lt;i&gt;Lee/)
    assert.match(failed, /title="refused: &quot;blocked&quot;">Not sent/)
    assert.match(sending, /Sending/)
})

test('what the person said last says itself where it is until something is said after it', () => {
    const state = (...records) => renderFeed(records, ctx).map((row) => row.match(/class="msg-(?:state|unread-tag)">([^<]+)/)?.[1] || '')
    const mine = (seq, more) => ({ seq, event: 'user', text: 'x', time: seq, ...more })
    assert.deepEqual(state(mine(1), mine(2)), ['', 'Delivered'])
    assert.deepEqual(state(mine(1), { seq: 2, event: 'reply', text: 'y', time: 2 }), ['', ''])
    const sent = mine(undefined, { optimistic: true, clientId: 'p' })
    assert.deepEqual(state(mine(1), sent), ['', 'Sending'])
    assert.deepEqual(state({ ...sent, messageId: 'm' }), ['Delivered'])
    assert.match(renderFeed([mine(1)], { ...ctx, waiting: [{ id: 'q', text: 'z' }] }).at(-1), />Waiting</)
})

test('where the person says nothing, the only thing to do with a message is to copy it', () => {
    const html = renderFeed([{ seq: 1, event: 'user', text: 'a' }, { seq: 2, event: 'reply', text: 'b' }], ctx).join('')
    assert.deepEqual([...html.matchAll(/data-act="([^"]+)"/g)].map((m) => m[1]), ['msg-copy', 'msg-copy'])
})

test('where the person says something, they can branch from each message that the host has', () => {
    const html = renderFeed([{ seq: 1, id: '/m/1', event: 'user', text: 'a' }, { seq: 2, id: '/m/2', event: 'reply', text: '', files: [{ id: 'f', name: 'a.png', type: 'image/png' }] },
        { event: 'user', optimistic: true, clientId: 'p', text: 'c' }], { ...ctx, own: true })
    assert.deepEqual(html.map((row) => [...row.matchAll(/data-act="(msg-[^"]+)"/g)].map((m) => m[1])), [['msg-copy', 'msg-branch'], ['msg-branch'], []])
})

test('a message from which something branches says how many do, and a branch says where it is from', () => {
    const said = [1, 2, 3].map((seq) => ({ seq, id: `/m/${seq}`, event: 'reply', text: 'x' }))
    const [one, two] = renderFeed(said, { ...ctx, own: true, meta: { branches: [{ chat: 'c-1', id: '/m/1' }, { chat: 'c-2', id: '/m/2' }, { chat: 'c-3', id: '/m/2' }] } })
    assert.match(one, /data-act="msg-branches" data-arg="1".*1 branch</)
    assert.match(two, /2 branches</)
    const line = (records, more) => renderFeed(records, { ...ctx, ...more, meta: { branched: { chat: 'main', title: 'Main conversation', seq: 2, after: 2 } } }).findIndex((row) => row.includes('Branched from Main conversation<'))
    assert.equal(line(said), 2)
    assert.equal(line(said.slice(0, 2)), 2) // nothing was said in it yet
    assert.equal(line([...said.slice(0, 2), { event: 'user', optimistic: true, clientId: 'p', text: 'c' }]), 2)
    assert.equal(line(said.slice(2), { earlier: true }), -1) // it is among what is not loaded
    assert.equal(line(said.slice(2)), 0)
})

test('why it takes nothing is one card with what can be done about it', () => {
    assert.equal(stateCard({ state: 'running' }), '')
    const ended = { ...ctx, state: 'running', problem: { error: 'no answer' } }
    assert.match(renderFeed([], ended).join(''), /no answer/)
    assert.doesNotMatch(renderFeed([], { ...ended, busy: true }).join(''), /no answer/)
    const paused = stateCard({ ...ended, state: 'paused' })
    assert.deepEqual([...paused.matchAll(/data-act="([^"]+)">.*?<\/svg>([^<]+)/g)].map((m) => [m[1], m[2]]), [['agent-resume', 'Resume']])
    assert.doesNotMatch(paused, /no answer/)
    assert.match(stateCard({ state: 'out of quota' }), /Out of quota[\s\S]*data-act="settings" data-arg="budget"/)
    const failed = stateCard({ state: 'running', problem: { error: '<401>', fix: 'sign in' } })
    assert.match(failed, /Model error[\s\S]*&lt;401&gt;[\s\S]*sign in[\s\S]*data-act="model-pick"/)
    assert.match(stateCard({ state: 'not open' }), /data-act="host-logs"/)
})

test('why the model failed is said once, in the language of the page: on the card, and in the work only when that is opened', () => {
    const work = { work: 3, time: 10, ended: 12, state: 'failed', reason: 'ConnectionError: closed', steps: [] }, before = { ...work, work: 2, time: 5, ended: 6 }
    const problem = { time: 11.9, error: 'Claude did not answer: closed', fix: 'try again', error_zh: 'Claude 没有回应：closed', fix_zh: '再试一次' }
    const drawn = (more = {}) => renderFeed([], { ...ctx, state: 'running', problem, works: [before, work], ...more })
    const [earlier, row, card] = drawn()
    assert.match(earlier, /<small title="ConnectionError: closed">/) // what no card says any more
    assert.match(row, /<b>Failed<\/b>/)
    assert.doesNotMatch(row, /ConnectionError/)
    assert.match(drawn({ opened: new Map([['work 3', true]]) })[1], /<p class="c-failed">ConnectionError: closed<\/p>/)
    assert.match(drawn({ state: 'paused' })[1], /ConnectionError/) // the card says that it is paused
    assert.match(drawn({ busy: true })[1], /ConnectionError/)
    assert.match(card, /Claude did not answer: closed[\s\S]*try again/)
    setLanguage('zh')
    try { assert.match(drawn()[2], /模型出错[\s\S]*Claude 没有回应：closed[\s\S]*再试一次/); assert.doesNotMatch(drawn()[2], /did not answer|try again/) } finally { setLanguage('en') }
})

test('a message that was just sent is replaced by the one of the host, by either id', () => {
    const sent = (n, more = {}) => ({ event: 'user', optimistic: true, clientId: `p-${n}`, text: 'same words', ...more })
    assert.equal(matchesPending(sent(1), { event: 'user', client_id: 'p-1' }), true)
    assert.equal(matchesPending(sent(1, { messageId: '/m/7' }), { event: 'user', id: '/m/7' }), true)
    assert.equal(matchesPending(sent(1), { event: 'user', text: 'same words' }), false)
    assert.equal(matchesPending(sent(1), { event: 'reply', client_id: 'p-1' }), false)
    const acked = [], waits = []
    const left = reconcilePending([sent(1), sent(2), sent(3, { queuedId: 'q-3' }), sent(4)], [{ event: 'user', client_id: 'p-2' }], [{ id: 'q-3' }, { id: 'p-4' }],
        { onAck: (p) => acked.push(p.clientId), onWaiting: (p) => waits.push(p.clientId) })
    assert.deepEqual(left.map((p) => p.clientId), ['p-1'])
    assert.deepEqual(acked, ['p-2'])
    assert.deepEqual(waits, ['p-3', 'p-4'])
})

test('a picture of this window goes over to the attachment of the host', () => {
    const got = collectPreviewHandoff({ files: [{ id: 'a', previewUrl: 'blob:1' }, { id: 'gone', previewUrl: 'blob:2' }, { id: 'c' }] }, { files: [{ id: 'a' }] })
    assert.deepEqual(got.handoffs.map((h) => [h.id, h.blobUrl]), [['a', 'blob:1']])
    assert.deepEqual(got.orphanBlobs, ['blob:2'])
})
