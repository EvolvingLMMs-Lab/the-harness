import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

// Minimal browser globals for Node 24+ (never assign globalThis.navigator)
const store = new Map()
globalThis.localStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => { store.set(k, String(v)) },
    removeItem: (k) => { store.delete(k) },
}
globalThis.location = { href: 'http://localhost/', search: '', pathname: '/', origin: 'http://localhost' }
globalThis.history = { replaceState() {} }
globalThis.window = { location: globalThis.location, addEventListener() {}, removeEventListener() {} }
globalThis.document = {
    documentElement: { lang: 'en', dataset: { theme: 'dark' } },
    querySelector: () => null,
    querySelectorAll: () => [],
}

const i18nTop = await import('./i18n.js')
i18nTop.setLanguage('en')
const timeline = await import('./timeline.js')

function sampleSessionRecords() {
    const t0 = 1700000000
    return [
        // Turn 1: user -> model -> 2 skills + redundant ok cell -> failed skill -> model -> reply
        { seq: 1, event: 'user', time: t0, text: 'Inspect timeline.js and run tests' },
        { seq: 2, event: 'checkpoint', time: t0 + 0.01, checkpoint: 'cp-1', target_seq: 1 },
        { seq: 3, event: 'model_request', time: t0 + 0.1, role: 'main', model: 'gemini-pro' },
        {
            seq: 4,
            event: 'model_reply',
            time: t0 + 2.5,
            first_token_time: t0 + 0.9,
            role: 'main',
            text: 'Reading timeline.js first',
            usage: { input_tokens: 12000, output_tokens: 450, cache_read_input_tokens: 8000 },
        },
        {
            seq: 5,
            event: 'task_step',
            time: t0 + 3.0,
            kind: 'skill',
            skill: 'read_file',
            ok: true,
            seconds: 0.4,
            args: { path: 'packages/app/ui/static/js/timeline.js', start_line: 1, end_line: 80 },
            result: { lines: 80 },
        },
        {
            seq: 6,
            event: 'task_step',
            time: t0 + 4.2,
            kind: 'skill',
            skill: 'run_command',
            ok: false,
            seconds: 1.1,
            args: { command: ['node', '--test', 'timeline.test.mjs'] },
            result: { exit_code: 1, error: 'AssertionError: expected active mode' },
        },
        // Redundant succeeded python cell in same turn that has skills -> should be elided
        {
            seq: 7,
            event: 'task_step',
            time: t0 + 4.3,
            kind: 'cell',
            number: 1,
            code: 'run_tests()',
            status: 'ok',
            seconds: 1.5,
        },
        // Long idle gap (120 seconds) before Turn 2!
        { seq: 8, event: 'reaction', time: t0 + 124.0, node: 'watch_ci', about: 'CI failed -> wake', answer: 'wake' },
        { seq: 9, event: 'user', time: t0 + 125.0, text: 'Fix the failing assertion' },
        { seq: 10, event: 'model_request', time: t0 + 125.2, role: 'main', model: 'gemini-pro' },
        {
            seq: 11,
            event: 'model_reply',
            time: t0 + 127.2,
            role: 'main',
            text: 'Patched the assertion',
            usage: { input_tokens: 14500, output_tokens: 600 },
        },
        { seq: 12, event: 'reply', time: t0 + 127.3, text: 'Fixed the failing assertion and verified.' },
        { seq: 13, event: 'learned', time: t0 + 127.4, kind: 'note', name: 'timeline-modes', scope: 'project' },
    ]
}

test('fold parses four-layer events, task_step skills, model usage/TTFT, reply linkage, and elides ok cell wrappers', () => {
    const recs = sampleSessionRecords()
    const model = timeline.fold(recs)

    assert.deepEqual(model.lanes.map((l) => l.kind), ['events', 'model', 'tools'])
    assert.equal(model.turnBoundaries.length, 2)
    assert.equal(model.turnBoundaries[0].label, 'T1')
    assert.equal(model.turnBoundaries[1].label, 'T2')

    const toolSpans = model.lanes.find((l) => l.kind === 'tools').spans
    assert.equal(toolSpans.length, 2, 'redundant ok cell wrapper is elided when structured skills exist in same turn')
    assert.equal(toolSpans[0].title, 'Read')
    assert.equal(toolSpans[0].skill, 'read_file')
    assert.match(toolSpans[0].subtitle, /timeline\.js #L1-80/)
    assert.equal(toolSpans[0].status, 'done')
    assert.equal(toolSpans[0].stepKey, 's:5')

    assert.equal(toolSpans[1].title, 'Run')
    assert.equal(toolSpans[1].skill, 'run_command')
    assert.equal(toolSpans[1].status, 'failed')
    assert.match(toolSpans[1].error, /AssertionError/)

    const modelSpans = model.lanes.find((l) => l.kind === 'model').spans
    assert.equal(modelSpans.length, 2)
    assert.ok(Math.abs(modelSpans[0].ttft - 0.8) < 1e-6, 'preserves TTFT when first_token_time is recorded')
    assert.equal(modelSpans[0].usage.input, 12000)
    assert.equal(modelSpans[0].usage.output, 450)
    assert.equal(modelSpans[0].usage.cacheRead, 8000)
    assert.equal(modelSpans[1].focusSeq, 12, 'attaches visible reply seq for jump-to-chat')
    assert.match(modelSpans[1].preview, /Fixed the failing assertion/)

    const evSpans = model.lanes.find((l) => l.kind === 'events').spans
    assert.ok(evSpans.some((s) => s.kind === 'reaction' && s.title.includes('watch_ci')))
    assert.ok(evSpans.some((s) => s.kind === 'learned'))
    assert.ok(evSpans.some((s) => s.kind === 'checkpoint'))
})

test('fold retains failed cell steps and in-flight open model requests', () => {
    const t0 = 1700001000
    const model = timeline.fold([
        { seq: 1, event: 'user', time: t0, text: 'Run script' },
        { seq: 2, event: 'task_step', time: t0 + 1, kind: 'skill', skill: 'read_file', ok: true, seconds: 0.1, args: { path: 'a.py' } },
        { seq: 3, event: 'task_step', time: t0 + 2, kind: 'cell', number: 1, code: '1/0', status: 'error', error: 'ZeroDivisionError', seconds: 0.2 },
        { seq: 4, event: 'model_request', time: t0 + 2.5, model: 'gemini-pro' },
    ], t0 + 5.5)

    const tools = model.lanes.find((l) => l.kind === 'tools').spans
    assert.equal(tools.length, 2, 'failed cell step is preserved alongside skill steps')
    assert.equal(tools[1].status, 'failed')

    const models = model.lanes.find((l) => l.kind === 'model').spans
    assert.equal(models.length, 1)
    assert.equal(models[0].status, 'open')
    assert.ok(Math.abs(models[0].duration - 3.0) < 1e-6)
})

test('project compresses long idle gaps in active mode, uses equal widths in sequence mode, and preserves full span in wall mode', () => {
    const model = timeline.fold(sampleSessionRecords())

    const active = timeline.project(model, 'active')
    const wall = timeline.project(model, 'wall')
    const seq = timeline.project(model, 'sequence')

    assert.ok(active.compressedGaps.length >= 1, 'detects the 120s idle gap')
    assert.ok(active.compressedGaps.some((g) => g.seconds > 100))
    assert.ok((active.end - active.start) < 20, 'active timeline stays compact after eliding 120s idle gap')
    assert.ok((wall.end - wall.start) > 120, 'wall timeline retains full 120s+ wall clock span')

    assert.equal(seq.start, 0)
    assert.equal(seq.end, model.spans.length)
    assert.equal(seq.items[0].pStart, 0)
    assert.equal(seq.items[0].pEnd, 1)
    assert.equal(seq.turnBoundaries.length, 2)
})

test('summarize unions overlapping intervals and computes accurate shares, errors, and tokens', () => {
    const model = timeline.fold(sampleSessionRecords())
    const stats = timeline.summarize(model.spans)

    assert.equal(stats.modelCount, 2)
    assert.equal(stats.toolCount, 2)
    assert.equal(stats.failedCount, 1)
    assert.equal(stats.inputTokens, 26500)
    assert.equal(stats.outputTokens, 1050)
    assert.equal(stats.cacheTokens, 8000)
    assert.equal(stats.modelShare + stats.toolShare, 100)
    assert.ok(stats.activeSec > 5.0 && stats.activeSec < 7.0)
})

test('matchesSearch filters across skill names, arguments, models, and errors', () => {
    const model = timeline.fold(sampleSessionRecords())
    const errHits = model.spans.filter((s) => timeline.matchesSearch(s, 'assertionerror'))
    assert.equal(errHits.length, 1)
    assert.equal(errHits[0].title, 'Run')
    assert.equal(errHits[0].skill, 'run_command')

    const fileHits = model.spans.filter((s) => timeline.matchesSearch(s, 'timeline.js'))
    assert.ok(fileHits.length >= 2)
})

test('panel integration keeps timeline in right Split Work Pane and removes legacy bottom .tl dock', () => {
    const appJs = readFileSync(new URL('./app.js', import.meta.url), 'utf8')
    const panelJs = readFileSync(new URL('./panel.js', import.meta.url), 'utf8')
    assert.doesNotMatch(appJs, /<div class="tl"/, 'legacy cramped bottom .tl div removed from composer dock')
    assert.match(appJs, /panel\.toggleTimeline\(app\)/, 'timeline toggle opens right panel')
    assert.match(panelJs, /\['timeline',/, 'timeline registered in panel RAIL')
    assert.match(panelJs, /async timeline\(\)/, 'timeline view registered in panel VIEWS')
    const paneDecl = panelJs.indexOf("const pane = panel.querySelector('.pg-pane')")
    const paneCancel = panelJs.indexOf("pane.querySelector('.tl-host')")
    assert.ok(paneDecl > 0 && paneCancel > paneDecl, 'pane must be declared before cancelling previous timeline host')
})

test('chat feed and timeline panel share steps.js single source of truth without [object Object] or duplicate run Run', async () => {
    const i18n = await import('./i18n.js')
    const { formatSkillStep } = await import('./chat.js')
    const prevLang = i18n.language()
    try {
        i18n.setLanguage('zh')
        const t0 = 1700002000
        const readRec = {
            seq: 5, event: 'task_step', time: t0 + 2, kind: 'skill', skill: 'read', ok: true, seconds: 0.032,
            args: { path: 'packages/app/ui/static/js/sidebar.js', start_line: 1, end_line: 480 },
            result: { start_line: 1, end_line: 480 },
        }
        const runRec = {
            seq: 6, event: 'task_step', time: t0 + 3, kind: 'skill', skill: 'run', ok: true, seconds: 0.547,
            label: 'Run git grep -n sidebar',
            args: {}, result: { exit_code: 0 },
        }
        const recs = [
            { seq: 1, event: 'user', time: t0, text: '排查侧边栏显示' },
            { seq: 2, event: 'checkpoint', time: t0 + 0.01, checkpoint: { sha: '885aae6deadbeef', untracked: [] }, target_seq: 1 },
            { seq: 3, event: 'model_request', time: t0 + 0.1, role: 'dialogue' },
            { seq: 4, event: 'model_reply', time: t0 + 1.5, role: 'dialogue', text: '<python>read_file("sidebar.js")</python>' },
            readRec,
            runRec,
        ]
        const model = timeline.fold(recs)
        const cp = model.spans.find((s) => s.kind === 'checkpoint')
        assert.ok(cp, 'checkpoint span present')
        assert.doesNotMatch(cp.subtitle, /\[object Object\]/, 'object checkpoint must never stringify as [object Object]')
        assert.match(cp.subtitle, /885aae6/, 'object checkpoint displays short sha snapshot label')

        const mSpan = model.spans.find((s) => s.kind === 'model')
        assert.match(mSpan.subtitle, /^→ 读取 sidebar\.js \(\+1\)$/, 'tool-calling model_reply gets intent hint instead of empty label')

        const tools = model.lanes.find((l) => l.kind === 'tools').spans
        const tlRead = tools[0]
        const tlRun = tools[1]
        const chatReadHtml = formatSkillStep(readRec)
        const chatRunHtml = formatSkillStep(runRec)

        // Exact cross-view consistency between chat.js and timeline.js
        assert.equal(tlRead.title, '读取')
        assert.match(chatReadHtml, />读取</)
        assert.equal(tlRead.stepDesc.target, 'sidebar.js')
        assert.equal(tlRead.stepDesc.meta, '#L1-480')
        assert.match(tlRead.stepDesc.badgeHtml, /class="ts-ext is-js">JS<\/span>/)
        assert.match(chatReadHtml, /class="ts-ext is-js">JS<\/span>/)
        assert.match(chatReadHtml, /#L1-480/)

        assert.equal(tlRun.title, '运行')
        assert.match(chatRunHtml, />运行</)
        assert.equal(tlRun.stepDesc.target, 'git grep -n sidebar')
        assert.doesNotMatch(`${tlRun.title} ${tlRun.subtitle}`, /\brun\s+Run\b/i, 'must never duplicate run Run prefix')
        assert.match(chatRunHtml, /git grep -n sidebar/)
        assert.doesNotMatch(chatRunHtml, /Run git grep/, 'chat.js run preview must strip redundant Run prefix too')
    } finally {
        i18n.setLanguage(prevLang)
    }
})

test('orderTurnGroups defaults to newest-first while preserving chronological order within each turn', () => {
    const entries = [
        [1, [{ id: 'a1' }, { id: 'a2' }]],
        [2, [{ id: 'b1' }, { id: 'b2' }]],
        [3, [{ id: 'c1' }, { id: 'c2' }]],
    ]
    const desc = timeline.orderTurnGroups(entries, 'desc')
    assert.deepEqual(desc.map(([t]) => t), [3, 2, 1])
    assert.deepEqual(desc[0][1].map((x) => x.id), ['c1', 'c2'], 'steps within turn stay chronological')

    const asc = timeline.orderTurnGroups(entries, 'asc')
    assert.deepEqual(asc.map(([t]) => t), [1, 2, 3])
})

test('isTurnCollapsed expands only the latest turn by default, expands all under filters, and respects overrides', () => {
    const overrides = new Map()
    assert.equal(timeline.isTurnCollapsed(3, 3, overrides), false, 'latest turn is expanded by default')
    assert.equal(timeline.isTurnCollapsed(2, 3, overrides), true, 'older turns are collapsed by default')
    assert.equal(timeline.isTurnCollapsed(1, 3, overrides), true)

    assert.equal(timeline.isTurnCollapsed(1, 3, overrides, { forceExpand: true }), false, 'filters/search/zoom auto-expand older turns')

    overrides.set(1, true)
    overrides.set(3, false)
    assert.equal(timeline.isTurnCollapsed(1, 3, overrides), false, 'user override expands older turn')
    assert.equal(timeline.isTurnCollapsed(3, 3, overrides), true, 'user override collapses latest turn')
})

test('draw renders newest turn first, collapses older turns by default, and includes sort toggle', async () => {
    let html = ''
    const host = {
        isConnected: true,
        get innerHTML() { return html },
        set innerHTML(v) { html = String(v) },
        querySelector: () => null,
    }
    const ok = await timeline.draw(host, sampleSessionRecords(), { chatKey: 'default/order-test' })
    assert.equal(ok, true)

    const t2Pos = html.indexOf('data-tl-turn="2"')
    const t1Pos = html.indexOf('data-tl-turn="1"')
    assert.ok(t2Pos > 0 && t1Pos > 0, 'both T2 and T1 headers rendered')
    assert.ok(t2Pos < t1Pos, 'T2 appears above T1 by default (newest-first)')

    assert.match(html, /data-tl-order="1"/, 'sort toggle button is rendered')
    assert.match(html, /<div class="tl-tgroup">\s*<button[^>]*data-tl-turn="2"/, 'latest turn T2 is expanded')
    assert.match(html, /<div class="tl-tgroup is-collapsed">\s*<button[^>]*data-tl-turn="1"/, 'older turn T1 is collapsed by default')
})
