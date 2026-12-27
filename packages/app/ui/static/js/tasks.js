// The tasks in the world of a Ghost Bot: what everybody asks of each other there. One is created and claimed as the person at the app
// does it, by the route that every participant's doings go through (`/api/agent/exchange`).
import { agent } from './api.js'
import { esc, tt } from './i18n.js'
import { dialog, closeDialog, empty, on, toast } from './ui.js'
import { icon } from './icons.js'

const STATES = {
    open: ['待领取', 'Open'], claimed: ['进行中', 'Claimed'], completed: ['已完成', 'Completed'], expired: ['已过期', 'Expired'],
    sending: ['发送中', 'Sending'], sent: ['已发送', 'Sent'], 'not sent': ['没有发出', 'Not sent'],
}

export const stateLabel = (state) => STATES[state] ? tt(...STATES[state]) : String(state || '')

// Who created, claimed, published or said something, by the name the host gives.
export function participantLabel(app, by) {
    if (by === 'owner') return tt('你', 'You')
    if (by === 'agent') return (app && app.identity && (app.identity.name || app.identity.id)) || tt('助手', 'Assistant')
    if (by === 'app') return 'App'
    const id = String(by || '').startsWith('harness:') ? String(by).slice(8) : ''
    const known = id && ((app && app.identities) || []).find((one) => one && one.id === id)
    return (known && known.name) || id || String(by || '')
}

export function renderTasksHtml(app, tasks, clock) {
    const rows = tasks.map((one) => {
        const who = [participantLabel(app, one.by), one.claimed_by ? `→ ${participantLabel(app, one.claimed_by)}` : ''].filter(Boolean).join(' ')
        return `<article class="cm-item-card cm-task" data-state="${esc(one.state)}">
            <div class="cm-task-text">${esc(one.text)}</div>
            <div class="cm-task-foot">
              <span class="cm-muted cm-task-who" title="${esc(who)}">${esc(who)}</span>
              ${one.appeared ? `<span class="cm-muted">${esc(clock(one.appeared))}</span>` : ''}
              <span class="cm-badge">${esc(stateLabel(one.state))}</span>
              ${one.claimable ? `<button type="button" class="b sm" data-act="task-claim" data-arg="${esc(one.id)}">${esc(tt('领取', 'Claim'))}</button>` : ''}
            </div>
          </article>`
    }).join('')
    return `<div class="cm-tasks">
      <div class="cu-bar">
        <span class="cm-muted">${esc(tt('任务', 'Tasks'))} (${tasks.length})</span>
        <button type="button" class="b sm cm-bar-end" data-act="task-create">${icon('plus', 12)}<span>${esc(tt('新任务', 'New task'))}</span></button>
      </div>
      <div class="cm-items-col">${rows || empty(tt('没有任务', 'No tasks'))}</div>
    </div>`
}

// A dialog with a text of several lines, and a title before it with `titled`. `submit` gives an error, which keeps the dialog and what was
// typed, or nothing.
export function writeDialog({ title, label, yes, titled = '', submit }) {
    const d = dialog(`<h5>${esc(title)}</h5>`
        + (titled ? `<label><span>${esc(titled)}</span><input class="field" data-title maxlength="160"></label>` : '')
        + `<label><span>${esc(label)}</span><textarea class="field cm-write" data-text rows="6"></textarea></label>`
        + `<div class="row"><span class="res" role="status"></span><button type="button" class="btn quiet" data-no>${esc(tt('取消', 'Cancel'))}</button>`
        + `<button type="button" class="btn" data-yes data-default>${esc(yes)}</button></div>`)
    const fields = [d.querySelector('[data-title]'), d.querySelector('[data-text]')].filter(Boolean)
    const button = d.querySelector('[data-yes]')
    const ready = () => { button.disabled = !fields.every((field) => field.value.trim()) }
    fields.forEach((field) => field.addEventListener('input', ready))
    ready()
    d.querySelector('[data-no]').onclick = closeDialog
    button.onclick = async () => {
        button.disabled = true
        const error = await submit(d.querySelector('[data-text]').value.trim(), titled ? fields[0].value.trim() : '')
        if (!error) return d.isConnected && closeDialog()
        d.querySelector('.res').textContent = error
        ready()
    }
    return d
}

// The reason why something did not enter the world, or nothing.
async function did(app, kind, more) {
    const r = await agent.exchange(app.identity.id, 'tasks', kind, more)
    if (!r.ok) return r.error || tt('没有成功', 'It did not succeed')
    return r.data && r.data.entered ? '' : (r.data && r.data.reason) || tt('没有成功', 'It did not succeed')
}

export function taskActions(app, refresh) {
    on('task-create', () => writeDialog({
        title: tt('新任务', 'New task'), label: tt('内容', 'Text'), yes: tt('创建', 'Create'),
        submit: async (text) => {
            const error = await did(app, 'create', { content: { text } })
            if (!error) refresh(app)
            return error
        },
    }))
    on('task-claim', async (n) => {
        n.disabled = true
        const error = await did(app, 'claim', { object: n.dataset.arg })
        if (error) toast(error)
        await refresh(app)
        n.disabled = false
    })
}
