// Customize › Budget: the 24-hour limit of the model and what is left of it, and the pause of the partner.
import { esc, tt, word } from '../i18n.js'
import { get, post, failed } from '../api.js'
import { press, confirm, toggle, flash, lock, problem } from '../ui.js'
import { quotaText, quotaLimit } from '../settings_logic.js'
import { QUOTA_DOLLARS } from '../words.js'

export const identity = true
const LIMIT = () => word('quota', 'limit')
const [LEAST, MOST] = QUOTA_DOLLARS

// What of the quota changes by itself or by a change: the row below the limit. Nothing is left of no limit.
const quotaRows = (quota) => (quota.limit == null ? '' : `<div class="sr"><div><b>${word('quota', 'left')}</b></div><div class="ctl"><span class="ro">${esc(quotaText(quota).left)}</span>`
    + `<button type="button" class="b" data-quota-fill>${word('quota', 'fill')}</button></div></div>`)

export function quotaSection(quota) {
    if (!quota) return problem(failed.get('/api/agent/usage'), { title: tt('无法加载额度', 'Failed to load the budget'), retry: 'settings' })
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

export function pauseSection(life) {
    if (typeof life?.paused !== 'boolean') return problem(failed.get('/api/agent/life'), { title: tt('无法加载运行状态', 'Failed to load whether it runs'), retry: 'settings' })
    return `<div class="sr" data-life><div><b>${word('pause', 'pause')}</b></div><div class="ctl">${toggle(life.paused, word('pause', 'pause'))}</div></div>`
}

export async function draw(ctx) {
    const [life, usage] = await Promise.all([
        get('/api/agent/life', { identity: ctx.id }),
        get('/api/agent/usage', { identity: ctx.id }),
    ])
    return quotaSection(usage?.quota) + pauseSection(life)
}

export function wire(ctx, pane) {
    wireQuota(ctx, pane)
    for (const t of pane.querySelectorAll('[data-life] .tog')) {
        t.onclick = () => {
            if (t.getAttribute('aria-busy') === 'true') return
            const pause = t.getAttribute('aria-checked') !== 'true'
            return lock(t, (async () => {
                if (pause && !await confirm({ title: word('pause', 'ask'),
                    text: word('pause', 'cost'),
                    yes: word('pause', 'pause'), danger: true })) return
                const r = await post(pause ? '/api/agent/pause' : '/api/agent/resume', { identity: ctx.id })
                if (!r.ok) return flash(t.parentElement, r.error || tt('修改失败', 'Failed to update'), { error: true, fix: r.fix || '' })
                const checked = r.data.paused
                t.classList.toggle('on', checked)
                t.setAttribute('aria-checked', String(checked))
                flash(t.parentElement, tt('已保存', 'Saved'))
                ctx.app.refresh()
            })())
        }
    }
}
