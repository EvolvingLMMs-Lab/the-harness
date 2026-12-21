import assert from 'node:assert/strict'
import test from 'node:test'

globalThis.document ??= { documentElement: { lang: 'en' } }
globalThis.location ??= { search: '' }
globalThis.sessionStorage ??= { getItem: () => null, setItem() {} }

const {
    AVATAR_FALLBACK_TIERS,
    IRIS_LOOK_MODULES,
    NEUTRAL_PRESETS,
    BEAN_PRESETS,
    BEAN_EXPRESSIONS,
    GHOST_PRESETS,
    BEAN_AI_STYLE_PROMPT,
    encodeBeanRecipe,
    decodeBeanRecipe,
    isBeanPreset,
    isNeutralPreset,
    randomBeanRecipe,
    defaultPresetForId,
    neutralShellSvg,
    beanSvg,
    ghostSvg,
    avatarAssetUrl,
    proceduralIrisSvg,
    monogramAvatarSvg,
    resolveAvatarTier,
    buildSkinMountState,
    buildOpticalPhysicalState,
    setIrisProjectionRuntimeForTest,
    loadIrisProjectionRuntime,
    renderAvatarHtml,
    renderOwnerAvatarHtml,
    renderAvatarPickerHtml,
} = await import('./avatars.js')

test('all 16 curated bean presets decode cleanly and render flat lineless SVGs with frozen bean eyes (zero mouth, zero white eye dots)', () => {
    assert.equal(BEAN_PRESETS.length, 16)
    for (const p of BEAN_PRESETS) {
        assert.ok(isBeanPreset(p.id), `expected ${p.id} to be recognized as bean preset`)
        const decoded = decodeBeanRecipe(p.id)
        assert.ok(decoded, `expected ${p.id} to decode`)
        const svg = beanSvg(p.id, 48)
        assert.ok(svg.includes('<svg') && svg.includes('bean-svg'), `expected valid bean svg for ${p.id}`)
        assert.ok(svg.includes('width="48"'), 'expected size attribute')
    }
    // Frozen 03:41 / 04:06 bean-eye rule: zero mouths and zero white highlight dots across every expression
    for (const expr of BEAN_EXPRESSIONS) {
        const svg = beanSvg({ bg: 0, skin: 0, expr: expr.id, hair: 0, hairColor: 0, acc: 0, glasses: 0, outfit: 0 }, 128)
        assert.ok(!svg.includes('fill="#ffffff"'), `expression ${expr.id} must not add white highlight dots`)
        assert.ok(!svg.includes('76.5') && !svg.includes('M55') && !svg.includes('M57 76'), `expression ${expr.id} must not render a mouth`)
    }
})

test('4-tier fallback chain bound_asset -> procedural_iris -> monogram -> neutral_shell and M3 iris bridge degrade cleanly', async () => {
    assert.deepEqual(AVATAR_FALLBACK_TIERS, ['bound_asset', 'procedural_iris', 'monogram', 'neutral_shell'])

    // 1. bound_asset (uploaded PNG or explicit pack asset)
    assert.equal(resolveAvatarTier({ id: 'neon', has_avatar: true }), 'bound_asset')
    assert.equal(resolveAvatarTier({ id: 'neon', avatar_asset_path: 'packs/iris-studio-v1/look/neon.png' }), 'bound_asset')
    const boundPackHtml = renderAvatarHtml({ id: 'neon', avatar_asset_path: 'packs/iris-studio-v1/look/neon.png' }, { size: 34 })
    assert.ok(boundPackHtml.includes('/api/app/avatar_asset?path=packs%2Firis-studio-v1%2Flook%2Fneon.png'))
    assert.equal(avatarAssetUrl('packs/iris-studio-v1/look/manifest.json'), '/api/app/avatar_asset?path=packs%2Firis-studio-v1%2Flook%2Fmanifest.json')

    // 2. procedural_iris (offline Ed25519 iris_skin seed + optional wearable mount ring)
    const irisIdent = { id: 'neon', iris_skin: { seed_hex: 'a'.repeat(64), mounts: [{ object_id: 'lens-1' }] } }
    assert.equal(resolveAvatarTier(irisIdent), 'procedural_iris')
    const irisHtml = renderAvatarHtml(irisIdent, { size: 128 })
    assert.ok(irisHtml.includes('iris-svg') && irisHtml.includes('stroke-dasharray'))
    assert.equal(proceduralIrisSvg('seed-1', 24), proceduralIrisSvg('seed-1', 24))
    assert.notEqual(proceduralIrisSvg('seed-1', 24), proceduralIrisSvg('seed-2', 24))

    // 3. monogram
    assert.equal(resolveAvatarTier({ id: 'neon', avatar_preset: 'monogram', name: 'Neon' }), 'monogram')
    assert.ok(monogramAvatarSvg('Neon', 34, 'neon').includes('mono-svg'))
    assert.ok(renderAvatarHtml({ id: 'neon', avatar_preset: 'monogram', name: 'Neon' }, { size: 34 }).includes('>N<'))

    // 4. neutral_shell
    assert.equal(resolveAvatarTier({ id: 'neon' }), 'neutral_shell')
    assert.ok(renderAvatarHtml({ id: 'neon' }, { size: 24 }).includes('shell-svg'))

    // Non-intrusive M3 runtime bridge resolves null gracefully when absent (zero throw)
    assert.equal(await loadIrisProjectionRuntime(), null)
    assert.deepEqual(IRIS_LOOK_MODULES, ['atlas.mjs', 'field.mjs', 'paint.mjs', 'portrait.mjs', 'seeds.mjs'])

    // When M3B iris_projection_runtime.mjs IS loaded, renderAvatarHtml invokes projectIrisEmbodiment -> renderIrisSvg
    const calls = []
    setIrisProjectionRuntimeForTest({
        projectIrisEmbodiment(state, phys) {
            calls.push({ state, phys })
            return { target: phys.target, viewport_px: phys.viewport_px, theme: phys.theme, projection_hash: '0'.repeat(64) }
        },
        renderIrisSvg(frame) {
            return `<svg class="m3-frozen" data-target="${frame.target}" width="${frame.viewport_px}" height="${frame.viewport_px}"><ellipse cx="45" cy="60" rx="3.4" ry="7.6" fill="#1e1716"/></svg>`
        },
    })
    try {
        const m3Html = renderAvatarHtml(irisIdent, { size: 34, target: 'projected_2d', theme: 'dark' })
        assert.ok(m3Html.includes('data-avatar-source="m3_runtime"'))
        assert.ok(m3Html.includes('class="m3-frozen"'))
        assert.equal(calls.length, 1)
        assert.equal(calls[0].state.schema, 'skin-mount-v2')
        assert.equal(calls[0].state.skin.seed_hex, 'a'.repeat(64))
        assert.equal('mounts' in calls[0].state.skin, false)
        assert.equal(calls[0].phys.target, 'projected_2d')
        assert.equal(calls[0].phys.viewport_px, 34)
        assert.equal(calls[0].phys.theme, 'dark')
        // Verify neutral OpticalPhysicalState contains zero forbidden psychological keys
        for (const forbidden of ['mood', 'emotion', 'affection', 'personality', 'smile', 'blush']) {
            assert.equal(forbidden in calls[0].phys, false)
        }
        const discState = buildSkinMountState(irisIdent)
        const discPhys = buildOpticalPhysicalState({ target: 'iris_disc', size: 128, theme: 'light' })
        assert.equal(discState.schema, 'skin-mount-v2')
        assert.equal(discPhys.target, 'iris_disc')
        assert.equal(discPhys.viewport_px, 128)
        assert.equal(discPhys.theme, 'light')
    } finally {
        setIrisProjectionRuntimeForTest(null)
    }
})

test('modular bean recipe encodes and round-trips deterministically', () => {
    const raw = { bg: 3, skin: 2, expr: 4, hair: 6, hairColor: 5, acc: 2, glasses: 1, outfit: 3 }
    const str = encodeBeanRecipe(raw)
    assert.equal(str, 'bean:b3s2e4h6c5a2g1o3')
    assert.deepEqual(decodeBeanRecipe(str), raw)
    assert.ok(ghostSvg(str, 32).includes('bean-svg'))

    const rand = randomBeanRecipe()
    assert.ok(isBeanPreset(rand))
    assert.ok(decodeBeanRecipe(rand))

    // Backend-claimed 256-bit genome suffix `@<64-hex>` and numeric seed `@<int>` must still render as bean-svg
    const genome = 'a1b2c3d4'.repeat(8)
    assert.ok(isBeanPreset(`bean-neon@${genome}`))
    assert.ok(ghostSvg(`bean-neon@${genome}`, 34).includes('bean-svg'))
    assert.ok(ghostSvg(`bean:b0s0e0h1c4a3g0o1@${genome}`, 34).includes('bean-svg'))
    assert.ok(ghostSvg('bean-fox@428', 34).includes('bean-svg'))
})

test('legacy ghost presets and custom hex remain backward compatible', () => {
    for (const g of GHOST_PRESETS) {
        assert.equal(isBeanPreset(g.id), false)
        const svg = ghostSvg(g.id, 26)
        assert.ok(svg.includes(g.body))
        assert.ok(!svg.includes('bean-svg'))
    }
    const hexSvg = ghostSvg('#ff55aa', 26)
    assert.ok(hexSvg.includes('#ff55aa'))
})

test('defaultPresetForId assigns faceless neutral defaults deterministically and reserves shell-owner for owner', () => {
    assert.equal(NEUTRAL_PRESETS.length, 7)
    assert.equal(defaultPresetForId('_owner'), 'shell-owner')
    assert.equal(defaultPresetForId('owner'), 'shell-owner')
    const neonPreset = defaultPresetForId('neon')
    assert.ok(isNeutralPreset(neonPreset))
    assert.notEqual(neonPreset, 'shell-owner')
    assert.equal(defaultPresetForId('neon'), neonPreset)
    const neutralSvg = neutralShellSvg(neonPreset, 36)
    assert.ok(neutralSvg.includes('shell-svg'))
    assert.ok(ghostSvg(neonPreset, 36).includes('shell-svg'))
})

test('renderOwnerAvatarHtml and renderAvatarPickerHtml expose presets, studio, neutral default, and AI prompt', () => {
    const ownerDefault = renderOwnerAvatarHtml({ owner_name: 'Owner', has_avatar: false }, { size: 34 })
    assert.ok(ownerDefault.includes('shell-svg'))
    const ownerBean = renderOwnerAvatarHtml({ owner_name: 'Owner', avatar_preset: 'bean-owner', has_avatar: false }, { size: 34 })
    assert.ok(ownerBean.includes('bean-svg'))
    const agentImg = renderAvatarHtml({ id: 'neon', has_avatar: true, avatar_mtime: 123 }, { size: 36 })
    assert.ok(agentImg.includes('/api/app/avatar?identity=neon'))
    const picker = renderAvatarPickerHtml({ preset: 'bean-fox' })
    assert.ok(picker.includes('data-av-tab="presets"'))
    assert.ok(picker.includes('data-av-tab="studio"'))
    assert.ok(picker.includes('data-av-tab="image"'))
    assert.ok(picker.includes('data-av-random'))
    assert.ok(picker.includes('data-av-neutral'))
    assert.ok(picker.includes(BEAN_AI_STYLE_PROMPT.slice(0, 40)))
})
