// The command palette (Ctrl+K or Ctrl+P) and the shortcut panel (Ctrl+/), after Hermes Desktop's
// "Keyboard & navigation": the palette jumps to actions and places from the keyboard (any
// page or settings section, a chat by its title, the model, the theme); the panel lists the
// shortcuts, from the same table the key handler acts on (keys.js).
import { esc, tt } from './i18n.js'
import { $, $$, el, dialog, closeDialog } from './ui.js'
import { icon } from './icons.js'
import { SHORTCUTS, GROUPS, label, nameOf, mac } from './keys.js'

// Rows drawn at once; typing narrows a longer list.
const ROWS = 60

const FIND_MS = 160
let found = [], asking = null, wait = null
let box = null, all = [], shown = [], at = 0, returnTo = null

export const paletteOpen = () => !!box
export function closePalette() {
    if (!box) return false
    box.remove(); box = null
    asking?.abort(); clearTimeout(wait)
    if (returnTo && document.contains(returnTo)) returnTo.focus()
    returnTo = null
    return true
}

// How well a command answers what was typed: every word must be in its title or group; a
// title that starts with the text comes first, then a title that contains it.
function rank(command, words, whole) {
    const title = command.title.toLowerCase(), hay = `${title} ${(command.group || '').toLowerCase()} ${(command.also || '').toLowerCase()}`
    if (!words.every((w) => hay.includes(w))) return -1
    return title.startsWith(whole) ? 0 : title.includes(whole) ? 1 : 2
}

function draw() {
    const input = box.querySelector('input'), list = box.querySelector('.pal-list')
    const whole = input.value.trim().toLowerCase(), words = whole.split(/\s+/).filter(Boolean)
    shown = all.map((c, i) => [rank(c, words, whole), i, c]).filter((r) => r[0] >= 0).sort((a, b) => a[0] - b[0] || a[1] - b[1]).slice(0, ROWS).map((r) => r[2]).concat(whole ? found : [])
    at = Math.min(at, Math.max(0, shown.length - 1))
    list.innerHTML = shown.length ? shown.map((c, i) => `<div class="po${i === at ? ' on' : ''}" role="option" id="pal-${i}" aria-selected="${i === at}" data-i="${i}">`
        + `<span class="pi">${c.icon ? icon(c.icon, 14) : ''}</span><span class="pt">${esc(c.title)}</span>${c.group ? `<span class="pg">${esc(c.group)}</span>` : ''}${c.keys ? `<kbd>${esc(c.keys)}</kbd>` : ''}</div>`).join('')
        : `<div class="pal-none">${esc(tt('空', 'Empty'))}</div>`
    input.setAttribute('aria-activedescendant', shown.length ? `pal-${at}` : '')
    const on = list.querySelector('.po.on')
    if (on) on.scrollIntoView({ block: 'nearest' })
}

function choose(i) {
    const command = shown[i]
    if (!command) return
    closePalette()
    command.run()
}

// commands: [{title, group, keys, icon, also, run}], in the order to show them with nothing typed.
// `find(words, signal)`: more of the same rows, from the host, for what is typed.
export function openPalette(commands, { find = null } = {}) {
    if (box) { closePalette(); return }
    found = []
    returnTo = document.activeElement
    all = commands; at = 0
    const name = tt('搜索与命令', 'Search and commands')
    box = el('div', 'pal-layer', `<div class="pal" role="dialog" aria-modal="true" aria-label="${esc(name)}">`
        + `<div class="pal-in">${icon('search')}<input type="text" role="combobox" aria-expanded="true" aria-controls="pal-list" aria-autocomplete="list" autocomplete="off" spellcheck="false" placeholder="${esc(tt('搜索会话、消息、日程、命令', 'Search chats, messages, events, commands'))}"></div>`
        + `<div class="pal-list" id="pal-list" role="listbox" aria-label="${esc(name)}"></div>`
        + `<div class="pal-foot"><kbd>↑</kbd><kbd>↓</kbd> ${esc(tt('移动', 'move'))} · <kbd>${label('enter')}</kbd> ${esc(tt('执行', 'run'))} · <kbd>Esc</kbd> ${esc(tt('关闭', 'close'))}</div></div>`)
    ;($('.app-body') || $('.app') || document.body).append(box)
    const input = box.querySelector('input')
    input.addEventListener('input', () => {
        at = 0
        found = []
        draw()
        asking?.abort()
        clearTimeout(wait)
        const words = input.value.trim()
        if (!find || !words) return
        const mine = asking = new AbortController()
        wait = setTimeout(async () => {
            const rows = await find(words, mine.signal)
            if (asking !== mine || mine.signal.aborted || !box) return
            found = rows || []
            draw()
        }, FIND_MS)
    })
    box.addEventListener('keydown', (e) => {
        if (e.isComposing || e.keyCode === 229) return
        if (e.key === 'ArrowDown') { e.preventDefault(); at = shown.length ? (at + 1) % shown.length : 0; draw() }
        else if (e.key === 'ArrowUp') { e.preventDefault(); at = shown.length ? (at - 1 + shown.length) % shown.length : 0; draw() }
        else if (e.key === 'Home' && e.ctrlKey) { e.preventDefault(); at = 0; draw() }
        else if (e.key === 'End' && e.ctrlKey) { e.preventDefault(); at = Math.max(0, shown.length - 1); draw() }
        else if (e.key === 'Enter') { e.preventDefault(); choose(at) }
        else if (e.key === 'Tab') e.preventDefault() // the keyboard stays in the palette
    })
    box.addEventListener('mousedown', (e) => { if (e.target === box) closePalette() })
    box.querySelector('.pal-list').addEventListener('mousemove', (e) => {
        const row = e.target.closest('.po')
        if (row && +row.dataset.i !== at) { at = +row.dataset.i; $$('.po', box).forEach((r, i) => { r.classList.toggle('on', i === at); r.setAttribute('aria-selected', i === at) }) }
    })
    box.querySelector('.pal-list').addEventListener('click', (e) => { const row = e.target.closest('.po'); if (row) choose(+row.dataset.i) })
    draw()
    input.focus()
}

export function openShortcuts() {
    const keys = (s) => s.keys.map((k) => `<kbd>${esc(label(k))}</kbd>`).join(' ')
    const rows = (q) => GROUPS.map(([id, zh, en]) => {
        const found = SHORTCUTS.filter((s) => s.group === id && s.keys.length && [nameOf(s), ...s.keys.map(label)].join(' ').toLowerCase().includes(q))
        return found.length ? `<div class="kg">${esc(tt(zh, en))}</div><div class="keys">`
            + found.map((s) => `<div class="kr"><span>${esc(nameOf(s))}</span><span class="kk">${keys(s)}</span></div>`).join('') + '</div>' : ''
    }).join('') || `<div class="pal-none">${esc(tt('无匹配快捷键', 'No matching shortcuts'))}</div>`
    const close = tt('关闭', 'Close'), find = tt('搜索快捷键', 'Search shortcuts')
    const d = dialog(`<header class="dlg-head"><h5>${esc(tt('快捷键', 'Keyboard shortcuts'))}</h5>`
        + `<input type="search" class="field" placeholder="${esc(find)}" aria-label="${esc(find)}">`
        + `<button type="button" class="pg-ic" data-dismiss aria-label="${esc(close)}">${icon('close')}</button></header><div class="keys-body">${rows('')}</div>`)
    d.classList.add('wide', 'has-head')
    d.querySelector('input').oninput = (e) => { d.querySelector('.keys-body').innerHTML = rows(e.target.value.trim().toLowerCase()) }
    d.querySelector('[data-dismiss]').onclick = closeDialog
}

export function buildViewCommands({
    tt: t = tt,
    go = t('前往', 'Go to'),
    commonsTabs = [],
    openCalendar,
    openCommons,
    openCustomizations,
    openSettings,
    settingsKeys = '',
}) {
    return [
        { title: t('日历', 'Calendar'), group: go, icon: 'calendar', also: 'calendar schedule 日历 日程', run: () => openCalendar() },
        { title: t('公共空间', 'Commons'), group: go, icon: 'chat', also: 'commons groups spaces 公共空间 空间 群聊', run: () => openCommons('commons') },
        ...commonsTabs
            .filter(([id]) => id !== 'commons')
            .map(([id, zh, en, icName]) => ({
                title: `${t('公共空间', 'Commons')} › ${t(zh, en)}`,
                group: go,
                icon: icName || 'chat',
                also: `commons ${id} ${zh} ${en} 公共空间`,
                run: () => openCommons(id),
            })),
        { title: t('行为树', 'Behavior tree'), group: go, icon: 'branch', also: 'behavior tree customize 行为树 自定义', run: () => openCustomizations('tree') },
        { title: t('黑板', 'Blackboard'), group: go, icon: 'branch', also: 'blackboard 黑板', run: () => openCustomizations('tree', { view: 'blackboard' }) },
        { title: t('记忆', 'Memory'), group: go, icon: 'archive', also: 'memory records 记忆', run: () => openCustomizations('memory') },
        { title: t('设置', 'Settings'), group: go, icon: 'settings', keys: settingsKeys, run: () => openSettings() },
    ]
}
