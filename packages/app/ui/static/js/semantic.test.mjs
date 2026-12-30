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

function parseThemeHexTokens(css, selectorRe) {
    const out = {}
    const blockRe = new RegExp(`${selectorRe.source}\\s*\\{([^}]*)\\}`, 'g')
    let m
    while ((m = blockRe.exec(css))) {
        const body = m[1]
        for (const tm of body.matchAll(/(--[A-Za-z0-9_-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;/g)) {
            out[tm[1]] = tm[2].toLowerCase()
        }
    }
    return out
}

function relativeLuminance(hex) {
    const h = hex.replace('#', '')
    const lin = [0, 2, 4].map((i) => {
        const c = parseInt(h.slice(i, i + 2), 16) / 255
        return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4
    })
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
}

function contrastRatio(a, b) {
    const la = relativeLuminance(a)
    const lb = relativeLuminance(b)
    return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05)
}

test('Dark and Light theme text, status, and border tokens meet WCAG 2.1 AA contrast ratios across surfaces', () => {
    const archiveCss = readFileSync(new URL('../archive/archive.css', import.meta.url), 'utf8')
    const tokensCss = readFileSync(new URL('../tokens.css', import.meta.url), 'utf8')

    // index.html loads archive.css first, then tokens.css overrides local/app tokens.
    const dark = {
        ...parseThemeHexTokens(archiveCss, /:root(?![\[.a-zA-Z0-9_-])/),
        ...parseThemeHexTokens(tokensCss, /:root(?![\[.a-zA-Z0-9_-])/),
    }
    const light = {
        ...dark,
        ...parseThemeHexTokens(archiveCss, /:root\[data-theme="light"\](?:,\s*\.pearl)?/),
        ...parseThemeHexTokens(tokensCss, /:root\[data-theme="light"\]/),
    }

    const textAndStatusTokens = [
        '--ar-fg',
        '--ar-muted',
        '--ar-dim',
        '--ar-accent',
        '--ar-outcome-done',
        '--ar-outcome-refused',
        '--ar-outcome-failed',
        '--ar-outcome-cancelled',
        '--ar-outcome-unknown',
        '--ar-event-learned',
    ]
    const chartTokens = ['--ar-chart-1', '--ar-chart-2', '--ar-chart-3']

    for (const [themeName, tokens, surfaces] of [
        ['dark', dark, ['--ar-bg', '--ar-surface', '--ar-raise']],
        ['light', light, ['--ov-card-bg', '--ar-bg', '--ar-surface', '--ar-raise']],
    ]) {
        for (const tok of textAndStatusTokens) {
            assert.ok(tokens[tok], `${themeName} theme missing hex token ${tok}`)
            for (const surf of surfaces) {
                assert.ok(tokens[surf], `${themeName} theme missing surface token ${surf}`)
                const ratio = contrastRatio(tokens[tok], tokens[surf])
                assert.ok(
                    ratio >= 4.5,
                    `${themeName} ${tok} (${tokens[tok]}) on ${surf} (${tokens[surf]}) contrast ${ratio.toFixed(2)}:1 < 4.5:1 WCAG AA`,
                )
            }
        }
        for (const surf of ['--ar-bg', '--ar-surface']) {
            const lineRatio = contrastRatio(tokens['--ar-line'], tokens[surf])
            assert.ok(
                lineRatio >= 3.0,
                `${themeName} --ar-line (${tokens['--ar-line']}) on ${surf} (${tokens[surf]}) contrast ${lineRatio.toFixed(2)}:1 < 3.0:1 WCAG 1.4.11`,
            )
        }
        for (const chartTok of chartTokens) {
            assert.ok(tokens[chartTok], `${themeName} theme missing chart token ${chartTok}`)
            for (const surf of ['--ar-bg', '--ar-surface', '--ar-raise']) {
                const ratio = contrastRatio(tokens[chartTok], tokens[surf])
                assert.ok(
                    ratio >= 3.0,
                    `${themeName} ${chartTok} (${tokens[chartTok]}) on ${surf} (${tokens[surf]}) contrast ${ratio.toFixed(2)}:1 < 3.0:1`,
                )
            }
        }
    }
})

test('statusbar.renderInspectorHtml uses semantic CSS custom properties with zero hardcoded hex colors', () => {
    const src = readFileSync(new URL('./statusbar.js', import.meta.url), 'utf8')
    assert.doesNotMatch(src, /#[0-9a-fA-F]{3,8}\b/, 'statusbar.js must use theme CSS variables instead of hardcoded hex colors')

    const extHtml = statusbar.renderInspectorHtml({
        context_tokens: 50000,
        window: 200000,
        model: 'gemini-4-neon',
        external: true,
        source: 'reported',
        breakdown: { used: 50000, free_space: 150000 },
        details: {},
    })
    assert.match(extHtml, /background:var\(--ar-chart-1\)/)
    assert.doesNotMatch(extHtml, /background:#[0-9a-fA-F]{3,8}/)

    const nativeHtml = statusbar.renderInspectorHtml({
        context_tokens: 60000,
        window: 200000,
        model: 'claude-sonnet',
        external: false,
        source: 'reported',
        breakdown: {
            messages: 30000,
            system_tools: 4000,
            mcp_tools: 3000,
            system_prompt: 2000,
            skills: 5000,
            memory_files: 6000,
            rules_files: 4000,
            autocompact_buffer: 6000,
            free_space: 140000,
        },
        details: {},
    })
    for (const token of [
        '--ar-chart-1',
        '--ar-outcome-refused',
        '--ar-outcome-done',
        '--ar-chart-2',
        '--ar-chart-3',
        '--ar-event-learned',
        '--ar-muted',
        '--ar-line',
        '--ar-raise',
    ]) {
        assert.ok(nativeHtml.includes(`var(${token})`), `native inspector missing semantic token ${token}`)
    }
    assert.doesNotMatch(nativeHtml, /background:#[0-9a-fA-F]{3,8}/)
})

test('.ts-ext file extension badges use theme-adaptive semantic tokens with zero hardcoded hex colors', () => {
    const css = readFileSync(new URL('../app.css', import.meta.url), 'utf8')
    const extLines = css.match(/^\.ts-ext[^\n]*$/gm) || []
    assert.ok(extLines.length >= 6, `expected at least 6 .ts-ext rules, found ${extLines.length}`)
    for (const line of extLines) {
        assert.doesNotMatch(line, /#[0-9a-fA-F]{3,8}\b/, `hardcoded hex color in .ts-ext rule: ${line}`)
    }
    assert.match(css, /\.ts-ext\.is-js,\s*\.ts-ext\.is-data\s*\{[^}]*var\(--ar-outcome-refused\)/)
    assert.match(css, /\.ts-ext\.is-ts,\s*\.ts-ext\.is-py\s*\{[^}]*var\(--ar-event-learned\)/)
    assert.match(css, /\.ts-ext\.is-css\s*\{[^}]*var\(--ar-accent\)/)
    assert.match(css, /\.ts-ext\.is-sh\s*\{[^}]*var\(--ar-outcome-done\)/)
    assert.match(css, /\.ts-ext\.is-code\s*\{[^}]*var\(--ar-outcome-unknown\)/)
    assert.match(css, /\.ts-ext\.is-md\s*\{[^}]*var\(--ar-muted\)/)
})
