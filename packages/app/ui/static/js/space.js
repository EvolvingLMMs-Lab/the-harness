// Universal ASP v0 Space Surface for the Right Split Panel (and expanded full-width mode).
// - Real-time updates over SSE (/api/agent/space_stream), zero polling.
// - Sandboxed ASP `views` iframe Host Bridge using JSON-RPC 2.0 over postMessage
//   (aligned with MCP Apps io.modelcontextprotocol/ui & ASP ext-views).
// - Generic Structure View + inline ASP Edit + dynamic Vocabulary runner + Record stream
//   with full five-state ASP Outcome rendering (done / refused / failed / cancelled / unknown).
import { agent } from './api.js'
import { esc, tt, language } from './i18n.js'
import { ic, toast, loading, empty, dialog, closeDialog, press, said } from './ui.js'
import { icon } from './icons.js'

const RPC_METHODS = new Set([
    'asp/initialize',
    'asp/notifications/initialized',
    'asp/observe',
    'asp/record',
    'asp/blob',
    'asp/act',
    'asp/edit',
])
const LEGACY_TYPES = new Set(['asp.view.ready', 'asp.view.act', 'asp.view.edit'])

let state = {
    container: null,
    appRef: null,
    place: null,
    mode: 'auto', // 'auto' | 'view' | 'structure' | 'record'
    displayMode: 'panel', // 'panel' | 'expanded'
    data: null,
    blobHash: null,
    blobHtml: null,
    iframe: null,
    frameReady: false,
    stream: null,
    streamKey: '',
    lastOutcome: null,
    selectedThing: null,
    busy: false,
}

let listenerBound = false

// ── Pure testable contract helpers ──

export function summarizeStructure(observation) {
    const struct = (observation && observation.structure) || {}
    const things = Array.isArray(struct.things) ? struct.things : []
    const relations = Array.isArray(struct.relations) ? struct.relations : []
    const byType = new Map()
    for (const thing of things) {
        const type = String(thing.type || 'unknown')
        if (!byType.has(type)) byType.set(type, [])
        byType.get(type).push(thing)
    }
    const groups = [...byType.entries()]
        .sort(([a], [b]) => a.localeCompare(b))
        .map(([type, items]) => ({ type, count: items.length, items }))
    return {
        seq: observation && observation.seq != null ? observation.seq : 0,
        thingCount: things.length,
        relationCount: relations.length,
        groups,
        relations,
    }
}

export function extractEditableFields(thing) {
    if (!thing || typeof thing !== 'object') return []
    const skip = new Set(['id', 'type', 'updated_at', 'meta'])
    return Object.entries(thing)
        .filter(([k, v]) => !skip.has(k) && (typeof v === 'string' || typeof v === 'number' || typeof v === 'boolean'))
        .map(([key, value]) => ({ key, value }))
}

export function verbsForThing(vocabulary, thing = null) {
    const verbs = (vocabulary && vocabulary.verbs) || {}
    const types = (vocabulary && vocabulary.types) || {}
    const entries = Object.entries(verbs).sort(([a], [b]) => a.localeCompare(b))
    if (!thing || !thing.type) return entries
    const ancestry = new Set([thing.type])
    let cur = types[thing.type]
    while (cur && cur.parent && !ancestry.has(cur.parent)) {
        ancestry.add(cur.parent)
        cur = types[cur.parent]
    }
    return entries.filter(([, decl]) => !decl || !decl.object || ancestry.has(decl.object))
}

export function formatOutcome(outcome) {
    if (!outcome || typeof outcome !== 'object') {
        return { end: 'done', symbol: '✓', headline: 'done', detail: '', unconfirmed: [], known: null, effects: [] }
    }
    const end = String(outcome.end || 'done')
    const symbols = { done: '✓', refused: '⊘', failed: '✗', cancelled: '–', unknown: '?' }
    const reason = outcome.reason
    let detail = ''
    if (reason && typeof reason === 'object') {
        detail = [reason.code, reason.text].filter(Boolean).join(': ')
    } else if (reason) {
        detail = String(reason)
    }
    const unconfirmed = Array.isArray(outcome.unconfirmed) ? outcome.unconfirmed : []
    const known = outcome.known && typeof outcome.known === 'object' && Object.keys(outcome.known).length ? outcome.known : null
    const effects = Array.isArray(outcome.effects) ? outcome.effects : []
    const headline = `${symbols[end] || '·'} ${end}${outcome.seq != null ? ` #${outcome.seq}` : ''}`
    return { end, symbol: symbols[end] || '·', headline, detail, unconfirmed, known, effects }
}

export function buildVerbPayload(place, verb, objectId, rawArgsJson, basis = null) {
    const trimmedVerb = String(verb || '').trim()
    if (!trimmedVerb) throw new Error('verb is required')
    let args = {}
    const text = String(rawArgsJson || '').trim()
    if (text) {
        const parsed = JSON.parse(text)
        if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
            throw new Error('args must be a JSON object')
        }
        args = parsed
    }
    const payload = { op: 'act', place: place || '', verb: trimmedVerb, args }
    if (objectId && String(objectId).trim()) payload.object = String(objectId).trim()
    if (basis != null && basis !== '') payload.basis = Number(basis)
    return payload
}

export function normalizeBridgeRequest(msg, defaultPlace = '') {
    if (!msg || typeof msg !== 'object') return null
    // Standard JSON-RPC 2.0 Host Bridge (aligned with MCP Apps / ASP ext-views)
    if (msg.jsonrpc === '2.0' && typeof msg.method === 'string') {
        if (!RPC_METHODS.has(msg.method)) return null
        const p = (msg.params && typeof msg.params === 'object' && !Array.isArray(msg.params)) ? msg.params : {}
        const id = msg.id ?? null
        if (msg.method === 'asp/initialize') return { protocol: 'rpc', type: 'initialize', id, params: p }
        if (msg.method === 'asp/notifications/initialized') return { protocol: 'rpc', type: 'initialized' }
        if (msg.method === 'asp/observe') {
            return { protocol: 'rpc', type: 'observe', id, body: { op: 'observe', place: defaultPlace, ...(p.forms ? { forms: Array.isArray(p.forms) ? p.forms.join(',') : String(p.forms) } : {}) } }
        }
        if (msg.method === 'asp/record') {
            return { protocol: 'rpc', type: 'record', id, body: { op: 'record', place: defaultPlace, ...(p.after != null ? { after: p.after } : {}), ...(p.limit != null ? { limit: p.limit } : {}) } }
        }
        if (msg.method === 'asp/blob') {
            if (!p.hash || typeof p.hash !== 'string') return null
            return { protocol: 'rpc', type: 'blob', id, body: { op: 'blob', place: defaultPlace, hash: p.hash } }
        }
        if (msg.method === 'asp/act') {
            if (!p.verb || typeof p.verb !== 'string') return null
            return {
                protocol: 'rpc',
                type: 'act',
                id,
                body: {
                    op: 'act',
                    place: defaultPlace,
                    verb: p.verb,
                    object: p.object ?? null,
                    args: (p.args && typeof p.args === 'object' && !Array.isArray(p.args)) ? p.args : {},
                    ...(p.basis != null ? { basis: p.basis } : {}),
                    ...(p.id ? { id: String(p.id) } : {}),
                },
            }
        }
        if (msg.method === 'asp/edit') {
            if (!Array.isArray(p.changes) || !p.changes.length) return null
            return {
                protocol: 'rpc',
                type: 'edit',
                id,
                body: {
                    op: 'edit',
                    place: defaultPlace,
                    changes: p.changes,
                    ...(p.basis != null ? { basis: p.basis } : {}),
                    ...(p.id ? { id: String(p.id) } : {}),
                },
            }
        }
        return null
    }
    // Compatibility fallback for earlier asp.view.* custom views
    if (LEGACY_TYPES.has(msg.type)) {
        if (msg.type === 'asp.view.ready') return { protocol: 'legacy', type: 'initialize', id: null, params: {} }
        if (msg.type === 'asp.view.act') {
            if (!msg.verb || typeof msg.verb !== 'string') return null
            return {
                protocol: 'legacy',
                type: 'act',
                id: msg.requestId || null,
                body: {
                    op: 'act',
                    place: defaultPlace,
                    verb: msg.verb,
                    object: msg.object ?? null,
                    args: (msg.args && typeof msg.args === 'object' && !Array.isArray(msg.args)) ? msg.args : {},
                    ...(msg.basis != null ? { basis: msg.basis } : {}),
                },
            }
        }
        if (msg.type === 'asp.view.edit') {
            if (!Array.isArray(msg.changes) || !msg.changes.length) return null
            return {
                protocol: 'legacy',
                type: 'edit',
                id: msg.requestId || null,
                body: {
                    op: 'edit',
                    place: defaultPlace,
                    changes: msg.changes,
                    ...(msg.basis != null ? { basis: msg.basis } : {}),
                },
            }
        }
    }
    return null
}

// ── Host Bridge postMessage transport ──

function currentTheme() {
    return typeof document !== 'undefined' && document.documentElement.dataset.theme === 'light' ? 'light' : 'dark'
}

const HOST_STYLE_VARS = [
    '--ar-bg', '--ar-surface', '--ar-raise', '--ar-fg', '--ar-muted', '--ar-dim',
    '--ar-line', '--ar-accent', '--ar-pink',
    '--ar-outcome-done', '--ar-outcome-refused', '--ar-outcome-failed',
    '--ar-outcome-cancelled', '--ar-outcome-unknown',
    '--ar-display', '--ar-body', '--ar-mono',
    '--r-sm', '--r-md', '--r-lg',
]

function hostStyleVariables() {
    const out = {}
    if (typeof document === 'undefined' || typeof getComputedStyle !== 'function') return out
    const cs = getComputedStyle(document.documentElement)
    for (const k of HOST_STYLE_VARS) {
        const v = cs.getPropertyValue(k).trim()
        if (v) out[k] = v
    }
    return out
}

function hostContextPayload() {
    const d = state.data || {}
    return {
        theme: currentTheme(),
        locale: language(),
        displayMode: state.displayMode,
        place: state.place || d.place || '',
        presence: d.owner_presence || null,
        agentPresence: d.agent_presence || null,
        role: d.owner_mode === 'shared' ? 'shared' : 'owner',
        styles: { variables: hostStyleVariables() },
    }
}

function postToFrame(payload) {
    if (!state.iframe || !state.iframe.contentWindow) return
    state.iframe.contentWindow.postMessage(payload, '*')
}

export function syncHostContext(displayMode = null) {
    if (displayMode) state.displayMode = displayMode
    if (!state.frameReady) return
    postToFrame({ jsonrpc: '2.0', method: 'asp/notifications/hostContext', params: hostContextPayload() })
}

function pushObservationToFrame(entries = []) {
    if (!state.iframe || !state.data) return
    const d = state.data
    if (entries.length) {
        for (const entry of entries) {
            postToFrame({
                jsonrpc: '2.0',
                method: 'asp/notifications/event',
                params: { entry, observation: d.observation || null },
            })
        }
    } else {
        postToFrame({
            jsonrpc: '2.0',
            method: 'asp/notifications/observation',
            params: { observation: d.observation || null, record: d.record || [] },
        })
    }
    // Legacy state push for non-RPC views
    postToFrame({
        type: 'asp.view.state',
        theme: currentTheme(),
        place: state.place,
        observation: d.observation || null,
        record: d.record || [],
        vocabulary: d.vocabulary || {},
    })
}

async function onWindowMessage(ev) {
    if (!state.iframe || ev.source !== state.iframe.contentWindow) return
    const norm = normalizeBridgeRequest(ev.data, state.place || '')
    if (!norm) return
    const app = state.appRef
    if (norm.type === 'initialized') {
        state.frameReady = true
        return
    }
    if (norm.type === 'initialize') {
        state.frameReady = true
        const d = state.data || {}
        if (norm.protocol === 'rpc') {
            postToFrame({
                jsonrpc: '2.0',
                id: norm.id,
                result: {
                    protocolVersion: 0,
                    hostInfo: { name: 'the-harness' },
                    hostContext: hostContextPayload(),
                    capabilities: d.capabilities || {},
                    vocabulary: d.vocabulary || {},
                    observation: d.observation || null,
                    record: d.record || [],
                },
            })
        } else {
            pushObservationToFrame()
        }
        return
    }
    if (!app || !app.identity || !app.identity.id) return
    let res
    if (norm.type === 'act' || norm.type === 'edit') {
        res = await agent.spaceAct(app.identity.id, norm.body)
    } else {
        const data = await agent.space(app.identity.id, norm.body)
        res = data ? { ok: true, data } : { ok: false, error: 'request failed' }
    }
    if (res && res.ok && res.data) {
        if (res.data.observation && state.data) state.data.observation = res.data.observation
        if (res.data.outcome) state.lastOutcome = res.data.outcome
    }
    if (norm.protocol === 'rpc') {
        if (res && res.ok) {
            postToFrame({ jsonrpc: '2.0', id: norm.id, result: res.data || {} })
        } else {
            postToFrame({ jsonrpc: '2.0', id: norm.id, error: { code: -32000, message: (res && res.error) || 'action failed' } })
        }
    } else if (norm.id) {
        postToFrame({
            type: 'asp.view.reply',
            requestId: norm.id,
            ok: !!(res && res.ok),
            outcome: res && res.data ? res.data.outcome : null,
            error: res && !res.ok ? res.error : null,
        })
    }
    if (res && res.ok && res.data && res.data.observation && state.container) {
        updateHeaderMeta()
    }
}

function ensureBridgeListener() {
    if (listenerBound || typeof window === 'undefined') return
    window.addEventListener('message', onWindowMessage)
    listenerBound = true
}

// ── SSE real-time stream (zero polling) ──

function closeStream() {
    if (state.stream) {
        try { state.stream.close() } catch { /* ignore */ }
        state.stream = null
    }
    state.streamKey = ''
}

function ensureStream(app) {
    if (typeof EventSource !== 'function' || !app || !app.identity || !app.identity.id || !state.place) return
    const key = `${app.identity.id}:${state.place}`
    if (state.stream && state.streamKey === key) return
    closeStream()
    const after = (state.data && state.data.observation && state.data.observation.seq) || 0
    const url = agent.spaceStreamUrl(app.identity.id, state.place, after)
    const es = new EventSource(url)
    state.stream = es
    state.streamKey = key
    es.addEventListener('space', (ev) => {
        if (state.stream !== es || !state.container) return
        try {
            const msg = JSON.parse(ev.data)
            if (!state.data) return
            const prevOnline = state.data.online
            state.data.online = !!msg.online
            if (msg.owner_presence) state.data.owner_presence = msg.owner_presence
            if (msg.agent_presence) state.data.agent_presence = msg.agent_presence
            if (msg.owner_mode) state.data.owner_mode = msg.owner_mode
            if (msg.observation) state.data.observation = msg.observation
            const incoming = Array.isArray(msg.entries) ? msg.entries : []
            if (incoming.length) {
                const seen = new Set((state.data.record || []).map((r) => r.seq))
                const added = incoming.filter((r) => !seen.has(r.seq))
                if (added.length) state.data.record = [...(state.data.record || []), ...added].slice(-200)
            }
            if (prevOnline !== state.data.online) {
                refresh(app, { quiet: true })
                return
            }
            updateHeaderMeta()
            if (effectiveMode() === 'view' && state.iframe) {
                pushObservationToFrame(incoming)
            } else {
                drawSurface(app)
            }
        } catch { /* ignore malformed frame */ }
    })
}

// ── Rendering ──

function hasViewBundle() {
    return !!(state.data && state.data.online && Array.isArray(state.data.views) && state.data.views.length > 0 && state.blobHtml)
}

function effectiveMode() {
    if (state.mode === 'record') return 'record'
    if (state.mode === 'structure') return 'structure'
    if (state.mode === 'view') return hasViewBundle() ? 'view' : 'structure'
    return hasViewBundle() ? 'view' : 'structure'
}

function presenceTag(source, data) {
    if (!source) return ''
    if (data && data.owner_presence && source === `presence/${data.owner_presence}`) return 'owner'
    if (data && data.agent_presence && source === `presence/${data.agent_presence}`) return 'agent'
    return String(source)
}

function renderOutcomeBanner() {
    if (!state.lastOutcome) return ''
    const f = formatOutcome(state.lastOutcome)
    const cls = f.end === 'done' ? 'done' : f.end === 'unknown' ? 'unknown' : f.end === 'refused' ? 'refused' : f.end === 'cancelled' ? 'cancelled' : 'failed'
    const effectLabels = f.effects
        .map((e) => (e && typeof e === 'object' ? (e.thing || e.summary || e.id || '') : String(e || '')))
        .filter(Boolean)
    const effectsText = effectLabels.length ? `${effectLabels.join(', ')} (${f.effects.length})` : String(f.effects.length)
    const extras = [
        f.detail ? `<span class="sp-out-d">${esc(f.detail)}</span>` : '',
        f.known ? `<span class="sp-out-d">${tt('已确认', 'known')}: ${esc(JSON.stringify(f.known))}</span>` : '',
        f.unconfirmed.length ? `<span class="sp-out-d">${tt('未确认', 'unconfirmed')}: ${esc(f.unconfirmed.join(', '))}</span>` : '',
        f.effects.length ? `<span class="sp-out-d">${tt('已生效', 'effects')}: ${esc(effectsText)}</span>` : '',
    ].filter(Boolean).join('')
    return `<div class="sp-outcome is-${cls}" role="status"><b>${esc(f.headline)}</b>${extras}</div>`
}

function renderBar(data) {
    const places = (data && data.places) || []
    const online = !!(data && data.online)
    const mode = effectiveMode()
    const hasV = hasViewBundle()
    const placeSelect = places.length > 1
        ? `<select class="sp-select" aria-label="${tt('切换空间', 'Select space')}">${places.map((p) => `<option value="${esc(p.id)}"${p.id === state.place ? ' selected' : ''}>${esc(p.title || p.id)}</option>`).join('')}</select>`
        : `<span class="sp-name">${esc((data && (data.title || data.place)) || state.place || tt('空间', 'Space'))}</span>`
    return `<div class="sp-bar">
        <span class="sp-dot${online ? ' on' : ''}" title="${online ? tt('在线', 'Online') : tt('离线', 'Offline')}"></span>
        ${placeSelect}
        <span class="grow"></span>
        <div class="sp-seg" role="tablist">
            ${hasV ? `<button type="button" role="tab" aria-selected="${mode === 'view'}" class="${mode === 'view' ? 'on' : ''}" data-sp-mode="view">${tt('视图', 'View')}</button>` : ''}
            <button type="button" role="tab" aria-selected="${mode === 'structure'}" class="${mode === 'structure' ? 'on' : ''}" data-sp-mode="structure">${tt('结构', 'Structure')}</button>
            <button type="button" role="tab" aria-selected="${mode === 'record'}" class="${mode === 'record' ? 'on' : ''}" data-sp-mode="record">${tt('记录', 'Record')}</button>
        </div>
        ${ic('retry', tt('刷新', 'Refresh'), { attrs: 'data-sp-refresh' })}
    </div>`
}

function updateHeaderMeta() {
    // seq is shown in Structure / Record headers and synced live to custom views via host notifications.
}

function renderRecordView(data) {
    const records = (data && Array.isArray(data.record) ? data.record : []).slice().reverse()
    const rows = records.length ? records.map((r) => {
        const who = presenceTag(r.source, data)
        const end = (r.data && r.data.end) || r.end || ''
        const sym = end ? ({ done: '✓', refused: '⊘', failed: '✗', cancelled: '–', unknown: '?' }[end] || '') : ''
        const extra = r.verb || (r.data && r.data.verb) || (r.data && (r.data.title || r.data.path || r.data.thing || r.data.item)) || ''
        return `<div class="sp-rec">
            <span class="sp-rec-seq">#${esc(String(r.seq ?? '?'))}</span>
            <span class="sp-rec-who${who === 'owner' ? ' is-owner' : who === 'agent' ? ' is-agent' : ''}">${esc(who || 'space')}</span>
            <span class="sp-rec-type">${esc(r.type || '')}</span>
            ${sym ? `<span class="sp-rec-end is-${esc(end)}">${sym} ${esc(end)}</span>` : ''}
            ${extra ? `<span class="sp-rec-x">${esc(String(extra))}</span>` : ''}
        </div>`
    }).join('') : empty(tt('暂无记录', 'No records'), '')
    return `<div class="sp-scroll sp-recs">${rows}</div>`
}

function renderStructureView(data) {
    if (!data || !data.online) return `<div class="sp-empty">${empty(tt('空间离线', 'Space offline'), '')}</div>`
    const summary = summarizeStructure(data.observation)
    const things = (data.observation && data.observation.structure && data.observation.structure.things) || []
    const selected = things.find((t) => t.id === state.selectedThing) || null
    const vocab = data.vocabulary || {}
    const verbs = verbsForThing(vocab, selected)
    const editCaps = (data.capabilities && data.capabilities.edit && Array.isArray(data.capabilities.edit.changes) && data.capabilities.edit.changes.includes('set'))

    const groupsHtml = summary.groups.length ? summary.groups.map((g) => `
      <div class="sp-group">
        <div class="sp-group-h"><span>${esc(g.type)}</span><span class="sp-count">${g.count}</span></div>
        <div class="sp-items">${g.items.map((item) => {
            const fields = extractEditableFields(item)
            const isSel = selected && selected.id === item.id
            return `<div class="sp-card${isSel ? ' on' : ''}" data-sp-thing="${esc(item.id)}">
              <div class="sp-card-top"><strong>${esc(item.title || item.name || item.path || item.id)}</strong><code>${esc(item.id)}</code></div>
              <div class="sp-fields">${fields.map((f) => `<span class="sp-kv">${esc(f.key)}: <em>${esc(String(f.value).slice(0, 120))}</em></span>`).join('')}</div>
              ${isSel && editCaps && fields.length ? `<form class="sp-edit-form" data-sp-edit="${esc(item.id)}">
                <select name="property">${fields.map((f) => `<option value="${esc(f.key)}">${esc(f.key)}</option>`).join('')}</select>
                <input name="value" value="${esc(String(fields[0].value))}" placeholder="${tt('新值', 'New value')}">
                <button type="submit">${tt('保存', 'Set')}</button>
              </form>` : ''}
            </div>`
        }).join('')}</div>
      </div>`).join('') : empty(tt('暂无实体', 'No things'), '')

    const verbOptions = verbs.map(([name, decl]) =>
        `<option value="${esc(name)}">${esc(name)}${decl && decl.effect ? ` [${esc(decl.effect)}]` : ''}</option>`
    ).join('')
    const objOptions = [`<option value="">${tt('（无目标对象）', '(no object)')}</option>`]
        .concat(things.map((t) => `<option value="${esc(t.id)}"${selected && selected.id === t.id ? ' selected' : ''}>${esc(t.id)}</option>`))
        .join('')

    return `<div class="sp-struct">
      <div class="sp-col">
        <div class="sp-sec-h"><span>${tt('实体', 'Things')}</span><span class="sp-count">${summary.thingCount} · ${summary.relationCount} rel</span></div>
        <div class="sp-scroll">${groupsHtml}</div>
      </div>
      <div class="sp-col">
        <div class="sp-sec-h"><span>${tt('动作', 'Act')}</span><span class="sp-count">${verbs.length}</span></div>
        ${renderOutcomeBanner()}
        <form class="sp-act-form">
          <select name="verb" aria-label="${tt('动词', 'Verb')}">${verbOptions}</select>
          <select name="object" aria-label="${tt('对象', 'Object')}">${objOptions}</select>
          <textarea name="args" rows="3" placeholder='{}' aria-label="${tt('参数 JSON', 'Arguments JSON')}"></textarea>
          <div class="sp-act-foot">
            <label class="sp-basis"><input type="checkbox" name="use_basis" checked><span>basis #${esc(String(summary.seq))}</span></label>
            <button type="submit">${tt('执行', 'Run')}</button>
          </div>
        </form>
        <div class="sp-sec-h"><span>${tt('记录', 'Record')}</span><span class="sp-count">${(data.record || []).length}</span></div>
        ${renderRecordView(data)}
      </div>
    </div>`
}

function drawSurface(app) {
    const root = state.container
    if (!root) return
    const data = state.data
    if (!data) {
        root.innerHTML = `<div class="sp-empty">${loading()}</div>`
        return
    }
    const mode = effectiveMode()
    if (mode === 'view') {
        const existingFrame = root.querySelector('iframe.pg-space-frame')
        if (existingFrame && existingFrame.dataset.hash === state.blobHash) {
            const bar = root.querySelector('.sp-bar')
            if (bar) bar.outerHTML = renderBar(data)
            wireBarEvents(app)
            pushObservationToFrame()
            return
        }
        root.innerHTML = `${renderBar(data)}<div class="sp-stage"><iframe class="pg-space-frame" sandbox="allow-scripts" title="${esc(data.title || state.place || 'Space')}" data-hash="${esc(state.blobHash)}"></iframe></div>`
        const iframe = root.querySelector('iframe.pg-space-frame')
        state.iframe = iframe
        state.frameReady = false
        iframe.srcdoc = state.blobHtml
        wireBarEvents(app)
        return
    }
    state.iframe = null
    state.frameReady = false
    const bodyHtml = mode === 'record' ? `${renderOutcomeBanner()}${renderRecordView(data)}` : renderStructureView(data)
    root.innerHTML = `${renderBar(data)}<div class="sp-stage">${bodyHtml}</div>`
    wireBarEvents(app)
    wireStructureEvents(app)
}

function wireBarEvents(app) {
    const root = state.container
    if (!root) return
    const sel = root.querySelector('.sp-select')
    if (sel) {
        sel.onchange = () => {
            state.place = sel.value
            state.blobHash = null
            state.blobHtml = null
            state.selectedThing = null
            state.lastOutcome = null
            closeStream()
            refresh(app)
        }
    }
    root.querySelectorAll('[data-sp-mode]').forEach((btn) => {
        btn.onclick = () => {
            state.mode = btn.dataset.spMode
            drawSurface(app)
        }
    })
    const refBtn = root.querySelector('[data-sp-refresh]')
    if (refBtn) refBtn.onclick = () => refresh(app)
}

function wireStructureEvents(app) {
    const root = state.container
    if (!root) return
    root.querySelectorAll('[data-sp-thing]').forEach((card) => {
        card.onclick = (ev) => {
            if (ev.target.closest('form, input, select, button')) return
            const tid = card.dataset.spThing
            state.selectedThing = state.selectedThing === tid ? null : tid
            drawSurface(app)
        }
    })
    root.querySelectorAll('[data-sp-edit]').forEach((form) => {
        const propSel = form.querySelector('select[name="property"]')
        const valIn = form.querySelector('input[name="value"]')
        const tid = form.dataset.spEdit
        const things = (state.data && state.data.observation && state.data.observation.structure && state.data.observation.structure.things) || []
        const thing = things.find((t) => t.id === tid)
        if (propSel && valIn && thing) {
            propSel.onchange = () => { valIn.value = String(thing[propSel.value] ?? '') }
        }
        form.onsubmit = async (ev) => {
            ev.preventDefault()
            const fd = new FormData(form)
            const basis = state.data && state.data.observation ? state.data.observation.seq : null
            const r = await agent.spaceAct(app.identity.id, {
                op: 'edit',
                place: state.place,
                changes: [{ op: 'set', thing: tid, property: String(fd.get('property')), value: String(fd.get('value') ?? '') }],
                ...(basis != null ? { basis } : {}),
            })
            if (!r.ok) return toast(r.error || tt('保存失败', 'Edit failed'))
            state.lastOutcome = r.data && r.data.outcome
            if (r.data && r.data.observation && state.data) state.data.observation = r.data.observation
            drawSurface(app)
        }
    })
    const form = root.querySelector('.sp-act-form')
    if (form) {
        form.onsubmit = async (ev) => {
            ev.preventDefault()
            const fd = new FormData(form)
            try {
                const useBasis = !!fd.get('use_basis')
                const basis = useBasis && state.data && state.data.observation ? state.data.observation.seq : null
                const payload = buildVerbPayload(state.place, fd.get('verb'), fd.get('object'), fd.get('args'), basis)
                const r = await agent.spaceAct(app.identity.id, payload)
                if (!r.ok) return toast(r.error || tt('执行失败', 'Action failed'))
                state.lastOutcome = r.data && r.data.outcome
                if (r.data && r.data.observation && state.data) state.data.observation = r.data.observation
                await refresh(app, { quiet: true })
            } catch (err) {
                toast(String(err && err.message ? err.message : err))
            }
        }
    }
}

async function refresh(app, { quiet = false } = {}) {
    if (!app || !app.identity || !app.identity.id) return
    if (state.busy && quiet) return
    state.busy = true
    try {
        const data = await agent.space(app.identity.id, { ...(state.place ? { place: state.place } : {}), op: 'state' })
        if (!data) return
        state.data = data
        if (data.place) state.place = data.place
        const viewDesc = Array.isArray(data.views) && data.views.length ? data.views[0] : null
        if (data.online && viewDesc && viewDesc.bundle && viewDesc.bundle !== state.blobHash) {
            const blob = await agent.space(app.identity.id, { place: state.place, op: 'blob', hash: viewDesc.bundle })
            if (blob && typeof blob.text === 'string') {
                state.blobHash = viewDesc.bundle
                state.blobHtml = blob.text
            }
        } else if (!viewDesc) {
            state.blobHash = null
            state.blobHtml = null
        }
        drawSurface(app)
        ensureStream(app)
    } finally {
        state.busy = false
    }
}

export async function mount(container, app, place = null, { displayMode = 'panel' } = {}) {
    ensureBridgeListener()
    const changedPlace = place && place !== state.place
    state.container = container
    state.appRef = app
    state.displayMode = displayMode
    if (changedPlace) {
        closeStream()
        state.place = place
        state.data = null
        state.blobHash = null
        state.blobHtml = null
        state.selectedThing = null
        state.lastOutcome = null
    } else if (place) {
        state.place = place
    }
    if (container && !state.data) container.innerHTML = `<div class="sp-empty">${loading()}</div>`
    await refresh(app)
}

export function unmount() {
    closeStream()
    state.container = null
    state.iframe = null
    state.frameReady = false
}

export function currentPlace() {
    return state.place
}

// ── Connect external or packaged ASP Space dialog ──

export async function connectSpaceDialog(app, { then = null } = {}) {
    const listed = await agent.placesList(app.identity.id)
    const avail = (listed && Array.isArray(listed.available_spaces) ? listed.available_spaces : []).filter((s) => !s.system)
    let tab = 'address'
    const d = dialog(`<h5>${tt('连接空间', 'Connect Space')}</h5>
        <div class="sp-dlg-tabs" role="tablist">
            <button type="button" role="tab" aria-selected="true" class="on" data-sp-tab="address">${tt('地址 (ws://)', 'Address (ws://)')}</button>
            ${avail.length ? `<button type="button" role="tab" aria-selected="false" data-sp-tab="package">${tt('扩展包空间', 'Package Space')}</button>` : ''}
        </div>
        <div data-sp-pane="address">
            <label><span>${tt('地址', 'Address')} *</span><input class="field" data-f="address" placeholder="ws://127.0.0.1:7777" spellcheck="false"></label>
            <label><span>${tt('名称', 'Title')}</span><input class="field" data-f="title" placeholder="${tt('可选', 'Optional')}"></label>
            <label><span>${tt('Token', 'Token')}</span><input class="field" data-f="token" type="password" autocomplete="off" placeholder="${tt('可选', 'Optional')}"></label>
            <label><span>${tt('角色', 'Role')}</span><input class="field" data-f="role" placeholder="${tt('可选，例如 member', 'Optional, e.g. member')}"></label>
        </div>
        ${avail.length ? `<div data-sp-pane="package" hidden>
            <label><span>${tt('空间包', 'Space package')}</span><select class="field" data-f="serve">${avail.map((s) => `<option value="${esc(s.name)}">${esc(s.name)} — ${esc(s.line || s.package)}</option>`).join('')}</select></label>
            <label><span>${tt('名称', 'Title')}</span><input class="field" data-f="pkg_title" placeholder="${tt('可选', 'Optional')}"></label>
        </div>` : ''}
        <div class="row"><span class="res" role="status"></span><button type="button" class="btn quiet" data-no>${tt('取消', 'Cancel')}</button><button type="button" class="btn" data-default>${tt('连接', 'Connect')}</button></div>`)

    d.querySelectorAll('[data-sp-tab]').forEach((btn) => {
        btn.onclick = () => {
            tab = btn.dataset.spTab
            d.querySelectorAll('[data-sp-tab]').forEach((b) => {
                const on = b.dataset.spTab === tab
                b.classList.toggle('on', on)
                b.setAttribute('aria-selected', on ? 'true' : 'false')
            })
            d.querySelectorAll('[data-sp-pane]').forEach((p) => { p.hidden = p.dataset.spPane !== tab })
        }
    })
    d.querySelector('[data-no]').onclick = closeDialog
    press(d.querySelector('[data-default]'), async () => {
        const resEl = d.querySelector('.res')
        const body = { action: 'connect', kind: 'space' }
        if (tab === 'package') {
            const name = d.querySelector('[data-f="serve"]').value
            const title = (d.querySelector('[data-f="pkg_title"]').value || '').trim()
            body.serve = [name]
            if (title) body.title = title
        } else {
            const addr = (d.querySelector('[data-f="address"]').value || '').trim()
            if (!addr) {
                resEl.innerHTML = `<span class="c-failed">✕ ${tt('请输入地址', 'Address is required')}</span>`
                return
            }
            body.address = addr
            const title = (d.querySelector('[data-f="title"]').value || '').trim()
            const tok = (d.querySelector('[data-f="token"]').value || '').trim()
            const role = (d.querySelector('[data-f="role"]').value || '').trim()
            if (title) body.title = title
            if (tok) body.token = tok
            if (role) body.role = role
        }
        const r = await agent.places(app.identity.id, body)
        if (!r.ok) {
            resEl.innerHTML = `<span class="c-failed">✕ ${esc(r.error || tt('连接失败', 'Connection failed'))}</span>`
            return
        }
        closeDialog()
        toast(tt('已连接空间', 'Space connected'))
        await app.refreshList()
        const pid = r.data && r.data.place
        if (then && pid) await then(pid)
    })
}
