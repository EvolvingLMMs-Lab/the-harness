// A5.4 Global Overlays unit tests:
// - update.js 4-state classification, moreMenuItem(), menuItem() badge compatibility, concurrent check & retry
// - ui.js focus-mode notification silencing & sound gating while badges and active feedback keep working
// - rail.js + palette.js + ui.js multi-layer Escape stack, pointerdown guard, Tab focus trap & focus restoration
// - palette.js runUnifiedSearch() direct-message onReveal() targeting
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

function parseTagAttrs(raw) {
    const attrs = {}
    for (const m of raw.matchAll(/([a-zA-Z0-9_-]+)(?:="([^"]*)")?/g)) {
        attrs[m[1]] = m[2] === undefined ? '' : m[2]
    }
    return attrs
}

class FakeElement {
    constructor(tag, attrs = {}) {
        this.tagName = String(tag).toUpperCase()
        this.attrs = { ...attrs }
        this.dataset = {}
        this.children = []
        this.parentNode = null
        this.style = {}
        this.listeners = new Map()
        this._text = ''
        this._html = ''
        this.value = attrs.value || ''
        this.type = attrs.type || ''
        this.hidden = 'hidden' in attrs
        this.disabled = 'disabled' in attrs
        this.tabIndex = attrs.tabindex !== undefined ? Number(attrs.tabindex) : (['BUTTON', 'INPUT', 'SELECT', 'TEXTAREA', 'A'].includes(this.tagName) ? 0 : -1)
        this.offsetWidth = 180
        this.offsetHeight = 140
        this.scrollTop = 0
        this.onclick = null
        this.oninput = null
        this.onerror = null
        for (const [k, v] of Object.entries(attrs)) {
            if (k.startsWith('data-')) {
                const camel = k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())
                this.dataset[camel] = v
            }
        }
    }
    get firstElementChild() { return this.children.find(c => c instanceof FakeElement) || null }
    get parentElement() { return this.parentNode }
    get className() { return this.attrs.class || '' }
    set className(v) { this.attrs.class = String(v || '') }
    get classList() {
        const self = this
        return {
            contains: (c) => self.className.split(/\s+/).includes(c),
            add: (...cls) => {
                const cur = new Set(self.className.split(/\s+/).filter(Boolean))
                cls.forEach(c => cur.add(c))
                self.className = [...cur].join(' ')
            },
            remove: (...cls) => {
                const rm = new Set(cls)
                self.className = self.className.split(/\s+/).filter(x => x && !rm.has(x)).join(' ')
            },
            toggle: (c, force) => {
                const cur = new Set(self.className.split(/\s+/).filter(Boolean))
                const on = force === undefined ? !cur.has(c) : !!force
                if (on) cur.add(c); else cur.delete(c)
                self.className = [...cur].join(' ')
                return on
            },
        }
    }
    get textContent() {
        if (this.children.length) return this.children.map(c => c.textContent).join('')
        return this._text
    }
    set textContent(v) {
        this.children = []
        this._html = ''
        this._text = String(v ?? '')
    }
    get innerHTML() { return this._html }
    set innerHTML(html) {
        this._html = String(html || '')
        this._text = ''
        this.children = parseHtmlFragment(this._html, this)
    }
    setAttribute(k, v) {
        this.attrs[k] = String(v)
        if (k === 'tabindex') this.tabIndex = Number(v)
        if (k.startsWith('data-')) {
            const camel = k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())
            this.dataset[camel] = String(v)
        }
    }
    getAttribute(k) { return k in this.attrs ? this.attrs[k] : null }
    removeAttribute(k) { delete this.attrs[k] }
    hasAttribute(k) { return k in this.attrs }
    append(...nodes) {
        for (const n of nodes) {
            if (!n) continue
            n.parentNode = this
            this.children.push(n)
        }
    }
    prepend(...nodes) {
        for (const n of [...nodes].reverse()) {
            if (!n) continue
            n.parentNode = this
            this.children.unshift(n)
        }
    }
    remove() {
        if (!this.parentNode) return
        const idx = this.parentNode.children.indexOf(this)
        if (idx >= 0) this.parentNode.children.splice(idx, 1)
        this.parentNode = null
    }
    focus() { globalThis.document.activeElement = this }
    scrollIntoView() {}
    getBoundingClientRect() { return { left: 10, right: 60, top: 20, bottom: 52, width: 50, height: 32 } }
    addEventListener(type, fn) {
        if (!this.listeners.has(type)) this.listeners.set(type, [])
        this.listeners.get(type).push(fn)
    }
    removeEventListener(type, fn) {
        const list = this.listeners.get(type)
        if (!list) return
        const idx = list.indexOf(fn)
        if (idx >= 0) list.splice(idx, 1)
    }
    contains(target) {
        if (target === this) return true
        return this.children.some(c => typeof c.contains === 'function' && c.contains(target))
    }
    closest(sel) {
        let cur = this
        while (cur) {
            if (matchesSelectorList(cur, sel)) return cur
            cur = cur.parentNode
        }
        return null
    }
    querySelectorAll(selector) {
        const groups = selector.split(',').map(s => s.trim()).filter(Boolean)
        const results = []
        const seen = new Set()
        const walk = (node) => {
            for (const child of node.children) {
                if (child instanceof FakeElement) {
                    for (const grp of groups) {
                        const directScope = grp.startsWith(':scope >')
                        if (directScope) {
                            const sub = grp.slice(':scope >'.length).trim()
                            if (child.parentNode === this && matchesSimple(child, sub) && !seen.has(child)) {
                                seen.add(child)
                                results.push(child)
                            }
                        } else {
                            const parts = grp.split(/\s+/)
                            if (matchesDescendant(child, parts, this) && !seen.has(child)) {
                                seen.add(child)
                                results.push(child)
                            }
                        }
                    }
                    walk(child)
                }
            }
        }
        walk(this)
        return results
    }
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null }
}

class FakeText {
    constructor(text) { this.textContent = text; this.parentNode = null }
    contains() { return false }
}

function matchesSelectorList(el, sel) {
    return sel.split(',').some(part => matchesSimple(el, part.trim()))
}

function matchesSimple(el, sel) {
    if (!(el instanceof FakeElement)) return false
    const clean = sel.replace(/:not\(([^)]+)\)/g, (_, inner) => {
        if (matchesSimple(el, inner.trim())) return '__FAIL__'
        return ''
    })
    if (clean.includes('__FAIL__')) return false
    const tokens = clean.match(/(\.[a-zA-Z0-9_-]+|\[[^\]]+\]|#[a-zA-Z0-9_-]+|[a-zA-Z0-9_-]+)/g) || []
    for (const tok of tokens) {
        if (tok.startsWith('.')) {
            if (!el.className.split(/\s+/).includes(tok.slice(1))) return false
        } else if (tok.startsWith('#')) {
            if (el.attrs.id !== tok.slice(1)) return false
        } else if (tok.startsWith('[')) {
            const m = tok.match(/^\[([^=\]]+)(?:="([^"]*)")?\]$/)
            if (!m) return false
            const [, attr, expected] = m
            if (attr === 'disabled') {
                if (!el.disabled && !(attr in el.attrs)) return false
            } else {
                if (!(attr in el.attrs)) return false
                if (expected !== undefined && el.attrs[attr] !== expected) return false
            }
        } else {
            if (el.tagName !== tok.toUpperCase()) return false
        }
    }
    return tokens.length > 0
}

function matchesDescendant(el, parts, stopAt) {
    if (!matchesSimple(el, parts[parts.length - 1])) return false
    let idx = parts.length - 2
    let cur = el.parentNode
    while (idx >= 0 && cur && cur !== stopAt) {
        if (matchesSimple(cur, parts[idx])) idx--
        cur = cur.parentNode
    }
    return idx < 0
}

const VOID_TAGS = new Set(['img', 'br', 'hr', 'input', 'line', 'path', 'rect'])
function parseHtmlFragment(html, root) {
    const stack = [root]
    const topChildren = []
    const tokenRe = /<(\/)?([a-zA-Z0-9-]+)([^>]*)>|([^<]+)/g
    let m
    while ((m = tokenRe.exec(html))) {
        if (m[4] !== undefined) {
            if (m[4]) {
                const tn = new FakeText(m[4])
                const parent = stack[stack.length - 1]
                tn.parentNode = parent
                if (parent === root) topChildren.push(tn)
                else parent.children.push(tn)
            }
            continue
        }
        const isClose = Boolean(m[1])
        const tag = m[2].toLowerCase()
        const rawAttrs = m[3] || ''
        const selfClose = rawAttrs.trim().endsWith('/') || VOID_TAGS.has(tag)
        if (isClose) {
            while (stack.length > 1 && stack[stack.length - 1].tagName !== tag.toUpperCase()) stack.pop()
            if (stack.length > 1) stack.pop()
            continue
        }
        const attrs = parseTagAttrs(rawAttrs.replace(/\/\s*$/, ''))
        const node = new FakeElement(tag, attrs)
        const parent = stack[stack.length - 1]
        node.parentNode = parent
        if (parent === root) topChildren.push(node)
        else parent.children.push(node)
        if (!selfClose) stack.push(node)
    }
    return topChildren
}

function setupEnv(lang = 'zh', theme = 'dark') {
    const docListeners = []
    const winListeners = []
    const body = new FakeElement('body')
    const appBody = new FakeElement('div', { class: 'app-body' })
    const pgLayer = new FakeElement('div', { class: 'pg-layer' })
    body.append(appBody, pgLayer)

    const register = (bucket, type, fn, opts) => {
        const entry = { type, fn, opts }
        bucket.push(entry)
        if (opts && typeof opts === 'object' && opts.signal) {
            opts.signal.addEventListener('abort', () => {
                const idx = bucket.indexOf(entry)
                if (idx >= 0) bucket.splice(idx, 1)
            }, { once: true })
        }
    }
    const unregister = (bucket, type, fn) => {
        const idx = bucket.findIndex(e => e.type === type && e.fn === fn)
        if (idx >= 0) bucket.splice(idx, 1)
    }

    const doc = {
        documentElement: { lang, dataset: { theme } },
        body,
        activeElement: body,
        createElement: (tag) => new FakeElement(tag),
        addEventListener: (type, fn, opts) => register(docListeners, type, fn, opts),
        removeEventListener: (type, fn) => unregister(docListeners, type, fn),
        contains: (node) => body.contains(node),
        querySelector: (s) => body.querySelector(s),
        querySelectorAll: (s) => body.querySelectorAll(s),
    }
    globalThis.document = doc
    globalThis.innerWidth = 1440
    globalThis.innerHeight = 900
    globalThis.window = {
        addEventListener: (type, fn, opts) => register(winListeners, type, fn, opts),
        removeEventListener: (type, fn) => unregister(winListeners, type, fn),
    }
    globalThis.addEventListener = globalThis.window.addEventListener
    globalThis.removeEventListener = globalThis.window.removeEventListener
    globalThis.location = { search: '', origin: 'http://localhost' }
    Object.defineProperty(globalThis, 'navigator', { value: { language: lang }, configurable: true })
    globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} }

    const dispatch = (bucket, type, event) => {
        const evt = {
            preventDefault() { this.defaultPrevented = true },
            stopPropagation() { this.propagationStopped = true },
            defaultPrevented: false,
            propagationStopped: false,
            ...event,
        }
        for (const item of [...bucket]) {
            if (item.type === type) item.fn(evt)
        }
        return evt
    }
    return {
        doc,
        body,
        appBody,
        pgLayer,
        dispatchDoc: (type, e) => dispatch(docListeners, type, e),
        dispatchWin: (type, e) => dispatch(winListeners, type, e),
    }
}

setupEnv('zh', 'dark')
const { setLanguage } = await import('./i18n.js')
const {
    toast,
    setNotificationMuted,
    isNotificationMuted,
    shouldSilenceNotification,
    playNotificationSound,
    menu,
    menuOpen,
    closeMenu,
    dialog,
    dialogOpen,
    closeDialog,
} = await import('./ui.js')
const {
    classifyUpdateState,
    moreMenuItem,
    menuItem,
    check,
    __setUpdateStateForTest,
} = await import('./update.js')
const {
    openPalette,
    closePalette,
    paletteOpen,
    openShortcuts,
    runUnifiedSearch,
} = await import('./palette.js')
const keys = await import('./keys.js')
const { mountRail } = await import('./rail.js')

function makeApp(overrides = {}) {
    return {
        view: 'messages',
        section: null,
        chat: 'main',
        me: {
            participant_id: 'p_owner',
            display_name: 'Owner',
            avatar: { kind: 'initials', url: null },
            presence: { status: 'online', delivery_mode: 'normal', updated_at: 100 },
            permissions: ['profile.self', 'approval.decide', 'settings.global.write'],
        },
        focusMuted: false,
        identities: [{ id: 'partner-a', name: 'Alpha', moved: false }],
        values: { general: { notifications: true, theme: 'dark' } },
        hasPermission(perm) {
            return Array.isArray(this.me?.permissions) ? this.me.permissions.includes(perm) : false
        },
        saveSetting: async () => ({ ok: true, status: 200, data: {} }),
        refreshList: async () => {},
        ...overrides,
    }
}

test('A5.4 update.js: classifyUpdateState & moreMenuItem distinguish 4 states and keep menuItem badge compatibility', () => {
    setupEnv('zh', 'dark')
    setLanguage('zh')
    const app = makeApp()

    // 1. checking (disabled)
    __setUpdateStateForTest({ state: { installer: 'desktop', shell: { phase: 'checking' } } })
    assert.equal(classifyUpdateState().status, 'checking')
    const checkingItem = moreMenuItem(app)
    assert.equal(checkingItem.disabled, true)
    assert.match(checkingItem.label, /检查/)
    assert.equal(menuItem(app), null, 'menuItem must be null while checking')

    // 2. latest
    __setUpdateStateForTest({ state: { installer: 'desktop', shell: { phase: 'latest', version: '2.0.0' } } })
    assert.equal(classifyUpdateState().status, 'latest')
    const latestItem = moreMenuItem(app)
    assert.equal(latestItem.disabled, undefined)
    assert.equal(latestItem.right, '已是最新')
    assert.equal(menuItem(app), null, 'menuItem must be null when up to date')

    // 3a. available (desktop ready)
    __setUpdateStateForTest({ state: { installer: 'desktop', shell: { phase: 'ready', version: '2.1.0' } } })
    const readyInfo = classifyUpdateState()
    assert.equal(readyInfo.status, 'available')
    assert.equal(readyInfo.ready, true)
    const readyItem = moreMenuItem(app)
    assert.match(readyItem.label, /重启以更新到 2\.1\.0/)
    assert.ok(menuItem(app), 'menuItem must be truthy when ready')

    // 3b. available (pip.newer)
    __setUpdateStateForTest({ state: { installer: 'pip', pip: { newer: true, version: '2.2.0' } } })
    const pipInfo = classifyUpdateState()
    assert.equal(pipInfo.status, 'available')
    assert.equal(pipInfo.installer, 'pip')
    const pipItem = moreMenuItem(app)
    assert.match(pipItem.label, /2\.2\.0/)
    assert.ok(menuItem(app), 'menuItem must be truthy when pip has newer version')

    // 4. error (retry)
    __setUpdateStateForTest({ state: { installer: 'desktop', shell: { phase: 'error', error: 'network down' } } })
    assert.equal(classifyUpdateState().status, 'error')
    const errItem = moreMenuItem(app)
    assert.equal(errItem.right, '重试')
    assert.equal(menuItem(app), null, 'menuItem must be null on error')

    // idle
    __setUpdateStateForTest({ state: null })
    assert.equal(classifyUpdateState().status, 'idle')
    assert.equal(menuItem(app), null)
})

test('A5.4 update.js: check({ notify: true }) deduplicates concurrent requests and recovers via Retry action', async () => {
    const { body } = setupEnv('zh', 'dark')
    setLanguage('zh')
    __setUpdateStateForTest({ state: null })

    let railSynced = 0
    const app = makeApp({
        shell: { syncApprovals: () => { railSynced++ } },
    })
    app.syncRail = () => app.shell?.syncApprovals?.()

    let postCalls = 0
    let resolveFirst = null
    const postFn = () => {
        postCalls++
        if (postCalls === 1) {
            return new Promise((resolve) => { resolveFirst = resolve })
        }
        return Promise.resolve({
            ok: true,
            data: { installer: 'desktop', shell: { phase: 'ready', version: '2.3.0' } },
        })
    }

    // Two concurrent calls should issue only ONE network POST
    const p1 = check(app, { notify: true, postFn })
    const p2 = check(app, { notify: true, postFn })
    assert.equal(postCalls, 1)
    assert.equal(moreMenuItem(app).disabled, true)

    // First attempt fails -> error toast with Retry button
    resolveFirst({ ok: false, error: '网络不可达' })
    await Promise.all([p1, p2])
    assert.equal(classifyUpdateState().status, 'error')
    const retryBtn = body.querySelector('.toast.error .ta')
    assert.ok(retryBtn, 'failed check must display a Retry action button')
    assert.equal(retryBtn.textContent, '重试')

    // Clicking Retry recovers cleanly and syncs rail badge
    const beforeSync = railSynced
    await retryBtn.onclick()
    assert.equal(postCalls, 2)
    assert.equal(classifyUpdateState().status, 'available')
    assert.ok(railSynced > beforeSync, 'successful check must call app.syncRail -> syncApprovals')
    assert.ok(menuItem(app), 'red dot indicator should be truthy after update becomes ready')
    __setUpdateStateForTest({ state: null })
})

test('A5.4 ui.js + rail.js: Focus mode silences passive notifications and sound while preserving badges and active feedback', async () => {
    const { body, appBody } = setupEnv('zh', 'dark')
    setLanguage('zh')
    setNotificationMuted(false)

    let openedMenu = null
    const app = makeApp()
    const rail = mountRail(app, appBody, () => {}, () => {}, {
        approvals: async () => ({ approvals: [] }),
        updateMe: async (payload) => ({
            ok: true,
            status: 200,
            data: { ...app.me, presence: { ...payload.presence, updated_at: 200 } },
        }),
        menu: (_anchor, items) => { openedMenu = items },
        debounceMs: 0,
    })

    // Focus menu item includes subtitle explaining alert silencing + unread retention
    appBody.querySelector('.rail-me').onclick()
    const focusItem = openedMenu.find(i => i.label === '专注中')
    assert.ok(focusItem)
    assert.equal(focusItem.sub, '静默提醒，保留未读')

    // Switch to Focus -> mutes passive notifications & sound
    await focusItem.run()
    assert.equal(app.focusMuted, true)
    assert.equal(isNotificationMuted(), true)
    assert.equal(shouldSilenceNotification({ incoming: true }), true)
    assert.equal(shouldSilenceNotification({ kind: 'notification' }), true)
    assert.equal(shouldSilenceNotification({ incoming: true, error: true }), false)

    // Passive incoming notification toast is silenced
    assert.equal(toast('新消息', { incoming: true }), null)
    assert.equal(toast('新审批', { kind: 'notification' }), null)

    // Sound is gated while muted
    let soundPlayed = 0
    assert.equal(playNotificationSound(() => { soundPlayed++ }), false)
    assert.equal(soundPlayed, 0)

    // Active user feedback & error toasts still display
    const saved = toast('已保存')
    assert.ok(saved)
    const err = toast('失败', { error: true, incoming: true })
    assert.ok(err)
    saved.close()
    err.close()

    // Unread badges continue accumulating during Focus
    rail.badge('messages', 3)
    rail.badge('inbox', 2)
    rail.badge('moments', 1)
    assert.equal(appBody.querySelector('[data-rail-page="messages"] .rail-badge').textContent, '3')
    assert.equal(appBody.querySelector('.rail-inbox .rail-badge').textContent, '2')
    assert.ok(appBody.querySelector('[data-rail-page="moments"] .rail-dot'))

    // Switch back to Online -> unmutes notifications & sound
    appBody.querySelector('.rail-me').onclick()
    await openedMenu.find(i => i.label === '在线').run()
    assert.equal(isNotificationMuted(), false)
    const liveNotif = toast('新消息到达', { incoming: true })
    assert.ok(liveNotif)
    liveNotif.close()
    assert.equal(playNotificationSound(() => { soundPlayed++ }), true)
    assert.equal(soundPlayed, 1)

    rail.dispose()
    assert.ok(body)
})

test('A5.4 overlays: layered Escape closes top overlay first, pointerdown respects top layer, and Tab traps focus inside .rail-requests', async () => {
    const { doc, body, appBody, dispatchDoc, dispatchWin } = setupEnv('zh', 'dark')
    setLanguage('zh')
    closeMenu()
    closePalette()
    closeDialog()

    const app = makeApp()
    const jumpCalls = []
    const rail = mountRail(app, appBody, () => {}, (id, chat) => jumpCalls.push({ id, chat }), {
        approvals: async () => ({
            approvals: [{
                approval_id: 'apr_1',
                requester_id: 'partner-a',
                object_kind: 'terminal',
                object_id: 't1',
                action: 'exec',
                scope_summary: 'run tests',
                request_payload: { identity: 'partner-a', chat: 'work-1' },
                status: 'pending',
            }],
        }),
        debounceMs: 0,
    })
    await rail.refreshApprovals()

    // Register exact app.js Escape priority order (10 -> 15 -> 20 -> 30)
    const unsubs = [
        keys.onEscape(10, () => closeMenu(true)),
        keys.onEscape(15, () => Boolean(rail.close(true))),
        keys.onEscape(20, closePalette),
        keys.onEscape(30, closeDialog),
    ]

    try {
        const inboxTrigger = appBody.querySelector('.rail-inbox')

        // 1) Open .rail-requests, then open Palette on top
        rail.inbox()
        await Promise.resolve()
        const panel = appBody.querySelector('.rail-requests')
        assert.ok(panel)
        const allowBtn = panel.querySelector('[data-allow]')
        allowBtn.focus()

        openPalette([{ title: '消息', run() {} }])
        assert.equal(paletteOpen(), true)

        // Clicking inside palette (outside .rail-requests) must NOT close .rail-requests
        dispatchDoc('pointerdown', { target: body.querySelector('.pal-layer input') })
        assert.ok(appBody.querySelector('.rail-requests'), 'pointerdown while palette is open must not force-close .rail-requests')

        // First Escape closes ONLY palette; .rail-requests stays open and focus returns inside it
        assert.equal(keys.triggerEscape(), true)
        assert.equal(paletteOpen(), false)
        assert.ok(appBody.querySelector('.rail-requests'), 'first Esc must leave .rail-requests open')
        assert.equal(doc.activeElement, allowBtn, 'focus must return inside .rail-requests')

        // Second Escape closes .rail-requests and returns focus to .rail-inbox
        assert.equal(keys.triggerEscape(), true)
        assert.equal(appBody.querySelector('.rail-requests'), null)
        assert.equal(doc.activeElement, inboxTrigger)

        // 2) Open .rail-requests, then open Dialog (Shortcuts) on top
        rail.inbox()
        await Promise.resolve()
        const panel2 = appBody.querySelector('.rail-requests')
        const denyBtn = panel2.querySelector('[data-deny]')
        denyBtn.focus()

        openShortcuts()
        assert.equal(dialogOpen(), true)

        // Clicking inside dialog must NOT close .rail-requests
        dispatchDoc('pointerdown', { target: body.querySelector('.pg-layer .dlg') })
        assert.ok(appBody.querySelector('.rail-requests'))

        // First Escape closes ONLY dialog; second closes .rail-requests and refocuses .rail-inbox
        assert.equal(keys.triggerEscape(), true)
        assert.equal(dialogOpen(), false)
        assert.ok(appBody.querySelector('.rail-requests'))
        assert.equal(doc.activeElement, denyBtn)

        assert.equal(keys.triggerEscape(), true)
        assert.equal(appBody.querySelector('.rail-requests'), null)
        assert.equal(doc.activeElement, inboxTrigger)

        // 3) Tab / Shift+Tab focus trap inside .rail-requests
        rail.inbox()
        await Promise.resolve()
        const panel3 = appBody.querySelector('.rail-requests')
        const buttons = panel3.querySelectorAll('button')
        assert.equal(buttons.length, 3, 'jump + deny + allow buttons')

        // Tab from panel moves to first button
        panel3.focus()
        const tabFromPanel = dispatchWin('keydown', { key: 'Tab', shiftKey: false })
        assert.equal(tabFromPanel.defaultPrevented, true)
        assert.equal(doc.activeElement, buttons[0])

        // Shift+Tab from first button wraps to last button
        const shiftTabWrap = dispatchWin('keydown', { key: 'Tab', shiftKey: true })
        assert.equal(shiftTabWrap.defaultPrevented, true)
        assert.equal(doc.activeElement, buttons[buttons.length - 1])

        // Tab from last button wraps back to first button
        const tabWrap = dispatchWin('keydown', { key: 'Tab', shiftKey: false })
        assert.equal(tabWrap.defaultPrevented, true)
        assert.equal(doc.activeElement, buttons[0])

        // Clicking data-jump force-closes .rail-requests and navigates
        await panel3.querySelector('section').onclick({ target: buttons[0] })
        assert.equal(appBody.querySelector('.rail-requests'), null)
        assert.deepEqual(jumpCalls, [{ id: 'partner-a', chat: 'work-1' }])

        // 4) Opening Palette or Dialog while More menu is open closes menu first and returns focus to .rail-more
        const moreBtn = appBody.querySelector('.rail-more')
        menu(moreBtn, [{ label: '全局搜索', run() {} }], { side: 'top' })
        assert.equal(menuOpen(), true)
        openPalette([{ title: '日历', run() {} }])
        assert.equal(menuOpen(), false)
        assert.equal(paletteOpen(), true)
        assert.equal(closePalette(), true)
        assert.equal(doc.activeElement, moreBtn, 'closing palette opened over menu must refocus .rail-more')

        menu(moreBtn, [{ label: '快捷键', run() {} }], { side: 'top' })
        assert.equal(menuOpen(), true)
        dialog('<h5>Test</h5><button type="button" class="btn" data-dismiss>OK</button>')
        assert.equal(menuOpen(), false)
        assert.equal(dialogOpen(), true)
        assert.equal(closeDialog(), true)
        assert.equal(doc.activeElement, moreBtn, 'closing dialog opened over menu must refocus .rail-more')
    } finally {
        for (const off of unsubs) off()
        rail.dispose()
    }
})

test('A5.4 rail.js: empty .rail-requests traps Tab on the panel itself without escaping', async () => {
    const { doc, appBody, dispatchWin } = setupEnv('zh', 'dark')
    setLanguage('zh')
    const app = makeApp()
    const rail = mountRail(app, appBody, () => {}, () => {}, {
        approvals: async () => ({ approvals: [] }),
        debounceMs: 0,
    })
    await rail.refreshApprovals()
    rail.inbox()
    await Promise.resolve()
    const panel = appBody.querySelector('.rail-requests')
    assert.ok(panel)
    const tabEvt = dispatchWin('keydown', { key: 'Tab', shiftKey: false })
    assert.equal(tabEvt.defaultPrevented, true)
    assert.equal(doc.activeElement, panel)
    rail.dispose()
})

test('A5.4 palette.js: runUnifiedSearch routes unified DM message hits to onReveal with thread_id + id', async () => {
    const revealed = []
    const openedDirect = []
    const rows = await runUnifiedSearch('hello', {
        searchApi: async () => ({
            threads: [{ thread_id: 'th_dm_alpha', thread_type: 'dm', legacy_partner_id: 'partner-a', legacy_chat_id: 'main' }],
            messages: [{ thread_id: 'th_dm_alpha', msg_id: 'msg_99', sender_id: 'partner-a', text: 'hello world', created_at: 1700000000 }],
        }),
        identities: [{ id: 'partner-a', name: 'Alpha' }],
        onReveal: (hit) => revealed.push(hit),
        onOpenDirect: (peer) => openedDirect.push(peer),
    })

    const msgRow = rows.find(r => r.title === 'hello world')
    assert.ok(msgRow, 'DM message hit must be returned')
    await msgRow.run()
    assert.deepEqual(revealed, [{ thread_id: 'th_dm_alpha', id: 'msg_99', identity: 'partner-a' }])
    assert.deepEqual(openedDirect, [])

    // Falls back to onOpenDirect when onReveal is absent
    const fallbackRows = await runUnifiedSearch('hello', {
        searchApi: async () => ({
            threads: [{ thread_id: 'th_dm_alpha', thread_type: 'dm', legacy_partner_id: 'partner-a', legacy_chat_id: 'main' }],
            messages: [{ thread_id: 'th_dm_alpha', msg_id: 'msg_99', sender_id: 'partner-a', text: 'hello world', created_at: 1700000000 }],
        }),
        identities: [{ id: 'partner-a', name: 'Alpha' }],
        onOpenDirect: (peer) => openedDirect.push(peer),
    })
    await fallbackRows.find(r => r.title === 'hello world').run()
    assert.deepEqual(openedDirect, ['partner-a'])
})

test('A5.4 static wiring guards: z-index ordering, app.syncRail forwarding, and startup focusMuted sync', () => {
    const css = readFileSync(new URL('../unified_shell.css', import.meta.url), 'utf8')
    assert.match(css, /\.rail-requests\s*\{[\s\S]*?z-index:\s*calc\(var\(--z-palette,\s*40\)\s*-\s*2\)/)
    assert.match(css, /\.rail-requests\s*\{[\s\S]*?max-width:\s*calc\(100vw\s*-\s*76px\)/)

    const appSrc = readFileSync(new URL('./app.js', import.meta.url), 'utf8')
    assert.match(appSrc, /app\.syncRail\s*=\s*\(\)\s*=>\s*app\.shell\?\.syncApprovals\?\.\(\)/)
    assert.match(appSrc, /setNotificationMuted\(app\.focusMuted\)/)
})
