import { tt, esc } from './i18n.js'
import { prefs } from './prefs.js'
import { keysOf, run } from './keys.js'
import { menu, rowMenus, said } from './ui.js'
import * as update from './update.js'
import { SHELL_PAGES } from './shell_logic.js'
import { label as inboxLabel, mountInbox } from './inbox.js'

const RAIL_ICONS = {
    messages: '<svg viewBox="0 0 24 24"><path d="M5 4.5h14a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H9.5L5.5 20.5v-3H5a2 2 0 0 1-2-2v-9a2 2 0 0 1 2-2z"/><line x1="7.5" y1="9.5" x2="16.5" y2="9.5"/><line x1="7.5" y1="13" x2="13" y2="13"/></svg>',
    work: '<svg viewBox="0 0 24 24"><path d="M3 7a2 2 0 0 1 2-2h4.2l2 2.2H19a2 2 0 0 1 2 2V18a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7z"/><line x1="3" y1="10.8" x2="21" y2="10.8"/></svg>',
    calendar: '<svg viewBox="0 0 24 24"><rect x="3.5" y="5" width="17" height="15.5" rx="2"/><line x1="8" y1="3" x2="8" y2="6.5"/><line x1="16" y1="3" x2="16" y2="6.5"/><line x1="3.5" y1="10" x2="20.5" y2="10"/><rect x="10.5" y="13.5" width="3" height="3" rx="0.6" fill="currentColor" stroke="none"/></svg>',
    customize: '<svg viewBox="0 0 24 24"><line x1="3.5" y1="8" x2="6.5" y2="8"/><line x1="11.5" y1="8" x2="20.5" y2="8"/><rect x="6.5" y="5.5" width="5" height="5" rx="1.4"/><line x1="3.5" y1="16" x2="12.5" y2="16"/><line x1="17.5" y1="16" x2="20.5" y2="16"/><rect x="12.5" y="13.5" width="5" height="5" rx="1.4"/></svg>',
    moments: '<svg viewBox="0 0 24 24"><rect x="4" y="3" width="16" height="18" rx="2"/><rect x="7" y="6" width="10" height="6.5" rx="1"/><line x1="7" y1="15.5" x2="16.5" y2="15.5"/><line x1="7" y1="18.3" x2="12.5" y2="18.3"/></svg>',
    inbox: '<svg viewBox="0 0 24 24"><path d="M5 5h14l2 8.5V18a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 18v-4.5L5 5z"/><path d="M3 13.5h5l1.6 2.6h4.8l1.6-2.6h5"/></svg>',
    more: '<svg viewBox="0 0 24 24"><line x1="4.5" y1="7" x2="19.5" y2="7"/><line x1="4.5" y1="12" x2="19.5" y2="12"/><line x1="4.5" y1="17" x2="19.5" y2="17"/></svg>',
}

export function mountRail(app, body, go, openWork) {
    const rail = document.createElement('nav')
    rail.className = 'pg-rail'
    rail.setAttribute('aria-label', tt('主页', 'Main navigation'))
    rail.innerHTML = `<button class="rail-me" aria-label="${tt('我', 'Me')}" aria-haspopup="menu">
        <span class="rail-me-av"></span><span class="rail-me-dot"></span></button>
        <div class="rail-nav">${SHELL_PAGES.map(({id, zh, en}) =>
            `<button class="rail-page-btn rail-btn" data-rail-page="${id}" data-tip="${tt(zh,en)}" data-keys="${keysOf('page-' + id)}">
            <span class="rail-ic">${RAIL_ICONS[id]}</span><span class="rail-label">${tt(zh, en)}</span></button>`).join('')}</div>
        <div class="rail-spacer"></div><div class="rail-foot">
        <button class="rail-btn rail-inbox" aria-label="${inboxLabel()}" data-tip="${inboxLabel()}" aria-haspopup="dialog" aria-expanded="false"><span class="rail-ic">${RAIL_ICONS.inbox}</span></button>
        <button class="rail-btn rail-more" aria-label="${tt('更多','More')}" data-tip="${tt('更多','More')}" aria-haspopup="menu"><span class="rail-ic">${RAIL_ICONS.more}</span></button></div>`
    body.prepend(rail)
    const find = s => rail.querySelector(s)
    for (const btn of rail.querySelectorAll('[data-rail-page]')) btn.onclick = () => go(btn.dataset.railPage)
    function badge(id, count) {
        const parent = find((id === 'more' || id === 'inbox' ? '.rail-' + id : '[data-rail-page="' + id + '"]') + ' .rail-ic')
        let mark = parent.querySelector('i')
        if (!count) return mark?.remove()
        if (!mark) { mark = document.createElement('i'); parent.append(mark) }
        const dot = id === 'moments' || id === 'more'
        mark.className = dot ? 'rail-dot' : 'rail-badge'
        mark.textContent = dot ? '' : count > 99 ? '99+' : count
    }
    const me = find('.rail-me')
    const states = [
        ['online', tt('在线', 'Online')], ['focus', tt('专注中', 'Focus')], ['away', tt('离开', 'Away')],
    ]
    function drawMe() {
        me.dataset.status = prefs.get('owner.status', 'online')
        find('.rail-me-av').textContent = [...app.ownerName()][0]
        me.dataset.tip = app.ownerName() + ' · ' + (states.find(s => s[0] === me.dataset.status) || states[0])[1]
    }
    drawMe()
    async function status(next) {
        const focus = next === 'focus'
        const wasOn = app.values.general?.notifications !== false
        if (focus && me.dataset.status !== 'focus') prefs.set('owner.restoreNotifications', wasOn)
        if ((focus && wasOn) || (!focus && me.dataset.status === 'focus' && !wasOn && prefs.get('owner.restoreNotifications'))) {
            const result = await app.saveSetting('general', 'notifications', !focus)
            if (!result.ok) return said(result)
        }
        prefs.set('owner.status', next)
        drawMe()
    }
    const mine = () => [
        { head: app.ownerName() },
        ...states.map(([id, label]) => ({ label, checked: me.dataset.status === id, run: () => status(id) })),
        '-',
        { label: tt('修改称呼', 'Change name'), icon: 'edit', key: 'f2', run: () => app.renameOwner() },
    ]
    me.onclick = () => menu(me, mine())
    rowMenus(rail, '.rail-me', mine)
    const more = find('.rail-more')
    more.onclick = () => {
        const dark = document.documentElement.dataset.theme === 'dark'
        const command = (icon, label, id) => ({ icon, label, keys: keysOf(id), run: () => run(id) })
        const items = () => [
            command('search', tt('全局搜索', 'Search'), 'palette'),
            command('sidebar', tt('左栏', 'Sidebar'), 'sidebar'),
            { icon: 'sliders', label: dark ? tt('浅色模式', 'Light mode') : tt('深色模式', 'Dark mode'),
                run: async () => { const r = await app.saveSetting('general', 'theme', dark ? 'light' : 'dark'); if (!r.ok) said(r) } },
            command('keyboard', tt('快捷键', 'Keyboard shortcuts'), 'shortcuts'),
            command('settings', tt('设置', 'Settings'), 'settings'),
            update.menuItem(app),
        ]
        const open = menu(more, items(), { side: 'top' })
        update.watch(() => { mark(); open?.updateItems(items()) })
    }

    const inbox = mountInbox(app, find('.rail-inbox'), {
        open: openWork,
        onCount(n) {
            badge('inbox', n)
            find('.rail-inbox').setAttribute('aria-label', n ? `${inboxLabel()} · ${n}` : inboxLabel())
        },
    })
    const mark = () => badge('more', update.isNews())
    return { sync() { mark(); inbox.sync() }, badge, inbox, drawMe }
}
