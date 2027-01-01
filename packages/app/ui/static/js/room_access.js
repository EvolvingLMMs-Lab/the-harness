// The owner manages a single Commons room. Presence is not a membership grant.
import { agent } from './api.js'
import { esc, tt } from './i18n.js'
import { dialog, closeDialog, selectTriggerHtml, wireSelect, isImeComposing } from './ui.js'
import { icon } from './icons.js'
import { renderAvatarHtml } from './avatars.js'

const unsupported = () => tt('请更新服务端以指定成员或绑定工作区', 'Update the host to select members or link a workspace')
const conflict = () => tt('群设置已变更，请重新打开核对', 'Room settings changed. Reopen to check.')
const everyone = () => tt('全体成员', 'Everyone')
const noWorkspace = () => tt('未绑定', 'Not linked')
const names = ids => [...new Set(ids.filter(id => id !== 'owner'))]
const isId = id => typeof id === 'string' && !!id.trim()

// GET returns presence rows in data.members, and access fields on the room
// or the corresponding list entry. Write receipts can carry the fields beside room.
function accessRecord(data, id) {
    const room = data?.room
    if (!id || room?.id !== id || data.ok === false) return null
    if ('membership_mode' in room) return room
    if ('membership_mode' in data) return { ...room, creator:data.creator ?? room.creator, membership_mode:data.membership_mode,
        members:data.members, workspace:data.workspace, can_manage:data.can_manage }
    return data.rooms?.find(r => r.id === id)
}

export function roomAccess(data, id = data?.room?.id) {
    const info = accessRecord(data, id)
    if (!info || !['open_default', 'explicit'].includes(info.membership_mode)
        || !Array.isArray(info.members) || !info.members.every(isId)
        || typeof info.can_manage !== 'boolean'
        || !(info.workspace === null || isId(info.workspace))) return null
    return info
}

export function spaceWide(data) {
    const mode = accessRecord(data, data?.room?.id)?.membership_mode
    return mode === undefined || mode === 'open_default'
}

function directory(presence, identities = []) {
    const people = new Map()
    for (const p of [...identities, ...presence]) {
        if (p?.id && !p.moved) people.set(p.id, { ...people.get(p.id), ...p })
    }
    return people
}

export function roomPeople(data, identities) {
    const presence = Array.isArray(data?.members) ? data.members.filter(p => p?.id) : []
    const info = roomAccess(data)
    if (!info) return spaceWide(data) ? presence : []
    if (info.membership_mode === 'open_default' && !info.members.length) return presence
    const people = directory(presence, identities)
    return [...new Set(info.members)].map(id => people.get(id) || { id })
}

export function roomWorkspaces(places = []) {
    return [{ value:'', label:noWorkspace() }, ...places
        .filter(p => p?.id && (p.kind === 'folder' || p.kind === 'ssh'))
        .map(p => ({ value:p.id, label:p.title || p.id, sub:p.title && p.id !== p.title ? p.id : '' }))]
}

function receipt(response) {
    if (!response?.ok || !response.data?.ok) {
        throw new Error(response?.error || response?.data?.error || conflict())
    }
    const data = response.data
    if (isId(data.room)) return { ...data, room: { id:data.room } }
    if (!isId(data.room?.id)) throw new Error(conflict())
    return data
}

export async function createRoom(api, { title, members, workspace }) {
    title = title.trim()
    workspace = workspace?.trim() || null
    const restricted = members !== null
    if (!title || restricted && (!Array.isArray(members) || !members.every(isId) || !names(members).length)) {
        throw new Error(tt('请填写群名并选择成员', 'Enter a name and select members'))
    }
    // Older hosts ignore unknown arguments to create_room and would silently
    // expose a restricted room. Check capabilities again at submit time.
    const snapshot = await api.commons('lounge', { limit:1 })
    if (!snapshot?.room?.id) throw new Error(tt('群聊服务未连接', 'Rooms unavailable'))
    const supported = !!roomAccess(snapshot)
    if (!supported && (restricted || workspace)) throw new Error(unsupported())
    const rooms = snapshot.rooms || []
    const duplicate = () => new Error(tt('群聊已存在，请换一个名称', 'Room already exists. Choose another name.'))
    if (rooms.some(r => [r.id, r.title].some(s => s?.toLowerCase() === title.toLowerCase()))) throw duplicate()
    const ids = restricted ? names(members) : null
    const payload = { room:title, title, ...(supported ? { members:ids, workspace } : {}) }
    const data = receipt(await api.commonsAct('create_room', payload))
    if (rooms.some(r => r.id === data.room.id)) throw duplicate()
    if (!supported) return data.room
    const info = roomAccess(data)
    if (!info || info.workspace !== workspace || info.membership_mode !== (restricted ? 'explicit' : 'open_default')
        || restricted && (names(info.members).length !== ids.length || ids.some(id => !info.members.includes(id)))) {
        throw new Error(conflict())
    }
    return info
}

async function readAccess(api, room) {
    const info = roomAccess(receipt(await api.commonsAct('room_info', { room })), room)
    if (!info) throw new Error(conflict())
    return info
}

function canEditMember(info, id) {
    return info.can_manage && info.membership_mode === 'explicit' && id !== 'owner' && id !== info.creator
}

export async function updateRoom(api, room, action, value) {
    const binding = action === 'set_room_workspace'
    if (!binding && (!['add_room_member','remove_room_member'].includes(action) || !isId(value) || value === 'owner')) {
        throw new Error(conflict())
    }
    const current = await readAccess(api, room)
    if (!current.can_manage) throw new Error(tt('没有群管理权限', 'No permission to manage this room'))
    if (!binding && !canEditMember(current, value)) throw new Error(conflict())
    const change = binding ? { workspace:value?.trim() || null } : { member_id:value }
    const data = receipt(await api.commonsAct(action, { room, ...change }))
    const info = roomAccess(data, room)
    if (!info || (binding ? info.workspace !== change.workspace :
        info.membership_mode !== 'explicit' || info.members.includes(value) !== (action === 'add_room_member'))) {
        throw new Error(conflict())
    }
    return info
}

export function roomLabel(info) {
    return !info ? tt('共享房间','Shared room') : info.membership_mode === 'explicit'
        ? tt('指定成员可见','Selected members only') : tt('全员可见','Everyone in Commons')
}

function roster(app, presence, members = []) {
    const people = directory(presence || [], app.identities || [])
    for (const id of members) if (!people.has(id)) people.set(id, { id })
    people.delete('owner')
    return [...people.values()]
}

const face = p => `<i class="ra-face">${renderAvatarHtml(p,{ size:32 })}</i>`
const nameOf = p => p.name || p.id

function person(p) {
    return `${face(p)}<span title="${esc(nameOf(p))}">${esc(nameOf(p))}</span>`
}

function workspaceField(value = '', disabled = false) {
    const title = tt('工作区','Workspace')
    return `<div class="ra-field"><span>${title}</span>${selectTriggerHtml({
        value:value || '', cls:'ra-workspace', disabled, attrs:`aria-label="${title}"`,
    })}</div>`
}

function footer(action) {
    return `<div role="alert" class="ra-error"></div>
        <div class="row"><button type="button" class="btn quiet" data-no>${action ? tt('取消','Cancel') : tt('完成','Done')}</button>
        ${action ? `<button type="button" class="btn" data-yes data-default disabled>${action}</button>` : ''}</div>`
}

// Who is in it when nobody names the room: the first three, and how many when there are more.
export function roomTitle(people, everybody, taken = []) {
    const names = people.map(nameOf)
    const base = everybody ? everyone() : names.length <= 3 ? names.join(tt('、', ', '))
        : tt(`${names.slice(0,3).join('、')}等 ${names.length} 人`, `${names.slice(0,3).join(', ')} +${names.length - 3}`)
    const used = new Set(taken.filter(Boolean).map(s => s.toLowerCase()))
    let title = base.slice(0,110), n = 1
    while (title && used.has(title.toLowerCase())) title = `${base.slice(0,110)} ${++n}`
    return title
}

// Who is chosen sits in the field as names; everyone who fits what is typed after them is listed
// below. `all`: a first row that stands for everybody, those who come later too.
function peoplePicker(host, { people, chosen = [], all = false, onChange }) {
    const search = tt('搜索伙伴','Search partners')
    const picked = new Set(chosen)
    let everybody = false
    host.innerHTML = `<div class="ra-tokens"><input type="text" autocomplete="off" spellcheck="false" aria-label="${search}"></div>
        <div class="ra-members" role="listbox" aria-multiselectable="true" aria-label="${tt('伙伴','Partners')}"></div>`
    const field = host.querySelector('.ra-tokens'), list = host.querySelector('.ra-members'), find = host.querySelector('input')
    const row = (id, on, html, off) => `<button type="button" role="option" data-pick="${esc(id)}" aria-selected="${on}"${off ? ' disabled' : ''}>${html}<b class="ra-tick">${on ? icon('check',14) : ''}</b></button>`
    const token = (id, name, html) => `<button type="button" class="ra-token" data-pick="${esc(id)}" aria-label="${tt('移除','Remove')} ${esc(name)}">${html}<span>${esc(name)}</span>${icon('close',9)}</button>`
    const group = `<i class="ra-face">${icon('users',14)}</i>`
    function draw() {
        const q = find.value.trim().toLowerCase()
        const shown = people.filter(p => [p.name,p.id].some(s => String(s || '').toLowerCase().includes(q)))
        const focus = list.contains(document.activeElement) ? document.activeElement.dataset.pick : null
        const top = list.scrollTop
        list.innerHTML = (all && !q ? row('', everybody, `${group}<span>${everyone()}</span>`) : '')
            + shown.map(p => row(p.id, everybody || picked.has(p.id), person(p), everybody)).join('')
            || `<div class="ra-none">${tt('空','Empty')}</div>`
        list.scrollTop = top
        if (focus !== null) [...list.children].find(b => b.dataset.pick === focus)?.focus({ preventScroll:true })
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
    return { draw, find, get everybody() { return everybody },
        get people() { return everybody ? people : people.filter(p => picked.has(p.id)) } }
}

// `members`: who is chosen when it opens.
export function newRoomDialog(app, { members = [] } = {}) {
    return new Promise(resolve => {
        let answer = null, busy = false, ready = false, supported = false, picker, taken = []
        const d = dialog(`<h5>${tt('新建群聊','New group')}</h5>
            <div class="ra-body"><div class="ra-none">${tt('加载中…','Loading…')}</div></div>
            ${footer(tt('创建','Create'))}`, { onClose:() => resolve(answer) })
        d.classList.add('ra-dialog')
        const submit = d.querySelector('[data-yes]'), error = d.querySelector('.ra-error'), box = d.querySelector('.ra-body')
        let name, workspace
        function update() {
            const people = picker.people
            name.placeholder = roomTitle(people, picker.everybody, taken) || tt('群聊名称','Group name')
            submit.disabled = busy || !ready || !people.length || !picker.everybody && !supported
        }
        d.querySelector('[data-no]').onclick = closeDialog
        agent.commons('lounge', { limit:1 }).then(data => {
            if (!d.isConnected) return
            if (!data?.room?.id) { box.innerHTML = `<div class="ra-none">${tt('群聊服务未连接','Rooms unavailable')}</div>`; return }
            supported = !!roomAccess(data)
            taken = (data.rooms || []).flatMap(r => [r.id,r.title])
            const title = tt('群聊名称','Group name')
            box.innerHTML = `<label class="ra-field"><span>${title}</span><input class="field ra-name" maxlength="120" autocomplete="off"></label><div class="ra-pick"></div>${workspaceField('', !supported)}`
            name = box.querySelector('.ra-name')
            picker = peoplePicker(box.querySelector('.ra-pick'), { people:roster(app, data.members), chosen:members, all:true, onChange:() => picker && update() })
            workspace = wireSelect(box.querySelector('.ra-workspace'), { options:roomWorkspaces(app.life?.places) })
            ready = true
            picker.draw()
            if (!supported) error.textContent = unsupported()
            picker.find.focus()
        })
        submit.onclick = async () => {
            if (submit.disabled || busy) return
            const input = { title:name.value.trim() || name.placeholder, members:picker.everybody ? null : picker.people.map(p => p.id), workspace:workspace.value }
            busy = true
            error.textContent = ''
            d.inert = true
            try {
                const info = await createRoom(agent,input)
                if (d.isConnected) { answer = info; closeDialog() }
            } catch (e) {
                error.textContent = e.message
            } finally {
                d.inert = false
                busy = false
                update()
            }
        }
    })
}

// Unified Talk group creation dialog backed by POST /api/talk/create_group.
// Keeps legacy `newRoomDialog` untouched for Commons and existing tests.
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

export const canAdd = info => !!info?.can_manage && info.membership_mode === 'explicit'
export const removable = info => info ? info.members.filter(id => canEditMember(info,id)) : []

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

// Each is a write of its own, so who went in stays when a later one is refused.
export function addMembersDialog(app, room, info, presence, onChanged) {
    const inside = new Set(info.members)
    const people = roster(app, presence, info.members).filter(p => !inside.has(p.id))
    const d = dialog(`<h5>${tt('添加成员','Add members')}</h5><div class="ra-pick"></div>${footer(tt('添加','Add'))}`)
    d.classList.add('ra-dialog')
    const submit = d.querySelector('[data-yes]'), error = d.querySelector('.ra-error')
    const picker = peoplePicker(d.querySelector('.ra-pick'), { people, onChange:() => { if (picker) submit.disabled = !picker.people.length } })
    picker.draw()
    picker.find.focus()
    d.querySelector('[data-no]').onclick = closeDialog
    submit.onclick = async () => {
        if (d.inert || submit.disabled) return
        d.inert = true
        error.textContent = ''
        try {
            for (const p of picker.people) await updateRoom(agent, room, 'add_room_member', p.id)
            if (d.isConnected) closeDialog()
        } catch (e) {
            error.textContent = e.message
        } finally {
            d.inert = false
            onChanged()
        }
    }
}

export function manageRoomDialog(app, room, presence, onChanged) {
    const d = dialog(`<h5>${tt('群成员与工作区','Members & workspace')}</h5>
        <div class="ra-state"></div><div class="ra-members"></div>
        <div class="ra-binding"></div>${footer()}`)
    d.classList.add('ra-dialog')
    const state = d.querySelector('.ra-state'), group = d.querySelector('.ra-members')
    const error = d.querySelector('.ra-error'), binding = d.querySelector('.ra-binding')
    d.querySelector('[data-no]').onclick = closeDialog
    state.textContent = tt('加载中…','Loading…')
    function draw(info) {
        if (!d.isConnected) return
        const open = info.membership_mode === 'open_default'
        state.textContent = '#' + (info.title || room) + ' · ' + roomLabel(info)
        const people = roster(app, presence, info.members)
        group.innerHTML = people.map(p => {
            const included = open || info.members.includes(p.id)
            if (!included && !info.can_manage) return ''
            const action = included ? tt('移出','Remove') : tt('添加','Add')
            const control = !canEditMember(info, p.id) ? '' :
                `<button type="button" data-member="${esc(p.id)}" data-action="${included ? 'remove_room_member' : 'add_room_member'}"
                   aria-label="${action} ${esc(p.name || p.id)}">${action}</button>`
            return `<div>${person(p)}${control}</div>`
        }).join('')
        binding.innerHTML = workspaceField(info.workspace,!info.can_manage)
        wireSelect(d.querySelector('.ra-workspace'), { options:roomWorkspaces(app.life?.places),
            onChange:value => change('set_room_workspace',value) })
    }
    async function change(action, value) {
        if (d.inert) return
        d.inert = true
        error.textContent = ''
        try {
            draw(await updateRoom(agent, room, action, value))
        } catch (e) {
            error.textContent = e.message
            try { draw(await readAccess(agent,room)) }
            catch { group.replaceChildren(); binding.replaceChildren() }
        } finally {
            d.inert = false
            onChanged()
        }
    }
    group.onclick = e => {
        const b = e.target.closest('[data-member]')
        if (b) change(b.dataset.action,b.dataset.member)
    }
    readAccess(agent,room).then(draw).catch(e => { state.textContent = e.message })
}
