// The behavior tree of an agent, on its page of Customize: the tree as a drawing or as a list, the blackboard that its nodes judge by, what a node does,
// and how the tree changed. The host says when something changed (`refresh`).
import { esc, tt, when, word } from './i18n.js'
import { agent, failed } from './api.js'
import { empty, ic, loading, mark, menu, problem, toast } from './ui.js'
import { icon } from './icons.js'
import { keysOf } from './keys.js'
import { prefs } from './prefs.js'
import { sashHtml } from './sash.js'
import { downloadBlob } from './export.js'
import { put, reader } from './agent_pages.js'
import { actionText, callsText, directionText, itemsText, judgmentText, nested, nodeName, recordText, rewritesText, thresholdText, valueText, whatText } from './agent_text.js'
import { each, find, foldedAtFirst, hasLearned, layout, LAYOUTS, project, wayTo } from './tree_layout.js'
import { asPng, cameraOf, picture, signOf, signSvg, treeSvg } from './tree_canvas.js'

const VIEWS = { canvas: ['branch', () => tt('树图', 'Tree')], list: ['menu', () => tt('列表', 'List')], blackboard: ['mosaic', () => tt('黑板', 'Blackboard')] }
const LAYOUT_NAMES = { radial: () => tt('◎ 中心辐射', '◎ Radial'), up: () => tt('↑ 向上生长', '↑ Upward'), down: () => tt('↓ 自上而下', '↓ Top-down'), right: () => tt('→ 从左到右', '→ Left-to-right') }
const GROWN_MANY = 24 // from how many nodes on only what was learned is shown at first
const RECENT = 5

const triggersText = (count) => tt(`触发 ${count} 次`, `${count} ${count === 1 ? 'trigger' : 'triggers'}`)
const signName = (node) => word('tree', signOf(node))

// The items that the last tick was for are marked: `came` has their numbers.
export function blackboardHtml({ items = [], came = [] } = {}) {
    if (!items.length) return empty(tt('空', 'Empty'), '')
    return `<table class="ag-board"><thead><tr><th>${tt('条目', 'Item')}</th><th>${tt('对象', 'Object')}</th><th class="num">${tt('值', 'Value')}</th></tr></thead><tbody>`
        + items.map((item, at) => `<tr${came.includes(at) ? ' class="on"' : ''}><td>${esc(whatText(item.what))}${came.includes(at) ? ' ' + mark(word('tree', 'this tick'), 'prop') : ''}</td>`
            + `<td>${item.object ? `<code>${esc(item.object)}</code>` : ''}</td><td class="num">${esc(valueText(item.what, item.value))}</td></tr>`).join('')
        + `</tbody></table>`
}

// ── a node ──
const section = (title, inside) => `<section class="bt-part"><h4>${esc(title)}</h4>${inside}</section>`

function judgmentHtml(judgment) {
    const items = itemsText(judgment.item).map(({ name, about }) => `<b>${esc(name)}</b>${about.map((one) => `<code>${esc(one)}</code>`).join('')}`)
    return `<li>${items.join(`<span>${word('tree', 'or')}</span>`)}<small>${esc(directionText(judgment.direction))} ${esc(thresholdText(judgment))}</small></li>`
}

const callHtml = ({ name, path, given }) => `<li><b>${esc(name)}</b>${path ? `<code>${esc(path)}</code>` : ''}${given ? `<small>${esc(given)}</small>` : ''}</li>`

const nodeButton = (node, depth = 1) => `<button type="button" class="bt-go" data-bt-go="${esc(node.node)}">${signSvg(node)}<span>${esc(nodeName(node, depth))}</span></button>`

export function nodeHtml(node, depth = 1) {
    const calls = callsText(node.action)
    const about = [depth && nodeName(node, depth) !== signName(node) ? signName(node) : '', triggersText(node.triggers || 0)].filter(Boolean).join(' · ')
    return `<header class="bt-node-head">${signSvg(node, depth)}<div><h3>${esc(nodeName(node, depth))}</h3><p>${esc(about)}</p></div>`
        + `${node.rewritten != null ? mark(word('tree', 'rewritten')) : node.learned ? mark(tt('成长', 'Learned'), 'eff') : ''}${node.running ? mark(word('result', 'in progress'), 'prop') : ''}</header>`
        + ((node.condition || []).length ? section(tt('条件', 'When'), `<ul class="bt-lines">${node.condition.map(judgmentHtml).join('')}</ul>`) : '')
        + (calls.length ? section(node.action.kind === 'wake' ? tt('唤醒前', 'Before the wake') : tt('动作', 'Does'), `<ol class="bt-lines">${calls.map(callHtml).join('')}</ol>`) : '')
        + (node.nodes.length ? section(tt(`包含 ${node.nodes.length}`, `Contains ${node.nodes.length}`), `<div class="bt-gos">${node.nodes.map((one) => nodeButton(one)).join('')}</div>`) : '')
}

export function triggersHtml(records) {
    if (!records.length) return ''
    return section(tt('最近触发', 'Recent triggers'), `<ul class="bt-lines">${records.map((record) => {
        const { came, result } = recordText(record), names = [...new Set(came.map((one) => one.name))]
        return `<li><b>${esc(names.join(tt('、', ', ')) || word('item', 'clock event'))}</b>${came.length === 1 && came[0].object ? `<code>${esc(came[0].object)}</code>` : ''}`
            + `<small><time title="${esc(new Date(record.time * 1000).toLocaleString())}">${esc(when(record.time))}</time>${result ? mark(result.state, result.tone) : mark(word('result', 'in progress'), 'prop')}</small>`
            + `${result && result.reason ? `<p class="c-failed">${esc(result.reason)}</p>` : ''}</li>`
    }).join('')}</ul>`)
}

// ── how the tree changed ──
const CHANGES = {
    plant: () => tt('最初的节点', 'The first nodes'), grow: (count) => tt(`长出 ${count} 个节点`, `Grew ${count} ${count === 1 ? 'node' : 'nodes'}`), add: () => tt('新增节点', 'Added a node'),
    change: () => tt('修改节点', 'Changed a node'), remove: () => tt('移除节点', 'Removed a node'),
}

// The nodes that a change was about: {path, node: as it is now, or as it was given; there: whether it is in the tree}.
export function changedNodes(change, root) {
    const { nodes = [], program, given } = change
    return nodes.map((path, number) => {
        const now = find(root, path), was = program === 'grow' ? given?.nodes?.[number]?.node : program === 'add' ? given : null
        return { path, there: !!now, node: now || (was && typeof was === 'object' && was.kind ? { ...was, node: path, nodes: [] } : null) }
    })
}

export function changesHtml(changes, root, { selected = null, more = false, rewrites = 0 } = {}) {
    if (!changes.length) return empty(tt('空', 'Empty'), '')
    return (rewrites ? `<p class="bt-count">${esc(rewritesText(rewrites))}</p>` : '') + `<ol class="bt-changes">${changes.map((change) => {
        const about = changedNodes(change, root), on = change.number === selected
        const names = about.map(({ path, node }) => (node ? nodeName(node) : path.split('/').slice(3).join('/')))
        return `<li><button type="button" data-bt-change="${change.number}" aria-expanded="${on}"${on ? ' class="on"' : ''}><b>${esc(CHANGES[change.program](about.length))}</b><time>${esc(when(change.time))}</time>`
            + `<span>${esc(names.join(tt('、', ', ')))}</span></button>`
            + (on ? `<div class="bt-gos">${about.map(({ path, node, there }) => (there ? nodeButton(node) : `<p class="bt-gone">${node ? (node.condition || []).map(judgmentText).concat(actionText(node.action)?.name || []).map(esc).join('<br>') : `<code>${esc(path)}</code>`}</p>`)).join('')}</div>` : '') + '</li>'
    }).join('')}</ol>` + (more ? `<div class="ag-more"><button type="button" class="b" data-bt-earlier>${tt('更早', 'Earlier')}</button></div>` : '')
}

// ── the list ──
export function listHtml(root, { open, selected = null, matches = null, focus = 'all' }) {
    const only = focus === 'learned' && hasLearned(root)
    const row = (node, depth) => {
        const inside = matches ? node.nodes.filter((one) => holds(one, matches)) : only && depth ? node.nodes.filter(hasLearned) : node.nodes
        const opened = matches ? true : open.has(node.node), name = nodeName(node, depth)
        return `<div class="bt-row${selected === node.node ? ' on' : ''}" style="padding-left:${8 + depth * 16}px">`
            + (inside.length ? `<button type="button" class="bt-tw" data-bt-open="${esc(node.node)}" aria-expanded="${opened}" aria-label="${opened ? tt('折叠', 'Collapse') : tt('展开', 'Expand')}">${icon(opened ? 'down' : 'right', 11)}</button>` : '<span class="bt-tw"></span>')
            + `<button type="button" class="bt-pick" data-bt-go="${esc(node.node)}" title="${esc(node.node)}">${signSvg(node, depth)}<span class="bt-name">${esc(name)}</span>`
            + `${node.running ? '<i class="bt-dot"></i>' : ''}${node.triggers ? `<small>${node.triggers}</small>` : ''}</button></div>`
            + (opened ? inside.map((one) => row(one, depth + 1)).join('') : '')
    }
    return !root ? empty(tt('空', 'Empty'), '') : matches && !matches.size ? empty(tt('没有匹配的节点', 'No matching nodes'), '') : row(root, 0)
}
const holds = (node, paths) => paths.has(node.node) || node.nodes.some((one) => holds(one, paths))

export function matching(root, text) {
    const sought = text.trim().toLowerCase()
    if (!sought) return null
    const found = new Set()
    each(root, (node, depth) => {
        const words = [node.node, nodeName(node, depth), signName(node), ...(node.condition || []).map(judgmentText), ...callsText(node.action).flatMap(({ name, path, given }) => [name, path, given]), node.action?.program || '']
        if (words.join(' ').toLowerCase().includes(sought)) found.add(node.node)
    })
    return found
}

// ── the page ──
const choice = (attr, key, on, inside) => `<button type="button" data-bt-${attr}="${key}" aria-pressed="${on}"${on ? ' class="on"' : ''}>${inside}</button>`
let view = prefs.get('customizations.treeView', 'canvas') // the one that was open last

function pageHtml() {
    return `<div class="ag-page"><header class="cu-head bt-head">${ic('sidebar', tt('展开左栏', 'Show sidebar'), { act: 'side-toggle', keys: keysOf('sidebar'), cls: 'show-side' })}
        <h2>${tt('行为树', 'Behavior tree')}</h2>
        <div class="bt-sw" role="group" aria-label="${tt('视图', 'View')}">${Object.entries(VIEWS).map(([key, [sign, name]]) => choice('view', key, false, `${icon(sign, 13)}<span>${name()}</span>`)).join('')}</div>
        <div class="bt-sw" role="group" aria-label="${tt('显示的节点', 'Nodes shown')}" data-bt-focuses hidden></div>
        <input class="field bt-search" type="search" placeholder="${tt('搜索节点…', 'Search nodes…')}" aria-label="${tt('搜索节点', 'Search nodes')}">
        <div class="bt-acts"><button type="button" class="b quiet" data-bt-history aria-pressed="false">${icon('clock', 13)}<span>${tt('历史', 'History')}</span></button>
            <button type="button" class="b quiet" data-bt-export aria-haspopup="menu">${icon('download', 13)}<span>${tt('导出', 'Export')}</span></button></div>
    </header><div class="cu-body bt-shell">
        <div class="cu-split">
            <div class="cu-left bt-list"></div>${sashHtml('custom')}
            <div class="bt-stage"><div class="st-canvas">${loading()}</div>
                <div class="st-legend" aria-hidden="true"><span><i class="round"></i>${tt('组合', 'Combinator')}</span><span><i></i>${tt('动作', 'Action')}</span><span><i class="gate"></i>${tt('条件', 'Condition')}</span></div>
                <div class="st-zoom" role="group" aria-label="${tt('画布', 'Canvas')}">
                    <button type="button" class="b quiet" data-bt-layout aria-haspopup="menu">${tt('布局', 'Layout')}</button><button type="button" class="b quiet" data-bt-fold-all></button>
                    ${ic('minus', tt('缩小', 'Zoom out'), { attrs: 'data-bt-zoom="0.83"' })}<button type="button" class="st-scale" data-bt-zoom="1" title="${tt('重置为 100%', 'Reset to 100%')}">100%</button>
                    ${ic('plus', tt('放大', 'Zoom in'), { attrs: 'data-bt-zoom="1.2"' })}<button type="button" class="b quiet" data-bt-fit>${tt('适配', 'Fit')}</button>
                </div></div>
            <aside class="bt-side" hidden><div class="bt-side-bar"><span></span>${ic('close', tt('关闭', 'Close'), { attrs: 'data-bt-close' })}</div><div class="bt-side-body" tabindex="-1"></div></aside>
        </div><div class="ag-body bt-board" tabindex="-1" hidden></div>
    </div></div>`
}

export function mountTree(app, host, first = null) {
    const id = app.identity.id
    if (VIEWS[first]) view = first
    else if (first === 'tree' || !VIEWS[view]) view = view === 'list' ? 'list' : 'canvas'
    host.innerHTML = pageHtml()
    const page = host.firstElementChild, $ = (at) => page.querySelector(at)
    const stage = $('.bt-stage'), canvas = $('.st-canvas'), side = $('.bt-side'), sideBody = $('.bt-side-body'), board = $('.bt-board'), list = $('.bt-list'), search = $('.bt-search')
    let root = null, rewrites = 0, selected = null, sideOpen = '' // '' | 'node' | 'history'
    let folded = null, focus = prefs.get('customizations.treeFocus', 'auto'), mode = prefs.get('customizations.treeLayout', 'radial')
    let records = null, changes = null, before = null, change = null
    const opened = new Set(), open = new Set()
    if (!LAYOUTS.includes(mode)) mode = 'radial'

    const camera = cameraOf(stage, {
        onScale: (scale) => { $('.st-scale').textContent = `${Math.round(scale * 100)}%` },
        onSelect: select, onFold: fold,
        onBackground() { if (sideOpen === 'node') close() },
    })
    const changedPaths = () => new Set(sideOpen === 'history' && change ? change.nodes : [])

    function draw({ at = null, whole = false } = {}) {
        const matches = matching(root, search.value), changed = changedPaths()
        put(list, view === 'list' ? listHtml(root, { open, selected, matches, focus }) : '')
        if (view === 'blackboard') return
        const running = new Set()
        each(root, (node) => { if (node.running) running.add(node.node) })
        const shown = layout(project(root, { focus, folded, opened, found: new Set([...matches || [], ...changed, ...running]) }), view === 'list' ? 'right' : mode)
        canvas.innerHTML = treeSvg(shown, { selected, way: wayTo(root, selected), matches, changed })
        camera.look(shown, { at, whole })
        $('[data-bt-fold-all]').textContent = folded.size ? tt('展开', 'Expand') : tt('收拢', 'Fold')
    }
    function drawHeader() {
        for (const button of page.querySelectorAll('[data-bt-view]:is(button)')) {
            const on = button.dataset.btView === view
            button.classList.toggle('on', on)
            button.setAttribute('aria-pressed', String(on))
        }
        let all = 0, learned = 0
        each(root, (node) => { all++; if (node.learned) learned++ })
        const focuses = $('[data-bt-focuses]')
        focuses.hidden = view === 'blackboard' || !learned || learned === all
        put(focuses, choice('focus', 'learned', focus === 'learned', esc(tt(`成长 ${learned}`, `Learned ${learned}`))) + choice('focus', 'all', focus !== 'learned', esc(tt(`全部 ${all}`, `All ${all}`))))
        search.hidden = $('.bt-acts').hidden = view === 'blackboard'
        $('.cu-split').hidden = view !== 'blackboard' ? false : true
        board.hidden = view !== 'blackboard'
        $('.bt-shell').dataset.view = view
        $('[data-bt-history]').setAttribute('aria-pressed', String(sideOpen === 'history'))
    }
    function drawSide() {
        const node = sideOpen === 'node' ? find(root, selected) : null
        side.hidden = !(node || sideOpen === 'history')
        if (side.hidden) { sideOpen = ''; return }
        side.querySelector('span').textContent = sideOpen === 'history' ? tt('历史', 'History') : tt('节点', 'Node')
        const top = sideBody.scrollTop
        put(sideBody, node ? nodeHtml(node, wayTo(root, selected).size - 1) + (records ? triggersHtml(records) : '') + `<p class="bt-path"><code>${esc(node.node)}</code></p>`
            : changes ? changesHtml(changes, root, { selected: change?.number, more: before != null, rewrites }) : loading())
        sideBody.scrollTop = top
    }
    async function readTriggers() {
        const path = selected, got = await agent.memory(id, { node: path, limit: RECENT })
        if (!page.isConnected || path !== selected || sideOpen !== 'node') return
        records = got ? got.records : []
        drawSide()
    }
    async function readChanges(from = null) {
        const got = await agent.behaviorTreeChanges(id, from ? { before: from } : {})
        if (!page.isConnected || sideOpen !== 'history') return
        if (!got) { put(sideBody, problem(failed.get('/api/agent/behavior_tree_changes'), { retry: 'agent-page-retry' })); return }
        const known = new Set(got.changes.map((one) => one.number))
        changes = from ? [...changes, ...got.changes] : [...got.changes, ...(changes || []).filter((one) => !known.has(one.number) && one.number < (got.changes.at(-1)?.number ?? 0))]
        if (from || before == null) before = got.before
        drawSide()
    }

    function select(path) {
        if (!find(root, path)) return
        if (path !== selected) records = null
        selected = path
        sideOpen = 'node'
        change = null
        for (const one of wayTo(root, path)) if (one !== path) open.add(one)
        drawSide()
        drawHeader()
        draw({ at: path })
        side.querySelector('.bt-side-body').scrollTop = 0
        readTriggers()
    }
    function close() {
        const was = sideOpen === 'node' && selected
        sideOpen = ''
        selected = change = null
        drawSide()
        drawHeader()
        draw({ at: was || null })
        if (was) canvas.querySelector(`[data-bt-node="${CSS.escape(was)}"]`)?.focus({ preventScroll: true })
    }
    function fold(path) {
        if (!folded.delete(path)) folded.add(path)
        draw({ at: path })
    }
    async function save(kind) {
        const svg = canvas.querySelector('.st-svg')
        if (!svg) return
        try {
            const drawn = picture(svg, getComputedStyle(stage).backgroundColor)
            downloadBlob(kind === 'png' ? await asPng(drawn) : drawn.blob, `behavior-tree.${kind}`)
        } catch { toast(tt('没有导出，请重试', 'Not exported. Try again.'), { error: true }) }
    }

    const refresh = reader(async () => {
        if (view === 'blackboard') {
            const got = await agent.blackboard(id)
            if (page.isConnected && view === 'blackboard') put(board, got ? blackboardHtml(got) : problem(failed.get('/api/agent/blackboard'), { retry: 'agent-page-retry' }))
            return
        }
        const got = await agent.behaviorTree(id)
        if (!page.isConnected) return
        if (!got) { if (!root) canvas.innerHTML = problem(failed.get('/api/agent/behavior_tree'), { retry: 'agent-page-retry' }); return }
        const fresh = !root
        root = nested(got.nodes)
        rewrites = got.rewrites
        if (!root) { canvas.innerHTML = empty(tt('空', 'Empty'), ''); return }
        if (fresh) {
            if (focus === 'auto') focus = got.nodes.length > GROWN_MANY && hasLearned(root) ? 'learned' : 'all'
            folded = foldedAtFirst(root, { focus })
            each(root, (node, depth) => { if (depth < 2) open.add(node.node) })
        }
        if (selected && !find(root, selected)) { selected = null; if (sideOpen === 'node') sideOpen = '' }
        drawSide() // before the tree is drawn: what is open leaves it less room
        drawHeader()
        draw({ whole: fresh, at: fresh ? null : selected || root.node })
        if (sideOpen === 'node') readTriggers()
        else if (sideOpen === 'history') readChanges()
    })
    function show(next) {
        view = next === 'tree' ? 'canvas' : VIEWS[next] ? next : view
        prefs.set('customizations.treeView', view)
        drawHeader()
        if (view === 'blackboard') put(board, loading())
        else if (root) draw({ whole: true })
        return refresh()
    }

    search.oninput = () => root && draw()
    page.onkeydown = (e) => {
        if (e.key !== 'Escape' || !sideOpen || e.defaultPrevented) return
        e.preventDefault()
        close()
    }
    page.addEventListener('click', (e) => {
        const at = (name) => e.target.closest(`[data-bt-${name}]`)
        let button
        if ((button = at('view')) && button.localName === 'button') return void (button.dataset.btView !== view && show(button.dataset.btView))
        if (!root) return
        if ((button = at('focus'))) {
            focus = button.dataset.btFocus
            prefs.set('customizations.treeFocus', focus)
            opened.clear()
            folded = foldedAtFirst(root, { focus })
            drawHeader()
            draw({ whole: true })
        } else if ((button = at('history'))) {
            if (sideOpen === 'history') return close()
            sideOpen = 'history'
            selected = null
            drawSide()
            drawHeader()
            draw()
            readChanges()
        } else if ((button = at('export'))) menu(button, ['png', 'svg'].map((kind) => ({ label: kind.toUpperCase(), run: () => save(kind) })), { align: 'end', label: tt('导出', 'Export') })
        else if ((button = at('layout'))) {
            menu(button, LAYOUTS.map((one) => ({ label: LAYOUT_NAMES[one](), on: one === mode, run: () => { mode = one; prefs.set('customizations.treeLayout', one); draw({ whole: true }) } })), { side: 'top', align: 'start', label: tt('布局', 'Layout') })
        } else if (at('fold-all')) {
            const whole = !folded.size
            folded = whole ? foldedAtFirst(root, { focus, budget: 0 }) : new Set()
            draw(whole ? { whole } : { at: selected || root.node })
        } else if (at('fit')) camera.fit()
        else if ((button = at('zoom'))) camera.zoom(button.dataset.btZoom === '1' ? 1 : camera.camera.scale * Number(button.dataset.btZoom))
        else if ((button = at('fold'))) fold(button.dataset.btFold)
        else if ((button = at('others'))) {
            const path = button.dataset.btOthers
            if (!opened.delete(path)) opened.add(path)
            draw({ at: path })
        } else if ((button = at('open'))) {
            if (!open.delete(button.dataset.btOpen)) open.add(button.dataset.btOpen)
            draw()
        } else if ((button = at('go'))) select(button.dataset.btGo)
        else if ((button = at('change'))) {
            const number = Number(button.dataset.btChange)
            change = change?.number === number ? null : changes.find((one) => one.number === number)
            drawSide()
            draw({ at: change?.nodes.find((path) => find(root, path)) || null })
        } else if (at('earlier')) readChanges(before)
        else if (at('close')) close()
    })
    drawHeader()
    if (view === 'blackboard') put(board, loading())
    refresh()
    return { refresh, show }
}
