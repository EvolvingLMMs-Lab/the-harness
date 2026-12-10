// Navigation, Command Palette view/sub-tab SSOT, Commons header parity,
// and narrow-viewport Settings header layout regression tests.
import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const uiRoot = path.resolve(__dirname, '..')
const read = (rel) => fs.readFileSync(path.join(uiRoot, rel), 'utf8')

// Minimal Node 24-safe browser global stubs (never assign globalThis.navigator directly).
if (!globalThis.location) globalThis.location = { search: '', origin: 'http://localhost', href: 'http://localhost/', pathname: '/' }
if (!globalThis.navigator) Object.defineProperty(globalThis, 'navigator', { value: { language: 'en', platform: 'MacIntel' }, configurable: true })
if (!globalThis.localStorage) globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} }

class MiniEl {
    constructor(tag = 'div') {
        this.tagName = tag.toUpperCase()
        this.className = ''
        this.children = []
        this.parentNode = null
        this.attrs = new Map()
        this.dataset = {}
        this.style = {}
        this.listeners = new Map()
        this._innerHTML = ''
        this.value = ''
    }
    get innerHTML() { return this._innerHTML }
    set innerHTML(v) {
        this._innerHTML = String(v)
        this.children = []
        if (this._innerHTML.includes('class="pal-list"')) {
            const inp = new MiniEl('input')
            inp.parentNode = this
            const list = new MiniEl('div')
            list.className = 'pal-list'
            list.parentNode = this
            this.children.push(inp, list)
        }
    }
    append(...nodes) {
        for (const n of nodes) {
            if (!n) continue
            n.parentNode = this
            this.children.push(n)
        }
    }
    remove() {
        if (!this.parentNode) return
        const i = this.parentNode.children.indexOf(this)
        if (i >= 0) this.parentNode.children.splice(i, 1)
        this.parentNode = null
    }
    contains(other) {
        let cur = other
        while (cur) {
            if (cur === this) return true
            cur = cur.parentNode
        }
        return false
    }
    setAttribute(k, v) { this.attrs.set(k, String(v)) }
    getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null }
    focus() { doc.activeElement = this }
    querySelector(sel) {
        if (sel === 'input') return this.children.find((c) => c.tagName === 'INPUT') || null
        if (sel === '.pal-list') return this.children.find((c) => c.className === 'pal-list') || null
        if (sel === '.po.on') return null
        return null
    }
    querySelectorAll() { return [] }
    addEventListener(type, fn) {
        if (!this.listeners.has(type)) this.listeners.set(type, new Set())
        this.listeners.get(type).add(fn)
    }
    dispatch(type, event = {}) {
        const set = this.listeners.get(type)
        if (!set) return
        for (const fn of set) fn(event)
    }
}

const appBody = new MiniEl('div')
appBody.className = 'app-body'
const doc = {
    body: new MiniEl('body'),
    activeElement: null,
    createElement: (tag) => new MiniEl(tag),
    querySelector: (sel) => (sel === '.app-body' ? appBody : null),
    querySelectorAll: () => [],
    contains: (node) => appBody.contains(node),
    addEventListener() {},
}
globalThis.document = doc
globalThis.window = globalThis.window || { addEventListener() {}, removeEventListener() {} }

const commons = await import('./commons.js')
const customizations = await import('./customizations.js')
const palette = await import('./palette.js')
const settings = await import('./settings.js')

test('commons.js and customizations.js export unified SSOT TABS catalogs and Commons header aligns with sidebar', () => {
    assert.deepEqual(commons.TABS, [
        ['commons', '公共空间', 'Commons', 'chat'],
        ['showcase', '作品橱窗', 'Showcase', 'model'],
        ['feeds', '世界订阅', 'Feeds', 'browser'],
    ])
    assert.deepEqual(customizations.TABS.map((t) => t[0]), [
        'skills', 'rules', 'memory', 'tree', 'connectors', 'packages',
    ])
    for (const tuple of customizations.TABS) {
        assert.equal(tuple.length, 4)
        assert.ok(tuple[1] && tuple[2] && tuple[3])
    }

    const commonsSrc = read('js/commons.js')
    assert.match(commonsSrc, /<h2>\$\{esc\(tt\('公共空间',\s*'Commons'\)\)\}<\/h2>/, 'Commons header must match sidebar label Commons / 公共空间')
    assert.doesNotMatch(commonsSrc, /<h2>\$\{esc\(tt\('空间',\s*'Spaces'\)\)\}<\/h2>/, 'Commons header must not diverge to Spaces / 空间')
})

test('palette.buildViewCommands covers Calendar, Commons (+ sub-tabs), Customizations (+ all 6 sub-tabs), and Settings', () => {
    assert.equal(typeof palette.buildViewCommands, 'function', 'palette.js must export buildViewCommands')
    const calls = []
    const cmds = palette.buildViewCommands({
        tt: (_zh, en) => en,
        go: 'Go to',
        commonsTabs: commons.TABS,
        customizationsTabs: customizations.TABS,
        openCalendar: () => calls.push(['calendar']),
        openCommons: (tab) => calls.push(['commons', tab]),
        openCustomizations: (tab) => calls.push(['customizations', tab]),
        openSettings: () => calls.push(['settings']),
        settingsKeys: '⌘,',
    })

    const byTitle = new Map(cmds.map((c) => [c.title, c]))
    assert.ok(byTitle.has('Calendar'))
    assert.ok(byTitle.has('Commons'))
    assert.ok(byTitle.has('Commons › Showcase'))
    assert.ok(byTitle.has('Commons › Feeds'))
    assert.ok(byTitle.has('Customizations'))
    for (const [_id, _zh, en] of customizations.TABS) {
        assert.ok(byTitle.has(`Customizations › ${en}`), `missing Customizations › ${en}`)
    }
    assert.ok(byTitle.has('Settings'))
    assert.equal(byTitle.get('Settings').keys, '⌘,')

    byTitle.get('Commons').run()
    byTitle.get('Commons › Showcase').run()
    byTitle.get('Commons › Feeds').run()
    byTitle.get('Customizations').run()
    byTitle.get('Customizations › Behavior Tree').run()
    byTitle.get('Customizations › MCP & Connectors').run()
    byTitle.get('Settings').run()
    assert.deepEqual(calls, [
        ['commons', 'commons'],
        ['commons', 'showcase'],
        ['commons', 'feeds'],
        ['customizations', undefined],
        ['customizations', 'tree'],
        ['customizations', 'connectors'],
        ['settings'],
    ])

    // Live palette filtering across English & Chinese keywords
    for (const [query, expectedTitle] of [
        ['commons', 'Commons'],
        ['公共空间', 'Commons'],
        ['showcase', 'Commons › Showcase'],
        ['作品橱窗', 'Commons › Showcase'],
        ['feeds', 'Commons › Feeds'],
        ['世界订阅', 'Commons › Feeds'],
        ['行为树', 'Customizations › Behavior Tree'],
        ['mcp', 'Customizations › MCP & Connectors'],
    ]) {
        palette.openPalette(cmds)
        const layer = appBody.children.find((c) => c.className === 'pal-layer')
        assert.ok(layer, 'palette layer should mount in .app-body')
        const inp = layer.querySelector('input')
        const list = layer.querySelector('.pal-list')
        inp.value = query
        inp.dispatch('input', {})
        assert.ok(list.innerHTML.includes(expectedTitle.replaceAll('&', '&amp;')), `query "${query}" should match "${expectedTitle}", got: ${list.innerHTML}`)
        palette.closePalette()
    }

    const appSrc = read('js/app.js')
    assert.match(appSrc, /buildViewCommands\(/, 'app.js commands() must consume palette.buildViewCommands()')
    assert.match(appSrc, /commonsTabs:\s*commons\.TABS/, 'app.js must pass commons.TABS into buildViewCommands')
    assert.match(appSrc, /customizationsTabs:\s*customizations\.TABS/, 'app.js must pass customizations.TABS into buildViewCommands')
})

test('settings.renderNav wraps scrollable sections inside .nav-scroll and narrow <700px CSS uses 2-row Grid with non-wrapping tabs', () => {
    assert.equal(typeof settings.renderNav, 'function', 'settings.js must export renderNav')
    const html = settings.renderNav({
        identity: { id: 'default', name: 'Tester' },
        identities: [{ id: 'default', name: 'Tester' }],
    }, 'budget')

    assert.match(html, /^<div class="nt">[\s\S]*<div class="nav-search">[\s\S]*<div class="nav-scroll">[\s\S]*<div class="nav-grp">[\s\S]*data-arg="general"[\s\S]*class="id-pick-wrap"[\s\S]*data-arg="budget" class="on"[\s\S]*<\/div><div class="nf">/)

    const css = read('app.css')
    assert.match(css, /\.pg-settings nav \.nav-scroll\s*\{[^}]*display:\s*flex;\s*flex-direction:\s*column;[^}]*overflow-y:\s*auto;/, 'desktop .nav-scroll must scroll vertically inside flex rail')

    const narrowStart = css.indexOf('@media (max-width: 699px)')
    assert.ok(narrowStart > 0, 'app.css must define @media (max-width: 699px)')
    const narrowSlice = css.slice(narrowStart, css.indexOf('/* ── Unified 3-page Ghost Bot Wizard', narrowStart))
    assert.match(narrowSlice, /\.pg-settings nav\s*\{[^}]*display:\s*grid;[^}]*grid-template-areas:\s*"back search"\s*"tabs tabs";/, 'narrow .pg-settings nav must use compact 2-row CSS Grid')
    assert.doesNotMatch(narrowSlice, /\.pg-settings nav\s*\{[^}]*flex-wrap:\s*wrap/, 'narrow .pg-settings nav must not wrap items vertically across 5-6 rows')
    assert.match(narrowSlice, /\.pg-settings nav \.nav-scroll\s*\{[^}]*flex-wrap:\s*nowrap;[^}]*overflow-x:\s*auto;/, 'narrow .nav-scroll must scroll horizontally on a single line')
})
