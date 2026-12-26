// Regression tests for models.js openModelConfigPopover() anchor lifecycle
// and settings.js view-transition / background-refresh guards.
// Prevents the Effort/Model popover from snapping to (6px, 6px) when its anchor
// element is detached or hidden (zero bounding rect).
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

if (!globalThis.location) globalThis.location = { search: '', origin: 'http://localhost' }
if (!globalThis.navigator) Object.defineProperty(globalThis, 'navigator', { value: { language: 'en' }, configurable: true })
if (globalThis.innerWidth === undefined) globalThis.innerWidth = 1280
if (globalThis.innerHeight === undefined) globalThis.innerHeight = 720

class FakeElement {
    constructor(tag = 'div') {
        this.tagName = tag.toUpperCase()
        this.className = ''
        this.children = []
        this.parentNode = null
        this.textContent = ''
        this.attrs = new Map()
        this.dataset = {}
        this.style = {}
        this.listeners = new Map()
        this.offsetWidth = 220
        this.offsetHeight = 140
        this._innerHTML = ''
        this._rect = { left: 400, right: 560, top: 620, bottom: 652, width: 160, height: 32 }
        this.classList = {
            add: (...cls) => {
                const cur = new Set(this.className.split(/\s+/).filter(Boolean))
                cls.forEach((c) => cur.add(c))
                this.className = [...cur].join(' ')
            },
            remove: (...cls) => {
                const cur = new Set(this.className.split(/\s+/).filter(Boolean))
                cls.forEach((c) => cur.delete(c))
                this.className = [...cur].join(' ')
            },
            toggle: (c, force) => {
                const cur = new Set(this.className.split(/\s+/).filter(Boolean))
                const on = force === undefined ? !cur.has(c) : !!force
                if (on) cur.add(c); else cur.delete(c)
                this.className = [...cur].join(' ')
                return on
            },
            contains: (c) => this.className.split(/\s+/).includes(c),
        }
    }
    get isConnected() {
        let cur = this
        while (cur) {
            if (cur === doc.body || cur === doc.documentElement) return true
            cur = cur.parentNode
        }
        return false
    }
    get innerHTML() { return this._innerHTML }
    set innerHTML(v) { this._innerHTML = String(v); this.children = [] }
    append(...nodes) {
        for (const n of nodes) {
            if (typeof n === 'string') continue
            if (n.parentNode) n.remove()
            n.parentNode = this
            this.children.push(n)
        }
    }
    remove() {
        if (!this.parentNode) return
        const idx = this.parentNode.children.indexOf(this)
        if (idx >= 0) this.parentNode.children.splice(idx, 1)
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
    getBoundingClientRect() { return this._rect }
    addEventListener(type, fn) {
        if (!this.listeners.has(type)) this.listeners.set(type, new Set())
        this.listeners.get(type).add(fn)
    }
    removeEventListener(type, fn) {
        this.listeners.get(type)?.delete(fn)
    }
    querySelector() { return null }
    querySelectorAll() { return [] }
    focus() {}
}

const docListeners = new Map()
const winListeners = new Map()
const doc = {
    documentElement: new FakeElement('html'),
    body: new FakeElement('body'),
    createElement: (tag) => new FakeElement(tag),
    querySelector: () => null,
    querySelectorAll: () => [],
    contains: (el) => doc.body.contains(el) || doc.documentElement.contains(el),
    addEventListener(type, fn) {
        if (!docListeners.has(type)) docListeners.set(type, new Set())
        docListeners.get(type).add(fn)
    },
    removeEventListener(type, fn) {
        docListeners.get(type)?.delete(fn)
    },
}
doc.documentElement.append(doc.body)
globalThis.document = doc
if (!globalThis.addEventListener) {
    globalThis.addEventListener = (type, fn) => {
        if (!winListeners.has(type)) winListeners.set(type, new Set())
        winListeners.get(type).add(fn)
    }
}
if (!globalThis.removeEventListener) {
    globalThis.removeEventListener = (type, fn) => {
        winListeners.get(type)?.delete(fn)
    }
}
if (!globalThis.getComputedStyle) globalThis.getComputedStyle = () => ({ getPropertyValue: () => '' })
if (!globalThis.CSS) globalThis.CSS = { escape: (s) => s }
if (!globalThis.matchMedia) globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} })
if (!globalThis.requestAnimationFrame) globalThis.requestAnimationFrame = (cb) => { cb(); return 0 }

const {
    openModelConfigPopover,
    closeModelConfigPopover,
    refreshModelConfigPopover,
    modelConfigPopoverOpen,
} = await import('./models.js')

const sampleModel = {
    id: 'm1',
    provider: 'custom',
    model: 'group/auto-deepseek-v4-1-flash',
    name: 'DeepSeek V4.1 Flash',
    efforts: ['low', 'high', 'max'],
    options: [],
}

const makeState = () => ({
    modelEntry: sampleModel,
    selectedId: 'm1',
    defaultId: 'm1',
    modelsList: [sampleModel],
    effort: 'high',
    modelOptions: {},
})

test('openModelConfigPopover opens anchored popover and closes on detached anchor refresh', () => {
    const anchor = new FakeElement('button')
    anchor._rect = { left: 400, right: 560, top: 620, bottom: 652, width: 160, height: 32 }
    doc.body.append(anchor)

    const pop = openModelConfigPopover(anchor, {
        getState: makeState,
        side: 'top',
        align: 'start',
    })
    assert.ok(pop)
    assert.equal(modelConfigPopoverOpen(), true)
    assert.equal(pop.root.style.left, '400px')
    assert.equal(pop.root.isConnected, true)
    assert.equal(anchor.getAttribute('aria-expanded'), 'true')

    // Detach anchor as happens when composer re-renders or switches views
    anchor.remove()
    refreshModelConfigPopover()

    assert.equal(modelConfigPopoverOpen(), false)
    assert.equal(pop.root.isConnected, false)
    assert.equal(anchor.getAttribute('aria-expanded'), 'false')
})

test('openModelConfigPopover closes instead of snapping to (6px, 6px) when anchor rect collapses to zero', () => {
    const anchor = new FakeElement('button')
    anchor._rect = { left: 400, right: 560, top: 620, bottom: 652, width: 160, height: 32 }
    doc.body.append(anchor)

    const pop = openModelConfigPopover(anchor, {
        getState: makeState,
        side: 'top',
        align: 'start',
    })
    assert.equal(modelConfigPopoverOpen(), true)

    // Simulate hidden anchor (e.g. parent view display:none)
    anchor._rect = { left: 0, right: 0, top: 0, bottom: 0, width: 0, height: 0 }
    refreshModelConfigPopover()

    assert.equal(modelConfigPopoverOpen(), false)
    assert.equal(pop.root.isConnected, false)
    anchor.remove()
})

test('openModelConfigPopover immediately closes when opened against a zero-rect anchor', () => {
    const anchor = new FakeElement('button')
    anchor._rect = { left: 0, right: 0, top: 0, bottom: 0, width: 0, height: 0 }
    doc.body.append(anchor)

    openModelConfigPopover(anchor, {
        getState: makeState,
        side: 'bottom',
        align: 'end',
    })

    assert.equal(modelConfigPopoverOpen(), false)
    assert.equal(doc.body.children.filter((c) => c.className.includes('model-opts-menu')).length, 0)
    closeModelConfigPopover()
    anchor.remove()
})

test('settings.js closes model popover on open and guards background auto-refresh', () => {
    const dir = dirname(fileURLToPath(import.meta.url))
    const settingsJs = readFileSync(join(dir, 'settings.js'), 'utf8')
    assert.match(settingsJs, /import\s*\{[^}]*closeModelConfigPopover[^}]*modelConfigPopoverOpen[^}]*\}\s*from\s*'\.\/models\.js'/)
    assert.match(settingsJs, /if\s*\(!again\)\s*closeModelConfigPopover\(\)/)
    assert.match(settingsJs, /!menuOpen\(\)\s*&&\s*!modelConfigPopoverOpen\(\)/)
})
