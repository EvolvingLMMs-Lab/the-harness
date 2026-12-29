// Customize › Profile: the look, the name, the persona it was given, its model (saved at once) and its own
// folder; its files and key among what is advanced; whether it is paused; and backup, sharing and deletion.
import { esc, tt, word } from '../i18n.js'
import { get, post, failed } from '../api.js'
import { confirm, flash, lock, row, ic, problem, toggle } from '../ui.js'
import * as models from '../models.js'
import * as dataPage from './data.js'
import { renderAvatarHtml } from '../avatars.js'
import { lifeState } from '../chat-state.js'

export const identity = true
let modelsList = []
let globalLlm = {}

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
    if (about) ctx.advanced.push(fact(tt('文件夹', 'Folder'), about.folder, copy(about.folder)), fact(tt('密钥指纹', 'Key fingerprint'), about.fingerprint, copy(about.fingerprint)))
    const overview = `<div class="sr" data-avatar-row><div><b id="sr-avatar">${tt('形象', 'Look')}</b></div><div class="ctl"><button type="button" class="pf-face" data-face aria-label="${tt('形象', 'Look')}"${dataPage.isIdentityRetired(ctx) ? ' disabled' : ''}>${renderAvatarHtml(face, { size: 56 })}</button></div></div>`
        + `<div class="sr" data-rename><div><b id="sr-rename">${tt('名字', 'Name')}</b><small${ctx.name === ctx.id ? ' hidden' : ''}>${esc(ctx.id)}</small></div><div class="ctl"><input type="text" aria-labelledby="sr-rename" value="${esc(ctx.name)}"></div></div>`
        + (about?.persona ? `<div class="sr long"><div><b>${tt('人设', 'Persona')}</b></div><div class="ctl">${personaHtml(about.persona)}</div></div>` : '')
        + `<div class="sr" data-own-model-row><div><b id="sr-own-model">${tt('模型', 'Model')}</b></div><div class="ctl">${models.modelTriggerHtml({ html: triggerHtml, attrs: `aria-labelledby="sr-own-model" data-own-model data-value="${esc(mine)}"` })}</div></div>`
        + (wsSnap ? fact(word('workspace', 'work directory'), `${wsSnap.path} · ${wsSnap.used_mb} MB`, copy(wsSnap.path)) : '')

    const paused = dataPage.isIdentityRetired(ctx) ? '' : pauseSection(await get('/api/agent/life', { identity: ctx.id }))
    return dataPage.drawRetiredNotice(ctx) + overview + paused + dataActions
}

export function pauseSection(life) {
    if (typeof life?.paused !== 'boolean') return problem(failed.get('/api/agent/life'), { title: tt('读不到运行状态', 'Failed to load whether it runs'), retry: 'settings' })
    return `<div class="sr" data-life><div><b>${word('pause', 'pause')}</b></div><div class="ctl"><span class="ro">${esc(runsText(life))}</span>${toggle(life.paused, word('pause', 'pause'))}</div></div>`
}
// How it is now: what keeps it from going on, as everywhere (chat-state.js), or that it runs.
const runsText = (life) => lifeState(life.state, life.problem) || word('workspace', 'running')

export function wirePause(ctx, pane) {
    const t = pane.querySelector('[data-life] .tog')
    if (t) t.onclick = () => {
        if (t.getAttribute('aria-busy') === 'true') return
        const pause = t.getAttribute('aria-checked') !== 'true'
        return lock(t, (async () => {
            if (pause && !await confirm({ title: word('pause', 'ask'), text: word('pause', 'cost'), yes: word('pause', 'pause'), danger: true })) return
            const r = await post(pause ? '/api/agent/pause' : '/api/agent/resume', { identity: ctx.id })
            if (!r.ok) return flash(t.parentElement, r.error || tt('修改失败', 'Failed to update'), { error: true, fix: r.fix || '' })
            t.classList.toggle('on', r.data.paused)
            t.setAttribute('aria-checked', String(r.data.paused))
            pane.querySelector('[data-life] .ro').textContent = runsText(r.data)
            ctx.app.refresh()
        })())
    }
}

const LONG = 280 // characters of a persona that are shown before it is opened
export const personaHtml = (text) => (text.length <= LONG && text.split('\n').length <= 6 ? `<p class="pf-persona">${esc(text)}</p>`
    : `<details class="fold pf-persona"><summary><span>${esc(text)}</span><i>${tt('展开', 'Show all')}</i><i>${tt('收起', 'Show less')}</i></summary></details>`)

export function wire(ctx, pane) {
    wirePause(ctx, pane)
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
