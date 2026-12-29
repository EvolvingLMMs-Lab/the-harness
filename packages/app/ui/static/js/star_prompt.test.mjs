import test from 'node:test'
import assert from 'node:assert/strict'

globalThis.location ??= { search: '', origin: 'http://127.0.0.1' }
globalThis.navigator ??= { language: 'en' }
globalThis.document ??= { documentElement: { lang: 'en' } }

const { setLanguage } = await import('./i18n.js')
setLanguage('en')

const {
    DISMISSED_KEY,
    GITHUB_REPO_URL,
    PROMPTS_BEFORE_ASKING,
    SENT_KEY,
    _resetForTests,
    recordPromptSent,
    showStarPrompt,
    STARRED_KEY,
    star,
    waitForIdle,
} = await import('./star_prompt.js')

function makeStore(initial = {}) {
    const map = new Map(Object.entries(initial))
    return {
        get: (k, fb) => (map.has(k) ? map.get(k) : fb),
        set: (k, v) => { map.set(k, v) },
        raw: map,
    }
}

function makeFakeToast() {
    const calls = []
    const fn = (text, opts = {}) => {
        const state = { text, ...opts, closed: false, updates: [] }
        const handle = {
            state,
            close() {
                if (state.closed) return
                state.closed = true
                if (typeof state.onClose === 'function') state.onClose()
            },
            update(next) {
                Object.assign(state, next)
                state.updates.push(next)
            },
        }
        calls.push(handle)
        return handle
    }
    return { fn, calls }
}

function makeManualClock() {
    let nextId = 1
    const timers = new Map()
    return {
        setTimeoutFn(fn, ms) {
            const id = nextId++
            timers.set(id, { fn, ms })
            return id
        },
        clearTimeoutFn(id) {
            timers.delete(id)
        },
        flushNext() {
            const first = timers.entries().next()
            if (first.done) return false
            const [id, entry] = first.value
            timers.delete(id)
            entry.fn()
            return true
        },
        count: () => timers.size,
    }
}

// A window that is left alone, with what was asked of the host and which pages were opened.
function at(store, over = {}) {
    const toasts = makeFakeToast(), asked = [], opened = []
    return {
        toasts, asked, opened, prefs: store,
        post: async (path, body) => { asked.push([path, body]); return { ok: true, data: { starred: true } } },
        toast: toasts.fn,
        openExternal: (url) => opened.push(url),
        hasModalOpen: () => false,
        hasFocus: () => true,
        inEmbeddedFrame: () => false,
        target: null,
        idleMs: 0,
        ...over,
    }
}

test('it is shown after the sixth message, once the window is left alone, and nothing is asked before the button is pressed', async () => {
    _resetForTests()
    const store = makeStore(), clock = makeManualClock()
    const deps = at(store, { ...clock, idleMs: 10 })
    for (let i = 0; i < PROMPTS_BEFORE_ASKING; i++) assert.equal(await recordPromptSent(deps), false)
    assert.equal(store.get(SENT_KEY, 0), PROMPTS_BEFORE_ASKING)

    const p = recordPromptSent(deps)
    await new Promise((r) => setTimeout(r, 0))
    assert.equal(clock.count(), 1)
    assert.equal(deps.toasts.calls.length, 0)
    clock.flushNext()
    assert.equal(await p, true)
    const { state } = deps.toasts.calls[0]
    assert.equal(state.persistent, true)
    assert.equal(state.iconName, 'star')
    assert.match(state.fix, /gh.*page opens/)
    assert.deepEqual([deps.asked, deps.opened], [[], []])
})

test('the timers of the browser are called as it wants them, by a key and by a click', async (t) => {
    // As in a browser: a timer that is called as a method of something else than the window is refused.
    const { setTimeout: set, clearTimeout: clear } = globalThis
    globalThis.setTimeout = function (...given) { if (this !== undefined && this !== globalThis) throw new TypeError('Illegal invocation'); return set(...given) }
    globalThis.clearTimeout = function (...given) { if (this !== undefined && this !== globalThis) throw new TypeError('Illegal invocation'); return clear(...given) }
    t.after(() => Object.assign(globalThis, { setTimeout: set, clearTimeout: clear }))
    const heard = new Map(), target = { addEventListener: (type, run) => heard.set(type, run), removeEventListener: (type) => heard.delete(type) }
    const idle = waitForIdle({ target, idleMs: 5, hasModalOpen: () => false, hasFocus: () => true, inEmbeddedFrame: () => false })
    for (const type of ['keydown', 'pointerdown', 'wheel']) heard.get(type)()
    await idle
    assert.equal(heard.size, 0)
})

test('where the star cannot be given its page is opened, and the card goes', async () => {
    const store = makeStore(), deps = at(store, { post: async () => ({ ok: true, data: { starred: false } }) })
    const handle = showStarPrompt(deps)
    await handle.state.action.run()
    assert.deepEqual(deps.opened, [GITHUB_REPO_URL])
    assert.equal(handle.state.closed, true)
    assert.deepEqual([store.get(DISMISSED_KEY, false), store.get(STARRED_KEY, false)], [true, false])
})

test('a star that was given is said, and remembered', async () => {
    const store = makeStore(), deps = at(store), handle = showStarPrompt(deps)
    await handle.state.action.run()
    assert.deepEqual(deps.asked, [['/api/app/github_star', { action: 'star' }]])
    assert.deepEqual(deps.opened, [])
    assert.deepEqual([store.get(DISMISSED_KEY, false), store.get(STARRED_KEY, false)], [true, true])
    assert.deepEqual([handle.state.tone, handle.state.persistent, handle.state.timeout, handle.state.action], ['success', false, 5000, null])
})

test('once it was closed it is not shown again', async () => {
    _resetForTests()
    const store = makeStore({ [SENT_KEY]: PROMPTS_BEFORE_ASKING }), deps = at(store)
    assert.equal(await recordPromptSent(deps), true)
    deps.toasts.calls[0].close()
    _resetForTests()
    assert.equal(await recordPromptSent(deps), false)
    assert.deepEqual([deps.toasts.calls.length, deps.asked, deps.opened], [1, [], []])
})

test('it is never shown where nothing can be remembered', async () => {
    _resetForTests()
    const deps = at({ get: (_key, fallback) => fallback, set: () => {} })
    for (let i = 0; i < 2 * PROMPTS_BEFORE_ASKING; i++) assert.equal(await recordPromptSent(deps), false)
    assert.equal(deps.toasts.calls.length, 0)
})

test('the button in Settings does the same', async () => {
    const store = makeStore(), refused = at(store, { post: async () => ({ ok: false, error: 'no' }) }), given = at(store)
    assert.equal(await star(refused), false)
    assert.deepEqual(refused.opened, [GITHUB_REPO_URL])
    assert.equal(await star(given), true)
    assert.deepEqual(given.opened, [])
})
