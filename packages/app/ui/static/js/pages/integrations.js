// Settings › Integrations (Global): package policy controls plus status summary jumps
// into the Customizations workbench (MCP & Connectors, Packages).
import { esc, tt } from '../i18n.js'
import { row, mark } from '../ui.js'

export const identity = false

const jump = (tab) => `<button type="button" class="lb" data-act="customizations-jump" data-arg="${esc(tab)}">${tt('管理…', 'Manage…')}</button>`

export async function draw(ctx) {
    const [mcp, acp, pkg, host] = await Promise.all([
        ctx.get('/api/app/mcp'),
        ctx.get('/api/app/acp'),
        ctx.get('/api/app/packages'),
        ctx.get('/api/host'),
    ])
    const servers = (mcp && mcp.servers) || []
    const enabledMcp = servers.filter((s) => s.enabled !== false).length
    const agents = (acp && acp.agents) || []
    const pkgs = (pkg && pkg.packages) || []
    const problems = Object.keys((host && host.problems) || {}).length + pkgs.filter((p) => (p.shown || {}).problem).length

    return ''
        + ctx.group(tt('扩展包策略', 'Package policy'), ['packages.auto_install', 'packages.registry'])
        + `<div class="lg">${tt('已连接与已安装', 'Connected & Installed')}</div>`
        + row({
            title: 'MCP',
            sub: esc(servers.length ? servers.slice(0, 4).map((s) => s.title || s.name).join(' · ') : tt('未配置', 'None configured')),
            marks: servers.length ? `<span class="fv">${tt(`${enabledMcp}/${servers.length} 已启用`, `${enabledMcp}/${servers.length} enabled`)}</span>` : '',
            actions: jump('connectors'),
        })
        + row({
            title: esc(tt('外部 agent（ACP）', 'External agents (ACP)')),
            sub: esc(agents.length ? agents.slice(0, 4).map((a) => a.name || a.id).join(' · ') : tt('未连接', 'None connected')),
            marks: agents.length ? `<span class="fv">${tt(`${agents.length} 项`, `${agents.length} total`)}</span>` : '',
            actions: jump('connectors'),
        })
        + row({
            title: esc(tt('扩展包', 'Packages')),
            sub: esc(pkgs.length ? pkgs.slice(0, 4).map((p) => p.name).join(' · ') : tt('暂无已安装扩展包', 'No packages installed')),
            marks: (problems ? mark(tt(`${problems} 异常`, `${problems} problem${problems === 1 ? '' : 's'}`), 'failed') : '')
                + (pkgs.length ? `<span class="fv">${tt(`${pkgs.length} 已安装`, `${pkgs.length} installed`)}</span>` : ''),
            actions: jump('packages'),
        })
}

export function actions() {}
