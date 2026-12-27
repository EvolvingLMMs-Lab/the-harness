// A conversation as the page shows it: what was said, by whom and what became of it, the messages
// that wait while the agent is stopped, and what it does now. In the window of a workspace also the
// commands that were executed there.
import { esc, tt, when } from './i18n.js'
import { icon } from './icons.js'
import { markdown } from './markdown.js'
import { renderAttachments } from './attachments.js'
import { lifeState } from './chat-state.js'
import { isWorkspace } from './workspaces.js'
import { branchLabel, byMessage, countLabel, fromLabel, lineAt } from './branches.js'

const FILE_MENTION_RE = /(^|[^A-Za-z0-9._%+-])@file:([^\s@,;，。！？、）)》」』\]"']+)/g

function renderUserText(text) {
    const src = String(text || '')
    let out = '', last = 0
    for (const m of src.matchAll(FILE_MENTION_RE)) {
        const start = (m.index || 0) + m[1].length
        out += esc(src.slice(last, start))
        out += `<button type="button" class="mention-pill" data-act="open-file" data-path="${esc(m[2])}" data-tip="${esc(m[2])}">${icon('file', 12)}<span>@${esc(m[2])}</span></button>`
        last = (m.index || 0) + m[0].length
    }
    return out + esc(src.slice(last))
}

export const isMessageRecord = (r) => !!r && (r.event === 'user' || r.event === 'reply')

// Whether a record is the message that was just sent here and shown before the host had it.
export function matchesPending(pending, record) {
    if (!pending || !record || record.event !== 'user') return false
    if (pending.messageId && record.id === pending.messageId) return true
    return !!pending.clientId && String(record.client_id || '') === String(pending.clientId)
}

// The pictures shown from this window until the host's own are read.
export function collectPreviewHandoff(pending, record) {
    const handoffs = [], orphanBlobs = []
    const optFiles = Array.isArray(pending && pending.files) ? pending.files : []
    const recFiles = Array.isArray(record && record.files) ? record.files : []
    for (let i = 0; i < optFiles.length; i++) {
        const pf = optFiles[i]
        const blobUrl = pf && typeof pf.previewUrl === 'string' && pf.previewUrl.startsWith('blob:') ? pf.previewUrl : ''
        if (!blobUrl) continue
        const rf = (pf.id && recFiles.find((x) => x && x.id === pf.id))
            || (recFiles.length === optFiles.length ? recFiles[i] : null)
        if (rf && rf.id) handoffs.push({ id: rf.id, blobUrl, file: rf })
        else orphanBlobs.push(blobUrl)
    }
    return { handoffs, orphanBlobs }
}

// Drops the messages shown early that the host now gives, as a record or among those that wait.
export function reconcilePending(pendingList, records = [], waiting = [], { onAck, onWaiting } = {}) {
    let left = Array.isArray(pendingList) ? pendingList.slice() : []
    const queued = new Set((waiting || []).map((m) => m && m.id).filter(Boolean))
    left = left.filter((p) => {
        if (!queued.has(p.clientId) && !queued.has(p.queuedId)) return true
        onWaiting?.(p)
        return false
    })
    for (const r of records || []) {
        const at = left.findIndex((p) => matchesPending(p, r))
        if (at < 0) continue
        const [matched] = left.splice(at, 1)
        onAck?.(matched, r)
    }
    return left
}

const button = (act, seq, name, glyph) => `<button type="button" class="ma" data-act="${act}" data-arg="${seq}" aria-label="${name}" data-tip="${name}">${icon(glyph, 12)}</button>`

// What became of a message, when it did not simply arrive.
function sentState(r) {
    if (r.state === 'not sent') return `<span class="msg-failed" title="${esc(typeof r.reason === 'string' ? r.reason : '')}">${tt('未送达', 'Not sent')}</span>`
    if (r.state === 'sending') return `<span>${tt('发送中', 'Sending')}</span>`
    return ''
}

function foot(r, state, copyName, ctx) {
    const buttons = r.seq == null ? '' : (r.text ? button('msg-copy', r.seq, copyName, 'copy') : '') + (ctx.own && r.id ? button('msg-branch', r.seq, branchLabel(), 'branch') : '')
    const from = ctx.from?.get(r.id)
    return `<div class="msg-foot">${r.time ? `<span>${esc(when(r.time))}</span>` : ''}${state}`
        + (from ? `<button type="button" class="msg-branches" data-act="msg-branches" data-arg="${r.seq}">${icon('branch', 12)}<span>${esc(countLabel(from.length))}</span></button>` : '')
        + `${buttons ? `<span class="msg-acts">${buttons}</span>` : ''}</div>`
}

// Which workspace a message is about, where the messages about others are too.
function aboutHtml(r, ctx) {
    const name = r.about && !isWorkspace(ctx.chat) && ctx.workspaceName?.(r.about)
    return name ? `<button type="button" class="msg-about" data-act="chat-open" data-arg="${esc(r.about)}" title="${esc(name)}">${icon('folder', 12)}<span>${esc(name)}</span></button>` : ''
}

function mine(r, ctx, { attrs, waiting = false }) {
    const { imagesHtml, filesHtml } = renderAttachments(r.files || [], 'message', ctx)
    const state = waiting ? `<span class="msg-unread-tag">${tt('等待中', 'Waiting')}</span>` : sentState(r)
    const cls = `pe say me${waiting ? ' unread' : ''}${r.text || filesHtml ? '' : ' media-only'}`
    return `<div class="pe pe-user-wrap" ${attrs}>${imagesHtml}<div class="${cls}">${aboutHtml(r, ctx)}`
        + `${r.text ? `<div class="tx">${renderUserText(r.text)}</div>` : ''}${filesHtml}${foot(r, state, tt('复制', 'Copy'), ctx)}</div></div>`
}

function said(r, ctx) {
    const who = r.event === 'reply' ? ctx.name : r.name || r.sender || ''
    const { imagesHtml, filesHtml } = renderAttachments(r.files || [], 'message', ctx)
    return `<div class="pe say" data-seq="${r.seq}"><small>${esc(who)}${aboutHtml(r, ctx)}</small>${imagesHtml}${r.text ? `<div class="md">${markdown(r.text)}</div>` : ''}${filesHtml}`
        + `${foot(r, sentState(r), tt('复制 Markdown', 'Copy Markdown'), ctx)}</div>`
}

// A command in the window of its workspace. `opened`: null while it is closed, else all that is known of it, or {} until that is read.
// One that was requested (consent.js) has the `name` of what was answered, and `more` that is shown with it opened; its state is "refused" or
// "allowed" if there is no command, or it is not known any more; "unanswered" or "cancelled" if nobody answered. One with `by` the model did by itself.
export function commandRow(command, opened = null, { attrs = `data-command="${command.number}"`, act = 'command-toggle', name: answer = '', more = '' } = {}) {
    const { number, state, exit_code: code, reason } = command, executed = !['refused', 'allowed', 'unanswered', 'cancelled'].includes(state)
    const failed = state === 'failed' || (state === 'ended' && !command.by && code !== 0)
    const became = !executed ? '' : command.by ? tt('由模型自己执行', 'By the model itself') : state === 'started' ? tt('运行中', 'Running') : state === 'failed' ? tt('失败', 'Failed') : tt(`退出码 ${code}`, `Exit ${code}`)
    const mark = state === 'started' ? '<span class="spin"></span>' : icon(failed ? 'alert' : !executed && state !== 'allowed' ? 'close' : 'check', 13)
    const name = [answer, became].filter(Boolean).join(' · ')
    const output = !opened || !executed || state === 'started' ? '' : opened.problem ? `<p class="c-failed">${esc(opened.problem)}</p>`
        : opened.output === undefined ? '<p><span class="spin"></span></p>'
            : opened.output ? `<pre tabindex="0">${esc(opened.output)}</pre>` : `<p>${tt('无输出', 'No output')}</p>`
    return `<div class="pe cmdline${opened ? ' open' : ''}${failed ? ' failed' : ''}" ${attrs}>`
        + `<button type="button" data-act="${act}" data-arg="${number ?? ''}" aria-expanded="${!!opened}" title="${esc(command.command)}">`
        + `${icon('right', 12)}<code>${esc(command.command)}</code><span class="cmd-state">${mark}${name}</span><time>${esc(when(command.time))}</time></button>`
        + (opened && more ? `<p>${esc(more)}</p>` : '') + (reason ? `<p class="c-failed">${esc(reason)}</p>` : '') + output + `</div>`
}

// Why it takes nothing now, or why its model failed the last time.
export function stateCard({ state, problem } = {}) {
    const name = lifeState(state, problem)
    if (!name) return ''
    const act = (id, glyph, label, arg = '') => `<button type="button" data-act="${id}"${arg ? ` data-arg="${arg}"` : ''}>${icon(glyph, 14)}${label}</button>`
    const acts = state === 'paused' || state === 'out of quota' ? act('settings', 'sliders', tt('额度', 'Budget'), 'budget')
        : state === 'not open' ? act('host-logs', 'log', tt('打开日志', 'Open logs'))
            : act('model-pick', 'model', tt('换模型', 'Switch model')) + (problem ? act('host-logs', 'log', tt('打开日志', 'Open logs')) : '')
    return `<div class="pe card fail" role="group" aria-label="${esc(name)}"><div class="ah"><b>${icon('alert')}<span>${esc(name)}</span></b></div>`
        + (problem?.error ? `<p class="why">${esc(problem.error)}</p>` : '')
        + (problem?.fix ? `<p class="fix">${esc(problem.fix)}</p>` : '')
        + `<div class="na">${acts}</div></div>`
}

// What it does now: the last call of the wake that goes on for this conversation, and since when.
export function liveRow(live, { stopping = false } = {}) {
    const since = Number(live && live.since)
    const label = stopping ? tt('正在停止…', 'Stopping…') : (live && live.step && live.step.label) || tt('工作中', 'Working')
    const timer = !stopping && Number.isFinite(since) && since > 0 ? `<span class="tk ts-elapsed" data-since="${since}"></span>` : ''
    return `<div class="pe think${stopping ? ' stopping' : ''}" role="status"><span class="spin"></span><span class="t">${esc(label)}</span>${timer}</div>`
}

// The rows of the open conversation, the earliest first. `ctx`: name, identity, chat, handoffUrls, busy, stopping, live, waiting, state, problem,
// workspaceName (what a path is called); in the window of a workspace its commands, `opened` (by number: what `commandRow` takes) and
// `more`: there are earlier messages, so the commands before the first of these are left out. `asks`: the rows of what was requested here (consent.js),
// which take the place of the commands that were executed for them; what waits for an answer is after all that was said.
// `own`: the person says something here, so they can branch from its messages; `meta`: what the host says of it, with its branches; `earlier`: there are earlier messages.
export function renderFeed(records, given) {
    const ctx = { ...given, from: byMessage(given.meta) }, { branched } = given.meta || {}
    const rows = [], shown = records.filter(isMessageRecord), line = lineAt(shown.map((r) => r.seq), branched, ctx.earlier)
    const branchLine = () => rows.push(`<div class="pe branch-line"><button type="button" data-act="branch-origin">${icon('branch', 12)}<span>${esc(fromLabel(branched))}</span></button></div>`)
    const from = ctx.more && shown.length ? shown[0].time : 0
    const asks = ctx.asks || [], asked = new Set(isWorkspace(ctx.chat) ? asks.map((one) => one.command) : [])
    const between = [...(ctx.commands || []).filter((one) => !asked.has(one.number)).map((one) => ({ time: one.time, html: commandRow(one, ctx.opened?.[one.number]) })), ...asks]
        .filter((one) => one.time >= from).sort((a, b) => (a.time === b.time ? 0 : a.time - b.time))
    const until = (time) => { while (between.length && between[0].time < time) rows.push(between.shift().html) }
    for (const [at, r] of shown.entries()) {
        until(r.time)
        if (at === line) branchLine()
        if (r.event === 'user' && r.from_owner !== false) {
            rows.push(mine(r, ctx, { attrs: r.optimistic ? `data-pending="${esc(r.clientId || '')}"` : `data-seq="${r.seq}"` }))
        } else rows.push(said(r, ctx))
    }
    if (line === shown.length) branchLine()
    rows.push(...between.map((one) => one.html))
    for (const m of ctx.waiting || []) {
        rows.push(mine({ text: m.text, files: m.files, time: m.queued, about: m.about }, ctx, { attrs: `data-waiting="${esc(m.id || '')}"`, waiting: true }))
    }
    if (ctx.busy) rows.push(liveRow(ctx.live, ctx))
    const why = stateCard(ctx)
    if (why) rows.push(why)
    return rows
}

export function fmtDur(sec) {
    if (typeof sec !== 'number' || !Number.isFinite(sec) || sec < 0) return ''
    if (sec < 60) return `${Math.floor(sec)}s`
    return `${Math.floor(sec / 60)}m ${Math.floor(sec % 60)}s`
}
