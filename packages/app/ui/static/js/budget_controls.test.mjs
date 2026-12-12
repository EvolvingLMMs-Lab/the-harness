import assert from 'node:assert/strict'
import test from 'node:test'

if (!globalThis.navigator) Object.defineProperty(globalThis, "navigator", { value: { language: "en" } })
globalThis.location = { search: '' }
const { draw } = await import('./pages/budget.js')
const ctx = { id: 'default', get: async () => null, setting: () => '', group: () => '' }
test('autonomous mode and identity pause show their own values', async () => {
    globalThis.fetch = async () => new Response(JSON.stringify({ paused: true, paused_own: true }))
    const html = await draw(ctx)
    assert.match(html, /data-own-mode[^>]*>[\s\S]*?aria-checked="false"/)
    assert.match(html, /data-life[^>]*>[\s\S]*?aria-checked="true"/)
})
test('an unavailable life state offers retry instead of an actionable switch', async () => {
    globalThis.fetch = async () => new Response('{}', { status: 503 })
    const html = await draw(ctx)
    assert.doesNotMatch(html, /class="tog/)
    assert.match(html, /data-act="settings" data-arg="budget"/)
})
