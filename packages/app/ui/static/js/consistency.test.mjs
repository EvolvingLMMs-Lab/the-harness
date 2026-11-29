// Global UI/UX consistency regression tests (Principle 5: single source of truth).
// Guards against reintroducing fragmented raw <select> model pickers, duplicate vendor/via
// labels like "Cursor · Cursor", redundant unresolved `default` entries, raw document.body
// popover mounts outside overlayHost(), and CSS specificity bugs in .dlg-grid2.
import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const uiRoot = path.resolve(__dirname, '..')
const read = (rel) => fs.readFileSync(path.join(uiRoot, rel), 'utf8')

// Minimal browser global stubs so api.js / i18n.js / models.js import cleanly in Node.
if (!globalThis.location) globalThis.location = { search: '', origin: 'http://localhost' }
if (!globalThis.navigator) Object.defineProperty(globalThis, 'navigator', { value: { language: 'en' }, configurable: true })

const { providerDisplay, bySource, sourceLabel } = await import('./models.js')
const { usd, formatDuration } = await import('./i18n.js')

test('providerDisplay never duplicates identical vendor and via (e.g. Cursor · Cursor)', () => {
    const cursor = providerDisplay('acp:cursor')
    assert.equal(cursor.title, 'Cursor')
    assert.equal(cursor.badge, '')
    assert.equal(sourceLabel({ provider: 'acp:cursor', source: 'Cursor' }), 'Cursor')

    const claude = providerDisplay('acp:claude-acp')
    assert.equal(claude.title, 'Anthropic · Claude Code')
    assert.equal(claude.badge, 'Claude Code')
})

test('bySource hides redundant unresolved default entries when provider has named models', () => {
    const entries = [
        { id: 'c-def', provider: 'acp:claude-acp', source: 'Claude Code', model: 'default', name: 'Claude Code' },
        { id: 'c-opus', provider: 'acp:claude-acp', source: 'Claude Code', model: 'opus', model_name: 'Opus 5.5' },
        { id: 'cur-def', provider: 'acp:cursor', source: 'Cursor', model: 'default', name: 'Cursor' },
        { id: 'cur-grok', provider: 'acp:cursor', source: 'Cursor', model: 'grok-4.7', model_name: 'Grok 4.7' },
        { id: 'only-def', provider: 'acp:codex-acp', source: 'Codex CLI', model: 'default', name: 'Codex CLI' },
    ]
    const groups = bySource(entries, { activeId: 'c-opus', defaultId: 'c-opus' })
    const claude = groups.find((g) => g.provider === 'acp:claude-acp')
    const cursor = groups.find((g) => g.provider === 'acp:cursor')
    const codex = groups.find((g) => g.provider === 'acp:codex-acp')

    assert.deepEqual(claude.models.map((m) => m.id), ['c-opus'])
    assert.deepEqual(cursor.models.map((m) => m.id), ['cur-grok'])
    assert.equal(cursor.badge, '')
    // Provider with ONLY a default entry keeps it so the provider remains selectable
    assert.deepEqual(codex.models.map((m) => m.id), ['only-def'])

    // If an unresolved default IS the active/default selection, it stays visible
    const keepActive = bySource(entries, { activeId: 'cur-def' })
    assert.deepEqual(keepActive.find((g) => g.provider === 'acp:cursor').models.map((m) => m.id), ['cur-grok', 'cur-def'])
})

test('all GUI model pickers use unified openModelPicker/modelTriggerHtml with zero raw <select> pickers', () => {
    const modelFiles = [
        'js/app.js',
        'js/pages/model.js',
        'js/pages/profile.js',
        'js/pages/learned.js',
    ]
    for (const rel of modelFiles) {
        const src = read(rel)
        assert.match(src, /models\.openModelPicker\(/, `${rel} must call models.openModelPicker()`)
        assert.match(src, /models\.modelTriggerHtml\(/, `${rel} must render trigger via models.modelTriggerHtml()`)
        assert.doesNotMatch(src, /<select[^>]*data-(?:default-model|own-model|model)\b/, `${rel} must not use raw <select> for model selection`)
    }
})

test('settings identity switcher uses ui.js menu() instead of hand-rolled .id-pop', () => {
    const settingsJs = read('js/settings.js')
    assert.match(settingsJs, /openIdentityPicker/, 'settings.js must open identity switcher via menu()')
    assert.doesNotMatch(settingsJs, /id-pop/, 'settings.js must not reintroduce hand-rolled .id-pop popover')
    const appCss = read('app.css')
    assert.doesNotMatch(appCss, /\.id-pop\b/, 'app.css must not retain dead .id-pop popover styles')
})

test('popovers mount through overlayHost() instead of raw document.body.append*', () => {
    for (const rel of ['js/composer.js', 'js/statusbar.js']) {
        const src = read(rel)
        assert.match(src, /overlayHost/, `${rel} must import and use overlayHost()`)
        assert.doesNotMatch(src, /(?<!overlayHost\(\)\s*\|\|\s*)document\.body\.append(?:Child)?\(/, `${rel} must mount popovers through overlayHost()`)
    }
})

test('.dlg .dlg-grid2 rules appear after .dlg label and reset min-width to 0', () => {
    const css = read('app.css')
    const dlgLabelIdx = css.indexOf('.dlg label {')
    const dlgGridIdx = css.indexOf('.dlg .dlg-grid2 {')
    assert.ok(dlgLabelIdx > 0 && dlgGridIdx > dlgLabelIdx, '.dlg .dlg-grid2 must appear after .dlg label in app.css')
    const slice = css.slice(dlgGridIdx, dlgGridIdx + 400)
    assert.match(slice, /min-width:\s*0/, '.dlg .dlg-grid2 label > span:first-child must reset min-width: 0')
})

test('shared usd() and formatDuration() handle sub-cent costs and localized durations', () => {
    assert.equal(usd(0.0025), '$0.0025')
    assert.equal(usd(1.5), '$1.50')
    assert.equal(usd(0), '$0.00')
    assert.equal(formatDuration(0, { calls: 3 }), '—')
    assert.match(formatDuration(125), /2/)
})
