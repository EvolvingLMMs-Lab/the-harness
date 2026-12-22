import test from 'node:test'
import { webcrypto } from 'node:crypto'
import assert from 'node:assert/strict'
import * as runtime from '../../../../avatar/runtime/iris_projection_runtime.mjs'
import { createPortraitPlan } from '../../../../avatar/packs/iris-studio-v1/projection.mjs'
import { derive } from '../../../../avatar/packs/iris-studio-v1/look/portrait.mjs'
import { gene } from '../../../../avatar/packs/iris-studio-v1/look/field.mjs'
import daily from '../../../../avatar/packs/iris-studio-v1/look/seeds.mjs'
import { addRecipe, initialFace, readRecipe } from './partner_recipe.js'

globalThis.location = { search: '' }
globalThis.navigator ??= { language: 'en' }
globalThis.crypto ??= webcrypto
const { avatarPayload, avatarRevision, renderAvatarHtml, portraitUrl, currentPortraitUrl, mountFingerprint } = await import('./avatars.js')
const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=', 'base64')

// Public gallery fixture. Issuance and signature verification belong to the host.
function outfit(seed = daily[0]) {
    const plan = createPortraitPlan(derive(seed, 'portrait'))
    return {
        id: 'river', avatar_source: 'generated', has_avatar: true, avatar_mtime: 2,
        iris_skin: { iris_genome: gene(seed), skeleton_3d: plan.skeleton_3d },
        iris_mounts: plan.assets.map((asset, i) => ({ asset, mount: plan.mounts[i] })),
    }
}

test('studio recipe, user picture and preset are distinct on write', () => {
    assert.deepEqual(avatarPayload({ recipe: 'image' }), { avatar_source: 'generated', avatar_png_b64: 'image' })
    assert.deepEqual(avatarPayload({ upload: 'image' }), { avatar_source: 'uploaded', avatar_png_b64: 'image' })
    assert.deepEqual(avatarPayload({ preset: 'ghost-mint' }), { avatar_source: 'preset', avatar_preset: 'ghost-mint' })
    assert.deepEqual(avatarPayload({ preset: 'ghost-mint', upload: 'image' }),
        { avatar_source: 'uploaded', avatar_preset: 'ghost-mint', avatar_png_b64: 'image' })
})

test('legacy images, explicit uploads, presets and unmounted eyes keep the fallback', () => {
    const who = outfit()
    for (const avatar_source of ['uploaded', 'preset', undefined]) {
        const row = { ...who, avatar_source }
        assert.match(renderAvatarHtml(row), /^<img .*src="\/api\/app\/avatar\?identity=river/)
        assert.match(renderAvatarHtml({ ...row, has_avatar: false }), /^<svg class="gh-svg"/)
    }
    assert.match(renderAvatarHtml(who, { previewDataUrl: 'picked' }), /^<img .*src="picked"/)
    assert.match(renderAvatarHtml({ ...who, has_avatar: false, iris_mounts: [] }), /^<svg class="gh-svg"/)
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

test('saving a new outfit pins only its current mount revision across reloads', async () => {
    const who = outfit()
    const marker = await mountFingerprint(who)
    const bytes = addRecipe(png, initialFace('local', 'abc'), marker)
    assert.equal(readRecipe(bytes).mountFingerprint, marker)
    assert.ok(!Buffer.from(bytes).includes(who.iris_mounts[0].asset.asset_id))
    const reloaded = structuredClone(who)
    reloaded.avatar_mtime++
    assert.equal(await mountFingerprint(reloaded), marker)
    assert.notEqual(avatarRevision(reloaded), avatarRevision(who))
    const previous = avatarRevision(reloaded)
    reloaded.iris_mounts[0].mount.opacity = .45
    assert.notEqual(avatarRevision(reloaded), previous)
    assert.notEqual(await mountFingerprint(reloaded), marker)
    assert.equal(await mountFingerprint({ ...who, iris_mounts: [] }), undefined)
    assert.notEqual(avatarRevision({ ...who, avatar_source: 'uploaded' }), avatarRevision(who))
})

test('a studio save survives reopening, and moving a mount revives the live portrait', async t => {
    const who = outfit(daily[3])
    const marker = await mountFingerprint(who)
    const data = addRecipe(png, initialFace('local', 'abc'), marker)
    const fetchPng = t.mock.method(globalThis, 'fetch', async () => new Response(data))

    assert.equal(await currentPortraitUrl(who, 34, runtime), '')
    assert.match(renderAvatarHtml(who, { size: 34 }), /src="\/api\/app\/avatar/)
    const next = structuredClone(who)
    next.iris_mounts[0].mount.opacity = 0.45
    const urls = await Promise.all([currentPortraitUrl(next, 34, runtime), currentPortraitUrl(next, 24, runtime)])
    assert.notEqual(urls[0], urls[1])
    assert.equal(urls[0], portraitUrl(runtime, next, 34, 'dark'))
    assert.match(renderAvatarHtml(next, { size: 34 }), /src="data:image\/svg\+xml.*data-iris-id="river"/)
    assert.equal(await currentPortraitUrl(who, 34, runtime), '')
    assert.equal(fetchPng.mock.callCount(), 2)
})
