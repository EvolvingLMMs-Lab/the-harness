import assert from 'node:assert/strict'
import test from 'node:test'

if (!globalThis.navigator) Object.defineProperty(globalThis, "navigator", { value: { language: "en" } })
globalThis.location = { search: '' }
globalThis.document ??= { createElement: () => ({ setAttribute() {}, remove() {} }), documentElement: {} }
const { draw, wire } = await import('./pages/budget.js')
const { pauseSection, wirePause } = await import('./pages/profile.js')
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

// What stands between the name of the pause and its switch.
const stateIn = (html) => /class="ro">([^<]*)</.exec(html)?.[1]

test('the pause shows its own value, and how the partner is now', async () => {
    const { setLanguage } = await import('./i18n.js')
    for (const [language, running, paused, off] of [['zh', '运行中', '已暂停', '未运行'], ['en', 'Running', 'Paused', 'Not running']]) {
        setLanguage(language)
        for (const [life, on, said] of [[{ paused: true, state: 'paused' }, 'true', paused], [{ paused: false, state: 'running' }, 'false', running], [{ paused: false, state: 'not open' }, 'false', off]]) {
            assert.deepEqual([switchIn(pauseSection(life), 'data-life'), stateIn(pauseSection(life))], [on, said])
        }
    }
})
test('the pause is a row of the partner, not of its budget', async () => {
    const asked = []
    globalThis.fetch = async (url) => { asked.push(String(url).split('?')[0]); return Response.json({ paused: false, quota: { limit: 10, left: 62, next: null } }) }
    assert.doesNotMatch(await draw(ctx), /data-life|class="tog/)
    assert.deepEqual(asked, ['/api/agent/usage'])
    const { draw: profile } = await import('./pages/profile.js')
    const drawn = (moved) => profile({ ...ctx, name: 'Ada', advanced: [], value: () => null, app: { identity: { id: 'default' }, identities: [{ id: 'default', name: 'Ada', moved }] } })
    assert.equal(switchIn(await drawn(false), 'data-life'), 'false')
    assert.doesNotMatch(await drawn(true), /data-life/) // one that is retired here does not run here
})
test('the switch writes its state and shows the answer', async () => {
    const writes = []
    globalThis.fetch = async (url, init) => {
        writes.push([url, JSON.parse(init.body)])
        return new Response(JSON.stringify({ paused: false, state: 'running' }))
    }
    let refreshed = 0
    const life = control('data-life', true), state = { textContent: 'Paused' }
    wirePause({ id: 'default', app: { refresh: () => { refreshed++ } } }, { querySelector: (s) => ({ '[data-life] .tog': life, '[data-life] .ro': state })[s] || null })
    await life.onclick()
    assert.deepEqual(writes, [['/api/agent/resume', { identity: 'default' }]])
    assert.equal(life.getAttribute('aria-checked'), 'false')
    assert.equal(state.textContent, 'Running')
    assert.equal(refreshed, 1)
})
test('an unavailable life state offers retry instead of an actionable switch', async () => {
    globalThis.fetch = async () => new Response('{}', { status: 503 })
    for (const html of [await draw(ctx), pauseSection(null)]) { // the limit, and whether it runs
        assert.doesNotMatch(html, /class="tog|data-quota-limit/)
        assert.equal(html.match(/role="alert"/g).length, 1)
        assert.equal(html.match(/data-act="settings"/g).length, 1)
    }
})

test('the quota has one field, a button that fills it up, and what is left', async () => {
    const { setLanguage } = await import('./i18n.js')
    setLanguage('en')
    const quota = { limit: 10, left: 62, next: null }
    globalThis.fetch = async (url) => Response.json(String(url).includes('usage') ? { quota } : { paused: false })
    let html = await draw(ctx)
    assert.match(html, /data-quota-limit value="10"/)
    assert.match(html, /Available now<\/b>[\s\S]*?>62%</)
    assert.doesNotMatch(html, /Provider|Daily|Reserve/)
    Object.assign(quota, { limit: null, left: 100 })
    html = await draw(ctx)
    assert.match(html, /data-quota-limit value="" placeholder="No limit"/)
    assert.doesNotMatch(html, /data-quota-fill|100%/)      // there is nothing to fill up, and nothing is left of no limit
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
        return Response.json({ quota: { limit: body.limit ?? null, left: 100, next: null } })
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
