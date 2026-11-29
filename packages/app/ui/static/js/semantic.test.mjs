import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

// Minimal browser globals so UI modules import cleanly in Node 24+ (never assign globalThis.navigator).
globalThis.window = globalThis.window || { addEventListener() {}, removeEventListener() {} }
globalThis.location = globalThis.location || { href: 'http://localhost/', search: '', pathname: '/', origin: 'http://localhost' }
globalThis.history = globalThis.history || { replaceState() {} }
globalThis.localStorage = globalThis.localStorage || { getItem: () => null, setItem() {}, removeItem() {} }

const { prStateClass } = await import('./panel.js')
const { icon } = await import('./icons.js')
const { fold } = await import('./timeline.js')
const statusbar = await import('./statusbar.js')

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

    // Git merge conflict badge U uses failed red
    assert.ok(css.includes('.ft-st.st-D, .ft-st.st-U { color: var(--ar-outcome-failed); }'))

    // Action summary non-done outcomes
    assert.ok(css.includes('.pe.acts.sumup > summary .sum-st.is-unknown { color: var(--ar-outcome-unknown);'))
    assert.ok(css.includes('.pe.acts.sumup > summary .sum-st.is-cancelled { color: var(--ar-outcome-cancelled);'))

    // Background task dots cover waiting/paused, failed, done, cancelled
    assert.ok(css.includes('.ov-dot.waiting, .ov-dot.paused { background: var(--ar-outcome-refused); }'))
    assert.ok(css.includes('.ov-dot.failed, .ov-dot.error { background: var(--ar-outcome-failed); }'))
    assert.ok(css.includes('.ov-dot.done, .ov-dot.completed { background: var(--ar-outcome-done); }'))
    assert.ok(css.includes('.ov-dot.cancelled { background: var(--ar-outcome-cancelled); }'))
})
