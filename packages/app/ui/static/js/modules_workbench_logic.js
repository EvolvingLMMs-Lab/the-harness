// Installed state and registry results are independent host snapshots.
// A checkout's own code isn't an installable or toggleable package.
import { language, word } from './i18n.js'

// What a module says it is for. Its manifest says it in one language: on a Chinese page a module that has no Chinese there has its name only.
export const summaryOf = p => { const text = p.summary || p.shown?.summary || ''; return language() !== 'zh' || /\p{Script=Han}/u.test(text) ? text : '' }
export const tagText = tag => word('brings', tag)

const words = value => (Array.isArray(value) ? value : []).filter(v => typeof v === 'string' && v.trim())
const unique = values => [...new Set(values)]
const registry = source => !source || source === 'registry' || source.startsWith('registry:')

export function packageRows(installed = [], available = [], userTags = new Map(), problems = {}) {
    const names = new Set(installed.map(p => p.name))
    const rows = installed.map(p => [p, true])
    for (const p of available) if (!names.has(p.name) && !p.installed) rows.push([p, false])
    return rows.map(([p, local]) => {
        const capabilities = Object.entries(p.provides || {}).filter(([, names]) => words(names).length)
        const tags = unique([...words(p.tags), ...capabilities.map(([key]) => key), ...words(userTags.get(p.name))])
        const enabled = local && p.enabled !== false
        const problem = p.problem || p.shown?.problem || (Object.hasOwn(problems, p.name) && problems[p.name]) || ''
        const mutable = local && !p.core && p.scope !== 'project'
        return {
            ...p, local, tags, capabilities, enabled, mutable, problem,
            running: enabled && !problem,
            changed: local && (!!p.changed || !!p.link || !registry(p.source) || enabled !== (p.default_enabled ?? true)),
            updateable: mutable && !p.link && registry(p.source),
        }
    })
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

export function filterPackages(rows, { local = true, tag, query = '', changed = false } = {}) {
    const terms = query.toLowerCase().trim().split(/\s+/)
    return rows.filter(p => {
        if (local !== p.local || (tag && !p.tags.includes(tag)) || (changed && !p.changed)) return false
        const text = [p.name, p.summary, ...p.tags, ...p.tags.map(tagText), ...p.capabilities.flatMap(([, names]) => names)].join(' ').toLowerCase()
        return terms.every(term => fuzzy(text, term))
    })
}

export function planChanges(rows, selected) {
    const changes = []
    for (const p of rows) {
        const on = selected.get(p.name)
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
