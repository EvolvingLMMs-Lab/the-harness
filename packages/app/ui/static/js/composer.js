// The composer, after Hermes Desktop's "Chat" and "Choosing a model":
//   - Enter sends, Shift+Enter is a new line, and an input method that is composing keeps its Enter;
//   - an unsent draft is kept per chat (this window's storage, prefs.js);
//   - Up and Down in an empty composer recall the messages sent in this chat;
//   - files dropped anywhere on the chat, pasted images and the + button become attachments
//     of the next message;
//   - the model picker beside the input changes the model the agent uses; signed-in agents,
//     keys and local models are one list. Settings › Model changes the default.
// The conversation with the agent is written in, and the windows of the workspaces, where it is about these; the conversations
// on connected platforms are read.
import { esc, tt } from './i18n.js'
import { get, post, failed, agent } from './api.js'
import { $, ic, toast, said, menu, closeMenu, dialog, closeDialog } from './ui.js'
import { icon } from './icons.js'
import { renderAttachments, attachmentUrl, openAttachmentPreview, isImageAttachment } from './attachments.js'
import { contentOf } from './content.js'
import { perChat } from './prefs.js'
import { recordPromptSent } from './star_prompt.js'
import { label } from './keys.js'
import * as models from './models.js'
import * as onboarding from './onboarding.js'
import * as plugins from './plugins.js'
import { at, isRemote, isWorkspace, nameOf, whereOf } from './workspaces.js'
import * as voice from './voice.js'

const drafts = perChat('draft')
const state = new Map() // "identity/chat" -> {files: [attachment]}
const key = (app) => `${app.identity.id}/${app.chat}`
const of = (app) => { if (!state.has(key(app))) state.set(key(app), { files: [] }); return state.get(key(app)) }

let mountedApp = null
let shown = null // the chat whose draft the textarea holds
let recall = null // browsing sent messages: {at, kept (what was in the composer before)}
let saving = null
let sources = { status: null, models: [], found: null, read: false } // what the model picker lists

export function frameHtml() {
    return `<form class="pg-compose"><div class="pg-atts" hidden></div><div class="pg-ac" hidden role="listbox"></div><div class="pg-voice-bar" hidden></div><textarea rows="1" placeholder="${tt('输入消息，@ 引用文件，/ 调起命令…', 'Message, @ for files, / for actions…')}" aria-label="${tt('消息', 'Message')}"></textarea>
      <div class="pg-tools">${ic('plus', tt('添加文件', 'Attach files'), { act: 'attach' })}<input type="file" multiple hidden tabindex="-1" aria-hidden="true">`
        + `<button type="button" class="pick model" data-act="model-pick" data-tip="${tt('模型', 'Model')}"></button>`
        + `<span class="grow"></span>`
        + `<button type="button" class="voice-btn" data-act="voice-toggle" aria-label="${tt('语音听写', 'Voice dictation')}" data-tip="${tt('语音听写', 'Voice dictation')}" data-keys="${label('mod+shift+d')}" hidden>${icon('mic')}</button>`
        + `<button type="button" class="stop" data-act="turn-stop" aria-label="${tt('停止', 'Stop')}" data-tip="${tt('停止', 'Stop')}" data-keys="Esc" hidden>${icon('stop')}</button>`
        + `<button type="submit" class="send" disabled aria-label="${tt('发送', 'Send')}" data-tip="${tt('发送', 'Send')}" data-keys="${label('enter')}">${icon('send')}</button></div></form>`
}

const area = () => $('.pg-compose textarea')
function inputChanged() {
    const a = area()
    a.style.height = 'auto'
    a.style.height = Math.min(180, a.scrollHeight) + 'px'
    if (mountedApp) drawSend(mountedApp)
}
export function focus() { const a = area(); if (a && !a.disabled) a.focus() }
export function insertText(text) {
    const a = area(); if (!a || a.disabled) return
    const start = a.selectionStart ?? a.value.length, end = a.selectionEnd ?? a.value.length
    const before = a.value.slice(0, start), after = a.value.slice(end)
    const pad = before && !/\s$/.test(before) ? ' ' : ''
    a.value = before + pad + text + after
    const pos = before.length + pad.length + text.length
    inputChanged(); a.focus(); a.setSelectionRange(pos, pos)
}
function setText(text) { const a = area(); a.value = text; inputChanged(); a.setSelectionRange(text.length, text.length) }


// ── @ the files of the folder it works in, and / the commands of this window ──
let ac = { open: false, kind: null, items: [], index: -1, start: 0, end: 0, timer: null, seq: 0 }
const selectable = (it) => !!(it && !it.hint)
const firstSelectable = (items) => items.findIndex(selectable)
function moveAc(app, step) {
    const n = ac.items.length
    if (!n) return
    let idx = ac.index
    for (let tried = 0; tried < n; tried++) {
        idx = idx < 0 ? (step > 0 ? 0 : n - 1) : (idx + step + n) % n
        if (selectable(ac.items[idx])) {
            ac.index = idx
            drawAc(app)
            const active = $('.pg-ac .ac-item.on')
            if (active && active.scrollIntoView) active.scrollIntoView({ block: 'nearest' })
            return
        }
    }
}

// What a slash command does is done here, in this window.
const SLASH = [
    ['stop', 'stop', '停止', 'Stop', 'cancel 停止'],
    ['model', 'model', '模型', 'Model', 'models 模型'],
    ['effort', 'sliders', '思考强度', 'Reasoning effort', 'effort 思考 强度', '[level]'],
    ['workspace', 'folder', '工作区', 'Workspace', 'where 工作区'],
    ['diff', 'changes', '改动', 'Changes', 'diff 改动'],
    ['usage', 'sliders', '用量', 'Usage', 'cost stats 费用'],
    ['status', 'overview', '状态', 'Status', 'status 状态'],
    ['tree', 'branch', '行为树', 'Behavior tree', 'behavior 行为树'],
    ['memory', 'archive', '记忆', 'Memory', 'memory 记忆'],
    ['calendar', 'calendar', '日历', 'Calendar', 'calendar 日历'],
    ['export', 'file', '导出对话', 'Export conversation', 'export markdown 导出'],
    ['copy', 'copy', '复制上一条回复', 'Copy last reply', 'copy 复制'],
    ['rules', 'log', '规则', 'Rules', 'rules 规则'],
    ['skills', 'plugins', '技能', 'Skills', 'skills 技能'],
    ['mcp', 'plugins', 'MCP 服务', 'MCP servers', 'mcp 服务'],
    ['settings', 'settings', '设置', 'Settings', 'config 设置'],
    ['help', 'keyboard', '快捷键', 'Keyboard shortcuts', 'help 帮助'],
].map(([name, glyph, zh, en, keywords, arg_hint]) => ({ name, icon: glyph, description_zh: zh, description_en: en, keywords, arg_hint_zh: arg_hint, arg_hint_en: arg_hint }))

async function runSlashAction(app, name, arg = '') {
    const cmd = String(name || '').toLowerCase()
    const rest = String(arg || '').trim()
    const open = {
        diff: () => app.openPanel('changes'), usage: () => app.openSettings('usage'), status: () => app.showStatus(),
        tree: () => app.openCustomizations('tree'), memory: () => app.openCustomizations('memory'), calendar: () => app.openCalendar(),
        export: () => app.exportChat(), copy: () => app.copyLastReply(), rules: () => app.openSettings('rules'), skills: () => app.openSettings('skills'),
        mcp: () => app.openSettings('mcp'), settings: () => app.openSettings('general'), help: () => app.openHelp(),
        stop: () => stop(app), model: () => pickModel(app), workspace: () => pickWhere(app),
    }[cmd]
    if (open) { open(); return true }
    if (cmd === 'effort') {
        const m = current(app), row = chatRow(app)
        if (!rest || !m || !(m.efforts || []).length) { pickModel(app); return true }
        const wanted = rest.toLowerCase()
        const hit = m.efforts.find((lvl) => lvl.toLowerCase() === wanted) || (wanted === 'default' ? 'default' : null)
        if (!hit) toast(tt(`不支持的思考强度：${rest}`, `Unsupported effort: ${rest}`), { error: true })
        else if (await choose(app, row.model || null, effortChoiceToSend(app, row, m, hit), row.model_options || null)) toast(`${tt('思考强度', 'Effort')}: ${models.effortLabel(hit, m)}`)
        return true
    }
    return plugins.runSlash(cmd, rest)
}

async function tryRunTypedSlash(app, rawText) {
    const trimmed = String(rawText || '').trim()
    const m = trimmed.match(/^\/([A-Za-z0-9][A-Za-z0-9_.:-]*)(?:\s+([\s\S]*))?$/)
    if (!m) return false
    return await runSlashAction(app, m[1], m[2] || '')
}

function slashCommands(app) {
    const known = new Set(SLASH.map((c) => c.name))
    const own = plugins.slashCatalog(app).filter((c) => c && c.name && !known.has(String(c.name).toLowerCase()))
    return [...SLASH, ...own].map((c) => {
        const sub = tt(c.description_zh || c.description_en || '', c.description_en || c.description_zh || '')
        const aliases = Array.isArray(c.aliases) ? c.aliases : []
        return {
            name: c.name,
            aliases,
            label: `/${c.name}`,
            argHint: tt(c.arg_hint_zh || c.arg_hint_en || '', c.arg_hint_en || c.arg_hint_zh || ''),
            sub,
            mono: true,
            icon: c.icon || 'command',
            keys: `${c.name} ${aliases.join(' ')} ${c.keywords || ''} ${sub}`.toLowerCase(),
            insert: `/${c.name} `,
            ...(c.needs_arg ? {} : { run: () => runSlashAction(app, c.name, '') }),
        }
    })
}

function buildSlashMenuItems(app, q) {
    const ql = String(q || '').trim().toLowerCase()
    const all = slashCommands(app)
    if (!ql) return all
    const starts = (c) => [c.name, ...c.aliases].some((name) => name.toLowerCase().startsWith(ql))
    return all.filter((c) => c.keys.includes(ql)).sort((a, b) => Number(starts(b)) - Number(starts(a)))
}

export function closeAc() {
    ac.open = false; ac.items = []; ac.index = -1; ac.seq++
    clearTimeout(ac.timer)
    const box = $('.pg-ac')
    if (box) { box.hidden = true; box.innerHTML = '' }
}

function drawAc(app) {
    const box = $('.pg-ac')
    if (!box) return
    if (!ac.open || !ac.items.length) { box.hidden = true; box.innerHTML = ''; return }
    box.hidden = false
    box.innerHTML = ac.items.map((it, i) => {
        const active = !it.hint && i === ac.index
        const cls = `ac-item${it.mono ? ' mono' : ''}${it.hint ? ' hint' : (active ? ' on' : '')}`
        return `<button type="button" class="${cls}" role="option" aria-selected="${active}" data-ac-i="${i}"${it.hint ? ' disabled' : ''}>`
            + `${icon(it.icon || 'file', 14)}<b>${esc(it.label)}</b>${it.argHint ? `<span class="ac-arg">${esc(it.argHint)}</span>` : ''}${it.sub ? `<small>${esc(it.sub)}</small>` : ''}</button>`
    }).join('')
    box.onmousedown = (e) => {
        const b = e.target.closest('[data-ac-i]')
        if (!b || b.disabled) return
        e.preventDefault()
        applyAc(app, +b.dataset.acI)
    }
}

function applyAc(app, idx, { insertOnly = false } = {}) {
    const item = ac.items[idx]
    if (!selectable(item)) return
    const a = area()
    const start = ac.start, end = ac.end
    closeAc()
    if (item.run && !insertOnly) {
        a.value = ''; inputChanged(); drafts.set(app, '')
        item.run()
        return
    }
    const val = a.value
    const rep = item.insert
    a.value = val.slice(0, start) + rep + val.slice(end)
    const pos = start + rep.length
    drafts.set(app, a.value)
    inputChanged(); a.focus(); a.setSelectionRange(pos, pos)
}

async function loadFiles(app, q, mySeq) {
    const got = await get('/api/app/place_search', { identity: app.identity.id, ...app.chatScope(), q })
    if (mySeq !== ac.seq) return
    ac.items = ((got && got.matches) || []).slice(0, 14).map((m) => ({
        icon: m.dir ? 'folder' : 'file', label: m.path, sub: m.dir ? tt('文件夹', 'Folder') : '', insert: `@file:${m.path} `, mono: true,
    }))
    if (!ac.items.length) ac.items = [{ icon: 'folder', label: got && got.folder ? tt('没有匹配的文件', 'No matching files') : tt('文件夹不可用', 'Folder unavailable'), hint: true }]
    ac.index = firstSelectable(ac.items)
    ac.open = true
    drawAc(app)
}

function updateAc(app) {
    const a = area()
    if (!a || a.disabled) return closeAc()
    const pos = a.selectionStart ?? a.value.length
    const before = a.value.slice(0, pos)
    // Slash commands: single-token /cmd at start of composer
    const sm = before.match(/^\/([^\s]*)$/)
    if (sm && !a.value.slice(pos).trim()) {
        const q = sm[1].toLowerCase()
        ac.seq++
        clearTimeout(ac.timer)
        ac.kind = 'slash'; ac.start = 0; ac.end = pos
        ac.items = buildSlashMenuItems(app, q)
        ac.index = firstSelectable(ac.items)
        ac.open = ac.items.length > 0
        drawAc(app)
        return
    }
    // @: the files of the folder it works in (after a space, CJK or punctuation, not inside an address)
    const am = before.match(/(?:^|[^A-Za-z0-9._%+-])@(?:file:)?([^\s@]*)$/)
    if (am) {
        ac.kind = 'mention'; ac.start = before.lastIndexOf('@'); ac.end = pos
        clearTimeout(ac.timer)
        const mySeq = ++ac.seq
        ac.timer = setTimeout(() => loadFiles(app, am[1], mySeq), 60)
        return
    }
    closeAc()
}

export function mount(app) {
    mountedApp = app
    const a = area(), form = $('.pg-compose')
    a.addEventListener('input', () => {
        inputChanged(); recall = null
        clearTimeout(saving)
        const mine = key(app)
        saving = setTimeout(() => { if (key(app) === mine) drafts.set(app, a.value) }, 250)
        updateAc(app)
    })
    a.addEventListener('compositionend', () => updateAc(app))
    a.addEventListener('click', () => updateAc(app))
    a.addEventListener('keydown', (e) => {
        if (e.isComposing || e.keyCode === 229) return // the input method's own Enter and arrows
        if (ac.open && ac.items.length) {
            if (e.key === 'ArrowDown') { e.preventDefault(); moveAc(app, 1); return }
            if (e.key === 'ArrowUp') { e.preventDefault(); moveAc(app, -1); return }
            if (e.key === 'Tab' || (e.key === 'Enter' && !e.shiftKey)) {
                if (ac.index >= 0 && selectable(ac.items[ac.index])) {
                    e.preventDefault(); applyAc(app, ac.index, { insertOnly: e.key === 'Tab' && ac.kind === 'slash' }); return
                }
                if (e.key === 'Tab') { e.preventDefault(); return }
            }
            if (e.key === 'Escape') { e.preventDefault(); closeAc(); return }
        }
        if (e.key === 'Enter' && !e.shiftKey && !e.ctrlKey && !e.metaKey && !e.altKey) {
            e.preventDefault()
            send(app); return
        }
        if ((e.key === 'ArrowUp' || e.key === 'ArrowDown') && !e.shiftKey && !e.ctrlKey && !e.metaKey && !e.altKey && (recall || !a.value)) {
            if (history(app, e.key === 'ArrowUp' ? -1 : 1)) e.preventDefault()
        }
    })
    a.addEventListener('blur', () => { setTimeout(() => { if (document.activeElement !== a) closeAc() }, 120) })
    a.addEventListener('paste', (e) => {
        const files = [...((e.clipboardData && e.clipboardData.files) || [])]
        if (!files.length) return
        e.preventDefault(); attach(app, files)
    })
    form.addEventListener('submit', (e) => { e.preventDefault(); send(app) })
    const voiceBtn = form.querySelector('.voice-btn')
    if (voiceBtn) {
        const warm = () => voice.warmUp()
        voiceBtn.addEventListener('mouseenter', warm)
        voiceBtn.addEventListener('focus', warm)
    }
    voice.onStateChange((st) => drawVoice(app, st))
    drawVoice(app, voice.snapshot())
    const picker = form.querySelector('input[type=file]')
    picker.addEventListener('change', () => { attach(app, [...picker.files]); picker.value = '' })
    // files dropped anywhere on the chat
    const zone = $('.pg-chatarea')
    let depth = 0
    const carries = (e) => {
        const dt = e && e.dataTransfer
        if (!dt) return false
        if (dt.types && [...dt.types].includes('Files')) return true
        return Boolean(dt.files && dt.files.length > 0)
    }
    zone.addEventListener('dragenter', (e) => { if (!carries(e)) return; e.preventDefault(); depth++; zone.classList.add('dropping') })
    zone.addEventListener('dragover', (e) => { if (carries(e)) { e.preventDefault(); e.dataTransfer.dropEffect = 'copy' } })
    zone.addEventListener('dragleave', (e) => { if (!carries(e)) return; depth = Math.max(0, depth - 1); if (!depth) zone.classList.remove('dropping') })
    zone.addEventListener('drop', (e) => {
        if (!carries(e)) return
        e.preventDefault(); depth = 0; zone.classList.remove('dropping')
        const files = [...((e.dataTransfer && e.dataTransfer.files) || [])]
        if (files.length) attach(app, files)
        focus()
    })
    // Prevent the browser/WebView from navigating to a local file dropped outside the chat area.
    const preventFileNav = (e) => {
        if (!carries(e) || e.defaultPrevented) return
        e.preventDefault()
        if (e.type === 'dragover' && e.dataTransfer) e.dataTransfer.dropEffect = 'none'
    }
    if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
        window.addEventListener('dragover', preventFileNav)
        window.addEventListener('drop', preventFileNav)
    }
}

// The chat that is open changed: its own draft and attachments.
export function show(app) {
    const a = area()
    clearTimeout(saving)
    recall = null
    shown = key(app)
    a.value = drafts.get(app, '')
    inputChanged()
    drawFiles(app)
}
// Before leaving a chat: what is typed is its draft.
export function leave(app) { if (voice.isRecording('composer')) voice.cancel(); closeAc(); clearTimeout(saving); if (shown === key(app)) drafts.set(app, area().value); shown = null }

export function voiceTarget(app) {
    return {
        id: 'composer',
        onInsert: (text) => {
            const a = area()
            if (!a || a.disabled) return
            const { value, cursor } = voice.insertDictationAtSelection(a.value, text, a.selectionStart, a.selectionEnd)
            a.value = value
            inputChanged()
            drafts.set(app, value)
            a.focus()
            try { a.setSelectionRange(cursor, cursor) } catch {}
        },
        onSend: () => send(app),
    }
}

function drawVoice(app, st = voice.snapshot()) {
    const btn = $('.pg-compose .voice-btn')
    const bar = $('.pg-compose .pg-voice-bar')
    const a = area()
    if (btn) {
        const mine = (st.recording || st.stopping) && st.targetId === 'composer'
        btn.hidden = !st.available || !!(a && a.disabled)
        btn.classList.toggle('recording', !!mine)
        btn.disabled = !!st.stopping || !!st.preparing
        const tip = mine ? tt('停止听写', 'Stop dictation') : tt('语音听写', 'Voice dictation')
        btn.dataset.tip = tip
        btn.setAttribute('aria-label', tip)
        btn.setAttribute('aria-pressed', mine ? 'true' : 'false')
        const html = mine ? icon('stop') : icon('mic')
        if (btn._html !== html) { btn.innerHTML = html; btn._html = html }
    }
    if (bar) {
        const html = voice.renderVoiceBarHtml(st, 'composer')
        bar.hidden = !html
        if (html) bar.innerHTML = html
        else if (bar.innerHTML) bar.innerHTML = ''
    }
    if (app && a) drawSend(app)
}

// ── sending ──
const sending = new Set()
function restoreFailedDraft(app, origin, originKey, text) {
    if (!text) return
    if (key(app) === originKey && shown === originKey) {
        clearTimeout(saving)
        const a = area()
        const restored = a.value ? `${text}\n${a.value}` : text
        setText(restored)
        drafts.set(origin, restored)
        return
    }
    const kept = drafts.get(origin, '')
    drafts.set(origin, kept ? `${text}\n${kept}` : text)
}

export async function send(app, given) {
    closeAc()
    if (typeof given !== 'string' && voice.isRecording('composer')) {
        await voice.stop({ andSend: false })
    }
    const a = area(), identity = app.identity.id
    const origin = { identity: { id: identity }, chat: app.chat }
    const originKey = key(origin)
    const mine = of(origin)
    const typed = typeof given !== 'string'
    const text = (typed ? a.value : given).trim()
    const files = typed ? mine.files.slice() : []
    if (sending.has(originKey) || (!text && !files.length)) return
    if (typed && a.disabled) return
    if (typed && shown === null) shown = originKey
    const clear = () => {
        if (key(app) === originKey && shown === originKey) {
            clearTimeout(saving)
            a.value = ''
            inputChanged()
        }
        drafts.set(origin, '')
    }
    if (typed && !files.length && text.startsWith('/') && await tryRunTypedSlash(app, text)) {
        if (a.value.trim() === text) clear()
        return
    }
    // Enter bypasses the submit button. Local actions like /settings still work without a model.
    if (typed && !ready(app)) return
    if (files.some((f) => f.state === 'failed')) return toast(tt('部分附件上传失败，请移除或重试后再发送。', 'An attachment failed to upload. Remove or retry it before sending.'), { error: true })
    if (files.some((f) => f.state === 'uploading')) return toast(tt('附件上传中，请稍候。', 'Attachments are still uploading.'))
    sending.add(originKey)
    const clientId = `p-${crypto.randomUUID()}`
    if (typed) clear()
    if (files.length) {
        mine.files = mine.files.filter((f) => !files.includes(f))
        if (key(app) === originKey) drawFiles(app)
    }
    app.addPending(origin.chat, {
        event: 'user', optimistic: true, clientId, text, time: Date.now() / 1000,
        files: files.map((f) => ({ id: f.id, name: f.name, mime: f.mime || f.type || '', type: f.type || f.mime || '', size: f.size, url: f.url || '', ...(f.previewUrl ? { previewUrl: f.previewUrl } : {}) })),
    })
    let r
    try {
        r = await agent.say(identity, origin.chat, contentOf(text, files), { client_id: clientId })
    } finally {
        sending.delete(originKey)
        if (key(app) === originKey) drawSend(app)
    }
    if (!r.ok) {
        // not sent: the words and the attachments are back in the composer
        if (app.identity.id === identity) app.dropPending(origin.chat, clientId)
        if (files.length) {
            mine.files = [...files, ...mine.files]
            if (key(app) === originKey) drawFiles(app)
        }
        if (typed) restoreFailedDraft(app, origin, originKey, text)
        return said(r, tt('发送失败', 'Failed to send'))
    }
    // app.js revokes a previewUrl once the host's own picture loads.
    if (app.identity.id === identity) app.confirmPending(origin.chat, clientId, { messageId: r.data?.message_id, queuedId: r.data?.queued })
    if (key(app) === originKey) recall = null
    app.kick()
    void recordPromptSent()
}

// Up and Down in an empty composer: the messages sent in this chat, the newest first.
function history(app, step) {
    const sent = []
    for (const r of app.records[app.chat] || []) if (r.event === 'user' && r.text && sent[sent.length - 1] !== r.text) sent.push(r.text)
    if (!recall) {
        if (step > 0 || !sent.length) return false
        recall = { at: sent.length, kept: area().value }
    }
    const at = recall.at + step
    if (at < 0) return true
    if (at >= sent.length) { const kept = recall.kept; recall = null; setText(kept); return true }
    const kept = recall.kept
    setText(sent[at])
    recall = { at, kept } // setText does not fire input, so the browsing goes on
    return true
}

// ── attachments ──
const size = (n) => (n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(0)} KB` : `${(n / 1048576).toFixed(1)} MB`)
function readFileBase64(file) {
    return new Promise((done, fail) => {
        const reader = new FileReader()
        reader.onload = () => done(String(reader.result).split(',')[1] || '')
        reader.onerror = () => fail(reader.error)
        reader.readAsDataURL(file)
    })
}
async function uploadFileToChat(identity, chat, item) {
    let data
    try {
        data = await readFileBase64(item.file)
    } catch (error) {
        return { ok: false, error: tt('无法读取该文件。', 'Could not read this file.'), fix: String((error && error.message) || '') }
    }
    const r = await agent.attach(identity, chat, { name: item.name, type: item.type, data })
    if (r.ok && r.data && r.data.id) {
        item.state = 'done'
        item.id = r.data.id
        item.url = r.data.url || item.url
        item.mime = r.data.mime || item.mime
        return { ok: true, id: item.id }
    }
    return {
        ok: false,
        status: r.status,
        error: r.status === 404
            ? tt('当前后台版本不支持上传附件。', 'This host version does not support attachments.')
            : (r.error || tt('上传失败', 'Upload failed')),
        fix: r.status === 404
            ? tt('请更新 The Harness 后重试，文件未发送。', 'Update The Harness and try again; the file was not sent.')
            : (r.fix || ''),
    }
}
function attach(app, files) {
    if (area().disabled) return
    const mine = of(app)
    for (const file of files) {
        const mime = file.type || 'application/octet-stream'
        const name = file.name || tt('粘贴的图片', 'pasted image')
        const item = { file, name, size: file.size, type: mime, mime, state: 'uploading', id: null, url: null,
            previewUrl: isImageAttachment({ name, mime }) && typeof URL !== 'undefined' && typeof URL.createObjectURL === 'function' ? URL.createObjectURL(file) : null }
        mine.files.push(item)
        upload(app, item)
    }
    drawFiles(app)
}
async function upload(app, item) {
    const identity = app.identity.id, chat = app.chat, where = key(app)
    item.state = 'uploading'; item.problem = null
    const res = await uploadFileToChat(identity, chat, item)
    if (!res.ok) {
        item.state = 'failed'
        item.problem = { error: res.error, fix: res.fix }
    }
    if (key(app) === where) drawFiles(app)
}
function drawFiles(app) {
    const box = $('.pg-atts'), files = of(app).files
    box.hidden = !files.length
    box.innerHTML = renderAttachments(files, 'composer', { identity: app.identity.id, chat: at(app.chat).chat })
    drawSend(app)
}
export function attachRemove(app, index) {
    const files = of(app).files, [gone] = files.splice(index, 1)
    if (gone && gone.previewUrl) URL.revokeObjectURL(gone.previewUrl)
    drawFiles(app); focus()
}
export function attachRetry(app, index) { const item = of(app).files[index]; if (!item) return null; const going = upload(app, item); drawFiles(app); return going }
export function attachPreview(app, index) {
    const files = of(app).files
    if (!files.length) return
    const ctx = { identity: app.identity.id, chat: at(app.chat).chat }
    const items = files.map((f) => ({
        name: f.name || tt('文件', 'file'),
        size: f.size,
        mime: f.mime || f.type || '',
        url: attachmentUrl(f, ctx),
        file: f.file || null,
    }))
    openAttachmentPreview(items, Number(index || 0))
}
export function attachPick() { $('.pg-compose input[type=file]').click() }

// Stop what goes on for this conversation (the button, or Esc). The button says so at once.
export function stopButtonState(app) {
    if (!app || !app.busy(app.chat)) return 'hidden'
    return app.isStopping(app.chat) ? 'stopping' : 'ready'
}

export async function stop(app) {
    const chat = app.chat
    if (stopButtonState(app) !== 'ready') return app.busy(chat)
    app.setStopping(chat, true)
    app.drawChat()
    const r = await agent.stop(app.identity.id, chat)
    if (!r.ok || !r.data?.stopped) {
        app.setStopping(chat, false)
        app.drawChat()
        if (!r.ok) said(r, tt('停止失败', 'Failed to stop'))
        else toast(tt('当前没有运行中的任务。', 'No task is currently running.'))
    }
    app.kick()
    return true
}

// ── the model the agent uses ──
// What can be the model: the model in use and the model list, and (found: true) what the host
// finds on this computer, which takes it a moment (it looks for agents signed in here).
export function hasSources() { return Boolean(sources.read) }
export async function loadSources({ found = false } = {}) {
    const [status, list, here] = await Promise.all([get('/api/app'), get('/api/app/models'), found || !sources.found ? get('/api/app/found') : null])
    sources = { status: status || sources.status, models: list ? list.models || [] : sources.models, found: here || sources.found, read: sources.read || !!list }
    return !!list
}
const chatRow = (app) => app.row('main')
const entry = (id) => sources.models.find((m) => m.id === id)
const identityModelId = (app) => (app && app.identity && app.identity.model) || ''
const defaultEntry = (app) => models.resolveDefaultEntry(sources.models, sources.status, identityModelId(app))
// A model by its own name; its source is said beside it, never in its place (models.js).
const shownName = (m) => models.modelLabel(m)
const ready = (app, model = current(app)) => {
    if (!sources.read) return true
    if (!model || model.enabled === false) return false
    const llm = (sources.status || {}).llm
    // The host reports readiness of its global model, not a different chat or identity override.
    return !llm || llm.ready !== false || !!(model.id && model.id !== llm.id)
}
const current = (app) => models.resolveChatModel(sources.models, sources.status, {
    chatModel: chatRow(app).model || '',
    identityModel: identityModelId(app),
})

const identityEffort = (app) => (app && app.identity && app.identity.effort) || ''
const identityModelOptions = (app) => (app && app.identity && app.identity.model_options) || null
const globalLlmStatus = () => (sources.status || {}).llm || {}

const effectiveEffortVal = (app, row, m) => {
    const def = defaultEntry(app)
    return models.resolveEffectiveEffort({
        modelEntry: m,
        chatModel: (row && row.model) || '',
        chatEffort: (row && row.effort) || '',
        defaultEntryId: (def && def.id) || '',
        identityEffort: identityEffort(app),
        globalEffort: globalLlmStatus().effort || '',
    })
}
const effortChoiceToSend = (app, row, m, lvl) => {
    if (lvl !== 'default') return lvl
    const def = defaultEntry(app)
    const chatSwitched = !!(row && row.model && def && def.id && row.model !== def.id)
    if (chatSwitched) return null
    const inherited = models.resolveEffectiveEffort({
        modelEntry: m,
        chatModel: (row && row.model) || '',
        chatEffort: '',
        defaultEntryId: (def && def.id) || '',
        identityEffort: identityEffort(app),
        globalEffort: globalLlmStatus().effort || '',
    })
    const efforts = Array.isArray(m && m.efforts) ? m.efforts : []
    const modelDefault = (m && m.effort_default && efforts.includes(m.effort_default)) ? m.effort_default : 'default'
    return inherited && inherited !== modelDefault ? 'default' : null
}

// Model picker aligned with Cursor / Zed ACP / OpenCode / T3 — delegates directly to
// the shared SSOT `models.openModelConfigPopover()` also used by Settings › Models & Profile.
export async function pickModel(app, anchor) {
    if (!sources.models.length && !ready(app)) return onboarding.modelDialog(app, { setDefault: true, after: () => app.refresh() })
    const btn = anchor && document.contains(anchor) ? anchor : $('.pick.model')
    if (sources.read) loadSources({ found: true })
    else if (!(await loadSources({ found: true }))) return said(failed.get('/api/app/models'), tt('无法加载模型列表', 'Failed to load models'))
    const getState = () => {
        const row = chatRow(app), m = current(app), base = defaultEntry(app)
        return {
            modelEntry: m,
            selectedId: (m && m.id) || '',
            defaultId: (base && base.id) || '',
            modelsList: sources.models,
            effort: m ? effectiveEffortVal(app, row, m) : '',
            modelOptions: m ? models.resolveEffectiveModelOptions({
                modelEntry: m,
                chatModel: (row && row.model) || '',
                defaultEntryId: (base && base.id) || '',
                chatOptions: (row && row.model_options) || null,
                identityModel: identityModelId(app),
                identityOptions: identityModelOptions(app),
                globalOptions: globalLlmStatus().model_options || null,
            }) : {},
        }
    }
    return models.openModelConfigPopover(btn, {
        getState,
        side: 'top',
        align: 'start',
        onCatalogModels: (allModels) => { sources.models = allModels },
        onAddProvider: () => { closeMenu(); onboarding.modelDialog(app, { after: () => app.refresh() }) },
        onManage: () => app.openSettings('model'),
        onSelectModel: async (m, allModels) => {
            if (Array.isArray(allModels)) sources.models = allModels
            if (!m) return
            const base = defaultEntry(app)
            await choose(app, base && m.id === base.id ? null : m.id)
        },
        onSelectEffort: async (lvl) => {
            const row = chatRow(app), m = current(app)
            await choose(app, row.model || null, effortChoiceToSend(app, row, m, lvl), row.model_options || null)
        },
        onSelectOption: async (optId, optVal) => {
            const row = chatRow(app)
            const nextOpts = { ...(row.model_options || {}), [optId]: optVal }
            await choose(app, row.model || null, row.effort || null, nextOpts)
        },
    })
}

// Whether the agent uses it now.
async function choose(app, id, effort, modelOptions) {
    const row = chatRow(app)
    const same = (row.model || null) === (id || null)
    if (same && effort === undefined && modelOptions === undefined) return false
    // effort and model_options belong to the chosen model: switching models starts from the new model's defaults
    const next = entry(id) || defaultEntry(app) || {}
    const level = effort !== undefined ? effort : same ? row.effort : null
    const rawOpts = modelOptions !== undefined ? modelOptions : same ? (row.model_options || null) : null
    const cleanOpts = {}
    if (rawOpts && typeof rawOpts === 'object') {
        const declared = new Map(((next.options) || []).map((o) => [o.id, o]))
        for (const [k, v] of Object.entries(rawOpts)) {
            if (!v || v === 'default') continue
            const opt = declared.get(k)
            if (!declared.size || (opt && (opt.options || []).some((ch) => ch.value === v))) cleanOpts[k] = v
        }
    }
    const r = await agent.setModel(app.identity.id, {
        model: id || null,
        effort: level === 'default' ? 'default' : (level && (next.efforts || []).includes(level) ? level : null),
        model_options: Object.keys(cleanOpts).length ? cleanOpts : null,
    })
    if (!r.ok) { said(r, tt('切换模型失败', 'Failed to switch model')); return false }
    if (Array.isArray(r.data?.chats)) app.chats = r.data.chats
    draw(app); app.kick()
    if (!same) toast(tt(`已切换至 ${shownName(next)}（${models.sourceLabel(next)}）`, `Switched to ${shownName(next)} (${models.sourceLabel(next)})`))
    return true
}
// A model kept before its source was asked what it has (missing efforts/options or legacy Cursor bracket ID):
// the source is asked once, behind the page, and the entry gets its full ACP configOptions.
const told = new Set()
async function describe(app, m) {
    if (!m || !m.id || told.has(m.id)) return
    const isLegacyBracket = /\[[^\[\]]*=[^\[\]]*\]$/.test(String(m.model || ''))
    const needsAgentRefresh = models.isAgent(m) && (!(m.options || []).length || !(m.efforts || []).length || isLegacyBracket)
    if (!needsAgentRefresh && (m.efforts || []).length) return
    told.add(m.id)
    const r = await post('/api/app/models', { action: 'describe', id: m.id })
    if (!r.ok || !r.data || !Array.isArray(r.data.models)) { told.delete(m.id); return }
    const changed = JSON.stringify(r.data.models) !== JSON.stringify(sources.models)
    if (changed) sources.models = r.data.models
    const mig = r.data.migrated
    if (mig && mig.from && mig.to) {
        const row = chatRow(app)
        if (row && row.model === mig.from) {
            const up = await agent.setModel(app.identity.id, { model: mig.to, effort: row.effort || null, model_options: row.model_options || null })
            if (up.ok && Array.isArray(up.data?.chats)) app.chats = up.data.chats
        }
    }
    if (changed || mig) {
        draw(app)
        models.refreshModelConfigPopover()
    }
}

// ── the workspaces ──
export function pickWhere(app, anchor) {
    const home = app.life.workspace
    menu(anchor && document.contains(anchor) ? anchor : $('.pick.where'), [
        { head: tt('工作区', 'Workspace') },
        { label: tt('个人空间', 'Personal space'), sub: home ? home.path || '' : '', checked: !isWorkspace(app.chat), run: () => app.openChat('main') },
        ...app.workspaces.map((w) => ({ label: w.title, sub: whereOf(w), icon: isRemote(w) ? 'server' : 'folder', checked: app.chat === w.workspace,
            run: () => app.openChat(w.workspace) })),
        { label: tt('打开文件夹…', 'Open folder…'), icon: 'folderPlus', run: () => openFolder(app) },
        { label: tt('连接 SSH…', 'Connect SSH…'), icon: 'server', run: () => openSsh(app) },
    ], { side: 'top', align: 'start', label: tt('工作区', 'Workspace'), filter: app.workspaces.length > 8 ? tt('搜索工作区', 'Find workspace') : '' })
}

// What became of connecting or disconnecting one: while the agent is stopped it is done when that goes on.
async function changed(app, r, held) {
    if (!r.data.workspace) toast(held)
    await app.refresh()
}
// Connects a place for an identity, and opens the window of its workspace unless `onOpened` says what to do then. The answer of the host.
async function connect(app, place, { identity = app.identity.id, onOpened = (path) => app.openChat(path) } = {}) {
    const r = await agent.connect(identity, place)
    if (!r.ok) return r
    closeDialog()
    await changed(app, r, tt('恢复运行后连接', 'Connects on resume'))
    if (r.data.workspace) onOpened(r.data.workspace.workspace)
    return r
}
export async function reconnect(app, workspace, options = {}) {
    if (!workspace) return
    const { folder, ssh } = workspace.place
    const r = await connect(app, folder ? { folder } : { ssh: { host: ssh.target, port: ssh.port, folder: ssh.folder } }, { onOpened: () => {}, ...options })
    if (!r.ok) said(r)
}
export async function disconnect(app, workspace, { identity = app.identity.id } = {}) {
    const r = await agent.disconnect(identity, workspace.workspace)
    if (!r.ok) return said(r)
    await changed(app, r, tt('恢复运行后断开', 'Disconnects on resume'))
}
const failure = (r) => `<span class="c-failed">✕ ${esc(r.error)}</span>${r.fix ? `<small class="fix">${esc(r.fix)}</small>` : ''}`

// `host`, `port` and `path`: where it starts, else with the choice of a host. `identity` and `onOpened` are as `connect` takes them.
export async function openSsh(app, { host: initialHost = '', port: initialPort = null, path: initialPath = '', ...options } = {}) {
    const got = (await get('/api/app/ssh_hosts')) || {}
    const hosts = Array.isArray(got.hosts) ? got.hosts : []
    const targetOf = (h) => {
        const base = [h.user ? `${h.user}@` : '', h.hostname || h.host, h.port ? `:${h.port}` : ''].join('')
        return h.proxy_jump ? `${base} via ${h.proxy_jump}` : base
    }
    const d = dialog(`<div class="ssh-dlg-head"><h5>${tt('连接 SSH 主机', 'Connect to Host')}</h5>${ic('close', tt('关闭', 'Close'), { act: 'ssh-close', cls: 'ssh-x' })}</div><div data-ssh-body></div>`)
    const bodyEl = d.querySelector('[data-ssh-body]')
    const closeBtn = d.querySelector('.ssh-x')
    if (closeBtn) closeBtn.onclick = closeDialog

    const parseHostInput = (raw, explicitPort) => {
        let host = String(raw || '').trim()
        let port = explicitPort || null
        const v6 = host.match(/^\[([^\]]+)\]:(\d{1,5})$/)
        if (v6) { host = v6[1]; port = Number(v6[2]) }
        else if (host.includes(':') && host.indexOf(':') === host.lastIndexOf(':')) {
            const [h, p] = host.split(':')
            if (/^\d{1,5}$/.test(p)) { host = h.trim(); port = Number(p) }
        }
        return { host, port }
    }

    const finishOpenFolder = async (spec, remoteDir, resEl, btnEl) => {
        if (btnEl) btnEl.disabled = true
        if (resEl) resEl.innerHTML = `<span class="spin"></span>${tt('正在连接…', 'Connecting…')}`
        const r = await connect(app, { ssh: { host: spec.target || spec.host, folder: remoteDir || '~', ...(spec.port ? { port: spec.port } : {}) } }, options)
        if (r.ok) return
        if (btnEl) btnEl.disabled = false
        if (resEl) resEl.innerHTML = failure(r)
    }

    // Step 2 (Cursor Remote-SSH "Open Folder"): browse arbitrary remote paths (/pfs/..., ~, /, symlinks)
    const renderFolderStep = (probeData) => {
        const spec = probeData.spec || {}
        const target = spec.target || spec.host || ''
        const port = spec.port || null
        const home = probeData.home || '~'
        const recent = Array.isArray(probeData.recent_folders) ? probeData.recent_folders : []
        const sysMeta = [probeData.os, probeData.arch].filter(Boolean).join(' · ')
        const titleEl = d.querySelector('.ssh-dlg-head h5')
        if (titleEl) titleEl.textContent = `${tt('打开远程目录', 'Open Remote Folder')} · ${target}`

        bodyEl.innerHTML = `<div class="ssh-sub-row">
  <span class="ssh-meta">${esc(sysMeta || target)}</span>
  <button type="button" class="btn quiet" data-ssh-change>${tt('切换主机', 'Change host')}</button>
</div>
<div class="ssh-nav">
  <input class="field ssh-dir-input" data-ssh-dir spellcheck="false" value="${esc(initialPath || home)}" placeholder="/path/to/folder">
  <button type="button" class="btn quiet" data-ssh-go>${tt('前往', 'Go')}</button>
  <button type="button" class="btn quiet" data-ssh-hidden aria-pressed="false" title="${tt('显示隐藏目录', 'Show hidden folders')}">.*</button>
</div>
<div class="ssh-crumbs" data-ssh-crumbs></div>
${recent.length ? `<div class="ssh-recent" data-ssh-recent>${recent.map((p) => `<button type="button" class="ssh-crumb" data-jump="${esc(p)}" title="${esc(p)}">${esc(p.split('/').filter(Boolean).pop() || p)}</button>`).join('')}</div>` : ''}
<div class="ssh-list" role="listbox" aria-label="${tt('远程目录', 'Remote folders')}" data-ssh-dirs></div>
<div class="row ssh-foot">
  <span class="res" role="status"></span>
  <button type="button" class="btn quiet" data-ssh-cancel>${tt('取消', 'Cancel')}</button>
  <button type="button" class="btn" data-ssh-open data-default>${tt('打开此目录', 'Open Folder')}</button>
</div>`

        const dirInput = bodyEl.querySelector('[data-ssh-dir]')
        const crumbsEl = bodyEl.querySelector('[data-ssh-crumbs]')
        const dirsEl = bodyEl.querySelector('[data-ssh-dirs]')
        const resEl = bodyEl.querySelector('.res')
        const openBtn = bodyEl.querySelector('[data-ssh-open]')
        const hiddenBtn = bodyEl.querySelector('[data-ssh-hidden]')
        let currentPath = initialPath || home
        let selectedPath = ''
        let showHidden = false
        let reqSeq = 0

        const renderCrumbs = (absPath) => {
            const posix = String(absPath || '/').replace(/\\/g, '/')
            const norm = posix.replace(/\/+$/, '') || '/'
            const isWin = /^[A-Za-z]:/.test(norm)
            const segs = norm === '/' ? [] : norm.split('/').filter(Boolean)
            const homeNorm = String(home || '~').replace(/\\/g, '/').replace(/\/+$/, '')
            const parts = [
                `<button type="button" class="ssh-crumb${norm === homeNorm ? ' on' : ''}" data-crumb="${esc(home)}">~</button>`,
                ...(isWin ? [] : [`<button type="button" class="ssh-crumb${norm === '/' ? ' on' : ''}" data-crumb="/">/</button>`]),
            ]
            let acc = ''
            for (let i = 0; i < segs.length; i++) {
                const s = segs[i]
                acc = isWin ? (i === 0 ? `${s}/` : `${acc.replace(/\/$/, '')}/${s}`) : `${acc}/${s}`
                const cmp = acc.replace(/\/+$/, '')
                parts.push(`<button type="button" class="ssh-crumb${cmp === norm ? ' on' : ''}" data-crumb="${esc(acc)}">${esc(s)}</button>`)
            }
            crumbsEl.innerHTML = parts.join('')
            crumbsEl.querySelectorAll('[data-crumb]').forEach((b) => {
                b.onclick = () => loadDir(b.dataset.crumb)
            })
        }

        const loadDir = async (targetPath) => {
            const mySeq = ++reqSeq
            selectedPath = ''
            resEl.innerHTML = ''
            dirsEl.innerHTML = `<div class="ssh-empty"><span class="spin"></span>${tt('正在读取远程目录…', 'Loading…')}</div>`
            const r = await post('/api/app/ssh_browse', {
                host: target,
                ...(port ? { port } : {}),
                path: targetPath || '~',
                hidden: showHidden,
            })
            if (mySeq !== reqSeq) return
            if (!r.ok || !r.data) {
                dirsEl.innerHTML = `<div class="ssh-empty c-failed">✕ ${esc(r.error || tt('无法读取目录', 'Cannot read folder'))}</div>`
                return
            }
            currentPath = r.data.path || targetPath
            dirInput.value = currentPath
            renderCrumbs(currentPath)
            const folders = Array.isArray(r.data.folders) ? r.data.folders : []
            const rows = []
            if (r.data.parent) {
                rows.push(`<button type="button" class="ssh-row" data-up="${esc(r.data.parent)}">${icon('left', 14)}<span class="ssh-alias">..</span></button>`)
            }
            for (const f of folders) {
                const badges = [
                    f.symlink ? `<span class="ssh-badge link">→</span>` : '',
                    f.git ? `<span class="ssh-badge git">git</span>` : '',
                ].join('')
                rows.push(`<button type="button" class="ssh-row" role="option" aria-selected="false" data-dir="${esc(f.path)}">${icon('folder', 14)}<span class="ssh-alias">${esc(f.name)}</span>${badges}</button>`)
            }
            dirsEl.innerHTML = rows.length ? rows.join('') : `<div class="ssh-empty">${tt('此目录下没有子文件夹', 'No subfolders')}</div>`
            const upBtn = dirsEl.querySelector('[data-up]')
            if (upBtn) upBtn.onclick = () => loadDir(upBtn.dataset.up)
            dirsEl.querySelectorAll('[data-dir]').forEach((b) => {
                b.onclick = () => {
                    selectedPath = b.dataset.dir
                    dirInput.value = selectedPath
                    dirsEl.querySelectorAll('[data-dir]').forEach((x) => {
                        const on = x === b
                        x.classList.toggle('on', on)
                        x.setAttribute('aria-selected', String(on))
                    })
                }
                b.ondblclick = () => loadDir(b.dataset.dir)
            })
        }

        bodyEl.querySelector('[data-ssh-change]').onclick = () => renderHostStep(target)
        bodyEl.querySelector('[data-ssh-cancel]').onclick = closeDialog
        bodyEl.querySelector('[data-ssh-go]').onclick = () => loadDir(dirInput.value.trim() || '~')
        dirInput.onkeydown = (e) => {
            if (e.key === 'Enter') { e.preventDefault(); loadDir(dirInput.value.trim() || '~') }
        }
        hiddenBtn.onclick = () => {
            showHidden = !showHidden
            hiddenBtn.setAttribute('aria-pressed', String(showHidden))
            hiddenBtn.classList.toggle('on', showHidden)
            loadDir(currentPath)
        }
        bodyEl.querySelectorAll('[data-jump]').forEach((b) => { b.onclick = () => loadDir(b.dataset.jump) })
        openBtn.onclick = () => finishOpenFolder(spec, dirInput.value.trim() || selectedPath || currentPath, resEl, openBtn)
        loadDir(currentPath)
        dirInput.focus()
    }

    // Step 1 (Cursor Remote-SSH "Connect to Host"): pick ~/.ssh/config host or enter user@host[:port], probe connectivity first
    const renderHostStep = (prefill = '') => {
        const titleEl = d.querySelector('.ssh-dlg-head h5')
        if (titleEl) titleEl.textContent = tt('连接 SSH 主机', 'Connect to Host')
        bodyEl.innerHTML = `<div class="ssh-top-row">
  <input class="field ssh-input" data-ssh-host autofocus spellcheck="false" value="${esc(prefill)}" placeholder="user@host[:port]">
  <button type="button" class="btn ssh-connect" data-default>${tt('连接', 'Connect')}</button>
</div>
${hosts.length ? `<div class="ssh-list-head"><span>SSH Config</span><small data-ssh-count>${hosts.length}</small></div>
<div class="ssh-list" role="listbox" aria-label="SSH Config" data-ssh-list></div>` : `<div class="ssh-empty">${tt('~/.ssh/config 中无主机', 'No hosts in ~/.ssh/config')}</div>`}
<div class="row ssh-foot"><span class="res" role="status"></span></div>`

        const hostEl = bodyEl.querySelector('[data-ssh-host]')
        const listEl = bodyEl.querySelector('[data-ssh-list]')
        const countEl = bodyEl.querySelector('[data-ssh-count]')
        const res = bodyEl.querySelector('.res')
        const ok = bodyEl.querySelector('[data-default]')
        let activeIdx = -1
        let filtered = hosts.slice()

        const renderList = () => {
            if (!listEl) return
            const q = hostEl.value.trim().toLowerCase()
            filtered = q ? hosts.filter((h) => `${h.host} ${h.hostname || ''} ${h.user || ''} ${h.proxy_jump || ''}`.toLowerCase().includes(q)) : hosts.slice()
            if (countEl) countEl.textContent = String(filtered.length)
            if (!filtered.length) {
                listEl.innerHTML = `<div class="ssh-empty">${esc(tt('无匹配主机', 'No matching host'))}</div>`
                activeIdx = -1
                return
            }
            if (activeIdx >= filtered.length) activeIdx = 0
            listEl.innerHTML = filtered.map((h, i) => {
                const tgt = targetOf(h)
                const sub = tgt && tgt !== h.host ? `<span class="ssh-target">${esc(tgt)}</span>` : ''
                return `<button type="button" class="ssh-row${i === activeIdx ? ' on' : ''}" role="option" aria-selected="${i === activeIdx}" data-ssh-i="${i}">${icon('terminal', 15)}<span class="ssh-alias">${esc(h.host)}</span>${sub}</button>`
            }).join('')
            listEl.querySelectorAll('[data-ssh-i]').forEach((b) => {
                b.onclick = () => {
                    const idx = +b.dataset.sshI
                    const h = filtered[idx]
                    if (!h) return
                    activeIdx = idx
                    hostEl.value = h.host
                    listEl.querySelectorAll('[data-ssh-i]').forEach((x) => x.classList.toggle('on', x === b))
                    hostEl.focus()
                }
                b.ondblclick = () => {
                    const h = filtered[+b.dataset.sshI]
                    if (!h) return
                    hostEl.value = h.host
                    probeAndAdvance()
                }
            })
        }

        const probeAndAdvance = async (fresh = false) => {
            const parsed = parseHostInput(hostEl.value, initialHost && hostEl.value.trim() === initialHost ? initialPort : null)
            if (!parsed.host) {
                res.innerHTML = `<span class="c-failed">✕ ${tt('请输入 SSH 主机地址或别名', 'Enter an SSH host or alias')}</span>`
                hostEl.focus()
                return
            }
            ok.disabled = true
            res.innerHTML = `<span class="spin"></span>${tt('正在连接主机…', 'Connecting…')}`
            const r = await post('/api/app/ssh_probe', {
                host: parsed.host,
                ...(parsed.port ? { port: parsed.port } : {}),
                ...(fresh ? { fresh: true } : {}),
                identity: options.identity || app.identity.id,
            })
            ok.disabled = false
            if (r.ok && r.data && r.data.ok) {
                renderFolderStep(r.data)
                return
            }
            const needsTermAuth = r.code === 'host_key_unknown' || r.code === 'auth_required'
            res.innerHTML = `<span class="c-failed">✕ ${esc(r.error || tt('连接失败', 'Connection failed'))}</span>`
                + (r.fix ? `<small class="fix">${esc(r.fix)}</small>` : '')
                + (needsTermAuth ? `<div class="ssh-auth-acts"><button type="button" class="btn quiet" data-ssh-auth>${tt('在终端中认证', 'Authenticate in Terminal')}</button><button type="button" class="btn quiet" data-ssh-retry>${tt('重试', 'Retry')}</button></div>` : '')
            const authBtn = res.querySelector('[data-ssh-auth]')
            if (authBtn) authBtn.onclick = () => {
                if (app.openSshAuthTerminal) app.openSshAuthTerminal({ host: parsed.host, target: parsed.host, port: parsed.port })
            }
            const retryBtn = res.querySelector('[data-ssh-retry]')
            if (retryBtn) retryBtn.onclick = () => probeAndAdvance(true)
        }

        hostEl.oninput = () => { activeIdx = -1; renderList() }
        hostEl.onkeydown = (e) => {
            if (e.key === 'ArrowDown' && filtered.length) {
                e.preventDefault()
                activeIdx = (activeIdx + 1) % filtered.length
                hostEl.value = filtered[activeIdx].host
                renderList()
                const el = listEl && listEl.querySelector(`[data-ssh-i="${activeIdx}"]`)
                if (el) el.scrollIntoView({ block: 'nearest' })
            } else if (e.key === 'ArrowUp' && filtered.length) {
                e.preventDefault()
                activeIdx = (activeIdx - 1 + filtered.length) % filtered.length
                hostEl.value = filtered[activeIdx].host
                renderList()
                const el = listEl && listEl.querySelector(`[data-ssh-i="${activeIdx}"]`)
                if (el) el.scrollIntoView({ block: 'nearest' })
            } else if (e.key === 'Enter') {
                e.preventDefault(); probeAndAdvance()
            }
        }
        ok.onclick = () => probeAndAdvance()
        renderList()
        hostEl.focus()
        if (initialHost && prefill === initialHost) probeAndAdvance()
    }

    renderHostStep(initialHost)
}
// "Open folder": tries the native OS folder dialog first when available; falls back to the
// built-in folder browser (for remote browsers, headless sessions, or Linux without zenity).
export async function openFolder(app, options = {}) {
    const now = app.workspace()
    const initial = now && now.place.folder ? now.place.folder.replace(/[\\/][^\\/]+[\\/]?$/, '') : ''
    if (!window.__HARNESS_NO_NATIVE_DIALOG && !navigator.webdriver) {
        const picked = await post('/api/app/pick_folder', initial ? { initial } : {})
        if (picked.ok && picked.data && picked.data.supported) {
            if (picked.data.cancelled || !picked.data.path) return
            const r = await connect(app, { folder: picked.data.path }, options)
            if (!r.ok) said(r)
            return
        }
    }
    const d = dialog(`<h5>${tt('打开文件夹', 'Open folder')}</h5>
<label><span>${tt('路径', 'Path')}</span><input class="field" data-path spellcheck="false" autocomplete="off" aria-label="${tt('文件夹路径', 'Folder path')}"></label>
<div class="picks folders" data-list role="listbox" aria-label="${tt('子文件夹', 'Subfolders')}"></div>

<div class="row"><span class="res" role="status"></span><button type="button" class="btn quiet" data-no>${tt('取消', 'Cancel')}</button><button type="button" class="btn" data-default>${tt('打开此文件夹', 'Open folder')}</button></div>`)
    const path = d.querySelector('[data-path]'), list = d.querySelector('[data-list]'), res = d.querySelector('.res'), ok = d.querySelector('[data-default]')
    d.querySelector('[data-no]').onclick = closeDialog
    let showSeq = 0
    const show = async (where) => {
        const mine = ++showSeq
        const got = await get('/api/app/folders', where ? { path: where } : {})
        if (!d.isConnected || mine !== showSeq) return
        if (!got) { const why = failed.get('/api/app/folders') || {}; res.innerHTML = `<span class="c-failed">✕ ${esc(why.error || tt('无法读取该文件夹', 'Could not read folder'))}</span>${why.fix ? `<small class="fix">${esc(why.fix)}</small>` : ''}`; return }
        res.innerHTML = ''
        path.value = got.path
        const rows = [...(got.parent ? [{ name: '..', path: got.parent, up: true }] : (got.roots || []).filter((r) => r !== got.path).map((r) => ({ name: r, path: r, up: true }))), ...got.folders]
        list.innerHTML = rows.map((f) => `<button type="button" class="opt" role="option" data-go="${esc(f.path)}">${icon(f.up ? 'up' : 'folder', 14)}<b>${esc(f.up && f.name === '..' ? tt('上一级', 'Up one level') : f.name)}</b>${f.git ? `<em>git</em>` : ''}</button>`).join('') || `<p class="note">${tt('暂无子文件夹', 'No subfolders')}</p>`
        list.scrollTop = 0
        ok.textContent = got.git ? tt('打开此文件夹（Git 仓库）', 'Open folder (Git repository)') : tt('打开此文件夹', 'Open folder')
    }
    list.onclick = (e) => { const b = e.target.closest('[data-go]'); if (b) show(b.dataset.go) }
    list.onkeydown = (e) => {
        const all = [...list.querySelectorAll('[data-go]')], i = all.indexOf(document.activeElement)
        if (e.key === 'ArrowDown' && all[i + 1]) { e.preventDefault(); all[i + 1].focus() }
        else if (e.key === 'ArrowUp') { e.preventDefault(); (all[i - 1] || path).focus() }
    }
    path.onkeydown = (e) => {
        if (e.key === 'Enter') { e.preventDefault(); e.stopPropagation(); show(path.value.trim()) }
        else if (e.key === 'ArrowDown' && list.querySelector('[data-go]')) { e.preventDefault(); list.querySelector('[data-go]').focus() }
    }
    ok.onclick = async () => {
        ok.disabled = true
        res.innerHTML = `<span class="spin"></span>${tt('正在连接…', 'Connecting…')}`
        const r = await connect(app, { folder: path.value.trim() }, options)
        if (!r.ok) { ok.disabled = false; res.innerHTML = failure(r) }
    }
    // it opens beside the workspace whose window is open, else in the home folder
    await show(initial)
    path.focus(); path.select()
}

// ── what the composer shows of the chat's state ──
function drawSend(app, usable = ready(app)) {
    const a = area(), button = $('.pg-compose .send'), files = of(app).files
    const dictating = voice.isRecording('composer')
    button.disabled = a.disabled || sending.has(key(app)) || !usable || (!a.value.trim() && !files.length && !dictating)
        || files.some((f) => f.state === 'uploading' || f.state === 'failed')
}

export function draw(app) {
    const row = chatRow(app), a = area()
    if (!a) return
    const own = app.chat === 'main' || isWorkspace(app.chat)
    $('.pg-compose').classList.toggle('is-read-only', !own)
    const where = $('.pick.where'), workspace = app.workspace(), home = app.life.workspace
    where.hidden = !own
    const html = `${icon(isRemote(workspace) ? 'server' : 'folder', 13)}<span>${esc(workspace ? workspace.title : isWorkspace(app.chat) ? nameOf(app.chat) : tt('个人空间', 'Personal space'))}</span>`
    if (where._html !== html) { where.innerHTML = html; where._html = html }
    where.classList.toggle('own', isWorkspace(app.chat))
    where.dataset.tip = whereOf(workspace) || (home && !isWorkspace(app.chat) ? home.path : tt('工作区', 'Workspace'))
    a.disabled = !own
    a.placeholder = own ? tt('输入消息，@ 引用文件，/ 调起命令…', 'Message, @ for files, / for actions…') : tt('只读', 'Read-only')
    const stopBtn = $('.pg-compose .stop'), phase = stopButtonState(app)
    stopBtn.hidden = phase === 'hidden'
    stopBtn.classList.toggle('is-stopping', phase === 'stopping')
    stopBtn.disabled = phase === 'stopping'
    if (stopBtn._phase !== phase) {
        stopBtn._phase = phase
        stopBtn.innerHTML = phase === 'stopping' ? '<span class="spin" aria-hidden="true"></span>' : icon('stop')
        stopBtn.dataset.tip = phase === 'stopping' ? tt('正在停止…', 'Stopping…') : tt('停止', 'Stop')
        stopBtn.setAttribute('aria-label', stopBtn.dataset.tip)
        stopBtn.dataset.keys = phase === 'stopping' ? '' : 'Esc'
    }
    // until the models were read once, nothing is said about them (a host that does not answer is not "no model")
    const model = $('.pick.model'), m = current(app), usable = ready(app, m)
    drawSend(app, usable)
    if (!sources.read) {
        model._html = ''
        model.textContent = tt('模型', 'Model')
        model.dataset.tip = tt('模型', 'Model')
    } else if (!usable) {
        model._html = ''
        model.textContent = tt('选择模型', 'Select model')
        model.dataset.tip = tt('模型', 'Model')
    } else {
        const opts = Array.isArray(m.options) ? m.options : []
        const def = defaultEntry(app)
        const resolvedOpts = models.resolveEffectiveModelOptions({
            modelEntry: m,
            chatModel: (row && row.model) || '',
            defaultEntryId: (def && def.id) || '',
            chatOptions: (row && row.model_options) || null,
            identityModel: identityModelId(app),
            identityOptions: identityModelOptions(app),
            globalOptions: globalLlmStatus().model_options || null,
        })
        const effVal = (m.efforts || []).length ? effectiveEffortVal(app, row, m) : ''
        const pillHtml = models.modelSummaryHtml(m, { effort: effVal, modelOptions: resolvedOpts })
        if (model._html !== pillHtml) { model.innerHTML = pillHtml; model._html = pillHtml }
        const tipParts = [shownName(m), models.sourceLabel(m)]
        if (effVal && effVal !== 'default') tipParts.push(`${tt('思考强度', 'Effort')} ${models.effortLabel(effVal, m)}`)
        for (const opt of opts) tipParts.push(`${models.optionName(opt)} ${models.optionValueLabel(opt, resolvedOpts[opt.id] || '')}`)
        model.dataset.tip = tipParts.filter(Boolean).join(' · ')
    }
    if (usable && m) describe(app, m)
    model.classList.toggle('warn', !usable)
    model.classList.toggle('own', !!(row.model || row.effort || (row.model_options && Object.keys(row.model_options).length)))
    drawVoice(app)
}
export const modelOf = (app) => { const m = current(app); return m ? { name: shownName(m), id: m.model || '', source: models.sourceLabel(m), usable: ready(app) } : { name: sources.read ? tt('选择模型', 'Select model') : '', id: '', usable: !sources.read } }
