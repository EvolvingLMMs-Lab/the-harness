// One stage, two scrollports. Package changes are host operations. Tags added
// here and user-named switch sets are desktop preferences, never host receipts.
import { get, post, failed } from './api.js'
import { esc, tt } from './i18n.js'
import { confirm, ic, menu, reasonIn, said, toast } from './ui.js'
import { icon } from './icons.js'
import * as updates from './package_updates.js'
import { packageRows, filterPackages, planChanges, installSource } from './modules_workbench_logic.js'

const api = '/api/app/packages'
const button = (op, text, attrs = '') => '<button type="button" data-mw="' + op + '" ' + attrs + '>' + text + '</button>'
const readPref = key => {
    try { return new Map(JSON.parse(localStorage.getItem(key) || '[]')) } catch { return new Map() }
}
const savePref = (key, data) => {
    try { localStorage.setItem(key, JSON.stringify([...data])) } catch {
        said(null, tt('无法保存此设备上的偏好', 'Could not save this device preference'))
    }
}
const tagKey = 'harness.desktop.moduleTags', planKey = 'harness.desktop.modulePresets'

export function mountModules(app, host) {
    const tags = readPref(tagKey), plans = readPref(planKey)
    const state = { local: true, changed: false, query: '', tag: '', kind: '' }
    const label = tt('搜索', 'Search')
    const installedLabel = tt('已安装', 'Installed'), availableLabel = tt('可获取', 'Available')
    const addLabel = tt('添加', 'Add'), tagLabel = tt('标签', 'Tags')
    const scheme = tt('方案', 'Presets'), reset = tt('清除筛选', 'Clear filters')
    const enable = tt('启用', 'Enable'), disable = tt('停用', 'Disable')
    const all = tt('全部', 'All'), custom = tt('文件夹、压缩包网址或 github:OWNER/REPO', 'Folder, archive URL or github:OWNER/REPO')
    const newTag = tt('本机标签，逗号分隔', 'Local tags, comma-separated')
    let installed = [], registry = [], issues = {}, rows = [], selected = ''
    let loading = false, busy = false, version = 0, error = '', ready = false
    const info = new Map()
    host.innerHTML = `<section class="mw-workbench">
      <div class="mw-topbar">
        ${ic('sidebar', tt('切换侧栏', 'Toggle sidebar'), { act: 'side-toggle', cls: 'msg-head-toggle' })}
        <h1>${tt('模块', 'Modules')}</h1>
        <div class="mw-mode">${button('local', installedLabel)}${button('available', availableLabel)}</div>
        <label class="mw-query">${icon('search', 14)}<input type="search" aria-label="${label}" placeholder="${label}"></label>
        <div class="mw-tools">
        ${button('filter', icon('filter', 14), 'aria-label="' + tt('筛选类型', 'Filter type') + '"')}
        ${button('tag', tagLabel)}
        ${button('changed', tt('已改动', 'Changed'))}
        ${button('plan', scheme + icon('down', 12))}
        ${button('add', icon('plus', 15) + '<span>' + addLabel + '</span>', 'aria-label="' + addLabel + '"')}
        </div>
      </div>
      <form class="mw-add" hidden>
        <input name="source" aria-label="${custom}" spellcheck="false" required placeholder="${custom}">
        <input name="tags" aria-label="${newTag}" placeholder="${newTag}">
        ${button('cancel', tt('取消', 'Cancel'))}
        <button type="submit">${tt('安装…', 'Install…')}</button>
      </form>
      <div class="mw-notice" role="status"></div>
      <div class="mw-notice mw-update"></div>
      <div class="mw-split">
        <aside><div class="mw-index"></div><footer></footer></aside>
        <section class="mw-detail"></section>
      </div>
    </section>`
    const root = host.querySelector('.mw-workbench')
    const find = selector => root.querySelector(selector)
    const op = action => find('[data-mw="' + action + '"]')
    const index = find('.mw-index'), detail = find('.mw-detail'), sourceForm = find('.mw-add')
    const query = find('.mw-query input'), notice = find('.mw-notice')
    const localRows = () => rows.filter(p => p.local)
    const locked = () => busy || !!updates.updating()
    const current = () => rows.find(p => p.name === selected)
    const kindOf = p => p.module ? tt('模块', 'Modules') : tt('扩展包', 'Packages')
    function group(p) {
        if (p.local && p.problem) return tt('未加载', 'Not loaded')
        if (p.local && !p.enabled) return tt('已停用', 'Disabled')
        if (!p.local) return kindOf(p)
        return kindOf(p) + tt(' · 运行中', ' · Active')
    }
    function paint() {
        rows = packageRows(installed, registry, tags, issues)
        const shown = filterPackages(rows, state)
        if (!shown.some(p => p.name === selected)) selected = shown[0]?.name || ''
        for (const [key, pressed] of Object.entries({ local: state.local, available: !state.local,
            tag: !!state.tag, filter: !!state.kind, changed: state.changed })) {
            op(key).setAttribute('aria-pressed', String(pressed))
        }
        op('tag').innerHTML = '<span>' + esc(state.tag || tagLabel) + '</span>' + icon('down', 12)
        op('changed').disabled = !state.local
        op('plan').disabled = !ready || locked() || !localRows().some(p => p.mutable)
        op('add').disabled = locked()
        find('.mw-add [type=submit]').disabled = locked()
        notice.setAttribute('role', error && !busy && !loading ? 'alert' : 'status')
        notice.textContent = busy ? tt('正在处理…', 'Working…') : loading ? tt('加载中…', 'Loading…') : error
        if (!busy && !loading && error) notice.insertAdjacentHTML('beforeend', button('retry', tt('重试', 'Retry')))
        find('.mw-update').innerHTML = state.local ? updates.updateHtml(updates.last(), button('update-again', tt('重试', 'Retry'))) : ''
        const groups = new Map()
        for (const p of shown) {
            const key = group(p)
            if (!groups.has(key)) groups.set(key, [])
            groups.get(key).push(p)
        }
        index.innerHTML = [...groups].map(([label, list]) => '<h3>' + esc(label) + '</h3>' +
            list.map(p => `<button type="button" data-name="${esc(p.name)}" aria-current="${p.name === selected}" class="${p.changed ? 'is-changed' : ''}">
              ${icon(p.module ? 'sliders' : 'plugins', 17)}<span><b>${esc(p.name)}</b><small>${esc(p.problem || p.summary || p.version)}</small></span>
              <i class="${p.problem ? 'problem' : p.running ? (p.core ? 'core' : 'active') : ''}"></i></button>`).join('')).join('')
        const owned = localRows()
        const counts = owned.filter(p => p.running).length + ' / ' + owned.length
        find('footer').innerHTML = `<span>${esc(state.local ? tt('运行中 ', 'Active ') + counts : availableLabel + ' ' + shown.length)}</span>`
            + (state.local && owned.some(p => p.updateable) ? button('update-all', tt('全部更新', 'Update all'), locked() ? 'disabled' : '') : '')
        showDetails(current())
    }
    function showDetails(p) {
        if (!p) {
            const filtering = !!(state.query || state.tag || state.kind || state.changed)
            const text = loading || error ? '' : filtering ? tt('没有找到', 'Nothing found') : tt('空', 'Empty')
            detail.innerHTML = `<div class="mw-empty">${text}${filtering ? button('clear', reset) : ''}</div>`
            return
        }
        const data = info.get(p.name) || p
        const lock = locked() ? 'disabled' : ''
        const primary = p.core ? tt('核心常驻', 'Core') : !p.local ? button('install', tt('安装', 'Install'), lock) :
            p.mutable ? button('toggle', '<i></i>', `role="switch" aria-checked="${p.enabled}" aria-label="${p.enabled ? disable : enable} ${esc(p.name)}" ${lock}`) : ''
        const deps = Array.isArray(data.requires) ? data.requires : Object.keys(data.depends || {})
        detail.innerHTML = `<header><div class="mw-glyph">${icon(p.module ? 'sliders' : 'plugins', 24)}</div>
            <div><h2>${esc(p.name)}</h2><small>${esc([p.version, p.shown?.source || p.source].filter(Boolean).join(' · '))}</small></div>
            ${primary}${p.mutable ? button('more', icon('more'), 'aria-label="' + tt('更多操作', 'More actions') + '" ' + lock) : ''}
          </header>
          <div class="mw-tags">${p.tags.map(t => '<span>' + esc(t) + '</span>').join('')}</div>
          ${p.problem ? '<p role="alert">' + esc(p.problem) + '</p>' : ''}
          <p>${esc(p.summary || p.shown?.summary || '')}</p>
          ${p.capabilities.length ? '<h3>' + tt('提供的能力', 'Capabilities') + '</h3><div class="mw-cap">' +
              p.capabilities.map(([key, values]) => '<div><b>' + esc(key) + '</b><p>' + esc(values.join(', ')) + '</p></div>').join('') + '</div>' : ''}
          ${data.platforms?.length ? '<p>' + esc(data.platforms.join(' · ')) + '</p>' : ''}
          ${deps.length ? '<h3>' + tt('前置依赖', 'Dependencies') + '</h3><div class="mw-tags">' +
              deps.map(d => rows.some(row => row.name === d) ? button('dep', esc(d), 'data-ref="' + esc(d) + '"') : '<span>' + esc(d) + '</span>').join('') + '</div>' : ''}
          ${info.has(p.name) ? (data.shown?.facts || []).filter(f => !['depends','provides','platforms'].includes(f.key))
              .map(f => '<p><b>' + esc(f.label) + '</b> · ' + esc(f.value) + '</p>').join('') :
              button('info', tt('查看版本与依赖', 'Check versions and dependencies'), lock)}
        `
    }
    async function refresh() {
        const seq = ++version
        loading = true
        error = ''
        paint()
        const [stateData, runtime, directory] = await Promise.all([
            get(api), get('/api/host'), state.local ? null : get(api + '/search', { q: '' }),
        ])
        if (version !== seq) return
        ready = Array.isArray(stateData?.packages)
        installed = ready ? stateData.packages : []
        issues = runtime?.problems || {}
        if (!ready) error = reasonIn(failed.get(api), tt('读不到已安装的模块', 'Cannot load the installed modules'))
        else if (!state.local && (!directory || directory.error)) error = reasonIn(directory || failed.get(api + '/search'), tt('读不到可获取的模块', 'Cannot load the available modules'))
        if (!state.local) registry = ready && !error ? directory.results || [] : []
        loading = false
        paint()
    }
    function clear() {
        state.query = state.kind = state.tag = query.value = ''
        state.changed = false
    }
    function selectLocal(local) {
        clear()
        state.local = local
        index.scrollTop = detail.scrollTop = 0
        refresh()
    }

    async function change(action) {
        if (locked()) return
        updates.forget()
        busy = true
        paint()
        try {
            const result = await action()
            if (!result) return
            const problems = result.data?.problems || []
            if (!result.ok || result.data?.error || result.data?.needs_trust) {
                said(result, result.data?.error || tt('操作未完成', 'Operation did not complete'))
            } else if (problems.length) {
                said({ error: problems.map(p => p.problem || p.error || String(p)).join(' · ') })
            }
            info.clear()
            await app.reloadSettings?.()
        } finally {
            busy = false
            if (root.isConnected) await refresh()
        }
    }
    function install(source, localTags = []) {
        if (!source) return
        change(async () => {
            const result = await installSource(source, post, (found, problems) => confirm({
                title: tt('安装来自别处的扩展包？', 'Install a package from elsewhere?'),
                text: [source, ...found.map(p => (p.shown?.lines || [p.name]).join(' · ')),
                    ...problems.map(p => p.problem || p.error || String(p)),
                    tt('它包含未经审查的代码，安装后会在此设备上运行。', 'Unreviewed code will run on this device.'),
                ].join('\n'),
                yes: tt('信任并安装', 'Trust and install'), danger: true,
            }))
            if (result?.ok && !result.data?.needs_trust && !result.data?.error && !result.data?.problems?.length) {
                const names = (result.data?.installed || []).map(p => p.name || p).filter(n => typeof n === 'string')
                if (localTags.length) {
                    for (const name of names) tags.set(name, localTags)
                    savePref(tagKey, tags)
                }
                clear()
                state.local = true
                selected = names[0] || source
                sourceForm.reset()
                sourceForm.hidden = true
            }
            return result
        })
    }
    sourceForm.onsubmit = e => {
        e.preventDefault()
        const fields = sourceForm.elements
        install(fields.namedItem('source').value.trim(), fields.namedItem('tags').value.split(/[,，]/).map(t => t.trim()).filter(Boolean))
    }
    function savePlan() {
        const form = document.createElement('form')
        form.className = 'mw-add'
        const placeholder = tt('方案名称（仅保存在此设备）', 'Preset name (saved on this device)')
        form.innerHTML = '<input required maxlength="80" aria-label="' + placeholder + '" placeholder="' + placeholder + '">' +
            button('dismiss-plan', tt('取消', 'Cancel')) + '<button type="submit">' + tt('保存', 'Save') + '</button>'
        root.querySelector('.mw-topbar').after(form)
        const field = form.querySelector('input')
        field.focus()
        op('plan').disabled = true
        const close = () => { form.remove(); op('plan').disabled = false }
        form.onkeydown = e => { if (e.key === 'Escape') close() }
        form.querySelector('[data-mw=dismiss-plan]').onclick = close
        form.onsubmit = async e => {
            e.preventDefault()
            const name = field.value.trim()
            if (!name) return
            if (plans.has(name) && !await confirm({ title: tt('替换已有方案？', 'Replace existing preset?') })) return
            plans.set(name, localRows().filter(p => p.mutable).map(p => [p.name, p.enabled]))
            savePref(planKey, plans)
            close()
        }
    }
    async function applyPlan(name, values) {
        const delta = planChanges(rows, new Map(values))
        if (!delta.length) return toast(tt('已与方案一致', 'Already matches preset'))
        if (!await confirm({ title: tt('应用方案 ', 'Apply preset ') + name + '?',
            text: delta.map(d => (d.on ? enable : disable) + ' · ' + d.name).join('\n'),
            yes: tt('应用', 'Apply') })) return
        change(async () => {
            let result
            for (const item of delta) {
                result = await post(api + '/enable', item)
                if (!result.ok || result.data?.error) return result
            }
            return result
        })
    }
    query.oninput = () => { state.query = query.value; paint() }
    root.onclick = e => {
        const hit = e.target.closest('button')
        if (!hit || hit.disabled) return
        if (hit.dataset.name) {
            selected = hit.dataset.name
            for (const b of index.querySelectorAll('button')) b.setAttribute('aria-current', String(b === hit))
            detail.scrollTop = 0
            showDetails(current())
            return
        }
        const p = current()
        switch (hit.dataset.mw) {
            case 'retry': return refresh()
            case 'clear': clear(); return paint()
            case 'local': return selectLocal(true)
            case 'available': return selectLocal(false)
            case 'changed': state.changed = !state.changed; return paint()
            case 'filter': return menu(hit, [
                ['', all], ['module', kindOf({ module: true })], ['package', kindOf({})],
            ].map(([kind, label]) => ({ label, checked: state.kind === kind, run: () => { state.kind = kind; paint() } })))
            case 'tag': {
                const pool = rows.filter(r => r.local === state.local)
                return menu(hit, ['', ...new Set(pool.flatMap(r => r.tags))].map(tag => ({
                    label: tag || all, checked: state.tag === tag, run: () => { state.tag = tag; paint() },
                })), { filter: tt('搜索标签', 'Search tags'), label: tagLabel })
            }
            case 'plan': return menu(hit, [
                ...[...plans].map(([name, values]) => ({ label: name, run: () => applyPlan(name, values) })),
                { label: tt('另存当前方案', 'Save current preset'), icon: 'plus', run: savePlan },
            ], { label: scheme, align: 'end' })
            case 'add':
            case 'cancel':
                sourceForm.hidden = !sourceForm.hidden
                if (!sourceForm.hidden) sourceForm.querySelector('input').focus()
                return
            case 'install': return install(p.name)
            case 'toggle': return change(() => post(api + '/enable', { name: p.name, on: !p.enabled }))
            case 'update-all': return updates.updateAll(localRows().filter(r => r.updateable).map(r => r.name))
            case 'update-again': return updates.updateAll(updates.last().failed.map(one => one.name))
            case 'dep': {
                const target = rows.find(r => r.name === hit.dataset.ref)
                if (!target) return
                selected = target.name
                state.local = target.local
                clear()
                paint()
                index.querySelector('[aria-current=true]')?.scrollIntoView({ block: 'nearest' })
                return
            }
            case 'info':
                hit.disabled = true
                get(api + '/info', { name: p.name }).then(result => {
                    hit.disabled = false
                    if (!result) return said(failed.get(api + '/info'))
                    if (!hit.isConnected) return
                    info.set(p.name, result)
                    showDetails(p)
                })
                return
            case 'more': return menu(hit, [
                p.updateable && { label: tt('更新', 'Update'), icon: 'retry', run: () => updates.updateAll([p.name]) },
                { label: tt('卸载', 'Remove'), danger: true, icon: 'trash', run: async () => {
                    if (await confirm({ title: tt('卸载 ', 'Remove ') + p.name + '?',
                        text: tt('它的工作区、技能和渠道将不能再用，数据保留。', 'Its workspaces, skills and channels will be unavailable. Data is kept.'),
                        yes: tt('卸载', 'Remove'), danger: true })) change(() => post(api + '/remove', { name: p.name }))
                } },
            ], { align: 'end' })
        }
    }
    updates.watch(one => {
        if (!root.isConnected) return false
        if (one.at < one.names.length) return paint()
        info.clear()
        app.reloadSettings?.()
        refresh()
    })
    refresh()
    return { refresh }
}
