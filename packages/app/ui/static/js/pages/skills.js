// Settings › Skills (Global): the built-in and package skills of this computer (/api/app/skills),
// which its own task runs use, and the settings that the catalogue puts on this page.
import { esc, tt } from '../i18n.js'
import { get, post, failed } from '../api.js'
import { empty, on, problem, toast, said, mark, toggle } from '../ui.js'
import { icon } from '../icons.js'
import { sashHtml } from '../sash.js'

export const identity = false
export const split = true

let selected = null // the name of the skill that is shown
let query = ''
let skills = []

export function onOpen(opts) {
    if (opts && opts.skill) selected = opts.skill
}

function highlight(text, lang) {
    if (typeof window !== 'undefined' && window.hljs) {
        try { return window.hljs.highlight(text, { language: lang, ignoreIllegals: true }).value } catch { /* shown as it is */ }
    }
    return esc(text)
}

const state = (s) => (s.problem ? mark(tt('异常', 'problem'), 'failed') : s.locked ? mark(tt('内置', 'built-in'), 'none') : '')

export function skillListHtml(rows, { q = '', selected: shown = null } = {}) {
    const words = q.trim().toLowerCase()
    const hits = rows.filter((s) => !words || `${s.name} ${s.summary || ''} ${s.package || ''}`.toLowerCase().includes(words))
    if (!hits.length) return empty(words ? tt('没有找到', 'Nothing found') : tt('空', 'Empty'))
    return hits.map((s) => `<button type="button" class="cu-item${s.name === shown ? ' on' : ''}${s.on === false ? ' dim' : ''}" data-sk-sel="${esc(s.name)}">`
        + `${icon('command', 14)}<span class="cu-it-main"><b>${esc(s.name)}</b><small>${esc(s.summary || s.package || '')}</small></span>`
        + `${state(s) || (s.on === false ? mark(tt('关', 'off'), 'off') : '')}</button>`).join('')
}

export async function draw(ctx) {
    const got = await ctx.get('/api/app/skills')
    if (!got) {
        skills = []
        return problem(failed.get('/api/app/skills'), { title: tt('读不到技能', 'Failed to load skills'), retry: 'settings' })
    }
    skills = (got.skills || []).filter((s) => s && s.name)
    if (!skills.some((s) => s.name === selected)) selected = skills.length ? skills[0].name : null
    return `<div class="st-policy-strip"><div data-adv-slot></div></div>`
        + `<div class="cu-split st-split-body" data-skills-wb>`
        + `<div class="cu-left"><div class="cu-bar"><input class="field" type="search" data-sk-q value="${esc(query)}" placeholder="${tt('搜索技能', 'Search skills')}" aria-label="${tt('搜索技能', 'Search skills')}"></div>`
        + `<div class="cu-list" data-sk-list></div></div>`
        + sashHtml('custom')
        + `<div class="cu-right" data-sk-detail></div></div>`
}

export function wire(ctx, pane) {
    const wb = pane.querySelector('[data-skills-wb]')
    if (!wb) return
    const list = wb.querySelector('[data-sk-list]'), detail = wb.querySelector('[data-sk-detail]'), field = wb.querySelector('[data-sk-q]')
    const drawList = () => { list.innerHTML = skillListHtml(skills, { q: query, selected }) }
    // The summary is what its file says at its top: it is shown where there is no file to show.
    const drawDetail = async () => {
        const s = skills.find((one) => one.name === selected)
        if (!s) { detail.innerHTML = empty(tt('空', 'Empty')); return }
        const meta = [s.package || '', s.path || ''].filter(Boolean).join(' · ')
        const head = `<div class="cu-ins-head"><div><h3>${esc(s.name)}</h3>${meta ? `<p class="cu-sub">${esc(meta)}</p>` : ''}</div>`
            + `<div class="cu-ins-acts">${state(s)}${!s.locked && !s.problem ? toggle(s.on !== false, tt('启用', 'Enabled'), `data-sk-toggle="${esc(s.name)}"`) : ''}</div></div>`
            + (s.problem ? `<p class="c-failed">${esc(s.problem)}</p>` : '')
        detail.innerHTML = head
        const got = await get('/api/app/skill', { name: s.name, scope: 'global' })
        if (selected !== s.name || !detail.isConnected) return
        if (!got) { detail.innerHTML = head + problem(failed.get('/api/app/skill'), { title: tt('读不到这个技能', 'Failed to load this skill'), retry: 'skill-open' }); return }
        const files = got.files || []
        detail.innerHTML = head + (files.length || !s.summary ? '' : `<p class="cu-sub">${esc(s.summary)}</p>`) + files.filter((f) => f.name === 'SKILL.md' || (f.name.endsWith('.py') && !f.name.startsWith('test')))
            .map((f) => `<div class="vt">${esc(f.name)}</div><pre class="cu-code"><code class="hljs">${highlight(f.text, f.name.endsWith('.py') ? 'python' : 'markdown')}</code></pre>`).join('')
    }
    field.oninput = () => { query = field.value; drawList() }
    wb.onclick = async (e) => {
        const row = e.target.closest('[data-sk-sel]')
        if (row) { selected = row.dataset.skSel; drawList(); return drawDetail() }
        const tog = e.target.closest('[data-sk-toggle]')
        if (!tog) return
        const on = tog.getAttribute('aria-checked') !== 'true'
        const r = await post('/api/app/skills/switch', { name: tog.dataset.skToggle, on })
        if (!r.ok) return said(r)
        toast(on ? tt('已启用', 'Enabled') : tt('已关闭', 'Disabled'))
        return ctx.reload()
    }
    on('skill-open', drawDetail)
    drawList()
    return drawDetail()
}
