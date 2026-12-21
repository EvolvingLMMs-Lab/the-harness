// Ghost Bot v2 Unified Desktop Shell:
// 60px Minimal Geometric Rail + 5 Pure Peer Pages (Messages, Workspace, Calendar, Customize, Moments)
// built 100% natively on top of The Harness desktop app APIs, native CSS tokens, and shared SSOT widgets.
import { agent, get, post, sessionKey } from './api.js'
import { esc, tt, when, language, setLanguage } from './i18n.js'
import { $, toast, said, dialog, closeDialog, menu, overlayHost, confirm, copy } from './ui.js'
import { prefs } from './prefs.js'
import * as sash from './sash.js'
import * as settings from './settings.js'
import * as calendar from './calendar.js'
import * as customizations from './customizations.js'
import { openBotWizard } from './bot_wizard.js'
import {
    renderAvatarHtml,
    renderOwnerAvatarHtml,
    renderAvatarPickerHtml,
    wireAvatarPicker,
    preloadAvatarRuntime,
} from './avatars.js'
import { renderAgentPickerHtml, openAgentPickerPopover, closeAgentPicker } from './agent_picker.js'
import {
    SHELL_PAGES,
    QUICK_REACTIONS,
    MAX_UNREAD_MOMENT_AUTHORS,
    sortAndFilterThreads,
    lastMessagePreview,
    computeUnreadMessagesCount,
    getUnreadMomentAuthors,
    filterMomentsByAuthor,
    pageByShortcutKey,
} from './shell_logic.js'

const RAIL_ICONS = {
    messages: '<svg viewBox="0 0 24 24"><path d="M5 4.5h14a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H9.5L5.5 20.5v-3H5a2 2 0 0 1-2-2v-9a2 2 0 0 1 2-2z"/><line x1="7.5" y1="9.5" x2="16.5" y2="9.5"/><line x1="7.5" y1="13" x2="13" y2="13"/></svg>',
    work: '<svg viewBox="0 0 24 24"><path d="M3 7a2 2 0 0 1 2-2h4.2l2 2.2H19a2 2 0 0 1 2 2V18a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7z"/><line x1="3" y1="10.8" x2="21" y2="10.8"/></svg>',
    calendar: '<svg viewBox="0 0 24 24"><rect x="3.5" y="5" width="17" height="15.5" rx="2"/><line x1="8" y1="3" x2="8" y2="6.5"/><line x1="16" y1="3" x2="16" y2="6.5"/><line x1="3.5" y1="10" x2="20.5" y2="10"/><rect x="10.5" y="13.5" width="3" height="3" rx="0.6" fill="currentColor" stroke="none"/></svg>',
    customize: '<svg viewBox="0 0 24 24"><line x1="3.5" y1="8" x2="6.5" y2="8"/><line x1="11.5" y1="8" x2="20.5" y2="8"/><rect x="6.5" y="5.5" width="5" height="5" rx="1.4"/><line x1="3.5" y1="16" x2="12.5" y2="16"/><line x1="17.5" y1="16" x2="20.5" y2="16"/><rect x="12.5" y="13.5" width="5" height="5" rx="1.4"/></svg>',
    moments: '<svg viewBox="0 0 24 24"><rect x="4" y="3" width="16" height="18" rx="2"/><rect x="7" y="6" width="10" height="6.5" rx="1"/><line x1="7" y1="15.5" x2="16.5" y2="15.5"/><line x1="7" y1="18.3" x2="12.5" y2="18.3"/></svg>',
    inbox: '<svg viewBox="0 0 24 24"><path d="M4.5 5h15l1.5 8v5a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-5L4.5 5z"/><path d="M3 13h5l1.5 2.5h5L16 13h5"/></svg>',
    more: '<svg viewBox="0 0 24 24"><line x1="4.5" y1="7" x2="19.5" y2="7"/><line x1="4.5" y1="12" x2="19.5" y2="12"/><line x1="4.5" y1="17" x2="19.5" y2="17"/></svg>',
    search: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>',
    plus: '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>',
    dots: '<svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor"><circle cx="5" cy="12" r="1.7"/><circle cx="12" cy="12" r="1.7"/><circle cx="19" cy="12" r="1.7"/></svg>',
    sidebar: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><rect x="3" y="4" width="18" height="16" rx="2"/><line x1="9" y1="4" x2="9" y2="20"/></svg>',
    bellOff: '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M13.73 21a2 2 0 0 1-3.46 0"/><path d="M18.63 13A17.89 17.89 0 0 1 18 8"/><path d="M6.26 6.26A5.86 5.86 0 0 0 6 8c0 7-3 9-3 9h14"/><line x1="1" y1="1" x2="23" y2="23"/></svg>',
    close: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>',
    arrowLeft: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><line x1="19" y1="12" x2="5" y2="12"/><polyline points="12 19 5 12 12 5"/></svg>',
    image: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="18" height="18" rx="3"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="M21 15l-5-5L5 21"/></svg>',
    heart: '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78z"/></svg>',
    comment: '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z"/></svg>',
    pin: '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="12" y1="17" x2="12" y2="22"/><path d="M5 17h14v-1.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V6h1a2 2 0 0 0 0-4H8a2 2 0 0 0 0 4h1v4.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24Z"/></svg>',
    reply: '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="9 17 4 12 9 7"/><path d="M20 18v-2a4 4 0 0 0-4-4H4"/></svg>',
    copy: '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>',
    trash: '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/><path d="M10 11v6M14 11v6"/></svg>',
    send: '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="22" y1="2" x2="11" y2="13"/><polygon points="22 2 15 22 11 13 2 9 22 2"/></svg>',
}

let boundApp = null
let mounted = false
let pollTimer = null
let activePop = null

const st = {
    page: prefs.get('shell.page', 'messages'), // 'messages' | 'work' | 'calendar' | 'customize' | 'moments'
    // Messages state
    activeThreadId: prefs.get('shell.msgThread', ''),
    msgQuery: '',
    msgDetailOpen: false,
    msgSearchOpen: false,
    msgHistoryQuery: '',
    dmMeta: {}, // { [identId]: { preview, updated_ts, unread, busy, records, live } }
    commonsRooms: [], // from /api/agent/commons
    commonsMessages: {}, // { [roomSlug]: Array<msg> }
    threadPrefs: prefs.get('shell.threadPrefs', {}), // { [threadId]: { pinned?: bool, muted?: bool } }
    drafts: {}, // { [threadId]: string }
    replyTo: {}, // { [threadId]: { id, sender, text } }
    localReactions: {}, // { [msgKey]: { [emoji]: count } }
    sendingMsg: false,
    // Moments state
    momentsPosts: [],
    momentsWatermarks: {},
    momAuthorFilter: null,
    momComposeOpen: false,
    momComposeText: '',
    momComposeLoc: '',
    momComposeImgDataUrl: '',
    momCommentPostId: null,
    momCommentReplyTo: '',
    momCommentDraft: '',
    // Calendar picker mirror
    calSource: null,
}

function saveThreadPref(threadId, patch) {
    st.threadPrefs = { ...st.threadPrefs, [threadId]: { ...(st.threadPrefs[threadId] || {}), ...patch } }
    prefs.set('shell.threadPrefs', st.threadPrefs)
}

function closeFloatingPop() {
    if (!activePop) return
    const { el, off } = activePop
    activePop = null
    if (off) off()
    if (el && el.isConnected) el.remove()
    document.querySelectorAll('.pg-rail [aria-expanded="true"]').forEach((b) => b.setAttribute('aria-expanded', 'false'))
}

function openRailPopover(el, anchor) {
    closeFloatingPop()
    closeAgentPicker()
    const host = overlayHost() || document.body
    host.append(el)
    if (anchor) {
        anchor.setAttribute('aria-expanded', 'true')
        const r = anchor.getBoundingClientRect()
        const w = el.offsetWidth || 280
        const h = el.offsetHeight || 260
        const left = Math.min(window.innerWidth - w - 10, r.right + 8)
        let top = r.top
        if (top + h > window.innerHeight - 10) top = Math.max(10, window.innerHeight - h - 10)
        el.style.left = `${Math.round(left)}px`
        el.style.top = `${Math.round(top)}px`
    }
    const onDown = (ev) => {
        if (!el.contains(ev.target) && (!anchor || !anchor.contains(ev.target))) closeFloatingPop()
    }
    const onKey = (ev) => {
        if (ev.key === 'Escape') { ev.stopPropagation(); closeFloatingPop() }
    }
    setTimeout(() => {
        document.addEventListener('pointerdown', onDown, true)
        document.addEventListener('keydown', onKey, true)
    }, 0)
    activePop = {
        el,
        off: () => {
            document.removeEventListener('pointerdown', onDown, true)
            document.removeEventListener('keydown', onKey, true)
        },
    }
}

function activeIdentities(app = boundApp) {
    return ((app && app.identities) || []).filter((i) => i && !i.moved)
}

function findIdentity(id, app = boundApp) {
    return ((app && app.identities) || []).find((i) => i.id === id) || null
}

function ownerProfile(app = boundApp) {
    return (app && app.ownerProfile) || { id: '_owner', owner_name: tt('主人', 'Owner'), owner_bio: '', avatar_preset: 'shell-owner', has_avatar: false }
}

function momentMediaUrl(filename) {
    if (!filename) return ''
    const q = new URLSearchParams({ media: filename })
    const tok = sessionKey()
    if (tok) q.set('token', tok)
    return `/api/agent/moments?${q.toString()}`
}

function fmtShortTime(ts) {
    if (!ts) return ''
    const d = new Date(Number(ts) * 1000)
    if (Number.isNaN(d.getTime())) return ''
    const now = new Date()
    const hh = String(d.getHours()).padStart(2, '0')
    const mm = String(d.getMinutes()).padStart(2, '0')
    if (d.toDateString() === now.toDateString()) return `${hh}:${mm}`
    return `${d.getMonth() + 1}/${d.getDate()}`
}

function fmtMsgClock(ts) {
    if (!ts) return ''
    const d = new Date(Number(ts) * 1000)
    if (Number.isNaN(d.getTime())) return ''
    return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

// ── Build Unified Threads (Real Agent DMs + Real Commons Group Rooms) ──
function buildThreads() {
    const out = []
    const agents = activeIdentities()
    for (const ident of agents) {
        const tid = `dm:${ident.id}`
        const pref = st.threadPrefs[tid] || {}
        const meta = st.dmMeta[ident.id] || {}
        out.push({
            id: tid,
            kind: 'dm',
            identityId: ident.id,
            identity: ident,
            title: ident.name || ident.id,
            subtitle: ident.id !== (ident.name || ident.id) ? ident.id : '',
            preview: meta.preview || '',
            updated_ts: meta.updated_ts || 0,
            unread: Number(meta.unread || 0),
            busy: Boolean(meta.busy),
            pinned: Boolean(pref.pinned),
            muted: Boolean(pref.muted),
        })
    }
    for (const room of (st.commonsRooms || [])) {
        const slug = String(room.slug || room.id || '').trim()
        if (!slug) continue
        const tid = `room:${slug}`
        const pref = st.threadPrefs[tid] || {}
        const msgs = st.commonsMessages[slug] || []
        const last = msgs[msgs.length - 1]
        const lastSender = last ? String(last.name || last.sender_name || last.sender || last.sender_id || '').trim() : ''
        const lastBody = last ? String(last.text || '').replace(/\s+/g, ' ').trim() : ''
        const preview = last
            ? (lastSender ? `${lastSender}: ${lastBody}` : lastBody)
            : String((room.last_message && room.last_message.text) || room.last_preview || room.last_text || '')
        out.push({
            id: tid,
            kind: 'group',
            roomSlug: slug,
            title: `#${room.title || slug}`,
            subtitle: tt(`${room.message_count || msgs.length || 0} 条消息`, `${room.message_count || msgs.length || 0} messages`),
            preview,
            updated_ts: Number((last && last.time) || room.updated_at || room.last_at || 0),
            unread: Number(room.unread || 0),
            pinned: Boolean(pref.pinned),
            muted: Boolean(pref.muted),
        })
    }
    return out
}

function ensureActiveThread(threads) {
    if (!threads.length) { st.activeThreadId = ''; return null }
    const hit = threads.find((t) => t.id === st.activeThreadId)
    if (hit) return hit
    st.activeThreadId = threads[0].id
    prefs.set('shell.msgThread', st.activeThreadId)
    return threads[0]
}

// ── Owner Profile Modal (Avatar Studio + Nickname + Bio) ──
export function openOwnerProfileModal(app = boundApp) {
    closeFloatingPop()
    closeAgentPicker()
    const prof = ownerProfile(app)
    const state = {
        avatarPreset: prof.avatar_preset || 'bean-owner',
        avatarDataUrl: '',
        existingHasAvatar: Boolean(prof.has_avatar),
        clearCustomAvatar: false,
        existingIdentity: {
            id: '_owner',
            avatar_preset: prof.avatar_preset || 'bean-owner',
            has_avatar: Boolean(prof.has_avatar),
            avatar_mtime: prof.avatar_mtime || 0,
        },
    }
    const d = dialog(`<h5>${esc(tt('我的资料', 'Owner profile'))}</h5>`
        + `<div class="own-modal">`
        + renderAvatarPickerHtml({ preset: state.avatarPreset, existingIdentity: state.existingIdentity })
        + `<label class="own-field"><span>${esc(tt('称呼 / 昵称', 'Display name'))}</span><input type="text" class="field" data-own-name value="${esc(prof.owner_name || tt('主人', 'Owner'))}" maxlength="80"></label>`
        + `<label class="own-field"><span>${esc(tt('状态 / 简介', 'Status / Bio'))}</span><input type="text" class="field" data-own-bio value="${esc(prof.owner_bio || '')}" maxlength="160" placeholder="${esc(tt('一句话介绍自己或当前状态', 'Short status or bio'))}"></label>`
        + `</div>`
        + `<div class="row"><span class="res" data-own-res></span>`
        + `<button type="button" class="btn quiet" data-dismiss>${esc(tt('取消', 'Cancel'))}</button>`
        + `<button type="button" class="btn" data-own-save>${esc(tt('保存', 'Save'))}</button></div>`)

    const resEl = d.querySelector('[data-own-res]')
    wireAvatarPicker(d, state, {
        onChange: (_st, err) => {
            if (err && resEl) resEl.textContent = err.message || String(err)
        },
    })
    const saveBtn = d.querySelector('[data-own-save]')
    saveBtn.onclick = async () => {
        const nameVal = (d.querySelector('[data-own-name]').value || '').trim() || tt('主人', 'Owner')
        const bioVal = (d.querySelector('[data-own-bio]').value || '').trim()
        saveBtn.disabled = true
        if (resEl) resEl.textContent = tt('保存中…', 'Saving…')
        const payload = {
            owner_name: nameVal,
            owner_bio: bioVal,
            ...(state.avatarDataUrl
                ? { avatar_png_b64: state.avatarDataUrl }
                : { avatar_preset: state.avatarPreset, clear: !!state.clearCustomAvatar }),
        }
        const r = await agent.saveOwner(payload)
        saveBtn.disabled = false
        if (!r.ok) {
            if (resEl) resEl.textContent = r.error || tt('保存失败', 'Failed to save')
            return
        }
        if (boundApp) boundApp.ownerProfile = r.data
        closeDialog()
        toast(tt('已更新资料', 'Profile saved'))
        renderRail()
        syncPageVisuals()
    }
}

// ── Rail Inbox & More Popovers ──
function openInboxPopover(anchor) {
    const app = boundApp
    const approvals = (app && app.approvals) || []
    const el = document.createElement('div')
    el.className = 'us-rail-pop us-inbox-pop'
    el.innerHTML = `<div class="us-pop-head"><span>${esc(tt('待办与审批', 'Inbox & Approvals'))}</span><span class="us-pop-cnt">${approvals.length}</span></div>`
        + `<div class="us-pop-body">`
        + (approvals.length
            ? approvals.map((a) => `<div class="us-appr-row" data-appr-id="${esc(a.id)}">`
                + `<div class="us-appr-title">${esc(a.summary || a.tool || a.action || tt('待审批操作', 'Pending approval'))}</div>`
                + `<div class="us-appr-sub">${esc(a.chat || '')}</div>`
                + `<div class="us-appr-acts">`
                + `<button type="button" class="b primary" data-inbox-allow="${esc(a.id)}">${esc(tt('允许', 'Allow'))}</button>`
                + `<button type="button" class="b" data-inbox-deny="${esc(a.id)}">${esc(tt('拒绝', 'Deny'))}</button>`
                + `</div></div>`).join('')
            : `<div class="us-pop-empty">${esc(tt('暂无待审批事项', 'No pending approvals'))}</div>`)
        + `</div>`
    el.querySelectorAll('[data-inbox-allow]').forEach((btn) => {
        btn.onclick = async () => {
            const r = await agent.answer(app.identity.id, btn.dataset.inboxAllow, true, '', 'once')
            if (!r.ok) return said(r)
            toast(tt('已允许', 'Allowed'))
            closeFloatingPop()
            if (app.refresh) app.refresh()
        }
    })
    el.querySelectorAll('[data-inbox-deny]').forEach((btn) => {
        btn.onclick = async () => {
            const r = await agent.answer(app.identity.id, btn.dataset.inboxDeny, false, '', 'once')
            if (!r.ok) return said(r)
            toast(tt('已拒绝', 'Declined'))
            closeFloatingPop()
            if (app.refresh) app.refresh()
        }
    })
    openRailPopover(el, anchor)
}

function openMoreMenu(anchor) {
    const app = boundApp
    const curTheme = ((app && app.values && app.values.general && app.values.general.theme) || document.documentElement.dataset.theme || 'dark')
    const curLang = language()
    menu(anchor, [
        { label: tt('我的资料与头像', 'Owner profile & avatar'), run: () => openOwnerProfileModal(app) },
        { label: tt('设置', 'Settings'), run: () => settings.open(app, 'general') },
        '-',
        {
            label: curTheme === 'light' ? tt('切换到深色主题', 'Switch to dark theme') : tt('切换到浅色主题', 'Switch to light theme'),
            run: async () => {
                const next = curTheme === 'light' ? 'dark' : 'light'
                document.documentElement.dataset.theme = next
                if (app.values && app.values.general) app.values.general.theme = next
                await post('/api/app/settings', { general: { theme: next } })
            },
        },
        {
            label: curLang === 'zh' ? 'Switch to English' : '切换到简体中文',
            run: async () => {
                const next = curLang === 'zh' ? 'en' : 'zh'
                setLanguage(next)
                if (app.values && app.values.general) app.values.general.language = next
                await post('/api/app/settings', { general: { language: next } })
                renderRail()
                syncPageVisuals()
            },
        },
        '-',
        { label: tt('新建伙伴', 'New Ghost Bot'), run: () => openBotWizard(app, { mode: 'new' }) },
        { label: tt('快捷键', 'Keyboard shortcuts'), run: () => app.openHelp && app.openHelp() },
    ], { align: 'start', label: tt('更多', 'More') })
}

// ── Rail Rendering ──
function renderRail() {
    const rail = $('.pg-rail')
    if (!rail || !boundApp) return
    const owner = ownerProfile()
    const threads = buildThreads()
    const unreadMsgs = computeUnreadMessagesCount(threads)
    const unreadMom = getUnreadMomentAuthors(st.momentsPosts, st.momentsWatermarks, MAX_UNREAD_MOMENT_AUTHORS).length
    const pendingAppr = ((boundApp && boundApp.approvals) || []).length

    rail.innerHTML = `<button type="button" class="rail-me" data-rail-owner title="${esc(owner.owner_name || tt('主人', 'Owner'))}" aria-label="${esc(tt('我的资料', 'Owner profile'))}">`
        + `<span class="rail-me-av">${renderOwnerAvatarHtml(owner, { size: 34 })}</span>`
        + `<span class="rail-me-dot" aria-hidden="true"></span>`
        + `</button>`
        + `<nav class="rail-nav" aria-label="${esc(tt('主导航', 'Primary navigation'))}">`
        + SHELL_PAGES.map((p) => {
            const active = st.page === p.id && !boundApp.section
            let badge = ''
            if (p.id === 'messages' && unreadMsgs > 0) {
                badge = `<span class="rail-badge">${unreadMsgs > 99 ? '99+' : unreadMsgs}</span>`
            } else if (p.id === 'moments' && unreadMom > 0) {
                badge = `<span class="rail-dot" aria-hidden="true"></span>`
            }
            return `<button type="button" class="rail-btn rail-page-btn${active ? ' active' : ''}" data-rail-page="${p.id}" title="${esc(`${tt(p.zh, p.en)} (${p.shortcut})`)}" aria-current="${active ? 'page' : 'false'}">`
                + `<span class="rail-ic">${RAIL_ICONS[p.id]}${badge}</span>`
                + `<span class="rail-label">${esc(tt(p.zh, p.en))}</span>`
                + `</button>`
        }).join('')
        + `</nav>`
        + `<div class="rail-spacer"></div>`
        + `<div class="rail-foot">`
        + `<button type="button" class="rail-btn" data-rail-inbox title="${esc(tt('待办与审批', 'Inbox & Approvals'))}" aria-expanded="false">`
        + `<span class="rail-ic">${RAIL_ICONS.inbox}${pendingAppr > 0 ? `<span class="rail-badge warn">${pendingAppr}</span>` : ''}</span>`
        + `</button>`
        + `<button type="button" class="rail-btn" data-rail-more title="${esc(tt('更多', 'More'))}" aria-expanded="false">`
        + `<span class="rail-ic">${RAIL_ICONS.more}</span>`
        + `</button>`
        + `</div>`

    rail.querySelector('[data-rail-owner]').onclick = () => openOwnerProfileModal(boundApp)
    rail.querySelectorAll('[data-rail-page]').forEach((btn) => {
        btn.onclick = () => setPage(btn.dataset.railPage)
    })
    rail.querySelector('[data-rail-inbox]').onclick = (ev) => openInboxPopover(ev.currentTarget)
    rail.querySelector('[data-rail-more]').onclick = (ev) => openMoreMenu(ev.currentTarget)
}

// ── Bottom-Docked AgentPicker Slot Mounting (Work / Calendar / Customize) ──
function mountWorkAgentPicker() {
    const side = $('.pg-side')
    if (!side || !boundApp) return
    let slot = side.querySelector('.ws-agent-slot')
    if (!slot) {
        slot = document.createElement('div')
        slot.className = 'ws-agent-slot'
        side.append(slot)
    }
    slot.innerHTML = renderAgentPickerHtml({
        app: boundApp,
        selectedId: boundApp.identity && boundApp.identity.id,
        variant: 'footer',
        testId: 'work-agent-picker',
    })
    const btn = slot.querySelector('.us-agent-picker')
    if (btn) {
        btn.onclick = () => openAgentPickerPopover(btn, {
            app: boundApp,
            selectedId: boundApp.identity && boundApp.identity.id,
            showCreate: true,
            onSelect: (id) => boundApp.switchIdentity && boundApp.switchIdentity(id),
            onCreate: () => openBotWizard(boundApp, { mode: 'new' }),
        })
    }
}

function mountCalendarAgentPicker() {
    const pcLeft = $('.pc .pc-left')
    if (!pcLeft || !boundApp) return
    let slot = pcLeft.querySelector('.pc-agent-slot')
    if (!slot) {
        slot = document.createElement('div')
        slot.className = 'pc-agent-slot'
        pcLeft.append(slot)
    }
    const selId = st.calSource !== null ? st.calSource : (boundApp.identity && boundApp.identity.id)
    slot.innerHTML = renderAgentPickerHtml({
        app: boundApp,
        selectedId: selId,
        includeAll: true,
        includeMe: true,
        variant: 'footer',
        testId: 'calendar-agent-picker',
    })
    const btn = slot.querySelector('.us-agent-picker')
    if (btn) {
        btn.onclick = () => openAgentPickerPopover(btn, {
            app: boundApp,
            selectedId: selId,
            includeAll: true,
            includeMe: true,
            onSelect: async (id) => {
                st.calSource = id === 'all' ? '' : id
                if (id && id !== 'all' && id !== '_owner' && boundApp.identity && id !== boundApp.identity.id) {
                    if (boundApp.switchIdentity) await boundApp.switchIdentity(id)
                }
                const nativeSrc = $('.pc .pc-source')
                if (nativeSrc && id === 'all') {
                    // Sync native calendar overlay when switching to All
                    if (calendar.open) await calendar.open(boundApp)
                }
                mountCalendarAgentPicker()
            },
        })
    }
}

// ── Page 1: Messages (WeChat / MomoTalk Pure Chat) ──
function dmRecordsToMessages(ident, records = [], live = null) {
    const out = []
    for (const r of (Array.isArray(records) ? records : [])) {
        if (!r) continue
        if (r.event === 'user' && (r.text || (r.files && r.files.length))) {
            out.push({
                id: `seq:${r.seq}`,
                seq: r.seq,
                fromOwner: true,
                senderId: '_owner',
                senderName: ownerProfile().owner_name || tt('主人', 'Owner'),
                text: String(r.text || ''),
                files: r.files || [],
                time: r.time || 0,
            })
        } else if (r.event === 'reply' && r.text) {
            out.push({
                id: `seq:${r.seq}`,
                seq: r.seq,
                fromOwner: false,
                senderId: ident.id,
                senderName: ident.name || ident.id,
                identity: ident,
                text: String(r.text || ''),
                time: r.time || 0,
            })
        }
    }
    if (live && (live.text || live.job)) {
        out.push({
            id: 'live:current',
            fromOwner: false,
            senderId: ident.id,
            senderName: ident.name || ident.id,
            identity: ident,
            text: String(live.text || ''),
            live: true,
            time: live.since || Date.now() / 1000,
        })
    }
    return out
}

function commonsToMessages(roomSlug) {
    const raw = st.commonsMessages[roomSlug] || []
    return raw.map((m) => {
        const sid = String(m.sender || m.sender_id || '').trim()
        const sname = String(m.name || m.sender_name || '').trim()
        const isOwner = Boolean(m.from_owner || sid === 'owner' || sid === '_owner')
        const ident = !isOwner ? findIdentity(sid) : null
        return {
            id: String(m.id || `cm:${m.seq || m.time}`),
            fromOwner: isOwner,
            senderId: isOwner ? '_owner' : sid,
            senderName: isOwner ? (ownerProfile().owner_name || sname || tt('主人', 'Owner')) : (sname || (ident && ident.name) || sid || 'Agent'),
            identity: ident || (!isOwner ? { id: sid || 'agent', name: sname || sid } : null),
            text: String(m.text || ''),
            replyTo: m.reply_to || '',
            time: m.time || 0,
            reactions: m.reactions || null,
        }
    })
}

async function loadMessagesSummaries() {
    const agents = activeIdentities()
    await Promise.all([
        ...agents.map(async (ident) => {
            const res = await agent.chat(ident.id, 'main', 0, { limit: 40 })
            if (!res) return
            const recs = Array.isArray(res.records) ? res.records : []
            let preview = ''
            let updated = 0
            for (let i = recs.length - 1; i >= 0; i--) {
                const r = recs[i]
                if ((r.event === 'user' || r.event === 'reply') && r.text) {
                    preview = String(r.text).replace(/\s+/g, ' ').trim()
                    updated = Number(r.time || 0)
                    break
                }
            }
            const cur = st.dmMeta[ident.id] || {}
            st.dmMeta[ident.id] = {
                ...cur,
                preview,
                updated_ts: updated || cur.updated_ts || 0,
                records: recs,
                live: res.live || null,
                busy: Boolean(res.live),
            }
        }),
        (async () => {
            const cm = await agent.commons('lounge')
            if (!cm) return
            st.commonsRooms = Array.isArray(cm.rooms) ? cm.rooms : []
            if (cm.room && Array.isArray(cm.messages)) {
                st.commonsMessages[cm.room] = cm.messages
            }
            const others = st.commonsRooms
                .map((r) => String(r.slug || r.id || '').trim())
                .filter((s) => s && s !== cm.room)
                .slice(0, 8)
            await Promise.all(others.map(async (slug) => {
                const sub = await agent.commons(slug, { limit: 20 })
                if (sub && Array.isArray(sub.messages)) st.commonsMessages[slug] = sub.messages
            }))
        })(),
    ])
}

async function loadActiveThreadDetail() {
    const threads = buildThreads()
    const active = ensureActiveThread(threads)
    if (!active) return
    if (active.kind === 'dm') {
        const res = await agent.chat(active.identityId, 'main', 0, { limit: 120 })
        if (!res) return
        const recs = Array.isArray(res.records) ? res.records : []
        let preview = ''
        let updated = 0
        for (let i = recs.length - 1; i >= 0; i--) {
            const r = recs[i]
            if ((r.event === 'user' || r.event === 'reply') && r.text) {
                preview = String(r.text).replace(/\s+/g, ' ').trim()
                updated = Number(r.time || 0)
                break
            }
        }
        st.dmMeta[active.identityId] = {
            ...(st.dmMeta[active.identityId] || {}),
            preview,
            updated_ts: updated,
            records: recs,
            live: res.live || null,
            busy: Boolean(res.live),
            unread: 0,
        }
    } else if (active.kind === 'group') {
        const res = await agent.commons(active.roomSlug, { limit: 120 })
        if (!res) return
        if (Array.isArray(res.rooms)) st.commonsRooms = res.rooms
        if (Array.isArray(res.messages)) st.commonsMessages[active.roomSlug] = res.messages
    }
}

function openCreateGroupModal() {
    const d = dialog(`<h5>${esc(tt('新建群聊房间', 'New group room'))}</h5>`
        + `<div class="own-modal">`
        + `<label class="own-field"><span>${esc(tt('房间名称', 'Room name'))}</span><input type="text" class="field" data-grp-title placeholder="${esc(tt('例如：设计讨论 / 灵感闲聊', 'e.g. Design Sync'))}" autofocus></label>`
        + `</div>`
        + `<div class="row"><span class="res" data-grp-res></span>`
        + `<button type="button" class="btn quiet" data-dismiss>${esc(tt('取消', 'Cancel'))}</button>`
        + `<button type="button" class="btn" data-grp-go>${esc(tt('创建', 'Create'))}</button></div>`)
    const input = d.querySelector('[data-grp-title]')
    const btn = d.querySelector('[data-grp-go]')
    const resEl = d.querySelector('[data-grp-res]')
    const submit = async () => {
        const title = (input.value || '').trim()
        if (!title) { if (resEl) resEl.textContent = tt('请输入房间名称', 'Enter a room name'); return }
        btn.disabled = true
        const slug = title.toLowerCase().replace(/[^a-z0-9\u4e00-\u9fff]+/g, '-').replace(/^-|-$/g, '') || `room-${Date.now().toString(36)}`
        const r = await agent.commonsAct('create_room', { room: slug, title })
        btn.disabled = false
        if (!r.ok) { if (resEl) resEl.textContent = r.error || tt('创建失败', 'Failed to create'); return }
        closeDialog()
        await loadMessagesSummaries()
        st.activeThreadId = `room:${(r.data && r.data.room && r.data.room.slug) || slug}`
        prefs.set('shell.msgThread', st.activeThreadId)
        await loadActiveThreadDetail()
        renderMessagesPage()
    }
    btn.onclick = submit
    input.onkeydown = (ev) => { if (ev.key === 'Enter') { ev.preventDefault(); submit() } }
}

function renderMessagesPage() {
    const page = $('.us-page[data-page="messages"]')
    if (!page || !boundApp) return
    const threads = buildThreads()
    const active = ensureActiveThread(threads)
    const filtered = sortAndFilterThreads(threads, st.drafts, st.msgQuery)
    const owner = ownerProfile()

    let messages = []
    if (active) {
        messages = active.kind === 'dm'
            ? dmRecordsToMessages(active.identity, (st.dmMeta[active.identityId] || {}).records, (st.dmMeta[active.identityId] || {}).live)
            : commonsToMessages(active.roomSlug)
    }
    const hq = st.msgHistoryQuery.trim().toLowerCase()
    const visibleMessages = hq ? messages.filter((m) => m.text.toLowerCase().includes(hq) || m.senderName.toLowerCase().includes(hq)) : messages
    const replyTarget = active ? st.replyTo[active.id] : null
    const draftVal = active ? (st.drafts[active.id] || '') : ''

    const threadListHtml = filtered.length
        ? filtered.map((t) => {
            const on = active && active.id === t.id
            const prev = lastMessagePreview(t, st.drafts[t.id])
            const av = t.kind === 'dm'
                ? renderAvatarHtml(t.identity, { size: 40 })
                : `<span class="msg-grp-av">#</span>`
            const badge = t.unread > 0
                ? (t.muted ? `<span class="msg-dot-muted" aria-hidden="true"></span>` : `<span class="msg-badge">${t.unread > 99 ? '99+' : t.unread}</span>`)
                : ''
            return `<button type="button" class="msg-row${on ? ' active' : ''}${t.pinned ? ' pinned' : ''}" data-msg-thread="${esc(t.id)}">`
                + `<span class="msg-row-av">${av}${badge}</span>`
                + `<span class="msg-row-body">`
                + `<span class="msg-row-top"><span class="msg-row-name">${esc(t.title)}</span><span class="msg-row-time">${esc(fmtShortTime(t.updated_ts))}</span></span>`
                + `<span class="msg-row-prev">`
                + (prev.prefix ? `<span class="msg-prev-tag kind-${esc(prev.prefixKind)}">${esc(prev.prefix)}</span> ` : '')
                + `<span>${esc(prev.text)}</span>`
                + `${t.muted ? `<span class="msg-muted-ic">${RAIL_ICONS.bellOff}</span>` : ''}`
                + `</span>`
                + `</span>`
                + `</button>`
        }).join('')
        : `<div class="us-empty">${esc(st.msgQuery ? tt('没有匹配的会话', 'No matching chats') : tt('暂无会话', 'No conversations'))}</div>`

    const msgFeedHtml = !active
        ? `<div class="us-empty">${esc(tt('选择一个会话开始聊天', 'Select a conversation'))}</div>`
        : (visibleMessages.length
            ? visibleMessages.map((m) => {
                const avHtml = m.fromOwner
                    ? renderOwnerAvatarHtml(owner, { size: 36 })
                    : renderAvatarHtml(m.identity || { id: m.senderId }, { size: 36 })
                const reactKey = `${active.id}::${m.id}`
                const localRx = st.localReactions[reactKey] || {}
                const rxEntries = Object.entries(localRx).filter(([, c]) => c > 0)
                return `<div class="msg-item${m.fromOwner ? ' mine' : ' theirs'}${m.live ? ' is-live' : ''}" data-msg-id="${esc(m.id)}">`
                    + `<div class="msg-item-av">${avHtml}</div>`
                    + `<div class="msg-item-col">`
                    + `<div class="msg-item-meta">`
                    + `<span class="msg-item-sender">${esc(m.senderName)}</span>`
                    + `<span class="msg-item-clock">${esc(fmtMsgClock(m.time))}</span>`
                    + `</div>`
                    + `<div class="msg-bubble">${m.live && !m.text ? `<span class="msg-typing"><span></span><span></span><span></span></span>` : esc(m.text).replace(/\n/g, '<br>')}</div>`
                    + (rxEntries.length ? `<div class="msg-rx-bar">${rxEntries.map(([em, c]) => `<button type="button" class="msg-rx-pill" data-msg-rx="${esc(em)}" data-msg-key="${esc(reactKey)}">${esc(em)} ${c}</button>`).join('')}</div>` : '')
                    + `<div class="msg-item-tools">`
                    + QUICK_REACTIONS.slice(0, 3).map((em) => `<button type="button" class="msg-tool-btn" data-msg-rx="${esc(em)}" data-msg-key="${esc(reactKey)}" title="${esc(em)}">${esc(em)}</button>`).join('')
                    + `<button type="button" class="msg-tool-btn" data-msg-reply="${esc(m.id)}" title="${esc(tt('回复', 'Reply'))}">${RAIL_ICONS.reply}</button>`
                    + `<button type="button" class="msg-tool-btn" data-msg-copy="${esc(m.id)}" title="${esc(tt('复制', 'Copy'))}">${RAIL_ICONS.copy}</button>`
                    + `</div>`
                    + `</div>`
                    + `</div>`
            }).join('')
            : `<div class="us-empty">${esc(hq ? tt('未找到匹配消息', 'No matching messages') : tt('暂无消息', 'No messages yet'))}</div>`)

    const detailDrawerHtml = (st.msgDetailOpen && active)
        ? `<aside class="msg-drawer">`
            + `<div class="msg-drawer-head"><span>${esc(tt('会话详情', 'Chat details'))}</span><button type="button" class="icon-btn" data-msg-drawer-close>${RAIL_ICONS.close}</button></div>`
            + `<div class="msg-drawer-body">`
            + `<div class="msg-drawer-hero">${active.kind === 'dm' ? renderAvatarHtml(active.identity, { size: 56 }) : `<span class="msg-grp-av lg">#</span>`}<div><b>${esc(active.title)}</b><small>${esc(active.subtitle || (active.kind === 'dm' ? tt('一对一私聊', 'Direct message') : tt('多 Agent 群聊', 'Group room')))}</small></div></div>`
            + `<div class="msg-drawer-sec">`
            + `<label class="msg-drawer-tog"><span>${esc(tt('置顶会话', 'Pin chat'))}</span><input type="checkbox" class="tog" data-msg-pin${active.pinned ? ' checked' : ''}></label>`
            + `<label class="msg-drawer-tog"><span>${esc(tt('消息免打扰', 'Mute notifications'))}</span><input type="checkbox" class="tog" data-msg-mute${active.muted ? ' checked' : ''}></label>`
            + `</div>`
            + `<div class="msg-drawer-sec">`
            + `<input type="search" class="field" data-msg-history-q value="${esc(st.msgHistoryQuery)}" placeholder="${esc(tt('搜索聊天记录…', 'Search chat history…'))}">`
            + `</div>`
            + (active.kind === 'dm'
                ? `<div class="msg-drawer-acts">`
                    + `<button type="button" class="b" data-msg-open-work="${esc(active.identityId)}">${esc(tt('在工作区打开', 'Open in Workspace'))}</button>`
                    + `<button type="button" class="b" data-msg-open-avatar="${esc(active.identityId)}">${esc(tt('自定义形象与资料', 'Customize avatar & profile'))}</button>`
                    + `</div>`
                : `<div class="msg-drawer-sec"><div class="msg-drawer-lbl">${esc(tt('房间成员', 'Members'))}</div>`
                    + `<div class="msg-member-list">`
                    + `<div class="msg-member">${renderOwnerAvatarHtml(owner, { size: 26 })}<span>${esc(owner.owner_name || tt('主人', 'Owner'))}</span></div>`
                    + activeIdentities().map((ident) => `<div class="msg-member">${renderAvatarHtml(ident, { size: 26 })}<span>${esc(ident.name || ident.id)}</span></div>`).join('')
                    + `</div></div>`)
            + `</div></aside>`
        : ''

    page.innerHTML = `<aside class="msg-side">`
        + `<div class="msg-side-head">`
        + `<button type="button" class="icon-btn" data-act="side-toggle" title="${esc(tt('收起左栏', 'Hide sidebar'))}">${RAIL_ICONS.sidebar}</button>`
        + `<div class="msg-search-box">${RAIL_ICONS.search}<input type="search" data-msg-q value="${esc(st.msgQuery)}" placeholder="${esc(tt('搜索', 'Search'))}" aria-label="${esc(tt('搜索会话', 'Search chats'))}"></div>`
        + `<button type="button" class="icon-btn" data-msg-add title="${esc(tt('新建群聊 / 伙伴', 'New group or agent'))}">${RAIL_ICONS.plus}</button>`
        + `</div>`
        + `<div class="msg-list">${threadListHtml}</div>`
        + `</aside>`
        + sash.sashHtml('side')
        + `<main class="us-stage-card msg-stage">`
        + `<header class="msg-head">`
        + `<button type="button" class="icon-btn msg-head-toggle" data-act="side-toggle" title="${esc(tt('展开左栏', 'Show sidebar'))}">${RAIL_ICONS.sidebar}</button>`
        + (active
            ? `<div class="msg-head-who">`
                + `<span class="msg-head-av">${active.kind === 'dm' ? renderAvatarHtml(active.identity, { size: 28 }) : `<span class="msg-grp-av sm">#</span>`}</span>`
                + `<span class="msg-head-title">${esc(active.title)}</span>`
                + (active.busy ? `<span class="msg-head-status">${esc(tt('输入中…', 'Typing…'))}</span>` : '')
                + `</div>`
            : `<div class="msg-head-who"><span class="msg-head-title">${esc(tt('消息', 'Messages'))}</span></div>`)
        + `<div class="msg-head-acts">`
        + `<button type="button" class="icon-btn${st.msgDetailOpen ? ' on' : ''}" data-msg-drawer-toggle title="${esc(tt('会话详情', 'Chat details'))}">${RAIL_ICONS.dots}</button>`
        + `</div>`
        + `</header>`
        + `<div class="msg-stage-body">`
        + `<div class="msg-col">`
        + `<div class="msg-feed" data-msg-feed>${msgFeedHtml}</div>`
        + (active ? `<div class="msg-compose">`
            + (replyTarget ? `<div class="msg-reply-bar"><span>${esc(tt(`回复 ${replyTarget.sender}：`, `Replying to ${replyTarget.sender}: `))}${esc(replyTarget.text.slice(0, 80))}</span><button type="button" class="icon-btn" data-msg-reply-clear>${RAIL_ICONS.close}</button></div>` : '')
            + `<div class="msg-compose-row">`
            + `<textarea class="msg-input" data-msg-input rows="1" placeholder="${esc(tt(`发消息给 ${active.title}…`, `Message ${active.title}…`))}">${esc(draftVal)}</textarea>`
            + `<button type="button" class="msg-send-btn" data-msg-send title="${esc(tt('发送 (Enter)', 'Send (Enter)'))}"${st.sendingMsg ? ' disabled' : ''}>${RAIL_ICONS.send}</button>`
            + `</div>`
            + `</div>` : '')
        + `</div>`
        + detailDrawerHtml
        + `</div>`
        + `</main>`

    // Scroll feed to bottom on open
    const feedEl = page.querySelector('[data-msg-feed]')
    if (feedEl) feedEl.scrollTop = feedEl.scrollHeight

    // Wire search (preserve focus on re-filter)
    const qInput = page.querySelector('[data-msg-q]')
    if (qInput) {
        qInput.oninput = () => {
            st.msgQuery = qInput.value
            const pos = qInput.selectionStart
            renderMessagesPage()
            const nextIn = page.querySelector('[data-msg-q]')
            if (nextIn) { nextIn.focus(); try { nextIn.setSelectionRange(pos, pos) } catch {} }
        }
    }

    const addBtn = page.querySelector('[data-msg-add]')
    if (addBtn) {
        addBtn.onclick = () => menu(addBtn, [
            { label: tt('新建群聊房间', 'New group room'), run: openCreateGroupModal },
            { label: tt('新建伙伴', 'New Ghost Bot'), run: () => openBotWizard(boundApp, { mode: 'new' }) },
        ], { align: 'end' })
    }

    page.querySelectorAll('[data-msg-thread]').forEach((btn) => {
        btn.onclick = async () => {
            st.activeThreadId = btn.dataset.msgThread
            prefs.set('shell.msgThread', st.activeThreadId)
            st.msgHistoryQuery = ''
            await loadActiveThreadDetail()
            renderRail()
            renderMessagesPage()
        }
        btn.oncontextmenu = (ev) => {
            ev.preventDefault()
            const tid = btn.dataset.msgThread
            const cur = threads.find((t) => t.id === tid)
            if (!cur) return
            menu(btn, [
                { label: cur.pinned ? tt('取消置顶', 'Unpin') : tt('置顶会话', 'Pin'), run: () => { saveThreadPref(tid, { pinned: !cur.pinned }); renderMessagesPage() } },
                { label: cur.muted ? tt('取消免打扰', 'Unmute') : tt('消息免打扰', 'Mute'), run: () => { saveThreadPref(tid, { muted: !cur.muted }); renderRail(); renderMessagesPage() } },
                ...(cur.kind === 'dm' ? [{ label: tt('在工作区打开', 'Open in Workspace'), run: async () => { if (boundApp.switchIdentity) await boundApp.switchIdentity(cur.identityId); setPage('work') } }] : []),
            ])
        }
    })

    const drawerToggle = page.querySelector('[data-msg-drawer-toggle]')
    if (drawerToggle) drawerToggle.onclick = () => { st.msgDetailOpen = !st.msgDetailOpen; renderMessagesPage() }
    const drawerClose = page.querySelector('[data-msg-drawer-close]')
    if (drawerClose) drawerClose.onclick = () => { st.msgDetailOpen = false; renderMessagesPage() }

    const pinBox = page.querySelector('[data-msg-pin]')
    if (pinBox && active) pinBox.onchange = () => { saveThreadPref(active.id, { pinned: pinBox.checked }); renderMessagesPage() }
    const muteBox = page.querySelector('[data-msg-mute]')
    if (muteBox && active) muteBox.onchange = () => { saveThreadPref(active.id, { muted: muteBox.checked }); renderRail(); renderMessagesPage() }

    const histQ = page.querySelector('[data-msg-history-q]')
    if (histQ) {
        histQ.oninput = () => {
            st.msgHistoryQuery = histQ.value
            const pos = histQ.selectionStart
            renderMessagesPage()
            const nextH = page.querySelector('[data-msg-history-q]')
            if (nextH) { nextH.focus(); try { nextH.setSelectionRange(pos, pos) } catch {} }
        }
    }

    const openWorkBtn = page.querySelector('[data-msg-open-work]')
    if (openWorkBtn) {
        openWorkBtn.onclick = async () => {
            const id = openWorkBtn.dataset.msgOpenWork
            if (boundApp.switchIdentity && boundApp.identity.id !== id) await boundApp.switchIdentity(id)
            setPage('work')
        }
    }
    const openAvBtn = page.querySelector('[data-msg-open-avatar]')
    if (openAvBtn) {
        openAvBtn.onclick = async () => {
            const id = openAvBtn.dataset.msgOpenAvatar
            if (boundApp.switchIdentity && boundApp.identity.id !== id) await boundApp.switchIdentity(id)
            await setPage('customize')
            customizations.open(boundApp, 'avatar')
        }
    }

    // Reactions, Reply, Copy
    page.querySelectorAll('[data-msg-rx]').forEach((btn) => {
        btn.onclick = () => {
            const key = btn.dataset.msgKey
            const em = btn.dataset.msgRx
            const cur = { ...(st.localReactions[key] || {}) }
            cur[em] = cur[em] ? 0 : 1
            st.localReactions[key] = cur
            renderMessagesPage()
        }
    })
    page.querySelectorAll('[data-msg-reply]').forEach((btn) => {
        btn.onclick = () => {
            if (!active) return
            const hit = messages.find((m) => m.id === btn.dataset.msgReply)
            if (!hit) return
            st.replyTo[active.id] = { id: hit.id, sender: hit.senderName, text: hit.text }
            renderMessagesPage()
            const inp = page.querySelector('[data-msg-input]')
            if (inp) inp.focus()
        }
    })
    const clearReply = page.querySelector('[data-msg-reply-clear]')
    if (clearReply && active) clearReply.onclick = () => { delete st.replyTo[active.id]; renderMessagesPage() }

    page.querySelectorAll('[data-msg-copy]').forEach((btn) => {
        btn.onclick = () => {
            const hit = messages.find((m) => m.id === btn.dataset.msgCopy)
            if (hit && hit.text) copy(hit.text, tt('已复制', 'Copied'))
        }
    })

    // Composer input & send
    const inputEl = page.querySelector('[data-msg-input]')
    const sendBtn = page.querySelector('[data-msg-send]')
    const doSend = async () => {
        if (!active || st.sendingMsg || !inputEl) return
        const raw = inputEl.value.trim()
        if (!raw) return
        const rep = st.replyTo[active.id]
        const text = rep ? `> ${rep.sender}: ${rep.text.slice(0, 120)}\n\n${raw}` : raw
        st.sendingMsg = true
        st.drafts[active.id] = ''
        delete st.replyTo[active.id]
        renderMessagesPage()
        let r
        if (active.kind === 'dm') {
            r = await agent.say(active.identityId, 'main', text)
        } else {
            r = await agent.commonsAct('send', {
                room: active.roomSlug,
                text,
                owner_name: owner.owner_name || tt('主人', 'Owner'),
            })
        }
        st.sendingMsg = false
        if (!r || !r.ok) {
            st.drafts[active.id] = raw
            if (r) said(r)
            renderMessagesPage()
            return
        }
        await loadActiveThreadDetail()
        renderMessagesPage()
    }
    if (inputEl && active) {
        inputEl.oninput = () => {
            st.drafts[active.id] = inputEl.value
            inputEl.style.height = 'auto'
            inputEl.style.height = `${Math.min(140, inputEl.scrollHeight)}px`
        }
        inputEl.onkeydown = (ev) => {
            if (ev.key === 'Enter' && !ev.shiftKey && !ev.isComposing) {
                ev.preventDefault()
                doSend()
            }
        }
    }
    if (sendBtn) sendBtn.onclick = doSend
}

// ── Page 4: Customize (Flat L1 Tab Nav + Bottom AgentPicker -> L2 Rounded Real customizations.js) ──
function renderCustomizeNav() {
    const nav = $('.cust-nav-col')
    if (!nav || !boundApp) return
    const curTab = customizations.currentTab ? customizations.currentTab() : 'tree'
    nav.innerHTML = `<div class="cust-nav-head">`
        + `<button type="button" class="icon-btn" data-act="side-toggle" title="${esc(tt('收起左栏', 'Hide sidebar'))}">${RAIL_ICONS.sidebar}</button>`
        + `<span class="cust-nav-title">${esc(tt('自定义', 'Customize'))}</span>`
        + `</div>`
        + `<div class="cust-nav-list" role="tablist" aria-orientation="vertical">`
        + customizations.TABS.map(([id, zh, en]) => {
            const on = curTab === id
            return `<button type="button" class="cust-nav-btn${on ? ' active' : ''}" role="tab" aria-selected="${on}" data-cust-nav="${esc(id)}">${esc(tt(zh, en))}</button>`
        }).join('')
        + `</div>`
        + `<div class="cust-agent-slot">`
        + renderAgentPickerHtml({
            app: boundApp,
            selectedId: boundApp.identity && boundApp.identity.id,
            variant: 'footer',
            testId: 'customize-agent-picker',
        })
        + `</div>`

    nav.querySelectorAll('[data-cust-nav]').forEach((btn) => {
        btn.onclick = async () => {
            await customizations.open(boundApp, btn.dataset.custNav)
            renderCustomizeNav()
        }
    })
    const pickerBtn = nav.querySelector('.us-agent-picker')
    if (pickerBtn) {
        pickerBtn.onclick = () => openAgentPickerPopover(pickerBtn, {
            app: boundApp,
            selectedId: boundApp.identity && boundApp.identity.id,
            showCreate: true,
            onSelect: async (id) => {
                if (boundApp.switchIdentity) await boundApp.switchIdentity(id)
                await customizations.open(boundApp, customizations.currentTab ? customizations.currentTab() : 'tree')
                renderCustomizeNav()
            },
            onCreate: () => openBotWizard(boundApp, { mode: 'new' }),
        })
    }
}

// ── Page 5: Moments (Stream-Only, Zero Top Bar / Cover / Sidebar / Story) ──
async function loadMoments() {
    const res = await agent.moments()
    if (!res) return
    st.momentsPosts = Array.isArray(res.posts) ? res.posts : []
    st.momentsWatermarks = res.read_watermarks && typeof res.read_watermarks === 'object' ? res.read_watermarks : {}
}

function renderMomentsPage() {
    const page = $('.us-page[data-page="moments"]')
    if (!page || !boundApp) return
    const owner = ownerProfile()
    const unreadAuthors = getUnreadMomentAuthors(st.momentsPosts, st.momentsWatermarks, MAX_UNREAD_MOMENT_AUTHORS)
    const visiblePosts = filterMomentsByAuthor(st.momentsPosts, st.momAuthorFilter)
    const filterIdent = st.momAuthorFilter ? findIdentity(st.momAuthorFilter) : null
    const filterName = filterIdent ? (filterIdent.name || filterIdent.id) : (st.momAuthorFilter || '')

    const unreadStripHtml = (!st.momAuthorFilter && unreadAuthors.length)
        ? `<div class="mom-unread-strip" aria-label="${esc(tt('未读动态', 'Unread moments'))}">`
            + unreadAuthors.map((u) => {
                const ident = findIdentity(u.author_id) || { id: u.author_id, name: u.author_name }
                return `<button type="button" class="mom-unread-av" data-mom-filter="${esc(u.author_id)}" data-mom-mid="${esc(u.moment_id)}" title="${esc(ident.name || u.author_name)}">`
                    + `<span class="mom-unread-ring">${renderAvatarHtml(ident, { size: 38 })}</span>`
                    + `<span>${esc(ident.name || u.author_name)}</span>`
                    + `</button>`
            }).join('')
            + `</div>`
        : ''

    const filterBarHtml = st.momAuthorFilter
        ? `<div class="mom-filter-bar"><button type="button" class="mom-back-btn" data-mom-filter-clear>${RAIL_ICONS.arrowLeft}<span>${esc(tt('全部动态', 'All moments'))} · ${esc(filterName)}</span></button></div>`
        : ''

    const composerHtml = !st.momAuthorFilter
        ? `<div class="mom-composer${st.momComposeOpen ? ' open' : ''}">`
            + `<div class="mom-comp-av">${renderOwnerAvatarHtml(owner, { size: 36 })}</div>`
            + (!st.momComposeOpen
                ? `<button type="button" class="mom-comp-trigger" data-mom-open-comp>${esc(tt('写一条动态…', 'Share a moment…'))}</button>`
                : `<div class="mom-comp-form">`
                    + `<textarea class="mom-comp-txt" data-mom-txt rows="3" placeholder="${esc(tt('分享此刻的想法、截图或进展…', 'Share a thought, photo, or update…'))}">${esc(st.momComposeText)}</textarea>`
                    + (st.momComposeImgDataUrl ? `<div class="mom-comp-img-prev"><img src="${esc(st.momComposeImgDataUrl)}" alt=""><button type="button" class="icon-btn" data-mom-img-clear>${RAIL_ICONS.close}</button></div>` : '')
                    + `<div class="mom-comp-foot">`
                    + `<label class="icon-btn mom-img-btn" title="${esc(tt('添加 1 张图片', 'Attach 1 image'))}">${RAIL_ICONS.image}<input type="file" accept="image/*" data-mom-img-file hidden></label>`
                    + `<input type="text" class="mom-loc-in" data-mom-loc value="${esc(st.momComposeLoc)}" placeholder="${esc(tt('地点（可选）', 'Location (optional)'))}" maxlength="80">`
                    + `<span class="grow"></span>`
                    + `<button type="button" class="b" data-mom-comp-cancel>${esc(tt('取消', 'Cancel'))}</button>`
                    + `<button type="button" class="b primary" data-mom-publish>${esc(tt('发布', 'Post'))}</button>`
                    + `</div>`
                    + `</div>`)
            + `</div>`
        : ''

    const postsHtml = visiblePosts.length
        ? visiblePosts.map((p) => {
            const isOwnerPost = p.author_kind === 'owner' || p.author_id === 'owner' || p.author_id === '_owner'
            const ident = !isOwnerPost ? (findIdentity(p.author_id) || { id: p.author_id, name: p.author_name }) : null
            const avHtml = isOwnerPost ? renderOwnerAvatarHtml(owner, { size: 40 }) : renderAvatarHtml(ident, { size: 40 })
            const displayName = isOwnerPost ? (owner.owner_name || p.author_name || tt('主人', 'Owner')) : ((ident && ident.name) || p.author_name || p.author_id)
            const likes = Array.isArray(p.likes) ? p.likes : []
            const likedByMe = likes.some((x) => (typeof x === 'string' ? x : x.id) === 'owner')
            const likeNames = likes.map((x) => (typeof x === 'string' ? x : (x.name || x.id))).filter(Boolean)
            const comments = Array.isArray(p.comments) ? p.comments : []
            const imgUrl = p.media ? momentMediaUrl(p.media) : ''
            const commenting = st.momCommentPostId === p.id

            return `<article class="mom-post" data-mom-post="${esc(p.id)}">`
                + `<div class="mom-post-av">${avHtml}</div>`
                + `<div class="mom-post-body">`
                + `<div class="mom-post-head">`
                + `<button type="button" class="mom-post-author" data-mom-filter="${esc(p.author_id)}" data-mom-mid="${esc(p.id)}">${esc(displayName)}</button>`
                + (p.location ? `<span class="mom-post-loc">${esc(p.location)}</span>` : '')
                + `<span class="mom-post-time">${esc(when(p.created_at) || fmtShortTime(p.created_at))}</span>`
                + (isOwnerPost ? `<button type="button" class="mom-del-btn" data-mom-del="${esc(p.id)}" title="${esc(tt('删除', 'Delete'))}">${RAIL_ICONS.trash}</button>` : '')
                + `</div>`
                + (p.text ? `<div class="mom-post-txt">${esc(p.text).replace(/\n/g, '<br>')}</div>` : '')
                + (imgUrl ? `<div class="mom-post-media"><img src="${esc(imgUrl)}" alt="" loading="lazy"></div>` : '')
                + `<div class="mom-post-acts">`
                + `<button type="button" class="mom-act-btn${likedByMe ? ' liked' : ''}" data-mom-like="${esc(p.id)}">${RAIL_ICONS.heart}<span>${likes.length || ''}</span></button>`
                + `<button type="button" class="mom-act-btn" data-mom-cmt-open="${esc(p.id)}">${RAIL_ICONS.comment}<span>${comments.length || ''}</span></button>`
                + `</div>`
                + ((likeNames.length || comments.length)
                    ? `<div class="mom-social">`
                        + (likeNames.length ? `<div class="mom-likes">${RAIL_ICONS.heart}<span>${esc(likeNames.join('、'))}</span></div>` : '')
                        + (comments.length
                            ? `<div class="mom-cmts">`
                                + comments.map((c) => `<div class="mom-cmt" data-mom-reply-post="${esc(p.id)}" data-mom-reply-name="${esc(c.author_name)}">`
                                    + `<b>${esc(c.author_name)}</b>`
                                    + (c.reply_to_name ? `<span class="mom-cmt-to">${esc(tt(' 回复 ', ' replied to '))}<b>${esc(c.reply_to_name)}</b></span>` : '')
                                    + `：<span>${esc(c.text)}</span>`
                                    + `</div>`).join('')
                                + `</div>`
                            : '')
                        + `</div>`
                    : '')
                + (commenting
                    ? `<div class="mom-cmt-box">`
                        + `<input type="text" class="field" data-mom-cmt-in value="${esc(st.momCommentDraft)}" placeholder="${esc(st.momCommentReplyTo ? tt(`回复 ${st.momCommentReplyTo}…`, `Reply to ${st.momCommentReplyTo}…`) : tt('写一条回复…', 'Write a reply…'))}">`
                        + `<button type="button" class="b primary" data-mom-cmt-send="${esc(p.id)}">${esc(tt('发送', 'Send'))}</button>`
                        + `</div>`
                    : '')
                + `</div></article>`
        }).join('')
        : `<div class="us-empty">${esc(tt('暂无动态', 'No moments yet'))}</div>`

    page.innerHTML = `<div class="mom-canvas"><div class="mom-stream">${filterBarHtml}${unreadStripHtml}${composerHtml}${postsHtml}</div></div>`

    // Wire Moments interactions
    page.querySelectorAll('[data-mom-filter]').forEach((btn) => {
        btn.onclick = async () => {
            const aid = btn.dataset.momFilter
            const mid = btn.dataset.momMid
            if (!aid || aid === 'owner' || aid === '_owner') return
            st.momAuthorFilter = aid
            if (mid) {
                st.momentsWatermarks[aid] = mid
                await agent.momentsAct('mark_read', { author_id: aid, moment_id: mid })
            }
            renderRail()
            renderMomentsPage()
        }
    })
    const clearFilter = page.querySelector('[data-mom-filter-clear]')
    if (clearFilter) clearFilter.onclick = () => { st.momAuthorFilter = null; renderMomentsPage() }

    const openComp = page.querySelector('[data-mom-open-comp]')
    if (openComp) {
        openComp.onclick = () => {
            st.momComposeOpen = true
            renderMomentsPage()
            const ta = page.querySelector('[data-mom-txt]')
            if (ta) ta.focus()
        }
    }
    const cancelComp = page.querySelector('[data-mom-comp-cancel]')
    if (cancelComp) {
        cancelComp.onclick = () => {
            st.momComposeOpen = false
            st.momComposeText = ''
            st.momComposeLoc = ''
            st.momComposeImgDataUrl = ''
            renderMomentsPage()
        }
    }
    const compTxt = page.querySelector('[data-mom-txt]')
    if (compTxt) compTxt.oninput = () => { st.momComposeText = compTxt.value }
    const compLoc = page.querySelector('[data-mom-loc]')
    if (compLoc) compLoc.oninput = () => { st.momComposeLoc = compLoc.value }
    const imgFile = page.querySelector('[data-mom-img-file]')
    if (imgFile) {
        imgFile.onchange = () => {
            const f = imgFile.files && imgFile.files[0]
            imgFile.value = ''
            if (!f) return
            const reader = new FileReader()
            reader.onload = () => { st.momComposeImgDataUrl = String(reader.result || ''); renderMomentsPage() }
            reader.readAsDataURL(f)
        }
    }
    const imgClear = page.querySelector('[data-mom-img-clear]')
    if (imgClear) imgClear.onclick = () => { st.momComposeImgDataUrl = ''; renderMomentsPage() }

    const pubBtn = page.querySelector('[data-mom-publish]')
    if (pubBtn) {
        pubBtn.onclick = async () => {
            if (!st.momComposeText.trim() && !st.momComposeImgDataUrl) {
                toast(tt('请输入内容或选择图片', 'Add text or a photo first'))
                return
            }
            pubBtn.disabled = true
            const r = await agent.momentsAct('post', {
                author_id: 'owner',
                author_name: owner.owner_name || tt('主人', 'Owner'),
                author_kind: 'owner',
                text: st.momComposeText.trim(),
                image_b64: st.momComposeImgDataUrl || '',
                location: st.momComposeLoc.trim(),
            })
            pubBtn.disabled = false
            if (!r.ok) return said(r)
            st.momentsPosts = (r.data && r.data.posts) || st.momentsPosts
            st.momComposeOpen = false
            st.momComposeText = ''
            st.momComposeLoc = ''
            st.momComposeImgDataUrl = ''
            renderMomentsPage()
            toast(tt('已发布动态', 'Moment posted'))
        }
    }

    page.querySelectorAll('[data-mom-like]').forEach((btn) => {
        btn.onclick = async () => {
            const r = await agent.momentsAct('like', {
                post_id: btn.dataset.momLike,
                actor_id: 'owner',
                actor_name: owner.owner_name || tt('主人', 'Owner'),
            })
            if (!r.ok) return said(r)
            if (r.data && Array.isArray(r.data.posts)) st.momentsPosts = r.data.posts
            renderMomentsPage()
        }
    })
    page.querySelectorAll('[data-mom-cmt-open]').forEach((btn) => {
        btn.onclick = () => {
            const pid = btn.dataset.momCmtOpen
            st.momCommentPostId = st.momCommentPostId === pid ? null : pid
            st.momCommentReplyTo = ''
            st.momCommentDraft = ''
            renderMomentsPage()
            const inp = page.querySelector('[data-mom-cmt-in]')
            if (inp) inp.focus()
        }
    })
    page.querySelectorAll('[data-mom-reply-post]').forEach((el) => {
        el.onclick = () => {
            st.momCommentPostId = el.dataset.momReplyPost
            st.momCommentReplyTo = el.dataset.momReplyName || ''
            st.momCommentDraft = ''
            renderMomentsPage()
            const inp = page.querySelector('[data-mom-cmt-in]')
            if (inp) inp.focus()
        }
    })
    const cmtIn = page.querySelector('[data-mom-cmt-in]')
    const cmtSend = page.querySelector('[data-mom-cmt-send]')
    const sendCmt = async () => {
        if (!cmtIn || !cmtSend) return
        const text = cmtIn.value.trim()
        if (!text) return
        cmtSend.disabled = true
        const r = await agent.momentsAct('comment', {
            post_id: cmtSend.dataset.momCmtSend,
            author_id: 'owner',
            author_name: owner.owner_name || tt('主人', 'Owner'),
            reply_to_name: st.momCommentReplyTo || '',
            text,
        })
        cmtSend.disabled = false
        if (!r.ok) return said(r)
        if (r.data && Array.isArray(r.data.posts)) st.momentsPosts = r.data.posts
        st.momCommentPostId = null
        st.momCommentReplyTo = ''
        st.momCommentDraft = ''
        renderMomentsPage()
    }
    if (cmtIn) {
        cmtIn.oninput = () => { st.momCommentDraft = cmtIn.value }
        cmtIn.onkeydown = (ev) => { if (ev.key === 'Enter' && !ev.isComposing) { ev.preventDefault(); sendCmt() } }
    }
    if (cmtSend) cmtSend.onclick = sendCmt

    page.querySelectorAll('[data-mom-del]').forEach((btn) => {
        btn.onclick = async () => {
            const ok = await confirm({
                title: tt('删除动态？', 'Delete moment?'),
                text: tt('删除后无法恢复。', 'This cannot be undone.'),
                yes: tt('删除', 'Delete'),
                danger: true,
            })
            if (!ok) return
            const r = await agent.momentsAct('delete', { post_id: btn.dataset.momDel })
            if (!r.ok) return said(r)
            if (r.data && Array.isArray(r.data.posts)) st.momentsPosts = r.data.posts
            renderMomentsPage()
        }
    })
}

// ── Unified Page Switching ──
function syncPageVisuals() {
    const root = $('.app')
    if (!root || !boundApp) return
    root.dataset.unifiedPage = st.page
    renderRail()
    if (st.page === 'messages') renderMessagesPage()
    else if (st.page === 'work') mountWorkAgentPicker()
    else if (st.page === 'calendar') mountCalendarAgentPicker()
    else if (st.page === 'customize') renderCustomizeNav()
    else if (st.page === 'moments') renderMomentsPage()
}

export async function setPage(nextPage) {
    if (!SHELL_PAGES.some((p) => p.id === nextPage)) return
    closeFloatingPop()
    closeAgentPicker()
    if (boundApp && boundApp.section) settings.closeSettings(boundApp)
    st.page = nextPage
    prefs.set('shell.page', nextPage)
    const root = $('.app')
    if (root) root.dataset.unifiedPage = nextPage
    renderRail()

    if (nextPage === 'messages') {
        await loadMessagesSummaries()
        await loadActiveThreadDetail()
        renderMessagesPage()
    } else if (nextPage === 'work') {
        if (boundApp.view !== 'chat' && boundApp.openChat) await boundApp.openChat(boundApp.chat || 'main')
        mountWorkAgentPicker()
    } else if (nextPage === 'calendar') {
        if (boundApp.openCalendar) await boundApp.openCalendar()
        mountCalendarAgentPicker()
    } else if (nextPage === 'customize') {
        if (boundApp.openCustomizations) await boundApp.openCustomizations(customizations.currentTab ? customizations.currentTab() : 'tree')
        renderCustomizeNav()
    } else if (nextPage === 'moments') {
        await loadMoments()
        renderMomentsPage()
    }
}

export function refreshShell() {
    if (!mounted || !boundApp) return
    renderRail()
    if (st.page === 'work') mountWorkAgentPicker()
    else if (st.page === 'calendar') mountCalendarAgentPicker()
    else if (st.page === 'customize') renderCustomizeNav()
    else if (st.page === 'messages') renderMessagesPage()
    else if (st.page === 'moments') renderMomentsPage()
}

export async function mountUnifiedShell(app) {
    boundApp = app
    if (mounted) { refreshShell(); return }
    const root = $('.app')
    const body = $('.app-body')
    if (!root || !body) return
    mounted = true

    // Fetch live Owner Profile immediately
    const ownerRes = await agent.owner()
    app.ownerProfile = ownerRes || { id: '_owner', owner_name: tt('主人', 'Owner'), owner_bio: '', avatar_preset: 'bean-owner', has_avatar: false }

    // 1. Insert 60px Minimal Geometric Rail at the left edge of .app-body
    const rail = document.createElement('aside')
    rail.className = 'pg-rail'
    body.prepend(rail)

    // 2. Create peer page mounts for Messages, Customize wrapper, and Moments
    const msgPage = document.createElement('section')
    msgPage.className = 'us-page'
    msgPage.dataset.page = 'messages'
    msgPage.setAttribute('aria-label', tt('消息', 'Messages'))

    const custPage = document.createElement('section')
    custPage.className = 'us-page'
    custPage.dataset.page = 'customize'
    custPage.setAttribute('aria-label', tt('自定义', 'Customize'))
    custPage.innerHTML = `<aside class="cust-nav-col"></aside>${sash.sashHtml('side')}<div class="us-stage-card cust-stage"></div>`
    const existingCust = $('.pg-custom')
    if (existingCust) custPage.querySelector('.cust-stage').append(existingCust)

    const momPage = document.createElement('section')
    momPage.className = 'us-page'
    momPage.dataset.page = 'moments'
    momPage.setAttribute('aria-label', tt('动态', 'Moments'))

    const layer = $('.pg-layer')
    if (layer) {
        body.insertBefore(msgPage, layer)
        body.insertBefore(custPage, layer)
        body.insertBefore(momPage, layer)
    } else {
        body.append(msgPage, custPage, momPage)
    }

    // 3. Ctrl+1..5 page shortcuts + Alt+A active AgentPicker toggle
    window.addEventListener('keydown', (ev) => {
        if ((ev.ctrlKey || ev.metaKey) && !ev.altKey && !ev.shiftKey) {
            const hit = pageByShortcutKey(ev.key)
            if (hit) {
                ev.preventDefault()
                setPage(hit)
            }
            return
        }
        if (ev.altKey && !ev.ctrlKey && !ev.metaKey && !ev.shiftKey && String(ev.key || '').toLowerCase() === 'a') {
            const picker = document.querySelector(`.app[data-unified-page="${st.page}"] .us-agent-picker`)
                || document.querySelector('.us-agent-picker')
            if (picker && picker.offsetParent !== null) {
                ev.preventDefault()
                picker.click()
            }
        }
    })

    // 4. Honor URL ?view= overrides cleanly
    const viewParam = new URLSearchParams(location.search).get('view')
    if (viewParam === 'calendar') st.page = 'calendar'
    else if (viewParam && viewParam.startsWith('customizations')) st.page = 'customize'
    else if (viewParam === 'moments') st.page = 'moments'
    else if (viewParam === 'work' || viewParam === 'chat') st.page = 'work'
    else if (viewParam === 'messages') st.page = 'messages'

    app.setShellPage = setPage
    app.refreshShell = refreshShell
    app.openOwnerProfile = () => openOwnerProfileModal(app)

    // Initial data load & render
    await Promise.all([loadMessagesSummaries(), loadMoments()])
    await setPage(st.page)
    preloadAvatarRuntime().then((rt) => { if (rt) refreshShell() }).catch(() => {})

    // Light background sync while active
    clearInterval(pollTimer)
    pollTimer = setInterval(async () => {
        if (document.hidden || !boundApp) return
        if (st.page === 'messages') {
            await loadActiveThreadDetail()
            if (!document.activeElement || !document.activeElement.closest('.msg-compose, .msg-side-head, .msg-drawer')) {
                renderMessagesPage()
            }
            renderRail()
        } else if (st.page === 'moments') {
            if (!st.momComposeOpen && !st.momCommentPostId) {
                await loadMoments()
                renderMomentsPage()
                renderRail()
            }
        } else {
            renderRail()
        }
    }, 3000)
}
