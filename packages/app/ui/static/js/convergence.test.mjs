// Unified Settings capabilities, per-bot access control, zero-bounce inline pages,
// and Behavior Tree boundary convergence tests.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

const store = new Map()

class MockEl {
    constructor(tag = 'div') {
        this.tagName = tag.toUpperCase()
        this.className = ''
        this.innerHTML = ''
        this.hidden = false
        this.disabled = false
        this.value = ''
        this.dataset = {}
        this.attributes = {}
        this.parts = {}
        this.onclick = null
        this.oninput = null
        this.classList = { toggle() {}, add() {}, remove() {}, contains: () => false }
    }
    querySelector(sel) {
        if (this.parts[sel]) return this.parts[sel]
        if (sel === '[data-skills-wb]' || sel === '[data-rules-wb]' || sel === '[data-mem-wb]') return this
        if (sel === '[data-sk-list]') return this._skList || (this._skList = new MockEl('div'))
        if (sel === '[data-sk-detail]') return this._skDetail || (this._skDetail = new MockEl('div'))
        if (sel === '[data-mem-list]') return this._memList || (this._memList = new MockEl('div'))
        if (sel === '[data-mem-detail]') return this._memDetail || (this._memDetail = new MockEl('div'))
        return null
    }
    querySelectorAll() { return [] }
    setAttribute(name, value) { this.attributes[name] = value }
    getAttribute(name) { return this.attributes[name] ?? null }
    removeAttribute(name) { delete this.attributes[name] }
}

const hostEl = new MockEl('section')
let docClick = null

globalThis.window = globalThis
globalThis.location = { search: '', origin: 'http://localhost', href: 'http://localhost/', pathname: '/' }
if (!globalThis.navigator) Object.defineProperty(globalThis, 'navigator', { value: { language: 'en', platform: 'MacIntel' }, configurable: true })
globalThis.history = { replaceState() {} }
globalThis.localStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => { store.set(k, String(v)) },
    removeItem: (k) => { store.delete(k) },
}
globalThis.document = {
    body: new MockEl('body'),
    createElement: (t) => new MockEl(t),
    querySelector: (sel) => (sel === '.pg-custom' ? hostEl : null),
    querySelectorAll: () => [],
    contains: () => true,
    addEventListener(type, fn) { if (type === 'click') docClick = fn },
}

const ACCESS_SNAP = {
    identity: 'default',
    access: {
        mode: 'all',
        mcp: { allow: [], deny: ['private-db'] },
        skills: { allow: [], deny: [] },
        capabilities: { web_search: true, browser: false, desktop: true, subagents: true },
    },
    identities: [
        { id: 'default', name: 'Tester', access: { mode: 'all', mcp: { allow: [], deny: ['private-db'] }, skills: { allow: [], deny: [] }, capabilities: {} } },
        { id: 'helper', name: 'Helper', access: { mode: 'selected', mcp: { allow: ['linear'], deny: [] }, skills: { allow: ['deploy'], deny: [] }, capabilities: {} } },
    ],
    mcp_servers: [
        { name: 'linear', title: 'Linear', enabled: true, state: 'ready', tools_all: 4, tools_on: 4 },
        { name: 'private-db', title: 'Private DB', enabled: true, state: 'ready', tools_all: 2, tools_on: 2 },
    ],
    global_skills: [
        { name: 'deploy', summary: 'Deploy release', source: 'global', on: true, path: '/skills/deploy' },
    ],
    learned_skills: [
        {
            name: 'release_check',
            identity: 'default',
            identity_name: 'Tester',
            description: 'Verify PR release notes',
            evidence: 'effective',
            uses: 4,
            waiting: true,
            success_rate: 0.92,
            file: 'skills/release_check/SKILL.md',
            instructions_only: true,
            source: { chat: 'main', time: Math.floor(Date.now() / 1000) - 300 },
        },
    ],
    all_learned_skills: [
        {
            name: 'release_check',
            identity: 'default',
            identity_name: 'Tester',
            description: 'Verify PR release notes',
            evidence: 'effective',
            uses: 4,
            waiting: true,
            success_rate: 0.92,
            file: 'skills/release_check/SKILL.md',
            instructions_only: true,
            source: { chat: 'main', time: Math.floor(Date.now() / 1000) - 300 },
        },
    ],
    shared_libraries: [{ name: 'std-skills', folder: '/shared/skills', entries: 12 }],
    capabilities: {
        web_search: { global_on: true, allowed: true },
        browser: { global_on: true, allowed: false },
        desktop: { global_on: true, allowed: true },
        subagents: { global_on: true, allowed: true },
    },
}

const FETCH_MOCKS = {
    '/api/app/rules': {
        identity: 'default',
        project: 'demo-repo',
        place: 'p1',
        place_title: 'demo-repo',
        memory_stats: { hot_chars: 120, hot_limit: 4000 },
        files: [
            { scope: 'global', name: 'AGENTS.md', path: '~/.harness/AGENTS.md', exists: true, text: '# Global rules' },
            { scope: 'project', place: 'p1', name: 'AGENTS.md', path: '/repo/AGENTS.md', exists: true, text: '# Repo rules' },
            { scope: 'memory', name: 'style.md', title: 'Style', mem_scope: 'private', exists: true, text: 'Be concise', mounted_by: [{ node: 'coding_style', when: 'always', enabled: true }] },
            { scope: 'persona', name: 'MEMORY.md', path: 'agents/default/MEMORY.md', exists: true, readonly: true, text: '# Index' },
        ],
        projects: [
            { place: 'p1', title: 'demo-repo', files: [{ scope: 'project', place: 'p1', name: 'AGENTS.md', path: '/repo/AGENTS.md', exists: true, text: '# Repo rules' }] },
        ],
    },
    '/api/agent/access': ACCESS_SNAP,
    '/api/agent/skill_sources': { sources: [{ id: 's1', from: 'github:org/skills', skills: [{ name: 'deploy' }] }], shared: [{ name: 'std-skills', folder: '/shared/skills', entries: 12 }] },
    '/api/app/skill': { files: [{ name: 'SKILL.md', text: '# Release check' }] },
}

globalThis.fetch = async (url) => {
    const [pathOnly] = String(url).split('?')
    const payload = FETCH_MOCKS[pathOnly] || {}
    return {
        ok: true,
        status: 200,
        statusText: 'OK',
        json: async () => payload,
        text: async () => JSON.stringify(payload),
    }
}

const ui = await import('./ui.js')
const botAccess = await import('./bot_access.js')
const customizations = await import('./customizations.js')
const skillsPage = await import('./pages/skills.js')
const rulesPage = await import('./pages/rules.js')
const accessPage = await import('./pages/access.js')
const channels = await import('./pages/channels.js')
const learned = await import('./pages/learned.js')
const profile = await import('./pages/profile.js')

test('bot_access.js mirrors backend access semantics and renders compact Bot Access pills', () => {
    assert.equal(botAccess.allowsAccessItem(ACCESS_SNAP.identities[0].access, 'mcp', 'linear'), true)
    assert.equal(botAccess.allowsAccessItem(ACCESS_SNAP.identities[0].access, 'mcp', 'private-db'), false)
    assert.equal(botAccess.allowsAccessItem(ACCESS_SNAP.identities[1].access, 'mcp', 'linear'), true)
    assert.equal(botAccess.allowsAccessItem(ACCESS_SNAP.identities[1].access, 'mcp', 'private-db'), false)
    assert.equal(botAccess.allowsAccessCapability(ACCESS_SNAP.access, 'browser'), false)
    assert.equal(botAccess.allowsAccessCapability(ACCESS_SNAP.access, 'web_search'), true)

    const linearSum = botAccess.botAccessSummary(ACCESS_SNAP.identities, 'mcp', 'linear')
    assert.equal(linearSum.allGranted, true)
    assert.equal(linearSum.label, 'All bots (2)')

    const privSum = botAccess.botAccessSummary(ACCESS_SNAP.identities, 'mcp', 'private-db')
    assert.equal(privSum.count, 0)
    assert.equal(privSum.label, 'None')

    const pill = botAccess.botAccessPillHtml(ACCESS_SNAP.identities, 'mcp', 'linear')
    assert.match(pill, /data-bot-access="mcp"/)
    assert.match(pill, /data-item="linear"/)
    assert.match(pill, /All bots \(2\)/)
})

test('skills.js & customizations.js export formatSkillDiffHtml, skillMetaText, and Settings › Global › Skills renders global + learned skills with Bot Access pill & Share to Global', async () => {
    assert.equal(typeof customizations.formatSkillDiffHtml, 'function')
    assert.equal(typeof customizations.skillMetaText, 'function')

    const diffHtml = customizations.formatSkillDiffHtml('--- a/SKILL.md\n+++ b/SKILL.md\n-old line\n+new line\n context')
    assert.match(diffHtml, /<span class="del">-old line<\/span>/)
    assert.match(diffHtml, /<span class="add">\+new line<\/span>/)
    assert.doesNotMatch(diffHtml, /<span class="del">---/)
    assert.doesNotMatch(diffHtml, /<span class="add">\+\+\+/)

    const app = {
        identity: { id: 'default', name: 'Tester' },
        identities: [{ id: 'default', name: 'Tester' }],
        chats: [{ chat: 'main', kind: 'main', title: 'Main' }],
        chat: 'main',
        openedChats: [],
        openChat(cid) { this.openedChats.push(cid) },
    }
    const meta = customizations.skillMetaText(app, ACCESS_SNAP.learned_skills[0])
    assert.match(meta, /Main conversation/)
    assert.match(meta, /92% done/)
    assert.match(meta, /instructions only/)

    skillsPage.onOpen({ skillKey: 'learned:default:release_check' })
    const ctx = {
        id: 'default',
        app,
        get: async (p) => FETCH_MOCKS[p] || null,
        reload: async () => {},
    }
    const html = await skillsPage.draw(ctx)
    assert.match(html, /data-skills-wb/)
    const pane = new MockEl('div')
    pane.innerHTML = html
    skillsPage.wire(ctx, pane)
    await new Promise((r) => setImmediate(r))
    const listEl = pane.querySelector('[data-sk-list]')
    const detailEl = pane.querySelector('[data-sk-detail]')
    assert.match(listEl.innerHTML, /deploy/)
    assert.match(listEl.innerHTML, /release_check/)
    assert.match(listEl.innerHTML, /12 entries/)
    assert.match(detailEl.innerHTML, /data-sk-promote="release_check"/)
    assert.match(detailEl.innerHTML, /92% done/)
    assert.match(detailEl.innerHTML, /data-sk-chat="main"/)

    await pane.onclick({ target: { closest: (sel) => (sel === '[data-sk-chat]' ? { dataset: { skChat: 'main' } } : null) } })
    assert.deepEqual(app.openedChats, ['main'])
})

test('customizations-jump routes Behavior Tree to Behavior Tree and legacy tabs to Settings', async () => {
    const events = []
    const app = {
        identity: { id: 'default', name: 'Tester' },
        identities: [
            { id: 'default', name: 'Tester' },
            { id: 'researcher', name: 'Researcher' },
            { id: 'oldbot', name: 'OldBot', moved: true },
        ],
        async switchIdentity(id) { events.push(['switch', id]); this.identity = { id, name: id } },
        async openCustomizations(tab, opts) { events.push(['tree', tab, opts]) },
        async openSettings(sec, opts) { events.push(['settings', sec, opts]) },
        async openSettingsFor(sec, id, opts) { events.push(['settingsFor', sec, id, opts]) },
    }

    customizations.actions(app)
    ui.wireActions(globalThis.document)

    const fire = async (dataset) => {
        const node = { dataset, disabled: false, getAttribute: () => null, setAttribute() {}, removeAttribute() {} }
        docClick({ target: { closest: () => node }, preventDefault() {} })
        await new Promise((r) => setImmediate(r))
    }

    await fire({ act: 'customizations-jump', arg: 'tree', node: 'dispatch' })
    await fire({ act: 'customizations-jump', arg: 'rules', rule: 'global:AGENTS.md' })
    await fire({ act: 'customizations-jump', arg: 'connectors', identity: 'researcher' })
    await fire({ act: 'customizations-jump', arg: 'memory', identity: 'researcher' })
    await fire({ act: 'customizations-jump', arg: 'tree', identity: 'oldbot' })

    assert.deepEqual(events, [
        ['tree', 'tree', { node: 'dispatch' }],
        ['settings', 'rules', { rule: 'global:AGENTS.md' }],
        ['settingsFor', 'mcp', 'researcher', {}],
        ['settingsFor', 'learned', 'researcher', {}],
    ])
})

test('Settings › Rules, Tools & Access, Channels, Memory & Learning, and Profile render real inline pages with zero bounce stubs', async () => {
    // 1. Rules (Global + registered Projects + instructions.* policy)
    const rulesHtml = await rulesPage.draw({
        id: 'default',
        app: { identity: { id: 'default' }, chat: 'main', isDraft: () => false },
        setting: (k) => `<div data-key="${k}"></div>`,
        setDirty() {},
        get: async (p) => FETCH_MOCKS[p] || null,
    })
    assert.match(rulesHtml, /data-key="instructions\.load"/)
    assert.match(rulesHtml, /demo-repo/)
    assert.match(rulesHtml, /data-rl-text/)

    // 2. Tools & Access (Identity)
    const accHtml = await accessPage.draw({
        id: 'default',
        name: 'Tester',
        app: { identity: { id: 'default' }, identities: [{ id: 'default' }], chats: [] },
        get: async (p) => FETCH_MOCKS[p] || null,
    })
    assert.match(accHtml, /data-acc-mode/)
    assert.match(accHtml, /data-acc-item="mcp" data-name="linear"/)
    assert.match(accHtml, /data-acc-item="skills" data-name="deploy"/)
    assert.match(accHtml, /data-acc-promote="release_check"/)
    assert.match(accHtml, /data-acc-cap="web_search"/)
    assert.match(accHtml, /data-acc-cap="browser"/)

    // 3. Channels (real inline channel management, active vs retired)
    const chAnswers = {
        '/api/agent/channels': { channels: [{ account: 'tg-1', title: 'Telegram', state: 'logged_in', pending: [{ code: '123' }] }], kinds: [{ kind: 'telegram', name: { en: 'Telegram' } }] },
    }
    const chActive = await channels.draw({
        id: 'default',
        app: { identity: { id: 'default' }, identities: [{ id: 'default' }] },
        get: async (p) => chAnswers[p] || null,
    })
    assert.match(chActive, /data-act="channel-add"/)
    assert.match(chActive, /data-act="channel-pair"/)
    assert.doesNotMatch(chActive, /data-act="customizations-jump"/)

    const chRetired = await channels.draw({
        id: 'oldbot',
        app: { identity: { id: 'default' }, identities: [{ id: 'oldbot', moved: true }] },
        get: async (p) => chAnswers[p] || null,
    })
    assert.doesNotMatch(chRetired, /data-act="channel-add"|data-act="channel-pair"/)

    // 4. Memory & Learning (policy strip + inline two-pane Memory workbench + clickable BT provenance)
    const learnedCtx = {
        id: 'default',
        app: { identity: { id: 'default' }, identities: [{ id: 'default' }], chats: [] },
        setting: (k) => `<div data-key="${k}"></div>`,
        value: () => '',
        spec: () => ({ title: { en: 'Review model', zh: '反思模型' } }),
        setDirty() {},
        get: async (p) => ({ '/api/app/rules': FETCH_MOCKS['/api/app/rules'], '/api/app/models': { models: [] } }[p] || null),
    }
    const learnedHtml = await learned.draw(learnedCtx)
    assert.match(learnedHtml, /data-key="learning\.mode"/)
    assert.match(learnedHtml, /data-review-model/)
    assert.match(learnedHtml, /data-mem-wb/)
    assert.doesNotMatch(learnedHtml, /data-act="customizations-jump"/)
    const memPane = new MockEl('div')
    memPane.innerHTML = learnedHtml
    learned.wire(learnedCtx, memPane)
    const memDetail = memPane.querySelector('[data-mem-detail]')
    assert.match(memDetail.innerHTML, /data-mem-bt="coding_style"/)

    // 5. Profile & Persona (in-place modal edit for all active identities, MEMORY.md excluded)
    const personaResp = {
        files: [
            { name: 'IDENTITY.md', text: '# Tester\nPrimary bot' },
            { name: 'SOUL.md', text: '# Calm and concise' },
            { name: 'USER.md', text: '' },
            { name: 'MEMORY.md', text: '# Index should be hidden' },
        ],
    }
    const baseProfileCtx = (id, identities) => ({
        id,
        name: id,
        app: { identity: { id: 'default' }, identities },
        value: () => '',
        setting: (k) => `<div data-key="${k}"></div>`,
        get: async (p) => ({
            '/api/app/persona': personaResp,
            '/api/app/about': { folder: `/agents/${id}`, fingerprint: 'fp-123' },
            '/api/app/models': { models: [] },
            '/api/app': { llm: {} },
        }[p] || null),
    })

    const profActive = await profile.draw(baseProfileCtx('default', [{ id: 'default' }]))
    assert.doesNotMatch(profActive, /MEMORY\.md/)
    assert.doesNotMatch(profActive, /data-act="customizations-jump"/)
    assert.match(profActive, /data-act="persona-modal-edit" data-arg="SOUL\.md"/)

    const profRetired = await profile.draw(baseProfileCtx('oldbot', [{ id: 'default' }, { id: 'oldbot', moved: true }]))
    assert.doesNotMatch(profRetired, /data-act="persona-modal-edit"/)

    // Inspector header & split pane CSS rules
    const appCss = readFileSync(new URL('../app.css', import.meta.url), 'utf8')
    assert.match(appCss, /\.cu-ins-head\s*\{[^}]*flex-wrap:\s*wrap;/)
    assert.match(appCss, /\.cu-ins-acts\s*\{[^}]*flex-wrap:\s*wrap;/)
    assert.match(appCss, /\.pg-settings \.pane\.is-split\s*\{/)
    assert.match(appCss, /\.ba-pill\s*\{/)
})
