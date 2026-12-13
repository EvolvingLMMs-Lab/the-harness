// Desktop UI plugin for `boot-splash`: discovers installed splash packages via
// GET /api/boot-splash/splashes, caches descriptors in localStorage for zero-flash frame-0
// cold boot, lazily loads each splash's CSS + ES module entry (`/static/<pkg>/<entry>`),
// renders a schema-driven preview toolbar, and integrates with Settings › General,
// Command Palette, `/boot` (`/splash`), Escape, and overlay guards through the generic
// Harness UI plugin host API.
//
// Zero top-level DOM side effects and zero internal app imports so Node tests run standalone.

const STORAGE_KEY = 'harness.boot.plugins.v1'
const OFF_ALIASES = new Set(['off', 'none', 'disable', 'disabled', '0', '关闭'])

let hostRef = null
let active = null // { splash, mod, gen, opts }
let runGen = 0
let playedOnLoad = false
let switcherCollapsed = false
let moduleLoader = (url) => import(url)
let pluginCssHref = '/static/boot-splash/boot.css'

let state = {
    preset: 'off',
    sound: true,
    identityName: 'Ghost',
    identityId: 'HRN0001',
    splashes: [],       // [{ id, package, title, aliases, entry, styles, backdrop, supports_theme, settings_section }]
    pluginSchemas: {},  // { [settings_section]: { [key]: SettingSchema } }
    pluginValues: {},   // { [settings_section]: { [key]: value } }
}

const previewOverrides = {} // { [splashId]: { theme?, config?: { [key]: value } } }
const cssPromises = new Map()

function escHtml(text) {
    if (hostRef && typeof hostRef.esc === 'function') return hostRef.esc(text)
    return String(text ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
}

function currentLang() {
    if (hostRef && typeof hostRef.language === 'function') return hostRef.language()
    const nav = typeof navigator !== 'undefined' && navigator && navigator.language ? navigator.language : 'en'
    return String(nav).toLowerCase().startsWith('zh') ? 'zh' : 'en'
}

function tt(zh, en) {
    if (hostRef && typeof hostRef.tt === 'function') return hostRef.tt(zh, en)
    return currentLang() === 'zh' ? zh : en
}

export function setModuleLoader(fn) {
    moduleLoader = typeof fn === 'function' ? fn : ((url) => import(url))
}

export function listSplashes() {
    return (state.splashes || []).map((s) => ({ ...s }))
}

export function listSplashIds() {
    return (state.splashes || []).map((s) => s.id)
}

export function resolveBootPreset(raw) {
    const k = String(raw || '').trim().toLowerCase()
    if (!k || OFF_ALIASES.has(k)) return 'off'
    for (const sp of (state.splashes || [])) {
        if (!sp || !sp.id) continue
        if (sp.id.toLowerCase() === k) return sp.id
        if (Array.isArray(sp.aliases) && sp.aliases.some((a) => String(a || '').trim().toLowerCase() === k)) {
            return sp.id
        }
    }
    return null
}

export function normalizeBootPreset(raw) {
    return resolveBootPreset(raw) || 'off'
}

function findSplash(id) {
    const resolved = resolveBootPreset(id)
    if (!resolved || resolved === 'off') return null
    return (state.splashes || []).find((s) => s.id === resolved) || null
}

function readCache() {
    if (typeof localStorage === 'undefined') return null
    try {
        const raw = localStorage.getItem(STORAGE_KEY)
        return raw ? JSON.parse(raw) : null
    } catch {
        return null
    }
}

function writeCache() {
    if (typeof localStorage === 'undefined') return
    try {
        localStorage.setItem(STORAGE_KEY, JSON.stringify({
            preset: state.preset,
            sound: state.sound,
            identityName: state.identityName,
            identityId: state.identityId,
            splashes: state.splashes,
            pluginSchemas: state.pluginSchemas,
            pluginValues: state.pluginValues,
        }))
    } catch { /* ignore */ }
}

function currentDocTheme() {
    if (typeof document !== 'undefined' && document.documentElement && document.documentElement.dataset) {
        const t = document.documentElement.dataset.theme
        if (t === 'light' || t === 'dark') return t
    }
    return 'dark'
}

function localized(obj, fallback = '') {
    if (!obj || typeof obj !== 'object') return String(obj || fallback)
    const lang = currentLang()
    return String((lang === 'zh' ? (obj.zh || obj.en) : (obj.en || obj.zh)) || fallback)
}

function choiceLabel(spec, val) {
    if (!spec) return String(val)
    const key = String(val)
    if (spec.labels && spec.labels[key]) return localized(spec.labels[key], key)
    if (Array.isArray(spec.options)) {
        const hit = spec.options.find((o) => String(o.value) === key)
        if (hit) return localized(hit, key)
    }
    return key
}

function resolveSectionConfig(splash, extraConfig = null) {
    const sec = splash && splash.settings_section
    const schema = (sec && state.pluginSchemas && state.pluginSchemas[sec]) || {}
    const saved = (sec && state.pluginValues && state.pluginValues[sec]) || {}
    const ov = (previewOverrides[splash.id] && previewOverrides[splash.id].config) || {}
    const out = {}
    for (const [k, spec] of Object.entries(schema)) {
        if (spec && spec.default !== undefined) out[k] = spec.default
    }
    Object.assign(out, saved, ov, extraConfig || {})
    return out
}

function coerceQueryValue(spec, raw) {
    if (!spec) return raw
    if (spec.type === 'bool') return raw === '1' || raw === 'true'
    if (spec.type === 'int') {
        const n = parseInt(raw, 10)
        return Number.isFinite(n) ? n : spec.default
    }
    if (spec.type === 'float') {
        const n = parseFloat(raw)
        return Number.isFinite(n) ? n : spec.default
    }
    if (spec.type === 'choice' && Array.isArray(spec.choices)) {
        const hit = spec.choices.find((c) => String(c).toLowerCase() === String(raw).toLowerCase())
        return hit !== undefined ? hit : spec.default
    }
    return raw
}

function queryOverrides() {
    if (typeof location === 'undefined' || !location.search) return null
    try {
        const q = new URLSearchParams(location.search)
        const raw = q.get('boot')
        if (!raw) return null
        const low = raw.trim().toLowerCase()
        if (OFF_ALIASES.has(low)) return { preset: 'off', suppress: true }
        const splash = findSplash(raw)
        if (!splash) return { preset: raw, pending: true }
        const sec = splash.settings_section
        const schema = (sec && state.pluginSchemas && state.pluginSchemas[sec]) || {}
        const lowerParams = new Map()
        for (const [k, v] of q.entries()) {
            const lk = k.toLowerCase()
            if (!lowerParams.has(lk)) lowerParams.set(lk, v)
        }
        const config = {}
        for (const [key, spec] of Object.entries(schema)) {
            let val = q.get(key)
            if (val === null) val = lowerParams.get(key.toLowerCase()) ?? null
            if (val !== null) config[key] = coerceQueryValue(spec, val)
        }
        const themeParam = q.get('boot_theme') || q.get('theme')
        const soundParam = q.get('boot_sound')
        return {
            preset: splash.id,
            theme: themeParam === 'light' || themeParam === 'dark' ? themeParam : undefined,
            sound: soundParam === '0' || soundParam === 'false' ? false : (soundParam === '1' || soundParam === 'true' ? true : undefined),
            config,
            preview: q.get('boot_preview') !== '0',
        }
    } catch {
        return null
    }
}

// ── Lazy stylesheet loader ──
function cssId(href) {
    return 'hb-css-' + href.replace(/[^a-z0-9_-]+/gi, '-')
}

function ensureCss(href) {
    if (!href || typeof document === 'undefined' || !document.head) return Promise.resolve()
    if (cssPromises.has(href)) return cssPromises.get(href)
    const id = cssId(href)
    const existing = document.getElementById(id)
    if (existing) {
        const p = Promise.resolve()
        cssPromises.set(href, p)
        return p
    }
    const p = new Promise((resolve) => {
        const link = document.createElement('link')
        link.id = id
        link.rel = 'stylesheet'
        link.href = href
        let settled = false
        let timer = null
        const done = () => {
            if (settled) return
            settled = true
            if (timer) clearTimeout(timer)
            resolve()
        }
        link.addEventListener('load', done, { once: true })
        link.addEventListener('error', done, { once: true })
        timer = setTimeout(done, 1200)
        document.head.appendChild(link)
    })
    cssPromises.set(href, p)
    return p
}

// ── Backdrop curtain & overlay focus/occlusion guard ──
function backdropFor(splash, theme) {
    const bd = splash && splash.backdrop
    if (bd && typeof bd === 'object') return (theme === 'light' ? (bd.light || bd.dark) : (bd.dark || bd.light)) || '#0b0b0c'
    return typeof bd === 'string' && bd ? bd : '#0b0b0c'
}

function mountRoot() {
    const custom = hostRef && typeof hostRef.overlayHost === 'function' ? hostRef.overlayHost() : null
    return custom || (typeof document !== 'undefined' ? document.body : null)
}

function showCurtain(bgColor) {
    const root = mountRoot()
    if (typeof document === 'undefined' || !root) return
    removeCurtain()
    const el = document.createElement('div')
    el.className = 'hb-boot-curtain'
    el.dataset.modalOverlay = '1'
    el.style.setProperty('--hb-curtain-bg', bgColor)
    el.style.position = 'fixed'
    el.style.inset = '0'
    el.style.zIndex = '2147482900'
    el.style.background = bgColor
    el.style.pointerEvents = 'none'
    root.appendChild(el)
}

function removeCurtain() {
    if (typeof document === 'undefined' || typeof document.querySelectorAll !== 'function') return
    document.querySelectorAll('.hb-boot-curtain').forEach((n) => { if (n.parentNode) n.parentNode.removeChild(n) })
}

function showOverlayGuard(splashId) {
    const root = mountRoot()
    if (typeof document === 'undefined' || !root) return
    removeOverlayGuard()
    const el = document.createElement('div')
    el.id = 'hb-boot-guard'
    el.className = 'hb-boot-overlay'
    el.setAttribute('aria-hidden', 'true')
    el.dataset.modalOverlay = '1'
    el.dataset.splash = splashId
    root.appendChild(el)
}

function removeOverlayGuard() {
    if (typeof document === 'undefined') return
    const old = document.getElementById('hb-boot-guard')
    if (old && old.parentNode) old.parentNode.removeChild(old)
}

// ── Schema-driven top-center collapsible preview switcher ──
function removeSwitcher() {
    if (typeof document === 'undefined') return
    const old = document.getElementById('hb-switcher')
    if (old && old.parentNode) old.parentNode.removeChild(old)
}

function mountSwitcher(splash, opts) {
    const root = mountRoot()
    if (!opts.preview || typeof document === 'undefined' || !root) return null
    removeSwitcher()
    const bar = document.createElement('div')
    bar.id = 'hb-switcher'
    bar.setAttribute('role', 'toolbar')
    bar.setAttribute('aria-label', tt('开机动画预览切换', 'Boot animation preview'))
    if (switcherCollapsed) bar.classList.add('is-collapsed')

    const sec = splash.settings_section
    const schema = (sec && state.pluginSchemas && state.pluginSchemas[sec]) || {}
    const entries = Object.entries(schema).filter(([, spec]) => spec && spec.shown !== false && (spec.type === 'choice' || spec.type === 'bool'))

    const renderBar = () => {
        if (switcherCollapsed) {
            bar.classList.add('is-collapsed')
            bar.innerHTML = `<button type="button" class="sw-btn sw-sub" data-hb-act="expand">▾ ${escHtml(tt('预览栏', 'Controls'))}</button>`
                + `<button type="button" class="sw-btn sw-sub" data-hb-act="close" title="${escHtml(tt('关闭', 'Close'))}">×</button>`
            return
        }
        bar.classList.remove('is-collapsed')
        let html = (state.splashes || []).map((sp) =>
            `<button type="button" class="sw-btn${sp.id === splash.id ? ' on' : ''}" data-hb-preset="${escHtml(sp.id)}">${escHtml(localized(sp.title, sp.id))}</button>`
        ).join('')

        const hasInlineControls = entries.length > 0 || splash.supports_theme
        if (hasInlineControls) html += '<span class="sw-sep"></span>'

        const singleChoiceMode = entries.length === 1 && entries[0][1].type === 'choice'
            && Array.isArray(entries[0][1].choices) && entries[0][1].choices.length <= 6

        if (singleChoiceMode) {
            const [key, spec] = entries[0]
            const curVal = String(opts.config[key] ?? spec.default ?? '')
            html += spec.choices.map((val) =>
                `<button type="button" class="sw-btn sw-sub${String(val) === curVal ? ' on' : ''}" data-hb-set-key="${escHtml(key)}" data-hb-set-val="${escHtml(String(val))}">${escHtml(choiceLabel(spec, val))}</button>`
            ).join('')
        } else {
            for (const [key, spec] of entries) {
                const title = localized(spec.title, key)
                if (spec.type === 'choice' && Array.isArray(spec.choices) && spec.choices.length) {
                    const curVal = String(opts.config[key] ?? spec.default ?? spec.choices[0])
                    html += `<button type="button" class="sw-btn sw-sub" data-hb-cycle-key="${escHtml(key)}">${escHtml(`${title}:${choiceLabel(spec, curVal)}`)}</button>`
                } else if (spec.type === 'bool') {
                    const curBool = Boolean(opts.config[key] ?? spec.default)
                    html += `<button type="button" class="sw-btn sw-sub${curBool ? ' on' : ''}" data-hb-toggle-key="${escHtml(key)}">${escHtml(title)}</button>`
                }
            }
        }

        if (splash.supports_theme && !schema.theme) {
            html += `<button type="button" class="sw-btn sw-sub" data-hb-theme="${opts.theme === 'dark' ? 'light' : 'dark'}">${opts.theme === 'dark' ? tt('浅色', 'Light') : tt('深色', 'Dark')}</button>`
        }

        html += '<span class="sw-sep"></span>'
        html += `<button type="button" class="sw-btn sw-sub" data-hb-act="replay" title="${escHtml(tt('重播', 'Replay'))}">↻</button>`
        html += `<button type="button" class="sw-btn sw-sub${opts.sound ? ' on' : ''}" data-hb-act="sound" title="${escHtml(tt('音效与配音', 'Sound & voice'))}">${opts.sound ? '♪' : '✕♪'}</button>`
        html += `<button type="button" class="sw-btn sw-sub" data-hb-act="collapse" title="${escHtml(tt('收起预览栏', 'Collapse bar'))}">▴</button>`
        html += `<button type="button" class="sw-btn sw-sub" data-hb-act="close" title="${escHtml(tt('关闭', 'Close'))}">×</button>`
        bar.innerHTML = html
    }

    renderBar()
    bar.addEventListener('pointerdown', (e) => { e.stopPropagation() })
    bar.addEventListener('keydown', (e) => { e.stopPropagation() })
    bar.addEventListener('click', (e) => {
        e.stopPropagation()
        const btn = e.target && e.target.closest ? e.target.closest('button') : null
        if (!btn) return
        if (btn.dataset.hbPreset) {
            replay(btn.dataset.hbPreset, { sound: opts.sound, preview: true })
            return
        }
        if (btn.dataset.hbSetKey) {
            const k = btn.dataset.hbSetKey
            const v = btn.dataset.hbSetVal
            previewOverrides[splash.id] = { ...(previewOverrides[splash.id] || {}), config: { ...(previewOverrides[splash.id]?.config || {}), [k]: v } }
            replay(splash.id, { ...opts, config: { ...opts.config, [k]: v }, preview: true })
            return
        }
        if (btn.dataset.hbCycleKey) {
            const k = btn.dataset.hbCycleKey
            const spec = schema[k]
            if (spec && Array.isArray(spec.choices) && spec.choices.length) {
                const cur = String(opts.config[k] ?? spec.default ?? spec.choices[0])
                const idx = spec.choices.findIndex((c) => String(c) === cur)
                const next = spec.choices[(idx + 1) % spec.choices.length]
                previewOverrides[splash.id] = { ...(previewOverrides[splash.id] || {}), config: { ...(previewOverrides[splash.id]?.config || {}), [k]: next } }
                replay(splash.id, { ...opts, config: { ...opts.config, [k]: next }, preview: true })
            }
            return
        }
        if (btn.dataset.hbToggleKey) {
            const k = btn.dataset.hbToggleKey
            const next = !Boolean(opts.config[k])
            previewOverrides[splash.id] = { ...(previewOverrides[splash.id] || {}), config: { ...(previewOverrides[splash.id]?.config || {}), [k]: next } }
            replay(splash.id, { ...opts, config: { ...opts.config, [k]: next }, preview: true })
            return
        }
        if (btn.dataset.hbTheme) {
            previewOverrides[splash.id] = { ...(previewOverrides[splash.id] || {}), theme: btn.dataset.hbTheme }
            replay(splash.id, { ...opts, theme: btn.dataset.hbTheme, preview: true })
            return
        }
        const act = btn.dataset.hbAct
        if (act === 'collapse') { switcherCollapsed = true; renderBar(); return }
        if (act === 'expand') { switcherCollapsed = false; renderBar(); return }
        if (act === 'close') { stop(); return }
        if (act === 'replay') { replay(splash.id, { ...opts, preview: true }); return }
        if (act === 'sound') { replay(splash.id, { ...opts, sound: !opts.sound, preview: true }) }
    })
    root.appendChild(bar)
    return bar
}

// ── Splash mount & teardown ──
async function launchSplash(splash, opts, myGen) {
    showCurtain(backdropFor(splash, opts.theme))
    try {
        await Promise.all([ensureCss(pluginCssHref), ...(splash.styles || []).map((href) => ensureCss(href))])
        if (myGen !== runGen) return
        if (!splash.entry) {
            removeCurtain()
            return
        }
        const mod = await moduleLoader(splash.entry)
        if (myGen !== runGen) return
        if (active && active.gen === myGen) active.mod = mod
        removeCurtain()
        if (mod && typeof mod.mount === 'function') {
            await mod.mount({
                staticBase: `/static/${splash.package}`,
                overlayHost: () => mountRoot(),
                theme: opts.theme,
                lang: currentLang(),
                sound: Boolean(opts.sound),
                preview: Boolean(opts.preview),
                identity: { id: opts.identityId, name: opts.identityName },
                config: { ...opts.config },
                isStale: () => myGen !== runGen,
                onDone: () => {
                    if (!active || active.gen !== myGen) return
                    active = null
                    removeCurtain()
                    removeOverlayGuard()
                    removeSwitcher()
                },
            })
        }
    } catch {
        if (myGen === runGen) stop()
    }
}

export function isBootOpen() {
    if (active) return true
    if (typeof document === 'undefined') return false
    return Boolean(
        document.getElementById('hb-boot-guard')
        || (typeof document.querySelector === 'function' && (document.querySelector('.hb-boot-curtain') || document.querySelector('[data-hb-boot-overlay]')))
    )
}

export function stop() {
    const wasOpen = isBootOpen()
    runGen += 1
    const prev = active
    active = null

    if (prev && prev.mod && typeof prev.mod.unmount === 'function') {
        try { prev.mod.unmount() } catch { /* ignore */ }
    }
    removeCurtain()
    removeOverlayGuard()
    removeSwitcher()
    return wasOpen
}

export function replay(preset, options = {}) {
    const splash = findSplash(preset || state.preset)
    stop()
    if (!splash) return false
    if (typeof document === 'undefined' || !mountRoot()) return false

    const myGen = ++runGen
    const ov = previewOverrides[splash.id] || {}
    const config = resolveSectionConfig(splash, options.config)
    const theme = options.theme === 'light' || options.theme === 'dark'
        ? options.theme
        : (ov.theme === 'light' || ov.theme === 'dark'
            ? ov.theme
            : (config.theme === 'light' || config.theme === 'dark' ? config.theme : currentDocTheme()))

    const opts = {
        preset: splash.id,
        theme,
        sound: options.sound !== undefined ? Boolean(options.sound) : Boolean(state.sound),
        preview: Boolean(options.preview),
        identityName: String(options.identityName || state.identityName || 'Ghost'),
        identityId: String(options.identityId || state.identityId || 'HRN0001'),
        config,
    }

    active = { splash, mod: null, gen: myGen, opts }
    showOverlayGuard(splash.id)
    mountSwitcher(splash, opts)
    launchSplash(splash, opts, myGen)
    return true
}

export function syncConfig(app, splashesList = null) {
    if (Array.isArray(splashesList)) {
        state.splashes = splashesList.map((s) => ({ ...s }))
    }
    const pluginSchemas = {}
    const pluginValues = {}
    const schema = (app && app.schema) || {}
    const values = (app && app.values) || {}
    for (const sp of (state.splashes || [])) {
        const sec = sp && sp.settings_section
        if (!sec) continue
        if (schema[sec]) pluginSchemas[sec] = schema[sec]
        if (values[sec]) pluginValues[sec] = values[sec]
    }
    state.pluginSchemas = pluginSchemas
    state.pluginValues = pluginValues

    const bootVals = values.boot || {}
    if (bootVals.animation !== undefined) {
        state.preset = normalizeBootPreset(bootVals.animation)
    } else if (state.preset !== 'off' && !findSplash(state.preset)) {
        state.preset = 'off'
    }
    if (bootVals.sound !== undefined) {
        state.sound = Boolean(bootVals.sound)
    }
    if (app && app.identity && (app.identity.name || app.identity.id)) {
        state.identityName = app.identity.name || app.identity.id
        state.identityId = app.identity.id || state.identityId
    }
    writeCache()
}

function previewBoot(preset = null, opts = {}) {
    const app = hostRef && hostRef.app
    const bootVals = (app && app.values && app.values.boot) || {}
    const cur = normalizeBootPreset(bootVals.animation !== undefined ? bootVals.animation : state.preset)
    const fallback = (state.splashes && state.splashes[0] && state.splashes[0].id) || 'off'
    const chosen = preset ? normalizeBootPreset(preset) : (cur !== 'off' ? cur : fallback)
    if (chosen === 'off') return false
    return replay(chosen, {
        preview: true,
        sound: bootVals.sound !== undefined ? Boolean(bootVals.sound) : state.sound,
        identityName: (app && app.identity && app.identity.name) || state.identityName || 'Ghost',
        identityId: (app && app.identity && app.identity.id) || state.identityId || 'HRN0001',
        ...opts,
    })
}

function renderGeneralSettings(pageId, ctx) {
    if (pageId !== 'general') return ''
    const core = (ctx.core && ctx.core()) || {}
    const schema = core.schema || {}

    // Claim boot.* and every installed splash section so inactive splash configs stay folded out.
    ctx.claim('boot.animation')
    ctx.claim('boot.sound')
    for (const sp of (state.splashes || [])) {
        const sec = sp && sp.settings_section
        if (!sec || !schema[sec]) continue
        for (const key of Object.keys(schema[sec])) ctx.claim(`${sec}.${key}`)
    }

    const curBoot = ctx.value('boot.animation')
    const activeSplash = (state.splashes || []).find((s) => s.id === curBoot) || null
    const activeSection = activeSplash && activeSplash.settings_section
    const activeSchema = (activeSection && schema[activeSection]) || null

    let html = `<div class="lg">${escHtml(tt('开机动画', 'Boot animation'))}</div>`
        + ctx.setting('boot.animation')
    if (state.splashes.length) {
        html += ctx.setting('boot.sound')
        if (activeSchema) {
            html += Object.keys(activeSchema).map((k) => ctx.setting(`${activeSection}.${k}`)).join('')
        }
        html += `<div class="sr"><div><b>${escHtml(tt('预览开机动画', 'Preview boot animation'))}</b></div>`
            + `<div class="ctl"><button type="button" class="b" data-act="boot-preview">${escHtml(tt('预览', 'Preview'))}</button></div></div>`
    }
    return html
}

// ── Generic Harness UI plugin lifecycle exports ──
export function initEarly(host) {
    if (host) {
        hostRef = host
        if (host.staticBase) pluginCssHref = `${host.staticBase}/boot.css`
    }
    const cached = readCache()
    if (cached && typeof cached === 'object') {
        if (Array.isArray(cached.splashes)) state.splashes = cached.splashes
        if (cached.pluginSchemas && typeof cached.pluginSchemas === 'object') state.pluginSchemas = cached.pluginSchemas
        if (cached.pluginValues && typeof cached.pluginValues === 'object') state.pluginValues = cached.pluginValues
        if (cached.sound !== undefined) state.sound = Boolean(cached.sound)
        if (cached.identityName) state.identityName = cached.identityName
        if (cached.identityId) state.identityId = cached.identityId
        state.preset = normalizeBootPreset(cached.preset)
    }
    const q = queryOverrides()
    if (q) {
        if (q.suppress) {
            playedOnLoad = true
            return false
        }
        if (q.pending) return false
        playedOnLoad = true
        return replay(q.preset, q)
    }
    if (!playedOnLoad && state.preset !== 'off') {
        playedOnLoad = true
        return replay(state.preset, { preview: false })
    }
    return false
}

async function refreshFromHost(host) {
    const res = host && typeof host.get === 'function' ? await host.get('/api/boot-splash/splashes') : null
    const list = (res && Array.isArray(res.splashes)) ? res.splashes : []
    syncConfig(host ? host.app : null, list)
    if (playedOnLoad) return false
    const q = queryOverrides()
    if (q) {
        playedOnLoad = true
        if (q.suppress || q.pending) return false
        return replay(q.preset, q)
    }
    if (state.preset !== 'off') {
        playedOnLoad = true
        return replay(state.preset, { preview: false })
    }
    return false
}

export async function activate(host) {
    hostRef = host
    if (host && host.staticBase) pluginCssHref = `${host.staticBase}/boot.css`
    ensureCss(pluginCssHref)

    host.registerEscape(() => stop())
    host.registerKeyBlocker(() => isBootOpen())
    host.registerAction('boot-preview', (n) => previewBoot((n && n.dataset && n.dataset.arg) || null, { preview: true }))
    host.registerSettingsRenderer((pageId, ctx) => renderGeneralSettings(pageId, ctx))

    host.registerPaletteCommands(() => {
        const look = tt('外观', 'Appearance')
        return (state.splashes || []).map((sp) => ({
            title: tt(`预览开机动画：${(sp.title && sp.title.zh) || sp.id}`, `Preview boot animation: ${(sp.title && sp.title.en) || sp.id}`),
            group: look,
            icon: 'play',
            also: ['boot', 'splash', sp.id, (sp.title && sp.title.zh) || '', (sp.title && sp.title.en) || '', ...(sp.aliases || []), '开机', '动画'].join(' '),
            run: () => previewBoot(sp.id, { preview: true }),
        }))
    })

    // SSOT: `/boot` and `/splash` metadata (aliases, bilingual descriptions, hints) live solely in host.py `chat_commands`.
    const bindSlash = typeof host.registerSlashHandler === 'function'
        ? (name, fn) => host.registerSlashHandler(name, fn)
        : (name, fn) => host.registerSlashCommand(name, fn)
    bindSlash('boot', async (arg) => {
        const target = String(arg || '').trim().toLowerCase()
        if (target === 'off' || target === 'none' || target === '关闭') {
            await host.saveSetting('boot', 'animation', 'off')
            host.toast(tt('已关闭开机动画', 'Boot animation turned off'))
            return true
        }
        const ids = (state.splashes || []).map((s) => s.id)
        if (!ids.length) {
            host.toast(tt('未安装开机动画扩展包', 'No boot animation packages installed'))
            return true
        }
        const ok = previewBoot(target || null, { preview: true })
        if (!ok && target) {
            host.toast(tt(`可选：${[...ids, 'off'].join(' / ')}`, `Options: ${[...ids, 'off'].join(', ')}`), { error: true })
        }
        return true
    })

    host.onSettingsApplied((section, key) => {
        const isSplashSection = (state.splashes || []).some((s) => s.settings_section === section)
        if ((section === 'boot' && (key === 'animation' || key === 'sound')) || isSplashSection) {
            syncConfig(host.app)
            if (section === 'boot' && key === 'animation') host.reopenSettings('general')
        }
    })

    host.onIdentityChanged(() => {
        syncConfig(host.app)
    })

    await refreshFromHost(host)
}

export async function sync(host) {
    hostRef = host
    await refreshFromHost(host)
}

export function dispose() {
    stop()
    if (typeof document !== 'undefined') {
        const link = document.getElementById(cssId(pluginCssHref))
        if (link && link.parentNode) link.parentNode.removeChild(link)
    }
    cssPromises.clear()
    playedOnLoad = false
    hostRef = null
}
