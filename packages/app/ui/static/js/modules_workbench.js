// One stage, two scrollports. Package mutations, free tags, presets, scope modes,
// and runtime parameters are persisted server-side and gated by `modules.manage`.
import { get, post, patch, put, del, failed } from './api.js'
import { esc, tt, language } from './i18n.js'
import { confirm, ic, menu, said, selectTriggerHtml, toast } from './ui.js'
import { icon } from './icons.js'
import {
    packageRows,
    filterPackages,
    planChanges,
    installSource,
    dependencyStatus,
    hasAnyChanged,
    canManageModules,
    depNamesOf,
} from './modules_workbench_logic.js'

const api = '/api/app/packages'
const button = (op, text, attrs = '') => '<button type="button" data-mw="' + op + '" ' + attrs + '>' + text + '</button>'
const LEGACY_TAG_KEY = 'harness.desktop.moduleTags'
const LEGACY_PLAN_KEY = 'harness.desktop.modulePresets'

function readLegacyPref(key) {
    try {
        const raw = localStorage.getItem(key)
        if (!raw) return new Map()
        const parsed = JSON.parse(raw)
        return Array.isArray(parsed) ? new Map(parsed) : new Map()
    } catch {
        return new Map()
    }
}

function clearLegacyPref(key) {
    try { localStorage.removeItem(key) } catch { /* ignore */ }
}

function localizedText(value) {
    if (!value) return ''
    if (typeof value === 'string') return value
    if (typeof value === 'object') {
        const lang = language()
        return value[lang] || value.en || value.zh || ''
    }
    return String(value)
}

export function mountModules(app, host) {
    let tags = new Map()
    let plans = new Map()
    let legacyMigrated = false
    const state = { local: true, changed: false, query: '', tag: '', kind: '' }
    const label = tt('搜索名称、用途或能力', 'Search packages and capabilities')
    const installedLabel = tt('已安装', 'Installed'), availableLabel = tt('可获取', 'Available')
    const addLabel = tt('添加模块', 'Add module'), tagLabel = tt('标签', 'Tags')
    const scheme = tt('方案', 'Presets'), resetLabel = tt('清除筛选', 'Clear filters')
    const enable = tt('启用', 'Enable'), disable = tt('停用', 'Disable')
    const all = tt('全部', 'All'), custom = tt('文件夹、压缩包网址或 github:OWNER/REPO', 'Folder, archive URL or github:OWNER/REPO')
    const newTag = tt('自由标签，逗号分隔', 'Tags, comma-separated')
    let installed = [], registry = [], issues = {}, rows = [], selected = ''
    let loading = false, busy = false, version = 0, error = '', ready = false, disposed = false
    let tagEditorOpen = false
    const info = new Map()

    const canManage = () => canManageModules(app)
    const activeWorkspaceId = () => {
        const cur = typeof app?.row === 'function' ? app.row() : null
        return String(cur?.place || app?.identity?.id || 'current')
    }

    host.innerHTML = `<section class="mw-workbench">
      <div class="mw-topbar">
        ${ic('sidebar', tt('切换侧栏', 'Toggle sidebar'), { act: 'side-toggle', cls: 'msg-head-toggle' })}
        <div class="mw-mode">${button('local', installedLabel)}${button('available', availableLabel)}</div>
        <label class="mw-query">${icon('search', 14)}<input type="search" aria-label="${label}" placeholder="${label}"></label>
        ${button('filter', icon('filter', 14), 'aria-label="' + tt('筛选类型', 'Filter type') + '"')}
        ${button('tag', tagLabel)}
        ${button('changed', tt('已改动', 'Changed'))}
        ${button('plan', scheme + icon('down', 12))}
        ${button('add', icon('plus', 15) + '<span>' + addLabel + '</span>', 'aria-label="' + addLabel + '"')}
      </div>
      <form class="mw-add" hidden>
        <input name="source" aria-label="${custom}" spellcheck="false" required placeholder="${custom}">
        <input name="tags" aria-label="${newTag}" placeholder="${newTag}">
        ${button('cancel', tt('取消', 'Cancel'))}
        <button type="submit">${tt('安装…', 'Install…')}</button>
      </form>
      <div class="mw-notice" role="status"></div>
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
    const current = () => rows.find(p => p.name === selected)

    function group(p) {
        if (p.local && p.problem) return tt('未加载', 'Not loaded')
        if (p.local && !p.enabled) return tt('已停用', 'Disabled')
        if (!p.local) return p.module ? tt('可安装模块', 'Modules') : tt('可安装扩展', 'Extensions')
        return p.module ? tt('行为模块 · 运行中', 'Modules · Active') : tt('能力扩展 · 运行中', 'Extensions · Active')
    }

    function dotClass(p) {
        if (p.problem) return 'problem'
        if (p.has_update) return 'update'
        if (p.running) return p.core ? 'core' : 'active'
        return ''
    }

    function syncFromState(stateData) {
        ready = Array.isArray(stateData?.packages)
        installed = ready ? stateData.packages : []
        const rawTags = stateData?.user_tags
        tags = new Map()
        if (rawTags && typeof rawTags === 'object') {
            for (const [k, v] of Object.entries(rawTags)) {
                if (Array.isArray(v) && v.length) tags.set(k, v)
            }
        }
        const rawProfiles = stateData?.profiles
        plans = new Map()
        if (Array.isArray(rawProfiles)) {
            for (const entry of rawProfiles) {
                if (entry && typeof entry.name === 'string' && entry.states && typeof entry.states === 'object') {
                    plans.set(entry.name, entry.states)
                }
            }
        }
    }

    async function migrateLegacyPrefsOnce() {
        if (legacyMigrated || !canManage()) return
        legacyMigrated = true
        const legacyTags = readLegacyPref(LEGACY_TAG_KEY)
        const legacyPlans = readLegacyPref(LEGACY_PLAN_KEY)
        let migrated = false
        if (tags.size === 0 && legacyTags.size > 0) {
            for (const [pkgName, list] of legacyTags.entries()) {
                if (typeof pkgName === 'string' && Array.isArray(list) && list.length) {
                    const res = await put(api + '/tags', { package_name: pkgName, tags: list })
                    if (res.ok) {
                        tags.set(pkgName, list)
                        migrated = true
                    }
                }
            }
            if (migrated) clearLegacyPref(LEGACY_TAG_KEY)
        }
        if (plans.size === 0 && legacyPlans.size > 0) {
            let planMigrated = false
            for (const [planName, entries] of legacyPlans.entries()) {
                if (typeof planName === 'string' && (Array.isArray(entries) || (entries && typeof entries === 'object'))) {
                    const states = Array.isArray(entries) ? Object.fromEntries(entries) : entries
                    const res = await post(api + '/profiles', { name: planName, states })
                    if (res.ok) {
                        plans.set(planName, states)
                        planMigrated = true
                    }
                }
            }
            if (planMigrated) clearLegacyPref(LEGACY_PLAN_KEY)
        }
    }

    function paint() {
        if (disposed) return
        const manage = canManage()
        rows = packageRows(installed, registry, tags, issues)
        const shown = filterPackages(rows, state)
        if (!shown.some(p => p.name === selected)) {
            selected = shown[0]?.name || ''
            tagEditorOpen = false
        }
        for (const [key, pressed] of Object.entries({
            local: state.local,
            available: !state.local,
            tag: !!state.tag,
            filter: !!state.kind,
            changed: state.changed,
        })) {
            op(key).setAttribute('aria-pressed', String(pressed))
        }
        op('tag').innerHTML = '<span>' + esc(state.tag || tagLabel) + '</span>' + icon('down', 12)
        op('changed').disabled = !state.local
        op('plan').disabled = !ready || busy || (!manage && plans.size === 0) || (manage && !localRows().some(p => p.mutable))
        op('plan').hidden = !manage && plans.size === 0
        op('add').hidden = !manage
        op('add').disabled = busy || !manage
        if (!manage) sourceForm.hidden = true
        find('.mw-add [type=submit]').disabled = busy || !manage
        notice.textContent = busy ? tt('正在处理…', 'Working…') : loading ? tt('加载中…', 'Loading…') : error
        if (!busy && !loading && error) notice.insertAdjacentHTML('beforeend', button('retry', tt('重试', 'Retry')))
        const groups = new Map()
        for (const p of shown) {
            const key = group(p)
            if (!groups.has(key)) groups.set(key, [])
            groups.get(key).push(p)
        }
        index.innerHTML = [...groups].map(([groupTitle, list]) => '<h3>' + esc(groupTitle) + '</h3>' +
            list.map(p => `<button type="button" data-name="${esc(p.name)}" aria-current="${p.name === selected}" class="${p.changed ? 'is-changed' : ''}">
              ${icon(p.module ? 'sliders' : 'plugins', 17)}<span><b>${esc(p.name)}</b><small>${esc(p.problem || p.summary || p.version)}</small></span>
              <i class="${dotClass(p)}"></i></button>`).join('')).join('')
        const owned = localRows()
        const counts = owned.filter(p => p.running).length + ' / ' + owned.length
        const footActions = []
        if (state.local && manage && owned.some(p => p.updateable)) {
            footActions.push(button('update-all', tt('全部更新', 'Update all'), busy ? 'disabled' : ''))
        }
        if (state.local && manage && hasAnyChanged(rows)) {
            footActions.push(button('reset-all', tt('恢复默认', 'Reset defaults'), busy ? 'disabled' : ''))
        }
        find('footer').innerHTML = `<span>${esc(state.local ? tt('运行中 ', 'Active ') + counts : availableLabel + ' ' + shown.length)}</span>`
            + (footActions.length ? `<div class="mw-foot-acts">${footActions.join('')}</div>` : '')
        showDetails(current())
    }

    function renderParamControl(p, spec, ctrlLock) {
        const val = Object.hasOwn(p.params, spec.key) ? p.params[spec.key] : spec.default
        const titleText = localizedText(spec.title) || spec.name || spec.key
        const isChanged = p.changed_params.includes(spec.key)
        const manage = canManage()
        let controlHtml = ''
        if (spec.kind === 'bool') {
            controlHtml = `<button type="button" role="switch" data-mw="param-bool" data-param-key="${esc(spec.key)}" aria-checked="${Boolean(val)}" aria-label="${esc(titleText)}" ${ctrlLock}><i></i></button>`
        } else if (spec.kind === 'choice') {
            const curLabel = localizedText(spec.labels?.[val]) || String(val ?? '')
            controlHtml = selectTriggerHtml({
                cls: 'mw-param-input mw-param-select',
                value: String(val ?? ''),
                label: curLabel,
                disabled: Boolean(ctrlLock),
                attrs: `data-mw="param-choice" data-param-key="${esc(spec.key)}" aria-label="${esc(titleText)}"`,
            })
        } else if (spec.kind === 'int' || spec.kind === 'float') {
            const step = spec.kind === 'float' ? 'any' : '1'
            const boundsAttr = Array.isArray(spec.bounds) && spec.bounds.length === 2
                ? ` min="${esc(spec.bounds[0])}" max="${esc(spec.bounds[1])}"`
                : ''
            controlHtml = `<input class="mw-param-input" type="number" step="${step}"${boundsAttr} value="${esc(val ?? '')}" data-mw-param="${esc(spec.key)}" data-param-kind="${spec.kind}" aria-label="${esc(titleText)}" ${ctrlLock}>`
        } else {
            const ph = localizedText(spec.placeholder)
            controlHtml = `<input class="mw-param-input" type="text" value="${esc(val ?? '')}"${ph ? ` placeholder="${esc(ph)}"` : ''} data-mw-param="${esc(spec.key)}" data-param-kind="text" aria-label="${esc(titleText)}" ${ctrlLock}>`
        }
        const resetBtn = isChanged && manage && p.mutable
            ? `<button type="button" class="mw-param-reset" data-mw="param-reset" data-param-key="${esc(spec.key)}" aria-label="${tt('恢复默认', 'Reset default')}" ${busy ? 'disabled' : ''}>${icon('rewind', 12)}</button>`
            : ''
        return `<div class="mw-param-row${isChanged ? ' is-changed' : ''}" data-param-row="${esc(spec.key)}">
          <div class="mw-param-meta"><b>${esc(titleText)}</b><small>${esc(spec.key)}</small></div>
          <div class="mw-param-ctrl">${controlHtml}${resetBtn}</div>
        </div>`
    }

    function showDetails(p) {
        if (!p) {
            const filtering = !!(state.query || state.tag || state.kind || state.changed)
            const text = loading || error ? '' : filtering ? tt('没有匹配项', 'No matches') :
                state.local ? tt('尚未安装模块', 'No installed packages') : tt('目录中没有其他模块', 'No other packages in the registry')
            detail.innerHTML = `<div class="mw-empty">${text}${filtering ? button('clear', resetLabel) : ''}</div>`
            return
        }
        const manage = canManage()
        const data = info.get(p.name) || p
        const lock = busy ? 'disabled' : ''
        const ctrlLock = (busy || !manage || !p.mutable) ? 'disabled' : ''

        let primary = ''
        if (p.core) {
            primary = `<span class="mw-badge is-core">${tt('核心常驻', 'Core')}</span>`
        } else if (!p.local) {
            primary = manage ? button('install', tt('安装', 'Install'), lock) : `<span class="mw-badge">${availableLabel}</span>`
        } else if (p.mutable && manage) {
            primary = button('toggle', '<i></i>', `role="switch" aria-checked="${p.enabled}" aria-label="${p.enabled ? disable : enable} ${esc(p.name)}" ${lock}`)
        } else {
            primary = `<span class="mw-badge">${p.enabled ? tt('运行中', 'Active') : tt('已停用', 'Disabled')}</span>`
        }

        const mergedDeps = depNamesOf({
            depends: data.depends || p.depends,
            requires: [...(p.requires || []), ...(Array.isArray(data.requires) ? data.requires : [])],
        })
        const depStat = dependencyStatus({ requires: mergedDeps }, rows)
        const banners = []
        if (p.local && p.has_update) {
            banners.push(`<div class="mw-banner mw-banner-update" data-mw-banner="update">
              <span>${tt('有新版本 ', 'Update available ')}${esc(p.latest_version || '')}</span>
              ${manage && p.updateable ? button('update-one', tt('更新', 'Update'), lock) : ''}
            </div>`)
        }
        if (p.local && depStat.disabled.length) {
            banners.push(`<div class="mw-banner mw-banner-dep" data-mw-banner="deps-disabled">
              <span>${tt('前置依赖未开启：', 'Disabled dependencies: ')}${esc(depStat.disabled.join(', '))}</span>
              ${manage ? button('enable-deps', tt('一键启用依赖', 'Enable with dependencies'), lock) : ''}
            </div>`)
        }
        if (p.local && depStat.missing.length) {
            banners.push(`<div class="mw-banner mw-banner-dep" data-mw-banner="deps-missing">
              <span>${tt('缺少前置依赖：', 'Missing dependencies: ')}${esc(depStat.missing.join(', '))}</span>
              ${button('find-missing-dep', tt('前往可获取', 'View available'), 'data-ref="' + esc(depStat.missing[0]) + '"')}
            </div>`)
        }

        const userTagSet = new Set(p.user_tags || [])
        const tagsHtml = p.tags.map(t => {
            if (manage && p.local && userTagSet.has(t)) {
                return `<span class="mw-tag-user">${esc(t)}<button type="button" class="mw-tag-x" data-mw="del-tag" data-tag="${esc(t)}" aria-label="${tt('移除标签 ', 'Remove tag ')}${esc(t)}" ${lock}>×</button></span>`
            }
            return `<span>${esc(t)}</span>`
        }).join('')
        const addTagControl = p.local && manage
            ? (tagEditorOpen
                ? `<form class="mw-tag-form" data-mw-tag-form><input name="tag" maxlength="48" placeholder="${tt('新标签', 'New tag')}" aria-label="${tt('添加自由标签', 'Add tag')}" ${lock}><button type="submit" ${lock}>${tt('添加', 'Add')}</button></form>`
                : button('add-tag', '+ ' + tagLabel, lock))
            : ''

        const scopeLabel = p.scope_mode === 'workspace' ? tt('仅当前工作区', 'Workspace') : tt('全局生效', 'Global')
        const scopeBlock = p.local && !p.core
            ? `<h3>${tt('生效范围', 'Scope')}</h3>
               <div class="mw-scope-row${p.scope_mode !== 'global' ? ' is-changed' : ''}">
                 <div class="mw-scope-seg" role="group" aria-label="${tt('生效范围', 'Scope')}">
                   <button type="button" data-mw="scope" data-scope="global" aria-pressed="${p.scope_mode === 'global'}" ${ctrlLock}>${tt('全局生效', 'Global')}</button>
                   <button type="button" data-mw="scope" data-scope="workspace" aria-pressed="${p.scope_mode === 'workspace'}" ${ctrlLock}>${tt('仅当前工作区', 'Workspace only')}</button>
                 </div>
                 ${p.scope_mode === 'workspace' && p.workspace_id ? `<small class="mw-scope-ws">${esc(p.workspace_id)}</small>` : ''}
               </div>`
            : ''

        const paramsBlock = p.local && p.param_specs.length
            ? `<h3>${tt('运行参数', 'Parameters')}</h3>
               <div class="mw-params">${p.param_specs.map(spec => renderParamControl(p, spec, ctrlLock)).join('')}</div>`
            : ''

        detail.innerHTML = `<header><div class="mw-glyph">${icon(p.module ? 'sliders' : 'plugins', 24)}</div>
            <div><h2>${esc(p.name)}</h2><small>${esc([p.version, p.shown?.source || p.source, p.local ? scopeLabel : p.scope].filter(Boolean).join(' · '))}</small></div>
            ${primary}${p.mutable && manage ? button('more', icon('more'), 'aria-label="' + tt('更多操作', 'More actions') + '" ' + lock) : ''}
          </header>
          ${banners.join('')}
          <div class="mw-tags">${tagsHtml}${addTagControl}</div>
          ${p.problem ? '<p role="alert">' + esc(p.problem) + '</p>' : ''}
          <p>${esc(p.summary || p.shown?.summary || '')}</p>
          ${scopeBlock}
          ${p.capabilities.length ? '<h3>' + tt('提供的能力', 'Capabilities') + '</h3><div class="mw-cap">' +
              p.capabilities.map(([key, values]) => '<div><b>' + esc(key) + '</b><p>' + esc(values.join(', ')) + '</p></div>').join('') + '</div>' : ''}
          ${paramsBlock}
          ${data.platforms?.length ? '<p>' + esc(data.platforms.join(' · ')) + '</p>' : ''}
          ${mergedDeps.length ? '<h3>' + tt('前置依赖', 'Dependencies') + '</h3><div class="mw-tags">' +
              mergedDeps.map(d => {
                  const found = rows.find(row => row.name === d)
                  const suffix = found && found.local && !found.enabled ? ' · ' + tt('已停用', 'off') : ''
                  return found
                      ? button('dep', esc(d + suffix), 'data-ref="' + esc(d) + '"')
                      : '<span>' + esc(d) + '</span>'
              }).join('') + '</div>' : ''}
          ${info.has(p.name) ? (data.shown?.facts || []).filter(f => !['depends', 'provides', 'platforms'].includes(f.key))
              .map(f => '<p><b>' + esc(f.label) + '</b> · ' + esc(f.value) + '</p>').join('') :
              button('info', tt('查看版本与依赖', 'Check versions and dependencies'), lock)}
        `
        if (tagEditorOpen) detail.querySelector('[data-mw-tag-form] input')?.focus()
    }

    async function refresh() {
        if (disposed) return
        const seq = ++version
        loading = true
        error = ''
        paint()
        const [stateData, runtime, directory] = await Promise.all([
            get(api), get('/api/host'), state.local ? null : get(api + '/search', { q: '' }),
        ])
        if (disposed || version !== seq) return
        syncFromState(stateData)
        issues = { ...(stateData?.problems || {}), ...(runtime?.problems || {}) }
        if (!ready) error = failed.get(api)?.error || tt('模块加载失败', 'Cannot load packages')
        else if (!state.local && (!directory || directory.error)) error = directory?.error || tt('目录加载失败', 'Could not load registry')
        if (!state.local) registry = ready && !error ? directory.results || [] : []
        if (ready && !legacyMigrated) await migrateLegacyPrefsOnce()
        loading = false
        paint()
    }

    function clear() {
        state.query = state.kind = state.tag = query.value = ''
        state.changed = false
    }

    function selectLocal(local, initialQuery = '') {
        clear()
        state.local = local
        if (initialQuery) {
            state.query = initialQuery
            query.value = initialQuery
        }
        index.scrollTop = detail.scrollTop = 0
        refresh()
    }

    async function change(action) {
        if (busy || !canManage()) return
        busy = true
        paint()
        try {
            const result = await action()
            if (!result) return
            const problems = result.data?.problems || []
            if (!result.ok || result.data?.error || result.data?.needs_trust) {
                said(result, result.data?.error?.message || result.data?.error || tt('操作未完成', 'Operation did not complete'))
            } else if (problems.length) {
                said({ error: problems.map(p => p.problem || p.error || String(p)).join(' · ') })
            }
            info.clear()
            await app.reloadSettings?.()
        } finally {
            busy = false
            if (!disposed && root.isConnected) await refresh()
        }
    }

    function install(source, localTags = []) {
        if (!source || !canManage()) return
        change(async () => {
            const result = await installSource(source, post, (found, problems) => confirm({
                title: tt('安装目录以外的包？', 'Install from outside the registry?'),
                text: [source, ...found.map(p => (p.shown?.lines || [p.name]).join(' · ')),
                    ...problems.map(p => p.problem || p.error || String(p)),
                    tt('它包含未经审查的代码，安装后会在此设备上运行。', 'Unreviewed code will run on this device.'),
                ].join('\n'),
                yes: tt('信任并安装', 'Trust and install'), danger: true,
            }))
            if (result?.ok && !result.data?.needs_trust && !result.data?.error && !result.data?.problems?.length) {
                const names = (result.data?.installed || []).map(p => p.name || p).filter(n => typeof n === 'string')
                if (localTags.length) {
                    for (const name of names) {
                        const existing = tags.get(name) || []
                        const merged = [...new Set([...existing, ...localTags])]
                        await put(api + '/tags', { package_name: name, tags: merged })
                    }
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
        install(
            fields.namedItem('source').value.trim(),
            fields.namedItem('tags').value.split(/[,，]/).map(t => t.trim()).filter(Boolean),
        )
    }

    function savePlan() {
        if (!canManage()) return
        const form = document.createElement('form')
        form.className = 'mw-add'
        const placeholder = tt('方案名称', 'Preset name')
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
            const states = Object.fromEntries(localRows().filter(p => p.mutable).map(p => [p.name, p.enabled]))
            close()
            await change(() => post(api + '/profiles', { name, states }))
        }
    }

    async function applyPlan(name, values) {
        if (!canManage()) return
        const delta = planChanges(rows, values)
        if (!delta.length) return toast(tt('已与方案一致', 'Already matches preset'))
        if (!await confirm({
            title: tt('应用方案 ', 'Apply preset ') + name + '?',
            text: delta.map(d => (d.on ? enable : disable) + ' · ' + d.name).join('\n'),
            yes: tt('应用', 'Apply'),
        })) return
        change(async () => {
            let result
            for (const item of delta) {
                result = await post(api + '/enable', item)
                if (!result.ok || result.data?.error) return result
            }
            return result
        })
    }

    async function deletePlan(name) {
        if (!canManage()) return
        if (!await confirm({
            title: tt('删除方案 ', 'Delete preset ') + name + '?',
            yes: tt('删除', 'Delete'),
            danger: true,
        })) return
        change(() => del(`${api}/profiles/${encodeURIComponent(name)}`))
    }

    function updateScope(p, nextScope) {
        if (!p || !p.mutable || !canManage() || p.scope_mode === nextScope) return
        const body = nextScope === 'workspace'
            ? { scope_mode: 'workspace', workspace_id: activeWorkspaceId() }
            : { scope_mode: 'global', workspace_id: '' }
        change(() => patch(`${api}/${encodeURIComponent(p.name)}/config`, body))
    }

    function updateParam(p, key, value) {
        if (!p || !p.mutable || !canManage()) return
        change(() => patch(`${api}/${encodeURIComponent(p.name)}/config`, { params: { [key]: value } }))
    }

    query.oninput = () => { state.query = query.value; paint() }

    detail.addEventListener('change', e => {
        const input = e.target.closest('[data-mw-param]')
        if (!input || input.disabled) return
        const p = current()
        if (!p || !p.mutable || !canManage()) return
        const key = input.dataset.mwParam
        const kind = input.dataset.paramKind
        let value = input.value
        if (kind === 'int') {
            if (value === '') return
            value = Number.parseInt(value, 10)
            if (Number.isNaN(value)) return
        } else if (kind === 'float') {
            if (value === '') return
            value = Number.parseFloat(value)
            if (Number.isNaN(value)) return
        }
        updateParam(p, key, value)
    })

    detail.addEventListener('submit', e => {
        const tagForm = e.target.closest('[data-mw-tag-form]')
        if (!tagForm) return
        e.preventDefault()
        const p = current()
        if (!p || !p.local || !canManage()) return
        const raw = tagForm.elements.namedItem('tag')?.value || ''
        const added = raw.split(/[,，]/).map(t => t.trim()).filter(Boolean)
        tagEditorOpen = false
        if (!added.length) return showDetails(p)
        const nextTags = [...new Set([...(p.user_tags || []), ...added])]
        change(() => put(api + '/tags', { package_name: p.name, tags: nextTags }))
    })

    root.onclick = e => {
        const hit = e.target.closest('button')
        if (!hit || hit.disabled) return
        if (hit.dataset.name) {
            selected = hit.dataset.name
            tagEditorOpen = false
            for (const b of index.querySelectorAll('button')) b.setAttribute('aria-current', String(b === hit))
            detail.scrollTop = 0
            showDetails(current())
            return
        }
        const p = current()
        const manage = canManage()
        switch (hit.dataset.mw) {
            case 'retry': return refresh()
            case 'clear': clear(); return paint()
            case 'local': return selectLocal(true)
            case 'available': return selectLocal(false)
            case 'changed': state.changed = !state.changed; return paint()
            case 'filter': return menu(hit, [
                ['', all], ['module', tt('模块', 'Modules')], ['extension', tt('扩展', 'Extensions')],
            ].map(([kind, text]) => ({ label: text, checked: state.kind === kind, run: () => { state.kind = kind; paint() } })))
            case 'tag': {
                const pool = rows.filter(r => r.local === state.local)
                return menu(hit, ['', ...new Set(pool.flatMap(r => r.tags))].map(tag => ({
                    label: tag || all, checked: state.tag === tag, run: () => { state.tag = tag; paint() },
                })), { filter: tt('搜索标签', 'Search tags'), label: tagLabel })
            }
            case 'plan': {
                const items = [...plans].map(([name, values]) => ({
                    label: name,
                    disabled: !manage,
                    run: () => applyPlan(name, values),
                }))
                if (manage) {
                    if (items.length) items.push('-')
                    items.push({ label: tt('另存当前方案', 'Save current preset'), icon: 'plus', run: savePlan })
                    if (plans.size > 0) {
                        items.push('-')
                        items.push({ head: tt('删除方案', 'Delete preset') })
                        for (const [name] of plans) {
                            items.push({ label: name, danger: true, icon: 'trash', run: () => deletePlan(name) })
                        }
                    }
                }
                return menu(hit, items, { label: scheme, align: 'end' })
            }
            case 'add':
            case 'cancel':
                if (!manage) return
                sourceForm.hidden = !sourceForm.hidden
                if (!sourceForm.hidden) sourceForm.querySelector('input').focus()
                return
            case 'install': return p && install(p.name)
            case 'toggle': return p && change(() => post(api + '/enable', { name: p.name, on: !p.enabled }))
            case 'update-one': return p && change(() => post(api + '/update', { names: [p.name] }))
            case 'update-all': return change(() => post(api + '/update', { names: localRows().filter(r => r.updateable).map(r => r.name) }))
            case 'reset-all':
                if (!manage) return
                return confirm({
                    title: tt('恢复全部模块默认配置？', 'Reset all modules to defaults?'),
                    text: tt('将恢复启用状态、生效范围与运行参数为默认值。', 'Restores enabled state, scopes, and runtime parameters to defaults.'),
                    yes: tt('恢复默认', 'Reset defaults'),
                }).then(ok => { if (ok) change(() => post(api + '/reset', {})) })
            case 'enable-deps':
                return p && change(() => post(`${api}/${encodeURIComponent(p.name)}/enable-with-deps`, {}))
            case 'find-missing-dep':
                return selectLocal(false, hit.dataset.ref || '')
            case 'scope':
                return p && updateScope(p, hit.dataset.scope)
            case 'param-bool': {
                if (!p) return
                const key = hit.dataset.paramKey
                const nextVal = hit.getAttribute('aria-checked') !== 'true'
                return updateParam(p, key, nextVal)
            }
            case 'param-choice': {
                if (!p || !p.mutable || !manage) return
                const key = hit.dataset.paramKey
                const spec = (p.param_specs || []).find(s => s.key === key)
                if (!spec) return
                const curVal = Object.hasOwn(p.params, key) ? p.params[key] : spec.default
                return menu(hit, (spec.choices || []).map(choice => ({
                    label: localizedText(spec.labels?.[choice]) || String(choice),
                    checked: String(curVal) === String(choice),
                    run: () => updateParam(p, key, choice),
                })), { align: 'end', label: localizedText(spec.title) || spec.name || key })
            }
            case 'param-reset': {
                if (!p) return
                return updateParam(p, hit.dataset.paramKey, null)
            }
            case 'add-tag':
                tagEditorOpen = true
                return showDetails(p)
            case 'del-tag': {
                if (!p || !manage) return
                const victim = hit.dataset.tag
                const nextTags = (p.user_tags || []).filter(t => t !== victim)
                return change(() => put(api + '/tags', { package_name: p.name, tags: nextTags }))
            }
            case 'dep': {
                const target = rows.find(r => r.name === hit.dataset.ref)
                if (!target) return
                selected = target.name
                state.local = target.local
                tagEditorOpen = false
                clear()
                paint()
                index.querySelector('[aria-current=true]')?.scrollIntoView({ block: 'nearest' })
                return
            }
            case 'info':
                if (!p) return
                hit.disabled = true
                get(api + '/info', { name: p.name }).then(result => {
                    hit.disabled = false
                    if (!result) return said(failed.get(api + '/info'))
                    if (disposed || !hit.isConnected) return
                    info.set(p.name, result)
                    showDetails(p)
                })
                return
            case 'more': {
                if (!p || !manage) return
                const nextScope = p.scope_mode === 'global' ? 'workspace' : 'global'
                return menu(hit, [
                    p.updateable && {
                        label: tt('更新', 'Update'),
                        icon: 'retry',
                        run: () => change(() => post(api + '/update', { names: [p.name] })),
                    },
                    !p.core && {
                        label: nextScope === 'workspace'
                            ? tt('切至仅当前工作区', 'Switch to workspace scope')
                            : tt('切至全局生效', 'Switch to global scope'),
                        icon: 'sliders',
                        run: () => updateScope(p, nextScope),
                    },
                    {
                        label: tt('恢复默认', 'Reset defaults'),
                        icon: 'rewind',
                        disabled: !p.changed,
                        run: () => change(() => patch(`${api}/${encodeURIComponent(p.name)}/config`, { reset: true })),
                    },
                    {
                        label: tt('卸载', 'Remove'),
                        danger: true,
                        icon: 'trash',
                        run: async () => {
                            if (await confirm({
                                title: tt('卸载 ', 'Remove ') + p.name + '?',
                                text: tt('该包提供的环境、技能或通道将不再可用，保留数据。', 'Its environments, skills or channels will be unavailable. Data is kept.'),
                                yes: tt('卸载', 'Remove'),
                                danger: true,
                            })) change(() => post(api + '/remove', { name: p.name }))
                        },
                    },
                ], { align: 'end' })
            }
        }
    }

    refresh()
    return {
        refresh,
        onEvent(evt) {
            if (!disposed && evt?.type === 'modules.updated' && root.isConnected && !busy) {
                refresh()
            }
        },
        dispose() {
            disposed = true
        },
    }
}
