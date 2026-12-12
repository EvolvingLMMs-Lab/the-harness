// Pure settings helpers shared by Settings UI and tests (zero DOM dependencies).
// Mirrors canonical page structure from src/harness/settings.py (CATALOG_PAGES).

export const PAGE_ALIASES = {
    models: 'model',
    permissions: 'safety',
    computer: 'safety',
    packages: 'integrations',
    connectors: 'integrations',
    personalization: 'profile',
    data: 'profile',
}

export const GLOBAL_PAGES = ['general', 'model', 'safety', 'integrations', 'about']
export const IDENTITY_PAGES = ['profile', 'budget', 'usage', 'channels', 'learned']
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

function formatUsd(v) {
    const n = Number(v) || 0
    return n > 0 && n < 0.01 ? `$${n.toFixed(4)}` : `$${n.toFixed(2)}`
}

// Unified second line for Ghost Bot switcher rows (sidebar & settings):
// "<id> · <N> 个环境 · $<cost> 今天" / "<id> · <N> places · $<cost> today".
// Omits today's cost segment when budget/cost tracking is unavailable (e.g. ACP agents).
export function identitySubtitle(identity, { lang = 'en', placesCount, todayCostUsd } = {}) {
    const row = identity || {}
    const id = String(row.id || '')
    if (row.moved) {
        return [id, lang === 'zh' ? '已停用' : 'Retired'].filter(Boolean).join(' · ')
    }
    const places = placesCount != null ? Number(placesCount) || 0 : Number(row.places_count) || 0
    const placesText = lang === 'zh' ? `${places} 个环境` : `${places} place${places === 1 ? '' : 's'}`
    const budgetOk = row.budget_available !== false && !(todayCostUsd == null && row.today_cost_usd === null)
    if (!budgetOk) return [id, placesText].filter(Boolean).join(' · ')
    const cost = todayCostUsd != null ? Number(todayCostUsd) || 0 : Number(row.today_cost_usd) || 0
    const costText = `${formatUsd(cost)} ${lang === 'zh' ? '今天' : 'today'}`
    return [id, placesText, costText].filter(Boolean).join(' · ')
}

// Clean slug for identity id from display name.
export function slugifyIdentityId(name) {
    return String(name || '')
        .toLowerCase()
        .replace(/[^a-z0-9_-]+/g, '-')
        .replace(/^-+|-+$/g, '')
        .slice(0, 64)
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

// Search all shown settings across schema (returns grouped matches with canonical page id).
export function searchSettings(schema, ownSchema, query, lang = 'en') {
    const q = String(query || '').trim().toLowerCase()
    if (!q) return []
    const seen = new Set()
    const out = []
    const inspect = (name, spec) => {
        if (!spec || spec.shown === false || seen.has(name)) return
        seen.add(name)
        const titleObj = spec.title || {}
        const title = (lang === 'zh' ? titleObj.zh || titleObj.en : titleObj.en || titleObj.zh) || name
        const aboutObj = spec.about || {}
        const about = typeof aboutObj === 'string' ? aboutObj : ((lang === 'zh' ? aboutObj.zh || aboutObj.en : aboutObj.en || aboutObj.zh) || '')
        const optionsText = Array.isArray(spec.options)
            ? spec.options.map((o) => `${o.value} ${o.en || ''} ${o.zh || ''}`).join(' ')
            : ''
        const hay = `${name} ${titleObj.en || ''} ${titleObj.zh || ''} ${about} ${optionsText}`.toLowerCase()
        if (!hay.includes(q)) return
        const score = title.toLowerCase().includes(q) ? 3 : name.toLowerCase().includes(q) ? 2 : 1
        out.push({
            name,
            title,
            page: resolveSection(spec.page || (spec.scope === 'identity' ? 'profile' : 'general')),
            scope: spec.scope === 'identity' ? 'identity' : 'global',
            advanced: !!spec.advanced,
            score,
        })
    }
    for (const [sec, keys] of Object.entries(schema || {})) {
        if (!keys || typeof keys !== 'object') continue
        for (const [k, spec] of Object.entries(keys)) inspect(`${sec}.${k}`, spec)
    }
    for (const [name, spec] of Object.entries(ownSchema || {})) inspect(name, spec)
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

// ── Ghost Bot Settings Optimization Engine (pure, zero DOM) ──

const LIGHT_MODEL_RE = /(?:^|[\s/_.-])(flash|haiku|mini|nano|lite|small|instant|8b|7b|4b|3b)(?:$|[\s/_.-])/i
const HEAVY_MODEL_RE = /(?:^|[\s/_.-])(opus|pro|ultra|max|large|r1|o1|o3|sonnet|gpt-5|gpt-4\.1|gpt-4o)(?:$|[\s/_.-])/i

function modelInputPrice(entry) {
    const p = entry && entry.prices
    if (!p || typeof p !== 'object') return 0
    const raw = p.input ?? p.prompt ?? p.in ?? 0
    const n = Number(raw)
    return Number.isFinite(n) && n > 0 ? n : 0
}

function modelTier(entry) {
    const hay = `${(entry && entry.model) || ''} ${(entry && (entry.model_name || entry.name)) || ''}`.trim()
    if (!hay) return 2
    if (LIGHT_MODEL_RE.test(hay)) return 1
    if (HEAVY_MODEL_RE.test(hay)) return 3
    return 2
}

export function isIdentityOptimizable(identity, { onboarded = true } = {}) {
    if (!identity || !identity.id || identity.moved) return false
    if (identity.id === 'default' && onboarded === false) return false
    return true
}

export function pickLightweightReviewModel(modelsList, mainEntry) {
    if (!mainEntry || !mainEntry.provider || !mainEntry.model) return null
    const list = Array.isArray(modelsList) ? modelsList : []
    const mainTier = modelTier(mainEntry)
    const mainPrice = modelInputPrice(mainEntry)
    const candidates = list
        .map((m, idx) => ({ m, idx }))
        .filter(({ m }) => (
            m
            && m.enabled !== false
            && m.provider === mainEntry.provider
            && m.id
            && m.id !== mainEntry.id
            && m.model
            && m.model !== 'default'
            && m.model !== mainEntry.model
        ))
        .map(({ m, idx }) => ({ m, idx, tier: modelTier(m), price: modelInputPrice(m) }))
        .filter(({ tier, price }) => {
            if (mainPrice > 0 && price > 0 && price <= mainPrice * 0.5) return true
            return mainTier >= 3 && tier === 1
        })
    if (!candidates.length) return null
    candidates.sort((a, b) => {
        if (a.tier !== b.tier) return a.tier - b.tier
        if (a.price > 0 && b.price > 0 && a.price !== b.price) return a.price - b.price
        return a.idx - b.idx
    })
    return candidates[0].m
}

function settingTitle(schema, key, lang, fallback) {
    const spec = (schema && schema[key]) || {}
    const t = spec.title || {}
    return (lang === 'zh' ? t.zh || t.en : t.en || t.zh) || fallback || key
}

function choiceLabel(schema, key, val, lang, fallback) {
    const spec = (schema && schema[key]) || {}
    const target = String(val ?? '')
    if (Array.isArray(spec.options)) {
        const hit = spec.options.find((o) => String(o.value) === target)
        if (hit) return (lang === 'zh' ? hit.zh || hit.en : hit.en || hit.zh) || target
    }
    if (Array.isArray(spec.choices)) {
        const hit = spec.choices.find((o) => (typeof o === 'object' ? String(o.value) === target : String(o) === target))
        if (hit && typeof hit === 'object') return (lang === 'zh' ? hit.zh || hit.en : hit.en || hit.zh) || target
    }
    if (spec.labels && spec.labels[target]) {
        const l = spec.labels[target]
        return (lang === 'zh' ? l.zh || l.en : l.en || l.zh) || target
    }
    return fallback || target
}

function valuesEqual(a, b) {
    if (a === b) return true
    if (a == null || b == null) return false
    if (typeof a === 'number' || typeof b === 'number') {
        const na = Number(a), nb = Number(b)
        if (Number.isFinite(na) && Number.isFinite(nb)) return Math.abs(na - nb) < 1e-9
    }
    return String(a) === String(b)
}

function resolveMainModelEntry(values, modelsList, globalLlm) {
    const list = Array.isArray(modelsList) ? modelsList : []
    const ownId = String((values && values['agent.model']) || '').trim()
    if (ownId) {
        const hit = list.find((m) => m && (m.id === ownId || m.model === ownId))
        if (hit) return hit
    }
    const g = globalLlm || {}
    if (g.id) {
        const hit = list.find((m) => m && m.id === g.id)
        if (hit) return hit
    }
    if (g.provider && g.model) return g
    return null
}

function fallbackModelLabel(m) {
    if (!m) return ''
    return String(m.model_name || m.name || m.model || m.id || '').trim()
}

export function buildOptimizeRecommendations({
    values = {},
    schema = {},
    modelsList = [],
    globalLlm = {},
    budgetAvailable = true,
    placesCount = 0,
    channelsCount = 0,
    waitingSkillsCount = 0,
    hasDesktopPlace = false,
    lang = 'en',
    formatModelLabel = null,
} = {}) {
    const out = []
    const zh = lang === 'zh'
    const labelOfModel = (m) => (formatModelLabel ? formatModelLabel(m) : fallbackModelLabel(m)) || fallbackModelLabel(m)

    const learningMode = String(values['learning.mode'] || 'on')
    const reviewModel = String(values['learning.review_model'] || '').trim()
    if (learningMode !== 'off' && learningMode !== 'frozen' && !reviewModel) {
        const mainEntry = resolveMainModelEntry(values, modelsList, globalLlm)
        const light = pickLightweightReviewModel(modelsList, mainEntry)
        if (light) {
            out.push({
                key: 'learning.review_model',
                icon: 'model',
                title: settingTitle(schema, 'learning.review_model', lang, zh ? '回看和 dreaming 用的模型' : 'Model for review and dreaming'),
                currentValue: '',
                recommendedValue: light.id,
                fromLabel: labelOfModel(mainEntry) || (zh ? '跟随身份模型' : "Identity's model"),
                toLabel: labelOfModel(light) || light.id,
            })
        }
    }

    const proactive = String(values['agent.proactive'] ?? 'on')
    const dailyBudget = Number(values['agent.daily_budget']) || 0
    const reserve = Number(values['agent.reserve']) || 0
    const places = Number(placesCount) || 0
    const channels = Number(channelsCount) || 0
    const staleHours = Number(values['agent.stale_hours']) || 0
    const admission = String(values['learning.admission'] || 'fixture')
    const waitingSkills = Number(waitingSkillsCount) || 0

    if (budgetAvailable !== false && proactive !== 'off' && dailyBudget === 0) {
        out.push({
            key: 'agent.daily_budget',
            icon: 'shield',
            title: settingTitle(schema, 'agent.daily_budget', lang, zh ? '每日额度（美元）' : 'Daily limit (US$)'),
            currentValue: 0,
            recommendedValue: 2,
            fromLabel: zh ? '不限' : 'Unlimited',
            toLabel: formatUsd(2),
        })
    }

    if (budgetAvailable !== false && proactive !== 'off' && dailyBudget >= 0.4 && reserve === 0) {
        const recReserve = Math.round(dailyBudget * 0.25 * 100) / 100
        if (recReserve > 0) {
            out.push({
                key: 'agent.reserve',
                icon: 'sliders',
                title: settingTitle(schema, 'agent.reserve', lang, zh ? '用户预留额度（美元）' : 'Reserved for you (US$)'),
                currentValue: 0,
                recommendedValue: recReserve,
                fromLabel: formatUsd(0),
                toLabel: formatUsd(recReserve),
            })
        }
    }

    if (proactive === 'on' && places === 0 && channels === 0) {
        out.push({
            key: 'agent.proactive',
            icon: 'bolt',
            title: settingTitle(schema, 'agent.proactive', lang, zh ? '自主运行模式' : 'Autonomous mode'),
            currentValue: 'on',
            recommendedValue: 'learn_only',
            fromLabel: choiceLabel(schema, 'agent.proactive', 'on', lang, zh ? '打开' : 'On'),
            toLabel: choiceLabel(schema, 'agent.proactive', 'learn_only', lang, zh ? '只为学习' : 'Only to learn'),
        })
    }

    if (proactive === 'on' && (places + channels) > 0 && staleHours === 0) {
        out.push({
            key: 'agent.stale_hours',
            icon: 'clock',
            title: settingTitle(schema, 'agent.stale_hours', lang, zh ? '多少小时前的事件合成摘要' : 'Hours after which events are summarized'),
            currentValue: 0,
            recommendedValue: 6,
            fromLabel: '0h',
            toLabel: '6h',
        })
    }

    if (learningMode === 'on' && admission === 'fixture' && waitingSkills > 0 && !hasDesktopPlace) {
        out.push({
            key: 'learning.admission',
            icon: 'plan',
            title: settingTitle(schema, 'learning.admission', lang, zh ? '自生成技能准入策略' : 'Self-authored skill admission'),
            currentValue: 'fixture',
            recommendedValue: 'own_test',
            fromLabel: choiceLabel(schema, 'learning.admission', 'fixture', lang, zh ? '由这里的夹具验证' : 'Verified by a fixture here'),
            toLabel: choiceLabel(schema, 'learning.admission', 'own_test', lang, zh ? '非物理环境里自测通过' : 'By its own test where nothing is physical'),
        })
    }

    return out
}

export function mergeOptimizeModalItems({
    recommendations = [],
    dismissed = {},
    applied = {},
    values = {},
    schema = {},
    lang = 'en',
} = {}) {
    const dismissedMap = dismissed && typeof dismissed === 'object' ? dismissed : {}
    const appliedMap = applied && typeof applied === 'object' ? applied : {}
    const cleanedApplied = {}
    for (const [key, entry] of Object.entries(appliedMap)) {
        if (!entry || typeof entry !== 'object') continue
        if (valuesEqual(values[key], entry.appliedValue)) {
            cleanedApplied[key] = entry
        }
    }

    const items = []
    const seen = new Set()
    let pendingCount = 0
    let dismissedCount = 0

    for (const rec of (Array.isArray(recommendations) ? recommendations : [])) {
        if (!rec || !rec.key) continue
        if (Object.prototype.hasOwnProperty.call(cleanedApplied, rec.key)) {
            const entry = cleanedApplied[rec.key]
            seen.add(rec.key)
            items.push({
                ...rec,
                title: settingTitle(schema, rec.key, lang, rec.title || entry.title || rec.key),
                fromLabel: entry.fromLabel || rec.fromLabel,
                toLabel: entry.toLabel || rec.toLabel,
                recommendedValue: entry.appliedValue,
                hadOwn: !!entry.hadOwn,
                prevOwn: entry.prevOwn ?? null,
                state: 'accepted',
            })
            continue
        }
        if (Object.prototype.hasOwnProperty.call(dismissedMap, rec.key)
            && valuesEqual(dismissedMap[rec.key], rec.recommendedValue)) {
            dismissedCount += 1
            continue
        }
        seen.add(rec.key)
        pendingCount += 1
        items.push({ ...rec, state: 'pending' })
    }

    for (const [key, entry] of Object.entries(cleanedApplied)) {
        if (seen.has(key)) continue
        seen.add(key)
        items.push({
            key,
            icon: entry.icon || 'sliders',
            title: settingTitle(schema, key, lang, entry.title || key),
            currentValue: entry.prevOwn ?? null,
            recommendedValue: entry.appliedValue,
            fromLabel: entry.fromLabel || '',
            toLabel: entry.toLabel || String(entry.appliedValue ?? ''),
            hadOwn: !!entry.hadOwn,
            prevOwn: entry.prevOwn ?? null,
            state: 'accepted',
        })
    }

    return { items, pendingCount, dismissedCount, cleanedApplied }
}

export function reconcileOptimizeSessionItems(sessionItems, freshItems) {
    const freshByKey = new Map((Array.isArray(freshItems) ? freshItems : []).filter((it) => it && it.key).map((it) => [it.key, it]))
    const out = []
    for (const item of (Array.isArray(sessionItems) ? sessionItems : [])) {
        if (!item || !item.key) continue
        const fresh = freshByKey.get(item.key)
        if (item.state === 'accepted') {
            out.push(fresh && fresh.state === 'accepted'
                ? { ...item, hadOwn: !!fresh.hadOwn, prevOwn: fresh.prevOwn ?? null, fromLabel: fresh.fromLabel || item.fromLabel, toLabel: fresh.toLabel || item.toLabel }
                : item)
            continue
        }
        if (fresh && fresh.state === 'pending') {
            out.push({
                ...item,
                recommendedValue: fresh.recommendedValue,
                fromLabel: fresh.fromLabel,
                toLabel: fresh.toLabel,
            })
        }
    }
    return out
}
