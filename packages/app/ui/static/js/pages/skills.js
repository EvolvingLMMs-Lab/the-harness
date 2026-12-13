// Settings › Skills (Global): Global & Package Skills, Skill Sources (+ Source…),
// per-skill Bot Access picker, Bot-Learned Skills (with 1-click Share to Global), and Shared Libraries.
import { esc, tt, evidence, when } from '../i18n.js'
import { get, post, failed } from '../api.js'
import { empty, loading, problem, toast, said, confirm, dialog, closeDialog, mark, toggle, act } from '../ui.js'
import { icon } from '../icons.js'
import { sashHtml } from '../sash.js'
import { botAccessSummary, botAccessPillHtml, openBotAccessMenu } from '../bot_access.js'
import { openSourceAddDialog, setConnectorsCtx } from './connectors.js'

export const identity = false
export const split = true

let selectedKey = null // "global:<name>" | "learned:<identity>:<name>"
let skillQuery = ''
let sourcesOpen = false
let lastState = null

export function onOpen(opts) {
    if (!opts) return
    if (opts.skillKey) selectedKey = opts.skillKey
    else if (opts.skill && opts.identity) selectedKey = `learned:${opts.identity}:${opts.skill}`
    else if (opts.skill) selectedKey = `global:${opts.skill}`
}

function highlight(text, lang) {
    if (typeof window !== 'undefined' && window.hljs) {
        try {
            if (lang && window.hljs.getLanguage(lang)) return window.hljs.highlight(text, { language: lang, ignoreIllegals: true }).value
            return window.hljs.highlightAuto(text).value
        } catch { /* fallback */ }
    }
    return esc(text)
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

function globalMetaText(s) {
    const parts = []
    if (s.package) parts.push(s.package)
    else if (s.origin && s.origin.from) parts.push(s.origin.from)
    else if (s.origin && s.origin.from_identity) parts.push(tt(`来自 ${s.origin.from_name || s.origin.from_identity}`, `from ${s.origin.from_name || s.origin.from_identity}`))
    else if (s.source === 'built-in') parts.push(tt('内置', 'built-in'))
    if (s.path) parts.push(s.path)
    return parts.join(' · ')
}

export async function draw(ctx) {
    setConnectorsCtx(ctx)
    const [accessSnap, srcSnap] = await Promise.all([
        ctx.get('/api/agent/access', { all_learned: 1 }),
        ctx.get('/api/agent/skill_sources'),
    ])
    if (!accessSnap) {
        lastState = null
        return problem(failed.get('/api/agent/access'), { title: tt('无法加载技能列表', 'Failed to load skills'), retry: 'settings' })
    }
    const globalSkills = (accessSnap.global_skills || []).filter((s) => s && s.name)
    const learnedSkills = (accessSnap.all_learned_skills || []).filter((s) => s && s.name)
    const identities = accessSnap.identities || []
    const sources = (srcSnap && srcSnap.sources) || []
    const shared = (srcSnap && srcSnap.shared && srcSnap.shared.length ? srcSnap.shared : accessSnap.shared_libraries) || []

    const entries = [
        ...globalSkills.map((s) => ({ kind: 'global', key: `global:${s.name}`, data: s })),
        ...learnedSkills.map((s) => ({ kind: 'learned', key: `learned:${s.identity}:${s.name}`, data: s })),
    ]
    if (selectedKey && !entries.some((e) => e.key === selectedKey)) {
        const bare = String(selectedKey).replace(/^(global|learned):/, '')
        const fallback = entries.find((e) => e.data.name === bare)
        selectedKey = fallback ? fallback.key : null
    }
    if (!selectedKey && entries.length) selectedKey = entries[0].key
    lastState = { globalSkills, learnedSkills, entries, identities, sources, shared }

    return `<div class="cu-split st-split-body" data-skills-wb>`
        + `<div class="cu-left">`
        + `<div class="cu-bar">`
        + `<input class="field" type="search" data-sk-q value="${esc(skillQuery)}" placeholder="${tt('搜索技能…', 'Search skills…')}">`
        + `<button type="button" class="b" data-sk-add-src>${icon('plus', 13)}${tt('来源', 'Source')}</button>`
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
    const app = ctx.app || {}
    const listEl = wb.querySelector('[data-sk-list]')
    const detailEl = wb.querySelector('[data-sk-detail]')

    const drawList = () => {
        const { globalSkills, learnedSkills, identities, sources, shared } = lastState
        const q = skillQuery.trim().toLowerCase()
        const matchGlobal = (s) => !q || `${s.name} ${s.summary || ''} ${s.package || ''} ${(s.origin && s.origin.from) || ''}`.toLowerCase().includes(q)
        const matchLearned = (s) => !q || `${s.name} ${s.description || ''} ${s.identity_name || s.identity || ''}`.toLowerCase().includes(q)
        const gFiltered = globalSkills.filter(matchGlobal)
        const lFiltered = learnedSkills.filter(matchLearned)

        const sourcesHtml = sources.length
            ? `<details class="cu-src-fold"${sourcesOpen ? ' open' : ''} data-sk-sources-fold>`
                + `<summary>${tt('技能来源', 'Sources')} (${sources.length})</summary>`
                + sources.map((s) => `<div class="cu-src-row">`
                    + `<div class="cu-src-main"><b title="${esc(s.from)}">${esc(s.from)}</b><small>${tt(`${(s.skills || []).length} 个技能`, `${(s.skills || []).length} skill${(s.skills || []).length === 1 ? '' : 's'}`)}${s.checked ? ` · ${when(s.checked)}` : ''}</small></div>`
                    + `<div class="cu-src-acts">${act(tt('更新', 'Update'), 'source-update', s.id)}${act(tt('移除', 'Remove'), 'source-remove', s.id, { danger: true })}</div>`
                    + `</div>`).join('')
                + `</details>`
            : ''

        const globalHtml = `<div class="cu-sec">${tt('全局技能', 'Global')} (${gFiltered.length})</div>`
            + (gFiltered.length
                ? gFiltered.map((s) => {
                    const key = `global:${s.name}`
                    const ba = !s.locked ? botAccessSummary(identities, 'skills', s.name) : null
                    const sub = [s.summary || '', ba ? ba.label : ''].filter(Boolean).join(' · ')
                    return `<button type="button" class="cu-item${key === selectedKey ? ' on' : ''}${s.on === false ? ' dim' : ''}" data-sk-sel="${esc(key)}">`
                        + `${icon('command', 14)}<span class="cu-it-main"><b>${esc(s.name)}</b><small>${esc(sub)}</small></span>`
                        + `${s.problem ? mark(tt('异常', 'problem'), 'failed') : s.on === false ? mark(tt('关', 'off'), 'off') : s.locked ? mark(tt('内置', 'built-in'), 'none') : ''}`
                        + `</button>`
                }).join('')
                : empty(q ? tt('没有匹配的技能', 'No matching skills') : tt('暂无全局技能', 'No global skills'), ''))

        const learnedHtml = lFiltered.length
            ? `<div class="cu-sec">${tt('Ghost Bot 习得', 'Learned by Bots')} (${lFiltered.length})</div>`
                + lFiltered.map((s) => {
                    const key = `learned:${s.identity}:${s.name}`
                    const sub = [s.identity_name || s.identity, s.description || ''].filter(Boolean).join(' · ')
                    return `<button type="button" class="cu-item${key === selectedKey ? ' on' : ''}${s.archived ? ' dim' : ''}" data-sk-sel="${esc(key)}">`
                        + `${icon('command', 14)}<span class="cu-it-main"><b>${esc(s.name)}</b><small>${esc(sub)}</small></span>`
                        + `${s.archived ? mark(tt('已归档', 'archived'), 'off') : s.waiting ? mark(tt('待批准', 'pending'), 'prop') : ''}`
                        + `</button>`
                }).join('')
            : ''

        const sharedHtml = shared.length
            ? `<div class="cu-sec">${tt('共享只读库', 'Shared libraries')}</div>`
                + shared.map((l) => {
                    const sub = [l.path || l.folder || '', l.entries !== undefined ? tt(`${l.entries} 项`, `${l.entries} entries`) : ''].filter(Boolean).join(' · ')
                    return `<div class="cu-item static">${icon('folder', 14)}<span class="cu-it-main"><b>${esc(l.name || l)}</b><small>${esc(sub)}</small></span></div>`
                }).join('')
            : ''

        listEl.innerHTML = sourcesHtml + globalHtml + learnedHtml + sharedHtml
        const fold = listEl.querySelector('[data-sk-sources-fold]')
        if (fold) fold.ontoggle = () => { sourcesOpen = fold.open }
    }

    const drawDetail = async () => {
        const cur = lastState.entries.find((e) => e.key === selectedKey) || null
        if (!cur) {
            detailEl.innerHTML = empty(tt('选择一个技能', 'Select a skill'), '')
            return
        }
        detailEl.innerHTML = loading()
        const reqKey = cur.key
        if (cur.kind === 'global') {
            const s = cur.data
            const files = s.path ? await get('/api/app/skill', { scope: 'global', name: s.name }) : null
            if (selectedKey !== reqKey) return
            const list = (files && files.files) || []
            const meta = globalMetaText(s)
            const canToggle = !s.locked && !s.problem
            const canDelete = s.source === 'global'
            detailEl.innerHTML = `<div class="cu-ins-head">`
                + `<div><h3>${esc(s.name)}</h3>${s.summary ? `<p class="cu-sub">${esc(s.summary)}</p>` : ''}${meta ? `<p class="cu-sub">${esc(meta)}</p>` : ''}</div>`
                + `<div class="cu-ins-acts">`
                + `${s.problem ? mark(tt('异常', 'problem'), 'failed') : ''}`
                + `${!s.locked ? botAccessPillHtml(lastState.identities, 'skills', s.name, { disabled: s.on === false }) : mark(tt('内置', 'built-in'), 'none')}`
                + `${canToggle ? toggle(s.on !== false, tt('启用', 'Enabled'), `data-sk-global-toggle="${esc(s.name)}"`) : ''}`
                + `${canDelete ? `<button type="button" class="b quiet danger" data-sk-global-del="${esc(s.name)}">${tt('删除', 'Delete')}</button>` : ''}`
                + `</div></div>`
                + (s.problem ? `<p class="c-failed">${esc(s.problem)}</p>` : '')
                + list.map((f) => {
                    const lang = f.name.endsWith('.py') ? 'python' : f.name.endsWith('.toml') ? 'ini' : 'markdown'
                    return `<div class="vt">${esc(f.name)}</div><pre class="cu-code"><code class="hljs">${highlight(f.text, lang)}</code></pre>`
                }).join('')
            return
        }

        const s = cur.data
        const files = await get('/api/app/skill', { identity: s.identity, name: s.name })
        if (selectedKey !== reqKey) return
        const e = evidence(s.evidence)
        const doc = files && (files.files || []).find((f) => f.name === 'SKILL.md')
        const prog = files && (files.files || []).find((f) => f.name.endsWith('.py') && !f.name.startsWith('test'))
        const meta = skillMetaText(app, s)
        const src = s.source || {}
        const statusMark = s.archived ? mark(tt('已归档', 'archived'), 'off') : s.waiting ? mark(tt('待批准', 'pending'), 'prop') : ''
        const alreadyGlobal = lastState.globalSkills.some((g) => g.name === s.name)
        detailEl.innerHTML = `<div class="cu-ins-head">`
            + `<div><h3>${esc(s.name)}</h3>`
            + `<p class="cu-sub">${esc([s.identity_name || s.identity, s.description || ''].filter(Boolean).join(' · '))}</p>`
            + `${meta ? `<p class="cu-sub">${esc(meta)}</p>` : ''}</div>`
            + `<div class="cu-ins-acts">`
            + `${mark(e.text, e.cls)}${statusMark}`
            + `<span class="fv">${tt(`使用 ${s.uses ?? 0} 次`, `${s.uses ?? 0} uses`)}</span>`
            + `${!s.archived ? `<button type="button" class="b" data-sk-promote="${esc(s.name)}" data-sk-id="${esc(s.identity)}">${alreadyGlobal ? tt('同步至全局', 'Update global') : tt('共享至全局', 'Share to Global')}</button>` : ''}`
            + `${src.chat && !src.expired && s.identity === (app.identity && app.identity.id) ? `<button type="button" class="b quiet" data-sk-chat="${esc(src.chat)}">${tt('打开来源对话', 'Open chat')}</button>` : ''}`
            + `${s.waiting ? `<button type="button" class="b" data-sk-act="approve" data-sk="${esc(s.name)}" data-sk-id="${esc(s.identity)}">${tt('批准', 'Approve')}</button>` : ''}`
            + `${s.archived || s.loaded === false
                ? `<button type="button" class="b" data-sk-act="restore" data-sk="${esc(s.name)}" data-sk-id="${esc(s.identity)}">${tt('恢复', 'Restore')}</button>`
                : `<button type="button" class="b quiet" data-sk-act="undo" data-sk="${esc(s.name)}" data-sk-id="${esc(s.identity)}">${tt('撤销上一版', 'Undo')}</button>`}`
            + `<button type="button" class="b quiet" data-sk-act="diff" data-sk="${esc(s.name)}" data-sk-id="${esc(s.identity)}">${tt('差异', 'Diff')}</button>`
            + `<button type="button" class="b quiet danger" data-sk-act="delete" data-sk="${esc(s.name)}" data-sk-id="${esc(s.identity)}">${tt('删除', 'Delete')}</button>`
            + `</div></div>`
            + (doc ? `<div class="vt">SKILL.md</div><pre class="cu-code"><code class="hljs">${highlight(doc.text, 'markdown')}</code></pre>` : '')
            + (prog ? `<div class="vt">${esc(prog.name)}</div><pre class="cu-code"><code class="hljs">${highlight(prog.text, 'python')}</code></pre>` : '')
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
        if (e.target.closest('[data-sk-add-src]')) {
            setConnectorsCtx(ctx)
            openSourceAddDialog()
            return
        }
        const baBtn = e.target.closest('[data-bot-access="skills"]')
        if (baBtn) {
            openBotAccessMenu(baBtn, {
                identities: lastState.identities,
                currentId: app.identity && app.identity.id,
                domain: 'skills',
                name: baBtn.dataset.item,
                onUpdated: () => ctx.reload(),
            })
            return
        }
        const togBtn = e.target.closest('[data-sk-global-toggle]')
        if (togBtn) {
            const name = togBtn.dataset.skGlobalToggle
            const nextOn = togBtn.getAttribute('aria-checked') !== 'true'
            const r = await post('/api/app/skills/switch', { name, on: nextOn })
            if (!r.ok) return said(r)
            toast(nextOn ? tt('已启用', 'Enabled') : tt('已关闭', 'Disabled'))
            return ctx.reload()
        }
        const gdel = e.target.closest('[data-sk-global-del]')
        if (gdel) {
            const name = gdel.dataset.skGlobalDel
            if (!(await confirm({ title: tt(`删除全局技能 ${name}？`, `Delete global skill ${name}?`), text: tt('所有 Ghost Bot 将不再加载该技能。', 'No Ghost Bot will load this skill.'), yes: tt('删除', 'Delete'), danger: true }))) return
            const r = await post('/api/agent/skill_sources', { action: 'delete_global_skill', name })
            if (!r.ok) return said(r)
            selectedKey = null
            toast(tt('已删除', 'Deleted'))
            return ctx.reload()
        }
        const prom = e.target.closest('[data-sk-promote]')
        if (prom) {
            const name = prom.dataset.skPromote, identId = prom.dataset.skId
            prom.disabled = true
            const r = await post('/api/agent/access', { identity: identId, action: 'promote_skill', name })
            prom.disabled = false
            if (!r.ok) return said(r)
            selectedKey = `global:${(r.data && r.data.result && r.data.result.name) || name}`
            toast(tt(`已共享至全局：${name}`, `Shared to Global: ${name}`))
            return ctx.reload()
        }
        const chatBtn = e.target.closest('[data-sk-chat]')
        if (chatBtn) {
            if (app.openChat) await app.openChat(chatBtn.dataset.skChat)
            return
        }
        const ab = e.target.closest('[data-sk-act]')
        if (!ab) return
        const actName = ab.dataset.skAct, name = ab.dataset.sk, identId = ab.dataset.skId
        if (actName === 'delete') {
            if (!(await confirm({ title: tt(`删除技能 ${name}？`, `Delete skill ${name}?`), text: tt('该技能将不再加载。', 'This skill will no longer be loaded.'), yes: tt('删除', 'Delete'), danger: true }))) return
        }
        const r = await post('/api/agent/learned', { identity: identId, action: actName, name })
        if (!r.ok) return said(r)
        if (actName === 'diff') {
            const txt = ((r.data.result || r.data).diff) || ''
            const d = dialog(`<h5>${tt('差异', 'Diff')} · ${esc(name)}</h5>` + (txt ? `<pre class="logtail">${formatSkillDiffHtml(txt)}</pre>` : `<p class="say">${tt('暂无历史版本差异。', 'No previous version diff.')}</p>`) + `<div class="row"><button type="button" class="btn" data-default data-dismiss>${tt('关闭', 'Close')}</button></div>`)
            d.classList.add('wide'); d.querySelector('[data-default]').onclick = closeDialog
            return
        }
        if (actName === 'delete') selectedKey = null
        toast(tt('已更新', 'Updated'))
        return ctx.reload()
    }

    drawList()
    drawDetail()
}

export function actions() {}
