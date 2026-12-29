// Customize › Budget: the 24-hour limit of the model and what of it is available now.
import { esc, tt, word } from '../i18n.js'
import { get, post, failed } from '../api.js'
import { press, flash, lock, problem } from '../ui.js'
import { quotaText, quotaLimit } from '../settings_logic.js'
import { QUOTA_DOLLARS } from '../words.js'

export const identity = true
const LIMIT = () => word('quota', 'limit')
const [LEAST, MOST] = QUOTA_DOLLARS

// What of the quota changes by itself or by a change: the row below the limit. Nothing is left of no limit.
const quotaRows = (quota) => (quota.limit == null ? '' : `<div class="sr"><div><b>${word('quota', 'left')}</b></div><div class="ctl"><span class="ro">${esc(quotaText(quota).left)}</span>`
    + `<button type="button" class="b" data-quota-fill>${word('quota', 'fill')}</button></div></div>`)

export function quotaSection(quota) {
    if (!quota) return problem(failed.get('/api/agent/usage'), { title: tt('读不到额度', 'Failed to load the budget'), retry: 'settings' })
    return `<div class="sr" data-quota><div><b>${LIMIT()} (US$)</b></div><div class="ctl">`
        + `<input type="number" min="${LEAST}" max="${MOST}" step="1" data-quota-limit value="${quota.limit ?? ''}" placeholder="${word('quota', 'none')}" aria-label="${LIMIT()} (US$)"></div></div>`
        + `<div data-quota-left>${quotaRows(quota)}</div>`
}

function wireQuota(ctx, pane) {
    const input = pane.querySelector('[data-quota-limit]')
    if (!input) return
    const left = pane.querySelector('[data-quota-left]')
    let kept = input.value
    const change = async (body, holder) => {
        const r = await post('/api/agent/usage', { identity: ctx.id, ...body })
        if (!r.ok) return flash(holder, r.error || tt('修改失败', 'Failed to update'), { error: true, fix: r.fix || '' })
        const quota = r.data.quota
        input.value = kept = String(quota.limit ?? '')
        left.innerHTML = quotaRows(quota)
        wireFill()
        flash(body.fill ? left.querySelector('.ctl') : holder, tt('已保存', 'Saved'))
        ctx.app.refresh()
    }
    const wireFill = () => press(left.querySelector('[data-quota-fill]'), (e) => change({ fill: true }, e.target.parentElement))
    input.onchange = () => {
        const holder = input.parentElement
        const limit = input.validity?.badInput ? undefined : quotaLimit(input.value)
        if (limit === undefined) return flash(holder, word('quota', 'range', { least: LEAST, most: MOST }), { error: true })
        if (String(limit ?? '') === kept) return
        return lock(input, change({ limit }, holder))
    }
    input.onkeydown = (e) => { if (e.key === 'Enter') input.blur() }
    wireFill()
}

export async function draw(ctx) {
    return quotaSection((await get('/api/agent/usage', { identity: ctx.id }))?.quota)
}

export function wire(ctx, pane) {
    wireQuota(ctx, pane)
}
