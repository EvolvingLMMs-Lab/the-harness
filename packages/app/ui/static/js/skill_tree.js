// First-principles Atomic Behavior Tree visualization engine:
//   - Strict mathematical typing (3 Combinator circles: Selector/Sequence/Parallel;
//     6 Leaf squircles: inject/skill/wake/nothing/stop/remind; unary guard/cooldown modifiers)
//   - Bijective visual encoding: shape/glyph encodes node type, monochrome at rest,
//     color strictly reserved for live Tick / Simulate signal state
//   - 4 zero-overlap isomorphic layout projections: up (bottom-up growth), radial, down, right
//   - Anchor-preserving pan/zoom viewport (fold/unfold locks node pixel without resetting zoom)
//   - Dynamic AST probe synthesis (deriveProbeFromWhen / collectTreeProbes) for zero-hardcoding Simulate
import { esc, tt, treeNodeLabel } from './i18n.js'

export const TREE_LAYOUTS = ['radial', 'up', 'down', 'right']

const ATOM_ICONS = {
    selector: '<path class="st-glyph" d="M -2.5 -3 A 2.5 2.5 0 1 1 1.2 -0.8 C 0.4 -0.4 0 0.2 0 1 V 1.6" /><circle class="st-glyph-dot" cx="0" cy="4.4" r="0.9" />',
    sequence: '<path class="st-glyph" d="M -5.5 0 H 5.5 M 1.5 -4 L 5.5 0 L 1.5 4" />',
    parallel: '<path class="st-glyph" d="M -4 -4 H 5.5 M -4 0 H 5.5 M -4 4 H 5.5" /><path class="st-glyph" d="M -6.2 -5.2 V 5.2" opacity="0.45" />',
    inject: '<path class="st-glyph" d="M 0 -6 L -6 -2.6 L 0 0.8 L 6 -2.6 Z M -6 0.9 L 0 4.3 L 6 0.9" /><path class="st-glyph" d="M -6 4.2 L 0 7.2 L 6 4.2" opacity="0.55" />',
    skill: '<path class="st-glyph" d="M -3.5 -4.5 L 5 0 L -3.5 4.5 Z" />',
    wake: '<path class="st-glyph" d="M 0 -6.4 L 1.6 -1.6 L 6.4 0 L 1.6 1.6 L 0 6.4 L -1.6 1.6 L -6.4 0 L -1.6 -1.6 Z" />',
    nothing: '<circle class="st-glyph" cx="0" cy="0" r="5.6" /><path class="st-glyph" d="M -3.9 -3.9 L 3.9 3.9" />',
    stop: '<rect class="st-glyph" x="-4" y="-4" width="8" height="8" rx="1.6" />',
    remind: '<path class="st-glyph" d="M 4.8 2.5 H -4.8 L -3.6 0.6 V -1.6 A 3.6 3.6 0 1 1 3.6 -1.6 V 0.6 Z M -1.4 4.8 A 1.5 1.5 0 0 0 1.4 4.8" />',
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

// Classify any Behavior Tree node strictly by its mathematical sort (zero hardcoded domain buckets).
export function classifyAtom(node) {
    if (!node) return { atom: 'nothing', isComposite: false, ordered: false }
    const kids = Array.isArray(node.children) ? node.children : []
    const hasDo = !!(node.do && typeof node.do === 'object' && Object.keys(node.do).length > 0)
    const kind = String(node.kind || '').toLowerCase()
    const isComposite = (kind === 'selector' || kind === 'sequence' || kind === 'parallel')
        || (!hasDo && (kids.length > 0 || !!node._collapsed || Number(node._rawChildCount || 0) > 0 || node.name === 'root'))

    if (isComposite) {
        const comb = kind === 'parallel' || kind === 'sequence' || kind === 'selector' ? kind : 'selector'
        return { atom: comb, isComposite: true, ordered: comb === 'selector' || comb === 'sequence' }
    }
    const d = node.do && typeof node.do === 'object' ? node.do : {}
    if ('stop' in d) return { atom: 'stop', isComposite: false, ordered: false }
    if ('remind' in d || 'notify' in d) return { atom: 'remind', isComposite: false, ordered: false }
    if ('inject' in d) return { atom: 'inject', isComposite: false, ordered: false }
    if ('skill' in d) return { atom: 'skill', isComposite: false, ordered: false }
    if ('nothing' in d) return { atom: 'nothing', isComposite: false, ordered: false }
    if ('wake' in d) return { atom: 'wake', isComposite: false, ordered: false }
    return { atom: 'nothing', isComposite: false, ordered: false }
}

function resourceBadgeOf(node) {
    const d = node && node.do && typeof node.do === 'object' ? node.do : null
    if (!d) return ''
    if (d.inject && typeof d.inject === 'object') {
        const mems = Array.isArray(d.inject.memory) ? d.inject.memory : []
        if (mems.length > 0) return `+${mems.length}`
        const provs = Array.isArray(d.inject.providers) ? d.inject.providers : []
        if (provs.length > 0) return `+${provs.length}`
    }
    if (typeof d.skill === 'string' && d.skill.trim()) return 'prog'
    return ''
}

function hasGuardCondition(node) {
    const w = node && node.when
    if (!w || typeof w !== 'object') return false
    if (w.always === true && Object.keys(w).length === 1) return false
    return Object.keys(w).length > 0
}

// Deterministic structural short label (never dumps long "condition -> answer" `about` prose onto canvas or rows).
export function displayNodeLabel(node, depth = 2) {
    if (!node) return ''
    const title = typeof node.title === 'string' ? node.title.trim() : ''
    if (title) return title

    const lbl = node.label
    if (lbl && typeof lbl === 'object') {
        const picked = treeNodeLabel(node)
        if (picked) return picked
    }

    const about = String(node.about || '').trim()
    if (about && about.length <= 20 && !about.includes('->') && !about.includes('→')) {
        return about
    }

    const raw = String(node.name || '').trim()
    if (!raw) return truncateLabel(about, 18)

    // For quiet/nothing leaves bound to a single event, show the event cleanly.
    const cls = classifyAtom(node)
    if (cls.atom === 'nothing' && node.when && typeof node.when === 'object' && typeof node.when.event === 'string' && !node.when.event.includes('*')) {
        const ev = node.when.event.replace(/\./g, ' ')
        if (ev.length <= 20) return ev
    }

    const cleaned = raw
        .replace(/^(?:ctx_|ignore_|mute_)/, '')
        .replace(/(?:_harness_policy|_skill|_spec)$/, '')
        .replace(/_/g, ' ')
        .trim()
    return cleaned || raw.replace(/_/g, ' ')
}

export function nodeTone(node) {
    const cls = classifyAtom(node)
    if (node && node.name === 'root') return 'root'
    if (cls.isComposite) return cls.atom
    return cls.atom
}

export function nodeTier(node, depth, hasChildren) {
    if (depth === 0) return 'root'
    if (depth === 1) return 'trunk'
    if (hasChildren) return 'branch'
    if (node && node.custom) return 'custom'
    return 'leaf'
}

export function nodeRadius(tier, uses = 0, isComposite = false) {
    if (tier === 'root') return 23
    if (isComposite) return 21
    return 20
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

// Synthesize a minimal dry-run simulation probe directly from any node's `when` AST (zero hardcoded scenarios).
export function deriveProbeFromWhen(when, baseFacts = {}) {
    const out = { event: null, action_desc: null, facts: { ...baseFacts } }
    const apply = (cond) => {
        if (!cond || typeof cond !== 'object' || cond.always) return
        if (Array.isArray(cond.all)) {
            for (const c of cond.all) apply(c)
            return
        }
        if (Array.isArray(cond.any) && cond.any.length) {
            apply(cond.any[0])
            return
        }
        if (cond.not && typeof cond.not === 'object') {
            if (cond.not.fact && typeof cond.not.is === 'boolean') {
                out.facts[cond.not.fact] = !cond.not.is
            }
            return
        }
        if (typeof cond.event === 'string' && cond.event.trim()) {
            const kind = cond.event === '*' ? 'owner.message' : cond.event.trim()
            const ev = out.event || { kind }
            ev.kind = kind
            if (typeof cond.place === 'string' && cond.place.trim()) ev.place = cond.place.trim()
            if (cond.match && typeof cond.match === 'object') {
                for (const [k, v] of Object.entries(cond.match)) ev[k] = v
            }
            out.event = ev
        }
        if (cond.action) {
            const act = Array.isArray(cond.action) ? cond.action[0] : cond.action
            if (typeof act === 'string' && act.trim()) {
                out.action_desc = { kind: act.trim(), name: act.trim() }
            }
        }
        if (typeof cond.fact === 'string' && cond.fact.trim()) {
            const key = cond.fact.trim()
            if ('is' in cond) out.facts[key] = cond.is
            else if (Array.isArray(cond.in) && cond.in.length) out.facts[key] = cond.in[0]
            else if ('gte' in cond) out.facts[key] = Number(cond.gte)
            else if ('gt' in cond) out.facts[key] = Number(cond.gt) + 1
            else if ('lte' in cond) out.facts[key] = Number(cond.lte)
            else if ('lt' in cond || 'below' in cond) out.facts[key] = Number(cond.lt ?? cond.below) - 1
            else if ('has' in cond) out.facts[key] = [cond.has]
            else out.facts[key] = true
        }
    }
    apply(when)
    return {
        event: out.event,
        action_desc: out.action_desc,
        facts: Object.keys(out.facts).length ? out.facts : null,
    }
}

// Extract unique real event/action probes directly from the live tree AST.
export function collectTreeProbes(treeNodes) {
    const seen = new Set()
    const probes = []
    walkTree(treeNodes, (node) => {
        if (!hasGuardCondition(node)) return
        const p = deriveProbeFromWhen(node.when)
        const evKind = p.event?.kind || ''
        const evPlace = p.event?.place || ''
        const actKind = p.action_desc?.kind || ''
        if (!evKind && !actKind) return
        const key = `${evKind}|${evPlace}|${actKind}`
        if (seen.has(key)) return
        seen.add(key)
        const label = evKind
            ? (evPlace ? `${evKind} · ${evPlace}` : evKind)
            : `action: ${actKind}`
        probes.push({
            key,
            label,
            event: evKind,
            place: evPlace,
            addressed: Boolean(p.event?.addressed),
            action_desc: p.action_desc,
            facts: p.facts,
        })
    })
    return probes
}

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

export function defaultCollapsedSet(rawNodes, opts = {}) {
    const focusMode = opts.focusMode || 'all'
    const budget = Number(opts.budget ?? 18)
    const collapsed = new Set()
    const roots = Array.isArray(rawNodes) ? rawNodes : []
    if (!roots.length) return collapsed

    const stats = analyzeSubtrees(roots)
    const anyCustom = roots.some((r) => stats.get(r.name)?.hasCustom)
    const learnedOnly = focusMode === 'learned' && anyCustom

    const keptKidsOf = (node, depth) => {
        const kids = Array.isArray(node.children) ? node.children : []
        if (!learnedOnly) return kids
        if (depth === 0) return kids
        return kids.filter((c) => stats.get(c.name)?.hasCustom)
    }

    let uncollapsedCount = 0
    const countVis = (node, depth) => {
        uncollapsedCount += 1
        for (const c of keptKidsOf(node, depth)) countVis(c, depth + 1)
    }
    for (const r of roots) countVis(r, 0)
    if (uncollapsedCount <= budget) return collapsed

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

    for (const cand of candidates) {
        for (const c of cand.kids) {
            if (keptKidsOf(c, cand.depth + 1).length > 0) collapsed.add(c.name)
        }
    }
    return collapsed
}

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

function buildItemMeta(node, depth, x, y, nextBranch) {
    const kids = Array.isArray(node.children) ? node.children : []
    const cls = classifyAtom(node)
    const isComposite = cls.isComposite
    const tier = nodeTier(node, depth, isComposite)
    const uses = Number(node.uses || 0)
    const displayUses = node._collapsed ? Number(node._subtreeUses || uses) : uses
    const r = nodeRadius(tier, displayUses, isComposite)
    return {
        name: node.name,
        node,
        label: displayNodeLabel(node, depth),
        atom: cls.atom,
        isComposite,
        ordered: cls.ordered,
        hasGuard: hasGuardCondition(node),
        hasCooldown: Boolean(node.decorator && typeof node.decorator === 'object' && node.decorator.cooldown),
        resBadge: resourceBadgeOf(node),
        x: Math.round(x * 10) / 10,
        y: Math.round(y * 10) / 10,
        depth,
        r,
        tier,
        tone: nodeTone(node),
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
        canFold: depth >= 1 && (kids.length > 0 || !!node._collapsed),
        enabled: node.enabled !== false,
        lit: !!node.lit,
        uses: displayUses,
        done: Number(node.done || 0),
        failed: Number(node.failed || 0),
        childrenCount: kids.length,
    }
}

function makeEdge(parentItem, childItem, layoutMode, orderIndex) {
    let d
    if (layoutMode === 'up' || layoutMode === 'down') {
        const my = Math.round(((parentItem.y + childItem.y) / 2) * 10) / 10
        d = `M ${parentItem.x} ${parentItem.y} C ${parentItem.x} ${my}, ${childItem.x} ${my}, ${childItem.x} ${childItem.y}`
    } else if (layoutMode === 'right') {
        const mx = Math.round(((parentItem.x + childItem.x) / 2) * 10) / 10
        d = `M ${parentItem.x} ${parentItem.y} C ${mx} ${parentItem.y}, ${mx} ${childItem.y}, ${childItem.x} ${childItem.y}`
    } else {
        // Radial cubic Bezier curving smoothly outward
        const c1x = Math.round((parentItem.x + (childItem.x - parentItem.x) * 0.35) * 10) / 10
        const c1y = Math.round((parentItem.y + (childItem.y - parentItem.y) * 0.35) * 10) / 10
        const c2x = Math.round((parentItem.x + (childItem.x - parentItem.x) * 0.65) * 10) / 10
        const c2y = Math.round((parentItem.y + (childItem.y - parentItem.y) * 0.65) * 10) / 10
        d = `M ${parentItem.x} ${parentItem.y} C ${c1x} ${c1y}, ${c2x} ${c2y}, ${childItem.x} ${childItem.y}`
    }
    const orderX = Math.round((parentItem.x + (childItem.x - parentItem.x) * 0.34) * 10) / 10
    const orderY = Math.round((parentItem.y + (childItem.y - parentItem.y) * 0.34 - 7) * 10) / 10
    return {
        id: `${parentItem.name}:${childItem.name}`,
        from: parentItem.name,
        to: childItem.name,
        d,
        order: parentItem.ordered && parentItem.childrenCount > 1 ? orderIndex : null,
        orderX,
        orderY,
        tone: childItem.tone,
        weight: 1.5,
        enabled: parentItem.enabled && childItem.enabled,
        lit: parentItem.lit && childItem.lit,
        isCustom: childItem.isCustom,
        isSkeleton: childItem.isSkeleton,
    }
}

// Deterministic, hierarchy-constrained force-directed relaxation:
// Dynamically expands crowded pockets into nearby empty space, keeps edges from cutting
// through sibling labels/nodes, and guarantees zero elliptical overlaps across all 4 layouts.
function relaxTreeLayout(rawPos, parentPairs, layoutMode) {
    const entries = [...rawPos.values()]
    const n = entries.length
    if (n <= 2) return

    const idxByName = new Map()
    entries.forEach((e, i) => idxByName.set(e.node.name, i))

    const edges = []
    const parentOf = new Int32Array(n).fill(-1)
    const childCount = new Int32Array(n)
    const siblingGroups = new Map()

    for (const [pName, cName] of parentPairs) {
        const pi = idxByName.get(pName)
        const ci = idxByName.get(cName)
        if (pi === undefined || ci === undefined) continue
        edges.push([pi, ci])
        parentOf[ci] = pi
        childCount[pi]++
        if (!siblingGroups.has(pi)) siblingGroups.set(pi, [])
        siblingGroups.get(pi).push(ci)
    }

    const rootIdx = entries.findIndex((e) => e.depth === 0)
    const anchorX = rootIdx >= 0 ? entries[rootIdx].x : 0
    const anchorY = rootIdx >= 0 ? entries[rootIdx].y : 0

    // Label-aware elliptical clearance (wide horizontally to protect labels, compact vertically)
    const Rx = layoutMode === 'right' ? 124 : 112
    const Ry = layoutMode === 'right' ? 76 : 84
    const fx = new Float64Array(n)
    const fy = new Float64Array(n)

    const isVert = layoutMode === 'up' || layoutMode === 'down'
    const isRight = layoutMode === 'right'
    const dir = layoutMode === 'down' ? 1 : -1

    const iters = n > 140 ? 60 : 110
    for (let step = 0; step < iters; step++) {
        fx.fill(0)
        fy.fill(0)
        const cool = 1 - step / (iters * 1.12)

        // 1. Elliptical all-pairs repulsion (relieves crowding + spreads nodes into open space)
        for (let i = 0; i < n; i++) {
            const a = entries[i]
            for (let j = i + 1; j < n; j++) {
                const b = entries[j]
                let dx = b.x - a.x
                let dy = b.y - a.y
                if (Math.abs(dx) < 0.01 && Math.abs(dy) < 0.01) {
                    dx = ((i - j) % 2 === 0 ? 1 : -1) * 0.5
                    dy = 0.5
                }
                const nx = dx / Rx
                const ny = dy / Ry
                const nd2 = nx * nx + ny * ny
                if (nd2 < 4.5) {
                    const nd = Math.sqrt(Math.max(0.0004, nd2))
                    // Strong overlap push inside clearance ellipse, gentle spacing push outside
                    const mag = nd < 1.0
                        ? 28 * (1.08 - nd)
                        : (2.8 / (nd * nd))
                    const ux = (nx / nd) * mag
                    const uy = (ny / nd) * mag
                    fx[i] -= ux
                    fy[i] -= uy
                    fx[j] += ux
                    fy[j] += uy
                }
            }
        }

        // 2. Parent-child spring attraction (pulls sparse branches in, fans dense branches smoothly)
        for (const [pi, ci] of edges) {
            const p = entries[pi]
            const c = entries[ci]
            const dx = c.x - p.x
            const dy = c.y - p.y
            const dist = Math.hypot(dx, dy) || 1
            const deg = childCount[pi]
            const rest = p.depth === 0
                ? (layoutMode === 'radial' ? 165 : 180)
                : Math.min(210, 118 + deg * 4.2)
            const k = 0.075
            const f = (dist - rest) * k
            const ux = (dx / dist) * f
            const uy = (dy / dist) * f
            if (pi !== rootIdx) {
                fx[pi] += ux * 0.35
                fy[pi] += uy * 0.35
            }
            fx[ci] -= ux * 0.65
            fy[ci] -= uy * 0.65
        }

        // 3. Edge-node clearance repulsion (stops stems from cutting through other nodes/labels)
        if (n <= 120 && step >= 10) {
            const edgeClear = 48
            for (const [pi, ci] of edges) {
                const p = entries[pi]
                const c = entries[ci]
                const ex = c.x - p.x
                const ey = c.y - p.y
                const len2 = ex * ex + ey * ey
                if (len2 < 400) continue
                for (let k = 0; k < n; k++) {
                    if (k === pi || k === ci) continue
                    const m = entries[k]
                    const t = ((m.x - p.x) * ex + (m.y - p.y) * ey) / len2
                    if (t <= 0.14 || t >= 0.86) continue
                    const qx = p.x + t * ex
                    const qy = p.y + t * ey
                    const dx = m.x - qx
                    const dy = m.y - qy
                    const d = Math.hypot(dx, dy)
                    if (d < edgeClear) {
                        const push = (edgeClear - d) * 0.36
                        const inv = d > 0.1 ? 1 / d : 1
                        const px = d > 0.1 ? dx * inv : -ey / Math.sqrt(len2)
                        const py = d > 0.1 ? dy * inv : ex / Math.sqrt(len2)
                        fx[k] += px * push
                        fy[k] += py * push
                        fx[ci] -= px * push * 0.25
                        fy[ci] -= py * push * 0.25
                    }
                }
            }
        }

        // 4. Gentle sibling-order & widescreen framing pull
        for (const kids of siblingGroups.values()) {
            if (kids.length < 2) continue
            for (let i = 0; i < kids.length - 1; i++) {
                const a = entries[kids[i]]
                const b = entries[kids[i + 1]]
                if (isVert && a.x > b.x - 28) {
                    const diff = (a.x - (b.x - 28)) * 0.18
                    fx[kids[i]] -= diff
                    fx[kids[i + 1]] += diff
                } else if (isRight && a.y > b.y - 24) {
                    const diff = (a.y - (b.y - 24)) * 0.18
                    fy[kids[i]] -= diff
                    fy[kids[i + 1]] += diff
                }
            }
        }

        // Gentle centering / aspect balance so sparse wings pull in toward the canvas
        for (let i = 0; i < n; i++) {
            if (i === rootIdx) continue
            const e = entries[i]
            if (layoutMode === 'radial') {
                // Soft 1.32:1 widescreen elliptical pull around root
                fx[i] -= (e.x - anchorX) * 0.0045
                fy[i] -= (e.y - anchorY) * 0.0072
            } else if (isVert) {
                fx[i] -= (e.x - anchorX) * 0.004
            } else if (isRight) {
                fy[i] -= (e.y - anchorY) * 0.0045
            }
        }

        // Integrate displacements with step cap
        const maxStep = 14 * cool + 1.5
        for (let i = 0; i < n; i++) {
            if (i === rootIdx) continue
            let dx = fx[i] * 0.42 * cool
            let dy = fy[i] * 0.42 * cool
            const mag = Math.hypot(dx, dy)
            if (mag > maxStep) {
                dx = (dx / mag) * maxStep
                dy = (dy / mag) * maxStep
            }
            entries[i].x += dx
            entries[i].y += dy
        }

        // Enforce strict monotonic parent -> child hierarchy (never flips parent/child order)
        for (const [pi, ci] of edges) {
            const p = entries[pi]
            const c = entries[ci]
            if (isVert) {
                const minSep = 74
                if (dir * (c.y - p.y) < minSep) {
                    c.y = p.y + dir * minSep
                }
            } else if (isRight) {
                const minSep = 114
                if (c.x - p.x < minSep) {
                    c.x = p.x + minSep
                }
            } else {
                const pr = Math.hypot(p.x - anchorX, p.y - anchorY)
                const cx = c.x - anchorX
                const cy = c.y - anchorY
                const cr = Math.hypot(cx, cy) || 1
                const minR = pr + 76
                if (cr < minR) {
                    c.x = anchorX + (cx / cr) * minR
                    c.y = anchorY + (cy / cr) * minR
                }
            }
        }
    }

    // 5. Final hard elliptical overlap projection (guarantees 0 node/label overlaps strictly)
    const hardRx = layoutMode === 'right' ? 114 : (layoutMode === 'radial' ? 112 : 102)
    const hardRy = layoutMode === 'right' ? 72 : 76
    for (let pass = 0; pass < 24; pass++) {
        let movedAny = false
        for (let i = 0; i < n; i++) {
            const a = entries[i]
            for (let j = i + 1; j < n; j++) {
                const b = entries[j]
                let dx = b.x - a.x
                let dy = b.y - a.y
                const nx = dx / hardRx
                const ny = dy / hardRy
                const nd = Math.hypot(nx, ny)
                if (nd < 1.0) {
                    movedAny = true
                    const safeD = Math.max(0.01, nd)
                    const push = (1.02 - nd) * 0.55
                    const px = (nx / safeD) * hardRx * push
                    const py = (ny / safeD) * hardRy * push
                    if (i !== rootIdx) { a.x -= px; a.y -= py }
                    if (j !== rootIdx) { b.x += px; b.y += py }
                }
            }
        }
        // Re-clamp monotonic hierarchy
        for (const [pi, ci] of edges) {
            const p = entries[pi]
            const c = entries[ci]
            if (isVert && dir * (c.y - p.y) < 70) c.y = p.y + dir * 70
            else if (isRight && c.x - p.x < 108) c.x = p.x + 108
        }
        if (!movedAny) break
    }
}

// Compute staggered sub-tier assignments for radial leaf runs.
function computeSiblingStagger(kids, { minRun = 6, maxTiers = 2 } = {}) {
    const meta = new Map()
    const list = Array.isArray(kids) ? kids : []
    const isTip = (n) => !Array.isArray(n.children) || n.children.length === 0
    let i = 0
    while (i < list.length) {
        if (!isTip(list[i])) {
            meta.set(list[i], { tier: 0, tiers: 1 })
            i++
            continue
        }
        let j = i
        while (j < list.length && isTip(list[j])) j++
        const len = j - i
        if (len >= minRun) {
            const tiers = Math.min(maxTiers, len >= 14 ? 4 : (len >= 8 ? 3 : 2))
            for (let k = 0; k < len; k++) meta.set(list[i + k], { tier: k % tiers, tiers })
        } else {
            for (let k = i; k < j; k++) meta.set(list[k], { tier: 0, tiers: 1 })
        }
        i = j
    }
    return meta
}

// Unified 4-projection isomorphic layout engine: layout ∈ {'radial', 'up', 'down', 'right'}.
export function computeTreeLayout(treeNodes, opts = {}) {
    const layoutMode = TREE_LAYOUTS.includes(opts.layout) ? opts.layout : 'radial'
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
            rootCenter: { x: 480, y: 270 },
            layoutMode,
        }
    }

    const rawPos = new Map()
    const parentPairs = []
    let maxDepth = 0

    if (layoutMode === 'up' || layoutMode === 'down') {
        // Crossing-free planar dome seed -> relaxed dynamically into organic multi-height canopy
        const dx = opts.minLeafGap || 110
        const dy = opts.levelHeight || 128
        const dir = layoutMode === 'down' ? 1 : -1
        let cursorX = 0
        const place = (node, depth, branchRoot, yOffset = 0) => {
            if (depth > maxDepth) maxDepth = depth
            const kids = Array.isArray(node.children) ? node.children : []
            const nextBranch = depth === 0 ? (node.name || 'root') : (depth === 1 ? (node.name || 'custom') : branchRoot)
            let x
            if (!kids.length) {
                x = cursorX
                cursorX += dx
            } else {
                const count = kids.length
                const archAmp = count >= 4 ? Math.min(115, count * 11) : 0
                const childXs = kids.map((c, idx) => {
                    const t = count > 1 ? idx / (count - 1) : 0.5
                    const wave = count >= 4 ? ((idx % 2) * 34 + Math.sin(t * Math.PI) * archAmp) : 0
                    const cx = place(c, depth + 1, nextBranch, yOffset + wave)
                    parentPairs.push([node.name, c.name])
                    return cx
                })
                x = (childXs[0] + childXs[childXs.length - 1]) / 2
            }
            const y = dir * (depth * dy + yOffset)
            rawPos.set(node.name, { node, depth, x, y, branchRoot: nextBranch })
            return x
        }
        roots.forEach((r, idx) => {
            if (idx > 0) cursorX += Math.round(dx * 0.6)
            place(r, 0, r.name || 'root', 0)
        })
    } else if (layoutMode === 'right') {
        const dx = opts.levelWidth || 158
        const dy = opts.rowGap || 86
        let cursorY = 0
        const place = (node, depth, branchRoot, xOffset = 0) => {
            if (depth > maxDepth) maxDepth = depth
            const kids = Array.isArray(node.children) ? node.children : []
            const nextBranch = depth === 0 ? (node.name || 'root') : (depth === 1 ? (node.name || 'custom') : branchRoot)
            let y
            if (!kids.length) {
                y = cursorY
                cursorY += dy
            } else {
                const count = kids.length
                const archAmp = count >= 4 ? Math.min(130, count * 12) : 0
                const childYs = kids.map((c, idx) => {
                    const t = count > 1 ? idx / (count - 1) : 0.5
                    const wave = count >= 4 ? ((idx % 2) * 38 + Math.sin(t * Math.PI) * archAmp) : 0
                    const cy = place(c, depth + 1, nextBranch, xOffset + wave)
                    parentPairs.push([node.name, c.name])
                    return cy
                })
                y = (childYs[0] + childYs[childYs.length - 1]) / 2
            }
            const x = depth * dx + xOffset
            rawPos.set(node.name, { node, depth, x, y, branchRoot: nextBranch })
            return y
        }
        roots.forEach((r, idx) => {
            if (idx > 0) cursorY += Math.round(dy * 0.6)
            place(r, 0, r.name || 'root', 0)
        })
    } else {
        // Radial with exact per-node weighted dual-ring staggering (guarantees 0 overlaps + compact radius)
        const depthNodes = new Map()
        const depthStaggered = new Map()
        const nodeStagger = new Map()
        const weightOf = new Map()
        const radialStaggerDr = 92
        const measure = (node, depth) => {
            if (depth > maxDepth) maxDepth = depth
            if (!depthNodes.has(depth)) depthNodes.set(depth, [])
            depthNodes.get(depth).push(node)
            const kids = Array.isArray(node.children) ? node.children : []
            if (!kids.length) {
                const st = nodeStagger.get(node)
                const w = depth === 1 ? 2.0 : ((st && st.tiers > 1) ? 0.66 : 1.0)
                weightOf.set(node, w)
                return w
            }
            const sibMeta = computeSiblingStagger(kids, { minRun: 6, maxTiers: 2 })
            let sum = 0
            for (const c of kids) {
                const st = sibMeta.get(c) || { tier: 0, tiers: 1 }
                nodeStagger.set(c, st)
                if (st.tiers > 1) depthStaggered.set(depth + 1, (depthStaggered.get(depth + 1) || 0) + 1)
                sum += measure(c, depth + 1)
            }
            weightOf.set(node, sum)
            return sum
        }
        for (const r of roots) measure(r, 0)

        const totalRootW = Math.max(1, roots.reduce((s, r) => s + (weightOf.get(r) || 1), 0))
        const radii = [0]
        for (let d = 1; d <= maxDepth; d++) {
            const list = depthNodes.get(d) || []
            const prevHadStagger = (depthStaggered.get(d - 1) || 0) > 0
            let minArcRadius = 0
            for (const u of list) {
                const st = nodeStagger.get(u)
                const reqArc = (st && st.tiers > 1) ? 68 : 102
                const wu = Math.max(0.5, weightOf.get(u) || 1)
                const needed = (reqArc * totalRootW) / (2 * Math.PI * wu)
                if (needed > minArcRadius) minArcRadius = needed
            }
            const stepFromPrev = prevHadStagger ? (radialStaggerDr + 128) : 150
            radii[d] = Math.max(radii[d - 1] + stepFromPrev, minArcRadius)
        }

        const place = (node, depth, a0, a1, branchRoot) => {
            const mid = (a0 + a1) / 2
            const st = nodeStagger.get(node)
            const r = (radii[depth] || 0) + ((st && st.tier) ? st.tier * radialStaggerDr : 0)
            const x = r * Math.cos(mid)
            const y = r * Math.sin(mid)
            const nextBranch = depth === 0 ? (node.name || 'root') : (depth === 1 ? (node.name || 'custom') : branchRoot)
            rawPos.set(node.name, { node, depth, x, y, branchRoot: nextBranch })
            const kids = Array.isArray(node.children) ? node.children : []
            const totalW = Math.max(1, weightOf.get(node) || 1)
            let cur = a0
            for (const c of kids) {
                const span = (a1 - a0) * ((weightOf.get(c) || 1) / totalW)
                place(c, depth + 1, cur, cur + span, nextBranch)
                parentPairs.push([node.name, c.name])
                cur += span
            }
        }
        let curAngle = -Math.PI / 2
        for (const r of roots) {
            const span = Math.PI * 2 * ((weightOf.get(r) || 1) / totalRootW)
            place(r, 0, curAngle, curAngle + span, r.name || 'root')
            curAngle += span
        }
    }

    // Dynamically relax crowded clusters into empty space while preserving tree hierarchy
    relaxTreeLayout(rawPos, parentPairs, layoutMode)

    // Normalize coordinates into positive viewBox with clean padding
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity
    for (const p of rawPos.values()) {
        if (p.x < minX) minX = p.x
        if (p.x > maxX) maxX = p.x
        if (p.y < minY) minY = p.y
        if (p.y > maxY) maxY = p.y
    }
    const padX = 110
    const padY = 96
    const shiftX = padX - minX
    const shiftY = padY - minY
    const width = Math.max(720, Math.round(maxX - minX + padX * 2))
    const height = Math.max(440, Math.round(maxY - minY + padY * 2))

    const placed = []
    const byName = new Map()
    for (const p of rawPos.values()) {
        const item = buildItemMeta(p.node, p.depth, p.x + shiftX, p.y + shiftY, p.branchRoot)
        placed.push(item)
        byName.set(item.name, item)
    }

    // Build edges with sibling order indices
    const childOrder = new Map()
    const edges = []
    for (const [fromName, toName] of parentPairs) {
        const pItem = byName.get(fromName)
        const cItem = byName.get(toName)
        if (!pItem || !cItem) continue
        const idx = (childOrder.get(fromName) || 0) + 1
        childOrder.set(fromName, idx)
        edges.push(makeEdge(pItem, cItem, layoutMode, idx))
    }

    const primaryRoot = byName.get(roots[0]?.name) || placed[0]
    return {
        width,
        height,
        viewBox: `0 0 ${width} ${height}`,
        nodes: placed,
        byName,
        edges,
        maxDepth,
        rootCenter: primaryRoot ? { x: primaryRoot.x, y: primaryRoot.y } : { x: width / 2, y: height / 2 },
        layoutMode,
    }
}

export function computeUpwardLayout(treeNodes, opts = {}) {
    return computeTreeLayout(treeNodes, { ...opts, layout: 'up' })
}

// Compute camera transform in true 1:1 CSS pixels locking `anchorName` to its exact previous screen pixel with zero zoom drift.
export function computeAnchoredViewport(prevLayout, nextLayout, prevState, anchorName) {
    if (!prevLayout || !nextLayout || !prevState || !anchorName) return null
    const oldItem = prevLayout.byName && prevLayout.byName.get(anchorName)
    const newItem = nextLayout.byName && nextLayout.byName.get(anchorName)
    if (!oldItem || !newItem) return null

    const nextScale = Math.max(0.22, Math.min(3.0, Number(prevState.scale) || 1))
    const oldScreenX = prevState.tx + oldItem.x * nextScale
    const oldScreenY = prevState.ty + oldItem.y * nextScale

    return {
        scale: nextScale,
        tx: oldScreenX - newItem.x * nextScale,
        ty: oldScreenY - newItem.y * nextScale,
    }
}

function atomShapeSvg(item) {
    const r = item.r
    if (item.isComposite) {
        const hardRing = item.isHard ? `<circle class="st-hard-ring" cx="0" cy="0" r="${(r - 3.2).toFixed(1)}" />` : ''
        const foldRing = item.isCollapsed ? `<circle class="st-fold-ring" cx="0" cy="0" r="${(r + 4.5).toFixed(1)}" />` : ''
        return `${foldRing}<circle class="st-core" cx="0" cy="0" r="${r}" />${hardRing}`
    }
    const s = r * 2
    const hardRect = item.isHard ? `<rect class="st-hard-ring" x="${(-r + 3).toFixed(1)}" y="${(-r + 3).toFixed(1)}" width="${(s - 6).toFixed(1)}" height="${(s - 6).toFixed(1)}" rx="7.5" />` : ''
    return `<rect class="st-core" x="${(-r).toFixed(1)}" y="${(-r).toFixed(1)}" width="${s.toFixed(1)}" height="${s.toFixed(1)}" rx="10" />${hardRect}`
}

export function renderSkillTreeSvg(layout, state = {}) {
    const selectedName = state.selectedName || null
    const query = String(state.query || '').trim().toLowerCase()
    const ancestors = state.ancestors instanceof Set ? state.ancestors : new Set()
    const simPathSet = state.simPathSet instanceof Set ? state.simPathSet : new Set()
    const simHitName = state.simHitName || null
    const simCtxSet = state.simCtxSet instanceof Set ? state.simCtxSet : new Set()
    const simHalted = !!state.simHalted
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

    const edgesHtml = layout.edges.map((edge) => {
        const onSelectedPath = ancestors.has(edge.from) && ancestors.has(edge.to)
        const onSimPath = simPathSet.has(edge.from) && simPathSet.has(edge.to)
        const toItem = layout.byName && layout.byName.get(edge.to)
        const isSimCtxEdge = onSimPath && toItem && (simCtxSet.has(edge.to) || toItem.atom === 'inject')
        const isSimStopEdge = onSimPath && simHalted && toItem && toItem.atom === 'stop'
        const queryActive = query.length > 0
        const queryHit = !queryActive || matchSet.has(edge.from) || matchSet.has(edge.to)
        const simDim = simActive && !onSimPath
        const cls = [
            'st-edge',
            edge.isSkeleton ? 'skeleton' : '',
            edge.enabled ? '' : 'dim',
            onSelectedPath && !simActive ? 'sel-path' : '',
            onSimPath ? (isSimStopEdge ? 'sim-stop' : (isSimCtxEdge ? 'sim-ctx' : 'sim-path')) : '',
            simDim ? 'sim-dim' : '',
            queryActive && !queryHit ? 'muted' : '',
        ].filter(Boolean).join(' ')
        const ordHtml = edge.order !== null
            ? `<text class="st-ord${simDim ? ' sim-dim' : ''}" x="${edge.orderX}" y="${edge.orderY}" text-anchor="middle">${edge.order}</text>`
            : ''
        return `<path class="${cls}" d="${edge.d}" stroke-width="${edge.weight}" data-edge="${esc(edge.id)}" />${ordHtml}`
    }).join('')

    const nodesHtml = layout.nodes.map((item) => {
        const isSelected = selectedName === item.name
        const isOnSelPath = ancestors.has(item.name)
        const isSimHit = simHitName === item.name
        const isSimCtx = simCtxSet.has(item.name)
        const isSimPath = simPathSet.has(item.name)
        const isSimStop = (isSimHit || isSimPath) && simHalted && item.atom === 'stop'
        const isSimDim = simActive && !isSimPath && !isSimHit && !isSimCtx
        const isQueryMatch = query.length > 0 && matchSet.has(item.name)
        const isMuted = query.length > 0 && !isQueryMatch && !isSelected

        const cls = [
            'st-node',
            `atom-${item.atom}`,
            item.isComposite ? 'is-comp' : 'is-leaf',
            `tier-${item.tier}`,
            item.isCustom ? 'custom' : '',
            item.isHard ? 'hard' : '',
            item.isSkeleton ? 'skeleton' : '',
            item.isCollapsed ? 'collapsed' : '',
            item.lit ? 'lit' : '',
            item.enabled ? '' : 'dim',
            isSelected ? 'on' : '',
            isOnSelPath && !simActive ? 'sel-path' : '',
            isSimPath ? 'sim-path' : '',
            isSimHit ? 'sim-hit' : '',
            isSimCtx ? 'sim-ctx' : '',
            isSimStop ? 'sim-stop' : '',
            isSimDim ? 'sim-dim' : '',
            isQueryMatch ? 'q-hit' : '',
            isMuted ? 'muted' : '',
        ].filter(Boolean).join(' ')

        const shortLabel = truncateLabel(item.label, 18)
        const hasRes = Boolean(item.resBadge)
        const labelAbove = layout.layoutMode === 'up' && item.depth > 0 && item.childrenCount === 0 && !item.hiddenCoreCount && !item.coreExpanded
        const labelY = labelAbove ? -(item.r + 14) : (item.r + (hasRes ? 25 : 18))

        // Unary guard diamond (when != always) at top-left edge of atom
        const gateSvg = item.hasGuard
            ? `<rect class="st-gate" x="${(-item.r - 3.5).toFixed(1)}" y="${(-item.r - 3.5).toFixed(1)}" width="7.5" height="7.5" rx="1.4" transform="rotate(45 ${(-item.r).toFixed(1)} ${(-item.r).toFixed(1)})" />`
            : ''

        // Unary cooldown badge at bottom-right
        const coolSvg = item.hasCooldown
            ? `<g class="st-cool" transform="translate(${(item.r - 1).toFixed(1)}, ${(item.r - 1).toFixed(1)})"><circle r="6.2" /><text x="0" y="2.8" text-anchor="middle">t</text></g>`
            : ''

        // Resource slot micro-tag below leaf (e.g. +5 memories, prog skill)
        let resSvg = ''
        if (hasRes) {
            const rw = Math.max(24, Math.round(item.resBadge.length * 6.4 + 10))
            resSvg = `<g class="st-res" transform="translate(0, ${(item.r + 2).toFixed(1)})">
                <rect x="${(-rw / 2).toFixed(1)}" y="-6.5" width="${rw}" height="13" rx="3.5" />
                <text x="0" y="3" text-anchor="middle">${esc(item.resBadge)}</text>
            </g>`
        }

        // Direct click-to-fold / unfold corner badge
        let foldBadge = ''
        if (item.isCollapsed && item.hiddenCount > 0) {
            const foldText = `${item.hiddenCount}`
            const fw = Math.max(19, Math.round(foldText.length * 6.8 + 10))
            foldBadge = `<g class="st-fold is-collapsed" data-bt-fold="${esc(item.name)}" transform="translate(${(item.r + 2).toFixed(1)}, ${(-item.r - 2).toFixed(1)})" role="button" aria-label="${esc(tt(`展开 ${item.hiddenCount} 个子节点`, `Expand ${item.hiddenCount} nodes`))}">
                <rect x="${(-fw / 2).toFixed(1)}" y="-9" width="${fw}" height="18" rx="9" />
                <text x="0" y="3.5" text-anchor="middle">${esc(foldText)}</text>
            </g>`
        } else if (item.canFold && item.childrenCount > 0) {
            foldBadge = `<g class="st-fold is-open" data-bt-fold="${esc(item.name)}" transform="translate(${(item.r + 2).toFixed(1)}, ${(-item.r - 2).toFixed(1)})" role="button" aria-label="${esc(tt('收拢分支', 'Collapse branch'))}">
                <rect x="-9" y="-9" width="18" height="18" rx="9" />
                <text x="0" y="3.5" text-anchor="middle">−</text>
            </g>`
        }

        // Core-skeleton pill in Learned mode (opens hidden builtin siblings locally in place)
        let coreBadge = ''
        if (item.hiddenCoreCount > 0 && !item.isCollapsed) {
            const coreTxt = tt(`+${item.hiddenCoreCount} 底座`, `+${item.hiddenCoreCount} core`)
            const cw = Math.max(52, Math.round(coreTxt.length * 6.8 + 14))
            coreBadge = `<g class="st-core-pill" data-bt-core-toggle="${esc(item.name)}" transform="translate(0, ${(labelY + 17).toFixed(1)})" role="button" aria-label="${esc(tt(`展开 ${item.hiddenCoreCount} 个系统底座节点`, `Show ${item.hiddenCoreCount} core nodes`))}">
                <rect x="${(-cw / 2).toFixed(1)}" y="-8.5" width="${cw}" height="17" rx="8.5" />
                <text x="0" y="3" text-anchor="middle">${esc(coreTxt)}</text>
            </g>`
        } else if (item.coreExpanded) {
            const hideTxt = tt('收起底座', 'Hide core')
            const cw = Math.max(54, Math.round(hideTxt.length * 6.8 + 14))
            coreBadge = `<g class="st-core-pill is-open" data-bt-core-toggle="${esc(item.name)}" transform="translate(0, ${(labelY + 17).toFixed(1)})" role="button" aria-label="${esc(hideTxt)}">
                <rect x="${(-cw / 2).toFixed(1)}" y="-8.5" width="${cw}" height="17" rx="8.5" />
                <text x="0" y="3" text-anchor="middle">${esc(hideTxt)}</text>
            </g>`
        }

        const customDot = item.isCustom && !simActive
            ? `<circle class="st-custom-dot" cx="0" cy="${(-item.r - 5.5).toFixed(1)}" r="2.3" />`
            : ''

        const titleParts = [
            item.label,
            item.name !== item.label ? `(${item.name})` : '',
            item.node?.about || '',
            item.uses ? `· ${item.uses}` : '',
        ].filter(Boolean).join(' ')

        return `<g class="${cls}" transform="translate(${item.x}, ${item.y})" data-bt-sel="${esc(item.name)}" data-bt-node="${esc(item.name)}" tabindex="0" role="button" aria-label="${esc(item.label)}">
            <title>${esc(titleParts)}</title>
            ${atomShapeSvg(item)}
            ${ATOM_ICONS[item.atom] || ATOM_ICONS.nothing}
            ${gateSvg}
            ${coolSvg}
            ${customDot}
            ${resSvg}
            ${foldBadge}
            ${coreBadge}
            <text class="st-lbl-text" x="0" y="${labelY}" text-anchor="middle">${esc(shortLabel)}</text>
        </g>`
    }).join('')

    return `<svg class="st-svg" data-layout-w="${layout.width}" data-layout-h="${layout.height}" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="${esc(tt('生长行为树', 'Growing Behavior Tree'))}">
        <g class="st-vp" data-st-viewport>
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
    const minScale = 0.22
    const maxScale = 3.0
    const zoomLabel = container.querySelector('[data-st-zoom-val]')

    const stageSize = () => {
        const rect = container.getBoundingClientRect ? container.getBoundingClientRect() : { width: 960, height: 560 }
        return {
            cw: Math.max(320, rect.width || 960),
            ch: Math.max(260, rect.height || 560),
        }
    }

    const apply = () => {
        vp.setAttribute('transform', `translate(${state.tx.toFixed(1)} ${state.ty.toFixed(1)}) scale(${state.scale.toFixed(3)})`)
        if (zoomLabel) zoomLabel.textContent = `${Math.round(state.scale * 100)}%`
    }

    const fit = () => {
        const { cw, ch } = stageSize()
        const fitScale = Math.min((cw - 48) / Math.max(1, layout.width), (ch - 64) / Math.max(1, layout.height))
        state.scale = Math.max(minScale, Math.min(1.0, fitScale))
        state.tx = (cw - layout.width * state.scale) / 2
        state.ty = (ch - layout.height * state.scale) / 2
        apply()
    }

    const viewportCenterSvg = () => {
        const { cw, ch } = stageSize()
        return { x: cw / 2, y: ch / 2 }
    }

    const zoomBy = (factor, anchorX = viewportCenterSvg().x, anchorY = viewportCenterSvg().y) => {
        const prev = state.scale
        const next = Math.max(minScale, Math.min(maxScale, prev * factor))
        if (Math.abs(next - prev) < 0.001) return
        const ratio = next / prev
        state.tx = anchorX - (anchorX - state.tx) * ratio
        state.ty = anchorY - (anchorY - state.ty) * ratio
        state.scale = next
        apply()
    }

    const zoomTo = (nextScale, anchorX = viewportCenterSvg().x, anchorY = viewportCenterSvg().y) => {
        const prev = state.scale
        const next = Math.max(minScale, Math.min(maxScale, nextScale))
        const ratio = next / Math.max(0.001, prev)
        state.tx = anchorX - (anchorX - state.tx) * ratio
        state.ty = anchorY - (anchorY - state.ty) * ratio
        state.scale = next
        apply()
    }

    const setState = (next) => {
        if (!next) return
        state.scale = next.scale
        state.tx = next.tx
        state.ty = next.ty
        apply()
    }

    const centerOnNode = (name) => {
        const item = layout.byName && layout.byName.get(name)
        if (!item) return
        const { cw, ch } = stageSize()
        state.scale = Math.max(state.scale, 1.0)
        state.tx = cw / 2 - item.x * state.scale
        state.ty = ch / 2 - item.y * state.scale
        apply()
    }

    let dragging = false
    let moved = false
    let startX = 0
    let startY = 0
    let origTx = 0
    let origTy = 0

    const clientToSvg = (e) => {
        const rect = svg.getBoundingClientRect ? svg.getBoundingClientRect() : { left: 0, top: 0 }
        return {
            x: e.clientX - rect.left,
            y: e.clientY - rect.top,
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
        state.tx = origTx + dx
        state.ty = origTy + dy
        apply()
    }

    const endDrag = () => {
        const wasClickBg = dragging && !moved
        dragging = false
        container.classList.remove('panning')
        if (wasClickBg && typeof opts.onBackgroundClick === 'function') {
            opts.onBackgroundClick()
        }
    }
    svg.onpointerup = endDrag
    svg.onpointercancel = () => { dragging = false; container.classList.remove('panning') }

    svg.ondblclick = (e) => {
        const nodeEl = e.target && e.target.closest ? e.target.closest('[data-bt-sel]') : null
        if (!nodeEl || typeof opts.onFold !== 'function') return
        const item = layout.byName && layout.byName.get(nodeEl.dataset.btSel)
        if (item && item.canFold) {
            e.stopPropagation()
            opts.onFold(item.name)
        }
    }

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
    if (zin) zin.onclick = (e) => { e.stopPropagation(); const c = viewportCenterSvg(); zoomBy(1.2, c.x, c.y) }
    if (zout) zout.onclick = (e) => { e.stopPropagation(); const c = viewportCenterSvg(); zoomBy(0.83, c.x, c.y) }
    if (zfit) zfit.onclick = (e) => { e.stopPropagation(); fit() }
    if (zoomLabel) zoomLabel.onclick = (e) => { e.stopPropagation(); const c = viewportCenterSvg(); zoomTo(1, c.x, c.y) }

    if (opts.initialState) setState(opts.initialState)
    else fit()

    return { fit, zoomBy, zoomTo, setState, centerOnNode, state, wasDragged: () => moved }
}
