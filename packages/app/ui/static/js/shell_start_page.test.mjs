import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import vm from 'node:vm'
import { fileURLToPath } from 'node:url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const appPkgRoot = path.resolve(__dirname, '../../..')
const startPageHtml = fs.readFileSync(path.join(appPkgRoot, 'shell/frontend/index.html'), 'utf8')
const appCss = fs.readFileSync(path.join(appPkgRoot, 'ui/static/app.css'), 'utf8')

const scriptOpen = '<script>'
const scriptStart = startPageHtml.indexOf(scriptOpen)
const scriptEnd = scriptStart >= 0 ? startPageHtml.indexOf('</script>', scriptStart + scriptOpen.length) : -1
assert.ok(scriptStart >= 0 && scriptEnd > scriptStart, 'shell/frontend/index.html must contain an inline <script>')
const startPageScript = startPageHtml.slice(scriptStart + scriptOpen.length, scriptEnd)

function makeElement(id = '') {
    const listeners = new Map()
    return {
        id,
        hidden: false,
        textContent: '',
        innerHTML: '',
        children: [],
        focused: false,
        append(...items) {
            this.children.push(...items)
        },
        focus() {
            this.focused = true
        },
        addEventListener(type, fn) {
            if (!listeners.has(type)) listeners.set(type, [])
            listeners.get(type).push(fn)
        },
        click() {
            for (const fn of listeners.get('click') || []) fn({ target: this })
        },
    }
}

function bootStartPage(stateProvider, { language = 'en', platform = 'MacIntel' } = {}) {
    const ids = [
        'starting', 'starting-title', 'starting-note',
        'failure', 'kind', 'title', 'lead', 'said', 'fix', 'log', 'retry', 'open-log',
    ]
    const elements = Object.fromEntries(ids.map((id) => [id, makeElement(id)]))
    const winBar = makeElement('win')
    const windowListeners = new Map()
    const invoked = []

    const document = {
        title: 'The Harness',
        documentElement: { lang: 'en' },
        getElementById(id) {
            return elements[id]
        },
        querySelector(sel) {
            return sel === '.win' ? winBar : null
        },
        createElement(tag) {
            return makeElement(tag)
        },
    }

    const windowObj = {
        __TAURI_INTERNALS__: {
            invoke(cmd) {
                invoked.push(cmd)
                if (cmd === 'start_state') {
                    return Promise.resolve(typeof stateProvider === 'function' ? stateProvider() : stateProvider)
                }
                return Promise.resolve(null)
            },
        },
        addEventListener(type, fn) {
            if (!windowListeners.has(type)) windowListeners.set(type, [])
            windowListeners.get(type).push(fn)
        },
        dispatchEvent(type, event) {
            for (const fn of windowListeners.get(type) || []) fn(event)
        },
    }

    const context = vm.createContext({
        window: windowObj,
        document,
        navigator: { language, platform, userAgent: platform },
        Promise,
        Object,
    })
    vm.runInContext(startPageScript, context)
    return { window: windowObj, document, elements, invoked }
}

const flushMicrotasks = () => new Promise((resolve) => setImmediate(resolve))

test('start page stays on starting view during active boot without calling retry', async () => {
    const env = bootStartPage({
        product: 'The Harness',
        failure: null,
        progress: [1, 3],
        starting: true,
        ready: false,
    })
    await flushMicrotasks()

    assert.equal(env.elements.starting.hidden, false)
    assert.equal(env.elements.failure.hidden, true)
    assert.match(env.elements['starting-note'].textContent, /1 of 3/)
    assert.deepEqual(env.invoked, ['start_state'])
})

test('start page immediately reopens host page once when host is already ready', async () => {
    const env = bootStartPage({
        product: 'The Harness',
        failure: null,
        progress: null,
        starting: false,
        ready: true,
    })
    await flushMicrotasks()

    assert.equal(env.elements.starting.hidden, false)
    assert.equal(env.elements.failure.hidden, true)
    assert.deepEqual(env.invoked, ['start_state', 'retry'])

    // A repeated sync without a BFCache pageshow does not trigger an infinite retry loop.
    await env.window.sync()
    assert.deepEqual(env.invoked, ['start_state', 'retry', 'start_state'])
})

test('start page recovers on persisted BFCache pageshow when host is already ready', async () => {
    let currentState = {
        product: 'The Harness',
        failure: null,
        progress: null,
        starting: true,
        ready: false,
    }
    const env = bootStartPage(() => currentState)
    await flushMicrotasks()
    assert.deepEqual(env.invoked, ['start_state'])

    currentState = {
        product: 'The Harness',
        failure: null,
        progress: null,
        starting: false,
        ready: true,
    }
    // Non-persisted pageshow should not duplicate sync/retry.
    env.window.dispatchEvent('pageshow', { persisted: false })
    await flushMicrotasks()
    assert.deepEqual(env.invoked, ['start_state'])

    // Persisted BFCache restore re-syncs and triggers retry to return to the host page.
    env.window.dispatchEvent('pageshow', { persisted: true })
    await flushMicrotasks()
    assert.deepEqual(env.invoked, ['start_state', 'start_state', 'retry'])
})

test('start page renders startup failures without auto-retry and still allows manual Try again', async () => {
    const env = bootStartPage({
        product: 'The Harness',
        failure: {
            code: 'host_exited',
            reason: 'host crashed',
            fix: 'inspect log',
            detail: '',
            log: '/tmp/host.log',
        },
        progress: null,
        starting: false,
        ready: false,
    })
    await flushMicrotasks()

    assert.equal(env.elements.starting.hidden, true)
    assert.equal(env.elements.failure.hidden, false)
    assert.deepEqual(env.invoked, ['start_state'])

    env.elements.retry.click()
    await flushMicrotasks()
    assert.deepEqual(env.invoked, ['start_state', 'retry'])
})

test('app root disables horizontal overscroll back-swipe gesture', () => {
    assert.match(appCss, /html,\s*body\s*\{[^}]*overscroll-behavior-x:\s*none/)
})
