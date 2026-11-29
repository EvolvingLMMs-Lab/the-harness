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
import { $$, dialog, closeDialog, radios, empty, problem, loading, menu, toast } from './ui.js'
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
        for (const g of groups) {
            const cat = extraCatalog.get(g.provider) || []
            const savedIds = new Set(g.models.map((m) => m.model))
            const inlineCat = isAgent(g.provider) ? cat.filter((x) => !savedIds.has(x.id)) : []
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

    const node = menu(anchor, buildItems(), {
        side,
        align,
        cls: 'model-menu',
        label: tt('选择模型', 'Select model'),
        filter: tt('搜索模型或提供方…', 'Search models or providers…'),
        footer: footer.length ? footer : null,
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

// What a source offers, asked once a session for each source (an agent is started for it).
const asked = new Map()
export function offered(provider, model = '') {
    const key = `${provider}\n${model}`
    if (!asked.has(key)) asked.set(key, get('/api/app/models/catalog', { provider, ...(model ? { model } : {}) }).then((got) => { if (!got) asked.delete(key); return got }))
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
<div class="row"><span class="res" role="status"></span><button type="button" class="btn quiet" data-no>${tt('取消', 'Cancel')}</button><button type="button" class="btn" data-default disabled>${tt('使用此模型', 'Use model')}</button></div>`, {
        onClose: () => { if (!accepted && onCancel) setTimeout(onCancel, 0) },
    })
    d.querySelector('[data-no]').onclick = closeDialog
    const box = d.querySelector('[data-list]'), ok = d.querySelector('[data-default]'), res = d.querySelector('.res')
    const got = await offered(provider)
    if (!d.isConnected) return
    const rows = (got && got.models) || []
    if (!got) { box.innerHTML = problem(failed.get('/api/app/models/catalog'), { title: tt(`无法获取 ${source} 模型列表`, `Failed to fetch models from ${source}`) }); return }
    if (!rows.length) { box.innerHTML = empty(tt(`${source} 未返回可用模型`, `${source} returned no available models`)); return }
    const at = current || got.current || ''
    let chosen = rows.some((m) => m.id === at) ? at : null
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
