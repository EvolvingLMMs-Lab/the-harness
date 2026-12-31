// Installed state and registry results are independent host snapshots.
// A checkout's own code isn't an installable or toggleable package.
const words = value => (Array.isArray(value) ? value : []).filter(v => typeof v === 'string' && v.trim())
const unique = values => [...new Set(values)]
const registry = source => !source || source === 'registry' || source.startsWith('registry:')

export function valuesEqual(a, b) {
    if (typeof a === 'boolean' || typeof b === 'boolean') return typeof a === typeof b && a === b
    if (typeof a === 'number' && typeof b === 'number') return a === b
    if (a === b) return true
    if (a && b && typeof a === 'object' && typeof b === 'object') {
        try { return JSON.stringify(a) === JSON.stringify(b) } catch { return false }
    }
    return false
}

export function depNamesOf(pkg) {
    if (!pkg || typeof pkg !== 'object') return []
    const out = []
    const seen = new Set()
    const push = name => {
        if (typeof name !== 'string') return
        const clean = name.trim()
        if (!clean || seen.has(clean)) return
        seen.add(clean)
        out.push(clean)
    }
    if (Array.isArray(pkg.depends)) {
        for (const item of pkg.depends) push(item)
    } else if (pkg.depends && typeof pkg.depends === 'object') {
        for (const key of Object.keys(pkg.depends)) push(key)
    }
    if (Array.isArray(pkg.requires)) {
        for (const item of pkg.requires) push(item)
    }
    return out
}

export function diffParams(paramSpecs = [], params = {}) {
    if (!params || typeof params !== 'object') return []
    const specs = Array.isArray(paramSpecs) ? paramSpecs : []
    const specByKey = new Map(specs.filter(s => s && typeof s.key === 'string' && s.key).map(s => [s.key, s]))
    const changed = []
    for (const spec of specs) {
        if (!spec || typeof spec.key !== 'string' || !spec.key) continue
        if (Object.hasOwn(params, spec.key) && params[spec.key] !== undefined && !valuesEqual(params[spec.key], spec.default)) {
            changed.push(spec.key)
        }
    }
    for (const key of Object.keys(params).sort()) {
        if (!specByKey.has(key) && params[key] !== undefined) changed.push(key)
    }
    return changed
}

function readUserTags(userTags, name) {
    if (!userTags) return []
    if (userTags instanceof Map) return words(userTags.get(name))
    if (typeof userTags === 'object') return words(userTags[name])
    return []
}

export function packageRows(installed = [], available = [], userTags = new Map(), problems = {}) {
    const names = new Set(installed.map(p => p.name))
    const rows = installed.map(p => [p, true])
    for (const p of available) if (!names.has(p.name) && !p.installed) rows.push([p, false])
    return rows.map(([p, local]) => {
        const capabilities = Object.entries(p.provides || {}).filter(([, items]) => words(items).length)
        const ownUserTags = unique([...words(p.user_tags), ...readUserTags(userTags, p.name)])
        const tags = unique([...words(p.tags), ...capabilities.map(([key]) => key), ...ownUserTags])
        const enabled = local && p.enabled !== false
        const problem = p.problem || p.shown?.problem || (Object.hasOwn(problems, p.name) && problems[p.name]) || ''
        const mutable = local && !p.core && p.scope !== 'project'
        const scope_mode = p.scope_mode === 'workspace' ? 'workspace' : 'global'
        const workspace_id = typeof p.workspace_id === 'string' ? p.workspace_id : ''
        const params = p.params && typeof p.params === 'object' ? { ...p.params } : {}
        const param_specs = Array.isArray(p.param_specs) ? p.param_specs : []
        const changed_params = Array.isArray(p.changed_params) ? [...p.changed_params] : diffParams(param_specs, params)
        const requires = depNamesOf(p)
        const depends = p.depends && !Array.isArray(p.depends) && typeof p.depends === 'object'
            ? { ...p.depends }
            : Object.fromEntries(requires.map(d => [d, '']))
        const has_update = Boolean(p.has_update)
        const latest_version = typeof p.latest_version === 'string' ? p.latest_version : ''
        const default_enabled = p.default_enabled ?? true
        return {
            ...p,
            local,
            tags,
            user_tags: ownUserTags,
            capabilities,
            enabled,
            mutable,
            problem,
            depends,
            requires,
            scope_mode,
            workspace_id,
            params,
            param_specs,
            changed_params,
            default_enabled,
            has_update,
            latest_version,
            running: enabled && !problem,
            changed: local && (
                !!p.changed
                || !!p.link
                || !registry(p.source)
                || enabled !== default_enabled
                || scope_mode !== 'global'
                || changed_params.length > 0
            ),
            updateable: mutable && !p.link && registry(p.source),
            module: p.kind === 'module' || p.type === 'module',
        }
    })
}

export function dependencyStatus(pkg, rows = []) {
    const required = depNamesOf(pkg)
    const localByName = new Map()
    for (const row of rows || []) {
        if (row && row.local && row.name) localByName.set(row.name, row)
    }
    const disabled = []
    const missing = []
    for (const dep of required) {
        const found = localByName.get(dep)
        if (!found) missing.push(dep)
        else if (!found.enabled) disabled.push(dep)
    }
    return {
        required,
        disabled,
        missing,
        satisfied: disabled.length === 0 && missing.length === 0,
    }
}

export function hasAnyChanged(rows = []) {
    return (rows || []).some(p => Boolean(p && p.local && p.changed))
}

export function canManageModules(app) {
    if (app && typeof app.hasPermission === 'function') {
        return Boolean(app.hasPermission('modules.manage'))
    }
    return true
}

function fuzzy(haystack, query) {
    let i = 0
    for (const c of query) {
        const at = haystack.indexOf(c, i)
        if (at < 0) return false
        i = at + 1
    }
    return true
}

export function filterPackages(rows, { local = true, tag, query = '', changed = false, kind = '' } = {}) {
    const terms = query.toLowerCase().trim().split(/\s+/)
    return rows.filter(p => {
        if (local !== p.local || (tag && !p.tags.includes(tag)) || (changed && !p.changed)) return false
        if (kind && p.module !== (kind === 'module')) return false
        const text = [p.name, p.summary, ...p.tags, ...p.capabilities.flatMap(([, names]) => names)].join(' ').toLowerCase()
        return terms.every(term => fuzzy(text, term))
    })
}

export function planChanges(rows, selected) {
    const map = selected instanceof Map
        ? selected
        : new Map(Array.isArray(selected) ? selected : Object.entries(selected || {}))
    const changes = []
    for (const p of rows) {
        const on = map.get(p.name)
        if (p.mutable && typeof on === 'boolean' && on !== p.enabled) changes.push({ name: p.name, on })
    }
    return changes
}

// A custom source gets no trust bit until the person has read this host's
// description of its contents and explicitly accepted this specific source.
export async function installSource(source, post, approve) {
    const url = '/api/app/packages/install'
    const first = await post(url, { source })
    if (!first.ok || !first.data?.needs_trust) return first
    if (!await approve(first.data.found || [], first.data.problems || [])) return null
    return post(url, { source, trust: true })
}
