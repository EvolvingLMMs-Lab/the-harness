import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))

function installDomStubs() {
    globalThis.window = {
        location: { origin: 'http://127.0.0.1:8765', pathname: '/', search: '' },
        navigator: { language: 'en-US' },
        matchMedia: () => ({ matches: false, addEventListener() {} }),
        localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
        addEventListener() {},
        removeEventListener() {},
    }
    globalThis.location = globalThis.window.location
    globalThis.localStorage = globalThis.window.localStorage
    globalThis.document = {
        documentElement: { lang: 'en', dataset: {}, style: { setProperty() {} } },
        querySelector: () => null,
        querySelectorAll: () => [],
        createElement: () => ({
            className: '',
            innerHTML: '',
            textContent: '',
            dataset: {},
            style: {},
            setAttribute() {},
            getAttribute: () => null,
            querySelector: () => null,
            querySelectorAll: () => [],
            appendChild() {},
            remove() {},
        }),
        body: { appendChild() {} },
        addEventListener() {},
    }
}

installDomStubs()
const models = await import('./models.js')

test('splitCustomEfforts separates standard presets and custom provider IDs', () => {
    const out = models.splitCustomEfforts(['low', 'deep_think', 'high', 'low', 'fast-v2'])
    assert.deepEqual(out.presets, ['low', 'high'])
    assert.deepEqual(out.custom, ['deep_think', 'fast-v2'])
})

test('parseEffortsInput merges presets and custom tokens across separators and deduplicates', () => {
    const res = models.parseEffortsInput(['low', 'high'], 'fast, deep_think，low、ultra-2; extra_1；high')
    assert.equal(res.ok, true)
    assert.deepEqual(res.invalid, [])
    assert.deepEqual(res.efforts, ['low', 'high', 'fast', 'deep_think', 'ultra-2', 'extra_1'])
})

test('parseEffortsInput allows clearing all efforts to empty list', () => {
    const res = models.parseEffortsInput([], '   , ， ')
    assert.equal(res.ok, true)
    assert.deepEqual(res.efforts, [])
})

test('parseEffortsInput rejects invalid characters, overly long IDs, and reserved default', () => {
    const badChars = models.parseEffortsInput(['low'], 'good_1, bad/id, nope!')
    assert.equal(badChars.ok, false)
    assert.deepEqual(badChars.invalid, ['bad/id', 'nope!'])

    const tooLong = models.parseEffortsInput([], 'a'.repeat(65))
    assert.equal(tooLong.ok, false)
    assert.equal(tooLong.invalid.length, 1)

    const reserved = models.parseEffortsInput(['high'], 'default')
    assert.equal(reserved.ok, false)
    assert.deepEqual(reserved.invalid, ['default'])
})

test('buildEffortSavePayload preserves entry fields, prunes stale effort_default, and omits efforts_manual', () => {
    const entry = {
        id: 'abc123',
        provider: 'custom',
        model: 'my-gateway-model',
        base_url: 'https://gw.example/v1',
        name: 'My Gateway',
        enabled: true,
        images: false,
        context_window: 131072,
        efforts: ['low', 'high'],
        effort_default: 'high',
    }
    const pruned = models.buildEffortSavePayload(entry, ['low', 'deep_think'])
    assert.equal(pruned.action, 'save')
    assert.deepEqual(pruned.efforts, ['low', 'deep_think'])
    assert.equal(pruned.base_url, 'https://gw.example/v1')
    assert.equal(pruned.images, false)
    assert.equal(pruned.context_window, 131072)
    assert.equal('effort_default' in pruned, false)
    assert.equal('efforts_manual' in pruned, false)

    const kept = models.buildEffortSavePayload(entry, ['low', 'high', 'deep_think'])
    assert.equal(kept.effort_default, 'high')
    assert.equal('efforts_manual' in kept, false)
})

test('pages/model.js gates model-efforts editor to custom provider and posts action save', () => {
    const src = readFileSync(path.join(__dirname, 'pages', 'model.js'), 'utf8')
    assert.match(src, /m\.provider === 'custom'\s*\?\s*act\(tt\('思考强度', 'Efforts'\), 'model-efforts', m\.id\)/)
    assert.match(src, /on\('model-more', \(n\) => models\.more\(n\.dataset\.arg, n\.dataset\.source, \{ baseUrl: n\.dataset\.baseUrl \|\| '', then: \(\) => c\.reload\(\) \}\)\)/)
    assert.match(src, /data-base-url="\$\{esc\(g\.baseUrl \|\| ''\)\}"/)
    assert.match(src, /on\('model-efforts'/)
    assert.match(src, /models\.buildEffortSavePayload\(/)
    assert.doesNotMatch(src, /efforts_manual/)
})

test('bySource preserves baseUrl and offered/use forward base_url with isolated cache keys', async () => {
    const groups = models.bySource([
        { id: 'c1', provider: 'custom', model: 'group/gpt', base_url: 'http://127.0.0.1:3425/v1', name: 'group/gpt', enabled: true },
        { id: 'a1', provider: 'acp:codex-acp', model: 'gpt-6.3-astra', base_url: null, name: '6.3 Astra', enabled: true },
    ])
    const customGroup = groups.find((g) => g.provider === 'custom')
    assert.ok(customGroup)
    assert.equal(customGroup.baseUrl, 'http://127.0.0.1:3425/v1')

    const calls = []
    const prevFetch = globalThis.fetch
    globalThis.fetch = async (url, init = {}) => {
        calls.push({ url: String(url), method: init.method || 'GET', body: init.body ? JSON.parse(init.body) : null })
        const body = String(url).includes('/api/app/models/catalog')
            ? { models: [{ id: String(url).includes('3425') ? 'group/gpt' : 'other/model' }], current: null, efforts: [] }
            : { entry: { id: 'c2', provider: 'custom', model: 'group/gpt-2', base_url: 'http://127.0.0.1:3425/v1' }, models: [] }
        return {
            ok: true,
            status: 200,
            headers: { get: () => 'application/json' },
            json: async () => body,
            text: async () => JSON.stringify(body),
        }
    }
    try {
        models.clearOfferedCache()
        const catA = await models.offered('custom', '', { baseUrl: 'http://127.0.0.1:3425/v1/' })
        const catACached = await models.offered('custom', '', { baseUrl: 'http://127.0.0.1:3425/v1' })
        const catB = await models.offered('custom', '', { baseUrl: 'http://127.0.0.1:4567/v1' })
        assert.deepEqual(catA.models.map((m) => m.id), ['group/gpt'])
        assert.equal(catACached, catA)
        assert.deepEqual(catB.models.map((m) => m.id), ['other/model'])
        assert.equal(calls.length, 2)
        assert.match(calls[0].url, /base_url=http%3A%2F%2F127\.0\.0\.1%3A3425%2Fv1/)
        assert.match(calls[1].url, /base_url=http%3A%2F%2F127\.0\.0\.1%3A4567%2Fv1/)

        await models.use('custom', 'group/gpt-2', { baseUrl: 'http://127.0.0.1:3425/v1' })
        assert.equal(calls[2].method, 'POST')
        assert.equal(calls[2].body.action, 'use')
        assert.equal(calls[2].body.base_url, 'http://127.0.0.1:3425/v1')
    } finally {
        models.clearOfferedCache()
        globalThis.fetch = prevFetch
    }
})
