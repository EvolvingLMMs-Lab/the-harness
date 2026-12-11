// A model, the source it comes from, and its effort levels: three things the page never mixes
// up, as Claude Code's /model and Zed's model selector keep them apart. The source is whose
// account pays (an agent signed in on this computer, a provider's key, this computer); the
// model is one of those the source offers; the effort is one of the levels that model has.
// A source is never shown as a model.
//
// The host says each entry's `source` and `model_name` (/api/app/models), what a source
// offers (/api/app/models/catalog: an agent declares its models through ACP, a provider
// lists its catalog), and keeps a model of a source when it is picked (action "use").
import { esc, tt, language, modelName } from './i18n.js'
import { get, post, failed } from './api.js'
import { $$, el, overlayHost, dialog, closeDialog, radios, empty, problem, loading, menu, toast } from './ui.js'
import { icon } from './icons.js'
import { modelVariantTags } from './settings_logic.js'

export const isAgent = (m) => String((typeof m === 'string' ? m : (m && m.provider)) || '').startsWith('acp:')

// Canonical provider taxonomy: uniform Vendor + Connection method (OpenCode / T3 / Hermes standard).
const PROVIDER_META = {
    'acp:claude-acp': { vendor: 'Anthropic', via: 'Claude Code', kind: 'plan' },
    'acp:codex-acp': { vendor: 'OpenAI', via: 'Codex CLI', kind: 'plan' },
    'acp:cursor': { vendor: 'Cursor', via: 'Cursor', kind: 'plan' },
    'acp:antigravity': { vendor: 'Google', via: 'Antigravity CLI', kind: 'plan' },
    'acp:custom/antigravity': { vendor: 'Google', via: 'Antigravity CLI', kind: 'plan' },
    'acp:gemini': { vendor: 'Google', via: 'Gemini CLI', kind: 'plan' },
    'acp:grok-build': { vendor: 'xAI', via: 'Grok CLI', kind: 'plan' },
    anthropic: { vendor: 'Anthropic', via: 'API Key', kind: 'key' },
    openai: { vendor: 'OpenAI', via: 'API Key', kind: 'key' },
    gemini: { vendor: 'Google', via: 'API Key', kind: 'key' },
    xai: { vendor: 'xAI', via: 'API Key', kind: 'key' },
    openrouter: { vendor: 'OpenRouter', via: 'API Key', kind: 'key' },
    deepseek: { vendor: 'DeepSeek', via: 'API Key', kind: 'key' },
    dashscope: { vendor: 'Qwen', via: 'API Key', kind: 'key' },
    zhipu: { vendor: 'Zhipu', via: 'API Key', kind: 'key' },
    moonshot: { vendor: 'Moonshot', via: 'API Key', kind: 'key' },
    ollama: { vendor: 'Ollama', via: null, kind: 'local' },
    custom: { vendor: 'Custom', via: null, kind: 'custom' },
}

export function providerDisplay(provider, fallbackSource = '') {
    const id = String(provider || '')
    const hit = PROVIDER_META[id]
    if (hit) {
        const via = hit.via || (hit.kind === 'local' ? tt('本地', 'Local') : hit.kind === 'custom' ? tt('自定义接口', 'Custom API') : 'API Key')
        const same = hit.vendor.toLowerCase() === String(via).toLowerCase()
        return { id, vendor: hit.vendor, via, badge: same ? '' : via, kind: hit.kind, title: same ? hit.vendor : `${hit.vendor} · ${via}` }
    }
    if (isAgent(id)) {
        const raw = fallbackSource || id.slice(4)
        return { id, vendor: raw, via: 'ACP', badge: 'ACP', kind: 'plan', title: raw }
    }
    const vendor = fallbackSource || id
    return { id, vendor, via: 'API Key', badge: 'API Key', kind: 'key', title: vendor }
}

const isUnresolvedDefault = (m) => {
    const name = String((m && (m.model_name || m.name)) || '').trim()
    return isAgent(m) && (!m.model || m.model === 'default')
        && (!name || ['its own default', 'Default', 'default', m.source, providerDisplay(m.provider, m.source).via].includes(name))
}

// The model by its own clean name (never "默认 · 默认 (Claude Code)").
// `inGroup`: inside a provider group whose header already shows Vendor + via.
export function modelLabel(m, { inGroup = false } = {}) {
    if (!m) return ''
    if (isUnresolvedDefault(m)) {
        if (inGroup) return tt('默认模型', 'Default model')
        const meta = providerDisplay(m.provider, m.source)
        return meta.via || meta.vendor
    }
    const name = m.model_name || m.name || ''
    const base = name && name !== m.model ? name : modelName(String(m.model || '').replace(/\[[^\]]*\]/g, '')) || name
    const variant = modelVariantTags(m.model, language())
    return variant && !base.includes(variant) ? `${base} · ${variant}` : base
}
export const sourceLabel = (m) => {
    if (!m) return ''
    const meta = providerDisplay(m.provider, m.source)
    return meta.kind === 'plan' ? meta.title : meta.vendor
}
// What a source is, in a few words, for the heading over its models.
export function sourceKind(m, found) {
    if (isAgent(m)) return tt('订阅', 'plan')
    if (m && m.provider === 'ollama') return tt('本地', 'local')
    if (((found || {}).local || []).some((l) => l.provider === m.provider)) return tt('本地', 'local')
    return 'API Key'
}
export const EFFORT_ZH = { minimal: '最少', low: '低', medium: '中', high: '高', xhigh: '很高', max: '最高', ultra: '极高', none: '关闭', default: '自动' }
export const EFFORT_EN = { minimal: 'Minimal', low: 'Low', medium: 'Medium', high: 'High', xhigh: 'Extra high', max: 'Max', ultra: 'Ultra', none: 'None', default: 'Auto' }
export const effortLabel = (level, modelEntry = null) => {
    const custom = modelEntry && modelEntry.effort_labels && modelEntry.effort_labels[level]
    if (custom) return tt(EFFORT_ZH[level] || custom, custom)
    return tt(EFFORT_ZH[level] || level, EFFORT_EN[level] || level)
}

const OFF_VALUES = new Set(['false', 'off', '0', 'disabled', 'none'])
export function toggleSpec(opt) {
    const list = (opt && Array.isArray(opt.options)) ? opt.options : []
    if (list.length !== 2) return null
    const off = list.find((o) => OFF_VALUES.has(String(o.value || '').toLowerCase()))
    const on = list.find((o) => o !== off)
    return off && on ? { off, on } : null
}
export function optionName(opt) {
    if (!opt) return ''
    const id = String(opt.id || '').toLowerCase()
    if (id === 'fast') return tt('快速模式', 'Fast')
    if (id === 'context') return tt('上下文窗口', 'Context')
    if (id === 'thinking') return tt('深度思考', 'Thinking')
    return String(opt.name || opt.id || '').replace(/[\u200B-\u200D\uFEFF]/g, '').trim()
}
export function optionValueLabel(opt, value) {
    const list = (opt && Array.isArray(opt.options)) ? opt.options : []
    const hit = list.find((o) => o.value === value)
    const raw = String((hit && hit.name) || value || '').replace(/[\u200B-\u200D\uFEFF]/g, '').trim()
    return raw || String(value || '')
}

// The entries of the list by source, in the order the sources first appear.
// Redundant unresolved `default` entries are omitted whenever the same provider already has
// explicit named models (unless actively selected or the global default).
export function bySource(models, { activeId = '', defaultId = '', keepAllDefaults = false } = {}) {
    const groups = []
    for (const m of models) {
        let g = groups.find((x) => x.provider === m.provider)
        if (!g) {
            const meta = providerDisplay(m.provider, m.source)
            groups.push(g = { provider: m.provider, source: meta.vendor, via: meta.via, badge: meta.badge, kind: meta.kind, label: meta.title, models: [] })
        }
        g.models.push(m)
    }
    for (const g of groups) {
        if (!keepAllDefaults) {
            const hasNamed = g.models.some((m) => !isUnresolvedDefault(m))
            if (hasNamed) {
                g.models = g.models.filter((m) => !isUnresolvedDefault(m) || (activeId && m.id === activeId) || (defaultId && m.id === defaultId))
            }
        }
        g.models.sort((a, b) => {
            const aDef = isUnresolvedDefault(a) ? 1 : 0
            const bDef = isUnresolvedDefault(b) ? 1 : 0
            if (aDef !== bDef) return aDef - bDef
            return modelLabel(a, { inGroup: true }).localeCompare(modelLabel(b, { inGroup: true }))
        })
    }
    return groups.filter((g) => g.models.length > 0)
}

// Unified trigger button HTML for every model picker across settings, dialogs, and pages.
export function modelTriggerHtml({ label = '', attrs = '', cls = '', placeholder = '' } = {}) {
    const shown = label || placeholder || tt('选择模型…', 'Select model…')
    return `<button type="button" class="model-pick-btn${cls ? ' ' + cls : ''}" aria-haspopup="menu" aria-expanded="false" ${attrs}><span class="mp-label">${esc(shown)}</span>${icon('down', 12)}</button>`
}

// Unified searchable model picker (SSOT shared by Settings › Models, New Identity, Profile,
// Learning review model, and chat composer). Reuses ui.js menu() + overlayHost() so it renders
// identically everywhere, supports live search, async catalog expansion, "Browse more models…",
// and "Add provider…".
export function openModelPicker(anchor, {
    modelsList = [],
    selectedId = '',
    defaultId = '',
    defaultLabel = '',
    allowDefault = false,
    side = 'bottom',
    align = 'start',
    onSelect,
    onAddProvider = null,
    onManage = null,
    onCatalogModels = null,
    onBrowseMore = null,
    defaultOptionLabel = '',
} = {}) {
    let list = (modelsList || []).filter((m) => m.enabled !== false)
    const extraCatalog = new Map()
    const apiLoaded = new Set()
    let currentQuery = ''
    let picking = false

    const pickFromCatalog = async (provider, modelId, label = '') => {
        if (picking) return
        const existing = list.find((m) => m.provider === provider && m.model === modelId)
        if (existing) {
            if (onSelect) await onSelect(existing, list)
            return
        }
        picking = true
        try {
            const kept = await use(provider, modelId, { name: label, fast: isAgent(provider) })
            if (!kept || !kept.entry) {
                toast((kept && kept.error) || tt('未能选择模型', 'Could not select model'), { error: true, fix: (kept && kept.fix) || '' })
                return
            }
            if (Array.isArray(kept.models)) {
                list = kept.models.filter((m) => m.enabled !== false)
                if (onCatalogModels) onCatalogModels(kept.models)
            }
            if (onSelect) await onSelect(kept.entry, kept.models || list)
        } finally {
            picking = false
        }
    }

    const buildItems = () => {
        const items = []
        if (allowDefault) {
            items.push({
                label: defaultOptionLabel || tt('跟随全局默认', 'Follow global default'),
                sub: defaultLabel || '',
                checked: !selectedId,
                run: () => onSelect && onSelect(null, list),
            })
            items.push('-')
        }
        const groups = bySource(list, { activeId: selectedId, defaultId })
        if (!groups.length) {
            items.push({ note: tt('还没有已配置的模型', 'No configured models yet') })
            return items
        }
        const q = currentQuery.trim()
        for (const g of groups) {
            const cat = extraCatalog.get(g.provider) || []
            const savedIds = new Set(g.models.map((m) => m.model))
            const unsaved = cat.filter((x) => !savedIds.has(x.id))
            const inlineCat = isAgent(g.provider)
                ? unsaved
                : (q ? filterCatalogModels(unsaved, q, { limit: 15 }).items : [])
            items.push({ head: g.source, badge: g.badge })
            for (const m of g.models) {
                const lbl = modelLabel(m, { inGroup: true })
                const isBase = !!(defaultId && m.id === defaultId)
                items.push({
                    label: lbl,
                    right: isBase && lbl !== tt('默认模型', 'Default model') ? tt('默认', 'Default') : '',
                    checked: !!(selectedId && m.id === selectedId),
                    run: () => onSelect && onSelect(m, list),
                })
            }
            for (const x of inlineCat) {
                const name = x.name || modelName(x.id)
                items.push({
                    label: name,
                    sub: name !== x.id ? x.id : '',
                    checked: false,
                    run: () => pickFromCatalog(g.provider, x.id, name),
                })
            }
            items.push({
                label: tt('浏览更多模型…', 'Browse more models…'),
                icon: 'plus',
                run: () => {
                    const currentModel = (list.find((m) => m.id === selectedId && m.provider === g.provider) || {}).model || ''
                    if (onBrowseMore) return onBrowseMore(g.provider, g.label, currentModel)
                    return more(g.provider, g.label, {
                        current: currentModel,
                        then: async (kept, allModels) => {
                            if (Array.isArray(allModels)) {
                                list = allModels.filter((m) => m.enabled !== false)
                                if (onCatalogModels) onCatalogModels(allModels)
                            }
                            if (onSelect && kept) await onSelect(kept, allModels || list)
                        },
                    })
                },
            })
        }
        return items
    }

    const footer = [
        onAddProvider ? { label: tt('添加提供方…', 'Add provider…'), icon: 'plus', run: onAddProvider } : null,
        onManage ? { label: tt('管理模型…', 'Manage models…'), icon: 'settings', run: onManage } : null,
    ].filter(Boolean)

    const apiProviders = [...new Set(list.filter((m) => !isAgent(m)).map((m) => m.provider))]
    const ensureApiCatalogs = () => {
        for (const provider of apiProviders) {
            if (apiLoaded.has(provider)) continue
            apiLoaded.add(provider)
            offered(provider).then((got) => {
                if (!node || !node.isConnected) return
                extraCatalog.set(provider, (got && Array.isArray(got.models)) ? got.models : [])
                if (currentQuery.trim()) node.updateItems(buildItems())
            })
        }
    }

    const node = menu(anchor, buildItems(), {
        side,
        align,
        cls: 'model-menu',
        label: tt('选择模型', 'Select model'),
        filter: tt('搜索模型或提供方…', 'Search models or providers…'),
        footer: footer.length ? footer : null,
        onFilter: (q) => {
            const wasEmpty = !currentQuery.trim()
            currentQuery = String(q || '')
            const isEmpty = !currentQuery.trim()
            if (!isEmpty) ensureApiCatalogs()
            if (!isEmpty || !wasEmpty) node.updateItems(buildItems())
        },
    })
    if (!node) return null

    const agentProviders = [...new Set(list.filter((m) => isAgent(m)).map((m) => m.provider))]
    for (const provider of agentProviders) {
        offered(provider).then((got) => {
            if (!node.isConnected) return
            extraCatalog.set(provider, (got && Array.isArray(got.models)) ? got.models : [])
            node.updateItems(buildItems())
        })
    }
    return node
}

// Multi-token keyword filter & ranking for provider model catalogs (shared by comboboxes and
// searchable model pickers). Pure function for direct unit testing.
export function filterCatalogModels(rows, query = '', { limit = 60 } = {}) {
    const list = Array.isArray(rows) ? rows : []
    const raw = String(query || '').trim()
    const q = raw.toLowerCase()
    if (!q) return { items: list.slice(0, limit), total: list.length, exact: false }
    const tokens = q.split(/\s+/).filter(Boolean)
    const buckets = [[], [], [], []]
    let exact = false
    for (const item of list) {
        if (!item || !item.id) continue
        const id = String(item.id).toLowerCase()
        const name = String(item.name || '').toLowerCase()
        const desc = String(item.description || '').toLowerCase()
        const primary = `${id} ${name}`
        const hay = desc ? `${primary} ${desc}` : primary
        if (!tokens.every((t) => hay.includes(t))) continue
        if (id === q) exact = true
        if (id === q || name === q) buckets[0].push(item)
        else if (id.startsWith(q) || name.startsWith(q)) buckets[1].push(item)
        else if (tokens.every((t) => primary.includes(t))) buckets[2].push(item)
        else buckets[3].push(item)
    }
    const merged = [...buckets[0], ...buckets[1], ...buckets[2], ...buckets[3]]
    return { items: merged.slice(0, limit), total: merged.length, exact }
}

// Fetch a provider's model catalog, optionally using transient unsaved `base_url` / `key`
// (sent in POST JSON body, never cached or persisted).
export async function fetchCatalog({ provider, model = '', base_url = null, key = null } = {}) {
    const prov = String(provider || '').trim()
    if (!prov) return { ok: false, models: [], error: tt('请先选择提供方', 'Select a provider first'), fix: '' }
    const transientBase = String(base_url || '').trim() || null
    const transientKey = String(key || '').trim() || null
    if (transientBase || transientKey) {
        const r = await post('/api/app/models/catalog', {
            provider: prov,
            ...(model ? { model } : {}),
            ...(transientBase ? { base_url: transientBase } : {}),
            ...(transientKey ? { key: transientKey } : {}),
        })
        if (r.ok && r.data && Array.isArray(r.data.models)) {
            return { ok: true, models: r.data.models, current: r.data.current || null, efforts: r.data.efforts || [] }
        }
        return { ok: false, models: [], error: r.error || tt('无法获取模型列表', 'Failed to fetch model list'), fix: r.fix || '' }
    }
    const got = await offered(prov, model)
    if (got && Array.isArray(got.models)) {
        return { ok: true, models: got.models, current: got.current || null, efforts: got.efforts || [] }
    }
    const err = failed.get('/api/app/models/catalog') || {}
    return { ok: false, models: [], error: err.error || tt('无法获取模型列表', 'Failed to fetch model list'), fix: err.fix || '' }
}

// Shared searchable model combobox: editable input + auto-fetched live dropdown mounted via
// overlayHost(), supporting multi-keyword search, keyboard navigation, and manual custom IDs.
export function mountModelCombobox(host, {
    value = '',
    placeholder = '',
    ariaLabel = '',
    onChange = null,
    onSelect = null,
    onRefresh = null,
} = {}) {
    host.innerHTML = `<div class="mcb" data-mcb>`
        + `<input class="field mcb-in" type="text" autocomplete="off" spellcheck="false" role="combobox" aria-autocomplete="list" aria-expanded="false" aria-label="${esc(ariaLabel || tt('模型', 'Model'))}" placeholder="${esc(placeholder || tt('搜索或输入模型 ID…', 'Search or enter model ID…'))}" value="${esc(value)}">`
        + `<span class="mcb-acts">`
        + `<span class="spin mcb-spin" hidden aria-hidden="true"></span>`
        + (onRefresh ? `<button type="button" class="mcb-ic" data-mcb-refresh title="${esc(tt('刷新模型列表', 'Refresh models'))}" aria-label="${esc(tt('刷新模型列表', 'Refresh models'))}">${icon('retry', 13)}</button>` : '')
        + `<button type="button" class="mcb-ic" data-mcb-toggle tabindex="-1" aria-label="${esc(tt('展开模型列表', 'Toggle model list'))}">${icon('down', 12)}</button>`
        + `</span></div>`
    const wrap = host.querySelector('[data-mcb]')
    const input = host.querySelector('.mcb-in')
    const spin = host.querySelector('.mcb-spin')
    const refreshBtn = host.querySelector('[data-mcb-refresh]')
    const toggleBtn = host.querySelector('[data-mcb-toggle]')

    let items = []
    let loadingState = false
    let errorMsg = ''
    let hintMsg = ''
    let popup = null
    let hiIdx = -1
    let reqId = 0

    const shownRows = () => (popup ? $$('.mi:not([disabled])', popup) : [])
    const highlight = (idx) => {
        const rows = shownRows()
        if (!rows.length) { hiIdx = -1; return }
        hiIdx = ((idx % rows.length) + rows.length) % rows.length
        rows.forEach((b, i) => b.classList.toggle('is-hi', i === hiIdx))
        if (typeof rows[hiIdx].scrollIntoView === 'function') rows[hiIdx].scrollIntoView({ block: 'nearest' })
    }
    const position = () => {
        if (!popup || !wrap.isConnected) return
        const r = wrap.getBoundingClientRect()
        popup.style.minWidth = `${Math.max(Math.round(r.width), 280)}px`
        popup.style.width = `${Math.max(Math.round(r.width), 280)}px`
        const w = popup.offsetWidth || Math.max(r.width, 280)
        const h = popup.offsetHeight || 220
        const left = Math.max(6, Math.min(innerWidth - w - 6, r.left))
        const below = r.bottom + 4 + h <= innerHeight || r.top < innerHeight / 2
        popup.style.left = `${left}px`
        if (below) {
            popup.style.top = `${r.bottom + 4}px`
            popup.style.bottom = ''
            popup.style.maxHeight = `${Math.max(140, Math.min(320, innerHeight - r.bottom - 12))}px`
        } else {
            popup.style.bottom = `${innerHeight - r.top + 4}px`
            popup.style.top = ''
            popup.style.maxHeight = `${Math.max(140, Math.min(320, r.top - 12))}px`
        }
    }
    const renderList = () => {
        if (!popup) return
        const q = input.value.trim()
        const { items: matched, total, exact } = filterCatalogModels(items, q, { limit: 60 })
        const parts = []
        if (loadingState && !items.length) {
            parts.push(`<div class="mn"><span class="spin"></span> ${esc(tt('正在获取模型列表…', 'Fetching models…'))}</div>`)
        } else if (errorMsg && !items.length) {
            parts.push(`<div class="mn mcb-err">${esc(errorMsg)}</div>`)
        } else if (hintMsg && !items.length) {
            parts.push(`<div class="mn">${esc(hintMsg)}</div>`)
        } else if (!matched.length && !q) {
            parts.push(`<div class="mn">${esc(tt('暂无可用模型，可直接输入模型 ID', 'No models listed; enter a model ID'))}</div>`)
        }
        const curVal = input.value.trim()
        for (const m of matched) {
            const label = m.name && m.name !== m.id ? m.name : modelName(m.id)
            const checked = m.id === curVal
            const tag = (m.efforts && m.efforts.length) ? tt('可调思考', 'reasoning') : ''
            parts.push(`<button type="button" role="option" aria-selected="${checked ? 'true' : 'false'}" class="mi${checked ? ' on' : ''}" data-mcb-id="${esc(m.id)}">`
                + `<span class="mk">${checked ? icon('check', 14) : ''}</span>`
                + `<span class="ml"><b>${esc(label)}</b>${label !== m.id ? `<small>${esc(m.id)}</small>` : ''}</span>`
                + (tag ? `<span class="mr">${esc(tag)}</span>` : '')
                + `</button>`)
        }
        if (total > matched.length) {
            parts.push(`<div class="mn">${esc(tt(`已显示前 ${matched.length} / ${total} 项，输入关键词缩小范围`, `Showing ${matched.length} of ${total}; type to filter`))}</div>`)
        }
        if (q && !exact) {
            parts.push(`<button type="button" role="option" aria-selected="false" class="mi mcb-custom" data-mcb-custom="${esc(q)}">`
                + `<span class="mk">${icon('plus', 14)}</span>`
                + `<span class="ml"><b>${esc(tt(`使用自定义模型 "${q}"`, `Use custom model "${q}"`))}</b></span>`
                + `</button>`)
        }
        popup.querySelector('.ms').innerHTML = parts.join('')
        hiIdx = -1
        const rows = shownRows()
        if (rows.length) {
            const selIdx = rows.findIndex((b) => b.classList.contains('on'))
            highlight(selIdx >= 0 ? selIdx : 0)
        }
        position()
    }
    const onOutside = (e) => {
        if (!popup) return
        if (!popup.contains(e.target) && !wrap.contains(e.target)) close()
    }
    const onWinResize = () => position()
    const close = () => {
        if (!popup) return
        popup.remove()
        popup = null
        hiIdx = -1
        input.setAttribute('aria-expanded', 'false')
        document.removeEventListener('mousedown', onOutside, true)
        removeEventListener('resize', onWinResize)
    }
    const open = () => {
        if (popup) { renderList(); return }
        popup = el('div', 'menu mcb-menu', '<div class="ms"></div>')
        popup.setAttribute('role', 'listbox')
        ;(overlayHost() || document.body).append(popup)
        input.setAttribute('aria-expanded', 'true')
        popup.addEventListener('mousedown', (e) => e.preventDefault())
        popup.addEventListener('click', (e) => {
            const b = e.target.closest('.mi')
            if (!b) return
            chooseRow(b)
        })
        popup.addEventListener('mousemove', (e) => {
            const b = e.target.closest('.mi')
            if (!b) return
            const idx = shownRows().indexOf(b)
            if (idx >= 0 && idx !== hiIdx) {
                hiIdx = idx
                shownRows().forEach((x, i) => x.classList.toggle('is-hi', i === hiIdx))
            }
        })
        document.addEventListener('mousedown', onOutside, true)
        addEventListener('resize', onWinResize)
        renderList()
    }
    const chooseRow = (b) => {
        const id = b.dataset.mcbId || b.dataset.mcbCustom || ''
        if (!id) return
        input.value = id
        const hit = items.find((m) => m.id === id) || { id, name: modelName(id) }
        close()
        if (onChange) onChange(id, hit)
        if (onSelect) onSelect(hit)
    }

    input.addEventListener('focus', open)
    input.addEventListener('click', open)
    input.addEventListener('input', () => {
        open()
        renderList()
        if (onChange) onChange(input.value.trim(), items.find((m) => m.id === input.value.trim()) || null)
    })
    input.addEventListener('keydown', (e) => {
        if (e.isComposing) return
        if (e.key === 'ArrowDown') {
            e.preventDefault()
            if (!popup) open()
            else highlight(hiIdx + 1)
        } else if (e.key === 'ArrowUp') {
            e.preventDefault()
            if (!popup) open()
            else highlight(hiIdx - 1)
        } else if (e.key === 'Enter' && popup) {
            const rows = shownRows()
            if (rows.length && hiIdx >= 0 && rows[hiIdx]) {
                e.preventDefault()
                e.stopPropagation()
                chooseRow(rows[hiIdx])
            } else {
                close()
            }
        } else if (e.key === 'Escape' && popup) {
            e.preventDefault()
            e.stopPropagation()
            close()
        } else if (e.key === 'Tab') {
            close()
        }
    })
    toggleBtn.addEventListener('mousedown', (e) => e.preventDefault())
    toggleBtn.onclick = () => {
        if (popup) close()
        else { input.focus(); open() }
    }
    if (refreshBtn) {
        refreshBtn.addEventListener('mousedown', (e) => e.preventDefault())
        refreshBtn.onclick = () => { if (onRefresh) onRefresh() }
    }

    const syncSpin = () => {
        spin.hidden = !loadingState
        if (refreshBtn) refreshBtn.hidden = loadingState
    }

    return {
        input,
        get value() { return input.value.trim() },
        get items() { return items },
        setValue(v, { silent = false } = {}) {
            const next = String(v || '')
            input.value = next
            if (popup) renderList()
            if (!silent && onChange) onChange(next.trim(), items.find((m) => m.id === next.trim()) || null)
        },
        setState({ loading: l, error, items: nextItems, hint } = {}) {
            if (l !== undefined) loadingState = !!l
            if (error !== undefined) errorMsg = String(error || '')
            if (hint !== undefined) hintMsg = String(hint || '')
            if (nextItems !== undefined) items = Array.isArray(nextItems) ? nextItems : []
            syncSpin()
            if (popup) renderList()
        },
        async load(loader) {
            const myId = ++reqId
            loadingState = true
            errorMsg = ''
            hintMsg = ''
            syncSpin()
            if (popup) renderList()
            try {
                const res = await loader()
                if (myId !== reqId || !host.isConnected) return null
                loadingState = false
                if (res && res.ok) {
                    items = Array.isArray(res.models) ? res.models : []
                    errorMsg = ''
                } else {
                    items = []
                    errorMsg = (res && res.error) || tt('无法获取模型列表', 'Failed to fetch model list')
                }
                syncSpin()
                if (popup) renderList()
                return res
            } catch (err) {
                if (myId !== reqId || !host.isConnected) return null
                loadingState = false
                items = []
                errorMsg = String((err && err.message) || err || tt('无法获取模型列表', 'Failed to fetch model list'))
                syncSpin()
                if (popup) renderList()
                return null
            }
        },
        invalidate() { reqId++ },
        open,
        close,
        focus() { input.focus() },
        destroy() { reqId++; close() },
    }
}

// What a source offers, asked once a session for each source (an agent is started for it).
const asked = new Map()
export function clearOfferedCache(provider = '') {
    if (!provider) { asked.clear(); return }
    const prefix = `${provider}\n`
    for (const key of Array.from(asked.keys())) {
        if (key.startsWith(prefix)) asked.delete(key)
    }
}
export function offered(provider, model = '', { refresh = false } = {}) {
    const key = `${provider}\n${model}`
    if (refresh) clearOfferedCache(provider)
    if (!asked.has(key)) {
        const params = { provider, ...(model ? { model } : {}), ...(refresh ? { refresh: '1' } : {}) }
        asked.set(key, get('/api/app/models/catalog', params).then((got) => { if (!got) asked.delete(key); return got }))
    }
    return asked.get(key)
}
// Keep a model of a source in the list (as its source describes it) and give its entry.
export async function use(provider, model, { name = '', fast = false } = {}) {
    const r = await post('/api/app/models', { action: 'use', provider, model, ...(name ? { name } : {}), ...(fast ? { fast: true } : {}) })
    return r.ok && r.data ? r.data : { error: r.error, fix: r.fix }
}

// Every model a source offers, to pick one: the dialog behind "More models of ...". `then(entry,
// models)` gets the entry the pick was kept as.
export async function more(provider, source, { current = '', then, onCancel = null, title } = {}) {
    let accepted = false
    const d = dialog(`<h5>${esc(title || tt(`${source} 的模型`, `Models of ${source}`))}</h5>
<div data-list>${loading(tt(`正在获取 ${source} 模型列表…`, `Fetching models from ${source}…`))}</div>
<div class="row"><span class="res" role="status"></span><button type="button" class="btn quiet" data-refresh>${tt('刷新', 'Refresh')}</button><button type="button" class="btn quiet" data-no>${tt('取消', 'Cancel')}</button><button type="button" class="btn" data-default disabled>${tt('使用此模型', 'Use model')}</button></div>`, {
        onClose: () => { if (!accepted && onCancel) setTimeout(onCancel, 0) },
    })
    d.querySelector('[data-no]').onclick = closeDialog
    const box = d.querySelector('[data-list]'), ok = d.querySelector('[data-default]'), res = d.querySelector('.res'), refreshBtn = d.querySelector('[data-refresh]')
    let chosen = null
    const render = async (refresh = false) => {
        chosen = null
        ok.disabled = true
        if (refreshBtn) refreshBtn.disabled = true
        res.textContent = ''
        box.innerHTML = loading(tt(`正在获取 ${source} 模型列表…`, `Fetching models from ${source}…`))
        const got = await offered(provider, '', { refresh })
        if (!d.isConnected) return
        if (refreshBtn) refreshBtn.disabled = false
        const rows = (got && got.models) || []
        if (!got) { box.innerHTML = problem(failed.get('/api/app/models/catalog'), { title: tt(`无法获取 ${source} 模型列表`, `Failed to fetch models from ${source}`) }); return }
        if (!rows.length) { box.innerHTML = empty(tt(`${source} 未返回可用模型`, `${source} returned no available models`)); return }
        const at = current || got.current || ''
        chosen = rows.some((m) => m.id === at) ? at : null
        box.innerHTML = (rows.length > 8 ? `<input class="field" data-find placeholder="${tt('搜索模型', 'Search models')}" aria-label="${tt('搜索模型', 'Search models')}">` : '')
            + `<div class="picks" role="radiogroup" aria-label="${esc(source)}">${rows.map((m) => `<button type="button" class="opt${m.id === chosen ? ' on' : ''}" role="radio" aria-checked="${m.id === chosen}" data-id="${esc(m.id)}"><b>${esc(m.name || modelName(m.id))}${m.id === got.current ? ` <em>${tt('当前', 'current')}</em>` : ''}</b><small>${esc(m.description || m.id)}</small></button>`).join('')}</div>`
        ok.disabled = !chosen
        const group = radios(box.querySelector('.picks'), (b) => { chosen = b.dataset.id; ok.disabled = false }, { enter: true })
        const find = box.querySelector('[data-find]')
        if (find) {
            find.oninput = () => { const q = find.value.toLowerCase(); $$('[data-id]', box).forEach((b) => { b.hidden = !!q && !b.textContent.toLowerCase().includes(q) }); group.stops() }
            find.onkeydown = (e) => { if (e.key === 'ArrowDown' && group.first()) { e.preventDefault(); group.first().click(); group.first().focus() } }
            find.focus()
        } else (box.querySelector('.opt.on') || box.querySelector('.opt')).focus()
    }
    if (refreshBtn) refreshBtn.onclick = () => render(true)
    await render(false)
    ok.onclick = async () => {
        if (!chosen) return
        ok.disabled = true
        res.innerHTML = `<span class="spin"></span>${tt('正在保存模型配置…', 'Saving model configuration…')}`
        const kept = await use(provider, chosen)
        if (!kept.entry) { ok.disabled = false; res.innerHTML = `<span class="c-failed">✕ ${esc(kept.error || tt('保存失败', 'Failed to save'))}</span>${kept.fix ? `<small class="fix">${esc(kept.fix)}</small>` : ''}`; return }
        accepted = true
        closeDialog()
        if (then) then(kept.entry, kept.models || [])
    }
}

// Single source of truth for resolving a chat's effective default & active model entry,
// matching backend Life resolution: chat override -> current identity default -> global default.
export function resolveDefaultEntry(modelsList, status, identityModel = '') {
    const list = Array.isArray(modelsList) ? modelsList : []
    const find = (id) => (id ? list.find((m) => m.id === id) || null : null)
    const idMod = String(identityModel || '').trim()
    if (idMod) {
        const hit = find(idMod) || list.find((m) => m.model === idMod) || null
        if (hit) return hit
    }
    const llm = (status || {}).llm || {}
    return find(llm.id) || (llm.model ? llm : null)
}

export function resolveChatModel(modelsList, status, { chatModel = '', identityModel = '' } = {}) {
    const list = Array.isArray(modelsList) ? modelsList : []
    const cMod = String(chatModel || '').trim()
    if (cMod) {
        const hit = list.find((m) => m.id === cMod) || null
        if (hit) return hit
    }
    return resolveDefaultEntry(list, status, identityModel)
}
