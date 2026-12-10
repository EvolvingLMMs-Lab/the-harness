// Settings › Channels & Sources (Identity): compact status summary jumping into
// Customizations › MCP & Connectors (or Packages when no channel package is installed).
import { esc, tt } from '../i18n.js'
import { row, mark } from '../ui.js'

export const identity = true

export async function draw(ctx) {
    const [ch, sources] = await Promise.all([
        ctx.get('/api/agent/channels', { identity: ctx.id }),
        ctx.get('/api/agent/skill_sources', { identity: ctx.id }),
    ])
    const identRow = ((ctx.app && ctx.app.identities) || []).find((i) => i.id === ctx.id)
    const retired = !!(identRow && identRow.moved)
    const jump = (tab) => (retired
        ? ''
        : `<button type="button" class="lb" data-act="customizations-jump" data-arg="${esc(tab)}" data-identity="${esc(ctx.id)}">${tt('管理…', 'Manage…')}</button>`)

    const accounts = (ch && ch.channels) || []
    const loggedIn = accounts.filter((a) => a.state === 'logged_in').length
    const pending = accounts.reduce((n, a) => n + ((a.pending || []).length), 0)
    const hasKinds = !!((ch && ch.kinds) || []).length
    const chSub = accounts.length
        ? accounts.slice(0, 4).map((a) => a.title || a.account).join(' · ')
        : (hasKinds ? tt('暂无已连接渠道', 'No channels connected') : tt('尚未安装渠道扩展包', 'No channel packages installed'))

    const srcList = (sources && sources.sources) || []

    return `<div class="lg">${tt('渠道与来源', 'Channels & Sources')}</div>`
        + row({
            title: esc(tt('渠道', 'Channels')),
            sub: esc(chSub),
            marks: (pending ? mark(tt(`${pending} 待批准`, `${pending} pending`), 'prop') : '')
                + (accounts.length ? `<span class="fv">${tt(`${loggedIn}/${accounts.length} 已连接`, `${loggedIn}/${accounts.length} connected`)}</span>` : ''),
            actions: jump(accounts.length || hasKinds ? 'connectors' : 'packages'),
        })
        + row({
            title: esc(tt('技能来源', 'Skill sources')),
            sub: esc(srcList.length ? srcList.slice(0, 3).map((s) => s.from).join(' · ') : tt('暂无技能来源', 'No skill sources')),
            marks: srcList.length ? `<span class="fv">${tt(`${srcList.length} 个来源`, `${srcList.length} source${srcList.length === 1 ? '' : 's'}`)}</span>` : '',
            actions: jump('connectors'),
        })
}

export function actions() {}
