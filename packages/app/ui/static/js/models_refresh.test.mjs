import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))

function installDomStubs(fetchImpl) {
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
    globalThis.fetch = fetchImpl
}

test('offered() caches per provider and bypasses cache on refresh or clearOfferedCache', async () => {
    const seen = []
    installDomStubs(async (url) => {
        seen.push(String(url))
        const body = seen.length === 1
            ? { models: [{ id: 'gpt-6.2-astra', name: '6.2 Astra' }], current: 'gpt-6.2-astra', efforts: [] }
            : { models: [{ id: 'gpt-6.3-astra', name: '6.3 Astra' }, { id: 'gpt-6.2-astra', name: '6.2 Astra' }], current: 'gpt-6.3-astra', efforts: [] }
        return { ok: true, status: 200, json: async () => body, text: async () => JSON.stringify(body) }
    })

    const models = await import('./models.js')
    models.clearOfferedCache()

    const first = await models.offered('acp:codex-acp')
    assert.deepEqual(first.models.map((m) => m.id), ['gpt-6.2-astra'])
    assert.equal(seen.length, 1)
    assert.doesNotMatch(seen[0], /refresh=1/)

    // Cached hit
    const cached = await models.offered('acp:codex-acp')
    assert.deepEqual(cached.models.map((m) => m.id), ['gpt-6.2-astra'])
    assert.equal(seen.length, 1)

    // Explicit refresh sends refresh=1 and replaces cached value
    const refreshed = await models.offered('acp:codex-acp', '', { refresh: true })
    assert.deepEqual(refreshed.models.map((m) => m.id), ['gpt-6.3-astra', 'gpt-6.2-astra'])
    assert.equal(seen.length, 2)
    assert.match(seen[1], /refresh=1/)

    // clearOfferedCache clears only the target provider
    models.clearOfferedCache('acp:other')
    await models.offered('acp:codex-acp')
    assert.equal(seen.length, 2)

    models.clearOfferedCache('acp:codex-acp')
    await models.offered('acp:codex-acp')
    assert.equal(seen.length, 3)
})

test('connectors.js wires acp-update action and version upgrade display', () => {
    const src = readFileSync(path.join(__dirname, 'pages', 'connectors.js'), 'utf8')
    assert.match(src, /data-act="acp-update"|act\(tt\('更新', 'Update'\), 'acp-update'/)
    assert.match(src, /action:\s*'update'/)
    assert.match(src, /clearOfferedCache\(n\.dataset\.arg\)/)
    assert.match(src, /update_available/)
})

test('models.js more() dialog exposes Refresh button that re-queries catalog', () => {
    const src = readFileSync(path.join(__dirname, 'models.js'), 'utf8')
    assert.match(src, /data-refresh/)
    assert.match(src, /offered\(provider,\s*'',\s*\{\s*refresh\s*\}\)/)
})
