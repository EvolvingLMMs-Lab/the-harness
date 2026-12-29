import { esc, tt, word } from './i18n.js'
import { overlayHost } from './ui.js'
import { icon } from './icons.js'
import { renderAvatarHtml } from './avatars.js'
import { matchingRows, pickerRows } from './shell_logic.js'
import { modelLabel } from './models.js'

let active
export function closeAgentPicker() {
    if (!active) return
    active.controller.abort()
    active.anchor.setAttribute('aria-expanded', 'false')
    active.pop.remove()
    active = null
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
        subOf: i => [i.paused && word('life', 'paused'), i.model_provider && modelLabel({ provider: i.model_provider, model: i.model, model_name: i.model_name })].filter(Boolean).join(' · '),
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
        const search = tt('搜索伙伴', 'Search partners')
        pop.innerHTML = `<div class="us-agent-search-wrap">${icon('search', 15)}<input type="search" class="us-agent-search" placeholder="${search}…" aria-label="${search}"></div>
            <div class="us-agent-list" role="listbox" aria-label="${label}"></div>
            <div class="us-agent-foot"><button class="us-agent-create">${icon('plus', 14)}${tt('新建伙伴', 'New partner')}</button></div>`
        const list = pop.querySelector('.us-agent-list')
        const input = pop.querySelector('input')
        const draw = () => {
            const matches = matchingRows(rows, input.value)
            list.innerHTML = matches.map(r => `<button type="button" role="option" data-pick-id="${esc(r.id ?? (r.kind === 'all' ? 'all' : '_owner'))}" data-scope="${r.kind}" aria-selected="${r === current}" class="us-agent-opt${r === current ? ' on' : ''}">
                ${content(r, 24)}${r === current ? `<span class="us-agent-check">${icon('check', 14)}</span>` : ''}</button>`).join('')
                || `<div role="status" class="us-agent-empty">${tt('无匹配伙伴', 'No matching partners')}</div>`
            list.querySelectorAll('button').forEach((button, index) => {
                button.onclick = () => {
                    const row = matches[index]
                    closeAgentPicker()
                    anchor.focus()
                    if (row !== current) onSelect(row.kind === 'all' ? '' : row.kind === 'owner' ? null : row.id)
                }
            })
        }
        draw()
        input.oninput = draw
        pop.querySelector('.us-agent-create').onclick = () => { closeAgentPicker(); app.newIdentity() }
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
            if (e.isComposing || e.keyCode === 229) return
            const options = [...list.querySelectorAll('button')]
            const index = options.indexOf(e.target)
            if (e.key === 'Escape') { closeAgentPicker(); anchor.focus() }
            else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
                const next = e.key === 'ArrowDown' ? index + 1 : index < 0 ? options.length - 1 : index - 1
                ;(options[next] || input).focus()
            } else if (e.key === 'Enter' && e.target === input) options[0]?.click()
            else return
            e.preventDefault()
            e.stopPropagation()
        }, options)
        input.focus()
    }
}
