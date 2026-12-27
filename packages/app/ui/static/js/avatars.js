// The one portrait of a partner, wherever it is drawn: the outfit it wears, else the look that was
// saved for it or that it was born with, with the accessories it has in its world, else its uploaded picture,
// else its initial.
import { esc, tt } from './i18n.js'
import { icon } from './icons.js'
import { sessionKey } from './api.js'

export function avatarUrl(identity) {
    if (!identity || !identity.id || !identity.has_avatar) return ''
    const q = new URLSearchParams({ identity: identity.id })
    if (identity.avatar_mtime) q.set('v', String(identity.avatar_mtime))
    const tok = sessionKey()
    if (tok) q.set('token', tok)
    return `/api/app/avatar?${q.toString()}`
}

export function avatarPayload({ upload, recipe }) {
    return { avatar_source: upload ? 'uploaded' : 'generated', avatar_png_b64: upload || recipe }
}

const hasMounts = row => Array.isArray(row?.iris_mounts) && row.iris_mounts.length > 0
const canProject = row => row?.avatar_source === 'generated' && row.iris_skin?.iris_genome && hasMounts(row)
const theme = () => globalThis.document?.documentElement?.dataset?.theme === 'light' ? 'light' : 'dark'

// The host verifies the assets. A changed pose, opacity or seed must invalidate
// the portrait even when the asset bytes and the fallback PNG stay the same.
function mountRevision(row) {
    const skin = row.iris_skin
    return [skin?.skin_hash || skin, row.iris_mounts.map(entry => {
        const asset = entry?.asset
        return [asset?.asset_id, asset?.content_hash || asset?.descriptor, asset?.instance_seed, entry?.mount]
    })]
}

function revision(row, includeTheme) {
    return JSON.stringify([row?.id, row?.avatar_source, !!row?.has_avatar, row?.avatar_mtime,
        includeTheme && isDrawn(row) ? [row?.has_avatar ? null : theme(), row?.name, row?.accessories, looks.get(lookKey(row))?.loaded] : null,
        canProject(row) ? [includeTheme ? theme() : null, mountRevision(row)] : null])
}

export const avatarRevision = row => revision(row, true)

// A studio save supersedes the outfit visible at edit time. Remember just
// its digest on the recipe so a later change of mounts can go live again.
export async function mountFingerprint(row) {
    if (!hasMounts(row)) return
    const bytes = new TextEncoder().encode(JSON.stringify(mountRevision(row)))
    const digest = await crypto.subtle.digest('SHA-256', bytes)
    return Array.from(new Uint8Array(digest), n => n.toString(16).padStart(2, '0')).join('')
}

export function portraitUrl(runtime, identity, size, theme) {
    if (!canProject(identity)) return ''
    try {
        const frame = runtime.projectIrisEmbodiment({
            schema: 'skin-mount-v2', skin: identity.iris_skin, mounts: identity.iris_mounts,
        }, { target: 'projected_2d', viewport_px: Math.min(2048, Math.max(16, Math.round(size))), theme })
        // Empty, lens-only or detached outfits still project two isolated eyes.
        // Require actual backing art under both eyes, independent of asset names.
        const eyes = frame.layers.filter(layer => layer.kind === 'eye')
        if (eyes.length !== 2 || frame.eyes.some(eye => !eye.bean)) return ''
        const layers = frame.layers.filter(layer => layer.kind === 'asset' && !layer.frame_missing
            && layer.opacity > 0 && layer.z < eyes[0].z)
        const { unit, units_per_frame_unit } = runtime.CONVENTION
        const scale = unit * units_per_frame_unit
        for (const { matrix } of eyes) {
            const hit = runtime.hitTestIrisProjection({ ...frame, layers }, matrix[4] / scale, -matrix[5] / scale)
            if (hit.part !== 'asset') return ''
        }
        return 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(runtime.renderIrisSvg(frame))
    } catch { return '' }
}

// The recipe that a saved picture was drawn from, null if there is none in it.
const recipes = new Map()
function recipeOf(url) {
    if (recipes.has(url)) return recipes.get(url)
    const found = (async () => {
        const { readRecipe } = await import('./partner_recipe.js')
        const r = await fetch(url, { credentials: 'same-origin' })
        if (!r.ok) throw new Error('Avatar unavailable')
        return readRecipe(new Uint8Array(await r.arrayBuffer()))
    })()
    if (recipes.size >= 64) recipes.delete(recipes.keys().next().value)
    recipes.set(url, found)
    found.catch(() => { if (recipes.get(url) === found) recipes.delete(url) })
    return found
}

const portraits = new Map()
let nextSlot = 0
function portrait(identity, runtime) {
    const key = revision(identity, false)
    if (portraits.has(key)) return portraits.get(key)
    const entry = { urls: new Map() }
    const load = async () => {
        const url = avatarUrl(identity)
        if (url) {
            const recipe = await recipeOf(url)
            if (recipe?.mountFingerprint && recipe.mountFingerprint === await mountFingerprint(identity)) return
        }
        entry.runtime = runtime || await import('/api/app/iris_projection_runtime.mjs')
    }
    entry.ready = load().catch(() => {
        if (portraits.get(key) === entry) portraits.delete(key)
    }).finally(() => { entry.loaded = true })
    if (portraits.size >= 32) portraits.delete(portraits.keys().next().value)
    portraits.set(key, entry)
    return entry
}

function projected(entry, identity, size) {
    if (!entry.runtime) return ''
    const key = theme() + '/' + size
    if (!entry.urls.has(key)) entry.urls.set(key, portraitUrl(entry.runtime, identity, size, theme()))
    return entry.urls.get(key)
}

export async function currentPortraitUrl(identity, size, runtime) {
    if (!canProject(identity)) return ''
    const entry = portrait(identity, runtime)
    await entry.ready
    return projected(entry, identity, size)
}

// Drawing a face takes several milliseconds and the drawing itself is large, so each is made once
// per theme, one after another between frames, and named by a short address. A saved look is the same in both themes.
const looks = new Map(), shownLook = new Map()
let studio, line = Promise.resolve()
const isDrawn = row => !row?.has_avatar || row.avatar_source === 'generated'
const lookKey = row => JSON.stringify([row?.id, row?.has_avatar ? row.avatar_mtime || 0 : null, row?.accessories])
function look(identity) {
    const key = lookKey(identity)
    let entry = looks.get(key)
    if (!entry) {
        const { id, accessories } = identity, url = avatarUrl(identity)
        entry = { urls: new Map(), themed: !url }
        const saved = url ? recipeOf(url) : null
        saved?.catch(() => {})
        entry.ready = line = line.then(async () => {
            studio ||= Promise.all([import('./partner_recipe.js'), import('./partner_face.js')]).catch(err => { studio = undefined; throw err })
            const [{ birthFace, wearing }, { Face }] = await studio
            const face = url ? await saved : birthFace(id)
            await new Promise(resolve => setTimeout(resolve))
            if (!face) return
            const worn = wearing(face, accessories)
            entry.draw = dark => Face.url(worn, 384, dark)
            lookUrl(entry)
        }).catch(() => { if (looks.get(key) === entry) looks.delete(key) }).finally(() => { entry.loaded = true })
        if (looks.size >= 256) looks.delete(looks.keys().next().value)
        looks.set(key, entry)
    }
    shownLook.set(identity.id, entry)
    return entry
}
function lookUrl(entry) {
    if (!entry.draw) return ''
    const now = entry.themed && theme()
    if (!entry.urls.has(now)) {
        const svg = decodeURIComponent(entry.draw(now === 'dark').split(',').slice(1).join(','))
        entry.urls.set(now, URL.createObjectURL(new Blob([svg], { type: 'image/svg+xml' })))
    }
    return entry.urls.get(now)
}

const badge = identity => {
    const letter = [...String(identity?.name || identity?.id || '').trim()][0]
    return `<span class="gh-badge" aria-hidden="true">${letter ? esc(letter.toUpperCase()) : icon('user', 14)}</span>`
}

export function renderAvatarHtml(identity, { size = 26, previewDataUrl = '' } = {}) {
    const image = (src, data = '') => `<img class="gh-img" src="${esc(src)}" width="${size}" height="${size}" alt=""`
        + (data ? ` data-${data}-id="${esc(identity.id)}">` : '>')
    if (previewDataUrl) return image(previewDataUrl)
    if (!identity?.id) return badge(identity)
    const url = avatarUrl(identity)
    const drawn = isDrawn(identity) ? look(identity) : null
    const saved = () => {
        const src = drawn && lookUrl(drawn)
        return src ? image(src, 'birth') : url ? image(url) : badge(identity)
    }
    const live = canProject(identity) ? portrait(identity) : null
    const render = () => {
        const src = live && projected(live, identity, size)
        return src ? image(src, 'iris') : saved()
    }
    const waiting = [drawn, live].filter(entry => entry && !entry.loaded)
    if (!waiting.length) return render()
    // A late load may only replace its original slot, never a newly selected identity.
    const slot = ++nextSlot
    Promise.all(waiting.map(entry => entry.ready)).then(() => globalThis.requestAnimationFrame?.(() => {
        for (const el of document.querySelectorAll(`[data-iris-slot="${slot}"]`)) el.outerHTML = render()
    }))
    return `<span class="gh-wait" data-iris-slot="${slot}"></span>`
}

// Each theme change supersedes all pending repaints, including for identities
// that now use a saved picture. A connected node may also have been repurposed.
let portraitRefresh = 0
export function refreshPortraitTheme(identities) {
    const request = ++portraitRefresh
    for (const img of document.querySelectorAll('img[data-birth-id]')) {
        const src = shownLook.has(img.dataset.birthId) && lookUrl(shownLook.get(img.dataset.birthId))
        if (src) img.src = src
    }
    for (const img of document.querySelectorAll('img[data-iris-id]')) {
        const id = img.dataset.irisId
        const row = identities.find(item => item.id === id)
        if (!canProject(row)) continue
        const previous = img.src
        const size = Number(img.getAttribute('width')) || 384
        currentPortraitUrl(row, size).then(src => {
            if (!src || request !== portraitRefresh || !img.isConnected) return
            if (img.dataset.irisId !== id || img.src !== previous || row.id !== id || !canProject(row)) return
            img.src = src
        })
    }
}

// Center-crop any user-selected image (PNG/JPEG/WebP/GIF) onto a 256x256 PNG data URL
// so uploads are crisp, lightweight, and 100% compatible with Character Card V3 PNG export.
export function imageFileToPngDataUrl(file, size = 256) {
    return new Promise((resolve, reject) => {
        if (!file || !String(file.type || '').startsWith('image/')) {
            return reject(new Error(tt('请选择图片文件（PNG / JPG / WebP）', 'Select an image file (PNG, JPG, or WebP)')))
        }
        const reader = new FileReader()
        reader.onerror = () => reject(new Error(tt('无法读取该图片', 'Could not read image file')))
        reader.onload = () => {
            const img = new Image()
            img.onerror = () => reject(new Error(tt('不支持的图片格式', 'Unsupported image format')))
            img.onload = () => {
                const canvas = document.createElement('canvas')
                canvas.width = size
                canvas.height = size
                const ctx = canvas.getContext('2d')
                const side = Math.min(img.naturalWidth || img.width, img.naturalHeight || img.height)
                const sx = Math.max(0, ((img.naturalWidth || img.width) - side) / 2)
                const sy = Math.max(0, ((img.naturalHeight || img.height) - side) / 2)
                ctx.clearRect(0, 0, size, size)
                ctx.drawImage(img, sx, sy, side, side, 0, 0, size, size)
                resolve(canvas.toDataURL('image/png'))
            }
            img.src = String(reader.result || '')
        }
        reader.readAsDataURL(file)
    })
}
