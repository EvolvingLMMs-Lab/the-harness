import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const STATIC = path.resolve(HERE, '..')
const read = (rel) => fs.readFileSync(path.join(STATIC, rel), 'utf8')

test('Messages shows gentle no-model banner wired to app.hasUsableModel and app.openModelSetup', () => {
    const talkJs = read('js/talk.js')
    const talkCss = read('talk.css')
    const appJs = read('js/app.js')
    const shellJs = read('js/unified_shell.js')

    assert.match(talkJs, /class="tk-model-bar"/)
    assert.match(talkJs, /data-tk="setup-model"/)
    assert.match(talkJs, /case 'setup-model':\s*return app\.openModelSetup\?\.\(\)/)
    assert.match(talkJs, /function syncModelState\(\)/)
    assert.match(talkCss, /\.tk-model-bar/)
    assert.match(appJs, /app\.hasUsableModel\s*=\s*\(\)\s*=>\s*composer\.modelOf\(app\)\.usable/)
    assert.match(appJs, /app\.openModelSetup\s*=\s*\(\)\s*=>\s*onboarding\.modelDialog\(/)
    assert.match(appJs, /app\.shell\?\.syncModelState\?\.\(\)/)
    assert.match(shellJs, /syncModelState:\s*talk\.syncModelState/)
})

test('Onboarding refreshes app.modelHint after connecting a model and after creating the first partner', () => {
    const onboardingJs = read('js/onboarding.js')

    const nextIdx = onboardingJs.indexOf('if (btn.dataset.next)')
    assert.ok(nextIdx !== -1, 'expected btn.dataset.next handler in onboarding.js')
    const nextSnippet = onboardingJs.slice(nextIdx, nextIdx + 220)
    assert.match(nextSnippet, /app\.modelHint\(\)/)
    assert.ok(
        nextSnippet.indexOf('app.modelHint()') < nextSnippet.indexOf('ownerStep(app, d, f)'),
        'Step 1 Continue must refresh app.modelHint() before advancing to ownerStep',
    )

    const onCreatedIdx = onboardingJs.indexOf('onCreated: async () =>')
    assert.ok(onCreatedIdx !== -1, 'expected onCreated callback in partnerStep')
    const onCreatedSnippet = onboardingJs.slice(onCreatedIdx, onCreatedIdx + 220)
    assert.match(onCreatedSnippet, /await post\('\/api\/app\/onboarded'/)
    assert.match(onCreatedSnippet, /await app\.modelHint\(\)/)
})
