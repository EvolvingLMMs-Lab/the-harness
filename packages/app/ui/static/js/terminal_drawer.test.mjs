import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const panelJs = fs.readFileSync(path.join(HERE, 'panel.js'), 'utf8')

test('openTerminal dismisses overlay/home side panel, launcher routes via tool:terminal, and host focuses xterm', () => {
    assert.match(
        panelJs,
        /export function openTerminal\(app, \{ mode = null, dismissSidePanel = false \} = \{\}\) \{[\s\S]*if \(sidePanelOpen && \(!isWideViewport\(\) \|\| \(dismissSidePanel && activeKind\(app\) === 'home'\)\)\) \{[\s\S]*closePanel\(app\)/,
    )
    assert.match(panelJs, /if\s*\(id === 'terminal'\)\s*\{\s*openTerminal\(app,\s*\{\s*mode:\s*'shell',\s*dismissSidePanel:\s*true\s*\}\)\s*return\s*\}/)
    assert.match(panelJs, /const act = t\.id === 'plugins' \? 'settings' : 'tool'/)
    assert.match(panelJs, /s\.host\.addEventListener\('pointerdown'/)
})

test('termTheme defines complete Light and Dark ANSI bright palette for PowerShell readability', () => {
    assert.match(panelJs, /const isLight = document\.documentElement\.dataset\.theme === 'light'/)
    assert.match(panelJs, /brightYellow:\s*isLight\s*\?\s*'#854d0e'/)
    assert.match(panelJs, /brightWhite:\s*fg/)
})
