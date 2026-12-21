// Shared Searchable AgentPicker SSOT (bottom-docked trigger + upward popover).
// Reused identically across Workspace, Calendar, and Customize (1..100+ agents).
import { esc, tt } from './i18n.js'
import { overlayHost } from './ui.js'
import { renderAvatarHtml, renderOwnerAvatarHtml } from './avatars.js'
import { filterAgentPickerItems } from './shell_logic.js'

const CHEV_UP = '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><polyline points="18 15 12 9 6 15"/></svg>'
const SEARCH_IC = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>'
const CHECK_IC = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>'
const PLUS_IC = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>'

let openPop = null

export function closeAgentPicker() {
    if (!openPop) return
    const { el, anchor, off } = openPop
    openPop = null
    if (off) off()
    if (el && el.isConnected) el.remove()
    if (anchor) anchor.setAttribute('aria-expanded', 'false')
}

export function renderAgentPickerHtml({
    app,
    selectedId = null,
    includeAll = false,
    includeMe = false,
    variant = 'footer',
    testId = 'agent-picker',
} = {}) {
    const ids = (app && app.identities) || []
    const activeId = selectedId !== null && selectedId !== undefined ? selectedId : (app && app.identity && app.identity.id) || ''
    const owner = (app && app.ownerProfile) || { owner_name: tt('主人', 'Owner'), avatar_preset: 'bean-owner' }

    let avHtml = ''
    let name = ''
    let sub = ''
    if (includeAll && (activeId === '' || activeId === 'all')) {
        avHtml = `<span class="us-ap-badge">${tt('全', 'All')}</span>`
        name = tt('全部', 'All')
        sub = tt('全部成员', 'All calendars')
    } else if (includeMe && activeId === '_owner') {
        avHtml = `<span class="us-ap-av">${renderOwnerAvatarHtml(owner, { size: 32 })}</span>`
        name = tt('我', 'Me')
        sub = owner.owner_name || tt('主人', 'Owner')
    } else {
        const ident = ids.find((i) => i.id === activeId) || (app && app.identity) || { id: activeId || 'default', name: activeId || 'Ghost Bot' }
        avHtml = `<span class="us-ap-av">${renderAvatarHtml(ident, { size: 32 })}</span>`
        name = ident.name || ident.id || 'Ghost Bot'
        sub = ident.id && ident.id !== name ? ident.id : tt('在线', 'Active')
    }

    return `<button type="button" class="us-agent-picker variant-${esc(variant)}" data-agent-picker="${esc(testId)}" aria-haspopup="listbox" aria-expanded="false">`
        + avHtml
        + `<span class="us-ap-meta"><span class="us-ap-name">${esc(name)}</span><span class="us-ap-sub">${esc(sub)}</span></span>`
        + `<span class="us-ap-chev" aria-hidden="true">${CHEV_UP}</span>`
        + `</button>`
}

export function openAgentPickerPopover(anchor, {
    app,
    selectedId = null,
    includeAll = false,
    includeMe = false,
    showCreate = false,
    onSelect,
    onCreate,
} = {}) {
    if (openPop && openPop.anchor === anchor) {
        closeAgentPicker()
        return
    }
    closeAgentPicker()
    const menu = document.createElement('div')
    menu.className = 'us-agent-menu'
    menu.setAttribute('role', 'listbox')
    const owner = (app && app.ownerProfile) || { owner_name: tt('主人', 'Owner'), avatar_preset: 'bean-owner' }
    const currentId = selectedId !== null && selectedId !== undefined ? selectedId : (app && app.identity && app.identity.id) || ''
    let query = ''

    menu.innerHTML = `<div class="us-agent-search-wrap">${SEARCH_IC}<input type="search" class="us-agent-search" placeholder="${esc(tt('搜索伙伴…', 'Search agents…'))}" aria-label="${esc(tt('搜索伙伴', 'Search agents'))}"></div>`
        + `<div class="us-agent-list"></div>`
        + (showCreate ? `<div class="us-agent-foot"><button type="button" class="us-agent-create">${PLUS_IC}<span>${esc(tt('新建伙伴', 'New Ghost Bot'))}</span></button></div>` : '')

    const listEl = menu.querySelector('.us-agent-list')
    const searchEl = menu.querySelector('.us-agent-search')
    const createBtn = menu.querySelector('.us-agent-create')

    const drawList = () => {
        const { specials, agents } = filterAgentPickerItems((app && app.identities) || [], {
            query,
            includeAll,
            includeMe,
            owner,
            labels: {
                all: tt('全部', 'All'),
                allSub: tt('全部成员', 'All calendars'),
                me: tt('我', 'Me'),
                active: tt('在线', 'Active'),
            },
        })
        const rowHtml = (item) => {
            const isSel = (item.id === 'all' && (currentId === '' || currentId === 'all')) || item.id === currentId
            let av = ''
            if (item.kind === 'all') av = `<span class="us-ap-badge">${tt('全', 'All')}</span>`
            else if (item.kind === 'owner') av = `<span class="us-ap-av">${renderOwnerAvatarHtml(owner, { size: 24 })}</span>`
            else av = `<span class="us-ap-av">${renderAvatarHtml(item.identity, { size: 24 })}</span>`
            return `<button type="button" class="us-agent-opt${isSel ? ' on' : ''}" role="option" aria-selected="${isSel}" data-pick-id="${esc(item.id)}">`
                + av
                + `<span class="us-ap-meta"><span class="us-ap-name">${esc(item.label)}</span>${item.sub ? `<span class="us-ap-sub">${esc(item.sub)}</span>` : ''}</span>`
                + (isSel ? `<span class="us-agent-check" aria-hidden="true">${CHECK_IC}</span>` : '')
                + `</button>`
        }
        const parts = []
        if (specials.length) parts.push(specials.map(rowHtml).join(''))
        if (specials.length && agents.length) parts.push('<div class="us-agent-sep"></div>')
        if (agents.length) parts.push(agents.map(rowHtml).join(''))
        if (!parts.length) parts.push(`<div class="us-agent-empty">${esc(tt('无匹配伙伴', 'No matching agents'))}</div>`)
        listEl.innerHTML = parts.join('')
        listEl.querySelectorAll('[data-pick-id]').forEach((btn) => {
            btn.onclick = () => {
                const picked = btn.dataset.pickId
                closeAgentPicker()
                if (onSelect) onSelect(picked)
            }
        })
    }

    drawList()
    searchEl.oninput = () => { query = searchEl.value; drawList() }
    if (createBtn) {
        createBtn.onclick = () => {
            closeAgentPicker()
            if (onCreate) onCreate()
        }
    }

    const host = overlayHost() || document.body
    host.append(menu)
    anchor.setAttribute('aria-expanded', 'true')

    // Anchor bottom-edge upward above the bottom-docked trigger
    const r = anchor.getBoundingClientRect()
    const w = Math.max(248, Math.min(284, Math.round(r.width + 12)))
    menu.style.width = `${w}px`
    const left = Math.max(8, Math.min(window.innerWidth - w - 8, r.left))
    menu.style.left = `${Math.round(left)}px`
    const spaceAbove = r.top - 10
    if (spaceAbove >= 160) {
        menu.style.top = 'auto'
        menu.style.bottom = `${Math.max(10, Math.round(window.innerHeight - r.top + 6))}px`
    } else {
        menu.style.bottom = 'auto'
        menu.style.top = `${Math.min(window.innerHeight - 240, Math.round(r.bottom + 6))}px`
    }

    const onDown = (ev) => {
        if (!menu.contains(ev.target) && !anchor.contains(ev.target)) closeAgentPicker()
    }
    const onKey = (ev) => {
        if (ev.key === 'Escape') { ev.stopPropagation(); closeAgentPicker(); anchor.focus() }
    }
    setTimeout(() => {
        document.addEventListener('pointerdown', onDown, true)
        document.addEventListener('keydown', onKey, true)
    }, 0)
    openPop = {
        el: menu,
        anchor,
        off: () => {
            document.removeEventListener('pointerdown', onDown, true)
            document.removeEventListener('keydown', onKey, true)
        },
    }
    searchEl.focus()
}
