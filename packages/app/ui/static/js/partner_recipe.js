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

// What a partner wears are objects in its world, each with the `decor` and the `colors` it is drawn
// by (harness_agent.agent.accessories); the list is null until its world has said it. A recipe has only what
// was worn when it was drawn.
export function wearing(face, accessories) {
    if (!Array.isArray(accessories)) return face
    const colors = Object.fromEntries(Object.entries(face.colors).filter(([key]) => !key.startsWith('decor.')))
    const bare = { ...face, decor: [], colors }
    const known = new Set(Face.options(bare, 'decor').map(option => option.id))
    const worn = accessories.filter(one => known.has(one.decor))
    for (const one of worn) for (const [part, color] of Object.entries(one.colors || {})) colors['decor.' + part] = color
    return { ...bare, decor: [...new Set(worn.map(one => one.decor))] }
}

const partsOf = { sun: ['sun', 'sunCore'] }
export const wornBy = face => face.decor.map(decor => {
    const colors = (partsOf[decor] || [decor]).filter(part => face.colors['decor.' + part]).map(part => [part, face.colors['decor.' + part]])
    return { name: decor, decor, ...(colors.length ? { colors: Object.fromEntries(colors) } : {}) }
})

// What was changed of `accessories` from the face `was` to `face`: the names to take off, and what to wear.
// One of another color takes the place of the one before. What the look cannot show stays on.
export function dressing(was, face, accessories) {
    const before = (Array.isArray(accessories) ? accessories : wornBy(was)).filter(one => was.decor.includes(one.decor))
    const now = wornBy(face)
    const looks = one => JSON.stringify([one.decor, Object.entries(one.colors || {}).sort()])
    const has = (list, one) => list.some(other => looks(other) === looks(one))
    return {
        take_off: before.filter(one => !has(now, one)).map(one => one.name),
        wear: now.filter(one => !has(before, one)).map(one => ({ ...one, name: before.find(other => other.decor === one.decor)?.name || one.name })),
    }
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

function validate(recipe) {
    if (recipe?.version !== 6 || recipe.variation !== 1 || !Number.isInteger(recipe.template)
        || recipe.template < -1 || recipe.template > 7 || !/^[a-z0-9-]{1,64}$/i.test(recipe.seed)
        || typeof recipe.seed !== 'string' || typeof recipe.birthSeed !== 'string'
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
    if (typeof recipe.mountFingerprint === 'string' && /^[0-9a-f]{64}$/.test(recipe.mountFingerprint)) {
        face.mountFingerprint = recipe.mountFingerprint
    }
    return face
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
                return validate(JSON.parse(new TextDecoder().decode(bytes.subarray(i + 8, i + 8 + n))))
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
