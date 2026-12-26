// Unified 3-page Ghost Bot Creator & First-Run Onboarding Wizard (SSOT).
// Shared by:
// - First-run onboarding (after Step 0: model connection)
// - Sidebar "+ New Ghost Bot"
import { esc, tt, language } from './i18n.js'
import { get, post } from './api.js'
import { $$, dialog, closeDialog, setDialogOnClose, refocus, press, steps, toast } from './ui.js'
import * as models from './models.js'
import { quotaLimit } from './settings_logic.js'

function lbl(obj) {
    if (!obj) return ''
    if (typeof obj === 'string') return obj
    return tt(obj.zh || obj.en || '', obj.en || obj.zh || '')
}

function slugifyId(text) {
    const raw = String(text || '').trim().toLowerCase().replace(/[^a-z0-9_-]+/g, '-').replace(/^-+|-+$/g, '')
    return /^[a-z0-9]/.test(raw) ? raw.slice(0, 48) : ''
}

function renderStyleControlsHtml(catalog, draft) {
    const maxTags = catalog.max_trait_tags || 5
    return `<div class="bw-sec-h">${tt('性情', 'Disposition')}</div>`
        + `<div class="bw-pills" role="radiogroup" aria-label="${tt('性情', 'Disposition')}">`
        + (catalog.dispositions || []).map((one) => {
            const on = draft.disposition === one.id
            return `<button type="button" class="preset${on ? ' on' : ''}" role="radio" aria-checked="${on}" data-disposition="${esc(one.id)}">${esc(lbl(one.label))}</button>`
        }).join('')
        + `</div>`
        + `<div class="bw-sec-h">${tt('基础风格', 'Base style')}</div>`
        + `<div class="bw-pills" role="radiogroup" aria-label="${tt('基础风格', 'Base style')}">`
        + (catalog.base_styles || []).map((s) => {
            const on = draft.baseStyle === s.id
            return `<button type="button" class="preset${on ? ' on' : ''}" role="radio" aria-checked="${on}" data-style="${esc(s.id)}">${esc(lbl(s.label))}</button>`
        }).join('')
        + `</div>`
        + `<div class="bw-sec-h">${tt('风格微调', 'Characteristics')}</div>`
        + `<div class="bw-chars">`
        + (catalog.characteristics || []).map((c) => {
            const cur = draft.characteristics[c.id] || c.default || 'default'
            return `<div class="bw-char-row"><span class="bw-char-lbl">${esc(lbl(c.label))}</span>`
                + `<div class="bw-tri" role="radiogroup" aria-label="${esc(lbl(c.label))}">`
                + c.options.map((o) => {
                    const on = cur === o.id
                    return `<button type="button" class="bw-tri-btn${on ? ' on' : ''}" role="radio" aria-checked="${on}" data-char="${esc(c.id)}" data-val="${esc(o.id)}">${esc(lbl(o.label))}</button>`
                }).join('')
                + `</div></div>`
        }).join('')
        + `</div>`
        + `<div class="bw-sec-h"><span>${tt('性格标签', 'Traits')}</span><small data-tag-cnt>${draft.traits.length} / ${maxTags}</small></div>`
        + `<div class="bw-pills" role="group" aria-label="${tt('性格标签', 'Traits')}">`
        + (catalog.trait_tags || []).map((t) => {
            const on = draft.traits.includes(t.id)
            return `<button type="button" class="preset${on ? ' on' : ''}" aria-pressed="${on}" data-tag="${esc(t.id)}">${esc(lbl(t.label))}</button>`
        }).join('')
        + `</div>`
}

function wireStyleControls(d, catalog, draft) {
    const maxTags = catalog.max_trait_tags || 5
    $$('[data-disposition]', d).forEach((b) => {
        b.onclick = () => {
            draft.disposition = b.dataset.disposition
            $$('[data-disposition]', d).forEach((x) => { const on = x === b; x.classList.toggle('on', on); x.setAttribute('aria-checked', on) })
        }
    })
    $$('[data-style]', d).forEach((b) => {
        b.onclick = () => {
            draft.baseStyle = b.dataset.style
            $$('[data-style]', d).forEach((x) => { const on = x === b; x.classList.toggle('on', on); x.setAttribute('aria-checked', on) })
        }
    })
    $$('[data-char]', d).forEach((b) => {
        b.onclick = () => {
            const k = b.dataset.char, v = b.dataset.val
            draft.characteristics[k] = v
            $$(`[data-char="${k}"]`, d).forEach((x) => { const on = x === b; x.classList.toggle('on', on); x.setAttribute('aria-checked', on) })
        }
    })
    const cntEl = d.querySelector('[data-tag-cnt]')
    $$('[data-tag]', d).forEach((b) => {
        b.onclick = () => {
            const id = b.dataset.tag
            const idx = draft.traits.indexOf(id)
            if (idx >= 0) draft.traits.splice(idx, 1)
            else if (draft.traits.length < maxTags) draft.traits.push(id)
            else return
            const on = draft.traits.includes(id)
            b.classList.toggle('on', on)
            b.setAttribute('aria-pressed', on ? 'true' : 'false')
            if (cntEl) cntEl.textContent = `${draft.traits.length} / ${maxTags}`
        }
    })
}

export async function openBotWizard(app, {
    mode = 'new',
    existingDialog = null,
    found = null,
    initial = {},
    onAddProvider = null,
} = {}) {
    const isOnboarding = mode === 'onboarding'
    const curId = (app.identity && app.identity.id) || 'default'
    const [catalogRaw, gotModels, appStatus, elsewhereRaw] = await Promise.all([
        get('/api/agent/presets'),
        get('/api/app/models'),
        get('/api/app'),
        get('/api/app/elsewhere'),
    ])
    const catalog = catalogRaw || {}
    let allModels = (gotModels && gotModels.models) || []
    const llm = (appStatus && appStatus.llm) || {}
    const defaultModelLabel = models.modelLabel(models.resolveDefaultEntry(allModels, { llm })) || tt('未配置', 'Not set')
    const elsewhereFound = (elsewhereRaw && elsewhereRaw.found) || (found && found.elsewhere) || []
    const defaults = catalog.defaults || {}
    const draft = {
        page: initial.page || 0,
        startFrom: initial.startFrom || 'blank', // 'blank' | 'import'
        name: initial.name ?? (isOnboarding && app.identity && app.identity.name && app.identity.name !== 'default' ? app.identity.name : ''),
        id: initial.id ?? '',
        idTouched: !!initial.idTouched,
        modelId: initial.modelId ?? '',
        limit: initial.limit ?? '',
        workspacePath: initial.workspacePath ?? '',
        autostart: initial.autostart ?? (isOnboarding ? true : !!(found && found.background === true)),
        importSource: initial.importSource || '',
        importKind: initial.importKind || (elsewhereFound[0] ? elsewhereFound[0].kind : ''),
        disposition: initial.disposition || defaults.disposition || '',
        baseStyle: initial.baseStyle || defaults.base_style || 'default',
        characteristics: {
            ...(defaults.characteristics || {}),
            ...(initial.characteristics || {}),
        },
        traits: Array.isArray(initial.traits) ? [...initial.traits] : [...(defaults.traits || [])],
        ownerName: initial.ownerName ?? (defaults.owner_name || ''),
        text: initial.text ?? '',
        textEdited: !!initial.textEdited,
    }

    const d = existingDialog || dialog('', { cls: 'bw-dlg' })
    if (mode === 'new' && !existingDialog && draft.startFrom === 'blank' && !draft.page) {
        const { mountNewPartner } = await import('./partner_studio.js')
        if (!d.isConnected) return
        return mountNewPartner(app, d, {
            initial, allModels, llm, defaultModelLabel, onAddProvider,
            reopen: next => openBotWizard(app, { mode, found, initial: next, onAddProvider }),
        })
    }
    d.classList.add('bw-dlg')

    const cancelLabel = () => (isOnboarding ? tt('稍后设置', 'Later') : tt('取消', 'Cancel'))
    let settled = false
    const cancelWizard = async () => {
        if (settled) return
        settled = true
        if (isOnboarding) await post('/api/app/onboarded', {})
        closeDialog()
        if (app.modelHint) app.modelHint()
    }
    setDialogOnClose(() => {
        if (!settled && isOnboarding) {
            settled = true
            post('/api/app/onboarded', {})
            if (app.modelHint) app.modelHint()
        }
    })

    const stepNames = () => (
        isOnboarding
            ? [tt('模型', 'Model'), tt('基本信息', 'Basics'), tt('性格', 'Personality'), tt('人设', 'Persona')]
            : [tt('基本信息', 'Basics'), tt('性格', 'Personality'), tt('人设', 'Persona')]
    )
    const stepBar = (pageIdx) => steps(stepNames(), isOnboarding ? pageIdx + 1 : pageIdx)

    const modelTriggerLabel = (id) => {
        if (!id) return tt(`跟随全局默认（${defaultModelLabel}）`, `Follow global default (${defaultModelLabel})`)
        const hit = allModels.find((m) => m.id === id)
        return hit ? models.modelLabel(hit) : id
    }

    async function draftText() {
        const r = await post('/api/agent/presets', {
            action: 'synthesize',
            name: draft.name.trim(),
            owner_name: draft.ownerName.trim(),
            lang: language(),
            spec: { disposition: draft.disposition, base_style: draft.baseStyle, characteristics: draft.characteristics, traits: draft.traits },
        })
        return r.ok && r.data && typeof r.data.text === 'string' ? r.data.text : ''
    }

    // ── Page 1: Basics & Runtime ────────────────────────────────────────
    function renderPage1() {
        draft.page = 0
        const title = isOnboarding ? tt('配置你的 Ghost Bot', 'Set up your Ghost Bot') : tt('新建 Ghost Bot', 'New Ghost Bot')
        const modes = [
            { id: 'blank', label: tt('空白创建', 'Blank') },
            { id: 'import', label: tt('导入角色卡', 'Import card') },
        ]
        const KIND = { hermes: 'Hermes', openclaw: 'OpenClaw' }

        d.innerHTML = `${stepBar(0)}<h5 id="dlg-title">${title}</h5>`
            + `<div class="bw-seg" role="tablist" aria-label="${tt('起步方式', 'Start from')}">`
            + modes.map((m) => `<button type="button" role="tab" aria-selected="${draft.startFrom === m.id}" class="bw-seg-btn${draft.startFrom === m.id ? ' on' : ''}" data-start="${m.id}">${esc(m.label)}</button>`).join('')
            + `</div>`
            + (draft.startFrom === 'import'
                ? `<div class="bw-import">`
                    + (elsewhereFound.length
                        ? `<div class="bw-sub">${tt('检测到本机已有身份', 'Detected on this computer')}</div>`
                          + elsewhereFound.map((item) => {
                              const k = item.kind || item
                              const on = draft.importKind === k && !draft.importSource
                              return `<button type="button" class="opt${on ? ' on' : ''}" data-imp-kind="${esc(k)}"><b>${esc(KIND[k] || k)}</b>${item.folder ? `<small>${esc(item.folder)}</small>` : ''}</button>`
                          }).join('')
                        : '')
                    + `<label><span>${tt('角色卡 / 来源', 'Card / source')}</span><input class="field" data-imp-src value="${esc(draft.importSource)}" placeholder="${tt('角色卡路径（.png / .json）或分享链接', 'Character card path (.png / .json) or share link')}"></label>`
                    + `</div>`
                : `<div class="dlg-grid2">`
                  + `<label><span>${tt('显示名', 'Display name')}</span><input class="field" data-name autofocus value="${esc(draft.name)}" placeholder="${tt('例如：Nova、代码助手', 'e.g. Nova, Code Ghost')}"></label>`
                  + `<label><span>ID</span><input class="field" data-id value="${esc(draft.id)}" pattern="[A-Za-z0-9][A-Za-z0-9_-]*" placeholder="${esc(isOnboarding && curId === 'default' ? tt('留空保留 default', 'Blank keeps default') : 'code-ghost')}" spellcheck="false"></label>`
                  + `</div>`
                  + (!isOnboarding
                      ? `<label data-model-row><span>${tt('默认模型', 'Model')}</span>${models.modelTriggerHtml({ label: modelTriggerLabel(draft.modelId), attrs: `data-model data-value="${esc(draft.modelId)}"` })}</label>`
                      : '')
                  + `<div class="bw-primary-row">`
                  + `<label class="bw-ws-main"><span>${tt('个人空间目录', 'Personal space folder')}</span><div class="bw-path-row"><input class="field" data-ws-path value="${esc(draft.workspacePath)}" placeholder="${tt('默认', 'Default')}" spellcheck="false"><button type="button" class="btn quiet" data-ws-pick>${tt('浏览', 'Browse')}</button></div></label>`
                  + `<label class="bw-budget-main" data-limit-row><span>${tt('24 小时上限 (US$)', '24-hour limit (US$)')}</span><input class="field" data-limit type="number" min="1" max="1000" step="1" value="${esc(draft.limit)}" placeholder="${tt('不限', 'No limit')}"></label>`
                  + `</div>`
                  + (isOnboarding
                      ? `<label class="check bw-auto"><input type="checkbox" data-autostart${draft.autostart ? ' checked' : ''}><span>${tt('开机后继续工作', 'Keep working after restart')}</span></label>`
                      : ''))
            + `<div class="row bw-foot"><span class="res" role="status"></span>`
            + `<button type="button" class="btn quiet" data-cancel>${cancelLabel()}</button>`
            + `<button type="button" class="btn" data-primary data-default>${draft.startFrom === 'import' ? tt('导入', 'Import') : tt('下一步', 'Next')}</button>`
            + `</div>`

        const res = d.querySelector('.res')
        const syncPage1Inputs = () => {
            const nameEl = d.querySelector('[data-name]')
            const idEl = d.querySelector('[data-id]')
            if (nameEl) draft.name = nameEl.value
            if (idEl) draft.id = idEl.value
            const limitEl = d.querySelector('[data-limit]')
            if (limitEl) draft.limit = limitEl.validity?.badInput ? 'x' : limitEl.value
            const wsPathEl = d.querySelector('[data-ws-path]')
            if (wsPathEl) draft.workspacePath = wsPathEl.value
            const aEl = d.querySelector('[data-autostart]')
            if (aEl) draft.autostart = aEl.checked
            const impEl = d.querySelector('[data-imp-src]')
            if (impEl) draft.importSource = impEl.value
        }

        $$('[data-start]', d).forEach((btn) => {
            btn.onclick = () => {
                syncPage1Inputs()
                draft.startFrom = btn.dataset.start
                renderPage1()
            }
        })

        if (draft.startFrom === 'import') {
            $$('[data-imp-kind]', d).forEach((b) => {
                b.onclick = () => {
                    draft.importKind = b.dataset.impKind
                    draft.importSource = ''
                    const impEl = d.querySelector('[data-imp-src]')
                    if (impEl) impEl.value = ''
                    $$('[data-imp-kind]', d).forEach((x) => x.classList.toggle('on', x === b))
                }
            })
        } else {
            const nameEl = d.querySelector('[data-name]')
            const idEl = d.querySelector('[data-id]')
            nameEl.oninput = () => {
                draft.name = nameEl.value
                if (!draft.idTouched && (!isOnboarding || curId === 'default')) {
                    draft.id = slugifyId(nameEl.value)
                    idEl.value = draft.id
                }
            }
            idEl.oninput = () => {
                draft.idTouched = true
                draft.id = idEl.value
            }
            const wsPickBtn = d.querySelector('[data-ws-pick]')
            const wsPathEl = d.querySelector('[data-ws-path]')
            if (wsPickBtn && wsPathEl) {
                wsPickBtn.onclick = async () => {
                    const initialPath = wsPathEl.value.trim()
                    const picked = await post('/api/app/pick_folder', initialPath ? { initial: initialPath } : {})
                    if (picked.ok && picked.data && picked.data.path) {
                        wsPathEl.value = picked.data.path
                        draft.workspacePath = picked.data.path
                    }
                }
            }
            const modelBtn = d.querySelector('[data-model]')
            if (modelBtn) {
                modelBtn.onclick = () => {
                    syncPage1Inputs()
                    models.openModelPicker(modelBtn, {
                        modelsList: allModels,
                        selectedId: draft.modelId,
                        defaultId: llm.id || '',
                        defaultLabel: defaultModelLabel,
                        allowDefault: true,
                        onCatalogModels: (updated) => { allModels = updated },
                        onBrowseMore: (provider, source, currentModel, baseUrl = '') => {
                            settled = true
                            models.more(provider, source, {
                                current: currentModel,
                                baseUrl,
                                onCancel: () => openBotWizard(app, { mode, found, initial: { ...draft }, onAddProvider }),
                                then: (kept) => openBotWizard(app, { mode, found, initial: { ...draft, modelId: (kept && kept.id) || draft.modelId }, onAddProvider }),
                            })
                        },
                        onAddProvider: () => {
                            settled = true
                            if (onAddProvider) onAddProvider({ ...draft })
                        },
                        onSelect: (m, updated) => {
                            if (Array.isArray(updated)) allModels = updated
                            draft.modelId = m ? m.id : ''
                            modelBtn.dataset.value = draft.modelId
                            const l = modelBtn.querySelector('.mp-label')
                            if (l) l.textContent = modelTriggerLabel(draft.modelId)
                        },
                    })
                }
            }
        }

        d.querySelector('[data-cancel]').onclick = cancelWizard

        press(d.querySelector('[data-primary]'), async () => {
            syncPage1Inputs()
            if (draft.startFrom === 'import') {
                const source = draft.importSource.trim()
                res.innerHTML = '<span class="spin"></span>'
                const r = source
                    ? await post('/api/agent/take', { action: 'adopt', source })
                    : draft.importKind
                        ? await post('/api/app/elsewhere', { kind: draft.importKind })
                        : { ok: false, error: tt('请选择一项或输入角色卡路径', 'Select a source or enter a card path') }
                if (!r.ok) {
                    res.innerHTML = `<span class="c-failed">✕ ${esc(r.error || tt('导入失败', 'Import failed'))}</span>${r.fix ? `<small class="fix">${esc(r.fix)}</small>` : ''}`
                    return
                }
                const made = (r.data && (r.data.identity || r.data.id)) || ''
                settled = true
                if (isOnboarding) await post('/api/app/onboarded', {})
                closeDialog()
                if (made && app.switchIdentity) await app.switchIdentity(made)
                else if (app.refresh) await app.refresh()
                return
            }

            const idVal = draft.id.trim()
            if (isOnboarding) {
                if (idVal && !/^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/.test(idVal)) {
                    res.innerHTML = `<span class="c-failed">✕ ${tt('ID 仅支持字母、数字、下划线和连字符', 'Letters, digits, underscores and hyphens only')}</span>`
                    d.querySelector('[data-id]').focus()
                    return
                }
            } else {
                const finalId = idVal || slugifyId(draft.name)
                if (!/^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/.test(finalId)) {
                    res.innerHTML = `<span class="c-failed">✕ ${tt('请填写有效的显示名或英文 ID', 'Enter a valid display name or ID')}</span>`
                    d.querySelector('[data-id]').focus()
                    return
                }
                draft.id = finalId
            }

            if (quotaLimit(draft.limit) === undefined) {
                res.innerHTML = `<span class="c-failed">✕ ${tt('24 小时上限请输入 1–1000，留空为不限', 'Enter 1–1000 for the 24-hour limit, or leave it empty for none')}</span>`
                d.querySelector('[data-limit]').focus()
                return
            }
            renderPage2()
        })
        refocus(d)
    }

    // ── Page 2: Personality ─────────────────────────────────────
    function renderPage2() {
        draft.page = 1
        d.innerHTML = `${stepBar(1)}<h5 id="dlg-title">${tt('性格', 'Personality')}</h5>`
            + renderStyleControlsHtml(catalog, draft)
            + `<div class="row bw-foot"><span class="res" role="status"></span>`
            + `<button type="button" class="btn quiet" data-cancel>${cancelLabel()}</button>`
            + `<button type="button" class="btn quiet bw-push" data-back>${tt('上一步', 'Back')}</button>`
            + `<button type="button" class="btn quiet" data-skip>${tt('跳过', 'Skip')}</button>`
            + `<button type="button" class="btn" data-next data-default>${tt('下一步', 'Next')}</button>`
            + `</div>`

        wireStyleControls(d, catalog, draft)
        d.querySelector('[data-cancel]').onclick = cancelWizard
        d.querySelector('[data-back]').onclick = () => renderPage1()
        d.querySelector('[data-skip]').onclick = () => {
            if (!draft.textEdited) draft.text = ''
            renderPage3()
        }
        press(d.querySelector('[data-next]'), async () => {
            if (!draft.textEdited) draft.text = await draftText()
            renderPage3()
        })
        refocus(d)
    }

    // ── Page 3: what it calls you, and who it is ─────────────────────────
    function renderPage3() {
        draft.page = 2
        d.innerHTML = `${stepBar(2)}<h5 id="dlg-title">${tt('人设', 'Persona')}</h5>`
            + `<label><span>${tt('怎么称呼你', 'What to call you')}</span><input class="field" data-owner autofocus value="${esc(draft.ownerName)}" placeholder="${tt('例如：Alex', 'e.g. Alex')}"></label>`
            + `<div class="bw-field-block"><div class="bw-ta-head"><label for="bw-text">${tt('它是谁', 'Who it is')}</label>`
            + `<button type="button" class="bw-link" data-regen>${tt('按选项重新生成', 'Reset from choices')}</button></div>`
            + `<textarea id="bw-text" class="field bw-ta-lg" rows="11" data-text>${esc(draft.text)}</textarea></div>`
            + `<div class="row bw-foot"><span class="res" role="status"></span>`
            + `<button type="button" class="btn quiet" data-cancel>${cancelLabel()}</button>`
            + `<button type="button" class="btn quiet bw-push" data-back>${tt('上一步', 'Back')}</button>`
            + `<button type="button" class="btn" data-finish data-default>${isOnboarding ? tt('开始聊天', 'Start chatting') : tt('创建', 'Create')}</button>`
            + `</div>`

        const ownerEl = d.querySelector('[data-owner]'), textEl = d.querySelector('[data-text]'), res = d.querySelector('.res')
        ownerEl.oninput = () => { draft.ownerName = ownerEl.value }
        textEl.oninput = () => {
            draft.text = textEl.value
            draft.textEdited = true
        }
        d.querySelector('[data-regen]').onclick = async () => {
            res.innerHTML = '<span class="spin"></span>'
            draft.text = await draftText()
            draft.textEdited = false
            textEl.value = draft.text
            res.innerHTML = ''
        }
        d.querySelector('[data-cancel]').onclick = cancelWizard
        d.querySelector('[data-back]').onclick = () => renderPage2()
        press(d.querySelector('[data-finish]'), () => submitWizard(res))
        refocus(d)
    }

    async function submitWizard(res) {
        const limit = quotaLimit(draft.limit)
        const wsPath = String(draft.workspacePath || '').trim()
        res.innerHTML = `<span class="spin"></span>${tt('正在保存…', 'Saving…')}`

        const newId = draft.id.trim(), name = draft.name.trim()
        const targetId = newId || (isOnboarding ? curId : slugifyId(name))
        const payload = {
            ...(isOnboarding
                ? { action: 'setup', id: curId, ...(targetId !== curId ? { new_id: targetId } : {}), ...(name ? { name } : {}), autostart: !!draft.autostart }
                : { action: 'new', id: targetId, name: name || targetId }),
            ...(draft.text.trim() ? { text: draft.text } : {}),
            ...(draft.ownerName.trim() ? { owner_name: draft.ownerName.trim() } : {}),
            ...(draft.modelId ? { model: draft.modelId } : {}),
            ...(limit != null ? { limit } : {}),
            ...(wsPath ? { workspace_path: wsPath } : {}),
        }

        const r = await post('/api/agent/identity', payload)
        if (!r.ok) {
            res.innerHTML = `<span class="c-failed">✕ ${esc(r.error || tt('保存失败', 'Could not save'))}</span>${r.fix ? `<small class="fix">${esc(r.fix)}</small>` : ''}`
            return
        }
        settled = true
        if (isOnboarding) {
            await post('/api/app/onboarded', {})
            closeDialog()
            if (app.modelHint) app.modelHint()
            if (targetId !== curId && app.switchIdentity) await app.switchIdentity(targetId)
            else {
                if (app.reloadIdentities) await app.reloadIdentities()
                if (app.openChat) await app.openChat('main')
            }
            if (app.focusComposer) app.focusComposer()
        } else {
            closeDialog()
            toast(tt(`已创建 ${payload.name}`, `Created ${payload.name}`))
            if (app.switchIdentity) await app.switchIdentity(targetId)
            else if (app.reloadIdentities) await app.reloadIdentities()
        }
    }

    if (draft.page === 1) renderPage2()
    else if (draft.page === 2) renderPage3()
    else renderPage1()
    return d
}
