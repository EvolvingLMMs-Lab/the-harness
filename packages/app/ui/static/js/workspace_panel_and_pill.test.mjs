import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const appCss = readFileSync(new URL('../app.css', import.meta.url), 'utf8')
const chatJs = readFileSync(new URL('./chat.js', import.meta.url), 'utf8')
const panelJs = readFileSync(new URL('./panel.js', import.meta.url), 'utf8')

test('workspace side panel stays docked side-by-side at >= 900px and only overlays with scrim at <= 899px', () => {
    assert.match(appCss, /\.pg-panel\s*\{[^}]*clamp\(320px,\s*44%,\s*640px\)[^}]*calc\(100%\s*-\s*340px\)/)
    const idx1039 = appCss.indexOf('@media (max-width: 1039px)')
    const idx899 = appCss.indexOf('@media (max-width: 899px)', idx1039)
    const idx699 = appCss.indexOf('@media (max-width: 699px)', idx899)
    assert.ok(idx1039 > 0 && idx899 > idx1039 && idx699 > idx899)
    const block1039 = appCss.slice(idx1039, idx899)
    const block899 = appCss.slice(idx899, idx699)
    assert.doesNotMatch(block1039, /\.pg-panel-backdrop\.open/)
    assert.doesNotMatch(block1039, /\.pg-panel\.open/)
    assert.match(block899, /\.pg-panel-backdrop\.open/)
    assert.match(block899, /\.pg-panel\.open\s*\{[^}]*position:\s*absolute/)
})

test('running action badge suppresses duplicate ::before dot when spinner is present', () => {
    assert.match(chatJs, /<span class="oc pending has-spin"><span class="spin"><\/span>\$\{outcome\('pending'\)\}<\/span>/)
    assert.match(appCss, /\.oc\s*\{[^}]*display:\s*inline-flex;[^}]*align-items:\s*center;[^}]*gap:\s*4px;/)
    assert.match(appCss, /\.oc\.has-spin::before,\s*\.oc:has\(> \.spin\)::before\s*\{\s*display:\s*none;\s*\}/)
    assert.match(appCss, /\.oc > \.spin\s*\{[^}]*margin-right:\s*0;/)
})

test('side panel MCP shortcut matches destination settings section with tooltip', () => {
    assert.match(panelJs, /plugins:\s*tt\('MCP 服务',\s*'MCP'\)/)
    assert.match(panelJs, /t\.id === 'plugins' \? ` data-tip="/)
})
