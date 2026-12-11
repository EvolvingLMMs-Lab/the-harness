// Upward Growing Tree (Option B) layout engine, DOI projection, SVG renderer, and pan/zoom stage.
// Renders real Behavior Tree nodes bottom-up (root at base, 4 real planes at mid-trunk,
// learned habits & skills in the upper canopy) with HCI figure-ground separation (Learned/All),
// DOITree inline subtree collapse (+N), and live path attribution dimming on Simulate.
import { esc, tt, treeNodeLabel } from './i18n.js'

const BRANCH_TONES = {
    safety: 'safety',
    context_assembly: 'context',
    dispatch: 'dispatch',
    self_maintenance: 'growth',
    learning_evolution: 'growth',
}

// Human-readable conceptual labels for the 4 real engine planes + root (engine ID stays in tooltip/inspector).
const PLANE_LABELS = {
    root: ['行为树', 'Behavior Tree'],
    safety: ['安全边界', 'Safety'],
    context_assembly: ['情境记忆', 'Context'],
    dispatch: ['事件反射', 'Dispatch'],
    self_maintenance: ['自主维护', 'Self-care'],
}

function walkTree(nodes, fn, parent = null, depth = 0, branchRoot = null) {
    for (const node of nodes || []) {
        const nextBranch = depth === 0
            ? (node.name || 'root')
            : (depth === 1 ? (node.name || 'custom') : branchRoot)
        fn(node, parent, depth, nextBranch)
        if (node.children && node.children.length) {
            walkTree(node.children, fn, node, depth + 1, nextBranch)
        }
    }
}

export function displayNodeLabel(node, depth = 2) {
    if (!node) return ''
    if (depth <= 1 && node.name && PLANE_LABELS[node.name]) {
        const [zh, en] = PLANE_LABELS[node.name]
        return tt(zh, en)
    }
    const lbl = node.label
    if (lbl && typeof lbl === 'object') {
        const picked = treeNodeLabel(node)
        if (picked) return picked
    }
    const about = String(node.about || '').trim()
    if (about && about.length <= 22 && !about.includes('->') && !about.includes('→')) {
        return about
    }
    const raw = String(node.name || '').trim()
    if (!raw) return about
    const stripped = raw.startsWith('ctx_') && raw.length > 4 ? raw.slice(4) : raw
    return stripped.replace(/_/g, ' ')
}

export function nodeTone(node, branchRoot) {
    if (!node) return 'dispatch'
    if (node.name === 'root') return 'root'
    if (node.custom) return 'custom'
    if (node.invariant === 'hard' || node.core) {
        if (branchRoot === 'safety') return 'safety'
        return 'core'
    }
    if (branchRoot && BRANCH_TONES[branchRoot]) return BRANCH_TONES[branchRoot]
    if (node.do && typeof node.do === 'object') {
        if ('inject' in node.do) return 'context'
        if ('skill' in node.do) return 'growth'
        if ('stop' in node.do) return 'safety'
    }
    return 'dispatch'
}

export function nodeTier(node, depth, hasChildren) {
    if (depth === 0) return 'root'
    if (depth === 1) return 'trunk'
    if (hasChildren) return 'branch'
    if (node.custom) return 'custom'
    return 'leaf'
}

export function nodeRadius(tier, uses = 0) {
    const useBoost = uses > 0 ? Math.min(5, Math.log10(uses + 1) * 2.0) : 0
    if (tier === 'root') return 30
    if (tier === 'trunk') return 22 + Math.min(3, useBoost * 0.55)
    if (tier === 'branch') return 16 + useBoost * 0.6
    if (tier === 'custom') return 15 + useBoost * 0.9
    return 12.5 + useBoost * 0.7
}

export function computeTreeSummary(nodes, apiSummary = null, git = null) {
    const commits = git && typeof git.total_commits === 'number'
        ? git.total_commits
        : (git && Array.isArray(git.log) ? git.log.length : 0)
    if (apiSummary && typeof apiSummary === 'object' && typeof apiSummary.total === 'number') {
        return {
            total: Number(apiSummary.total || 0),
            enabled: Number(apiSummary.enabled || 0),
            custom: Number(apiSummary.custom || 0),
            hard: Number(apiSummary.hard || 0),
            leaves: Number(apiSummary.leaves || 0),
            active_lit: Number(apiSummary.active_lit || 0),
            total_uses: Number(apiSummary.total_uses || 0),
            commits,
        }
    }
    const out = { total: 0, enabled: 0, custom: 0, hard: 0, leaves: 0, active_lit: 0, total_uses: 0, commits }
    walkTree(nodes, (n) => {
        const kids = Array.isArray(n.children) ? n.children : []
        const isLeaf = n.kind === 'leaf' || (kids.length === 0 && !!n.do)
        out.total += 1
        if (n.enabled !== false) out.enabled += 1
        if (n.custom) out.custom += 1
        if (n.invariant === 'hard' || n.core) out.hard += 1
        if (isLeaf) out.leaves += 1
        if (n.lit) out.active_lit += 1
        out.total_uses += Number(n.uses || 0)
    })
    return out
}

export function ancestorSetOf(nodes, targetName) {
    const set = new Set()
    if (!targetName) return set
    const dfs = (list, trail) => {
        for (const n of list || []) {
            const next = [...trail, n.name]
            if (n.name === targetName) {
                for (const id of next) set.add(id)
                return true
            }
            if (n.children && n.children.length && dfs(n.children, next)) return true
        }
        return false
    }
    dfs(nodes, [])
    return set
}

// Compute metadata for every node (descendant counts, custom presence, aggregated uses).
function analyzeSubtrees(nodes) {
    const stats = new Map()
    const visit = (node) => {
        const kids = Array.isArray(node.children) ? node.children : []
        let descTotal = 0
        let descCustom = 0
        let descUses = 0
        for (const c of kids) {
            const cs = visit(c)
            descTotal += 1 + cs.descTotal
            descCustom += (c.custom ? 1 : 0) + cs.descCustom
            descUses += Number(c.uses || 0) + cs.descUses
        }
        const info = {
            descTotal,
            descCustom,
            descUses,
            hasCustom: !!node.custom || descCustom > 0,
            childCount: kids.length,
        }
        stats.set(node.name, info)
        return info
    }
    for (const r of nodes || []) visit(r)
    return stats
}

// Determine default collapsed composite nodes using DOITree budget (keeps initial canvas within working memory).
export function defaultCollapsedSet(rawNodes, opts = {}) {
    const focusMode = opts.focusMode || 'all'
    const budget = Number(opts.budget || 18)
    const collapsed = new Set()
    const roots = Array.isArray(rawNodes) ? rawNodes : []
    if (!roots.length) return collapsed

    const stats = analyzeSubtrees(roots)
    const anyCustom = roots.some((r) => stats.get(r.name)?.hasCustom)
    const learnedOnly = focusMode === 'learned' && anyCustom

    const keptKidsOf = (node, depth) => {
        const kids = Array.isArray(node.children) ? node.children : []
        if (!learnedOnly) return kids
        if (depth === 0) return kids // always keep 4 real planes
        return kids.filter((c) => stats.get(c.name)?.hasCustom)
    }

    // Count uncollapsed visible nodes in this mode.
    let uncollapsedCount = 0
    const countVis = (node, depth) => {
        uncollapsedCount += 1
        for (const c of keptKidsOf(node, depth)) countVis(c, depth + 1)
    }
    for (const r of roots) countVis(r, 0)
    if (uncollapsedCount <= budget) return collapsed

    // Collapse composite nodes at depth >= 2, except a sole bridge child whose immediate expansion stays compact.
    const candidates = []
    const mark = (node, depth, sibCount) => {
        const kids = keptKidsOf(node, depth)
        if (!kids.length) return
        if (depth >= 2) {
            if (sibCount === 1 && depth === 2 && kids.length <= 4) {
                candidates.push({ node, kids, depth })
            } else {
                collapsed.add(node.name)
                return
            }
        }
        for (const c of kids) mark(c, depth + 1, kids.length)
    }
    for (const r of roots) mark(r, 0, roots.length)

    // For sole bridge nodes kept open (e.g. dispatch -> awake_own), collapse their nested composite children.
    for (const cand of candidates) {
        for (const c of cand.kids) {
            if (keptKidsOf(c, cand.depth + 1).length > 0) collapsed.add(c.name)
        }
    }
    return collapsed
}

// Project raw Behavior Tree into the rendered tree applying Learned/All focus, inline DOI collapse,
// and force-visible paths (e.g. active Simulate hit or Search match).
export function projectSkillTree(rawNodes, opts = {}) {
    const roots = Array.isArray(rawNodes) ? rawNodes : []
    const focusMode = opts.focusMode || 'all'
    const collapsed = opts.collapsed instanceof Set ? opts.collapsed : new Set()
    const expandedCore = opts.expandedCore instanceof Set ? opts.expandedCore : new Set()
    const forceVisible = opts.forceVisible instanceof Set ? opts.forceVisible : new Set()
    const query = String(opts.query || '').trim().toLowerCase()

    const stats = analyzeSubtrees(roots)
    const anyCustom = roots.some((r) => stats.get(r.name)?.hasCustom)
    const learnedOnly = focusMode === 'learned' && anyCustom

    // Build set of nodes that match query or have a matching descendant (always auto-revealed).
    const queryReveal = new Set()
    if (query) {
        const markQ = (node) => {
            const lbl = node.label && typeof node.label === 'object' ? `${node.label.zh || ''} ${node.label.en || ''}` : ''
            const selfHit = `${node.name} ${node.about || ''} ${lbl} ${displayNodeLabel(node, 2)}`.toLowerCase().includes(query)
            let kidHit = false
            for (const c of node.children || []) {
                if (markQ(c)) kidHit = true
            }
            if (selfHit || kidHit) {
                queryReveal.add(node.name)
                return true
            }
            return false
        }
        for (const r of roots) markQ(r)
    }

    // Build set of ancestors of forceVisible nodes so they stay open and visible.
    const forceReveal = new Set(forceVisible)
    for (const name of forceVisible) {
        for (const anc of ancestorSetOf(roots, name)) forceReveal.add(anc)
    }

    const projectNode = (node, depth) => {
        const rawKids = Array.isArray(node.children) ? node.children : []
        const st = stats.get(node.name) || { descTotal: 0, descCustom: 0, descUses: 0, hasCustom: !!node.custom }
        const coreOpenedHere = expandedCore.has(node.name)

        let keptKids = rawKids
        let hiddenCoreCount = 0
        if (learnedOnly && depth >= 1 && !coreOpenedHere) {
            keptKids = []
            for (const c of rawKids) {
                const cst = stats.get(c.name)
                const keep = !!(cst?.hasCustom || forceReveal.has(c.name) || queryReveal.has(c.name))
                if (keep) keptKids.push(c)
                else hiddenCoreCount += 1 + (cst ? cst.descTotal : 0)
            }
        }

        const autoOpen = (query && queryReveal.has(node.name))
            || (forceReveal.has(node.name) && rawKids.some((c) => forceReveal.has(c.name)))
        const isCollapsed = keptKids.length > 0 && collapsed.has(node.name) && !autoOpen

        let hiddenCollapsedCount = 0
        let hiddenCollapsedCustom = 0
        let children = []
        if (isCollapsed) {
            for (const c of keptKids) {
                const cst = stats.get(c.name)
                hiddenCollapsedCount += 1 + (cst ? cst.descTotal : 0)
                hiddenCollapsedCustom += (c.custom ? 1 : 0) + (cst ? cst.descCustom : 0)
            }
        } else {
            children = keptKids.map((c) => projectNode(c, depth + 1))
        }

        const isSkeleton = learnedOnly && !node.custom
        return {
            ...node,
            children,
            _rawChildCount: rawKids.length,
            _keptChildCount: keptKids.length,
            _collapsed: isCollapsed,
            _hiddenCount: hiddenCollapsedCount,
            _hiddenCustomCount: hiddenCollapsedCustom,
            _hiddenCoreCount: hiddenCoreCount,
            _coreExpanded: coreOpenedHere && learnedOnly && depth >= 1 && rawKids.some((c) => !stats.get(c.name)?.hasCustom),
            _skeleton: isSkeleton,
            _subtreeUses: Number(node.uses || 0) + st.descUses,
        }
    }

    return {
        nodes: roots.map((r) => projectNode(r, 0)),
        learnedActive: learnedOnly,
        hasCustom: anyCustom,
    }
}

export function truncateLabel(text, maxLen = 18) {
    const raw = String(text || '').trim()
    if (!raw) return ''
    if (raw.length <= maxLen) return raw
    return `${raw.slice(0, Math.max(1, maxLen - 1))}…`
}

function measureLabelWidth(text) {
    let px = 0
    for (const ch of String(text || '')) {
        px += ch.codePointAt(0) > 0x7f ? 13.6 : 8.1
    }
    return Math.max(60, Math.min(196, Math.round(px + 22)))
}

export function computeUpwardLayout(treeNodes, opts = {}) {
    const minLeafGap = opts.minLeafGap || 124
    const levelHeight = opts.levelHeight || 198
    const padX = opts.padX || 92
    const padTop = opts.padTop || 114
    const padBottom = opts.padBottom || 118

    const roots = Array.isArray(treeNodes) ? treeNodes : []
    if (!roots.length) {
        return {
            width: 960,
            height: 540,
            viewBox: '0 0 960 540',
            nodes: [],
            byName: new Map(),
            edges: [],
            maxDepth: 0,
            rootCenter: { x: 480, y: 440 },
        }
    }

    // 1. Measure leaf-span weight and max depth for every subtree.
    const spanOf = new Map()
    let maxDepth = 0

    function measure(node, depth) {
        if (depth > maxDepth) maxDepth = depth
        const kids = Array.isArray(node.children) ? node.children : []
        if (!kids.length) {
            // Give collapsed clusters or trunks slightly wider horizontal breathing room
            const weight = node._collapsed || node._hiddenCoreCount > 0 ? 1.25 : 1
            spanOf.set(node, weight)
            return weight
        }
        let sum = 0
        for (const c of kids) sum += measure(c, depth + 1)
        const breathing = depth <= 1 && kids.length > 1 ? (kids.length - 1) * 0.22 : 0
        const total = Math.max(1, sum + breathing)
        spanOf.set(node, total)
        return total
    }

    let totalSpan = 0
    for (const r of roots) totalSpan += measure(r, 0)
    if (roots.length > 1) totalSpan += (roots.length - 1) * 0.5

    const innerWidth = Math.max(760, Math.round(totalSpan * minLeafGap))
    const arcLift = Math.min(112, Math.max(56, maxDepth * 38))
    const width = innerWidth + padX * 2
    const baseY = padTop + maxDepth * levelHeight + arcLift + 28
    const height = baseY + padBottom

    const placed = []
    const byName = new Map()
    const edges = []
    const centerX = width / 2
    const halfSpanPx = Math.max(1, innerWidth / 2)

    // 2. Place nodes bottom-up with canopy dome lift and gentle leaf stagger.
    function place(node, leftX, rightX, depth, parentPlaced, branchRoot, sibIndex, sibCount) {
        const kids = Array.isArray(node.children) ? node.children : []
        const hasVisibleChildren = kids.length > 0
        const isComposite = hasVisibleChildren || !!node._collapsed || Number(node._rawChildCount || 0) > 0
        const nextBranch = depth === 0
            ? (node.name || 'root')
            : (depth === 1 ? (node.name || 'custom') : branchRoot)

        let x = (leftX + rightX) / 2
        const childPlaced = []

        if (hasVisibleChildren) {
            const subSpan = spanOf.get(node) || 1
            const avail = rightX - leftX
            const gapUnit = depth <= 1 && kids.length > 1 ? (0.22 / subSpan) * avail : 0
            const pureLeafUnits = kids.reduce((acc, c) => acc + (spanOf.get(c) || 1), 0)
            const pureAvail = Math.max(avail - gapUnit * Math.max(0, kids.length - 1), kids.length * 48)
            let cursor = leftX
            kids.forEach((child, idx) => {
                const w = ((spanOf.get(child) || 1) / Math.max(1, pureLeafUnits)) * pureAvail
                const placedChild = place(child, cursor, cursor + w, depth + 1, null, nextBranch, idx, kids.length)
                childPlaced.push(placedChild)
                cursor += w + gapUnit
            })
            const firstX = childPlaced[0].x
            const lastX = childPlaced[childPlaced.length - 1].x
            const rawX = ((firstX + lastX) / 2) * 0.72 + x * 0.28
            x = depth === 1 ? rawX * 0.84 + centerX * 0.16 : rawX
        }

        const normX = Math.max(-1, Math.min(1, (x - centerX) / halfSpanPx))
        const dome = depth === 0 ? 0 : arcLift * (1 - normX * normX) * Math.min(1, depth / Math.max(1, maxDepth))
        const stagger = (!hasVisibleChildren && sibCount >= 2) ? ((sibIndex % 2 === 0 ? -1 : 1) * (sibCount === 2 ? 16 : 26)) : 0
        const y = Math.round((baseY - depth * levelHeight - dome + stagger) * 10) / 10
        x = Math.round(x * 10) / 10

        const tier = nodeTier(node, depth, isComposite)
        const tone = nodeTone(node, nextBranch)
        const uses = Number(node.uses || 0)
        const displayUses = node._collapsed ? Number(node._subtreeUses || uses) : uses
        const r = Math.round(nodeRadius(tier, displayUses) * 10) / 10
        const item = {
            name: node.name,
            node,
            label: displayNodeLabel(node, depth),
            x,
            y,
            depth,
            r,
            tier,
            tone,
            branchRoot: nextBranch,
            isCustom: !!node.custom,
            isHard: node.invariant === 'hard' || !!node.core,
            isLeaf: !isComposite,
            isCollapsed: !!node._collapsed,
            isSkeleton: !!node._skeleton,
            hiddenCount: Number(node._hiddenCount || 0),
            hiddenCustomCount: Number(node._hiddenCustomCount || 0),
            hiddenCoreCount: Number(node._hiddenCoreCount || 0),
            coreExpanded: !!node._coreExpanded,
            canFold: depth >= 1 && (hasVisibleChildren || !!node._collapsed),
            enabled: node.enabled !== false,
            lit: !!node.lit,
            uses: displayUses,
            done: Number(node.done || 0),
            failed: Number(node.failed || 0),
            childrenCount: kids.length,
        }
        placed.push(item)
        byName.set(item.name, item)

        for (const child of childPlaced) {
            const dy = item.y - child.y
            const dx = child.x - item.x
            const c1x = Math.round((item.x + dx * (depth === 0 ? 0.06 : 0.12)) * 10) / 10
            const c1y = Math.round((item.y - dy * (depth === 0 ? 0.76 : 0.56)) * 10) / 10
            const c2x = Math.round((child.x - dx * (depth === 0 ? 0.24 : 0.16)) * 10) / 10
            const c2y = Math.round((child.y + dy * (depth === 0 ? 0.36 : 0.42)) * 10) / 10
            const d = `M ${item.x} ${item.y} C ${c1x} ${c1y}, ${c2x} ${c2y}, ${child.x} ${child.y}`
            const weight = Math.round((1.5 + Math.min(3.6, (depth === 0 ? 2.6 : depth === 1 ? 1.4 : 0.5) + Math.log2(child.uses + 1) * 0.32)) * 10) / 10
            edges.push({
                id: `${item.name}:${child.name}`,
                from: item.name,
                to: child.name,
                d,
                tone: child.tone,
                weight,
                enabled: item.enabled && child.enabled,
                lit: item.lit && child.lit,
                isCustom: child.isCustom,
                isSkeleton: child.isSkeleton,
            })
        }

        return item
    }

    let rootCursor = padX
    const rootSpanAvail = innerWidth - (roots.length > 1 ? (roots.length - 1) * minLeafGap * 0.6 : 0)
    const sumRootSpans = roots.reduce((acc, r) => acc + (spanOf.get(r) || 1), 0)
    roots.forEach((r, idx) => {
        const w = ((spanOf.get(r) || 1) / Math.max(1, sumRootSpans)) * rootSpanAvail
        place(r, rootCursor, rootCursor + w, 0, null, r.name || 'root', idx, roots.length)
        rootCursor += w + (roots.length > 1 ? minLeafGap * 0.6 : 0)
    })

    const primaryRoot = byName.get(roots[0]?.name) || placed[0]
    return {
        width,
        height,
        viewBox: `0 0 ${width} ${height}`,
        nodes: placed,
        byName,
        edges,
        maxDepth,
        rootCenter: primaryRoot ? { x: primaryRoot.x, y: primaryRoot.y } : { x: centerX, y: baseY },
    }
}

function nodeGlyphSvg(item) {
    const s = Math.max(5.5, item.r * 0.46)
    if (item.tier === 'root') {
        return `<path class="st-glyph" d="M 0 ${s * 0.85} V ${-s * 0.2} M 0 ${s * 0.1} L ${-s * 0.65} ${-s * 0.6} M 0 ${s * 0.1} L ${s * 0.65} ${-s * 0.6} M 0 ${-s * 0.2} V ${-s * 0.85}" />`
    }
    if (item.tone === 'safety') {
        return `<path class="st-glyph" d="M 0 ${-s * 0.8} L ${s * 0.68} ${-s * 0.42} V ${s * 0.12} C ${s * 0.68} ${s * 0.55} 0 ${s * 0.88} 0 ${s * 0.88} C 0 ${s * 0.88} ${-s * 0.68} ${s * 0.55} ${-s * 0.68} ${s * 0.12} V ${-s * 0.42} Z" />`
    }
    if (item.isCollapsed) {
        // Subtle stacked-branch icon inside collapsed subtree hub
        return `<path class="st-glyph" d="M ${-s * 0.58} ${-s * 0.28} H ${s * 0.58} M ${-s * 0.42} ${s * 0.16} H ${s * 0.42} M ${-s * 0.24} ${s * 0.58} H ${s * 0.24}" />`
    }
    if (item.isCustom) {
        return `<path class="st-glyph" d="M 0 ${-s * 0.8} L ${s * 0.25} ${-s * 0.25} L ${s * 0.8} 0 L ${s * 0.25} ${s * 0.25} L 0 ${s * 0.8} L ${-s * 0.25} ${s * 0.25} L ${-s * 0.8} 0 L ${-s * 0.25} ${-s * 0.25} Z" />`
    }
    if (item.node?.do && typeof item.node.do === 'object' && 'skill' in item.node.do) {
        return `<path class="st-glyph" d="M ${-s * 0.25} ${-s * 0.8} L ${-s * 0.6} ${s * 0.05} H ${s * 0.05} L ${-s * 0.15} ${s * 0.8} L ${s * 0.6} ${-s * 0.1} H ${-s * 0.02} Z" />`
    }
    if (!item.isLeaf) {
        return `<circle class="st-glyph-dot" cx="0" cy="0" r="${(s * 0.4).toFixed(1)}" />`
    }
    return `<circle class="st-glyph-dot" cx="0" cy="0" r="${(s * 0.34).toFixed(1)}" />`
}

export function renderSkillTreeSvg(layout, state = {}) {
    const selectedName = state.selectedName || null
    const query = String(state.query || '').trim().toLowerCase()
    const ancestors = state.ancestors instanceof Set ? state.ancestors : new Set()
    const simPathSet = state.simPathSet instanceof Set ? state.simPathSet : new Set()
    const simHitName = state.simHitName || null
    const simCtxSet = state.simCtxSet instanceof Set ? state.simCtxSet : new Set()
    const simActive = simPathSet.size > 0 || !!simHitName || simCtxSet.size > 0

    const matchSet = new Set()
    if (query) {
        for (const item of layout.nodes) {
            const n = item.node || {}
            const lbl = n.label && typeof n.label === 'object' ? `${n.label.zh || ''} ${n.label.en || ''}` : ''
            if (`${item.name} ${item.label} ${n.about || ''} ${lbl}`.toLowerCase().includes(query)) {
                matchSet.add(item.name)
            }
        }
    }

    const rc = layout.rootCenter || { x: layout.width / 2, y: layout.height - 100 }
    const rings = []
    for (let i = 1; i <= Math.max(2, layout.maxDepth); i++) {
        const rad = i * 140
        rings.push(`<circle class="st-arc" cx="${rc.x}" cy="${rc.y}" r="${rad}" />`)
    }

    const edgesHtml = layout.edges.map((edge) => {
        const onSelectedPath = ancestors.has(edge.from) && ancestors.has(edge.to)
        const onSimPath = simPathSet.has(edge.from) && simPathSet.has(edge.to)
        const queryActive = query.length > 0
        const queryHit = !queryActive || matchSet.has(edge.from) || matchSet.has(edge.to)
        const simDim = simActive && !onSimPath
        const cls = [
            'st-edge',
            `tone-${edge.tone}`,
            edge.isCustom ? 'custom' : '',
            edge.isSkeleton ? 'skeleton' : '',
            edge.lit ? 'lit' : '',
            edge.enabled ? '' : 'dim',
            onSelectedPath ? 'sel-path' : '',
            onSimPath ? 'sim-path' : '',
            simDim ? 'sim-dim' : '',
            queryActive && !queryHit ? 'muted' : '',
        ].filter(Boolean).join(' ')
        return `<path class="${cls}" d="${edge.d}" stroke-width="${edge.weight}" data-edge="${esc(edge.id)}" />`
    }).join('')

    const nodesHtml = layout.nodes.map((item) => {
        const isSelected = selectedName === item.name
        const isOnSelPath = ancestors.has(item.name)
        const isSimHit = simHitName === item.name
        const isSimCtx = simCtxSet.has(item.name)
        const isSimPath = simPathSet.has(item.name)
        const isSimDim = simActive && !isSimPath && !isSimHit && !isSimCtx
        const isQueryMatch = query.length > 0 && matchSet.has(item.name)
        const isMuted = query.length > 0 && !isQueryMatch && !isSelected

        const cls = [
            'st-node',
            `tier-${item.tier}`,
            `tone-${item.tone}`,
            item.isCustom ? 'custom' : '',
            item.isHard ? 'hard' : '',
            item.isSkeleton ? 'skeleton' : '',
            item.isCollapsed ? 'collapsed' : '',
            item.lit ? 'lit' : '',
            item.enabled ? '' : 'dim',
            isSelected ? 'on' : '',
            isOnSelPath ? 'sel-path' : '',
            isSimPath ? 'sim-path' : '',
            isSimHit ? 'sim-hit' : '',
            isSimCtx ? 'sim-ctx' : '',
            isSimDim ? 'sim-dim' : '',
            isQueryMatch ? 'q-hit' : '',
            isMuted ? 'muted' : '',
        ].filter(Boolean).join(' ')

        const shortLabel = truncateLabel(item.label, item.tier === 'root' || item.tier === 'trunk' ? 20 : 18)
        const labelW = measureLabelWidth(shortLabel)
        const labelY = item.tier === 'root' ? item.r + 22 : -(item.r + 22)

        const usesStr = item.uses > 999 ? `${(item.uses / 1000).toFixed(1)}k` : String(item.uses)
        const usesW = Math.max(24, Math.round(usesStr.length * 6.8 + 10))
        const usesBadge = (item.uses > 0 && item.tier !== 'root' && !item.isCollapsed)
            ? `<g class="st-uses" transform="translate(${(item.r * 0.9).toFixed(1)}, ${(item.r * 0.72).toFixed(1)})">
                <rect x="${(-usesW / 2).toFixed(1)}" y="-8.5" width="${usesW}" height="17" rx="8.5" />
                <text x="0" y="3.5" text-anchor="middle">${esc(usesStr)}</text>
               </g>`
            : ''

        // Interactive DOITree collapse/expand pill (+N when collapsed, subtle minus when expanded)
        let foldBadge = ''
        if (item.isCollapsed && item.hiddenCount > 0) {
            const foldText = `+${item.hiddenCount}`
            const fw = Math.max(28, Math.round(foldText.length * 7.2 + 12))
            foldBadge = `<g class="st-fold is-collapsed" data-bt-fold="${esc(item.name)}" transform="translate(0, ${(item.r + 14).toFixed(1)})" role="button" aria-label="${esc(tt(`展开 ${item.hiddenCount} 个子节点`, `Expand ${item.hiddenCount} nodes`))}">
                <rect x="${(-fw / 2).toFixed(1)}" y="-9.5" width="${fw}" height="19" rx="9.5" />
                <text x="0" y="3.5" text-anchor="middle">${esc(foldText)}</text>
            </g>`
        } else if (item.canFold && item.depth >= 2 && item.childrenCount > 0) {
            const fx = -(item.r + 12)
            foldBadge = `<g class="st-fold is-open" data-bt-fold="${esc(item.name)}" transform="translate(${fx.toFixed(1)}, 0)" role="button" aria-label="${esc(tt('收拢分支', 'Collapse branch'))}">
                <rect x="-9.5" y="-9.5" width="19" height="19" rx="9.5" />
                <text x="0" y="3.5" text-anchor="middle">−</text>
            </g>`
        }

        // Core-skeleton pill in Learned mode: shows hidden builtin count and expands on click
        let coreBadge = ''
        if (item.hiddenCoreCount > 0 && !item.isCollapsed) {
            const coreTxt = tt(`+${item.hiddenCoreCount} 底座`, `+${item.hiddenCoreCount} core`)
            const cw = Math.max(54, measureLabelWidth(coreTxt) - 8)
            const cy = item.r + 17
            coreBadge = `<g class="st-core-pill" data-bt-core-toggle="${esc(item.name)}" transform="translate(0, ${cy.toFixed(1)})" role="button" aria-label="${esc(tt(`展开 ${item.hiddenCoreCount} 个系统底座节点`, `Show ${item.hiddenCoreCount} core nodes`))}">
                <rect x="${(-cw / 2).toFixed(1)}" y="-9.5" width="${cw}" height="19" rx="9.5" />
                <text x="0" y="3.5" text-anchor="middle">${esc(coreTxt)}</text>
            </g>`
        } else if (item.coreExpanded) {
            const hideTxt = tt('收起底座', 'Hide core')
            const cw = Math.max(58, measureLabelWidth(hideTxt) - 8)
            coreBadge = `<g class="st-core-pill is-open" data-bt-core-toggle="${esc(item.name)}" transform="translate(0, ${(item.r + 17).toFixed(1)})" role="button" aria-label="${esc(hideTxt)}">
                <rect x="${(-cw / 2).toFixed(1)}" y="-9.5" width="${cw}" height="19" rx="9.5" />
                <text x="0" y="3.5" text-anchor="middle">${esc(hideTxt)}</text>
            </g>`
        }

        const ringR = (item.r + (item.tier === 'root' ? 8 : 5.5)).toFixed(1)
        const titleParts = [item.label, item.name !== item.label ? `(${item.name})` : '', item.node?.about || '', item.uses ? `· ${item.uses}` : ''].filter(Boolean).join(' ')

        return `<g class="${cls}" transform="translate(${item.x}, ${item.y})" data-bt-sel="${esc(item.name)}" data-bt-node="${esc(item.name)}" tabindex="0" role="button" aria-label="${esc(item.label)}">
            <title>${esc(titleParts)}</title>
            <circle class="st-halo" cx="0" cy="0" r="${(item.r + 12).toFixed(1)}" />
            <circle class="st-ring" cx="0" cy="0" r="${ringR}" />
            <circle class="st-core" cx="0" cy="0" r="${item.r}" />
            ${nodeGlyphSvg(item)}
            ${usesBadge}
            ${foldBadge}
            ${coreBadge}
            <g class="st-lbl" transform="translate(0, ${labelY})">
                <rect class="st-lbl-bg" x="${(-labelW / 2).toFixed(1)}" y="-10" width="${labelW.toFixed(1)}" height="20" rx="6" />
                <text x="0" y="4" text-anchor="middle">${esc(shortLabel)}</text>
            </g>
        </g>`
    }).join('')

    return `<svg class="st-svg" viewBox="${layout.viewBox}" width="${layout.width}" height="${layout.height}" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="${esc(tt('Agent 技能树', 'Agent Skill Tree'))}">
        <defs>
            <radialGradient id="stRootAura" cx="50%" cy="50%" r="50%">
                <stop offset="0%" stop-color="var(--ar-accent)" stop-opacity="0.20" />
                <stop offset="55%" stop-color="var(--ar-accent)" stop-opacity="0.05" />
                <stop offset="100%" stop-color="var(--ar-accent)" stop-opacity="0" />
            </radialGradient>
            <filter id="stGlow" x="-30%" y="-30%" width="160%" height="160%">
                <feGaussianBlur stdDeviation="3.5" result="blur" />
                <feMerge><feMergeNode in="blur" /><feMergeNode in="SourceGraphic" /></feMerge>
            </filter>
        </defs>
        <g class="st-vp" data-st-viewport>
            <g class="st-bg-layer" pointer-events="none">
                <circle cx="${rc.x}" cy="${rc.y}" r="${Math.min(340, Math.max(180, layout.width * 0.24))}" fill="url(#stRootAura)" />
                ${rings.join('')}
            </g>
            <g class="st-edges">${edgesHtml}</g>
            <g class="st-nodes">${nodesHtml}</g>
        </g>
    </svg>`
}

export function wireSkillTreeViewport(container, layout, opts = {}) {
    if (!container || typeof container.querySelector !== 'function') return null
    const svg = container.querySelector('.st-svg')
    const vp = container.querySelector('[data-st-viewport]')
    if (!svg || !vp) return null

    const state = { scale: 1, tx: 0, ty: 0 }
    const minScale = 0.28
    const maxScale = 2.4
    const zoomLabel = container.querySelector('[data-st-zoom-val]')

    const apply = () => {
        vp.setAttribute('transform', `translate(${state.tx.toFixed(1)} ${state.ty.toFixed(1)}) scale(${state.scale.toFixed(3)})`)
        if (zoomLabel) zoomLabel.textContent = `${Math.round(state.scale * 100)}%`
    }

    const fit = () => {
        const rect = container.getBoundingClientRect ? container.getBoundingClientRect() : { width: 960, height: 560 }
        const cw = Math.max(320, rect.width || 960)
        const ch = Math.max(260, rect.height || 560)
        const s = Math.max(minScale, Math.min(1.15, Math.min((cw - 32) / layout.width, (ch - 48) / layout.height)))
        state.scale = s / Math.min(cw / layout.width, ch / layout.height)
        state.scale = Math.max(minScale, Math.min(1.25, state.scale))
        state.tx = (layout.width * (1 - state.scale)) / 2
        state.ty = (layout.height * (1 - state.scale)) / 2
        apply()
    }

    const zoomBy = (factor, anchorX = layout.width / 2, anchorY = layout.height / 2) => {
        const prev = state.scale
        const next = Math.max(minScale, Math.min(maxScale, prev * factor))
        if (Math.abs(next - prev) < 0.001) return
        const ratio = next / prev
        state.tx = anchorX - (anchorX - state.tx) * ratio
        state.ty = anchorY - (anchorY - state.ty) * ratio
        state.scale = next
        apply()
    }

    const centerOnNode = (name) => {
        const item = layout.byName && layout.byName.get(name)
        if (!item) return
        state.scale = Math.max(state.scale, 1.05)
        state.tx = layout.width / 2 - item.x * state.scale
        state.ty = layout.height / 2 - item.y * state.scale
        apply()
    }

    let dragging = false
    let moved = false
    let startX = 0
    let startY = 0
    let origTx = 0
    let origTy = 0

    const clientToSvg = (e) => {
        const rect = svg.getBoundingClientRect()
        const rw = Math.max(1, rect.width)
        const rh = Math.max(1, rect.height)
        const aspect = Math.min(rw / layout.width, rh / layout.height)
        const offX = (rw - layout.width * aspect) / 2
        const offY = (rh - layout.height * aspect) / 2
        return {
            x: (e.clientX - rect.left - offX) / Math.max(0.01, aspect),
            y: (e.clientY - rect.top - offY) / Math.max(0.01, aspect),
            aspect: Math.max(0.01, aspect),
        }
    }

    svg.onpointerdown = (e) => {
        if (e.button !== 0) return
        if (e.target && e.target.closest && e.target.closest('[data-bt-sel], [data-bt-fold], [data-bt-core-toggle]')) return
        dragging = true
        moved = false
        startX = e.clientX
        startY = e.clientY
        origTx = state.tx
        origTy = state.ty
        container.classList.add('panning')
        if (svg.setPointerCapture) try { svg.setPointerCapture(e.pointerId) } catch {}
    }

    svg.onpointermove = (e) => {
        if (!dragging) return
        const dx = e.clientX - startX
        const dy = e.clientY - startY
        if (Math.abs(dx) > 3 || Math.abs(dy) > 3) moved = true
        const pt = clientToSvg(e)
        state.tx = origTx + dx / pt.aspect
        state.ty = origTy + dy / pt.aspect
        apply()
    }

    const endDrag = () => {
        dragging = false
        container.classList.remove('panning')
    }
    svg.onpointerup = endDrag
    svg.onpointercancel = endDrag

    svg.onwheel = (e) => {
        e.preventDefault()
        const pt = clientToSvg(e)
        zoomBy(e.deltaY < 0 ? 1.14 : 0.88, pt.x, pt.y)
    }

    svg.onkeydown = (e) => {
        if (e.key !== 'Enter' && e.key !== ' ') return
        const foldEl = e.target && e.target.closest ? e.target.closest('[data-bt-fold]') : null
        if (foldEl && typeof opts.onFold === 'function') {
            e.preventDefault()
            opts.onFold(foldEl.dataset.btFold)
            return
        }
        const nodeEl = e.target && e.target.closest ? e.target.closest('[data-bt-sel]') : null
        if (!nodeEl) return
        e.preventDefault()
        if (typeof opts.onSelect === 'function') opts.onSelect(nodeEl.dataset.btSel)
    }

    const zin = container.querySelector('[data-st-zoom-in]')
    const zout = container.querySelector('[data-st-zoom-out]')
    const zfit = container.querySelector('[data-st-zoom-fit]')
    if (zin) zin.onclick = (e) => { e.stopPropagation(); zoomBy(1.22) }
    if (zout) zout.onclick = (e) => { e.stopPropagation(); zoomBy(0.82) }
    if (zfit) zfit.onclick = (e) => { e.stopPropagation(); fit() }

    fit()
    return { fit, zoomBy, centerOnNode, state, wasDragged: () => moved }
}
