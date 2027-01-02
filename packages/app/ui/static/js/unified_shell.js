import { tt, language, sectionName } from './i18n.js'
import { menu, ic, toast } from './ui.js'
import { icon } from './icons.js'
import { sashHtml } from './sash.js'
import { drop, keysOf } from './keys.js'
import { prefs } from './prefs.js'
import { capture, connect, resolveCaptureTarget } from './capture.js'
import * as composer from './composer.js'
import { mountPicker, closeAgentPicker } from './agent_picker.js'
import { mountTalk } from './talk.js'
import { mountMoments } from './moments.js'
import { mountModules } from './modules_workbench.js'
import { mountAppearance } from './partner_studio.js'
import { mountRail } from './rail.js'
import { catalogPageTitle } from './settings_logic.js'
import { CUSTOMIZE_TABS } from './shell_logic.js'

export function mountUnifiedShell(app, first = 'messages') {
    app.shell?.dispose()
    const root = document.querySelector('.app')
    const body = root.querySelector('.app-body')
    const page = name => {
        const node = document.createElement('section')
        node.className = 'us-page'
        node.dataset.page = name
        body.insertBefore(node, body.querySelector('.pg-settings'))
        return node
    }
    const work = document.createElement('div')
    work.className = 'ws-agent-slot'
    body.querySelector('.pg-side').append(work)
    const messages = page('messages'), customize = page('customize'), moments = page('moments')
    const toggle = ic('sidebar', tt('切换左栏', 'Toggle sidebar'), { act: 'side-toggle', keys: keysOf('sidebar') })
    customize.innerHTML = `<aside class="cust-nav-col"><div class="cust-nav-head">${toggle}
        <strong class="cust-nav-title">${tt('自定义', 'Customize')}</strong></div>
        <nav class="cust-nav-list">${CUSTOMIZE_TABS.map(tab => !tab ? '<hr>' :
            `<button type="button" class="cust-nav-btn" data-cust-tab="${tab[0]}">${icon(tab[1])}<span>${tab[2] ? tt(tab[2], tab[3]) : (catalogPageTitle(tab[0], language()) || sectionName(tab[0]))}</span></button>`).join('')}</nav>
        <div class="cust-agent-slot"></div></aside>${sashHtml('side')}
        <main class="us-stage-card cust-stage"><div class="cust-restore">${toggle}</div><div class="cust-content"></div></main>`
    const stage = customize.querySelector('.cust-stage')
    const tree = body.querySelector('.pg-custom')
    stage.append(tree)
    let tab = 'appearance', navigation = 0, switching = false, activeTabHandle = null, mountedKey = null, mountedPanel = null
    root.dataset.unifiedPage = first
    const current = () => root.dataset.unifiedPage
    function disposeActiveTab() {
        activeTabHandle?.dispose?.()
        activeTabHandle = null
        mountedKey = null
        mountedPanel = null
    }
    function syncRailActive(page = current()) {
        for (const button of root.querySelectorAll('[data-rail-page]')) {
            const selected = button.dataset.railPage === page
            button.classList.toggle('active', selected)
            if (selected) button.setAttribute('aria-current', 'page')
            else button.removeAttribute('aria-current')
        }
    }
    const railObserver = typeof MutationObserver === 'function'
        ? new MutationObserver(() => syncRailActive(current()))
        : null
    railObserver?.observe?.(root, { attributes: true, attributeFilter: ['data-unified-page'] })

    function show(next, sub = tab) {
        closeAgentPicker()
        rail.close()
        root.dataset.unifiedPage = next
        syncRailActive(next)
        if (next === 'customize') {
            if (sub !== 'appearance' && sub !== 'modules' && activeTabHandle) {
                disposeActiveTab()
            }
            tab = sub
            stage.dataset.tab = tab
            for (const btn of customize.querySelectorAll('[data-cust-tab]')) {
                const on = btn.dataset.custTab === tab
                btn.classList.toggle('active', on)
                if (on) btn.setAttribute('aria-current', 'page')
                else btn.removeAttribute('aria-current')
            }
        }
        if (next === 'messages') talk.refresh({ chats:[], rooms:false })
        else talk.pause()
        if (next === 'moments') feed.refresh()
        else feed.pause()
    }
    function drawTab({ force = false } = {}) {
        const nextKey = tab === 'modules'
            ? 'global:modules'
            : tab === 'appearance'
                ? `${app.identity?.id || ''}:appearance`
                : null
        const existingPanel = stage.querySelector('.cust-content')
        if (!force && nextKey && mountedKey === nextKey && existingPanel && existingPanel === mountedPanel && existingPanel.isConnected !== false) {
            return activeTabHandle
        }
        disposeActiveTab()
        const panel = document.createElement('div')
        panel.className = 'cust-content'
        if (existingPanel) existingPanel.replaceWith(panel)
        else stage.append(panel)
        if (tab === 'appearance') {
            activeTabHandle = mountAppearance(app, panel) || null
            mountedKey = nextKey
            mountedPanel = panel
        } else if (tab === 'modules') {
            activeTabHandle = mountModules(app, panel) || null
            mountedKey = nextKey
            mountedPanel = panel
        }
        return activeTabHandle
    }
    function go(next) {
        navigation++
        if ((next === 'work' || next === 'customize') && !app.identity?.id) {
            app.newIdentity?.()
            return
        }
        if (next === 'messages' && next === current() && !app.section) return talk.nextUnread()
        if (next === 'work') return app.openChat(app.chat || 'main')
        if (next === 'calendar') return app.openCalendar()
        if (next === 'customize') return app.openCustomizations(tab)
        if (next === 'moments' || next === 'messages') app.openSocial(next)
    }
    async function switchTo(id, dest = current(), chat) {
        if (switching) return
        const ticket = ++navigation
        switching = true
        try {
            if (app.identity.id !== id) await app.switchIdentity(id, {
                destination: () => navigation === ticket ? dest : current(),
            })
            if (app.identity.id !== id || !root.isConnected || navigation !== ticket) return
            if (chat) return app.openChat(chat)
        } finally { switching = false }
    }
    function sync() {
        if (mountedKey && mountedKey !== 'global:modules' && !mountedKey.startsWith(`${app.identity?.id || ''}:`)) {
            disposeActiveTab()
        }
        mountPicker(work, app, { onSelect: id => switchTo(id, 'work') })
        mountPicker(customize.querySelector('.cust-agent-slot'), app, { onSelect: id => switchTo(id, 'customize') })
    }
    const openWork = (id, chat = 'main') => switchTo(id, 'work', chat)
    const rail = mountRail(app, body, go, openWork)
    const talk = mountTalk(app, messages, {
        onUnread: n => rail.badge('messages', n), openWork, openProfile: id => app.openSettingsFor('profile', id),
    })
    const feed = mountMoments(app, moments, {
        onUnread: n => rail.badge('moments', n),
        openDirect(id, reference) {
            app.openSocial('messages')
            talk.openDirect(id, reference)
        },
    })
    messages.addEventListener('click', event => {
        if (event.target.closest('.tk-thread')) root.classList.remove('side-open')
    })
    const msg = root.querySelector('[data-rail-page="messages"]')
    msg.oncontextmenu = e => {
        e.preventDefault()
        menu(msg, [{ label: tt('全部标为已读', 'Mark all as read'), run: () => talk.markAllRead() }])
    }
    customize.querySelector('.cust-nav-list').onclick = e => {
        const next = e.target.closest('button')?.dataset.custTab
        if (!next) return
        root.classList.remove('side-open')
        app.openCustomizations(next)
    }
    const CAPTURE_HIDE_MAIN_KEY = 'capture.hideMain'
    let shortcutRefusedNotified = false
    function screenshot() {
        const target = resolveCaptureTarget({
            page: current(),
            focused: typeof document.hasFocus === 'function' ? document.hasFocus() : true,
            hidden: !!document.hidden,
            hasTalkThread: Boolean(talk.hasThread?.()),
            canWorkAttach: composer.canAttach(app),
        })
        const insert = target === 'talk'
            ? (file => talk.attachScreenshot(file))
            : target === 'work'
                ? (file => composer.attachFiles(app, [file]))
                : undefined
        return capture({ insert, hideMain: Boolean(prefs.get(CAPTURE_HIDE_MAIN_KEY, false)) })
    }
    function captureMenu(anchor, point = null) {
        const hideMain = Boolean(prefs.get(CAPTURE_HIDE_MAIN_KEY, false))
        menu(anchor, [
            {
                label: tt('截图', 'Screenshot'),
                icon: 'cut',
                keys: keysOf('capture'),
                run: () => screenshot(),
            },
            '-',
            {
                label: tt('截图时隐藏主窗口', 'Hide main window when capturing'),
                checked: hideMain,
                run: () => {
                    prefs.set(CAPTURE_HIDE_MAIN_KEY, !hideMain)
                },
            },
        ], { point, side: 'top', label: tt('截图选项', 'Screenshot options') })
    }
    connect(screenshot, () => {
        drop('capture')
        talk.setCaptureShortcutAvailable?.(false)
        composer.setCaptureShortcutAvailable?.(false)
        if (!shortcutRefusedNotified) {
            shortcutRefusedNotified = true
            toast(tt('全局截图快捷键已被占用，仍可点击工具栏截图按钮', 'Global screenshot shortcut is in use; use the toolbar button instead'))
        }
    })
    app.refreshShell = sync
    app.shell = {
        show, go, drawTab, stage, get tab() { return tab }, get page() { return current() }, inbox: rail.inbox,
        syncApprovals: rail.sync,
        onEvent(evt) {
            rail.onEvent?.(evt)
            activeTabHandle?.onEvent?.(evt)
            talk.onEvent?.(evt)
            feed.onEvent?.(evt)
        },
        refreshMe: rail.refreshMe,
        syncModelState: talk.syncModelState,
        openDirect: id => { app.openSocial('messages'); talk.openDirect(id) },
        openMomentAuthor: id => { app.openSocial('moments'); feed.openAuthor(id) },
        reveal: hit => { app.openSocial('messages'); return talk.reveal(hit) },
        stepThread: talk.stepThread,
        findInMessages: talk.openFind,
        escapeMessages: talk.escape,
        escapeMoments: feed.escape,
        closeFloat: () => Boolean(closeAgentPicker(true) || rail.close(true)),
        openWork, screenshot, captureMenu,
        openEvent: async e => { await switchTo(e.identity, 'calendar'); return app.openCalendar({ event: e }) },
        // Two answers of the host's pulse. No `before`: the first one, or (`all`) the first after a gap.
        changed(now, before, all = false) {
            rail.take(now.approvals)
            talk.syncRuntime?.({
                asleep: now.asleep || [],
                approvals: now.approvals || {},
                busy: now.busy || {},
                paused: now.paused || [],
            })
            if (!talk.syncRuntime) talk.asleep(now.asleep || [])
            const chats = before ? Object.keys(now.chats).filter(id => now.chats[id] !== before.chats[id]) : []
            const rooms = !!before && now.commons !== before.commons
            if (all) talk.refresh()
            else if (!before || chats.length || rooms) talk.refresh({ chats, rooms })
            if (!before || now.moments !== before.moments || now.life[0] !== before.life[0]) feed.refresh()
        },
        dispose() {
            railObserver?.disconnect?.()
            disposeActiveTab()
            feed.dispose()
            talk.pause()
            closeAgentPicker()
            rail.dispose()
        },
    }
    sync()
    show(first)
}
