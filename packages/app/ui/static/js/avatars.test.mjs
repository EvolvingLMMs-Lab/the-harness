import test from 'node:test'
import { setImmediate } from 'node:timers/promises'
import { webcrypto } from 'node:crypto'
import assert from 'node:assert/strict'
import * as runtime from '../../../../avatar/runtime/iris_projection_runtime.mjs'
import { createPortraitPlan } from '../../../../avatar/packs/iris-studio-v1/projection.mjs'
import { derive } from '../../../../avatar/packs/iris-studio-v1/look/portrait.mjs'
import { gene } from '../../../../avatar/packs/iris-studio-v1/look/field.mjs'
import daily from '../../../../avatar/packs/iris-studio-v1/look/seeds.mjs'
import { Face } from './partner_face.js'
import { faceOf, initialFace, wornBy } from './partner_recipe.js'

globalThis.location = { search: '' }
globalThis.navigator ??= { language: 'en' }
globalThis.crypto ??= webcrypto
const {
    avatarPayload, avatarRevision, renderAvatarHtml, portraitUrl, currentPortraitUrl, refreshPortraitTheme,
} = await import('./avatars.js')

// Public gallery fixture. Issuance and signature verification belong to the host.
function outfit(seed = daily[0]) {
    const plan = createPortraitPlan(derive(seed, 'portrait'))
    return {
        id: 'river', avatar_source: 'generated', has_avatar: false, picture: null,
        iris_skin: { iris_genome: gene(seed), skeleton_3d: plan.skeleton_3d },
        iris_mounts: plan.assets.map((asset, i) => ({ asset, mount: plan.mounts[i] })),
    }
}

// What is shown for a partner once it is drawn.
async function drawn(row, size = 34) {
    globalThis.requestAnimationFrame = () => {}
    for (let i = 0; i < 400 && !/^<img/.test(renderAvatarHtml(row, { size })); i++) await new Promise(r => setTimeout(r, 5))
    delete globalThis.requestAnimationFrame
    return renderAvatarHtml(row, { size })
}

test('a studio recipe and a user picture are distinct on write', () => {
    assert.deepEqual(avatarPayload({ recipe: 'image' }), { avatar_source: 'generated', avatar_png_b64: 'image' })
    assert.deepEqual(avatarPayload({ upload: 'image' }), { avatar_source: 'uploaded', avatar_png_b64: 'image' })
})

test('a picture that is worn is shown as it is; without one a partner has its look', async () => {
    const who = outfit()
    assert.match(renderAvatarHtml({ ...who, avatar_source: 'uploaded', has_avatar: true, picture: 'abc', accessories: [] }), /^<img .*src="\/api\/app\/avatar\?identity=river&(amp;)?v=abc"/)
    assert.match(renderAvatarHtml(who, { previewDataUrl: 'picked' }), /^<img .*src="picked"/)
    globalThis.requestAnimationFrame = () => {}
    const bare = { id: 'bare', name: 'Bare', avatar_source: 'preset', avatar_preset: 'ghost-mint', accessories: [{ name: 'hair', hair: 'bob' }] }
    assert.match(renderAvatarHtml(bare), /^<span class="gh-wait"/)
    for (let i = 0; i < 400 && !/^<img/.test(renderAvatarHtml(bare)); i++) await new Promise(r => setTimeout(r, 5))
    const drawn = renderAvatarHtml(bare)
    assert.match(drawn, /^<img .*src="blob:[^"]+".* data-birth-id="bare">$/)
    assert.equal(renderAvatarHtml({ ...bare, name: 'Renamed', model: 'other' }), drawn)
    assert.match(renderAvatarHtml(null), /^<span class="gh-badge"/)
    assert.match(renderAvatarHtml({ id: 'unknown', name: 'Unknown' }), /^<span class="gh-badge"/) // its look is the host's to say
    delete globalThis.requestAnimationFrame
})

test('only a supported mounted portrait can supersede the generated PNG', () => {
    const who = outfit()
    for (const iris_mounts of [
        [], [who.iris_mounts[0].asset],
        who.iris_mounts.map(({ asset, mount }) => ({ asset, mount: { ...mount, opacity: 0 } })),
        who.iris_mounts.map(({ asset, mount }) => ({ asset, mount: { ...mount, frame_name: 'iris' } })),
    ]) assert.equal(portraitUrl(runtime, { ...who, iris_mounts }, 24, 'dark'), '')
    const state = { schema: 'skin-mount-v2', skin: who.iris_skin, mounts: who.iris_mounts }
    state.mounts[0].mount.opacity = 0.64
    state.mounts[0].mount.transform.x = 0.036
    for (const theme of ['light', 'dark']) {
        for (const viewport_px of [24, 34, 128, 256]) {
            const expected = runtime.projectIrisEmbodiment(state, { target: 'projected_2d', viewport_px, theme })
            const url = portraitUrl(runtime, who, viewport_px, theme)
            assert.equal(decodeURIComponent(url.slice(url.indexOf(',') + 1)), runtime.renderIrisSvg(expected))
        }
    }
})

test('a change of what is worn is another picture', async () => {
    const who = outfit()
    const next = structuredClone(who)
    next.iris_mounts[0].mount.opacity = .45
    assert.notEqual(avatarRevision(next), avatarRevision(who))
    const urls = await Promise.all([currentPortraitUrl(who, 34, runtime), currentPortraitUrl(next, 34, runtime), currentPortraitUrl(next, 24, runtime)])
    assert.equal(new Set(urls).size, 3)
    assert.equal(urls[1], portraitUrl(runtime, next, 34, 'dark'))
    assert.match(await drawn(next), /src="data:image\/svg\+xml.*data-iris-id="river"/)
    assert.notEqual(avatarRevision({ ...who, avatar_source: 'uploaded', has_avatar: true, picture: 'abc' }), avatarRevision(who))
    assert.equal(await currentPortraitUrl({ ...who, avatar_source: 'uploaded' }, 34, runtime), '')
})

test('a partner is drawn from what it wears alone, and nothing is asked for that', async t => {
    const fetched = t.mock.method(globalThis, 'fetch', async () => { throw new Error('nothing') })
    const blobs = new Map()
    t.mock.method(URL, 'createObjectURL', blob => { const url = `blob:${blobs.size}`; blobs.set(url, blob); return url })
    const row = { id: 'worn', avatar_source: 'generated', has_avatar: false, iris_mounts: [] }
    const picture = async accessories => blobs.get((await drawn({ ...row, accessories })).match(/src="([^"]+)"/)[1]).text()
    const svg = face => decodeURIComponent(Face.url(face, 384, true).split(',').slice(1).join(','))
    for (const model of ['claude', 'local']) {
        const face = Face.tint(Face.pick(initialFace(model, 'abc'), 'decor', 'beret'), 'decor', 'beret', '#336699')
        const worn = wornBy(face)
        assert.equal(await picture(worn), svg(face))
        // Another cut and other clothes, as the agent puts them on itself, over those it has.
        const other = Face.pick(Face.pick(Face.pick(face, 'hair', 'bob'), 'bangs', 'bowl'), 'wear', 'robe')
        assert.equal(await picture([...worn, { name: 'mine', hair: 'bob', bangs: 'bowl' }, { name: 'robe', wear: 'robe' }, { name: 'song' }]), svg(other))
        for (const gone of worn) assert.notEqual(await picture(worn.filter(one => one !== gone)), svg(face), gone.name)
    }
    assert.ok(await picture([]))
    assert.notEqual(avatarRevision({ ...row, accessories: [] }), avatarRevision({ ...row, accessories: [{ name: 'round', decor: 'round' }] }))
    assert.equal(fetched.mock.callCount(), 0)
})

// Start a real lazy load before the DOM requests the same portrait. Holding
// the runtime lets a newer request finish first, without wall-clock races.
function holdPortrait(t, row) {
    let resume
    const wait = new Promise(resolve => { resume = resolve })
    const pending = currentPortraitUrl(row, 34, { then: (...given) => wait.then(() => runtime).then(...given) })
    return async () => {
        resume()
        await pending
        await setImmediate()
    }
}

function mountedImage(t, id) {
    const writes = []
    const img = {
        dataset: { irisId: id }, isConnected: true,
        getAttribute: name => name === 'width' ? '34' : null,
        get src() { return writes.at(-1) || 'previous' },
        set src(url) { writes.push(url) },
    }
    const dataset = { theme: 'dark' }
    globalThis.document = { documentElement: { dataset }, querySelectorAll: () => [img] }
    t.after(() => { delete globalThis.document })
    return { img, dataset, writes }
}

test('rapid theme changes only apply the last mounted image', async t => {
    const who = { ...outfit(), id: 'cached', has_avatar: false }
    const { img, dataset, writes } = mountedImage(t, who.id)
    const dark = await currentPortraitUrl(who, 34, runtime)
    const light = portraitUrl(runtime, who, 34, 'light')
    assert.ok(dark && light && dark !== light)
    for (const theme of ['dark', 'light', 'dark', 'light']) {
        dataset.theme = theme
        refreshPortraitTheme([who])
        await Promise.resolve() // projection ready, DOM write still pending
    }
    await setImmediate()
    assert.equal(writes.length, 1)
    assert.ok(img.src === light)
})

test('a slow mount revision cannot overwrite a newer portrait on the same node', async t => {
    const who = { ...outfit(), id: 'late' }
    const { img, dataset, writes } = mountedImage(t, who.id)
    const release = holdPortrait(t, who)
    refreshPortraitTheme([who])
    dataset.theme = 'light'
    const next = { ...structuredClone(who), has_avatar: false }
    next.iris_mounts[0].mount.opacity = 0.45
    const expected = await currentPortraitUrl(next, 34, runtime)
    assert.ok(expected && expected !== portraitUrl(runtime, who, 34, 'light'))
    refreshPortraitTheme([next])
    await setImmediate()
    assert.ok(img.src === expected)
    await release()
    assert.ok(img.src === expected)
    assert.equal(writes.length, 1)
})

test('a pending theme update leaves a reused node or manual picture alone', async t => {
    const who = { ...outfit(), id: 'reused', has_avatar: false }
    const { img, writes } = mountedImage(t, who.id)
    await currentPortraitUrl(who, 34, runtime)
    refreshPortraitTheme([who])
    img.dataset.irisId = 'other'
    await setImmediate()
    assert.equal(writes.length, 0)
    img.dataset.irisId = who.id
    refreshPortraitTheme([who])
    img.src = 'uploaded'
    await setImmediate()
    assert.ok(img.src === 'uploaded')
    for (const avatar_source of ['uploaded', undefined]) {
        refreshPortraitTheme([who])
        refreshPortraitTheme([{ ...who, avatar_source }])
        await setImmediate()
        assert.ok(img.src === 'uploaded')
    }
})

test('lazy first paint uses the current theme and only fills its own slot', async t => {
    const who = { ...outfit(), id: 'first-paint' }
    const { dataset } = mountedImage(t, who.id)
    const release = holdPortrait(t, who)
    const slot = () => renderAvatarHtml(who, { size: 34 }).match(/data-iris-slot="(\d+)"/)[1]
    const replaced = slot(), live = slot()
    assert.notEqual(replaced, live)
    const fills = []
    const target = { set outerHTML(html) { fills.push(html) } }
    document.querySelectorAll = selector => selector === `[data-iris-slot="${live}"]` ? [target] : []
    const frames = []
    globalThis.requestAnimationFrame = fn => frames.push(fn)
    t.after(() => { delete globalThis.requestAnimationFrame })
    await release()
    dataset.theme = 'light'
    for (const draw of frames) draw()
    const expected = portraitUrl(runtime, who, 34, 'light')
    assert.equal(fills.length, 1)
    assert.ok(expected && fills[0].includes(expected))
})
