// Settings › Packages, after Hermes Desktop's Capabilities and its skills catalog: what is
// installed, each with a switch, an update and a removal; below it the registry to search,
// with one click to install. Installing shows that it is at work and says what came of it; a
// package from outside the registry is installed only after the page showed what it brings.
import { esc, tt } from '../i18n.js'
import { get, post, failed } from '../api.js'
import { $, on, confirm, said, toast, row, mark, act, empty, loading, problem } from '../ui.js'
import { icon } from '../icons.js'
import * as updates from '../package_updates.js'
import { packageRows } from '../modules_workbench_logic.js'

export const identity = false
let c = null
let query = ''
let asking = null
let installed = new Set()
let updateable = []

const updatesHtml = () => updates.updateHtml(updates.last(), act(tt('重试', 'Retry'), 'package-update-again', ''))

export async function draw(ctx) {
    c = ctx
    const [st, host] = await Promise.all([ctx.get('/api/app/packages'), ctx.get('/api/host')])
    if (!st) return problem(failed.get('/api/app/packages'), { title: tt('读不到扩展包', 'Failed to load packages'), retry: 'settings' })
    const rows = st.packages || []
    installed = new Set(rows.map((p) => p.name))
    updateable = packageRows(rows).filter((p) => p.updateable).map((p) => p.name)
    const left = Object.entries((host && host.problems) || {})
    return ``
        + ctx.setting('packages.auto_install') + ctx.setting('packages.registry')
        + `<div class="lg">${tt('已安装', 'Installed')}</div><div data-pk-up>${updatesHtml()}</div>`
        + left.map(([name, why]) => row({ title: esc(name), sub: esc(why), marks: mark(tt('未加载', 'not loaded'), 'failed') })).join('')
        + (rows.length ? rows.map((p) => {
            const shown = p.shown || {}
            return row({ title: `${esc(p.name)} <span class="ver">${esc(p.version || '')}</span>`, sub: esc(shown.problem || p.summary || shown.summary || ''),
                marks: (shown.problem ? mark(tt('有问题', 'problem'), 'failed') : '') + (p.link ? mark(tt('链接到文件夹', 'linked folder'), 'none') : '') + (p.enabled === false ? mark(tt('已停用', 'off'), 'off') : ''),
                actions: act(p.enabled === false ? tt('启用', 'Enable') : tt('停用', 'Disable'), 'package-enable', p.name, { more: `data-on="${p.enabled === false ? 1 : 0}"` })
                    + (!updateable.includes(p.name) ? '' : act(tt('更新', 'Update'), 'package-update', p.name)) + act(tt('移除', 'Remove'), 'package-remove', p.name, { danger: true }) })
        }).join('') + (updateable.length ? `<div class="btns"><button type="button" class="b" data-act="package-update" data-arg=""${updates.updating() ? ' disabled' : ''}>${icon('retry', 14)}${tt('全部更新', 'Update all')}</button></div>` : '')
            : empty(tt('空', 'Empty')))
        + `<div class="lg">${tt('目录', 'Registry')}</div>`
        + `<div class="finder"><input type="search" id="pkg-q" value="${esc(query)}" placeholder="${tt('搜索', 'Search')}" aria-label="${tt('搜索扩展包', 'Search packages')}"></div><div id="pkg-results" aria-live="polite">${loading(tt('正在加载目录…', 'Loading registry…'))}</div>`
        + `<div class="lg">${tt('从别处安装', 'Install from elsewhere')}</div>`
        + `<div class="finder"><input type="text" id="pkg-source" spellcheck="false" placeholder="${tt('文件夹、压缩包地址或 github:OWNER/REPO', 'Folder, archive address or github:OWNER/REPO')}" aria-label="${tt('来源', 'Source')}"><button type="button" class="b" data-act="package-install-source">${tt('安装…', 'Install…')}</button></div><div id="pkg-status" role="status"></div>`
}

async function search() {
    const box = $('#pkg-results'); if (!box) return
    const asked = query
    const got = await get('/api/app/packages/search', { q: query })
    if (asked !== query || !box.isConnected) return
    if (!got) { box.innerHTML = problem(failed.get('/api/app/packages/search'), { title: tt('读不到目录', 'Failed to load the registry'), retry: 'package-search' }); return }
    if (got.error) { box.innerHTML = problem({ error: got.error, fix: tt('检查网络，或者换一个扩展包来源。', 'Check the network, or give another registry above.') }, { title: tt('读不到目录', 'Failed to load the registry'), retry: 'package-search' }); return }
    const rows = got.results || []
    box.innerHTML = rows.length ? rows.map((p) => row({ title: `${esc(p.name)} <span class="ver">${esc(p.version || '')}</span>`, sub: esc(p.summary || ''),
        marks: installed.has(p.name) ? mark(tt('已安装', 'installed'), 'eff') : '',
        actions: installed.has(p.name) ? '' : act(tt('安装', 'Install'), 'package-install', p.name, { glyph: 'plus' }) })).join('')
        : empty(query ? tt('没有找到', 'Nothing found') : tt('空', 'Empty'))
}

export function wire(ctx, pane) {
    updates.watch((one) => {
        const box = pane.querySelector('[data-pk-up]')
        if (!box?.isConnected || c !== ctx) return false
        box.innerHTML = updatesHtml()
        for (const button of pane.querySelectorAll('[data-act="package-update"]')) button.disabled = !!updates.updating()
        if (one.at === one.names.length) { ctx.app?.reloadSettings?.(); ctx.reload(); return false }
    })
    const field = pane.querySelector('#pkg-q')
    field.oninput = () => { query = field.value.trim(); clearTimeout(asking); asking = setTimeout(search, 250) }
    pane.querySelector('#pkg-source').onkeydown = (e) => { if (e.key === 'Enter') { e.preventDefault(); pane.querySelector('[data-act="package-install-source"]').click() } }
    search()
}

// Install from a registry name or a source; a source from outside the registry is shown first.
async function install(source) {
    const status = $('#pkg-status')
    const say = (html) => { if (status && status.isConnected) status.innerHTML = html }
    say(`<span class="spin"></span>${esc(tt(`正在安装 ${source}，可能要一两分钟…`, `Installing ${source}; this can take a minute or two…`))}`)
    let r = await post('/api/app/packages/install', { source })
    if (r.ok && r.data && r.data.needs_trust) {
        const found = r.data.found || []
        say('')
        const go = await confirm({ title: tt('安装来自别处的扩展包？', 'Install a package from elsewhere?'),
            text: found.map((f) => ((f.shown || {}).lines || [`${f.name} ${f.version || ''}`]).join(' · ')).join('\n') + '\n\n' + tt('它带的代码没有人审过，装上后会在这台电脑上运行。', 'Nobody reviewed the code it brings, and once installed it runs on this computer.'),
            yes: tt('信任并安装', 'Trust and install'), danger: true })
        if (!go) return
        say(`<span class="spin"></span>${esc(tt(`正在安装 ${source}…`, `Installing ${source}…`))}`)
        r = await post('/api/app/packages/install', { source, trust: true })
    }
    if (!r.ok) { say(''); return said(r, tt('安装失败', 'Installation failed')) }
    const problems = (r.data && r.data.problems) || []
    say('')
    if (problems.length) toast(problems.map((p) => (typeof p === 'string' ? p : p.problem || p.error || JSON.stringify(p))).join(' · '), { error: true })
    else toast(tt(`已安装 ${((r.data && r.data.installed) || [source]).map((p) => (typeof p === 'string' ? p : p.name)).join('、')}`, `Installed ${((r.data && r.data.installed) || [source]).map((p) => (typeof p === 'string' ? p : p.name)).join(', ')}`))
    if (c && c.app && c.app.reloadSettings) await c.app.reloadSettings()
    return c.reload()
}

export function actions() {
    on('package-search', search)
    on('package-install', (n) => install(n.dataset.arg))
    on('package-install-source', () => { const v = $('#pkg-source').value.trim(); if (!v) { $('#pkg-source').focus(); return null } return install(v) })
    on('package-enable', async (n) => {
        const r = await post('/api/app/packages/enable', { name: n.dataset.arg, on: n.dataset.on === '1' })
        if (!r.ok) return said(r)
        if (c && c.app && c.app.reloadSettings) await c.app.reloadSettings()
        return c.reload()
    })
    on('package-update', (n) => updates.updateAll(n.dataset.arg ? [n.dataset.arg] : updateable))
    on('package-update-again', () => updates.updateAll(updates.last().failed.map((one) => one.name)))
    on('package-remove', async (n) => {
        if (!(await confirm({ title: tt(`移除扩展包 ${n.dataset.arg}？`, `Remove the package ${n.dataset.arg}?`), text: tt('它的工作区、技能和渠道将不能再用，数据保留。', 'Its workspaces, skills and channels will be unavailable. Data is kept.'), yes: tt('移除', 'Remove'), danger: true }))) return
        const r = await post('/api/app/packages/remove', { name: n.dataset.arg })
        if (!r.ok) return said(r)
        if (c && c.app && c.app.reloadSettings) await c.app.reloadSettings()
        return c.reload()
    })
}
