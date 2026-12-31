// A2.2 models.js scope & single-source contract tests:
// 1. Messages, Moments, and Calendar NEVER mount model controls.
// 2. Workspace model switching ONLY calls chat session model action — never identity or global settings.
// 3. openModelConfigPopover degrades to openModelPicker when a model has no configurable parameters.
// 4. Toggling one capability option preserves all other capability options; onAddProvider respects settings.global.write.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const jsDir = path.dirname(fileURLToPath(import.meta.url))
const readJs = (rel) => fs.readFileSync(path.join(jsDir, rel), 'utf8')

function parseAttrs(raw) {
    const out = {}
    for (const m of raw.matchAll(/([a-zA-Z0-9_-]+)(?:="([^"]*)")?/g)) {
        out[m[1]] = m[2] === undefined ? '' : m[2]
    }
    return out
}

const VOID_TAGS = new Set(['input', 'img', 'br', 'hr', 'meta', 'link', 'path', 'circle', 'rect', 'line', 'polyline', 'polygon'])

class FakeElement {
    constructor(tag, attrs = {}) {
        this.tagName = String(tag).toUpperCase()
        this.attrs = { ...attrs }
        this.dataset = {}
        this.style = {}
        this.children = []
        this.parentNode = null
        this._text = ''
        this._html = ''
        this.value = ''
        this.onclick = null
        this.oninput = null
        this._listeners = new Map()
        this.offsetWidth = 240
        this.offsetHeight = 180
        for (const [k, v] of Object.entries(attrs)) {
            if (k.startsWith('data-')) {
                const camel = k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())
                this.dataset[camel] = v
            }
        }
    }
    get isConnected() {
        let cur = this
        while (cur) {
            if (cur === body) return true
            cur = cur.parentNode
        }
        return false
    }
    get className() { return this.attrs.class || '' }
    set className(v) { this.attrs.class = String(v || '') }
    get classList() {
        const self = this
        return {
            contains: (c) => self.className.split(/\s+/).includes(c),
            add: (...cs) => cs.forEach((c) => { if (!this.contains(c)) self.className = `${self.className} ${c}`.trim() }),
            remove: (...cs) => { self.className = self.className.split(/\s+/).filter((x) => x && !cs.includes(x)).join(' ') },
            toggle: (c, force) => {
                const on = force === undefined ? !this.contains(c) : !!force
                if (on) this.add(c); else this.remove(c)
            },
        }
    }
    get textContent() {
        if (this.children.length) return this.children.map((c) => c.textContent).join('')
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
        this.children = parseFragment(this._html, this)
    }
    setAttribute(k, v) {
        this.attrs[k] = String(v)
        if (k.startsWith('data-')) {
            const camel = k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())
            this.dataset[camel] = String(v)
        }
    }
    getAttribute(k) { return k in this.attrs ? this.attrs[k] : null }
    append(...nodes) {
        for (const n of nodes) {
            if (!n) continue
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
    focus() {}
    addEventListener(type, fn) {
        const list = this._listeners.get(type) || []
        list.push(fn)
        this._listeners.set(type, list)
    }
    removeEventListener(type, fn) {
        const list = this._listeners.get(type)
        if (!list) return
        const idx = list.indexOf(fn)
        if (idx >= 0) list.splice(idx, 1)
    }
    dispatchEvent(ev) {
        for (const fn of [...(this._listeners.get(ev.type) || [])]) fn(ev)
        return true
    }
    getBoundingClientRect() {
        return { left: 320, top: 760, right: 480, bottom: 792, width: 160, height: 32 }
    }
    contains(target) {
        if (target === this) return true
        return this.children.some((c) => typeof c.contains === 'function' && c.contains(target))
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
    const tagMatch = sel.match(/^([a-zA-Z0-9]+)/)
    if (tagMatch && el.tagName !== tagMatch[1].toUpperCase()) return false
    for (const m of sel.matchAll(/\.([a-zA-Z0-9_-]+)/g)) {
        if (!el.className.split(/\s+/).includes(m[1])) return false
    }
    for (const m of sel.matchAll(/\[([a-zA-Z0-9_-]+)(?:="([^"]*)")?\]/g)) {
        const val = el.getAttribute(m[1])
        if (val === null) return false
        if (m[2] !== undefined && val !== m[2]) return false
    }
    return true
}

function matchesDescendant(el, parts, root) {
    if (!matchesSimple(el, parts[parts.length - 1])) return false
    let cur = el.parentNode
    for (let i = parts.length - 2; i >= 0; i--) {
        while (cur && cur !== root && !matchesSimple(cur, parts[i])) cur = cur.parentNode
        if (!cur || cur === root) return false
        cur = cur.parentNode
    }
    return true
}

function parseFragment(html, parent) {
    const stack = [{ node: parent, children: [] }]
    const re = /<!--[\s\S]*?-->|<\/([a-zA-Z0-9_-]+)>|<([a-zA-Z0-9_-]+)([^>]*)>|([^<]+)/g
    let m
    while ((m = re.exec(html))) {
        if (m[0].startsWith('<!--')) continue
        if (m[1]) {
            const close = m[1].toUpperCase()
            for (let i = stack.length - 1; i > 0; i--) {
                if (stack[i].node.tagName === close) { stack.length = i; break }
            }
        } else if (m[2]) {
            const tag = m[2]
            const rawAttrs = m[3] || ''
            const selfClosing = rawAttrs.trim().endsWith('/') || VOID_TAGS.has(tag.toLowerCase())
            const el = new FakeElement(tag, parseAttrs(rawAttrs))
            const top = stack[stack.length - 1]
            el.parentNode = top.node
            top.children.push(el)
            if (top.node !== parent) top.node.children.push(el)
            if (!selfClosing) stack.push({ node: el, children: el.children })
        } else if (m[4]) {
            const text = new FakeText(m[4])
            const top = stack[stack.length - 1]
            text.parentNode = top.node
            top.children.push(text)
            if (top.node !== parent) top.node.children.push(text)
        }
    }
    return stack[0].children
}

const body = new FakeElement('body')
globalThis.innerWidth = 1440
globalThis.innerHeight = 900
globalThis.location = { href: 'http://localhost/', search: '', pathname: '/', origin: 'http://localhost' }
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} }
globalThis.addEventListener = () => {}
globalThis.removeEventListener = () => {}
globalThis.requestAnimationFrame = (fn) => { fn(); return 0 }
globalThis.window = { addEventListener: globalThis.addEventListener, removeEventListener: globalThis.removeEventListener }
globalThis.document = {
    documentElement: { lang: 'en', dataset: { theme: 'dark' } },
    body,
    createElement: (tag) => new FakeElement(tag),
    querySelectorAll: (sel) => body.querySelectorAll(sel),
    querySelector: (sel) => body.querySelector(sel),
    addEventListener() {},
    removeEventListener() {},
    contains: (node) => body.contains(node),
}

const models = await import('./models.js')
const { closeMenu } = await import('./ui.js')

test('A2.2 static contract: Messages, Moments, and Calendar never mount models.js pickers', () => {
    for (const rel of ['talk.js', 'moments.js', 'calendar.js']) {
        const src = readJs(rel)
        assert.doesNotMatch(src, /openModelConfigPopover|openModelPicker|modelTriggerHtml|modelSummaryHtml/, `${rel} must never mount model controls`)
    }
})

test('A2.2 static contract: model-only pickers use openModelPicker; parameter-bearing entry points share openModelConfigPopover with permission gating', () => {
    for (const rel of ['composer.js', 'pages/profile.js', 'pages/model.js']) {
        const src = readJs(rel)
        assert.match(src, /models\.openModelConfigPopover\(/, `${rel} must use unified models.openModelConfigPopover`)
    }
    for (const rel of ['bot_wizard.js', 'partner_studio.js', 'pages/learned.js']) {
        const src = readJs(rel)
        assert.match(src, /models\.openModelPicker\(/, `${rel} must use unified models.openModelPicker`)
    }
    for (const rel of ['composer.js', 'pages/profile.js']) {
        const src = readJs(rel)
        assert.match(src, /hasPermission\?\.\(['"]settings\.global\.write['"]\)/, `${rel} must gate onAddProvider on settings.global.write`)
    }

    // Workspace composer model switch only mutates current chat session, never partner/global settings
    const composerSrc = readJs('composer.js')
    const chooseStart = composerSrc.indexOf('async function choose(')
    const chooseEnd = composerSrc.indexOf('export function pickEffort(', chooseStart)
    assert.ok(chooseStart > 0 && chooseEnd > chooseStart)
    const chooseBody = composerSrc.slice(chooseStart, chooseEnd)
    assert.match(chooseBody, /agent\.chatsAct\(app\.identity\.id,\s*['"]model['"]/)
    assert.doesNotMatch(chooseBody, /\/api\/settings\/identity|\/api\/settings\/global|saveSetting|agent\.model/)
})

test('A2.2 behavior: openModelConfigPopover degrades to openModelPicker when active model has no configurable options or efforts', () => {
    body.children = []
    models.closeModelConfigPopover()
    closeMenu()

    const anchor = new FakeElement('button', { class: 'model-pick-btn' })
    body.append(anchor)

    const simpleModel = { id: 'm-simple', provider: 'openai', model: 'gpt-4o-mini', name: 'GPT-4o mini', efforts: [], options: [] }
    models.openModelConfigPopover(anchor, {
        getState: () => ({
            modelEntry: simpleModel,
            selectedId: simpleModel.id,
            defaultId: simpleModel.id,
            modelsList: [simpleModel],
            effort: '',
            modelOptions: {},
        }),
        onAddProvider: null,
        onSelectModel() {},
    })

    assert.equal(body.querySelector('.model-opts-menu'), null, 'parameter-less model must not open .model-opts-menu')
    const picker = body.querySelector('.menu')
    assert.ok(picker, 'parameter-less model must open searchable model picker directly')
    assert.equal(picker.textContent.includes('Add provider'), false, 'null onAddProvider must hide Add provider entry')
    closeMenu()
})

test('A2.2 behavior: openModelConfigPopover renders inline toggles, preserves sibling options on toggle, and hides Add provider when gated', async () => {
    body.children = []
    models.closeModelConfigPopover()
    closeMenu()

    const anchor = new FakeElement('button', { class: 'model-pick-btn' })
    body.append(anchor)

    const richModel = {
        id: 'm-rich',
        provider: 'anthropic',
        model: 'claude-sonnet-4-6',
        name: 'Claude Sonnet 4.6',
        efforts: ['low', 'medium', 'high'],
        options: [
            { id: 'fast', name: 'Fast mode', default: 'off', options: [{ value: 'off', name: 'Off' }, { value: 'on', name: 'On' }] },
            { id: 'context', name: 'Context', default: '200k', options: [{ value: '200k', name: '200k' }, { value: '1m', name: '1M' }] },
        ],
    }

    let chatOptions = { fast: 'off', context: '1m' }
    const optionUpdates = []
    models.openModelConfigPopover(anchor, {
        getState: () => ({
            modelEntry: richModel,
            selectedId: richModel.id,
            defaultId: richModel.id,
            modelsList: [richModel],
            effort: 'high',
            modelOptions: models.resolveEffectiveModelOptions({
                modelEntry: richModel,
                chatOptions,
            }),
        }),
        onAddProvider: null,
        onManage: () => {},
        onSelectOption: async (optId, optVal) => {
            chatOptions = { ...chatOptions, [optId]: optVal }
            optionUpdates.push({ optId, optVal, next: { ...chatOptions } })
        },
        onSelectModel() {},
        onSelectEffort() {},
    })

    const pop = body.querySelector('.model-opts-menu')
    assert.ok(pop, 'model with options/efforts must open .model-opts-menu')
    const fastToggle = pop.querySelector('[data-mo-tog="fast"]')
    assert.ok(fastToggle)
    await pop.onclick({ target: fastToggle, stopPropagation() {} })

    assert.equal(optionUpdates.length, 1)
    assert.deepEqual(optionUpdates[0], { optId: 'fast', optVal: 'on', next: { fast: 'on', context: '1m' } })

    // Verify 3-layer resolution and isolation when workspace chat switches away from default model
    const inherited = models.resolveEffectiveModelOptions({
        modelEntry: richModel,
        chatModel: '',
        defaultEntryId: 'm-rich',
        chatOptions: { fast: 'on' },
        identityModel: '',
        identityOptions: { context: '1m' },
        globalOptions: { context: '200k', fast: 'off' },
    })
    assert.deepEqual(inherited, { fast: 'on', context: '1m' })

    const switchedChat = models.resolveEffectiveModelOptions({
        modelEntry: richModel,
        chatModel: 'm-rich',
        defaultEntryId: 'm-other-default',
        chatOptions: { fast: 'on' },
        identityModel: 'm-other-default',
        identityOptions: { context: '1m' },
        globalOptions: { context: '1m' },
    })
    assert.deepEqual(switchedChat, { fast: 'on', context: '200k' }, 'switched chat model must not leak identity/global options from a different default model')

    const summary = models.modelSummaryHtml(richModel, { effort: 'high', modelOptions: { fast: 'on', context: '1m' } })
    assert.match(summary, /mo-fast-ic/)
    assert.match(summary, /1M/)

    models.closeModelConfigPopover()
})

test('A2.2 runtime: composer.pickModel switches workspace session model via /api/agent/chats only, never /api/settings/*', async () => {
    body.children = []
    models.closeModelConfigPopover()
    closeMenu()

    const fetchCalls = []
    const prevFetch = globalThis.fetch
    globalThis.fetch = async (url, init = {}) => {
        const u = String(url)
        const method = init.method || 'GET'
        const payload = init.body ? JSON.parse(init.body) : null
        fetchCalls.push({ method, url: u, payload })
        if (u.includes('/api/app/models')) {
            return {
                ok: true,
                status: 200,
                json: async () => ({
                    models: [
                        { id: 'm1', provider: 'openai', model: 'gpt-5', name: 'GPT-5', efforts: [], options: [] },
                        { id: 'm2', provider: 'anthropic', model: 'claude-sonnet-4-6', name: 'Claude Sonnet 4.6', efforts: [], options: [] },
                    ],
                }),
            }
        }
        if (u.includes('/api/app/found')) {
            return { ok: true, status: 200, json: async () => ({ agents: [], keys: [], local: [] }) }
        }
        if (u.includes('/api/app')) {
            return { ok: true, status: 200, json: async () => ({ llm: { id: 'm1', provider: 'openai', model: 'gpt-5', ready: true } }) }
        }
        if (u.includes('/api/agent/chats')) {
            return {
                ok: true,
                status: 200,
                json: async () => ({
                    chats: [{ chat: 'main', kind: 'main', model: payload?.model || null, effort: payload?.effort || null }],
                }),
            }
        }
        throw new Error(`Unexpected API call during workspace model switch: ${method} ${u}`)
    }

    try {
        const composer = await import('./composer.js')
        const composeHost = new FakeElement('div', { class: 'pg-compose-host' })
        composeHost.innerHTML = composer.frameHtml()
        body.append(composeHost)
        const anchor = composeHost.querySelector('.pick.model')

        const app = {
            identity: { id: 'alpha', name: 'Alpha', model_provider: 'openai', model: 'gpt-5', avatar: 'preset:1' },
            identities: [{ id: 'alpha', name: 'Alpha', model_provider: 'openai', model: 'gpt-5', avatar: 'preset:1' }],
            chat: 'main',
            chats: [{ chat: 'main', kind: 'main', model: null, effort: null }],
            row() { return this.chats.find((c) => c.chat === this.chat) || this.chats[0] },
            records: { main: [] },
            life: { places: [] },
            me: { participant_id: 'guest', permissions: ['talk.use'] },
            hasPermission: (p) => p === 'talk.use',
            isDraft: () => false,
            kick() {},
            openSettings() {},
            refresh() {},
        }

        await composer.pickModel(app, anchor)
        const menuEl = body.querySelector('.menu')
        assert.ok(menuEl, 'composer.pickModel must open unified model picker')
        assert.equal(menuEl.textContent.includes('Add provider'), false, 'composer must hide Add provider without settings.global.write')

        const targetBtn = menuEl.querySelectorAll('.mi').find((b) => b.textContent.includes('Claude Sonnet 4.6'))
        assert.ok(targetBtn, 'second model option must be listed')
        menuEl.dispatchEvent({ type: 'click', target: targetBtn, preventDefault() {}, stopPropagation() {} })
        await new Promise((r) => setTimeout(r, 20))

        const chatMut = fetchCalls.filter((c) => c.url.includes('/api/agent/chats') && c.method === 'POST')
        assert.equal(chatMut.length, 1, 'workspace switch must POST /api/agent/chats')
        assert.equal(chatMut[0].payload.action, 'model')
        assert.equal(chatMut[0].payload.model, 'm2')
        assert.equal(fetchCalls.some((c) => c.url.includes('/api/settings/')), false, 'workspace model switch must never touch /api/settings/*')
        assert.equal(app.identity.model, 'gpt-5', 'partner default model must remain unchanged')
        assert.equal(app.identity.avatar, 'preset:1', 'partner avatar must remain unchanged')
    } finally {
        globalThis.fetch = prevFetch
        models.closeModelConfigPopover()
        closeMenu()
    }
})
