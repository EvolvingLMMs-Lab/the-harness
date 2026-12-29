import { tt, sectionName, word } from './i18n.js'
import { ic, rowMenus, empty } from './ui.js'
import { get } from './api.js'
import { nowText } from './steps.js'
import { lifeState } from './chat-state.js'
import { icon } from './icons.js'
import { sashHtml } from './sash.js'
import { keysOf } from './keys.js'
import { mountPicker, closeAgentPicker } from './agent_picker.js'
import { mountTalk } from './talk.js'
import { mountMoments } from './moments.js'
import { mountModules } from './modules_workbench.js'
import { mountAppearance } from './partner_studio.js'
import { mountRail } from './rail.js'
import { mountMemory } from './agent_pages.js'
import { mountTree } from './tree_page.js'
import { CUSTOMIZE_TABS } from './shell_logic.js'
import { agent } from './api.js'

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
    const messages = page('messages'), customize = page('customize'), moments = page('moments'), alone = page('alone')
    const toggle = ic('sidebar', tt('切换左栏', 'Toggle sidebar'), { act: 'side-toggle', keys: keysOf('sidebar') })
    customize.innerHTML = `<aside class="cust-nav-col"><div class="cust-nav-head">${toggle}
        <strong class="cust-nav-title">${tt('自定义', 'Customize')}</strong></div>
        <nav class="cust-nav-list">${CUSTOMIZE_TABS.map(tab => !tab ? '<hr>' :
            `<button type="button" class="cust-nav-btn" data-cust-tab="${tab[0]}">${icon(tab[1])}<span>${tab[2] ? tt(tab[2], tab[3]) : sectionName(tab[0])}</span></button>`).join('')}</nav>
        <div class="cust-agent-slot"></div></aside>${sashHtml('side')}
        <main class="us-stage-card cust-stage"><div class="cust-restore">${toggle}</div><div class="cust-content"></div></main>`
    const stage = customize.querySelector('.cust-stage')
    let tab = 'appearance', opened = null, navigation = 0, switching = false
    root.dataset.unifiedPage = first
    const current = () => root.dataset.unifiedPage
    function show(next, sub = tab) {
        closeAgentPicker()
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
                const on = btn.dataset.custTab === tab
                btn.classList.toggle('active', on)
                if (on) btn.setAttribute('aria-current', 'page')
                else btn.removeAttribute('aria-current')
            }
        }
        if (!app.identity.id) return
        if (next === 'messages') talk.refresh({ chats:[], rooms:false })
        else talk.pause()
        if (next === 'moments') feed.refresh()
        else feed.leave()
    }
    // The pages of a partner that are drawn here; the others are settings pages (settings.js).
    const PAGES = { appearance: mountAppearance, modules: mountModules, tree: mountTree, memory: mountMemory }
    function drawTab({ view } = {}) {
        const panel = document.createElement('div')
        panel.className = 'cust-content'
        stage.querySelector('.cust-content').replaceWith(panel)
        // what is read of a partner waits until there is one
        opened = PAGES[tab] && (app.identity.id || !['tree', 'memory'].includes(tab)) ? PAGES[tab](app, panel, view) : null
        return opened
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
    // Without a partner each page is this one, which has what is lacking: a partner, and a model for it.
    async function drawAlone() {
        const status = await get('/api/app')
        alone.innerHTML = empty(tt('空', 'Empty'), '', `<div class="st-acts"><button type="button" class="btn" data-act="new-agent">${tt('新建伙伴', 'New partner')}</button>${
            status?.llm?.ready === false ? `<button type="button" class="btn quiet" data-act="new-model">${tt('选择模型', 'Choose a model')}</button>` : ''}</div>`)
    }
    function sync() {
        if (root.classList.contains('no-agent')) drawAlone()
        mountPicker(work, app, { onSelect: id => switchTo(id, 'work') })
        mountPicker(customize.querySelector('.cust-agent-slot'), app, { onSelect: id => switchTo(id, 'customize') })
        if (current() === 'customize' && !opened && ['tree', 'memory'].includes(tab)) drawTab()
    }
    // What every partner does now, for the picker. A change that comes while it is read is read after that.
    let reading = false, again = false
    async function readDoing() {
        again = true
        if (reading) return
        reading = true
        while (again) {
            again = false
            const got = await agent.doing()
            if (got) { app.doing = got.agents; sync() }
        }
        reading = false
    }
    const openWork = (id, chat = 'main') => switchTo(id, 'work', chat)
    // What can be done with a partner, wherever it is shown.
    const partner = {
        message: id => ({ label: tt('发消息', 'Message'), icon: 'chat', run: () => app.shell.openDirect(id) }),
        work: id => ({ label: tt('在工作区打开', 'Open in workspace'), icon: 'folder', run: () => openWork(id) }),
        profile: id => ({ label: tt('查看伙伴档案', 'View profile'), icon: 'user', run: () => app.openSettingsFor('profile', id) }),
    }
    app.partnerItems = id => [partner.message(id), partner.work(id), partner.profile(id), '-',
        { label: tt('重命名', 'Rename'), icon: 'edit', key: 'f2', run: () => app.renamePartner(id) }]
    app.doingText = ({ id, paused }) => {
        const now = app.doing?.[id]
        return now?.busy ? nowText(now.live) : now ? lifeState(now.state, now.problem) : paused ? word('life', 'paused') : ''
    }
    const rail = mountRail(app, body, go, openWork)
    const talk = mountTalk(app, messages, {
        onUnread: n => rail.badge('messages', n), openWork, partner,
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
    rowMenus(root.querySelector('.rail-nav'), '[data-rail-page="messages"]', () => [{ label: tt('全部标为已读', 'Mark all as read'), run: () => talk.markAllRead() }])
    customize.querySelector('.cust-nav-list').onclick = e => {
        const next = e.target.closest('button')?.dataset.custTab
        if (!next) return
        root.classList.remove('side-open')
        app.openCustomizations(next)
    }
    app.refreshShell = sync
    app.shell = {
        show, go, drawTab, stage, get tab() { return tab }, get page() { return current() }, refreshTab: () => opened?.refresh?.(), escape: () => !!opened?.escape?.(),
        openDirect: id => { app.openSocial('messages'); talk.openDirect(id) }, escapeMoments: () => feed.escape(),
        reveal: hit => { app.openSocial('messages'); return talk.reveal(hit) },
        find: talk.find, step: talk.step,
        ownerRenamed() { rail.drawMe(); talk.redraw(); feed.refresh() },
        openWork, screenshot: talk.screenshot, inbox: () => rail.inbox.toggle(),
        asks(id) { rail.inbox.sync(); talk.asks(id) },
        openEvent: async e => { await switchTo(e.identity, 'calendar'); return app.openCalendar({ event: e }) },
        // Two answers of the host's pulse. No `before`: the first one, or (`all`) the first after a gap.
        changed(now, before, all = false) {
            rail.sync()
            talk.outOfQuota(now.out_of_quota || [])
            const chats = before ? Object.keys(now.chats).filter(id => now.chats[id] !== before.chats[id]) : []
            const rooms = !!before && now.commons !== before.commons
            if (!before || JSON.stringify(now.doing) !== JSON.stringify(before.doing) || chats.some(id => now.doing?.[id]?.[1])) readDoing()
            if (chats.includes(app.identity.id) && current() === 'customize' && ['tree', 'memory'].includes(tab)) opened?.refresh()
            if (all) talk.refresh()
            else if (!before || chats.length || rooms) talk.refresh({ chats, rooms })
            if (!before || now.moments !== before.moments || now.life[0] !== before.life[0]) feed.refresh()
        },
        dispose() {
            rail.inbox.close()
            feed.dispose()
            talk.pause()
            closeAgentPicker()
        },
    }
    sync()
    show(first)
}
