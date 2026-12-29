// What the pages of Settings show of a value and of an update: one state for every place that has it, and the meaning of 0 where it has one.
import assert from 'node:assert/strict'
import test from 'node:test'

globalThis.location ??= { search: '' }
globalThis.localStorage ??= { getItem: () => null, setItem() {}, removeItem() {} }
globalThis.sessionStorage ??= { getItem: () => null, setItem() {} }
globalThis.document ??= { documentElement: {}, querySelector: () => null, querySelectorAll: () => [], addEventListener() {}, createElement: () => ({ dataset: {}, classList: { add() {} }, setAttribute() {} }), body: { append() {} } }
const { setTimeout: later } = globalThis
globalThis.setTimeout = (...given) => { const timer = later(...given); timer.unref(); return timer } // the next look at the update outlives no test
const { setLanguage } = await import('./i18n.js')
const { settingRow } = await import('./fields.js')
const update = await import('./update.js')
const { post } = await import('./api.js')
setLanguage('en')

const answer = (status, body) => { globalThis.fetch = async () => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } }) }
const app = { section: '', chat: 'main', view: 'chat' }
const asked = async (status, body) => { answer(status, body); await update.check(app); return update.state() }
const shell = (phase, more = {}) => ({ mode: 'download', installer: 'windows', shell: { phase, ...more } })

test('an update has one state: checked, found, up to date, or failed with a way to try again', async () => {
    assert.deepEqual([update.state().phase, update.state().label], ['', 'Check for updates'])
    answer(200, shell('latest'))
    const going = update.check(app)
    assert.deepEqual([update.state().text, update.state().disabled], ['Checking…', true])
    await going
    assert.deepEqual([update.state().text, update.state().disabled], ['Up to date', false])
    const ready = await asked(200, shell('ready', { version: '2.0' }))
    assert.deepEqual([ready.text, ready.act, ready.label], ['2.0 is available', 'update-go', 'Restart to update to 2.0'])
    const failed = await asked(200, shell('error', { error: 'getaddrinfo ENOTFOUND' }))
    assert.deepEqual([failed.text, failed.failed, failed.label, failed.detail], ['Could not check for updates', true, 'Try again', 'getaddrinfo ENOTFOUND'])
    const unasked = await asked(503, { error: 'no route' })
    assert.deepEqual([unasked.text, unasked.label, unasked.detail], ['Could not check for updates', 'Try again', 'no route'])
    assert.equal((await asked(200, { mode: 'none', installer: 'pip', pip: { version: '2.0', newer: true, error: '' }, shell: {} })).text, '2.0 is available')
})

test('a number whose 0 means something is empty with that word, and any other shows its 0', () => {
    const spec = { type: 'int', bounds: [0, 100], title: { en: 'Limit', zh: '上限' }, placeholder: { en: 'No limit', zh: '不限' } }
    const input = (one, value) => settingRow({ name: 'limits.x', spec: one, value }).match(/<input type="number"[^>]*>/)[0]
    assert.match(input(spec, 0), /placeholder="No limit" value=""/)
    assert.match(input(spec, 7), /value="7"/)
    assert.match(input({ ...spec, placeholder: undefined }, 0), /value="0"/)
})

test('what the host refuses is told in the language of the page, with no English sentence after it', async () => {
    answer(400, { error: 'Limit has to be 0 to 9', error_zh: '“上限”要在 0 到 9 之间', fix: 'Use a number' })
    assert.deepEqual([(await post('/api/app/settings', {})).error, (await post('/api/app/settings', {})).fix], ['Limit has to be 0 to 9', 'Use a number'])
    setLanguage('zh')
    try { const said = await post('/api/app/settings', {}); assert.deepEqual([said.error, said.fix], ['“上限”要在 0 到 9 之间', ''])
        answer(400, { error: 'It is off', error_zh: '它没有开', fix: 'Turn it on', fix_zh: '打开它' })
        const both = await post('/api/app/settings', {}); assert.deepEqual([both.error, both.fix], ['它没有开', '打开它']) } finally { setLanguage('en') }
})

test('a terminal that runs another install, or none, is said with what to do', async () => {
    const { wrong } = await import('./pages/about.js')
    setLanguage('en')
    assert.equal(wrong({ path: 'C:\\old\\the-harness.exe', own: 'C:\\new\\bin\\the-harness.exe' }), 'The terminal runs another install. Uninstall that one, or put C:\\new\\bin first in PATH, then open a new terminal')
    assert.equal(wrong({ path: null, own: '/opt/new/the-harness' }), 'the-harness is not in PATH. Add /opt/new to it, then open a new terminal')
    assert.match(wrong({ path: null, own: null }), /python -m harness/)
    setLanguage('zh')
    assert.match(wrong({ path: '/a/the-harness', own: '/b/the-harness' }), /卸载那一份，或者把 \/b 放到 PATH 最前面/)
    setLanguage('system')
})
