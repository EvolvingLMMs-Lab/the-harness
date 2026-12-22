import { tt } from './i18n.js'
import { menu, ic } from './ui.js'
import { icon } from './icons.js'
import { sashHtml } from './sash.js'
import { keysOf } from './keys.js'
import { mountPicker, closeAgentPicker } from './agent_picker.js'
import { mountTalk } from './talk.js'
import { mountMoments } from './moments.js'
import { mountModules } from './modules_workbench.js'
import { mountAppearance } from './partner_studio.js'
import { mountRail } from './rail.js'

export function mountUnifiedShell(app) {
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
    const tabs = [
        ['appearance', 'image', '形象装扮', 'Appearance'], ['tree', 'branch', '行为树', 'Behavior tree'],
        ['modules', 'plugins', '模块', 'Modules'], ['learned', 'archive', '记忆', 'Memory'],
        ['skills', 'bolt', '技能', 'Skills'], ['rules', 'shield', '规则', 'Rules'],
        ['mcp', 'server', '连接器', 'Connectors'], ['profile', 'sliders', '伙伴设置', 'Partner settings'],
    ]
    const toggle = ic('sidebar', tt('切换左栏', 'Toggle sidebar'), { act: 'side-toggle', keys: keysOf('sidebar') })
    customize.innerHTML = `<aside class="cust-nav-col"><div class="cust-nav-head">${toggle}
        <strong class="cust-nav-title">${tt('自定义', 'Customize')}</strong></div>
        <nav class="cust-nav-list">${tabs.map(([id, glyph, zh, en]) =>
            `<button class="cust-nav-btn" data-cust-tab="${id}">${icon(glyph)}${tt(zh, en)}</button>`).join('')}</nav>
        <div class="cust-agent-slot"></div></aside>${sashHtml('side')}
        <main class="us-stage-card cust-stage"><div class="cust-restore">${toggle}</div><div class="cust-content"></div></main>`
    const stage = customize.querySelector('.cust-stage')
    const tree = body.querySelector('.pg-custom')
    stage.append(tree)
    let tab = 'appearance', navigation = 0, switching = false
    root.dataset.unifiedPage = 'work'
    const current = () => root.dataset.unifiedPage
    function show(next, sub = tab) {
        closeAgentPicker()
        rail.close()
        root.dataset.unifiedPage = next
        for (const button of root.querySelectorAll('[data-rail-page]')) {
            const selected = button.dataset.railPage === next
            button.classList.toggle('active', selected)
            if (selected) button.setAttribute('aria-current', 'page')
            else button.removeAttribute('aria-current')
        }
        if (next === 'customize') {
            tab = sub
            stage.dataset.tab = tab
            for (const btn of customize.querySelectorAll('[data-cust-tab]')) {
                btn.classList.toggle('active', btn.dataset.custTab === tab)
            }
        }
        if (next === 'messages') talk.refresh()
        else talk.pause()
        if (next === 'moments') feed.refresh()
        else feed.pause()
    }
    function drawTab() {
        const panel = document.createElement('div')
        panel.className = 'cust-content'
        stage.querySelector('.cust-content').replaceWith(panel)
        if (tab === 'appearance') return mountAppearance(app, panel)
        if (tab === 'modules') return mountModules(app, panel)
    }
    function go(next) {
        navigation++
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
        if (['appearance', 'tree', 'modules'].includes(next)) app.openCustomizations(next)
        else if (['learned', 'profile'].includes(next)) app.openSettingsFor(next, app.identity.id)
        else app.openSettings(next)
    }
    app.refreshShell = sync
    app.shell = {
        show, go, drawTab, get tab() { return tab }, inbox: rail.inbox,
        syncApprovals() {
            rail.sync()
            if (current() === 'messages' && !document.hidden) talk.refresh()
        },
        poll() {
            if (document.hidden) return
            rail.poll()
            if (current() !== 'messages') talk.refresh()
            feed.refresh()
        },
        dispose() {
            feed.dispose()
            talk.pause()
            closeAgentPicker()
            rail.close()
        },
    }
    sync()
    rail.poll()
    show('work')
}
