import { esc, tt } from './i18n.js'
import { overlayHost, menuOpen, dismissWithExit, isImeComposing } from './ui.js'
import { icon } from './icons.js'
import { renderAvatarHtml } from './avatars.js'
import { matchingRows, pickerRows } from './shell_logic.js'
import { modelLabel } from './models.js'
import { isStarted as keysStarted } from './keys.js'

let active
export function closeAgentPicker(refocus = false) {
    if (!active) return false
    const { controller, anchor, pop } = active
    active = null
    controller.abort()
    anchor.setAttribute('aria-expanded', 'false')
    dismissWithExit(pop, () => pop.remove(), 100)
    if (refocus && anchor && (typeof document.contains !== 'function' || document.contains(anchor))) anchor.focus()
    return true
}

function content(row, size) {
    const face = row.identity
        ? `<span class="us-ap-av">${renderAvatarHtml(row.identity, { size })}</span>`
        : `<span class="us-ap-badge" aria-hidden="true">${row.kind === 'all' ? icon('calendar') : tt('我', 'Me')}</span>`
    return face + `<span class="us-ap-meta"><span class="us-ap-name">${esc(row.label)}</span>`
        + (row.sub ? `<span class="us-ap-sub">${esc(row.sub)}</span>` : '') + '</span>'
}

// The trigger always derives from the full roster. A search only affects the open list.
export function mountPicker(slot, app, { calendar = false, selected = app.identity.id, onSelect } = {}) {
    const rows = pickerRows(app.identities, calendar, {
        all: tt('全部', 'All'), allSub: tt('所有伙伴 · 只读', 'All calendars · Read only'),
        me: tt('我', 'Me'), meSub: tt('我安排的日程 · 只读', 'Scheduled by me · Read only'),
        subOf: i => (i.model_provider || i.model) ? modelLabel({ provider: i.model_provider, model: i.model, model_name: i.model_name }) : '',
    })
    const current = rows.find(r => r.kind === 'all' ? selected === '' : r.kind === 'owner' ? selected === null : r.id === selected)
    if (!current) return
    if (calendar) for (const r of rows) {
        if (r.identity && r.id !== app.identity.id) r.sub = [r.sub, tt('只读', 'Read only')].filter(Boolean).join(' · ')
    }
    const label = calendar ? tt('选择日历', 'Select calendar') : tt('切换伙伴', 'Switch partner')
    const html = `<button class="us-agent-picker" type="button" aria-haspopup="dialog" aria-expanded="false" data-tip="${label}">`
        + content(current, 28) + `<span class="us-ap-chev">${icon('up', 14)}</span></button>`
    if (slot.pickerHtml !== html) {
        if (slot.contains(active?.anchor || null)) closeAgentPicker()
        slot.innerHTML = html
        slot.pickerHtml = html
    }
    const anchor = slot.firstElementChild
    anchor.onclick = () => {
        if (active?.anchor === anchor) return closeAgentPicker()
        closeAgentPicker()
        const pop = document.createElement('div')
        const controller = new AbortController()
        active = { pop, controller, anchor }
        pop.className = 'us-agent-menu'
        pop.role = 'dialog'
        pop.setAttribute('aria-label', label)
        const canCreate = !calendar && (typeof app.hasPermission === 'function'
            ? app.hasPermission('partner.create')
            : Array.isArray(app.me?.permissions) ? app.me.permissions.includes('partner.create') : true)
        const search = tt('搜索伙伴', 'Search partners')
        pop.innerHTML = `<div class="us-agent-search-wrap">${icon('search', 15)}<input type="search" class="us-agent-search" placeholder="${search}…" aria-label="${search}"></div>
            <div class="us-agent-list" role="listbox" aria-label="${label}"></div>`
            + (canCreate ? `<div class="us-agent-foot"><button type="button" class="us-agent-create">${icon('plus', 14)}${tt('新建伙伴', 'New partner')}</button></div>` : '')
        const list = pop.querySelector('.us-agent-list')
        const input = pop.querySelector('input')
        const rowHtml = new Map()
        for (let i = 0; i < rows.length; i++) {
            const r = rows[i]
            const isCurrent = r === current
            rowHtml.set(r, `<button type="button" role="option" data-row-idx="${i}" data-pick-id="${esc(r.id ?? (r.kind === 'all' ? 'all' : '_owner'))}" data-scope="${r.kind}" aria-selected="${isCurrent}" class="us-agent-opt${isCurrent ? ' on' : ''}">
                ${content(r, 24)}${isCurrent ? `<span class="us-agent-check">${icon('check', 14)}</span>` : ''}</button>`)
        }
        const selectRow = (row) => {
            if (!row) return
            closeAgentPicker()
            anchor.focus()
            if (row !== current) onSelect?.(row.kind === 'all' ? '' : row.kind === 'owner' ? null : row.id)
        }
        const draw = () => {
            const matches = matchingRows(rows, input.value)
            list.innerHTML = matches.length
                ? matches.map(r => rowHtml.get(r)).join('')
                : `<div role="status" class="us-agent-empty">${tt('无匹配伙伴', 'No matching partners')}</div>`
        }
        list.onclick = (e) => {
            const btn = e.target?.closest?.('button[data-row-idx]')
            if (!btn || !list.contains(btn)) return
            selectRow(rows[Number(btn.dataset.rowIdx)])
        }
        draw()
        input.oninput = draw
        const createBtn = pop.querySelector('.us-agent-create')
        if (createBtn) createBtn.onclick = () => { closeAgentPicker(); app.newIdentity() }
        const host = overlayHost() || document.body
        host.append(pop)
        anchor.setAttribute('aria-expanded', 'true')
        const rect = anchor.getBoundingClientRect()
        pop.style.width = Math.min(284, Math.max(248, rect.width + 12), innerWidth - 16) + 'px'
        pop.style.left = Math.max(8, Math.min(rect.left, innerWidth - pop.offsetWidth - 8)) + 'px'
        pop.style.bottom = innerHeight - rect.top + 6 + 'px'
        pop.style.maxHeight = Math.max(120, rect.top - 14) + 'px'
        const options = { signal: controller.signal, capture: true }
        const outside = e => { if (!pop.contains(e.target) && !anchor.contains(e.target)) closeAgentPicker() }
        document.addEventListener('pointerdown', outside, options)
        document.addEventListener('focusin', outside, options)
        window.addEventListener('resize', closeAgentPicker, options)
        window.addEventListener('keydown', e => {
            if (isImeComposing(e)) return
            const opts = [...list.querySelectorAll('button')]
            const index = opts.indexOf(e.target)
            const focusOption = (el) => {
                if (!el) return
                el.focus()
                el.scrollIntoView?.({ block: 'nearest' })
            }
            if (e.key === 'Escape') {
                if (menuOpen() || keysStarted()) return
                closeAgentPicker(true)
            }
            else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
                const next = e.key === 'ArrowDown' ? index + 1 : index < 0 ? opts.length - 1 : index - 1
                const target = opts[next]
                if (target) focusOption(target)
                else input.focus()
            } else if (e.key === 'Home' && e.target !== input && opts.length) {
                focusOption(opts[0])
            } else if (e.key === 'End' && e.target !== input && opts.length) {
                focusOption(opts[opts.length - 1])
            } else if (e.key === 'Enter' && e.target === input) {
                if (opts[0]) selectRow(rows[Number(opts[0].dataset.rowIdx)])
            } else if (e.key === 'Enter' && index >= 0) {
                selectRow(rows[Number(opts[index].dataset.rowIdx)])
            } else return
            e.preventDefault()
            e.stopPropagation()
        }, options)
        input.focus()
    }
}
