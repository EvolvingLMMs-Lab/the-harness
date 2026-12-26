import test from 'node:test'
import assert from 'node:assert/strict'

globalThis.location ??= { search: '', origin: 'http://127.0.0.1' }
globalThis.navigator ??= { language: 'en' }
globalThis.document ??= { documentElement: { lang: 'en' } }

const { setLanguage } = await import('./i18n.js')

const {
    DISMISSED_KEY,
    GITHUB_REPO_URL,
    PROMPTS_BEFORE_ASKING,
    SENT_KEY,
    _resetForTests,
    recordPromptSent,
    showStarPrompt,
    starRepositoryOrOpen,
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

test('does not prompt during first 5 sent messages, triggers on 6th after idle', async () => {
    _resetForTests()
    const store = makeStore()
    const toasts = makeFakeToast()
    const clock = makeManualClock()
    const deps = {
        prefs: store,
        get: async () => ({ available: true, starred: false }),
        post: async () => ({ ok: true, data: { starred: true } }),
        toast: toasts.fn,
        openExternal: () => {},
        hasModalOpen: () => false,
        hasFocus: () => true,
        inEmbeddedFrame: () => false,
        target: null,
        setTimeoutFn: clock.setTimeoutFn,
        clearTimeoutFn: clock.clearTimeoutFn,
        idleMs: 10,
    }

    for (let i = 0; i < PROMPTS_BEFORE_ASKING; i++) {
        const shown = await recordPromptSent(deps)
        assert.equal(shown, false)
        assert.equal(toasts.calls.length, 0)
    }
    assert.equal(store.get(SENT_KEY, 0), PROMPTS_BEFORE_ASKING)

    const p = recordPromptSent(deps)
    await new Promise((r) => setTimeout(r, 0))
    assert.equal(clock.count(), 1)
    assert.equal(toasts.calls.length, 0)
    clock.flushNext()
    const shown = await p
    assert.equal(shown, true)
    assert.equal(toasts.calls.length, 1)
    assert.equal(toasts.calls[0].state.persistent, true)
    assert.equal(toasts.calls[0].state.iconName, 'star')
})

test('silently marks dismissed when local gh account already starred the repo', async () => {
    _resetForTests()
    const store = makeStore({ [SENT_KEY]: PROMPTS_BEFORE_ASKING })
    const toasts = makeFakeToast()
    const shown = await recordPromptSent({
        prefs: store,
        get: async () => ({ available: true, starred: true }),
        toast: toasts.fn,
        hasModalOpen: () => false,
        hasFocus: () => true,
        inEmbeddedFrame: () => false,
        target: null,
        idleMs: 0,
    })
    assert.equal(shown, false)
    assert.equal(toasts.calls.length, 0)
    assert.equal(store.get(DISMISSED_KEY, false), true)
})

test('still prompts when gh is unavailable and falls back to external browser on click', async () => {
    _resetForTests()
    const store = makeStore({ [SENT_KEY]: PROMPTS_BEFORE_ASKING })
    const toasts = makeFakeToast()
    const opened = []
    const shown = await recordPromptSent({
        prefs: store,
        get: async () => ({ available: false, starred: false }),
        toast: toasts.fn,
        openExternal: (url) => opened.push(url),
        hasModalOpen: () => false,
        hasFocus: () => true,
        inEmbeddedFrame: () => false,
        target: null,
        idleMs: 0,
    })
    assert.equal(shown, true)
    assert.equal(toasts.calls.length, 1)

    await toasts.calls[0].state.action.run()
    assert.deepEqual(opened, [GITHUB_REPO_URL])
    assert.equal(store.get(DISMISSED_KEY, false), true)
    assert.equal(toasts.calls[0].state.closed, true)
})

test('in-place star updates toast to thanks state and persists dismissal', async () => {
    _resetForTests()
    const store = makeStore()
    const toasts = makeFakeToast()
    const opened = []
    const handle = showStarPrompt({
        available: true,
        prefs: store,
        post: async () => ({ ok: true, data: { starred: true } }),
        toast: toasts.fn,
        openExternal: (url) => opened.push(url),
    })

    await handle.state.action.run()
    await new Promise((r) => setTimeout(r, 0))
    assert.equal(opened.length, 0)
    assert.equal(store.get(DISMISSED_KEY, false), true)
    assert.equal(handle.state.tone, 'success')
    assert.equal(handle.state.persistent, false)
    assert.equal(handle.state.timeout, 5000)
    assert.equal(handle.state.action, null)
})

test('dismiss button marks dismissed and prevents future prompts', async () => {
    _resetForTests()
    const store = makeStore()
    const toasts = makeFakeToast()
    const handle = showStarPrompt({
        available: false,
        prefs: store,
        toast: toasts.fn,
        openExternal: () => {},
    })
    handle.state.secondaryAction.run()
    assert.equal(handle.state.closed, true)
    assert.equal(store.get(DISMISSED_KEY, false), true)

    _resetForTests()
    const shownAgain = await recordPromptSent({
        prefs: store,
        get: async () => ({ available: false, starred: false }),
        toast: toasts.fn,
        hasModalOpen: () => false,
        hasFocus: () => true,
        inEmbeddedFrame: () => false,
        target: null,
        idleMs: 0,
    })
    assert.equal(shownAgain, false)
})

test('starRepositoryOrOpen opens external URL when POST fails', async () => {
    const store = makeStore()
    const opened = []
    const res = await starRepositoryOrOpen({
        prefs: store,
        post: async () => ({ ok: true, data: { starred: false } }),
        openExternal: (url) => opened.push(url),
    })
    assert.equal(res.starred, false)
    assert.equal(res.openedExternal, true)
    assert.deepEqual(opened, [GITHUB_REPO_URL])
    assert.equal(store.get(DISMISSED_KEY, false), true)
})
