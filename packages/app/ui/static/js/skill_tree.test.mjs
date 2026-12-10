import assert from 'node:assert/strict'
import test from 'node:test'

globalThis.document ??= { documentElement: { lang: 'en' } }
globalThis.localStorage ??= { getItem: () => null, setItem() {}, removeItem() {} }

const {
    computeUpwardLayout,
    computeTreeSummary,
    ancestorSetOf,
    renderSkillTreeSvg,
} = await import('./skill_tree.js')

const sampleTree = [
    {
        name: 'root',
        kind: 'parallel',
        invariant: 'hard',
        core: true,
        custom: false,
        enabled: true,
        label: { zh: '行为树根', en: 'Behavior tree root' },
        children: [
            {
                name: 'safety',
                kind: 'selector',
                invariant: 'hard',
                core: true,
                custom: false,
                enabled: true,
                label: { zh: '安全门控', en: 'Safety guardrails' },
                children: [
                    { name: 'desktop_yield', kind: 'leaf', invariant: 'hard', core: true, custom: false, enabled: true, uses: 12, do: { stop: true } },
                    { name: 'approval_waiting', kind: 'leaf', invariant: 'hard', core: true, custom: false, enabled: true, uses: 4, do: { remind: 'ok' } },
                ],
            },
            {
                name: 'context_assembly',
                kind: 'parallel',
                invariant: 'soft',
                core: false,
                custom: false,
                enabled: true,
                label: { zh: '上下文装配', en: 'Context assembly' },
                children: [
                    { name: 'ctx_ship_pr', kind: 'leaf', invariant: 'soft', custom: true, enabled: true, uses: 156, lit: true, do: { inject: { memory: ['rule'] } } },
                    { name: 'ctx_develop_ui', kind: 'leaf', invariant: 'soft', custom: true, enabled: true, uses: 20, do: { inject: { memory: ['ui'] } } },
                ],
            },
            {
                name: 'dispatch',
                kind: 'selector',
                invariant: 'hard',
                core: true,
                custom: false,
                enabled: true,
                label: { zh: '事件分发', en: 'Event dispatch' },
                children: [
                    { name: 'ignore_folder_noise', kind: 'leaf', invariant: 'soft', custom: true, enabled: true, uses: 138, do: { nothing: true } },
                    { name: 'muted_leaf', kind: 'leaf', invariant: 'soft', custom: true, enabled: false, uses: 0, do: { nothing: true } },
                ],
            },
        ],
    },
]

test('computeUpwardLayout places root below trunk below leaves with valid cubic Bezier edges', () => {
    const layout = computeUpwardLayout(sampleTree)
    assert.equal(layout.nodes.length, 10)
    assert.equal(layout.edges.length, 9)
    assert.equal(layout.maxDepth, 2)

    const root = layout.byName.get('root')
    const safety = layout.byName.get('safety')
    const dispatch = layout.byName.get('dispatch')
    const customLeaf = layout.byName.get('ctx_ship_pr')
    const safetyLeaf = layout.byName.get('desktop_yield')

    // Upward growth: root at bottom (larger y), trunk in middle, leaves at top (smaller y)
    assert.ok(root.y > safety.y, `root (${root.y}) should sit below safety (${safety.y})`)
    assert.ok(safety.y > safetyLeaf.y, `safety (${safety.y}) should sit below leaf (${safetyLeaf.y})`)
    assert.ok(dispatch.y > customLeaf.y - 40, 'trunk sits below canopy')

    // Semantic tone & tier checks
    assert.equal(root.tier, 'root')
    assert.equal(safety.tone, 'safety')
    assert.equal(customLeaf.tone, 'custom')
    assert.equal(customLeaf.tier, 'custom')
    assert.ok(customLeaf.r > layout.byName.get('muted_leaf').r, 'high-use node grows slightly larger radius')

    // Every pair of nodes maintains non-overlapping center distance
    for (let i = 0; i < layout.nodes.length; i++) {
        for (let j = i + 1; j < layout.nodes.length; j++) {
            const a = layout.nodes[i], b = layout.nodes[j]
            const dist = Math.hypot(a.x - b.x, a.y - b.y)
            assert.ok(dist >= a.r + b.r + 12, `nodes ${a.name} and ${b.name} overlap (dist=${dist.toFixed(1)})`)
        }
    }

    // All edges are cubic Beziers starting at parent and ending at child
    for (const edge of layout.edges) {
        assert.match(edge.d, /^M [\d.]+ [\d.]+ C [\d.]+ [\d.]+, [\d.]+ [\d.]+, [\d.]+ [\d.]+$/)
    }
})

test('computeUpwardLayout handles empty tree gracefully', () => {
    const layout = computeUpwardLayout([])
    assert.equal(layout.nodes.length, 0)
    assert.equal(layout.edges.length, 0)
    assert.equal(layout.viewBox, '0 0 960 540')
})

test('computeTreeSummary prefers API summary and accurately falls back when absent', () => {
    const fallback = computeTreeSummary(sampleTree, null, { total_commits: 42 })
    assert.equal(fallback.total, 10)
    assert.equal(fallback.enabled, 9)
    assert.equal(fallback.custom, 4)
    assert.equal(fallback.hard, 5)
    assert.equal(fallback.leaves, 6)
    assert.equal(fallback.active_lit, 1)
    assert.equal(fallback.total_uses, 12 + 4 + 156 + 20 + 138)
    assert.equal(fallback.commits, 42)

    const fromApi = computeTreeSummary(sampleTree, { total: 79, enabled: 78, custom: 32, hard: 14, leaves: 60, active_lit: 3, total_uses: 999 }, { total_commits: 148 })
    assert.equal(fromApi.total, 79)
    assert.equal(fromApi.custom, 32)
    assert.equal(fromApi.commits, 148)
})

test('renderSkillTreeSvg highlights selected ancestor path, simulate hits, search filter, and escapes XSS', () => {
    const xssTree = [
        {
            name: 'root',
            kind: 'parallel',
            children: [
                { name: 'evil_<img src=x onerror=alert(1)>', kind: 'leaf', custom: true, uses: 5, do: { nothing: true } },
            ],
        },
    ]
    const xssSvg = renderSkillTreeSvg(computeUpwardLayout(xssTree))
    assert.doesNotMatch(xssSvg, /<img src=x/)
    assert.match(xssSvg, /&lt;img src=x/)

    const layout = computeUpwardLayout(sampleTree)
    const ancestors = ancestorSetOf(sampleTree, 'ctx_ship_pr')
    assert.deepEqual([...ancestors], ['root', 'context_assembly', 'ctx_ship_pr'])

    const svg = renderSkillTreeSvg(layout, {
        selectedName: 'ctx_ship_pr',
        ancestors,
        simPathSet: new Set(['root', 'dispatch', 'ignore_folder_noise']),
        simHitName: 'ignore_folder_noise',
        simCtxSet: new Set(['ctx_ship_pr']),
        query: 'ship',
    })
    assert.match(svg, /class="st-node[^"]*on[^"]*sel-path[^"]*sim-ctx[^"]*q-hit"[^>]*data-bt-sel="ctx_ship_pr"/)
    assert.match(svg, /class="st-node[^"]*sim-path[^"]*sim-hit[^"]*"[^>]*data-bt-sel="ignore_folder_noise"/)
    assert.match(svg, /class="st-edge[^"]*sel-path[^"]*"[^>]*data-edge="root:context_assembly"/)
    assert.match(svg, /class="st-edge[^"]*sim-path[^"]*"[^>]*data-edge="dispatch:ignore_folder_noise"/)
    assert.match(svg, /class="st-node[^"]*muted"[^>]*data-bt-sel="desktop_yield"/)
    assert.match(svg, /class="st-uses"/)
})
