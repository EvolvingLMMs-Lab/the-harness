// Settings › Computer: the places on this computer an identity works in (project folders, the
// browser, the desktop), how much it does on its own in each, and how it may use the real
// mouse and keyboard. The closest pages of the reference are Hermes Desktop's Workspace and
// Safety; the places and the safety layer's fixed rules are the plan's own.
import { esc, tt } from '../i18n.js'
import { post } from '../api.js'
import { on, dialog, closeDialog, press, confirm, said, toast, row, mark, act, empty } from '../ui.js'

export const identity = true
let c = null
const KIND = { folder: ['项目文件夹', 'Project folder'], browser: ['浏览器', 'Browser'], desktop: ['桌面', 'Desktop'] }
const kind = (k) => (KIND[k] ? tt(KIND[k][0], KIND[k][1]) : k)

export async function draw(ctx) {
    c = ctx
    const got = await ctx.get('/api/agent/places', { identity: ctx.id })
    const places = ((got && got.places) || []).filter((p) => KIND[p.kind])
    return ``
        + `<div class="lg">${tt('已连接的工作区', 'Connected workspaces')}</div>`
        + (places.length ? places.map((p) => row({ title: esc(p.title || p.id), sub: esc([kind(p.kind), p.folder, p.single_body ? tt('同时仅限一个对话使用', 'one chat at a time') : ''].filter(Boolean).join(' · ')),
            marks: mark(p.online === false ? tt('离线', 'offline') : tt('已连接', 'connected'), p.online === false ? 'prop' : 'eff'),
            actions: act(tt('断开', 'Disconnect'), 'computer-disconnect', p.id, { danger: true }) })
            + ctx.setting(`spaces.${p.id}.proactive`, { title: tt(`在“${p.title || p.id}”中自主运行`, `Autonomous mode in "${p.title || p.id}"`), about: '' })).join('')
            : empty(tt('暂无已连接的工作区', 'No connected workspaces'), ''))
        + `<div class="btns">${Object.keys(KIND).map((k) => `<button type="button" class="b" data-act="computer-connect" data-arg="${k}">＋ ${esc(kind(k))}</button>`).join('')}</div>`
        + ctx.group(tt('本机鼠标与键盘', 'Physical mouse and keyboard'), ['physical.level', 'physical.idle_seconds', 'physical.yield_on_user_input', 'physical.corner_stop', 'physical.rules', 'physical.max_hold_seconds'])
        + ctx.group(tt('其他应用窗口', 'Other windows'), ['privacy.level', 'privacy.rules'])
        + ctx.group(tt('新对话默认环境', 'Default workspace'), ['session.environment', 'computer.mode', 'environments.attach', 'environments.rules'])
        + ctx.group(tt('桌面控制', 'Desktop control'), ['computer.monitor', 'computer.step_limit', 'computer.workspaces', 'computer.record_screen', 'computer.max_side'])
        + ctx.group(tt('后台浏览器', 'The background browser'), ['computer.browser_locale', 'computer.browser_windows', 'computer.chromes', 'computer.browser_display', 'computer.browser_area'])
        + ctx.group(tt('独立显示环境', 'Isolated display'), ['computer.displays', 'computer.vm_image', 'computer.display_backend', 'computer.vm_hypervisor', 'computer.vm_memory', 'computer.vm_cpus', 'computer.vm_accel', 'computer.vm_user'])
}

function connect(what) {
    const d = dialog(`<h5>${tt('连接', 'Connect')} · ${esc(kind(what))}</h5>${what === 'folder' ? `<label><span>${tt('文件夹', 'Folder')}</span><input class="field" data-folder placeholder="~/code/project"></label>` : ''}
<label><span>${tt('名称', 'Name')}</span><input class="field" data-title value="${esc(kind(what))}"></label>
<div class="row"><span class="res" role="status"></span><button type="button" class="btn quiet" data-no>${tt('取消', 'Cancel')}</button><button type="button" class="btn" data-default>${tt('连接', 'Connect')}</button></div>`)
    d.querySelector('[data-no]').onclick = closeDialog
    press(d.querySelector('[data-default]'), async () => {
        const folder = d.querySelector('[data-folder]')
        const r = await post('/api/agent/places', { identity: c.id, action: 'connect', kind: what, id: `${what}-${Date.now().toString(36)}`, title: d.querySelector('[data-title]').value, ...(folder ? { folder: folder.value } : {}) })
        if (!r.ok) { d.querySelector('.res').innerHTML = `<span class="c-failed">✕ ${esc(r.error)}</span>${r.fix ? `<small class="fix">${esc(r.fix)}</small>` : ''}`; return }
        closeDialog(); toast(tt('已连接', 'Connected'))
        await c.app.refresh(); c.reload()
    })
}

export function actions() {
    on('computer-connect', (n) => connect(n.dataset.arg))
    on('computer-disconnect', async (n) => {
        if (!(await confirm({ title: tt('断开此工作区？', 'Disconnect this workspace?'), text: tt('将不再在此工作区执行任务；已有对话与记录会保留。', 'Tasks will no longer run here; existing chats and history are kept.'), yes: tt('断开', 'Disconnect'), danger: true }))) return
        const r = await post('/api/agent/places', { identity: c.id, action: 'disconnect', place: n.dataset.arg })
        if (!r.ok) return said(r)
        await c.app.refresh(); c.reload()
    })
}
