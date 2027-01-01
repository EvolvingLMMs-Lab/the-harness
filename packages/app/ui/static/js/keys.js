// The keyboard. One table holds every shortcut of the app: the key handler acts on it and the
// shortcut panel (Ctrl+/) prints it, so the panel cannot list a key that does nothing. The
// keys and what they do follow Hermes Desktop's "Keyboard & navigation" and "Windows, tabs &
// panes": Ctrl+K or Ctrl+P the command palette, Ctrl+/ the shortcuts, Ctrl+, Settings, Ctrl+N
// a new chat, Ctrl+B the left sidebar, Ctrl+J the right one, Ctrl+F find in the chat,
// Ctrl+Shift+F search the chats; Cmd on macOS. The calendar's keys are those of "Use keyboard
// shortcuts in Google Calendar" (single letters, while the calendar is in view).
//
// `where` says who acts on the key: 'app' entries are dispatched here to the function bound
// to their id (bind()); the others belong to the part of the page named, which handles them
// while it has the keyboard and is listed here so that the panel is complete.
import { tt } from './i18n.js'

export const mac = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent || '')

import { SHELL_PAGES } from './shell_logic.js'

export const SHORTCUTS = [
    ...SHELL_PAGES.map(p => ({ ...p, id: 'page-' + p.id, where: 'app', group: 'general' })),
    { id: 'palette', keys: ['mod+k', 'mod+p'], where: 'app', group: 'general', zh: '搜索与命令', en: 'Search and commands' },
    { id: 'shortcuts', keys: ['mod+/'], where: 'app', group: 'general', zh: '快捷键', en: 'Keyboard shortcuts' },
    { id: 'settings', keys: ['mod+,'], where: 'app', group: 'general', zh: '设置', en: 'Settings' },
    { id: 'new-chat', keys: ['mod+n'], where: 'app', group: 'general', zh: '新对话', en: 'New chat' },
    { id: 'sidebar', keys: ['mod+b'], where: 'app', group: 'general', zh: '收起或展开左栏', en: 'Hide or show the sidebar' },
    { id: 'tools', keys: ['mod+j', 'mod+alt+o'], where: 'app', group: 'general', zh: '打开或收起概览面板', en: 'Toggle Overview panel' },
    { id: 'terminal', keys: ['mod+`'], where: 'app', group: 'chat', zh: '打开或收起底部终端', en: 'Toggle bottom terminal' },
    { id: 'nav-back', keys: ['alt+left'], where: 'app', group: 'general', zh: '返回上一个对话', en: 'Previous conversation' },
    { id: 'nav-forward', keys: ['alt+right'], where: 'app', group: 'general', zh: '前进到下一个对话', en: 'Next conversation' },
    { id: 'search-chats', keys: ['mod+shift+f'], where: 'app', group: 'general', zh: '搜索对话', en: 'Search chats' },
    { id: 'inbox', keys: ['mod+shift+i'], where: 'app', group: 'general', zh: '收件箱（优先事项）', en: 'Inbox (Priority)' },
    { id: 'capture', keys: [mac ? 'ctrl+mod+a' : 'alt+a'], where: 'app', group: 'general', zh: '截图', en: 'Screenshot' },
    { id: 'escape', keys: ['escape'], where: 'app', group: 'general', zh: '关闭弹窗或取消；无弹窗时停止生成', en: 'Close or cancel; stop generation if idle' },
    { id: 'send', keys: ['enter'], where: 'composer', group: 'chat', zh: '发送（运行中时加入队列）', en: 'Send (queues while busy)' },
    { id: 'newline', keys: ['shift+enter'], where: 'composer', group: 'chat', zh: '换行', en: 'New line' },
    { id: 'history', keys: ['up', 'down'], where: 'composer', group: 'chat', zh: '空输入框时浏览历史发送记录', en: 'Recall sent messages when input is empty' },
    { id: 'find', keys: ['mod+f'], where: 'app', group: 'chat', zh: '在当前对话中查找', en: 'Find in conversation' },
    { id: 'talk-prev', keys: ['mod+up'], where: 'app', group: 'chat', zh: '消息页：上一条会话', en: 'Messages: previous thread' },
    { id: 'talk-next', keys: ['mod+down'], where: 'app', group: 'chat', zh: '消息页：下一条会话', en: 'Messages: next thread' },
    { id: 'find-next', keys: ['enter', 'shift+enter'], where: 'find', group: 'chat', zh: '查找时：下一个、上一个', en: 'While finding: next, previous match' },
    { id: 'approve', keys: ['1', '2', '3'], where: 'approval', group: 'chat', zh: '审批卡片：选择对应选项', en: 'Approval card: select option' },
    { id: 'chat-menu', keys: ['shift+f10'], where: 'list', group: 'list', zh: '对话菜单：置顶、重命名、归档、删除', en: 'Conversation menu: pin, rename, archive, delete' },
    { id: 'chat-rename', keys: ['f2'], where: 'list', group: 'list', zh: '重命名选中对话', en: 'Rename conversation' },
    { id: 'chat-delete', keys: ['delete'], where: 'list', group: 'list', zh: '删除选中的对话（先确认）', en: 'Delete the chat (asks first)' },
    { id: 'cal-day', keys: ['d', '1'], where: 'calendar', group: 'calendar', zh: '日视图', en: 'Day view' },
    { id: 'cal-week', keys: ['w', '2'], where: 'calendar', group: 'calendar', zh: '周视图', en: 'Week view' },
    { id: 'cal-month', keys: ['m', '3'], where: 'calendar', group: 'calendar', zh: '月视图', en: 'Month view' },
    { id: 'cal-year', keys: ['y'], where: 'calendar', group: 'calendar', zh: '年视图', en: 'Year view' },
    { id: 'cal-schedule', keys: ['a'], where: 'calendar', group: 'calendar', zh: '日程视图', en: 'Schedule view' },
    { id: 'cal-today', keys: ['t'], where: 'calendar', group: 'calendar', zh: '回到今天', en: 'Go to today' },
    { id: 'cal-next', keys: ['j', 'n'], where: 'calendar', group: 'calendar', zh: '下一段（下一天、周、月、年）', en: 'Next period (day, week, month, year)' },
    { id: 'cal-previous', keys: ['k', 'p'], where: 'calendar', group: 'calendar', zh: '上一段', en: 'Previous period' },
    { id: 'cal-go', keys: ['g'], where: 'calendar', group: 'calendar', zh: '跳转到日期', en: 'Go to date' },
    { id: 'cal-create', keys: ['c'], where: 'calendar', group: 'calendar', zh: '新建日程', en: 'Create event' },
    { id: 'cal-open', keys: ['enter'], where: 'calendar', group: 'calendar', zh: '查看选中日程详情', en: 'Open selected event' },
    { id: 'cal-edit', keys: ['e'], where: 'calendar', group: 'calendar', zh: '编辑选中日程', en: 'Edit selected event' },
    { id: 'cal-delete', keys: ['delete', 'backspace'], where: 'calendar', group: 'calendar', zh: '删除选中日程（可撤销）', en: 'Delete selected event (undoable)' },
    { id: 'cal-undo', keys: ['z'], where: 'calendar', group: 'calendar', zh: '撤销上一步操作', en: 'Undo last change' },
    { id: 'cal-search', keys: ['/'], where: 'calendar', group: 'calendar', zh: '搜索日历', en: 'Search the calendar' },
    { id: 'cal-refresh', keys: ['r'], where: 'calendar', group: 'calendar', zh: '刷新', en: 'Refresh' },
]
export const GROUPS = [['general', '全局', 'Everywhere'], ['chat', '对话', 'Chat'], ['list', '对话列表', 'Chat list'], ['calendar', '日历', 'Calendar']]

const NAMES = { enter: ['Enter', '↩'], escape: ['Esc', 'Esc'], up: ['↑', '↑'], down: ['↓', '↓'], left: ['←', '←'], right: ['→', '→'], delete: ['Delete', '⌦'], backspace: ['Backspace', '⌫'], '`': ['`', '`'] }

// "mod+shift+f" as people read it: Ctrl+Shift+F, or ⇧⌘F on macOS.
export function label(combo) {
    const parts = combo.split('+')
    const key = parts.pop()
    const name = NAMES[key] ? NAMES[key][mac ? 1 : 0] : key.length === 1 ? key.toUpperCase() : key.toUpperCase()
    if (mac) return (parts.includes('ctrl') ? '⌃' : '') + (parts.includes('shift') ? '⇧' : '') + (parts.includes('alt') ? '⌥' : '') + (parts.includes('mod') ? '⌘' : '') + name
    return [...parts.map((p) => ({ mod: 'Ctrl', shift: 'Shift', alt: 'Alt' })[p]), name].join('+')
}
// The first key of a shortcut, for tooltips and the palette: keysOf('sidebar') → "Ctrl+B".
export function keysOf(id) {
    const s = SHORTCUTS.find((x) => x.id === id)
    return s?.keys.length ? label(s.keys[0]) : ''
}
// A shortcut another program has: it does nothing here, so nothing names it.
export function drop(id) { SHORTCUTS.find((x) => x.id === id).keys = [] }
export const nameOf = (s) => tt(s.zh, s.en)

const bound = new Map()
export function bind(id, run) { bound.set(id, run) }
export function run(id) { const f = bound.get(id); return f ? f() : undefined }
export function boundIds() { return new Set(bound.keys()) }

// What Esc does, asked in order: the first part that had something to close or cancel
// answers true and the rest are not asked (a dialog before the settings before the turn).
const escapes = []
let started = false
export const isStarted = () => started
export function onEscape(order, close) {
    const entry = [order, close]
    escapes.push(entry)
    escapes.sort((a, b) => a[0] - b[0])
    return () => {
        const idx = escapes.indexOf(entry)
        if (idx >= 0) escapes.splice(idx, 1)
    }
}
export function triggerEscape(event = { preventDefault() {} }) {
    for (const [, close] of escapes) {
        if (close(event)) {
            event?.preventDefault?.()
            return true
        }
    }
    return false
}

// The key of an event as the table writes it. Shift is part of it only for letters and named
// keys: "/" and "," are typed with Shift on some keyboards.
export function combo(e) {
    const raw = e.key || ''
    const key = { ArrowUp: 'up', ArrowDown: 'down', ArrowLeft: 'left', ArrowRight: 'right', Escape: 'escape', Enter: 'enter', Delete: 'delete' }[raw] || raw.toLowerCase()
    const mod = mac ? e.metaKey : e.ctrlKey
    const named = key.length > 1 || /[a-z0-9]/.test(key)
    return [mac && e.ctrlKey ? 'ctrl' : '', mod ? 'mod' : '', e.altKey ? 'alt' : '', e.shiftKey && named ? 'shift' : '', key].filter(Boolean).join('+')
}

// The shortcut of one part of the page that a key event means, if any: that part acts on it
// (the calendar does, for where: 'calendar').
export const meant = (e, where) => SHORTCUTS.find((s) => s.where === where && s.keys.includes(combo(e))) || null

const SCOPE_SELECTORS = [
    '.pg-layer.open .logs',
    '.pg-layer.open .logtail',
    '.md pre code',
    '.fv-body',
    '.art-view',
    '.pg-diff',
    '.cm-file-view',
    '.cm-sc-detail-body',
    '.tk-feed',
    '.mom-canvas',
    '.cm-feed',
    '.pg-feed',
]

function isVisibleScope(node) {
    if (!node || node.hidden) return false
    if (typeof node.closest === 'function' && node.closest('[hidden]')) return false
    if (typeof window !== 'undefined' && typeof window.getComputedStyle === 'function') {
        let cur = node
        while (cur && cur.nodeType === 1) {
            const st = window.getComputedStyle(cur)
            if (st && (st.display === 'none' || st.visibility === 'hidden')) return false
            cur = cur.parentElement
        }
    }
    if (typeof node.getClientRects === 'function' && node.getClientRects().length === 0) return false
    if (node.clientHeight !== undefined && node.clientHeight <= 0) return false
    return true
}

export function findSelectableScope(hintNode = null) {
    const start = hintNode && hintNode.nodeType === 3 ? hintNode.parentElement : hintNode
    if (start && typeof start.closest === 'function') {
        for (const sel of SCOPE_SELECTORS) {
            const hit = start.closest(sel)
            if (hit && isVisibleScope(hit)) return hit
        }
    }
    if (typeof document === 'undefined' || typeof document.querySelector !== 'function') return null
    for (const sel of ['.pg-layer.open .logs', '.pg-layer.open .logtail', '.tk-feed', '.mom-canvas', '.cm-feed', '.pg-feed']) {
        const hit = document.querySelector(sel)
        if (hit && isVisibleScope(hit)) return hit
    }
    return null
}

export function selectContents(node) {
    if (!node || typeof document === 'undefined' || typeof window === 'undefined' || typeof window.getSelection !== 'function') return false
    const range = document.createRange()
    range.selectNodeContents(node)
    const sel = window.getSelection()
    if (!sel) return false
    sel.removeAllRanges()
    sel.addRange(range)
    return true
}

function isNativeEditableOrTerm(el) {
    if (!el) return false
    const tag = String(el.tagName || '').toUpperCase()
    if (tag === 'INPUT' || tag === 'TEXTAREA' || el.isContentEditable) return true
    return !!(typeof el.closest === 'function' && el.closest('.xterm'))
}

let lastPointerTarget = null

export function start({ blocked }) {
    started = true
    document.addEventListener('pointerdown', (e) => { lastPointerTarget = e.target }, true)
    document.addEventListener('keydown', (e) => {
        if (e.isComposing || e.keyCode === 229) return // an input method is composing: the key is its own
        const pressed = combo(e)
        if (pressed === 'escape') {
            triggerEscape(e)
            return
        }
        if (pressed === 'mod+a') {
            if (isNativeEditableOrTerm(e.target) || isNativeEditableOrTerm(document.activeElement)) return
            const sel = typeof window !== 'undefined' && typeof window.getSelection === 'function' ? window.getSelection() : null
            const hint = (sel && sel.rangeCount && !sel.isCollapsed ? sel.anchorNode : null) || (document.activeElement && document.activeElement !== document.body ? document.activeElement : lastPointerTarget)
            const scope = findSelectableScope(hint)
            e.preventDefault()
            if (scope) selectContents(scope)
            return
        }
        const found = SHORTCUTS.find((s) => s.where === 'app' && s.keys.includes(pressed))
        if (!found || !bound.has(found.id)) return
        if (blocked(found.id)) {
            e.preventDefault() // also keeps the browser's own Ctrl+F, Ctrl+P and Ctrl+J away
            return
        }
        const result = bound.get(found.id)(e)
        if (result !== false) e.preventDefault()
    })
}
