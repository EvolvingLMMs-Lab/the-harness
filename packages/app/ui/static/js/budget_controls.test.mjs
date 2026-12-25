import assert from 'node:assert/strict'
import test from 'node:test'

if (!globalThis.navigator) Object.defineProperty(globalThis, "navigator", { value: { language: "en" } })
globalThis.location = { search: '' }
globalThis.document ??= { createElement: () => ({ setAttribute() {}, remove() {} }), documentElement: {} }
const { draw, wire } = await import('./pages/budget.js')
const ctx = { id: 'default', get: async () => null, setting: () => '', group: () => '' }

// A switch as wire() finds it in its row: enough of an element for lock() and flash().
function control(row, checked) {
    const attrs = new Map([['aria-checked', String(checked)]]), classes = new Set()
    const node = {
        getAttribute: (k) => attrs.get(k) ?? null, setAttribute: (k, v) => attrs.set(k, String(v)), removeAttribute: (k) => attrs.delete(k),
        classList: { toggle: (c, on) => (on ? classes.add(c) : classes.delete(c)), contains: (c) => classes.has(c) },
        closest: (selector) => (selector === `[${row}]` ? node : null),
        parentElement: { querySelector: () => null, append() {} },
    }
    return node
}

// The state of the first switch after a row's marker.
const switchIn = (html, row) => new RegExp(`${row}[^>]*>[\\s\\S]*?aria-checked="(\\w+)"`).exec(html)?.[1]

test('autonomous mode and identity pause show their own values', async () => {
    for (const [paused, pausedOwn] of [[true, false], [false, true], [false, false], [true, true]]) {
        globalThis.fetch = async () => new Response(JSON.stringify({ paused, paused_own: pausedOwn }))
        const html = await draw(ctx)
        assert.equal(switchIn(html, 'data-own-mode'), String(pausedOwn))
        assert.equal(switchIn(html, 'data-life'), String(paused))
    }
})
test('the pause switch has its own label in both languages', async () => {
    const { setLanguage } = await import('./i18n.js')
    globalThis.fetch = async () => Response.json({ paused: false, paused_own: false })
    try {
        for (const [lang, label] of [['en', 'Pause autonomous work'], ['zh', '暂停自主运行']]) {
            setLanguage(lang)
            assert.ok((await draw(ctx)).includes(`aria-label="${label}"`))
        }
    } finally {
        setLanguage('system')
    }
})
test('each switch writes its own state and shows the answer', async () => {
    const writes = []
    globalThis.fetch = async (url, init) => {
        writes.push([url, JSON.parse(init.body)])
        return new Response(JSON.stringify({ paused: false, paused_own: true }))
    }
    let refreshed = 0
    const own = control('data-own-mode', false), life = control('data-life', true)
    wire({ id: 'default', app: { refresh: () => { refreshed++ } } }, { querySelector: () => null, querySelectorAll: () => [own, life] })
    await own.onclick()
    assert.deepEqual(writes, [['/api/agent/own', { identity: 'default', on: false }]])
    assert.equal(own.getAttribute('aria-checked'), 'true')
    await life.onclick()
    assert.deepEqual(writes[1], ['/api/agent/resume', { identity: 'default' }])
    assert.equal(life.getAttribute('aria-checked'), 'false')
    assert.equal(refreshed, 2)
})
test('an unavailable life state offers retry instead of an actionable switch', async () => {
    globalThis.fetch = async () => new Response('{}', { status: 503 })
    const html = await draw(ctx)
    assert.doesNotMatch(html, /class="tog|data-quota-limit/)
    assert.match(html, /data-act="settings" data-arg="budget"/)
})

test('the quota has one field, a button that fills it up, and what is left', async () => {
    const { setLanguage } = await import('./i18n.js')
    setLanguage('en')
    const quota = { limit: 10, left: 62, next: null, refused: false, refused_until: null }
    globalThis.fetch = async (url) => Response.json(String(url).includes('usage') ? { quota } : { paused: false, paused_own: false })
    let html = await draw(ctx)
    assert.match(html, /data-quota-limit value="10"/)
    assert.match(html, /Left<\/b>[\s\S]*?>62%</)
    assert.doesNotMatch(html, /Provider|Daily|Reserve/)
    Object.assign(quota, { limit: null, left: 0, refused: true })
    html = await draw(ctx)
    assert.match(html, /data-quota-limit value="" placeholder="No limit"/)
    assert.match(html, /Provider<\/b>[\s\S]*?>Limit reached</)
    setLanguage('system')
})
test('a limit that is none is not sent, and a change shows what is left after it', async () => {
    const sent = [], attrs = {}, holder = { querySelector: () => null, append(n) { holder.said = n } }
    const node = (extra) => ({ ...attrs, getAttribute: () => null, setAttribute() {}, removeAttribute() {}, ...extra })
    const fill = node({ addEventListener: (_e, run) => { fill.click = run } })
    const left = { querySelector: (s) => (s === '.ctl' ? holder : fill) }, input = node({ value: '10', parentElement: holder })
    const pane = { querySelectorAll: () => [], querySelector: (s) => ({ '[data-quota-limit]': input, '[data-quota-left]': left })[s] }
    globalThis.fetch = async (_url, init) => {
        const body = JSON.parse(init.body); sent.push(body)
        return Response.json({ quota: { limit: body.limit ?? null, left: 100, next: null, refused: false, refused_until: null } })
    }
    wire({ id: 'default', app: { refresh() {} } }, pane)
    input.value = '0'
    await input.onchange()
    assert.deepEqual(sent, [])
    input.value = '20'
    await input.onchange()
    assert.equal(input.value, '20')
    assert.match(left.innerHTML, /100%/)
    input.value = ''
    await input.onchange()
    fill.click({ preventDefault() {}, target: { parentElement: holder } })
    assert.deepEqual(sent, [{ identity: 'default', limit: 20 }, { identity: 'default', limit: null }, { identity: 'default', fill: true }])
})
