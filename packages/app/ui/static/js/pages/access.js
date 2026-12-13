// Settings › Tools & Access (Identity): per-bot access control matrix for
// Default Access policy (Inherit global / Selected only), Global MCP Servers,
// Global Skills, Bot-Learned Skills (with Share to Global), and System Capabilities.
import { esc, tt, evidence } from '../i18n.js'
import { post, failed } from '../api.js'
import { row, mark, toggle, empty, problem, toast, said, confirm, dialog, closeDialog, selectTriggerHtml, wireSelect } from '../ui.js'
import { allowsAccessItem, allowsAccessCapability } from '../bot_access.js'
import { formatSkillDiffHtml, skillMetaText } from './skills.js'

export const identity = true
let lastSnap = null

export async function draw(ctx) {
    const snap = await ctx.get('/api/agent/access', { identity: ctx.id })
    if (!snap) {
        lastSnap = null
        return problem(failed.get('/api/agent/access'), { title: tt('无法加载访问权限', 'Failed to load access policy'), retry: 'settings' })
    }
    lastSnap = snap
    const identRow = ((ctx.app && ctx.app.identities) || []).find((i) => i.id === ctx.id)
    const retired = !!(identRow && identRow.moved)
    const pol = snap.access || { mode: 'all', mcp: { allow: [], deny: [] }, skills: { allow: [], deny: [] }, capabilities: {} }
    const mode = pol.mode === 'selected' ? 'selected' : 'all'
    const modeLabel = mode === 'selected' ? tt('仅允许勾选', 'Selected only') : tt('默认继承全局', 'Inherit global')

    const mcps = (snap.mcp_servers || []).filter((s) => s && s.name)
    const mcpGranted = mcps.filter((s) => s.enabled !== false && allowsAccessItem(pol, 'mcp', s.name)).length

    const gSkills = (snap.global_skills || []).filter((s) => s && s.name && !s.locked)
    const skillGranted = gSkills.filter((s) => s.on !== false && allowsAccessItem(pol, 'skills', s.name)).length

    const learned = (snap.learned_skills || []).filter((s) => s && s.name)
    const caps = snap.capabilities || {}

    const defaultRow = `<div class="lg">${tt('默认策略', 'Default access')}</div>`
        + `<div class="sr" data-acc-mode-row><div><b id="sr-acc-mode">${tt('新增全局工具与技能', 'New global tools & skills')}</b></div>`
        + `<div class="ctl">${selectTriggerHtml({ cls: 'field', value: mode, label: modeLabel, attrs: `aria-labelledby="sr-acc-mode" data-acc-mode${retired ? ' disabled' : ''}` })}</div></div>`

    const mcpRows = mcps.length
        ? mcps.map((s) => {
            const globalOff = s.enabled === false
            const allowed = !globalOff && allowsAccessItem(pol, 'mcp', s.name)
            const toolsMeta = s.tools_all != null ? tt(`${s.tools_on ?? s.tools_all} 个工具`, `${s.tools_on ?? s.tools_all} tool${(s.tools_on ?? s.tools_all) === 1 ? '' : 's'}`) : ''
            const sub = [toolsMeta, globalOff ? tt('全局已关闭', 'off globally') : s.state || ''].filter(Boolean).join(' · ')
            return row({
                title: esc(s.title || s.name),
                sub: esc(sub),
                marks: globalOff ? mark(tt('全局关闭', 'global off'), 'off') : '',
                actions: toggle(allowed, s.title || s.name, `data-acc-item="mcp" data-name="${esc(s.name)}"${globalOff || retired ? ' disabled' : ''}`),
            })
        }).join('')
        : empty(tt('暂无 MCP 服务', 'No MCP servers'), '')

    const skillRows = gSkills.length
        ? gSkills.map((s) => {
            const globalOff = s.on === false || !!s.problem
            const allowed = !globalOff && allowsAccessItem(pol, 'skills', s.name)
            const sub = [s.package || (s.origin && s.origin.from) || (s.source === 'built-in' ? tt('内置', 'built-in') : s.path || ''), globalOff ? tt('全局已关闭', 'off globally') : ''].filter(Boolean).join(' · ')
            return row({
                title: esc(s.name),
                sub: esc(sub),
                marks: globalOff ? mark(tt('全局关闭', 'global off'), 'off') : '',
                actions: toggle(allowed, s.name, `data-acc-item="skills" data-name="${esc(s.name)}"${globalOff || retired ? ' disabled' : ''}`),
            })
        }).join('')
        : empty(tt('暂无全局技能', 'No global skills'), '')

    const learnedRows = learned.length
        ? learned.map((s) => {
            const ev = evidence(s.evidence)
            const alreadyGlobal = gSkills.some((g) => g.name === s.name)
            const sub = [skillMetaText(ctx.app, s), tt(`${s.uses ?? 0} 次使用`, `${s.uses ?? 0} uses`)].filter(Boolean).join(' · ')
            return row({
                title: esc(s.name),
                sub: esc(sub),
                marks: mark(ev.text, ev.cls) + (s.archived ? mark(tt('已归档', 'archived'), 'off') : s.waiting ? mark(tt('待批准', 'pending'), 'prop') : ''),
                actions: retired ? ''
                    : (!s.archived ? `<button type="button" class="lb" data-acc-promote="${esc(s.name)}">${alreadyGlobal ? tt('同步至全局', 'Update global') : tt('共享至全局', 'Share to Global')}</button>` : '')
                        + `<button type="button" class="lb" data-acc-inspect="${esc(s.name)}">${tt('查看…', 'Inspect…')}</button>`
                        + (s.waiting ? `<button type="button" class="lb" data-acc-sk="approve" data-name="${esc(s.name)}">${tt('批准', 'Approve')}</button>` : '')
                        + (s.archived || s.loaded === false
                            ? `<button type="button" class="lb" data-acc-sk="restore" data-name="${esc(s.name)}">${tt('恢复', 'Restore')}</button>`
                            : `<button type="button" class="lb" data-acc-sk="undo" data-name="${esc(s.name)}">${tt('撤销', 'Undo')}</button>`)
                        + `<button type="button" class="lb" data-acc-sk="diff" data-name="${esc(s.name)}">${tt('差异', 'Diff')}</button>`,
            })
        }).join('')
        : empty(tt('暂无习得技能', 'No learned skills'), '')

    const capDefs = [
        ['web_search', tt('联网搜索', 'Web search'), caps.web_search && caps.web_search.global_on === false ? tt('全局已关闭', 'off in General') : 'search()'],
        ['browser', tt('后台浏览器', 'Background browser'), caps.browser && caps.browser.global_on === false ? tt('未安装扩展包', 'package not installed') : 'browser'],
        ['desktop', tt('桌面控制', 'Computer control'), caps.desktop && caps.desktop.global_on === false ? tt('未安装扩展包', 'package not installed') : 'computer'],
        ['subagents', tt('子代理', 'Sub-agents'), caps.subagents && caps.subagents.global_on === false ? tt('全局层数为 0', 'depth 0 in Safety') : 'agents'],
    ]
    const capRows = capDefs.map(([key, title, sub]) => {
        const globalOff = caps[key] && caps[key].global_on === false
        const on = !globalOff && allowsAccessCapability(pol, key)
        return row({
            title: esc(title),
            sub: esc(sub),
            marks: globalOff ? mark(tt('全局关闭', 'global off'), 'off') : '',
            actions: toggle(on, title, `data-acc-cap="${key}"${globalOff || retired ? ' disabled' : ''}`),
        })
    }).join('')

    return `<div data-access-page>`
        + defaultRow
        + `<div class="lg"><span>${tt('MCP 服务', 'MCP servers')} (${mcpGranted}/${mcps.length})</span><button type="button" class="lb" data-act="settings-jump" data-arg="mcp">${tt('管理 MCP…', 'Manage MCP…')}</button></div>`
        + mcpRows
        + `<div class="lg"><span>${tt('全局技能', 'Global skills')} (${skillGranted}/${gSkills.length})</span><button type="button" class="lb" data-act="settings-jump" data-arg="skills">${tt('管理技能…', 'Manage Skills…')}</button></div>`
        + skillRows
        + `<div class="lg"><span>${esc(tt(`${ctx.name} 习得技能`, `Learned by ${ctx.name}`))} (${learned.length})</span></div>`
        + learnedRows
        + `<div class="lg"><span>${tt('系统能力', 'System capabilities')}</span></div>`
        + capRows
        + `</div>`
}

export function wire(ctx, pane) {
    if (!lastSnap) return
    const modeBtn = pane.querySelector('[data-acc-mode]')
    if (modeBtn && !modeBtn.disabled) {
        const modeOpts = [
            { value: 'all', label: tt('默认继承全局', 'Inherit global') },
            { value: 'selected', label: tt('仅允许勾选', 'Selected only') },
        ]
        wireSelect(modeBtn, {
            options: modeOpts,
            value: (lastSnap.access && lastSnap.access.mode) || 'all',
            align: 'end',
            onChange: async (nextMode) => {
                const r = await post('/api/agent/access', { identity: ctx.id, action: 'set_mode', mode: nextMode })
                if (!r.ok) return said(r)
                toast(tt('已保存', 'Saved'))
                return ctx.reload()
            },
        })
    }

    const root = pane.querySelector('[data-access-page]')
    if (!root) return
    root.onclick = async (e) => {
        const itemBtn = e.target.closest('[data-acc-item]')
        if (itemBtn && !itemBtn.disabled) {
            const domain = itemBtn.dataset.accItem
            const name = itemBtn.dataset.name
            const nextAllowed = itemBtn.getAttribute('aria-checked') !== 'true'
            itemBtn.disabled = true
            const r = await post('/api/agent/access', { identity: ctx.id, action: 'set_item', domain, name, allowed: nextAllowed })
            itemBtn.disabled = false
            if (!r.ok) return said(r)
            toast(tt('已更新权限', 'Access updated'))
            return ctx.reload()
        }
        const capBtn = e.target.closest('[data-acc-cap]')
        if (capBtn && !capBtn.disabled) {
            const capability = capBtn.dataset.accCap
            const nextAllowed = capBtn.getAttribute('aria-checked') !== 'true'
            capBtn.disabled = true
            const r = await post('/api/agent/access', { identity: ctx.id, action: 'set_capability', capability, allowed: nextAllowed })
            capBtn.disabled = false
            if (!r.ok) return said(r)
            toast(tt('已更新权限', 'Access updated'))
            return ctx.reload()
        }
        const promBtn = e.target.closest('[data-acc-promote]')
        if (promBtn) {
            const name = promBtn.dataset.accPromote
            promBtn.disabled = true
            const r = await post('/api/agent/access', { identity: ctx.id, action: 'promote_skill', name })
            promBtn.disabled = false
            if (!r.ok) return said(r)
            toast(tt(`已共享至全局：${name}`, `Shared to Global: ${name}`))
            return ctx.reload()
        }
        const inspBtn = e.target.closest('[data-acc-inspect]')
        if (inspBtn) {
            const name = inspBtn.dataset.accInspect
            if (ctx.app && ctx.app.openSettings) {
                ctx.app.openSettings('skills', { skillKey: `learned:${ctx.id}:${name}` })
            }
            return
        }
        const skBtn = e.target.closest('[data-acc-sk]')
        if (skBtn) {
            const action = skBtn.dataset.accSk, name = skBtn.dataset.name
            if (action === 'delete' && !(await confirm({ title: tt(`删除技能 ${name}？`, `Delete skill ${name}?`), text: tt('该技能将不再加载。', 'This skill will no longer be loaded.'), yes: tt('删除', 'Delete'), danger: true }))) return
            const r = await post('/api/agent/learned', { identity: ctx.id, action, name })
            if (!r.ok) return said(r)
            if (action === 'diff') {
                const txt = ((r.data.result || r.data).diff) || ''
                const d = dialog(`<h5>${tt('差异', 'Diff')} · ${esc(name)}</h5>` + (txt ? `<pre class="logtail">${formatSkillDiffHtml(txt)}</pre>` : `<p class="say">${tt('暂无历史版本差异。', 'No previous version diff.')}</p>`) + `<div class="row"><button type="button" class="btn" data-default data-dismiss>${tt('关闭', 'Close')}</button></div>`)
                d.classList.add('wide'); d.querySelector('[data-default]').onclick = closeDialog
                return
            }
            toast(tt('已更新', 'Updated'))
            return ctx.reload()
        }
    }
}

export function actions() {}
