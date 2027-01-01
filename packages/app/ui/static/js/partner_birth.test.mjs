// A5.1 tests: Model-first 438px New Partner single card, 330px portrait popover,
// birth look state machine, 8 MB upload validation, unified /api/partners creation
// with step-wise avatar upload fault tolerance, clone/import source-permission verification,
// roster merge, and CSS token compliance.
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
    applyBirthAvatarAction,
    applyBirthModelChange,
    canSubmitNewPartner,
    dataUrlToBlob,
    initialFace,
    mergePartnerRoster,
    positionPortraitPopover,
    validUpload,
} = await import('./partner_recipe.js')
const { avatarUrl } = await import('./avatars.js')

const ONE_PX_PNG_DATA_URL = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='

// ── 1. Model-matched multiple creations & template-less models ───────────────
test('same model generates distinct non-bald variants while preserving family; template-less models generate freely', () => {
    for (const model of ['Claude', 'DeepSeek']) {
        const expectedTemplate = Face.template(model)
        assert.ok(expectedTemplate >= 0, `${model} must have a dedicated family template`)
        const urls = new Set()
        for (let i = 0; i < 6; i++) {
            const face = initialFace(model, `seed-${model}-${i}`)
            assert.equal(face.template, expectedTemplate)
            assert.notEqual(face.hair, 'bare', `${model} default generation must not be bald`)
            urls.add(Face.url(face))
        }
        assert.equal(urls.size, 6, `${model} repeated creations should produce distinct looks`)
    }

    for (const freeModel of ['glm-5', 'local-custom']) {
        assert.equal(Face.template(freeModel), -1, `${freeModel} should have no family template`)
        const a = initialFace(freeModel, 'free-seed-a')
        const b = initialFace(freeModel, 'free-seed-b')
        assert.equal(a.template, -1)
        assert.notEqual(a.hair, 'bare', `${freeModel} free generation must not be bald`)
        assert.notEqual(b.hair, 'bare')
        assert.notEqual(Face.url(a), Face.url(b))
    }
})

// ── 2. Birth look & model-switch state machine ───────────────────────────────
test('applyBirthAvatarAction and applyBirthModelChange enforce manual vs automatic look transitions', () => {
    const startFace = initialFace('claude', 'birth-seed-1')
    let state = { face: startFace, upload: '', tab: 'hair', channel: '', filter: '', manual: false }

    // Unmodified state follows model family switches and keeps birthSeed.
    const switched = applyBirthModelChange(state, 'deepseek')
    assert.equal(switched.face.template, Face.template('deepseek'))
    assert.equal(switched.face.birthSeed, startFace.birthSeed)
    assert.equal(switched.manual, false)

    // Clicking "生成" (generate) regenerates model-matched look and keeps manual=false,
    // so switching model afterward still follows the new family.
    const generated = applyBirthAvatarAction(switched, 'generate', { model: 'deepseek', seed: 'gen-seed-2' })
    assert.equal(generated.manual, false)
    assert.equal(generated.upload, '')
    assert.equal(generated.face.template, Face.template('deepseek'))
    assert.equal(generated.face.birthSeed, startFace.birthSeed)
    assert.notEqual(Face.url(generated.face), Face.url(switched.face))

    const afterGenSwitch = applyBirthModelChange(generated, 'claude')
    assert.equal(afterGenSwitch.face.template, Face.template('claude'))
    assert.equal(afterGenSwitch.face.birthSeed, startFace.birthSeed)

    // Clicking "随机形象" (shuffle) sets manual=true and preserves birthSeed;
    // subsequent model switch keeps the shuffled look.
    const shuffled = applyBirthAvatarAction(afterGenSwitch, 'shuffle', { seed: 'shuffle-seed-1' })
    assert.equal(shuffled.manual, true)
    assert.equal(shuffled.upload, '')
    assert.equal(shuffled.face.birthSeed, startFace.birthSeed)
    assert.notEqual(shuffled.face.hair, 'bare')
    assert.equal(applyBirthModelChange(shuffled, 'gemini'), shuffled)

    // Tinting sets manual=true and locks look across model switches.
    const tinted = applyBirthAvatarAction(generated, 'tint', { tab: 'hair', channel: 'main', value: '#ee7711' })
    assert.equal(tinted.manual, true)
    assert.equal(tinted.face.colors['hair.main'], '#ee7711')
    assert.equal(applyBirthModelChange(tinted, 'gemini'), tinted)

    // Uploading image sets manual=true and upload data URL; model switch keeps upload.
    const uploaded = applyBirthAvatarAction(generated, 'upload', { dataUrl: ONE_PX_PNG_DATA_URL })
    assert.equal(uploaded.manual, true)
    assert.equal(uploaded.upload, ONE_PX_PNG_DATA_URL)
    assert.equal(applyBirthModelChange(uploaded, 'gpt-5'), uploaded)

    // Selecting generative look ("generate" or "shuffle") after upload clears upload
    // and restores editable generative appearance.
    const restoredByGen = applyBirthAvatarAction(uploaded, 'generate', { model: 'gpt-5', seed: 'restore-1' })
    assert.equal(restoredByGen.upload, '')
    assert.equal(restoredByGen.manual, false)
    assert.equal(restoredByGen.face.template, Face.template('gpt-5'))

    const restoredByShuffle = applyBirthAvatarAction(uploaded, 'shuffle', { seed: 'restore-2' })
    assert.equal(restoredByShuffle.upload, '')
    assert.equal(restoredByShuffle.manual, true)

    // Saving from full customizer sets manual=true and locks across model changes.
    const editedFace = Face.pick(generated.face, 'wear', 'p1')
    const customized = applyBirthAvatarAction(generated, 'customize', { face: editedFace })
    assert.equal(customized.manual, true)
    assert.equal(customized.face.wear, 'p1')
    assert.equal(applyBirthModelChange(customized, 'claude'), customized)
})

// ── 3. Upload validation, PNG Blob conversion & blank-name guard ─────────────
test('validUpload, dataUrlToBlob and canSubmitNewPartner enforce 8 MB formats and trimmed name', async () => {
    const max8Mb = 8 * 1024 * 1024
    assert.equal(validUpload({ type: 'image/png', size: max8Mb }), true)
    assert.equal(validUpload({ type: 'image/jpeg', size: 1024 }), true)
    assert.equal(validUpload({ type: 'image/webp', size: 2048 }), true)
    assert.equal(validUpload({ type: 'image/png', size: max8Mb + 1 }), false)
    assert.equal(validUpload({ type: 'image/png', size: 0 }), false)
    assert.equal(validUpload({ type: 'image/svg+xml', size: 128 }), false)
    assert.equal(validUpload({ type: 'application/pdf', size: 128 }), false)

    const blob = dataUrlToBlob(ONE_PX_PNG_DATA_URL)
    assert.ok(blob instanceof Blob)
    assert.equal(blob.type, 'image/png')
    const bytes = new Uint8Array(await blob.arrayBuffer())
    assert.deepEqual([...bytes.slice(0, 8)], [137, 80, 78, 71, 13, 10, 26, 10])

    assert.equal(canSubmitNewPartner({ name: '', busy: false, canCreate: true }), false)
    assert.equal(canSubmitNewPartner({ name: '   \t\n ', busy: false, canCreate: true }), false)
    assert.equal(canSubmitNewPartner({ name: '  Nova  ', busy: false, canCreate: true }), true)
    assert.equal(canSubmitNewPartner({ name: 'Nova', busy: true, canCreate: true }), false)
    assert.equal(canSubmitNewPartner({ name: 'Nova', busy: false, canCreate: false }), false)
})

// ── 4. 330px popover positioning: below first, flip above when tight, clamp ──
test('positionPortraitPopover anchors below avatar, flips above when bottom overflows, and clamps safely', () => {
    // Plenty of room below -> flush against avatar bottom edge.
    const below = positionPortraitPopover(
        { top: 200, bottom: 248 },
        280,
        { top: 0, bottom: 900 },
        6,
    )
    assert.equal(below.placement, 'below')
    assert.equal(below.top, 254)
    assert.equal(below.offsetTop, 54)

    // Bottom overflows, top has room -> flip upward flush against avatar top edge.
    const above = positionPortraitPopover(
        { top: 360, bottom: 408 },
        280,
        { top: 0, bottom: 560 },
        6,
    )
    assert.equal(above.placement, 'above')
    assert.equal(above.top, 74)
    assert.equal(above.offsetTop, -286)
    assert.ok(above.top + 280 <= 360 - 6, 'flipped popover must sit cleanly above the avatar')

    // Neither below nor above fits completely -> safely clamped inside container bounds.
    const clamped = positionPortraitPopover(
        { top: 180, bottom: 228 },
        300,
        { top: 20, bottom: 360 },
        6,
    )
    assert.ok(clamped.top >= 26, 'clamped popover must not escape top bound')
    assert.ok(clamped.top + 300 <= 354, 'clamped popover must not escape bottom bound')
})

// ── 5. Unified /api/partners roster merge & avatarUrl compatibility ──────────
test('mergePartnerRoster merges /api/partners with legacy runtime fields and avatarUrl supports both routes', () => {
    const merged = mergePartnerRoster(
        {
            partners: [
                {
                    id: 'default',
                    partner_id: 'default',
                    display_name: 'Default',
                    default_model: 'anthropic/claude-sonnet',
                    avatar: { kind: 'asset', source: 'generated', url: '/api/partners/default/avatar' },
                    has_avatar: true,
                    avatar_mtime: 20,
                    status: 'active',
                },
                {
                    id: 'nova',
                    partner_id: 'nova',
                    display_name: 'Nova',
                    default_model: 'deepseek/deepseek-chat',
                    persona_summary: 'Calm reviewer',
                    avatar: { kind: 'asset', source: 'uploaded', url: '/api/partners/nova/avatar' },
                    has_avatar: true,
                    avatar_mtime: 30,
                    workspace_dir: '/repo',
                    status: 'active',
                },
            ],
        },
        [
            {
                id: 'default',
                name: 'Default',
                current: true,
                model: 'anthropic/claude-sonnet',
                model_provider: 'anthropic',
                model_name: 'Claude Sonnet',
                iris_skin: { skin_hash: 'abc' },
                iris_mounts: [{ mount: 'head' }],
                avatar_source: 'generated',
                has_avatar: true,
                avatar_mtime: 10,
            },
        ],
    )

    assert.equal(merged.length, 2)
    const def = merged.find(x => x.id === 'default')
    assert.equal(def.current, true)
    assert.deepEqual(def.iris_skin, { skin_hash: 'abc' })
    assert.equal(def.model_provider, 'anthropic')
    assert.equal(def.avatar_mtime, 20)
    assert.match(avatarUrl(def), /^\/api\/partners\/default\/avatar\?v=20/)

    const nova = merged.find(x => x.id === 'nova')
    assert.equal(nova.model, 'deepseek/deepseek-chat')
    assert.equal(nova.model_provider, 'deepseek')
    assert.equal(nova.avatar_source, 'uploaded')
    assert.equal(nova.workspace_dir, '/repo')
    assert.match(avatarUrl(nova), /^\/api\/partners\/nova\/avatar\?v=30/)

    // Legacy fixture without partner_id or avatar.url still routes to /api/app/avatar.
    assert.match(
        avatarUrl({ id: 'river', has_avatar: true, avatar_mtime: 2 }),
        /^\/api\/app\/avatar\?identity=river&v=2/,
    )
})

// ── 6. End-to-end mountNewPartner DOM behavior (order, cancel, dedup, 403 retry) ──
function createMiniDom() {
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
            this.listeners = new Map()
            this.className = ''
            this.value = ''
            this.checked = false
            this.hidden = false
            this.disabled = false
            this.inert = false
            this.textContent = ''
            this.offsetWidth = 330
            this.offsetHeight = 280
            this.onclick = null
            this.oninput = null
            this.onchange = null
            this.onkeydown = null
            this._innerHTML = ''
            this._rect = { left: 100, right: 148, top: 200, bottom: 248, width: 48, height: 48 }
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
                replace: (a, b) => {
                    this.classList.remove(a)
                    this.classList.add(b)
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
            else if (k === 'checked') this.checked = true
            else if (k === 'hidden') this.hidden = true
            else if (k === 'disabled') this.disabled = true
            else if (k.startsWith('data-')) this.dataset[toCamel(k.slice(5))] = val
        }
        getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null }
        removeAttribute(k) {
            this.attrs.delete(k)
            if (k === 'hidden') this.hidden = false
            if (k === 'disabled') this.disabled = false
        }
        append(...nodes) {
            for (const n of nodes) {
                if (!n || typeof n === 'string') continue
                n.parentNode = this
                this.children.push(n)
            }
        }
        replaceChildren(...nodes) {
            this.children = []
            this.append(...nodes)
        }
        remove() {
            if (!this.parentNode) return
            const idx = this.parentNode.children.indexOf(this)
            if (idx >= 0) this.parentNode.children.splice(idx, 1)
            this.parentNode = null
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
        getBoundingClientRect() { return this._rect }
        addEventListener(type, fn) {
            if (!this.listeners.has(type)) this.listeners.set(type, new Set())
            this.listeners.get(type).add(fn)
        }
        removeEventListener(type, fn) { this.listeners.get(type)?.delete(fn) }
        get innerHTML() { return this._innerHTML }
        set innerHTML(html) {
            this._innerHTML = String(html ?? '')
            this.children = []
            parseInto(this, this._innerHTML)
        }
        matches(sel) {
            sel = sel.trim()
            if (sel.startsWith('.')) return this.classList.contains(sel.slice(1))
            const attrMatch = sel.match(/^\[([a-zA-Z0-9_-]+)(?:="([^"]*)")?\]$/)
            if (attrMatch) {
                const [, k, val] = attrMatch
                if (!this.attrs.has(k)) return false
                return val === undefined ? true : this.attrs.get(k) === val
            }
            return this.tagName === sel.toUpperCase()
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

    const doc = {
        documentElement: new MiniEl('html'),
        body: new MiniEl('body'),
        activeElement: null,
        createElement: tag => new MiniEl(tag),
        querySelector: sel => doc.body.querySelector(sel),
        querySelectorAll: sel => doc.body.querySelectorAll(sel),
        contains: node => doc.body.contains(node),
        addEventListener() {},
        removeEventListener() {},
    }
    doc.documentElement.dataset.theme = 'dark'
    doc.documentElement.append(doc.body)
    const layer = new MiniEl('div', { class: 'pg-layer open' })
    doc.body.append(layer)
    return { doc, layer, MiniEl }
}

test('mountNewPartner renders 438px card in model->avatar+name->persona->project->create order, prevents duplicate submit, handles 403 avatar retry, and writes 0 records on cancel', async () => {
    const { doc, layer, MiniEl } = createMiniDom()
    const prevDoc = globalThis.document
    const prevWin = globalThis.window
    const prevFetch = globalThis.fetch
    const prevInnerH = globalThis.innerHeight

    globalThis.document = doc
    globalThis.window = globalThis
    globalThis.innerHeight = 900

    const calls = []
    let createDelay = null
    let avatarStatus = 200
    let switchedTo = ''

    globalThis.fetch = async (url, init = {}) => {
        const method = init.method || 'GET'
        const headers = init.headers || {}
        const body = typeof init.body === 'string' ? JSON.parse(init.body) : init.body
        calls.push({ url: String(url), method, headers, body })

        if (String(url) === '/api/partners' && method === 'POST') {
            if (createDelay) await createDelay
            const pid = body.partner_id || 'nova'
            return {
                ok: true,
                status: 201,
                statusText: 'Created',
                text: async () => JSON.stringify({ ok: true, partner: { id: pid, partner_id: pid, display_name: body.display_name } }),
            }
        }
        if (/^\/api\/partners\/[^/]+\/avatar$/.test(String(url)) && method === 'PUT') {
            if (avatarStatus !== 200) {
                return {
                    ok: false,
                    status: avatarStatus,
                    statusText: 'Forbidden',
                    text: async () => JSON.stringify({ error: { code: 'forbidden', message: 'missing partner.update' } }),
                }
            }
            return {
                ok: true,
                status: 200,
                statusText: 'OK',
                text: async () => JSON.stringify({ ok: true, url: String(url) }),
            }
        }
        return { ok: true, status: 200, statusText: 'OK', text: async () => JSON.stringify({ ok: true }) }
    }

    try {
        const { mountNewPartner } = await import('./partner_studio.js')
        const allModels = [
            { id: 'anthropic/claude-sonnet', provider: 'anthropic', model: 'claude-sonnet', name: 'Claude Sonnet' },
            { id: 'deepseek/deepseek-chat', provider: 'deepseek', model: 'deepseek-chat', name: 'DeepSeek Chat' },
        ]
        const app = {
            identities: [{ id: 'default', name: 'Default' }],
            hasPermission: perm => perm === 'partner.create',
            switchIdentity: async id => { switchedTo = id },
            reloadIdentities: async () => {},
        }

        // Case A: Field order, popover dialog semantics, blank-name guard, IME guard, cancel writes 0 records.
        const d1 = new MiniEl('div', { class: 'dlg' })
        layer.append(d1)
        mountNewPartner(app, d1, {
            initial: { appearance: { face: initialFace('claude', 'order-seed'), upload: ONE_PX_PNG_DATA_URL, tab: 'hair', channel: '', filter: '', manual: true } },
            allModels,
            llm: { id: 'anthropic/claude-sonnet' },
            defaultModelLabel: 'Claude Sonnet',
            reopen: () => {},
        })

        const html = d1.innerHTML
        const posModel = html.indexOf('data-model')
        const posPortrait = html.indexOf('data-portrait')
        const posName = html.indexOf('data-name')
        const posSoul = html.indexOf('data-soul')
        const posProject = html.indexOf('data-ps="folder"')
        const posCreate = html.indexOf('data-create')
        assert.ok(posModel > 0 && posPortrait > posModel && posName > posPortrait, 'Model must render above Avatar & Name')
        assert.ok(posSoul > posName && posProject > posSoul && posCreate > posProject, 'Order must be Model -> Avatar+Name -> Persona -> Project -> Create')

        const pop = d1.querySelector('.ps-pop')
        assert.equal(pop.getAttribute('role'), 'dialog')
        assert.ok(pop.getAttribute('aria-label'))

        // Blank name keeps Create disabled and blocks Ctrl+Enter.
        assert.equal(d1.querySelector('[data-create]').disabled, true)
        const nameInput = d1.querySelector('[data-name]')
        nameInput.value = '   '
        nameInput.oninput({ target: nameInput })
        assert.equal(d1.querySelector('[data-create]').disabled, true)
        d1.onkeydown({ key: 'Enter', ctrlKey: true, isComposing: false, stopPropagation() {}, preventDefault() {} })
        await new Promise(r => setTimeout(r, 0))
        assert.equal(calls.length, 0, 'whitespace-only name must not submit')

        // IME composing Ctrl+Enter must NOT submit even with a valid name.
        nameInput.value = 'Nova'
        nameInput.oninput({ target: nameInput })
        assert.equal(d1.querySelector('[data-create]').disabled, false)
        d1.onkeydown({ key: 'Enter', ctrlKey: true, isComposing: true, stopPropagation() {}, preventDefault() {} })
        await new Promise(r => setTimeout(r, 0))
        assert.equal(calls.length, 0, 'IME composing Ctrl+Enter must not submit')

        // Cancel writes 0 records.
        const cancelBtn = d1.querySelector('[data-cancel]')
        await d1.onclick({ target: cancelBtn })
        assert.equal(calls.length, 0, 'cancel must produce 0 write requests')

        // Case B: Anti-duplicate submit + step-wise 403 putAvatar fault tolerance + raw PNG Blob upload.
        calls.length = 0
        switchedTo = ''
        avatarStatus = 403
        let releaseCreate
        createDelay = new Promise(resolve => { releaseCreate = resolve })

        const d2 = new MiniEl('div', { class: 'dlg' })
        layer.classList.add('open')
        layer.append(d2)
        mountNewPartner(app, d2, {
            initial: {
                name: '  Nova  ',
                soul: 'Careful code partner',
                appearance: { face: initialFace('claude', 'submit-seed'), upload: ONE_PX_PNG_DATA_URL, tab: 'hair', channel: '', filter: '', manual: true },
            },
            allModels,
            llm: { id: 'anthropic/claude-sonnet' },
            defaultModelLabel: 'Claude Sonnet',
            reopen: () => {},
        })

        const createBtn = d2.querySelector('[data-create]')
        // Fire two overlapping submits (click + Ctrl+Enter) while POST /api/partners is in-flight.
        const firstSubmit = d2.onclick({ target: createBtn })
        d2.onkeydown({ key: 'Enter', ctrlKey: true, isComposing: false, stopPropagation() {}, preventDefault() {} })
        releaseCreate()
        await firstSubmit

        const createCalls = calls.filter(c => c.url === '/api/partners' && c.method === 'POST')
        const avatarCalls = calls.filter(c => c.url === '/api/partners/nova/avatar' && c.method === 'PUT')
        assert.equal(createCalls.length, 1, 'overlapping submits must send exactly 1 POST /api/partners')
        assert.ok(createCalls[0].headers['Idempotency-Key'], 'POST /api/partners must attach Idempotency-Key')
        assert.equal(createCalls[0].body.display_name, 'Nova')
        assert.equal(createCalls[0].body.persona_summary, 'Careful code partner')
        assert.equal(avatarCalls.length, 1, 'PUT /api/partners/nova/avatar should be attempted after create')
        assert.ok(avatarCalls[0].body instanceof Blob, 'putAvatar must send raw binary PNG Blob')
        assert.equal(avatarCalls[0].headers['Content-Type'], 'image/png')

        // After 403 putAvatar failure, card stays open, body is inert, and Retry only retries PUT avatar (never duplicates POST /api/partners).
        assert.equal(d2.querySelector('.ps-body').inert, true)
        assert.equal(d2.querySelector('[data-create]').disabled, false)
        assert.equal(switchedTo, '', 'failed avatar upload must pause before closing so user can retry or skip')

        avatarStatus = 200
        createDelay = null
        await d2.onclick({ target: d2.querySelector('[data-create]') })
        assert.equal(
            calls.filter(c => c.url === '/api/partners' && c.method === 'POST').length,
            1,
            'retrying avatar upload must NEVER create a duplicate partner',
        )
        assert.equal(
            calls.filter(c => c.url === '/api/partners/nova/avatar' && c.method === 'PUT').length,
            2,
            'retrying avatar upload must retry PUT /api/partners/nova/avatar',
        )
        assert.equal(switchedTo, 'nova', 'successful retry must switch to the new partner')

        // Case C: Create failure preserves draft in place & retries with same Idempotency-Key; permission gate blocks create.
        calls.length = 0
        switchedTo = ''
        let failCreateOnce = true
        const prevMockFetch = globalThis.fetch
        globalThis.fetch = async (url, init = {}) => {
            if (String(url) === '/api/partners' && (init.method || 'GET') === 'POST' && failCreateOnce) {
                failCreateOnce = false
                calls.push({ url: String(url), method: 'POST', headers: init.headers || {}, body: JSON.parse(init.body) })
                return {
                    ok: false,
                    status: 500,
                    statusText: 'Internal Server Error',
                    text: async () => JSON.stringify({ error: { message: 'temporary failure' } }),
                }
            }
            return prevMockFetch(url, init)
        }
        const d3 = new MiniEl('div', { class: 'dlg' })
        layer.classList.add('open')
        layer.append(d3)
        mountNewPartner(app, d3, {
            initial: {
                name: 'Echo',
                soul: 'Draft kept on failure',
                folder: '/tmp/proj',
                appearance: { face: initialFace('deepseek', 'retry-seed'), upload: ONE_PX_PNG_DATA_URL, tab: 'hair', channel: '', filter: '', manual: true },
            },
            allModels,
            llm: { id: 'deepseek/deepseek-chat' },
            defaultModelLabel: 'DeepSeek Chat',
            reopen: () => {},
        })
        await d3.onclick({ target: d3.querySelector('[data-create]') })
        assert.equal(d3.querySelector('[data-name]').value, 'Echo', 'failed create must keep draft name in place')
        assert.equal(d3.querySelector('[data-soul]').textContent, 'Draft kept on failure', 'failed create must keep draft persona')
        assert.match(d3.querySelector('.ps-status').textContent, /temporary failure/)

        // Retry reuses the same Idempotency-Key and succeeds.
        await d3.onclick({ target: d3.querySelector('[data-create]') })
        const retryCreates = calls.filter(c => c.url === '/api/partners' && c.method === 'POST')
        assert.equal(retryCreates.length, 2)
        assert.equal(retryCreates[0].headers['Idempotency-Key'], retryCreates[1].headers['Idempotency-Key'])
        assert.equal(switchedTo, 'echo')

        // Case D: Missing partner.create permission disables Create and blocks submit.
        calls.length = 0
        const d4 = new MiniEl('div', { class: 'dlg' })
        layer.classList.add('open')
        layer.append(d4)
        mountNewPartner(
            { ...app, hasPermission: () => false },
            d4,
            {
                initial: { name: 'Blocked', appearance: { face: initialFace('claude', 'no-perm'), upload: ONE_PX_PNG_DATA_URL, tab: 'hair', channel: '', filter: '', manual: true } },
                allModels,
                llm: { id: 'anthropic/claude-sonnet' },
                defaultModelLabel: 'Claude Sonnet',
                reopen: () => {},
            },
        )
        assert.equal(d4.querySelector('[data-create]').disabled, true)
        await d4.onclick({ target: d4.querySelector('[data-create]') })
        assert.equal(calls.length, 0, 'missing partner.create permission must block POST /api/partners')
    } finally {
        globalThis.document = prevDoc
        globalThis.window = prevWin
        globalThis.fetch = prevFetch
        globalThis.innerHeight = prevInnerH
    }
})

// ── 7. Static & contract guards (CSS token cleanliness, SSE topic, clone/import gate) ──
test('A5.1 static contract: CSS token cleanliness, unified partners client, SSE partner topic, and clone/import verification', () => {
    const css = fs.readFileSync(path.join(staticDir, 'partner_studio.css'), 'utf8')
    const apiSrc = fs.readFileSync(path.join(__dirname, 'api.js'), 'utf8')
    const appSrc = fs.readFileSync(path.join(__dirname, 'app.js'), 'utf8')
    const studioSrc = fs.readFileSync(path.join(__dirname, 'partner_studio.js'), 'utf8')
    const wizardSrc = fs.readFileSync(path.join(__dirname, 'bot_wizard.js'), 'utf8')

    // partner_studio.css cleaned hardcoded #293242 / color: white while keeping color-input rainbow wheel via --swatch-wheel token.
    const tokensCss = fs.readFileSync(path.join(staticDir, 'tokens.css'), 'utf8')
    assert.equal(css.includes('#293242'), false, 'partner_studio.css must not contain hardcoded #293242')
    assert.doesNotMatch(css, /color:\s*white\b/, 'partner_studio.css must not hardcode color: white')
    assert.match(css, /background:\s*var\(--swatch-wheel\)/, 'partner_studio.css must use --swatch-wheel token')
    assert.match(tokensCss, /--swatch-wheel:\s*conic-gradient\(from 90deg/, 'color input rainbow wheel token must stay intact')
    assert.match(css, /width:\s*min\(438px,\s*calc\(100vw - 24px\)\)/)
    assert.match(css, /width:\s*330px/)

    // api.js exposes unified partners client with Idempotency-Key and binary putAvatar.
    assert.match(apiSrc, /export const partners\s*=/)
    assert.ok(apiSrc.includes('/api/partners'))
    assert.ok(apiSrc.includes('/avatar'))
    assert.ok(apiSrc.includes('/appearance'))

    // app.js subscribes to partner SSE topic & events and gates newIdentity on partner.create.
    assert.match(appSrc, /topics:\s*'presence,approval,system,talk,group,moments,partner(?:,profile)?'/)
    for (const ev of ['partner.created', 'partner.updated', 'partner.deleted']) {
        assert.ok(appSrc.includes(`'${ev}'`), `app.js must subscribe to ${ev}`)
    }
    assert.ok(appSrc.includes("hasPermission('partner.create')"))

    // mountNewPartner submits via partners.create & partners.putAvatar.
    assert.ok(studioSrc.includes('partners.create('))
    assert.ok(studioSrc.includes('partners.putAvatar('))

    // bot_wizard.js enforces independent source & permissions verification on clone & import,
    // and routes daily new/clone/import flows into partner_studio.js unified 438px card.
    assert.ok(wizardSrc.includes('data-verify-source-perms'))
    assert.ok(wizardSrc.includes('partners.create(partnerPayload)'))
    assert.equal(wizardSrc.includes("draft.startFrom === 'blank' && !initial.legacy"), false, 'daily clone & import must share the unified 438px card')
    assert.ok(studioSrc.includes('renderClone'))
    assert.ok(studioSrc.includes('renderImport'))
    assert.ok(studioSrc.includes('data-verify-source-perms'))
})

test('mountNewPartner unifies Clone and Import into the same 438px .ps-card without 3-step bar or blank-create tab', async () => {
    const { doc, layer, MiniEl } = createMiniDom()
    const prevDoc = globalThis.document
    const prevWin = globalThis.window
    const prevFetch = globalThis.fetch
    const prevInnerH = globalThis.innerHeight

    globalThis.document = doc
    globalThis.window = globalThis
    globalThis.innerHeight = 900

    const calls = []
    let switchedTo = ''
    globalThis.fetch = async (url, init = {}) => {
        const method = init.method || 'GET'
        const headers = init.headers || {}
        const body = typeof init.body === 'string' ? JSON.parse(init.body) : init.body
        calls.push({ url: String(url), method, headers, body })
        if (String(url) === '/api/partners' && method === 'POST') {
            const pid = body.partner_id || 'cloned-reviewer'
            return {
                ok: true, status: 201, statusText: 'Created',
                text: async () => JSON.stringify({ ok: true, partner: { id: pid, partner_id: pid, display_name: body.display_name } }),
            }
        }
        if (String(url) === '/api/app/elsewhere' && method === 'GET') {
            return { ok: true, status: 200, statusText: 'OK', text: async () => JSON.stringify({ found: [] }) }
        }
        return { ok: true, status: 200, statusText: 'OK', text: async () => JSON.stringify({ ok: true }) }
    }

    try {
        const { mountNewPartner } = await import('./partner_studio.js')
        const app = {
            identities: [{ id: 'p_reviewer', name: 'CodeReviewer' }],
            me: { participant_id: 'owner', permissions: ['partner.create', 'partner.update'] },
            hasPermission: perm => perm === 'partner.create' || perm === 'partner.update',
            switchIdentity: async id => { switchedTo = id },
            reloadIdentities: async () => {},
        }
        const dlg = new MiniEl('div', { class: 'dlg' })
        layer.append(dlg)

        mountNewPartner(app, dlg, {
            initial: { startFrom: 'clone' },
            allModels: [{ id: 'openai/gpt-5.4', provider: 'openai', model: 'gpt-5.4', enabled: true }],
            llm: { id: 'openai/gpt-5.4', provider: 'openai', model: 'gpt-5.4' },
            defaultModelLabel: 'GPT-5.4',
            reopen: () => {},
        })

        // Same 438px card class, zero legacy 3-step bar, zero blank-create tab, zero quota fields
        assert.equal(dlg.classList.contains('ps-card'), true)
        assert.equal(dlg.classList.contains('bw-dlg'), false)
        assert.equal(dlg.querySelector('.bw-seg'), null, 'clone card must not render redundant blank-create tabs')
        assert.equal(dlg.querySelector('[data-bw-advanced]'), null, 'clone card must not render low-frequency quota fields')
        assert.ok(dlg.querySelector('[data-ps="back-new"]'), 'clone card must have back button to New Partner card')
        assert.ok(dlg.querySelector('[data-clone-src]'))

        const nameInput = dlg.querySelector('[data-name]')
        const verifyChk = dlg.querySelector('[data-verify-source-perms]')
        const createBtn = dlg.querySelector('[data-create]')
        assert.ok(verifyChk && verifyChk.checked === false)
        assert.equal(createBtn.disabled, true)

        // Filling name alone still leaves Create disabled until source & permissions are verified
        nameInput.value = 'ReviewerCopy'
        nameInput.oninput({ target: nameInput })
        assert.equal(createBtn.disabled, true)
        await dlg.onclick({ target: createBtn })
        assert.equal(calls.length, 0)

        // Checking verification enables submit and posts to unified /api/partners with clone_from
        verifyChk.checked = true
        verifyChk.onchange({ target: verifyChk })
        assert.equal(createBtn.disabled, false)
        await dlg.onclick({ target: createBtn })
        const postReq = calls.find(c => c.url === '/api/partners' && c.method === 'POST')
        assert.ok(postReq)
        assert.ok(postReq.headers['Idempotency-Key'])
        assert.equal(postReq.body.clone_from, 'p_reviewer')
        assert.equal(postReq.body.display_name, 'ReviewerCopy')
        assert.equal(switchedTo, 'reviewercopy')

        // Import card uses same 438px .ps-card and enforces verification checkbox
        const impDlg = new MiniEl('div', { class: 'dlg' })
        layer.append(impDlg)
        mountNewPartner(app, impDlg, {
            initial: { startFrom: 'import' },
            allModels: [], llm: {}, defaultModelLabel: 'GPT-5.4', reopen: () => {},
        })
        assert.equal(impDlg.classList.contains('ps-card'), true)
        assert.equal(impDlg.querySelector('.bw-seg'), null)
        assert.ok(impDlg.querySelector('[data-imp-source]'))
        assert.ok(impDlg.querySelector('[data-verify-source-perms]'))
        assert.equal(impDlg.querySelector('[data-create]').disabled, true)

        // Clicking back switches smoothly back to New Partner card
        await impDlg.onclick({ target: impDlg.querySelector('[data-ps="back-new"]') })
        assert.ok(impDlg.querySelector('[data-portrait]'), 'back button must return to New Partner 438px card')
    } finally {
        globalThis.document = prevDoc
        globalThis.window = prevWin
        globalThis.fetch = prevFetch
        globalThis.innerHeight = prevInnerH
    }
})
