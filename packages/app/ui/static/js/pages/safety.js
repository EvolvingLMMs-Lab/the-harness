// Settings › Safety & Defaults (Global): execution permission defaults, fine-grained approval
// rules, global task limits, physical input & privacy guards, and workspace/display defaults.
import { esc, tt, when } from '../i18n.js'
import { on, row, act } from '../ui.js'

export const identity = false

export async function draw(ctx) {
    const pending = await ctx.get('/api/agent/approvals', { identity: ctx.app.identity.id })
    const waiting = (pending && pending.pending) || []
    return ``
        + (waiting.length ? `<div class="lg">${tt('待批准', 'Pending approvals')}</div>` + waiting.map((a) => row({
            title: `${esc(a.what || a.verb)} <span class="code">${esc(a.code)}</span>`,
            sub: esc([a.place, a.expires ? tt(`到 ${when(a.expires, { day: false })}`, `until ${when(a.expires, { day: false })}`) : ''].filter(Boolean).join(' · ')),
            actions: act(tt('去处理', 'Review'), 'permissions-chat', a.chat || 'main'),
        })).join('') : '')
        + ctx.group(tt('权限与审批', 'Permissions & Approvals'), [
            'approvals.mode', 'approvals.timeout_minutes', 'approvals.ask', 'approvals.programs', 'approvals.rules',
        ])
        + ctx.group(tt('任务与并发上限', 'Task limits & Sub-agents'), [
            'limits.max_steps', 'limits.max_minutes', 'session.agents', 'limits.agent_depth', 'workspace.workers',
        ])
        + ctx.group(tt('本机键鼠与隐私', 'Physical input & Privacy'), [
            'physical.level', 'physical.idle_seconds', 'physical.yield_on_user_input', 'physical.corner_stop',
            'physical.rules', 'physical.max_hold_seconds', 'privacy.level', 'privacy.rules',
        ])
        + ctx.group(tt('工作区与环境默认', 'Workspace & Display defaults'), [
            'session.environment', 'computer.mode', 'environments.attach', 'environments.rules',
            'computer.monitor', 'computer.step_limit', 'computer.workspaces', 'computer.record_screen', 'computer.max_side',
            'computer.browser_locale', 'computer.browser_windows', 'computer.chromes', 'computer.browser_display', 'computer.browser_area',
            'computer.displays', 'computer.vm_image', 'computer.display_backend', 'computer.vm_hypervisor',
            'computer.vm_memory', 'computer.vm_cpus', 'computer.vm_accel', 'computer.vm_user',
        ])
}

export function actions(app) {
    on('permissions-chat', async (n) => { await app.openChat(n.dataset.arg) })
}
