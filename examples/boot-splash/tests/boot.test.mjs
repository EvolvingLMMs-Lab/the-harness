// Headless Node tests for examples/boot-splash/ui/static/plugin.mjs and harness-splash.mjs.
import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const pluginRoot = path.resolve(__dirname, '..')

if (!globalThis.location) globalThis.location = { search: '', origin: 'http://localhost' }
if (!globalThis.navigator) Object.defineProperty(globalThis, 'navigator', { value: { language: 'en' }, configurable: true })

const boot = await import('../ui/static/plugin.mjs')
const defaultSplash = await import('../ui/static/harness-splash.mjs')

function makeDomStub() {
    class MockEl {
        constructor(tag) {
            this.tagName = String(tag || 'DIV').toUpperCase()
            this.id = ''
            this.className = ''
            this.dataset = {}
            this.attrs = {}
            this.style = {
                props: {},
                overflow: '',
                setProperty(k, v) { this.props[k] = String(v) },
            }
            this.children = []
            this.parentNode = null
            this._innerHTML = ''
            this.listeners = {}
            this.classList = {
                _set: new Set(),
                add: (...xs) => xs.forEach((x) => this.classList._set.add(x)),
                remove: (...xs) => xs.forEach((x) => this.classList._set.delete(x)),
                contains: (x) => this.classList._set.has(x),
            }
        }
        set innerHTML(v) { this._innerHTML = String(v) }
        get innerHTML() { return this._innerHTML }
        setAttribute(k, v) { this.attrs[k] = String(v) }
        getAttribute(k) { return this.attrs[k] }
        appendChild(child) {
            child.parentNode = this
            this.children.push(child)
            if (child.tagName === 'LINK' || child.tagName === 'SCRIPT') {
                for (const fn of (child.listeners.load || [])) fn()
            }
            return child
        }
        removeChild(child) {
            this.children = this.children.filter((c) => c !== child)
            child.parentNode = null
            return child
        }
        addEventListener(ev, fn) { (this.listeners[ev] ||= []).push(fn) }
        removeEventListener(ev, fn) {
            if (this.listeners[ev]) this.listeners[ev] = this.listeners[ev].filter((f) => f !== fn)
        }
        dispatch(ev, payload = {}) {
            for (const fn of [...(this.listeners[ev] || [])]) fn(payload)
        }
    }

    const head = new MockEl('head')
    const body = new MockEl('body')
    const docEl = new MockEl('html')
    docEl.dataset.theme = 'dark'

    const doc = {
        documentElement: docEl,
        head,
        body,
        createElement: (tag) => new MockEl(tag),
        getElementById: (id) => [...head.children, ...body.children].find((c) => c.id === id) || null,
        querySelector: () => null,
        querySelectorAll: (sel) => {
            if (sel === '.hb-boot-curtain') return body.children.filter((c) => c.className === 'hb-boot-curtain')
            return []
        },
    }

    const storage = new Map()
    const winListeners = {}
    const prev = {
        document: globalThis.document,
        window: globalThis.window,
        localStorage: globalThis.localStorage,
    }
    globalThis.document = doc
    globalThis.window = {
        addEventListener(ev, fn) { (winListeners[ev] ||= []).push(fn) },
        removeEventListener(ev, fn) {
            if (winListeners[ev]) winListeners[ev] = winListeners[ev].filter((f) => f !== fn)
        },
        dispatch(ev, payload = {}) {
            for (const fn of [...(winListeners[ev] || [])]) fn(payload)
        },
    }
    globalThis.localStorage = {
        getItem: (k) => (storage.has(k) ? storage.get(k) : null),
        setItem: (k, v) => { storage.set(k, String(v)) },
        removeItem: (k) => { storage.delete(k) },
    }
    return {
        body,
        head,
        storage,
        restore() {
            defaultSplash.unmount()
            boot.dispose()
            boot.setModuleLoader(null)
            boot.syncConfig({ schema: {}, values: { boot: { animation: 'off', sound: true } } }, [])
            for (const [k, v] of Object.entries(prev)) {
                if (v === undefined) delete globalThis[k]
                else globalThis[k] = v
            }
        },
    }
}

const SAMPLE_SPLASHES = [
    {
        id: 'aurora',
        package: 'splash-aurora',
        title: { en: 'Aurora', zh: '极光' },
        aliases: ['northern', '极光主题'],
        entry: '/static/splash-aurora/adapter.mjs',
        styles: ['/static/splash-aurora/splash.css'],
        backdrop: { dark: '#101216', light: '#f4f3ef' },
        supports_theme: true,
        settings_section: 'splash_aurora',
    },
    {
        id: 'dossier',
        package: 'splash-dossier',
        title: { en: 'Dossier', zh: '档案' },
        aliases: ['archive'],
        entry: '/static/splash-dossier/adapter.mjs',
        styles: ['/static/splash-dossier/splash.css'],
        backdrop: '#000000',
        supports_theme: false,
        settings_section: 'splash_dossier',
    },
]

const SAMPLE_SCHEMA = {
    boot: {
        animation: { type: 'choice', default: 'off', choices: ['off', 'aurora', 'dossier'] },
        sound: { type: 'bool', default: true },
    },
    splash_aurora: {
        exit: {
            type: 'choice',
            default: 'iris',
            choices: ['doors', 'iris', 'fade'],
            title: { en: 'Exit', zh: '退场' },
            labels: { doors: { en: 'DOORS', zh: 'DOORS' }, iris: { en: 'IRIS', zh: 'IRIS' }, fade: { en: 'FADE', zh: 'FADE' } },
        },
    },
    splash_dossier: {
        art: {
            type: 'choice',
            default: 'a',
            choices: ['a', 'b'],
            title: { en: 'Art', zh: '立绘' },
            labels: { a: { en: 'A', zh: '甲' }, b: { en: 'B', zh: '乙' } },
        },
        card: {
            type: 'bool',
            default: false,
            title: { en: 'Card', zh: '事件窗' },
        },
    },
}

test('boot-splash CSS and JS assets declare all custom properties and avoid raw <select>', () => {
    for (const cssFile of ['boot.css', 'harness-splash.css']) {
        const css = fs.readFileSync(path.join(pluginRoot, 'ui', 'static', cssFile), 'utf8')
        const declared = new Set()
        for (const m of css.matchAll(/(--[A-Za-z0-9_-]+)\s*:/g)) declared.add(m[1])
        const missing = []
        for (const m of css.matchAll(/var\(\s*(--[A-Za-z0-9_-]+)/g)) {
            if (!declared.has(m[1])) missing.push(m[1])
        }
        assert.deepEqual(missing, [], `undefined CSS custom properties in ${cssFile}: ${missing.join(', ')}`)
    }

    for (const jsFile of ['plugin.mjs', 'harness-splash.mjs']) {
        const src = fs.readFileSync(path.join(pluginRoot, 'ui', 'static', jsFile), 'utf8')
            .replace(/\/\*[\s\S]*?\*\//g, '')
            .replace(/^\s*\/\/.*$/gm, '')
        assert.doesNotMatch(src, /<select\b/, `${jsFile} must not use raw <select>`)
        assert.doesNotMatch(src, /<datalist\b/, `${jsFile} must not use raw <datalist>`)
    }
    const pluginSrc = fs.readFileSync(path.join(pluginRoot, 'ui', 'static', 'plugin.mjs'), 'utf8')
    assert.doesNotMatch(pluginSrc, /description_en:/, 'plugin.mjs must not duplicate /boot slash metadata from host.py')
})

test('plugin.mjs activates through generic host API, mounts via overlayHost, binds SSOT registerSlashHandler, renders Settings › General, and switches splashes', async () => {
    const env = makeDomStub()
    try {
        const events = []
        boot.setModuleLoader(async (url) => ({
            async mount(ctx) { events.push(['mount', url, ctx]) },
            unmount() { events.push(['unmount', url]) },
        }))

        const topLayerDialog = globalThis.document.createElement('dialog')
        env.body.appendChild(topLayerDialog)
        const origGetById = globalThis.document.getElementById
        globalThis.document.getElementById = (id) =>
            topLayerDialog.children.find((c) => c.id === id) || origGetById(id)

        let settingsRenderer = null
        let slashName = null
        let slashRun = null
        let paletteFn = null
        let escapeFn = null
        const app = {
            schema: SAMPLE_SCHEMA,
            values: {
                boot: { animation: 'aurora', sound: true },
                splash_aurora: { exit: 'doors' },
                splash_dossier: { art: 'b', card: true },
            },
            identity: { id: 'g1', name: 'Ghost' },
        }
        const host = {
            package: 'boot-splash',
            staticBase: '/static/boot-splash',
            app,
            async get(url) {
                assert.equal(url, '/api/boot-splash/splashes')
                return { splashes: SAMPLE_SPLASHES }
            },
            tt: (zh, en) => en,
            esc: (s) => String(s ?? ''),
            language: () => 'en',
            toast: (msg) => events.push(['toast', msg]),
            overlayHost: () => topLayerDialog,
            saveSetting: async (s, k, v) => { events.push(['save', s, k, v]); return { ok: true } },
            reopenSettings: (p) => events.push(['reopen', p]),
            registerAction: () => {},
            registerPaletteCommands: (fn) => { paletteFn = fn },
            registerSlashHandler: (name, fn) => { slashName = name; slashRun = fn },
            registerSettingsRenderer: (fn) => { settingsRenderer = fn },
            registerEscape: (fn) => { escapeFn = fn },
            registerKeyBlocker: () => {},
            onSettingsApplied: () => {},
            onIdentityChanged: () => {},
        }

        await boot.activate(host)
        await new Promise((r) => setTimeout(r, 0))

        // Slash handler bound by SSOT command name only
        assert.equal(slashName, 'boot')
        assert.equal(typeof slashRun, 'function')

        // Auto-played aurora on activation mounted inside overlayHost() Top Layer with data-modal-overlay set
        const guard = topLayerDialog.children.find((c) => c.id === 'hb-boot-guard')
        assert.ok(guard && guard.dataset.modalOverlay === '1')
        const mountEvt = events.find(([k, u]) => k === 'mount' && u === '/static/splash-aurora/adapter.mjs')
        assert.ok(mountEvt && mountEvt[2].config.exit === 'doors')
        assert.equal(mountEvt[2].overlayHost(), topLayerDialog)

        // Escape stops the running splash
        assert.equal(escapeFn(), true)
        assert.equal(boot.isBootOpen(), false)

        // Palette exposes all installed splashes
        assert.equal(paletteFn().length, 2)

        // Settings › General claims both splash sections but only renders active aurora's setting
        const claimed = new Set()
        const renderedKeys = []
        const html = settingsRenderer('general', {
            core: () => ({ schema: SAMPLE_SCHEMA }),
            claim: (name) => claimed.add(name),
            value: (name) => (name === 'boot.animation' ? 'aurora' : true),
            setting: (name) => { renderedKeys.push(name); return `<row data-k="${name}"/>` },
        })
        assert.ok(claimed.has('splash_dossier.art') && claimed.has('splash_dossier.card'))
        assert.deepEqual(renderedKeys, ['boot.animation', 'boot.sound', 'splash_aurora.exit'])
        assert.match(html, /data-act="boot-preview"/)

        // Previewing dossier via /boot slash mounts schema-driven switcher inside overlayHost()
        assert.equal(await slashRun('archive'), true)
        await new Promise((r) => setTimeout(r, 0))
        const sw = topLayerDialog.children.find((c) => c.id === 'hb-switcher')
        assert.ok(sw)
        assert.match(sw.innerHTML, /data-hb-cycle-key="art"/)
        assert.match(sw.innerHTML, /data-hb-toggle-key="card"/)

        // /boot off persists boot.animation = off
        assert.equal(await slashRun('off'), true)
        assert.ok(events.some(([k, s, key, v]) => k === 'save' && s === 'boot' && key === 'animation' && v === 'off'))
    } finally {
        env.restore()
    }
})

test('URL ?boot=off suppresses auto-play in initEarly', () => {
    const env = makeDomStub()
    const prevSearch = globalThis.location.search
    try {
        boot.syncConfig({ schema: SAMPLE_SCHEMA, values: { boot: { animation: 'aurora', sound: false } }, identity: { id: 'g1', name: 'Ghost' } }, SAMPLE_SPLASHES)
        globalThis.location.search = '?boot=off'
        assert.equal(boot.initEarly(null), false)
        assert.equal(boot.isBootOpen(), false)
        assert.equal(env.body.children.length, 0)
    } finally {
        globalThis.location.search = prevSearch
        env.restore()
    }
})

test('built-in harness-splash.mjs mounts via overlayHost with theme + identity, skips on click, and unmounts cleanly', async () => {
    const env = makeDomStub()
    try {
        let doneCount = 0
        const customHost = globalThis.document.createElement('dialog')
        env.body.appendChild(customHost)
        await defaultSplash.mount({
            overlayHost: () => customHost,
            theme: 'light',
            lang: 'en',
            sound: false,
            identity: { id: 'HRN-42', name: 'Ariadne' },
            isStale: () => false,
            onDone: () => { doneCount += 1 },
        })
        const node = customHost.children.find((c) => c.id === 'hb-harness-splash')
        assert.ok(node, 'built-in splash must mount #hb-harness-splash inside overlayHost')
        assert.equal(node.dataset.theme, 'light')
        assert.equal(node.dataset.modalOverlay, '1')
        assert.match(node.innerHTML, /THE HARNESS/)
        assert.match(node.innerHTML, /Ariadne · HRN-42/)

        node.dispatch('click')
        assert.equal(doneCount, 1)
        assert.equal(customHost.children.some((c) => c.id === 'hb-harness-splash'), false)

        // Mount again and verify unmount() tears down cleanly without invoking onDone
        await defaultSplash.mount({
            theme: 'dark',
            lang: 'zh',
            sound: false,
            identity: { id: 'HRN-99', name: 'Ghost' },
            onDone: () => { doneCount += 1 },
        })
        assert.equal(env.body.children.some((c) => c.id === 'hb-harness-splash'), true)
        defaultSplash.unmount()
        assert.equal(env.body.children.some((c) => c.id === 'hb-harness-splash'), false)
        assert.equal(doneCount, 1)
    } finally {
        env.restore()
    }
})
