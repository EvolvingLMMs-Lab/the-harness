import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

// Minimal browser globals so UI modules import cleanly in Node 24+ (never assign globalThis.navigator).
globalThis.window = globalThis.window || { addEventListener() {}, removeEventListener() {} }
globalThis.location = globalThis.location || { href: 'http://localhost/', search: '', pathname: '/', origin: 'http://localhost' }
globalThis.history = globalThis.history || { replaceState() {} }
globalThis.localStorage = globalThis.localStorage || { getItem: () => null, setItem() {}, removeItem() {} }

const { prStateClass, gitStatusBadge } = await import('./panel.js')
const { icon } = await import('./icons.js')
const { fold } = await import('./timeline.js')
const statusbar = await import('./statusbar.js')

test('gitStatusBadge maps git porcelain codes to VS Code standard single-letter badges', () => {
    const cases = [
        ['??', 'U', 'untracked'],
        ['!!', 'I', 'ignored'],
        ['M', 'M', 'modified'],
        ['MM', 'M', 'modified'],
        ['A', 'A', 'added'],
        ['AM', 'A', 'added'],
        ['D', 'D', 'deleted'],
        ['MD', 'D', 'deleted'],
        ['R', 'R', 'renamed'],
        ['RM', 'R', 'renamed'],
        ['C', 'C', 'copied'],
        ['T', 'T', 'type'],
        ['UU', '!', 'conflict'],
        ['AA', '!', 'conflict'],
        ['DD', '!', 'conflict'],
        ['AU', '!', 'conflict'],
        ['UA', '!', 'conflict'],
        ['DU', '!', 'conflict'],
        ['UD', '!', 'conflict'],
        ['U', '!', 'conflict'],
    ]
    for (const [raw, letter, kind] of cases) {
        const badge = gitStatusBadge(raw)
        assert.ok(badge, `expected badge for ${raw}`)
        assert.equal(badge.letter, letter, `badge letter for ${raw}`)
        assert.equal(badge.kind, kind, `badge kind for ${raw}`)
        assert.ok(badge.label.length > 0, `tooltip label for ${raw}`)
    }
    assert.equal(gitStatusBadge(''), null)
    assert.equal(gitStatusBadge(null), null)
})

test('prStateClass maps GitHub PR states and draft flags accurately', () => {
    assert.equal(prStateClass({ number: 211, state: 'OPEN', draft: false }), 'is-open')
    assert.equal(prStateClass({ number: 211, state: 'OPEN' }), 'is-open')
    assert.equal(prStateClass({ number: 212, state: 'OPEN', draft: true }), 'is-draft')
    assert.equal(prStateClass({ number: 213, state: 'OPEN', isDraft: true }), 'is-draft')
    assert.equal(prStateClass({ number: 214, state: 'DRAFT' }), 'is-draft')
    assert.equal(prStateClass({ number: 215, state: 'MERGED', draft: false }), 'is-merged')
    assert.equal(prStateClass({ number: 216, state: 'CLOSED', draft: true }), 'is-closed')
    assert.equal(prStateClass({}), 'is-open')
})

test('PR icon renders a non-empty SVG with a left-pointing merge arrow into the base branch', () => {
    const svg = icon('pr', 13)
    assert.match(svg, /<svg\b[^>]*><path d="[^"]+"\/>/)
    assert.ok(svg.includes('L7.5 4'), 'PR icon arrow tip should point left toward the base branch')
    assert.ok(!svg.includes('M8.5 3.5L11 6l-2.5 2.5'), 'PR icon must not use the inverted right-pointing chevron')
})

test('timeline fold preserves non-done outcomes on task spans while keeping done tasks blue', () => {
    const records = [
        { event: 'action', verb: 'task', time: 100 },
        { event: 'outcome', verb: 'task', end: 'done', time: 110 },
        { event: 'action', verb: 'task', time: 120 },
        { event: 'outcome', verb: 'task', end: 'failed', time: 130 },
        { event: 'action', verb: 'task', time: 140 },
        { event: 'outcome', verb: 'task', end: 'refused', time: 150 },
        { event: 'action', verb: 'task', time: 160 },
        { event: 'outcome', verb: 'task', end: 'cancelled', time: 170 },
        { event: 'action', verb: 'task', time: 180 },
        { event: 'outcome', verb: 'task', end: 'unknown', time: 190 },
    ]
    const folded = fold(records, 200)
    assert.equal(folded.lanes.length, 1)
    assert.deepEqual(
        folded.lanes[0].spans.map((s) => s.cls),
        ['task', 'failed', 'refused', 'cancelled', 'unknown'],
    )
})

test('statusbar distinguishes amber warning (80-94%) from red danger (>=95%) on context usage', () => {
    const renderForPct = (pct) => {
        const meta = { _html: '', innerHTML: '' }
        const bar = {}
        globalThis.document = {
            querySelector(sel) {
                if (sel === '.pg-status') return bar
                if (sel === '.pg-status-meta') return meta
                return null
            },
        }
        statusbar.draw({
            chat: 'c1',
            context: { c1: { input_tokens: pct * 1000, window: 100000 } },
            records: { c1: [] },
            usage: { today: { cost_usd: 0 } },
            workspaceStats: {},
            life: { places: [] },
            row: () => ({}),
        })
        return meta.innerHTML
    }
    const low = renderForPct(50)
    assert.ok(!low.includes('ctx-btn warn') && !low.includes('ctx-btn danger'))

    const warn = renderForPct(85)
    assert.ok(warn.includes('ctx-btn warn'), `expected warn class at 85%, got: ${warn}`)
    assert.ok(!warn.includes('ctx-btn danger'))

    const danger = renderForPct(96)
    assert.ok(danger.includes('ctx-btn danger'), `expected danger class at 96%, got: ${danger}`)
    assert.ok(!danger.includes('ctx-btn warn'))
})

test('statusbar hides spend pill when budget_available is false (ACP)', () => {
    const drawWithUsage = (usage) => {
        const meta = { _html: '', innerHTML: '' }
        const bar = {}
        globalThis.document = {
            querySelector(sel) {
                if (sel === '.pg-status') return bar
                if (sel === '.pg-status-meta') return meta
                return null
            },
        }
        statusbar.draw({
            chat: 'c1',
            context: {},
            records: { c1: [] },
            usage,
            workspaceStats: {},
            life: { places: [] },
            row: () => ({}),
        })
        return meta.innerHTML
    }
    const metered = drawWithUsage({ budget_available: true, today: { cost_usd: 0.42, daily_budget: 5 } })
    assert.ok(metered.includes('$0.42'), `expected spend pill for metered usage, got: ${metered}`)

    const acp = drawWithUsage({ budget_available: false, today: { cost_usd: 0.42, daily_budget: 5, budget_available: false } })
    assert.ok(!acp.includes('$0.42'), `expected spend pill hidden for ACP, got: ${acp}`)
})

test('app.css binds semantic tokens accurately for PRs, statusbar warnings, conflicts, summaries, and task dots', () => {
    const css = readFileSync(new URL('../app.css', import.meta.url), 'utf8')
    // Open PRs must be green (--ar-outcome-done), never purple (--ar-outcome-unknown)
    assert.ok(css.includes('.ov-pr > .i, .ov-pr.is-open > .i { color: var(--ar-outcome-done); }'))
    assert.ok(css.includes('.ov-pr.is-draft > .i { color: var(--ar-outcome-cancelled); }'))
    assert.ok(css.includes('.ov-pr.is-merged > .i { color: var(--ar-outcome-unknown); }'))
    assert.ok(css.includes('.ov-pr.is-closed > .i { color: var(--ar-outcome-failed); }'))
    assert.ok(!css.includes('.ov-pr .i { color: var(--ar-outcome-unknown'))

    // Statusbar warning vs danger
    assert.ok(css.includes('.sb.warn { color: var(--ar-outcome-refused); }'))
    assert.ok(css.includes('.sb.danger { color: var(--ar-outcome-failed); }'))

    // VS Code-aligned git status badges bind semantic tokens accurately
    assert.ok(css.includes('.ft-st.st-added, .ft-st.st-untracked, .ft-st.st-renamed, .ft-st.st-copied { color: var(--ar-outcome-done); }'))
    assert.ok(css.includes('.ft-st.st-deleted, .ft-st.st-conflict { color: var(--ar-outcome-failed); }'))
    assert.ok(css.includes('.ft-st.st-modified, .ft-st.st-type { color: var(--ar-outcome-refused); }'))
    assert.ok(css.includes('.ft-st.st-ignored { color: var(--ar-dim); }'))

    // Action summary non-done outcomes
    assert.ok(css.includes('.pe.acts.sumup > summary .sum-st.is-unknown { color: var(--ar-outcome-unknown);'))
    assert.ok(css.includes('.pe.acts.sumup > summary .sum-st.is-cancelled { color: var(--ar-outcome-cancelled);'))

    // Background task dots cover waiting/paused, failed, done, cancelled
    assert.ok(css.includes('.ov-dot.waiting, .ov-dot.paused { background: var(--ar-outcome-refused); }'))
    assert.ok(css.includes('.ov-dot.failed, .ov-dot.error { background: var(--ar-outcome-failed); }'))
    assert.ok(css.includes('.ov-dot.done, .ov-dot.completed { background: var(--ar-outcome-done); }'))
    assert.ok(css.includes('.ov-dot.cancelled { background: var(--ar-outcome-cancelled); }'))
})

test('statusbar resolveContextUsage separates ACP occupancy from cumulative multi-step tokens', () => {
    // External ACP with reported context_tokens uses exact occupancy, ignoring multi-step billing input_tokens.
    assert.deepEqual(
        statusbar.resolveContextUsage(
            { context_tokens: 142000, window: 1048576, external: true, source: 'reported' },
            [{ event: 'model_reply', usage: { input_tokens: 13933816, context_window: 1048576, multi_step: true } }],
        ),
        { used: 142000, win: 1048576 },
    )
    // External ACP without context_tokens stays unknown instead of falling back to cumulative billing tokens.
    assert.deepEqual(
        statusbar.resolveContextUsage(
            { context_tokens: null, window: 1048576, external: true, source: 'unknown' },
            [{ event: 'model_reply', usage: { input_tokens: 13933816, context_window: 1048576, multi_step: true } }],
        ),
        { used: null, win: 1048576 },
    )
    // Legacy corrupted record (input_tokens > window without context_tokens) is rejected rather than pinning 100%.
    assert.deepEqual(
        statusbar.resolveContextUsage({ input_tokens: 13933816, window: 1048576 }, []),
        { used: null, win: 1048576 },
    )
    // Multi-step model_reply fallback is ignored when context_tokens is absent.
    assert.deepEqual(
        statusbar.resolveContextUsage(null, [
            { event: 'model_reply', usage: { input_tokens: 900000, context_window: 1048576, multi_step: true } },
        ]),
        { used: null, win: 1048576 },
    )
    // Single-step native model_reply fallback continues working.
    assert.deepEqual(
        statusbar.resolveContextUsage(null, [
            { event: 'model_reply', usage: { input_tokens: 48000, context_window: 200000 } },
        ]),
        { used: 48000, win: 200000 },
    )
})

test('statusbar inspector renders Option A for external ACP and preserves full breakdown for native chats', () => {
    const extReported = statusbar.renderInspectorHtml({
        context_tokens: 142000,
        window: 1048576,
        model: 'gemini-4-neon',
        external: true,
        source: 'reported',
        messages: 8,
        breakdown: { used: 142000, free_space: 906576 },
        details: {
            memory_files: [{ name: 'Global memory (3)', tokens: 3200 }],
            skills: [{ name: 'audit', tokens: 500 }],
            rules_files: [{ name: 'AGENTS.md', tokens: 3192 }],
            mcp_tools: [],
        },
    })
    assert.ok(extReported.includes('14%'), `expected 14% in external inspector, got: ${extReported}`)
    assert.ok(!extReported.includes('100%'), 'external inspector must not pin at 100%')
    assert.ok(!extReported.includes('System tools') && !extReported.includes('系统工具'), 'must not fabricate native system tools row')
    assert.ok(!extReported.includes('System prompt') && !extReported.includes('系统提示词'), 'must not fabricate native system prompt row')
    assert.ok(!extReported.includes('Autocompact') && !extReported.includes('自动压缩缓冲区'), 'must not fabricate autocompact buffer')
    assert.ok(extReported.includes('AGENTS.md'), 'must keep expandable Harness rules details')
    assert.ok(extReported.includes('data-ctx-compact'), 'must keep compact action button')

    const extUnknown = statusbar.renderInspectorHtml({
        context_tokens: null,
        window: 1048576,
        model: 'gemini-4-neon',
        external: true,
        source: 'unknown',
        messages: 8,
        breakdown: { used: null, free_space: null },
        details: {},
    })
    assert.ok(extUnknown.includes('— / '), `expected unknown ratio '— / ...', got: ${extUnknown}`)
    assert.ok(!extUnknown.includes('100%'), 'unknown external occupancy must not display 100%')

    const nativeHtml = statusbar.renderInspectorHtml({
        context_tokens: 48000,
        window: 200000,
        model: 'claude-sonnet',
        external: false,
        source: 'reported',
        messages: 6,
        breakdown: {
            messages: 35000,
            system_tools: 1800,
            mcp_tools: 0,
            system_prompt: 700,
            skills: 2500,
            memory_files: 3000,
            rules_files: 5000,
            autocompact_buffer: 6600,
            free_space: 145400,
        },
        details: {},
    })
    assert.ok(nativeHtml.includes('24%'), `expected 24% in native inspector, got: ${nativeHtml}`)
    assert.ok(nativeHtml.includes('System tools') || nativeHtml.includes('系统工具'))
    assert.ok(nativeHtml.includes('Autocompact buffer') || nativeHtml.includes('自动压缩缓冲区'))
})
