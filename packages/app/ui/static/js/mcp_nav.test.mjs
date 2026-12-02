// Where the MCP servers are reached, and that reaching them leaves no one stranded:
// Settings › Integrations shows the same MCP block as Customizations and browses the
// directory in place, and every page that opens Customizations names one of its tabs.
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const store = new Map()
class El {
    constructor() { this.dataset = {}; this.classList = { toggle() {}, add() {}, remove() {}, contains: () => false } }
    querySelector() { return null }
    querySelectorAll() { return [] }
    addEventListener() {}
}
globalThis.window = globalThis
globalThis.location = { search: '', href: 'http://localhost/' }
globalThis.history = { replaceState() {} }
globalThis.localStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => { store.set(k, String(v)) },
    removeItem: (k) => { store.delete(k) },
}
globalThis.document = { body: new El(), createElement: () => new El(), querySelector: () => null, querySelectorAll: () => [], addEventListener() {} }

const ANSWERS = {
    '/api/app/mcp': { servers: [] },
    '/api/app/acp': { agents: [] },
    '/api/app/mcp_directory': {
        categories: [{ id: 'work', en: 'Work', zh: '工作' }], registry: [], problem: '',
        chosen: [{ name: 'linear', title: 'Linear', by: 'Linear', category: 'work', about: 'Issues', about_zh: 'Issue', url: 'https://mcp.linear.app/mcp', auth: 'oauth', featured: true, inputs: [], installed: null, source: 'chosen' }],
    },
}
const WEATHER = { name: 'weather', title: 'Weather Now', by: 'someone', about: 'Forecasts', url: 'https://weather.example/mcp', inputs: [], installed: null, source: 'registry' }
globalThis.fetch = async (url) => {
    const [where, query] = String(url).split('?')
    const payload = where === '/api/app/mcp_directory' && query ? { ...ANSWERS[where], chosen: [], registry: [WEATHER] } : ANSWERS[where] || {}
    return { ok: true, status: 200, statusText: 'OK', json: async () => payload, text: async () => JSON.stringify(payload) }
}

const connectors = await import('./pages/connectors.js')
const customizations = await import('./customizations.js')
const ui = await import('./ui.js')
const { prefs } = await import('./prefs.js')

test('Settings › Integrations shows the MCP block of Customizations and browses the directory in place', async () => {
    const jumps = []
    let reloads = 0
    const ctx = { id: 'gemini', get: async (p) => ANSWERS[p] || null, reload: async () => { reloads += 1 }, app: { openCustomizations: (tab) => { jumps.push(tab) } } }
    let html = await connectors.draw(ctx, { only: 'global' })
    assert.match(html, /data-mcp-q/, 'the search of the MCP block')
    assert.match(html, /data-mcp-view="browse"/, 'the Installed / Directory switch')
    assert.match(html, /data-act="mcp-browse"/, 'an empty list offers the directory')
    // "Browse the directory", clicked as the app dispatches it
    connectors.actions()
    let click = null
    ui.wireActions({ addEventListener: (type, run) => { click = run }, contains: () => true })
    const node = { dataset: { act: 'mcp-browse' }, disabled: false, getAttribute: () => null, setAttribute() {}, removeAttribute() {} }
    click({ target: { closest: () => node }, preventDefault() {} })
    await new Promise((resolve) => setImmediate(resolve))
    assert.deepEqual(jumps, [], 'Settings is not left for Customizations: its Back still works')
    assert.equal(reloads, 1)
    html = await connectors.draw(ctx, { only: 'global' })
    assert.match(html, /class="mcp-grid"/, 'the directory, where the list was')
    assert.match(html, /Linear/)
    assert.match(html, /data-act="acp-add"/, 'the rest of the page stays')
})

test('a search shows the registry in the MCP block it was typed in, not in one behind it', async () => {
    const ctx = { id: 'gemini', get: async (p) => ANSWERS[p] || null, reload: async () => {}, app: {} }
    await connectors.draw(ctx, { only: 'global' })
    // Customizations' block behind, Settings' in front: both on the page, as when Settings is opened over it
    const block = () => {
        const q = { value: '', focus() {}, setSelectionRange() {} }, list = { innerHTML: '' }
        const browse = { dataset: { mcpView: 'browse' }, onclick: null }
        const pane = { querySelector: (sel) => ({ '[data-mcp-q]': q, '[data-mcp-list]': list })[sel] || null,
            querySelectorAll: (sel) => (sel === '[data-mcp-view]' ? [browse] : []) }
        return { q, list, browse, pane }
    }
    const behind = block(), front = block()
    connectors.wire(ctx, behind.pane)
    connectors.wire(ctx, front.pane)
    front.browse.onclick()
    front.q.value = 'weather'
    front.q.oninput()
    await new Promise((resolve) => setTimeout(resolve, 500))
    assert.match(front.list.innerHTML, /Weather Now/, 'the results are where the search was typed')
    assert.doesNotMatch(behind.list.innerHTML, /Weather Now/)
})

test('every page that opens Customizations names one of its tabs', async () => {
    const js = path.dirname(fileURLToPath(import.meta.url))
    const sources = fs.readdirSync(js, { recursive: true }).filter((f) => f.endsWith('.js')).map((f) => fs.readFileSync(path.join(js, f), 'utf8'))
    const asked = [...new Set(sources.flatMap((s) => [...s.matchAll(/openCustomizations\(\s*'([^']+)'/g)].map((m) => m[1])))]
    assert.ok(asked.includes('connectors'), '/mcp opens MCP & Connectors')
    const app = { identity: { id: 'gemini' }, identities: [], chat: 'main', view: 'chat', isDraft: () => false, chatScope: () => ({ chat: 'main' }) }
    for (const tab of asked) {
        await customizations.open(app, tab === 'skills' ? 'rules' : 'skills')
        await customizations.open(app, tab)
        assert.equal(prefs.get('customizations.tab'), tab, `openCustomizations('${tab}') opens that tab`)
    }
})

test('Customizations › MCP & Connectors and Settings › Integrations share identical MCP/ACP markup, ordering, and CSS surface', async () => {
    const ANSWERS_ALL = {
        ...ANSWERS,
        '/api/agent/channels': { channels: [], kinds: [], problems: {}, from: { zh: '说明', en: 'explanation' } },
        '/api/agent/skill_sources': { sources: [] },
    }
    const ctx = {
        id: 'gemini',
        section: 'connectors',
        get: async (p) => ANSWERS_ALL[p] || null,
        reload: async () => {},
        app: { openCustomizations: () => {} },
    }
    // Ensure we test both browse (currently active from prior test) and installed views
    const settingsBrowse = await connectors.draw(ctx, { only: 'global' })
    const customBrowse = await connectors.drawPage(ctx)
    assert.ok(customBrowse.startsWith(settingsBrowse), 'Customizations starts with the exact same global MCP + ACP markup as Settings in browse mode')
    assert.ok(settingsBrowse.indexOf('class="lg"') < settingsBrowse.indexOf('class="mcp-bar"'), 'MCP section heading precedes the search bar in Settings')
    assert.ok(customBrowse.indexOf('class="lg"') < customBrowse.indexOf('class="mcp-bar"'), 'MCP section heading precedes the search bar in Customizations')

    // Switch back to installed view via the view toggle
    const q = { value: '', focus() {}, setSelectionRange() {} }
    const list = { innerHTML: '' }
    const installedBtn = { dataset: { mcpView: 'installed' }, onclick: null }
    const pane = {
        querySelector: (sel) => ({ '[data-mcp-q]': q, '[data-mcp-list]': list })[sel] || null,
        querySelectorAll: (sel) => (sel === '[data-mcp-view]' ? [installedBtn] : []),
    }
    connectors.wire(ctx, pane)
    installedBtn.onclick()

    const settingsInstalled = await connectors.draw(ctx, { only: 'global' })
    const customInstalled = await connectors.drawPage(ctx)
    assert.ok(customInstalled.startsWith(settingsInstalled), 'Customizations starts with the exact same global MCP + ACP markup as Settings in installed mode')
    assert.ok(customInstalled.indexOf('MCP') < customInstalled.indexOf('ACP') && customInstalled.indexOf('ACP') < customInstalled.indexOf('data-act="source-add"'),
        'Global sections (MCP, ACP) precede identity sections (Channels, Skill sources)')
    assert.doesNotMatch(customInstalled, /explanation|说明/, 'Channels empty state carries no explanatory prose')
    assert.match(customInstalled, /data-act="connectors-packages"/, 'Customizations channel empty state links to the sibling Packages tab')

    // CSS SSOT parity: .cu-page shares .pg-settings .pane geometry, .lg, .st-empty, and .btns without a narrower max-width override
    const cssPath = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', 'app.css')
    const css = fs.readFileSync(cssPath, 'utf8')
    assert.match(css, /\.pg-settings \.pane,\s*\.cu-page\s*\{/, '.cu-page shares .pg-settings .pane container geometry')
    assert.match(css, /\.pg-settings \.pane > \*,\s*\.cu-page > \*\s*\{\s*max-width:\s*980px;/, '.cu-page children share 980px max-width')
    assert.match(css, /\.pg-settings \.lg,\s*\.cu-page \.lg\s*\{/, '.cu-page shares .lg section heading style')
    assert.match(css, /\.pg-settings \.pane \.st-empty,\s*\.cu-page \.st-empty\s*\{/, '.cu-page shares inline .st-empty style')
    assert.match(css, /\.pg-settings \.btns,\s*\.cu-page \.btns\s*\{/, '.cu-page shares .btns action bar style')
    assert.doesNotMatch(css, /\.cu-page\s*\{[^}]*max-width:\s*860px/, 'no stale 860px override on .cu-page')
})
