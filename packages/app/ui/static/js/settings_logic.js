// Pure settings helpers shared by Settings UI and tests (zero DOM dependencies).
// Mirrors canonical page structure from src/harness/settings.py (CATALOG_PAGES).
import { when, word } from './i18n.js'
import { QUOTA_DOLLARS } from './words.js'

export const PAGE_ALIASES = {
    models: 'model',
    permissions: 'safety',
    computer: 'safety',
    instructions: 'rules',
    connectors: 'mcp',
    integrations: 'mcp',
    personalization: 'profile',
    data: 'profile',
    access: 'tools',
}

export const GLOBAL_PAGES = ['general', 'model', 'safety', 'rules', 'skills', 'mcp', 'packages', 'about']
export const IDENTITY_PAGES = ['profile', 'channels', 'tools', 'budget', 'usage']
export const ALL_PAGE_IDS = [...GLOBAL_PAGES, ...IDENTITY_PAGES]

export function resolveSection(id) {
    const raw = String(id || '').trim().toLowerCase()
    const mapped = PAGE_ALIASES[raw] || raw
    return ALL_PAGE_IDS.includes(mapped) ? mapped : 'general'
}

export function isIdentityPage(id) {
    return IDENTITY_PAGES.includes(resolveSection(id))
}

// Sort identities: active/current first, then non-retired before retired, then most recently active, then display name / id.
export function sortIdentities(identities, currentId = '') {
    const list = Array.isArray(identities) ? [...identities] : []
    return list.sort((a, b) => {
        const aCur = (a.id === currentId || !!a.current) ? 1 : 0
        const bCur = (b.id === currentId || !!b.current) ? 1 : 0
        if (aCur !== bCur) return bCur - aCur
        const aMoved = a.moved ? 1 : 0
        const bMoved = b.moved ? 1 : 0
        if (aMoved !== bMoved) return aMoved - bMoved
        const aTime = Number(a.last_active) || 0
        const bTime = Number(b.last_active) || 0
        if (aTime !== bTime) return bTime - aTime
        const aName = String(a.name || a.id || '').toLowerCase()
        const bName = String(b.name || b.id || '').toLowerCase()
        return aName.localeCompare(bName)
    })
}

export function filterIdentities(identities, query = '', currentId = '') {
    const sorted = sortIdentities(identities, currentId)
    const q = String(query || '').trim().toLowerCase()
    if (!q) return sorted
    return sorted.filter((i) => {
        const hay = [i.name, i.id, i.model_name, i.model].filter(Boolean).join(' ').toLowerCase()
        return hay.includes(q)
    })
}

// Extract compact human tags from bracketed model variants, e.g.:
// "grok-4.7[context=256k,reasoning effort=high,fast=true]" -> "256k · Fast"
export function modelVariantTags(modelId, lang = 'en') {
    const raw = String(modelId || '')
    const match = raw.match(/\[([^\]]+)\]/)
    if (!match) return ''
    const tags = []
    for (const part of match[1].split(',')) {
        const idx = part.indexOf('=')
        if (idx < 0) continue
        const k = part.slice(0, idx).trim().toLowerCase()
        const v = part.slice(idx + 1).trim()
        if (!v || v === 'false' || v === 'off' || v === 'default' || v === 'none') continue
        if (k === 'fast' && (v === 'true' || v === '1' || v === 'on')) {
            tags.push(lang === 'zh' ? '快速' : 'Fast')
        } else if (k === 'context') {
            tags.push(v)
        } else if (k === 'thinking' && (v === 'true' || v === '1' || v === 'on')) {
            tags.push(lang === 'zh' ? '思考' : 'Thinking')
        } else if (k.includes('effort')) {
            const zh = { minimal: '最少', low: '低', medium: '中', high: '高', xhigh: '很高', max: '最高', ultra: '极高' }
            tags.push(lang === 'zh' ? `${zh[v.toLowerCase()] || v}思考` : `${v} effort`)
        } else {
            tags.push(`${k}=${v}`)
        }
    }
    return tags.join(' · ')
}

// The settings of this computer that are shown and answer what was typed, each with its page. Those of a partner are on its own pages.
export function searchSettings(schema, query, lang = 'en') {
    const q = String(query || '').trim().toLowerCase()
    if (!q) return []
    const seen = new Set()
    const out = []
    const inspect = (name, spec) => {
        if (!spec || spec.shown === false || spec.scope === 'identity' || seen.has(name)) return
        if (Array.isArray(spec.surfaces) && spec.surfaces.length && !spec.surfaces.includes('app')) return
        seen.add(name)
        const titleObj = spec.title || {}
        const title = (lang === 'zh' ? titleObj.zh || titleObj.en : titleObj.en || titleObj.zh) || name
        const details = [spec.hint, spec.placeholder, spec.about || spec.description]
            .map((text) => typeof text === 'string' ? text : text?.[lang] || text?.en || text?.zh || '').join(' ')
        const optionsText = Object.entries(spec.labels || {}).map(([value, o]) => `${value} ${o.en || ''} ${o.zh || ''}`).join(' ')
        const hay = `${name} ${titleObj.en || ''} ${titleObj.zh || ''} ${details} ${optionsText}`.toLowerCase()
        if (!hay.includes(q)) return
        const score = title.toLowerCase().includes(q) ? 3 : name.toLowerCase().includes(q) ? 2 : 1
        out.push({
            name,
            title,
            page: resolveSection(spec.page || 'general'),
            advanced: !!spec.advanced,
            score,
        })
    }
    for (const [sec, keys] of Object.entries(schema || {})) {
        if (!keys || typeof keys !== 'object') continue
        for (const [k, spec] of Object.entries(keys)) inspect(`${sec}.${k}`, spec)
    }
    return out.sort((a, b) => b.score - a.score || a.name.localeCompare(b.name))
}

// Filter, sort and paginate usage breakdown rows.
export function filterUsageRows(rows, { query = '', sortBy = 'calls', hideDeleted = false, limit = 10, labelOf = null } = {}) {
    const q = String(query || '').trim().toLowerCase()
    const filtered = (Array.isArray(rows) ? rows : []).filter((r) => {
        if (hideDeleted && r.there === false) return false
        if (!q) return true
        const label = labelOf ? String(labelOf(r) || '') : String(r.title || r.model || r.id || r.chat || '')
        return label.toLowerCase().includes(q)
    })
    const num = (v) => Number(v) || 0
    filtered.sort((a, b) => {
        if (sortBy === 'cost_usd') return (num(b.cost_usd) + num(b.plan_usd) * 1e-6) - (num(a.cost_usd) + num(a.plan_usd) * 1e-6) || num(b.calls) - num(a.calls)
        if (sortBy === 'seconds') return num(b.seconds) - num(a.seconds) || num(b.calls) - num(a.calls)
        if (sortBy === 'last') return num(b.last) - num(a.last) || num(b.calls) - num(a.calls)
        return num(b.calls) - num(a.calls) || num(b.cost_usd) - num(a.cost_usd)
    })
    const total = filtered.length
    const shown = limit > 0 ? filtered.slice(0, limit) : filtered
    return { rows: shown, total, more: Math.max(0, total - shown.length) }
}

// The rows of one way to split a stretch of /api/agent/usage, with what is in none of them in a last one of the kind "other": every way
// adds up to the same. Where nothing is told apart it is no way to split it: no rows. The terminal has the same (spending.with_rest).
export function withRest(rows, usage) {
    const named = (rows || []).filter((row) => row.kind !== 'other'), rest = { kind: 'other' }
    const all = { calls: usage.calls?.total, unknown_calls: usage.calls?.unknown, cost_usd: usage.cost_usd, plan_usd: usage.plan_usd, seconds: usage.seconds }
    for (const [key, total] of Object.entries(all)) rest[key] = Math.max(0, Number(((Number(total) || 0) - named.reduce((sum, row) => sum + (Number(row[key]) || 0), 0)).toFixed(6)))
    return named.length && rest.calls ? [...named, rest] : named
}

// The quota of an agent's model as every page shows it ({limit, left, next} of /api/agent/usage,
// `next` in seconds): the limit, and what is left with the time when the model can execute again.
export const quotaText = (quota) => ({
    limit: quota.limit == null ? word('quota', 'none') : `$${quota.limit}`,
    left: `${quota.left}%${quota.next == null ? '' : ` · ${when(quota.next, { day: false })}`}`,
})

// The 24-hour limit as it is typed: null for none (empty), a number of dollars, or undefined when it is neither.
export function quotaLimit(text) {
    const value = String(text ?? '').trim()
    if (!value) return null
    const dollars = Number(value)
    return dollars >= QUOTA_DOLLARS[0] && dollars <= QUOTA_DOLLARS[1] ? dollars : undefined
}
