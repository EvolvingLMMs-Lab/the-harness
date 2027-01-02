// A1.3 Frontend SSOT & Dual-Scope Contract Tests (J1-J4).
import test from 'node:test'
import assert from 'node:assert/strict'

if (!globalThis.location) globalThis.location = { search: '', origin: 'http://localhost' }
if (!globalThis.document) {
    globalThis.document = {
        documentElement: { lang: 'en' },
        querySelector: () => null,
        querySelectorAll: () => [],
    }
}
if (!globalThis.navigator) Object.defineProperty(globalThis, 'navigator', { value: { language: 'en' }, configurable: true })
if (!globalThis.localStorage) {
    const map = new Map()
    globalThis.localStorage = {
        getItem: (k) => (map.has(k) ? map.get(k) : null),
        setItem: (k, v) => { map.set(k, String(v)) },
        removeItem: (k) => { map.delete(k) },
    }
}

const {
    GLOBAL_PAGES,
    IDENTITY_PAGES,
    ALL_PAGE_IDS,
    applyCatalog,
    getCatalogPages,
    catalogPageTitle,
    resolveSection,
    isIdentityPage,
    isGlobalPage,
    scopeOfSetting,
} = await import('./settings_logic.js')
const { CUSTOMIZE_TABS, isPartnerPage } = await import('./shell_logic.js')
const { renderNav, createSettingsContext } = await import('./settings.js')

test('J1: scope conflict regression lock — CUSTOMIZE_TABS excludes rules/skills/mcp and global Settings nav includes all 8 global pages', () => {
    const tabIds = CUSTOMIZE_TABS.filter(Boolean).map((t) => t[0])
    for (const globalOnly of ['rules', 'skills', 'mcp', 'packages', 'general', 'model', 'safety', 'about']) {
        assert.ok(!tabIds.includes(globalOnly), `CUSTOMIZE_TABS must not include global page ${globalOnly}`)
    }
    assert.deepEqual(tabIds, [
        'appearance',
        'profile',
        'access',
        'learned',
        'channels',
        'budget',
        'usage',
        'modules',
        'tree',
    ])

    for (const pageId of ALL_PAGE_IDS) {
        assert.equal(isPartnerPage(pageId), isIdentityPage(pageId), `isPartnerPage(${pageId}) must equal isIdentityPage(${pageId})`)
    }
    assert.equal(isPartnerPage('appearance'), false)
    assert.equal(isPartnerPage('modules'), false)
    assert.equal(isPartnerPage('tree'), false)

    const navHtml = renderNav({ identity: { id: 'p1', name: 'P1' }, identities: [] }, 'rules')
    const navIds = [...navHtml.matchAll(/data-arg="([^"]+)"/g)].map((m) => m[1])
    assert.deepEqual(navIds, GLOBAL_PAGES.filter((id) => id !== 'packages'))
    assert.ok(!navIds.includes('packages'), 'duplicate Packages tab is unified under Customize › Modules & Extensions')
    for (const idPage of IDENTITY_PAGES) {
        assert.ok(!navIds.includes(idPage), `Global Settings nav must not include identity page ${idPage}`)
    }
})

test('J2: applyCatalog dynamically updates runtime pages, scopes, aliases, and localized titles from server catalog', () => {
    try {
        applyCatalog({
            pages: [
                { id: 'general', scope: 'global', title: { en: 'General', zh: '通用设置' }, aliases: ['main'], keys: ['general.theme'] },
                { id: 'ext_lab', scope: 'global', title: { en: 'Extension Lab', zh: '扩展实验室' }, aliases: ['lab'], keys: ['ext_lab.on'] },
                { id: 'profile', scope: 'identity', title: { en: 'Persona', zh: '伙伴人设' }, aliases: ['bio'], keys: ['agent.model'] },
            ],
        })

        assert.deepEqual(getCatalogPages('global').map((p) => p.id), ['general', 'ext_lab'])
        assert.deepEqual(getCatalogPages('identity').map((p) => p.id), ['profile'])
        assert.equal(isGlobalPage('ext_lab'), true)
        assert.equal(isIdentityPage('ext_lab'), false)
        assert.equal(isIdentityPage('profile'), true)
        assert.equal(isPartnerPage('profile'), true)
        assert.equal(resolveSection('lab'), 'ext_lab')
        assert.equal(resolveSection('bio'), 'profile')
        assert.equal(catalogPageTitle('ext_lab', 'zh'), '扩展实验室')
        assert.equal(catalogPageTitle('profile', 'en'), 'Persona')
    } finally {
        applyCatalog(null)
    }

    // Restored cleanly to defaults
    assert.deepEqual(getCatalogPages('global').map((p) => p.id), GLOBAL_PAGES)
    assert.deepEqual(getCatalogPages('identity').map((p) => p.id), IDENTITY_PAGES)
})

test('J3: scopeOfSetting and save() route strictly by declared field scope, never by current page', async () => {
    const schema = {
        general: {
            language: { scope: 'global', page: 'general', type: 'choice', default: 'system' },
        },
        learning: {
            // Lives on identity page `learned`, but its declared scope is `global`!
            active_minutes: { scope: 'global', page: 'learned', type: 'int', default: 30 },
            mode: { scope: 'identity', page: 'learned', type: 'choice', default: 'on' },
        },
        agent: {
            daily_budget: { scope: 'identity', page: 'budget', type: 'float', default: 0.0 },
        },
    }
    const ownSchema = {
        'agent.daily_budget': { scope: 'identity', page: 'budget', type: 'float', default: 0.0 },
        'learning.mode': { scope: 'identity', page: 'learned', type: 'choice', default: 'on' },
    }

    assert.equal(scopeOfSetting('general.language', schema, ownSchema), 'global')
    assert.equal(scopeOfSetting('learning.active_minutes', schema, ownSchema), 'global')
    assert.equal(scopeOfSetting('agent.daily_budget', schema, ownSchema), 'identity')
    assert.equal(scopeOfSetting('learning.mode', schema, ownSchema), 'identity')

    const calls = []
    let coreState = { values: { general: { language: 'en' }, learning: { active_minutes: 30 } }, schema }
    let ownState = { values: { 'agent.daily_budget': 2.0, 'learning.mode': 'on' }, own: {}, schema: ownSchema }
    const app = { identity: { id: 'alpha', name: 'Alpha' }, identities: [{ id: 'alpha', name: 'Alpha' }] }

    const patchMock = async (path, body) => {
        calls.push({ method: 'PATCH', path, body })
        if (path === '/api/settings/global') {
            return { ok: true, status: 200, data: { ok: true, values: { ...coreState.values, ...body } } }
        }
        return { ok: true, status: 200, data: { ok: true, values: { ...ownState.values, ...body }, own: { ...body } } }
    }

    // Even while open on identity page `learned`, saving `learning.active_minutes` (scope=global) MUST hit /api/settings/global
    const learnedCtx = createSettingsContext(app, 'learned', {
        getCore: () => coreState,
        setCore: (next) => { coreState = next },
        getOwn: () => ownState,
        setOwn: (next) => { ownState = next },
        patchFn: patchMock,
        postFn: async () => { throw new Error('unexpected POST fallback') },
    })
    await learnedCtx.save('learning.active_minutes', 45)

    // Even while open on global page `general` (e.g. from search pane), saving `agent.daily_budget` (scope=identity) MUST hit /api/settings/identity/alpha
    const generalCtx = createSettingsContext(app, 'general', {
        getCore: () => coreState,
        setCore: (next) => { coreState = next },
        getOwn: () => ownState,
        setOwn: (next) => { ownState = next },
        patchFn: patchMock,
        postFn: async () => { throw new Error('unexpected POST fallback') },
    })
    await generalCtx.save('agent.daily_budget', 8.5)

    assert.deepEqual(calls, [
        { method: 'PATCH', path: '/api/settings/global', body: { learning: { active_minutes: 45 } } },
        { method: 'PATCH', path: '/api/settings/identity/alpha', body: { 'agent.daily_budget': 8.5 } },
    ])
})

test('J4: switching partner mid-save prevents late response from polluting next partner state', async () => {
    const schema = {
        agent: {
            daily_budget: { scope: 'identity', page: 'budget', type: 'float', default: 0.0 },
        },
    }
    const ownSchema = {
        'agent.daily_budget': { scope: 'identity', page: 'budget', type: 'float', default: 0.0 },
    }
    const app = {
        identity: { id: 'alpha', name: 'Alpha' },
        identities: [
            { id: 'alpha', name: 'Alpha' },
            { id: 'beta', name: 'Beta' },
        ],
    }
    let coreState = { values: {}, schema }
    let liveOwn = {
        partner_id: 'alpha',
        values: { 'agent.daily_budget': 1.0 },
        own: { 'agent.daily_budget': 1.0 },
        schema: ownSchema,
    }

    let resolveSlowAlpha = null
    const slowPatch = (path, body) => new Promise((resolve) => {
        resolveSlowAlpha = () => resolve({
            ok: true,
            status: 200,
            data: {
                partner_id: 'alpha',
                values: { 'agent.daily_budget': body['agent.daily_budget'] },
                own: { 'agent.daily_budget': body['agent.daily_budget'] },
                schema: ownSchema,
            },
        })
    })

    const ctxAlpha = createSettingsContext(app, 'budget', {
        getCore: () => coreState,
        setCore: (next) => { coreState = next },
        getOwn: () => liveOwn,
        setOwn: (next) => { liveOwn = next },
        patchFn: slowPatch,
        postFn: async () => { throw new Error('unexpected POST fallback') },
    })

    // Start slow save for partner Alpha
    const inFlight = ctxAlpha.save('agent.daily_budget', 99.0)
    assert.equal(typeof resolveSlowAlpha, 'function')

    // User switches to partner Beta before Alpha's PATCH completes
    app.identity = { id: 'beta', name: 'Beta' }
    liveOwn = {
        partner_id: 'beta',
        values: { 'agent.daily_budget': 2.0 },
        own: { 'agent.daily_budget': 2.0 },
        schema: ownSchema,
    }

    // Now Alpha's late response arrives
    resolveSlowAlpha()
    const res = await inFlight
    assert.equal(res.ok, true)

    // Beta's live own state must remain completely untouched
    assert.equal(liveOwn.partner_id, 'beta')
    assert.equal(liveOwn.values['agent.daily_budget'], 2.0)
    assert.equal(liveOwn.own['agent.daily_budget'], 2.0)
})
