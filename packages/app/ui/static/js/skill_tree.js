// Upward Growing Tree (Option B) layout engine, SVG renderer, and interactive pan/zoom stage.
// Renders real Behavior Tree nodes bottom-up (root at base, major planes mid-trunk, learned skills
// and habits in the glowing upper canopy) using only Ghost Bot's native CSS custom properties.
import { esc, tt, treeNodeLabel } from './i18n.js'

const BRANCH_TONES = {
    safety: 'safety',
    context_assembly: 'context',
    dispatch: 'dispatch',
    self_maintenance: 'growth',
    learning_evolution: 'growth',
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
    if (tier === 'trunk') return 21 + Math.min(3, useBoost * 0.55)
    if (tier === 'branch') return 15.5 + useBoost * 0.6
    if (tier === 'custom') return 14.5 + useBoost * 0.9
    return 12 + useBoost * 0.7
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

export function truncateLabel(text, maxLen = 18) {
    const raw = String(text || '').trim()
    if (!raw) return ''
    if (raw.length <= maxLen) return raw
    return `${raw.slice(0, Math.max(1, maxLen - 1))}…`
}

function measureLabelWidth(text) {
    let px = 0
    for (const ch of String(text || '')) {
        px += ch.codePointAt(0) > 0x7f ? 13.2 : 7.4
    }
    return Math.max(58, Math.min(176, Math.round(px + 20)))
}

export function computeUpwardLayout(treeNodes, opts = {}) {
    const minLeafGap = opts.minLeafGap || 94
    const levelHeight = opts.levelHeight || 196
    const padX = opts.padX || 72
    const padTop = opts.padTop || 110
    const padBottom = opts.padBottom || 112

    const roots = Array.isArray(treeNodes) ? treeNodes : []
    if (!roots.length) {
        return {
            width: 960,
            height: 540,
            viewBox: '0 0 960 540',
            nodes: [],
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
            spanOf.set(node, 1)
            return 1
        }
        let sum = 0
        for (const c of kids) sum += measure(c, depth + 1)
        const breathing = depth <= 1 && kids.length > 1 ? (kids.length - 1) * 0.16 : 0
        const total = Math.max(1, sum + breathing)
        spanOf.set(node, total)
        return total
    }

    let totalSpan = 0
    for (const r of roots) totalSpan += measure(r, 0)
    if (roots.length > 1) totalSpan += (roots.length - 1) * 0.5

    // Compute sculptural canopy dimensions so the tree rises tall rather than flattening wide
    const innerWidth = Math.max(720, Math.round(totalSpan * minLeafGap))
    const arcLift = Math.min(110, Math.max(56, maxDepth * 38))
    const width = innerWidth + padX * 2
    const baseY = padTop + maxDepth * levelHeight + arcLift + 28
    const height = baseY + padBottom

    const placed = []
    const byName = new Map()
    const edges = []
    const centerX = width / 2
    const halfSpanPx = Math.max(1, innerWidth / 2)

    // 2. Place nodes bottom-up with sculptural canopy dome lift and gentle leaf stagger.
    function place(node, leftX, rightX, depth, parentPlaced, branchRoot, sibIndex, sibCount) {
        const kids = Array.isArray(node.children) ? node.children : []
        const hasChildren = kids.length > 0
        const nextBranch = depth === 0
            ? (node.name || 'root')
            : (depth === 1 ? (node.name || 'custom') : branchRoot)

        let x = (leftX + rightX) / 2
        const childPlaced = []

        if (hasChildren) {
            const subSpan = spanOf.get(node) || 1
            const avail = rightX - leftX
            const gapUnit = depth <= 1 && kids.length > 1 ? (0.16 / subSpan) * avail : 0
            const pureLeafUnits = kids.reduce((acc, c) => acc + (spanOf.get(c) || 1), 0)
            const pureAvail = Math.max(avail - gapUnit * Math.max(0, kids.length - 1), kids.length * 40)
            let cursor = leftX
            kids.forEach((child, idx) => {
                const w = ((spanOf.get(child) || 1) / Math.max(1, pureLeafUnits)) * pureAvail
                const placedChild = place(child, cursor, cursor + w, depth + 1, null, nextBranch, idx, kids.length)
                childPlaced.push(placedChild)
                cursor += w + gapUnit
            })
            const firstX = childPlaced[0].x
            const lastX = childPlaced[childPlaced.length - 1].x
            // Pull depth-1 trunk hubs subtly inward toward the root center for a sculpted tree silhouette
            const rawX = ((firstX + lastX) / 2) * 0.72 + x * 0.28
            x = depth === 1 ? rawX * 0.84 + centerX * 0.16 : rawX
        }

        const normX = Math.max(-1, Math.min(1, (x - centerX) / halfSpanPx))
        const dome = depth === 0 ? 0 : arcLift * (1 - normX * normX) * Math.min(1, depth / Math.max(1, maxDepth))
        const stagger = (!hasChildren && sibCount >= 3) ? ((sibIndex % 2 === 0 ? -1 : 1) * 24) : 0
        const y = Math.round((baseY - depth * levelHeight - dome + stagger) * 10) / 10
        x = Math.round(x * 10) / 10

        const tier = nodeTier(node, depth, hasChildren)
        const tone = nodeTone(node, nextBranch)
        const uses = Number(node.uses || 0)
        const r = Math.round(nodeRadius(tier, uses) * 10) / 10
        const item = {
            name: node.name,
            node,
            label: treeNodeLabel(node),
            x,
            y,
            depth,
            r,
            tier,
            tone,
            branchRoot: nextBranch,
            isCustom: !!node.custom,
            isHard: node.invariant === 'hard' || !!node.core,
            isLeaf: !hasChildren,
            enabled: node.enabled !== false,
            lit: !!node.lit,
            uses,
            done: Number(node.done || 0),
            failed: Number(node.failed || 0),
            childrenCount: kids.length,
        }
        placed.push(item)
        byName.set(item.name, item)

        for (const child of childPlaced) {
            // Sculpted upward cubic Bezier: rises steeply out of trunk before fanning into branches
            const dy = item.y - child.y
            const dx = child.x - item.x
            const c1x = Math.round((item.x + dx * (depth === 0 ? 0.06 : 0.12)) * 10) / 10
            const c1y = Math.round((item.y - dy * (depth === 0 ? 0.76 : 0.56)) * 10) / 10
            const c2x = Math.round((child.x - dx * (depth === 0 ? 0.24 : 0.16)) * 10) / 10
            const c2y = Math.round((child.y + dy * (depth === 0 ? 0.36 : 0.42)) * 10) / 10
            const d = `M ${item.x} ${item.y} C ${c1x} ${c1y}, ${c2x} ${c2y}, ${child.x} ${child.y}`
            const weight = Math.round((1.6 + Math.min(3.8, (depth === 0 ? 2.8 : depth === 1 ? 1.5 : 0.5) + Math.log2(child.uses + 1) * 0.34)) * 10) / 10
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
    const s = Math.max(5.5, item.r * 0.48)
    if (item.tier === 'root') {
        // Stylized growing trunk & 3 canopy tips
        return `<path class="st-glyph" d="M 0 ${s * 0.85} V ${-s * 0.2} M 0 ${s * 0.1} L ${-s * 0.65} ${-s * 0.6} M 0 ${s * 0.1} L ${s * 0.65} ${-s * 0.6} M 0 ${-s * 0.2} V ${-s * 0.85}" />`
    }
    if (item.tone === 'safety') {
        return `<path class="st-glyph" d="M 0 ${-s * 0.8} L ${s * 0.68} ${-s * 0.42} V ${s * 0.12} C ${s * 0.68} ${s * 0.55} 0 ${s * 0.88} 0 ${s * 0.88} C 0 ${s * 0.88} ${-s * 0.68} ${s * 0.55} ${-s * 0.68} ${s * 0.12} V ${-s * 0.42} Z" />`
    }
    if (item.isCustom) {
        // Crisp 4-point spark for agent-grown / custom node
        return `<path class="st-glyph" d="M 0 ${-s * 0.82} L ${s * 0.26} ${-s * 0.26} L ${s * 0.82} 0 L ${s * 0.26} ${s * 0.26} L 0 ${s * 0.82} L ${-s * 0.26} ${s * 0.26} L ${-s * 0.82} 0 L ${-s * 0.26} ${-s * 0.26} Z" />`
    }
    if (item.node?.do && typeof item.node.do === 'object' && 'skill' in item.node.do) {
        return `<path class="st-glyph" d="M ${-s * 0.25} ${-s * 0.8} L ${-s * 0.6} ${s * 0.05} H ${s * 0.05} L ${-s * 0.15} ${s * 0.8} L ${s * 0.6} ${-s * 0.1} H ${-s * 0.02} Z" />`
    }
    if (!item.isLeaf) {
        return `<circle class="st-glyph-dot" cx="0" cy="0" r="${(s * 0.42).toFixed(1)}" />`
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

    const matchSet = new Set()
    if (query) {
        for (const item of layout.nodes) {
            const n = item.node || {}
            const lbl = n.label && typeof n.label === 'object' ? `${n.label.zh || ''} ${n.label.en || ''}` : ''
            if (`${item.name} ${n.about || ''} ${lbl}`.toLowerCase().includes(query)) {
                matchSet.add(item.name)
            }
        }
    }

    const rc = layout.rootCenter || { x: layout.width / 2, y: layout.height - 100 }
    // Subtle concentric canopy altitude arcs centered around the root base
    const rings = []
    for (let i = 1; i <= Math.max(2, layout.maxDepth); i++) {
        const rad = i * 136
        rings.push(`<circle class="st-arc" cx="${rc.x}" cy="${rc.y}" r="${rad}" />`)
    }

    const edgesHtml = layout.edges.map((edge) => {
        const onSelectedPath = ancestors.has(edge.from) && ancestors.has(edge.to)
        const onSimPath = simPathSet.has(edge.from) && simPathSet.has(edge.to)
        const queryActive = query.length > 0
        const queryHit = !queryActive || matchSet.has(edge.from) || matchSet.has(edge.to)
        const cls = [
            'st-edge',
            `tone-${edge.tone}`,
            edge.isCustom ? 'custom' : '',
            edge.lit ? 'lit' : '',
            edge.enabled ? '' : 'dim',
            onSelectedPath ? 'sel-path' : '',
            onSimPath ? 'sim-path' : '',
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
        const isQueryMatch = query.length > 0 && matchSet.has(item.name)
        const isMuted = query.length > 0 && !isQueryMatch && !isSelected

        const cls = [
            'st-node',
            `tier-${item.tier}`,
            `tone-${item.tone}`,
            item.isCustom ? 'custom' : '',
            item.isHard ? 'hard' : '',
            item.lit ? 'lit' : '',
            item.enabled ? '' : 'dim',
            isSelected ? 'on' : '',
            isOnSelPath ? 'sel-path' : '',
            isSimPath ? 'sim-path' : '',
            isSimHit ? 'sim-hit' : '',
            isSimCtx ? 'sim-ctx' : '',
            isQueryMatch ? 'q-hit' : '',
            isMuted ? 'muted' : '',
        ].filter(Boolean).join(' ')

        const shortLabel = truncateLabel(item.label, item.tier === 'root' || item.tier === 'trunk' ? 20 : 16)
        const labelW = measureLabelWidth(shortLabel)
        const labelY = item.tier === 'root' ? item.r + 22 : -(item.r + 20)
        const usesStr = item.uses > 999 ? `${(item.uses / 1000).toFixed(1)}k` : String(item.uses)
        const usesW = Math.max(24, Math.round(usesStr.length * 6.8 + 10))
        const usesBadge = (item.uses > 0 && item.tier !== 'root')
            ? `<g class="st-uses" transform="translate(${(item.r * 0.88).toFixed(1)}, ${(item.r * 0.72).toFixed(1)})">
                <rect x="${(-usesW / 2).toFixed(1)}" y="-8.5" width="${usesW}" height="17" rx="8.5" />
                <text x="0" y="3.5" text-anchor="middle">${esc(usesStr)}</text>
               </g>`
            : ''
        const ringR = (item.r + (item.tier === 'root' ? 8 : 5.5)).toFixed(1)

        return `<g class="${cls}" transform="translate(${item.x}, ${item.y})" data-bt-sel="${esc(item.name)}" data-bt-node="${esc(item.name)}" tabindex="0" role="button" aria-label="${esc(item.label)}">
            <title>${esc(`${item.label} (${item.name})${item.uses ? ` · ${item.uses}` : ''}`)}</title>
            <circle class="st-halo" cx="0" cy="0" r="${(item.r + 12).toFixed(1)}" />
            <circle class="st-ring" cx="0" cy="0" r="${ringR}" />
            <circle class="st-core" cx="0" cy="0" r="${item.r}" />
            ${nodeGlyphSvg(item)}
            ${usesBadge}
            <g class="st-lbl" transform="translate(0, ${labelY})">
                <rect class="st-lbl-bg" x="${(-labelW / 2).toFixed(1)}" y="-10" width="${labelW.toFixed(1)}" height="20" rx="6" />
                <text x="0" y="4" text-anchor="middle">${esc(shortLabel)}</text>
            </g>
        </g>`
    }).join('')

    return `<svg class="st-svg" viewBox="${layout.viewBox}" width="${layout.width}" height="${layout.height}" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="${esc(tt('Agent 技能树', 'Agent Skill Tree'))}">
        <defs>
            <radialGradient id="stRootAura" cx="50%" cy="50%" r="50%">
                <stop offset="0%" stop-color="var(--ar-accent)" stop-opacity="0.22" />
                <stop offset="55%" stop-color="var(--ar-accent)" stop-opacity="0.06" />
                <stop offset="100%" stop-color="var(--ar-accent)" stop-opacity="0" />
            </radialGradient>
            <filter id="stGlow" x="-30%" y="-30%" width="160%" height="160%">
                <feGaussianBlur stdDeviation="4" result="blur" />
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
        // In SVG viewBox coordinates, map centered with scale around viewBox center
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
        if (e.target && e.target.closest && e.target.closest('[data-bt-sel]')) return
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
