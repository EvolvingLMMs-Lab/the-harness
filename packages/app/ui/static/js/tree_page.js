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
import { callsText, directionText, itemsText, judgmentText, nested, nodeName, objectText, recordText, rewritesText, thresholdText, valueText, whatText, withLatest } from './agent_text.js'
import { each, find, foldedAtFirst, hasLearned, layout, LAYOUTS, project, wayTo } from './tree_layout.js'
import { asPng, cameraOf, picture, signOf, signSvg, treeSvg } from './tree_canvas.js'

const VIEWS = { canvas: ['branch', () => tt('树图', 'Tree')], list: ['menu', () => tt('列表', 'List')], blackboard: ['mosaic', () => tt('黑板', 'Blackboard')] }
const LAYOUT_NAMES = { radial: () => tt('◎ 中心辐射', '◎ Radial'), up: () => tt('↑ 向上生长', '↑ Upward'), down: () => tt('↓ 自上而下', '↓ Top-down'), right: () => tt('→ 从左到右', '→ Left-to-right') }
const GROWN_MANY = 24 // from how many nodes on only what was learned is shown at first
const RECENT = 5
const RETRY = { retry: 'agent-page-retry' }

const signName = (node) => word('tree', signOf(node))
const dated = (time) => `<time title="${esc(new Date(time * 1000).toLocaleString())}">${esc(when(time))}</time>`
const nothing = () => empty(tt('空', 'Empty'), '')

// The items that the last tick was for are marked: `came` has their numbers.
export function blackboardHtml({ items = [], came = [] } = {}) {
    if (!items.length) return nothing()
    return `<table class="ag-board"><thead><tr><th>${tt('条目', 'Item')}</th><th>${tt('对象', 'Object')}</th><th class="num">${tt('值', 'Value')}</th></tr></thead><tbody>`
        + items.map((item, at) => `<tr${came.includes(at) ? ' class="on"' : ''}><td>${esc(whatText(item.what))}${came.includes(at) ? ' ' + mark(word('tree', 'this tick'), 'prop') : ''}</td>`
            + `<td>${item.object ? `<code>${esc(item.object)}</code>` : ''}</td><td class="num">${esc(valueText(item.what, item.value))}</td></tr>`).join('')
        + `</tbody></table>`
}

// ── a node ──
const section = (title, inside) => `<section class="bt-part"><h4>${esc(title)}</h4>${inside}</section>`
// An object by its name, with `<path>/*` for any that it contains; what is no path is a word already.
const objectHtml = (path) => `<span class="bt-object" title="${esc(path)}">${esc(!path.startsWith('/') ? path : path.endsWith('/*') ? `${objectText(path)} · ${word('tree', 'any')}` : objectText(path))}</span>`
// How often what a node does was triggered; of one that contains others, all these together.
const triggersOf = (node) => (node.triggers || 0) + node.nodes.reduce((sum, one) => sum + triggersOf(one), 0)

function judgmentHtml(judgment) {
    const items = itemsText(judgment.item).map(({ name, about }) => `<b>${esc(name)}</b>${about.map(objectHtml).join('')}`)
    const strength = judgment.item === 'cause' || !['clock', 'time of day', 'remaining quota'].includes(judgment.item.what)
    return `<li>${items.join(`<i>${word('tree', 'or')}</i>`)}<small>${esc([strength ? word('tree', 'strength') : '', directionText(judgment.direction), thresholdText(judgment)].filter(Boolean).join(' '))}</small></li>`
}

const callHtml = ({ name, path, given }) => `<li><b>${esc(name)}</b>${path ? objectHtml(path) : ''}`
    + `${given.length ? `<dl>${given.map((one) => `<dt>${esc(one.name)}</dt><dd>${esc(one.value)}</dd>`).join('')}</dl>` : ''}</li>`

const lines = (rows) => `<ul class="bt-lines">${rows.join('')}</ul>`
const nodeButton = (node) => `<button type="button" class="bt-go" data-bt-go="${esc(node.node)}" title="${esc(node.node)}">${signSvg(node)}<span>${esc(nodeName(node))}</span></button>`

function conditionHtml({ condition = [] }) {
    return section([tt('条件', 'When'), condition.length > 1 ? tt('全部满足', 'all of') : ''].filter(Boolean).join(' · '), condition.length ? lines(condition.map(judgmentHtml)) : `<p>${tt('无', 'None')}</p>`)
}

function actionHtml({ action }) {
    if (!action) return ''
    const calls = lines(callsText(action).map(callHtml))
    if (action.kind === 'call') return section(tt('动作', 'Does'), calls)
    return section(tt('动作', 'Does'), lines([`<li><b>${word('tree', action.kind)}</b></li>`])) + (action.before?.length ? section(tt('唤醒前', 'Before that'), calls) : '')
}

export function triggersHtml(records) {
    return section(tt('最近触发', 'Recent triggers'), !records.length ? `<p>${tt('无', 'None')}</p>` : lines(records.map((record) => {
        const { came, result } = recordText(record), names = [...new Set(came.map((one) => one.name))]
        return `<li><b>${esc(names.join(tt('、', ', ')) || word('item', 'clock event'))}</b>${came.length === 1 && came[0].object ? objectHtml(came[0].object) : ''}`
            + `<small>${dated(record.time)}${result ? mark(result.state, result.tone) : mark(word('result', 'in progress'), 'prop')}</small>`
            + `${result?.reason ? `<p class="c-failed">${esc(result.reason)}</p>` : ''}</li>`
    })))
}

// `records`: the last triggers of a node that does something, null while they are read.
export function nodeHtml(node, { depth = 1, records = null, rewrites = 0 } = {}) {
    const name = nodeName(node, depth), kind = signName(node), triggers = triggersOf(node)
    const about = [name === kind ? '' : kind, tt(`触发 ${triggers} 次`, `${triggers} ${triggers === 1 ? 'trigger' : 'triggers'}`), depth ? '' : rewritesText(rewrites)].filter(Boolean).join(' · ')
    const marks = [node.rewritten != null ? mark(word('tree', 'rewritten')) : node.learned ? mark(word('tree', 'learned'), 'eff') : '', node.running ? mark(word('result', 'in progress'), 'prop') : '']
    return `<header class="bt-about">${signSvg(node, depth)}<div><h3>${esc(name)}</h3><p>${esc(about)}</p></div>${marks.join('')}</header>`
        + conditionHtml(node) + actionHtml(node)
        + (node.nodes.length ? section(tt(`包含 ${node.nodes.length}`, `Contains ${node.nodes.length}`), `<div class="bt-gos">${node.nodes.map(nodeButton).join('')}</div>`) : '')
        + (node.action && records ? triggersHtml(records) : '')
        + `<p class="bt-path"><code>${esc(node.node)}</code></p>`
}

// ── how the tree changed ──
const CHANGES = {
    plant: () => tt('最初的节点', 'The first nodes'), grow: (count) => tt(`长出 ${count} 个节点`, `Grew ${count} ${count === 1 ? 'node' : 'nodes'}`), add: () => tt('新增节点', 'Added a node'),
    change: () => tt('修改节点', 'Changed a node'), remove: () => tt('移除节点', 'Removed a node'),
}

// What a node was when it came into the tree, null if none of these changes says it.
function givenAs(path, changes) {
    for (const { program, nodes, given } of changes) {
        const at = nodes.indexOf(path), was = at < 0 ? null : program === 'grow' ? given.nodes?.[at]?.node : program === 'add' ? given : null
        if (was?.kind) return { ...was, node: path, nodes: [] }
    }
    return null
}

// The nodes that a change was about: {path, there: whether it is in the tree, node: as it is now, or as it was given, null if neither is known}.
export const changedNodes = (change, root, changes) => change.nodes.map((path) => {
    const now = find(root, path)
    return { path, there: !!now, node: now || givenAs(path, changes) }
})

export function changesHtml(changes, root, { selected = null, more = false } = {}) {
    if (!changes.length) return nothing()
    return `<ol class="bt-changes">${changes.map((change) => {
        const about = changedNodes(change, root, changes), on = change.number === selected
        const nameOf = ({ path, node }) => (node ? nodeName(node, path === root.node ? 0 : 1) : objectText(path))
        const gone = (one) => `<p class="bt-gone" title="${esc(one.path)}">${one.node ? signSvg(one.node) : ''}<span>${esc(nameOf(one))}</span>${mark(tt('已移除', 'Removed'), 'off')}</p>`
        return `<li><button type="button" data-bt-change="${change.number}" aria-expanded="${on}"${on ? ' class="on"' : ''}><b>${esc(CHANGES[change.program](about.length))}</b>${dated(change.time)}`
            + `<span>${esc([...new Set(about.map(nameOf))].join(tt('、', ', ')))}</span></button>`
            + (on ? `<div class="bt-gos">${about.map((one) => (one.there ? nodeButton(one.node) : gone(one))).join('')}</div>` : '') + '</li>'
    }).join('')}</ol>` + (more ? `<div class="ag-more"><button type="button" class="b" data-bt-earlier>${tt('更早', 'Earlier')}</button></div>` : '')
}

// ── the list ──
const holds = (node, paths) => paths.has(node.node) || node.nodes.some((one) => holds(one, paths))

export function listHtml(root, { open, selected = null, matches = null, focus = 'all' }) {
    const only = focus === 'learned' && hasLearned(root)
    const row = (node, depth) => {
        const inside = matches ? node.nodes.filter((one) => holds(one, matches)) : only && depth ? node.nodes.filter(hasLearned) : node.nodes
        const opened = !!matches || open.has(node.node), triggers = triggersOf(node)
        return `<div class="bt-row${selected === node.node ? ' on' : ''}" style="padding-left:${8 + depth * 16}px">`
            + (inside.length ? `<button type="button" class="bt-tw" data-bt-open="${esc(node.node)}" aria-expanded="${opened}" aria-label="${opened ? tt('折叠', 'Collapse') : tt('展开', 'Expand')}">${icon(opened ? 'down' : 'right', 11)}</button>` : '<span class="bt-tw"></span>')
            + `<button type="button" class="bt-pick" data-bt-go="${esc(node.node)}" title="${esc(node.node)}">${signSvg(node, depth)}<span>${esc(nodeName(node, depth))}</span>`
            + `${node.running ? `<i title="${word('result', 'in progress')}"></i>` : ''}${triggers ? `<small>${triggers}</small>` : ''}</button></div>`
            + (opened ? inside.map((one) => row(one, depth + 1)).join('') : '')
    }
    return matches && !matches.size ? empty(tt('没有匹配的节点', 'No matching nodes'), '') : row(root, 0)
}

// The paths of the nodes in whose words a text is; null for no text.
export function matching(root, text) {
    const sought = text.trim().toLowerCase()
    if (!sought) return null
    const found = new Set()
    each(root, (node, depth) => {
        const calls = callsText(node.action).flatMap(({ name, path, given }) => [name, path, ...given.map((one) => one.value)])
        const words = [node.node, nodeName(node, depth), signName(node), node.action?.program, ...(node.condition || []).map(judgmentText), ...calls]
        if (words.join('\n').toLowerCase().includes(sought)) found.add(node.node)
    })
    return found
}

// ── the page ──
const choice = (attr, key, on, inside, title = '') => `<button type="button" data-bt-${attr}="${key}" aria-pressed="${on}"${on ? ' class="on"' : ''}${title ? ` title="${title}"` : ''}>${inside}</button>`
const command = (attrs, sign, name) => `<button type="button" class="b quiet" ${attrs} title="${name}">${icon(sign, 13)}<span>${name}</span></button>`
let view = prefs.get('customizations.treeView', 'canvas') // the one that was open last
const viewOf = (asked) => (VIEWS[asked] ? asked : asked === 'tree' && view === 'blackboard' ? 'canvas' : VIEWS[view] ? view : 'canvas')

function pageHtml() {
    return `<div class="ag-page bt-page"><header class="cu-head bt-head">${ic('sidebar', tt('展开左栏', 'Show sidebar'), { act: 'side-toggle', keys: keysOf('sidebar'), cls: 'show-side' })}
        <h2>${tt('行为树', 'Behavior tree')}</h2>
        <div class="bt-sw" role="group" aria-label="${tt('视图', 'View')}" data-bt-views></div>
        <div class="bt-sw bt-counts" role="group" aria-label="${tt('显示的节点', 'Nodes shown')}" data-bt-focuses></div>
        <input class="field bt-search" type="search" placeholder="${tt('搜索节点…', 'Search nodes…')}" aria-label="${tt('搜索节点', 'Search nodes')}">
        <div class="bt-acts">${command('data-bt-history aria-pressed="false"', 'clock', tt('历史', 'History'))}${command('data-bt-export aria-haspopup="menu"', 'download', tt('导出', 'Export'))}</div>
    </header><div class="cu-body bt-body">
        <div class="cu-split">
            <div class="cu-left bt-list"></div>${sashHtml('custom')}
            <div class="bt-stage"><div class="st-canvas">${loading()}</div>
                <div class="st-legend" aria-hidden="true"><span><i class="round"></i>${tt('组合', 'Combinator')}</span><span><i></i>${tt('动作', 'Action')}</span><span><i class="gate"></i>${tt('条件', 'Condition')}</span></div>
                <div class="st-zoom" role="group" aria-label="${tt('画布', 'Canvas')}">
                    <button type="button" class="b quiet" data-bt-layout aria-haspopup="menu">${tt('布局', 'Layout')}</button><button type="button" class="b quiet" data-bt-fold-all></button>
                    ${ic('minus', tt('缩小', 'Zoom out'), { attrs: 'data-bt-zoom="0.83"' })}<button type="button" class="st-scale" data-bt-actual title="${tt('重置为 100%', 'Reset to 100%')}">100%</button>
                    ${ic('plus', tt('放大', 'Zoom in'), { attrs: 'data-bt-zoom="1.2"' })}<button type="button" class="b quiet" data-bt-fit>${tt('适配', 'Fit')}</button>
                </div></div>
            <aside class="bt-side" hidden><header><h3></h3>${ic('close', tt('关闭', 'Close'), { attrs: 'data-bt-close' })}</header><div class="bt-side-body" tabindex="-1"></div></aside>
        </div><div class="ag-body bt-board" tabindex="-1" hidden></div>
    </div></div>`
}

// Other HTML in a box; what had the keyboard there has it again.
function redraw(box, html) {
    const at = box.contains(document.activeElement) && [...document.activeElement.attributes].find(({ name }) => name.startsWith('data-bt-'))
    if (put(box, html) && at) box.querySelector(`[${at.name}="${CSS.escape(at.value)}"]`)?.focus({ preventScroll: true })
}

export function mountTree(app, host, first = null) {
    const id = app.identity.id
    view = viewOf(first)
    host.innerHTML = pageHtml()
    const page = host.firstElementChild, $ = (at) => page.querySelector(at)
    const stage = $('.bt-stage'), canvas = $('.st-canvas'), side = $('.bt-side'), sideBody = $('.bt-side-body'), board = $('.bt-board'), list = $('.bt-list'), search = $('.bt-search')
    let root = null, rewrites = 0
    let folded = new Set(), focus = prefs.get('customizations.treeFocus', 'auto'), mode = prefs.get('customizations.treeLayout', 'radial')
    let beside = '', selected = null, records = null // what is open at the side: '' | 'node' | 'history'
    let changes = null, before = null, change = null
    const opened = new Set(), open = new Set() // where the first nodes are shown among those that were learned, and what is unfolded in the list
    if (!LAYOUTS.includes(mode)) mode = 'radial'

    const camera = cameraOf(stage, {
        onScale: (scale) => { $('.st-scale').textContent = `${Math.round(scale * 100)}%` },
        onSelect: select, onFold: fold, onBackground: () => beside === 'node' && close(),
    })
    const projected = (found = []) => project(root, { focus, folded, opened, found: new Set(found) })

    function drawHeader() {
        let all = 0, learned = 0
        each(root, (node) => { all++; if (node.learned) learned++ })
        const onBoard = view === 'blackboard', focuses = $('[data-bt-focuses]')
        redraw($('[data-bt-views]'), Object.entries(VIEWS).map(([key, [sign, name]]) => choice('view', key, key === view, `${icon(sign, 13)}<span>${name()}</span>`, name())).join(''))
        redraw(focuses, choice('focus', 'learned', focus === 'learned', tt(`成长 ${learned}`, `Learned ${learned}`)) + choice('focus', 'all', focus !== 'learned', tt(`全部 ${all}`, `All ${all}`)))
        focuses.hidden = onBoard || !learned || learned === all
        search.hidden = $('.bt-acts').hidden = $('.cu-split').hidden = onBoard
        board.hidden = !onBoard
        $('.bt-body').dataset.view = view
        $('[data-bt-history]').setAttribute('aria-pressed', String(beside === 'history'))
        $('[data-bt-fold-all]').textContent = folded.size ? tt('展开', 'Expand') : tt('收拢', 'Fold')
    }
    function drawSide() {
        side.hidden = !beside
        if (!beside) return
        side.querySelector('h3').textContent = beside === 'history' ? tt('历史', 'History') : tt('节点', 'Node')
        redraw(sideBody, beside === 'node' ? nodeHtml(find(root, selected), { depth: wayTo(root, selected).size - 1, records, rewrites })
            : changes ? changesHtml(changes, root, { selected: change?.number, more: before != null }) : loading())
    }
    // Everything as it is now. The side is first: what is open there leaves the tree less room.
    function draw(seen = {}) {
        drawHeader()
        drawSide()
        if (view === 'blackboard') return
        const matches = matching(root, search.value), shown = layout(projected(matches || []), view === 'list' ? 'right' : mode)
        redraw(list, view === 'list' ? listHtml(root, { open, selected, matches, focus }) : '')
        redraw(canvas, treeSvg(shown, { selected, way: wayTo(root, selected), matches, changed: new Set(change?.nodes) }))
        camera.look(shown, seen)
    }

    async function readTriggers() {
        const path = selected
        if (!find(root, path)?.action) return
        const got = await agent.memory(id, { node: path, limit: RECENT })
        if (!page.isConnected || path !== selected || !got) return
        records = got.records
        drawSide()
    }
    async function readChanges(from = null) {
        const got = await agent.behaviorTreeChanges(id, from ? { before: from } : {})
        if (!page.isConnected || beside !== 'history') return
        if (!got) { if (!changes) put(sideBody, problem(failed.get('/api/agent/behavior_tree_changes'), RETRY)); return }
        const next = from ? { records: [...changes, ...got.changes] } : withLatest(changes || [], got.changes, 'number')
        if (!next.joined) before = got.before
        changes = next.records
        drawSide()
    }

    // Unfolds what these nodes are in, if they are not to be seen.
    function reveal(paths) {
        for (const path of paths) {
            const way = [...wayTo(root, path)].filter((one) => one !== path)
            for (const one of way) open.add(one)
            if (find(projected(), path)) continue
            for (const one of way) { folded.delete(one); if (!find(projected(), path)) opened.add(one) }
        }
    }
    function select(path) {
        if (!find(root, path)) return
        const within = side.contains(document.activeElement)
        if (path !== selected) records = null
        selected = path
        beside = 'node'
        change = null
        reveal([path])
        draw()
        camera.show(path)
        sideBody.scrollTop = 0
        if (within) sideBody.focus({ preventScroll: true })
        readTriggers()
    }
    function showHistory() {
        if (beside === 'history') return close()
        beside = 'history'
        selected = records = null
        draw()
        readChanges()
    }
    function showChange(number) {
        change = change?.number === number ? null : changes.find((one) => one.number === number)
        const there = (change?.nodes || []).filter((path) => find(root, path))
        reveal(there)
        draw()
        if (there.length) camera.show(there[0])
    }
    function close() {
        const was = beside === 'node' ? `[data-bt-node="${CSS.escape(selected)}"]` : '[data-bt-history]', within = side.contains(document.activeElement)
        beside = ''
        selected = records = change = null
        draw()
        camera.back()
        if (within) $(was)?.focus({ preventScroll: true })
    }
    function fold(path) {
        if (!folded.delete(path)) folded.add(path)
        draw({ at: path })
    }
    function foldAll() {
        const whole = !folded.size
        folded = whole ? foldedAtFirst(root, { focus, budget: 0 }) : new Set()
        draw(whole ? { anew: true } : { at: selected || root.node })
    }
    async function save(kind) {
        try {
            const drawn = picture(canvas.querySelector('.st-svg'), getComputedStyle(stage).backgroundColor)
            downloadBlob(kind === 'png' ? await asPng(drawn) : drawn.blob, `behavior-tree.${kind}`)
        } catch { toast(tt('没有导出，请重试', 'Not exported. Try again.'), { error: true }) }
    }

    async function readBoard() {
        const got = await agent.blackboard(id)
        if (page.isConnected && (got || !board.querySelector('table'))) put(board, got ? blackboardHtml(got) : problem(failed.get('/api/agent/blackboard'), RETRY))
    }
    async function readTree() {
        const got = await agent.behaviorTree(id)
        if (!page.isConnected) return
        if (!got) { if (!root) put(canvas, problem(failed.get('/api/agent/behavior_tree'), RETRY)); return }
        const anew = !root
        root = nested(got.nodes)
        rewrites = got.rewrites
        if (!root) { put(canvas, nothing()); return }
        if (anew) {
            if (focus === 'auto') focus = got.nodes.length > GROWN_MANY && hasLearned(root) ? 'learned' : 'all'
            folded = foldedAtFirst(root, { focus })
            each(root, (node, depth) => { if (depth < 2) open.add(node.node) })
        }
        if (selected && !find(root, selected)) beside = selected = null
        draw({ anew })
        if (beside === 'node') readTriggers()
        else if (beside === 'history') readChanges()
    }
    const refresh = reader(() => (view === 'blackboard' ? readBoard() : readTree()))
    function show(next) {
        view = viewOf(next)
        prefs.set('customizations.treeView', view)
        if (view === 'blackboard') put(board, loading())
        if (root) draw({ anew: true })
        else drawHeader()
        return refresh()
    }

    // What the buttons do, by their data-bt-…; the value of it is given.
    const DOES = {
        focus(next) {
            focus = next
            prefs.set('customizations.treeFocus', focus)
            opened.clear()
            folded = foldedAtFirst(root, { focus })
            draw({ anew: true })
        },
        history: showHistory, change: (number) => showChange(Number(number)), earlier: () => readChanges(before), close, go: select, fold, 'fold-all': foldAll,
        others(path) { if (!opened.delete(path)) opened.add(path); draw({ at: path }) },
        open(path) { if (!open.delete(path)) open.add(path); draw() },
        fit: camera.fit, actual: () => camera.zoom(1), zoom: (ratio) => camera.by(Number(ratio)),
        export: (_, button) => menu(button, ['png', 'svg'].map((kind) => ({ label: kind.toUpperCase(), run: () => save(kind) })), { align: 'end', label: tt('导出', 'Export') }),
        layout: (_, button) => menu(button, LAYOUTS.map((one) => ({ label: LAYOUT_NAMES[one](), checked: one === mode, run() { mode = one; prefs.set('customizations.treeLayout', mode); draw({ anew: true }) } })),
            { side: 'top', label: tt('布局', 'Layout') }),
    }
    page.addEventListener('click', (e) => {
        const button = e.target.closest('button, [role="button"]'), name = button?.getAttributeNames().find((one) => one.startsWith('data-bt-'))
        const what = name?.slice('data-bt-'.length)
        if (what === 'view') { if (button.dataset.btView !== view) show(button.dataset.btView) } else if (root && DOES[what]) DOES[what](button.getAttribute(name), button)
    })
    search.oninput = () => root && draw()
    drawHeader()
    if (view === 'blackboard') put(board, loading())
    refresh()
    return { refresh, show, escape: () => !!beside && (close(), true) }
}
