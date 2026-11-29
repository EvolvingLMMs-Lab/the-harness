// Settings shell (SSOT aligned with src/harness/settings.py CATALOG_PAGES):
//   - Two explicit scopes in the left rail: Global (this computer) and Identity (selected agent).
//   - Top search bar filters all shown settings live and renders interactive rows inline.
//   - Compact searchable Identity Switcher (sorted: current -> recently active -> name) with
//     quick "New identity…" action replaces the old flat alphabetical button strip.
//   - Legacy section aliases (permissions, computer, packages, connectors, personalization, data)
//     resolve cleanly so every in-app entry point keeps working.
import { esc, tt, language, sectionName, GLOBAL_SECTIONS, IDENTITY_SECTIONS } from './i18n.js'
import { get as fetchJson, post, failed } from './api.js'
import { $, $$, on, loading, problem, dialogOpen, menuOpen, empty } from './ui.js'
import { icon } from './icons.js'
import { settingRow, wireSettings } from './fields.js'
import { rulesDialog } from './rules.js'
import { prefs } from './prefs.js'
import { resolveSection, isIdentityPage, filterIdentities, searchSettings } from './settings_logic.js'
import * as general from './pages/general.js'
import * as model from './pages/model.js'
import * as safety from './pages/safety.js'
import * as integrations from './pages/integrations.js'
import * as about from './pages/about.js'
import * as profile from './pages/profile.js'
import * as budget from './pages/budget.js'
import * as usage from './pages/usage.js'
import * as channels from './pages/channels.js'
import * as learned from './pages/learned.js'

const PAGES = { general, model, safety, integrations, about, profile, budget, usage, channels, learned }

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
let pickerOpen = false
let pickerQuery = ''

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
    return app.identities.find((i) => i.id === (target || app.identity.id))
        || { id: app.identity.id, name: app.identity.name }
}

function context(app, id) {
    const who = activeIdentity(app)
    const split = (name) => { const at = name.indexOf('.'); return [name.slice(0, at), name.slice(at + 1)] }
    const spec = (name) => {
        const [section, key] = split(name)
        if (section === 'spaces') return PLACE
        return (own && own.schema && own.schema[name]) || (core.schema[section] || {})[key] || {}
    }
    const mine = (name) => spec(name).scope === 'identity'
    const value = (name) => {
        const [section, key] = split(name)
        if (section === 'spaces') return ((own || {}).spaces || {})[key.replace(/\.proactive$/, '')]
        if (mine(name) && own && own.values && name in own.values) return own.values[name]
        const v = (core.values[section] || {})[key]
        return v !== undefined ? v : spec(name).default
    }
    const c = {
        app, section: id, id: who.id, name: who.name || who.id, many: app.identities.length > 1, pane: $('.pg-settings .pane'),
        get: read, spec, value, core: () => core, own: () => own,
        setting(name, options = {}) {
            const s = spec(name)
            if (s.shown === false) return ''
            const html = settingRow({ name, spec: s, value: value(name), ...options, tag: options.tag ?? '' })
            if (!s.advanced || options.inline) return html
            c.advanced.push(html)
            return ''
        },
        group(title, names) {
            const rows = names.map((name) => c.setting(name)).join('')
            return rows ? `<div class="lg">${esc(title)}</div>${rows}` : ''
        },
        advanced: [],
        async save(name, v) {
            const [section, key] = split(name)
            const r = mine(name)
                ? await post('/api/agent/settings', { identity: who.id, key: name, value: v })
                : await post('/api/app/settings', { [section]: { [key]: v } })
            if (!r.ok) return r
            if (mine(name)) {
                if (r.data && r.data.values) { own = r.data; seen.set('/api/agent/settings' + JSON.stringify({ identity: who.id }), own) }
            } else {
                if (r.data && r.data.values) { core = { ...core, values: r.data.values }; seen.set('/api/app/settings{}', core) }
                if (app.applied) app.applied(section, key, v)
            }
            return r
        },
        reload() { seen.clear(); return open(app, id) },
    }
    return c
}

function renderPickerPopover(app) {
    const who = activeIdentity(app)
    const rows = filterIdentities(app.identities, pickerQuery, app.identity.id)
    const items = rows.length
        ? rows.map((i) => {
            const selected = i.id === who.id
            const isActive = i.id === app.identity.id
            const meta = [i.id, i.model || ''].filter(Boolean).join(' · ')
            return `<button type="button" class="id-item${selected ? ' on' : ''}" data-act="settings-target" data-arg="${esc(i.id)}">`
                + `<span class="id-dot">${esc((i.name || i.id || '?').slice(0, 1).toUpperCase())}</span>`
                + `<span class="id-info"><b>${esc(i.name || i.id)}${isActive ? ` <em>${tt('当前', 'active')}</em>` : ''}</b><small>${esc(meta)}</small></span>`
                + (selected ? `<span class="id-chk">✓</span>` : '')
                + `</button>`
        }).join('')
        : `<div class="id-empty">${tt('没有匹配的 Ghost Bot', 'No matching Ghost Bots')}</div>`
    return `<div class="id-pop" data-id-pop role="dialog" aria-label="${tt('切换 Ghost Bot', 'Switch Ghost Bot')}">`
        + (app.identities.length > 4 || pickerQuery
            ? `<input type="search" class="id-pop-q" data-id-search value="${esc(pickerQuery)}" placeholder="${tt('搜索 Ghost Bot…', 'Search Ghost Bots…')}" aria-label="${tt('搜索 Ghost Bot', 'Search Ghost Bots')}">`
            : '')
        + `<div class="id-pop-list">${items}</div>`
        + `<div class="id-pop-foot"><button type="button" class="id-new" data-act="settings-new-identity">${icon('plus', 13)}<span>${tt('新建 Ghost Bot…', 'New Ghost Bot…')}</span></button></div>`
        + `</div>`
}

function renderNav(app, id) {
    const who = activeIdentity(app)
    const navBtn = ([sid, zh, en]) => `<button type="button" data-act="settings" data-arg="${sid}" class="${sid === id && !navSearch ? 'on' : ''}"${sid === id && !navSearch ? ' aria-current="page"' : ''}>${tt(zh, en)}</button>`
    const switcher = `<div class="id-pick-wrap">`
        + `<button type="button" class="id-pick${pickerOpen ? ' open' : ''}" data-act="settings-picker" aria-expanded="${pickerOpen}">`
        + `<span class="id-dot">${esc((who.name || who.id || '?').slice(0, 1).toUpperCase())}</span>`
        + `<span class="id-pick-name">${esc(who.name || who.id)}</span>`
        + `<span class="id-pick-chev">${icon('down', 12)}</span>`
        + `</button>`
        + (pickerOpen ? renderPickerPopover(app) : '')
        + `</div>`
    return `<div class="nt">${tt('设置', 'Settings')}</div>`
        + `<div class="nav-search"><input type="search" data-settings-search value="${esc(navSearch)}" placeholder="${tt('搜索设置…', 'Search settings…')}" aria-label="${tt('搜索设置', 'Search settings')}"></div>`
        + `<div class="nav-grp">${tt('本机', 'Global')}</div>`
        + GLOBAL_SECTIONS.filter(([sid]) => PAGES[sid]).map(navBtn).join('')
        + `<div class="nav-grp nav-grp-id"><span>Ghost Bot</span><button type="button" class="nav-add" data-act="settings-new-identity" title="${tt('新建 Ghost Bot', 'New Ghost Bot')}">${icon('plus', 13)}</button></div>`
        + switcher
        + IDENTITY_SECTIONS.filter(([sid]) => PAGES[sid]).map(navBtn).join('')
        + `<div class="nf"><button type="button" class="back" data-act="settings-close" data-tip="${tt('返回对话', 'Back to chat')}" data-keys="Esc">${icon('left', 15)}<span>${tt('返回', 'Back')}</span></button></div>`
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
        body += `<div class="lg"><span>${esc(sectionName(pageId))}${scopeTag}</span><button type="button" class="lb" data-act="settings-jump" data-arg="${esc(pageId)}">${tt('打开页面', 'Open page')}</button></div>`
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
    const idq = nav.querySelector('[data-id-search]')
    if (idq) {
        idq.focus()
        idq.oninput = () => {
            pickerQuery = idq.value
            const pos = idq.selectionStart
            const pop = nav.querySelector('[data-id-pop]')
            if (pop) pop.outerHTML = renderPickerPopover(app)
            wireNav(app)
            const next = $('.pg-settings [data-id-search]')
            if (next) { next.focus(); try { next.setSelectionRange(pos, pos) } catch {} }
        }
    }
}

function renderCurrentSearch(app) {
    const pane = $('.pg-settings .pane')
    if (!pane || !ctx) return
    const q = navSearch.trim()
    if (!q) { open(app, app.section || 'general'); return }
    pane.innerHTML = renderSearchPane(ctx, q)
    wireSettings(pane, (name, v) => ctx.save(name, v), (name, told) => rulesDialog(ctx, name, told))
}

export async function open(app, rawId, again = false) {
    const id = resolveSection(rawId)
    if (target && !app.identities.some((i) => i.id === target)) target = null
    app.section = id
    const s = $('.pg-settings')
    const inNav = !s.classList.contains('open') || (s.querySelector('nav').contains(document.activeElement) && !document.activeElement.matches('input'))
    const nav = s.querySelector('nav')
    const searchFocused = document.activeElement && document.activeElement.matches('[data-settings-search]')
    if (!searchFocused) {
        nav.innerHTML = renderNav(app, id)
        wireNav(app)
    }

    const entry = $('.pg-foot .set'), side = $('.pg-side')
    if (entry && side && entry.getClientRects().length && !s.classList.contains('open')) {
        const sidePadBottom = parseFloat(getComputedStyle(side).paddingBottom) || 10
        const rise = Math.max(0, Math.round(side.getBoundingClientRect().bottom - sidePadBottom - entry.getBoundingClientRect().bottom))
        s.style.setProperty('--back-rise', `${rise}px`)
    }

    const pane = s.querySelector('.pane')
    const page = PAGES[id]
    const who = activeIdentity(app)
    const scopePill = page.identity
        ? `<button type="button" class="id-pill" data-act="settings-picker"><span class="id-dot">${esc((who.name || who.id || '?').slice(0, 1).toUpperCase())}</span><span>${esc(who.name || who.id)}</span>${icon('down', 11)}</button>`
        : ''
    const head = () => `<div class="lt"><h2>${esc(sectionName(id))}</h2>${scopePill}</div>`
    const markKey = `${id}/${who.id}`
    if (!s.classList.contains('open') || pane.dataset.page !== markKey) {
        if (!navSearch.trim()) { pane.innerHTML = head() + loading(); pane.scrollTop = 0 }
    }
    pane.dataset.page = markKey
    s.classList.add('open')
    if (inNav && !again && !pickerOpen) {
        const activeBtn = s.querySelector('nav button.on')
        if (activeBtn) activeBtn.focus({ preventScroll: true })
    }

    if (!again) fresh = new Set()
    changed = again ? null : () => { if (app.section === id && !pane.contains(document.activeElement) && !dialogOpen() && !menuOpen() && !pickerOpen && !navSearch.trim()) open(app, id, true) }
    const [settings, mine] = await Promise.all([read('/api/app/settings'), read('/api/agent/settings', { identity: who.id })])
    if (app.section !== id || pane.dataset.page !== markKey) return
    core = settings || { values: {}, schema: {} }
    own = mine
    ctx = context(app, id)

    if (navSearch.trim()) {
        renderCurrentSearch(app)
        return
    }

    let html
    if (!Object.keys(core.schema || {}).length) {
        seen.delete('/api/app/settings{}')
        html = problem(failed.get('/api/app/settings') || {}, { title: tt('无法加载设置', 'Failed to load settings'), retry: 'settings' })
    } else {
        try {
            html = await page.draw(ctx)
            if (ctx.advanced.length) {
                html += `<details class="adv"${prefs.get(`settings.advanced.${id}`, false) ? ' open' : ''}><summary>${tt('高级', 'Advanced')}<small>${tt(`${ctx.advanced.length} 项`, `${ctx.advanced.length} setting${ctx.advanced.length === 1 ? '' : 's'}`)}</small></summary>${ctx.advanced.join('')}</details>`
            }
        } catch (error) {
            console.error(error)
            html = problem({ error: String((error && error.message) || error) }, { title: tt('页面渲染失败', 'Failed to render page'), retry: 'settings' })
        }
    }
    if (app.section !== id || pane.dataset.page !== markKey) return
    const at = pane.contains(document.activeElement) ? document.activeElement : null
    const sign = at ? [at.dataset.act, at.dataset.arg, (at.closest('[data-name]') || {}).dataset?.name, at.id] : null
    const top = pane.scrollTop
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

export function closeSettings(app) {
    const s = $('.pg-settings'), was = s.classList.contains('open')
    pickerOpen = false; pickerQuery = ''; navSearch = ''
    app.section = null; s.classList.remove('open')
    if (was && (s.contains(document.activeElement) || document.activeElement === document.body)) {
        const back = $('.pg-foot .set')
        if (back) back.focus()
    }
}

export function follow() { target = null; seen.clear() }
export const current = () => ctx

export function actions(app) {
    on('settings', (n) => {
        navSearch = ''; pickerOpen = false; pickerQuery = ''
        return open(app, n.dataset.arg || app.section || 'general')
    })
    on('settings-jump', (n) => {
        navSearch = ''; pickerOpen = false; pickerQuery = ''
        return open(app, n.dataset.arg || 'general')
    })
    on('settings-close', () => closeSettings(app))
    on('settings-picker', () => {
        pickerOpen = !pickerOpen
        pickerQuery = ''
        const nav = $('.pg-settings nav')
        if (nav) { nav.innerHTML = renderNav(app, app.section || 'general'); wireNav(app) }
    })
    on('settings-target', (n) => {
        target = n.dataset.arg === app.identity.id ? null : n.dataset.arg
        pickerOpen = false; pickerQuery = ''
        const nextPage = isIdentityPage(app.section) ? app.section : 'profile'
        return open(app, nextPage)
    })
    on('settings-new-identity', () => {
        pickerOpen = false; pickerQuery = ''
        if (app.newIdentity) app.newIdentity()
    })
    document.addEventListener('click', (e) => {
        if (!pickerOpen) return
        if (!e.target || !e.target.isConnected) return
        if (e.target.closest('.id-pick-wrap') || e.target.closest('.id-pill')) return
        pickerOpen = false; pickerQuery = ''
        const nav = $('.pg-settings nav')
        if (nav && app.section) { nav.innerHTML = renderNav(app, app.section); wireNav(app) }
    })
    for (const page of Object.values(PAGES)) if (page.actions) page.actions(app)
}
