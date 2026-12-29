import { esc, tt } from './i18n.js'
import { menuOpen, overlayHost, rowMenus } from './ui.js'
import { icon } from './icons.js'
import { renderAvatarHtml } from './avatars.js'
import { matchingRows, pickerRows } from './shell_logic.js'
import { modelLabel } from './models.js'

let active = null // the open list: {slot, pop, controller, draw}
export function closeAgentPicker() {
    if (!active) return
    const { slot, pop, controller } = active
    active = null
    controller.abort()
    slot.firstElementChild?.setAttribute('aria-expanded', 'false')
    pop.remove()
}

function content(row, size) {
    const face = row.identity
        ? `<span class="us-ap-av">${renderAvatarHtml(row.identity, { size })}</span>`
        : `<span class="us-ap-badge" aria-hidden="true">${row.kind === 'all' ? icon('calendar') : tt('我', 'Me')}</span>`
    return face + `<span class="us-ap-meta"><span class="us-ap-name" title="${esc(row.label)}">${esc(row.label)}</span>`
        + (row.sub ? `<span class="us-ap-sub" title="${esc(row.sub)}">${esc(row.sub)}</span>` : '') + '</span>'
}
// What an element shows, changed in place: a button that is about to be pressed stays the same one.
function show(el, html) {
    if (el._shown === html) return
    el.innerHTML = el._shown = html
}
const keyOf = (row) => row.id ?? (row.kind === 'all' ? 'all' : '_owner')

function openList(slot, label) {
    const anchor = slot.firstElementChild, controller = new AbortController(), pop = document.createElement('div')
    pop.className = 'us-agent-menu'
    pop.role = 'dialog'
    pop.setAttribute('aria-label', label)
    const search = tt('搜索伙伴', 'Search agents')
    pop.innerHTML = `<div class="us-agent-search-wrap">${icon('search', 15)}<input type="search" class="us-agent-search" placeholder="${search}" aria-label="${search}"></div>
        <div class="us-agent-list" role="listbox" aria-label="${label}"></div>
        <div class="us-agent-foot"><button type="button" class="us-agent-create">${icon('plus', 14)}${tt('新建伙伴', 'New agent')}</button></div>`
    const list = pop.querySelector('.us-agent-list'), input = pop.querySelector('input'), order = []
    // Who is new while the list is open comes last: nothing moves away from under the pointer.
    const draw = () => {
        const { rows, current } = slot.picker
        for (const row of rows) if (!order.includes(keyOf(row))) order.push(keyOf(row))
        const matches = matchingRows([...rows].sort((a, b) => order.indexOf(keyOf(a)) - order.indexOf(keyOf(b))), input.value)
        const held = new Map([...list.querySelectorAll('button')].map((button) => [`${button.dataset.scope} ${button.dataset.pickId}`, button]))
        const buttons = matches.map((row) => {
            const button = held.get(`${row.kind} ${keyOf(row)}`) || document.createElement('button'), on = row === current
            Object.assign(button, { type: 'button', role: 'option', className: `us-agent-opt${on ? ' on' : ''}` })
            Object.assign(button.dataset, { pickId: keyOf(row), scope: row.kind })
            button.setAttribute('aria-selected', on)
            show(button, content(row, 24) + (on ? `<span class="us-agent-check">${icon('check', 14)}</span>` : ''))
            return button
        })
        if (!buttons.length) list.innerHTML = `<div role="status" class="us-agent-empty">${tt('没有找到', 'Nothing found')}</div>`
        else if (buttons.length !== list.children.length || buttons.some((button, at) => button !== list.children[at])) list.replaceChildren(...buttons)
    }
    active = { slot, pop, controller, draw }
    draw()
    input.oninput = draw
    list.onclick = (e) => {
        const button = e.target.closest('button'), { rows, current, onSelect } = slot.picker
        const row = button && rows.find((one) => one.kind === button.dataset.scope && keyOf(one) === button.dataset.pickId)
        if (!row) return
        closeAgentPicker()
        slot.firstElementChild.focus()
        if (row !== current) onSelect(row.kind === 'all' ? '' : row.kind === 'owner' ? null : row.id)
    }
    rowMenus(list, '.us-agent-opt[data-scope=partner]', (row) => slot.picker.itemsOf?.(row.dataset.pickId))
    pop.querySelector('.us-agent-create').onclick = () => { closeAgentPicker(); slot.picker.onCreate() }
    ;(overlayHost() || document.body).append(pop)
    anchor.setAttribute('aria-expanded', 'true')
    const rect = anchor.getBoundingClientRect()
    pop.style.width = Math.min(284, Math.max(248, rect.width + 12), innerWidth - 16) + 'px'
    pop.style.left = Math.max(8, Math.min(rect.left, innerWidth - pop.offsetWidth - 8)) + 'px'
    pop.style.bottom = innerHeight - rect.top + 6 + 'px'
    pop.style.maxHeight = Math.max(120, rect.top - 14) + 'px'
    const options = { signal: controller.signal, capture: true }
    const outside = (e) => { if (!pop.contains(e.target) && !anchor.contains(e.target) && !e.target.closest?.('.menu')) closeAgentPicker() }
    document.addEventListener('pointerdown', outside, options)
    document.addEventListener('focusin', outside, options)
    window.addEventListener('resize', closeAgentPicker, options)
    window.addEventListener('keydown', (e) => {
        if (e.isComposing || e.keyCode === 229 || menuOpen()) return // the menu of a row is over the list
        const buttons = [...list.querySelectorAll('button')], index = buttons.indexOf(e.target)
        if (e.key === 'Escape') { closeAgentPicker(); anchor.focus() }
        else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
            const next = e.key === 'ArrowDown' ? index + 1 : index < 0 ? buttons.length - 1 : index - 1
            ;(buttons[next] || input).focus()
        } else if (e.key === 'Enter' && e.target === input) buttons[0]?.click()
        else return
        e.preventDefault()
        e.stopPropagation()
    }, options)
    input.focus()
}

// The button names the one that is chosen, from all there are; a search only narrows the open list. Drawn again, both change where they are.
// `itemsOf(id)`: the menu of a partner.
export function mountPicker(slot, app, { calendar = false, selected = app.identity.id, onSelect, itemsOf = app.partnerItems } = {}) {
    const rows = pickerRows(app.identities, calendar, {
        all: tt('全部', 'All'), allSub: tt('所有伙伴', 'All agents'),
        me: tt('我', 'Me'), meSub: tt('我安排的日程', 'Scheduled by me'),
        doing: (one) => app.doingText(one),
        model: (one) => one.model_provider && modelLabel({ provider: one.model_provider, model: one.model, model_name: one.model_name }),
    })
    const current = rows.find((row) => (row.kind === 'all' ? selected === '' : row.kind === 'owner' ? selected === null : row.id === selected))
    if (!current) return
    slot.picker = { rows, current, onSelect, itemsOf, onCreate: () => app.newIdentity() }
    const label = calendar ? tt('选择日历', 'Select calendar') : tt('切换伙伴', 'Switch agent')
    let anchor = slot.firstElementChild
    if (!anchor) {
        slot.innerHTML = `<button class="us-agent-picker" type="button" aria-haspopup="dialog" aria-expanded="false" data-tip="${label}"></button>`
        anchor = slot.firstElementChild
        anchor.onclick = () => {
            const mine = active?.slot === slot
            closeAgentPicker()
            if (!mine) openList(slot, label)
        }
        rowMenus(slot, '.us-agent-picker', () => (slot.picker.current.id ? slot.picker.itemsOf?.(slot.picker.current.id) : null))
    }
    show(anchor, content(current, 28) + `<span class="us-ap-chev">${icon('up', 14)}</span>`)
    if (active?.slot === slot) active.draw()
}
