// Ghost Bot Settings › Optimize modal: deterministic, evidence-backed option recommendations
// with minimalist icon-first Accept / Dismiss / Undo actions and cross-open persistence.
import { esc, tt, language } from './i18n.js'
import { $, $$, ic, dialog, closeDialog, said, lock, refocus } from './ui.js'
import { icon } from './icons.js'
import { renderAvatarHtml } from './avatars.js'
import * as models from './models.js'
import { perIdentity } from './prefs.js'
import {
    isIdentityOptimizable,
    buildOptimizeRecommendations,
    mergeOptimizeModalItems,
    reconcileOptimizeSessionItems,
} from './settings_logic.js'

const PLACE_KINDS = new Set(['folder', 'browser', 'desktop'])
const OPT_KEYS = [
    'agent.model',
    'agent.proactive',
    'agent.daily_budget',
    'agent.reserve',
    'agent.stale_hours',
    'learning.mode',
    'learning.review_model',
    'learning.admission',
]

const dismissedStore = perIdentity('optimize.dismissed')
const appliedStore = perIdentity('optimize.applied')

let syncEpoch = 0

function identityRow(ctx) {
    const list = (ctx && ctx.app && ctx.app.identities) || []
    return list.find((i) => i.id === ctx.id) || { id: ctx.id, name: ctx.name }
}

function readMap(store, id) {
    const raw = store.get(id, null)
    return raw && typeof raw === 'object' ? { ...raw } : {}
}

function writeMap(store, id, map) {
    const entries = map && typeof map === 'object' ? Object.keys(map) : []
    store.set(id, entries.length ? map : null)
}

function sameJson(a, b) {
    return JSON.stringify(a || {}) === JSON.stringify(b || {})
}

export async function evaluateOptimize(ctx) {
    const who = identityRow(ctx)
    if (ctx.app && ctx.app.onboarded === undefined && who.id === 'default') {
        const found = await ctx.get('/api/app/found')
        if (found && typeof found.needed === 'boolean') {
            ctx.app.onboarded = !found.needed
        }
    }
    const onboarded = ctx.app ? ctx.app.onboarded !== false : true
    if (!isIdentityOptimizable(who, { onboarded })) {
        return { eligible: false, who, items: [], pendingCount: 0, dismissedCount: 0 }
    }

    const [appStatus, gotModels, placesRes, channelsRes, learnedRes, lifeRes] = await Promise.all([
        ctx.get('/api/app'),
        ctx.get('/api/app/models'),
        ctx.get('/api/agent/places', { identity: ctx.id }),
        ctx.get('/api/agent/channels', { identity: ctx.id }),
        ctx.get('/api/agent/learned', { identity: ctx.id }),
        ctx.get('/api/agent/life', { identity: ctx.id }),
    ])

    const values = {}
    const schema = {}
    for (const key of OPT_KEYS) {
        values[key] = ctx.value(key)
        schema[key] = ctx.spec(key)
    }

    const rawPlaces = (placesRes && Array.isArray(placesRes.places)) ? placesRes.places : []
    const workspaces = rawPlaces.filter((p) => p && PLACE_KINDS.has(p.kind))
    const placesCount = placesRes ? workspaces.length : (Number(who.places_count) || 0)
    const hasDesktopPlace = workspaces.some((p) => p.kind === 'desktop')
    const channelsCount = (channelsRes && Array.isArray(channelsRes.channels)) ? channelsRes.channels.length : 0
    const waitingSkillsCount = (learnedRes && Array.isArray(learnedRes.skills))
        ? learnedRes.skills.filter((s) => s && s.waiting).length
        : 0
    const budgetAvailable = lifeRes && typeof lifeRes.budget_available === 'boolean'
        ? lifeRes.budget_available
        : who.budget_available !== false

    const lang = language()
    const recommendations = buildOptimizeRecommendations({
        values,
        schema,
        modelsList: (gotModels && gotModels.models) || [],
        globalLlm: (appStatus && appStatus.llm) || {},
        budgetAvailable,
        placesCount,
        channelsCount,
        waitingSkillsCount,
        hasDesktopPlace,
        lang,
        formatModelLabel: (m) => models.modelLabel(m),
    })

    const dismissed = readMap(dismissedStore, ctx.id)
    const applied = readMap(appliedStore, ctx.id)
    const merged = mergeOptimizeModalItems({ recommendations, dismissed, applied, values, schema, lang })
    if (!sameJson(applied, merged.cleanedApplied)) {
        writeMap(appliedStore, ctx.id, merged.cleanedApplied)
    }

    return {
        eligible: true,
        who,
        items: merged.items,
        pendingCount: merged.pendingCount,
        dismissedCount: merged.dismissedCount,
    }
}

export function renderOptimizeTriggerHtml({ pendingCount = 0 } = {}) {
    const label = tt('智能优化', 'Optimize')
    const tip = pendingCount > 0 ? `${label} · ${pendingCount}` : label
    return `<button type="button" class="opt-trig${pendingCount > 0 ? ' has-cnt' : ''}" data-act="settings-optimize" aria-label="${esc(tip)}" data-tip="${esc(tip)}">`
        + `${icon('model', 13)}<span class="opt-trig-lbl">${esc(label)}</span>`
        + (pendingCount > 0 ? `<span class="opt-cnt">${pendingCount}</span>` : '')
        + `</button>`
}

export async function syncOptimizeSlot(ctx) {
    if (!ctx || !ctx.pane) return
    const epoch = ++syncEpoch
    const targetId = ctx.id
    const targetSection = ctx.section
    const snap = await evaluateOptimize(ctx)
    if (epoch !== syncEpoch) return
    const slot = $('.pg-settings .pane [data-opt-slot]')
    if (!slot || ctx.app.section !== targetSection || ctx.id !== targetId) return
    slot.innerHTML = snap.eligible ? renderOptimizeTriggerHtml({ pendingCount: snap.pendingCount }) : ''
}

function renderRowHtml(item) {
    const accepted = item.state === 'accepted'
    const appliedLabel = tt('已应用', 'Applied')
    const actionsHtml = accepted
        ? `<span class="opt-applied" role="img" aria-label="${esc(appliedLabel)}" data-tip="${esc(appliedLabel)}">${icon('check', 13)}</span>`
            + ic('rewind', tt('撤销', 'Undo'), { cls: 'opt-undo', attrs: `data-opt-undo="${esc(item.key)}"` })
        : ic('close', tt('拒绝', 'Dismiss'), { cls: 'opt-no', attrs: `data-opt-dismiss="${esc(item.key)}"` })
            + ic('check', tt('接受', 'Accept'), { cls: 'opt-yes', attrs: `data-opt-accept="${esc(item.key)}"` })

    return `<div class="opt-row${accepted ? ' is-applied' : ''}" data-opt-key="${esc(item.key)}">`
        + `<span class="opt-glyph" aria-hidden="true">${icon(item.icon || 'sliders', 14)}</span>`
        + `<div class="opt-main">`
        + `<b>${esc(item.title)}</b>`
        + `<div class="opt-diff">`
        + `<span class="opt-from">${esc(item.fromLabel)}</span>`
        + `<span class="opt-arrow" aria-hidden="true">${icon('arrowRight', 12)}</span>`
        + `<span class="opt-to">${esc(item.toLabel)}</span>`
        + `</div>`
        + `</div>`
        + `<div class="opt-acts">${actionsHtml}</div>`
        + `</div>`
}

export async function openOptimizeModal(ctx) {
    if (!ctx) return
    const snap = await evaluateOptimize(ctx)
    if (!snap.eligible) return

    let sessionItems = snap.items.map((item) => ({ ...item }))
    let dismissedCount = snap.dismissedCount
    const who = snap.who

    const d = dialog('', {
        label: tt('智能优化', 'Optimize'),
        onClose: () => { syncOptimizeSlot(ctx) },
    })
    d.classList.add('opt-dlg')

    const updateHeaderCount = () => {
        const pending = sessionItems.filter((it) => it.state === 'pending').length
        const slot = $('.pg-settings .pane [data-opt-slot]')
        if (slot) slot.innerHTML = renderOptimizeTriggerHtml({ pendingCount: pending })
    }

    const renderModal = (focusSelector = null) => {
        const bodyHtml = sessionItems.length
            ? `<div class="opt-list">${sessionItems.map(renderRowHtml).join('')}</div>`
            : `<div class="opt-empty">${icon('check', 15)}<span>${esc(tt('暂无优化建议', 'No recommendations'))}</span></div>`

        const restoreTip = tt(`恢复已忽略 (${dismissedCount})`, `Restore dismissed (${dismissedCount})`)
        const restoreHtml = dismissedCount > 0
            ? `<button type="button" class="pg-ic opt-restore" data-opt-restore aria-label="${esc(restoreTip)}" data-tip="${esc(restoreTip)}">${icon('retry', 14)}<span class="opt-mini-cnt">${dismissedCount}</span></button>`
            : ''

        d.innerHTML = `<div class="opt-head">`
            + `<span class="opt-head-ic" aria-hidden="true">${icon('model', 15)}</span>`
            + `<h5 id="dlg-title">${esc(tt('智能优化', 'Optimize'))}</h5>`
            + `<span class="opt-who"><span class="id-av">${renderAvatarHtml(who, { size: 16 })}</span><span>${esc(who.name || who.id)}</span></span>`
            + `<div class="opt-head-acts">`
            + restoreHtml
            + ic('close', tt('关闭', 'Close'), { cls: 'opt-close', attrs: 'data-opt-close' })
            + `</div>`
            + `</div>`
            + bodyHtml

        wireModal()
        updateHeaderCount()
        if (focusSelector) {
            const next = d.querySelector(focusSelector)
            if (next) next.focus()
            else refocus(d)
        } else {
            const firstAction = d.querySelector('[data-opt-accept], [data-opt-undo], [data-opt-restore], [data-opt-close]')
            if (firstAction) firstAction.focus()
            else refocus(d)
        }
    }

    const wireModal = () => {
        const closeBtn = d.querySelector('[data-opt-close]')
        if (closeBtn) closeBtn.onclick = closeDialog

        const restoreBtn = d.querySelector('[data-opt-restore]')
        if (restoreBtn) {
            restoreBtn.onclick = () => lock(restoreBtn, (async () => {
                writeMap(dismissedStore, ctx.id, {})
                const nextSnap = await evaluateOptimize(ctx)
                sessionItems = nextSnap.items.map((item) => ({ ...item }))
                dismissedCount = nextSnap.dismissedCount
                renderModal()
            })())
        }

        $$('[data-opt-accept]', d).forEach((btn) => {
            btn.onclick = () => {
                const key = btn.dataset.optAccept
                const item = sessionItems.find((it) => it.key === key)
                if (!item || item.state === 'accepted') return
                const ownMap = (ctx.own() && ctx.own().own) || {}
                const hadOwn = Object.prototype.hasOwnProperty.call(ownMap, key)
                const prevOwn = hadOwn ? ownMap[key] : null
                return lock(btn, ctx.save(key, item.recommendedValue).then(async (r) => {
                    if (!r.ok) return said(r, tt('应用失败', 'Failed to apply'))
                    const applied = readMap(appliedStore, ctx.id)
                    applied[key] = {
                        hadOwn,
                        prevOwn,
                        appliedValue: item.recommendedValue,
                        fromLabel: item.fromLabel,
                        toLabel: item.toLabel,
                        title: item.title,
                        icon: item.icon,
                        at: Date.now(),
                    }
                    writeMap(appliedStore, ctx.id, applied)
                    item.state = 'accepted'
                    item.hadOwn = hadOwn
                    item.prevOwn = prevOwn
                    const nextSnap = await evaluateOptimize(ctx)
                    sessionItems = reconcileOptimizeSessionItems(sessionItems, nextSnap.items)
                    dismissedCount = nextSnap.dismissedCount
                    renderModal(`[data-opt-undo="${key}"]`)
                    if (ctx.refreshBackgroundPane) await ctx.refreshBackgroundPane()
                }))
            }
        })

        $$('[data-opt-undo]', d).forEach((btn) => {
            btn.onclick = () => {
                const key = btn.dataset.optUndo
                const item = sessionItems.find((it) => it.key === key)
                if (!item || item.state !== 'accepted') return
                const restoreVal = item.hadOwn ? item.prevOwn : null
                return lock(btn, ctx.save(key, restoreVal).then(async (r) => {
                    if (!r.ok) return said(r, tt('撤销失败', 'Failed to undo'))
                    const applied = readMap(appliedStore, ctx.id)
                    delete applied[key]
                    writeMap(appliedStore, ctx.id, applied)
                    item.state = 'pending'
                    const nextSnap = await evaluateOptimize(ctx)
                    sessionItems = reconcileOptimizeSessionItems(sessionItems, nextSnap.items)
                    dismissedCount = nextSnap.dismissedCount
                    renderModal(`[data-opt-accept="${key}"]`)
                    if (ctx.refreshBackgroundPane) await ctx.refreshBackgroundPane()
                }))
            }
        })

        $$('[data-opt-dismiss]', d).forEach((btn) => {
            btn.onclick = () => {
                const key = btn.dataset.optDismiss
                const idx = sessionItems.findIndex((it) => it.key === key)
                if (idx < 0) return
                const item = sessionItems[idx]
                const dismissed = readMap(dismissedStore, ctx.id)
                dismissed[key] = item.recommendedValue
                writeMap(dismissedStore, ctx.id, dismissed)
                sessionItems.splice(idx, 1)
                dismissedCount += 1
                const nextKey = sessionItems[idx] ? sessionItems[idx].key : (sessionItems[idx - 1] ? sessionItems[idx - 1].key : '')
                renderModal(nextKey ? `[data-opt-accept="${nextKey}"], [data-opt-undo="${nextKey}"]` : '[data-opt-restore], [data-opt-close]')
            }
        })
    }

    renderModal()
    return d
}
