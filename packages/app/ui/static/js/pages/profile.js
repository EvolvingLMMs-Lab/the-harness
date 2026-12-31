// Settings › Profile & Persona (Identity): display name, id, folder & key fingerprint,
// per-identity model override (instant save), persona Markdown files, and backup/share/delete.
import { esc, tt } from '../i18n.js'
import { post, partners } from '../api.js'
import { on, flash, lock, row, ic, mark, empty, dialog, closeDialog, press, toast } from '../ui.js'
import * as models from '../models.js'
import * as dataPage from './data.js'
import { renderAvatarHtml } from '../avatars.js'
import { fetchStarStatus } from '../star_prompt.js'
import { openPersonalityEditor } from '../bot_wizard.js'
import { createPartnerPageStore, isStalePartnerContext } from '../settings_logic.js'

export const identity = true
let activeCtx = null
let modelsList = []
let globalLlm = {}
const pageStore = createPartnerPageStore(() => ({
    persona: null,
    partnerRecord: null,
    personaSummaryDraft: null,
}))

function activePartnerIdOf(ctx) {
    return (activeCtx && activeCtx.id) || (ctx && ctx.app && ctx.app.identity && ctx.app.identity.id) || ''
}

function isStaleFor(ctx, partnerId) {
    if (ctx && typeof ctx.isStale === 'function') return ctx.isStale()
    return isStalePartnerContext(partnerId, activePartnerIdOf(ctx))
}

export async function draw(ctx) {
    activeCtx = ctx
    const partnerId = ctx.id
    const [p, about, gotModels, appStatus] = await Promise.all([
        ctx.get('/api/app/persona', { identity: partnerId }),
        ctx.get('/api/app/about', { identity: partnerId }),
        ctx.get('/api/app/models'),
        ctx.get('/api/app'),
    ])
    const identRow = ctx.app?.identities?.find((item) => item.id === partnerId) || null
    const fetchedPartner = (!p && partnerId ? await ctx.get(`/api/partners/${encodeURIComponent(partnerId)}`) : null)
    const partnerRecord = {
        ...(identRow && typeof identRow === 'object' ? identRow : {}),
        ...(fetchedPartner && typeof fetchedPartner === 'object' ? fetchedPartner : {}),
    }
    pageStore.set(partnerId, { persona: p || null, partnerRecord })
    const pState = pageStore.get(partnerId)
    const copy = (text) => (text ? ic('copy', tt('复制', 'Copy'), { act: 'copy-text', attrs: `data-arg="${esc(text)}"` }) : '')
    const fact = (label, value, more = '') => row({ title: esc(label), actions: `<span class="fv">${esc(value || '—')}</span>${more}` })

    modelsList = (gotModels && gotModels.models) || []
    globalLlm = (appStatus && appStatus.llm) || {}
    const mine = ctx.value('agent.model') || ''
    const chosen = modelsList.find((m) => m.id === mine)
    const globalEntry = models.resolveDefaultEntry(modelsList, { llm: globalLlm })
    const effectiveEntry = chosen || globalEntry
    const effEffort = models.resolveEffectiveEffort({
        modelEntry: effectiveEntry,
        identityEffort: ctx.value('agent.reasoning_effort') || '',
        globalEffort: ctx.value('model.reasoning_effort') || globalLlm.effort || '',
    })
    const effOpts = models.resolveEffectiveModelOptions({
        modelEntry: effectiveEntry,
        identityModel: mine,
        identityOptions: ctx.value('agent.model_options') || {},
        globalOptions: ctx.value('model.model_options') || globalLlm.model_options || {},
    })
    const triggerHtml = effectiveEntry
        ? models.modelSummaryHtml(effectiveEntry, {
            effort: effEffort,
            modelOptions: effOpts,
            followDefault: !mine,
        })
        : esc(mine || tt('跟随全局默认（未配置）', 'Follow global default (Not set)'))

    // Nothing is awaited after the portrait is drawn: it fills its place in the next frame.
    const dataActions = await dataPage.drawIdentityActions(ctx)
    const retired = dataPage.isIdentityRetired(ctx)
    const canWrite = ctx.canWriteIdentity !== false && !retired
    const roAttr = canWrite ? '' : ' disabled aria-disabled="true"'
    const roCls = canWrite ? '' : ' is-readonly'
    const face = identRow || { ...(p || {}), id: partnerId, name: ctx.name }
    const wsSnap = (about && about.workspace) || null
    const wsPathVal = ctx.value('agent.workspace_path') || ''
    const wsSub = wsSnap
        ? `${wsSnap.path} · ${wsSnap.used_mb} / ${wsSnap.quota_mb > 0 ? `${wsSnap.quota_mb} MB` : '∞'}`
        : ''
    const overview = `<div class="lg">${tt('身份信息', 'Identity')}</div>`
        + `<div class="sr${roCls}" data-avatar-row><div><b id="sr-avatar">${tt('形象', 'Appearance')}</b></div><div class="ctl"><button type="button" class="pf-face" data-face aria-label="${tt('形象装扮', 'Appearance')}"${roAttr}>${renderAvatarHtml(face, { size: 56 })}</button></div></div>`
        + `<div class="sr${roCls}" data-rename><div><b id="sr-rename">${tt('显示名', 'Display name')}</b><small${ctx.name === partnerId ? ' hidden' : ''}>${esc(partnerId)}</small></div><div class="ctl"><input type="text" aria-labelledby="sr-rename" value="${esc(ctx.name)}"${roAttr}></div></div>`
        + `<div class="sr${roCls}" data-own-model-row><div><b id="sr-own-model">${tt('默认模型', 'Default model')}</b></div><div class="ctl">${models.modelTriggerHtml({ html: triggerHtml, attrs: `aria-labelledby="sr-own-model" data-own-model data-value="${esc(mine)}"${roAttr}` })}</div></div>`
        + `<div class="sr${roCls}" data-ws-path-row><div><b id="sr-ws-path">${tt('个人空间目录', 'Personal space folder')}</b>${wsSub ? `<small data-ws-sub>${esc(wsSub)}</small>` : ''}</div><div class="ctl bw-path-row"><input type="text" aria-labelledby="sr-ws-path" data-ws-path value="${esc(wsPathVal)}" placeholder="${tt('默认', 'Default')}" spellcheck="false"${roAttr}><button type="button" class="btn quiet" data-ws-pick${roAttr}>${tt('浏览', 'Browse')}</button></div></div>`
        + ctx.setting('agent.workspace_quota_mb', { step: 128, resettable: true, disabled: !canWrite })
        + ctx.setting('agent.improvement_program', { disabled: !canWrite })
        + (about ? fact(tt('文件夹', 'Folder'), about.folder, copy(about.folder)) + fact(tt('密钥指纹', 'Key fingerprint'), about.fingerprint, copy(about.fingerprint)) : '')

    const personaFiles = ((p && p.files) || []).filter((f) => f.name !== 'MEMORY.md')
    const savedSummary = String(partnerRecord?.persona_summary || '')
    const summaryVal = pState.personaSummaryDraft !== null && pState.personaSummaryDraft !== undefined
        ? pState.personaSummaryDraft
        : savedSummary
    const filesHtml = !p
        ? `<div class="lg">${tt('人设摘要', 'Persona summary')}</div>`
            + `<div class="sr long${roCls}" data-persona-summary-row><div><b id="sr-persona-summary">${tt('人设说明', 'Persona')}</b><small>${tt('决定伙伴的语气、风格与职责。', 'Defines this partner’s tone, style, and role.')}</small></div>`
            + `<div class="ctl"><textarea rows="4" aria-labelledby="sr-persona-summary" data-persona-summary placeholder="${tt('输入伙伴人设摘要…', 'Describe this partner’s persona…')}"${roAttr}>${esc(summaryVal)}</textarea>`
            + (canWrite ? `<button type="button" class="b" data-persona-summary-save>${tt('保存', 'Save')}</button>` : '')
            + `</div></div>`
        : `<div class="lg">${tt('人设文件', 'Persona files')}</div>`
            + (personaFiles.length
                ? personaFiles.map((f) => {
                    const raw = (f.text || '').trim()
                    const lines = raw ? raw.split(/\r?\n/).length : 0
                    const editAction = !canWrite
                        ? ''
                        : `<button type="button" class="lb" data-act="persona-modal-edit" data-arg="${esc(f.name)}">${tt('编辑…', 'Edit…')}</button>`
                    const wizardAction = canWrite && f.name === 'SOUL.md'
                        ? `<button type="button" class="lb" data-act="persona-wizard">${tt('性格设置…', 'Personality…')}</button>`
                        : ''
                    return row({
                        title: esc(f.name),
                        marks: raw ? `<span class="fv">${tt(`${lines} 行`, `${lines} line${lines === 1 ? '' : 's'}`)}</span>` : mark(tt('空', 'empty'), 'off'),
                        actions: wizardAction + editAction,
                    })
                }).join('')
                : empty(tt('暂无人设文件', 'No persona files')))

    const retiredNotice = dataPage.drawRetiredNotice(ctx)
    return retiredNotice + overview + filesHtml + dataActions
}

export function wire(ctx, pane) {
    activeCtx = ctx
    const partnerId = ctx.id
    const canWrite = ctx.canWriteIdentity !== false && !dataPage.isIdentityRetired(ctx)
    const stale = () => isStaleFor(ctx, partnerId)
    const look = pane.querySelector('[data-face]')
    if (look && canWrite && !look.disabled) look.onclick = () => ctx.app.openCustomizations('appearance')
    const name = pane.querySelector('[data-rename] input')
    if (name && canWrite && !name.disabled) {
        const id = pane.querySelector('[data-rename] small')
        name.dataset.was = name.value
        name.onchange = () => {
            const nextName = name.value.trim()
            if (!nextName) {
                name.value = name.dataset.was
                return flash(name.parentElement, tt('显示名不能为空', 'Display name cannot be empty'), { error: true })
            }
            if (nextName === name.dataset.was) return
            return lock(name, (async () => {
                let r = await partners.update(partnerId, { display_name: nextName })
                if (!r.ok && (r.status === 404 || r.code === 'no-route')) {
                    r = await post('/api/agent/identity', { action: 'rename', id: partnerId, name: nextName })
                } else if (r.ok) {
                    post('/api/agent/identity', { action: 'rename', id: partnerId, name: nextName }).catch(() => {})
                }
                if (stale()) return
                if (!r.ok) {
                    name.value = name.dataset.was
                    return flash(name.parentElement, r.error || tt('重命名失败', 'Failed to rename'), { error: true, fix: r.fix || '' })
                }
                name.value = nextName
                name.dataset.was = nextName
                if (id) id.hidden = nextName === partnerId
                flash(name.parentElement, tt('已保存', 'Saved'))
                if (ctx.app?.reloadIdentities) await ctx.app.reloadIdentities()
                ctx.app?.refreshShell?.()
            })())
        }
    }
    const summaryTa = pane.querySelector('[data-persona-summary]')
    const summarySave = pane.querySelector('[data-persona-summary-save]')
    if (summaryTa && canWrite && !summaryTa.disabled) {
        summaryTa.oninput = () => {
            pageStore.set(partnerId, { personaSummaryDraft: summaryTa.value })
        }
    }
    if (summarySave && summaryTa && canWrite && !summarySave.disabled) {
        summarySave.onclick = () => lock(summarySave, (async () => {
            const nextSummary = summaryTa.value.trim()
            const r = await partners.update(partnerId, { persona_summary: nextSummary })
            if (r.ok) pageStore.set(partnerId, { personaSummaryDraft: null })
            if (stale()) return
            if (!r.ok) {
                return flash(summarySave.parentElement, r.error || tt('保存失败', 'Failed to save'), { error: true, fix: r.fix || '' })
            }
            flash(summarySave.parentElement, tt('已保存', 'Saved'))
            if (ctx.app?.reloadIdentities) await ctx.app.reloadIdentities()
            ctx.app?.refreshShell?.()
        })())
    }
    const wsPathEl = pane.querySelector('[data-ws-path]')
    if (wsPathEl && canWrite && !wsPathEl.disabled) {
        wsPathEl.dataset.was = wsPathEl.value
        const saveWsPath = () => {
            const val = wsPathEl.value.trim()
            if (val === wsPathEl.dataset.was) return
            lock(wsPathEl, ctx.save('agent.workspace_path', val).then((r) => {
                if (stale()) return
                if (!r.ok) {
                    wsPathEl.value = wsPathEl.dataset.was
                    return flash(wsPathEl.parentElement, r.error || tt('保存失败', 'Failed to save'), { error: true, fix: r.fix || '' })
                }
                wsPathEl.dataset.was = val
                flash(wsPathEl.parentElement, tt('已保存', 'Saved'))
            }))
        }
        wsPathEl.onchange = saveWsPath
        const wsPickBtn = pane.querySelector('[data-ws-pick]')
        if (wsPickBtn && !wsPickBtn.disabled) {
            wsPickBtn.onclick = async () => {
                const initPath = wsPathEl.value.trim()
                const picked = await post('/api/app/pick_folder', initPath ? { initial: initPath } : {})
                if (stale()) return
                if (picked.ok && picked.data && picked.data.path) {
                    wsPathEl.value = picked.data.path
                    saveWsPath()
                }
            }
        }
    }
    const btn = pane.querySelector('[data-own-model]')
    if (btn && canWrite && !btn.disabled) {
        const defaultLabel = models.modelLabel(models.resolveDefaultEntry(modelsList, { llm: globalLlm })) || tt('未配置', 'Not set')
        const resolveEffectiveEntry = (modelId) => {
            const chosen = modelId ? modelsList.find((m) => m.id === modelId) : null
            const globalEntry = models.resolveDefaultEntry(modelsList, { llm: globalLlm })
            return chosen || globalEntry
        }
        const getMenuState = () => {
            const selectedId = btn.dataset.value || ''
            const m = resolveEffectiveEntry(selectedId)
            const efforts = Array.isArray(m && m.efforts) ? m.efforts : []
            const gEff = ctx.value('model.reasoning_effort') || globalLlm.effort || 'default'
            const curIdEff = ctx.value('agent.reasoning_effort') || ''
            const effResolved = models.resolveEffectiveEffort({
                modelEntry: m,
                identityEffort: curIdEff,
                globalEffort: gEff,
            })
            const effG = (gEff && gEff !== 'default' && efforts.includes(gEff)) ? gEff : 'default'
            const followEffLabel = !selectedId
                ? tt(`跟随全局默认（${models.effortLabel(effG, m)}）`, `Follow global default (${models.effortLabel(effG, m)})`)
                : tt('跟随全局默认', 'Follow global default')
            const effortChoices = [
                { value: '', label: followEffLabel },
                { value: 'default', label: tt('模型默认', "Model's default") },
                ...efforts.map((e) => ({ value: e, label: models.effortLabel(e, m) })),
            ]
            const resolvedOpts = models.resolveEffectiveModelOptions({
                modelEntry: m,
                identityModel: selectedId,
                identityOptions: ctx.value('agent.model_options') || {},
                globalOptions: ctx.value('model.model_options') || globalLlm.model_options || {},
            })
            return {
                modelEntry: m,
                selectedId,
                defaultId: globalLlm.id || '',
                defaultLabel,
                modelsList,
                effort: effResolved,
                effortSelected: curIdEff,
                effortDisplay: !curIdEff
                    ? (effResolved && effResolved !== 'default' ? models.effortLabel(effResolved, m) : tt('全局默认', 'Global default'))
                    : curIdEff === 'default'
                        ? tt('模型默认', "Model's default")
                        : models.effortLabel(curIdEff, m),
                effortChoices,
                modelOptions: resolvedOpts,
            }
        }
        const refreshTrigger = () => {
            const st = getMenuState()
            const lbl = btn.querySelector('.mp-label')
            if (!lbl) return
            lbl.innerHTML = st.modelEntry
                ? models.modelSummaryHtml(st.modelEntry, {
                    effort: st.effort,
                    modelOptions: st.modelOptions,
                    followDefault: !st.selectedId,
                })
                : esc(st.selectedId || tt('跟随全局默认（未配置）', 'Follow global default (Not set)'))
        }
        btn.onclick = () => {
            models.openModelConfigPopover(btn, {
                getState: getMenuState,
                allowDefault: true,
                side: 'bottom',
                align: 'end',
                onAddProvider: ctx.canWriteGlobal !== false && ctx.app.hasPermission?.('settings.global.write') !== false
                    ? () => ctx.app.openSettings('model')
                    : null,
                onManage: () => ctx.app.openSettings('model'),
                onCatalogModels: (allModels) => { modelsList = allModels },
                onSelectModel: async (m, allModels) => {
                    if (Array.isArray(allModels)) modelsList = allModels
                    const val = m ? m.id : ''
                    if (val === (btn.dataset.value || '')) return
                    await lock(btn, ctx.save('agent.model', val).then((r) => {
                        if (stale()) return
                        if (!r.ok) return flash(btn.parentElement, r.error || tt('保存失败', 'Failed to save'), { error: true, fix: r.fix || '' })
                        btn.dataset.value = val
                        refreshTrigger()
                        flash(btn.parentElement, tt('已保存', 'Saved'))
                        ctx.app.reloadIdentities()
                        ctx.app.modelHint()
                    }))
                },
                onSelectEffort: async (lvl) => {
                    const r = await ctx.save('agent.reasoning_effort', lvl || null)
                    if (stale()) return
                    if (!r.ok) return flash(btn.parentElement, r.error || tt('保存失败', 'Failed to save'), { error: true, fix: r.fix || '' })
                    refreshTrigger()
                    flash(btn.parentElement, tt('已保存', 'Saved'))
                    ctx.app.reloadIdentities()
                    ctx.app.modelHint()
                },
                onSelectOption: async (optId, optVal) => {
                    const cur = ctx.value('agent.model_options') || {}
                    const nextMap = { ...(typeof cur === 'object' && cur ? cur : {}), [optId]: optVal }
                    const r = await ctx.save('agent.model_options', nextMap)
                    if (stale()) return
                    if (!r.ok) return flash(btn.parentElement, r.error || tt('保存失败', 'Failed to save'), { error: true, fix: r.fix || '' })
                    refreshTrigger()
                    flash(btn.parentElement, tt('已保存', 'Saved'))
                    ctx.app.reloadIdentities()
                    ctx.app.modelHint()
                },
            })
        }
    }
    const impLabel = pane.querySelector('#sr-agent-improvement_program')
    const impRow = impLabel && impLabel.closest('.sr')
    if (impRow) {
        fetchStarStatus().then((st) => {
            if (stale()) return
            if (st && !st.available && document.contains(impRow)) {
                const sub = impRow.querySelector('small')
                const note = tt('未登录 gh', 'gh not signed in')
                if (sub && !sub.textContent.includes(note)) {
                    sub.textContent = `${sub.textContent} · ${note}`
                }
            }
        }).catch(() => {})
    }
}

export function actions(app) {
    const openPersonaModalEdit = (name) => {
        const reqCtx = activeCtx
        if (!reqCtx || reqCtx.canWriteIdentity === false || dataPage.isIdentityRetired(reqCtx)) return
        const reqPartnerId = reqCtx.id
        const reqPartnerName = reqCtx.name || reqPartnerId
        const p = pageStore.get(reqPartnerId).persona
        const entry = ((p && p.files) || []).find((f) => f.name === name)
        const currentText = (entry && entry.text) || ''
        const d = dialog(`<h5>${esc(name)} · ${esc(reqPartnerName)}</h5>`
            + `<textarea class="field persona-ta" rows="12" spellcheck="false" aria-label="${esc(name)}">${esc(currentText)}</textarea>`
            + `<div class="row"><span class="res" role="status"></span><button type="button" class="btn quiet" data-no>${tt('取消', 'Cancel')}</button><button type="button" class="btn" data-default>${tt('保存', 'Save')}</button></div>`)
        d.classList.add('wide')
        const area = d.querySelector('textarea')
        d.querySelector('[data-no]').onclick = closeDialog
        press(d.querySelector('[data-default]'), async () => {
            const r = await post('/api/app/persona', { identity: reqPartnerId, file: name, text: area.value })
            if (!r.ok) {
                d.querySelector('.res').innerHTML = `<span class="c-failed">✕ ${esc(r.error || tt('保存失败', 'Failed to save'))}</span>${r.fix ? `<small class="fix">${esc(r.fix)}</small>` : ''}`
                return
            }
            closeDialog()
            if (isStalePartnerContext(reqPartnerId, activePartnerIdOf(reqCtx))) return
            toast(tt('已保存', 'Saved'))
            reqCtx.reload()
        })
        if (area) area.focus()
    }
    on('persona-modal-edit', (n) => openPersonaModalEdit(n.dataset.arg))
    on('persona-wizard', () => {
        const reqCtx = activeCtx
        if (!reqCtx || reqCtx.canWriteIdentity === false || dataPage.isIdentityRetired(reqCtx)) return
        const reqPartnerId = reqCtx.id
        const isCurrentActive = reqPartnerId === (app && app.identity && app.identity.id) && !dataPage.isIdentityRetired(reqCtx)
        return openPersonalityEditor(app, {
            identityId: reqPartnerId,
            identityName: reqCtx.name,
            onOpenRaw: () => {
                if (isCurrentActive && app && app.openSettings) {
                    app.openSettings('rules', { rule: 'persona:SOUL.md' })
                } else {
                    openPersonaModalEdit('SOUL.md')
                }
            },
            onSaved: async () => {
                if (app && app.reloadIdentities) await app.reloadIdentities()
                if (!isStalePartnerContext(reqPartnerId, activePartnerIdOf(reqCtx))) reqCtx.reload()
            },
        })
    })
    dataPage.actions(app)
}
