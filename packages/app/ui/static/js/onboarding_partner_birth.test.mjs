import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const STATIC = path.resolve(HERE, '..')
const read = (rel) => fs.readFileSync(path.join(STATIC, rel), 'utf8')

test('app.js routes newIdentity to unified openNewPartnerDialog and allows zero-partner boot', () => {
    const src = read('js/app.js')
    assert.match(src, /import\s*\{\s*openNewPartnerDialog\s*\}\s*from\s*'\.\/partner_studio\.js'/)
    assert.doesNotMatch(src, /openBotWizard/)
    assert.doesNotMatch(src, /新建 Ghost Bot/)
    assert.doesNotMatch(src, /New Ghost Bot/)
    assert.match(src, /const idErr = failed\.get\('\/api\/agent\/identities'\)/)
    assert.match(src, /if\s*\(left\.length\s*\|\|\s*idErr\)/)
})

test('onboarding.js defines 3-step Model -> Profile -> Partner flow using unified mountNewPartner', () => {
    const src = read('js/onboarding.js')
    assert.match(src, /const NAMES = \(\) => \[tt\('模型', 'Model'\), tt\('个人资料', 'Profile'\), tt\('创建伙伴', 'Partner'\)\]/)
    assert.doesNotMatch(src, /openBotWizard/)
    assert.match(src, /if\s*\(later\)\s*later\.onclick\s*=\s*\(\)\s*=>\s*\{[\s\S]*if\s*\(first\)\s*return\s*ownerStep\(app, d, f\)/)
    assert.match(src, /export async function ownerStep\(app, existingDialog, f\)/)
    assert.match(src, /export async function partnerStep\(app, existingDialog, f, initial = \{\}\)/)
    assert.match(src, /mountNewPartner\(app, d, \{/)
    assert.match(src, /onboarding:\s*true/)
    assert.match(src, /stepBarHtml:\s*steps\(NAMES\(\), 2\)/)
})

test('partner_studio.js exports openNewPartnerDialog, imports dialog, and supports onboarding hooks', () => {
    const src = read('js/partner_studio.js')
    assert.match(src, /import\s*\{[^}]*\bdialog\b[^}]*\}\s*from\s*'\.\/ui\.js'/)
    assert.match(src, /export async function openNewPartnerDialog\(/)
    assert.match(src, /onboarding = false,\s*stepBarHtml = '',\s*onBack = null,\s*onSkip = null,\s*onCreated = null/)
})

test('talk.js and unified_shell.js render clean zero-partner empty state and CTA', () => {
    const talkJs = read('js/talk.js')
    const talkCss = read('talk.css')
    const shellJs = read('js/unified_shell.js')
    assert.match(talkJs, /class="tk-empty-zero"/)
    assert.match(talkJs, /data-tk="new-partner"/)
    assert.match(talkJs, /case 'new-partner':\s*return app\.newIdentity\?\.\(\)/)
    assert.match(talkJs, /if\s*\(zeroPartners\s*\|\|\s*!current\)\s*find\('\.tk-column'\)\.hidden = true/)
    assert.match(talkCss, /\.tk-empty-zero/)
    assert.match(shellJs, /if\s*\(\(next === 'work' \|\| next === 'customize'\) && !app\.identity\?\.id\)/)
})
