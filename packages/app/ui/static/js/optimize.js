// Ghost Bot Settings › Optimize modal: deterministic, evidence-backed 0-token recommendations
// with minimalist icon-first Accept / Move / Connect / Dismiss / Undo actions and cross-open persistence.
import { esc, tt, language } from './i18n.js'
import { get, post, failed } from './api.js'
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
    shortenHomePath,
} from './settings_logic.js'

const PLACE_KINDS = new Set(['folder', 'browser', 'desktop'])
const OPT_KEYS = [
    'agent.model',
    'agent.workspace_path',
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
        return { eligible: false, who, homeDir: '', items: [], pendingCount: 0, dismissedCount: 0 }
    }

    const [appStatus, gotModels, placesRes, channelsRes, learnedRes, lifeRes, aboutRes, personaRes] = await Promise.all([
        ctx.get('/api/app'),
        ctx.get('/api/app/models'),
        ctx.get('/api/agent/places', { identity: ctx.id }),
        ctx.get('/api/agent/channels', { identity: ctx.id }),
        ctx.get('/api/agent/learned', { identity: ctx.id }),
        ctx.get('/api/agent/life', { identity: ctx.id }),
        ctx.get('/api/app/about', { identity: ctx.id }),
        ctx.get('/api/app/persona', { identity: ctx.id }),
    ])

    const values = {}
    const schema = {}
    for (const key of OPT_KEYS) {
        values[key] = ctx.value(key)
        schema[key] = ctx.spec(key)
    }

    const rawPlaces = (placesRes && Array.isArray(placesRes.places)) ? placesRes.places : []
    const workspaces = rawPlaces.filter((p) => p && PLACE_KINDS.has(p.kind))
    const folderPlaces = workspaces.filter((p) => p.kind === 'folder')
    const placesCount = placesRes ? workspaces.length : (Number(who.places_count) || 0)
    const folderPlacesCount = placesRes ? folderPlaces.length : null
    const hasDesktopPlace = workspaces.some((p) => p.kind === 'desktop')
    const channelsCount = (channelsRes && Array.isArray(channelsRes.channels)) ? channelsRes.channels.length : 0
    const waitingSkillsCount = (learnedRes && Array.isArray(learnedRes.skills))
        ? learnedRes.skills.filter((s) => s && s.waiting).length
        : 0
    const budgetAvailable = lifeRes && typeof lifeRes.budget_available === 'boolean'
        ? lifeRes.budget_available
        : who.budget_available !== false

    const soulFile = ((personaRes && Array.isArray(personaRes.files)) ? personaRes.files : []).find((f) => f && f.name === 'SOUL.md')
    const soulText = (soulFile && soulFile.text) || ''
    const avatarPreset = who.avatar_preset || (personaRes && personaRes.avatar_preset) || ''
    const currentName = String((aboutRes && aboutRes.name) || who.name || who.id || '').trim()
    const workspacesRoot = (aboutRes && aboutRes.workspaces_root) || ''
    const homeDir = (aboutRes && aboutRes.home_dir) || ''
    const currentWorkspacePath = (aboutRes && aboutRes.workspace && aboutRes.workspace.path)
        || String(values['agent.workspace_path'] || '')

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
        identityId: ctx.id,
        identityName: currentName,
        soulText,
        avatarPreset,
        workspacesRoot,
        currentWorkspacePath,
        homeDir,
        folderPlacesCount,
        lang,
        formatModelLabel: (m) => models.modelLabel(m),
    })

    const dismissed = readMap(dismissedStore, ctx.id)
    const applied = readMap(appliedStore, ctx.id)
    const mergeValues = {
        ...values,
        'identity.name': currentName,
        'agent.workspace_path': currentWorkspacePath,
        'places.folder': (applied['places.folder'] && folderPlaces.some((p) => p.id === applied['places.folder'].appliedValue))
            ? applied['places.folder'].appliedValue
            : '',
    }

    const merged = mergeOptimizeModalItems({ recommendations, dismissed, applied, values: mergeValues, schema, lang })
    if (!sameJson(applied, merged.cleanedApplied)) {
        writeMap(appliedStore, ctx.id, merged.cleanedApplied)
    }

    return {
        eligible: true,
        who: { ...who, name: currentName || who.name },
        homeDir,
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

function renderPickerHtml(picker) {
    if (!picker || !picker.open) return ''
    const rows = Array.isArray(picker.folders) ? picker.folders : []
    const chipsHtml = rows.length
        ? `<div class="opt-picker-list">${rows.slice(0, 12).map((f) => `<button type="button" class="opt-dir-chip" data-opt-go="${esc(f.path)}">${icon(f.up ? 'up' : 'folder', 12)}<span>${esc(f.up && f.name === '..' ? '..' : f.name)}</span>${f.git ? `<em>git</em>` : ''}</button>`).join('')}</div>`
        : ''
    const errHtml = picker.error ? `<div class="opt-picker-err">${esc(picker.error)}</div>` : ''
    return `<div class="opt-picker">`
        + `<div class="opt-picker-bar">`
        + `<input type="text" class="field" data-opt-folder-in value="${esc(picker.path || '')}" placeholder="${esc(tt('输入文件夹路径…', 'Folder path…'))}" aria-label="${esc(tt('项目文件夹路径', 'Project folder path'))}" spellcheck="false" autocomplete="off">`
        + ic('close', tt('取消', 'Cancel'), { cls: 'opt-no', attrs: 'data-opt-pick-cancel' })
        + ic('check', tt('连接', 'Connect'), { cls: 'opt-yes', attrs: 'data-opt-pick-confirm' })
        + `</div>`
        + errHtml
        + chipsHtml
        + `</div>`
}

function renderRowHtml(item, picker) {
    const accepted = item.state === 'accepted'
    const kind = item.actionKind || 'accept'
    const appliedLabel = tt('已应用', 'Applied')
    const undoTip = kind === 'move' ? tt('撤销移动', 'Undo move') : tt('撤销', 'Undo')
    let actionsHtml
    if (accepted) {
        actionsHtml = `<span class="opt-applied" role="img" aria-label="${esc(appliedLabel)}" data-tip="${esc(appliedLabel)}">${icon('check', 13)}</span>`
            + ic('rewind', undoTip, { cls: 'opt-undo', attrs: `data-opt-undo="${esc(item.key)}"` })
    } else if (kind === 'move') {
        const moveTip = tt('移动文件夹', 'Move folder')
        actionsHtml = ic('close', tt('拒绝', 'Dismiss'), { cls: 'opt-no', attrs: `data-opt-dismiss="${esc(item.key)}"` })
            + `<button type="button" class="opt-move" data-opt-accept="${esc(item.key)}" aria-label="${esc(moveTip)}" data-tip="${esc(moveTip)}">${icon('arrowRight', 12)}<span>${esc(tt('移动', 'Move'))}</span></button>`
    } else if (kind === 'pick_project') {
        actionsHtml = ic('close', tt('拒绝', 'Dismiss'), { cls: 'opt-no', attrs: `data-opt-dismiss="${esc(item.key)}"` })
            + ic('folderPlus', tt('连接项目文件夹', 'Connect project folder'), { cls: 'opt-yes', attrs: `data-opt-pick="${esc(item.key)}"` })
    } else {
        actionsHtml = ic('close', tt('拒绝', 'Dismiss'), { cls: 'opt-no', attrs: `data-opt-dismiss="${esc(item.key)}"` })
            + ic('check', tt('接受', 'Accept'), { cls: 'opt-yes', attrs: `data-opt-accept="${esc(item.key)}"` })
    }

    const diffHtml = item.toLabel
        ? `<span class="opt-from">${esc(item.fromLabel)}</span>`
            + `<span class="opt-arrow" aria-hidden="true">${icon('arrowRight', 12)}</span>`
            + `<span class="opt-to">${esc(item.toLabel)}</span>`
        : `<span class="opt-status">${esc(item.fromLabel)}</span>`

    const pickerHtml = (!accepted && kind === 'pick_project' && picker && picker.open && picker.key === item.key)
        ? renderPickerHtml(picker)
        : ''

    return `<div class="opt-row${accepted ? ' is-applied' : ''}${pickerHtml ? ' has-picker' : ''}" data-opt-key="${esc(item.key)}">`
        + `<div class="opt-row-top">`
        + `<span class="opt-glyph" aria-hidden="true">${icon(item.icon || 'sliders', 14)}</span>`
        + `<div class="opt-main">`
        + `<b>${esc(item.title)}</b>`
        + `<div class="opt-diff">${diffHtml}</div>`
        + `</div>`
        + `<div class="opt-acts">${actionsHtml}</div>`
        + `</div>`
        + pickerHtml
        + `</div>`
}

export async function openOptimizeModal(ctx) {
    if (!ctx) return
    const snap = await evaluateOptimize(ctx)
    if (!snap.eligible) return

    let sessionItems = snap.items.map((item) => ({ ...item }))
    let dismissedCount = snap.dismissedCount
    let who = snap.who
    let homeDir = snap.homeDir || ''
    const picker = { open: false, key: '', path: '', folders: [], error: '' }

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
            ? `<div class="opt-list">${sessionItems.map((it) => renderRowHtml(it, picker)).join('')}</div>`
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
            const firstAction = d.querySelector('[data-opt-accept], [data-opt-pick], [data-opt-undo], [data-opt-restore], [data-opt-close]')
            if (firstAction) firstAction.focus()
            else refocus(d)
        }
    }

    const connectProjectFolder = async (item, folderPath) => {
        const cleanPath = String(folderPath || '').trim()
        if (!cleanPath) {
            picker.error = tt('请输入文件夹路径', 'Enter a folder path')
            renderModal('[data-opt-folder-in]')
            return
        }
        const r = await post('/api/agent/places', { identity: ctx.id, action: 'project', folder: cleanPath })
        if (!r.ok) {
            if (picker.open) {
                picker.error = r.error || tt('连接失败', 'Failed to connect')
                renderModal('[data-opt-folder-in]')
            } else {
                said(r, tt('连接失败', 'Failed to connect'))
            }
            return
        }
        picker.open = false
        picker.error = ''
        const placeId = (r.data && r.data.place) || ''
        const displayTarget = shortenHomePath(cleanPath, homeDir)
        const applied = readMap(appliedStore, ctx.id)
        applied[item.key] = {
            hadOwn: true,
            prevOwn: null,
            appliedValue: placeId,
            actionKind: 'pick_project',
            fromLabel: item.fromLabel,
            toLabel: displayTarget,
            title: item.title,
            icon: item.icon,
            at: Date.now(),
        }
        writeMap(appliedStore, ctx.id, applied)
        item.state = 'accepted'
        item.recommendedValue = placeId
        item.toLabel = displayTarget
        item.hadOwn = true
        item.prevOwn = null
        if (ctx.invalidateCache) ctx.invalidateCache('/api/agent/places')
        if (ctx.app && ctx.app.refreshList) await ctx.app.refreshList()
        if (ctx.app && ctx.app.refresh) await ctx.app.refresh()
        const nextSnap = await evaluateOptimize(ctx)
        who = nextSnap.who || who
        homeDir = nextSnap.homeDir || homeDir
        sessionItems = reconcileOptimizeSessionItems(sessionItems, nextSnap.items)
        dismissedCount = nextSnap.dismissedCount
        renderModal(`[data-opt-undo="${item.key}"]`)
        if (ctx.refreshBackgroundPane) await ctx.refreshBackgroundPane()
    }

    const browseInlineFolder = async (where = '') => {
        const got = await get('/api/app/folders', where ? { path: where } : {})
        if (!got) {
            const why = failed.get('/api/app/folders') || {}
            picker.error = why.error || tt('无法读取文件夹', 'Could not read folder')
            renderModal('[data-opt-folder-in]')
            return
        }
        picker.error = ''
        picker.path = got.path || where
        picker.folders = [
            ...(got.parent ? [{ name: '..', path: got.parent, up: true }] : []),
            ...((got.folders || []).slice(0, 11)),
        ]
        renderModal('[data-opt-folder-in]')
    }

    const wireModal = () => {
        const closeBtn = d.querySelector('[data-opt-close]')
        if (closeBtn) closeBtn.onclick = closeDialog

        const restoreBtn = d.querySelector('[data-opt-restore]')
        if (restoreBtn) {
            restoreBtn.onclick = () => lock(restoreBtn, (async () => {
                picker.open = false
                writeMap(dismissedStore, ctx.id, {})
                const nextSnap = await evaluateOptimize(ctx)
                who = nextSnap.who || who
                homeDir = nextSnap.homeDir || homeDir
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
                const kind = item.actionKind || 'accept'

                if (kind === 'rename') {
                    const prevName = String(who.name || who.id || '').trim()
                    return lock(btn, post('/api/agent/identity', { action: 'rename', id: ctx.id, name: item.recommendedValue }).then(async (r) => {
                        if (!r.ok) return said(r, tt('重命名失败', 'Failed to rename'))
                        const applied = readMap(appliedStore, ctx.id)
                        applied[key] = {
                            hadOwn: true,
                            prevOwn: prevName,
                            appliedValue: item.recommendedValue,
                            actionKind: 'rename',
                            fromLabel: item.fromLabel,
                            toLabel: item.toLabel,
                            title: item.title,
                            icon: item.icon,
                            at: Date.now(),
                        }
                        writeMap(appliedStore, ctx.id, applied)
                        item.state = 'accepted'
                        item.hadOwn = true
                        item.prevOwn = prevName
                        if (ctx.invalidateCache) {
                            ctx.invalidateCache('/api/app/about')
                            ctx.invalidateCache('/api/app/persona')
                        }
                        if (ctx.app && ctx.app.reloadIdentities) await ctx.app.reloadIdentities()
                        const nextSnap = await evaluateOptimize(ctx)
                        who = nextSnap.who || { ...who, name: item.recommendedValue }
                        homeDir = nextSnap.homeDir || homeDir
                        sessionItems = reconcileOptimizeSessionItems(sessionItems, nextSnap.items)
                        dismissedCount = nextSnap.dismissedCount
                        renderModal(`[data-opt-undo="${key}"]`)
                        if (ctx.refreshBackgroundPane) await ctx.refreshBackgroundPane()
                    }))
                }

                const ownMap = (ctx.own() && ctx.own().own) || {}
                const hadOwn = Object.prototype.hasOwnProperty.call(ownMap, key)
                const prevOwn = hadOwn ? ownMap[key] : null
                const saveExtra = kind === 'move' ? { move: true } : null
                return lock(btn, ctx.save(key, item.recommendedValue, saveExtra).then(async (r) => {
                    if (!r.ok) return said(r, kind === 'move' ? tt('移动失败', 'Failed to move folder') : tt('应用失败', 'Failed to apply'))
                    const savedVal = (r.data && r.data.values && r.data.values[key] !== undefined && r.data.values[key] !== '')
                        ? r.data.values[key]
                        : item.recommendedValue
                    const applied = readMap(appliedStore, ctx.id)
                    applied[key] = {
                        hadOwn,
                        prevOwn,
                        appliedValue: savedVal,
                        actionKind: kind,
                        fromLabel: item.fromLabel,
                        toLabel: item.toLabel,
                        title: item.title,
                        icon: item.icon,
                        at: Date.now(),
                    }
                    writeMap(appliedStore, ctx.id, applied)
                    item.state = 'accepted'
                    item.recommendedValue = savedVal
                    item.hadOwn = hadOwn
                    item.prevOwn = prevOwn
                    const nextSnap = await evaluateOptimize(ctx)
                    who = nextSnap.who || who
                    homeDir = nextSnap.homeDir || homeDir
                    sessionItems = reconcileOptimizeSessionItems(sessionItems, nextSnap.items)
                    dismissedCount = nextSnap.dismissedCount
                    renderModal(`[data-opt-undo="${key}"]`)
                    if (ctx.refreshBackgroundPane) await ctx.refreshBackgroundPane()
                }))
            }
        })

        $$('[data-opt-pick]', d).forEach((btn) => {
            btn.onclick = () => {
                const key = btn.dataset.optPick
                const item = sessionItems.find((it) => it.key === key)
                if (!item || item.state === 'accepted') return
                return lock(btn, (async () => {
                    if (!window.__HARNESS_NO_NATIVE_DIALOG && !navigator.webdriver) {
                        const picked = await post('/api/app/pick_folder', {})
                        if (picked.ok && picked.data && picked.data.supported) {
                            if (picked.data.cancelled || !picked.data.path) return
                            await connectProjectFolder(item, picked.data.path)
                            return
                        }
                    }
                    picker.open = !(picker.open && picker.key === key)
                    picker.key = key
                    picker.error = ''
                    if (picker.open) {
                        await browseInlineFolder(picker.path || '')
                    } else {
                        renderModal(`[data-opt-pick="${key}"]`)
                    }
                })())
            }
        })

        const folderIn = d.querySelector('[data-opt-folder-in]')
        if (folderIn) {
            folderIn.oninput = () => { picker.path = folderIn.value }
            folderIn.onkeydown = (e) => {
                if (e.key === 'Enter') {
                    e.preventDefault()
                    e.stopPropagation()
                    const confirmBtn = d.querySelector('[data-opt-pick-confirm]')
                    if (confirmBtn) confirmBtn.click()
                }
            }
        }
        const pickCancel = d.querySelector('[data-opt-pick-cancel]')
        if (pickCancel) {
            pickCancel.onclick = () => {
                const key = picker.key
                picker.open = false
                picker.error = ''
                renderModal(key ? `[data-opt-pick="${key}"]` : null)
            }
        }
        const pickConfirm = d.querySelector('[data-opt-pick-confirm]')
        if (pickConfirm) {
            pickConfirm.onclick = () => {
                const item = sessionItems.find((it) => it.key === picker.key)
                if (!item) return
                const val = (folderIn ? folderIn.value : picker.path).trim()
                return lock(pickConfirm, connectProjectFolder(item, val))
            }
        }
        $$('[data-opt-go]', d).forEach((chip) => {
            chip.onclick = () => lock(chip, browseInlineFolder(chip.dataset.optGo))
        })

        $$('[data-opt-undo]', d).forEach((btn) => {
            btn.onclick = () => {
                const key = btn.dataset.optUndo
                const item = sessionItems.find((it) => it.key === key)
                if (!item || item.state !== 'accepted') return
                const kind = item.actionKind || 'accept'

                if (kind === 'rename') {
                    const prevName = String(item.prevOwn || ctx.id || '').trim()
                    return lock(btn, post('/api/agent/identity', { action: 'rename', id: ctx.id, name: prevName }).then(async (r) => {
                        if (!r.ok) return said(r, tt('撤销失败', 'Failed to undo'))
                        const applied = readMap(appliedStore, ctx.id)
                        delete applied[key]
                        writeMap(appliedStore, ctx.id, applied)
                        item.state = 'pending'
                        if (ctx.invalidateCache) {
                            ctx.invalidateCache('/api/app/about')
                            ctx.invalidateCache('/api/app/persona')
                        }
                        if (ctx.app && ctx.app.reloadIdentities) await ctx.app.reloadIdentities()
                        const nextSnap = await evaluateOptimize(ctx)
                        who = nextSnap.who || { ...who, name: prevName }
                        homeDir = nextSnap.homeDir || homeDir
                        sessionItems = reconcileOptimizeSessionItems(sessionItems, nextSnap.items)
                        dismissedCount = nextSnap.dismissedCount
                        renderModal(`[data-opt-accept="${key}"]`)
                        if (ctx.refreshBackgroundPane) await ctx.refreshBackgroundPane()
                    }))
                }

                if (kind === 'pick_project') {
                    return lock(btn, post('/api/agent/places', { identity: ctx.id, action: 'disconnect', place: item.recommendedValue }).then(async (r) => {
                        if (!r.ok) return said(r, tt('撤销失败', 'Failed to undo'))
                        const applied = readMap(appliedStore, ctx.id)
                        delete applied[key]
                        writeMap(appliedStore, ctx.id, applied)
                        item.state = 'pending'
                        item.recommendedValue = '__pick_folder__'
                        item.toLabel = ''
                        if (ctx.invalidateCache) ctx.invalidateCache('/api/agent/places')
                        if (ctx.app && ctx.app.refreshList) await ctx.app.refreshList()
                        if (ctx.app && ctx.app.refresh) await ctx.app.refresh()
                        const nextSnap = await evaluateOptimize(ctx)
                        who = nextSnap.who || who
                        homeDir = nextSnap.homeDir || homeDir
                        sessionItems = reconcileOptimizeSessionItems(sessionItems, nextSnap.items)
                        dismissedCount = nextSnap.dismissedCount
                        renderModal(`[data-opt-pick="${key}"]`)
                        if (ctx.refreshBackgroundPane) await ctx.refreshBackgroundPane()
                    }))
                }

                const restoreVal = item.hadOwn ? item.prevOwn : null
                const saveExtra = kind === 'move' ? { move: true } : null
                return lock(btn, ctx.save(key, restoreVal, saveExtra).then(async (r) => {
                    if (!r.ok) return said(r, kind === 'move' ? tt('撤销移动失败', 'Failed to undo move') : tt('撤销失败', 'Failed to undo'))
                    const applied = readMap(appliedStore, ctx.id)
                    delete applied[key]
                    writeMap(appliedStore, ctx.id, applied)
                    item.state = 'pending'
                    const nextSnap = await evaluateOptimize(ctx)
                    who = nextSnap.who || who
                    homeDir = nextSnap.homeDir || homeDir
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
                if (picker.open && picker.key === key) picker.open = false
                const dismissed = readMap(dismissedStore, ctx.id)
                dismissed[key] = item.recommendedValue
                writeMap(dismissedStore, ctx.id, dismissed)
                sessionItems.splice(idx, 1)
                dismissedCount += 1
                const nextKey = sessionItems[idx] ? sessionItems[idx].key : (sessionItems[idx - 1] ? sessionItems[idx - 1].key : '')
                renderModal(nextKey ? `[data-opt-accept="${nextKey}"], [data-opt-pick="${nextKey}"], [data-opt-undo="${nextKey}"]` : '[data-opt-restore], [data-opt-close]')
            }
        })
    }

    renderModal()
    return d
}
