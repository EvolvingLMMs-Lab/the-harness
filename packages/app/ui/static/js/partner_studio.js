import { Face } from './partner_face.js'
import { UPLOAD_BYTES, dressing, faceOf, initialFace, portraitPng, validUpload } from './partner_recipe.js'
import { esc, tt } from './i18n.js'
import { post } from './api.js'
import { icon } from './icons.js'
import { label as keyLabel } from './keys.js'
import { avatarPayload, avatarUrl, currentPortraitUrl, imageFileToPngDataUrl } from './avatars.js'

export const nameOf = item => tt(item.zh, item.en)
export const label = (action, title, extra = '') =>
    `<button type="button" class="btn quiet" data-ps="${action}" ${extra}>${title}</button>`
export const uploadInput = '<input type="file" hidden accept="image/png,image/jpeg,image/webp" data-ps-upload>'
const palette = ['#242533','#53443f','#a77052','#eda868','#ffe3b5','#f9f3df','#ffc7c8','#d85558','#ac5373','#714478','#aa8cdf','#4b61af','#649cde','#9ec8f0','#429e9a','#9ab26f']
export const inks = (action, color, pressed = () => false) => `<div class="ps-inks">${palette.map(hex => label(action, '', `title="${hex}" aria-label="${hex}" data-value="${hex}" style="background:${hex}" aria-pressed="${pressed(hex)}"`)).join('')}
    <input type="color" value="${color.value}" aria-label="${tt('自定义颜色', 'Custom color')}"></div>`
// Why a file is not taken as a picture: it is too large, or of another kind; without the file, what is taken.
export const uploadError = (file) => (!file ? tt('请选择 8 MB 以内的 PNG、JPEG 或 WebP', 'Choose a PNG, JPEG or WebP up to 8 MB')
    : file.size > UPLOAD_BYTES ? tt(`图片有 ${(file.size / 1024 ** 2).toFixed(1)} MB，最大 8 MB`, `The picture is ${(file.size / 1024 ** 2).toFixed(1)} MB; the most is 8 MB`)
        : tt('格式不对，请选择 PNG、JPEG 或 WebP', 'This format is not supported. Choose a PNG, JPEG or WebP'))
export const randomize = (face, model) => model === undefined
    ? Face.random(face, crypto.randomUUID())
    : { ...initialFace(model), birthSeed: face.birthSeed }
const sources = new Map()

// Inputs and actions belong to this mount, including after an identity switch.
// A draft becomes visible elsewhere only after the host confirms its write.
export function editor(host, state, { title, onChange, onBack, onSave, existingId = '' }) {
    const view = document.createElement('section')
    view.className = 'ps-studio'
    const $ = selector => view.querySelector(selector)
    let pending = false, ticket = 0
    const active = () => host.contains(view)
    const say = (text, wrong = false) => { const line = $('.ps-status'); line.textContent = text; line.classList.toggle('c-failed', wrong); line.setAttribute('role', wrong ? 'alert' : 'status') }
    const refresh = (face, upload = '') => {
        ++ticket
        changed(state)
        Object.assign(state, { face, currentPortrait: '', upload, manual: true })
        onChange?.()
        draw()
    }
    const back = (from, to) => { if (step(state, from, to)) { ++ticket; onChange?.(); draw() } }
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
        const stepped = (action, name, keys, list) => label(action, icon(action, 15), `aria-label="${name}" data-tip="${name}" data-keys="${keyLabel(keys)}" ${list.length ? '' : 'disabled'}`)
        view.innerHTML = `<header><strong>${esc(title)}</strong>
            ${stepped('undo', tt('撤销', 'Undo'), 'mod+z', state.undo)}${stepped('redo', tt('重做', 'Redo'), 'mod+shift+z', state.redo)}
            ${label('back', existingId ? tt('还原','Revert') : tt('返回','Back'), existingId ? (state.manual ? '' : 'disabled') : 'data-cancel')}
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
                  ${inks('color', color, hex => !liveId && !upload && hex === color.value)}</div>`}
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
                if (!validUpload(file)) throw new Error(uploadError(file))
                const png = await imageFileToPngDataUrl(file, 512)
                if (active() && id === ticket && !pending) refresh(face, png)
            } catch (err) { if (active() && id === ticket) say(err.message, true) }
        }
        view.onclick = async e => {
            const button = e.target.closest('[data-ps]')
            if (!button || pending) return
            const { ps, value } = button.dataset
            if (ps === 'back') return onBack()
            if (ps === 'undo') return back('undo', 'redo')
            if (ps === 'redo') return back('redo', 'undo')
            if (ps === 'save') {
                if (existingId && !state.manual) return
                pending = true
                view.inert = true
                ++ticket
                say(tt('保存中…', 'Saving…'))
                try {
                    const status = await onSave()
                    if (active()) {
                        if (existingId) draw()
                        say(status || tt('已保存', 'Saved'))
                    }
                } catch (err) {
                    if (active()) say(err.message || tt('保存失败，请重试','Could not save. Try again'), true)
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
    view.onkeydown = e => {
        if (!(e.ctrlKey || e.metaKey) || e.altKey || e.key.toLowerCase() !== 'z' || pending) return
        e.preventDefault()
        back(...(e.shiftKey ? ['redo', 'undo'] : ['undo', 'redo']))
    }
    host.replaceChildren(view)
    draw()
}

export const fresh = (face, upload = '') => ({ face, upload, tab:'hair', channel:'', filter:'', manual:false, undo:[], redo:[] })

// The looks before and after the one that is shown. What was undone cannot be done again once another change is made.
const STEPS = 50
const look = ({ face, upload, currentPortrait, manual }) => ({ face, upload, currentPortrait, manual })
export function changed(state) {
    state.undo = [...state.undo, look(state)].slice(-STEPS)
    state.redo = []
}
export function step(state, from, to) {
    const next = state[from].pop()
    if (!next) return false
    state[to].push(look(state))
    Object.assign(state, next)
    return true
}

// What is given to a partner by the edits, as the host takes it. What covers its look, a picture or an
// outfit that is `shown`, goes off when another look is put on.
export function outfitChange(state) {
    if (state.upload) return {}
    const change = dressing(state.was, state.face, state.accessories)
    const covering = state.accessories.filter(one => one.picture || state.shown && one.asset).map(one => one.name)
    return { accessories: { ...change, take_off: [...new Set([...change.take_off, ...covering])] } }
}

// What became of it, in the words of the page.
export function outfitStatus(result) {
    if (result?.waits) return tt('已保存，待更换', 'Saved. Change pending')
    if (result?.refused?.length) return result.refused.some(one => one.program === 'wear') ? tt('已送到，未戴上', 'Given, not worn') : tt('未摘下', 'Not taken off')
    return tt('已保存', 'Saved')
}

export async function mountAppearance(app, host) {
    const { identity } = app
    if (!identity?.id) return
    const { id } = identity
    const keyOf = accessories => id + '/' + JSON.stringify(accessories || null)
    // What the partner wears now. A picture has no parts to choose, so what is under it is offered.
    const worn = async row => {
        const accessories = Array.isArray(row.accessories) ? row.accessories : null
        const state = fresh(faceOf(accessories || []))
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
        title: tt('形象', 'Look'),
        existingId: id,
        onChange: () => sources.set(key, structuredClone(state)),
        onBack: () => {
            sources.delete(key)
            return mountAppearance(app, host)
        },
        onSave: async () => {
            const png = state.upload || await portraitPng(state.face)
            if (!png.startsWith('data:image/png;base64,')) throw new Error(tt('请重新选图', 'Choose another image'))
            const change = outfitChange(state)
            const result = await post('/api/app/avatar', {
                identity: id, wear: true, ...change, ...avatarPayload({ upload: state.upload, recipe: png }),
            })
            if (!result.ok) throw new Error(result.error || tt('保存失败，请重试', 'Save failed. Try again'))
            sources.delete(key)
            key = keyOf(result.data?.accessories)
            // While its world is stopped the page shows what is to be worn then.
            if (result.data?.waits) {
                const { take_off, wear: on } = change.accessories || { take_off: state.accessories.filter(one => one.picture).map(one => one.name), wear: [{ name: 'picture', picture: true }] }
                Object.assign(state, { manual: false, undo: [], redo: [], currentPortrait: '', shown: false, was: state.face, accessories: [...state.accessories.filter(one => !take_off.includes(one.name)), ...on] })
            } else Object.assign(state, await worn({ ...identity, ...result.data, id }))
            await app.reloadIdentities?.()
            app.refreshShell?.()
            return outfitStatus(result.data)
        },
    })
}
