import test from 'node:test'
import assert from 'node:assert/strict'
import { Face } from './partner_face.js'
import { readFileSync } from 'node:fs'
import { faceModel, addRecipe, birthFace, dressing, readRecipe, initialFace, switchFace, validUpload, wearing, wornBy, newId } from './partner_recipe.js'

const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=', 'base64')
const seed = '12345678-0000-4000-a000-123456789abc'
const deep = initialFace('deepseek', seed)

test('generated avatars can be reopened from the served PNG alone', () => {
    for (const model of ['DeepSeek', 'Claude', 'gpt-5', 'Gemini', 'Grok', 'Qwen', 'Kimi', '豆包', 'local']) {
        const face = initialFace(model, seed)
        const custom = Face.tint(face, 'eyes', 'left', '#123456')
        const img = addRecipe(png, { ...custom, model: 'secret-provider', name: 'secret-holder' })
        assert.ok(!Buffer.from(img).includes('secret-'))
        const reopened = readRecipe(img)
        assert.deepEqual(reopened.colors, custom.colors)
        assert.equal(Face.url(reopened), Face.url(custom))
        assert.deepEqual(readRecipe(addRecipe(png, Face.random(custom, seed))).birthSeed, custom.birthSeed)
    }
})
test('other images and damaged or unsupported recipes are ignored', () => {
    const img = addRecipe(png, deep)
    assert.equal(readRecipe(png), null)
    assert.equal(readRecipe(img.slice(0, -30)), null)
    img[img.length - 20] ^= 1
    assert.equal(readRecipe(img), null)
    assert.equal(readRecipe(addRecipe(png, { ...deep, template: 333 })), null)
    assert.equal(readRecipe(addRecipe(png, { ...deep, colors: { 'eyes.left': 'broken' } })), null)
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
    const shaved = readRecipe(addRecipe(png, Face.pick(cut, 'hair', 'bare')))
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
    const persisted = readRecipe(addRecipe(png, Face.tint(edited, 'eyes', 'right', '#dc7522')))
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

test('what is worn in the world takes the place of what a recipe has', () => {
    let face = Face.tint(initialFace('claude', 'abcd'), 'decor', 'sunCore', '#123456')
    face = Face.tint(face, 'hair', 'main', '#ee7711')
    const worn = wornBy(face)
    assert.deepEqual(worn.find(one => one.decor === 'sun'), { name: 'sun', decor: 'sun', colors: { sunCore: '#123456' } })
    assert.equal(Face.url(wearing(face, worn)), Face.url(face)) // the same picture
    assert.equal(wearing(face, null), face)
    const bare = wearing(face, [])
    assert.deepEqual([bare.decor, bare.colors, bare.hair], [[], { 'hair.main': '#ee7711' }, face.hair])
    const one = wearing(face, [{ name: 'gift', title: 'A song', song: 'la' }, { name: 'mine', decor: 'round', colors: { round: '#abcdef' } }, { name: 'too', decor: 'nothing known' }])
    assert.deepEqual([one.decor, one.colors], [['round'], { 'hair.main': '#ee7711', 'decor.round': '#abcdef' }])
})

test('only what was changed is taken off and worn, by the names it has', () => {
    const worn = [{ name: 'mine', decor: 'round' }, { name: 'gift', title: 'A song' }, { name: 'cap', decor: 'beret', colors: { beret: '#112233' } }]
    const was = wearing(initialFace('local', 'abcd'), worn)
    assert.deepEqual(dressing(was, was, worn), { take_off: [], wear: [] })
    assert.deepEqual(dressing(was, Face.pick(was, 'hair', 'bob'), worn), { take_off: [], wear: [] })
    assert.deepEqual(dressing(was, Face.pick(Face.pick(was, 'decor', 'round'), 'decor', 'music'), worn), { take_off: ['mine'], wear: [{ name: 'music', decor: 'music' }] })
    assert.deepEqual(dressing(was, Face.tint(was, 'decor', 'beret', '#445566'), worn), { take_off: ['cap'], wear: [{ name: 'cap', decor: 'beret', colors: { beret: '#445566' } }] })
    const born = initialFace('claude', 'abcd') // of an agent whose world has not said it yet
    assert.deepEqual(dressing(born, Face.pick(born, 'decor', 'sun'), null), { take_off: ['sun'], wear: [] })
})

test('the accessories that can be drawn are the same for the host', () => {
    const source = readFileSync(new URL('../../../../agent/harness_agent/agent/accessories.py', import.meta.url), 'utf8')
    const table = source.slice(source.indexOf('DRAWN = {'), source.indexOf('PARTS = {'))
    const host = Object.fromEntries([...table.matchAll(/"([^"]+)": "([^"]+)"/g)].map(found => found.slice(1)))
    const faces = Array.from({ length: 200 }, (_, i) => birthFace('partner-' + i))
    const here = Object.fromEntries([initialFace('claude', 'a'), ...faces].flatMap(face => Face.options(face, 'decor')).map(one => [one.id, one.en]))
    assert.deepEqual(host, here)
})
