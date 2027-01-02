// Unified Talk group creation and member invitation dialogs.
import { esc, tt } from './i18n.js'
import { dialog, closeDialog, isImeComposing } from './ui.js'
import { icon } from './icons.js'
import { renderAvatarHtml } from './avatars.js'

const everyone = () => tt('全体成员', 'Everyone')
const face = p => `<i class="ra-face">${renderAvatarHtml(p, { size: 32 })}</i>`
const nameOf = p => p.name || p.id

function person(p) {
    return `${face(p)}<span title="${esc(nameOf(p))}">${esc(nameOf(p))}</span>`
}

function footer(action) {
    return `<div role="alert" class="ra-error"></div>
        <div class="row"><button type="button" class="btn quiet" data-no>${action ? tt('取消', 'Cancel') : tt('完成', 'Done')}</button>
        ${action ? `<button type="button" class="btn" data-yes data-default disabled>${action}</button>` : ''}</div>`
}

// Who is in it when nobody names the group: the first three, and how many when there are more.
export function roomTitle(people, everybody, taken = []) {
    const names = people.map(nameOf)
    const base = everybody ? everyone() : names.length <= 3 ? names.join(tt('、', ', '))
        : tt(`${names.slice(0, 3).join('、')}等 ${names.length} 人`, `${names.slice(0, 3).join(', ')} +${names.length - 3}`)
    const used = new Set(taken.filter(Boolean).map(s => s.toLowerCase()))
    let title = base.slice(0, 110), n = 1
    while (title && used.has(title.toLowerCase())) title = `${base.slice(0, 110)} ${++n}`
    return title
}

// Who is chosen sits in the field as names; everyone who fits what is typed after them is listed
// below. `all`: a first row that stands for everybody, those who come later too.
function peoplePicker(host, { people, chosen = [], all = false, onChange }) {
    const search = tt('搜索伙伴', 'Search partners')
    const picked = new Set(chosen)
    let everybody = false
    host.innerHTML = `<div class="ra-tokens"><input type="text" autocomplete="off" spellcheck="false" aria-label="${search}"></div>
        <div class="ra-members" role="listbox" aria-multiselectable="true" aria-label="${tt('伙伴', 'Partners')}"></div>`
    const field = host.querySelector('.ra-tokens'), list = host.querySelector('.ra-members'), find = host.querySelector('input')
    const row = (id, on, html, off) => `<button type="button" role="option" data-pick="${esc(id)}" aria-selected="${on}"${off ? ' disabled' : ''}>${html}<b class="ra-tick">${on ? icon('check', 14) : ''}</b></button>`
    const token = (id, name, html) => `<button type="button" class="ra-token" data-pick="${esc(id)}" aria-label="${tt('移除', 'Remove')} ${esc(name)}">${html}<span>${esc(name)}</span>${icon('close', 9)}</button>`
    const group = `<i class="ra-face">${icon('users', 14)}</i>`
    function draw() {
        const q = find.value.trim().toLowerCase()
        const shown = people.filter(p => [p.name, p.id].some(s => String(s || '').toLowerCase().includes(q)))
        const focus = list.contains(document.activeElement) ? document.activeElement.dataset.pick : null
        const top = list.scrollTop
        list.innerHTML = (all && !q ? row('', everybody, `${group}<span>${everyone()}</span>`) : '')
            + shown.map(p => row(p.id, everybody || picked.has(p.id), person(p), everybody)).join('')
            || `<div class="ra-none">${tt('空', 'Empty')}</div>`
        list.scrollTop = top
        if (focus !== null) [...list.children].find(b => b.dataset.pick === focus)?.focus({ preventScroll: true })
        for (const old of field.querySelectorAll('.ra-token')) old.remove()
        find.insertAdjacentHTML('beforebegin', everybody ? token('', everyone(), group)
            : [...picked].map(id => people.find(p => p.id === id)).filter(Boolean).map(p => token(p.id, nameOf(p), face(p))).join(''))
        find.placeholder = everybody || picked.size ? '' : search
        field.scrollTop = field.scrollHeight
        onChange()
    }
    function flip(id) {
        if (!id) everybody = !everybody
        else if (!picked.delete(id)) picked.add(id)
        draw()
    }
    find.oninput = draw
    find.onkeydown = e => {
        if (isImeComposing(e)) return
        if (e.key === 'Backspace' && !find.value && (everybody || picked.size)) return flip(everybody ? '' : [...picked].pop())
        if (e.key !== 'Enter' || !find.value.trim()) return
        e.preventDefault()
        e.stopPropagation()
        list.querySelector('[data-pick]:not(:disabled)')?.click()
    }
    host.addEventListener('click', e => {
        const b = e.target.closest('[data-pick]')
        if (!b) return e.target === field && find.focus()
        const typed = !!find.value
        find.value = ''
        flip(b.dataset.pick)
        if (typed || field.contains(e.target) || !b.isConnected && document.activeElement === document.body) find.focus()
    })
    return {
        draw,
        find,
        get everybody() { return everybody },
        get people() { return everybody ? people : people.filter(p => picked.has(p.id)) },
    }
}

// Unified Talk group creation dialog backed by POST /api/talk/create_group.
export function newTalkGroupDialog(app, { members = [], taken = [], createGroup } = {}) {
    return new Promise(resolve => {
        let answer = null, busy = false, picker
        const myId = app?.me?.participant_id || ''
        const people = (app?.identities || []).filter(p => p?.id && !p.moved && (!myId || p.id !== myId))
        const titleLabel = tt('群聊名称', 'Group name')
        const d = dialog(`<h5>${tt('发起群聊', 'New group')}</h5>
            <div class="ra-body">
              <label class="ra-field"><span>${titleLabel}</span><input class="field ra-name" maxlength="120" autocomplete="off"></label>
              <div class="ra-pick"></div>
            </div>
            ${footer(tt('创建', 'Create'))}`, { onClose: () => resolve(answer) })
        d.classList.add('ra-dialog')
        const submit = d.querySelector('[data-yes]'), error = d.querySelector('.ra-error')
        const name = d.querySelector('.ra-name')
        function update() {
            const chosen = picker.people
            name.placeholder = roomTitle(chosen, false, taken) || tt('群聊名称', 'Group name')
            submit.disabled = busy || !chosen.length
        }
        picker = peoplePicker(d.querySelector('.ra-pick'), { people, chosen: members, all: false, onChange: () => picker && update() })
        picker.draw()
        picker.find.focus()
        d.querySelector('[data-no]').onclick = closeDialog
        submit.onclick = async () => {
            if (submit.disabled || busy) return
            const groupTitle = (name.value.trim() || name.placeholder || '').trim()
            const ids = picker.people.map(p => p.id)
            if (!groupTitle || !ids.length) {
                error.textContent = tt('请填写群名并选择成员', 'Enter a name and select members')
                return
            }
            busy = true
            error.textContent = ''
            d.inert = true
            update()
            try {
                const res = await createGroup(groupTitle, ids)
                if (!res?.ok || !res.data?.thread) {
                    throw new Error(res?.error || res?.data?.error || tt('创建群聊失败', 'Failed to create group'))
                }
                if (d.isConnected) { answer = res.data.thread; closeDialog() }
            } catch (e) {
                error.textContent = e?.message || tt('创建群聊失败', 'Failed to create group')
            } finally {
                d.inert = false
                busy = false
                update()
            }
        }
    })
}

// Unified Talk invite-members dialog backed by POST /api/talk/thread_act { action: 'update_members' }.
export function addTalkMembersDialog(app, { currentMemberIds = [], onSubmit } = {}) {
    return new Promise(resolve => {
        let answer = null, busy = false
        const myId = app?.me?.participant_id || ''
        const inside = new Set([myId, ...(currentMemberIds || [])].filter(Boolean))
        const people = (app?.identities || []).filter(p => p?.id && !p.moved && !inside.has(p.id))
        const d = dialog(`<h5>${tt('邀请成员', 'Add members')}</h5><div class="ra-pick"></div>${footer(tt('添加', 'Add'))}`, {
            onClose: () => resolve(answer),
        })
        d.classList.add('ra-dialog')
        const submit = d.querySelector('[data-yes]'), error = d.querySelector('.ra-error')
        const picker = peoplePicker(d.querySelector('.ra-pick'), {
            people,
            onChange: () => { if (picker) submit.disabled = busy || !picker.people.length },
        })
        picker.draw()
        picker.find.focus()
        d.querySelector('[data-no]').onclick = closeDialog
        submit.onclick = async () => {
            if (busy || submit.disabled) return
            const added = picker.people.map(p => p.id)
            if (!added.length) return
            const merged = [...new Set([...(currentMemberIds || []), ...added].filter(Boolean))]
            busy = true
            error.textContent = ''
            d.inert = true
            submit.disabled = true
            try {
                const res = await onSubmit(merged)
                if (res && res.ok === false) {
                    throw new Error(res.error || res.data?.error || tt('添加成员失败', 'Failed to add members'))
                }
                if (d.isConnected) { answer = res?.data?.thread || merged; closeDialog() }
            } catch (e) {
                error.textContent = e?.message || tt('添加成员失败', 'Failed to add members')
            } finally {
                d.inert = false
                busy = false
                submit.disabled = !picker.people.length
            }
        }
    })
}
