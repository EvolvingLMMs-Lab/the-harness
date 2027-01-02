// Existing Ghost Bot Personality Editor (SOUL.md proactivity & style presets).
import { esc, tt, language } from './i18n.js'
import { get, post } from './api.js'
import { $$, dialog, closeDialog, refocus, press, steps, toast } from './ui.js'

const FALLBACK_CATALOG = {
    suggested_avatar: 'ghost-cyan',
    proactive_modes: [
        { id: 'active', proactive: 'on', label: { zh: '打开 · 主动', en: 'On · Proactive' }, hint: { zh: '主动打招呼、了解你，有发现主动汇报', en: 'Greets first, learns your goals, reports findings' } },
        { id: 'quiet', proactive: 'on', label: { zh: '打开 · 少打扰', en: 'On · Quiet' }, hint: { zh: '后台运行，只在出问题或需要确认时提醒', en: 'Runs quietly; speaks only on issues or when asked' } },
        { id: 'learn_only', proactive: 'learn_only', label: { zh: '仅学习', en: 'Learn only' }, hint: { zh: '后台观察并沉淀技能，不主动发消息', en: 'Observes and learns in background without messaging' } },
        { id: 'off', proactive: 'off', label: { zh: '关闭', en: 'Off' }, hint: { zh: '只在你找它时回复', en: 'Only responds when you message it' } },
    ],
    base_styles: [
        { id: 'default', label: { zh: '默认', en: 'Default' } },
        { id: 'professional', label: { zh: '专业', en: 'Professional' } },
        { id: 'friendly', label: { zh: '友好', en: 'Friendly' } },
        { id: 'candid', label: { zh: '直率', en: 'Candid' } },
        { id: 'efficient', label: { zh: '高效', en: 'Efficient' } },
        { id: 'cynical', label: { zh: '毒舌', en: 'Cynical' } },
    ],
    characteristics: [
        { id: 'warmth', label: { zh: '热情', en: 'Warmth' }, default: 'default', options: [{ id: 'less', label: { zh: '少', en: 'Less' } }, { id: 'default', label: { zh: '默认', en: 'Default' } }, { id: 'more', label: { zh: '多', en: 'More' } }] },
        { id: 'length', label: { zh: '回复长度', en: 'Response length' }, default: 'default', options: [{ id: 'less', label: { zh: '简短', en: 'Short' } }, { id: 'default', label: { zh: '默认', en: 'Default' } }, { id: 'more', label: { zh: '详细', en: 'Detailed' } }] },
        { id: 'pushback', label: { zh: '提出反对意见', en: 'Pushback' }, default: 'default', options: [{ id: 'less', label: { zh: '少', en: 'Less' } }, { id: 'default', label: { zh: '默认', en: 'Default' } }, { id: 'more', label: { zh: '多', en: 'More' } }] },
        { id: 'emoji', label: { zh: '表情符号', en: 'Emoji' }, default: 'less', options: [{ id: 'less', label: { zh: '少', en: 'Less' } }, { id: 'default', label: { zh: '默认', en: 'Default' } }, { id: 'more', label: { zh: '多', en: 'More' } }] },
    ],
    trait_tags: [
        { id: 'calm', label: { zh: '冷静', en: 'Calm' } },
        { id: 'rigorous', label: { zh: '严谨', en: 'Rigorous' } },
        { id: 'witty', label: { zh: '幽默', en: 'Witty' } },
        { id: 'gentle', label: { zh: '温柔', en: 'Gentle' } },
        { id: 'direct', label: { zh: '直爽', en: 'Direct' } },
        { id: 'reserved', label: { zh: '话少', en: 'Reserved' } },
        { id: 'tsundere', label: { zh: '傲娇', en: 'Tsundere' } },
        { id: 'sarcastic', label: { zh: '毒舌', en: 'Sarcastic' } },
        { id: 'thorough', label: { zh: '细致', en: 'Thorough' } },
        { id: 'curious', label: { zh: '爱追问', en: 'Curious' } },
    ],
    max_trait_tags: 5,
    defaults: {
        proactive_mode: 'active',
        base_style: 'default',
        characteristics: { warmth: 'default', length: 'default', pushback: 'default', emoji: 'less' },
        traits: [],
        owner_name: '',
    },
}

function lbl(obj) {
    if (!obj) return ''
    if (typeof obj === 'string') return obj
    return tt(obj.zh || obj.en || '', obj.en || obj.zh || '')
}

function renderStyleControlsHtml(catalog, draft) {
    const maxTags = catalog.max_trait_tags || 5
    return `<div class="bw-sec-h">${tt('自主运行', 'Autonomous mode')}</div>`
        + `<div class="bw-pro-grid" role="radiogroup" aria-label="${tt('自主运行', 'Autonomous mode')}">`
        + (catalog.proactive_modes || []).map((m) => {
            const on = draft.proactiveMode === m.id
            return `<button type="button" class="bw-pro-card${on ? ' on' : ''}" role="radio" aria-checked="${on}" data-pro="${esc(m.id)}"><b>${esc(lbl(m.label))}</b><small>${esc(lbl(m.hint))}</small></button>`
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

function wireStyleControls(d, catalog, draft, { onChange = null } = {}) {
    const maxTags = catalog.max_trait_tags || 5
    const notify = () => { if (onChange) onChange() }
    $$('[data-pro]', d).forEach((b) => {
        b.onclick = () => {
            draft.proactiveMode = b.dataset.pro
            $$('[data-pro]', d).forEach((x) => { const on = x === b; x.classList.toggle('on', on); x.setAttribute('aria-checked', on) })
            notify()
        }
    })
    $$('[data-style]', d).forEach((b) => {
        b.onclick = () => {
            draft.baseStyle = b.dataset.style
            $$('[data-style]', d).forEach((x) => { const on = x === b; x.classList.toggle('on', on); x.setAttribute('aria-checked', on) })
            notify()
        }
    })
    $$('[data-char]', d).forEach((b) => {
        b.onclick = () => {
            const k = b.dataset.char, v = b.dataset.val
            draft.characteristics[k] = v
            $$(`[data-char="${k}"]`, d).forEach((x) => { const on = x === b; x.classList.toggle('on', on); x.setAttribute('aria-checked', on) })
            notify()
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
            notify()
        }
    })
}

// Existing Ghost Bot Personality Editor (reuses the same Proactivity & Style controls).
// - When standard generated lines (or empty/mixed SOUL.md) are detected, edits directly
//   with all choices pre-selected and preserves any extra custom lines verbatim.
// - When SOUL.md has custom content with no standard lines, presents a safe gate with raw
//   edit or a double-checked Normalize flow (Options -> Before/After review + explicit confirm).
export async function openPersonalityEditor(app, {
    identityId = null,
    identityName = '',
    existingDialog = null,
    onSaved = null,
    onOpenRaw = null,
} = {}) {
    const id = identityId || (app && app.identity && app.identity.id) || 'default'
    const [catalogRaw, inspectRes] = await Promise.all([
        get('/api/agent/presets'),
        post('/api/agent/presets', { action: 'inspect', identity: id, lang: language() }),
    ])
    if (!inspectRes || !inspectRes.ok || !inspectRes.data) {
        const msg = (inspectRes && inspectRes.error) || tt('无法读取人设信息', 'Could not inspect SOUL.md')
        toast(msg)
        return null
    }
    const catalog = (catalogRaw && catalogRaw.proactive_modes) ? catalogRaw : FALLBACK_CATALOG
    const inspected = inspectRes.data
    const displayName = identityName || inspected.name || id
    const spec = inspected.spec || catalog.defaults || FALLBACK_CATALOG.defaults
    const soulLang = (inspected.status === 'standard' || inspected.status === 'mixed')
        ? (inspected.lang || language())
        : language()
    const synthName = (inspected.status === 'standard' || inspected.status === 'mixed')
        ? (inspected.detected_name || '')
        : (displayName && displayName !== 'default' ? displayName : '')

    const draft = {
        proactiveMode: spec.proactive_mode || 'active',
        baseStyle: spec.base_style || 'default',
        characteristics: {
            warmth: 'default',
            length: 'default',
            pushback: 'default',
            emoji: 'default',
            ...(spec.characteristics || {}),
        },
        traits: Array.isArray(spec.traits) ? [...spec.traits] : [],
        customText: inspected.custom_text || '',
        customCount: Array.isArray(inspected.custom_lines) ? inspected.custom_lines.length : 0,
        soul: '',
        soulEditedManually: false,
        keepCustomOnNormalize: false,
        confirmAck: false,
    }

    const d = existingDialog || dialog('', { cls: 'bw-dlg' })
    d.classList.add('bw-dlg')

    const currentSpec = () => ({
        proactive_mode: draft.proactiveMode,
        base_style: draft.baseStyle,
        characteristics: { ...draft.characteristics },
        traits: [...draft.traits],
    })

    async function synthesize({ includeCustom = false } = {}) {
        const r = await post('/api/agent/presets', {
            action: 'synthesize',
            name: synthName,
            lang: soulLang,
            spec: currentSpec(),
            ...(includeCustom && draft.customText ? { custom_text: draft.customText } : {}),
        })
        if (r.ok && r.data && typeof r.data.soul === 'string') return r.data.soul
        return ''
    }

    async function applySave(res, { normalize = false, keepCustom = true, confirmOverwrite = false, explicitSoul = null } = {}) {
        res.innerHTML = `<span class="spin"></span>${tt('正在保存…', 'Saving…')}`
        const payload = {
            action: 'apply',
            identity: id,
            spec: currentSpec(),
            lang: soulLang,
            normalize: !!normalize,
            keep_custom: !!keepCustom,
            confirm_overwrite: !!confirmOverwrite,
            ...(typeof explicitSoul === 'string' ? { soul: explicitSoul } : {}),
        }
        const r = await post('/api/agent/presets', payload)
        if (!r.ok) {
            res.innerHTML = `<span class="c-failed">✕ ${esc(r.error || tt('保存失败', 'Could not save'))}</span>${r.fix ? `<small class="fix">${esc(r.fix)}</small>` : ''}`
            return
        }
        closeDialog()
        toast(normalize ? tt('已标准化 SOUL.md', 'Normalized SOUL.md') : tt('已保存', 'Saved'))
        if (onSaved) await onSaved(r.data)
    }

    function renderCustomGate() {
        const preview = inspected.body_text || inspected.raw_text || ''
        d.innerHTML = `<h5 id="dlg-title">${tt('性格与主动性', 'Proactivity & style')} · ${esc(displayName)}</h5>`
            + `<div class="bw-status is-custom"><span>${tt('自定义 SOUL.md · 未检测到标准选项', 'Custom SOUL.md · standard options not detected')}</span></div>`
            + `<div class="bw-field-block"><label>${tt('当前 SOUL.md', 'Current SOUL.md')}</label>`
            + `<pre class="bw-pre" data-current-soul>${esc(preview)}</pre></div>`
            + `<div class="row bw-foot"><span class="res" role="status"></span>`
            + `<button type="button" class="btn quiet" data-cancel>${tt('取消', 'Cancel')}</button>`
            + (onOpenRaw ? `<button type="button" class="btn quiet bw-push" data-open-raw>${tt('编辑 SOUL.md', 'Edit SOUL.md')}</button>` : '')
            + `<button type="button" class="btn${onOpenRaw ? '' : ' bw-push'}" data-start-normalize data-default>${tt('标准化…', 'Normalize…')}</button>`
            + `</div>`

        d.querySelector('[data-cancel]').onclick = closeDialog
        const rawBtn = d.querySelector('[data-open-raw]')
        if (rawBtn) {
            rawBtn.onclick = () => {
                closeDialog()
                onOpenRaw()
            }
        }
        d.querySelector('[data-start-normalize]').onclick = () => {
            draft.keepCustomOnNormalize = false
            draft.confirmAck = false
            draft.soulEditedManually = false
            renderOptions({ normalizing: true })
        }
        refocus(d)
    }

    function renderOptions({ normalizing = false } = {}) {
        const normSteps = [tt('选择选项', 'Options'), tt('确认替换', 'Confirm')]
        const statusHtml = normalizing
            ? ''
            : inspected.status === 'empty'
                ? `<div class="bw-status"><span>${tt('SOUL.md · 空', 'SOUL.md · empty')}</span></div>`
                : inspected.status === 'mixed'
                    ? `<div class="bw-status"><span>${tt(`已识别标准选项 · 保留 ${draft.customCount} 行自定义内容`, `Standard options · ${draft.customCount} custom line${draft.customCount === 1 ? '' : 's'} kept`)}</span><button type="button" class="bw-link" data-start-normalize>${tt('标准化…', 'Normalize…')}</button></div>`
                    : `<div class="bw-status is-ok"><span>${tt('已识别标准选项', 'Standard options')}</span></div>`

        d.innerHTML = (normalizing ? steps(normSteps, 0) : '')
            + `<h5 id="dlg-title">${normalizing ? tt('标准化 SOUL.md', 'Normalize SOUL.md') : tt('性格与主动性', 'Proactivity & style')} · ${esc(displayName)}</h5>`
            + statusHtml
            + renderStyleControlsHtml(catalog, draft)
            + `<div class="row bw-foot"><span class="res" role="status"></span>`
            + `<button type="button" class="btn quiet" data-cancel>${tt('取消', 'Cancel')}</button>`
            + (normalizing
                ? `<button type="button" class="btn quiet bw-push" data-back>${tt('上一步', 'Back')}</button>`
                  + `<button type="button" class="btn" data-review data-default>${tt('预览替换', 'Review changes')}</button>`
                : `<button type="button" class="btn quiet bw-push" data-preview>${tt('预览 SOUL.md', 'Preview SOUL.md')}</button>`
                  + `<button type="button" class="btn" data-save data-default>${tt('保存', 'Save')}</button>`)
            + `</div>`

        const res = d.querySelector('.res')
        wireStyleControls(d, catalog, draft, { onChange: () => { draft.soulEditedManually = false } })
        d.querySelector('[data-cancel]').onclick = closeDialog

        if (normalizing) {
            d.querySelector('[data-back]').onclick = () => {
                if (inspected.status === 'custom') renderCustomGate()
                else renderOptions({ normalizing: false })
            }
            press(d.querySelector('[data-review]'), async () => {
                draft.confirmAck = false
                draft.soul = await synthesize({ includeCustom: draft.keepCustomOnNormalize })
                draft.soulEditedManually = false
                renderNormalizeConfirm()
            })
        } else {
            const normBtn = d.querySelector('[data-start-normalize]')
            if (normBtn) {
                normBtn.onclick = () => {
                    draft.keepCustomOnNormalize = false
                    draft.confirmAck = false
                    draft.soulEditedManually = false
                    renderOptions({ normalizing: true })
                }
            }
            press(d.querySelector('[data-preview]'), async () => {
                if (!draft.soulEditedManually) {
                    draft.soul = await synthesize({ includeCustom: inspected.status === 'mixed' })
                }
                renderPreview()
            })
            press(d.querySelector('[data-save]'), () => applySave(res, {
                normalize: false,
                keepCustom: true,
                explicitSoul: draft.soulEditedManually ? draft.soul : null,
            }))
        }
        refocus(d)
    }

    function renderPreview() {
        d.innerHTML = `<h5 id="dlg-title">${tt('预览 SOUL.md', 'Preview SOUL.md')} · ${esc(displayName)}</h5>`
            + `<div class="bw-field-block"><div class="bw-ta-head"><label for="bw-ed-soul">SOUL.md</label>`
            + `<button type="button" class="bw-link" data-regen>${tt('按选项重新生成', 'Reset from choices')}</button></div>`
            + `<textarea id="bw-ed-soul" class="field bw-ta-lg" rows="10" data-soul>${esc(draft.soul)}</textarea></div>`
            + `<div class="row bw-foot"><span class="res" role="status"></span>`
            + `<button type="button" class="btn quiet" data-cancel>${tt('取消', 'Cancel')}</button>`
            + `<button type="button" class="btn quiet bw-push" data-back>${tt('上一步', 'Back')}</button>`
            + `<button type="button" class="btn" data-save data-default>${tt('保存', 'Save')}</button>`
            + `</div>`

        const res = d.querySelector('.res')
        const soulEl = d.querySelector('[data-soul]')
        soulEl.oninput = () => {
            draft.soul = soulEl.value
            draft.soulEditedManually = true
        }
        d.querySelector('[data-regen]').onclick = async () => {
            res.innerHTML = '<span class="spin"></span>'
            draft.soul = await synthesize({ includeCustom: inspected.status === 'mixed' })
            draft.soulEditedManually = false
            soulEl.value = draft.soul
            res.innerHTML = ''
        }
        d.querySelector('[data-cancel]').onclick = closeDialog
        d.querySelector('[data-back]').onclick = () => renderOptions({ normalizing: false })
        press(d.querySelector('[data-save]'), () => applySave(res, {
            normalize: false,
            keepCustom: true,
            explicitSoul: draft.soul,
        }))
        refocus(d)
    }

    function renderNormalizeConfirm() {
        const normSteps = [tt('选择选项', 'Options'), tt('确认替换', 'Confirm')]
        const currentBody = inspected.body_text || inspected.raw_text || ''
        const warnText = draft.keepCustomOnNormalize
            ? tt('将在现有自定义内容上方写入标准选项，确认后立即替换 SOUL.md。', 'Standard options will be added above your custom lines and replace SOUL.md.')
            : tt('替换 SOUL.md 将覆盖下方自定义内容，且无法撤销。', 'Replacing SOUL.md overwrites the custom lines below and cannot be undone.')
        d.innerHTML = steps(normSteps, 1)
            + `<h5 id="dlg-title">${tt('确认标准化', 'Confirm normalization')} · ${esc(displayName)}</h5>`
            + `<p class="bw-warn" role="note" data-norm-warn>${esc(warnText)}</p>`
            + `<div class="bw-field-block"><label>${tt('当前 SOUL.md', 'Current SOUL.md')}</label>`
            + `<pre class="bw-pre bw-pre-old" data-before-soul>${esc(currentBody)}</pre></div>`
            + (draft.customText
                ? `<label class="check bw-keep-custom"><input type="checkbox" data-norm-keep${draft.keepCustomOnNormalize ? ' checked' : ''}><span>${tt('在下方保留原自定义内容', 'Keep previous custom lines below')}</span></label>`
                : '')
            + `<div class="bw-field-block"><div class="bw-ta-head"><label for="bw-norm-soul">${tt('标准化后的 SOUL.md', 'Normalized SOUL.md')}</label>`
            + `<button type="button" class="bw-link" data-norm-reset>${tt('按选项重新生成', 'Reset from choices')}</button></div>`
            + `<textarea id="bw-norm-soul" class="field bw-ta-md" rows="7" data-norm-soul>${esc(draft.soul)}</textarea></div>`
            + `<label class="check bw-confirm-chk"><input type="checkbox" data-norm-ack${draft.confirmAck ? ' checked' : ''}><span>${tt('确认替换当前 SOUL.md', 'Confirm replacing current SOUL.md')}</span></label>`
            + `<div class="row bw-foot"><span class="res" role="status"></span>`
            + `<button type="button" class="btn quiet" data-cancel>${tt('取消', 'Cancel')}</button>`
            + `<button type="button" class="btn quiet bw-push" data-back>${tt('上一步', 'Back')}</button>`
            + `<button type="button" class="btn danger" data-confirm-replace data-default${draft.confirmAck ? '' : ' disabled'}>${tt('替换 SOUL.md', 'Replace SOUL.md')}</button>`
            + `</div>`

        const res = d.querySelector('.res')
        const soulEl = d.querySelector('[data-norm-soul]')
        const keepEl = d.querySelector('[data-norm-keep]')
        const ackEl = d.querySelector('[data-norm-ack]')
        const warnEl = d.querySelector('[data-norm-warn]')
        const replaceBtn = d.querySelector('[data-confirm-replace]')

        const syncConfirmState = () => {
            replaceBtn.disabled = !draft.confirmAck
            if (draft.confirmAck) replaceBtn.removeAttribute('disabled')
            else replaceBtn.setAttribute('disabled', '')
        }
        soulEl.oninput = () => {
            draft.soul = soulEl.value
            draft.soulEditedManually = true
        }
        if (keepEl) {
            keepEl.onchange = async () => {
                draft.keepCustomOnNormalize = !!keepEl.checked
                draft.soul = await synthesize({ includeCustom: draft.keepCustomOnNormalize })
                draft.soulEditedManually = false
                soulEl.value = draft.soul
                if (warnEl) {
                    warnEl.textContent = draft.keepCustomOnNormalize
                        ? tt('将在现有自定义内容上方写入标准选项，确认后立即替换 SOUL.md。', 'Standard options will be added above your custom lines and replace SOUL.md.')
                        : tt('替换 SOUL.md 将覆盖下方自定义内容，且无法撤销。', 'Replacing SOUL.md overwrites the custom lines below and cannot be undone.')
                }
            }
        }
        d.querySelector('[data-norm-reset]').onclick = async () => {
            res.innerHTML = '<span class="spin"></span>'
            draft.soul = await synthesize({ includeCustom: draft.keepCustomOnNormalize })
            draft.soulEditedManually = false
            soulEl.value = draft.soul
            res.innerHTML = ''
        }
        ackEl.onchange = () => {
            draft.confirmAck = !!ackEl.checked
            syncConfirmState()
        }
        d.querySelector('[data-cancel]').onclick = closeDialog
        d.querySelector('[data-back]').onclick = () => renderOptions({ normalizing: true })
        press(replaceBtn, () => {
            if (!draft.confirmAck) return
            return applySave(res, {
                normalize: true,
                keepCustom: draft.keepCustomOnNormalize,
                confirmOverwrite: true,
                explicitSoul: draft.soul,
            })
        })
        syncConfirmState()
        refocus(d)
    }

    if (inspected.status === 'custom') renderCustomGate()
    else renderOptions({ normalizing: false })
    return d
}
