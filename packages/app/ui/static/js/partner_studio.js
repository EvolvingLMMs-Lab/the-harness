import { Face } from './partner_face.js'
import { birthFace, dressing, faceModel, faceOf, initialFace, newId, portraitPng, switchFace, validUpload } from './partner_recipe.js'
import { esc, tt } from './i18n.js'
import { post, agent } from './api.js'
import { closeDialog, ic, menu, refocus, toast } from './ui.js'
import { avatarPayload, avatarUrl, currentPortraitUrl, imageFileToPngDataUrl } from './avatars.js'
import * as models from './models.js'

const nameOf = item => tt(item.zh, item.en)
const label = (action, title, extra = '') =>
    `<button type="button" class="btn quiet" data-ps="${action}" ${extra}>${title}</button>`
const uploadInput = '<input type="file" hidden accept="image/png,image/jpeg,image/webp" data-ps-upload>'
const palette = ['#242533','#53443f','#a77052','#eda868','#ffe3b5','#f9f3df','#ffc7c8','#d85558','#ac5373','#714478','#aa8cdf','#4b61af','#649cde','#9ec8f0','#429e9a','#9ab26f']
// The name the look is drawn from: a plan may call its model "default", and is then known by the plan.
const modelName = m => faceModel([m?.model, m?.model_name, m?.name, models.isAgent(m) && m.provider])
const uploadError = () => tt('请选择 8 MB 以内的 PNG、JPEG 或 WebP', 'Choose a PNG, JPEG or WebP up to 8 MB')
const randomize = (face, model) => model === undefined
    ? Face.random(face, crypto.randomUUID())
    : { ...initialFace(model), birthSeed: face.birthSeed }
const sources = new Map()

// Inputs and actions belong to this mount, including after an identity switch.
// A draft becomes visible elsewhere only after the host confirms its write.
function editor(host, state, { title, onChange, onBack, onSave, existingId = '' }) {
    const view = document.createElement('section')
    view.className = 'ps-studio'
    const $ = selector => view.querySelector(selector)
    let pending = false, ticket = 0
    const active = () => host.contains(view)
    const refresh = (face, upload = '') => {
        ++ticket
        state.face = face
        state.currentPortrait = ''
        state.upload = upload
        state.manual = true
        onChange?.()
        draw()
    }
    const draw = () => {
        const { tab, face, upload, filter } = state
        const colors = Face.colors(face, tab)
        const tintedEyes = tab === 'eyes' && (face.colors['eyes.left'] || face.colors['eyes.right'])
        const color = colors.find(v => v.id === state.channel) || colors[0]
        const scroll = $('.ps-options')?.scrollTop || 0
        const current = document.activeElement
        const focus = current && view.contains(current) ? [...view.querySelectorAll('button')].indexOf(current) : -1
        const tabsLeft = $('.ps-controls nav')?.scrollLeft || 0
        const opts = Face.options(face, tab)
            .filter(v => tab !== 'hair' || !filter || v.family === filter)
        const group = (what, rows, value) => rows.map(v =>
            label(what, esc(nameOf(v)), `data-value="${esc(v.id)}" aria-pressed="${v.id === value}"`)).join('')
        const liveId = !state.manual && state.currentPortrait && existingId
        const src = (liveId && ($('.ps-preview img[data-iris-id]')?.src || state.currentPortrait))
            || upload || Face.url(face, 384, document.documentElement.dataset.theme === 'dark')
        view.innerHTML = `<header><strong>${esc(title)}</strong>
            ${label('back', existingId ? tt('还原','Revert') : tt('返回','Back'), existingId ? (state.manual ? '' : 'disabled') : 'data-cancel')}
            ${existingId ? label('give', tt('送出','Give'), state.manual ? '' : 'disabled') : ''}
            <button class="btn" type="button" data-ps="save" ${existingId && !state.manual ? 'disabled' : ''}>${existingId ? tt('保存','Save') : tt('完成','Done')}</button>
            </header>
            <div class="ps-columns">
              <div class="ps-preview">
                <img src="${esc(src)}" ${liveId ? `data-iris-id="${esc(liveId)}"` : ''} alt="${tt('当前形象','Current look')}">
                <div>${label('random',tt('随机形象','Randomize'))} ${label('upload',tt('上传','Upload'))}${uploadInput}</div>
                <div class="ps-status" role="status">${liveId ? tt('当前佩戴形象', 'Mounted appearance') : ''}</div>
              </div>
              <div class="ps-controls">
                <nav>${group('tab', Face.tabs, tab)}</nav>
                ${tab !== 'hair' ? '' : `<nav class="ps-filter">${group('filter', [
                    {id:'',zh:'全部',en:'All'}, {id:'long',zh:'长发',en:'Long'},
                    {id:'short',zh:'短发',en:'Short'}, {id:'tied',zh:'扎发',en:'Tied'},
                ],filter)}</nav>`}
                <div class="ps-options" data-tab="${tab}">${opts.map((item, index) =>
                    `<button type="button" data-ps="pick" data-value="${esc(item.id)}" aria-pressed="${!upload && !liveId && !tintedEyes && item.selected}">
                     <span><img alt="" data-index="${index}"></span><small>${esc(nameOf(item))}</small></button>`).join('')}</div>
                ${!color ? '' : `<div class="ps-colors">
                  <nav>${colors.map(c => label('channel', `<i style="background:${c.value}"></i>${esc(nameOf(c))}`,
                    `data-value="${esc(c.id)}" aria-pressed="${c.id === color.id}"`)).join('')}</nav>
                  <div class="ps-inks">${palette.map(hex => label('color','',`title="${hex}" aria-label="${hex}" data-value="${hex}" style="background:${hex}" aria-pressed="${!liveId && !upload && hex === color.value}"`)).join('')}
                    <input type="color" value="${color.value}" aria-label="${tt('自定义颜色','Custom color')}">
                  </div></div>`}
              </div>
            </div>`
        if (focus >= 0) view.querySelectorAll('button')[focus]?.focus({ preventScroll: true })
        $('.ps-options').scrollTop = scroll
        $('.ps-controls nav').scrollLeft = tabsLeft
        const channel = $('.ps-colors [aria-pressed=true]')
        if (channel) channel.parentElement.scrollLeft = channel.offsetLeft - channel.parentElement.offsetLeft - 20
        // Yield during large accessory sheets. Detached tiles cannot update the next tab.
        const images = [...view.querySelectorAll('[data-index]')]
        const paint = () => {
            if (!images[0]?.isConnected) return
            const start = performance.now()
            do {
                const img = images.shift()
                const item = opts[Number(img.dataset.index)]
                const candidate = item.selected && !tintedEyes ? face : Face.pick(face, tab, item.id)
                img.src = Face.url(candidate, 132, document.documentElement.dataset.theme === 'dark')
            } while (images.length && performance.now() - start < 9)
            if (images.length) requestAnimationFrame(paint)
        }
        requestAnimationFrame(paint)
        const tint = value => refresh(Face.tint(face, tab, color.id, value))
        if (color) $('input[type=color]').onchange = e => tint(e.target.value)
        $('[data-ps-upload]').onchange = async e => {
            const file = e.target.files[0]
            if (!file) return
            const id = ++ticket
            try {
                if (!validUpload(file)) throw new Error(uploadError())
                const png = await imageFileToPngDataUrl(file, 512)
                if (active() && id === ticket && !pending) refresh(face, png)
            } catch (err) { if (active() && id === ticket) $('.ps-status').textContent = err.message }
        }
        view.onclick = async e => {
            const button = e.target.closest('[data-ps]')
            if (!button || pending) return
            const { ps, value } = button.dataset
            if (ps === 'back') return onBack()
            if (ps === 'save' || ps === 'give') {
                if (existingId && !state.manual) return
                pending = true
                view.inert = true
                ++ticket
                $('.ps-status').textContent = ps === 'give' ? tt('送出中…', 'Giving…') : tt('保存中…', 'Saving…')
                try {
                    const status = await onSave(ps === 'save')
                    if (active()) {
                        if (existingId) draw()
                        $('.ps-status').textContent = status || tt('已保存', 'Saved')
                    }
                } catch (err) {
                    if (active()) $('.ps-status').textContent = err.message || tt('保存失败，请重试','Could not save. Try again')
                } finally {
                    pending = false
                    view.inert = false
                }
                return
            }
            if (ps === 'random') return refresh(randomize(face))
            if (ps === 'upload') return $('[data-ps-upload]').click()
            if (ps === 'pick') {
                if (tab !== 'decor' && face[tab] === value && !tintedEyes) {
                    if (upload || liveId) refresh(face)
                    return
                }
                const picked = Face.pick(face, tab, value)
                const channels = Face.colors(picked, tab)
                state.channel = channels.find(c => !colors.some(o => o.id === c.id))?.id
                    || channels.find(c => c.id === state.channel)?.id || channels[0]?.id || ''
                return refresh(picked)
            }
            if (ps === 'color') return tint(value)
            if (ps === 'tab' || ps === 'filter') $('.ps-options').scrollTop = 0
            if (ps === 'tab') {
                state.filter = ''
                if (![tab, value].every(t => t === 'hair' || t === 'bangs')) state.channel = ''
            }
            if (['tab', 'filter', 'channel'].includes(ps)) state[ps] = value
            draw()
        }
    }
    host.replaceChildren(view)
    draw()
}

const fresh = (face, upload = '') => ({ face, upload, tab:'hair', channel:'', filter:'', manual:false })

// What is given to a partner by the edits, as the host takes it. What covers its look, a picture or an
// outfit that is `shown`, goes off when another look is put on.
export function outfitChange(state) {
    if (state.upload) return {}
    const change = dressing(state.was, state.face, state.accessories)
    const covering = state.accessories.filter(one => one.picture || state.shown && one.asset).map(one => one.name)
    return { accessories: { ...change, take_off: [...new Set([...change.take_off, ...covering])] } }
}

// What became of it, in the words of the page.
export function outfitStatus(result, wear) {
    if (result?.waits) return wear ? tt('已保存，待更换', 'Saved. Change pending') : tt('待送出', 'Pending')
    if (result?.refused?.length) return result.refused.some(one => one.program === 'wear') ? tt('已送到，未戴上', 'Given, not worn') : tt('未摘下', 'Not taken off')
    return wear ? tt('已保存', 'Saved') : tt('已送到', 'Given')
}

export async function mountAppearance(app, host) {
    const { identity } = app
    if (!identity?.id) return
    const { id } = identity
    const keyOf = accessories => id + '/' + JSON.stringify(accessories || null)
    // What the partner wears now. A picture has no parts to choose, so what is under it is offered.
    const worn = async row => {
        const accessories = Array.isArray(row.accessories) ? row.accessories : null
        const state = fresh(accessories ? faceOf(accessories) : birthFace(id))
        const currentPortrait = await currentPortraitUrl(row, 384)
        return Object.assign(state, { was: state.face, accessories: accessories || [], currentPortrait: currentPortrait || avatarUrl(row), shown: !!currentPortrait })
    }
    let key = keyOf(identity.accessories)
    const loading = document.createElement('span')
    loading.textContent = tt('加载中…', 'Loading…')
    host.replaceChildren(loading)
    const state = structuredClone(sources.get(key)) || await worn(identity)
    if (!host.contains(loading) || app.identity?.id !== id) return
    editor(host, state, {
        title: identity.name || id,
        existingId: id,
        onChange: () => sources.set(key, structuredClone(state)),
        onBack: () => {
            sources.delete(key)
            return mountAppearance(app, host)
        },
        onSave: async wear => {
            const png = state.upload || (wear ? await portraitPng(state.face) : '')
            if (png && !png.startsWith('data:image/png;base64,')) throw new Error(tt('请重新选图', 'Choose another image'))
            const change = outfitChange(state)
            const result = await post('/api/app/avatar', {
                identity: id, wear, ...change, ...(png ? avatarPayload({ upload: state.upload, recipe: png }) : {}),
            })
            if (!result.ok) throw new Error(result.error || tt('保存失败，请重试', 'Save failed. Try again'))
            sources.delete(key)
            key = keyOf(result.data?.accessories)
            // While its world is stopped the page shows what is to be worn then.
            if (result.data?.waits && wear) {
                const { take_off, wear: on } = change.accessories || { take_off: state.accessories.filter(one => one.picture).map(one => one.name), wear: [{ name: 'picture', picture: true }] }
                Object.assign(state, { manual: false, currentPortrait: '', shown: false, was: state.face, accessories: [...state.accessories.filter(one => !take_off.includes(one.name)), ...on] })
            } else Object.assign(state, await worn({ ...identity, ...result.data, id }))
            await app.reloadIdentities?.()
            app.refreshShell?.()
            return outfitStatus(result.data, wear)
        },
    })
}


export function mountNewPartner(app, d, {
    initial, allModels, llm, defaultModelLabel, onAddProvider, reopen,
}) {
    const $ = selector => d.querySelector(selector)
    const model = () => draft.modelId
        ? allModels.find(m => m.id === draft.modelId) || { id: draft.modelId }
        : models.resolveDefaultEntry(allModels, { llm })
    const draft = {
        name: initial.name || '', modelId: initial.modelId || '', text: initial.text || '',
        folder: initial.folder || '',
    }
    let state = initial.appearance || fresh(initialFace(modelName(model())))
    state.face = switchFace(state.face, modelName(model()), state.manual)
    let busy = false, created = '', targetId = '', revision = 0
    const capture = () => ({ ...draft, appearance: state })
    const finish = async () => {
        if (d.isConnected) closeDialog()
        toast(tt(`已创建 ${draft.name.trim()}`, `Created ${draft.name.trim()}`))
        if (app.shell?.page === 'messages') {
            await app.reloadIdentities()
            app.shell.openDirect(created)
        } else if (app.switchIdentity) await app.switchIdentity(created)
        else await app.reloadIdentities?.()
    }
    const submit = async () => {
        if (busy || !d.isConnected) return
        if (!draft.name.trim()) return $('[data-name]').focus()
        const result = $('.ps-status')
        ++revision
        busy = true
        d.inert = true
        result.textContent = tt('正在保存…', 'Saving…')
        try {
            if (!created) {
                targetId ||= newId(draft.name, app.identities || [])
                const png = state.upload || await portraitPng(state.face)
                if (!d.isConnected) return
                const response = await post('/api/agent/identity', {
                    action: 'new', id: targetId, name: draft.name.trim(),
                    ...avatarPayload({ upload: state.upload, recipe: png }),
                    ...(draft.modelId ? { model: draft.modelId } : {}),
                    ...(draft.text.trim() ? { text: draft.text.trim() } : {}),
                })
                if (!response.ok) throw new Error([response.error, response.fix].filter(Boolean).join(' '))
                created = targetId
            }
            if (draft.folder) {
                const linked = await agent.connect(created, { folder: draft.folder })
                if (!linked.ok) throw new Error([linked.error, linked.fix].filter(Boolean).join(' '))
            }
            if (d.isConnected) await finish()
            else await app.reloadIdentities?.()
        } catch (err) {
            if (!d.isConnected) return toast(err.message)
            if (created) {
                $('.ps-body').inert = true
                result.textContent = tt('伙伴已创建，工作区未连接。', 'Partner created. Workspace not connected. ') + err.message
                $('[data-create]').textContent = tt('重试连接','Retry')
                $('[data-cancel]').textContent = tt('跳过','Skip')
            } else result.textContent = err.message || tt('创建失败，请重试','Could not create. Try again')
        } finally {
            busy = false
            d.inert = false
        }
    }
    let miniChoice = ''
    const render = (show = false) => {
        const colors = Face.tabs.filter(t => t.id !== 'bangs')
            .flatMap(t => Face.colors(state.face, t.id).map(v => ({ ...v, tab: t.id })))
        const color = colors.find(c => c.tab + '.' + c.id === miniChoice) || colors[0]
        ++revision
        const m = model()
        d.classList.remove('bw-dlg', 'ps-wide')
        d.classList.add('ps-card')
        d.setAttribute('aria-label', tt('新建伙伴', 'New partner'))
        d.innerHTML = `<h5><span>${tt('新建伙伴','New partner')}</span>${ic('moreVert', tt('更多', 'More'), { attrs: 'data-ps="more"' })}</h5>
          <div class="ps-body">
            <div class="ps-name">
              <button type="button" data-portrait aria-label="${tt('更换头像','Change avatar')}" aria-expanded="false">
                <img alt="" src="${esc(state.upload || Face.url(state.face, 132, document.documentElement.dataset.theme === 'dark'))}">
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M3 7h4l2-3h6l2 3h4v13H3z"/><circle cx="12" cy="13" r="4"/></svg>
              </button>
              <div class="ps-pop" hidden>
                <div class="ps-mini">${label('free',tt('随机形象','Shuffle'))}
                  <img alt="" src="${esc(state.upload || Face.url(state.face, 180, document.documentElement.dataset.theme === 'dark'))}">${label('done',tt('完成','Done'))}</div>
                ${!state.upload && color ? `<nav>${colors.map(v => label('mini', esc(nameOf(v)),
                    `data-value="${v.tab}.${v.id}" aria-pressed="${v===color}"`)).join('')}</nav>
                  <div class="ps-inks">${palette.map(hex => label('tint','',`data-value="${hex}" aria-label="${hex}" style="background:${hex}"`)).join('')}
                  <input type="color" value="${color.value}" aria-label="${tt('自定义颜色','Custom color')}"></div>` : ''}
                <footer>${label('upload',tt('上传','Upload'))}${label('random',tt('生成','Generate'))}${label('edit',tt('装扮','Customize'))}${uploadInput}</footer>
              </div>
              <input class="field" data-name maxlength="80" value="${esc(draft.name)}" aria-label="${tt('名字','Name')}" placeholder="${tt('伙伴的名字','Partner name')}">
            </div>
            <label><span>${tt('模型','Model')}</span>${models.modelTriggerHtml({
                label: draft.modelId ? (models.modelLabel(m) || draft.modelId) : tt(`跟随默认 · ${defaultModelLabel}`, `Default · ${defaultModelLabel}`),
                attrs: `data-model data-value="${esc(draft.modelId)}"`,
            })}</label>
            <label class="ps-text"><span>${tt('人设','Persona')}</span>
              <textarea class="field" rows="3" data-text placeholder="${tt('可选','Optional')}">${esc(draft.text)}</textarea></label>
            <div class="ps-workspace"><span>${tt('工作区','Workspace')}</span>${label('folder', esc(draft.folder || tt('选择文件夹…','Choose folder…')))}
              ${draft.folder ? ic('close', tt('清除','Clear'), { attrs: 'data-ps="unlink"' }) : ''}
            </div>
          </div>
          <div class="ps-status" role="status"></div>
          <div class="ps-foot">
            ${label('cancel', tt('取消','Cancel'), 'data-cancel')}
            <button type="button" class="btn" data-create ${draft.name.trim() ? '' : 'disabled'}>${tt('创建','Create')}</button>
          </div>`
        const pop = $('.ps-pop')
        const toggle = open => {
            pop.hidden = !open
            if (open) {
                const trigger = $('[data-portrait]').getBoundingClientRect()
                const bounds = d.getBoundingClientRect()
                const h = pop.getBoundingClientRect().height
                const top = Math.max(bounds.top + 6, Math.min(trigger.bottom + 6, bounds.bottom - h - 6))
                pop.style.top = (top - trigger.top) + 'px'
                pop.querySelector('[aria-pressed=true]')?.scrollIntoView({block:'nearest', inline:'nearest'})
            }
            $('[data-portrait]').setAttribute('aria-expanded', String(open))
        }
        if (show) {
            toggle(true)
            pop.querySelector('[data-ps=done]').focus({ preventScroll: true })
        } else $('[data-name]').focus({ preventScroll: true })
        const tint = value => {
            state.face = Face.tint(state.face, color.tab, color.id, value)
            state.manual = true
            render(true)
        }
        if (pop.querySelector('input[type=color]')) pop.querySelector('input[type=color]').onchange = e => tint(e.target.value)
        $('[data-name]').oninput = e => {
            draft.name = e.target.value
            targetId = ''
            $('[data-create]').disabled = !draft.name.trim()
        }
        $('[data-text]').oninput = e => { draft.text = e.target.value }
        $('[data-ps-upload]').onchange = async e => {
            const file = e.target.files[0]
            if (!file) return
            const id = ++revision
            try {
                if (!validUpload(file)) throw new Error(uploadError())
                const png = await imageFileToPngDataUrl(file, 512)
                if (d.isConnected && id === revision) {
                    state.upload = png
                    state.manual = true
                    render()
                }
            } catch (err) {
                if (d.isConnected && id === revision) $('.ps-status').textContent = err.message
            }
        }
        const modelBtn = $('[data-model]')
        modelBtn.onclick = () => models.openModelPicker(modelBtn, {
            modelsList: allModels, selectedId: draft.modelId, defaultId: llm.id || '',
            defaultLabel: defaultModelLabel, allowDefault: true,
            onCatalogModels: list => { allModels = list },
            onBrowseMore: (provider, source, current) => models.more(provider, source, {
                current, onCancel: () => reopen(capture()),
                then: kept => reopen({ ...capture(), modelId: kept?.id || draft.modelId }),
            }),
            onAddProvider: () => onAddProvider?.(capture()),
            onSelect: (chosen, updated) => {
                if (Array.isArray(updated)) allModels = updated
                draft.modelId = chosen?.id || ''
                state.face = switchFace(state.face, modelName(model()), state.manual)
                render()
                $('[data-model]').focus()
            },
        })
        d.onkeydown = e => {
            if (e.key === 'Enter') {
                e.stopPropagation()
                if ((e.metaKey || e.ctrlKey) && !e.isComposing) {
                    e.preventDefault()
                    submit()
                }
            }
            if (e.key === 'Escape' && !pop.hidden) {
                e.stopPropagation()
                toggle(false)
                $('[data-portrait]').focus()
            }
        }
        d.onclick = async e => {
            if (busy) return
            if (e.target.closest('[data-portrait]')) return toggle(pop.hidden)
            if (!pop.contains(e.target)) toggle(false)
            if (e.target.closest('[data-create]')) return submit()
            const action = e.target.closest('[data-ps]')?.dataset.ps
            if (action === 'cancel') return created ? finish() : closeDialog()
            if (action === 'mini') {
                miniChoice = e.target.closest('button').dataset.value
                return render(true)
            }
            if (action === 'tint') return tint(e.target.closest('button').dataset.value)
            if (action === 'done') {
                toggle(false)
                return $('[data-portrait]').focus()
            }
            if (action === 'edit') {
                ++revision
                d.classList.replace('ps-card', 'ps-wide')
                d.onclick = null
                d.onkeydown = null
                const copy = structuredClone(state)
                editor(d, copy, {
                    title: draft.name.trim() || tt('装扮','Customize'),
                    onSave: () => { state = copy; render() }, onBack: render,
                })
                return refocus(d)
            }
            if (action === 'random' || action === 'free') {
                state = { ...fresh(randomize(state.face, action === 'free' ? undefined : modelName(model()))), manual: true }
                return render(true)
            }
            if (action === 'upload') {
                toggle(false)
                return $('[data-ps-upload]').click()
            }
            if (action === 'folder') {
                const id = ++revision
                const picked = await post('/api/app/pick_folder', draft.folder ? { initial: draft.folder } : {})
                if (!d.isConnected || id !== revision) return
                if (!picked.ok) $('.ps-status').textContent = picked.error || ''
                else if (picked.data?.path) {
                    draft.folder = picked.data.path
                    render()
                }
            }
            if (action === 'unlink') {
                draft.folder = ''
                render()
            }
            if (action === 'more') menu($('[data-ps=more]'), [
                { label: tt('导入', 'Import'), icon: 'download', run: () => reopen({ startFrom: 'import' }) },
            ], { align: 'end', label: tt('更多', 'More') })
        }
    }
    render()
    return d
}
