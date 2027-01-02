// A2.1 Rail unit tests: /api/me presence, /api/approvals inbox, SSE events, permissions, and copy.
import { test } from 'node:test'
import assert from 'node:assert/strict'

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
        this._text = ''
        this._html = ''
        this.disabled = 'disabled' in attrs
        this.onclick = null
        this.onerror = null
        for (const [k, v] of Object.entries(attrs)) {
            if (k.startsWith('data-')) {
                const camel = k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())
                this.dataset[camel] = v
            }
        }
    }
    get className() { return this.attrs.class || '' }
    set className(v) { this.attrs.class = String(v || '') }
    get classList() {
        const self = this
        return {
            contains: (c) => self.className.split(/\s+/).includes(c),
            add: (c) => { if (!this.contains(c)) self.className = `${self.className} ${c}`.trim() },
            remove: (c) => { self.className = self.className.split(/\s+/).filter(x => x && x !== c).join(' ') },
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
        if (k.startsWith('data-')) {
            const camel = k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())
            this.dataset[camel] = String(v)
        }
    }
    getAttribute(k) { return k in this.attrs ? this.attrs[k] : null }
    hasAttribute(k) { return k in this.attrs }
    append(...nodes) {
        for (const n of nodes) {
            if (!n) continue
            n.parentNode = this
            this.children.push(n)
        }
    }
    prepend(...nodes) {
        for (const n of nodes.reverse()) {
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
    focus() {}
    contains(target) {
        if (target === this) return true
        return this.children.some(c => typeof c.contains === 'function' && c.contains(target))
    }
    closest(sel) {
        let cur = this
        while (cur) {
            if (matchesSimple(cur, sel)) return cur
            cur = cur.parentNode
        }
        return null
    }
    querySelectorAll(selector) {
        const parts = selector.trim().split(/\s+/)
        const results = []
        const walk = (node) => {
            for (const child of node.children) {
                if (child instanceof FakeElement) {
                    if (matchesDescendant(child, parts, this)) results.push(child)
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

function matchesSimple(el, sel) {
    if (!(el instanceof FakeElement)) return false
    const tokens = sel.match(/(\.[a-zA-Z0-9_-]+|\[[^\]]+\]|[a-zA-Z0-9_-]+)/g) || []
    for (const tok of tokens) {
        if (tok.startsWith('.')) {
            if (!el.className.split(/\s+/).includes(tok.slice(1))) return false
        } else if (tok.startsWith('[')) {
            const m = tok.match(/^\[([^=\]]+)(?:="([^"]*)")?\]$/)
            if (!m) return false
            const [, attr, expected] = m
            if (!(attr in el.attrs)) return false
            if (expected !== undefined && el.attrs[attr] !== expected) return false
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
            const text = m[4]
            if (text) {
                const tn = new FakeText(text)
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

function installDom(lang = 'zh', theme = 'dark') {
    const listeners = []
    const doc = {
        documentElement: { lang, dataset: { theme } },
        createElement: (tag) => new FakeElement(tag),
        addEventListener: (type, fn, opts) => {
            listeners.push({ type, fn, opts })
        },
        querySelector: () => null,
        querySelectorAll: () => [],
    }
    globalThis.document = doc
    globalThis.window = {
        addEventListener: () => {},
        removeEventListener: () => {},
    }
    globalThis.location = { search: '', origin: 'http://localhost' }
    Object.defineProperty(globalThis, 'navigator', { value: { language: lang }, configurable: true })
    globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} }
    return { doc, listeners }
}

installDom('zh', 'dark')
const { setLanguage } = await import('./i18n.js')
const { mountRail } = await import('./rail.js')

function makeApp(overrides = {}) {
    const saveCalls = []
    const app = {
        me: {
            participant_id: 'p_alice',
            display_name: 'Alice',
            avatar: { kind: 'initials', url: null },
            presence: { status: 'online', delivery_mode: 'normal', updated_at: 100 },
            permissions: ['profile.self', 'approval.decide', 'settings.global.write'],
        },
        focusMuted: false,
        identities: [{ id: 'agent-alpha', name: 'Alpha', moved: false }],
        values: { general: { notifications: true, theme: 'dark' } },
        hasPermission(perm) {
            return Array.isArray(this.me?.permissions) ? this.me.permissions.includes(perm) : false
        },
        saveSetting: async (section, key, value) => {
            saveCalls.push({ section, key, value })
            return { ok: true, status: 200, data: {} }
        },
        previewTheme: (next) => {
            document.documentElement.dataset.theme = next
        },
        refreshList: async () => {},
        ...overrides,
    }
    return { app, saveCalls }
}

test('A2.1 rail: renders participant identity/avatar and status from /api/me without owner hardcoding', async () => {
    installDom('zh', 'dark')
    setLanguage('zh')
    const body = new FakeElement('div')
    const { app } = makeApp({
        me: {
            participant_id: 'p_alice',
            display_name: 'Alice',
            avatar: { kind: 'initials', url: null },
            presence: { status: 'resting', delivery_mode: 'silent', updated_at: 100 },
            permissions: ['profile.self'],
        },
    })

    const rail = mountRail(app, body, () => {}, () => {}, {
        approvals: async () => ({ approvals: [] }),
        debounceMs: 0,
    })

    const meBtn = body.querySelector('.rail-me')
    assert.equal(meBtn.querySelector('.rail-me-av').textContent, 'A')
    assert.equal(meBtn.dataset.status, 'resting')
    assert.equal(meBtn.dataset.tip, 'Alice · 休整中')
    assert.equal(app.focusMuted, true)

    // Avatar image URL renders <img> inside .rail-me-av
    app.me = {
        participant_id: 'p_bob',
        display_name: 'Bob',
        avatar: { kind: 'asset', url: '/static/bob.png' },
        presence: { status: 'offline', delivery_mode: 'normal', updated_at: 120 },
        permissions: ['profile.self'],
    }
    rail.refreshMe()
    assert.equal(meBtn.querySelector('img').getAttribute('src'), '/static/bob.png')
    assert.equal(meBtn.dataset.status, 'offline')
    assert.equal(meBtn.dataset.tip, 'Bob · 离线')
    rail.dispose()
})

test('A2.1 rail: switching to Focus calls PATCH /api/me and never mutates general.notifications', async () => {
    installDom('zh', 'dark')
    setLanguage('zh')
    const body = new FakeElement('div')
    const { app, saveCalls } = makeApp()
    const updateCalls = []
    let openedMenu = null
    const saidCalls = []

    const rail = mountRail(app, body, () => {}, () => {}, {
        approvals: async () => ({ approvals: [] }),
        updateMe: async (payload) => {
            updateCalls.push(payload)
            return {
                ok: true,
                status: 200,
                data: { ...app.me, presence: { ...payload.presence, updated_at: 200 } },
            }
        },
        menu: (_anchor, items) => { openedMenu = items },
        said: (err) => saidCalls.push(err),
        debounceMs: 0,
    })

    const meBtn = body.querySelector('.rail-me')
    meBtn.onclick()
    assert.ok(Array.isArray(openedMenu))
    const focusItem = openedMenu.find(i => i.label === '专注中')
    assert.ok(focusItem)
    await focusItem.run()

    assert.deepEqual(updateCalls, [{ presence: { status: 'focus', delivery_mode: 'silent' } }])
    assert.deepEqual(saveCalls, [], 'switching to Focus must NEVER call app.saveSetting(general.notifications)')
    assert.equal(meBtn.dataset.status, 'focus')
    assert.equal(app.focusMuted, true)
    assert.equal(saidCalls.length, 0)

    // Rollback on server failure
    const bodyFail = new FakeElement('div')
    let failMenu = null
    const railFail = mountRail(app, bodyFail, () => {}, () => {}, {
        approvals: async () => ({ approvals: [] }),
        updateMe: async () => ({ ok: false, status: 500, error: 'server error' }),
        menu: (_anchor, items) => { failMenu = items },
        said: (err) => saidCalls.push(err),
        debounceMs: 0,
    })
    const failMeBtn = bodyFail.querySelector('.rail-me')
    failMeBtn.onclick()
    const awayItem = failMenu.find(i => i.label === '离开')
    assert.ok(awayItem)
    await awayItem.run()
    assert.equal(failMeBtn.dataset.status, 'focus', 'status must roll back when PATCH /api/me fails')
    assert.equal(saidCalls.length, 1)
    railFail.dispose()
    rail.dispose()
})

test('A2.1 rail: approvals inbox fetches /api/approvals, sends Idempotency-Key, locks buttons, and handles 410 Gone', async () => {
    installDom('zh', 'dark')
    setLanguage('zh')
    const body = new FakeElement('div')
    const { app } = makeApp()

    let serverApprovals = [
        {
            approval_id: 'apr_101',
            requester_id: 'agent-alpha',
            object_kind: 'terminal',
            object_id: 'term_1',
            action: 'exec',
            scope_summary: 'npm test',
            approvers: null,
            status: 'pending',
            expires_at: 9999999999,
        },
        {
            approval_id: 'apr_102',
            requester_id: 'agent-alpha',
            object_kind: 'showcase',
            object_id: 'work_2',
            action: 'publish',
            scope_summary: 'release notes',
            approvers: null,
            status: 'pending',
            expires_at: 9999999999,
        },
    ]

    const decideCalls = []
    let releaseFirst = null
    const rail = mountRail(app, body, () => {}, () => {}, {
        approvals: async () => ({ approvals: [...serverApprovals] }),
        decideApproval: (id, payload, key) => {
            decideCalls.push({ id, payload, key })
            if (id === 'apr_101') {
                return new Promise((resolve) => {
                    releaseFirst = () => {
                        serverApprovals = serverApprovals.filter(a => a.approval_id !== id)
                        resolve({ ok: true, status: 200, data: { ok: true } })
                    }
                })
            }
            serverApprovals = serverApprovals.filter(a => a.approval_id !== id)
            return Promise.resolve({ ok: false, status: 410, code: 'gone', error: 'approval expired' })
        },
        debounceMs: 0,
    })

    await rail.refreshApprovals()
    const inboxBadge = body.querySelector('.rail-inbox .rail-badge')
    assert.equal(inboxBadge.textContent, '2')

    // Open inbox panel
    body.querySelector('.rail-inbox').onclick()
    await Promise.resolve()
    const panel = body.querySelector('.rail-requests')
    assert.ok(panel)
    assert.match(panel.textContent, /Alpha/)
    assert.match(panel.textContent, /exec/)
    assert.match(panel.textContent, /terminal:term_1/)
    assert.match(panel.textContent, /npm test/)

    // Click Approve on apr_101: buttons lock immediately and second click is ignored
    const sec1 = panel.querySelector('section[data-approval-id="apr_101"]')
    const allowBtn = sec1.querySelector('[data-allow]')
    const denyBtn = sec1.querySelector('[data-deny]')
    const firstClick = sec1.onclick({ target: allowBtn })
    assert.equal(allowBtn.disabled, true)
    assert.equal(denyBtn.disabled, true)
    await sec1.onclick({ target: allowBtn })
    assert.equal(decideCalls.length, 1)
    assert.equal(decideCalls[0].id, 'apr_101')
    assert.deepEqual(decideCalls[0].payload, { decision: 'approve' })
    assert.ok(typeof decideCalls[0].key === 'string' && decideCalls[0].key.length > 8)

    releaseFirst()
    await firstClick
    assert.equal(body.querySelector('.rail-inbox .rail-badge').textContent, '1')

    // Click Deny on apr_102 -> 410 Gone marks item stale in-place and clears badge
    const sec2 = panel.querySelector('section[data-approval-id="apr_102"]')
    await sec2.onclick({ target: sec2.querySelector('[data-deny]') })
    await Promise.resolve()
    const staleSec = panel.querySelector('section[data-approval-id="apr_102"]')
    assert.ok(staleSec.classList.contains('is-stale'))
    assert.equal(staleSec.querySelector('[data-allow]'), null)
    assert.equal(staleSec.querySelector('[data-deny]'), null)
    assert.match(staleSec.textContent, /已失效/)
    assert.equal(body.querySelector('.rail-inbox .rail-badge'), null)
    rail.dispose()
})

test('A2.1 rail: permission gating hides decide buttons for unauthorized viewers and allows listed approvers', async () => {
    installDom('en', 'light')
    setLanguage('en')
    const body = new FakeElement('div')
    const { app } = makeApp({
        me: {
            participant_id: 'p_alice',
            display_name: 'Alice',
            avatar: { kind: 'none', url: null },
            presence: { status: 'online', delivery_mode: 'normal', updated_at: 10 },
            permissions: ['profile.self'],
        },
    })

    const rail = mountRail(app, body, () => {}, () => {}, {
        approvals: async () => ({
            approvals: [
                {
                    approval_id: 'apr_readonly',
                    requester_id: 'p_alice',
                    object_kind: 'terminal',
                    object_id: 't1',
                    action: 'exec',
                    scope_summary: 'ls',
                    approvers: null,
                    status: 'pending',
                },
                {
                    approval_id: 'apr_designated',
                    requester_id: 'agent-alpha',
                    object_kind: 'showcase',
                    object_id: 'w1',
                    action: 'publish',
                    scope_summary: 'draft',
                    approvers: ['p_alice'],
                    status: 'pending',
                },
            ],
        }),
        debounceMs: 0,
    })

    await rail.refreshApprovals()
    body.querySelector('.rail-inbox').onclick()
    await Promise.resolve()
    const panel = body.querySelector('.rail-requests')

    const readOnlySec = panel.querySelector('section[data-approval-id="apr_readonly"]')
    assert.equal(readOnlySec.querySelector('[data-allow]'), null)
    assert.equal(readOnlySec.querySelector('[data-deny]'), null)
    assert.match(readOnlySec.textContent, /Pending/)

    const designatedSec = panel.querySelector('section[data-approval-id="apr_designated"]')
    assert.ok(designatedSec.querySelector('[data-allow]'))
    assert.ok(designatedSec.querySelector('[data-deny]'))
    rail.dispose()
})

test('A2.1 rail: SSE presence.updated and approval.* sync status dot and badge safely', async () => {
    installDom('zh', 'dark')
    setLanguage('zh')
    const body = new FakeElement('div')
    const { app } = makeApp()
    let list = []
    let fetchCount = 0

    const rail = mountRail(app, body, () => {}, () => {}, {
        approvals: async () => {
            fetchCount++
            return { approvals: [...list] }
        },
        debounceMs: 0,
    })
    await rail.refreshApprovals()
    const meBtn = body.querySelector('.rail-me')

    // Other participant's presence event MUST NOT overwrite self status
    rail.onEvent({
        type: 'presence.updated',
        actor_id: 'p_other',
        target: { kind: 'participant', id: 'p_other' },
        payload: { presence: { status: 'away', delivery_mode: 'normal', updated_at: 999 } },
    })
    assert.equal(meBtn.dataset.status, 'online')

    // Stale replayed self presence event MUST NOT regress newer status
    rail.onEvent({
        type: 'presence.updated',
        actor_id: 'p_alice',
        target: { kind: 'participant', id: 'p_alice' },
        payload: { presence: { status: 'away', delivery_mode: 'normal', updated_at: 50 } },
    })
    assert.equal(meBtn.dataset.status, 'online')

    // Fresh self presence event updates status dot immediately
    rail.onEvent({
        type: 'presence.updated',
        actor_id: 'p_alice',
        target: { kind: 'participant', id: 'p_alice' },
        payload: { presence: { status: 'focus', delivery_mode: 'silent', updated_at: 250 } },
    })
    assert.equal(meBtn.dataset.status, 'focus')
    assert.equal(app.focusMuted, true)

    // approval.requested triggers idempotent re-fetch and lights badge
    list = [{
        approval_id: 'apr_live',
        requester_id: 'agent-alpha',
        object_kind: 'terminal',
        object_id: 't9',
        action: 'exec',
        scope_summary: 'git status',
        approvers: null,
        status: 'pending',
    }]
    const beforeFetch = fetchCount
    rail.onEvent({ type: 'approval.requested', target: { kind: 'approval', id: 'apr_live' }, payload: { approval_id: 'apr_live' } })
    await Promise.resolve()
    await Promise.resolve()
    assert.ok(fetchCount > beforeFetch)
    assert.equal(body.querySelector('.rail-inbox .rail-badge').textContent, '1')

    // approval.decided clears badge
    list = []
    rail.onEvent({ type: 'approval.decided', target: { kind: 'approval', id: 'apr_live' }, payload: { approval_id: 'apr_live' } })
    await Promise.resolve()
    await Promise.resolve()
    assert.equal(body.querySelector('.rail-inbox .rail-badge'), null)
    rail.dispose()
})

test('A2.1 rail: More menu exposes 6 items and degrades theme toggle locally without settings.global.write', async () => {
    installDom('zh', 'dark')
    setLanguage('zh')
    const body = new FakeElement('div')
    const { app, saveCalls } = makeApp({
        me: {
            participant_id: 'p_guest',
            display_name: 'Guest',
            avatar: { kind: 'none', url: null },
            presence: { status: 'online', delivery_mode: 'normal', updated_at: 10 },
            permissions: ['profile.self'],
        },
    })
    let menuItems = null
    const rail = mountRail(app, body, () => {}, () => {}, {
        approvals: async () => ({ approvals: [] }),
        menu: (_anchor, items) => { menuItems = items },
        update: { menuItem: () => null, check: () => {} },
        debounceMs: 0,
    })

    body.querySelector('.rail-more').onclick()
    assert.equal(menuItems.length, 6)
    const themeItem = menuItems[2]
    assert.equal(themeItem.label, '浅色模式')
    await themeItem.run()

    assert.equal(saveCalls.length, 0, 'must not call saveSetting without settings.global.write')
    assert.equal(document.documentElement.dataset.theme, 'light')

    // Empty state copy is concise (no explanatory prose)
    body.querySelector('.rail-inbox').onclick()
    await Promise.resolve()
    const emptyText = body.querySelector('.rail-req-empty').textContent.trim()
    assert.equal(emptyText, '暂无待审批')
    assert.ok(emptyText.length <= 16)
    rail.dispose()
})
