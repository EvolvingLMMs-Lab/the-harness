// Settings › Channels: what is connected to an agent, with its state and what can be done with it, and who asks to come in.
import assert from 'node:assert/strict'
import test from 'node:test'

globalThis.location ??= { search: '' }
globalThis.localStorage ??= { getItem: () => null, setItem() {}, removeItem() {} }
globalThis.document ??= { documentElement: {}, querySelector: () => null, querySelectorAll: () => [], addEventListener() {}, createElement: () => ({ dataset: {}, classList: { add() {} }, setAttribute() {} }), body: { append() {} } }
const { drawChannelsPage } = await import('./pages/connectors.js')
const { setLanguage } = await import('./i18n.js')
setLanguage('en')

const account = (name, more = {}) => ({ account: name, object: `/App/${name}`, kind: 'far', title: name, name: 'Far', state: 'connected', online: true, values: {}, called: null, speaks: true,
    admission: { people: 'ask first', groups: 'ask first', each: false }, people: [], groups: [], asking: [], ...more })
const page = (answer, more = {}) => drawChannelsPage({ id: 'ada', app: { identities: [{ id: 'ada', ...more }] }, get: async () => answer })
const FAR = { kind: 'far', name: 'Far', about: '', fields: [{ id: 'token', kind: 'secret', label: 'Token' }] }

test('each connection has its state, and what can be done with it in that state', async () => {
    const html = await page({ kinds: [FAR], mcp: [], problems: {}, channels: [account('a'), account('b', { online: false }), account('c', { state: 'not connected', reason: 'the <token> was revoked' }), account('d', { state: 'disconnected' }), account('e', { speaks: false })] })
    const rows = html.split('class="li"').slice(1)
    const acts = rows.map((row) => [...row.matchAll(/data-act="([^"]+)"/g)].map((m) => m[1]).filter((act) => act !== 'channel-add'))
    assert.deepEqual(acts, [['channel-who', 'channel-more'], ['channel-who', 'channel-more'], ['channel-connect', 'channel-who', 'channel-more'], ['channel-connect', 'channel-who', 'channel-more'], ['channel-more']])
    assert.deepEqual(rows.map((row) => row.match(/class="ev [^"]*">([^<]*)</)[1]), ['connected', 'offline', 'not connected', 'disconnected', 'connected'])
    assert.ok(rows[2].includes('the &lt;token&gt; was revoked'))
    assert.ok(html.includes('data-act="channel-add"'))
})

test('who asks to come in is shown with what they said, and is let in or refused', async () => {
    const asking = [{ request: 'request-1', name: 'Lin', group: null, said: 2, words: [{ name: 'Lin', text: '<hi>' }, { name: 'Lin', text: 'there' }], time: 1 }]
    const html = await page({ kinds: [FAR], channels: [account('a', { asking })] })
    assert.ok(html.includes('&lt;hi&gt;') && html.includes('2 messages') && html.includes('waiting'))
    assert.deepEqual([...html.matchAll(/data-act="(channel-(?:admit|refuse))" data-arg="a" data-request="request-1"/g)].map((m) => m[1]), ['channel-admit', 'channel-refuse'])
    assert.ok(!(await page({ kinds: [FAR], channels: [account('a', { asking })] }, { moved: true })).includes('data-act="channel-'))
})

test('a server of tools can be added where no channel is installed', async () => {
    assert.ok((await page({ kinds: [], mcp: [{ what: 'mcp-notes', title: 'Notes', inputs: [] }], channels: [] })).includes('data-act="channel-add"'))
    assert.ok(!(await page({ kinds: [], mcp: [], channels: [] })).includes('data-act="channel-add"'))
})
