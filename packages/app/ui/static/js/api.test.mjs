import assert from 'node:assert/strict'
import test from 'node:test'

// A browser's six connections to one host: what is asked beyond them is not sent before one is free.
const CONNECTIONS = 6
const sent = [], queue = []
let open = 0
const settle = () => new Promise((resolve) => setImmediate(resolve))
const send = () => { while (open < CONNECTIONS && queue.length) { open++; sent.push(queue.shift()) } }
globalThis.fetch = (url, { signal } = {}) => new Promise((resolve, reject) => {
    if (signal?.aborted) return reject(Object.assign(new Error('aborted'), { name: 'AbortError' }))
    queue.push({ url, answer() { open--; resolve(Response.json({ url })); send() } })
    send()
})
globalThis.location ??= { search: '' }
const { agent, get } = await import('./api.js')
const onTheWay = (part) => sent.some((r) => r.url.includes(part))
const answer = async (part) => { sent.splice(sent.findIndex((r) => r.url.includes(part)), 1)[0].answer(); await settle() }

test('a page that waits for no agent is read at once while every partner is asked, and what is open comes before the rest', async () => {
    agent.pulse('p0')
    const reads = [get('/api/agent/life', { identity: 'p0' }), agent.workspaces('p0'), agent.consent('p0')]
    for (let n = 0; n < 12; n++) reads.push(agent.chats('p' + n), agent.chat('p' + n, 'main', 0, { limit: 100 }))
    await settle()
    const moments = agent.moments('p0')
    await settle()
    assert.ok(onTheWay('/moments'), 'the read of Moments left the browser; on their way: ' + sent.map((r) => r.url).join(' '))
    await answer('/moments')
    assert.ok(await moments)

    const opened = agent.chat('p5', 'other', 0, {}, { low: false }), did = agent.steps('p5', 'other')
    await answer('/life')
    assert.ok(onTheWay('/chat?identity=p5&chat=other'), 'the conversation that is open is the next')
    assert.ok(!onTheWay('/steps'), 'what was done there waits for its turn')
    await answer('/workspaces')
    assert.ok(onTheWay('/steps'), 'and comes before the conversations that are not open')
    const gone = agent.chat('p6', 'left', 0, {}, { signal: AbortSignal.abort() })
    while (sent.some((r) => !r.url.includes('/pulse'))) await answer(sent.find((r) => !r.url.includes('/pulse')).url)
    assert.equal(await gone, null, 'one that was given up keeps nobody waiting')
    assert.ok((await Promise.all([opened, did, ...reads])).every(Boolean), 'everything was read')
})
