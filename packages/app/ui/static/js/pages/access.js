// Settings › Tools & Access (Identity): per-bot access control matrix consuming
// mode & capability labels directly from the backend SSOT (`catalog` on /api/agent/access).
import { esc, tt, language } from '../i18n.js'
import { post, failed } from '../api.js'
import { row, mark, toggle, empty, problem, toast, said, selectTriggerHtml, wireSelect } from '../ui.js'
import { allowsAccessItem, allowsAccessCapability } from '../bot_access.js'
import { createPartnerPageStore, isStalePartnerContext } from '../settings_logic.js'

export const identity = true
const pageStore = createPartnerPageStore(() => ({ snap: null }))

function localized(obj, fallback = '') {
    if (!obj || typeof obj !== 'object') return String(fallback || '')
    const lang = language()
    return String(obj[lang] || obj.en || obj.zh || fallback || '')
}

function modeOptionsOf(snap) {
    const raw = snap && snap.catalog && Array.isArray(snap.catalog.modes) ? snap.catalog.modes : []
    if (raw.length) {
        return raw.map((m) => ({ value: m.value, label: localized(m, m.value) }))
    }
    return [
        { value: 'all', label: tt('默认继承全局', 'Inherit global') },
        { value: 'selected', label: tt('仅允许勾选', 'Selected only') },
    ]
}

export async function draw(ctx) {
    const partnerId = ctx.id
    const snap = await ctx.get('/api/agent/access', { identity: partnerId })
    if (!snap) {
        pageStore.set(partnerId, { snap: null })
        return problem(failed.get('/api/agent/access'), { title: tt('无法加载访问权限', 'Failed to load access policy'), retry: 'settings' })
    }
    pageStore.set(partnerId, { snap })
    if (ctx.claim) ctx.claim('access.mode')
    const identRow = ((ctx.app && ctx.app.identities) || []).find((i) => i.id === partnerId)
    const retired = !!(identRow && identRow.moved)
    const readOnly = retired || ctx.canWriteIdentity === false
    const pol = snap.access || { mode: 'all', mcp: { allow: [], deny: [] }, skills: { allow: [], deny: [] }, capabilities: {} }
    const mode = pol.mode === 'selected' ? 'selected' : 'all'
    const modeOpts = modeOptionsOf(snap)
    const modeLabel = (modeOpts.find((o) => o.value === mode) || modeOpts[0]).label
    const modeSpec = ctx.spec ? ctx.spec('access.mode') : null
    const modeTitle = localized(modeSpec && modeSpec.title, tt('新增全局工具与技能', 'New global tools & skills'))

    const mcps = (snap.mcp_servers || []).filter((s) => s && s.name)
    const mcpGranted = mcps.filter((s) => s.enabled !== false && allowsAccessItem(pol, 'mcp', s.name)).length

    const gSkills = (snap.global_skills || []).filter((s) => s && s.name && !s.locked)
    const globalSkillNames = new Set(gSkills.map((s) => s.name))
    const skillGranted = gSkills.filter((s) => s.on !== false && !s.problem && allowsAccessItem(pol, 'skills', s.name)).length
    const learned = (snap.learned_skills || []).filter((s) => s && s.name && !s.archived)

    const caps = snap.capabilities || {}
    const capSpecs = (snap.catalog && Array.isArray(snap.catalog.capabilities) ? snap.catalog.capabilities : [])

    const defaultRow = `<div class="lg">${tt('默认策略', 'Default access')}</div>`
        + `<div class="sr${readOnly ? ' is-readonly' : ''}" data-acc-mode-row><div><b id="sr-acc-mode">${esc(modeTitle)}</b></div>`
        + `<div class="ctl">${selectTriggerHtml({ cls: 'field', value: mode, label: modeLabel, disabled: readOnly, attrs: `aria-labelledby="sr-acc-mode" data-acc-mode${readOnly ? ' aria-disabled="true"' : ''}` })}</div></div>`

    const mcpRows = mcps.length
        ? mcps.map((s) => {
            const globalOff = s.enabled === false
            const allowed = !globalOff && allowsAccessItem(pol, 'mcp', s.name)
            const toolsMeta = s.tools_all != null ? tt(`${s.tools_on ?? s.tools_all} 个工具`, `${s.tools_on ?? s.tools_all} tool${(s.tools_on ?? s.tools_all) === 1 ? '' : 's'}`) : ''
            const sub = [toolsMeta, globalOff ? tt('全局已关闭', 'off globally') : s.state || ''].filter(Boolean).join(' · ')
            const targetTitle = s.title || s.name
            return row({
                title: esc(targetTitle),
                sub: esc(sub),
                marks: globalOff ? mark(tt('全局关闭', 'global off'), 'off') : '',
                actions: toggle(allowed, targetTitle, `data-acc-item="mcp" data-name="${esc(s.name)}" data-label="${esc(targetTitle)}"${globalOff || readOnly ? ' disabled aria-disabled="true"' : ''}`),
            })
        }).join('')
        : empty(tt('暂无 MCP 服务', 'No MCP servers'), '')

    const skillRows = gSkills.length
        ? gSkills.map((s) => {
            const hasProblem = Boolean(s.problem)
            const globalOff = s.on === false
            const unavailable = hasProblem || globalOff
            const allowed = !unavailable && allowsAccessItem(pol, 'skills', s.name)
            const origin = s.package || (s.origin && s.origin.from) || (s.source === 'built-in' ? tt('内置', 'built-in') : s.path || '')
            const sub = [
                origin,
                hasProblem ? String(s.problem) : '',
                globalOff ? tt('全局已关闭', 'off globally') : '',
            ].filter(Boolean).join(' · ')
            const marks = (hasProblem ? mark(tt('异常', 'problem'), 'failed') : '')
                + (globalOff ? mark(tt('全局关闭', 'global off'), 'off') : '')
            return row({
                title: esc(s.name),
                sub: esc(sub),
                marks,
                actions: toggle(allowed, s.name, `data-acc-item="skills" data-name="${esc(s.name)}" data-label="${esc(s.name)}"${unavailable || readOnly ? ' disabled aria-disabled="true"' : ''}`),
            })
        }).join('')
        : empty(tt('暂无全局技能', 'No global skills'), '')

    const learnedRows = learned.length
        ? learned.map((s) => {
            const promoted = globalSkillNames.has(s.name)
            const sub = [s.evidence || '', s.uses ? tt(`使用 ${s.uses} 次`, `${s.uses} use${s.uses === 1 ? '' : 's'}`) : ''].filter(Boolean).join(' · ')
            return row({
                title: esc(s.name),
                sub: esc(sub),
                marks: promoted ? mark(tt('已全局共享', 'shared globally'), 'eff') : '',
                actions: readOnly
                    ? ''
                    : `<button type="button" class="lb" data-acc-promote="${esc(s.name)}">${promoted ? tt('更新全局副本', 'Update global') : tt('共享到全局', 'Share to Global')}</button>`,
            })
        }).join('')
        : empty(tt('暂无习得技能', 'No learned skills'), '')

    const capRows = capSpecs.map((spec) => {
        const key = spec.id
        const globalOff = caps[key] && caps[key].global_on === false
        const on = !globalOff && allowsAccessCapability(pol, key)
        const title = localized(spec.title, key)
        const sub = globalOff ? localized(spec.global_off_note, tt('全局已关闭', 'off globally')) : String(spec.tag || key)
        return row({
            title: esc(title),
            sub: esc(sub),
            marks: globalOff ? mark(tt('全局关闭', 'global off'), 'off') : '',
            actions: toggle(on, title, `data-acc-cap="${esc(key)}" data-label="${esc(title)}"${globalOff || readOnly ? ' disabled aria-disabled="true"' : ''}`),
        })
    }).join('')

    return `<div data-access-page>`
        + defaultRow
        + `<div class="lg"><span>${tt('MCP 服务', 'MCP servers')} (${mcpGranted}/${mcps.length})</span><button type="button" class="lb" data-act="settings-jump" data-arg="connectors">${tt('管理 MCP…', 'Manage MCP…')}</button></div>`
        + mcpRows
        + `<div class="lg"><span>${tt('全局技能', 'Global skills')} (${skillGranted}/${gSkills.length})</span></div>`
        + skillRows
        + `<div class="lg"><span>${esc(tt(`${ctx.name || partnerId} 习得技能`, `Learned by ${ctx.name || partnerId}`))} (${learned.length})</span></div>`
        + learnedRows
        + `<div class="lg"><span>${tt('系统能力', 'System capabilities')}</span></div>`
        + capRows
        + `</div>`
}

export function wire(ctx, pane) {
    const partnerId = ctx.id
    const partnerName = ctx.name || partnerId
    const snap = pageStore.get(partnerId).snap
    if (!snap) return
    const stale = () => (typeof ctx.isStale === 'function' ? ctx.isStale() : isStalePartnerContext(partnerId, ctx.app?.identity?.id))
    const identRow = ((ctx.app && ctx.app.identities) || []).find((i) => i.id === partnerId)
    const readOnly = Boolean(identRow && identRow.moved) || ctx.canWriteIdentity === false

    const modeBtn = pane.querySelector('[data-acc-mode]')
    if (modeBtn && !readOnly && !modeBtn.disabled) {
        const modeOpts = modeOptionsOf(snap)
        wireSelect(modeBtn, {
            options: modeOpts,
            value: (snap.access && snap.access.mode) || 'all',
            align: 'end',
            onChange: async (nextMode) => {
                const targetLabel = (modeOpts.find((o) => o.value === nextMode) || {}).label || nextMode
                const r = await post('/api/agent/access', { identity: partnerId, action: 'set_mode', mode: nextMode })
                if (stale()) return
                if (!r.ok) {
                    said(r, tt(`权限更新失败：${partnerName} · ${targetLabel}`, `Failed to update access: ${partnerName} · ${targetLabel}`))
                    return ctx.reload()
                }
                toast(tt(`已更新权限：${partnerName} · ${targetLabel}`, `Access updated: ${partnerName} · ${targetLabel}`))
                return ctx.reload()
            },
        })
    }

    const root = pane.querySelector('[data-access-page]')
    if (!root || readOnly) return
    root.onclick = async (e) => {
        const itemBtn = e.target.closest('[data-acc-item]')
        if (itemBtn && !itemBtn.disabled) {
            const domain = itemBtn.dataset.accItem
            const name = itemBtn.dataset.name
            const targetLabel = itemBtn.dataset.label || name
            const nextAllowed = itemBtn.getAttribute('aria-checked') !== 'true'
            itemBtn.disabled = true
            const r = await post('/api/agent/access', { identity: partnerId, action: 'set_item', domain, name, allowed: nextAllowed })
            itemBtn.disabled = false
            if (stale()) return
            if (!r.ok) {
                said(r, tt(`权限更新失败：${partnerName} · ${targetLabel}`, `Failed to update access: ${partnerName} · ${targetLabel}`))
                return ctx.reload()
            }
            toast(tt(`已更新权限：${partnerName} · ${targetLabel}`, `Access updated: ${partnerName} · ${targetLabel}`))
            return ctx.reload()
        }
        const capBtn = e.target.closest('[data-acc-cap]')
        if (capBtn && !capBtn.disabled) {
            const capability = capBtn.dataset.accCap
            const targetLabel = capBtn.dataset.label || capability
            const nextAllowed = capBtn.getAttribute('aria-checked') !== 'true'
            capBtn.disabled = true
            const r = await post('/api/agent/access', { identity: partnerId, action: 'set_capability', capability, allowed: nextAllowed })
            capBtn.disabled = false
            if (stale()) return
            if (!r.ok) {
                said(r, tt(`权限更新失败：${partnerName} · ${targetLabel}`, `Failed to update access: ${partnerName} · ${targetLabel}`))
                return ctx.reload()
            }
            toast(tt(`已更新权限：${partnerName} · ${targetLabel}`, `Access updated: ${partnerName} · ${targetLabel}`))
            return ctx.reload()
        }
        const promBtn = e.target.closest('[data-acc-promote]')
        if (promBtn && !promBtn.disabled) {
            const name = promBtn.dataset.accPromote
            promBtn.disabled = true
            const r = await post('/api/agent/access', { identity: partnerId, action: 'promote_skill', name })
            promBtn.disabled = false
            if (stale()) return
            if (!r.ok) {
                said(r, tt(`共享失败：${partnerName} · ${name}`, `Failed to share: ${partnerName} · ${name}`))
                return ctx.reload()
            }
            toast(tt(`已共享到全局：${partnerName} · ${name}`, `Shared to Global: ${partnerName} · ${name}`))
            return ctx.reload()
        }
    }
}

export function actions() {}
