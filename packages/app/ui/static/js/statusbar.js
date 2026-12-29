// The row under the composer: the workspace whose window is open (drawn by composer.js), whether its commands need consent, its git
// branch, the context that the model had last in this conversation, and what was spent today.
import { esc, tt, usd } from './i18n.js'
import { $ } from './ui.js'
import { icon } from './icons.js'
import { contextText } from './agent_text.js'
import * as consent from './consent.js'
import { isOwn } from './branches.js'

export const frameHtml = () => `<div class="pg-status" aria-label="${tt('工作区与状态', 'Workspace and status')}">`
    + `<button type="button" class="pick where" data-act="where-pick" data-tip="${tt('工作区', 'Workspace')}"></button>`
    + `<button type="button" class="pick consent" data-act="consent-pick" data-tip="${tt('执行命令', 'Run commands')}" hidden></button>`
    + `<span class="pg-status-meta" role="status"></span></div>`

export function draw(app) {
    const meta = $('.pg-status-meta')
    if (!meta) return
    const rule = $('.pick.consent'), shown = consent.pickHtml(app.identity?.id, app.chat, isOwn(app)) || ''
    if (rule && rule._html !== shown) { rule._html = shown; rule.innerHTML = shown; rule.hidden = !shown }
    const ws = app.workspaceStats || {}
    const day = app.usage.today || {}
    const spent = app.usage.budget_available !== false && day.budget_available !== false ? Number(day.cost_usd) || 0 : 0
    const context = contextText(app.works.get(app.chat) || [])
    const html = (ws.branch ? `<span class="sb sb-branch" data-tip="${esc(ws.folder || ws.branch)}">${icon('branch', 12)}<span>${esc(ws.branch)}</span></span>` : '')
        + '<span class="grow"></span>'
        + (context ? `<span class="sb sb-context"><span>${esc(context)}</span></span>` : '')
        + (spent > 0 ? `<button type="button" class="sb" data-act="settings" data-arg="usage" data-tip="${esc(tt('今日用量', "Today's usage"))}"><span>${usd(spent)}</span></button>` : '')
    if (meta._html !== html) { meta._html = html; meta.innerHTML = html }
}
