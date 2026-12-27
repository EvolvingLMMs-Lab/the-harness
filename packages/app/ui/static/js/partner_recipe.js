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

// What a partner looks like is what it wears: objects in its world, each with the fields it is drawn by
// (harness_agent.agent.accessories). All that has `decor` is drawn, and of what has another field the
// last. What none of them has is not drawn.
const named = { hair: 'hair', wear: 'clothes', face: 'face', eyes: 'eyes' }
const also = { hair: ['bangs', 'coveredHair'] }
const seeds = {
    template: v => Number.isInteger(v) && v >= -1 && v <= 7,
    seed: v => typeof v === 'string' && /^[a-z0-9-]{1,64}$/i.test(v),
    birthSeed: v => typeof v === 'string' && /^[0-9a-f]{64}$/.test(v),
}
// All of one look have the same numbers. Without its face the rest is drawn as before; the eyes keep their pigment.
const from = { template: ['face', 'hair', 'wear', 'eyes'], seed: ['face', 'hair', 'wear', 'eyes'], birthSeed: ['eyes', 'face', 'hair', 'wear'] }
const isColor = v => typeof v === 'string' && /^#[a-fA-F0-9]{6}$/.test(v)
const colorsOf = (field, one) => Object.entries(one.colors && typeof one.colors === 'object' ? one.colors : {})
    .filter(([part, color]) => /^[a-zA-Z0-9_-]{1,64}$/.test(part) && isColor(color)).map(([part, color]) => [field + '.' + part, color])
const drawnBy = (field, accessories) => accessories.filter(one => Face.knows(field, one[field])).at(-1)

export function faceOf(accessories) {
    const last = Object.fromEntries(Object.keys(named).map(field => [field, drawnBy(field, accessories) || {}]))
    const face = { version: 6, variation: 1, template: -1, seed: '', birthSeed: '', hair: 'bare', wear: '', face: '', eyes: '', decor: [], colors: {} }
    for (const [name, fields] of Object.entries(from)) {
        const one = fields.map(field => last[field]).find(one => seeds[name](one[name]))
        if (one) face[name] = one[name]
    }
    for (const [field, one] of Object.entries(last)) {
        if (!one[field]) continue
        face[field] = one[field]
        for (const name of also[field] || []) if (Face.knows(field, one[name])) face[name] = one[name]
        Object.assign(face.colors, Object.fromEntries(colorsOf(field, one)))
    }
    const known = new Set(Face.options(face, 'decor').map(option => option.id))
    const decor = accessories.filter(one => known.has(one.decor))
    for (const one of decor) Object.assign(face.colors, Object.fromEntries(colorsOf('decor', one)))
    return { ...face, decor: [...new Set(decor.map(one => one.decor))] }
}

const partsOf = { sun: ['sun', 'sunCore'] }
export function wornBy(face) {
    const colored = (field, parts) => {
        const own = Object.entries(face.colors).filter(([key]) => key.startsWith(field + '.') && (!parts || parts.includes(key.slice(field.length + 1))))
        return own.length ? { colors: Object.fromEntries(own.map(([key, color]) => [key.slice(field.length + 1), color])) } : {}
    }
    const has = names => Object.fromEntries(names.filter(name => face[name] !== undefined && face[name] !== '').map(name => [name, face[name]]))
    return [
        ...Object.entries(named).filter(([field]) => face[field])
            .map(([field, name]) => ({ name, ...has([field, ...(also[field] || []), ...Object.keys(seeds)]), ...colored(field) })),
        ...face.decor.map(decor => ({ name: decor, decor, ...colored('decor', partsOf[decor] || [decor]) })),
    ]
}

// What was changed of `accessories` from the face `was` to `face`: the names to take off, and what to wear.
// One that is changed takes the place of the one before. What the look cannot show stays on.
export function dressing(was, face, accessories = wornBy(was)) {
    const fieldOf = one => Object.keys(named).find(field => one[field]) || 'decor'
    const same = (one, other) => fieldOf(one) === fieldOf(other) && (fieldOf(one) !== 'decor' || one.decor === other.decor)
    const looks = one => JSON.stringify(Object.entries({ ...one, name: '', colors: Object.entries(one.colors || {}).sort() }).sort())
    const before = wornBy(was), now = wornBy(face)
    const changed = (list, others) => list.filter(one => !others.some(other => looks(other) === looks(one)))
    const names = one => fieldOf(one) === 'decor' ? accessories.filter(other => other.decor === one.decor).map(other => other.name)
        : [drawnBy(fieldOf(one), accessories)?.name].filter(Boolean)
    return {
        take_off: changed(before, now).flatMap(names),
        wear: changed(now, before).map(one => ({ ...one, name: before.filter(other => same(one, other)).flatMap(names)[0] || one.name })),
    }
}

// The host stores PNGs verbatim. An ancillary private PNG chunk carries only
// the drawing recipe, for whoever begins with that look (harness_agent.identity.look).
// The last uppercase letter marks it unsafe to copy after image transformations.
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
export function addRecipe(bytes, face) {
    const recipe = Object.fromEntries(fields.map(key => [key, face[key]]))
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

export async function portraitPng(face) {
    const img = new Image()
    img.src = Face.url(face, 512)
    await img.decode()
    const canvas = document.createElement('canvas')
    canvas.width = canvas.height = 512
    canvas.getContext('2d').drawImage(img, 0, 0, 512, 512)
    const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/png'))
    const bytes = addRecipe(new Uint8Array(await blob.arrayBuffer()), face)
    return new Promise((resolve, reject) => {
        const reader = new FileReader()
        reader.onload = () => resolve(reader.result)
        reader.onerror = () => reject(reader.error)
        reader.readAsDataURL(new Blob([bytes], { type: 'image/png' }))
    })
}
