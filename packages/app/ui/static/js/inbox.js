// What waits for the person's consent, of every partner, in one place at the foot of the rail. A request is the card
// that its conversation shows (consent.js), with the same answers: decided at one place, it is over at the other.
import { esc, tt, word } from './i18n.js'
import { dialogOpen, empty, loading, menuOpen } from './ui.js'
import { renderAvatarHtml } from './avatars.js'
import { isWorkspace } from './workspaces.js'
import { TERMINAL } from './consent.js'
import * as consent from './consent.js'

export const label = () => tt('审批', 'Approvals')
// Where a request is shown among what was said: the window of its workspace, or else the main conversation.
export const chatOf = (one) => (isWorkspace(one.object) && one.object.startsWith(`${TERMINAL}/`) ? one.object : 'main')
const here = (identities) => identities.filter((one) => !one.moved)
export const total = (identities) => here(identities).reduce((sum, one) => sum + consent.count(one.id), 0)

// A partner's requests under its name. The way to their conversation is beside the name, or, when they are of several, beside the name of each.
function sectionHtml(one, cards) {
    const name = esc(one.name || one.id), chats = [...new Set(cards.map(({ request }) => chatOf(request)))]
    const way = (chat) => `<button type="button" class="b" data-open="${esc(one.id)}" data-chat="${esc(chat)}">${tt('查看对话', 'Open conversation')}</button>`
    const chatHead = (chat) => {
        const title = esc(chat === 'main' ? word('branch', 'main') : consent.objectText(one.id, chat))
        return `<div class="rail-req-head"><span title="${title}">${title}</span>${way(chat)}</div>`
    }
    return `<section aria-label="${name}"><div class="rail-req-head"><span class="us-ap-av">${renderAvatarHtml(one, { size: 24 })}</span><h6 title="${name}">${name}</h6>${chats.length === 1 ? way(chats[0]) : ''}</div>${
        chats.map((chat) => (chats.length === 1 ? '' : chatHead(chat)) + cards.filter(({ request }) => chatOf(request) === chat).map(({ html }) => html).join('')).join('')}</section>`
}
export function inboxHtml(identities) {
    return here(identities).map((one) => [one, consent.cards(one.id)]).filter(([, cards]) => cards.length).map(([one, cards]) => sectionHtml(one, cards)).join('')
        || (total(identities) ? loading() : empty(tt('空', 'Empty')))
}

export function mountInbox(app, trigger, { open: openChat, onCount }) {
    let panel = null, listener = null, shown = ''
    function close(refocus = false) {
        if (!panel) return
        listener.abort()
        panel.remove()
        panel = null
        trigger.setAttribute('aria-expanded', 'false')
        if (refocus) trigger.focus()
    }
    function draw() {
        const html = `<strong>${label()}</strong>${inboxHtml(app.identities)}`
        if (html === shown) return
        const focus = consent.keepFocus(panel), held = panel.contains(document.activeElement), top = panel.scrollTop
        shown = html
        panel.innerHTML = html
        panel.scrollTop = top
        focus()
        if (held && !panel.contains(document.activeElement)) panel.focus({ preventScroll: true }) // the card that had the keyboard is over
    }
    function sync() {
        onCount(total(app.identities))
        if (panel) draw()
    }
    function open() {
        panel = document.createElement('div')
        panel.className = 'rail-requests'
        panel.setAttribute('role', 'dialog')
        panel.setAttribute('aria-label', label())
        panel.tabIndex = -1
        shown = ''
        trigger.closest('.app-body').append(panel)
        trigger.setAttribute('aria-expanded', 'true')
        for (const one of here(app.identities)) if (consent.count(one.id)) consent.want(one.id)
        draw()
        panel.onclick = (e) => {
            const { open: id, chat } = e.target.closest('[data-open]')?.dataset || {}
            if (!id) return
            close()
            openChat(id, chat)
        }
        // On the panel and on no answer: Enter must not consent to what was not read yet.
        panel.focus()
        listener = new AbortController()
        const options = { capture: true, signal: listener.signal }
        const above = () => dialogOpen() || menuOpen()
        document.addEventListener('pointerdown', (e) => { if (!above() && !panel.contains(e.target) && !trigger.contains(e.target)) close() }, options)
        window.addEventListener('keydown', (e) => {
            if (e.key !== 'Escape' || e.isComposing || above()) return
            e.preventDefault()
            e.stopPropagation()
            close(true)
        }, options)
    }
    const toggle = () => (panel ? close(true) : open())
    trigger.onclick = toggle
    return { sync, close, toggle }
}
