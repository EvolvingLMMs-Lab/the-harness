// Settings › Profile (Identity): portrait, display name, id, folder & key fingerprint, the model of its
// own (saved at once), the personal space, whether it may use the web, and backup/share/delete.
import { esc, tt } from '../i18n.js'
import { post } from '../api.js'
import { flash, lock, row, ic, toggle } from '../ui.js'
import * as models from '../models.js'
import * as dataPage from './data.js'
import { renderAvatarHtml } from '../avatars.js'

export const identity = true
let modelsList = []
let globalLlm = {}

const WEB = [['web_search', '联网搜索', 'Web search'], ['browser', '打开网页', 'Open web pages']]

// The switches by name; a name that is not there is on, and names this page does not know are kept.
export const allowed = (switches, name) => (switches || {})[name] !== false
export const switched = (switches, name, on) => ({ ...(switches || {}), [name]: on })

export async function draw(ctx) {
    const [about, gotModels, appStatus] = await Promise.all([
        ctx.get('/api/app/about', { identity: ctx.id }),
        ctx.get('/api/app/models'),
        ctx.get('/api/app'),
    ])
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
    const face = ctx.app?.identities?.find((item) => item.id === ctx.id) || { id: ctx.id, name: ctx.name }
    const wsSnap = (about && about.workspace) || null
    const wsPathVal = ctx.value('agent.workspace_path') || ''
    const wsSub = wsSnap
        ? `${wsSnap.path} · ${wsSnap.used_mb} MB`
        : ''
    const overview = `<div class="lg">${tt('身份信息', 'Identity')}</div>`
        + `<div class="sr" data-avatar-row><div><b id="sr-avatar">${tt('形象', 'Appearance')}</b></div><div class="ctl"><button type="button" class="pf-face" data-face aria-label="${tt('形象装扮', 'Appearance')}"${dataPage.isIdentityRetired(ctx) ? ' disabled' : ''}>${renderAvatarHtml(face, { size: 56 })}</button></div></div>`
        + `<div class="sr" data-rename><div><b id="sr-rename">${tt('显示名', 'Display name')}</b><small${ctx.name === ctx.id ? ' hidden' : ''}>${esc(ctx.id)}</small></div><div class="ctl"><input type="text" aria-labelledby="sr-rename" value="${esc(ctx.name)}"></div></div>`
        + `<div class="sr" data-own-model-row><div><b id="sr-own-model">${tt('默认模型', 'Default model')}</b></div><div class="ctl">${models.modelTriggerHtml({ html: triggerHtml, attrs: `aria-labelledby="sr-own-model" data-own-model data-value="${esc(mine)}"` })}</div></div>`
        + `<div class="sr" data-ws-path-row><div><b id="sr-ws-path">${tt('个人空间目录', 'Personal space folder')}</b>${wsSub ? `<small data-ws-sub>${esc(wsSub)}</small>` : ''}</div><div class="ctl bw-path-row"><input type="text" aria-labelledby="sr-ws-path" data-ws-path value="${esc(wsPathVal)}" placeholder="${tt('默认', 'Default')}" spellcheck="false"><button type="button" class="btn quiet" data-ws-pick>${tt('浏览', 'Browse')}</button></div></div>`
        + (about ? fact(tt('文件夹', 'Folder'), about.folder, copy(about.folder)) + fact(tt('密钥指纹', 'Key fingerprint'), about.fingerprint, copy(about.fingerprint)) : '')

    const web = `<div class="lg">${tt('联网', 'Web')}</div>`
        + WEB.map(([name, zh, en]) => row({ title: tt(zh, en), actions: toggle(allowed(ctx.value('access.capabilities'), name), tt(zh, en), `data-web="${name}"`) })).join('')

    return dataPage.drawRetiredNotice(ctx) + overview + web + dataActions
}

export function wire(ctx, pane) {
    const look = pane.querySelector('[data-face]')
    if (look) look.onclick = () => ctx.app.openCustomizations('appearance')
    const name = pane.querySelector('[data-rename] input')
    if (name) {
        const id = pane.querySelector('[data-rename] small')
        name.dataset.was = name.value
        name.onchange = () => lock(name, post('/api/agent/identity', { action: 'rename', id: ctx.id, name: name.value }).then((r) => {
            if (!r.ok) { name.value = name.dataset.was; return flash(name.parentElement, r.error || tt('重命名失败', 'Failed to rename'), { error: true, fix: r.fix || '' }) }
            name.dataset.was = name.value
            id.hidden = name.value.trim() === ctx.id
            flash(name.parentElement, tt('已保存', 'Saved'))
            ctx.app.reloadIdentities()
        }))
    }
    let saving = Promise.resolve() // one after another: each saves the whole map
    for (const button of pane.querySelectorAll('[data-web]')) {
        button.onclick = () => {
            const on = button.getAttribute('aria-checked') !== 'true'
            saving = saving.then(() => ctx.save('access.capabilities', switched(ctx.value('access.capabilities'), button.dataset.web, on))).then((r) => {
                if (!r.ok) return flash(button.parentElement, r.error || tt('保存失败', 'Failed to save'), { error: true, fix: r.fix || '' })
                button.setAttribute('aria-checked', String(on))
                button.classList.toggle('on', on)
            })
            lock(button, saving)
        }
    }
    const wsPathEl = pane.querySelector('[data-ws-path]')
    if (wsPathEl) {
        wsPathEl.dataset.was = wsPathEl.value
        const saveWsPath = () => {
            const val = wsPathEl.value.trim()
            if (val === wsPathEl.dataset.was) return
            lock(wsPathEl, ctx.save('agent.workspace_path', val).then((r) => {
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
        if (wsPickBtn) {
            wsPickBtn.onclick = async () => {
                const initPath = wsPathEl.value.trim()
                const picked = await post('/api/app/pick_folder', initPath ? { initial: initPath } : {})
                if (picked.ok && picked.data && picked.data.path) {
                    wsPathEl.value = picked.data.path
                    saveWsPath()
                }
            }
        }
    }
    const btn = pane.querySelector('[data-own-model]')
    if (btn) {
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
                onAddProvider: () => ctx.app.openSettings('model'),
                onManage: () => ctx.app.openSettings('model'),
                onCatalogModels: (allModels) => { modelsList = allModels },
                onSelectModel: async (m, allModels) => {
                    if (Array.isArray(allModels)) modelsList = allModels
                    const val = m ? m.id : ''
                    if (val === (btn.dataset.value || '')) return
                    await lock(btn, ctx.save('agent.model', val).then((r) => {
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
                    if (!r.ok) return flash(btn.parentElement, r.error || tt('保存失败', 'Failed to save'), { error: true, fix: r.fix || '' })
                    refreshTrigger()
                    flash(btn.parentElement, tt('已保存', 'Saved'))
                    ctx.app.reloadIdentities()
                    ctx.app.modelHint()
                },
            })
        }
    }
}

export function actions(app) {
    dataPage.actions(app)
}
