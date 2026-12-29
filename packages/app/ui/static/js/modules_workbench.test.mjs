import test from 'node:test'
import assert from 'node:assert/strict'
globalThis.document ??= { documentElement: {} }
const { setLanguage } = await import('./i18n.js')
const { filterPackages, installSource, packageRows, planChanges, summaryOf, tagText } = await import('./modules_workbench_logic.js')

test('registry never shadows a local package and checkout problems are not installable entries', () => {
    const rows = packageRows([{ name: 'alpha', version: '1', enabled: true }],
        [{ name: 'alpha', version: '2' }, { name: 'beta' }], new Map(), { alpha: 'failed', other: 'unavailable' })
    assert.equal(rows.length, 2)
    assert.equal(rows[0].version, '1')
    assert.equal(rows[0].running, false)
    assert.equal(rows[0].problem, 'failed')
    assert.deepEqual(filterPackages(rows, { local: false }).map(r => r.name), ['beta'])
    assert.equal(rows[1].mutable, false)
})

test('metadata, local tags and capability names are searchable with dynamic categories', () => {
    const rows = packageRows([{ name: 'alpha', provides: { user_defined: ['My Nice Tool'] }, tags: ['标签'] }],
        [], new Map([['alpha', ['优先', '标签']]]))
    assert.deepEqual(rows[0].tags, ['标签', 'user_defined', '优先'])
    assert.deepEqual(filterPackages(rows, { query: 'MNT 定', tag: '优先' }), [])
    assert.deepEqual(filterPackages(rows, { query: 'MNT user_def', tag: '优先' }), rows)
    assert.deepEqual(filterPackages(rows, { tag: 'user_defined' }), rows)
    assert.deepEqual(filterPackages([], { query: '' }), [])
})

test('presets cannot enable or disable core, project or absent packages', () => {
    const rows = packageRows([{ name: 'core', core: true }, { name: 'project', scope: 'project' },
        { name: 'local', link: true, enabled: false }, { name: 'ordinary', enabled: true }], [{ name: 'missing' }])
    const desired = new Map([['core', false], ['project', false], ['local', true], ['missing', true], ['ordinary', true]])
    assert.deepEqual(planChanges(rows, desired), [{ name: 'local', on: true }])
    assert.deepEqual(filterPackages(rows, { changed: true }).map(p => p.name), ['local'])
    assert.equal(rows[2].updateable, false)
    assert.equal(rows[3].updateable, true)
})

test('source trust is explicit, per source, and only follows the host preview', async () => {
    const calls = []
    const publish = (url, payload) => {
        calls.push(payload)
        assert.equal(url, '/api/app/packages/install')
        return payload.trust ? { ok: true } : { ok: true, data: { needs_trust: true, found: ['x'] } }
    }
    assert.equal(await installSource('x', publish, async () => false), null)
    assert.deepEqual(calls, [{ source: 'x' }])
    await installSource('y', publish, async found => { assert.deepEqual(found, ['x']); return true })
    assert.deepEqual(calls.slice(1), [{ source: 'y' }, { source: 'y', trust: true }])
    const failure = { ok: false, error: 'offline' }
    assert.equal(await installSource('z', () => failure, assert.fail), failure)
})

test('on a Chinese page a module has the Chinese of its manifest or its name only, and what it brings has a name', () => {
    const english = { summary: 'Search and browse the web' }, chinese = { summary: '在后台浏览器里搜索 web' }
    try {
        setLanguage('zh')
        assert.deepEqual([summaryOf(english), summaryOf(chinese), summaryOf({ shown: english }), summaryOf({})], ['', chinese.summary, '', ''])
        assert.deepEqual([tagText('agent_skills'), tagText('spaces'), tagText('优先')], ['Agent 技能', '渠道', '优先'])
        const rows = packageRows([{ name: 'alpha', provides: { spaces: ['telegram'] } }])
        assert.deepEqual(filterPackages(rows, { query: '渠道' }), rows)
        setLanguage('en')
        assert.deepEqual([summaryOf(english), tagText('spaces')], [english.summary, 'Channels'])
    } finally { setLanguage('system') }
})
