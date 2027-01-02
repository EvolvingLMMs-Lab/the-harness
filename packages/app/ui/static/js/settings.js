// Settings shell (SSOT aligned with src/harness/settings.py CATALOG_PAGES):
//   - Two places for a page: the Settings overlay (this computer) and the Customize stage (a partner).
//   - Top search bar filters all shown settings live and renders interactive rows inline.
//   - Legacy section aliases (permissions, computer, packages, connectors, personalization, data)
//     resolve cleanly so every in-app entry point keeps working.
import { esc, tt, language, sectionName } from './i18n.js'
import { get as fetchJson, post, patch, failed } from './api.js'
import { $, $$, on, loading, problem, dialogOpen, menuOpen, empty, confirm } from './ui.js'
import { icon } from './icons.js'
import { renderAvatarHtml } from './avatars.js'
import { settingRow, wireSettings } from './fields.js'
import { rulesDialog } from './rules.js'
import { prefs } from './prefs.js'
import { closeModelConfigPopover, modelConfigPopoverOpen } from './models.js'
import {
    applyCatalog,
    canWriteSetting,
    catalogPageTitle,
    getCatalogPages,
    isIdentityPage,
    isStalePartnerContext,
    resolveSection,
    scopeOfSetting,
    searchSettings,
} from './settings_logic.js'
import * as plugins from './plugins.js'
import * as account from './pages/account.js'
import * as general from './pages/general.js'
import * as model from './pages/model.js'
import * as safety from './pages/safety.js'
import * as rules from './pages/rules.js'
import * as skills from './pages/skills.js'
import * as connectors from './pages/connectors.js'
import * as about from './pages/about.js'
import * as profile from './pages/profile.js'
import * as access from './pages/access.js'
import * as learned from './pages/learned.js'
import * as channels from './pages/channels.js'
import * as budget from './pages/budget.js'
import * as usage from './pages/usage.js'

const PAGES = {
    account, general, model, safety, rules, skills, mcp: connectors, about,
    profile, access, learned, channels, budget, usage,
}

// What the pages read, by request; kept while the window is open.
const seen = new Map()
let fresh = new Set()
let changed = null
function read(path, params) {
    const key = path + JSON.stringify(params || {})
    if (seen.has(key) && fresh.has(key)) return Promise.resolve(seen.get(key))
    fresh.add(key)
    const reading = fetchJson(path, params).then((value) => {
        const before = seen.get(key)
        if (value === null && before !== undefined && before !== null) return before
        seen.set(key, value)
        if (before !== undefined && JSON.stringify(before) !== JSON.stringify(value) && changed) changed()
        return value
    })
    return seen.has(key) ? Promise.resolve(seen.get(key)) : reading
}

let core = { values: {}, schema: {} }
let own = null
let target = null
let ctx = null
let navSearch = ''
let editorDirty = false
let dirtyPartnerId = null

export function setSettingsDirty(v, partnerId = null) {
    editorDirty = !!v
    dirtyPartnerId = editorDirty ? (partnerId || (ctx && ctx.id) || null) : null
}

export async function guardSettingsUnsaved() {
    if (!editorDirty) return true
    const leave = await confirm({
        title: tt('放弃未保存的修改？', 'Discard unsaved changes?'),
        text: tt('当前文件有尚未保存的编辑，切换后修改将会丢失。', 'Your edits in the current file have not been saved yet.'),
        yes: tt('放弃修改', 'Discard'),
        danger: true,
    })
    if (leave) { editorDirty = false; dirtyPartnerId = null }
    return leave
}

function mergePageTail(id, c, html) {
    let extra = ''
    if (!/^\s*<div\b[^>]*\bst-problem\b/.test(html || '')) {
        extra += plugins.renderSettings(id, c)
        extra += renderUnclaimedPackageSettings(id, c)
    }
    const adv = c.advanced.length
        ? `<details class="adv"${prefs.get(`settings.advanced.${id}`, false) ? ' open' : ''}><summary>${tt('高级', 'Advanced')}<small>${tt(`${c.advanced.length} 项`, `${c.advanced.length} setting${c.advanced.length === 1 ? '' : 's'}`)}</small></summary>${c.advanced.join('')}</details>`
        : ''
    const tail = extra + adv
    if ((html || '').includes('<div data-adv-slot></div>')) {
        return html.replace('<div data-adv-slot></div>', tail)
    }
    return (html || '') + tail
}

const PLACE = {
    type: 'choice',
    scope: 'identity',
    choices: [
        { value: 'off', en: 'Not on its own', zh: '不主动' },
        { value: 'learn', en: 'Learning only', zh: '只学习' },
        { value: 'do', en: 'Learning and doing', zh: '学习也做事' },
    ],
}

function activeIdentity(app) {
    return (app.identities || []).find((i) => i.id === (target || app.identity?.id))
        || { id: app.identity?.id || '', name: app.identity?.name || '' }
}

function pageHeading(id) {
    return catalogPageTitle(id, language()) || sectionName(id)
}

async function loadCoreSettings() {
    const [schemaDoc, globalRes] = await Promise.all([
        read('/api/settings/schema', { surface: 'app' }),
        read('/api/settings/global', { surface: 'app' }),
    ])
    if (globalRes && globalRes.values) {
        const pages = (schemaDoc && Array.isArray(schemaDoc.pages) && schemaDoc.pages)
            || (globalRes.catalog && Array.isArray(globalRes.catalog.pages) && globalRes.catalog.pages)
            || null
        const merged = {
            ...globalRes,
            schema: (schemaDoc && schemaDoc.schema) || globalRes.schema || {},
            ...(pages ? { catalog: { pages } } : {}),
        }
        if (merged.catalog) applyCatalog(merged.catalog)
        return merged
    }
    const legacy = await read('/api/app/settings')
    if (legacy && legacy.catalog) applyCatalog(legacy.catalog)
    return legacy
}

async function loadIdentitySettings(partnerId) {
    if (!partnerId) return null
    const encoded = encodeURIComponent(partnerId)
    const unified = await read(`/api/settings/identity/${encoded}`, { surface: 'app' })
    if (unified && unified.values) return unified
    return read('/api/agent/settings', { identity: partnerId })
}

export function createSettingsContext(app, id, {
    getCore = () => core,
    setCore = (next) => { core = next },
    getOwn = () => own,
    setOwn = (next) => { own = next },
    patchFn = patch,
    postFn = post,
    readFn = read,
    activeIdentityFn = activeIdentity,
} = {}) {
    const who = activeIdentityFn(app)
    const split = (name) => { const at = name.indexOf('.'); return [name.slice(0, at), name.slice(at + 1)] }
    const spec = (name) => {
        const [section, key] = split(name)
        if (section === 'spaces') return PLACE
        const curCore = getCore() || { values: {}, schema: {} }
        const curOwn = getOwn()
        return (curOwn && curOwn.schema && curOwn.schema[name]) || ((curCore.schema || {})[section] || {})[key] || {}
    }
    const mine = (name) => {
        const curCore = getCore() || { values: {}, schema: {} }
        const curOwn = getOwn()
        return scopeOfSetting(name, curCore.schema, curOwn && curOwn.schema) === 'identity'
    }
    const seenKeys = new Set()
    const value = (name) => {
        seenKeys.add(name)
        const [section, key] = split(name)
        const curCore = getCore() || { values: {}, schema: {} }
        const curOwn = getOwn()
        if (section === 'spaces') return ((curOwn || {}).spaces || {})[key.replace(/\.proactive$/, '')]
        if (mine(name) && curOwn && curOwn.values && name in curOwn.values) return curOwn.values[name]
        const v = ((curCore.values || {})[section] || {})[key]
        return v !== undefined ? v : spec(name).default
    }
    const canWriteGlobal = canWriteSetting(app, 'global')
    const canWriteIdentity = canWriteSetting(app, 'identity', who.id)
    const isStale = () => isStalePartnerContext(who.id, activeIdentityFn(app).id)
    const canWrite = (name) => canWriteSetting(app, mine(name) ? 'identity' : 'global', who.id)
    const c = {
        app, section: id, id: who.id, name: who.name || who.id, many: (app.identities || []).length > 1, pane: $('.pg-settings .pane'),
        canWriteGlobal, canWriteIdentity, isStale, canWrite,
        get: readFn, spec, value, core: () => getCore(), own: () => getOwn(),
        seen: seenKeys,
        claim(name) { seenKeys.add(name) },
        setting(name, options = {}) {
            seenKeys.add(name)
            const s = spec(name)
            if (s.shown === false) return ''
            if (Array.isArray(s.surfaces) && s.surfaces.length && !s.surfaces.includes('app')) return ''
            const fieldScope = mine(name) ? 'identity' : 'global'
            const disabled = Boolean(options.disabled) || !canWriteSetting(app, fieldScope, who.id)
            const html = settingRow({ name, spec: s, value: value(name), ...options, disabled, tag: options.tag ?? '' })
            if (!s.advanced || options.inline) return html
            c.advanced.push(html)
            return ''
        },
        group(title, names) {
            const rows = names.map((name) => c.setting(name)).join('')
            return rows ? `<div class="lg">${esc(title)}</div>${rows}` : ''
        },
        advanced: [],
        setDirty: (v) => setSettingsDirty(v, who.id),
        guardUnsaved: guardSettingsUnsaved,
        invalidateCache(prefix = '') {
            for (const key of [...seen.keys()]) {
                if (!prefix || key.startsWith(prefix)) {
                    seen.delete(key)
                    fresh.delete(key)
                }
            }
        },
        async save(name, v, extra = null) {
            const [section, key] = split(name)
            const isIdentity = mine(name)
            const savedPartnerId = who.id
            const fieldScope = isIdentity ? 'identity' : 'global'
            if (!canWriteSetting(app, fieldScope, savedPartnerId)) {
                return {
                    ok: false,
                    status: 403,
                    code: 'permission_denied',
                    error: tt('没有修改此设置的权限。', 'You do not have permission to change this setting.'),
                }
            }
            const hasExtra = Boolean(extra && typeof extra === 'object' && Object.keys(extra).length > 0)
            let r
            if (isIdentity) {
                const encoded = encodeURIComponent(savedPartnerId)
                if (section === 'spaces' || hasExtra) {
                    r = await postFn('/api/agent/settings', { identity: savedPartnerId, key: name, value: v, ...(hasExtra ? extra : {}) })
                } else {
                    r = await patchFn(`/api/settings/identity/${encoded}`, { [name]: v })
                    if (!r.ok && r.status === 404) {
                        r = await postFn('/api/agent/settings', { identity: savedPartnerId, key: name, value: v })
                    }
                }
            } else {
                r = await patchFn('/api/settings/global', { [section]: { [key]: v } })
                if (!r.ok && r.status === 404) {
                    r = await postFn('/api/app/settings', { [section]: { [key]: v } })
                }
            }
            if (!r.ok) return r
            if (isIdentity) {
                const encoded = encodeURIComponent(savedPartnerId)
                if (r.data && r.data.values) {
                    seen.set(`/api/settings/identity/${encoded}` + JSON.stringify({ surface: 'app' }), r.data)
                    seen.set('/api/agent/settings' + JSON.stringify({ identity: savedPartnerId }), r.data)
                }
                // Guard against late responses from a previous partner overwriting the currently active partner's state.
                if (isStalePartnerContext(savedPartnerId, activeIdentityFn(app).id)) return r
                if (r.data && r.data.values) setOwn(r.data)
                if (name === 'agent.workspace_path' || name === 'agent.workspace_quota_mb') {
                    c.invalidateCache('/api/app/about')
                    app.kick?.()
                }
                if ((name === 'agent.model' || name === 'agent.reasoning_effort' || name === 'agent.model_options') && app.reloadIdentities) app.reloadIdentities()
            } else {
                const curCore = getCore() || { values: {}, schema: {} }
                if (r.data && r.data.values) {
                    const nextCore = { ...curCore, values: r.data.values }
                    setCore(nextCore)
                    seen.set('/api/settings/global' + JSON.stringify({ surface: 'app' }), nextCore)
                    seen.set('/api/app/settings{}', nextCore)
                }
                if (app.applied) app.applied(section, key, v)
            }
            return r
        },
        async refreshBackgroundPane() {
            if (isIdentityPage(id) && isStalePartnerContext(who.id, activeIdentityFn(app).id)) return
            const pane = $('.pg-settings .pane')
            const page = PAGES[id]
            if (!pane || !page || app.section !== id) return
            const nextCtx = context(app, id)
            ctx = nextCtx
            let html
            try {
                html = mergePageTail(id, nextCtx, await page.draw(nextCtx))
            } catch {
                return
            }
            if (app.section !== id || isStalePartnerContext(nextCtx.id, activeIdentityFn(app).id)) return
            const top = pane.scrollTop
            const headEl = pane.querySelector(':scope > .lt')
            if (headEl) {
                while (headEl.nextSibling) headEl.nextSibling.remove()
                headEl.insertAdjacentHTML('afterend', html)
            } else {
                pane.innerHTML = html
            }
            pane.scrollTop = top
            wireSettings(pane, (name, v) => nextCtx.save(name, v), (name, told) => rulesDialog(nextCtx, name, told))
            const more = pane.querySelector('details.adv')
            if (more) more.ontoggle = () => prefs.set(`settings.advanced.${id}`, more.open)
            if (page.wire && !pane.querySelector(':scope > .st-problem')) page.wire(nextCtx, pane)
        },
        reload() {
            if (isIdentityPage(id) && isStalePartnerContext(who.id, activeIdentityFn(app).id)) return Promise.resolve()
            seen.clear()
            return open(app, id)
        },
    }
    return c
}

function context(app, id) {
    return createSettingsContext(app, id)
}

// Is Settings over the page? A partner page on the Customize stage is a page, not something over one.
export const isOverlay = () => { const s = $('.pg-settings'); return !!s && s.classList.contains('open') && !s.classList.contains('embedded') }
export const isDirty = () => editorDirty

function settle(app, id) {
    const s = $('.pg-settings'), stage = isIdentityPage(id) ? app.shell?.stage : null
    const home = stage || $('.app-body')
    if (home && s.parentElement !== home) home.append(s)
    s.classList.toggle('embedded', !!stage)
    $('.app').classList.toggle('settings-over', !stage)
}

export function renderNav(app, id) {
    const lang = language()
    const globalPages = getCatalogPages('global').filter((p) => PAGES[p.id])
    const labelOf = (p) => (p.title && (lang === 'zh' ? p.title.zh || p.title.en : p.title.en || p.title.zh)) || sectionName(p.id)
    const navBtn = (p) => `<button type="button" data-act="settings" data-arg="${esc(p.id)}" class="${p.id === id && !navSearch ? 'on' : ''}"${p.id === id && !navSearch ? ' aria-current="page"' : ''}>${esc(labelOf(p))}</button>`
    return `<div class="nt">${tt('设置', 'Settings')}</div>`
        + `<div class="nav-search"><input type="search" data-settings-search value="${esc(navSearch)}" placeholder="${tt('搜索设置…', 'Search settings…')}" aria-label="${tt('搜索设置', 'Search settings')}"></div>`
        + `<div class="nav-scroll">`
        + globalPages.map(navBtn).join('')
        + `</div>`
        + `<div class="nf"><button type="button" class="back" data-act="settings-close" data-keys="Esc" data-tip="${tt('返回', 'Back')}">${icon('left', 15)}<span>${tt('返回', 'Back')}</span></button></div>`
}

function renderSearchPane(c, query) {
    const hits = searchSettings(core.schema, own && own.schema, query, language())
    const head = `<div class="lt"><h2>${tt('搜索结果', 'Search results')}</h2><span class="fv">${tt(`${hits.length} 项`, `${hits.length} match${hits.length === 1 ? '' : 'es'}`)}</span></div>`
    if (!hits.length) return head + empty(tt(`没有找到与“${query}”相关的设置`, `No settings match "${query}"`))
    const groups = new Map()
    for (const h of hits) {
        if (!groups.has(h.page)) groups.set(h.page, [])
        groups.get(h.page).push(h)
    }
    let body = ''
    for (const [pageId, items] of groups) {
        const scopeTag = isIdentityPage(pageId) ? ` · ${esc(c.name)}` : ''
        body += `<div class="lg"><span>${esc(pageHeading(pageId))}${scopeTag}</span><button type="button" class="lb" data-act="settings-jump" data-arg="${esc(pageId)}">${tt('打开页面', 'Open page')}</button></div>`
        body += items.map((h) => c.setting(h.name, { inline: true })).join('')
    }
    return head + body
}

function wireNav(app) {
    const nav = $('.pg-settings nav')
    if (!nav) return
    const q = nav.querySelector('[data-settings-search]')
    if (q) {
        q.oninput = () => {
            navSearch = q.value
            const pos = q.selectionStart
            renderCurrentSearch(app)
            const cur = $('.pg-settings [data-settings-search]')
            if (cur && cur !== document.activeElement) { cur.focus(); try { cur.setSelectionRange(pos, pos) } catch {} }
        }
        q.onkeydown = (e) => {
            if (e.key === 'Escape' && navSearch) {
                e.preventDefault(); e.stopPropagation()
                navSearch = ''
                q.value = ''
                open(app, app.section || 'general')
            }
        }
    }
}

function renderCurrentSearch(app) {
    const pane = $('.pg-settings .pane')
    if (!pane || !ctx) return
    const q = navSearch.trim()
    if (!q) { open(app, app.section || 'general'); return }
    pane.classList.remove('is-split')
    pane.innerHTML = renderSearchPane(ctx, q)
    wireSettings(pane, (name, v) => ctx.save(name, v), (name, told) => rulesDialog(ctx, name, told))
}

export function renderUnclaimedPackageSettings(pageId, c, schemaOverride = null, ownSchemaOverride = null) {
    const schema = schemaOverride || (core && core.schema) || {}
    const ownSchema = ownSchemaOverride || (own && own.schema) || {}
    const lang = language()
    const bySection = new Map()
    const titleBySection = new Map()
    const collect = (section, key, spec) => {
        if (!spec || spec.shown === false || spec.page !== pageId) return
        if (Array.isArray(spec.surfaces) && spec.surfaces.length && !spec.surfaces.includes('app')) return
        const full = `${section}.${key}`
        if (c.seen.has(full)) return
        if (!bySection.has(section)) bySection.set(section, [])
        if (!bySection.get(section).includes(full)) bySection.get(section).push(full)
        if (!titleBySection.has(section) && spec.section_title) titleBySection.set(section, spec.section_title)
    }
    for (const [section, keys] of Object.entries(schema)) {
        if (!keys || typeof keys !== 'object') continue
        for (const [key, spec] of Object.entries(keys)) collect(section, key, spec)
    }
    for (const [full, spec] of Object.entries(ownSchema)) {
        const dot = full.indexOf('.')
        if (dot <= 0) continue
        const section = full.slice(0, dot)
        if (section === 'spaces') continue
        collect(section, full.slice(dot + 1), spec)
    }
    let out = ''
    for (const [section, names] of bySection) {
        if (!names.length) continue
        const secTitle = titleBySection.get(section)
        const fallback = section.replace(/[_-]+/g, ' ').replace(/^\w/, (ch) => ch.toUpperCase())
        const heading = secTitle ? ((lang === 'zh' ? secTitle.zh || secTitle.en : secTitle.en || secTitle.zh) || fallback) : fallback
        out += c.group(heading, names)
    }
    return out
}

export async function open(app, rawId, again = false, opts = null) {
    const rawNorm = String(rawId || '').trim().toLowerCase()
    if ((rawNorm === 'packages' || rawNorm === 'modules') && app?.openCustomizations) {
        if (!again && editorDirty && !(await guardSettingsUnsaved())) return
        return app.openCustomizations('modules', opts || {})
    }
    const id = resolveSection(rawId)
    if (id === 'packages' && app?.openCustomizations) {
        if (!again && editorDirty && !(await guardSettingsUnsaved())) return
        return app.openCustomizations('modules', opts || {})
    }
    if (target && !app.identities.some((i) => i.id === target)) target = null
    const nextWho = activeIdentity(app)
    if (dirtyPartnerId && isStalePartnerContext(dirtyPartnerId, nextWho.id)) {
        editorDirty = false
        dirtyPartnerId = null
    }
    if (!again && editorDirty && !(await guardSettingsUnsaved())) return
    if (!again) closeModelConfigPopover()
    if (isIdentityPage(id) && app.shell && !(app.view === 'customizations' && app.shell.tab === id)) return app.openCustomizations(id, opts || {})
    app.section = id
    settle(app, id)
    const s = $('.pg-settings')
    const inNav = !s.classList.contains('open') || (s.querySelector('nav').contains(document.activeElement) && !document.activeElement.matches('input'))
    const nav = s.querySelector('nav')
    const searchFocused = document.activeElement && document.activeElement.matches('[data-settings-search]')
    if (!searchFocused) {
        nav.innerHTML = renderNav(app, id)
        wireNav(app)
    }

    const pane = s.querySelector('.pane')
    const page = PAGES[id]
    if (page && page.onOpen && opts) page.onOpen(opts)
    pane.classList.toggle('is-split', Boolean(page && page.split && !navSearch.trim()))
    const who = activeIdentity(app)
    // Only a retired partner is shown without being the one in use; the picker below names the other.
    const scopePill = page.identity && target
        ? `<span class="id-pill"><span class="id-av">${renderAvatarHtml(who, { size: 18 })}</span><span class="id-pill-name">${esc(who.name || who.id)}</span></span>`
        : ''
    const head = () => `<div class="lt"><h2>${esc(pageHeading(id))}</h2>${scopePill}</div>`
    const markKey = `${id}/${who.id}`
    if (!s.classList.contains('open') || pane.dataset.page !== markKey) {
        if (!navSearch.trim()) { pane.innerHTML = head() + loading(); pane.scrollTop = 0 }
    }
    pane.dataset.page = markKey
    s.classList.add('open')
    const activeBtn = s.querySelector('nav button.on')
    if (activeBtn && typeof activeBtn.scrollIntoView === 'function') {
        activeBtn.scrollIntoView({ block: 'nearest', inline: 'nearest' })
    }
    if (inNav && !again && activeBtn) {
        activeBtn.focus({ preventScroll: true })
    }

    if (!again) fresh = new Set()
    changed = again ? null : () => { if (app.section === id && !editorDirty && !pane.contains(document.activeElement) && !dialogOpen() && !menuOpen() && !modelConfigPopoverOpen() && !navSearch.trim()) open(app, id, true) }
    const [settings, mine] = await Promise.all([loadCoreSettings(), loadIdentitySettings(who.id)])
    if (app.section !== id || pane.dataset.page !== markKey || isStalePartnerContext(who.id, activeIdentity(app).id)) return
    core = settings || { values: {}, schema: {} }
    if (core.catalog) applyCatalog(core.catalog)
    if (!searchFocused && !isIdentityPage(id)) {
        nav.innerHTML = renderNav(app, id)
        wireNav(app)
    }
    own = mine
    ctx = context(app, id)

    if (navSearch.trim()) {
        renderCurrentSearch(app)
        return
    }

    let html
    if (!Object.keys(core.schema || {}).length) {
        seen.delete('/api/settings/global' + JSON.stringify({ surface: 'app' }))
        seen.delete('/api/settings/schema' + JSON.stringify({ surface: 'app' }))
        seen.delete('/api/app/settings{}')
        const issue = failed.get('/api/settings/global') || failed.get('/api/settings/schema') || failed.get('/api/app/settings') || {}
        html = problem(issue, { title: tt('无法加载设置', 'Failed to load settings'), retry: 'settings' })
    } else {
        try {
            html = mergePageTail(id, ctx, await page.draw(ctx))
        } catch (error) {
            console.error(error)
            html = problem({ error: String((error && error.message) || error) }, { title: tt('页面渲染失败', 'Failed to render page'), retry: 'settings' })
        }
    }
    if (app.section !== id || pane.dataset.page !== markKey || isStalePartnerContext(who.id, activeIdentity(app).id)) return
    const at = pane.contains(document.activeElement) ? document.activeElement : null
    const sign = at ? [at.dataset.act, at.dataset.arg, (at.closest('[data-name]') || {}).dataset?.name, at.id] : null
    const top = pane.scrollTop
    pane.classList.toggle('is-split', Boolean(page && page.split && !/^\s*<div\b[^>]*\bst-problem\b/.test(html || '')))
    pane.innerHTML = head() + html
    pane.scrollTop = top
    wireSettings(pane, (name, v) => ctx.save(name, v), (name, told) => rulesDialog(ctx, name, told))
    const more = pane.querySelector('details.adv')
    if (more) more.ontoggle = () => prefs.set(`settings.advanced.${id}`, more.open)
    if (page.wire && !pane.querySelector(':scope > .st-problem')) page.wire(ctx, pane)
    if (sign) {
        const back = $$('[data-act], .sr[data-name] .ctl > *, [id]', pane).find((n) => (sign[0] && n.dataset.act === sign[0] && n.dataset.arg === sign[1])
            || (sign[2] && n.closest('[data-name]') && n.closest('[data-name]').dataset.name === sign[2]) || (sign[3] && n.id === sign[3]))
        if (back) back.focus({ preventScroll: true })
    }
}

export function closeSettings(app, { force = false } = {}) {
    // A page left on the Customize stage keeps its unsaved edits until the owner is back on it.
    if (!force && editorDirty && !isOverlay()) { app.section = null; return true }
    if (!force && editorDirty) {
        guardSettingsUnsaved().then((ok) => { if (ok) closeSettings(app, { force: true }) })
        return false
    }
    editorDirty = false
    dirtyPartnerId = null
    const s = $('.pg-settings'), was = s.classList.contains('open')
    navSearch = ''
    app.section = null; s.classList.remove('open')
    $('.app').classList.remove('settings-over')
    if (was && (s.contains(document.activeElement) || document.activeElement === document.body)) {
        const back = $('.rail-more')
        if (back) back.focus()
    }
    return true
}

export function syncIdentityChrome(app) {
    const s = $('.pg-settings')
    if (!s || !s.classList.contains('open')) return
    const who = activeIdentity(app)
    const label = who.name || who.id
    const pillAv = s.querySelector('.pane .id-pill .id-av')
    if (pillAv) pillAv.innerHTML = renderAvatarHtml(who, { size: 18 })
    const pillName = s.querySelector('.pane .id-pill .id-pill-name')
    if (pillName) pillName.textContent = label
}

export async function openFor(app, rawId, identityId, opts = null) {
    const nextId = identityId || (app.identity && app.identity.id) || ''
    if (dirtyPartnerId && isStalePartnerContext(dirtyPartnerId, nextId)) {
        editorDirty = false
        dirtyPartnerId = null
    }
    if (editorDirty && !(await guardSettingsUnsaved())) return
    target = identityId && identityId !== app.identity.id ? identityId : null
    seen.clear()
    return open(app, rawId, false, opts)
}

export function invalidateCache() { seen.clear(); fresh = new Set() }
export function follow() { target = null; editorDirty = false; dirtyPartnerId = null; invalidateCache() }
export const current = () => ctx

export function actions(app) {
    on('settings', (n) => {
        navSearch = ''
        return open(app, n.dataset.arg || app.section || 'general')
    })
    on('settings-jump', (n) => {
        navSearch = ''
        return open(app, n.dataset.arg || 'general')
    })
    on('settings-close', () => closeSettings(app))
    for (const page of Object.values(PAGES)) if (page.actions) page.actions(app)
}
