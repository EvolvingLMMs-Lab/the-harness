// A5.2 tests: Appearance picker & independent per-region coloring editor
// (hair/bangs/face/heterochromia/wear/stackable decor), single-color direct palette,
// theme-only surface refresh, semantic focus & keyboard navigation, unified
// /api/partners/{id}/avatar + /appearance save, read-only permission gate,
// uploaded avatar reopen, cross-partner draft isolation, and 24/34/128/256px parity.
import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { webcrypto } from 'node:crypto'

globalThis.crypto ??= webcrypto
globalThis.location ??= { search: '', href: 'http://localhost/', origin: 'http://localhost' }
globalThis.navigator ??= { language: 'zh-CN' }

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const staticDir = path.resolve(__dirname, '..')

const { Face } = await import('./partner_face.js')
const {
    addRecipe,
    birthFace,
    canEditPartnerAppearance,
    initialFace,
    readRecipe,
    resolveGridStepIndex,
    restorePartnerFace,
    shouldShowColorChannels,
    validateAppearanceRecipe,
} = await import('./partner_recipe.js')

const ONE_PX_PNG_B64 = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='
const ONE_PX_PNG_BYTES = Buffer.from(ONE_PX_PNG_B64, 'base64')
const ONE_PX_PNG_DATA_URL = `data:image/png;base64,${ONE_PX_PNG_B64}`

// ── 1. Hair & Bangs independence + shared hair color/highlights + reversible bare ──
test('hair and bangs share hair colors, switch independently, and support reversible manual bare style', () => {
    let claude = initialFace('claude', 'look-hair-1')
    claude = Face.tint(claude, 'hair', 'main', '#ee7711')
    claude = Face.tint(claude, 'hair', 'shine', '#ffd199')

    // Hair & bangs expose the exact same hair color channels and values.
    const hairColors = Face.colors(claude, 'hair')
    const bangsColors = Face.colors(claude, 'bangs')
    assert.deepEqual(bangsColors, hairColors)
    assert.equal(hairColors.find(c => c.id === 'main').value, '#ee7711')
    assert.equal(hairColors.find(c => c.id === 'shine').value, '#ffd199')

    // Every hair and bangs preview candidate inherits the partner's orange hair colors.
    for (const opt of Face.options(claude, 'hair').slice(0, 6)) {
        const candidate = Face.pick(claude, 'hair', opt.id)
        assert.equal(candidate.colors['hair.main'], '#ee7711')
        assert.equal(candidate.colors['hair.shine'], '#ffd199')
    }
    for (const opt of Face.options(claude, 'bangs').slice(0, 6)) {
        const candidate = Face.pick(claude, 'bangs', opt.id)
        assert.equal(candidate.colors['hair.main'], '#ee7711')
        assert.equal(candidate.colors['hair.shine'], '#ffd199')
    }

    // Switching to bob keeps original bangs; switching bangs keeps bob.
    const originalBangs = claude.bangs
    const withBob = Face.pick(claude, 'hair', 'bob')
    assert.equal(withBob.hair, 'bob')
    assert.equal(withBob.bangs, originalBangs)

    const newBangs = Face.options(withBob, 'bangs').find(o => o.id !== originalBangs).id
    const withNewBangs = Face.pick(withBob, 'bangs', newBangs)
    assert.equal(withNewBangs.hair, 'bob')
    assert.equal(withNewBangs.bangs, newBangs)

    // Manual bare preserves hair colors; switching back via bangs restores bob + colors.
    const bare = Face.pick(withNewBangs, 'hair', 'bare')
    assert.equal(bare.hair, 'bare')
    assert.equal(bare.coveredHair, 'bob')
    assert.equal(bare.colors['hair.main'], '#ee7711')
    assert.equal(bare.colors['hair.shine'], '#ffd199')

    const restored = Face.pick(bare, 'bangs', newBangs)
    assert.equal(restored.hair, 'bob')
    assert.equal(restored.bangs, newBangs)
    assert.equal(restored.colors['hair.main'], '#ee7711')
    assert.equal(restored.colors['hair.shine'], '#ffd199')
})

// ── 2. Face regions & independent heterochromia (left/right eyes + native reset) ──
test('face skin/blush and heterochromia eyes update independently, survive outfit change, and reset to native iris', () => {
    const base = initialFace('deepseek', 'look-eyes-1')
    const eyeColor = (f, side) => Face.colors(f, 'eyes').find(c => c.id === side)?.value
    const initialRight = eyeColor(base, 'right')

    // Change only left eye -> right eye remains untouched.
    const hetero = Face.tint(base, 'eyes', 'left', '#d85558')
    assert.equal(hetero.colors['eyes.left'], '#d85558')
    assert.equal(hetero.colors['eyes.right'], undefined)
    assert.equal(eyeColor(hetero, 'left'), '#d85558')
    assert.equal(eyeColor(hetero, 'right'), initialRight)

    // Switching clothing preserves heterochromia.
    const altWear = Face.options(hetero, 'wear').find(w => w.id !== hetero.wear).id
    const dressed = Face.pick(hetero, 'wear', altWear)
    assert.equal(dressed.wear, altWear)
    assert.equal(dressed.colors['eyes.left'], '#d85558')
    assert.equal(dressed.colors['eyes.right'], undefined)

    // Restoring native eyes clears custom eye overrides while keeping birthSeed.
    const nativeEyes = Face.pick(dressed, 'eyes', 'base')
    assert.equal(nativeEyes.eyes, 'base')
    assert.equal(nativeEyes.colors['eyes.left'], undefined)
    assert.equal(nativeEyes.colors['eyes.right'], undefined)
    assert.equal(nativeEyes.birthSeed, base.birthSeed)

    // Face skin & blush adjust independently without touching hair or wear.
    const faceColors = Face.colors(dressed, 'face')
    const skinCh = faceColors.find(c => c.id === 'skin')
    const blushCh = faceColors.find(c => c.id === 'blush')
    assert.ok(skinCh, 'face tab should expose skin color channel')
    const tintedSkin = Face.tint(dressed, 'face', 'skin', '#ffe3b5')
    assert.equal(tintedSkin.colors['face.skin'], '#ffe3b5')
    assert.equal(tintedSkin.colors['eyes.left'], '#d85558')
    if (blushCh) {
        const tintedBlush = Face.tint(tintedSkin, 'face', 'blush', '#ffc7c8')
        assert.equal(tintedBlush.colors['face.blush'], '#ffc7c8')
        assert.equal(tintedBlush.colors['face.skin'], '#ffe3b5')
    }
})

// ── 3. Clothing independent per-part coloring (no color bleeding) ────────────
test('recoloring one garment region or tie leaves shirt fabric, hair, and accessories unchanged', () => {
    let face = initialFace('claude', 'look-wear-1')
    face = Face.pick(face, 'wear', 'p0')
    if (!face.decor.includes('sun')) face = Face.pick(face, 'decor', 'sun')
    if (!face.decor.includes('sash')) face = Face.pick(face, 'decor', 'sash')

    const wearChannels = Face.colors(face, 'wear')
    assert.ok(wearChannels.length >= 2, 'multi-part garment should expose multiple color channels')
    const mainBefore = wearChannels.find(c => c.id === 'main')?.value
    const hairBefore = Face.colors(face, 'hair').find(c => c.id === 'main')?.value
    const sunBefore = Face.colors(face, 'decor').find(c => c.id === 'sun')?.value
    const secondary = wearChannels.find(c => c.id !== 'main')
    assert.ok(secondary, 'garment should have a secondary color channel besides main')

    // Recolor only secondary garment channel + bow accessory; fabric, hair, and flower stay untouched.
    let edited = Face.tint(face, 'wear', secondary.id, '#d85558')
    edited = Face.tint(edited, 'decor', 'sash', '#ac5373')
    assert.equal(Face.colors(edited, 'wear').find(c => c.id === secondary.id)?.value, '#d85558')
    assert.equal(Face.colors(edited, 'decor').find(c => c.id === 'sash')?.value, '#ac5373')
    assert.equal(Face.colors(edited, 'wear').find(c => c.id === 'main')?.value, mainBefore)
    assert.equal(Face.colors(edited, 'hair').find(c => c.id === 'main')?.value, hairBefore)
    assert.equal(Face.colors(edited, 'decor').find(c => c.id === 'sun')?.value, sunBefore)
})

// ── 4. Stackable accessories: independent select, recolor, remove, outfit switch ──
test('stackable accessories support independent petal coloring, removal without side effects, and keep whale fins across outfit switches', () => {
    let face = initialFace('claude', 'look-decor-1')
    // Ensure sun + goldDrop + fin (whale fins) are all worn together.
    for (const acc of ['sun', 'goldDrop', 'fin']) {
        if (!face.decor.includes(acc)) face = Face.pick(face, 'decor', acc)
    }
    const colorOf = (f, ch) => Face.colors(f, 'decor').find(c => c.id === ch)?.value
    const coreBefore = colorOf(face, 'sunCore')
    const earBefore = colorOf(face, 'goldDrop')
    const finBefore = colorOf(face, 'fin')

    // Recolor only sunflower petals -> center, earring, and whale fins untouched.
    const petaled = Face.tint(face, 'decor', 'sun', '#429e9a')
    assert.equal(colorOf(petaled, 'sun'), '#429e9a')
    assert.equal(colorOf(petaled, 'sunCore'), coreBefore)
    assert.equal(colorOf(petaled, 'goldDrop'), earBefore)
    assert.equal(colorOf(petaled, 'fin'), finBefore)

    // Remove sunflower -> goldDrop and whale fins stay worn.
    const noFlower = Face.pick(petaled, 'decor', 'sun')
    assert.equal(noFlower.decor.includes('sun'), false)
    assert.equal(noFlower.decor.includes('goldDrop'), true)
    assert.equal(noFlower.decor.includes('fin'), true)

    // Switch outfit -> whale fins & earring remain worn.
    const nextWear = Face.options(noFlower, 'wear').find(w => w.id !== noFlower.wear).id
    const changedWear = Face.pick(noFlower, 'wear', nextWear)
    assert.equal(changedWear.decor.includes('fin'), true)
    assert.equal(changedWear.decor.includes('goldDrop'), true)
})

// ── 5. Single-color direct palette vs multi-color bar & idempotent re-pick ──
test('shouldShowColorChannels hides channel strip for single color and re-picking selected style yields no new variant', () => {
    assert.equal(shouldShowColorChannels(null), false)
    assert.equal(shouldShowColorChannels([]), false)
    assert.equal(shouldShowColorChannels([{ id: 'goldDrop', value: '#eda868' }]), false)
    assert.equal(shouldShowColorChannels([
        { id: 'main', value: '#ee7711' },
        { id: 'shine', value: '#ffd199' },
    ]), true)

    // Clicking an already-selected non-decor style yields identical recipe & SVG URL.
    const face = initialFace('gemini', 'idempotent-seed')
    for (const tab of ['hair', 'bangs', 'wear', 'face', 'eyes']) {
        const repicked = Face.pick(face, tab, face[tab])
        assert.deepEqual(repicked, face, `re-picking ${tab} must not mutate recipe`)
        assert.equal(Face.url(repicked, 128), Face.url(face, 128), `re-picking ${tab} must not produce a new variant`)
    }
})

// ── 6. Permission gating, restore priority, and grid keyboard step math ──
test('canEditPartnerAppearance, restorePartnerFace, and resolveGridStepIndex enforce contracts', () => {
    // Permissions: partner.update -> true; self + profile.self -> true; other without partner.update -> false.
    assert.equal(canEditPartnerAppearance({ me: { participant_id: 'owner', permissions: ['partner.update'] } }, 'nova'), true)
    assert.equal(canEditPartnerAppearance({ me: { participant_id: 'nova', permissions: ['profile.self'] } }, 'nova'), true)
    assert.equal(canEditPartnerAppearance({ me: { participant_id: 'viewer', permissions: ['profile.self'] } }, 'nova'), false)
    assert.equal(canEditPartnerAppearance({ me: { participant_id: 'nova', permissions: [] } }, 'nova'), false)
    assert.equal(canEditPartnerAppearance({ me: { participant_id: 'viewer' }, hasPermission: p => p === 'profile.self' }, 'nova'), false)
    assert.equal(canEditPartnerAppearance({ me: { participant_id: 'nova' }, hasPermission: p => p === 'profile.self' }, 'nova'), true)
    assert.equal(canEditPartnerAppearance({ me: { participant_id: 'owner' }, hasPermission: p => p === 'partner.update' }, 'nova'), true)
    // Legacy app without explicit permissions stays backward-compatible.
    assert.equal(canEditPartnerAppearance({}, 'nova'), true)
    assert.equal(canEditPartnerAppearance({ me: null, hasPermission: () => false }, 'nova'), true)

    // Restore priority: server appearance.recipe > PNG recipe > birthFace(id).
    const serverFace = Face.tint(initialFace('claude', 'srv-seed'), 'hair', 'main', '#429e9a')
    const pngFace = Face.tint(initialFace('deepseek', 'png-seed'), 'hair', 'main', '#d85558')
    const fromServer = restorePartnerFace({ id: 'nova', appearance: { source: 'generated', recipe: serverFace } }, pngFace)
    assert.equal(fromServer.colors['hair.main'], '#429e9a')
    assert.equal(fromServer.seed, 'srv-seed')

    // Corrupted server recipe safely falls back to PNG recipe.
    const fromPngFallback = restorePartnerFace(
        { id: 'nova', appearance: { source: 'generated', recipe: { version: 999, broken: true } } },
        pngFace,
    )
    assert.equal(fromPngFallback.colors['hair.main'], '#d85558')
    assert.equal(fromPngFallback.seed, 'png-seed')

    // Uploaded appearance ignores stale server recipe and falls back cleanly.
    const uploadedFallback = restorePartnerFace(
        { id: 'nova', appearance: { source: 'uploaded', recipe: serverFace } },
        null,
    )
    assert.deepEqual(uploadedFallback, birthFace('nova'))

    // Missing both server and PNG falls back to deterministic birthFace(id).
    assert.deepEqual(restorePartnerFace({ id: 'nova' }, null), birthFace('nova'))
    assert.equal(validateAppearanceRecipe({ version: 6, variation: 1, template: 99 }), null)

    // Grid keyboard step navigation with boundary clamping.
    assert.equal(resolveGridStepIndex(0, 'ArrowLeft', 10, 4), 0)
    assert.equal(resolveGridStepIndex(0, 'ArrowUp', 10, 4), 0)
    assert.equal(resolveGridStepIndex(0, 'ArrowRight', 10, 4), 1)
    assert.equal(resolveGridStepIndex(1, 'ArrowDown', 10, 4), 5)
    assert.equal(resolveGridStepIndex(5, 'ArrowUp', 10, 4), 1)
    assert.equal(resolveGridStepIndex(7, 'ArrowDown', 10, 4), 9)
    assert.equal(resolveGridStepIndex(9, 'ArrowRight', 10, 4), 9)
    assert.equal(resolveGridStepIndex(4, 'Home', 10, 4), 0)
    assert.equal(resolveGridStepIndex(4, 'End', 10, 4), 9)
    assert.equal(resolveGridStepIndex(0, 'ArrowRight', 0, 4), -1)
})

// ── 7. 24 / 34 / 128 / 256px consistent recognizable rendering ───────────────
test('saved look renders consistently and recognizably across 24, 34, 128, and 256px in light and dark themes', () => {
    let custom = initialFace('claude', 'res-parity-1')
    custom = Face.tint(custom, 'hair', 'main', '#429e9a')
    custom = Face.tint(custom, 'eyes', 'left', '#d85558')
    const reopened = readRecipe(addRecipe(ONE_PX_PNG_BYTES, custom))
    assert.ok(reopened)

    for (const dark of [false, true]) {
        const svgs = new Map()
        for (const size of [24, 34, 128, 256]) {
            const dataUrl = Face.url(reopened, size, dark)
            assert.ok(dataUrl.startsWith('data:image/svg+xml;charset=utf-8,'), `size ${size} must return SVG data URL`)
            const svg = decodeURIComponent(dataUrl.slice('data:image/svg+xml;charset=utf-8,'.length))
            assert.match(svg, new RegExp(`width="${size}"`), `SVG width must match ${size}`)
            assert.match(svg, new RegExp(`height="${size}"`), `SVG height must match ${size}`)
            assert.ok(svg.includes('#429e9a'), `custom hair color must be present at ${size}px`)
            assert.ok(svg.includes('#d85558'), `custom left eye color must be present at ${size}px`)
            svgs.set(size, svg)
        }
        // Light vs dark theme changes background surface, not character colors.
        assert.notEqual(Face.url(reopened, 128, false), Face.url(reopened, 128, true))
        assert.equal(svgs.size, 4)
    }
})

// ── 8. End-to-end mountAppearance DOM, API, theme, keyboard, read-only & isolation ──
function createStudioDom() {
    const toCamel = k => k.replace(/-([a-z])/g, (_, ch) => ch.toUpperCase())
    const VOID_TAGS = new Set(['input', 'img', 'br', 'hr', 'meta', 'link', 'path', 'circle', 'rect', 'line', 'polyline', 'polygon'])

    class MiniEl {
        constructor(tag = 'div', attrs = {}) {
            this.tagName = tag.toUpperCase()
            this.children = []
            this.parentNode = null
            this.attrs = new Map()
            this.dataset = {}
            this.style = {}
            this.className = ''
            this.value = ''
            this.type = ''
            this.src = ''
            this.disabled = false
            this.inert = false
            this.textContent = ''
            this.scrollTop = 0
            this.scrollLeft = 0
            this.offsetLeft = 0
            this.onclick = null
            this.onchange = null
            this.onkeydown = null
            this._innerHTML = ''
            this.classList = {
                add: (...cls) => {
                    const cur = new Set(this.className.split(/\s+/).filter(Boolean))
                    cls.forEach(c => cur.add(c))
                    this.className = [...cur].join(' ')
                },
                remove: (...cls) => {
                    const cur = new Set(this.className.split(/\s+/).filter(Boolean))
                    cls.forEach(c => cur.delete(c))
                    this.className = [...cur].join(' ')
                },
                contains: c => this.className.split(/\s+/).includes(c),
            }
            for (const [k, v] of Object.entries(attrs)) this.setAttribute(k, v)
        }
        get parentElement() { return this.parentNode }
        get isConnected() {
            let cur = this
            while (cur) {
                if (cur === doc.body || cur === doc.documentElement) return true
                cur = cur.parentNode
            }
            return false
        }
        setAttribute(k, v) {
            const val = String(v ?? '')
            this.attrs.set(k, val)
            if (k === 'class') this.className = val
            else if (k === 'value') this.value = val
            else if (k === 'type') this.type = val
            else if (k === 'src') this.src = val
            else if (k === 'disabled') this.disabled = true
            else if (k.startsWith('data-')) this.dataset[toCamel(k.slice(5))] = val
        }
        getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null }
        append(...nodes) {
            for (const n of nodes) {
                if (!n || typeof n === 'string') continue
                n.parentNode = this
                this.children.push(n)
            }
        }
        replaceChildren(...nodes) {
            for (const c of this.children) c.parentNode = null
            this.children = []
            this.append(...nodes)
        }
        contains(other) {
            let cur = other
            while (cur) {
                if (cur === this) return true
                cur = cur.parentNode
            }
            return false
        }
        focus() { doc.activeElement = this }
        click() { this._clicked = (this._clicked || 0) + 1 }
        get innerHTML() { return this._innerHTML }
        set innerHTML(html) {
            this._innerHTML = String(html ?? '')
            for (const c of this.children) c.parentNode = null
            this.children = []
            parseInto(this, this._innerHTML)
        }
        _matchSimple(sel) {
            sel = sel.trim()
            if (!sel) return false
            // Handle tag + optional class/attr parts like input[type=color], img[data-iris-id], button[aria-pressed=true]
            let rest = sel
            const tagMatch = rest.match(/^[a-zA-Z0-9-]+/)
            if (tagMatch) {
                if (this.tagName !== tagMatch[0].toUpperCase()) return false
                rest = rest.slice(tagMatch[0].length)
            }
            for (const cm of rest.matchAll(/\.([a-zA-Z0-9_-]+)/g)) {
                if (!this.classList.contains(cm[1])) return false
            }
            for (const am of rest.matchAll(/\[([a-zA-Z0-9_-]+)(?:=(?:"([^"]*)"|([^\]]*)))?\]/g)) {
                const [, k, qv, uv] = am
                if (!this.attrs.has(k)) return false
                const expected = qv !== undefined ? qv : uv
                if (expected !== undefined && this.attrs.get(k) !== expected) return false
            }
            return true
        }
        matches(sel) {
            const tokens = sel.trim().split(/\s+/).filter(Boolean)
            if (tokens.length === 0) return false
            if (!this._matchSimple(tokens[tokens.length - 1])) return false
            let cur = this.parentNode
            for (let i = tokens.length - 2; i >= 0; i--) {
                while (cur && !cur._matchSimple(tokens[i])) cur = cur.parentNode
                if (!cur) return false
                cur = cur.parentNode
            }
            return true
        }
        closest(sel) {
            const parts = sel.split(',').map(s => s.trim()).filter(Boolean)
            let cur = this
            while (cur) {
                if (typeof cur.matches === 'function' && parts.some(p => cur.matches(p))) return cur
                cur = cur.parentNode
            }
            return null
        }
        querySelectorAll(sel) {
            const parts = sel.split(',').map(s => s.trim()).filter(Boolean)
            const out = []
            const walk = node => {
                for (const c of node.children) {
                    if (parts.some(p => c.matches(p))) out.push(c)
                    walk(c)
                }
            }
            walk(this)
            return out
        }
        querySelector(sel) { return this.querySelectorAll(sel)[0] || null }
    }

    function parseInto(root, html) {
        const stack = [root]
        const tokenRe = /<(\/?)([a-zA-Z0-9-]+)([^>]*)>|([^<]+)/g
        let m
        while ((m = tokenRe.exec(html))) {
            if (m[4] !== undefined) {
                const top = stack[stack.length - 1]
                if (top) top.textContent += m[4]
                continue
            }
            const [, closing, rawTag, rawAttrs] = m
            const tag = rawTag.toLowerCase()
            if (closing) {
                for (let i = stack.length - 1; i > 0; i--) {
                    if (stack[i].tagName.toLowerCase() === tag) {
                        stack.length = i
                        break
                    }
                }
                continue
            }
            const attrs = {}
            for (const am of rawAttrs.matchAll(/([a-zA-Z0-9_:-]+)(?:="([^"]*)")?/g)) {
                attrs[am[1]] = am[2] !== undefined ? am[2] : ''
            }
            const el = new MiniEl(tag, attrs)
            stack[stack.length - 1].append(el)
            if (!VOID_TAGS.has(tag) && !rawAttrs.trim().endsWith('/')) stack.push(el)
        }
    }

    const observers = []
    class FakeMutationObserver {
        constructor(cb) {
            this.cb = cb
            this.active = false
            observers.push(this)
        }
        observe(target, opts) {
            this.target = target
            this.opts = opts
            this.active = true
        }
        disconnect() { this.active = false }
    }
    const setTheme = next => {
        doc.documentElement.dataset.theme = next
        for (const obs of [...observers]) {
            if (obs.active) obs.cb([{ type: 'attributes', attributeName: 'data-theme', target: doc.documentElement }])
        }
    }

    const doc = {
        documentElement: new MiniEl('html'),
        body: new MiniEl('body'),
        activeElement: null,
        createElement: tag => {
            if (tag === 'canvas') {
                return {
                    width: 512,
                    height: 512,
                    getContext: () => ({ drawImage() {} }),
                    toBlob: cb => cb(new Blob([ONE_PX_PNG_BYTES], { type: 'image/png' })),
                }
            }
            return new MiniEl(tag)
        },
        querySelector: sel => doc.body.querySelector(sel),
        querySelectorAll: sel => doc.body.querySelectorAll(sel),
        contains: node => doc.body.contains(node),
    }
    doc.documentElement.dataset.theme = 'dark'
    doc.documentElement.append(doc.body)
    return { doc, MiniEl, FakeMutationObserver, observers, setTheme }
}

const flush = () => new Promise(r => setTimeout(r, 15))

test('mountAppearance: sync {dispose}, unified /api/partners save & retry, single-color bar, theme refresh, focus/keyboard, uploaded reopen, read-only, and isolation', async () => {
    const { doc, MiniEl, FakeMutationObserver, observers, setTheme } = createStudioDom()
    const prevDoc = globalThis.document
    const prevWin = globalThis.window
    const prevFetch = globalThis.fetch
    const prevMO = globalThis.MutationObserver
    const prevImage = globalThis.Image
    const prevFileReader = globalThis.FileReader
    const prevRAF = globalThis.requestAnimationFrame
    const prevGCS = globalThis.getComputedStyle

    globalThis.document = doc
    globalThis.window = globalThis
    globalThis.MutationObserver = FakeMutationObserver
    globalThis.Image = class FakeImage {
        decode() { return Promise.resolve() }
    }
    globalThis.FileReader = class FakeFileReader {
        readAsDataURL(blob) {
            blob.arrayBuffer().then(buf => {
                this.result = 'data:image/png;base64,' + Buffer.from(buf).toString('base64')
                this.onload?.()
            })
        }
    }
    globalThis.requestAnimationFrame = fn => setTimeout(fn, 0)
    globalThis.getComputedStyle = () => ({ gridTemplateColumns: '88px 88px 88px 88px' })

    const calls = []
    let avatarFailOnce = true
    let serverMtime = 100
    let shellRefreshes = 0

    const partnerAFace = Face.tint(initialFace('claude', 'partner-a-seed'), 'hair', 'main', '#ee7711')
    const partnerA = {
        id: 'partner-a',
        partner_id: 'partner-a',
        name: 'Partner A',
        has_avatar: true,
        avatar_mtime: serverMtime,
        avatar: { kind: 'asset', source: 'generated', url: '/api/partners/partner-a/avatar' },
        appearance: { source: 'generated', recipe: partnerAFace },
    }
    const partnerB = {
        id: 'partner-b',
        partner_id: 'partner-b',
        name: 'Partner B',
        has_avatar: false,
        avatar_mtime: 0,
        avatar: { kind: 'generated', source: 'generated' },
        appearance: {},
    }
    const partnerUploaded = {
        id: 'partner-up',
        partner_id: 'partner-up',
        name: 'Uploaded Partner',
        has_avatar: true,
        avatar_mtime: 55,
        avatar_source: 'uploaded',
        avatar: { kind: 'asset', source: 'uploaded', url: '/api/partners/partner-up/avatar' },
        appearance: { source: 'uploaded', recipe: null },
    }

    globalThis.fetch = async (url, init = {}) => {
        const method = init.method || 'GET'
        const body = typeof init.body === 'string' ? JSON.parse(init.body) : init.body
        calls.push({ url: String(url), method, headers: init.headers || {}, body })

        if (String(url) === '/api/partners/partner-a/avatar' && method === 'PUT') {
            if (avatarFailOnce) {
                avatarFailOnce = false
                return {
                    ok: false, status: 500, statusText: 'Server Error',
                    text: async () => JSON.stringify({ error: { message: 'temporary avatar write error' } }),
                }
            }
            serverMtime += 10
            partnerA.avatar_mtime = serverMtime
            return {
                ok: true, status: 200, statusText: 'OK',
                text: async () => JSON.stringify({ ok: true, partner_id: 'partner-a', url: '/api/partners/partner-a/avatar', mime: 'image/png', size: 120 }),
            }
        }
        if (String(url) === '/api/partners/partner-a/appearance' && method === 'PUT') {
            partnerA.appearance = body.appearance
            return {
                ok: true, status: 200, statusText: 'OK',
                text: async () => JSON.stringify({ ok: true, partner_id: 'partner-a', appearance: body.appearance }),
            }
        }
        return { ok: true, status: 200, statusText: 'OK', text: async () => JSON.stringify({ ok: true }) }
    }

    try {
        const { mountAppearance } = await import('./partner_studio.js')
        const host = new MiniEl('div', { class: 'cust-content' })
        doc.body.append(host)

        const app = {
            me: { participant_id: 'owner', permissions: ['partner.update', 'profile.self'] },
            hasPermission: p => ['partner.update', 'profile.self'].includes(p),
            identity: partnerA,
            identities: [partnerA, partnerB, partnerUploaded],
            reloadIdentities: async () => {
                app.identity = { ...partnerA }
                app.identities = [app.identity, partnerB, partnerUploaded]
            },
            refreshShell: () => { shellRefreshes++ },
        }

        // 1. mountAppearance returns synchronously { dispose } (NOT a Promise).
        const handleA = mountAppearance(app, host)
        assert.equal(typeof handleA?.then, 'undefined', 'mountAppearance must return synchronously, not a Promise')
        assert.equal(typeof handleA?.dispose, 'function', 'mountAppearance must return { dispose }')
        await flush()

        const studio = () => host.querySelector('.ps-studio')
        assert.ok(studio(), 'studio should be mounted')
        assert.equal(studio().querySelector('[data-ps="save"]').disabled, true)
        assert.equal(studio().querySelector('[data-ps="back"]').disabled, true)

        // 2. Hair tab has 2 channels (main + shine) -> .ps-colors nav is shown.
        assert.ok(studio().querySelector('.ps-colors nav'), 'multi-channel tab must render channel nav')
        const initialPreviewSrc = studio().querySelector('.ps-preview img').src
        assert.ok(decodeURIComponent(initialPreviewSrc).includes('#ee7711'), 'must restore server appearance recipe')

        // 3. Single-color accessory hides .ps-colors nav and shows palette directly.
        await studio().onclick({ target: studio().querySelector('[data-ps="tab"][data-value="decor"]') })
        // Remove all currently worn accessories except goldDrop so decor has exactly 1 color channel.
        for (const worn of [...partnerAFace.decor]) {
            if (worn === 'goldDrop') continue
            const btn = studio().querySelector(`[data-ps="pick"][data-value="${worn}"]`)
            if (btn) await studio().onclick({ target: btn })
        }
        if (!partnerAFace.decor.includes('goldDrop')) {
            await studio().onclick({ target: studio().querySelector('[data-ps="pick"][data-value="goldDrop"]') })
        }
        assert.equal(studio().querySelector('.ps-colors nav'), null, 'single color channel must hide channel nav and show palette directly')
        assert.ok(studio().querySelector('.ps-inks'), 'palette must still render for single color channel')
        assert.equal(studio().querySelector('[data-ps="save"]').disabled, false)

        // Both preset swatch and custom <input type="color"> update through the same tint path.
        await studio().onclick({ target: studio().querySelector('[data-ps="color"][data-value="#429e9a"]') })
        assert.ok(decodeURIComponent(studio().querySelector('.ps-preview img').src).includes('#429e9a'))
        const colorInput = studio().querySelector('input[type=color]')
        colorInput.value = '#d85558'
        colorInput.onchange({ target: colorInput })
        assert.ok(decodeURIComponent(studio().querySelector('.ps-preview img').src).includes('#d85558'))

        // 4. Theme change updates preview & thumbnail backgrounds ONLY without mutating draft or Save state.
        const previewBeforeTheme = studio().querySelector('.ps-preview img').src
        setTheme('light')
        await flush()
        const previewAfterTheme = studio().querySelector('.ps-preview img').src
        assert.notEqual(previewAfterTheme, previewBeforeTheme, 'theme switch must refresh preview background')
        assert.ok(decodeURIComponent(previewAfterTheme).includes('#d85558'), 'theme switch must preserve unsaved color draft')
        assert.equal(studio().querySelector('[data-ps="save"]').disabled, false, 'theme switch must keep Save enabled')
        assert.equal(calls.filter(c => c.method === 'PUT').length, 0, 'theme switch must not trigger writes')

        // 5. Semantic focus restoration & grid arrow-key navigation.
        await studio().onclick({ target: studio().querySelector('[data-ps="tab"][data-value="hair"]') })
        const shortFilter = studio().querySelector('[data-ps="filter"][data-value="short"]')
        shortFilter.focus()
        await studio().onclick({ target: shortFilter })
        assert.equal(doc.activeElement?.dataset?.ps, 'filter')
        assert.equal(doc.activeElement?.dataset?.value, 'short', 'semantic focus must stay on short filter after redraw')

        const gridBtns = studio().querySelectorAll('.ps-options button')
        gridBtns[0].focus()
        studio().onkeydown({ key: 'ArrowRight', target: gridBtns[0], preventDefault() {} })
        assert.equal(doc.activeElement, gridBtns[1], 'ArrowRight must move focus in options grid')
        if (gridBtns.length > 5) {
            studio().onkeydown({ key: 'ArrowDown', target: gridBtns[1], preventDefault() {} })
            assert.equal(doc.activeElement, gridBtns[5], 'ArrowDown must step by grid columns')
        }

        // 6. Save failure preserves pending draft; retry succeeds via PUT /api/partners/{id}/avatar + /appearance (never /api/app/avatar).
        await studio().onclick({ target: studio().querySelector('[data-ps="save"]') })
        assert.match(studio().querySelector('.ps-status').textContent, /temporary avatar write error/)
        assert.equal(studio().querySelector('[data-ps="save"]').disabled, false, 'failed save must retain draft and allow retry')
        assert.equal(calls.filter(c => c.url.includes('/api/app/avatar')).length, 0, 'must never call legacy /api/app/avatar')

        // Retry save -> succeeds, calls putAvatar + putAppearance, reloads identities, refreshes shell, disables Save & Revert.
        await studio().onclick({ target: studio().querySelector('[data-ps="save"]') })
        const putAvatars = calls.filter(c => c.url === '/api/partners/partner-a/avatar' && c.method === 'PUT')
        const putAppearances = calls.filter(c => c.url === '/api/partners/partner-a/appearance' && c.method === 'PUT')
        assert.equal(putAvatars.length, 2)
        assert.ok(putAvatars[1].body instanceof Blob, 'putAvatar must send binary PNG Blob')
        assert.equal(putAppearances.length, 1)
        assert.equal(putAppearances[0].body.appearance.source, 'generated')
        assert.equal(putAppearances[0].body.appearance.recipe.colors['decor.goldDrop'], '#d85558')
        assert.equal(studio().querySelector('[data-ps="save"]').disabled, true)
        assert.equal(studio().querySelector('[data-ps="back"]').disabled, true)
        assert.ok(shellRefreshes >= 1, 'successful save must trigger refreshShell')

        // 7. Try-on then Revert restores saved look, disposes previous observer (no leak), and performs 0 write requests.
        const writesBeforeRevert = calls.filter(c => c.method === 'PUT').length
        await studio().onclick({ target: studio().querySelector('[data-ps="color"][data-value="#4b61af"]') })
        assert.equal(studio().querySelector('[data-ps="back"]').disabled, false)
        const activeObsBeforeRevert = observers.filter(o => o.active).length
        assert.equal(activeObsBeforeRevert, 1)
        await studio().onclick({ target: studio().querySelector('[data-ps="back"]') })
        await flush()
        assert.equal(observers.filter(o => o.active).length, 1, 'Revert must dispose old observer before creating new one')
        assert.equal(calls.filter(c => c.method === 'PUT').length, writesBeforeRevert, 'Revert must perform 0 write requests')
        assert.equal(studio().querySelector('[data-ps="save"]').disabled, true)
        assert.ok(decodeURIComponent(studio().querySelector('.ps-preview img').src).includes('#d85558'))

        // 8. Cross-partner isolation & handle.dispose() cleans up observer.
        await studio().onclick({ target: studio().querySelector('[data-ps="color"][data-value="#9ab26f"]') })
        handleA.dispose()
        assert.equal(observers.filter(o => o.active).length, 0, 'dispose() must disconnect MutationObserver')

        app.identity = partnerB
        const handleB = mountAppearance(app, host)
        await flush()
        assert.equal(studio().querySelector('[data-ps="save"]').disabled, true, 'Partner B must not inherit Partner A unsaved draft')
        handleB.dispose()

        // 9. Uploaded image reopen preserves avatarUrl(identity); picking generative style clears upload.
        app.identity = partnerUploaded
        const handleUp = mountAppearance(app, host)
        await flush()
        assert.match(studio().querySelector('.ps-preview img').src, /^\/api\/partners\/partner-up\/avatar\?v=55/)
        assert.equal(studio().querySelector('[data-ps="save"]').disabled, true)
        await studio().onclick({ target: studio().querySelector('[data-ps="pick"][data-value="bob"]') })
        assert.ok(studio().querySelector('.ps-preview img').src.startsWith('data:image/svg+xml'), 'picking style after upload switches to editable SVG preview')
        assert.equal(studio().querySelector('[data-ps="save"]').disabled, false)
        handleUp.dispose()

        // 10. Read-only mode blocks all write actions while keeping tab/filter/channel browsing functional.
        const writesBeforeReadOnly = calls.filter(c => c.method === 'PUT').length
        const roApp = {
            ...app,
            me: { participant_id: 'guest', permissions: ['profile.self'] },
            hasPermission: p => p === 'profile.self',
            identity: partnerA,
        }
        const handleRO = mountAppearance(roApp, host)
        await flush()
        assert.equal(studio().classList.contains('is-readonly'), true)
        assert.equal(studio().querySelector('[data-ps="save"]').disabled, true)
        assert.equal(studio().querySelector('[data-ps="back"]').disabled, true)
        assert.equal(studio().querySelector('[data-ps="random"]').disabled, true)
        assert.equal(studio().querySelector('[data-ps="upload"]').disabled, true)
        assert.equal(studio().querySelector('input[type=color]').disabled, true)
        const roPreviewBefore = studio().querySelector('.ps-preview img').src

        // Attempt all write interactions -> must be ignored.
        await studio().onclick({ target: studio().querySelector('[data-ps="pick"]') })
        await studio().onclick({ target: studio().querySelector('[data-ps="color"]') })
        await studio().onclick({ target: studio().querySelector('[data-ps="random"]') })
        await studio().onclick({ target: studio().querySelector('[data-ps="save"]') })
        const roColorInput = studio().querySelector('input[type=color]')
        roColorInput.value = '#111111'
        roColorInput.onchange({ target: roColorInput })
        assert.equal(studio().querySelector('.ps-preview img').src, roPreviewBefore, 'read-only mode must block edits')
        assert.equal(calls.filter(c => c.method === 'PUT').length, writesBeforeReadOnly, 'read-only mode must produce 0 writes')

        // Read-only browsing across tabs & filters still works!
        await studio().onclick({ target: studio().querySelector('[data-ps="tab"][data-value="wear"]') })
        assert.equal(studio().querySelector('.ps-options').dataset.tab, 'wear', 'read-only user can still browse tabs')
        handleRO.dispose()
    } finally {
        globalThis.document = prevDoc
        globalThis.window = prevWin
        globalThis.fetch = prevFetch
        globalThis.MutationObserver = prevMO
        globalThis.Image = prevImage
        globalThis.FileReader = prevFileReader
        globalThis.requestAnimationFrame = prevRAF
        globalThis.getComputedStyle = prevGCS
    }
})

// ── 9. Static contract guards (no legacy /api/app/avatar, no internal params exposed, CSS tokens) ──
test('A5.2 static contracts: unified API usage, focus-visible CSS, and no seed/z-index/geometry controls in editor UI', () => {
    const studioSrc = fs.readFileSync(path.join(__dirname, 'partner_studio.js'), 'utf8')
    const cssSrc = fs.readFileSync(path.join(staticDir, 'partner_studio.css'), 'utf8')

    // mountAppearance uses partners.putAvatar + partners.putAppearance, never /api/app/avatar.
    assert.equal(studioSrc.includes('/api/app/avatar'), false, 'partner_studio.js must not call legacy /api/app/avatar')
    assert.ok(studioSrc.includes('partners.putAvatar('))
    assert.ok(studioSrc.includes('partners.putAppearance('))
    assert.match(studioSrc, /export function mountAppearance\(/)
    assert.doesNotMatch(studioSrc, /export async function mountAppearance\(/)

    // CSS includes visible focus ring with --ar-accent, readonly styles, and keeps color wheel via --swatch-wheel token.
    const tokensSrc = fs.readFileSync(path.join(staticDir, 'tokens.css'), 'utf8')
    assert.match(cssSrc, /\.ps-studio button:focus-visible,\s*\.ps-studio input:focus-visible\s*\{\s*outline:\s*2px solid var\(--ar-accent\)/)
    assert.ok(cssSrc.includes('.ps-studio.is-readonly'))
    assert.match(cssSrc, /background:\s*var\(--swatch-wheel\)/)
    assert.match(tokensSrc, /--swatch-wheel:\s*conic-gradient\(from 90deg/)

    // Daily editor UI must never expose seed, layer depth, coordinates, geometry parameters, or partial reroll.
    const editorBlock = studioSrc.slice(studioSrc.indexOf('function editor('), studioSrc.indexOf('export function mountAppearance('))
    for (const forbidden of ['birthSeed', '层深', 'z-index', '坐标', '几何参数', '局部重抽', 'data-ps="seed"']) {
        assert.equal(editorBlock.includes(forbidden), false, `editor UI must not expose ${forbidden}`)
    }
})
