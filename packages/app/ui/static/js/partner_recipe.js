import { Face } from './partner_face.js'

export function newId(name, identities) {
    const text = String(name).trim().toLowerCase().replace(/[^a-z0-9_-]+/g, '-').replace(/^-+|-+$/g, '')
    const base = /^[a-z0-9]/.test(text) ? text.slice(0, 40) : 'partner-' + crypto.randomUUID().slice(0, 8)
    const taken = new Set(identities.map(a => a.id))
    let id = base, n = 1
    while (taken.has(id)) id = base + '-' + ++n
    return id
}

export const validUpload = file => file?.size > 0 && file.size <= 8 * 1024 ** 2
    && ['image/png', 'image/jpeg', 'image/webp'].includes(file.type)

// The first of a model's names that belongs to a family with a look of its own.
export function faceModel(names) {
    const known = names.filter(Boolean)
    return known.find(name => Face.template(name) >= 0) || known[0] || ''
}

export function initialFace(model, seed = crypto.randomUUID()) {
    const face = Face.make(model, seed)
    face.model = Face.template(model) < 0 ? '' : Face.family(model)
    return face
}

// A partner without a saved look has the one its id gives it: the same everywhere, and the same
// after its model is changed.
export function birthFace(id) {
    const seed = [...String(id)].reduce((h, c) => (31 * h + c.codePointAt(0)) >>> 0, 17).toString(16)
    return initialFace('', seed)
}

export function switchFace(face, model, manual) {
    if (manual || Face.template(model) === face.template) return face
    return { ...initialFace(model, face.seed), birthSeed: face.birthSeed }
}

export function positionPortraitPopover(triggerRect, popHeight, boundsRect, gap = 6) {
    const tTop = Number(triggerRect?.top ?? 0)
    const tBottom = Number(triggerRect?.bottom ?? tTop)
    const h = Math.max(0, Number(popHeight) || 0)
    const bTop = Number(boundsRect?.top ?? 0)
    const bBottom = Number(boundsRect?.bottom ?? (tBottom + h + gap * 2))
    const belowTop = tBottom + gap
    const aboveTop = tTop - h - gap
    let top = belowTop
    let placement = 'below'
    if (belowTop + h <= bBottom - gap) {
        top = belowTop
        placement = 'below'
    } else if (aboveTop >= bTop + gap) {
        top = aboveTop
        placement = 'above'
    } else {
        const minTop = bTop + gap
        const maxTop = Math.max(minTop, bBottom - h - gap)
        top = Math.max(minTop, Math.min(belowTop, maxTop))
        placement = top < tTop ? 'above' : 'clamped'
    }
    return { top, offsetTop: top - tTop, placement }
}

export function applyBirthModelChange(state, modelLabel) {
    if (!state || state.manual || state.upload) return state
    const nextFace = switchFace(state.face, modelLabel, false)
    if (nextFace === state.face) return state
    return { ...state, face: nextFace }
}

export function applyBirthAvatarAction(state, action, payload = {}) {
    if (!state) return state
    if (action === 'generate') {
        const nextFace = { ...initialFace(payload.model || '', payload.seed), birthSeed: state.face.birthSeed }
        return {
            ...state,
            face: nextFace,
            upload: '',
            tab: 'hair',
            channel: '',
            filter: '',
            manual: false,
        }
    }
    if (action === 'shuffle') {
        const nextFace = Face.random(state.face, payload.seed || crypto.randomUUID())
        return {
            ...state,
            face: nextFace,
            upload: '',
            tab: 'hair',
            channel: '',
            filter: '',
            manual: true,
        }
    }
    if (action === 'tint') {
        return {
            ...state,
            face: Face.tint(state.face, payload.tab, payload.channel, payload.value),
            upload: '',
            manual: true,
        }
    }
    if (action === 'upload') {
        return {
            ...state,
            upload: String(payload.dataUrl || ''),
            manual: true,
        }
    }
    if (action === 'customize') {
        const next = payload.state || payload
        return {
            ...state,
            ...(next.face ? { face: next.face } : {}),
            ...(next.upload !== undefined ? { upload: next.upload } : {}),
            ...(next.tab ? { tab: next.tab } : {}),
            ...(next.channel !== undefined ? { channel: next.channel } : {}),
            ...(next.filter !== undefined ? { filter: next.filter } : {}),
            manual: next.manual !== undefined ? Boolean(next.manual) : true,
        }
    }
    return state
}

export function canSubmitNewPartner({ name, busy = false, canCreate = true } = {}) {
    return Boolean(canCreate && !busy && String(name ?? '').trim().length > 0)
}

export function dataUrlToBlob(dataUrl) {
    const raw = String(dataUrl || '')
    const match = raw.match(/^data:([^;,]+);base64,(.+)$/i)
    if (!match) throw new Error('Invalid base64 data URL')
    const mime = match[1] || 'image/png'
    const b64 = match[2]
    const bin = typeof atob === 'function'
        ? atob(b64)
        : Buffer.from(b64, 'base64').toString('binary')
    const bytes = new Uint8Array(bin.length)
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i)
    return new Blob([bytes], { type: mime })
}

export function mergePartnerRoster(partnerRows, legacyRows) {
    const pList = Array.isArray(partnerRows)
        ? partnerRows
        : (Array.isArray(partnerRows?.partners) ? partnerRows.partners : (Array.isArray(partnerRows?.items) ? partnerRows.items : []))
    const lList = Array.isArray(legacyRows)
        ? legacyRows
        : (Array.isArray(legacyRows?.identities) ? legacyRows.identities : [])
    const legacyById = new Map()
    for (const item of lList) {
        if (item && item.id) legacyById.set(String(item.id), item)
    }
    const merged = []
    const seen = new Set()
    for (const row of pList) {
        if (!row || row.status === 'deleted') continue
        const id = String(row.id || row.partner_id || '').trim()
        if (!id || seen.has(id)) continue
        seen.add(id)
        const legacy = legacyById.get(id) || null
        const defaultModel = String(row.default_model || '').trim()
        const slashIdx = defaultModel.indexOf('/')
        const derivedProvider = slashIdx > 0 ? defaultModel.slice(0, slashIdx) : ''
        const derivedModel = slashIdx > 0 ? defaultModel.slice(slashIdx + 1) : defaultModel
        const avatarKind = row.avatar?.source || row.avatar?.kind || ''
        const avatarSource = legacy?.avatar_source || (avatarKind === 'uploaded' ? 'uploaded' : 'generated')
        const partnerAvatarUrl = typeof row.avatar?.url === 'string' && row.avatar.url.startsWith('/api/partners/')
            ? row.avatar.url
            : ''
        merged.push({
            ...(legacy || {}),
            ...row,
            id,
            partner_id: row.partner_id || id,
            name: row.display_name || row.name || legacy?.name || id,
            display_name: row.display_name || row.name || legacy?.name || id,
            model: legacy?.model || defaultModel || '',
            model_provider: legacy?.model_provider || derivedProvider,
            model_name: legacy?.model_name || (derivedProvider ? derivedModel : (legacy?.model_name || '')),
            default_model: defaultModel || legacy?.model || null,
            persona_summary: row.persona_summary ?? legacy?.persona_summary ?? '',
            workspace_dir: row.workspace_dir ?? legacy?.workspace_dir ?? null,
            avatar_source: avatarSource,
            has_avatar: Boolean(row.has_avatar || legacy?.has_avatar || partnerAvatarUrl),
            avatar_mtime: Math.max(Number(row.avatar_mtime) || 0, Number(legacy?.avatar_mtime) || 0),
            avatar: row.avatar && typeof row.avatar === 'object' ? row.avatar : (legacy?.avatar || {}),
            ...(legacy?.iris_skin ? { iris_skin: legacy.iris_skin } : {}),
            ...(legacy?.iris_mounts ? { iris_mounts: legacy.iris_mounts } : {}),
            ...(legacy?.current !== undefined ? { current: legacy.current } : {}),
            ...(legacy?.moved !== undefined ? { moved: legacy.moved } : {}),
        })
    }
    for (const legacy of lList) {
        if (!legacy || !legacy.id) continue
        const id = String(legacy.id)
        if (seen.has(id)) continue
        seen.add(id)
        merged.push(legacy)
    }
    return merged
}

// The host stores PNGs verbatim. An ancillary private PNG chunk carries only
// the drawing recipe. Older clients and uploaded pictures remain ordinary PNGs.
// The last uppercase letter marks it unsafe to copy after image transformations.
const signature = [137, 80, 78, 71, 13, 10, 26, 10]
const type = 0x67625243 // gbRC
const fields = ['version','variation','seed','birthSeed','template','hair','bangs','coveredHair','wear','face','eyes','decor','colors']
function crc(bytes) {
    let c = 0xffffffff
    for (const byte of bytes) {
        c ^= byte
        for (let i = 0; i < 8; i++) c = (c >>> 1) ^ ((c & 1) ? 0xedb88320 : 0)
    }
    return (c ^ 0xffffffff) >>> 0
}
export function addRecipe(bytes, face, mountFingerprint) {
    const recipe = Object.fromEntries(fields.map(key => [key, face[key]]))
    if (mountFingerprint) recipe.mountFingerprint = mountFingerprint
    const data = new TextEncoder().encode(JSON.stringify(recipe))
    if (data.length > 16384) throw new RangeError('recipe')
    const n = bytes.length - 12
    const out = new Uint8Array(bytes.length + 12 + data.length)
    const view = new DataView(out.buffer)
    out.set(bytes.subarray(0, n))
    view.setUint32(n, data.length)
    view.setUint32(n + 4, type)
    out.set(data, n + 8)
    view.setUint32(n + 8 + data.length, crc(out.subarray(n + 4, n + 8 + data.length)))
    out.set(bytes.subarray(n), n + data.length + 12)
    return out
}

export function validateAppearanceRecipe(recipe) {
    if (recipe?.version !== 6 || recipe.variation !== 1 || !Number.isInteger(recipe.template)
        || recipe.template < -1 || recipe.template > 7 || typeof recipe.seed !== 'string'
        || !/^[a-z0-9-]{1,64}$/i.test(recipe.seed) || typeof recipe.birthSeed !== 'string'
        || !/^[0-9a-f]{64}$/.test(recipe.birthSeed)
        || !Array.isArray(recipe.decor) || recipe.decor.length > 100
        || new Set(recipe.decor).size !== recipe.decor.length || !recipe.colors
        || typeof recipe.colors !== 'object' || Array.isArray(recipe.colors)) return null
    const face = Object.fromEntries(fields.filter(k => Object.hasOwn(recipe, k)).map(k => [k, recipe[k]]))
    for (const { id } of Face.tabs) {
        const options = new Set(Face.options(face, id).map(x => x.id))
        if (id === 'decor' ? face.decor.some(v => !options.has(v)) : !options.has(face[id])) return null
        if (id === 'hair' && face.coveredHair !== undefined && !options.has(face.coveredHair)) return null
    }
    for (const [key, value] of Object.entries(face.colors)) {
        if (!/^(hair|eyes|face|wear|decor)\.[a-zA-Z0-9_-]{1,64}$/.test(key)
            || typeof value !== 'string' || !/^#[a-fA-F0-9]{6}$/.test(value)) return null
    }
    const clean = { ...face, decor: [...face.decor], colors: { ...face.colors } }
    if (typeof recipe.mountFingerprint === 'string' && /^[0-9a-f]{64}$/.test(recipe.mountFingerprint)) {
        clean.mountFingerprint = recipe.mountFingerprint
    }
    return clean
}

export function canEditPartnerAppearance(app, partnerId) {
    const pid = String(partnerId || '').trim()
    const meId = String(app?.me?.participant_id || '').trim()
    const isSelf = Boolean(pid && meId && pid === meId)
    if (typeof app?.hasPermission === 'function') {
        if (app.me === null) return true
        return Boolean(app.hasPermission('partner.update') || (isSelf && app.hasPermission('profile.self')))
    }
    if (Array.isArray(app?.me?.permissions)) {
        const perms = app.me.permissions
        return perms.includes('partner.update') || (isSelf && perms.includes('profile.self'))
    }
    return true
}

export function shouldShowColorChannels(colors) {
    return Array.isArray(colors) && colors.length > 1
}

export function restorePartnerFace(identity, pngRecipe = null) {
    const fromServer = identity?.appearance?.source === 'uploaded'
        ? null
        : validateAppearanceRecipe(identity?.appearance?.recipe)
    if (fromServer) return fromServer
    const fromPng = validateAppearanceRecipe(pngRecipe)
    if (fromPng) return fromPng
    return birthFace(identity?.id || '')
}

export function resolveGridStepIndex(currentIndex, key, total, columns = 1) {
    const count = Math.max(0, Math.floor(Number(total) || 0))
    if (count === 0) return -1
    const cols = Math.max(1, Math.floor(Number(columns) || 1))
    const idx = Number.isInteger(currentIndex)
        ? Math.max(0, Math.min(count - 1, currentIndex))
        : 0
    if (key === 'ArrowLeft') return Math.max(0, idx - 1)
    if (key === 'ArrowRight') return Math.min(count - 1, idx + 1)
    if (key === 'ArrowUp') return Math.max(0, idx - cols)
    if (key === 'ArrowDown') return Math.min(count - 1, idx + cols)
    if (key === 'Home') return 0
    if (key === 'End') return count - 1
    return idx
}

export function readRecipe(bytes) {
    if (bytes.length > 2 * 1024 ** 2 || signature.some((v, i) => bytes[i] !== v)) return null
    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.length)
    for (let i = 8; i + 12 <= bytes.length;) {
        const n = view.getUint32(i)
        if (i + 12 + n > bytes.length) return null
        if (view.getUint32(i + 4) === type) {
            if (n > 16384 || crc(bytes.subarray(i + 4, i + 8 + n)) !== view.getUint32(i + 8 + n)) return null
            try {
                return validateAppearanceRecipe(JSON.parse(new TextDecoder().decode(bytes.subarray(i + 8, i + 8 + n))))
            } catch { return null }
        }
        i += 12 + n
    }
    return null
}

export async function portraitPng(face, mountFingerprint) {
    const img = new Image()
    img.src = Face.url(face, 512)
    await img.decode()
    const canvas = document.createElement('canvas')
    canvas.width = canvas.height = 512
    canvas.getContext('2d').drawImage(img, 0, 0, 512, 512)
    const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/png'))
    const bytes = addRecipe(new Uint8Array(await blob.arrayBuffer()), face, mountFingerprint)
    return new Promise((resolve, reject) => {
        const reader = new FileReader()
        reader.onload = () => resolve(reader.result)
        reader.onerror = () => reject(reader.error)
        reader.readAsDataURL(new Blob([bytes], { type: 'image/png' }))
    })
}
