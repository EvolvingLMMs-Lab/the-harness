// Settings › Permissions and limits, after Hermes Desktop's Safety and Claude Code's
// /permissions: what an identity may spend a day, and how much it does on its own.
import { tt } from '../i18n.js'
import { post } from '../api.js'
import { toggle, flash, lock } from '../ui.js'

export const identity = true

export async function draw(ctx) {
    const life = await ctx.get('/api/agent/life', { identity: ctx.id })
    const paused = !!(life && life.paused)
    return ``
        + `<div class="lg">${tt('权限模式', 'Permissions')}</div>` + ctx.setting('approvals.mode') + ctx.setting('approvals.timeout_minutes')
        + `<div class="lg">${tt('细粒度审批规则', 'Fine-grained rules')}</div>` + ctx.setting('approvals.ask') + ctx.setting('approvals.programs') + ctx.setting('approvals.rules')
        + `<div class="lg">${tt('额度', 'Limits')}</div>` + ctx.setting('agent.daily_budget') + ctx.setting('agent.reserve') + ctx.setting('agent.daily_calls')
        + ctx.setting('limits.max_steps') + ctx.setting('limits.max_minutes')
        + ctx.group(tt('子代理与并行', 'Sub-agents & concurrency'), ['session.agents', 'limits.agent_depth'])
        + `<div class="lg">${tt('自主运行', 'Autonomous mode')}</div>`
        + `<div class="sr" data-life><div><b>${tt('暂停', 'Paused')}</b></div><div class="ctl">${toggle(paused, tt('暂停', 'Paused'))}</div></div>`
        + ctx.setting('agent.proactive') + ctx.setting('agent.stale_hours')
        + ``
}

export function wire(ctx, pane) {
    const t = pane.querySelector('[data-life] .tog')
    t.onclick = () => {
        if (t.getAttribute('aria-busy') === 'true') return
        const pause = !t.classList.contains('on')
        lock(t, post(pause ? '/api/agent/pause' : '/api/agent/resume', { identity: ctx.id }).then((r) => {
            if (!r.ok) return flash(t.parentElement, r.error || tt('修改失败', 'Failed to update'), { error: true, fix: r.fix || '' })
            t.classList.toggle('on', !!r.data.paused); t.setAttribute('aria-checked', r.data.paused ? 'true' : 'false')
            flash(t.parentElement, tt('已保存', 'Saved'))
            ctx.app.refresh()
        }))
    }
}

export function actions() {}
