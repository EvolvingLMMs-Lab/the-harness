// The owner manages a single Commons room. Presence is not a membership grant.
import { agent } from './api.js'
import { esc, tt } from './i18n.js'
import { dialog, closeDialog, radios, selectTriggerHtml, wireSelect } from './ui.js'
import { renderAvatarHtml } from './avatars.js'

const unsupported = () => tt('请更新服务端以指定成员或绑定工作区', 'Update the host to select members or link a workspace')
const conflict = () => tt('群设置已变更，请重新打开核对', 'Room settings changed. Reopen to check.')
const everyone = () => tt('全体成员', 'Everyone')
const selected = () => tt('指定成员', 'Selected members')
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

function person(p) {
    return `${renderAvatarHtml(p,{ size:30 })}<span>${esc(p.name || p.id)}</span><small>@${esc(p.id)}</small>`
}

function workspaceField(value = '', disabled = false) {
    const title = tt('工作区','Workspace')
    return `<div class="ra-field"><span>${title}</span>${selectTriggerHtml({
        value:value || '', cls:'ra-workspace', disabled, attrs:`aria-label="${title}"`,
    })}</div>`
}

function footer(action) {
    return `<div role="alert" class="ra-error"></div>
        <div class="row"><button class="btn quiet" data-no>${action ? tt('取消','Cancel') : tt('完成','Done')}</button>
        ${action ? `<button class="btn" data-yes data-default disabled>${action}</button>` : ''}</div>`
}

export function newRoomDialog(app) {
    return new Promise(resolve => {
        let answer = null, busy = false
        const d = dialog(`<h5>${tt('新建共享群聊','New shared room')}</h5>
            <label><span>${tt('群聊名称','Room name')}</span><input class="field" maxlength="120" autocomplete="off" autofocus></label>
            <div class="ra-mode" role="radiogroup" aria-label="${tt('可见范围','Who has access')}">
                <button type="button" role="radio" aria-checked="true" data-mode="explicit">${selected()}</button>
                <button type="button" role="radio" aria-checked="false" data-mode="open_default">${everyone()}</button>
            </div>
            <div class="ra-members"></div>
            <div class="ra-state" role="status">${tt('加载中…','Loading…')}</div>
            ${workspaceField('', true)}
            ${footer(tt('创建','Create'))}`, { onClose:() => resolve(answer) })
        d.classList.add('ra-dialog')
        const submit = d.querySelector('[data-yes]'), name = d.querySelector('.field')
        const group = d.querySelector('.ra-members'), state = d.querySelector('.ra-state')
        const error = d.querySelector('.ra-error')
        const workspace = wireSelect(d.querySelector('.ra-workspace'), { options:roomWorkspaces(app.life?.places) })
        const restricted = () => d.querySelector('[aria-checked=true]').dataset.mode === 'explicit'
        const chosen = () => [...group.querySelectorAll('input:checked')].map(el => el.value)
        let ready = false, supported = false
        function update() {
            const count = chosen().length
            group.hidden = !supported || !restricted()
            if (ready) state.textContent = restricted()
                ? !supported ? unsupported() : !group.children.length ? tt('暂无伙伴','No partners') : tt(`已选 ${count} 人`, `${count} selected`)
                : tt('本机公共空间全员可见','Visible to everyone in local Commons')
            submit.disabled = busy || !ready || !name.value.trim() || restricted() && (!supported || !count)
        }
        d.querySelector('[data-no]').onclick = closeDialog
        radios(d.querySelector('.ra-mode'), update)
        d.oninput = update
        agent.commons('lounge', { limit:1 }).then(data => {
            if (!d.isConnected) return
            if (!data?.room?.id) { state.textContent = tt('群聊服务未连接','Rooms unavailable'); return }
            supported = !!roomAccess(data)
            ready = true
            if (supported) {
                group.innerHTML = roster(app, data.members).map(p =>
                    `<label class="check"><input type="checkbox" value="${esc(p.id)}">${person(p)}</label>`).join('')
                workspace.setDisabled(false)
            }
            update()
        })
        submit.onclick = async () => {
            if (submit.disabled || busy) return
            const input = { title:name.value, members:restricted() ? chosen() : null, workspace:workspace.value }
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
