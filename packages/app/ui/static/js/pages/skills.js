// Settings › Skills (Global): global built-in & package skills (/api/app/skills),
// global Skill Sources (/api/agent/skill_sources), and Shared read-only libraries.
// Per-partner learned skills live in Customize › Tools & Access.
import { esc, tt, when } from '../i18n.js'
import { post, failed } from '../api.js'
import { empty, problem, toast, said, mark, toggle, act } from '../ui.js'
import { icon } from '../icons.js'
import { sashHtml } from '../sash.js'
import { openSourceAddDialog, setConnectorsCtx } from './connectors.js'

export const identity = false
export const split = true

let selectedKey = null // "pkg:<name>"
let skillQuery = ''
let sourcesOpen = false
let lastState = null

export function onOpen(opts) {
    if (!opts) return
    if (opts.skillKey) selectedKey = opts.skillKey
    else if (opts.skill) selectedKey = `pkg:${opts.skill}`
}

export function formatSkillDiffHtml(text) {
    return String(text || '').split(/\r?\n/).map((l) => {
        const cls = l.startsWith('+') && !l.startsWith('+++') ? 'add' : l.startsWith('-') && !l.startsWith('---') ? 'del' : ''
        return cls ? `<span class="${cls}">${esc(l)}</span>` : esc(l)
    }).join('\n')
}

export function skillMetaText(app, s) {
    if (!s) return ''
    const parts = []
    const src = s.source || {}
    if (typeof src === 'object' && (src.chat || src.from || src.source)) {
        const row = src.chat && Array.isArray(app && app.chats) ? app.chats.find((x) => x.chat === src.chat) : null
        const where = src.chat
            ? (row ? (row.kind === 'main' ? tt('主对话', 'Main conversation') : row.title) : (src.chat === 'main' ? tt('主对话', 'Main conversation') : src.chat))
            : (src.from || src.source)
        const origin = [
            `${tt('来自', 'from')} ${where}`,
            src.time ? when(src.time) : '',
            src.expired ? tt('原始记录已过期', 'raw record expired') : '',
        ].filter(Boolean).join(' · ')
        if (origin) parts.push(origin)
    }
    if (s.success_rate !== null && s.success_rate !== undefined) {
        parts.push(tt(`完成率 ${Math.round(s.success_rate * 100)}%`, `${Math.round(s.success_rate * 100)}% done`))
    }
    if (s.file) parts.push(s.file)
    if (s.instructions_only) parts.push(tt('仅说明', 'instructions only'))
    return parts.join(' · ')
}

export async function draw(ctx) {
    setConnectorsCtx(ctx)
    const [appSk, srcSnap] = await Promise.all([
        ctx.get('/api/app/skills'),
        ctx.get('/api/agent/skill_sources'),
    ])
    if (!appSk && !srcSnap) {
        lastState = null
        return problem(failed.get('/api/app/skills') || failed.get('/api/agent/skill_sources'), { title: tt('无法加载技能列表', 'Failed to load skills'), retry: 'settings' })
    }
    const pkgSkills = ((appSk && appSk.skills) || []).filter((s) => s && s.name)
    const sources = (srcSnap && srcSnap.sources) || []
    const shared = (srcSnap && srcSnap.shared) || []
    const canWrite = ctx.canWriteGlobal !== false

    const entries = pkgSkills.map((s) => ({ kind: 'pkg', key: `pkg:${s.name}`, data: s }))
    if (selectedKey && !entries.some((e) => e.key === selectedKey)) {
        const bare = String(selectedKey).replace(/^(pkg|learned):/, '')
        const fallback = entries.find((e) => e.data.name === bare)
        selectedKey = fallback ? fallback.key : null
    }
    if (!selectedKey && entries.length) selectedKey = entries[0].key
    lastState = { pkgSkills, entries, sources, shared, canWrite }

    return `<div class="cu-split st-split-body" data-skills-wb>`
        + `<div class="cu-left">`
        + `<div class="cu-bar">`
        + `<input class="field" type="search" data-sk-q value="${esc(skillQuery)}" placeholder="${tt('搜索技能…', 'Search skills…')}">`
        + `<button type="button" class="b" data-sk-add-src${canWrite ? '' : ' disabled aria-disabled="true"'}>${icon('plus', 13)}${tt('来源', 'Source')}</button>`
        + `</div>`
        + `<div class="cu-list" data-sk-list></div>`
        + `</div>`
        + sashHtml('custom')
        + `<div class="cu-right" data-sk-detail></div>`
        + `</div>`
}

export function wire(ctx, pane) {
    const wb = pane.querySelector('[data-skills-wb]')
    if (!wb || !lastState) return
    const listEl = wb.querySelector('[data-sk-list]')
    const detailEl = wb.querySelector('[data-sk-detail]')

    const drawList = () => {
        const { pkgSkills, sources, shared, canWrite } = lastState
        const q = skillQuery.trim().toLowerCase()
        const matchPkg = (s) => !q || `${s.name} ${s.summary || ''} ${s.package || ''}`.toLowerCase().includes(q)
        const pFiltered = pkgSkills.filter(matchPkg)

        const sourcesHtml = sources.length
            ? `<details class="cu-src-fold"${sourcesOpen ? ' open' : ''} data-sk-sources-fold>`
                + `<summary>${tt('技能来源', 'Sources')} (${sources.length})</summary>`
                + sources.map((s) => `<div class="cu-src-row">`
                    + `<div class="cu-src-main"><b title="${esc(s.from)}">${esc(s.from)}</b><small>${tt(`${(s.skills || []).length} 个技能`, `${(s.skills || []).length} skill${(s.skills || []).length === 1 ? '' : 's'}`)}${s.checked ? ` · ${when(s.checked)}` : ''}</small></div>`
                    + (canWrite ? `<div class="cu-src-acts">${act(tt('更新', 'Update'), 'source-update', s.id)}${act(tt('移除', 'Remove'), 'source-remove', s.id, { danger: true })}</div>` : '')
                    + `</div>`).join('')
                + `</details>`
            : ''

        const pkgHtml = `<div class="cu-sec">${tt('内置与扩展包', 'Built-in & Packages')} (${pFiltered.length})</div>`
            + (pFiltered.length
                ? pFiltered.map((s) => {
                    const key = `pkg:${s.name}`
                    return `<button type="button" class="cu-item${key === selectedKey ? ' on' : ''}${s.on === false ? ' dim' : ''}" data-sk-sel="${esc(key)}">`
                        + `${icon('command', 14)}<span class="cu-it-main"><b>${esc(s.name)}</b><small>${esc(s.summary || s.package || '')}</small></span>`
                        + `${s.problem ? mark(tt('异常', 'problem'), 'failed') : s.on === false ? mark(tt('关', 'off'), 'off') : s.locked ? mark(tt('内置', 'built-in'), 'none') : ''}`
                        + `</button>`
                }).join('')
                : empty(q ? tt('没有匹配的技能', 'No matching skills') : tt('暂无全局技能', 'No global skills'), ''))

        const sharedHtml = shared.length
            ? `<div class="cu-sec">${tt('共享只读库', 'Shared libraries')}</div>`
                + shared.map((l) => {
                    const sub = [l.path || l.folder || '', l.entries !== undefined ? tt(`${l.entries} 项`, `${l.entries} entries`) : ''].filter(Boolean).join(' · ')
                    return `<div class="cu-item static">${icon('folder', 14)}<span class="cu-it-main"><b>${esc(l.name || l)}</b><small>${esc(sub)}</small></span></div>`
                }).join('')
            : ''

        listEl.innerHTML = sourcesHtml + pkgHtml + sharedHtml
        const fold = listEl.querySelector('[data-sk-sources-fold]')
        if (fold) fold.ontoggle = () => { sourcesOpen = fold.open }
    }

    const drawDetail = () => {
        const cur = lastState.entries.find((e) => e.key === selectedKey) || null
        if (!cur) {
            detailEl.innerHTML = empty(tt('选择一个技能', 'Select a skill'), '')
            return
        }
        const s = cur.data
        const meta = [s.package || (s.source === 'built-in' ? tt('内置', 'built-in') : ''), s.path || ''].filter(Boolean).join(' · ')
        const canToggle = !s.locked && !s.problem && lastState.canWrite
        detailEl.innerHTML = `<div class="cu-ins-head">`
            + `<div><h3>${esc(s.name)}</h3>${s.summary ? `<p class="cu-sub">${esc(s.summary)}</p>` : ''}${meta ? `<p class="cu-sub">${esc(meta)}</p>` : ''}</div>`
            + `<div class="cu-ins-acts">`
            + `${s.problem ? mark(tt('异常', 'problem'), 'failed') : s.locked ? mark(tt('内置', 'built-in'), 'none') : ''}`
            + `${canToggle ? toggle(s.on !== false, tt('启用', 'Enabled'), `data-sk-pkg-toggle="${esc(s.name)}"`) : ''}`
            + `</div></div>`
            + (s.problem ? `<p class="c-failed">${esc(s.problem)}</p>` : '')
    }

    const qIn = wb.querySelector('[data-sk-q]')
    if (qIn) qIn.oninput = () => { skillQuery = qIn.value; drawList() }

    wb.onclick = async (e) => {
        const sel = e.target.closest('[data-sk-sel]')
        if (sel) {
            selectedKey = sel.dataset.skSel
            drawList()
            drawDetail()
            return
        }
        const addSrc = e.target.closest('[data-sk-add-src]')
        if (addSrc && !addSrc.disabled) {
            setConnectorsCtx(ctx)
            openSourceAddDialog()
            return
        }
        const togBtn = e.target.closest('[data-sk-pkg-toggle]')
        if (togBtn && !togBtn.disabled) {
            const name = togBtn.dataset.skPkgToggle
            const nextOn = togBtn.getAttribute('aria-checked') !== 'true'
            const r = await post('/api/app/skills/switch', { name, on: nextOn })
            if (!r.ok) return said(r)
            toast(nextOn ? tt('已启用', 'Enabled') : tt('已关闭', 'Disabled'))
            return ctx.reload()
        }
    }

    drawList()
    drawDetail()
}

export function actions() {}
