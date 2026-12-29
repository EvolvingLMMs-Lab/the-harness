// Everything said in one conversation, found by its words or by what it carries.
import { esc, tt } from './i18n.js'
import { dialog, closeDialog, empty } from './ui.js'
import { icon } from './icons.js'
import { plain, workspaceOf } from './talk_logic.js'
import { isImageAttachment } from './attachments.js'
import { previewQuery } from './shared_preview_logic.js'
import { nameOf as workspaceName } from './workspaces.js'

const PAGE = 60
export const KINDS = [
    ['all', '全部', 'All', () => true, 'search'],
    ['image', '图片', 'Images', m => m.files.some(isImageAttachment), 'image'],
    ['file', '文件', 'Files', m => m.files.some(f => !isImageAttachment(f)) || !!previewQuery('message', m), 'file'],
    ['link', '链接', 'Links', m => /https?:\/\//i.test(m.text), 'link'],
    ['about', '工作区', 'Workspace', m => !!workspaceOf(m), 'folder'],
]
// The kinds of which there are some.
export const kindsIn = messages => KINDS.filter(k => messages.some(k[3]))

// The newest first: messages of that kind that hold the words, in what is said or what is attached.
export function found(messages, kind, words) {
    const fits = KINDS.find(k => k[0] === kind)[3], q = words.trim().toLowerCase()
    return messages.filter(m => fits(m) && [plain(m.text), workspaceOf(m) && workspaceName(m.about), ...m.files.map(f => f.name)]
        .some(s => String(s || '').toLowerCase().includes(q))).reverse()
}

function marked(text, words) {
    const q = words.trim(), at = q ? text.toLowerCase().indexOf(q.toLowerCase()) : -1
    if (at < 0) return esc(text.slice(0,160))
    const from = Math.max(0, at - 30)
    return (from ? '…' : '') + esc(text.slice(from,at)) + `<mark>${esc(text.slice(at,at + q.length))}</mark>` + esc(text.slice(at + q.length,at + q.length + 120))
}

// `load`: all its messages, or null; `row(m)`: {face, name, time, text}; `picture(file)`: its address.
export function historyDialog({ kind = 'all', load, row, picture, onPick }) {
    const title = tt('搜索消息','Search messages'), close = tt('关闭','Close'), search = tt('搜索','Search')
    let messages = null, shown = PAGE
    const d = dialog(`<header class="dlg-head"><h5>${title}</h5><button type="button" class="pg-ic" data-dismiss aria-label="${close}">${icon('close')}</button></header>
        <label class="ra-search">${icon('search',14)}<input type="search" autocomplete="off" placeholder="${search}" aria-label="${search}"></label>
        <div class="th-kinds" role="tablist">${KINDS.map(k => `<button type="button" role="tab" data-kind="${k[0]}" aria-selected="${k[0] === kind}"${k[0] === 'all' || k[0] === kind ? '' : ' hidden'}>${tt(k[1],k[2])}</button>`).join('')}</div>
        <div class="th-list" tabindex="-1"><div class="ra-none">${tt('加载中…','Loading…')}</div></div>`)
    d.classList.add('has-head','th-dialog')
    const list = d.querySelector('.th-list'), find = d.querySelector('input')
    function draw() {
        if (!messages) return
        const hits = found(messages, kind, find.value)
        list.classList.toggle('th-grid', kind === 'image' && !!hits.length)
        list.innerHTML = hits.slice(0,shown).map(m => {
            const r = row(m)
            if (kind === 'image') return m.files.filter(isImageAttachment).map(f => `<button type="button" data-id="${esc(m.id)}" title="${esc(r.name + ' · ' + r.time)}"><img src="${esc(picture(f))}" alt="${esc(f.name)}" loading="lazy"></button>`).join('')
            return `<button type="button" data-id="${esc(m.id)}">${r.face}<span><small><b>${esc(r.name)}</b><time>${esc(r.time)}</time></small><span>${marked(r.text, find.value)}</span></span></button>`
        }).join('') || empty(tt('空','Empty'))
        list.dataset.more = hits.length > shown ? '1' : ''
    }
    const again = () => { shown = PAGE; draw(); list.scrollTop = 0 }
    find.oninput = again
    list.onscroll = () => {
        if (!list.dataset.more || list.scrollHeight - list.scrollTop - list.clientHeight > 200) return
        shown += PAGE
        draw()
    }
    d.querySelector('.th-kinds').onclick = e => {
        const next = e.target.closest('[data-kind]')?.dataset.kind
        if (!next) return
        kind = next
        for (const b of d.querySelectorAll('[data-kind]')) b.setAttribute('aria-selected', b.dataset.kind === kind)
        again()
    }
    list.onclick = e => {
        const id = e.target.closest('[data-id]')?.dataset.id
        if (!id) return
        closeDialog()
        onPick(id)
    }
    d.querySelector('[data-dismiss]').onclick = closeDialog
    find.focus()
    load().then(rows => {
        if (!d.isConnected) return
        if (!rows) { list.innerHTML = empty(tt('加载失败','Unable to load')); return }
        messages = rows
        const there = kindsIn(rows)
        for (const b of d.querySelectorAll('[data-kind]')) b.hidden = !there.some(k => k[0] === b.dataset.kind) && b.dataset.kind !== 'all'
        draw()
    })
}
