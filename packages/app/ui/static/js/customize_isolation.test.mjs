// A5.3 Customize 7-subpage partner isolation, unified field engine permissions,
// tri-state usage cost formatting, and numeric zero-value rendering tests.
import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const read = (rel) => fs.readFileSync(path.join(__dirname, rel), 'utf8')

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

const { setLanguage, tt } = await import('./i18n.js')
const {
    createPartnerPageStore,
    isStalePartnerContext,
    canWriteSetting,
    formatUsageCostState,
} = await import('./settings_logic.js')
const { settingRow, wireSettings } = await import('./fields.js')
const {
    createSettingsContext,
    setSettingsDirty,
    isDirty,
    follow,
} = await import('./settings.js')

test('1. createPartnerPageStore strictly isolates partner state, filters, and drafts', () => {
    const store = createPartnerPageStore(() => ({
        memoryQuery: '',
        memoryFilter: 'all',
        selectedMemory: null,
        drafts: {},
        tab: 'chats',
        query: '',
    }))

    const a = store.get('alpha')
    a.memoryQuery = 'deploy'
    a.memoryFilter = 'scoped'
    a.selectedMemory = 'memory:deploy.md'
    a.drafts['memory:deploy.md'] = { text: 'unsaved alpha draft' }
    a.tab = 'models'
    a.query = 'claude'

    const b = store.get('beta')
    assert.equal(b.memoryQuery, '')
    assert.equal(b.memoryFilter, 'all')
    assert.equal(b.selectedMemory, null)
    assert.deepEqual(b.drafts, {})
    assert.equal(b.tab, 'chats')
    assert.equal(b.query, '')

    store.set('beta', { memoryQuery: 'tests', tab: 'tasks' })
    assert.equal(store.get('alpha').memoryQuery, 'deploy')
    assert.equal(store.get('alpha').tab, 'models')
    assert.equal(store.get('alpha').drafts['memory:deploy.md'].text, 'unsaved alpha draft')
    assert.equal(store.get('beta').memoryQuery, 'tests')
    assert.equal(store.get('beta').tab, 'tasks')

    assert.equal(store.has('alpha'), true)
    const freshAlpha = store.reset('alpha')
    assert.equal(freshAlpha.memoryQuery, '')
    assert.equal(store.has('alpha'), false)
    assert.equal(store.get('beta').memoryQuery, 'tests')

    store.clear()
    assert.equal(store.has('beta'), false)
})

test('2. isStalePartnerContext & settings.js late-save / reload / dirty guards', async () => {
    assert.equal(isStalePartnerContext('alpha', 'alpha'), false)
    assert.equal(isStalePartnerContext('alpha', 'beta'), true)
    assert.equal(isStalePartnerContext('alpha', ''), true)
    assert.equal(isStalePartnerContext('', ''), false)

    // editorDirty clears cleanly on partner switch (follow)
    setSettingsDirty(true, 'alpha')
    assert.equal(isDirty(), true)
    follow()
    assert.equal(isDirty(), false)

    // Late save & stale reload guard on createSettingsContext
    const schema = {
        agent: { daily_budget: { scope: 'identity', page: 'budget', type: 'float', default: 0 } },
    }
    const ownSchema = { 'agent.daily_budget': schema.agent.daily_budget }
    const app = {
        identity: { id: 'alpha', name: 'Alpha' },
        identities: [{ id: 'alpha', name: 'Alpha' }, { id: 'beta', name: 'Beta' }],
    }
    let coreState = { values: {}, schema }
    let liveOwn = { partner_id: 'alpha', values: { 'agent.daily_budget': 3 }, own: { 'agent.daily_budget': 3 }, schema: ownSchema }
    let resolveAlpha = null
    const ctxAlpha = createSettingsContext(app, 'budget', {
        getCore: () => coreState,
        setCore: (n) => { coreState = n },
        getOwn: () => liveOwn,
        setOwn: (n) => { liveOwn = n },
        patchFn: () => new Promise((resolve) => {
            resolveAlpha = () => resolve({
                ok: true,
                status: 200,
                data: { partner_id: 'alpha', values: { 'agent.daily_budget': 77 }, own: { 'agent.daily_budget': 77 }, schema: ownSchema },
            })
        }),
    })

    assert.equal(ctxAlpha.isStale(), false)
    const pending = ctxAlpha.save('agent.daily_budget', 77)
    app.identity = { id: 'beta', name: 'Beta' }
    liveOwn = { partner_id: 'beta', values: { 'agent.daily_budget': 5 }, own: { 'agent.daily_budget': 5 }, schema: ownSchema }

    assert.equal(ctxAlpha.isStale(), true)
    resolveAlpha()
    const res = await pending
    assert.equal(res.ok, true)
    assert.equal(liveOwn.partner_id, 'beta')
    assert.equal(liveOwn.values['agent.daily_budget'], 5)

    // Calling reload() on stale partner context returns cleanly without throwing or clobbering
    await ctxAlpha.reload()
    assert.equal(liveOwn.partner_id, 'beta')
})

test('3. canWriteSetting enforces global/partner/self permissions and stays compatible with legacy mocks', () => {
    // Legacy / J3-J4 mock without permission fields -> backward-compatible true
    const legacyApp = { identity: { id: 'alpha' }, identities: [{ id: 'alpha' }] }
    assert.equal(canWriteSetting(legacyApp, 'global'), true)
    assert.equal(canWriteSetting(legacyApp, 'identity', 'alpha'), true)

    // App with hasPermission while me === null (legacy host / pre-boot) -> true
    const preBootApp = { me: null, hasPermission: () => false, identity: { id: 'alpha' } }
    assert.equal(canWriteSetting(preBootApp, 'global'), true)
    assert.equal(canWriteSetting(preBootApp, 'identity', 'alpha'), true)

    // Restricted member: no settings.global.write, no partner.update, has profile.self for self ('u-self')
    const makeApp = (meObj) => ({
        me: meObj,
        identity: { id: 'other-bot' },
        hasPermission: (p) => Array.isArray(meObj.permissions) && meObj.permissions.includes(p),
    })

    const memberApp = makeApp({ participant_id: 'u-self', permissions: ['profile.self'] })
    assert.equal(canWriteSetting(memberApp, 'global'), false)
    assert.equal(canWriteSetting(memberApp, 'identity', 'other-bot'), false)
    assert.equal(canWriteSetting(memberApp, 'identity', 'u-self'), true)

    // Partner manager: can write identity settings for any partner, cannot write global settings
    const managerApp = makeApp({ participant_id: 'u-mgr', permissions: ['partner.update'] })
    assert.equal(canWriteSetting(managerApp, 'global'), false)
    assert.equal(canWriteSetting(managerApp, 'identity', 'other-bot'), true)
    assert.equal(canWriteSetting(managerApp, 'identity', 'u-mgr'), true)

    // Global admin: can write global settings, not identity unless partner.update/profile.self
    const globalOnlyApp = makeApp({ participant_id: 'u-g', permissions: ['settings.global.write'] })
    assert.equal(canWriteSetting(globalOnlyApp, 'global'), true)
    assert.equal(canWriteSetting(globalOnlyApp, 'identity', 'other-bot'), false)
})

test('4. Shared field engine (fields.js + settings.js) renders read-only controls and blocks writes across global, partner, and search scopes', async () => {
    const schema = {
        general: {
            language: { scope: 'global', page: 'general', type: 'choice', choices: ['en', 'zh'], default: 'en' },
        },
        learning: {
            active_minutes: { scope: 'global', page: 'learned', type: 'int', bounds: [1, 120], default: 30 },
        },
        agent: {
            daily_budget: { scope: 'identity', page: 'budget', type: 'float', bounds: [0, 10000], default: 0 },
            improvement_program: { scope: 'identity', page: 'profile', type: 'bool', default: false },
        },
    }
    const ownSchema = {
        'agent.daily_budget': schema.agent.daily_budget,
        'agent.improvement_program': schema.agent.improvement_program,
    }
    const calls = []
    const patchMock = async (url, body) => {
        calls.push({ url, body })
        return { ok: true, status: 200, data: { values: {} } }
    }

    // Participant can update partners (`partner.update`) but CANNOT write global settings
    const app = {
        me: { participant_id: 'u-1', permissions: ['partner.update'] },
        identity: { id: 'alpha', name: 'Alpha' },
        identities: [{ id: 'alpha', name: 'Alpha' }],
        hasPermission: (p) => p === 'partner.update',
    }
    const coreState = { values: { general: { language: 'en' }, learning: { active_minutes: 30 } }, schema }
    const ownState = { values: { 'agent.daily_budget': 0, 'agent.improvement_program': true }, schema: ownSchema }

    // Even on identity page `learned` or in search results, global field is disabled and identity field is enabled
    const ctx = createSettingsContext(app, 'learned', {
        getCore: () => coreState,
        getOwn: () => ownState,
        patchFn: patchMock,
        postFn: patchMock,
    })
    assert.equal(ctx.canWriteGlobal, false)
    assert.equal(ctx.canWriteIdentity, true)

    const globalRowHtml = ctx.setting('learning.active_minutes')
    assert.match(globalRowHtml, /data-disabled="true"/)
    assert.match(globalRowHtml, /is-readonly/)
    assert.match(globalRowHtml, /<input type="number"[^>]*disabled aria-disabled="true"/)

    const identityRowHtml = ctx.setting('agent.daily_budget')
    assert.doesNotMatch(identityRowHtml, /data-disabled="true"/)
    assert.match(identityRowHtml, /value="0"/)

    // Direct save of global setting returns 403 permission_denied without making any network call
    const denied = await ctx.save('learning.active_minutes', 45)
    assert.equal(denied.ok, false)
    assert.equal(denied.status, 403)
    assert.equal(denied.code, 'permission_denied')
    assert.equal(calls.length, 0)

    // Saving identity setting routes cleanly to /api/settings/identity/alpha
    const allowed = await ctx.save('agent.daily_budget', 5)
    assert.equal(allowed.ok, true)
    assert.equal(calls.length, 1)
    assert.equal(calls[0].url, '/api/settings/identity/alpha')

    // wireSettings skips disabled rows and never fires save()
    let saveInvoked = 0
    let wiredToggleClick = null
    const disabledRow = {
        dataset: { name: 'agent.improvement_program', type: 'bool', disabled: 'true' },
        querySelector: (sel) => {
            if (sel === '.tog') return { disabled: true, set onclick(fn) { wiredToggleClick = fn } }
            return null
        },
    }
    wireSettings({ querySelectorAll: () => [disabledRow] }, async () => { saveInvoked += 1; return { ok: true } })
    assert.equal(wiredToggleClick, null)
    assert.equal(saveInvoked, 0)

    // settingRow renders disabled state across bool, choice, rules, and textarea controls
    const boolHtml = settingRow({ name: 'a.b', spec: { type: 'bool' }, value: true, disabled: true })
    assert.match(boolHtml, /class="tog on"[^>]*disabled aria-disabled="true"/)
    const choiceHtml = settingRow({ name: 'a.c', spec: { type: 'choice', choices: ['x', 'y'] }, value: 'x', disabled: true })
    assert.match(choiceHtml, /class="select-btn"[^>]*disabled[^>]*aria-disabled="true"/)
    const rulesHtml = settingRow({ name: 'a.r', spec: { type: 'rules' }, value: ['one'], disabled: true })
    assert.match(rulesHtml, /data-rules[^>]*disabled aria-disabled="true"/)
    const areaHtml = settingRow({ name: 'a.t', spec: { type: 'text' }, value: 'hi', long: true, disabled: true })
    assert.match(areaHtml, /<textarea[^>]*disabled aria-disabled="true"/)
})

test('5. formatUsageCostState strictly separates no_data, unpriced/plan/local, and priced (including $0.00)', () => {
    const zh = { lang: 'zh' }
    const en = { lang: 'en' }

    const noData = formatUsageCostState({ calls: { total: 0, priced: 0, plan: 0, unpriced: 0 }, cost_usd: 0 }, zh)
    assert.equal(noData.state, 'no_data')
    assert.equal(noData.text, '暂无数据')
    assert.equal(formatUsageCostState({ calls: { total: 0 }, cost_usd: 0 }, en).text, 'No data')

    const unpriced = formatUsageCostState({ calls: { total: 4, priced: 0, plan: 0, unpriced: 4 }, cost_usd: 0 }, zh)
    assert.equal(unpriced.state, 'unpriced')
    assert.equal(unpriced.text, '未计价')
    assert.equal(formatUsageCostState({ calls: { total: 4, priced: 0, unpriced: 4 }, cost_usd: 0 }, en).text, 'Unpriced')

    const inPlan = formatUsageCostState({ calls: { total: 3, priced: 0, plan: 3, unpriced: 0 }, cost_usd: 0, plan_usd: 0.4 }, zh)
    assert.equal(inPlan.state, 'unpriced')
    assert.equal(inPlan.kind, 'plan')
    assert.equal(inPlan.text, '订阅内')

    const localRow = formatUsageCostState({ calls: 2, cost_usd: 0, basis: 'local' }, en)
    assert.equal(localRow.state, 'unpriced')
    assert.equal(localRow.kind, 'local')
    assert.equal(localRow.text, 'Local')

    const zeroPriced = formatUsageCostState({ calls: { total: 2, priced: 2, plan: 0, unpriced: 0 }, cost_usd: 0 }, zh)
    assert.equal(zeroPriced.state, 'priced')
    assert.equal(zeroPriced.text, '$0.00')

    const nonZeroPriced = formatUsageCostState({ calls: { total: 5, priced: 5 }, cost_usd: 1.25 }, en)
    assert.equal(nonZeroPriced.state, 'priced')
    assert.equal(nonZeroPriced.text, '$1.25')
})

test('6. Numeric zero-value rendering preserves "0", unit, valid bounds, and zeroHint', () => {
    setLanguage('zh')
    try {
        const html = settingRow({
            name: 'agent.daily_budget',
            spec: { type: 'float', title: { en: 'Daily limit (US$)', zh: '每日额度（美元）' }, bounds: [0, 10000], hint: { en: 'Resets at midnight', zh: '午夜重置' } },
            value: 0,
            unit: 'US$',
            showBounds: true,
            zeroHint: tt('0 = 不限', '0 = no limit'),
        })
        assert.match(html, /<input type="number"[^>]*min="0" max="10000"[^>]*value="0"/)
        assert.ok(html.includes('午夜重置'))
        assert.ok(html.includes('0–10000 US$'))
        assert.ok(html.includes('0 = 不限'))
    } finally {
        setLanguage('en')
    }
})

test('7. Partner customize pages enforce permissions, fallback persona_summary, and tri-state usage markup', async (t) => {
    t.mock.method(globalThis, 'fetch', async () => ({ ok: true, json: async () => ({}) }))
    const profilePage = await import('./pages/profile.js')
    const accessPage = await import('./pages/access.js')
    const learnedPage = await import('./pages/learned.js')
    const budgetPage = await import('./pages/budget.js')
    const usagePage = await import('./pages/usage.js')

    // 7a. profile.js uses partners.update for rename, refreshes shell, and falls back to persona_summary when /api/app/persona is null
    const profileSrc = read('./pages/profile.js')
    assert.match(profileSrc, /partners\.update\(\s*partnerId,\s*\{\s*display_name/)
    assert.match(profileSrc, /reloadIdentities/)
    assert.match(profileSrc, /refreshShell/)

    const profileRoHtml = await profilePage.draw({
        id: 'beta',
        name: 'Beta',
        canWriteIdentity: false,
        canWriteGlobal: false,
        app: { identity: { id: 'beta' }, identities: [{ id: 'beta', name: 'Beta', persona_summary: 'Calm reviewer' }] },
        get: async (url) => (url === '/api/app/persona' ? null : {}),
        value: () => '',
        setting: (name, opts) => settingRow({ name, spec: { type: 'bool' }, value: false, ...opts }),
    })
    assert.ok(profileRoHtml.includes('data-persona-summary'))
    assert.ok(profileRoHtml.includes('Calm reviewer'))
    assert.match(profileRoHtml, /data-rename[^>]*>[\s\S]*?<input type="text"[^>]*disabled aria-disabled="true"/)
    assert.doesNotMatch(profileRoHtml, /data-persona-summary-save/)

    // 7b. access.js disables controls in read-only mode and reloads server state on failure
    const accessSrc = read('./pages/access.js')
    assert.match(accessSrc, /if\s*\(!r\.ok\)\s*\{[\s\S]*?ctx\.reload\(\)/)
    const accessRoHtml = await accessPage.draw({
        id: 'beta',
        name: 'Beta',
        canWriteIdentity: false,
        app: { identities: [{ id: 'beta', name: 'Beta' }] },
        get: async () => ({
            access: { mode: 'all', mcp: { allow: [], deny: [] }, skills: { allow: [], deny: [] }, capabilities: {} },
            mcp_servers: [{ name: 'github', title: 'GitHub', enabled: true }],
            global_skills: [],
            learned_skills: [],
            capabilities: {},
            catalog: { modes: [{ value: 'all', en: 'Inherit' }], capabilities: [] },
        }),
    })
    assert.match(accessRoHtml, /data-acc-mode[^>]*aria-disabled="true"/)
    assert.match(accessRoHtml, /data-acc-item="mcp"[^>]*data-label="GitHub"[^>]*disabled aria-disabled="true"/)

    // 7c. learned.js hides New button in read-only mode
    const learnedRoHtml = await learnedPage.draw({
        id: 'beta',
        name: 'Beta',
        canWriteIdentity: false,
        canWrite: () => false,
        app: { identity: { id: 'beta' }, identities: [{ id: 'beta', name: 'Beta' }] },
        get: async (url) => (url === '/api/app/rules' ? { files: [] } : { models: [] }),
        spec: () => ({ type: 'text' }),
        value: () => '',
        setting: () => '',
    })
    assert.doesNotMatch(learnedRoHtml, /data-mem-new/)

    // 7d. budget.js displays zero-value semantics and disables controls in read-only mode
    const budgetRoHtml = await budgetPage.draw({
        id: 'beta',
        name: 'Beta',
        canWriteIdentity: false,
        app: { identities: [{ id: 'beta', name: 'Beta' }] },
        get: async () => ({ places: [] }),
        setting: (name, opts) => settingRow({
            name,
            spec: { type: name === 'agent.daily_calls' ? 'int' : 'float', bounds: [0, 1000] },
            value: 0,
            ...opts,
        }),
    })
    assert.match(budgetRoHtml, /data-name="agent\.daily_budget"[^>]*data-disabled="true"/)
    assert.ok(budgetRoHtml.includes('0 = no limit'))
    assert.ok(budgetRoHtml.includes('0 = none'))
    assert.match(budgetRoHtml, /data-act="computer-connect"[^>]*disabled aria-disabled="true"/)

    // 7e. usage.js renders no_data, unpriced, and priced ($0.00) distinctly and disables Raise when read-only
    const drawUsage = (payload, canWriteIdentity = true) => usagePage.draw({
        id: payload._id || 'alpha',
        name: 'Alpha',
        canWriteIdentity,
        app: { identity: { id: payload._id || 'alpha' }, identities: [{ id: payload._id || 'alpha', name: 'Alpha' }] },
        get: async () => payload,
    })
    const uNoData = await drawUsage({ _id: 'u1', calls: { total: 0, priced: 0, plan: 0, unpriced: 0 }, cost_usd: 0, days: [], today: {} })
    assert.match(uNoData, /data-cost-state="no_data">No data</)

    const uUnpriced = await drawUsage({ _id: 'u2', calls: { total: 3, priced: 0, plan: 0, unpriced: 3 }, cost_usd: 0, days: [], today: {} })
    assert.match(uUnpriced, /data-cost-state="unpriced">Unpriced</)

    const uZeroPriced = await drawUsage({ _id: 'u3', calls: { total: 2, priced: 2, plan: 0, unpriced: 0 }, cost_usd: 0, days: [], today: { daily_budget: 5, cost_usd: 0, left_usd: 5 } }, false)
    assert.match(uZeroPriced, /data-cost-state="priced">\$0\.00</)
    assert.match(uZeroPriced, /data-act="usage-raise" disabled aria-disabled="true"/)
})
