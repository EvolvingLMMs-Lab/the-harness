import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'

import {
    GLOBAL_PAGES,
    IDENTITY_PAGES,
    ALL_PAGE_IDS,
    resolveSection,
    isIdentityPage,
    sortIdentities,
    filterIdentities,
    identitySubtitle,
    slugifyIdentityId,
    modelVariantTags,
    searchSettings,
    filterUsageRows,
    isIdentityOptimizable,
    pickLightweightReviewModel,
    buildOptimizeRecommendations,
    mergeOptimizeModalItems,
    reconcileOptimizeSessionItems,
    deriveRecommendedBotName,
    sanitizeWorkspaceBotName,
    shortenHomePath,
} from './settings_logic.js'

const here = dirname(fileURLToPath(import.meta.url))
const repoRoot = resolve(here, '../../../../..')

test('SSOT: JS page IDs match backend src/harness/settings.py CATALOG_PAGES', () => {
    const py = readFileSync(resolve(repoRoot, 'src/harness/settings.py'), 'utf8')
    const block = py.match(/CATALOG_PAGES\s*=\s*\(([\s\S]*?)\n\)/)
    assert.ok(block, 'CATALOG_PAGES must exist in src/harness/settings.py')
    const ids = [...block[1].matchAll(/\{"id":\s*"([^"]+)",\s*"scope":\s*"([^"]+)"/g)]
        .map((m) => ({ id: m[1], scope: m[2] }))
    const pyGlobal = ids.filter((x) => x.scope === 'global').map((x) => x.id)
    const pyIdentity = ids.filter((x) => x.scope === 'identity').map((x) => x.id)
    assert.deepEqual(GLOBAL_PAGES, pyGlobal)
    assert.deepEqual(IDENTITY_PAGES, pyIdentity)
    assert.deepEqual(ALL_PAGE_IDS, [...pyGlobal, ...pyIdentity])
})

test('resolveSection resolves legacy aliases cleanly', () => {
    assert.equal(resolveSection('permissions'), 'safety')
    assert.equal(resolveSection('computer'), 'safety')
    assert.equal(resolveSection('packages'), 'integrations')
    assert.equal(resolveSection('connectors'), 'integrations')
    assert.equal(resolveSection('personalization'), 'profile')
    assert.equal(resolveSection('data'), 'profile')
    assert.equal(resolveSection('unknown_page'), 'general')
    assert.equal(isIdentityPage('usage'), true)
    assert.equal(isIdentityPage('profile'), true)
    assert.equal(isIdentityPage('model'), false)
    assert.equal(isIdentityPage('about'), false)
})

test('sortIdentities puts active first, then recently active, then alphabetical', () => {
    const ids = [
        { id: 'grok', name: 'grok', last_active: 100 },
        { id: 'claude', name: 'claude', last_active: 500 },
        { id: 'default', name: 'default', last_active: 50 },
        { id: 'gemini', name: 'gemini', last_active: 200, current: true },
    ]
    const sorted = sortIdentities(ids, 'gemini')
    assert.deepEqual(sorted.map((x) => x.id), ['gemini', 'claude', 'grok', 'default'])
})

test('filterIdentities matches name, id, or model while preserving canonical order', () => {
    const ids = [
        { id: 'alpha', name: 'Code Reviewer', model: 'claude-opus', last_active: 10 },
        { id: 'beta', name: 'Researcher', model: 'gemini-4', last_active: 50, current: true },
    ]
    assert.deepEqual(filterIdentities(ids, 'opus', 'beta').map((x) => x.id), ['alpha'])
    assert.deepEqual(filterIdentities(ids, 'beta', 'beta').map((x) => x.id), ['beta'])
    assert.deepEqual(filterIdentities(ids, '', 'beta').map((x) => x.id), ['beta', 'alpha'])
})

test('modelVariantTags disambiguates bracketed model variants in en and zh', () => {
    assert.equal(modelVariantTags('grok-4.7', 'en'), '')
    assert.equal(modelVariantTags('grok-4.7[context=256k,reasoning effort=high,fast=true]', 'en'), '256k · high effort · Fast')
    assert.equal(modelVariantTags('grok-4.7[context=256k,reasoning effort=high,fast=true]', 'zh'), '256k · 高思考 · 快速')
})

test('searchSettings searches bilingual titles, keys, and options while skipping hidden keys', () => {
    const schema = {
        general: {
            theme: { title: { en: 'Appearance', zh: '外观' }, about: { en: 'light or dark', zh: '亮暗' }, page: 'general', scope: 'global', shown: true },
        },
        model: {
            think_while_acting: { title: { en: 'Deprecated', zh: '废弃' }, page: 'model', scope: 'global', shown: false },
        },
    }
    const own = {
        'agent.daily_budget': { title: { en: 'Daily limit (US$)', zh: '每日额度（美元）' }, page: 'budget', scope: 'identity', shown: true },
    }
    const zhHits = searchSettings(schema, own, '额度', 'zh')
    assert.equal(zhHits.length, 1)
    assert.equal(zhHits[0].name, 'agent.daily_budget')
    assert.equal(zhHits[0].page, 'budget')
    assert.equal(searchSettings(schema, own, 'deprecated', 'en').length, 0)
})

test('filterUsageRows supports search, sorting, hideDeleted, and Top-N pagination', () => {
    const rows = Array.from({ length: 15 }, (_, idx) => ({
        chat: `c-${idx}`,
        title: idx === 0 ? 'Alpha chat' : `Chat ${idx}`,
        calls: idx + 1,
        cost_usd: idx === 1 ? 5.0 : 0.0,
        seconds: (idx + 1) * 10,
        last: 1000 + idx,
        there: idx !== 14,
    }))
    const page1 = filterUsageRows(rows, { sortBy: 'calls', hideDeleted: true, limit: 10 })
    assert.equal(page1.total, 14)
    assert.equal(page1.rows.length, 10)
    assert.equal(page1.more, 4)
    assert.equal(page1.rows[0].chat, 'c-13')

    const byCost = filterUsageRows(rows, { sortBy: 'cost_usd', limit: 5 })
    assert.equal(byCost.rows[0].chat, 'c-1')

    const searched = filterUsageRows(rows, { query: 'alpha', limit: 10 })
    assert.equal(searched.total, 1)
    assert.equal(searched.rows[0].chat, 'c-0')
})

test('slugifyIdentityId creates clean valid ids', () => {
    assert.equal(slugifyIdentityId('My Code Agent!'), 'my-code-agent')
    assert.equal(slugifyIdentityId('  ---Test_01--- '), 'test_01')
})

test('identitySubtitle unifies places count and today cost for every identity without leaking model hash', () => {
    const hash = 'f543bed437cadee0df864cd46273732d5d3689ab0123456789abcdef01234567'
    const claude = { id: 'claude', name: 'claude', model: hash, model_name: 'Claude Opus 4.6', places_count: 2, today_cost_usd: 0.15 }
    const grok = { id: 'grok', name: 'grok', places_count: 1, today_cost_usd: 0.0025 }
    const empty = { id: 'default', name: 'default' }

    assert.equal(identitySubtitle(claude, { lang: 'zh' }), 'claude · 2 个环境 · $0.15 今天')
    assert.equal(identitySubtitle(claude, { lang: 'en' }), 'claude · 2 places · $0.15 today')
    assert.equal(identitySubtitle(grok, { lang: 'en' }), 'grok · 1 place · $0.0025 today')
    assert.equal(identitySubtitle(empty, { lang: 'zh' }), 'default · 0 个环境 · $0.00 今天')
    assert.ok(!identitySubtitle(claude, { lang: 'zh' }).includes('f543bed'))

    const acp = { id: 'gemini', name: 'gemini', places_count: 4, budget_available: false, today_cost_usd: null }
    assert.equal(identitySubtitle(acp, { lang: 'zh' }), 'gemini · 4 个环境')
    assert.equal(identitySubtitle(acp, { lang: 'en' }), 'gemini · 4 places')
    assert.equal(identitySubtitle({ id: 'acp2', places_count: 1, today_cost_usd: null }, { lang: 'en' }), 'acp2 · 1 place')

    const retired = { id: 'deepseek', name: 'DeepSeek', moved: true, places_count: 2, today_cost_usd: 0.42 }
    assert.equal(identitySubtitle(retired, { lang: 'zh' }), 'deepseek · 已停用')
    assert.equal(identitySubtitle(retired, { lang: 'en' }), 'deepseek · Retired')
})

test('sortIdentities places active non-retired identities ahead of retired ones', () => {
    const ids = [
        { id: 'deepseek', name: 'DeepSeek', moved: true, last_active: 999 },
        { id: 'alpha', name: 'Alpha', last_active: 10 },
        { id: 'neon', name: 'Neon', last_active: 50, current: true },
    ]
    assert.deepEqual(sortIdentities(ids, 'neon').map((x) => x.id), ['neon', 'alpha', 'deepseek'])
})

test('filterIdentities matches resolved model_name in addition to id and name', () => {
    const hash = 'f543bed437cadee0df864cd46273732d5d3689ab0123456789abcdef01234567'
    const ids = [
        { id: 'claude', name: 'claude', model: hash, model_name: 'Claude Opus 4.6', last_active: 10 },
        { id: 'gemini', name: 'gemini', model: '', model_name: '', last_active: 20, current: true },
    ]
    assert.deepEqual(filterIdentities(ids, 'opus', 'gemini').map((x) => x.id), ['claude'])
})

test('SSOT: both app.js and settings.js Ghost Bot menus use identitySubtitle', () => {
    const appJs = readFileSync(resolve(here, 'app.js'), 'utf8')
    const settingsJs = readFileSync(resolve(here, 'settings.js'), 'utf8')
    assert.ok(appJs.includes('identitySubtitle('), 'app.js must use identitySubtitle')
    assert.ok(settingsJs.includes('identitySubtitle('), 'settings.js must use identitySubtitle')
    assert.ok(!appJs.includes('[i.id, i.model'), 'app.js must not render raw i.model in Ghost Bot menu')
    assert.ok(!settingsJs.includes('[i.id, i.model'), 'settings.js must not render raw i.model in Settings Ghost Bot picker')
})

test('isIdentityOptimizable requires active non-retired bot and completed onboarding for default', () => {
    assert.equal(isIdentityOptimizable(null), false)
    assert.equal(isIdentityOptimizable({ id: 'default', moved: true }, { onboarded: true }), false)
    assert.equal(isIdentityOptimizable({ id: 'default' }, { onboarded: false }), false)
    assert.equal(isIdentityOptimizable({ id: 'default' }, { onboarded: true }), true)
    assert.equal(isIdentityOptimizable({ id: 'coder' }, { onboarded: false }), true)
    assert.equal(isIdentityOptimizable({ id: 'coder', moved: true }, { onboarded: true }), false)
})

test('pickLightweightReviewModel chooses a lighter same-provider model and ignores others', () => {
    const modelsList = [
        { id: 'm-opus', provider: 'anthropic', model: 'claude-opus-4-6', model_name: 'Claude Opus 4.6', enabled: true },
        { id: 'm-haiku-off', provider: 'anthropic', model: 'claude-haiku-4-5', model_name: 'Claude Haiku 4.5', enabled: false },
        { id: 'm-haiku', provider: 'anthropic', model: 'claude-haiku-4-5', model_name: 'Claude Haiku 4.5', enabled: true },
        { id: 'm-flash', provider: 'gemini', model: 'gemini-2.5-flash', model_name: 'Gemini 2.5 Flash', enabled: true },
    ]
    const picked = pickLightweightReviewModel(modelsList, modelsList[0])
    assert.equal(picked && picked.id, 'm-haiku')

    // Already on a lightweight model -> no recommendation
    assert.equal(pickLightweightReviewModel(modelsList, modelsList[2]), null)

    // Cross-provider lightweight model must not be picked
    assert.equal(pickLightweightReviewModel([modelsList[0], modelsList[3]], modelsList[0]), null)

    // Price-based detection when names have no tier keywords
    const priced = [
        { id: 'p-big', provider: 'custom', model: 'model-alpha', prices: { input: 10 } },
        { id: 'p-cheap', provider: 'custom', model: 'model-beta', prices: { input: 2 } },
    ]
    assert.equal(pickLightweightReviewModel(priced, priced[0])?.id, 'p-cheap')
})

test('buildOptimizeRecommendations covers all 6 deterministic rules and respects ACP budget suppression', () => {
    const schema = {
        'learning.review_model': { title: { en: 'Model for review and dreaming', zh: '回看和 dreaming 用的模型' } },
        'agent.daily_budget': { title: { en: 'Daily limit (US$)', zh: '每日额度（美元）' } },
        'agent.reserve': { title: { en: 'Reserved for you (US$)', zh: '用户预留额度（美元）' } },
        'agent.proactive': {
            title: { en: 'Autonomous mode', zh: '自主运行模式' },
            options: [
                { value: 'on', en: 'On', zh: '打开' },
                { value: 'learn_only', en: 'Only to learn', zh: '只为学习' },
                { value: 'off', en: 'Off', zh: '关闭' },
            ],
        },
        'agent.stale_hours': { title: { en: 'Hours after which events are summarized', zh: '多少小时前的事件合成摘要' } },
        'learning.admission': {
            title: { en: 'Self-authored skill admission', zh: '自生成技能准入策略' },
            options: [
                { value: 'fixture', en: 'Verified by a fixture here', zh: '由这里的夹具验证' },
                { value: 'own_test', en: 'By its own test where nothing is physical', zh: '非物理环境里自测通过' },
            ],
        },
    }
    const modelsList = [
        { id: 'm-opus', provider: 'anthropic', model: 'claude-opus-4-6', model_name: 'Claude Opus 4.6' },
        { id: 'm-haiku', provider: 'anthropic', model: 'claude-haiku-4-5', model_name: 'Claude Haiku 4.5' },
    ]

    // Fresh post-wizard Ghost Bot (API model, no places/channels, unlimited budget)
    const fresh = buildOptimizeRecommendations({
        values: {
            'agent.model': 'm-opus',
            'agent.proactive': 'on',
            'agent.daily_budget': 0,
            'agent.reserve': 0,
            'agent.stale_hours': 0,
            'learning.mode': 'on',
            'learning.review_model': '',
            'learning.admission': 'fixture',
        },
        schema,
        modelsList,
        budgetAvailable: true,
        placesCount: 0,
        channelsCount: 0,
        waitingSkillsCount: 0,
        hasDesktopPlace: false,
        lang: 'zh',
    })
    assert.deepEqual(fresh.map((r) => r.key), ['learning.review_model', 'agent.daily_budget', 'agent.proactive'])
    assert.equal(fresh[0].recommendedValue, 'm-haiku')
    assert.equal(fresh[1].recommendedValue, 2)
    assert.equal(fresh[2].recommendedValue, 'learn_only')
    assert.equal(fresh[2].fromLabel, '打开')
    assert.equal(fresh[2].toLabel, '只为学习')

    // Active Ghost Bot with workspace connected, $4 budget without reserve, stale_hours=0, waiting skill, no desktop
    const active = buildOptimizeRecommendations({
        values: {
            'agent.model': 'm-opus',
            'agent.proactive': 'on',
            'agent.daily_budget': 4,
            'agent.reserve': 0,
            'agent.stale_hours': 0,
            'learning.mode': 'on',
            'learning.review_model': 'm-haiku',
            'learning.admission': 'fixture',
        },
        schema,
        modelsList,
        budgetAvailable: true,
        placesCount: 1,
        channelsCount: 0,
        waitingSkillsCount: 2,
        hasDesktopPlace: false,
        lang: 'en',
    })
    assert.deepEqual(active.map((r) => r.key), ['agent.reserve', 'agent.stale_hours', 'learning.admission'])
    assert.equal(active[0].recommendedValue, 1)
    assert.equal(active[0].toLabel, '$1.00')
    assert.equal(active[1].recommendedValue, 6)
    assert.equal(active[2].recommendedValue, 'own_test')

    // ACP bot (budgetAvailable: false) suppresses daily_budget and reserve recommendations
    const acp = buildOptimizeRecommendations({
        values: { 'agent.proactive': 'on', 'agent.daily_budget': 0, 'agent.reserve': 0, 'learning.mode': 'off' },
        schema,
        budgetAvailable: false,
        placesCount: 1,
        channelsCount: 0,
        lang: 'en',
    })
    assert.deepEqual(acp.map((r) => r.key), ['agent.stale_hours'])

    // Physical desktop connected suppresses learning.admission own_test recommendation
    const withDesktop = buildOptimizeRecommendations({
        values: { 'agent.proactive': 'off', 'learning.mode': 'on', 'learning.admission': 'fixture' },
        schema,
        budgetAvailable: false,
        placesCount: 1,
        waitingSkillsCount: 3,
        hasDesktopPlace: true,
        lang: 'en',
    })
    assert.deepEqual(withDesktop, [])
})

test('mergeOptimizeModalItems handles dismiss fingerprints, undo retention, and manual-edit pruning', () => {
    const schema = {
        'agent.daily_budget': { title: { en: 'Daily limit (US$)', zh: '每日额度（美元）' } },
        'agent.proactive': { title: { en: 'Autonomous mode', zh: '自主运行模式' } },
    }
    const recommendations = [
        { key: 'agent.daily_budget', icon: 'shield', title: 'Daily limit (US$)', currentValue: 0, recommendedValue: 2, fromLabel: 'Unlimited', toLabel: '$2.00' },
        { key: 'agent.proactive', icon: 'bolt', title: 'Autonomous mode', currentValue: 'on', recommendedValue: 'learn_only', fromLabel: 'On', toLabel: 'Only to learn' },
    ]
    const dismissed = { 'agent.daily_budget': 2 }
    const applied = {
        'agent.stale_hours': { hadOwn: false, prevOwn: null, appliedValue: 6, fromLabel: '0h', toLabel: '6h', icon: 'clock', title: 'Stale hours' },
        'agent.reserve': { hadOwn: true, prevOwn: 0, appliedValue: 0.5, fromLabel: '$0.00', toLabel: '$0.50', icon: 'sliders', title: 'Reserve' },
    }
    // User manually changed agent.reserve from 0.5 -> 1.5 outside the modal, while agent.stale_hours stayed at 6
    const values = {
        'agent.daily_budget': 0,
        'agent.proactive': 'on',
        'agent.stale_hours': 6,
        'agent.reserve': 1.5,
    }
    const merged = mergeOptimizeModalItems({ recommendations, dismissed, applied, values, schema, lang: 'en' })
    assert.equal(merged.pendingCount, 1)
    assert.equal(merged.dismissedCount, 1)
    assert.deepEqual(merged.items.map((x) => [x.key, x.state]), [
        ['agent.proactive', 'pending'],
        ['agent.stale_hours', 'accepted'],
    ])
    assert.equal(merged.items[1].hadOwn, false)
    assert.equal(merged.items[1].prevOwn, null)
    assert.ok('agent.stale_hours' in merged.cleanedApplied)
    assert.ok(!('agent.reserve' in merged.cleanedApplied), 'stale applied entry after manual edit must be pruned')
})

test('reconcileOptimizeSessionItems prunes invalidated dependent pending rows without inserting mid-click surprises', () => {
    const session = [
        { key: 'learning.review_model', state: 'pending', recommendedValue: 'm-haiku', fromLabel: 'Opus', toLabel: 'Haiku' },
        { key: 'agent.reserve', state: 'pending', recommendedValue: 0.5, fromLabel: '$0.00', toLabel: '$0.50' },
        { key: 'agent.daily_budget', state: 'pending', recommendedValue: 2, fromLabel: 'Unlimited', toLabel: '$2.00' },
    ]
    // After undoing daily_budget back to 0, agent.reserve is no longer in fresh items; a new key shouldn't jump in either.
    const fresh = [
        { key: 'learning.review_model', state: 'pending', recommendedValue: 'm-haiku', fromLabel: 'Opus', toLabel: 'Haiku' },
        { key: 'agent.daily_budget', state: 'pending', recommendedValue: 2, fromLabel: 'Unlimited', toLabel: '$2.00' },
        { key: 'agent.stale_hours', state: 'pending', recommendedValue: 6, fromLabel: '0h', toLabel: '6h' },
    ]
    const next = reconcileOptimizeSessionItems(session, fresh)
    assert.deepEqual(next.map((x) => x.key), ['learning.review_model', 'agent.daily_budget'])
})

test('deriveRecommendedBotName extracts SOUL.md self-name, skips generic phrases, and falls back to avatar preset', () => {
    assert.equal(deriveRecommendedBotName({ soulText: '# Soul\n你是 小林。\n- 冷静', avatarPreset: 'ghost-cyan' }), '小林')
    assert.equal(deriveRecommendedBotName({ soulText: '# Soul\nYou are Atlas.\n- Calm', avatarPreset: 'ghost-cyan' }), 'Atlas')
    assert.equal(deriveRecommendedBotName({ soulText: '- **Name**: Jarvis\n- Direct', avatarPreset: 'ghost-cyan' }), 'Jarvis')
    // Generic phrases must fall back cleanly to deterministic avatar preset name
    assert.equal(deriveRecommendedBotName({ soulText: '你是一个有耐心的助手。', avatarPreset: 'ghost-lavender' }), 'Iris')
    assert.equal(deriveRecommendedBotName({ soulText: 'You are a helpful assistant.', avatarPreset: 'ghost-mint' }), 'Sage')
    assert.equal(deriveRecommendedBotName({ soulText: '', avatarPreset: 'ghost-cyan' }), 'Nova')
})

test('sanitizeWorkspaceBotName and shortenHomePath format clean ~/.harness/workspaces/<BotName> paths', () => {
    assert.equal(sanitizeWorkspaceBotName('小林 / Code Bot'), '小林-Code-Bot')
    assert.equal(sanitizeWorkspaceBotName('  ..Nova..  '), 'Nova')
    assert.equal(sanitizeWorkspaceBotName('///', 'fallback-id'), 'fallback-id')
    assert.equal(shortenHomePath('/Users/alex/.harness/workspaces/Nova', '/Users/alex'), '~/.harness/workspaces/Nova')
    assert.equal(shortenHomePath('/tmp/custom/workspaces/Nova', '/Users/alex'), '/tmp/custom/workspaces/Nova')
})

test('buildOptimizeRecommendations emits 0-token name, personal workspace move, and project folder recommendations', () => {
    const schema = {
        'agent.workspace_path': { title: { en: 'Personal space folder', zh: '个人空间目录' } },
        'agent.proactive': { title: { en: 'Autonomous mode', zh: '自主运行模式' } },
    }
    const recs = buildOptimizeRecommendations({
        values: { 'agent.proactive': 'on', 'agent.daily_budget': 2, 'agent.reserve': 0.5, 'learning.mode': 'off' },
        schema,
        budgetAvailable: true,
        placesCount: 0,
        channelsCount: 0,
        identityId: 'default',
        identityName: 'default',
        soulText: '# Soul\n- 主动、外向、好奇',
        avatarPreset: 'ghost-cyan',
        workspacesRoot: '/Users/alex/.harness/workspaces',
        currentWorkspacePath: '/Users/alex/.harness/agents/default/workspace',
        homeDir: '/Users/alex',
        folderPlacesCount: 0,
        lang: 'zh',
    })
    assert.deepEqual(recs.map((r) => [r.key, r.actionKind]), [
        ['identity.name', 'rename'],
        ['agent.workspace_path', 'move'],
        ['places.folder', 'pick_project'],
        ['agent.proactive', 'accept'],
    ])
    assert.equal(recs[0].fromLabel, 'default')
    assert.equal(recs[0].toLabel, 'Nova')
    assert.equal(recs[1].fromLabel, '~/.harness/agents/default/workspace')
    assert.equal(recs[1].toLabel, '~/.harness/workspaces/Nova'.replace('Nova', 'default'))
    assert.equal(recs[2].fromLabel, '未连接')
    assert.equal(recs[2].toLabel, '')

    // Name triggers whenever current name mismatches recommendation (even non-default custom name)
    const soulDrift = buildOptimizeRecommendations({
        values: { 'agent.proactive': 'off', 'learning.mode': 'off' },
        schema,
        identityId: 'work',
        identityName: 'OldName',
        soulText: '你是 贾维斯。',
        workspacesRoot: '/Users/alex/.harness/workspaces',
        currentWorkspacePath: '/Users/alex/.harness/workspaces/OldName',
        homeDir: '/Users/alex',
        folderPlacesCount: 1,
        lang: 'zh',
    })
    assert.deepEqual(soulDrift.map((r) => [r.key, r.toLabel]), [['identity.name', '贾维斯']])

    // Reconcile updates pending workspace_path target after rename and prunes proactive after project connect
    const updatedSession = reconcileOptimizeSessionItems(
        [
            { key: 'identity.name', actionKind: 'rename', state: 'accepted', fromLabel: 'default', toLabel: 'Nova', recommendedValue: 'Nova', hadOwn: true, prevOwn: 'default' },
            { key: 'agent.workspace_path', actionKind: 'move', state: 'pending', fromLabel: '~/.harness/agents/default/workspace', toLabel: '~/.harness/workspaces/default', recommendedValue: '/Users/alex/.harness/workspaces/default' },
            { key: 'places.folder', actionKind: 'pick_project', state: 'accepted', fromLabel: '未连接', toLabel: '~/code/app', recommendedValue: 'folder-1', hadOwn: true, prevOwn: null },
            { key: 'agent.proactive', actionKind: 'accept', state: 'pending', fromLabel: '打开', toLabel: '只为学习', recommendedValue: 'learn_only' },
        ],
        [
            { key: 'identity.name', actionKind: 'rename', state: 'accepted', fromLabel: 'default', toLabel: 'Nova', recommendedValue: 'Nova', hadOwn: true, prevOwn: 'default' },
            { key: 'agent.workspace_path', actionKind: 'move', state: 'pending', fromLabel: '~/.harness/agents/default/workspace', toLabel: '~/.harness/workspaces/Nova', recommendedValue: '/Users/alex/.harness/workspaces/Nova' },
            { key: 'places.folder', actionKind: 'pick_project', state: 'accepted', fromLabel: '未连接', toLabel: '~/code/app', recommendedValue: 'folder-1', hadOwn: true, prevOwn: null },
        ],
    )
    assert.deepEqual(updatedSession.map((x) => x.key), ['identity.name', 'agent.workspace_path', 'places.folder'])
    assert.equal(updatedSession[1].toLabel, '~/.harness/workspaces/Nova')
})
