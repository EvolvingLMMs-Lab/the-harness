import test from 'node:test'
import assert from 'node:assert/strict'
import { Face } from './partner_face.js'
import { readFileSync } from 'node:fs'
import { faceModel, addRecipe, birthFace, dressing, faceOf, initialFace, switchFace, validUpload, wornBy, newId } from './partner_recipe.js'

globalThis.location ??= { search: '' }
globalThis.navigator ??= { language: 'en' }
const { outfitChange, outfitStatus } = await import('./partner_studio.js')

const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=', 'base64')
const seed = '12345678-0000-4000-a000-123456789abc'
const deep = initialFace('deepseek', seed)

// The recipe in a PNG, as the host reads it.
function recipeIn(bytes) {
    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.length)
    for (let i = 8; i < bytes.length; i += 12 + view.getUint32(i)) {
        if (view.getUint32(i + 4) === 0x67625243) return JSON.parse(new TextDecoder().decode(bytes.subarray(i + 8, i + 8 + view.getUint32(i))))
    }
}

test('a look goes into objects and out of them as it was, and into the picture for its card', () => {
    for (const model of ['DeepSeek', 'Claude', 'gpt-5', 'Gemini', 'Grok', 'Qwen', 'Kimi', '豆包', 'local']) {
        const face = initialFace(model, seed)
        for (const one of [face, Face.tint(face, 'eyes', 'left', '#123456'), Face.random(face, seed), Face.pick(face, 'hair', 'bare'), Face.pick(face, 'face', 'slim')]) {
            const worn = wornBy(one)
            assert.deepEqual(worn.slice(0, 4).map(thing => thing.name), ['hair', 'clothes', 'face', 'eyes'])
            assert.equal(Face.url(faceOf(worn)), Face.url(one))
            assert.deepEqual(wornBy(faceOf(worn)), worn)
        }
        const recipe = recipeIn(addRecipe(png, { ...face, model: 'secret-provider', name: 'secret-holder' }))
        assert.ok(!JSON.stringify(recipe).includes('secret-'))
        assert.deepEqual(wornBy(recipe), wornBy(face))
    }
})
test('what is worn can hold anything, and only what can be drawn is', () => {
    const bad = [{ name: 'a', hair: 'nothing known', seed: 7 }, { name: 'b', wear: ['robe'], colors: 'red' }, { name: 'c', eyes: 'p1', seed: '"><b>', template: 99, birthSeed: 'x', colors: { left: '"><b>', 'x"': '#112233' } }, { name: 'd', decor: 3 }]
    const face = faceOf(bad)
    assert.deepEqual([face.hair, face.wear, face.eyes, face.seed, face.template, face.birthSeed, face.colors, face.decor], ['bare', '', 'p1', '', -1, '', {}, []])
    assert.match(Face.url(face), /^data:image/)
    assert.match(Face.url(faceOf([])), /^data:image/)
})
test('each part that is not worn is not drawn, and the rest stays as it was', () => {
    const svg = face => decodeURIComponent(Face.url(face))
    for (const model of ['claude', 'grok', 'local']) {
        const worn = wornBy(Face.pick(initialFace(model, 'abcd'), 'decor', 'round'))
        const whole = svg(faceOf(worn))
        const paths = new Set(whole.match(/ d="[^"]+"/g))
        for (const { name } of worn) {
            const rest = faceOf(worn.filter(one => one.name !== name))
            assert.notEqual(svg(rest), whole, model + ' ' + name)
            assert.equal(rest.seed, 'abcd')
            for (const tab of Face.tabs) Face.colors(rest, tab.id) // the page can still offer all
        }
        const undressed = svg(faceOf(worn.filter(one => one.name !== 'clothes'))).match(/ d="[^"]+"/g)
        assert.ok(undressed.filter(path => paths.has(path)).length > undressed.length * .7)
        assert.ok(undressed.length < paths.size)
    }
})
test('changing model keeps manual choices and birth pigment, automatic shape follows model', () => {
    const changed = switchFace(deep, 'claude', false)
    assert.notEqual(changed.template, deep.template)
    assert.equal(changed.birthSeed, deep.birthSeed)
    assert.equal(switchFace(changed, 'gpt-5', true), changed)
    const eyes = Face.tint(deep, 'eyes', 'left', '#112233')
    const dressed = Face.pick(eyes, 'wear', 'p1')
    assert.equal(dressed.colors['eyes.left'], '#112233')
    assert.equal(dressed.colors['eyes.right'], undefined)
    assert.deepEqual(Face.pick(dressed, 'wear', 'p1'), dressed)
})
test('name collisions, non-latin names and uploaded file limits', () => {
    assert.notEqual(newId('A', [{ id: 'a' }]), 'a')
    assert.match(newId('蓝蓝', []), /^[a-z0-9][a-z0-9_-]{0,47}$/)
    assert.ok(validUpload({ type: 'image/jpeg', size: 8 * 1024 ** 2 }))
    assert.ok(!validUpload({ type: 'image/png', size: 8 * 1024 ** 2 + 1 }))
    assert.ok(!validUpload({ type: 'image/svg+xml', size: 100 }))
})

test('fringe, cut and accents survive saving and a reversible shaved style', () => {
    let face = initialFace('claude', 'abcd')
    face = Face.tint(face, 'hair', 'main', '#ee7711')
    face = Face.tint(face, 'bangs', 'shine', '#ffc099')
    const cut = Face.pick(face, 'hair', 'bob')
    assert.equal(cut.bangs, face.bangs)
    const shaved = faceOf(wornBy(Face.pick(cut, 'hair', 'bare')))
    const restored = Face.pick(shaved, 'bangs', 'bowl')
    assert.equal(restored.hair, 'bob')
    assert.equal(restored.bangs, 'bowl')
    assert.deepEqual(restored.colors, { 'hair.main': '#ee7711', 'hair.shine': '#ffc099' })
    assert.equal(restored.birthSeed, face.birthSeed)
})

test('one accessory region and one eye can be recolored independently', () => {
    const face = initialFace('claude', 'abcd')
    const color = (f, id) => Face.colors(f, 'decor').find(c => c.id === id).value
    const edited = Face.tint(face, 'decor', 'sun', '#123456')
    const persisted = faceOf(wornBy(Face.tint(edited, 'eyes', 'right', '#dc7522')))
    assert.equal(color(persisted, 'sun'), '#123456')
    for (const other of ['sunCore', 'goldDrop']) assert.equal(color(persisted, other), color(face, other))
    const removed = Face.pick(persisted, 'decor', 'sun')
    assert.ok(!removed.decor.includes('sun'))
    assert.ok(removed.decor.includes('goldDrop'))
    const natural = Face.pick(removed, 'eyes', 'base')
    assert.equal(natural.colors['eyes.right'], undefined)
    assert.equal(natural.birthSeed, face.birthSeed)
})

test('eight families produce distinct but reproducible model previews without a default bald variant', () => {
    const familyNames = ['DeepSeek', 'Claude', 'gpt-5', 'Gemini', 'Grok', 'Qwen', 'Kimi', '豆包']
    assert.equal(new Set(familyNames.map(Face.template)).size, 8)
    for (const model of [...familyNames, 'local']) {
        const face = initialFace(model, seed)
        assert.deepEqual(face, initialFace(model, seed))
        assert.notEqual(Face.url(face), Face.url(initialFace(model, '321')))
        assert.notEqual(face.hair, 'bare')
        const shuffle = Face.random(face, 'fresh')
        assert.equal(shuffle.birthSeed, face.birthSeed)
        assert.notEqual(shuffle.hair, 'bare')
    }
})

test('a model is known by its own short name, and an unnamed one by the plan it comes from', () => {
    const family = (...names) => Face.family(faceModel(names))
    for (const name of ['opus', 'Opus 5.5', 'claude-sonnet-5-6', 'haiku', 'fable']) assert.equal(family(name), Face.family('claude'), name)
    assert.equal(family('o3'), Face.family('gpt-5'))
    assert.equal(family('default', undefined, 'Claude Code', 'acp:claude-acp'), Face.family('claude'))
    assert.equal(family('opus', 'Opus', 'acp:cursor'), Face.family('claude'))
    assert.equal(family('gemini-3-pro', 'acp:claude-acp'), Face.family('gemini'))
    for (const name of ['octopus', 'magnum-opusculum', 'glm-5', 'default']) assert.equal(Face.template(faceModel([name])), -1, name)
})

test('only what was changed is taken off and worn, by the names it has', () => {
    const born = wornBy(initialFace('local', 'abcd')).filter(one => !one.decor)
    const worn = [...born, { name: 'mine', decor: 'round' }, { name: 'gift', title: 'A song' }, { name: 'cap', decor: 'beret', colors: { beret: '#112233' } }, { name: 'cut', hair: 'bob' }]
    const was = faceOf(worn)
    assert.deepEqual(dressing(was, was, worn), { take_off: [], wear: [] })
    const next = Face.pick(was, 'hair', 'long')
    assert.deepEqual(dressing(was, next, worn), { take_off: ['cut'], wear: [{ ...wornBy(next)[0], name: 'cut' }] })
    assert.deepEqual(dressing(was, Face.pick(was, 'wear', 'robe'), worn).take_off, ['clothes'])
    assert.deepEqual(dressing(was, Face.pick(Face.pick(was, 'decor', 'round'), 'decor', 'music'), worn), { take_off: ['mine'], wear: [{ name: 'music', decor: 'music' }] })
    assert.deepEqual(dressing(was, Face.tint(was, 'decor', 'beret', '#445566'), worn), { take_off: ['cap'], wear: [{ name: 'cap', decor: 'beret', colors: { beret: '#445566' } }] })
    const bare = faceOf([]) // it wears nothing: then nothing has to go for what is put on
    assert.deepEqual(dressing(bare, Face.pick(bare, 'wear', 'robe'), []), { take_off: [], wear: [{ name: 'clothes', wear: 'robe', template: -1 }] })
})

test('another look takes the place of the picture that covers it, and what became of it is said', () => {
    const worn = [...wornBy(initialFace('local', 'abcd')), { name: 'photo', picture: 'abc' }, { name: 'hood', asset: {}, mount: {} }]
    const face = faceOf(worn)
    const state = { was: face, face, accessories: worn, upload: '' }
    assert.deepEqual(outfitChange(state), { accessories: { take_off: ['photo'], wear: [] } })
    assert.deepEqual(outfitChange({ ...state, shown: true }).accessories.take_off, ['photo', 'hood'])
    assert.deepEqual(outfitChange({ ...state, upload: 'data:' }), {})
    const said = [outfitStatus({}, true), outfitStatus({}, false), outfitStatus({ waits: true }, true), outfitStatus({ refused: [{ program: 'wear' }] }, true), outfitStatus({ refused: [{ program: 'take_off' }] }, true)]
    assert.equal(new Set(said).size, 5)
})

test('what can be drawn is the same for the host', () => {
    const source = readFileSync(new URL('../../../../agent/harness_agent/agent/accessories.py', import.meta.url), 'utf8')
    const table = source.slice(source.indexOf('DRAWN = {'), source.indexOf('ALSO = {'))
    const host = Object.fromEntries([...table.matchAll(/^    "(\w+)": \{([\s\S]*?)\}/gm)].map(([, field, rows]) =>
        [field, Object.fromEntries([...rows.matchAll(/"([^"]+)": "([^"]+)"/g)].map(found => found.slice(1)))]))
    const faces = [initialFace('claude', 'a'), ...Array.from({ length: 200 }, (_, i) => birthFace('partner-' + i))]
    const here = tab => Object.fromEntries(faces.flatMap(face => Face.options(face, tab)).map(one => [one.id, one.en]))
    for (const field of ['decor', 'wear', 'face', 'eyes']) assert.deepEqual(host[field], here(field))
    for (const id of Object.keys({ ...here('hair'), ...here('bangs') })) assert.ok(host.hair[id], id)
    for (const id of Object.keys(host.hair)) assert.ok(Face.knows('hair', id), id)
    for (const face of faces) assert.ok(wornBy(face).every(one => Object.keys(host).some(field => host[field][one[field]])))
})
