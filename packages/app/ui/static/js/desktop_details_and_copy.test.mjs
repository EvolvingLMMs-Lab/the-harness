import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const momentsCss = readFileSync(new URL('../moments.css', import.meta.url), 'utf8')
const shellCss = readFileSync(new URL('../unified_shell.css', import.meta.url), 'utf8')
const connectorsJs = readFileSync(new URL('./pages/connectors.js', import.meta.url), 'utf8')
const talkExtrasJs = readFileSync(new URL('./talk_extras.js', import.meta.url), 'utf8')
const settingsJs = readFileSync(new URL('./settings.js', import.meta.url), 'utf8')
const profileJs = readFileSync(new URL('./pages/profile.js', import.meta.url), 'utf8')
const studioJs = readFileSync(new URL('./partner_studio.js', import.meta.url), 'utf8')
const customJs = readFileSync(new URL('./customizations.js', import.meta.url), 'utf8')

test('Moments comment delete icon aligns flush right matching post actions', () => {
    assert.match(momentsCss, /\.mom-canvas \.mom-line \[data-delete\]\s*\{[^}]*width:\s*24px;[^}]*margin-left:\s*auto;\s*flex:\s*none;/)
    assert.match(momentsCss, /\.mom-canvas \.mom-reply-well button:not\(\[data-delete\]\)\s*\{[^}]*flex:\s*1 1 0;/)
})

test('Approval inbox popover sits clear above bottom composer', () => {
    assert.match(shellCss, /\.rail-requests\s*\{[^}]*bottom:\s*148px;/)
})

test('Agent CLI subscription labels localize Google AI and Grok plans cleanly', () => {
    assert.match(connectorsJs, /'your Google AI plan':\s*'你的 Google AI 订阅'/)
    assert.match(connectorsJs, /'your Grok plan':\s*'你的 Grok 订阅'/)
})

test('Emoji picker exposes group ARIA roles and per-button aria-labels', () => {
    assert.match(talkExtrasJs, /<div class="tk-emoji" role="group" aria-label="/)
    assert.match(talkExtrasJs, /data-emoji="\$\{e\}" aria-label="\$\{esc\(e\)\}"/)
    assert.match(talkExtrasJs, /<div class="tk-stickers" role="group" aria-label="/)
})

test('Legacy static Optimize button is removed from Settings/Customize header', () => {
    assert.doesNotMatch(settingsJs, /data-opt-slot/)
    assert.doesNotMatch(settingsJs, /syncOptimizeSlot|openOptimizeModal|settings-optimize/)
})

test('Redundant helper boilerplate and internal L4 jargon are removed from UI copy', () => {
    assert.doesNotMatch(profileJs, /决定伙伴的语气、风格与职责/)
    assert.doesNotMatch(studioJs, /新伙伴仅授予默认权限|导入伙伴仅授予默认权限/)
    assert.doesNotMatch(customJs, /L4 硬护栏平面/)
})
