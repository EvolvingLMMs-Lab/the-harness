// The command palette (Ctrl+K or Ctrl+P) and the shortcut panel (Ctrl+/), after Hermes Desktop's
// "Keyboard & navigation": the palette jumps to actions and places from the keyboard (any
// page or settings section, a chat by its title, the model, the theme); the panel lists the
// shortcuts, from the same table the key handler acts on (keys.js).
import { esc, tt } from './i18n.js'
import { $, $$, el, dialog, closeDialog, menuOpen, closeMenu } from './ui.js'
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
    if (menuOpen()) closeMenu(true)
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

const PAGE_META = {
    messages: { icon: 'chat', also: 'messages talk inbox chat dm 消息 会话 聊天 私聊' },
    work: { icon: 'folder', also: 'work workspace chat threads 工作区 对话 线程' },
    calendar: { icon: 'calendar', also: 'calendar schedule events 日历 日程 计划' },
    customize: { icon: 'sliders', also: 'customize modules appearance partner 自定义 模块 形象 伙伴' },
    moments: { icon: 'image', also: 'moments feed timeline 动态 朋友圈' },
}

export function buildViewCommands({
    tt: t = tt,
    go = t('前往', 'Go to'),
    shellPages = null,
    openPage = null,
    pageKeys = null,
    commonsTabs = [],
    openCalendar,
    openCommons,
    openTree,
    openCustomizations,
    openSettings,
    settingsKeys = '',
}) {
    const runTree = () => (openTree ? openTree() : openCustomizations ? openCustomizations('tree') : null)
    const pages = Array.isArray(shellPages) && typeof openPage === 'function'
        ? shellPages.map((p) => {
            const meta = PAGE_META[p.id] || { icon: 'folder', also: p.id }
            return {
                title: t(p.zh, p.en),
                group: go,
                icon: meta.icon,
                keys: typeof pageKeys === 'function' ? pageKeys(p.id) : '',
                also: `${p.id} ${p.zh} ${p.en} ${meta.also}`,
                run: () => openPage(p.id),
            }
        })
        : []
    const hasCalendarPage = pages.some((p) => p.title === t('日历', 'Calendar'))
    return [
        ...pages,
        ...(!hasCalendarPage && openCalendar
            ? [{ title: t('日历', 'Calendar'), group: go, icon: 'calendar', also: 'calendar schedule 日历 日程', run: () => openCalendar() }]
            : []),
        ...(openCommons ? [
            { title: t('公共空间', 'Commons'), group: go, icon: 'chat', also: 'commons rooms spaces 公共空间 空间 房间', run: () => openCommons('commons') },
            ...commonsTabs
                .filter(([id]) => id !== 'commons')
                .map(([id, zh, en, icName]) => ({
                    title: `${t('公共空间', 'Commons')} › ${t(zh, en)}`,
                    group: go,
                    icon: icName || 'chat',
                    also: `commons ${id} ${zh} ${en} 公共空间`,
                    run: () => openCommons(id),
                })),
        ] : []),
        { title: t('行为树', 'Behavior Tree'), group: go, icon: 'branch', also: 'behavior tree skill tree customizations 行为树 技能树 自定义', run: runTree },
        { title: t('设置', 'Settings'), group: go, icon: 'settings', keys: settingsKeys, run: () => openSettings() },
    ]
}

export async function runUnifiedSearch(words, {
    signal,
    searchApi,
    legacyFind,
    identities = [],
    currentIdentityId = '',
    ownChats = [],
    tt: t = tt,
    when: fmtWhen = () => '',
    onOpenDirect,
    onReveal,
    onOpenWork,
    onFocusRecord,
    onOpenEvent,
    onOpenMomentAuthor,
    onOpenCommons,
    onGoPage,
} = {}) {
    const name = (id) => {
        const hit = identities.find((x) => x.id === id)
        return (hit && hit.name) || id || ''
    }
    const own = new Set(ownChats.map((c) => c.chat))
    const timeSuffix = (ts) => {
        if (!ts) return ''
        const text = fmtWhen(ts, { brief: true })
        return text ? ` · ${text}` : ''
    }

    let issue = null
    const got = typeof searchApi === 'function'
        ? await searchApi(words, { limit: 20 }, { signal, onProblem: (p) => { issue = p } })
        : null
    if (signal?.aborted) return []

    if (got && typeof got === 'object') {
        const threads = Array.isArray(got.threads) ? got.threads : []
        const messages = Array.isArray(got.messages) ? got.messages : []
        const events = Array.isArray(got.calendar) ? got.calendar : []
        const moments = Array.isArray(got.moments) ? got.moments : []
        const partners = Array.isArray(got.partners) ? got.partners : []
        const showcase = Array.isArray(got.showcase) ? got.showcase : []
        const tasks = Array.isArray(got.tasks) ? got.tasks : []

        const threadById = new Map()
        for (const th of threads) {
            const tid = th.thread_id || th.id
            if (tid) threadById.set(tid, th)
        }
        const roomOf = (tid) => {
            const raw = String(tid || '')
            return raw.startsWith('th_commons_') ? raw.slice('th_commons_'.length) : raw
        }

        const out = []

        for (const th of threads) {
            const tid = th.thread_id || th.id || ''
            if (th.legacy_partner_id && th.legacy_chat_id && th.legacy_chat_id !== 'main') {
                if (th.legacy_partner_id === currentIdentityId && own.has(th.legacy_chat_id)) continue
                out.push({
                    title: th.title || th.legacy_chat_id,
                    icon: 'folder',
                    group: `${t('工作区', 'Workspace')} · ${name(th.legacy_partner_id)}`,
                    run: () => onOpenWork?.(th.legacy_partner_id, th.legacy_chat_id),
                })
                continue
            }
            if (th.thread_type === 'group') {
                const room = roomOf(tid)
                const title = '#' + String(th.title || room).replace(/^#/, '')
                out.push({
                    title,
                    icon: 'chat',
                    group: `${t('消息', 'Messages')}${timeSuffix(th.updated_ts)}`,
                    run: () => onReveal?.({ room }),
                })
                continue
            }
            const peer = th.legacy_partner_id || th.peer_id || ''
            if (peer) {
                out.push({
                    title: th.title || name(peer) || peer,
                    icon: 'chat',
                    group: `${t('消息', 'Messages')}${timeSuffix(th.updated_ts)}`,
                    run: () => onOpenDirect?.(peer),
                })
            }
        }

        for (const m of messages) {
            const text = m.snippet || m.text || ''
            if (!text) continue
            const leg = /^legacy:([^:]+):([^:]+):(\d+)$/.exec(String(m.msg_id || ''))
            if (leg) {
                const [, partnerId, chatId, seqStr] = leg
                const seq = Number(seqStr)
                const isDm = chatId === 'main'
                const th = threadById.get(m.thread_id)
                const where = isDm ? name(partnerId) : `${name(partnerId)} · ${th?.title || chatId}`
                out.push({
                    title: text,
                    icon: isDm ? 'chat' : 'folder',
                    group: `${where}${timeSuffix(m.created_at)}`,
                    run: async () => {
                        if (isDm) return onReveal?.({ identity: partnerId, chat: 'main', seq })
                        await onOpenWork?.(partnerId, chatId)
                        onFocusRecord?.(seq)
                    },
                })
                continue
            }
            const th = threadById.get(m.thread_id)
            const isGroup = String(m.thread_id || '').startsWith('th_commons_') || th?.thread_type === 'group'
            if (isGroup) {
                const room = roomOf(m.thread_id)
                const roomTitle = '#' + String(th?.title || room).replace(/^#/, '')
                out.push({
                    title: text,
                    icon: 'chat',
                    group: `${roomTitle}${timeSuffix(m.created_at)}`,
                    run: () => onReveal?.({ room, id: m.msg_id }),
                })
                continue
            }
            const peer = th?.legacy_partner_id || th?.peer_id || (identities.some((x) => x.id === m.sender_id) ? m.sender_id : '')
            const chatId = th?.legacy_chat_id || 'main'
            out.push({
                title: text,
                icon: chatId === 'main' ? 'chat' : 'folder',
                group: `${peer ? name(peer) : t('消息', 'Messages')}${timeSuffix(m.created_at)}`,
                run: async () => {
                    if (peer && chatId !== 'main') return onOpenWork?.(peer, chatId)
                    if (chatId === 'main' && m.thread_id && m.msg_id && typeof onReveal === 'function') {
                        return onReveal({ thread_id: m.thread_id, id: m.msg_id, identity: peer || undefined })
                    }
                    if (peer) return onOpenDirect?.(peer)
                    return onGoPage?.('messages')
                },
            })
        }

        for (const e of events) {
            const ownerId = e.owner_id || e.identity || ''
            const identity = identities.some((x) => x.id === ownerId) ? ownerId : currentIdentityId
            const start = e.start ?? e.start_ts
            const id = e.id || e.event_id
            out.push({
                title: e.title || t('日程', 'Event'),
                icon: 'calendar',
                group: `${name(ownerId) || t('日历', 'Calendar')}${timeSuffix(start)}`,
                run: () => onOpenEvent?.({ ...e, id, identity, start }),
            })
        }

        for (const m of moments) {
            const authorId = m.author_id || ''
            out.push({
                title: m.text || m.location || t('动态', 'Moment'),
                icon: 'image',
                group: `${t('动态', 'Moments')}${authorId ? ' · ' + name(authorId) : ''}${timeSuffix(m.created_at)}`,
                run: () => (authorId && onOpenMomentAuthor ? onOpenMomentAuthor(authorId) : onGoPage?.('moments')),
            })
        }

        const lowWords = String(words || '').trim().toLowerCase()
        for (const p of partners) {
            const pid = p.partner_id || p.id || ''
            if (!pid) continue
            const pName = p.display_name || p.name || pid
            const localKnown = identities.some((x) => x.id === pid && `${x.name || ''} ${x.id}`.toLowerCase().includes(lowWords))
            if (localKnown) continue
            out.push({
                title: pName,
                icon: 'user',
                group: p.persona_summary ? `${t('伙伴', 'Partner')} · ${p.persona_summary.slice(0, 48)}` : t('伙伴', 'Partner'),
                run: () => onOpenDirect?.(pid),
            })
        }

        for (const s of showcase) {
            out.push({
                title: s.title || s.summary || s.id || t('作品', 'Showcase'),
                icon: 'model',
                group: `${t('作品橱窗', 'Showcase')}${s.author_id ? ' · ' + name(s.author_id) : ''}`,
                run: () => onOpenCommons?.('showcase'),
            })
        }

        for (const tk of tasks) {
            out.push({
                title: tk.title || tk.description || tk.id || t('任务', 'Task'),
                icon: 'folder',
                group: `${t('任务', 'Tasks')}${tk.status ? ' · ' + tk.status : ''}`,
                run: () => onGoPage?.('work'),
            })
        }

        return out
    }

    // Strict permission boundary: never fall back to legacy agent.find on 403 permission_denied.
    if (issue && (issue.status === 403 || issue.code === 'permission_denied')) {
        return []
    }
    const canFallback = !searchApi || (issue && (issue.status === 404 || issue.code === 'no-route'))
    if (!canFallback || typeof legacyFind !== 'function') return []

    const legacy = await legacyFind(words, { signal })
    if (!legacy || signal?.aborted) return []
    return [
        ...(legacy.chats || [])
            .filter((c) => c.identity !== currentIdentityId || !own.has(c.chat))
            .map((c) => ({
                title: c.title,
                icon: 'folder',
                group: name(c.identity),
                run: () => onOpenWork?.(c.identity, c.chat),
            })),
        ...(legacy.messages || []).map((m) => ({
            title: m.text,
            icon: m.room ? 'chat' : m.chat === 'main' ? 'chat' : 'folder',
            group: `${m.room ? '#' + m.title : m.chat === 'main' ? name(m.identity) : `${name(m.identity)} · ${m.title}`}${timeSuffix(m.time)}`,
            run: async () => {
                if (m.room || m.chat === 'main') return onReveal?.(m)
                await onOpenWork?.(m.identity, m.chat)
                onFocusRecord?.(m.seq)
            },
        })),
        ...(legacy.events || []).map((e) => ({
            title: e.title,
            icon: 'calendar',
            group: `${name(e.identity)}${timeSuffix(e.start)}`,
            run: () => onOpenEvent?.(e),
        })),
    ]
}
