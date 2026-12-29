// Settings › Channels: what is connected to an agent, with its state and what can be done with it, and who asks to come in.
import assert from 'node:assert/strict'
import test from 'node:test'

globalThis.location ??= { search: '' }
globalThis.localStorage ??= { getItem: () => null, setItem() {}, removeItem() {} }
globalThis.document ??= { documentElement: {}, querySelector: () => null, querySelectorAll: () => [], addEventListener() {}, createElement: () => ({ dataset: {}, classList: { add() {} }, setAttribute() {} }), body: { append() {} } }
const { reasonOf, accountRows, drawChannelsPage, mcpButton, saidHtml } = await import('./pages/connectors.js')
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

test('the channels page has only channels, and a server of tools is among the tools', async () => {
    const answer = { kinds: [FAR], mcp: [{ kind: 'mcp-notes', name: 'Notes', fields: [] }], channels: [account('far'), account('notes', { kind: 'mcp-notes', name: 'Notes' }), account('gone', { kind: 'mcp-gone', name: null })] }
    const names = (html) => html.split('class="li"').slice(1).map((row) => row.match(/<b>([^<]*)</)[1])
    assert.deepEqual(names(await page(answer)), ['far'])
    const ctx = { id: 'ada', app: { identities: [] } }
    assert.deepEqual(names(accountRows(ctx, answer, { mcp: true })), ['notes', 'gone'])
    assert.doesNotMatch(accountRows(ctx, answer, { mcp: true }), /channel-who/) // nobody comes in by a server of tools
    assert.match(accountRows(ctx, answer), /channel-who/)
    assert.match(mcpButton(), /data-act="channel-add-mcp"/)
    assert.ok(!(await page({ kinds: [], mcp: answer.mcp, channels: [] })).includes('data-act="channel-add'))
    assert.match(mcpButton(), /data-act="channel-add-mcp"/)
    accountRows(ctx, { ...answer, mcp: [] }, { mcp: true })
    assert.match(mcpButton(), /data-act="settings-jump" data-arg="mcp"/) // none on this computer: they are added there first
})

test('what somebody said before they came in is text, folded when it is long', () => {
    const one = (text) => ({ words: [{ name: 'Lin', text }], group: null })
    assert.doesNotMatch(saidHtml(one('hi')), /<details|<code/)
    assert.match(saidHtml(one('long '.repeat(100))), /<details class="fold/)
    assert.match(saidHtml(one('**Due** `now`')), /<p>Due now<\/p>/)
    assert.equal(saidHtml({ words: [] }), '')
})

test('what an account lacks is told by the names of its fields, and another reason as it is', () => {
    const kind = { fields: [{ label: { en: 'Bot token', zh: '机器人令牌' } }] }
    assert.equal(reasonOf({ state: 'not connected', reason: 'a participant has to give: Bot token, other' }, kind), 'Not given yet: Bot token, other')
    setLanguage('zh')
    try { assert.equal(reasonOf({ state: 'not connected', reason: 'a participant has to give: Bot token' }, kind), '还没填：机器人令牌') } finally { setLanguage('en') }
    assert.equal(reasonOf({ state: 'connected', reason: 'old' }, kind), '')
    assert.equal(reasonOf({ state: 'connected', problem: '401 Unauthorized' }, kind), '401 Unauthorized')
})

test('a Chinese page has what only the host says in English behind its own sentence', async () => {
    const { problem, reasonIn } = await import('./ui.js'), said = { error: 'boom.py line 3', fix: 'Restart the host.' }
    assert.doesNotMatch(problem(said, { title: 'Failed' }), /<details/)
    setLanguage('zh')
    try {
        assert.match(problem(said, { title: '读不到' }), /<span>读不到<\/span><\/b><details class="told"><summary>详情<\/summary><span class="why">boom\.py line 3/)
        assert.doesNotMatch(problem({ error: '额度要在 1–9 之间' }), /<details/)
        assert.deepEqual([reasonIn(said, '读不到'), reasonIn({ error: '已经满了' }, '读不到'), reasonIn(null, '读不到')], ['读不到', '已经满了', '读不到'])
    } finally { setLanguage('en') }
})

test('on a Chinese page the words of a platform are behind the state of its account, and what is said in Chinese is in the row', async () => {
    const failed = account('c', { state: 'not connected', reason: 'ConnectionError: <closed> by the provider' })
    setLanguage('zh')
    try {
        const html = await page({ kinds: [FAR], channels: [failed] }), [, folded] = html.match(/<details class="told"><summary>详情<\/summary>([\s\S]*?)<\/details>/)
        assert.match(html, /没有接上/)
        assert.match(folded, /ConnectionError: &lt;closed&gt;/)
        assert.equal(html.match(/ConnectionError/g).length, 1) // only there
        assert.doesNotMatch(await page({ kinds: [FAR], channels: [account('c', { state: 'not connected', reason: '登录过期了' })] }), /<details/)
    } finally { setLanguage('en') }
    assert.doesNotMatch(await page({ kinds: [FAR], channels: [failed] }), /<details/)
})
