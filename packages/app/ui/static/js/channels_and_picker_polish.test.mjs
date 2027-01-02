import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { pickerRows } from './shell_logic.js'

const appCss = readFileSync(new URL('../app.css', import.meta.url), 'utf8')
const connectorsJs = readFileSync(new URL('./pages/connectors.js', import.meta.url), 'utf8')
const uiJs = readFileSync(new URL('./ui.js', import.meta.url), 'utf8')
const studioJs = readFileSync(new URL('./partner_studio.js', import.meta.url), 'utf8')

test('channel picker dialog bounds height, scrolls list, and supports Escape dismissal', () => {
    assert.match(connectorsJs, /<div class="picks ch-picks" role="radiogroup"/)
    assert.match(appCss, /\.pg-layer\.open\s*\{[^}]*grid-template-rows:\s*minmax\(0,\s*1fr\)/)
    assert.match(appCss, /\.dlg\s*\{[^}]*max-height:\s*min\(calc\(100% - 32px\),\s*calc\(100vh - 32px\)\)/)
    assert.match(appCss, /\.dlg \.picks\.ch-picks\s*\{\s*max-height:\s*min\(380px,\s*50vh\);\s*\}/)
    assert.match(uiJs, /if \(e\.key === 'Escape'\)[\s\S]*closeDialog\(\)/)
})

test('AgentPicker omits raw backend lifecycle status "active" and falls back to model label', () => {
    const rows = pickerRows(
        [
            { id: 'p_1', name: '小满', status: 'active', model_provider: 'claude', model: 'Fable 5.2' },
            { id: 'p_2', name: '林风', status: 'active' },
            { id: 'p_3', name: 'Blue', status: 'Away' },
        ],
        false,
        { subOf: (i) => i.model || '' },
    )
    assert.equal(rows[0].sub, 'Fable 5.2')
    assert.equal(rows[1].sub, '')
    assert.equal(rows[2].sub, 'Away')
})

test('creating a partner in Customize stays on Customize and toasts avoid bottom composer', () => {
    assert.match(studioJs, /app\.shell\?\.page === 'customize' && createdId && app\.switchIdentity[\s\S]*destination:\s*\(\) => 'customize'/)
    assert.match(appCss, /\.toasts\s*\{[^}]*top:\s*56px;\s*bottom:\s*auto;/)
})

test('optimize modal enforces solid opaque background surface', () => {
    assert.match(appCss, /\.dlg\.opt-dlg\s*\{[^}]*background:\s*var\(--ar-bg\);[^}]*isolation:\s*isolate;/)
    assert.match(appCss, /:root\[data-theme="light"\] \.dlg\.opt-dlg\s*\{\s*background:\s*var\(--on-accent\);\s*\}/)
})
