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
    documentElement: new MiniEl('html'),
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
const palette = await import('./palette.js')
const settings = await import('./settings.js')

test('commons.js names its tabs once', () => {
    assert.deepEqual(commons.TABS, [
        ['commons', '房间', 'Rooms', 'chat'],
        ['showcase', '作品橱窗', 'Showcase', 'model'],
        ['tasks', '任务', 'Tasks', 'plan'],
        ['feeds', '世界订阅', 'Feeds', 'browser'],
    ])
})

test('Commons names the page once and keeps the rooms route in both languages', async (t) => {
    const { setLanguage } = await import('./i18n.js')
    const root = new MiniEl()
    t.mock.method(doc, 'querySelector', (sel) => sel === '.pg-commons' ? root : null)
    t.after(() => setLanguage('en'))
    for (const [locale, title, rooms] of [['en', 'Commons', 'Rooms'], ['zh', '公共空间', '房间']]) {
        setLanguage(locale)
        commons.draw({ identity: { id: 'default' } }, { force: true })
        const head = root.innerHTML.split('</header>')[0]
        assert.ok(head.includes(`<h2>${title}</h2>`))
        assert.equal(head.split(`>${title}<`).length - 1, 1)
        assert.match(head, /data-act="commons-tab" data-arg="commons"/)
        assert.ok(head.includes(`<span>${rooms}</span>`))
        assert.doesNotMatch(head, /commons-refresh/)
    }
})

test('Calendar has one sidebar toggle in the shared title bar above the whole stage', async (t) => {
    const { frameHtml } = await import('./calendar.js')
    const { setLanguage } = await import('./i18n.js')
    t.after(() => setLanguage('en'))
    for (const [locale, title] of [['en', 'Calendar'], ['zh', '日历']]) {
        setLanguage(locale)
        const [head, stage] = frameHtml().split('</header>')
        assert.match(head, /<header class="cu-head">/)
        assert.match(head, /data-act="side-toggle"/)
        assert.ok(head.includes(`<h2>${title}</h2>`))
        assert.match(stage, /class="pc-main"[\s\S]*data-act="cal-create"[\s\S]*class="pc-head"/)
        assert.doesNotMatch(stage, /data-act="side-toggle"/)
    }
})

test('Profile shows an id only where it differs from the name, and the working copies only when there are any', async (t) => {
    const profile = await import('./pages/profile.js')
    let worktrees = []
    t.mock.method(globalThis, 'fetch', async (url) => ({ ok: true, json: async () => (String(url).startsWith('/api/agent/worktrees') ? { worktrees } : {}) }))
    const draw = (name) => profile.draw({
        id: 'default', name, app: { identity: { id: 'default' } }, get: async (url) => (url === '/api/app/about' ? { workspace: { path: '/homes/a & b/world', used_mb: 1.5 } } : {}), setting: () => '', group: () => '', spec: () => ({}), value: () => '',
    })
    const html = await draw('default')
    assert.match(html, /Work directory[\s\S]*\/homes\/a &amp; b\/world · 1\.5 MB/)
    assert.doesNotMatch(html, /data-ws-pick|data-ws-path/) // it cannot be changed
    assert.match(html, /data-face aria-label="Appearance"/)
    assert.doesNotMatch(html, /Worktrees|SOUL|Persona files/)
    assert.match(html, /<small hidden>default<\/small>/)
    worktrees = [{ name: 'chat-1', path: 'C:\\homes\\a & b\\worktrees\\chat-1' }]
    const more = await draw('Nova')
    assert.match(more, /<small>default<\/small>/)
    assert.match(more, /Worktrees<small>1<\/small>/)
    assert.match(more, /data-act="open-local-path" data-arg="C:\\homes\\a &amp; b\\worktrees\\chat-1"/)
})

test('App README lists the current settings page titles and Commons tabs', async () => {
    const { SECTIONS } = await import('./i18n.js')
    const readme = read('../../README.md')
    for (const [page, entries] of [['Settings', SECTIONS], ['Commons', commons.TABS]]) {
        const row = readme.split('\n').find((line) => line.startsWith(`| ${page} |`))
        assert.ok(row, page)
        for (const [, , title] of entries) assert.ok(row.includes('`' + title + '`'), title)
    }
})

test('palette.buildViewCommands covers Calendar, Commons (+ sub-tabs), Behavior Tree, and Settings', () => {
    assert.equal(typeof palette.buildViewCommands, 'function', 'palette.js must export buildViewCommands')
    const calls = []
    const cmds = palette.buildViewCommands({
        tt: (_zh, en) => en,
        go: 'Go to',
        commonsTabs: commons.TABS,
        openCalendar: () => calls.push(['calendar']),
        openCommons: (tab) => calls.push(['commons', tab]),
        openCustomizations: (tab, opts) => calls.push(['customize', tab, ...(opts ? [opts.view] : [])]),
        openSettings: () => calls.push(['settings']),
        settingsKeys: '⌘,',
    })

    const byTitle = new Map(cmds.map((c) => [c.title, c]))
    assert.ok(byTitle.has('Calendar'))
    assert.ok(byTitle.has('Commons'))
    assert.ok(byTitle.has('Commons › Showcase'))
    assert.ok(byTitle.has('Commons › Feeds'))
    assert.ok(byTitle.has('Behavior tree'))
    assert.ok(byTitle.has('Settings'))
    assert.equal(byTitle.get('Settings').keys, '⌘,')

    byTitle.get('Commons').run()
    byTitle.get('Commons › Showcase').run()
    byTitle.get('Commons › Tasks').run()
    byTitle.get('Commons › Feeds').run()
    byTitle.get('Behavior tree').run()
    byTitle.get('Blackboard').run()
    byTitle.get('Memory').run()
    byTitle.get('Settings').run()
    assert.deepEqual(calls, [
        ['commons', 'commons'],
        ['commons', 'showcase'],
        ['commons', 'tasks'],
        ['commons', 'feeds'],
        ['customize', 'tree'],
        ['customize', 'tree', 'blackboard'],
        ['customize', 'memory'],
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
        ['行为树', 'Behavior tree'],
        ['黑板', 'Blackboard'],
        ['记忆', 'Memory'],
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
})

test('settings.renderNav wraps scrollable sections inside .nav-scroll and narrow <700px CSS uses 2-row Grid with non-wrapping tabs', () => {
    assert.equal(typeof settings.renderNav, 'function', 'settings.js must export renderNav')
    const html = settings.renderNav({
        identity: { id: 'default', name: 'Tester' },
        identities: [{ id: 'default', name: 'Tester' }],
    }, 'model')

    assert.match(html, /^<div class="nt">[\s\S]*<div class="nav-search">[\s\S]*<div class="nav-scroll">[\s\S]*data-arg="general"[\s\S]*data-arg="model" class="on"[\s\S]*data-arg="safety"[\s\S]*data-arg="packages"[\s\S]*data-arg="about"[\s\S]*<\/div><div class="nf">/)

    assert.doesNotMatch(html, /data-arg="(?:profile|channels|budget|usage)"/, 'partner pages belong to Customize')

    const css = read('app.css')
    assert.match(css, /\.pg-settings nav \.nav-scroll\s*\{[^}]*display:\s*flex;\s*flex-direction:\s*column;[^}]*overflow-y:\s*auto;/, 'desktop .nav-scroll must scroll vertically inside flex rail')

    const narrowStart = css.indexOf('@media (max-width: 699px)')
    assert.ok(narrowStart > 0, 'app.css must define @media (max-width: 699px)')
    const narrowSlice = css.slice(narrowStart, css.indexOf('/* ── Unified 3-page Ghost Bot Wizard', narrowStart))
    assert.match(narrowSlice, /\.pg-settings nav\s*\{[^}]*display:\s*grid;[^}]*grid-template-areas:\s*"back search"\s*"tabs tabs";/, 'narrow .pg-settings nav must use compact 2-row CSS Grid')
    assert.doesNotMatch(narrowSlice, /\.pg-settings nav\s*\{[^}]*flex-wrap:\s*wrap/, 'narrow .pg-settings nav must not wrap items vertically across 5-6 rows')
    assert.match(narrowSlice, /\.pg-settings nav \.nav-scroll\s*\{[^}]*flex-wrap:\s*nowrap;[^}]*overflow-x:\s*auto;/, 'narrow .nav-scroll must scroll horizontally on a single line')
})

test('a map of switches: a row for each that the host names, a missing one is on, and what the host does not name stays', async () => {
    const { settingRow, wireSettings } = await import('./fields.js')
    const spec = { type: 'map', labels: { web_search: { en: 'Web search', zh: '联网搜索' }, browser: { en: 'Open web pages', zh: '打开网页' } } }
    const html = settingRow({ name: 'access.capabilities', spec, value: { desktop: false, web_search: false } })
    assert.deepEqual([...html.matchAll(/data-switch="(\w+)"[\s\S]*?<b>([^<]+)<[\s\S]*?aria-checked="(\w+)"/g)].map((found) => found.slice(1)), [['web_search', 'Web search', 'false'], ['browser', 'Open web pages', 'true']])

    const button = (on) => ({ attributes: { 'aria-checked': String(on) }, getAttribute(name) { return this.attributes[name] ?? null }, setAttribute(name, value) { this.attributes[name] = value }, removeAttribute(name) { delete this.attributes[name] },
        on, classList: { contains: () => false, toggle() {}, add() {}, remove() {} } })
    const [search, pages] = [button(true), button(true)]
    search.classList.contains = pages.classList.contains = () => true
    const map = JSON.stringify({ desktop: false, web_search: true })
    const holder = { querySelector: () => null, append() {}, appendChild() {} }
    const row = (key, tog) => ({ dataset: { name: 'access.capabilities', type: 'switch', switch: key, map }, querySelector: (selector) => ({ '.tog': tog, '.ctl': holder })[selector] || null })
    const saved = []
    wireSettings({ querySelectorAll: () => [row('web_search', search), row('browser', pages)] }, async (_name, value) => { saved.push(value); return { ok: saved.length > 1, error: 'no' } })
    search.onclick()
    pages.onclick()
    await new Promise((done) => setTimeout(done, 20))
    assert.deepEqual(saved, [{ desktop: false, web_search: false }, { desktop: false, web_search: true, browser: false }], 'one that was not saved is not in what is saved after it')
})
