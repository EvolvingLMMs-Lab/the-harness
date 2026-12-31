import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import {
    canManageModules,
    depNamesOf,
    dependencyStatus,
    diffParams,
    filterPackages,
    hasAnyChanged,
    installSource,
    packageRows,
    planChanges,
} from './modules_workbench_logic.js'

const here = path.dirname(fileURLToPath(import.meta.url))

test('registry never shadows a local package and checkout problems are not installable entries', () => {
    const rows = packageRows([{ name: 'alpha', version: '1', enabled: true }],
        [{ name: 'alpha', version: '2' }, { name: 'beta' }], new Map(), { alpha: 'failed', other: 'unavailable' })
    assert.equal(rows.length, 2)
    assert.equal(rows[0].version, '1')
    assert.equal(rows[0].running, false)
    assert.equal(rows[0].problem, 'failed')
    assert.deepEqual(filterPackages(rows, { local: false }).map(r => r.name), ['beta'])
    assert.equal(rows[1].mutable, false)
})

test('metadata, local tags and capability names are searchable with dynamic categories', () => {
    const rows = packageRows([{ name: 'alpha', provides: { user_defined: ['My Nice Tool'] }, tags: ['标签'] }],
        [], new Map([['alpha', ['优先', '标签']]]))
    assert.deepEqual(rows[0].tags, ['标签', 'user_defined', '优先'])
    assert.deepEqual(filterPackages(rows, { query: 'MNT 定', tag: '优先' }), [])
    assert.deepEqual(filterPackages(rows, { query: 'MNT user_def', tag: '优先' }), rows)
    assert.deepEqual(filterPackages(rows, { tag: 'user_defined' }), rows)
    assert.deepEqual(filterPackages(rows, { kind: 'module' }), [])
    assert.deepEqual(filterPackages([], { query: '' }), [])
})

test('presets cannot enable or disable core, project or absent packages', () => {
    const rows = packageRows([{ name: 'core', core: true }, { name: 'project', scope: 'project' },
        { name: 'local', link: true, enabled: false }, { name: 'ordinary', enabled: true }], [{ name: 'missing' }])
    const desired = new Map([['core', false], ['project', false], ['local', true], ['missing', true], ['ordinary', true]])
    assert.deepEqual(planChanges(rows, desired), [{ name: 'local', on: true }])
    assert.deepEqual(filterPackages(rows, { changed: true }).map(p => p.name), ['local'])
    assert.equal(rows[2].updateable, false)
    assert.equal(rows[3].updateable, true)
})

test('source trust is explicit, per source, and only follows the host preview', async () => {
    const calls = []
    const publish = (url, payload) => {
        calls.push(payload)
        assert.equal(url, '/api/app/packages/install')
        return payload.trust ? { ok: true } : { ok: true, data: { needs_trust: true, found: ['x'] } }
    }
    assert.equal(await installSource('x', publish, async () => false), null)
    assert.deepEqual(calls, [{ source: 'x' }])
    await installSource('y', publish, async found => { assert.deepEqual(found, ['x']); return true })
    assert.deepEqual(calls.slice(1), [{ source: 'y' }, { source: 'y', trust: true }])
    const failure = { ok: false, error: 'offline' }
    assert.equal(await installSource('z', () => failure, assert.fail), failure)
})

test('A2.3: dependencyStatus supports both dict depends and array requires', () => {
    const rows = packageRows([
        { name: 'base-on', enabled: true, version: '1.0.0' },
        { name: 'base-off', enabled: false, version: '1.0.0' },
        { name: 'consumer-dict', enabled: false, version: '1.0.0', depends: { 'base-on': '^1.0', 'base-off': '^1.0' } },
        { name: 'consumer-missing', enabled: false, version: '1.0.0', requires: ['base-off', 'not-installed'] },
        { name: 'consumer-ok', enabled: true, version: '1.0.0', depends: { 'base-on': '>=1.0' } },
    ])
    assert.deepEqual(depNamesOf({ depends: { a: '^1', b: '' }, requires: ['b', 'c'] }), ['a', 'b', 'c'])

    const stDict = dependencyStatus(rows[2], rows)
    assert.deepEqual(stDict.disabled, ['base-off'])
    assert.deepEqual(stDict.missing, [])
    assert.equal(stDict.satisfied, false)

    const stMissing = dependencyStatus(rows[3], rows)
    assert.deepEqual(stMissing.disabled, ['base-off'])
    assert.deepEqual(stMissing.missing, ['not-installed'])
    assert.equal(stMissing.satisfied, false)

    const stOk = dependencyStatus(rows[4], rows)
    assert.deepEqual(stOk.disabled, [])
    assert.deepEqual(stOk.missing, [])
    assert.equal(stOk.satisfied, true)
})

test('A2.3: scope_mode, runtime parameter diffs, has_update, and server profiles/tags', () => {
    const specs = [
        { key: 'mod.enabled_feature', kind: 'bool', default: false },
        { key: 'mod.workers', kind: 'int', default: 2 },
        { key: 'mod.mode', kind: 'choice', default: 'auto', choices: ['auto', 'fast'] },
    ]
    assert.deepEqual(diffParams(specs, { 'mod.enabled_feature': false, 'mod.workers': 2 }), [])
    assert.deepEqual(diffParams(specs, { 'mod.enabled_feature': true, 'mod.workers': 4 }), ['mod.enabled_feature', 'mod.workers'])
    assert.deepEqual(diffParams(specs, { 'mod.extra': 'custom' }), ['mod.extra'])

    const rows = packageRows([
        {
            name: 'clean-mod',
            version: '0.1.0',
            enabled: true,
            scope_mode: 'global',
            param_specs: specs,
            params: {},
            has_update: true,
            latest_version: '0.2.0',
        },
        {
            name: 'ws-mod',
            version: '0.1.0',
            enabled: true,
            scope_mode: 'workspace',
            workspace_id: 'ws-main',
            param_specs: specs,
            params: { 'mod.workers': 6 },
        },
    ], [], { 'clean-mod': ['ops'] })

    assert.equal(rows[0].changed, false)
    assert.equal(rows[0].has_update, true)
    assert.equal(rows[0].latest_version, '0.2.0')
    assert.ok(rows[0].tags.includes('ops'))

    assert.equal(rows[1].changed, true)
    assert.equal(rows[1].scope_mode, 'workspace')
    assert.deepEqual(rows[1].changed_params, ['mod.workers'])
    assert.equal(hasAnyChanged(rows), true)
    assert.equal(hasAnyChanged([rows[0]]), false)

    // planChanges accepts plain object states from server profiles
    assert.deepEqual(planChanges(rows, { 'clean-mod': false, 'ws-mod': true }), [{ name: 'clean-mod', on: false }])
})

test('A2.3: modules.manage permission gate helper and zero hardcoded hex in modules_workbench.css', () => {
    assert.equal(canManageModules({ hasPermission: p => p === 'modules.manage' }), true)
    assert.equal(canManageModules({ hasPermission: () => false }), false)
    assert.equal(canManageModules({}), true)

    const css = fs.readFileSync(path.join(here, '..', 'modules_workbench.css'), 'utf8')
    const stripped = css.replace(/\/\*[\s\S]*?\*\//g, '')
    const hexMatches = stripped.match(/#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})\b/g) || []
    assert.deepEqual(hexMatches, [])
})
