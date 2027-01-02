// Everything said in one conversation, found by its words or by what it carries.
import { esc, tt } from './i18n.js'
import { dialog, closeDialog, empty } from './ui.js'
import { icon } from './icons.js'
import { plain, normalizeTalkAttachment } from './talk_logic.js'
import { isImageAttachment } from './attachments.js'

const PAGE = 60
const KINDS = [
    ['all', '全部', 'All', () => true],
    ['image', '图片', 'Images', m => m.kind === 'image' || (m.files || []).some(isImageAttachment)],
    ['file', '文件', 'Files', m => m.kind === 'file' || (m.files || []).some(f => !isImageAttachment(f))],
    ['link', '链接', 'Links', m => /https?:\/\//i.test(m.text || '')],
    ['task_ref', '工作卡片', 'Work cards', m => m.kind === 'task_ref' || !!(m.task || m.task_ref)],
]

function normalizeKind(kind) {
    if (kind === 'task') return 'task_ref'
    return KINDS.some(k => k[0] === kind) ? kind : 'all'
}

// The newest first: messages of that kind that hold the words, in what is said or what is attached.
export function found(messages, kind, words) {
    const normKind = normalizeKind(kind)
    const entry = KINDS.find(k => k[0] === normKind) || KINDS[0]
    const fits = entry[3], q = String(words || '').trim().toLowerCase()
    return (messages || []).filter(m => {
        const files = Array.isArray(m.files) ? m.files : []
        const task = m.task_ref || m.task
        return fits({ ...m, files }) && [
            plain(m.text),
            task?.label,
            task?.title,
            ...files.map(f => f.name || f.filename || f.file_name),
        ].some(s => String(s || '').toLowerCase().includes(q))
    }).reverse()
}

function marked(text, words) {
    const clean = String(text || '')
    const q = String(words || '').trim(), at = q ? clean.toLowerCase().indexOf(q.toLowerCase()) : -1
    if (at < 0) return esc(clean.slice(0, 160))
    const from = Math.max(0, at - 30)
    return (from ? '…' : '') + esc(clean.slice(from, at)) + `<mark>${esc(clean.slice(at, at + q.length))}</mark>` + esc(clean.slice(at + q.length, at + q.length + 120))
}

function normalizeServerHit(item) {
    const rawAtts = Array.isArray(item.attachments) ? item.attachments : Array.isArray(item.files) ? item.files : []
    const files = rawAtts.map(normalizeTalkAttachment).filter(Boolean)
    const id = String(item.msg_id || item.id || '')
    return {
        id,
        message_id: id,
        sender: String(item.sender_id || item.sender || ''),
        sender_id: String(item.sender_id || item.sender || ''),
        kind: String(item.kind || 'text'),
        text: String(item.text || item.snippet || ''),
        time: Number(item.created_at || item.time || 0),
        files,
        task: item.task_ref || item.task || undefined,
        task_ref: item.task_ref || item.task || undefined,
    }
}

// `search`: server search ({ q, kind, cursor }) -> { items, next_cursor, has_more } | null;
// `load`: fallback local snapshot () -> messages | null; `row(m)`: {face, name, time, text}; `picture(file)`: its address.
export function historyDialog({ kind = 'all', load, search, row, picture, onPick }) {
    kind = normalizeKind(kind)
    const title = tt('搜索消息', 'Search messages'), close = tt('关闭', 'Close'), placeholder = tt('搜索', 'Search')
    const kinds = KINDS
    let messages = null, shown = PAGE
    let serverItems = [], nextCursor = null, hasMore = false, loadingMore = false, reqSeq = 0, debounceTimer = null

    const d = dialog(`<header class="dlg-head"><h5>${title}</h5><button type="button" class="pg-ic" data-dismiss aria-label="${close}">${icon('close')}</button></header>
        <label class="ra-search">${icon('search', 14)}<input type="search" autocomplete="off" placeholder="${placeholder}" aria-label="${placeholder}"></label>
        <div class="th-kinds" role="tablist">${kinds.map(k => `<button type="button" role="tab" data-kind="${k[0]}" class="${k[0] === kind ? 'is-active' : ''}" aria-selected="${k[0] === kind}">${tt(k[1], k[2])}</button>`).join('')}</div>
        <div class="th-list" tabindex="-1"><div class="ra-none">${tt('加载中…', 'Loading…')}</div></div>`,
    { onClose: () => { if (debounceTimer) clearTimeout(debounceTimer) } })
    d.classList.add('has-head', 'th-dialog')
    const list = d.querySelector('.th-list'), find = d.querySelector('input')

    function renderHits(hits) {
        const imageItems = kind === 'image'
            ? hits.flatMap(m => (m.files || []).filter(isImageAttachment).map(f => ({ m, f })))
            : []
        list.classList.toggle('th-grid', kind === 'image' && !!imageItems.length)
        if (kind === 'image' && imageItems.length) {
            list.innerHTML = imageItems.map(({ m, f }) => {
                const r = row(m)
                const src = picture(f)
                return `<button type="button" data-id="${esc(m.id)}" data-tip="${esc(r.name + ' · ' + r.time)}"><img src="${esc(src)}" alt="${esc(f.name || '')}" loading="lazy"></button>`
            }).join('')
            return
        }
        list.innerHTML = hits.map(m => {
            const r = row(m)
            return `<button type="button" data-id="${esc(m.id)}">${r.face}<span><small><b>${esc(r.name)}</b><time>${esc(r.time)}</time></small><span>${marked(r.text, find.value)}</span></span></button>`
        }).join('') || empty(tt('空', 'Empty'))
    }

    function drawLocal() {
        if (!messages) return
        const hits = found(messages, kind, find.value)
        renderHits(hits.slice(0, shown))
        list.dataset.more = hits.length > shown ? '1' : ''
    }

    async function runServerSearch({ append = false } = {}) {
        if (!search) return
        if (append && (!hasMore || loadingMore || !nextCursor)) return
        const ticket = ++reqSeq
        loadingMore = true
        if (!append) {
            serverItems = []
            nextCursor = null
            hasMore = false
            list.innerHTML = `<div class="ra-none">${tt('加载中…', 'Loading…')}</div>`
        }
        try {
            const data = await search({ q: find.value.trim(), kind, cursor: append ? (nextCursor || '') : '' })
            if (!d.isConnected || ticket !== reqSeq) return
            if (!data || !Array.isArray(data.items)) {
                if (!append) list.innerHTML = empty(tt('加载失败', 'Unable to load'))
                return
            }
            const batch = data.items.map(normalizeServerHit)
            serverItems = append ? [...serverItems, ...batch] : batch
            nextCursor = data.next_cursor || null
            hasMore = Boolean(data.has_more && nextCursor)
            renderHits(serverItems)
            list.dataset.more = hasMore ? '1' : ''
            if (!append) list.scrollTop = 0
        } finally {
            if (ticket === reqSeq) loadingMore = false
        }
    }

    const again = () => {
        if (search) {
            if (debounceTimer) clearTimeout(debounceTimer)
            debounceTimer = setTimeout(() => { debounceTimer = null; runServerSearch({ append: false }) }, 180)
            return
        }
        shown = PAGE
        drawLocal()
        list.scrollTop = 0
    }
    find.oninput = again
    list.onscroll = () => {
        if (!list.dataset.more || list.scrollHeight - list.scrollTop - list.clientHeight > 200) return
        if (search) {
            runServerSearch({ append: true })
            return
        }
        shown += PAGE
        drawLocal()
    }
    d.querySelector('.th-kinds').onclick = e => {
        const next = e.target.closest('[data-kind]')?.dataset.kind
        if (!next) return
        kind = normalizeKind(next)
        for (const b of d.querySelectorAll('[data-kind]')) {
            const on = b.dataset.kind === kind
            b.setAttribute('aria-selected', String(on))
            b.classList.toggle('is-active', on)
        }
        if (search) {
            if (debounceTimer) { clearTimeout(debounceTimer); debounceTimer = null }
            runServerSearch({ append: false })
        } else {
            again()
        }
    }
    list.onclick = e => {
        const id = e.target.closest('[data-id]')?.dataset.id
        if (!id) return
        closeDialog()
        onPick(id)
    }
    d.querySelector('[data-dismiss]').onclick = closeDialog
    find.focus()

    if (search) {
        runServerSearch({ append: false })
    } else if (load) {
        load().then(rows => {
            if (!d.isConnected) return
            if (!rows) { list.innerHTML = empty(tt('加载失败', 'Unable to load')); return }
            messages = rows
            drawLocal()
        })
    }
}
