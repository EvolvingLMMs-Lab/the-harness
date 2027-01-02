import { Face } from './partner_face.js'
import {
    applyBirthAvatarAction, applyBirthModelChange, birthFace, canEditPartnerAppearance,
    canSubmitNewPartner, dataUrlToBlob, faceModel, initialFace, newId, portraitPng,
    positionPortraitPopover, readRecipe, resolveGridStepIndex, restorePartnerFace,
    shouldShowColorChannels, validUpload, validateAppearanceRecipe,
} from './partner_recipe.js'
import { esc, tt } from './i18n.js'
import { get, post, agent, partners } from './api.js'
import { closeDialog, dialog, ic, menu, refocus, selectTriggerHtml, toast, wireSelect } from './ui.js'
import { avatarUrl, currentPortraitUrl, imageFileToPngDataUrl, mountFingerprint } from './avatars.js'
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
const clearPartnerDrafts = partnerId => {
    const prefix = partnerId + '/'
    for (const k of [...sources.keys()]) {
        if (k.startsWith(prefix)) sources.delete(k)
    }
}
const recipeMeta = face => ({
    version: face.version,
    variation: face.variation,
    seed: face.seed,
    birthSeed: face.birthSeed,
    template: face.template,
    hair: face.hair,
    bangs: face.bangs,
    coveredHair: face.coveredHair,
    wear: face.wear,
    face: face.face,
    eyes: face.eyes,
    decor: face.decor,
    colors: face.colors,
})

// Inputs and actions belong to this mount, including after an identity switch.
// A draft becomes visible elsewhere only after the host confirms its write.
function editor(host, state, { title, onChange, onBack, onSave, existingId = '', readOnly = false }) {
    const view = document.createElement('section')
    view.className = readOnly ? 'ps-studio is-readonly' : 'ps-studio'
    const $ = selector => view.querySelector(selector)
    const isDark = () => document.documentElement?.dataset?.theme === 'dark'
    const scheduleFrame = typeof requestAnimationFrame === 'function'
        ? requestAnimationFrame
        : (fn => setTimeout(fn, 0))
    let pending = false, ticket = 0, paintToken = 0, disposed = false
    let currentOpts = [], currentTintedEyes = false
    let observer = null
    const active = () => !disposed && host.contains(view)
    const dispose = () => {
        if (disposed) return
        disposed = true
        ++paintToken
        if (observer) {
            observer.disconnect()
            observer = null
        }
    }
    const paintThumbnails = (opts, tintedEyes) => {
        const myPaint = ++paintToken
        const allImages = [...view.querySelectorAll('[data-index]')]
        const { face, tab } = state
        const dark = isDark()
        const paintOne = (img) => {
            const item = opts[Number(img.dataset.index)]
            if (!item) return
            const candidate = item.selected && !tintedEyes ? face : Face.pick(face, tab, item.id)
            img.src = Face.url(candidate, 132, dark)
        }
        // Prioritize painting the currently selected tile immediately so it never flashes dark/empty.
        const selectedIdx = allImages.findIndex(img => opts[Number(img.dataset.index)]?.selected)
        if (selectedIdx >= 0) {
            const [selectedImg] = allImages.splice(selectedIdx, 1)
            paintOne(selectedImg)
        }
        const images = allImages
        const paint = () => {
            if (disposed || myPaint !== paintToken || !images[0]?.isConnected) return
            const start = performance.now()
            do {
                const img = images.shift()
                paintOne(img)
            } while (images.length && performance.now() - start < 9)
            if (images.length && !disposed && myPaint === paintToken) scheduleFrame(paint)
        }
        if (images.length) scheduleFrame(paint)
    }
    const repaintThemeSurfaces = () => {
        if (!active()) return
        const liveId = !state.manual && state.currentPortrait && existingId
        const previewImg = $('.ps-preview img')
        if (previewImg && !state.upload && !liveId) {
            previewImg.src = Face.url(state.face, 384, isDark())
        }
        paintThumbnails(currentOpts, currentTintedEyes)
    }
    const refresh = (face, upload = '') => {
        if (readOnly) return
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
        const showChannels = shouldShowColorChannels(colors)
        const tintedEyes = tab === 'eyes' && (face.colors['eyes.left'] || face.colors['eyes.right'])
        const color = colors.find(v => v.id === state.channel) || colors[0]
        const scroll = $('.ps-options')?.scrollTop || 0
        const current = document.activeElement
        let focusAnchor = null
        if (current && view.contains(current)) {
            if (current.tagName === 'INPUT' && current.type === 'color') {
                focusAnchor = { isColorInput: true }
            } else if (current.dataset?.ps) {
                focusAnchor = { ps: current.dataset.ps, value: current.dataset.value ?? '' }
            }
        }
        const tabsLeft = $('.ps-controls nav')?.scrollLeft || 0
        const opts = Face.options(face, tab)
            .filter(v => tab !== 'hair' || !filter || v.family === filter)
        currentOpts = opts
        currentTintedEyes = tintedEyes
        const group = (what, rows, value) => rows.map(v =>
            label(what, esc(nameOf(v)), `data-value="${esc(v.id)}" aria-pressed="${v.id === value}"`)).join('')
        const liveId = !state.manual && state.currentPortrait && existingId
        const src = (liveId && ($('.ps-preview img[data-iris-id]')?.src || state.currentPortrait))
            || upload || Face.url(face, 384, isDark())
        const backDisabled = existingId ? (readOnly || !state.manual) : false
        const saveDisabled = readOnly || (existingId && !state.manual)
        const statusText = readOnly
            ? tt('仅可查看，无编辑权限', 'View only — no edit permission')
            : (liveId ? tt('当前佩戴形象', 'Mounted appearance') : '')
        view.innerHTML = `<header><strong>${esc(title)}</strong>
            ${label('back', existingId ? tt('还原','Revert') : tt('返回','Back'), existingId ? (backDisabled ? 'disabled' : '') : 'data-cancel')}
            <button class="btn" type="button" data-ps="save" ${saveDisabled ? 'disabled' : ''}>${existingId ? tt('保存','Save') : tt('完成','Done')}</button>
            </header>
            <div class="ps-columns">
              <div class="ps-preview">
                <img src="${esc(src)}" ${liveId ? `data-iris-id="${esc(liveId)}"` : ''} alt="${tt('当前形象','Current look')}">
                <div>${label('random', tt('随机形象','Randomize'), readOnly ? 'disabled' : '')} ${label('upload', tt('上传','Upload'), readOnly ? 'disabled' : '')}${uploadInput}</div>
                <div class="ps-status" role="status">${statusText}</div>
              </div>
              <div class="ps-controls">
                <nav>${group('tab', Face.tabs, tab)}</nav>
                ${tab !== 'hair' ? '' : `<nav class="ps-filter">${group('filter', [
                    {id:'',zh:'全部',en:'All'}, {id:'long',zh:'长发',en:'Long'},
                    {id:'short',zh:'短发',en:'Short'}, {id:'tied',zh:'扎发',en:'Tied'},
                ],filter)}</nav>`}
                <div class="ps-options" data-tab="${tab}">${opts.map((item, index) =>
                    `<button type="button" data-ps="pick" data-value="${esc(item.id)}" aria-pressed="${!upload && !liveId && !tintedEyes && item.selected}"${readOnly ? ' aria-disabled="true"' : ''}>
                     <span><img alt="" data-index="${index}"></span><small>${esc(nameOf(item))}</small></button>`).join('')}</div>
                ${!color ? '' : (() => {
                    const curHex = String(color.value || '').toLowerCase()
                    const inPalette = palette.some(h => h.toLowerCase() === curHex)
                    const customActive = !upload && Boolean(curHex) && !inPalette
                    return `<div class="ps-colors">
                  ${showChannels ? `<nav>${colors.map(c => label('channel', `<i style="background:${c.value}"></i>${esc(nameOf(c))}`,
                    `data-value="${esc(c.id)}" aria-pressed="${c.id === color.id}"`)).join('')}</nav>` : ''}
                  <div class="ps-inks">${palette.map(hex => label('color','',`data-tip="${hex}" aria-label="${hex}" data-value="${hex}" style="background:${hex}" aria-pressed="${!upload && hex.toLowerCase() === curHex}"${readOnly ? ' aria-disabled="true"' : ''}`)).join('')}
                    <input type="color" value="${color.value}" aria-label="${tt('自定义颜色','Custom color')}" aria-pressed="${customActive}" class="${customActive ? 'is-active' : ''}"${readOnly ? ' disabled' : ''}>
                  </div></div>`
                })()}
              </div>
            </div>`
        if (focusAnchor) {
            let target = null
            if (focusAnchor.isColorInput) {
                target = $('input[type=color]')
            } else {
                const buttons = [...view.querySelectorAll('[data-ps]')]
                target = buttons.find(el => el.dataset.ps === focusAnchor.ps && (el.dataset.value ?? '') === focusAnchor.value)
                    || buttons.find(el => el.dataset.ps === focusAnchor.ps)
            }
            target?.focus?.({ preventScroll: true })
        }
        $('.ps-options').scrollTop = scroll
        $('.ps-controls nav').scrollLeft = tabsLeft
        const channel = $('.ps-colors nav [aria-pressed=true]')
        if (channel && channel.parentElement) channel.parentElement.scrollLeft = channel.offsetLeft - channel.parentElement.offsetLeft - 20
        // Yield during large accessory sheets. Detached tiles cannot update the next tab.
        paintThumbnails(opts, tintedEyes)
        const tint = value => {
            if (readOnly) return
            refresh(Face.tint(face, tab, color.id, value))
        }
        if (color) {
            const colorInput = $('input[type=color]')
            if (colorInput) colorInput.onchange = e => { if (!readOnly) tint(e.target.value) }
        }
        const fileInput = $('[data-ps-upload]')
        if (fileInput) {
            fileInput.onchange = async e => {
                if (readOnly) return
                const file = e.target.files[0]
                if (!file) return
                const id = ++ticket
                try {
                    if (!validUpload(file)) throw new Error(uploadError())
                    const png = await imageFileToPngDataUrl(file, 512)
                    if (active() && id === ticket && !pending) refresh(face, png)
                } catch (err) { if (active() && id === ticket) $('.ps-status').textContent = err.message }
            }
        }
        view.onkeydown = e => {
            if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End'].includes(e.key)) return
            const el = e.target?.closest?.('button, input[type=color]') || document.activeElement
            if (!el || !view.contains(el)) return
            const grid = el.closest('.ps-options')
            if (grid) {
                const items = [...grid.querySelectorAll('button')]
                const idx = items.indexOf(el)
                if (idx < 0) return
                let cols = 1
                if (typeof getComputedStyle === 'function') {
                    const tmpl = getComputedStyle(grid)?.gridTemplateColumns || ''
                    const count = tmpl.trim().split(/\s+/).filter(Boolean).length
                    if (count > 0) cols = count
                }
                if (cols <= 1 && items.length > 1) {
                    const r0 = items[0].getBoundingClientRect?.()
                    if (r0 && r0.height > 0) {
                        const firstRow = items.filter(it => Math.abs((it.getBoundingClientRect?.()?.top ?? r0.top) - r0.top) < 4).length
                        if (firstRow > 0) cols = firstRow
                    }
                }
                const next = resolveGridStepIndex(idx, e.key, items.length, cols)
                if (next >= 0 && next !== idx) {
                    e.preventDefault?.()
                    items[next]?.focus?.()
                }
                return
            }
            const nav = el.closest('.ps-controls') ? el.closest('nav') : null
            if (nav && ['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) {
                const items = [...nav.querySelectorAll('button')]
                const idx = items.indexOf(el)
                if (idx < 0) return
                const next = resolveGridStepIndex(idx, e.key, items.length, items.length)
                if (next >= 0 && next !== idx) {
                    e.preventDefault?.()
                    items[next]?.focus?.()
                }
                return
            }
            const inks = el.closest('.ps-inks')
            if (inks && ['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) {
                const items = [...inks.querySelectorAll('button, input[type=color]')]
                const idx = items.indexOf(el)
                if (idx < 0) return
                const next = resolveGridStepIndex(idx, e.key, items.length, items.length)
                if (next >= 0 && next !== idx) {
                    e.preventDefault?.()
                    items[next]?.focus?.()
                }
            }
        }
        view.onclick = async e => {
            const button = e.target.closest('[data-ps]')
            if (!button || pending) return
            const { ps, value } = button.dataset
            if (ps === 'back') return readOnly && existingId ? undefined : onBack()
            if (ps === 'save') {
                if (readOnly || (existingId && !state.manual)) return
                pending = true
                view.inert = true
                ++ticket
                $('.ps-status').textContent = tt('保存中…', 'Saving…')
                try {
                    const saved = await onSave()
                    if (saved !== false && active()) {
                        button.disabled = existingId && !state.manual
                        const backBtn = $('[data-ps="back"]')
                        if (backBtn && existingId) backBtn.disabled = !state.manual
                        $('.ps-status').textContent = tt('已保存', 'Saved')
                    }
                } catch (err) {
                    if (active()) $('.ps-status').textContent = err.message || tt('保存失败，请重试','Could not save. Try again')
                } finally {
                    pending = false
                    view.inert = false
                }
                return
            }
            if (ps === 'random') return readOnly ? undefined : refresh(randomize(face))
            if (ps === 'upload') return readOnly ? undefined : $('[data-ps-upload]').click()
            if (ps === 'pick') {
                if (readOnly) return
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
            if (ps === 'color') return readOnly ? undefined : tint(value)
            if (ps === 'tab' || ps === 'filter') $('.ps-options').scrollTop = 0
            if (ps === 'tab') {
                state.filter = ''
                if (![tab, value].every(t => t === 'hair' || t === 'bangs')) state.channel = ''
            }
            if (['tab', 'filter', 'channel'].includes(ps)) state[ps] = value
            draw()
        }
    }
    let lastTheme = document.documentElement?.dataset?.theme || ''
    if (typeof MutationObserver === 'function' && document.documentElement) {
        observer = new MutationObserver(() => {
            if (disposed || !view.isConnected) {
                dispose()
                return
            }
            const nextTheme = document.documentElement.dataset?.theme || ''
            if (nextTheme === lastTheme) return
            lastTheme = nextTheme
            repaintThemeSurfaces()
        })
        observer.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] })
    }
    host.replaceChildren(view)
    draw()
    return { dispose, view }
}

const fresh = (face, upload = '') => ({ face, upload, tab:'hair', channel:'', filter:'', manual:false })

export function mountAppearance(app, host) {
    const identity = app.identity
    if (!identity?.id) return { dispose() {} }
    const { id } = identity
    let aborted = false
    let loadTicket = 0
    let inner = null
    const disposeInner = () => {
        inner?.dispose?.()
        inner = null
    }
    const handle = {
        dispose() {
            aborted = true
            disposeInner()
        },
    }
    const load = async () => {
        const myLoad = ++loadTicket
        disposeInner()
        let curIdentity = (app.identities || []).find(i => i.id === id) || app.identity || identity
        if (aborted || !curIdentity || curIdentity.id !== id) return
        let key = id + '/' + (curIdentity.avatar_mtime || 0)
        const loading = document.createElement('span')
        loading.textContent = tt('加载中…', 'Loading…')
        host.replaceChildren(loading)
        let state = structuredClone(sources.get(key))
        if (!state) {
            const url = avatarUrl(curIdentity)
            const isUploadedSaved = curIdentity.appearance?.source === 'uploaded'
            const serverRecipe = isUploadedSaved ? null : validateAppearanceRecipe(curIdentity.appearance?.recipe)
            let pngRecipe = null
            if (!serverRecipe && !isUploadedSaved && url) {
                try {
                    const r = await fetch(url, { credentials: 'same-origin' })
                    if (!r.ok) throw new Error()
                    pngRecipe = readRecipe(new Uint8Array(await r.arrayBuffer()))
                } catch {
                    if (aborted || myLoad !== loadTicket || !host.contains(loading) || app.identity?.id !== id) return
                    loading.textContent = tt('头像加载失败 ', 'Avatar unavailable ')
                    const retry = document.createElement('button')
                    retry.type = 'button'
                    retry.className = 'btn quiet'
                    retry.textContent = tt('重试','Retry')
                    retry.onclick = () => { void load() }
                    loading.append(retry)
                    return
                }
            }
            if (aborted || myLoad !== loadTicket || !host.contains(loading) || app.identity?.id !== id) return
            const face = restorePartnerFace(curIdentity, pngRecipe)
            const hasRecipe = Boolean(serverRecipe || pngRecipe)
            state = fresh(face, hasRecipe ? '' : url)
            state.currentPortrait = await currentPortraitUrl(curIdentity, 384)
            if (aborted || myLoad !== loadTicket || !host.contains(loading) || app.identity?.id !== id) return
        }
        const readOnly = !canEditPartnerAppearance(app, id)
        inner = editor(host, state, {
            title: curIdentity.name || id,
            existingId: id,
            readOnly,
            onChange: () => {
                if (!readOnly && !aborted && app.identity?.id === id) {
                    sources.set(key, structuredClone(state))
                }
            },
            onBack: () => {
                if (readOnly) return
                clearPartnerDrafts(id)
                disposeInner()
                void load()
            },
            onSave: async () => {
                if (readOnly) throw new Error(tt('仅可查看，无编辑权限', 'View only — no edit permission'))
                if (aborted || app.identity?.id !== id) return false
                const isUploaded = Boolean(state.upload)
                const fp = await mountFingerprint(curIdentity)
                if (aborted || app.identity?.id !== id) return false
                const png = isUploaded ? state.upload : await portraitPng(state.face, fp)
                if (aborted || app.identity?.id !== id) return false
                if (!png.startsWith('data:image/png;base64,')) throw new Error(tt('请重新选图', 'Choose another image'))
                const avRes = await partners.putAvatar(id, dataUrlToBlob(png))
                if (!avRes.ok) {
                    throw new Error([avRes.error, avRes.fix].filter(Boolean).join(' ') || tt('保存失败，请重试', 'Save failed. Try again'))
                }
                const appearancePayload = {
                    source: isUploaded ? 'uploaded' : 'generated',
                    recipe: isUploaded ? null : recipeMeta(state.face),
                    ...(fp ? { mountFingerprint: fp } : {}),
                }
                const appRes = await partners.putAppearance(id, appearancePayload)
                if (!appRes.ok) {
                    throw new Error([appRes.error, appRes.fix].filter(Boolean).join(' ') || tt('保存失败，请重试', 'Save failed. Try again'))
                }
                clearPartnerDrafts(id)
                if (aborted || app.identity?.id !== id) {
                    await app.reloadIdentities?.()
                    app.refreshShell?.()
                    return false
                }
                state.manual = false
                state.currentPortrait = ''
                await app.reloadIdentities?.()
                const refreshed = (app.identities || []).find(i => i.id === id) || (app.identity?.id === id ? app.identity : null)
                if (refreshed) curIdentity = refreshed
                key = id + '/' + (refreshed?.avatar_mtime || 0)
                app.refreshShell?.()
                return true
            },
        })
    }
    void load()
    return handle
}


export function mountNewPartner(app, d, {
    initial = {}, allModels = [], llm = {}, defaultModelLabel = '', onAddProvider, reopen,
    onboarding = false, stepBarHtml = '', onBack = null, onSkip = null, onCreated = null,
}) {
    const $ = selector => d.querySelector(selector)
    const canCreate = typeof app?.hasPermission === 'function'
        ? app.hasPermission('partner.create')
        : (Array.isArray(app?.me?.permissions) ? app.me.permissions.includes('partner.create') : true)
    const model = () => draft.modelId
        ? allModels.find(m => m.id === draft.modelId) || { id: draft.modelId }
        : models.resolveDefaultEntry(allModels, { llm })
    const draft = {
        name: initial.name || '', modelId: initial.modelId || '', soul: initial.soul || '',
        folder: initial.folder || '',
        cloneSource: initial.cloneSource || (app.identities?.find(i => !i.retired && i.partner_id)?.id || app.identities?.find(i => !i.retired)?.id || app.identity?.id || ''),
        clonePersona: initial.clonePersona ?? true,
        cloneSkills: initial.cloneSkills ?? true,
        cloneMemory: initial.cloneMemory ?? false,
        importSource: initial.importSource || '',
        importKind: initial.importKind || '',
    }
    let cardMode = initial.startFrom === 'clone' || initial.startFrom === 'import' ? initial.startFrom : 'new'
    let verifiedSourcePerms = false
    let elsewhereLoaded = false
    let elsewhereFound = []
    let state = initial.appearance || fresh(initialFace(modelName(model())))
    state = applyBirthModelChange(state, modelName(model()))
    let busy = false, created = '', avatarDone = false, targetId = '', idempotencyKey = '', revision = 0, cachedPngBlob = null
    const capture = () => ({ ...draft, startFrom: cardMode === 'new' ? 'blank' : cardMode, appearance: state })
    const resetCreateSession = () => {
        if (created) return
        idempotencyKey = ''
        cachedPngBlob = null
    }
    const finish = async (createdId = created, displayName = draft.name.trim()) => {
        idempotencyKey = ''
        cachedPngBlob = null
        if (onCreated) await onCreated(createdId, displayName)
        if (d.isConnected) closeDialog()
        if (displayName) toast(tt(`已创建 ${displayName}`, `Created ${displayName}`))
        if (app.shell?.page === 'messages' && createdId) {
            await app.reloadIdentities?.()
            app.shell.openDirect(createdId)
        } else if (app.shell?.page === 'customize' && createdId && app.switchIdentity) {
            await app.switchIdentity(createdId, { destination: () => 'customize', tab: app.shell.tab || 'appearance' })
        } else if (createdId && app.switchIdentity) {
            await app.switchIdentity(createdId)
        } else await app.reloadIdentities?.()
    }
    const makeKey = () => (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
        ? crypto.randomUUID()
        : `prt-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`)
    const canSubmitClone = () => !busy && canCreate && Boolean(draft.cloneSource) && Boolean(draft.name.trim()) && verifiedSourcePerms
    const canSubmitImport = () => !busy && canCreate && Boolean(draft.importSource.trim() || draft.importKind) && verifiedSourcePerms
    const loadElsewhere = async () => {
        if (elsewhereLoaded) return
        elsewhereLoaded = true
        const id = revision
        const got = await get('/api/app/elsewhere').catch(() => null)
        if (!d.isConnected || cardMode !== 'import' || id !== revision) return
        if (Array.isArray(got?.found)) {
            elsewhereFound = got.found
            render()
        }
    }
    const submitClone = async () => {
        if (busy || !d.isConnected) return
        const result = $('.ps-status')
        if (!canCreate) {
            if (result) result.textContent = tt('没有创建伙伴的权限', 'No permission to create partners')
            return
        }
        if (!verifiedSourcePerms) {
            if (result) result.textContent = tt('请先核对来源与权限后再继续', 'Verify source and permissions before continuing')
            $('[data-verify-source-perms]')?.focus()
            return
        }
        const trimmedName = draft.name.trim()
        if (!trimmedName) {
            if (result) result.textContent = tt('请输入伙伴名字', 'Enter a partner name')
            $('[data-name]')?.focus()
            return
        }
        if (!draft.cloneSource) {
            if (result) result.textContent = tt('请选择克隆来源', 'Choose a source partner')
            return
        }
        ++revision
        busy = true
        d.inert = true
        if (result) result.textContent = tt('正在创建…', 'Creating…')
        try {
            targetId ||= newId(trimmedName, app.identities || [])
            idempotencyKey ||= makeKey()
            const response = await partners.create({
                partner_id: targetId,
                display_name: trimmedName,
                clone_from: draft.cloneSource,
                ...(draft.modelId ? { default_model: draft.modelId } : {}),
                clone_options: {
                    persona: !!draft.clonePersona,
                    skills: !!draft.cloneSkills,
                    memory: !!draft.cloneMemory,
                },
            }, { idempotencyKey })
            if (!d.isConnected) return
            if (!response.ok) throw new Error(response.error || tt('克隆失败，请重试', 'Could not clone. Try again'))
            const madeId = response.data?.partner?.partner_id || response.data?.partner?.id || response.data?.id || targetId
            created = madeId
            await finish(madeId, trimmedName)
        } catch (err) {
            if (d.isConnected && result) {
                result.textContent = err.message || tt('克隆失败，请重试', 'Could not clone. Try again')
            }
        } finally {
            busy = false
            d.inert = false
        }
    }
    const submitImport = async () => {
        if (busy || !d.isConnected) return
        const result = $('.ps-status')
        if (!canCreate) {
            if (result) result.textContent = tt('没有创建伙伴的权限', 'No permission to create partners')
            return
        }
        if (!verifiedSourcePerms) {
            if (result) result.textContent = tt('请先核对来源与权限后再继续', 'Verify source and permissions before continuing')
            $('[data-verify-source-perms]')?.focus()
            return
        }
        const source = draft.importSource.trim()
        if (!source && !draft.importKind) {
            if (result) result.textContent = tt('请选择检测到的身份或输入角色卡路径', 'Select a detected identity or enter a path')
            $('[data-imp-source]')?.focus()
            return
        }
        ++revision
        busy = true
        d.inert = true
        if (result) result.textContent = tt('正在导入…', 'Importing…')
        try {
            const response = source
                ? await post('/api/agent/take', { action: 'adopt', source })
                : await post('/api/app/elsewhere', { kind: draft.importKind })
            if (!d.isConnected) return
            if (!response.ok) throw new Error(response.error || tt('导入失败，请重试', 'Import failed. Try again'))
            const madeId = response.data?.identity || response.data?.id || ''
            await finish(madeId, madeId || '')
        } catch (err) {
            if (d.isConnected && result) {
                result.textContent = err.message || tt('导入失败，请重试', 'Import failed. Try again')
            }
        } finally {
            busy = false
            d.inert = false
        }
    }
    const submit = async () => {
        if (cardMode === 'clone') return submitClone()
        if (cardMode === 'import') return submitImport()
        if (busy || !d.isConnected) return
        const result = $('.ps-status')
        if (!created && !canCreate) {
            if (result) result.textContent = tt('没有创建伙伴的权限', 'No permission to create partners')
            return
        }
        const trimmedName = draft.name.trim()
        if (!created && !trimmedName) {
            if (result) result.textContent = tt('请输入伙伴名字', 'Enter a partner name')
            $('[data-name]')?.focus()
            return
        }
        ++revision
        busy = true
        d.inert = true
        result.textContent = tt('正在保存…', 'Saving…')
        let failedStep = ''
        try {
            if (!cachedPngBlob) {
                const pngDataUrl = state.upload || await portraitPng(state.face)
                if (!d.isConnected) return
                cachedPngBlob = dataUrlToBlob(pngDataUrl)
            }
            if (!created) {
                targetId ||= newId(trimmedName, app.identities || [])
                idempotencyKey ||= makeKey()
                const response = await partners.create({
                    partner_id: targetId,
                    display_name: trimmedName,
                    ...(draft.modelId ? { default_model: draft.modelId } : {}),
                    ...(draft.soul.trim() ? { persona_summary: draft.soul.trim() } : {}),
                    ...(draft.folder ? { workspace_dir: draft.folder } : {}),
                    avatar: {
                        kind: state.upload ? 'uploaded' : 'generated',
                        source: state.upload ? 'uploaded' : 'generated',
                        preset: 'ghost-cyan',
                    },
                    ...(state.upload ? {} : { appearance: { recipe: recipeMeta(state.face) } }),
                }, { headers: { 'Idempotency-Key': idempotencyKey } })
                if (!response.ok) {
                    failedStep = 'create'
                    throw new Error([response.error, response.fix].filter(Boolean).join(' ') || tt('创建失败，请重试', 'Could not create. Try again'))
                }
                created = response.data?.partner?.partner_id || response.data?.partner?.id || targetId
            }
            if (!avatarDone) {
                const avRes = await partners.putAvatar(created, cachedPngBlob)
                if (!avRes.ok) {
                    failedStep = 'avatar'
                    throw new Error([avRes.error, avRes.fix].filter(Boolean).join(' ') || tt('头像上传失败', 'Could not upload avatar'))
                }
                avatarDone = true
            }
            if (draft.folder) {
                try {
                    await agent.places(created, { action: 'project', folder: draft.folder })
                } catch { /* pure App mode persists workspace_dir directly in /api/partners */ }
            }
            if (d.isConnected) await finish()
            else await app.reloadIdentities?.()
        } catch (err) {
            if (!d.isConnected) return toast(err.message)
            if (created && failedStep === 'avatar') {
                $('.ps-body').inert = true
                result.textContent = tt('伙伴已创建，头像上传失败。', 'Partner created. Avatar upload failed. ') + err.message
                const createBtn = $('[data-create]')
                if (createBtn) {
                    createBtn.textContent = tt('重试上传头像', 'Retry avatar')
                    createBtn.disabled = false
                }
                const cancelBtn = $('[data-cancel]')
                if (cancelBtn) cancelBtn.textContent = tt('跳过', 'Skip')
            } else {
                result.textContent = err.message || tt('创建失败，请重试', 'Could not create. Try again')
            }
        } finally {
            busy = false
            d.inert = false
        }
    }
    const renderClone = () => {
        ++revision
        const m = model()
        const cloneList = (app.identities || []).filter(i => !i.retired)
        if (!draft.cloneSource && cloneList.length) draft.cloneSource = (cloneList.find(i => i.partner_id) || cloneList[0]).id
        const cloneOpts = cloneList.map(i => ({ value: i.id, label: i.name && i.name !== i.id ? `${i.name} (${i.id})` : i.id }))
        const curOpt = cloneOpts.find(o => o.value === draft.cloneSource) || cloneOpts[0]
        const ready = canSubmitClone()
        d.classList.remove('bw-dlg', 'ps-wide')
        d.classList.add('ps-card')
        d.setAttribute('aria-label', tt('从伙伴复制', 'Clone partner'))
        d.innerHTML = `<h5><span class="ps-title-row">${ic('arrowLeft', tt('返回新建', 'Back'), { attrs: 'data-ps="back-new"' })}<span>${tt('从伙伴复制', 'Clone partner')}</span></span></h5>
          <div class="ps-body">
            <label><span>${tt('来源', 'Source')}</span>${selectTriggerHtml({
                cls: 'field',
                value: curOpt ? curOpt.value : '',
                label: curOpt ? curOpt.label : tt('无可用伙伴', 'No partners'),
                attrs: 'data-clone-src',
            })}</label>
            <div class="ps-checks-row">
              <span>${tt('复制', 'Copy')}</span>
              <div class="ps-checks">
                <label class="ps-chk"><input type="checkbox" data-clone-persona${draft.clonePersona ? ' checked' : ''}><span>${tt('人设', 'Persona')}</span></label>
                <label class="ps-chk"><input type="checkbox" data-clone-skills${draft.cloneSkills ? ' checked' : ''}><span>${tt('技能与行为树', 'Skills & tree')}</span></label>
                <label class="ps-chk"><input type="checkbox" data-clone-memory${draft.cloneMemory ? ' checked' : ''}><span>${tt('记忆', 'Memory')}</span></label>
              </div>
            </div>
            <label><span>${tt('名字', 'Name')}</span>
              <input class="field" data-name maxlength="80" value="${esc(draft.name)}" aria-label="${tt('名字', 'Name')}" placeholder="${tt('新伙伴的名字', 'New partner name')}"></label>
            <label><span>${tt('模型', 'Model')}</span>${models.modelTriggerHtml({
                label: draft.modelId ? (models.modelLabel(m) || draft.modelId) : tt(`跟随默认 · ${defaultModelLabel}`, `Default · ${defaultModelLabel}`),
                attrs: `data-model data-value="${esc(draft.modelId)}"`,
            })}</label>
            <label class="ps-verify">
              <input type="checkbox" data-verify-source-perms${verifiedSourcePerms ? ' checked' : ''}>
              <span>${tt('已核对来源与权限（新伙伴仅授予默认权限，不继承来源特权）', 'Verified source and permissions (new partner starts with default permissions only)')}</span>
            </label>
          </div>
          <div class="ps-status" role="status"></div>
          <div class="ps-foot">
            ${label('cancel', tt('取消', 'Cancel'), 'data-cancel')}
            <button type="button" class="btn" data-create ${ready ? '' : 'disabled'}>${tt('创建', 'Create')}</button>
          </div>`
        const syncReady = () => {
            const btn = $('[data-create]')
            if (btn) btn.disabled = !canSubmitClone()
        }
        const srcTrigger = $('[data-clone-src]')
        if (srcTrigger && cloneOpts.length) {
            wireSelect(srcTrigger, {
                options: cloneOpts,
                value: curOpt ? curOpt.value : '',
                label: tt('来源', 'Source'),
                onChange: val => {
                    draft.cloneSource = val
                    verifiedSourcePerms = false
                    const chk = $('[data-verify-source-perms]')
                    if (chk) chk.checked = false
                    resetCreateSession()
                    syncReady()
                },
            })
        }
        $('[data-clone-persona]').onchange = e => { draft.clonePersona = e.target.checked; resetCreateSession() }
        $('[data-clone-skills]').onchange = e => { draft.cloneSkills = e.target.checked; resetCreateSession() }
        $('[data-clone-memory]').onchange = e => { draft.cloneMemory = e.target.checked; resetCreateSession() }
        $('[data-name]').oninput = e => {
            draft.name = e.target.value
            targetId = ''
            resetCreateSession()
            syncReady()
        }
        $('[data-verify-source-perms]').onchange = e => {
            verifiedSourcePerms = Boolean(e.target.checked)
            syncReady()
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
                resetCreateSession()
                render()
                $('[data-model]')?.focus()
            },
        })
        d.onkeydown = e => {
            if (e.key === 'Enter' && (e.metaKey || e.ctrlKey) && !e.isComposing && e.keyCode !== 229) {
                e.preventDefault()
                e.stopPropagation()
                submit()
            }
        }
        d.onclick = e => {
            if (busy) return
            if (e.target.closest('[data-create]')) return submit()
            const action = e.target.closest('[data-ps]')?.dataset.ps
            if (action === 'cancel') return closeDialog()
            if (action === 'back-new') {
                cardMode = 'new'
                verifiedSourcePerms = false
                resetCreateSession()
                return render()
            }
        }
        $('[data-name]')?.focus({ preventScroll: true })
    }
    const renderImport = () => {
        ++revision
        const ready = canSubmitImport()
        d.classList.remove('bw-dlg', 'ps-wide')
        d.classList.add('ps-card')
        d.setAttribute('aria-label', tt('导入伙伴', 'Import partner'))
        d.innerHTML = `<h5><span class="ps-title-row">${ic('arrowLeft', tt('返回新建', 'Back'), { attrs: 'data-ps="back-new"' })}<span>${tt('导入伙伴', 'Import partner')}</span></span></h5>
          <div class="ps-body">
            ${elsewhereFound.length ? `<div class="ps-found-wrap">
              <div class="ps-sub">${tt('检测到本机已有身份', 'Detected on this computer')}</div>
              <div class="ps-found-list">${elsewhereFound.map(f => `<button type="button" class="btn quiet${draft.importKind === f.kind ? ' is-picked' : ''}" data-imp-kind="${esc(f.kind)}">${esc(f.name || f.kind)}</button>`).join('')}</div>
            </div>` : ''}
            <div class="ps-import-row">
              <span>${tt('路径', 'Path')}</span>
              <input class="field" data-imp-source value="${esc(draft.importSource)}" aria-label="${tt('角色卡或文件夹路径', 'Card or folder path')}" placeholder="${tt('角色卡 JSON 或文件夹路径', 'Character card JSON or folder path')}">
              ${label('browse-import', tt('浏览', 'Browse'))}
            </div>
            <label class="ps-verify">
              <input type="checkbox" data-verify-source-perms${verifiedSourcePerms ? ' checked' : ''}>
              <span>${tt('已核对来源与权限（导入伙伴仅授予默认权限，不会自动获得外部特权）', 'Verified source and permissions (imported partner starts with default permissions only)')}</span>
            </label>
          </div>
          <div class="ps-status" role="status"></div>
          <div class="ps-foot">
            ${label('cancel', tt('取消', 'Cancel'), 'data-cancel')}
            <button type="button" class="btn" data-create ${ready ? '' : 'disabled'}>${tt('导入', 'Import')}</button>
          </div>`
        const syncReady = () => {
            const btn = $('[data-create]')
            if (btn) btn.disabled = !canSubmitImport()
        }
        $('[data-imp-source]').oninput = e => {
            draft.importSource = e.target.value
            if (draft.importSource.trim()) draft.importKind = ''
            syncReady()
        }
        $('[data-verify-source-perms]').onchange = e => {
            verifiedSourcePerms = Boolean(e.target.checked)
            syncReady()
        }
        d.onkeydown = e => {
            if (e.key === 'Enter' && (e.metaKey || e.ctrlKey) && !e.isComposing && e.keyCode !== 229) {
                e.preventDefault()
                e.stopPropagation()
                submit()
            }
        }
        d.onclick = async e => {
            if (busy) return
            const kindBtn = e.target.closest('[data-imp-kind]')
            if (kindBtn) {
                draft.importKind = draft.importKind === kindBtn.dataset.impKind ? '' : kindBtn.dataset.impKind
                if (draft.importKind) draft.importSource = ''
                return render()
            }
            if (e.target.closest('[data-create]')) return submit()
            const action = e.target.closest('[data-ps]')?.dataset.ps
            if (action === 'cancel') return closeDialog()
            if (action === 'back-new') {
                cardMode = 'new'
                verifiedSourcePerms = false
                resetCreateSession()
                return render()
            }
            if (action === 'browse-import') {
                const id = ++revision
                const picked = await post('/api/app/pick_folder', draft.importSource ? { initial: draft.importSource } : {})
                if (!d.isConnected || id !== revision) return
                if (!picked.ok) $('.ps-status').textContent = picked.error || ''
                else if (picked.data?.path) {
                    draft.importSource = picked.data.path
                    draft.importKind = ''
                    render()
                }
            }
        }
        loadElsewhere()
        $('[data-imp-source]')?.focus({ preventScroll: true })
    }
    let miniChoice = ''
    const render = (show = false) => {
        if (cardMode === 'clone') return renderClone()
        if (cardMode === 'import') return renderImport()
        const colors = Face.tabs.filter(t => t.id !== 'bangs')
            .flatMap(t => Face.colors(state.face, t.id).map(v => ({ ...v, tab: t.id })))
        const color = colors.find(c => c.tab + '.' + c.id === miniChoice) || colors[0]
        ++revision
        const m = model()
        const submitReady = canSubmitNewPartner({ name: draft.name, busy, canCreate })
        d.classList.remove('bw-dlg', 'ps-wide', 'owner-prof-dialog')
        d.classList.add('ps-card')
        d.setAttribute('aria-label', tt('新建伙伴', 'New partner'))
        d.innerHTML = `${stepBarHtml || ''}<h5><span>${tt('新建伙伴','New partner')}</span>${ic('moreVert', tt('更多', 'More'), { attrs: 'data-ps="more"' })}</h5>
          <div class="ps-body">
            <label><span>${tt('模型','Model')}</span>${models.modelTriggerHtml({
                label: draft.modelId ? (models.modelLabel(m) || draft.modelId) : tt(`跟随默认 · ${defaultModelLabel}`, `Default · ${defaultModelLabel}`),
                attrs: `data-model data-value="${esc(draft.modelId)}"`,
            })}</label>
            <div class="ps-name">
              <button type="button" data-portrait aria-label="${tt('更换头像','Change avatar')}" aria-expanded="false">
                <img alt="" src="${esc(state.upload || Face.url(state.face, 132, document.documentElement.dataset.theme === 'dark'))}">
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M3 7h4l2-3h6l2 3h4v13H3z"/><circle cx="12" cy="13" r="4"/></svg>
              </button>
              <div class="ps-pop" role="dialog" aria-label="${tt('更换头像','Change avatar')}" hidden>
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
            <label class="ps-soul"><span>${tt('人设','Persona')}</span>
              <textarea class="field" rows="3" data-soul placeholder="${tt('可选，描述一下 TA 的人设和工作习惯','Optional persona and habits')}">${esc(draft.soul)}</textarea></label>
            <div class="ps-project"><span>${tt('项目','Project')}</span>${label('folder', esc(draft.folder || tt('选择文件夹…','Choose folder…')))}
              ${draft.folder ? ic('close', tt('取消关联','Unlink'), { attrs: 'data-ps="unlink"' }) : ''}
            </div>
          </div>
          <div class="ps-status" role="status"></div>
          <div class="ps-foot">
            ${onboarding && onBack ? label('back', tt('上一步', 'Back')) : ''}
            ${label('cancel', onboarding ? tt('稍后创建', 'Later') : tt('取消', 'Cancel'), 'data-cancel')}
            <button type="button" class="btn" data-create ${submitReady ? '' : 'disabled'}>${tt('创建','Create')}</button>
          </div>`
        const pop = $('.ps-pop')
        const toggle = open => {
            pop.hidden = !open
            if (open) {
                const trigger = $('[data-portrait]').getBoundingClientRect()
                const dialogRect = d.getBoundingClientRect()
                const bounds = {
                    top: 0,
                    bottom: globalThis.innerHeight || dialogRect.bottom || 760,
                }
                const h = pop.getBoundingClientRect().height || pop.offsetHeight || 280
                const pos = positionPortraitPopover(trigger, h, bounds, 6)
                pop.style.top = pos.offsetTop + 'px'
                pop.dataset.placement = pos.placement
                pop.querySelector('[aria-pressed=true]')?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' })
            }
            $('[data-portrait]').setAttribute('aria-expanded', String(open))
        }
        if (show) {
            toggle(true)
            pop.querySelector('[data-ps=done]')?.focus({ preventScroll: true })
        } else $('[data-name]')?.focus({ preventScroll: true })
        const tint = value => {
            state = applyBirthAvatarAction(state, 'tint', { tab: color.tab, channel: color.id, value })
            cachedPngBlob = null
            render(true)
        }
        if (pop.querySelector('input[type=color]')) pop.querySelector('input[type=color]').onchange = e => tint(e.target.value)
        $('[data-name]').oninput = e => {
            draft.name = e.target.value
            targetId = ''
            resetCreateSession()
            $('[data-create]').disabled = !canSubmitNewPartner({ name: draft.name, busy, canCreate })
        }
        $('[data-soul]').oninput = e => {
            draft.soul = e.target.value
            resetCreateSession()
        }
        $('[data-ps-upload]').onchange = async e => {
            const file = e.target.files[0]
            if (!file) return
            const id = ++revision
            try {
                if (!validUpload(file)) throw new Error(uploadError())
                const png = await imageFileToPngDataUrl(file, 512)
                if (d.isConnected && id === revision) {
                    state = applyBirthAvatarAction(state, 'upload', { dataUrl: png })
                    cachedPngBlob = null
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
                resetCreateSession()
                state = applyBirthModelChange(state, modelName(model()))
                render()
                $('[data-model]')?.focus()
            },
        })
        d.onkeydown = e => {
            if (e.key === 'Enter') {
                e.stopPropagation()
                if ((e.metaKey || e.ctrlKey) && !e.isComposing && e.keyCode !== 229) {
                    e.preventDefault()
                    submit()
                }
            }
            if (e.key === 'Escape' && !pop.hidden) {
                e.stopPropagation()
                toggle(false)
                $('[data-portrait]')?.focus()
            }
        }
        d.onclick = async e => {
            if (busy) return
            if (e.target.closest('[data-portrait]')) return toggle(pop.hidden)
            if (!pop.contains(e.target)) toggle(false)
            if (e.target.closest('[data-create]')) return submit()
            const action = e.target.closest('[data-ps]')?.dataset.ps
            if (action === 'back' && onBack) return onBack(capture())
            if (action === 'cancel') return created ? finish() : (onSkip ? onSkip() : closeDialog())
            if (action === 'mini') {
                miniChoice = e.target.closest('button').dataset.value
                return render(true)
            }
            if (action === 'tint') return tint(e.target.closest('button').dataset.value)
            if (action === 'done') {
                toggle(false)
                return $('[data-portrait]')?.focus()
            }
            if (action === 'edit') {
                ++revision
                d.classList.replace('ps-card', 'ps-wide')
                d.onclick = null
                d.onkeydown = null
                const copy = structuredClone(state)
                let editHandle = null
                editHandle = editor(d, copy, {
                    title: draft.name.trim() || tt('装扮','Customize'),
                    onSave: () => {
                        editHandle?.dispose?.()
                        state = applyBirthAvatarAction(state, 'customize', { state: copy })
                        cachedPngBlob = null
                        render()
                    },
                    onBack: () => {
                        editHandle?.dispose?.()
                        render()
                    },
                })
                return refocus(d)
            }
            if (action === 'random') {
                state = applyBirthAvatarAction(state, 'generate', { model: modelName(model()) })
                cachedPngBlob = null
                return render(true)
            }
            if (action === 'free') {
                state = applyBirthAvatarAction(state, 'shuffle')
                cachedPngBlob = null
                return render(true)
            }
            if (action === 'upload') {
                toggle(false)
                return $('[data-ps-upload]')?.click()
            }
            if (action === 'folder') {
                const id = ++revision
                const picked = await post('/api/app/pick_folder', draft.folder ? { initial: draft.folder } : {})
                if (!d.isConnected || id !== revision) return
                if (!picked.ok) $('.ps-status').textContent = picked.error || ''
                else if (picked.data?.path) {
                    draft.folder = picked.data.path
                    resetCreateSession()
                    render()
                }
            }
            if (action === 'unlink') {
                draft.folder = ''
                resetCreateSession()
                render()
            }
            if (action === 'more') menu($('[data-ps=more]'), [
                ...(app.identities?.length ? [{
                    label: tt('从伙伴复制', 'Clone partner'), icon: 'copy', run: () => {
                        cardMode = 'clone'
                        verifiedSourcePerms = false
                        resetCreateSession()
                        render()
                    },
                }] : []),
                {
                    label: tt('导入', 'Import'), icon: 'download', run: () => {
                        cardMode = 'import'
                        verifiedSourcePerms = false
                        resetCreateSession()
                        render()
                    },
                },
            ], { align: 'end', label: tt('更多', 'More') })
        }
    }
    render()
    return d
}

export async function openNewPartnerDialog(app, { initial = {}, onAddProvider = null } = {}) {
    const [gotModels, appStatus] = await Promise.all([
        get('/api/app/models'),
        get('/api/app'),
    ])
    const allModels = (gotModels && gotModels.models) || []
    const llm = (appStatus && appStatus.llm) || {}
    const defaultModelLabel = models.modelLabel(models.resolveDefaultEntry(allModels, { llm })) || tt('未配置', 'Not set')
    const d = dialog('', { cls: 'ps-card' })
    if (!d.isConnected) return null
    return mountNewPartner(app, d, {
        initial,
        allModels,
        llm,
        defaultModelLabel,
        onAddProvider,
        reopen: (next) => openNewPartnerDialog(app, { initial: next, onAddProvider }),
    })
}
