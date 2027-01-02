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
    assert.equal(resolveSection('packages'), 'packages')
    assert.equal(resolveSection('integrations'), 'mcp')
    assert.equal(resolveSection('connectors'), 'mcp')
    assert.equal(resolveSection('mcp'), 'mcp')
    assert.equal(resolveSection('instructions'), 'rules')
    assert.equal(resolveSection('rules'), 'rules')
    assert.equal(resolveSection('skills'), 'skills')
    assert.equal(resolveSection('memory'), 'learned')
    assert.equal(resolveSection('personalization'), 'profile')
    assert.equal(resolveSection('data'), 'profile')
    assert.equal(resolveSection('access'), 'access')
    assert.equal(resolveSection('capabilities'), 'access')
    assert.equal(resolveSection('tools'), 'access')
    assert.equal(resolveSection('unknown_page'), 'general')
    assert.equal(isIdentityPage('usage'), true)
    assert.equal(isIdentityPage('profile'), true)
    assert.equal(isIdentityPage('access'), true)
    assert.equal(isIdentityPage('learned'), true)
    assert.equal(isIdentityPage('channels'), true)
    assert.equal(isIdentityPage('model'), false)
    assert.equal(isIdentityPage('rules'), false)
    assert.equal(isIdentityPage('skills'), false)
    assert.equal(isIdentityPage('mcp'), false)
    assert.equal(isIdentityPage('packages'), false)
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

test('settings search includes hints, placeholders and the full reference', () => {
    const spec = { title: { en: 'Web search' }, about: { en: 'TAVILY_API_KEY' }, hint: { en: 'Choose a provider', zh: '选择提供商' }, placeholder: { en: 'Provider name', zh: '服务商名称' } }
    const schema = { search: { provider: spec } }
    for (const [query, lang] of [['TAVILY_API_KEY', 'en'], ['Choose a', 'en'], ['选择提供商', 'zh'], ['服务商名称', 'zh']]) {
        assert.equal(searchSettings(schema, {}, query, lang)[0]?.name, 'search.provider')
    }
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

test('SSOT: Settings has no raw i.model partner picker and legacy optimize helpers are removed', () => {
    const appJs = readFileSync(resolve(here, 'app.js'), 'utf8')
    const settingsJs = readFileSync(resolve(here, 'settings.js'), 'utf8')
    const logicJs = readFileSync(resolve(here, 'settings_logic.js'), 'utf8')
    assert.ok(!appJs.includes('function idMenu'), 'app.js must not retain dead legacy idMenu')
    assert.ok(!appJs.includes('[i.id, i.model'), 'app.js must not render raw i.model in Ghost Bot menu')
    assert.ok(!settingsJs.includes('[i.id, i.model'), 'settings.js must not render raw i.model in Settings Ghost Bot picker')
    assert.ok(!logicJs.includes('mergeOptimizeModalItems'), 'settings_logic.js must not retain dead optimize modal helpers')
})
