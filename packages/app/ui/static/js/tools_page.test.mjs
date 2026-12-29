// Customize › Tools & Permissions: the heading of what another page has too has the name of that page, and leads there.
import assert from 'node:assert/strict'
import test from 'node:test'

globalThis.location ??= { search: '' }
globalThis.document ??= { documentElement: {}, body: {}, querySelector: () => null, querySelectorAll: () => [], addEventListener() {} }
globalThis.localStorage ??= { getItem: () => null, setItem() {}, removeItem() {} }
globalThis.fetch = async (url) => Response.json(String(url).includes('workspaces') ? { workspaces: [] } : { accounts: [], servers: [] })
const { setLanguage, sectionName } = await import('./i18n.js')
const { draw } = await import('./pages/tools.js')

test('the MCP servers and the channels are headed by the pages they are of', async () => {
    const ctx = { id: 'j', get: async () => ({ channels: [], accounts: [] }), spec: () => ({}), value: () => null, setting: () => '', app: { identities: [{ id: 'j', name: 'J' }] } }
    for (const [language, names] of [['zh', ['MCP 服务', '渠道']], ['en', ['MCP', 'Channels']]]) {
        setLanguage(language)
        const html = await draw(ctx)
        const heads = [...html.matchAll(/<div class="lg"><button type="button" data-act="settings-jump" data-arg="(\w+)">([^<]+)</g)].map(([, page, name]) => [page, name])
        assert.deepEqual(heads, [['mcp', names[0]], ['channels', names[1]]])
        assert.deepEqual(heads.map(([page]) => sectionName(page)), names)
        assert.doesNotMatch(html, /打开页面|Open page/)
    }
})
