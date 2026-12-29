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

test('statusbar hides spend pill when budget_available is false (ACP)', () => {
    const drawWithUsage = (usage, works = []) => {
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
            usage,
            workspaceStats: {},
            chat: 'main',
            works: new Map([['main', works]]),
        })
        return meta.innerHTML
    }
    const metered = drawWithUsage({ budget_available: true, today: { cost_usd: 0.42 } })
    assert.ok(metered.includes('$0.42'), `expected spend pill for metered usage, got: ${metered}`)

    const acp = drawWithUsage({ budget_available: false, today: { cost_usd: 0.42, budget_available: false } })
    assert.ok(!acp.includes('$0.42'), `expected spend pill hidden for ACP, got: ${acp}`)

    const work = { state: 'done', used: { context_tokens: 76000, context_window: 200000, context_share: 0.38 } }
    assert.match(drawWithUsage({}, [work]), /<span>[^<]* 38%</)
    assert.doesNotMatch(drawWithUsage({}, [work, { state: 'done' }]), /sb-context/) // nobody said it of the last one
})

test('app.css binds semantic tokens accurately for PRs, conflicts, and task dots', () => {
    const css = readFileSync(new URL('../app.css', import.meta.url), 'utf8')
    // Open PRs must be green (--ar-outcome-done), never purple (--ar-outcome-unknown)
    assert.ok(css.includes('.ov-pr > .i, .ov-pr.is-open > .i { color: var(--ar-outcome-done); }'))
    assert.ok(css.includes('.ov-pr.is-draft > .i { color: var(--ar-outcome-cancelled); }'))
    assert.ok(css.includes('.ov-pr.is-merged > .i { color: var(--ar-outcome-unknown); }'))
    assert.ok(css.includes('.ov-pr.is-closed > .i { color: var(--ar-outcome-failed); }'))
    assert.ok(!css.includes('.ov-pr .i { color: var(--ar-outcome-unknown'))

    // VS Code-aligned git status badges bind semantic tokens accurately
    assert.ok(css.includes('.ft-st.st-added, .ft-st.st-untracked, .ft-st.st-renamed, .ft-st.st-copied { color: var(--ar-outcome-done); }'))
    assert.ok(css.includes('.ft-st.st-deleted, .ft-st.st-conflict { color: var(--ar-outcome-failed); }'))
    assert.ok(css.includes('.ft-st.st-modified, .ft-st.st-type { color: var(--ar-outcome-refused); }'))
    assert.ok(css.includes('.ft-st.st-ignored { color: var(--ar-dim); }'))

    // Background task dots cover waiting/paused, failed, done, cancelled
    assert.ok(css.includes('.ov-dot.waiting, .ov-dot.paused { background: var(--ar-outcome-refused); }'))
    assert.ok(css.includes('.ov-dot.failed, .ov-dot.error { background: var(--ar-outcome-failed); }'))
    assert.ok(css.includes('.ov-dot.done, .ov-dot.completed { background: var(--ar-outcome-done); }'))
    assert.ok(css.includes('.ov-dot.cancelled { background: var(--ar-outcome-cancelled); }'))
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
