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
    assert.equal(resolveSection('personalization'), 'profile')
    assert.equal(resolveSection('data'), 'profile')
    assert.equal(resolveSection('unknown_page'), 'general')
    assert.equal(isIdentityPage('usage'), true)
    assert.equal(isIdentityPage('profile'), true)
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
            theme: { title: { en: 'Appearance', zh: '外观' }, about: { en: 'light or dark', zh: '主题' }, labels: { dark: { en: 'Dark', zh: '深色' } }, page: 'general', scope: 'global', shown: true },
        },
        agent: { workspace_quota_mb: { title: { en: 'Space limit', zh: '空间上限' }, page: 'budget', scope: 'identity', shown: true } },
        model: {
            think_while_acting: { title: { en: 'Deprecated', zh: '废弃' }, page: 'model', scope: 'global', shown: false },
        },
    }
    const zhHits = searchSettings(schema, '主题', 'zh')
    assert.deepEqual(zhHits.map((one) => [one.name, one.page]), [['general.theme', 'general']])
    assert.deepEqual(searchSettings(schema, '深色', 'zh').map((one) => one.name), ['general.theme'])
    // A partner's own setting is on its page of Customize, and not among those of this computer.
    assert.deepEqual(searchSettings(schema, '上限', 'zh'), [])
    assert.equal(searchSettings(schema, 'deprecated', 'en').length, 0)
})

test('settings search includes hints, placeholders and the full reference', () => {
    const spec = { title: { en: 'Web search' }, about: { en: 'TAVILY_API_KEY' }, hint: { en: 'Choose a provider', zh: '选择提供商' }, placeholder: { en: 'Provider name', zh: '服务商名称' } }
    const schema = { search: { provider: spec } }
    for (const [query, lang] of [['TAVILY_API_KEY', 'en'], ['Choose a', 'en'], ['选择提供商', 'zh'], ['服务商名称', 'zh']]) {
        assert.equal(searchSettings(schema, query, lang)[0]?.name, 'search.provider')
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

test('the quota is shown with the time only while nothing is left', async () => {
    const { quotaText, quotaLimit } = await import('./settings_logic.js')
    const { word } = await import('./i18n.js') // in the language of this computer
    const at = new Date(2026, 0, 2, 14, 5).getTime() / 1000
    const none = { limit: null, left: 100, next: null }
    assert.deepEqual(quotaText(none), { limit: word('quota', 'none'), left: '100%' })
    assert.deepEqual(quotaText({ ...none, limit: 10, left: 0, next: at }), { limit: '$10', left: '0% · 14:05' })
    assert.deepEqual(['', '  ', '1', '12.5', '1000'].map(quotaLimit), [null, null, 1, 12.5, 1000])
    assert.deepEqual(['0', '0.5', '1001', '-3', 'x'].map(quotaLimit), Array(5).fill(undefined))
})

test('every way to split what was used adds up to the same', async () => {
    const { withRest } = await import('./settings_logic.js')
    const usage = { calls: { total: 10, unknown: 2 }, cost_usd: 0.3, plan_usd: 1, seconds: 50 }
    const sum = (rows, key) => Number(rows.reduce((all, row) => all + row[key], 0).toFixed(6))
    const chats = [{ chat: 'main', calls: 4, unknown_calls: 0, cost_usd: 0.1, plan_usd: 0, seconds: 20 }]
    const tasks = [{ kind: 'task', id: 'a', calls: 3, unknown_calls: 0, cost_usd: 0.2, plan_usd: 0.5, seconds: 10 }, { kind: 'other', id: '', calls: 3, unknown_calls: 2, cost_usd: 0, plan_usd: 0.5, seconds: 20 }]
    for (const rows of [withRest(chats, usage), withRest(tasks, usage)]) {
        assert.deepEqual(['calls', 'unknown_calls', 'cost_usd', 'plan_usd', 'seconds'].map((key) => sum(rows, key)), [10, 2, 0.3, 1, 50])
        assert.deepEqual(rows.map((row) => row.kind === 'other'), rows.map((_, n) => n === rows.length - 1))
    }
    assert.deepEqual(withRest(chats, { calls: { total: 4 }, cost_usd: 0.1, seconds: 20 }), chats) // nothing is left over
    // Where nothing is told apart there is nothing to show: not one row that says "Other".
    assert.deepEqual([withRest([], usage), withRest([tasks[1]], usage)], [[], []])
})
