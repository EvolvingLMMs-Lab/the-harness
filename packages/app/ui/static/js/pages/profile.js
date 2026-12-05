// Settings › Profile & Persona (Identity): display name, id, folder & key fingerprint,
// per-identity model override (instant save), persona Markdown files, and backup/share/delete.
import { esc, tt } from '../i18n.js'
import { post, failed } from '../api.js'
import { on, flash, lock, row, ic, empty, problem } from '../ui.js'
import * as models from '../models.js'
import * as dataPage from './data.js'
import { renderAvatarPickerHtml, wireAvatarPicker } from '../avatars.js'
import { fetchStarStatus } from '../star_prompt.js'

export const identity = true
let c = null
let modelsList = []
let globalLlm = {}
let lastPersona = null

export async function draw(ctx) {
    c = ctx
    const [p, about, gotModels, appStatus] = await Promise.all([
        ctx.get('/api/app/persona', { identity: ctx.id }),
        ctx.get('/api/app/about', { identity: ctx.id }),
        ctx.get('/api/app/models'),
        ctx.get('/api/app'),
    ])
    lastPersona = p || {}
    const copy = (text) => (text ? ic('copy', tt('复制', 'Copy'), { act: 'copy-text', attrs: `data-arg="${esc(text)}"` }) : '')
    const fact = (label, value, more = '') => row({ title: esc(label), actions: `<span class="fv">${esc(value || '—')}</span>${more}` })

    modelsList = (gotModels && gotModels.models) || []
    globalLlm = (appStatus && appStatus.llm) || {}
    const defaultLabel = globalLlm.model ? models.modelLabel(globalLlm) : tt('未配置', 'Not set')
    const mine = ctx.value('agent.model') || ''
    const chosen = modelsList.find((m) => m.id === mine)
    const triggerLabel = chosen
        ? models.modelLabel(chosen)
        : mine
            ? mine
            : tt(`跟随全局默认（${defaultLabel}）`, `Follow global default (${defaultLabel})`)

    const liveIdent = ((ctx.app && ctx.app.identities) || []).find((i) => i.id === ctx.id)
    const avPreset = (liveIdent && liveIdent.avatar_preset) || (p && p.avatar_preset) || 'ghost-cyan'
    const avHas = liveIdent && typeof liveIdent.has_avatar === 'boolean' ? liveIdent.has_avatar : !!(p && p.has_avatar)
    const avMtime = (liveIdent && liveIdent.avatar_mtime) || (p && p.avatar_mtime) || 0
    const avIdent = { id: ctx.id, avatar_preset: avPreset, has_avatar: avHas, avatar_mtime: avMtime }
    const wsSnap = (about && about.workspace) || null
    const wsPathVal = ctx.value('agent.workspace_path') || ''
    const wsQuotaVal = ctx.value('agent.workspace_quota_mb')
    const wsSub = wsSnap
        ? `${wsSnap.path} · ${wsSnap.used_mb} / ${wsSnap.quota_mb > 0 ? `${wsSnap.quota_mb} MB` : '∞'}`
        : ''
    const overview = `<div class="lg">${tt('身份信息', 'Identity')}</div>`
        + `<div class="sr" data-avatar-row><div><b>${tt('头像', 'Avatar')}</b><small data-av-status role="status"></small></div><div class="ctl">${renderAvatarPickerHtml({ preset: avPreset, existingIdentity: avIdent })}</div></div>`
        + `<div class="sr" data-rename><div><b id="sr-rename">${tt('显示名', 'Display name')}</b><small>${esc(ctx.id)}</small></div><div class="ctl"><input type="text" aria-labelledby="sr-rename" value="${esc(ctx.name)}"></div></div>`
        + `<div class="sr" data-own-model-row><div><b id="sr-own-model">${tt('默认模型', 'Default model')}</b></div><div class="ctl">${models.modelTriggerHtml({ label: triggerLabel, attrs: `aria-labelledby="sr-own-model" data-own-model data-value="${esc(mine)}"` })}</div></div>`
        + `<div class="sr" data-ws-path-row><div><b id="sr-ws-path">${tt('个人空间目录', 'Personal space folder')}</b>${wsSub ? `<small data-ws-sub>${esc(wsSub)}</small>` : ''}</div><div class="ctl bw-path-row"><input type="text" aria-labelledby="sr-ws-path" data-ws-path value="${esc(wsPathVal)}" placeholder="${tt('默认', 'Default')}" spellcheck="false"><button type="button" class="btn quiet" data-ws-pick>${tt('浏览', 'Browse')}</button></div></div>`
        + `<div class="sr" data-ws-quota-row><div><b id="sr-ws-quota">${tt('个人空间上限 (MB)', 'Personal space limit (MB)')}</b></div><div class="ctl"><input type="number" aria-labelledby="sr-ws-quota" data-ws-quota min="0" max="1048576" step="128" value="${wsQuotaVal != null ? esc(String(wsQuotaVal)) : ''}" placeholder="1024"></div></div>`
        + ctx.setting('agent.improvement_program')
        + (about ? fact(tt('文件夹', 'Folder'), about.folder, copy(about.folder)) + fact(tt('密钥指纹', 'Key fingerprint'), about.fingerprint, copy(about.fingerprint)) : '')

    const filesHtml = !p
        ? problem(failed.get('/api/app/persona'), { title: tt('无法加载人设文件', 'Failed to load persona files'), retry: 'settings' })
        : `<div class="lg">${tt('人设文件', 'Persona files')}</div>`
            + ((p.files || []).length
                ? p.files.map((f) => `<div class="file" data-file="${esc(f.name)}"><div class="fn"><span>${esc(f.name)}</span><span class="fs" role="status"></span><button type="button" data-act="persona-edit" data-arg="${esc(f.name)}">${tt('编辑', 'Edit')}</button></div><pre>${esc(f.text || tt('（空）', '(empty)'))}</pre></div>`).join('')
                : empty(tt('暂无人设文件', 'No persona files')))

    const retiredNotice = dataPage.drawRetiredNotice(ctx)
    const dataActions = await dataPage.drawIdentityActions(ctx)
    return retiredNotice + overview + filesHtml + dataActions
}

export function wire(ctx, pane) {
    const p = lastPersona || {}
    const liveIdent = ((ctx.app && ctx.app.identities) || []).find((i) => i.id === ctx.id)
    const avPreset = (liveIdent && liveIdent.avatar_preset) || p.avatar_preset || 'ghost-cyan'
    const avHas = liveIdent && typeof liveIdent.has_avatar === 'boolean' ? liveIdent.has_avatar : !!p.has_avatar
    const avMtime = (liveIdent && liveIdent.avatar_mtime) || p.avatar_mtime || 0
    const avState = {
        avatarPreset: avPreset,
        avatarDataUrl: '',
        existingHasAvatar: avHas,
        clearCustomAvatar: false,
        existingIdentity: { id: ctx.id, avatar_preset: avPreset, has_avatar: avHas, avatar_mtime: avMtime },
    }
    const avStatus = pane.querySelector('[data-av-status]')
    wireAvatarPicker(pane, avState, {
        onChange: async (st, err) => {
            if (err) {
                if (avStatus) avStatus.innerHTML = `<span class="c-failed">${esc(err.message || String(err))}</span>`
                return
            }
            if (avStatus) avStatus.textContent = tt('保存中…', 'Saving…')
            const body = {
                identity: ctx.id,
                ...(st.avatarDataUrl ? { avatar_png_b64: st.avatarDataUrl } : { avatar_preset: st.avatarPreset, clear: !!st.clearCustomAvatar }),
            }
            const r = await post('/api/app/avatar', body)
            if (!r.ok) {
                if (avStatus) avStatus.innerHTML = `<span class="c-failed">${esc(r.error || tt('保存失败', 'Failed to save'))}</span>`
                return
            }
            st.existingHasAvatar = !!(r.data && r.data.has_avatar)
            st.existingIdentity = { id: ctx.id, ...(r.data || {}) }
            st.avatarDataUrl = ''
            st.clearCustomAvatar = false
            if (avStatus) avStatus.innerHTML = `<span class="c-done">${tt('已保存', 'Saved')}</span>`
            setTimeout(() => { if (avStatus) avStatus.textContent = '' }, 2000)
            if (ctx.app && ctx.app.reloadIdentities) ctx.app.reloadIdentities()
        },
    })
    const name = pane.querySelector('[data-rename] input')
    if (name) {
        name.dataset.was = name.value
        name.onchange = () => lock(name, post('/api/agent/identity', { action: 'rename', id: ctx.id, name: name.value }).then((r) => {
            if (!r.ok) { name.value = name.dataset.was; return flash(name.parentElement, r.error || tt('重命名失败', 'Failed to rename'), { error: true, fix: r.fix || '' }) }
            name.dataset.was = name.value
            flash(name.parentElement, tt('已保存', 'Saved'))
            ctx.app.reloadIdentities()
        }))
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
                if (ctx.app && ctx.app.kick) ctx.app.kick()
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
    const wsQuotaEl = pane.querySelector('[data-ws-quota]')
    if (wsQuotaEl) {
        wsQuotaEl.dataset.was = wsQuotaEl.value
        wsQuotaEl.onchange = () => {
            const raw = wsQuotaEl.value.trim()
            const val = raw === '' ? null : parseInt(raw, 10)
            if (val !== null && (!Number.isFinite(val) || val < 0)) {
                wsQuotaEl.value = wsQuotaEl.dataset.was
                return flash(wsQuotaEl.parentElement, tt('请输入 0 或正整数', 'Enter 0 or a positive integer'), { error: true })
            }
            lock(wsQuotaEl, ctx.save('agent.workspace_quota_mb', val).then((r) => {
                if (!r.ok) {
                    wsQuotaEl.value = wsQuotaEl.dataset.was
                    return flash(wsQuotaEl.parentElement, r.error || tt('保存失败', 'Failed to save'), { error: true, fix: r.fix || '' })
                }
                wsQuotaEl.dataset.was = raw
                flash(wsQuotaEl.parentElement, tt('已保存', 'Saved'))
                if (ctx.app && ctx.app.kick) ctx.app.kick()
            }))
        }
    }
    const btn = pane.querySelector('[data-own-model]')
    if (btn) {
        const defaultLabel = globalLlm.model ? models.modelLabel(globalLlm) : tt('未配置', 'Not set')
        btn.onclick = () => {
            models.openModelPicker(btn, {
                modelsList,
                selectedId: btn.dataset.value || '',
                defaultId: globalLlm.id || '',
                defaultLabel,
                allowDefault: true,
                align: 'end',
                onAddProvider: () => ctx.app.openSettings('model'),
                onManage: () => ctx.app.openSettings('model'),
                onCatalogModels: (allModels) => { modelsList = allModels },
                onSelect: (m, allModels) => {
                    if (Array.isArray(allModels)) modelsList = allModels
                    const val = m ? m.id : ''
                    if (val === (btn.dataset.value || '')) return
                    lock(btn, ctx.save('agent.model', val).then((r) => {
                        if (!r.ok) return flash(btn.parentElement, r.error || tt('保存失败', 'Failed to save'), { error: true, fix: r.fix || '' })
                        btn.dataset.value = val
                        const lbl = btn.querySelector('.mp-label')
                        if (lbl) lbl.textContent = m ? models.modelLabel(m) : tt(`跟随全局默认（${defaultLabel}）`, `Follow global default (${defaultLabel})`)
                        flash(btn.parentElement, tt('已保存', 'Saved'))
                        ctx.app.reloadIdentities()
                        ctx.app.modelHint()
                    }))
                },
            })
        }
    }
    const impLabel = pane.querySelector('#sr-agent-improvement_program')
    const impRow = impLabel && impLabel.closest('.sr')
    if (impRow) {
        fetchStarStatus().then((st) => {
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
    on('persona-edit', (n) => {
        const box = n.closest('.file'), pre = box.querySelector('pre')
        if (!pre) return
        const text = pre.textContent === tt('（空）', '(empty)') ? '' : pre.textContent
        const area = document.createElement('textarea')
        area.value = text; area.rows = Math.min(24, Math.max(6, text.split('\n').length + 1))
        area.setAttribute('aria-label', n.dataset.arg)
        pre.replaceWith(area)
        box._text = text
        n.outerHTML = `<button type="button" data-act="persona-cancel" data-arg="${esc(n.dataset.arg)}">${tt('取消', 'Cancel')}</button><button type="button" class="pri" data-act="persona-save" data-arg="${esc(n.dataset.arg)}">${tt('保存', 'Save')}</button>`
        area.oninput = () => { box.querySelector('.fs').textContent = area.value === box._text ? '' : tt('未保存', 'unsaved') }
        area.focus()
    })
    const closed = (box, text, name) => {
        const pre = document.createElement('pre')
        pre.textContent = text || tt('（空）', '(empty)')
        box.querySelector('textarea').replaceWith(pre)
        for (const b of box.querySelectorAll('.fn button')) b.remove()
        box.querySelector('.fn').insertAdjacentHTML('beforeend', `<button type="button" data-act="persona-edit" data-arg="${esc(name)}">${tt('编辑', 'Edit')}</button>`)
        box.querySelector('.fn button').focus()
    }
    on('persona-cancel', (n) => { const box = n.closest('.file'); box.querySelector('.fs').textContent = ''; closed(box, box._text, n.dataset.arg) })
    on('persona-save', async (n) => {
        const box = n.closest('.file'), area = box.querySelector('textarea'), name = n.dataset.arg, text = area.value
        const r = await post('/api/app/persona', { identity: c.id, file: name, text })
        const status = box.querySelector('.fs')
        if (!r.ok) { status.innerHTML = `<span class="c-failed">${esc(r.error || tt('保存失败', 'Failed to save'))}${r.fix ? ' ' + esc(r.fix) : ''}</span>`; return }
        closed(box, text, name)
        status.innerHTML = `<span class="c-done">${tt('已保存', 'Saved')}</span>`
        setTimeout(() => { if (status.textContent === tt('已保存', 'Saved')) status.textContent = '' }, 2400)
    })
    dataPage.actions(app)
}
