import assert from 'node:assert/strict'
import test from 'node:test'

globalThis.document ??= { documentElement: { lang: 'en' } }
globalThis.localStorage ??= { getItem: () => null, setItem() {}, removeItem() {} }

const { setLanguage } = await import('./i18n.js')
setLanguage('en')

const {
    computeUpwardLayout,
    computeTreeSummary,
    ancestorSetOf,
    displayNodeLabel,
    defaultCollapsedSet,
    projectSkillTree,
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
    assert.match(svg, /class="st-node[^"]*sim-dim[^"]*muted"[^>]*data-bt-sel="desktop_yield"/)
    assert.match(svg, /class="st-uses"/)
})

test('displayNodeLabel maps 4 real planes to human labels in en & zh and strips ctx_ noise', () => {
    setLanguage('en')
    assert.equal(displayNodeLabel({ name: 'safety' }, 1), 'Safety')
    assert.equal(displayNodeLabel({ name: 'context_assembly' }, 1), 'Context')
    assert.equal(displayNodeLabel({ name: 'dispatch' }, 1), 'Dispatch')
    assert.equal(displayNodeLabel({ name: 'self_maintenance' }, 1), 'Self-care')
    assert.equal(displayNodeLabel({ name: 'ctx_ship_pr', about: 'ship_pr -> very long explanation that should not truncate poorly' }, 2), 'ship pr')

    setLanguage('zh')
    assert.equal(displayNodeLabel({ name: 'safety' }, 1), '安全边界')
    assert.equal(displayNodeLabel({ name: 'context_assembly' }, 1), '情境记忆')
    assert.equal(displayNodeLabel({ name: 'dispatch' }, 1), '事件反射')
    assert.equal(displayNodeLabel({ name: 'self_maintenance' }, 1), '自主维护')
    setLanguage('en')
})

test('projectSkillTree applies Learned figure-ground separation, DOITree collapse, and Simulate reveal', () => {
    const largeTree = [
        {
            name: 'root',
            kind: 'parallel',
            children: [
                {
                    name: 'safety',
                    kind: 'selector',
                    children: [
                        { name: 's1', kind: 'leaf', custom: false, do: { stop: true } },
                        { name: 's2', kind: 'leaf', custom: false, do: { remind: 'a' } },
                    ],
                },
                {
                    name: 'context_assembly',
                    kind: 'parallel',
                    children: [
                        ...Array.from({ length: 10 }, (_, i) => ({
                            name: `builtin_ctx_${i}`,
                            kind: 'leaf',
                            custom: false,
                            do: { inject: { text: 'x' } },
                        })),
                        ...Array.from({ length: 6 }, (_, i) => ({
                            name: `ctx_skill_${i}`,
                            kind: 'parallel',
                            custom: true,
                            children: [
                                { name: `ctx_skill_${i}_a`, kind: 'leaf', custom: true, uses: 5, do: { inject: { memory: ['a'] } } },
                                { name: `ctx_skill_${i}_b`, kind: 'leaf', custom: true, uses: 3, do: { inject: { memory: ['b'] } } },
                            ],
                        })),
                    ],
                },
                {
                    name: 'dispatch',
                    kind: 'selector',
                    children: [
                        { name: 'owner_message', kind: 'leaf', custom: false, do: { wake: true } },
                        {
                            name: 'awake_own',
                            kind: 'selector',
                            custom: false,
                            children: [
                                { name: 'daily_sync', kind: 'leaf', custom: true, uses: 4, do: { skill: 'sync' } },
                                {
                                    name: 'paced_own',
                                    kind: 'selector',
                                    custom: false,
                                    children: [
                                        { name: 'ignore_noise', kind: 'leaf', custom: true, uses: 12, do: { nothing: true } },
                                    ],
                                },
                            ],
                        },
                    ],
                },
            ],
        },
    ]

    // Small tree stays completely expanded by default
    assert.equal(defaultCollapsedSet(sampleTree, { focusMode: 'all' }).size, 0)

    // Large tree collapses depth >= 2 composites while keeping sole bridge awake_own open
    const collapsed = defaultCollapsedSet(largeTree, { focusMode: 'learned' })
    assert.ok(collapsed.has('ctx_skill_0'))
    assert.ok(collapsed.has('paced_own'))
    assert.ok(!collapsed.has('awake_own'))

    const proj = projectSkillTree(largeTree, { focusMode: 'learned', collapsed })
    assert.equal(proj.learnedActive, true)
    const layout = computeUpwardLayout(proj.nodes)
    // Builtin-only safety children are folded into +2 core badge, builtin_ctx_* folded into +10 core
    assert.equal(layout.byName.has('s1'), false)
    assert.equal(layout.byName.has('builtin_ctx_0'), false)
    assert.equal(layout.byName.get('safety').hiddenCoreCount, 2)
    assert.equal(layout.byName.get('context_assembly').hiddenCoreCount, 10)
    assert.equal(layout.byName.get('ctx_skill_0').isCollapsed, true)
    assert.equal(layout.byName.get('ctx_skill_0').hiddenCount, 2)
    assert.equal(layout.byName.get('awake_own').isSkeleton, true)
    assert.equal(layout.byName.get('daily_sync').isSkeleton, false)

    const svg = renderSkillTreeSvg(layout)
    assert.match(svg, /data-bt-fold="ctx_skill_0"/)
    assert.match(svg, /data-bt-core-toggle="safety"/)
    assert.match(svg, /\+2 core/)

    // Expanding core locally on safety reveals s1/s2 without exposing context_assembly builtins
    const projSafetyCore = projectSkillTree(largeTree, {
        focusMode: 'learned',
        collapsed,
        expandedCore: new Set(['safety']),
    })
    const layoutSafety = computeUpwardLayout(projSafetyCore.nodes)
    assert.equal(layoutSafety.byName.has('s1'), true)
    assert.equal(layoutSafety.byName.has('builtin_ctx_0'), false)

    // Simulate hit inside a collapsed + builtin path auto-reveals and dims non-matching branches
    const projSim = projectSkillTree(largeTree, {
        focusMode: 'learned',
        collapsed,
        forceVisible: new Set(['root', 'dispatch', 'awake_own', 'paced_own', 'ignore_noise']),
    })
    const layoutSim = computeUpwardLayout(projSim.nodes)
    assert.equal(layoutSim.byName.has('ignore_noise'), true)
    const simSvg = renderSkillTreeSvg(layoutSim, {
        simPathSet: new Set(['root', 'dispatch', 'awake_own', 'paced_own', 'ignore_noise']),
        simHitName: 'ignore_noise',
    })
    assert.match(simSvg, /class="st-node[^"]*sim-hit[^"]*"[^>]*data-bt-sel="ignore_noise"/)
    assert.match(simSvg, /class="st-node[^"]*sim-dim[^"]*"[^>]*data-bt-sel="ctx_skill_0"/)
})
